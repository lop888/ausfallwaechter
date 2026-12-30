"""Der Wächter: beobachtet die Entitäten und stellt die Ampeln."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from enum import StrEnum
from time import monotonic
from typing import Any

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigSubentry,
)
from homeassistant.const import (
    EVENT_HOMEASSISTANT_STOP,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import (
    CALLBACK_TYPE,
    Event,
    EventStateChangedData,
    HassJob,
    HomeAssistant,
    State,
    callback,
    split_entity_id,
)
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import (
    async_call_later,
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.helpers.start import async_at_started
from homeassistant.util import dt as dt_util

from . import einheiten, gespeichertes
from .auswahl import (
    aktivste,
    beste,
    geraet_von,
    geraete_der_eintraege,
    integrationsname,
    kandidaten,
    mit_titel,
    ohne_profil,
)
from .const import (
    ANLAUF_STANDARD,
    CONF_ABHAENGIG,
    CONF_ANLAUF,
    CONF_ENTITAETEN,
    CONF_LADEZEIT,
    CONF_MELDEZEIT,
    CONF_MODUS,
    CONF_UNVERAENDERT,
    CONF_ZWECK,
    DOMAIN,
    MODUS_LERNEN,
    MODUS_MANUELL,
    PRUEF_BEREICH,
    PRUEF_UNVERAENDERT,
    PRUEF_ZEITFENSTER,
    SUBENTRY_PROFIL,
    ZWECK_ENTITAET,
    ZWECK_GERAET,
    ZWECK_INTEGRATION,
    Betrieb,
    Grund,
    Status,
)
from .ladezeit import Ladezeiten, prozessbeginn
from .lauf import lauf_holen, speicher
from .nacht import Nacht
from .regeln import (
    AUSSETZER_MAX,
    PRUEFZEIT_MAX,
    Ergebnis,
    Regel,
    als_dauer,
    aussetzer_lernen,
    erneuern_tage,
    meldezeit,
    pruefe,
    pruefzeit,
    vermisst,
    zeit_automatisch,
    zusammenfassen,
)
from .verlauf import Verlauf

_LOGGER = logging.getLogger(__name__)

TAKT = timedelta(seconds=10)
WERTE_TAKT = timedelta(minutes=1)  # öfter steht kein neuer Messwert an der Ampel
SPEICHERN_NACH = 10
RUNDE_OHNE_WAHL = 3  # Tage, wenn nur die Prüfzeit gelernt wird
GENUG_AUSSETZER = 3  # darunter sind sie nicht regelmäßig
AUSSETZER_MERKEN = 100
GENUG_AENDERUNGEN = 3  # darunter ändert sich ein Wert nicht regelmäßig
NACHWIRKEN = 0.8  # so viel zählt eine lange Pause in der nächsten Runde noch
ERSTE_WAHL = timedelta(hours=2)  # so lange zählen, bevor zum ersten Mal gewählt wird
ERSTES_LERNEN = timedelta(hours=24)  # einmal Tag und Nacht
UNGEPRUEFT = (Grund.AUSGESCHALTET, Grund.DEAKTIVIERT)  # von Hand abgeschaltet
# Was ein Profil je Entität beobachtet und daraus gelernt hat; so steht es im Speicher
JE_ENTITAET = ("zahlen", "pausen", "aussetzer", "gelernt", "ueblich")

type AusfallwaechterEntry = ConfigEntry[Waechter]


@dataclass
class Ampel:
    """Eine Ampel: Entität, Gerät oder Integration mit ihren Anzeigern."""

    key: str
    sub_id: str
    regel: Regel
    zweck: str
    entitaeten: list[str]
    name: str
    integration: str | None = None
    eintrag_id: str | None = None
    ergebnis: Ergebnis = field(default_factory=lambda: Ergebnis(Status.START))
    melden: CALLBACK_TYPE | None = None
    ladezeit: bool = True
    nacht_bis: datetime | None = None  # zuletzt in der Nachtruhe
    lernt: bool = False  # Prüfzeit für „ändert sich“ selbst bestimmen
    nachsichtig: bool = False  # Meldezeit nach den üblichen Aussetzern verlängern
    abhaengig: list[str] = field(default_factory=list)  # Schlüssel anderer Ampeln
    # Vor der Bestätigung von Hand; danach richten sich Verlauf und Abhängige
    roh: Ergebnis = field(default_factory=lambda: Ergebnis(Status.START))
    # Die Anzeiger und was für sie einspringen könnte, falls das Profil etwas lernt
    beobachtet: set[str] = field(default_factory=set, repr=False)


@dataclass(frozen=True)
class Info:
    """Woher eine Entität stammt, für den Baum der Ladezeiten."""

    name: str
    kennung: str
    integration: str
    domain: str | None
    geraet: str | None


@dataclass
class Stoerung:
    """Eine laufende Auffälligkeit einer Entität."""

    seit: datetime  # wann sie wirklich begann; so steht es an der Ampel
    ausfall: bool = False
    grund: Grund | None = None
    wert: str | None = None  # der aktuelle; None: bei der nächsten Prüfung neu nehmen
    einheit: str = ""  # gehört zu diesem Wert
    folge: bool = False  # gerade ist etwas anderes schuld
    frei_ab: datetime | None = None  # als das behoben war; ab da zählt die Meldezeit
    # Ab da zählt sie im Verlauf: Vorher war etwas anderes schuld oder das Profil aus
    eigen_ab: datetime | None = None

    def wert_merken(self, state: State | None) -> None:
        self.wert = state.state if state else None
        self.einheit = einheiten.einheit(state)


class Phase(StrEnum):
    """Was als Nächstes ansteht."""

    WAHL = "wahl"  # nach 2 Stunden die aktivsten Werte nehmen
    LERNEN = "lernen"  # nach 24 Stunden die Prüfzeit bestimmen
    RUNDE = "runde"  # danach beides alle paar Tage


@dataclass(eq=False)
class Aktivitaet:
    """Was ein Profil beobachtet und gelernt hat. Es gilt nur für dieses Profil."""

    seit: datetime
    regel: Regel
    erneuert: datetime | None = None
    angelernt: datetime | None = None  # zum ersten Mal; ab da wird gemeldet
    zahlen: dict[str, int] = field(default_factory=dict)
    pausen: dict[str, float] = field(default_factory=dict)  # längste, in Sekunden
    # Kurz weg und von selbst wieder da, in Sekunden
    aussetzer: dict[str, list[float]] = field(default_factory=dict)
    # Seit wann gerade eine weg ist, nach monotonic(): Die Uhr kann verstellt werden
    weg_seit: dict[str, float] = field(default_factory=dict)
    # Längste normale Pause, aus der die Prüfzeit entsteht
    gelernt: dict[str, float] = field(default_factory=dict)
    # Längster üblicher Aussetzer; verlängert die Meldezeit
    ueblich: dict[str, float] = field(default_factory=dict)
    # Je beobachtete Entität die Ampeln, für die sie steht oder einspringen könnte
    ampeln: dict[str, list[Ampel]] = field(default_factory=dict)
    lernt: bool = False
    von_hand: bool = False  # neu angestoßen, bis wieder angelernt ist
    phase: Phase = Phase.WAHL

    def zuruecksetzen(self, *, waehlt: bool, von_hand: bool = False) -> None:
        self.von_hand = von_hand
        self.seit = dt_util.utcnow()
        self.erneuert = None
        self.phase = Phase.WAHL if waehlt else Phase.LERNEN
        for merkliste in (*JE_ENTITAET, "weg_seit"):
            getattr(self, merkliste).clear()

    def dauer(self, tage: int) -> timedelta:
        """Wie lange in dieser Phase beobachtet wird."""
        if self.phase is Phase.WAHL:
            return ERSTE_WAHL
        if self.phase is Phase.LERNEN:
            return ERSTES_LERNEN
        return timedelta(days=tage or RUNDE_OHNE_WAHL)


class Waechter:
    """Prüft bei jeder Zustandsänderung und zusätzlich im festen Takt."""

    def __init__(self, hass: HomeAssistant, entry: AusfallwaechterEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.ampeln: dict[str, Ampel] = {}
        self.anlauf = timedelta(seconds=entry.options.get(CONF_ANLAUF, ANLAUF_STANDARD))
        self._speicher = speicher(hass, entry.entry_id)
        self._stoerungen: dict[str, Stoerung] = {}
        # Je Entität mit Grenzwerten: in welcher Einheit sie gemeint sind
        self._einheiten: dict[str, dict[str, Any]] = {}
        self._zuhoerer: list[CALLBACK_TYPE] = []
        self.je_entitaet: dict[str, list[Ampel]] = {}
        self.info: dict[str, Info] = {}
        self.aus: set[str] = set()  # ausgeschaltete Profile
        self.ladezeiten = Ladezeiten(self)
        self.aktivitaet: dict[str, Aktivitaet] = {}  # je Profil mit Erneuerung
        self.verlauf = Verlauf(self)
        self.nacht = Nacht(hass)
        self.bekannt: dict[str, datetime | None] = {}  # Ampel → bis; None: bis behoben
        self._abhaengige: dict[str, list[Ampel]] = {}
        self._geraete: dict[str, set[str]] = {}  # je Eintrag die gesehenen Geräte
        # Integrationen, die keiner überwachen will
        self._ausgeblendet: set[str] = set()
        self._zaehlt_fuer: dict[str, list[Aktivitaet]] = {}
        self._gesamt: list[Callable[[], None]] = []
        self._war_bereit = False
        self._laedt_neu = False
        self._werte_vom = dt_util.utcnow()
        # Überwachte Entität → ihre Kennung, die auch beim Umbenennen gleich bleibt
        self._kennungen: dict[str, str] = {}
        self._stand = entry.subentries, entry.options
        # Welche Fehler schon im Log stehen: wo und welcher Art
        self._im_log: set[tuple[str, type[Exception]]] = set()

    async def async_vorbereiten(self) -> None:
        """Ampeln aus den Profilen aufbauen und den alten Stand laden."""
        daten = await gespeichertes.lesen(
            self.hass, self._speicher, gespeichertes.STAND
        )
        self._umbenannte_nachziehen(daten)
        # Alles in einem Augenblick festhalten: Beim Aufbauen kann sich schon wieder
        # etwas ändern
        self._stand = self.entry.subentries, self.entry.options
        registry = er.async_get(self.hass)
        self._kennungen = {
            entity_id: reg.id
            for sub in self.entry.subentries.values()
            for entity_id in sub.data.get(CONF_ENTITAETEN, [])
            if (reg := registry.async_get(entity_id))
        }
        self.lauf, neu = lauf_holen(self.hass, daten)
        if neu and self.lauf.miterlebt:
            self.lauf.beginn = await self.hass.async_add_executor_job(prozessbeginn)
        await self.ladezeiten.async_laden()
        await self.verlauf.async_laden()
        self.aus = set(daten.get("aus", [])) & self.entry.subentries.keys()
        for key, alt in daten.get("stoerungen", {}).items():
            seit = dt_util.parse_datetime(alt["seit"])
            # Über einen Neustart zählt nur weiter, was schon gemeldet war
            if seit and (alt["ausfall"] or not neu):
                # Bis 0.6.2 standen nur Beginn und Ausfall im Speicher
                frei_ab = alt.get("frei_ab") or ""
                self._stoerungen[key] = Stoerung(
                    seit,
                    alt["ausfall"],
                    folge=alt.get("folge", False),
                    frei_ab=dt_util.parse_datetime(frei_ab),
                    eigen_ab=dt_util.parse_datetime(alt.get("eigen_ab") or frei_ab),
                )

        for sub in self.entry.subentries.values():
            if sub.subentry_type == SUBENTRY_PROFIL:
                await self._aufbauen(sub)
        self._sortieren()
        self._merkliste_laden(daten)
        for ampel in self.ampeln.values():
            for entity_id in ampel.entitaeten:
                self.je_entitaet.setdefault(entity_id, []).append(ampel)
        gueltig = {
            self._schluessel(a, e) for a in self.ampeln.values() for e in a.entitaeten
        }
        self._stoerungen = {k: v for k, v in self._stoerungen.items() if k in gueltig}
        self._einheiten = {
            key: daten["einheiten"][key]
            for a in self.ampeln.values()
            if PRUEF_BEREICH in a.regel.pruefungen
            for key in (self._schluessel(a, e) for e in a.entitaeten)
            if key in daten.get("einheiten", {})
        }
        self._aktivitaet_vorbereiten(daten)
        self._alle_pruefen()
        await self._speicher.async_save(self._daten())

    async def _aufbauen(self, sub: ConfigSubentry) -> None:
        regel = Regel.aus(sub.data)
        registry = er.async_get(self.hass)
        for entity_id in sub.data[CONF_ENTITAETEN]:
            reg = registry.async_get(entity_id)
            eintrag = (
                self.hass.config_entries.async_get_entry(reg.config_entry_id)
                if reg and reg.config_entry_id
                else None
            )
            integration = (
                await integrationsname(self.hass, reg.platform) if reg else None
            )
            kennung, name = reg.id if reg else entity_id, self._name(entity_id, reg)
            zweck = sub.data[CONF_ZWECK]
            geraet = (
                dr.async_get(self.hass).async_get(reg.device_id)
                if reg and reg.device_id
                else None
            )
            if zweck == ZWECK_GERAET and geraet:
                kennung = geraet.id
                name = geraet.name_by_user or geraet.name or name
            elif zweck != ZWECK_ENTITAET and reg and integration:
                # Ohne Gerät dahinter steht der Anzeiger für seine Integration
                zweck = ZWECK_INTEGRATION
                kennung = eintrag.entry_id if eintrag else reg.platform
                name = mit_titel(integration, eintrag.title) if eintrag else integration
            else:
                zweck = ZWECK_ENTITAET
            self.info[entity_id] = Info(
                name=self._name(entity_id, reg),
                kennung=eintrag.entry_id if eintrag else reg.platform if reg else "",
                integration=(
                    mit_titel(integration, eintrag.title) if eintrag else integration
                )
                if integration
                else "",
                domain=reg.platform if reg else None,
                geraet=(geraet.name_by_user or geraet.name) if geraet else None,
            )
            key = f"{sub.subentry_id}-{kennung}"
            if ampel := self.ampeln.get(key):
                ampel.entitaeten.append(entity_id)
                continue
            self.ampeln[key] = Ampel(
                key=key,
                sub_id=sub.subentry_id,
                regel=regel,
                zweck=zweck,
                entitaeten=[entity_id],
                name=name,
                integration=integration,
                eintrag_id=eintrag.entry_id if eintrag else None,
                ladezeit=sub.data.get(CONF_LADEZEIT, True),
                lernt=zeit_automatisch(sub.data),
                nachsichtig=aussetzer_lernen(sub.data),
                abhaengig=list(sub.data.get(CONF_ABHAENGIG, [])),
            )

    def _name(self, entity_id: str, reg: er.RegistryEntry | None) -> str:
        """Name wie in der Oberfläche, auch wenn die Entität noch nicht da ist."""
        if reg:
            if reg.name:
                return reg.name
            eigen = reg.original_name
            geraet = (
                dr.async_get(self.hass).async_get(reg.device_id)
                if reg.has_entity_name and reg.device_id
                else None
            )
            teile = [geraet and (geraet.name_by_user or geraet.name), eigen]
            if name := " ".join(t for t in teile if t):
                return name
        if state := self.hass.states.get(entity_id):
            return state.name
        return split_entity_id(entity_id)[1].replace("_", " ").capitalize()

    @callback
    def async_starten(self) -> None:
        """Beobachtung aufnehmen."""
        # Zuerst zählen: Danach ist eine Ampel vielleicht schon wieder grün
        if self._zaehlt_fuer:
            self._zuhoerer.append(
                async_track_state_change_event(
                    self.hass, list(self._zaehlt_fuer), self._zaehlen
                )
            )
        if self.je_entitaet:
            self._zuhoerer.append(
                async_track_state_change_event(
                    self.hass, list(self.je_entitaet), self._zustand_geaendert
                )
            )
        self._zuhoerer += [
            async_track_time_interval(
                self.hass, self._takt, TAKT, cancel_on_shutdown=True
            ),
            self.hass.bus.async_listen(
                er.EVENT_ENTITY_REGISTRY_UPDATED, self._registry_geaendert
            ),
            self.hass.bus.async_listen(EVENT_HOMEASSISTANT_STOP, self._ha_endet),
            async_at_started(self.hass, self._ha_gestartet),
        ]

    async def async_beenden(self) -> None:
        """Integration wird entladen; Home Assistant läuft weiter."""
        while self._zuhoerer:
            self._zuhoerer.pop()()
        if not self.hass.is_stopping:
            # Zuerst der Verlauf: Merkt er noch, dass die Uhr zurückgestellt wurde,
            # ändert das auch, was hier gespeichert wird
            await self.verlauf.async_sichern()
            await self._speicher.async_save(self._daten(laeuft=False))

    # --- Starten und Beenden -------------------------------------------------

    @callback
    def _ha_gestartet(self, hass: HomeAssistant) -> None:
        if self.lauf.miterlebt and self.lauf.gestartet is None:
            self.lauf.starten(dt_util.utcnow())
        self._alle_pruefen()
        if not self.bereit and (ab := self.lauf.bereit_ab(self.anlauf)):
            # Genau dann prüfen, sonst hängen die Ampeln bis zum nächsten Takt nach. Die
            # Dauer gilt und nicht die Uhrzeit, denn die kann sich noch ändern
            vorbei = HassJob(self._anlauf_vorbei, cancel_on_shutdown=True)
            rest = ab - dt_util.utcnow()
            self._zuhoerer.append(async_call_later(self.hass, rest, vorbei))
        self._gesamt_melden()

    @callback
    def _anlauf_vorbei(self, jetzt: datetime) -> None:
        self.lauf.bereit = True
        self._alle_pruefen()
        self._gesamt_melden()

    async def _ha_endet(self, event: Event) -> None:
        for ampel in self.ampeln.values():
            self._schreiben(ampel)
        with self.fuer_sich("Ladezeiten"):
            self.ladezeiten.abbrechen()
        self._gesamt_melden()
        await self.verlauf.async_sichern()
        await self._speicher.async_save(self._daten(ende=dt_util.utcnow()))

    @property
    def bereit(self) -> bool:
        """Ob die Anlaufzeit nach dem Start vorbei ist."""
        return self.lauf.bereit

    # --- Prüfen --------------------------------------------------------------

    @callback
    def _takt(self, jetzt: datetime) -> None:
        jetzt = dt_util.utcnow()
        if not self._werte_vom <= jetzt < self._werte_vom + WERTE_TAKT:
            # Alle zusammen: Jeder neue Wert schreibt auch die Gesamtampel neu
            self._werte_vom = jetzt
            for stoerung in self._stoerungen.values():
                stoerung.wert = None
        self._alle_pruefen()
        self._erneuern(jetzt)

    @callback
    def _alle_pruefen(self) -> None:
        self._pruefen(list(self.ampeln.values()))

    @callback
    def _zustand_geaendert(self, event: Event[EventStateChangedData]) -> None:
        self._pruefen(self.je_entitaet[event.data["entity_id"]])

    def _uhr_lesen(self, jetzt: datetime) -> None:
        """Vor allem anderen: Wurde sie verstellt, zählt das nicht als vergangen."""
        with self.fuer_sich("Uhr"):
            if not self.bereit:
                self.lauf.anlaufen(jetzt, self.anlauf)
            if self.bereit:
                self.verlauf.wach(jetzt)

    @contextmanager
    def fuer_sich(self, wo: str) -> Iterator[None]:
        """Geht darin etwas schief, läuft alles andere trotzdem weiter.

        Sonst genügte ein einziges seltsames Gerät, und nichts würde mehr gemeldet.
        """
        try:
            yield
        except Exception as fehler:
            self._ins_log(wo, fehler)

    def _ins_log(self, wo: str, fehler: Exception) -> None:
        """Jeden nur einmal bis zum nächsten Laden: Geprüft wird alle zehn Sekunden."""
        if (art := (wo, type(fehler))) not in self._im_log:
            self._im_log.add(art)
            _LOGGER.error(
                "%s: Hier ging etwas schief. Alles andere läuft weiter",
                wo,
                exc_info=fehler,
            )

    @callback
    def _pruefen(self, ampeln: list[Ampel]) -> None:
        # Beim Beenden fallen reihenweise Entitäten weg; das ist kein Ausfall
        if self.hass.is_stopping:
            return
        jetzt = dt_util.utcnow()
        self._uhr_lesen(jetzt)
        bereit = self.bereit
        gemessen = False
        with self.fuer_sich("Ladezeiten"):
            gemessen = self._ladezeit_messen(ampeln, jetzt)
        geaendert = []
        for ampel in self._mit_abhaengigen(ampeln):
            with self.fuer_sich(ampel.name):
                neu = self._stellen(ampel, jetzt, bereit)
                if neu != ampel.ergebnis:
                    ampel.ergebnis = neu
                    geaendert.append(ampel)
        for ampel in geaendert:
            self._schreiben(ampel)
        if geaendert or gemessen or bereit != self._war_bereit:
            self._war_bereit = bereit
            self._gesamt_melden()

    def _stellen(self, ampel: Ampel, jetzt: datetime, bereit: bool) -> Ergebnis:
        """Was die Ampel zeigen soll. Nebenbei wird gelernt und mitgeschrieben."""
        neu = ampel.roh = self._roh(ampel, jetzt, bereit)
        # Gemeldet wird auch dann, wenn nur eins davon nicht geht
        with self.fuer_sich(ampel.name):
            self._fremdes_verwerfen(ampel)
        with self.fuer_sich(ampel.name):
            self.verlauf.notieren(ampel, jetzt)
        with self.fuer_sich(ampel.name):
            neu = self._bestaetigt(ampel, jetzt, bereit)
        if (
            neu.status in (Status.GESTOERT, Status.AUSFALL)
            and neu.grund is not Grund.FEHLER  # das gibt sich beim Lernen nicht
            and self.lernt_noch(ampel.sub_id)
        ):
            neu = replace(neu, status=Status.PAUSE, grund=Grund.LERNT, meldung_ab=None)
        return neu

    def _roh(self, ampel: Ampel, jetzt: datetime, bereit: bool) -> Ergebnis:
        """Stand der Ampel, noch ohne Bestätigung von Hand und ohne das Anlernen."""
        entity_id = None
        try:
            ursache = self._ursache(ampel)
            teile = []
            for entity_id in ampel.entitaeten:
                teile.append(self._entitaet(ampel, entity_id, jetzt, bereit, ursache))
            roh = zusammenfassen(teile)
        except Exception as fehler:
            self._ins_log(f"{ampel.name} ({entity_id})", fehler)
            return self._nicht_pruefbar(ampel, entity_id, jetzt, bereit)
        if ursache and roh.status in (Status.GESTOERT, Status.AUSFALL):
            return replace(
                roh,
                status=Status.PAUSE,
                grund=Grund.FOLGE,
                meldung_ab=None,
                ursache=ursache,
            )
        return roh

    def _nicht_pruefbar(
        self, ampel: Ampel, entity_id: str | None, jetzt: datetime, bereit: bool
    ) -> Ergebnis:
        """Gelb, aber nur diese eine Ampel und nur, bis es wieder geht."""
        if ampel.sub_id in self.aus:
            return Ergebnis(Status.PAUSE, Grund.AUSGESCHALTET, entitaet=entity_id)
        if not bereit:
            return Ergebnis(Status.START, entitaet=entity_id)
        seit = jetzt
        if ampel.roh.grund is Grund.FEHLER and ampel.roh.seit:
            seit = min(ampel.roh.seit, jetzt)
        else:
            # Ob eine Störung von vorher noch andauert, ist jetzt nicht mehr bekannt
            for e in ampel.entitaeten:
                self._vergessen(self._schluessel(ampel, e))
        return Ergebnis(Status.GESTOERT, Grund.FEHLER, seit, entitaet=entity_id)

    def _schreiben(self, ampel: Ampel) -> None:
        """Bei Home Assistant eintragen, sofern es die Entität dort schon gibt."""
        if ampel.melden:
            with self.fuer_sich(ampel.name):
                ampel.melden()

    def _ladezeit_messen(self, ampeln: list[Ampel], jetzt: datetime) -> bool:
        if not self.ladezeiten.misst:
            return False
        for ampel in ampeln:
            for entity_id in ampel.entitaeten:
                self.ladezeiten.erfassen(entity_id, self.hass.states.get(entity_id))
        return self.ladezeiten.pruefen(jetzt)

    def nicht_bewertet(
        self, ampel: Ampel, entity_id: str, beginn: datetime
    ) -> Grund | None:
        """Warum eine Entität bei den Ladezeiten dieses Starts nicht zählt."""
        if ampel.sub_id in self.aus:
            return Grund.AUSGESCHALTET
        if not ampel.ladezeit:
            return Grund.NICHT_BEWERTET
        if self._deaktiviert(entity_id):
            return Grund.DEAKTIVIERT
        if not ampel.regel.fenster(beginn)[0]:
            return Grund.AUSSERHALB
        if self.nacht.ruht(ampel.key, beginn):
            return Grund.GEPLANT_OFFLINE
        return None

    @callback
    def schalten(self, sub_id: str, *, an: bool) -> None:
        """Ein Profil von Hand ein- oder ausschalten."""
        if an:
            self.aus.discard(sub_id)
        else:
            self.aus.add(sub_id)
        self._spaeter_speichern()
        self._alle_pruefen()
        self._gesamt_melden()

    def _schluessel(self, ampel: Ampel, entity_id: str) -> str:
        return f"{ampel.key}|{entity_id}"

    def _entitaet(
        self,
        ampel: Ampel,
        entity_id: str,
        jetzt: datetime,
        bereit: bool,
        ursache: str | None,
    ) -> Ergebnis:
        key = self._schluessel(ampel, entity_id)
        regel = ampel.regel
        state = self.hass.states.get(entity_id)
        offen, beginn = regel.fenster(jetzt)
        nachts = self.nacht.ruht(ampel.key, jetzt)
        if nachts:
            ampel.nacht_bis = jetzt
            regel = replace(regel, pruefungen=regel.pruefungen - {PRUEF_UNVERAENDERT})
        weg = state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN)
        if ruhe := self._ruhe(ampel, entity_id, offen=offen, nachts=nachts, weg=weg):
            self._vergessen(key)
            return Ergebnis(Status.PAUSE, ruhe, entitaet=entity_id)

        grenzen = [beginn, ampel.nacht_bis, self.lauf.bereit_ab(self.anlauf)]
        ab = max((g for g in grenzen if g), default=None)
        if ampel.lernt and not nachts:
            erlaubt = self.pruefzeit(ampel)
            regel = replace(
                regel,
                unveraendert=erlaubt or timedelta(),
                # Noch nichts gelernt, oder die Werte ändern sich von Natur aus kaum
                pruefungen=regel.pruefungen
                if erlaubt
                else regel.pruefungen - {PRUEF_UNVERAENDERT},
            )
        regel = self._grenzen_anpassen(key, regel, None if weg else state)
        befund = pruefe(regel, state, jetzt, ab, **self._seit_wann(state, jetzt))
        if befund.grund is None or befund.pause:
            # Beim Start zeigen manche kurz ihren alten Wert; das ist noch keine
            # Erholung. Erst nach der Anlaufzeit gilt ein Ausfall als beendet.
            if bereit:
                self._vergessen(key)
            if befund.pause:
                return Ergebnis(Status.PAUSE, befund.grund, entitaet=entity_id)
            return Ergebnis(Status.OK)
        if not bereit:
            return Ergebnis(Status.START, entitaet=entity_id)
        if befund.grund is Grund.UNVERAENDERT:
            # Der Wert ist da, steht aber still: auffällig, doch kein Ausfall
            self._vergessen(key)
            return Ergebnis(
                Status.GESTOERT,
                befund.grund,
                befund.seit,
                None,
                state.state if state else None,
                entity_id,
                einheit=einheiten.einheit(state),
            )

        stoerung = self._stoerungen.get(key)
        if stoerung and beginn and stoerung.seit < self.verlauf.heutig(beginn):
            stoerung = None  # stammt aus einem früheren Zeitfenster
        if stoerung is None:
            assert befund.seit is not None
            stoerung = self._stoerungen[key] = Stoerung(
                befund.seit,
                # Eben erst wieder eingeschaltet: Die Zeit davor zählt nicht
                eigen_ab=jetzt if ampel.roh.grund in UNGEPRUEFT else None,
            )
            self._spaeter_speichern()
        elif stoerung.seit > jetzt:  # Uhr wurde ein klein wenig zurückgestellt
            stoerung.seit = jetzt
        if stoerung.folge != bool(ursache):
            # Nur beim Wechsel, sonst liefe die Frist schon seit der Prüfung davor
            stoerung.folge = bool(ursache)
            stoerung.frei_ab = stoerung.eigen_ab = None if ursache else jetzt
            self._spaeter_speichern()
        elif stoerung.frei_ab and stoerung.frei_ab > jetzt:  # wie oben
            stoerung.frei_ab = stoerung.eigen_ab = jetzt
        # Ist die Ursache behoben, bekommt das Gerät noch einmal die volle Meldezeit
        meldung_ab = max(stoerung.seit, stoerung.frei_ab or stoerung.seit)
        meldung_ab += self.meldezeit(ampel)
        ausfall = not ursache and jetzt >= meldung_ab
        if ausfall != stoerung.ausfall:
            stoerung.ausfall = ausfall
            stoerung.wert = None  # die Meldung soll den Wert von jetzt nennen
            self._spaeter_speichern()
        if stoerung.grund != befund.grund or stoerung.wert is None:
            stoerung.grund = befund.grund
            stoerung.wert_merken(state)
        return Ergebnis(
            Status.AUSFALL if ausfall else Status.GESTOERT,
            befund.grund,
            stoerung.seit,
            None if ausfall else meldung_ab,
            stoerung.wert,
            entity_id,
            einheit=stoerung.einheit,
        )

    def _grenzen_anpassen(self, key: str, regel: Regel, state: State | None) -> Regel:
        """Meldet ein Sensor jetzt kW statt W, gelten die Grenzen weiter in W."""
        if state is None or PRUEF_BEREICH not in regel.pruefungen:
            return regel
        alt = self._einheiten.get(key)
        gemeint = einheiten.merken(regel, state, alt)
        if gemeint != alt:
            self._einheiten[key] = gemeint
            self._spaeter_speichern()
        return einheiten.angepasst(regel, state, gemeint["einheit"])

    def _seit_wann(self, state: State | None, jetzt: datetime) -> dict[str, datetime]:
        """Für die Prüfung, falls die Uhr seit der letzten Änderung verstellt wurde."""
        if state is None or not self.lauf.verstellt:
            return {}
        return {
            "geaendert": self.lauf.heutig(state.last_changed, jetzt),
            "still_seit": self.lauf.heutig(state.last_changed, jetzt, still=True),
        }

    def _ruhe(
        self, ampel: Ampel, entity_id: str, *, offen: bool, nachts: bool, weg: bool
    ) -> Grund | None:
        """Warum gerade gar nicht geprüft wird."""
        if ampel.sub_id in self.aus:
            return Grund.AUSGESCHALTET
        if self._deaktiviert(entity_id):
            return Grund.DEAKTIVIERT
        if weg and (nachts or not offen):
            return Grund.GEPLANT_OFFLINE
        return None if offen else Grund.AUSSERHALB

    def _deaktiviert(self, entity_id: str) -> bool:
        """Entität oder ihre Integration wurde mit Absicht abgeschaltet."""
        if (reg := er.async_get(self.hass).async_get(entity_id)) is None:
            return False
        if reg.disabled_by:
            return True
        if not reg.config_entry_id:
            return False
        eintrag = self.hass.config_entries.async_get_entry(reg.config_entry_id)
        return bool(eintrag and eintrag.disabled_by)

    # --- Abhängigkeiten ----------------------------------------------------------

    def _sortieren(self) -> None:
        """Ursachen vor ihre Folgen stellen, damit ein Durchgang genügt."""
        fertig: dict[str, Ampel] = {}

        def rein(key: str, weg: tuple[str, ...]) -> None:
            if key in fertig:
                return
            ampel = self.ampeln[key]
            # Einen Kreis verhindert schon der Dialog; hier würde er alles verstecken
            ampel.abhaengig = [
                k
                for k in ampel.abhaengig
                if k in self.ampeln and k != key and k not in weg
            ]
            for k in ampel.abhaengig:
                rein(k, (*weg, key))
            fertig[key] = ampel

        for key in self.ampeln:
            rein(key, ())
        self.ampeln = fertig
        for ampel in fertig.values():
            for k in ampel.abhaengig:
                self._abhaengige.setdefault(k, []).append(ampel)

    def _mit_abhaengigen(self, ampeln: list[Ampel]) -> list[Ampel]:
        if not self._abhaengige or len(ampeln) == len(self.ampeln):
            return ampeln
        keys: set[str] = set()
        offen = list(ampeln)
        while offen:
            ampel = offen.pop()
            if ampel.key not in keys:
                keys.add(ampel.key)
                offen += self._abhaengige.get(ampel.key, [])
        if len(keys) == len(ampeln):
            return ampeln
        return [a for k, a in self.ampeln.items() if k in keys]

    def _ursache(self, ampel: Ampel) -> str | None:
        """Name dessen, was schuld ist, wenn die Ampel jetzt ausfällt."""
        for key in ampel.abhaengig:
            andere = self.ampeln[key]
            roh = andere.roh
            if roh.grund is Grund.FOLGE:
                return roh.ursache
            if roh.status is Status.AUSFALL or roh.meldung_ab:
                return andere.name
        return None

    def eigen_ab(self, ampel: Ampel) -> datetime | None:
        """Ab wann eine laufende Störung der Ampel selbst zählt; None: von Anfang an."""
        stoerungen = (
            self._stoerungen.get(self._schluessel(ampel, e)) for e in ampel.entitaeten
        )
        return max((s.eigen_ab for s in stoerungen if s and s.eigen_ab), default=None)

    def uhr_verstellt(self, neu: Callable[[datetime], datetime]) -> None:
        """Alles im Verlauf rückt, und was noch läuft, rückt hier mit.

        So bleibt die Meldezeit, wie sie eingestellt ist, und was rot ist, bleibt rot.
        """
        for stoerung in self._stoerungen.values():
            stoerung.seit = neu(stoerung.seit)
            if stoerung.frei_ab:
                stoerung.frei_ab = neu(stoerung.frei_ab)
            if stoerung.eigen_ab:
                stoerung.eigen_ab = neu(stoerung.eigen_ab)
        for aktivitaet in self.aktivitaet.values():
            if aktivitaet.angelernt:
                aktivitaet.angelernt = neu(aktivitaet.angelernt)
        self._spaeter_speichern()

    # --- Nachtruhe -----------------------------------------------------------------

    def ausfall_zu_ende(
        self, ampel: Ampel, ausfall: dict[str, Any], jetzt: datetime
    ) -> None:
        """Aus dem Verlauf: Ein Ausfall ist vorbei oder ging in die Nacht über."""
        if ausfall["grund"] not in (Grund.OFFLINE, Grund.UNBEKANNT, Grund.FEHLT):
            return
        # Für die Nacht zählt, wann das Gerät wirklich wegging, egal wer schuld war
        weg_seit = ausfall.get("seit", ausfall["von"])
        von = dt_util.parse_datetime(weg_seit, raise_on_error=True)
        if ampel.key in self.nacht.grenzen:
            abends = ampel.roh.grund is Grund.GEPLANT_OFFLINE
            morgens = ampel.nacht_bis and von - ampel.nacht_bis < timedelta(minutes=1)
            neu = (abends and self.nacht.nachziehen(ampel.key, von)) or (
                morgens and self.nacht.nachziehen(ampel.key, jetzt)
            )
        else:
            neu = PRUEF_ZEITFENSTER not in ampel.regel.pruefungen and (
                self.nacht.ausfall_war(ampel.key, von, jetzt)
            )
        if neu:
            self._spaeter_speichern()

    @callback
    def nachts_offline(self, ampel: Ampel, *, normal: bool) -> None:
        """Antwort auf die Nachfrage, oder von Hand gesetzt."""
        self.nacht.antwort(ampel.key, normal=normal)
        ampel.nacht_bis = None
        self._spaeter_speichern()
        self._pruefen([ampel])
        self._gesamt_melden()

    @callback
    def nachfragen(self) -> list[dict[str, Any]]:
        """Ampeln, die über Nacht weg waren, für das Board."""
        registry = er.async_get(self.hass)
        erg = []
        for key, frage in self.nacht.fragen.items():
            entity_id = registry.async_get_entity_id("sensor", DOMAIN, key)
            if entity_id:
                erg.append(
                    {
                        "entity_id": entity_id,
                        "name": self.ampeln[key].name,
                        "von": frage["von"],
                        "bis": frage["bis"],
                    }
                )
        return sorted(erg, key=lambda f: f["name"].casefold())

    # --- „Weiß ich schon“ ---------------------------------------------------------

    def _bestaetigt(self, ampel: Ampel, jetzt: datetime, bereit: bool) -> Ergebnis:
        if ampel.key not in self.bekannt:
            return ampel.roh
        bis = self.bekannt[ampel.key]
        erholt = ampel.roh.status is Status.OK and bereit
        if erholt or (bis and jetzt >= bis):
            del self.bekannt[ampel.key]
            self._spaeter_speichern()
            return ampel.roh
        if ampel.roh.status not in (Status.GESTOERT, Status.AUSFALL):
            return ampel.roh
        return replace(
            ampel.roh,
            status=Status.PAUSE,
            grund=Grund.BEKANNT,
            meldung_ab=None,
            bekannt_bis=bis,
        )

    @callback
    def bestaetigen(self, ampel: Ampel, dauer: timedelta | None) -> None:
        """Einen Ausfall als bekannt markieren; ohne Dauer, bis er behoben ist."""
        self.bekannt[ampel.key] = dt_util.utcnow() + dauer if dauer else None
        self._spaeter_speichern()
        self._pruefen([ampel])

    @callback
    def wieder_melden(self, ampel: Ampel) -> None:
        if ampel.key in self.bekannt:
            del self.bekannt[ampel.key]
            self._spaeter_speichern()
            self._pruefen([ampel])

    # --- Neue Geräte ----------------------------------------------------------------

    def _merkliste_laden(self, daten: dict[str, Any]) -> None:
        self.verlauf.aufraeumen()
        self.nacht.laden(daten.get("nacht", {}), set(self.ampeln))
        self.bekannt = {
            k: dt_util.parse_datetime(v) if v else None
            for k, v in daten.get("bekannt", {}).items()
            if k in self.ampeln
        }
        self._geraete = {k: set(v) for k, v in daten.get("geraete", {}).items()}
        self._ausgeblendet = set(daten.get("ausgeblendet", ()))
        # Was beim Anlegen des Profils schon da war, wurde mit Absicht (ab)gewählt
        for eintrag_id, geraete in geraete_der_eintraege(
            self.hass, self._eintraege().keys() - self._geraete.keys()
        ).items():
            self._geraete[eintrag_id] = set(geraete)

    def _eintraege(self) -> dict[str, Ampel]:
        """Integrationseinträge, die als Ganzes oder je Gerät überwacht werden."""
        return {
            a.eintrag_id: a
            for a in self.ampeln.values()
            if a.eintrag_id and a.zweck != ZWECK_ENTITAET
        }

    @callback
    def neue_geraete(self) -> list[dict[str, str]]:
        """Geräte überwachter Integrationen, die in keinem Profil stecken."""
        erg = []
        eintraege = self._eintraege()
        registry = dr.async_get(self.hass)
        for eintrag_id, geraete in geraete_der_eintraege(self.hass, eintraege).items():
            ampel = eintraege[eintrag_id]
            for geraet_id, regs in geraete.items():
                if geraet_id in self._geraete.get(eintrag_id, ()) or any(
                    r.entity_id in self.je_entitaet for r in regs
                ):
                    continue
                if geraet := registry.async_get(geraet_id):
                    erg.append(
                        {
                            "geraet": geraet_id,
                            "name": geraet.name_by_user or geraet.name or geraet_id,
                            "integration": ampel.integration or "",
                            "profil": self.entry.subentries[ampel.sub_id].title,
                        }
                    )
        return sorted(erg, key=lambda g: g["name"].casefold())

    @callback
    def geraet_erledigen(self, geraet_id: str, *, aufnehmen: bool) -> bool:
        """Ein neues Gerät ins Profil seiner Integration nehmen oder ausblenden."""
        eintraege = self._eintraege()
        for eintrag_id, geraete in geraete_der_eintraege(self.hass, eintraege).items():
            if geraet_id not in geraete:
                continue
            self._geraete.setdefault(eintrag_id, set()).add(geraet_id)
            self._spaeter_speichern()
            if aufnehmen:
                sub = self.entry.subentries[eintraege[eintrag_id].sub_id]
                dazu = beste(self.hass, geraete[geraet_id], sub.data[CONF_ZWECK])
                liste = list(dict.fromkeys([*sub.data[CONF_ENTITAETEN], *dazu]))
                self.hass.config_entries.async_update_subentry(
                    self.entry, sub, data={**sub.data, CONF_ENTITAETEN: liste}
                )
            return True
        return False

    async def ohne_profil(self) -> list[dict[str, Any]]:
        """Integrationen, die in keinem Profil stecken und deshalb nichts lernen."""
        return [
            {**i, "ausgeblendet": i["domain"] in self._ausgeblendet}
            for i in await ohne_profil(self.hass, self.je_entitaet)
        ]

    @callback
    def ausblenden(self, domain: str, *, ja: bool) -> None:
        """Eine Integration ohne Profil nicht mehr hervorheben, oder doch wieder."""
        if ja:
            self._ausgeblendet.add(domain)
        else:
            self._ausgeblendet.discard(domain)
        self._spaeter_speichern()

    # --- Merken --------------------------------------------------------------

    def _vergessen(self, key: str) -> None:
        if self._stoerungen.pop(key, None):
            self._spaeter_speichern()

    def _spaeter_speichern(self) -> None:
        self._speicher.async_delay_save(self._daten, SPEICHERN_NACH)

    def _daten(
        self, laeuft: bool = True, ende: datetime | None = None
    ) -> dict[str, Any]:
        return {
            "laeuft": laeuft and ende is None,
            "ende": ende.isoformat() if ende else None,
            "aus": sorted(self.aus),
            "kennungen": self._kennungen,
            "bekannt": {k: b.isoformat() if b else "" for k, b in self.bekannt.items()},
            "geraete": {k: sorted(v) for k, v in self._geraete.items()},
            "ausgeblendet": sorted(self._ausgeblendet),
            "einheiten": self._einheiten,
            "nacht": self.nacht.daten(),
            "aktivitaet": {
                sub_id: {
                    "seit": a.seit.isoformat(),
                    "erneuert": a.erneuert.isoformat() if a.erneuert else None,
                    "angelernt": a.angelernt.isoformat() if a.angelernt else None,
                    **{feld: getattr(a, feld) for feld in JE_ENTITAET},
                    "lernt": a.lernt,
                    "phase": a.phase,
                    "von_hand": a.von_hand,
                }
                for sub_id, a in self.aktivitaet.items()
            },
            "stoerungen": {
                key: {
                    "seit": s.seit.isoformat(),
                    "ausfall": s.ausfall,
                    "folge": s.folge,
                    "frei_ab": s.frei_ab.isoformat() if s.frei_ab else None,
                    # Meist ist es derselbe Zeitpunkt, dann genügt der eine
                    **(
                        {"eigen_ab": s.eigen_ab.isoformat()}
                        if s.eigen_ab and s.eigen_ab != s.frei_ab
                        else {}
                    ),
                }
                for key, s in self._stoerungen.items()
            },
        }

    # --- Die aktivsten Werte ---------------------------------------------------

    def pruefzeit(self, ampel: Ampel) -> timedelta | None:
        """Wie lange die Werte dieser Ampel stillstehen dürfen; None: unbekannt."""
        aktivitaet = self.aktivitaet.get(ampel.sub_id)
        gelernt = aktivitaet.gelernt if aktivitaet else {}
        return pruefzeit(gelernt[e] for e in ampel.entitaeten if e in gelernt)

    def lernt_noch(self, sub_id: str) -> bool:
        """Bis das Profil angelernt ist, wird kein Ausfall gemeldet."""
        aktivitaet = self.aktivitaet.get(sub_id)
        return aktivitaet is not None and aktivitaet.phase is not Phase.RUNDE

    def betrieb(self, sub_id: str) -> Betrieb:
        """Der Zustand eines Profils in einem Wort."""
        if sub_id in self.aus:
            return Betrieb.AUS
        if (aktivitaet := self.aktivitaet.get(sub_id)) is None:
            return Betrieb.MANUELL  # auch, wenn alles Lernen einzeln abgewählt ist
        if aktivitaet.von_hand:
            return Betrieb.LERNT_NEU
        return {
            Phase.WAHL: Betrieb.SUCHT,
            Phase.LERNEN: Betrieb.LERNT,
            Phase.RUNDE: Betrieb.AUTO,
        }[aktivitaet.phase]

    @callback
    def modus_setzen(self, sub_id: str, modus: str) -> None:
        """Zwischen Lernen und Manuell umschalten.

        Beim Wechsel auf manuell bleiben die gelernten Zeiten als feste Werte stehen,
        sonst gäbe es sofort wieder die Fehlalarme von vorher. Ist noch nichts gelernt,
        gilt für den Stillstand die längste mögliche Zeit und nicht die Vorgabe.
        """
        sub = self.entry.subentries[sub_id]
        if modus == sub.data.get(CONF_MODUS, MODUS_LERNEN):
            return
        neu = {**sub.data, CONF_MODUS: modus}
        if modus == MODUS_MANUELL:
            if zeit_automatisch(sub.data):
                neu[CONF_UNVERAENDERT] = als_dauer(timedelta(seconds=PRUEFZEIT_MAX))
            neu |= {k: als_dauer(z) for k, z in self.gelernte_zeiten(sub_id).items()}
        self.hass.config_entries.async_update_subentry(self.entry, sub, data=neu)

    def gelernte_zeiten(self, sub_id: str) -> dict[str, timedelta]:
        """Was das Profil gerade gelernt hat, zusammengefasst über seine Ampeln."""
        ampeln = [a for a in self.ampeln.values() if a.sub_id == sub_id]
        erg = {}
        if any(self.meldezeit(a) != a.regel.meldezeit for a in ampeln):
            erg[CONF_MELDEZEIT] = max(self.meldezeit(a) for a in ampeln)
        if zeiten := [z for a in ampeln if a.lernt and (z := self.pruefzeit(a))]:
            erg[CONF_UNVERAENDERT] = max(zeiten)
        return erg

    @callback
    def neu_anlernen(self, sub_id: str) -> bool:
        """Alles Gelernte des Profils vergessen und von vorn beobachten."""
        if (aktivitaet := self.aktivitaet.get(sub_id)) is None:
            return False
        aktivitaet.zuruecksetzen(
            waehlt=bool(erneuern_tage(self.entry.subentries[sub_id].data)),
            von_hand=True,
        )
        self._spaeter_speichern()
        self._alle_pruefen()
        self._neu_schreiben(sub_id)
        self._gesamt_melden()
        return True

    def _aktivitaet_vorbereiten(self, daten: dict[str, Any]) -> None:
        gespeichert = daten.get("aktivitaet", {})
        for sub in self.entry.subentries.values():
            if sub.subentry_type != SUBENTRY_PROFIL:
                continue
            waehlt = erneuern_tage(sub.data)
            lernt = zeit_automatisch(sub.data) or aussetzer_lernen(sub.data)
            if not waehlt and not lernt:
                continue
            alt = gespeichert.get(sub.subentry_id, {})
            aktivitaet = self.aktivitaet[sub.subentry_id] = Aktivitaet(
                regel=Regel.aus(sub.data),
                seit=dt_util.parse_datetime(alt.get("seit") or "") or dt_util.utcnow(),
                erneuert=dt_util.parse_datetime(alt.get("erneuert") or ""),
                angelernt=dt_util.parse_datetime(alt.get("angelernt") or ""),
                lernt=lernt,
                von_hand=alt.get("von_hand", False),
                phase=Phase(
                    alt.get("phase")
                    or (Phase.RUNDE if alt.get("erneuert") else Phase.WAHL)
                ),
            )
            if lernt and not alt.get("lernt"):
                # Gerade erst eingeschaltet: ganz von vorn beobachten
                alt = {}
                aktivitaet.zuruecksetzen(waehlt=bool(waehlt))
            elif aktivitaet.phase is Phase.RUNDE:
                # Bis 0.6.8 galt das Gelernte für alle Profile gemeinsam
                bisher = {"gelernt": "gelernt", "ueblich": "aussetzer"}
                alt = {k: daten.get(v, {}) for k, v in bisher.items()} | alt
            beobachtet = set(sub.data[CONF_ENTITAETEN]) if lernt else set()
            if waehlt:
                beobachtet |= kandidaten(self.hass, sub.data[CONF_ENTITAETEN])
            for feld in JE_ENTITAET:
                werte = alt.get(feld, {}).items()
                getattr(aktivitaet, feld).update(
                    (e, wert) for e, wert in werte if e in beobachtet
                )
            self._ampeln_zuordnen(sub, aktivitaet, beobachtet)
            for entity_id in beobachtet:
                self._zaehlt_fuer.setdefault(entity_id, []).append(aktivitaet)

    def _ampeln_zuordnen(
        self, sub: ConfigSubentry, aktivitaet: Aktivitaet, beobachtet: set[str]
    ) -> None:
        """Was nur einspringen könnte, gehört zu den Ampeln seines Geräts."""
        geraet = geraet_von(self.hass, beobachtet.union(sub.data[CONF_ENTITAETEN]))
        anzeiger: dict[str, list[Ampel]] = {}
        am_geraet: dict[str | None, list[Ampel]] = {}
        for ampel in self.ampeln.values():
            if ampel.sub_id == sub.subentry_id:
                anzeiger |= {e: [ampel] for e in ampel.entitaeten}
                for g in {geraet[e] for e in ampel.entitaeten if e in geraet}:
                    am_geraet.setdefault(g, []).append(ampel)
        for entity_id in beobachtet:
            ersatz = am_geraet.get(geraet.get(entity_id), [])
            aktivitaet.ampeln[entity_id] = anzeiger.get(entity_id, ersatz)
            for ampel in aktivitaet.ampeln[entity_id]:
                ampel.beobachtet.add(entity_id)

    @callback
    def _zaehlen(self, event: Event[EventStateChangedData]) -> None:
        self._uhr_lesen(dt_util.utcnow())
        alt, neu = event.data["old_state"], event.data["new_state"]
        self._aussetzer_merken(event.data["entity_id"], alt, neu)
        # Ausfall und Wiederkehr sind keine Aktivität
        if any(
            s is None or s.state in (STATE_UNAVAILABLE, STATE_UNKNOWN)
            for s in (alt, neu)
        ):
            return
        if alt and neu and alt.state != neu.state:
            entity_id = event.data["entity_id"]
            for aktivitaet in self._zaehlt_fuer[entity_id]:
                zahl = aktivitaet.zahlen.get(entity_id, 0)
                aktivitaet.zahlen[entity_id] = zahl + 1
                self._pause_merken(aktivitaet, entity_id, alt, neu)

    def _aussetzer_merken(
        self, entity_id: str, alt: State | None, neu: State | None
    ) -> None:
        for aktivitaet in self._zaehlt_fuer[entity_id]:
            ist_weg = vermisst(aktivitaet.regel, neu)
            if ist_weg == vermisst(aktivitaet.regel, alt):
                continue
            if ist_weg and self.bereit:  # beim Start ist nichts zu lernen
                aktivitaet.weg_seit[entity_id] = monotonic()
            elif entity_id in aktivitaet.weg_seit:
                dauer = monotonic() - aktivitaet.weg_seit.pop(entity_id)
                eigener = self._selbst_schuld(aktivitaet, entity_id)
                if eigener and dauer <= AUSSETZER_MAX:
                    liste = aktivitaet.aussetzer.setdefault(entity_id, [])
                    liste.append(dauer)
                    del liste[:-AUSSETZER_MERKEN]

    def _selbst_schuld(self, aktivitaet: Aktivitaet, entity_id: str) -> bool:
        """Ob die Ampel einen Aussetzer jetzt melden würde. Sonst lehrt er nichts.

        Vielleicht ist etwas anderes schuld, oder es wird gerade gar nicht geprüft.
        """
        jetzt = dt_util.utcnow()
        return not any(
            self._ursache(a)
            or self._ruhe(
                a,
                entity_id,
                offen=a.regel.fenster(jetzt)[0],
                nachts=self.nacht.ruht(a.key, jetzt),
                weg=True,
            )
            for a in aktivitaet.ampeln[entity_id]
        )

    def _fremdes_verwerfen(self, ampel: Ampel) -> None:
        """Ein laufender Aussetzer lehrt nichts mehr, wenn eine Ursache dazukommt.

        Ist sie behoben, braucht das Gerät oft noch eine Weile. Dann sähe es so aus, als
        wäre es die ganze Zeit von selbst weg gewesen. Genauso ist es mit der Nacht.
        """
        if aktivitaet := self.aktivitaet.get(ampel.sub_id):
            for entity_id in aktivitaet.weg_seit.keys() & ampel.beobachtet:
                if not self._selbst_schuld(aktivitaet, entity_id):
                    del aktivitaet.weg_seit[entity_id]

    def meldezeit(self, ampel: Ampel) -> timedelta:
        """Eingestellt, oder länger, wenn das Gerät regelmäßig kurz aussetzt."""
        aktivitaet = self.aktivitaet.get(ampel.sub_id)
        ueblich = aktivitaet.ueblich if aktivitaet and ampel.nachsichtig else {}
        return meldezeit(
            ampel.regel.meldezeit,
            (ueblich[e] for e in ampel.entitaeten if e in ueblich),
        )

    def _neu_schreiben(self, sub_id: str) -> None:
        """Die Prüfzeit steht als Attribut an den Ampeln des Profils."""
        for ampel in self.ampeln.values():
            if ampel.sub_id == sub_id:
                self._schreiben(ampel)

    def _pause_merken(
        self, aktivitaet: Aktivitaet, entity_id: str, alt: State, neu: State
    ) -> None:
        """Wie lange der alte Wert stand. Außerhalb des Zeitfensters zählt nichts."""
        pause = self._pause(aktivitaet, alt.last_changed, neu.last_changed)
        if pause is None:
            return
        aktivitaet.pausen[entity_id] = max(aktivitaet.pausen.get(entity_id, 0), pause)
        if pause > aktivitaet.gelernt.get(entity_id, pause):
            # Er bewegt sich von selbst wieder: So eine Pause ist also normal
            aktivitaet.gelernt[entity_id] = pause
            self._spaeter_speichern()
            for ampel in self.je_entitaet.get(entity_id, []):
                self._neu_schreiben(ampel.sub_id)

    def _pause(
        self, aktivitaet: Aktivitaet, von: datetime, bis: datetime
    ) -> float | None:
        von = self.lauf.heutig(von, bis, still=True)
        offen, beginn = aktivitaet.regel.fenster(bis)
        if not offen:
            return None
        return max((bis - max(von, beginn or von)).total_seconds(), 0)

    def _lernen(
        self, aktivitaet: Aktivitaet, gestoert: set[str], jetzt: datetime
    ) -> None:
        """Aus der Beobachtung übernehmen, was für jede Entität normal ist.

        Immer beides, auch wenn nur eins davon eingeschaltet ist und gilt. Schaltet
        jemand das andere dazu, ist es schon da, und niemand muss neu anlernen.
        """
        for entity_id in aktivitaet.ampeln:
            liste = aktivitaet.aussetzer.get(entity_id, [])
            if len(liste) >= GENUG_AUSSETZER:
                aktivitaet.ueblich[entity_id] = max(liste)
            elif entity_id not in aktivitaet.weg_seit:
                # Läuft wieder ruhig: zurück zur eingestellten Meldezeit
                aktivitaet.ueblich.pop(entity_id, None)
        for entity_id, zahl in aktivitaet.zahlen.items():
            state = self.hass.states.get(entity_id)
            if zahl < GENUG_AENDERUNGEN or state is None or entity_id in gestoert:
                continue
            # Auch die laufende Pause zählt mit. Frühere lange klingen langsam ab, sonst
            # wäre nach ein paar lebhaften Tagen das nächste ruhige Wochenende auffällig
            aktivitaet.gelernt[entity_id] = max(
                aktivitaet.pausen.get(entity_id, 0),
                self._pause(aktivitaet, state.last_changed, jetzt) or 0,
                aktivitaet.gelernt.get(entity_id, 0) * NACHWIRKEN,
            )

    def _auffaellig(self, sub_id: str) -> set[str]:
        """Entitäten, an denen dieses Profil gerade etwas auszusetzen hat."""
        still = {
            e
            for a in self.ampeln.values()
            if a.sub_id == sub_id and a.roh.grund in (Grund.UNVERAENDERT, Grund.FEHLER)
            for e in a.entitaeten
        }
        eigene = (k for k in self._stoerungen if k.startswith(f"{sub_id}-"))
        return still | {k.rpartition("|")[2] for k in eigene}

    @callback
    def _erneuern(self, jetzt: datetime) -> None:
        """Fällige Profile auf ihre aktivsten Werte umstellen."""
        if not self.bereit or self._laedt_neu or self.hass.is_stopping:
            return
        listen: dict[str, list[str]] = {}
        for sub_id, aktivitaet in self.aktivitaet.items():
            if sub := self.entry.subentries.get(sub_id):
                with self.fuer_sich(f"Profil {sub.title}"):
                    neu = self._profil_erneuern(sub, aktivitaet, jetzt)
                    if neu is not None:
                        listen[sub_id] = neu
        if listen:
            # Alle auf einmal, damit die Ampeln nur einmal kurz weg sind
            self._laedt_neu = True
            self._listen_setzen(listen)
            self.hass.config_entries.async_schedule_reload(self.entry.entry_id)

    def _profil_erneuern(
        self, sub: ConfigSubentry, aktivitaet: Aktivitaet, jetzt: datetime
    ) -> list[str] | None:
        """Der nächste Schritt, falls er fällig ist. Zurück kommt eine neue Liste."""
        waehlt = erneuern_tage(sub.data)
        # Falls die Uhr zurückgestellt wurde
        aktivitaet.seit = min(aktivitaet.seit, jetzt)
        if jetzt < aktivitaet.seit + aktivitaet.dauer(waehlt):
            return None
        # Klappt etwas davon nicht, geht es trotzdem weiter. Sonst bliebe das Profil
        # beim Anlernen stehen und würde nie etwas melden
        wo = f"Profil {sub.title}"
        gestoert: set[str] = set()
        with self.fuer_sich(wo):
            # Was gerade auffällt, taugt nicht als Vorbild und bleibt, wie es ist
            gestoert = self._auffaellig(sub.subentry_id)
        bisher = neu = sub.data[CONF_ENTITAETEN]
        if waehlt:
            with self.fuer_sich(wo):
                neu = aktivste(self.hass, bisher, aktivitaet.zahlen, gestoert)
        if aktivitaet.phase is Phase.WAHL and aktivitaet.lernt:
            # Weiterzählen: Für die Prüfzeit braucht es einmal Tag und Nacht
            aktivitaet.phase = Phase.LERNEN
        else:
            if aktivitaet.lernt:
                with self.fuer_sich(wo):
                    self._lernen(aktivitaet, gestoert, jetzt)
            angelernt = aktivitaet.phase is not Phase.RUNDE
            aktivitaet.phase = Phase.RUNDE
            aktivitaet.von_hand = False
            aktivitaet.seit = jetzt
            aktivitaet.zahlen.clear()
            aktivitaet.pausen.clear()
            aktivitaet.aussetzer.clear()
            if angelernt:
                aktivitaet.angelernt = aktivitaet.angelernt or jetzt
                # Der Verlauf zählt genau ab hier, nicht erst ab dem nächsten Takt
                for ampel in self.ampeln.values():
                    if ampel.sub_id == sub.subentry_id:
                        with self.fuer_sich(ampel.name):
                            self.verlauf.notieren(ampel, jetzt)
        aktivitaet.erneuert = jetzt
        self._neu_schreiben(sub.subentry_id)
        self._spaeter_speichern()
        self._gesamt_melden()
        return neu if neu != bisher else None

    @callback
    def _listen_setzen(self, listen: dict[str, list[str]]) -> None:
        for sub_id, liste in listen.items():
            sub = self.entry.subentries[sub_id]
            self.hass.config_entries.async_update_subentry(
                self.entry, sub, data={**sub.data, CONF_ENTITAETEN: liste}
            )

    # --- Umbenannt, gelöscht, neu -------------------------------------------

    @callback
    def _registry_geaendert(
        self, event: Event[er.EventEntityRegistryUpdatedData]
    ) -> None:
        daten = event.data
        alt = daten.get("old_entity_id", daten["entity_id"])
        if self._laedt_neu or self.hass.is_stopping or alt not in self.je_entitaet:
            return
        if daten["action"] == "update" and not daten["changes"].keys() & {
            "config_entry_id",
            "device_id",
            "entity_id",
            "name",
            "platform",
        }:
            self._pruefen(self.je_entitaet[alt])
            return
        self.neu_laden()

    @callback
    def _umbenannte_nachziehen(self, daten: dict[str, Any]) -> None:
        """Neue Namen in die Profile und in alles Gemerkte übernehmen.

        Verglichen wird bei jedem Laden über die Kennung. So geht nichts verloren, wenn
        viele Entitäten zugleich anders heißen oder die Integration gerade aus war.
        """
        registry = er.async_get(self.hass)
        namen = {
            alt: reg.entity_id
            for alt, kennung in daten.get("kennungen", {}).items()
            if (reg := registry.entities.get_entry(kennung)) and reg.entity_id != alt
        }
        if not namen:
            return
        listen = {}
        for sub in self.entry.subentries.values():
            liste = sub.data.get(CONF_ENTITAETEN, [])
            if namen.keys() & set(liste):
                listen[sub.subentry_id] = list(
                    dict.fromkeys(namen.get(e, e) for e in liste)
                )
        self._listen_setzen(listen)

        def neu(alt: dict[str, Any], feld: str) -> dict[str, Any]:
            return {namen.get(e, e): wert for e, wert in alt.get(feld, {}).items()}

        for feld in ("gelernt", "aussetzer"):
            daten[feld] = neu(daten, feld)
        for aktivitaet in daten.get("aktivitaet", {}).values():
            for feld in aktivitaet.keys() & set(JE_ENTITAET):
                aktivitaet[feld] = neu(aktivitaet, feld)
        for feld in ("stoerungen", "einheiten"):
            je_ampel = {}
            for key, wert in daten.get(feld, {}).items():
                ampel, _, entity_id = key.rpartition("|")
                je_ampel[f"{ampel}|{namen.get(entity_id, entity_id)}"] = wert
            daten[feld] = je_ampel

    @property
    def veraltet(self) -> bool:
        """Ob sich während des Ladens etwas geändert hat; da hört noch keiner zu."""
        entities = er.async_get(self.hass).entities
        return self._stand != (self.entry.subentries, self.entry.options) or any(
            (reg := entities.get_entry(kennung)) is None or reg.entity_id != entity_id
            for entity_id, kennung in self._kennungen.items()
        )

    @callback
    def neu_laden(self) -> None:
        """Nur einmal, auch wenn sich mehrere Profile auf einen Schlag ändern."""
        if not self._laedt_neu:
            self._laedt_neu = True
            self.hass.config_entries.async_schedule_reload(self.entry.entry_id)

    # --- Für die Gesamtanzeigen ---------------------------------------------

    @callback
    def _gesamt_melden(self) -> None:
        for zuhoerer in self._gesamt:
            with self.fuer_sich("Gesamtanzeigen"):
                zuhoerer()

    @callback
    def zuhoeren(self, rueckruf: Callable[[], None]) -> CALLBACK_TYPE:
        self._gesamt.append(rueckruf)
        return lambda: self._gesamt.remove(rueckruf)
