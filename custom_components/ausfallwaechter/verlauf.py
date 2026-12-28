"""Ausfälle der letzten 30 Tage, je Ampel."""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Iterable
from datetime import datetime, timedelta
from itertools import pairwise
from typing import TYPE_CHECKING, Any, NamedTuple

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DOMAIN, Grund, Status

if TYPE_CHECKING:
    from .waechter import Ampel, Waechter

TAGE = 30
# Einer mehr als gezeigt: Im Herbst ist ein Tag wegen der Zeitumstellung länger
ZEITRAUM = timedelta(days=TAGE + 1)
JE_AMPEL = 200  # Wackelkontakte sollen den Speicher nicht füllen
LUECKEN = 1000  # eine je Neustart, für alle Ampeln zusammen
IM_BERICHT = 20
KURZ = timedelta(seconds=10)  # ein Takt; kürzere Pausen fallen nicht ins Gewicht
PULS = timedelta(minutes=15)  # so genau ist bekannt, wann Home Assistant abstürzte

type Strecke = tuple[datetime, datetime]


def speicher(hass: HomeAssistant, entry_id: str) -> Store[dict[str, Any]]:
    return Store(hass, 1, f"{DOMAIN}.{entry_id}.verlauf")


def _zeit(iso: str) -> datetime:
    return dt_util.parse_datetime(iso, raise_on_error=True)


def _strecken(liste: Iterable[dict[str, Any]], jetzt: datetime) -> list[Strecke]:
    return [(_zeit(a["von"]), _zeit(a["bis"]) if a["bis"] else jetzt) for a in liste]


def _vereint(strecken: Iterable[Strecke]) -> list[Strecke]:
    """Zeitlich geordnet, Überschneidungen zusammengelegt."""
    erg: list[Strecke] = []
    for von, bis in sorted(strecken):
        if erg and von <= erg[-1][1]:
            erg[-1] = (erg[-1][0], max(erg[-1][1], bis))
        elif von < bis:
            erg.append((von, bis))
    return erg


def _je_tag(strecken: Iterable[Strecke], grenzen: list[datetime]) -> list[timedelta]:
    """Wie viel davon auf jeden Tag entfällt; was außerhalb liegt, zählt nicht."""
    summen = [timedelta()] * (len(grenzen) - 1)
    for von, bis in strecken:
        i = max(bisect_right(grenzen, von) - 1, 0)
        while i < len(summen) and grenzen[i] < bis:
            summen[i] += min(bis, grenzen[i + 1]) - max(von, grenzen[i])
            i += 1
    return summen


def _quote(
    rot: list[Strecke], pausen: list[Strecke], grenzen: list[datetime]
) -> dict[str, Any]:
    """Anteil ohne Ausfall an der Zeit, in der wirklich überwacht wurde.

    Eine Pause sagt nichts über das Gerät. Sie zählt weder als in Ordnung noch als
    Ausfall, und ohne überwachte Zeit gibt es keine Quote.
    """
    tage = [bis - von for von, bis in pairwise(grenzen)]
    pause = _je_tag(_vereint(pausen), grenzen)
    belegt = _je_tag(_vereint([*pausen, *rot]), grenzen)
    ueberwacht = [tag - weg for tag, weg in zip(tage, pause, strict=True)]
    gesamt = sum(ueberwacht, timedelta())
    in_ordnung = sum(tage, timedelta()) - sum(belegt, timedelta())
    return {
        "quote": in_ordnung / gesamt if gesamt else None,
        "ueberwacht": round(gesamt.total_seconds()),
        "ohne": [i for i, zeit in enumerate(ueberwacht) if not zeit],
    }


class Zeitraum(NamedTuple):
    """Ein gezählter Ausfall; solange er läuft, reicht er bis jetzt."""

    von: datetime
    bis: datetime
    eintrag: dict[str, Any]

    @property
    def laeuft(self) -> bool:
        return self.eintrag["bis"] is None

    def zeile(self, ab: datetime) -> dict[str, Any]:
        """Für die Liste: nur, was ab diesem Zeitpunkt liegt, damit die Summe stimmt."""
        von = max(self.von, ab)
        zeile = {**self.eintrag, "von": von.isoformat()}
        zeile["dauer"] = round(max(self.bis - von, timedelta()).total_seconds())
        if self.von < ab:
            zeile["beginn"] = self.von.isoformat()
        return zeile


class Verlauf:
    """Schreibt mit, wann eine Ampel rot war. Folgeausfälle zählen nicht.

    Je Ausfall ein Eintrag „von“–„bis“, dazu:
    seit: wann die Störung wirklich begann, falls „von“ später liegt. Davor war etwas
        anderes schuld, das Profil aus, oder es wurde angelernt
    lernt: zählt nicht, weil gerade angelernt wird. Die Nachtruhe braucht ihn trotzdem

    Ebenso je Ampel, wann sie nicht überwacht wurde (Pausen), und für alle zusammen,
    wann Home Assistant oder die Integration nicht lief (Lücken).
    """

    def __init__(self, waechter: Waechter) -> None:
        self._w = waechter
        self._speicher = speicher(waechter.hass, waechter.entry.entry_id)
        jetzt = dt_util.utcnow()
        self._seit = jetzt.isoformat()
        self._ausfaelle: dict[str, list[dict[str, Any]]] = {}
        self._pausen: dict[str, list[dict[str, Any]]] = {}
        self._luecken: list[dict[str, Any]] = []
        self._zuletzt = jetzt  # bis dahin wurde überwacht
        self._wach = False  # erst, wenn Home Assistant bereit ist
        self._gesichert = jetzt

    async def async_laden(self) -> None:
        daten = await self._speicher.async_load() or {}
        self._seit = daten.get("seit", self._seit)
        self._ausfaelle = daten.get("ausfaelle", {})
        if "pausen" in daten:
            self._pausen = daten["pausen"]
        else:
            # Bis 0.6.4 standen nur die Ausfälle im Speicher. Von den Pausen ist daraus
            # bloß bekannt, welche ins Anlernen fielen
            self._pausen = {
                key: [
                    {"von": a["von"], "bis": a["bis"], "grund": Grund.LERNT}
                    for a in liste
                    if a.get("lernt")
                ]
                for key, liste in self._ausfaelle.items()
            }
        self._luecken = daten.get("luecken", [])
        if zuletzt := daten.get("zuletzt"):
            self._zuletzt = _zeit(zuletzt)

    async def async_sichern(self) -> None:
        """Vor dem Entladen und wenn Home Assistant endet.

        Was noch auf das Schreiben wartet, ginge sonst verloren.
        """
        if self._wach:
            self.wach(dt_util.utcnow())
        await self._speicher.async_save(self._daten())

    def aufraeumen(self) -> None:
        """Ampeln vergessen, die es nicht mehr gibt, und Laufendes berichtigen."""
        self._ausfaelle, self._pausen = (
            {k: v for k, v in alle.items() if v and k in self._w.ampeln}
            for alle in (self._ausfaelle, self._pausen)
        )
        for key, liste in self._ausfaelle.items():
            # Bis 0.6.3 begann ein Ausfall schon mit der Zeit als Folge. Solange er noch
            # läuft, ist bekannt, wann sie endete; bei abgeschlossenen nicht mehr
            eigen_ab = self._w.eigen_ab(self._w.ampeln[key])
            if eigen_ab and liste[-1]["bis"] is None and "seit" not in liste[-1]:
                von = liste[-1]["von"]
                if _zeit(von) < eigen_ab:
                    liste[-1] |= {"von": eigen_ab.isoformat(), "seit": von}

    # --- Mitschreiben --------------------------------------------------------------

    def wach(self, jetzt: datetime) -> None:
        """Vor jeder Prüfung, sobald Home Assistant bereit ist."""
        if jetzt < self._zuletzt:
            self._uhr_zurueck(jetzt)
        elif not self._wach and jetzt - self._zuletzt >= KURZ:
            neu = {"von": self._zuletzt.isoformat(), "bis": jetzt.isoformat()}
            self._luecken = [*self._gueltige(self._luecken, jetzt, LUECKEN - 1), neu]
        self._wach = True
        self._zuletzt = jetzt
        if not self._gesichert <= jetzt < self._gesichert + PULS:
            self._spaeter_sichern(jetzt)

    def _uhr_zurueck(self, jetzt: datetime) -> None:
        """Die Uhr wurde zurückgestellt. Was gerade läuft, behält seine Dauer.

        Sonst läge der Beginn in der Zukunft, womöglich noch hinter dem Ende.
        """
        um = self._zuletzt - jetzt
        for liste in (*self._ausfaelle.values(), *self._pausen.values()):
            if not liste or liste[-1]["bis"] or _zeit(liste[-1]["von"]) <= jetzt:
                continue
            for feld in liste[-1].keys() & {"von", "seit"}:
                liste[-1][feld] = min(_zeit(liste[-1][feld]) - um, jetzt).isoformat()

    def notieren(self, ampel: Ampel, jetzt: datetime) -> None:
        """Beginn und Ende von Ausfällen und Pausen festhalten."""
        lernt = self._w.lernt_noch(ampel.sub_id)
        if self._wach:
            blau = ampel.roh.grund if ampel.roh.status is Status.PAUSE else None
            self._pause(ampel, Grund.LERNT if lernt else blau, jetzt)
        liste = self._ausfaelle.get(ampel.key, [])
        laeuft = bool(liste) and liste[-1]["bis"] is None
        if ampel.roh.status is Status.AUSFALL:
            if not laeuft:
                self._beginnen(ampel, lernt, jetzt)
            elif liste[-1].get("lernt", False) != lernt:
                self._teilen(ampel, lernt, jetzt)
            else:
                return
        elif laeuft and ampel.roh.status is not Status.START:
            # Geht die Uhr nach dem Einschalten noch nach, zählt, was schon bekannt ist
            ende = max(jetzt, self._zuletzt)
            liste[-1]["bis"] = ende.isoformat()
            self._w.ausfall_zu_ende(ampel, liste[-1], ende)
        else:
            return
        self._spaeter_sichern(jetzt)

    def _pause(self, ampel: Ampel, grund: Grund | None, jetzt: datetime) -> None:
        """Wann eine Ampel nicht überwacht wurde. Gesichert wird das mit dem Puls."""
        liste = self._pausen.get(ampel.key, [])
        laeuft = bool(liste) and liste[-1]["bis"] is None
        if grund and laeuft:
            liste[-1]["grund"] = grund  # der letzte entscheidet, wann sie endet
        elif grund:
            # Eine kurze Pause bleibt nur so lange, wie sie die letzte ist: Bis dahin
            # legt sie fest, ab wann ein Ausfall zählt
            if any(bis - von < KURZ for von, bis in _strecken(liste[-1:], jetzt)):
                liste = liste[:-1]
            neu = {"von": jetzt.isoformat(), "bis": None, "grund": grund}
            self._pausen[ampel.key] = [*self._gueltige(liste, jetzt, JE_AMPEL - 1), neu]
        elif laeuft:
            liste[-1]["bis"] = self._pausenende(ampel, liste[-1], jetzt).isoformat()

    @staticmethod
    def _pausenende(ampel: Ampel, pause: dict[str, Any], jetzt: datetime) -> datetime:
        """Zeitfenster und Nacht enden nach der Uhr und nicht erst mit dem Takt."""
        if pause["grund"] in (Grund.AUSSERHALB, Grund.GEPLANT_OFFLINE):
            enden = (ampel.regel.fenster(jetzt)[1], ampel.nacht_bis)
            ende = max((z for z in enden if z), default=jetzt)
            if _zeit(pause["von"]) < ende < jetzt:
                return ende
        return jetzt

    def _pausiert_bis(self, key: str) -> datetime | None:
        """Ende der letzten Pause; None, wenn es keine gab oder sie noch läuft."""
        pausen = self._pausen.get(key)
        return _zeit(pausen[-1]["bis"]) if pausen and pausen[-1]["bis"] else None

    def _beginnen(self, ampel: Ampel, lernt: bool, jetzt: datetime) -> None:
        liste = self._gueltige(self._ausfaelle.get(ampel.key, []), jetzt)
        self._ausfaelle[ampel.key] = liste
        seit = ampel.roh.seit or jetzt
        # Davor war etwas anderes schuld, oder es wurde noch nicht überwacht
        ab = (seit, self._w.eigen_ab(ampel), self._pausiert_bis(ampel.key))
        von = min(max(z for z in ab if z), jetzt)
        if liste and von < _zeit(liste[-1]["bis"]) <= jetzt:
            # Derselbe Ausfall, er war nie vorbei: Beim Start stand kurz der alte Wert
            # da, oder inzwischen gilt eine längere Meldezeit
            liste[-1]["bis"] = None
            if liste[-1].get("lernt", False) != lernt:
                self._teilen(ampel, lernt, jetzt)
            return
        neu = {"von": von.isoformat(), "bis": None, "grund": ampel.roh.grund}
        if von != seit:
            neu["seit"] = seit.isoformat()
        if lernt:
            neu["lernt"] = True
        liste.append(neu)

    def _teilen(self, ampel: Ampel, lernt: bool, jetzt: datetime) -> None:
        """Mitten im Ausfall begann oder endete das Anlernen: Nur der Rest zählt."""
        alt = self._ausfaelle[ampel.key][-1]
        aktivitaet = self._w.aktivitaet.get(ampel.sub_id)
        wechsel = min(aktivitaet.seit, jetzt) if aktivitaet else jetzt
        ab = max(wechsel, _zeit(alt["von"])).isoformat()
        neu = {"seit": alt["von"], **alt, "von": ab, "lernt": lernt}
        alt["bis"] = ab
        self._ausfaelle[ampel.key].append(neu)

    def _spaeter_sichern(self, jetzt: datetime) -> None:
        self._gesichert = jetzt
        self._speicher.async_delay_save(self._daten, 10)

    def _daten(self) -> dict[str, Any]:
        return {
            "seit": self._seit,
            "zuletzt": self._zuletzt.isoformat(),
            "ausfaelle": self._ausfaelle,
            "pausen": self._pausen,
            "luecken": self._luecken,
        }

    # --- Auswerten -----------------------------------------------------------------

    @staticmethod
    def _gueltige(
        liste: list[dict[str, Any]], jetzt: datetime, hoechstens: int = JE_AMPEL
    ) -> list[dict[str, Any]]:
        grenze = (jetzt - ZEITRAUM).isoformat()
        jung = [a for a in liste if a["bis"] is None or a["bis"] > grenze]
        return jung[-hoechstens:]

    @staticmethod
    def _zeitraeume(
        liste: list[dict[str, Any]], seit: datetime, jetzt: datetime
    ) -> list[Zeitraum]:
        """Was zählt: ohne die Lernzeit, und keine Sekunde doppelt.

        Bis 0.6.3 konnte ein Eintrag noch einmal mit dem Beginn eines früheren anfangen.
        Im Speicher bleibt er, wie er ist; gezählt wird nur, was danach noch dazukam.
        """
        alle = [
            Zeitraum(*strecke, eintrag)
            for strecke, eintrag in zip(_strecken(liste, jetzt), liste, strict=True)
        ]
        erg = []
        gezaehlt_bis = dt_util.utc_from_timestamp(0)
        for von, bis, eintrag in sorted(alle, key=lambda z: z[:2]):
            if eintrag["bis"] and not von < bis <= jetzt:
                continue  # Ende vor dem Beginn oder in der Zukunft: Die Uhr ging falsch
            if eintrag["bis"] and bis <= gezaehlt_bis:
                continue  # steckt ganz in einem anderen
            ab = max(von, gezaehlt_bis)
            if ab < seit < bis:
                ab = seit  # davor wurde noch angelernt, oder es gab die Ampel nicht
            gezaehlt_bis = max(bis, gezaehlt_bis)
            if not eintrag.get("lernt"):
                erg.append(Zeitraum(ab, max(bis, ab), eintrag))
        return erg

    def bericht(self) -> dict[str, Any]:
        """Je Ampel Anzahl und Dauer, die häufigsten Ausfälle zuerst, dazu je Tag.

        Liste und Zeitachse kommen aus denselben Zeiträumen und passen so zusammen.
        """
        jetzt = dt_util.utcnow()
        heute = dt_util.as_local(jetzt).date()
        tage = [
            dt_util.as_utc(dt_util.start_of_local_day(heute - timedelta(days=i)))
            for i in range(TAGE - 1, -1, -1)
        ]
        grenzen = [*tage, jetzt]
        luecken = _strecken(self._luecken, jetzt)
        if not self._wach:
            luecken.append((self._zuletzt, jetzt))
        registry = er.async_get(self._w.hass)
        ampeln, achse = [], {}
        for key, ampel in self._w.ampeln.items():
            entity_id = registry.async_get_entity_id("sensor", DOMAIN, key)
            if entity_id is None or (eintrag := registry.async_get(entity_id)) is None:
                continue
            liste = self._gueltige(self._ausfaelle.get(key, []), jetzt)
            # Davor wurde nicht aufgezeichnet: nicht als „kein Ausfall“ ausgeben
            seit = max(_zeit(self._seit), eintrag.created_at)
            aktivitaet = self._w.aktivitaet.get(ampel.sub_id)
            if aktivitaet and aktivitaet.angelernt:
                seit = max(seit, aktivitaet.angelernt)
            if len(liste) >= JE_AMPEL:
                seit = max(seit, _zeit(liste[0]["von"]))  # frühere sind weggefallen
            zeitraeume = [
                z
                for z in self._zeitraeume(liste, seit, jetzt)
                if z.bis > tage[0] or z.laeuft
            ]
            rot = [(z.von, z.bis) for z in zeitraeume]
            je_tag = {
                i: round(dauer.total_seconds())
                for i, dauer in enumerate(_je_tag(rot, grenzen))
                if dauer
            }
            achse[entity_id] = {
                "name": ampel.name,
                "lernt": self._w.lernt_noch(ampel.sub_id),
                "seit": seit.isoformat(),
                "tage": je_tag,
                **_quote(rot, [*luecken, *self._ungeprueft(key, seit, jetzt)], grenzen),
            }
            if not zeitraeume:
                continue
            ampeln.append(
                {
                    "name": ampel.name,
                    "integration": ampel.integration,
                    "anzahl": len(zeitraeume),
                    "dauer": sum(je_tag.values()),
                    "laeuft": any(z.laeuft for z in zeitraeume),
                    "ausfaelle": [
                        z.zeile(tage[0]) for z in zeitraeume[-IM_BERICHT:][::-1]
                    ],
                }
            )
        ampeln.sort(key=lambda a: (-a["anzahl"], -a["dauer"], a["name"].casefold()))
        return {
            "seit": max(self._seit, tage[0].isoformat()),
            "ampeln": ampeln,
            "zeitachse": {"heute": heute.isoformat(), "ampeln": achse},
        }

    def _ungeprueft(self, key: str, seit: datetime, jetzt: datetime) -> list[Strecke]:
        """Wann diese Ampel nicht überwacht wurde, auch vor ihrer Zeit."""
        pausen = _strecken(self._pausen.get(key, []), jetzt)
        if len(pausen) >= JE_AMPEL:
            seit = max(seit, pausen[0][0])  # frühere sind weggefallen
        return [(dt_util.utc_from_timestamp(0), seit), *pausen]
