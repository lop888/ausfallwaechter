"""Der Wächter: nimmt jede Änderung entgegen, lässt prüfen und stellt die Ampeln.

Er verbindet die anderen Teile. Jeder merkt sich selbst, was zu seinem Thema gehört. Die
übrigen fragen ihn danach und ändern daran nichts.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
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
)
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import (
    async_call_later,
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.helpers.start import async_at_started
from homeassistant.util import dt as dt_util

from . import einheiten, gespeichertes
from .abhaengigkeiten import Abhaengigkeiten
from .ampel import Ampel
from .bestaetigung import Bestaetigungen
from .const import (
    ANLAUF_STANDARD,
    CONF_ANLAUF,
    PRUEF_BEREICH,
    PRUEF_UNVERAENDERT,
    SUBENTRY_PROFIL,
    Grund,
    Status,
)
from .geraeteverwaltung import Geraeteverwaltung
from .ladezeit import Ladezeiten, prozessbeginn
from .lauf import lauf_holen, speicher
from .lernen import Lernen
from .nacht import Nacht
from .regeln import Ergebnis, Regel, pruefe, zusammenfassen
from .stoerungen import Stoerungen
from .verlauf import Verlauf

_LOGGER = logging.getLogger(__name__)

TAKT = timedelta(seconds=10)
SPEICHERN_NACH = 10

type AusfallwaechterEntry = ConfigEntry[Waechter]


class Waechter:
    """Prüft bei jeder Zustandsänderung und zusätzlich im festen Takt."""

    def __init__(self, hass: HomeAssistant, entry: AusfallwaechterEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.ampeln: dict[str, Ampel] = {}
        self.je_entitaet: dict[str, list[Ampel]] = {}
        self.aus: set[str] = set()  # ausgeschaltete Profile
        self.anlauf = timedelta(seconds=entry.options.get(CONF_ANLAUF, ANLAUF_STANDARD))
        self.abhaengigkeiten = Abhaengigkeiten(self)
        self.bestaetigungen = Bestaetigungen(self)
        self.geraete = Geraeteverwaltung(self)
        self.ladezeiten = Ladezeiten(self)
        self.lernen = Lernen(self)
        self.nacht = Nacht(self)
        self.stoerungen = Stoerungen(self)
        self.verlauf = Verlauf(self)
        self._speicher = speicher(hass, entry.entry_id)
        # Je Entität mit Grenzwerten: in welcher Einheit sie gemeint sind
        self._einheiten: dict[str, dict[str, Any]] = {}
        self._zuhoerer: list[CALLBACK_TYPE] = []
        self._gesamt: list[Callable[[], None]] = []
        self._war_bereit = False
        self._wartet = False  # ob eine Sicherung schon ansteht
        self._laedt_neu = False
        # Welche Fehler schon im Log stehen: wo und welcher Art
        self._im_log: set[tuple[str, type[Exception]]] = set()

    async def async_vorbereiten(self) -> None:
        """Ampeln aus den Profilen aufbauen und den alten Stand laden."""
        daten = await gespeichertes.lesen(
            self.hass, self._speicher, gespeichertes.STAND
        )
        self.geraete.umbenannte_nachziehen(daten)
        self.geraete.festhalten()
        self.lauf, neu = lauf_holen(self.hass, daten)
        if neu and self.lauf.miterlebt:
            self.lauf.beginn = await self.hass.async_add_executor_job(prozessbeginn)
        await self.ladezeiten.async_laden()
        await self.verlauf.async_laden()
        self.aus = set(daten.get("aus", [])) & self.entry.subentries.keys()

        for sub in self.entry.subentries.values():
            if sub.subentry_type == SUBENTRY_PROFIL:
                self.ampeln |= await self.geraete.aufbauen(sub)
        self.ampeln = self.abhaengigkeiten.sortieren(self.ampeln)
        for ampel in self.ampeln.values():
            for entity_id in ampel.entitaeten:
                self.je_entitaet.setdefault(entity_id, []).append(ampel)

        # Zuerst die Störungen: Daran berichtigt der Verlauf, was noch läuft
        gueltig = {a.schluessel(e) for a in self.ampeln.values() for e in a.entitaeten}
        self.stoerungen.laden(daten.get("stoerungen", {}), gueltig, neu=neu)
        self.verlauf.aufraeumen()
        self.nacht.laden(daten.get("nacht", {}), set(self.ampeln))
        self.bestaetigungen.laden(daten.get("bekannt", {}), self.ampeln)
        self.geraete.laden(daten)
        self._einheiten = {
            key: daten["einheiten"][key]
            for a in self.ampeln.values()
            if PRUEF_BEREICH in a.regel.pruefungen
            for key in (a.schluessel(e) for e in a.entitaeten)
            if key in daten.get("einheiten", {})
        }
        self.lernen.laden(daten)
        self.alle_pruefen()
        await self._speicher.async_save(self._daten())

    @callback
    def async_starten(self) -> None:
        """Beobachtung aufnehmen."""
        # Zuerst zählen: Danach ist eine Ampel vielleicht schon wieder grün
        if self.lernen.zaehlt_fuer:
            self._zuhoerer.append(
                async_track_state_change_event(
                    self.hass, list(self.lernen.zaehlt_fuer), self.lernen.zaehlen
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
            self.hass.bus.async_listen(EVENT_HOMEASSISTANT_STOP, self.async_ha_endet),
            async_at_started(self.hass, self._ha_gestartet),
        ]

    async def async_beenden(self) -> None:
        """Integration wird entladen; Home Assistant läuft weiter."""
        while self._zuhoerer:
            self._zuhoerer.pop()()
        if self.hass.is_stopping:
            await self._speicher.async_save(self._daten(ende=dt_util.utcnow()))
        else:
            # Zuerst der Verlauf: Merkt er noch, dass die Uhr zurückgestellt wurde,
            # ändert das auch, was hier gespeichert wird
            await self.verlauf.async_sichern()
            await self._speicher.async_save(self._daten(laeuft=False))

    # --- Starten und Beenden -------------------------------------------------

    @callback
    def _ha_gestartet(self, hass: HomeAssistant) -> None:
        if self.lauf.miterlebt and self.lauf.gestartet is None:
            self.lauf.starten(dt_util.utcnow())
        self.alle_pruefen()
        if not self.bereit and (ab := self.lauf.bereit_ab(self.anlauf)):
            # Genau dann prüfen, sonst hängen die Ampeln bis zum nächsten Takt nach. Die
            # Dauer gilt und nicht die Uhrzeit, denn die kann sich noch ändern
            vorbei = HassJob(self._anlauf_vorbei, cancel_on_shutdown=True)
            rest = ab - dt_util.utcnow()
            self._zuhoerer.append(async_call_later(self.hass, rest, vorbei))
        self.gesamt_melden()

    @callback
    def _anlauf_vorbei(self, jetzt: datetime) -> None:
        self.lauf.bereit = True
        self.alle_pruefen()
        self.gesamt_melden()

    async def async_ha_endet(self, event: Event | None = None) -> None:
        for ampel in self.ampeln.values():
            self.schreiben(ampel)
        with self.fuer_sich("Ladezeiten"):
            self.ladezeiten.abbrechen()
        self.gesamt_melden()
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
        with self.fuer_sich("Messwerte"):
            self.stoerungen.werte_nachfuehren(jetzt)
        self.alle_pruefen()
        with self.fuer_sich("Lernen"):
            self._erneuern(jetzt)

    @callback
    def alle_pruefen(self) -> None:
        self.pruefen(list(self.ampeln.values()))

    @callback
    def _zustand_geaendert(self, event: Event[EventStateChangedData]) -> None:
        self.pruefen(self.je_entitaet[event.data["entity_id"]])

    def uhr_lesen(self, jetzt: datetime) -> None:
        """Vor allem anderen: Wurde sie verstellt, zählt das nicht als vergangen."""
        with self.fuer_sich("Uhr"):
            if not self.bereit:
                self.lauf.anlaufen(jetzt, self.anlauf)
            if self.bereit:
                self.verlauf.wach(jetzt)

    def uhr_verstellt(self, neu: Callable[[datetime], datetime]) -> None:
        """Alles im Verlauf rückt, und was noch läuft, rückt hier mit.

        So bleibt die Meldezeit, wie sie eingestellt ist, und was rot ist, bleibt rot.
        """
        self.stoerungen.uhr_verstellt(neu)
        self.lernen.uhr_verstellt(neu)
        self.bestaetigungen.uhr_verstellt(neu)
        self.spaeter_speichern()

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
    def pruefen(self, ampeln: list[Ampel]) -> None:
        # Beim Beenden fallen reihenweise Entitäten weg; das ist kein Ausfall
        if self.hass.is_stopping:
            return
        jetzt = dt_util.utcnow()
        self.uhr_lesen(jetzt)
        bereit = self.bereit
        gemessen = False
        with self.fuer_sich("Ladezeiten"):
            gemessen = self.ladezeiten.messen(ampeln, jetzt)
        geaendert = []
        for ampel in self.abhaengigkeiten.mit_abhaengigen(ampeln):
            with self.fuer_sich(ampel.name):
                neu = self._stellen(ampel, jetzt, bereit)
                if neu != ampel.ergebnis:
                    ampel.ergebnis = neu
                    geaendert.append(ampel)
        for ampel in geaendert:
            self.schreiben(ampel)
        if geaendert or gemessen or bereit != self._war_bereit:
            self._war_bereit = bereit
            self.gesamt_melden()

    def _stellen(self, ampel: Ampel, jetzt: datetime, bereit: bool) -> Ergebnis:
        """Was die Ampel zeigen soll. Nebenbei wird gelernt und mitgeschrieben."""
        neu = ampel.roh = self._roh(ampel, jetzt, bereit)
        # Gemeldet wird auch dann, wenn nur eins davon nicht geht
        with self.fuer_sich(ampel.name):
            self.lernen.fremdes_verwerfen(ampel)
        with self.fuer_sich(ampel.name):
            self.verlauf.notieren(ampel, jetzt)
        with self.fuer_sich(ampel.name):
            neu = self.bestaetigungen.bestaetigt(ampel, jetzt, bereit)
        if (
            neu.status in (Status.GESTOERT, Status.AUSFALL)
            and neu.grund is not Grund.FEHLER  # das gibt sich beim Lernen nicht
            and self.lernen.lernt_noch(ampel.sub_id)
        ):
            neu = replace(neu, status=Status.PAUSE, grund=Grund.LERNT, meldung_ab=None)
        return neu

    def _roh(self, ampel: Ampel, jetzt: datetime, bereit: bool) -> Ergebnis:
        """Stand der Ampel, noch ohne Bestätigung von Hand und ohne das Anlernen."""
        entity_id = None
        try:
            ursache = self.abhaengigkeiten.ursache(ampel)
            teile = []
            for entity_id in ampel.entitaeten:
                teile.append(self._entitaet(ampel, entity_id, jetzt, bereit, ursache))
            roh = zusammenfassen(teile)
        except Exception as fehler:
            self._ins_log(f"{ampel.name} ({entity_id})", fehler)
            return self._nicht_pruefbar(ampel, entity_id, jetzt, bereit)
        if ursache and (
            roh.status is Status.GESTOERT
            or (roh.status is Status.AUSFALL and ursache.rot)
        ):
            return replace(
                roh,
                status=Status.PAUSE,
                grund=Grund.FOLGE,
                meldung_ab=None,
                ursache=ursache.name,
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
                self.stoerungen.vergessen(ampel.schluessel(e))
        return Ergebnis(Status.GESTOERT, Grund.FEHLER, seit, entitaet=entity_id)

    def schreiben(self, ampel: Ampel) -> None:
        """Bei Home Assistant eintragen, sofern es die Entität dort schon gibt."""
        if ampel.melden:
            with self.fuer_sich(ampel.name):
                ampel.melden()

    @callback
    def schalten(self, sub_id: str, *, an: bool) -> None:
        """Ein Profil von Hand ein- oder ausschalten."""
        if an:
            self.aus.discard(sub_id)
        else:
            self.aus.add(sub_id)
        self.spaeter_speichern()
        self.alle_pruefen()
        self.gesamt_melden()

    def _entitaet(
        self,
        ampel: Ampel,
        entity_id: str,
        jetzt: datetime,
        bereit: bool,
        ursache: str | None,
    ) -> Ergebnis:
        key = ampel.schluessel(entity_id)
        regel = ampel.regel
        state = self.hass.states.get(entity_id)
        offen, beginn = regel.fenster(jetzt)
        nachts = self.nacht.ruht(ampel.key, jetzt)
        if nachts:
            ampel.nacht_bis = jetzt
            regel = replace(regel, pruefungen=regel.pruefungen - {PRUEF_UNVERAENDERT})
        weg = state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN)
        if ruhe := self.ruhe(ampel, entity_id, offen=offen, nachts=nachts, weg=weg):
            self.stoerungen.vergessen(key)
            return Ergebnis(Status.PAUSE, ruhe, entitaet=entity_id)

        if ampel.nacht_bis:  # die Uhr ging vielleicht vor
            ampel.nacht_bis = min(ampel.nacht_bis, jetzt)
        grenzen = [beginn, ampel.nacht_bis, self.lauf.bereit_ab(self.anlauf)]
        ab = max((g for g in grenzen if g), default=None)
        if ampel.lernt and not nachts:
            erlaubt = self.lernen.pruefzeit(ampel)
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
                self.stoerungen.vergessen(key)
            if befund.pause:
                return Ergebnis(Status.PAUSE, befund.grund, entitaet=entity_id)
            return Ergebnis(Status.OK)
        if not bereit:
            return Ergebnis(Status.START, entitaet=entity_id)
        if befund.grund is Grund.UNVERAENDERT:
            # Der Wert ist da, steht aber still: auffällig, doch kein Ausfall
            self.stoerungen.vergessen(key)
            return Ergebnis(
                Status.GESTOERT,
                befund.grund,
                befund.seit,
                None,
                state.state if state else None,
                entity_id,
                einheit=einheiten.einheit(state),
            )
        return self.stoerungen.verfolgen(
            ampel, entity_id, state, befund, jetzt, beginn=beginn, ursache=ursache
        )

    def laeuft_wieder(self, ampel: Ampel, jetzt: datetime) -> bool:
        """Ob an keiner Entität etwas fehlt, auch wenn gerade nicht geprüft wird."""
        nur = ampel.regel.pruefungen - {PRUEF_UNVERAENDERT}
        for entity_id in ampel.entitaeten:
            state = self.hass.states.get(entity_id)
            if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
                return False
            regel = replace(ampel.regel, pruefungen=nur)
            regel = self._grenzen_anpassen(ampel.schluessel(entity_id), regel, state)
            if pruefe(regel, state, jetzt, None).grund:
                return False
        return True

    def _grenzen_anpassen(self, key: str, regel: Regel, state: State | None) -> Regel:
        """Meldet ein Sensor jetzt kW statt W, gelten die Grenzen weiter in W."""
        if state is None or PRUEF_BEREICH not in regel.pruefungen:
            return regel
        alt = self._einheiten.get(key)
        gemeint = einheiten.merken(regel, state, alt)
        if gemeint != alt:
            self._einheiten[key] = gemeint
            self.spaeter_speichern()
        return einheiten.angepasst(regel, state, gemeint["einheit"])

    def _seit_wann(self, state: State | None, jetzt: datetime) -> dict[str, datetime]:
        """Für die Prüfung, falls die Uhr seit der letzten Änderung verstellt wurde."""
        if state is None or not self.lauf.verstellt:
            return {}
        return {
            "geaendert": self.lauf.heutig(state.last_changed, jetzt),
            "still_seit": self.lauf.heutig(state.last_changed, jetzt, still=True),
        }

    def ruhe(
        self, ampel: Ampel, entity_id: str, *, offen: bool, nachts: bool, weg: bool
    ) -> Grund | None:
        """Warum gerade gar nicht geprüft wird."""
        if ampel.sub_id in self.aus:
            return Grund.AUSGESCHALTET
        if self.geraete.deaktiviert(entity_id):
            return Grund.DEAKTIVIERT
        if weg and (nachts or not offen):
            return Grund.GEPLANT_OFFLINE
        return None if offen else Grund.AUSSERHALB

    # --- Merken --------------------------------------------------------------

    def spaeter_speichern(self) -> None:
        # Nicht immer weiter hinausschieben, sonst wird bei Dauerwackeln nie gesichert
        if not self._wartet:
            self._wartet = True
            self._speicher.async_delay_save(self._daten, SPEICHERN_NACH)

    def _daten(
        self, laeuft: bool = True, ende: datetime | None = None
    ) -> dict[str, Any]:
        self._wartet = False  # was ab jetzt dazukommt, braucht wieder eine Sicherung
        return {
            "laeuft": laeuft and ende is None,
            "ende": ende.isoformat() if ende else None,
            "aus": sorted(self.aus),
            **self.geraete.daten(),
            "bekannt": self.bestaetigungen.daten(),
            "einheiten": self._einheiten,
            "nacht": self.nacht.daten(),
            "aktivitaet": self.lernen.daten(),
            "stoerungen": self.stoerungen.daten(),
        }

    # --- Wenn sich ein Profil ändert -----------------------------------------

    @callback
    def _erneuern(self, jetzt: datetime) -> None:
        """Fällige Profile auf ihre aktivsten Werte umstellen."""
        if not self.bereit or self._laedt_neu or self.hass.is_stopping:
            return
        if listen := self.lernen.erneuern(jetzt):
            # Alle auf einmal, damit die Ampeln nur einmal kurz weg sind
            self._laedt_neu = True
            self.geraete.listen_setzen(listen)
            self.hass.config_entries.async_schedule_reload(self.entry.entry_id)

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
            self.pruefen(self.je_entitaet[alt])
            return
        self.neu_laden()

    @callback
    def neu_laden(self) -> None:
        """Nur einmal, auch wenn sich mehrere Profile auf einen Schlag ändern."""
        if not self._laedt_neu:
            self._laedt_neu = True
            self.hass.config_entries.async_schedule_reload(self.entry.entry_id)

    # --- Für die Gesamtanzeigen ---------------------------------------------

    @callback
    def gesamt_melden(self) -> None:
        for zuhoerer in self._gesamt:
            with self.fuer_sich("Gesamtanzeigen"):
                zuhoerer()

    @callback
    def zuhoeren(self, rueckruf: Callable[[], None]) -> CALLBACK_TYPE:
        self._gesamt.append(rueckruf)
        return lambda: self._gesamt.remove(rueckruf)
