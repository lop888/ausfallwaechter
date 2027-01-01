"""Was für ein Profil normal ist: beobachten, lernen und das Profil daran anpassen."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from time import monotonic
from typing import TYPE_CHECKING, Any

from homeassistant.config_entries import ConfigSubentry
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import Event, EventStateChangedData, State, callback
from homeassistant.util import dt as dt_util

from .ampel import Ampel
from .auswahl import aktivste, geraet_von, kandidaten
from .const import (
    CONF_ENTITAETEN,
    CONF_MELDEZEIT,
    CONF_MODUS,
    CONF_UNVERAENDERT,
    MODUS_LERNEN,
    MODUS_MANUELL,
    SUBENTRY_PROFIL,
    Betrieb,
    Grund,
)
from .gespeichertes import JE_ENTITAET
from .regeln import (
    AUSSETZER_MAX,
    PRUEFZEIT_MAX,
    Regel,
    als_dauer,
    aussetzer_lernen,
    erneuern_tage,
    meldezeit,
    pruefzeit,
    vermisst,
    zeit_automatisch,
)

if TYPE_CHECKING:
    from .waechter import Waechter

RUNDE_OHNE_WAHL = 3  # Tage, wenn nur die Prüfzeit gelernt wird
GENUG_AUSSETZER = 3  # darunter sind sie nicht regelmäßig
AUSSETZER_MERKEN = 100
GENUG_AENDERUNGEN = 3  # darunter ändert sich ein Wert nicht regelmäßig
NACHWIRKEN = 0.8  # so viel zählt eine lange Pause in der nächsten Runde noch
ERSTE_WAHL = timedelta(hours=2)  # so lange zählen, bevor zum ersten Mal gewählt wird
ERSTES_LERNEN = timedelta(hours=24)  # einmal Tag und Nacht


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
    # Bis wann zuletzt etwas anderes schuld war oder gar nicht geprüft wurde
    fremd_bis: dict[str, datetime] = field(default_factory=dict)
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


class Lernen:
    """Zählt bei jeder Änderung mit und stellt fällige Profile um.

    Zuerst sucht ein Profil die aktivsten Werte, dann lernt es die Zeiten. Danach
    wiederholt sich beides alle paar Tage.
    """

    def __init__(self, waechter: Waechter) -> None:
        self._w = waechter
        self.aktivitaet: dict[str, Aktivitaet] = {}  # je Profil, das etwas lernt
        # Je beobachtete Entität die Profile, für die sie zählt
        self.zaehlt_fuer: dict[str, list[Aktivitaet]] = {}
        self._uhr, self._lief = dt_util.utcnow(), monotonic()

    # --- Was gerade gilt -----------------------------------------------------------

    def pruefzeit(self, ampel: Ampel) -> timedelta | None:
        """Wie lange die Werte dieser Ampel stillstehen dürfen; None: unbekannt."""
        aktivitaet = self.aktivitaet.get(ampel.sub_id)
        gelernt = aktivitaet.gelernt if aktivitaet else {}
        da = [e for e in ampel.entitaeten if self._hat_wert(e)] or ampel.entitaeten
        return pruefzeit(gelernt[e] for e in da if e in gelernt)

    def _hat_wert(self, entity_id: str) -> bool:
        state = self._w.hass.states.get(entity_id)
        return bool(state) and state.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN)

    def meldezeit(self, ampel: Ampel, entity_id: str | None = None) -> timedelta:
        """Eingestellt, oder länger, wenn das Gerät regelmäßig kurz aussetzt.

        Ganz weg ist es erst mit dem letzten Anzeiger, deshalb zählt der ruhigste.
        entity_id: für diesen. Was deaktiviert oder längst ausgefallen ist, hält das
        Gerät nicht mehr am Leben und zählt dann nicht mit.
        """
        aktivitaet = self.aktivitaet.get(ampel.sub_id)
        ueblich = aktivitaet.ueblich if aktivitaet and ampel.nachsichtig else {}
        if not ueblich:
            return ampel.regel.meldezeit
        da = [
            ueblich.get(e, 0)
            for e in ampel.entitaeten
            if e == entity_id
            or not (
                self._w.geraete.deaktiviert(e)
                or self._w.stoerungen.ist_ausfall(ampel, e)
            )
        ]
        return meldezeit(ampel.regel.meldezeit, [min(da, default=0)])

    def lernt_noch(self, sub_id: str) -> bool:
        """Bis das Profil angelernt ist, wird kein Ausfall gemeldet."""
        aktivitaet = self.aktivitaet.get(sub_id)
        return aktivitaet is not None and aktivitaet.phase is not Phase.RUNDE

    def betrieb(self, sub_id: str) -> Betrieb:
        """Der Zustand eines Profils in einem Wort."""
        if sub_id in self._w.aus:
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

    def gelernte_zeiten(self, sub_id: str) -> dict[str, timedelta]:
        """Was das Profil gerade gelernt hat, zusammengefasst über seine Ampeln."""
        ampeln = [a for a in self._w.ampeln.values() if a.sub_id == sub_id]
        erg = {}
        if any(self.meldezeit(a) != a.regel.meldezeit for a in ampeln):
            erg[CONF_MELDEZEIT] = max(self.meldezeit(a) for a in ampeln)
        zeiten = [self.pruefzeit(a) for a in ampeln if a.lernt]
        if any(zeiten):
            laengste = timedelta(seconds=PRUEFZEIT_MAX)  # die übrigen prüfte keiner
            erg[CONF_UNVERAENDERT] = max(z or laengste for z in zeiten)
        return erg

    # --- Von Hand ------------------------------------------------------------------

    @callback
    def modus_setzen(self, sub_id: str, modus: str) -> None:
        """Zwischen Lernen und Manuell umschalten.

        Beim Wechsel auf manuell bleiben die gelernten Zeiten als feste Werte stehen,
        sonst gäbe es sofort wieder die Fehlalarme von vorher. Ist noch nichts gelernt,
        gilt für den Stillstand die längste mögliche Zeit und nicht die Vorgabe.
        """
        sub = self._w.entry.subentries[sub_id]
        if modus == sub.data.get(CONF_MODUS, MODUS_LERNEN):
            return
        neu = {**sub.data, CONF_MODUS: modus}
        if modus == MODUS_MANUELL:
            if zeit_automatisch(sub.data):
                neu[CONF_UNVERAENDERT] = als_dauer(timedelta(seconds=PRUEFZEIT_MAX))
            neu |= {k: als_dauer(z) for k, z in self.gelernte_zeiten(sub_id).items()}
        self._w.hass.config_entries.async_update_subentry(self._w.entry, sub, data=neu)

    @callback
    def neu_anlernen(self, sub_id: str) -> bool:
        """Alles Gelernte des Profils vergessen und von vorn beobachten."""
        if (aktivitaet := self.aktivitaet.get(sub_id)) is None:
            return False
        aktivitaet.zuruecksetzen(
            waehlt=bool(erneuern_tage(self._w.entry.subentries[sub_id].data)),
            von_hand=True,
        )
        self._w.spaeter_speichern()
        self._w.alle_pruefen()
        self._neu_schreiben(sub_id)
        self._w.gesamt_melden()
        return True

    # --- Merken --------------------------------------------------------------------

    def laden(self, daten: dict[str, Any]) -> None:
        """Jedes Profil macht weiter, wo es war. Lernt es neu, fängt es vorn an."""
        gespeichert = daten.get("aktivitaet", {})
        for sub in self._w.entry.subentries.values():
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
            ende = dt_util.parse_datetime(daten.get("ende") or "")
            if ende and aktivitaet.phase is not Phase.RUNDE:
                aktivitaet.seit += dt_util.utcnow() - ende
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
                beobachtet |= kandidaten(self._w.hass, sub.data[CONF_ENTITAETEN])
            for feld in JE_ENTITAET:
                werte = alt.get(feld, {}).items()
                getattr(aktivitaet, feld).update(
                    (e, wert) for e, wert in werte if e in beobachtet
                )
            self._ampeln_zuordnen(sub, aktivitaet, beobachtet)
            for entity_id in beobachtet:
                self.zaehlt_fuer.setdefault(entity_id, []).append(aktivitaet)

    def _ampeln_zuordnen(
        self, sub: ConfigSubentry, aktivitaet: Aktivitaet, beobachtet: set[str]
    ) -> None:
        """Was nur einspringen könnte, gehört zu den Ampeln seines Geräts."""
        geraet = geraet_von(self._w.hass, beobachtet.union(sub.data[CONF_ENTITAETEN]))
        anzeiger: dict[str, list[Ampel]] = {}
        am_geraet: dict[str | None, list[Ampel]] = {}
        for ampel in self._w.ampeln.values():
            if ampel.sub_id == sub.subentry_id:
                anzeiger |= {e: [ampel] for e in ampel.entitaeten}
                for g in {geraet[e] for e in ampel.entitaeten if e in geraet}:
                    am_geraet.setdefault(g, []).append(ampel)
        for entity_id in beobachtet:
            ersatz = am_geraet.get(geraet.get(entity_id), [])
            aktivitaet.ampeln[entity_id] = anzeiger.get(entity_id, ersatz)
            for ampel in aktivitaet.ampeln[entity_id]:
                ampel.beobachtet.add(entity_id)

    def daten(self) -> dict[str, Any]:
        return {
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
        }

    def uhr_verstellt(self, neu: Callable[[datetime], datetime]) -> None:
        for aktivitaet in self.aktivitaet.values():
            if aktivitaet.angelernt:
                aktivitaet.angelernt = neu(aktivitaet.angelernt)
            aktivitaet.fremd_bis = {e: neu(z) for e, z in aktivitaet.fremd_bis.items()}

    # --- Beobachten ----------------------------------------------------------------

    @callback
    def zaehlen(self, event: Event[EventStateChangedData]) -> None:
        self._w.uhr_lesen(dt_util.utcnow())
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
            for aktivitaet in self.zaehlt_fuer[entity_id]:
                zahl = aktivitaet.zahlen.get(entity_id, 0)
                aktivitaet.zahlen[entity_id] = zahl + 1
                self._pause_merken(aktivitaet, entity_id, alt, neu)

    def _pause_merken(
        self, aktivitaet: Aktivitaet, entity_id: str, alt: State, neu: State
    ) -> None:
        """Wie lange der alte Wert stand. Außerhalb des Zeitfensters zählt nichts."""
        pause = self._pause(aktivitaet, entity_id, alt.last_changed, neu.last_changed)
        if pause is None:
            return
        aktivitaet.pausen[entity_id] = max(aktivitaet.pausen.get(entity_id, 0), pause)
        if pause > aktivitaet.gelernt.get(entity_id, pause):
            # Er bewegt sich von selbst wieder: So eine Pause ist also normal
            aktivitaet.gelernt[entity_id] = pause
            self._w.spaeter_speichern()
            for ampel in self._w.je_entitaet.get(entity_id, []):
                self._neu_schreiben(ampel.sub_id)

    def _pause(
        self, aktivitaet: Aktivitaet, entity_id: str, von: datetime, bis: datetime
    ) -> float | None:
        von = self._w.lauf.heutig(von, bis, still=True)
        offen, beginn = aktivitaet.regel.fenster(bis)
        if not offen:
            return None
        ab = [von, beginn, aktivitaet.fremd_bis.get(entity_id)]
        if aktivitaet.phase is not Phase.RUNDE:
            ab.append(aktivitaet.seit)  # davor wurde noch nicht beobachtet
        return max((bis - max(z for z in ab if z)).total_seconds(), 0)

    def _aussetzer_merken(
        self, entity_id: str, alt: State | None, neu: State | None
    ) -> None:
        for aktivitaet in self.zaehlt_fuer[entity_id]:
            ist_weg = vermisst(aktivitaet.regel, neu)
            if ist_weg == vermisst(aktivitaet.regel, alt):
                continue
            if ist_weg and self._w.bereit:  # beim Start ist nichts zu lernen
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
        return all(
            self._ampel_schuld(a, entity_id) for a in aktivitaet.ampeln[entity_id]
        )

    def _ampel_schuld(self, ampel: Ampel, entity_id: str) -> bool:
        jetzt = dt_util.utcnow()
        return not (
            self._w.abhaengigkeiten.ursache(ampel)
            or self._w.ruhe(
                ampel,
                entity_id,
                offen=ampel.regel.fenster(jetzt)[0],
                nachts=self._w.nacht.ruht(ampel.key, jetzt),
                weg=True,
            )
        )

    def fremdes_verwerfen(self, ampel: Ampel) -> None:
        """Ein laufender Aussetzer lehrt nichts mehr, wenn eine Ursache dazukommt.

        Ist sie behoben, braucht das Gerät oft noch eine Weile. Dann sähe es so aus, als
        wäre es die ganze Zeit von selbst weg gewesen. Genauso ist es mit der Nacht.
        """
        if aktivitaet := self.aktivitaet.get(ampel.sub_id):
            jetzt = dt_util.utcnow()
            for entity_id in ampel.beobachtet:
                if not self._ampel_schuld(ampel, entity_id):
                    aktivitaet.fremd_bis[entity_id] = jetzt
            for entity_id in aktivitaet.weg_seit.keys() & ampel.beobachtet:
                if not self._selbst_schuld(aktivitaet, entity_id):
                    del aktivitaet.weg_seit[entity_id]

    # --- Übernehmen ----------------------------------------------------------------

    def erneuern(self, jetzt: datetime) -> dict[str, list[str]]:
        """Fällige Profile einen Schritt weiter. Zurück kommen geänderte Anzeiger."""
        listen: dict[str, list[str]] = {}
        uhr, lief = self._uhr, self._lief
        self._uhr, self._lief = jetzt, monotonic()
        um = jetzt - uhr - timedelta(seconds=self._lief - lief)
        for sub_id, aktivitaet in self.aktivitaet.items():
            if um >= timedelta(seconds=1) and aktivitaet.phase is not Phase.RUNDE:
                aktivitaet.seit += um
            if sub := self._w.entry.subentries.get(sub_id):
                with self._w.fuer_sich(f"Profil {sub.title}"):
                    neu = self._profil_erneuern(sub, aktivitaet, jetzt)
                    if neu is not None:
                        listen[sub_id] = neu
        return listen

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
        with self._w.fuer_sich(wo):
            # Was gerade auffällt, taugt nicht als Vorbild und bleibt, wie es ist
            gestoert = self._auffaellig(sub.subentry_id)
        bisher = neu = sub.data[CONF_ENTITAETEN]
        if waehlt:
            with self._w.fuer_sich(wo):
                neu = aktivste(self._w.hass, bisher, aktivitaet.zahlen, gestoert)
        if aktivitaet.phase is Phase.WAHL and aktivitaet.lernt:
            # Weiterzählen: Für die Prüfzeit braucht es einmal Tag und Nacht
            aktivitaet.phase = Phase.LERNEN
        else:
            if aktivitaet.lernt:
                with self._w.fuer_sich(wo):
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
                for ampel in self._w.ampeln.values():
                    if ampel.sub_id == sub.subentry_id:
                        with self._w.fuer_sich(ampel.name):
                            self._w.verlauf.notieren(ampel, jetzt)
        aktivitaet.erneuert = jetzt
        self._neu_schreiben(sub.subentry_id)
        self._w.spaeter_speichern()
        self._w.gesamt_melden()
        return neu if neu != bisher else None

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
            state = self._w.hass.states.get(entity_id)
            if zahl < GENUG_AENDERUNGEN or state is None or entity_id in gestoert:
                continue
            # Auch die laufende Pause zählt mit. Frühere lange klingen langsam ab, sonst
            # wäre nach ein paar lebhaften Tagen das nächste ruhige Wochenende auffällig
            aktivitaet.gelernt[entity_id] = max(
                aktivitaet.pausen.get(entity_id, 0),
                0
                if state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN)
                else self._pause(aktivitaet, entity_id, state.last_changed, jetzt) or 0,
                aktivitaet.gelernt.get(entity_id, 0) * NACHWIRKEN,
            )

    def _auffaellig(self, sub_id: str) -> set[str]:
        """Entitäten, an denen dieses Profil gerade etwas auszusetzen hat."""
        still = {
            e
            for a in self._w.ampeln.values()
            if a.sub_id == sub_id and a.roh.grund in (Grund.UNVERAENDERT, Grund.FEHLER)
            for e in a.entitaeten
        }
        return still | self._w.stoerungen.entitaeten(sub_id)

    def _neu_schreiben(self, sub_id: str) -> None:
        """Die Prüfzeit steht als Attribut an den Ampeln des Profils."""
        for ampel in self._w.ampeln.values():
            if ampel.sub_id == sub_id:
                self._w.schreiben(ampel)
