"""Ausfälle der letzten 30 Tage, je Ampel."""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Iterable
from datetime import datetime, timedelta
from itertools import chain, pairwise
from time import monotonic
from typing import TYPE_CHECKING, Any, NamedTuple

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from . import gespeichertes
from .ampel import Ampel
from .const import DOMAIN, Grund, Status
from .lauf import NACHGEREGELT

if TYPE_CHECKING:
    from .waechter import Waechter

TAGE = 30
# Einer mehr als gezeigt: Im Herbst ist ein Tag wegen der Zeitumstellung länger
ZEITRAUM = timedelta(days=TAGE + 1)
JE_AMPEL = 200  # Wackelkontakte sollen den Speicher nicht füllen
LUECKEN = 1000  # eine je Neustart, für alle Ampeln zusammen
IM_BERICHT = 20
KURZ = timedelta(seconds=10)  # ein Takt; kürzere Pausen teilen sich einen Eintrag
PULS = timedelta(minutes=15)  # so genau ist bekannt, wann Home Assistant abstürzte
SPRUENGE = 100  # so oft wird keine Uhr in einem Monat zurückgestellt
DATUM_FALSCH = timedelta(days=1)  # so weit geht keine Uhr falsch, die das Datum kennt
ERSTER_TAG = timedelta(days=1)  # später liegt es wohl nicht mehr am Start
# So lange nach einem Start hat schon manche Uhr nachgegangen, etwa weil erst der
# Router wieder da sein musste. Danach stand eher der ganze Rechner still
ERSTE_STUNDE = timedelta(hours=1)

type Strecke = tuple[datetime, datetime]


def speicher(hass: HomeAssistant, entry_id: str) -> Store[dict[str, Any]]:
    return Store(hass, 1, f"{DOMAIN}.{entry_id}.verlauf")


def _zeit(iso: str) -> datetime:
    return dt_util.parse_datetime(iso, raise_on_error=True)


def _strecken(liste: Iterable[dict[str, Any]], jetzt: datetime) -> list[Strecke]:
    """Von wann bis wann, alles nach der heutigen Uhr."""
    erg = []
    for a in liste:
        von, bis = _zeit(a["von"]), _zeit(a["bis"]) if a["bis"] else jetzt
        if "vor" in a:
            vor = timedelta(seconds=a["vor"])
            von, bis = von - vor, bis - vor
        erg.append((von, bis))
    return erg


def _verschieben(eintrag: dict[str, Any], um: timedelta) -> None:
    """Einen Eintrag um so viel früher legen, seine Dauer bleibt."""
    for feld in ("von", "bis", "seit", "start"):
        if zeit := eintrag.get(feld):
            eintrag[feld] = (_zeit(zeit) - um).isoformat()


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
    rot: list[Strecke],
    pausen: list[Strecke],
    grenzen: list[datetime],
    teilweise: Iterable[tuple[Strecke, float]] = (),
) -> dict[str, Any]:
    """Anteil ohne Ausfall an der Zeit, in der wirklich überwacht wurde.

    Eine Pause sagt nichts über das Gerät. Sie zählt weder als in Ordnung noch als
    Ausfall, und ohne überwachte Zeit gibt es keine Quote. „teilweise“ sind Strecken,
    von denen nur ein Anteil Pause war.
    """
    tage = [bis - von for von, bis in pairwise(grenzen)]
    pause = _je_tag(_vereint(pausen), grenzen)
    belegt = _je_tag(_vereint([*pausen, *rot]), grenzen)
    for strecke, anteil in teilweise:
        for i, zeit in enumerate(_je_tag([strecke], grenzen)):
            pause[i] += zeit * anteil
            belegt[i] += zeit * anteil
    ueberwacht = [tag - weg for tag, weg in zip(tage, pause, strict=True)]
    gesamt = sum(ueberwacht, timedelta())
    # Mit „teilweise“ ist es nur geschätzt und darf nicht unter null geraten
    in_ordnung = max(sum(tage, timedelta()) - sum(belegt, timedelta()), timedelta())
    return {
        "quote": in_ordnung / gesamt if gesamt else None,
        "ueberwacht": round(gesamt.total_seconds()),
        "ohne": [i for i, zeit in enumerate(ueberwacht) if not zeit],
    }


def _buendeln(pausen: list[dict[str, Any]]) -> None:
    """Folgt am selben Tag eine kurze Pause auf kurze, genügt ein Eintrag für alle.

    Sonst füllte ein Wackelkontakt den Speicher. Der Eintrag ist so lang wie alle
    zusammen; „seit“ sagt, von wann an sie in Wirklichkeit verstreut lagen.
    """
    if len(pausen) < 2 or pausen[-2].get("vor"):
        return
    alt, neu = pausen[-2:]
    beginn = alt.get("seit", alt["von"])
    tage = {dt_util.as_local(_zeit(z)).date() for z in (beginn, neu["bis"])}
    dauer = [_zeit(p["bis"]) - _zeit(p["von"]) for p in (alt, neu)]
    if ("seit" in alt or dauer[0] < KURZ) and dauer[1] < KURZ and len(tage) == 1:
        von = _zeit(neu["bis"]) - sum(dauer, timedelta())
        pausen[-2:] = [{**neu, "von": von.isoformat(), "seit": beginn}]


class Zeitraum(NamedTuple):
    """Ein gezählter Ausfall; solange er läuft, reicht er bis jetzt."""

    von: datetime
    bis: datetime
    eintrag: dict[str, Any]

    @property
    def laeuft(self) -> bool:
        return self.eintrag["bis"] is None

    def zeile(self, ab: datetime) -> dict[str, Any]:
        """Für die Liste: nur, was ab diesem Zeitpunkt liegt, damit die Summe stimmt.

        Die Uhrzeiten stehen da, wie sie die Uhr damals zeigte. Nur wenn sogar das Datum
        falsch war, sind sie umgerechnet.
        """
        zeile = dict(self.eintrag)
        vor = timedelta(seconds=zeile.pop("vor", 0))
        if vor >= DATUM_FALSCH:
            _verschieben(zeile, vor)
            vor = timedelta()
        von = max(self.von, ab)
        zeile["von"] = (von + vor).isoformat()
        zeile["dauer"] = round(max(self.bis - von, timedelta()).total_seconds())
        if self.von < ab:
            zeile["beginn"] = (self.von + vor).isoformat()
        return zeile


class Verlauf:
    """Schreibt mit, wann eine Ampel rot war. Folgeausfälle zählen nicht.

    Je Ausfall ein Eintrag „von“–„bis“, dazu:
    seit: wann die Störung wirklich begann, falls „von“ später liegt. Davor war etwas
        anderes schuld, das Profil aus, oder es wurde angelernt
    lernt: zählt nicht, weil gerade angelernt wird. Die Nachtruhe braucht ihn trotzdem
    vor: so viele Sekunden ging die Uhr damals vor. Sie wurde seither zurückgestellt

    Ebenso je Ampel, wann sie nicht überwacht wurde (Pausen; „seit“ siehe _buendeln),
    und für alle zusammen, wann Home Assistant oder die Integration nicht lief (Lücken).
    Bei einer Lücke mit „sprung“ lief beides: Der Rechner stand so lange still, oder
    seine Uhr wurde vorgestellt. Steht dort False, wurde das schon zurückgenommen.
    """

    def __init__(self, waechter: Waechter) -> None:
        self._w = waechter
        self._speicher = speicher(waechter.hass, waechter.entry.entry_id)
        jetzt = dt_util.utcnow()
        self._seit = jetzt.isoformat()
        self._ausfaelle: dict[str, list[dict[str, Any]]] = {}
        self._pausen: dict[str, list[dict[str, Any]]] = {}
        self._luecken: list[dict[str, Any]] = []
        # Bis wann („bis“) die Uhr um wie viele Sekunden vorging („vor“). War es beim
        # Start, dazu wann der begann („start“). Ging sie erst seit einer Lücke vor,
        # deren Beginn („luecke“), und ist das inzwischen zum Teil aufgehoben, wie viel
        # es einmal war („ganz“)
        self._spruenge: list[dict[str, Any]] = []
        # Seit wann es eine Ampel gibt, falls die Uhr seitdem verstellt wurde
        self._angelegt: dict[str, str] = {}
        self._zuletzt = jetzt  # bis dahin wurde überwacht
        self._lief = monotonic()  # und so weit war da die Uhr, die niemand verstellt
        self._wach = False  # erst, wenn Home Assistant bereit ist
        self._gesichert = jetzt
        self._wartet = False  # ob eine Sicherung schon ansteht
        self._start = self._lief

    async def async_laden(self) -> None:
        daten = await gespeichertes.lesen(
            self._w.hass, self._speicher, gespeichertes.VERLAUF
        )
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
        self._spruenge = daten.get("spruenge", [])
        self._angelegt = daten.get("angelegt", {})
        if zuletzt := daten.get("zuletzt"):
            self._zuletzt = _zeit(zuletzt)

    async def async_sichern(self) -> None:
        """Vor dem Entladen und wenn Home Assistant endet.

        Was noch auf das Schreiben wartet, ginge sonst verloren.
        """
        if self._wach:
            with self._w.fuer_sich("Uhr"):
                self.wach(dt_util.utcnow())
        await self._speicher.async_save(self._daten())

    def aufraeumen(self) -> None:
        """Ampeln vergessen, die es nicht mehr gibt, und Laufendes berichtigen."""
        self._ausfaelle, self._pausen, self._angelegt = (
            {k: v for k, v in alle.items() if v and k in self._w.ampeln}
            for alle in (self._ausfaelle, self._pausen, self._angelegt)
        )
        for key, liste in self._ausfaelle.items():
            # Bis 0.6.3 begann ein Ausfall schon mit der Zeit als Folge. Solange er noch
            # läuft, ist bekannt, wann sie endete; bei abgeschlossenen nicht mehr
            eigen_ab = self._w.stoerungen.eigen_ab(self._w.ampeln[key])
            if eigen_ab and liste[-1]["bis"] is None and "seit" not in liste[-1]:
                von = liste[-1]["von"]
                if _zeit(von) < eigen_ab:
                    liste[-1] |= {"von": eigen_ab.isoformat(), "seit": von}

    # --- Mitschreiben --------------------------------------------------------------

    def wach(self, jetzt: datetime) -> None:
        """Vor jeder Prüfung, sobald Home Assistant bereit ist."""
        lief, self._lief = self._lief, monotonic()
        vergangen = timedelta(seconds=max(self._lief - lief, 0))
        beendet = [] if self._wach else self._beim_anlaufen_beendet()
        if not self._w.lauf.verlauf:
            # Wie lang frühere Lücken waren, steht mit einem neuen Lauf fest. Und er
            # begann nicht erst, als zuletzt neu geladen wurde
            self._w.lauf.verlauf = True
            lief = self._w.lauf.angefangen
            vergangen = timedelta(seconds=max(self._lief - lief, 0))
            self._spruenge = [s for s in self._spruenge if "luecke" not in s]
        if not self._wach:
            # Der letzte Lauf und dieser berühren sich nie, auch nicht im selben Moment
            vergangen = max(vergangen, timedelta.resolution)
        elif self._spruenge:
            vor = timedelta(seconds=self._spruenge[-1]["vor"])
            if vergangen + NACHGEREGELT > vor >= DATUM_FALSCH:
                # Geprüft wird alle zehn Sekunden. Liegen Tage dazwischen, stimmt bloß
                # das Datum wieder, auch wenn die andere Uhr mitgesprungen ist
                vergangen = timedelta()
        um = self._zuletzt + vergangen - jetzt  # wurde sie zurückgestellt
        if not self._wach and um < NACHGEREGELT:
            self._uhr_vor(jetzt - self._zuletzt, jetzt)
        elif abs(um) >= NACHGEREGELT:
            if um > timedelta():
                stand = self._uhr_zurueck(um, jetzt, vergangen)
            else:
                stand = self._uhr_vor(-um, jetzt)
            if self._wach:
                self._w.lauf.merken(-um, jetzt, vergangen, stand)
        for ausfall, her in beendet:
            # Mindestens zählt, was schon vor dem Start bekannt war
            ausfall["bis"] = max(jetzt - her, self._zuletzt).isoformat()
        self._wach = True
        self._zuletzt = jetzt
        if not self._gesichert <= jetzt < self._gesichert + PULS:
            self._spaeter_sichern(jetzt)

    def _beim_anlaufen_beendet(self) -> list[tuple[dict[str, Any], timedelta]]:
        """Ausfälle, die da endeten, wieder öffnen, und wie lange ihr Ende her ist.

        Erst wenn alles läuft, steht fest, wie spät es dabei war.
        """
        beendet, self._w.lauf.beendet = self._w.lauf.beendet, {}
        erg = []
        for key, lief in beendet.items():
            if liste := self._ausfaelle.get(key):
                liste[-1]["bis"] = None
                her = timedelta(seconds=max(self._lief - lief, 0))
                erg.append((liste[-1], her))
        return erg

    def notieren(self, ampel: Ampel, jetzt: datetime) -> None:
        """Beginn und Ende von Ausfällen und Pausen festhalten."""
        lernt = self._w.lernen.lernt_noch(ampel.sub_id)
        if self._wach:
            roh = ampel.roh
            # Was sich nicht prüfen ließ, wurde solange auch nicht überwacht
            ohne = roh.status is Status.PAUSE or roh.grund is Grund.FEHLER
            grund = roh.grund if ohne else None
            self._pause(ampel, Grund.LERNT if lernt else grund, jetzt)
        liste, laeuft = self._ausfaelle.get(ampel.key, []), self.laeuft(ampel)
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
            if not self._wach:
                self._w.lauf.beendet[ampel.key] = monotonic()
            self._w.nacht.ausfall_zu_ende(ampel, liste[-1], ende)
        else:
            return
        self._spaeter_sichern(jetzt)

    def laeuft(self, ampel: Ampel) -> bool:
        """Ob gerade ein Ausfall mitgeschrieben wird."""
        liste = self._ausfaelle.get(ampel.key)
        return bool(liste) and liste[-1]["bis"] is None

    def _pause(self, ampel: Ampel, grund: Grund | None, jetzt: datetime) -> None:
        """Wann eine Ampel nicht überwacht wurde. Gesichert wird das mit dem Puls."""
        liste = self._pausen.get(ampel.key, [])
        laeuft = bool(liste) and liste[-1]["bis"] is None
        if grund and laeuft:
            liste[-1]["grund"] = grund  # der letzte entscheidet, wann sie endet
        elif grund:
            neu = {"von": jetzt.isoformat(), "bis": None, "grund": grund}
            self._pausen[ampel.key] = [*self._aktuelle(liste, jetzt, JE_AMPEL - 1), neu]
        elif laeuft:
            liste[-1]["bis"] = self._pausenende(ampel, liste[-1], jetzt).isoformat()
            _buendeln(liste)

    def _pausenende(
        self, ampel: Ampel, pause: dict[str, Any], jetzt: datetime
    ) -> datetime:
        """Zeitfenster und Nacht enden nach der Uhr und nicht erst mit dem Takt."""
        if pause["grund"] in (Grund.AUSSERHALB, Grund.GEPLANT_OFFLINE):
            enden = (ampel.regel.fenster(jetzt)[1], ampel.nacht_bis)
            ende = max((z for z in enden if z), default=jetzt)
            # Mit neuen Zeiten wird neu geladen: Davor galten sie noch nicht
            geladen = jetzt - timedelta(seconds=monotonic() - self._start)
            if max(_zeit(pause["von"]), geladen) < ende < jetzt:
                return ende
        return jetzt

    def _pausiert_bis(self, key: str, jetzt: datetime) -> datetime | None:
        """Ende der letzten Pause; None, wenn es keine gab oder sie noch läuft."""
        pausen = self._pausen.get(key)
        if not pausen or pausen[-1]["bis"] is None:
            return None
        return _strecken(pausen[-1:], jetzt)[0][1]

    def _beginnen(self, ampel: Ampel, lernt: bool, jetzt: datetime) -> None:
        liste = self._aktuelle(self._ausfaelle.get(ampel.key, []), jetzt)
        self._ausfaelle[ampel.key] = liste
        seit = ampel.roh.seit or jetzt
        # Davor war etwas anderes schuld, oder es wurde noch nicht überwacht
        ab = (
            seit,
            self._w.stoerungen.eigen_ab(ampel),
            self._pausiert_bis(ampel.key, jetzt),
        )
        von = min(max(z for z in ab if z), jetzt)
        if liste and von < _strecken(liste[-1:], jetzt)[0][1] <= jetzt:
            # Derselbe Ausfall, er war nie vorbei: Beim Start stand kurz der alte Wert
            # da, oder inzwischen gilt eine längere Meldezeit
            _verschieben(liste[-1], timedelta(seconds=liste[-1].pop("vor", 0)))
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
        aktivitaet = self._w.lernen.aktivitaet.get(ampel.sub_id)
        wechsel = min(self.heutig(aktivitaet.seit), jetzt) if aktivitaet else jetzt
        ab = max(wechsel, _zeit(alt["von"])).isoformat()
        neu = {"seit": alt["von"], **alt, "von": ab, "lernt": lernt}
        alt["bis"] = ab
        self._ausfaelle[ampel.key].append(neu)

    def _spaeter_sichern(self, jetzt: datetime) -> None:
        self._gesichert = jetzt
        # Nicht immer weiter hinausschieben, sonst wird bei Dauerwackeln nie gesichert
        if not self._wartet:
            self._wartet = True
            self._speicher.async_delay_save(self._daten, 10)

    def _daten(self) -> dict[str, Any]:
        self._wartet = False  # was ab jetzt dazukommt, braucht wieder eine Sicherung
        return {
            "seit": self._seit,
            "zuletzt": self._zuletzt.isoformat(),
            "ausfaelle": self._ausfaelle,
            "pausen": self._pausen,
            "luecken": self._luecken,
            "spruenge": self._spruenge,
            "angelegt": self._angelegt,
        }

    # --- Wenn die Uhr verstellt wird -----------------------------------------------

    def _uhr_zurueck(
        self, um: timedelta, jetzt: datetime, vergangen: timedelta
    ) -> timedelta:
        """Die Uhr wurde zurückgestellt. Keine Dauer ändert sich dadurch.

        Meist ging sie vorher vor. Tat sie das erst seit einer Lücke, war die kürzer,
        und nur was danach kam, rückt früher. Zurück kommt, um wie viel weniger der
        Rechner stillstand als gedacht, als negative Dauer.
        """
        stand = timedelta()
        if self._wach and self._spruenge and "ganz" in self._spruenge[-1]:
            # Das letzte Mal war eben erst zum Teil aufgehoben, nun gilt es doch wieder
            letztes = self._spruenge[-1]
            teil = min(um, timedelta(seconds=letztes["ganz"] - letztes["vor"]))
            um -= teil
            self._verlegen(teil, jetzt, nach=_zeit(letztes["luecke"]))
            _verschieben(letztes, teil)
            letztes["vor"] += teil.total_seconds()
        if luecke := self._ging_vor(um, jetzt):
            while self._spruenge and _zeit(self._spruenge[-1]["bis"]) > jetzt:
                if self._spruenge[-1].keys() & {"start", "luecke"}:
                    break
                # Seitdem wurde sie schon einmal zurückgestellt, das gehörte dazu
                davon = timedelta(seconds=self._spruenge.pop()["vor"])
                self._verlegen(-davon, jetzt)
                um += davon
            ((von, bis),) = _strecken([luecke], jetzt)
            start = "sprung" not in luecke
            # Bei einem Start bleibt etwas übrig: Was davor war, darf nie danach liegen
            teil = min(um, bis - von - timedelta.resolution * start)
            um -= teil
            self._verlegen(teil, jetzt, nach=von)
            if start:
                gekuerzt = {"vor": teil.total_seconds(), "luecke": von.isoformat()}
                self._spruenge.append({"bis": (jetzt + um).isoformat(), **gekuerzt})
            else:
                luecke["sprung"] = False  # aufgehoben, aber noch immer kein Start
                stand = -teil
        if um >= NACHGEREGELT:
            self._verlegen(um, jetzt)
            neu = {"bis": jetzt.isoformat(), "vor": um.total_seconds()}
            if not self._wach:
                neu["start"] = (jetzt - vergangen).isoformat()
            bisher = self._gueltige(self._spruenge, jetzt, SPRUENGE - 1)
            self._spruenge = [*bisher, neu]
        if not self._wach:
            self._luecke(jetzt - vergangen, jetzt)
        return stand

    def _ging_vor(self, um: timedelta, jetzt: datetime) -> dict[str, Any] | None:
        """Die Lücke, seit der die Uhr um so viel vorging; None: schon länger."""
        if um < NACHGEREGELT:
            return None
        luecken = [*zip(self._luecken, _strecken(self._luecken, jetzt), strict=True)]
        # Bis in die Lücke zurück: Dann war sie nie so lang
        zu_lang = [(x, bis) for x, (von, bis) in luecken if von <= jetzt < bis]
        if not self._wach:
            # Bei einem Start geht sie eher nach, außer das Datum war kurz davor falsch
            falsch = um >= DATUM_FALSCH
            davor = [x for x, bis in zu_lang if self._zuletzt - bis < ERSTER_TAG]
            return davor[0] if falsch and davor else None
        genau = max(um / 100, NACHGEREGELT)
        vorgestellt = [
            x
            for x, (von, bis) in luecken
            if x.get("sprung") and abs(bis - von - um) <= genau
        ]
        # Lang genug war die letzte, und sie ist noch keinen Tag her
        letzte = [(x, s) for x, s in luecken if s[1] - s[0] >= NACHGEREGELT][-1:]
        eben = [
            x
            for x, (von, bis) in letzte
            if bis - von >= um and jetzt + um - bis < ERSTER_TAG
        ]
        moeglich = [*vorgestellt[::-1], *(x for x, _ in zu_lang), *eben]
        return moeglich[0] if moeglich else None

    def _uhr_vor(self, um: timedelta, jetzt: datetime) -> timedelta:
        """Die Uhr wurde vorgestellt, oder so lange lief hier nichts: eine Lücke.

        Wurde sie davor zurückgestellt, ging sie seitdem vielleicht nach. So startet ein
        Rechner ohne eigene Uhr mit einer alten Zeit. Dann gelten wieder die Zeiten von
        davor, und alles ist wie nach jedem anderen Neustart. Zurück kommt, was danach
        noch übrig ist: So lange stand der Rechner wohl still.
        """
        start = None
        while not start and self._ging_nach(um):
            # Das letzte zuerst, und genau dort, wo es eingetragen wurde
            sprung = self._spruenge.pop()
            vor = timedelta(seconds=sprung["vor"])
            teil = min(um, vor)
            um -= teil
            luecke = _zeit(sprung["luecke"]) if "luecke" in sprung else None
            self._verlegen(-teil, jetzt, nach=luecke)
            _verschieben(sprung, -teil)
            if vor - teil >= NACHGEREGELT:
                if luecke:
                    sprung.setdefault("ganz", sprung["vor"])
                sprung["vor"] = (vor - teil).total_seconds()
                self._spruenge.append(sprung)
            elif "start" in sprung:
                start = _zeit(sprung["start"])
        start = start or self._eben_gestartet()
        if start and um >= NACHGEREGELT:
            # Um den Rest war die Lücke beim Start länger
            self._verlegen(-um, jetzt, nach=start)
            return timedelta()
        if um >= KURZ:
            self._luecke(jetzt - um, jetzt, sprung=self._wach)
        return um

    def _ging_nach(self, um: timedelta) -> bool:
        """Ob das Vorstellen das letzte Zurückstellen aufhebt, wenigstens zum Teil.

        Am selben Tag gehört beides zusammen, auch in mehreren Schritten. Später stand
        eher der Rechner still, außer es passt genau oder das Datum war falsch.
        """
        if um < NACHGEREGELT or not self._spruenge:
            return False
        heute = self._zuletzt - ERSTER_TAG
        if gestartet := self._w.lauf.gestartet:
            heute = max(heute, gestartet)
        summe = zusammen = timedelta()
        start, frisch = self._eben_gestartet() is not None, True
        for sprung in reversed(self._spruenge):
            frisch = frisch and _zeit(sprung["bis"]) - summe >= heute
            vor = timedelta(seconds=sprung["vor"])
            summe += vor
            if vor >= DATUM_FALSCH and um >= summe - summe / 100:
                return True
            if frisch:
                zusammen = summe
                start = start or "start" in sprung
        if not self._wach:
            return False  # sonst war Home Assistant bloß so lange aus
        if zusammen:
            # Bei einem Start kommt dazu, wie lange der Rechner aus war
            return start or um <= zusammen + max(zusammen / 100, NACHGEREGELT)
        letztes = self._spruenge[-1]
        vor = timedelta(seconds=letztes["vor"])
        passt = abs(um - vor) <= max(vor / 100, NACHGEREGELT)
        return passt and "luecke" not in letztes

    def _eben_gestartet(self) -> datetime | None:
        """Wann die Lücke beim letzten Start begann, wenn der eben erst war."""
        starts = [x for x in self._luecken if "sprung" not in x]
        if not self._wach or not starts:
            return None
        ((von, bis),) = _strecken(starts[-1:], self._zuletzt)
        return von if self._zuletzt - bis < ERSTE_STUNDE else None

    def _luecke(self, von: datetime, bis: datetime, *, sprung: bool = False) -> None:
        neu = {"von": von.isoformat(), "bis": bis.isoformat()}
        if sprung:
            neu["sprung"] = True
        for davor in self._spruenge:
            davor.pop("ganz", None)
        self._luecken = [*self._aktuelle(self._luecken, von, LUECKEN - 1), neu]

    def _verlegen(
        self, um: timedelta, jetzt: datetime, nach: datetime | None = None
    ) -> None:
        """Alles rückt um so viel früher, oder nur, was nach einem Zeitpunkt war.

        Was noch läuft, begann nach der neuen Uhr entsprechend früher. Abgeschlossenes
        behält seine Uhrzeiten und merkt sich, wie weit sie damals vorging. So
        überschneidet sich nichts, obwohl es dieselben Uhrzeiten zweimal gibt.
        """

        def neu(zeit: datetime) -> datetime:
            return zeit - um if nach is None or zeit > nach else zeit

        self._seit = neu(_zeit(self._seit)).isoformat()
        self._zuletzt = neu(self._zuletzt)
        self._angelegt = {
            sensor.unique_id: neu(self._angelegt_am(sensor)).isoformat()
            for sensor in map(self._sensor, self._w.ampeln)
            if sensor
        }
        self._w.uhr_verstellt(neu)
        if self._wach and (start := self._w.lauf.gestartet):
            self._w.lauf.verlegen(neu(start) - start)
        self._spaeter_sichern(jetzt)
        listen = (*self._ausfaelle.values(), *self._pausen.values(), self._luecken)
        for a in chain(*listen):
            vor = a.get("vor", 0)
            danach = round(vor + um.total_seconds(), 6)
            if nach is None and a["bis"] and danach >= 0:
                a["vor"] = danach
                continue
            damals = timedelta(seconds=vor)
            for feld in ("von", "bis", "seit"):
                if zeit := a.get(feld):
                    a[feld] = (neu(_zeit(zeit) - damals) + damals).isoformat()

    def _angelegt_am(self, sensor: er.RegistryEntry) -> datetime:
        am = self._angelegt.get(sensor.unique_id)
        return _zeit(am) if am else sensor.created_at

    def heutig(self, zeit: datetime) -> datetime:
        """Eine Uhrzeit von früher, so wie die heutige Uhr sie gezeigt hätte."""
        vor = 0.0
        for sprung in reversed(self._spruenge):
            if "luecke" in sprung:
                continue  # da galt danach alles schon nach der heutigen
            if zeit >= _zeit(sprung["bis"]):
                break  # sie ist von danach, also auch nicht von noch früher
            vor += sprung["vor"]
        return zeit - timedelta(seconds=vor)

    def _sensor(self, key: str) -> er.RegistryEntry | None:
        registry = er.async_get(self._w.hass)
        entity_id = registry.async_get_entity_id("sensor", DOMAIN, key)
        return registry.async_get(entity_id) if entity_id else None

    # --- Auswerten -----------------------------------------------------------------

    def _aktuelle(
        self, liste: list[dict[str, Any]], jetzt: datetime, hoechstens: int = JE_AMPEL
    ) -> list[dict[str, Any]]:
        """Was im Speicher bleibt. Tagelange Lücken machen dafür nichts älter.

        Vielleicht stimmt bloß das Datum nicht. Dann wird es noch gebraucht.
        """
        luecken = (bis - von for von, bis in _strecken(self._luecken, jetzt))
        lange = sum((x for x in luecken if x >= DATUM_FALSCH), timedelta())
        return self._gueltige(liste, jetzt - lange, hoechstens)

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
        grenzen = [*map(self.heutig, tage), jetzt]
        luecken = _strecken(self._luecken, jetzt)
        if not self._wach:
            luecken.append((self._zuletzt, jetzt))
        ampeln, achse = [], {}
        for key, ampel in self._w.ampeln.items():
            with self._w.fuer_sich(ampel.name):
                if (sensor := self._sensor(key)) is None:
                    continue
                liste = self._gueltige(self._ausfaelle.get(key, []), jetzt)
                # Davor wurde nicht aufgezeichnet: nicht als „kein Ausfall“ ausgeben
                seit = max(_zeit(self._seit), self._angelegt_am(sensor))
                aktivitaet = self._w.lernen.aktivitaet.get(ampel.sub_id)
                if aktivitaet and aktivitaet.angelernt:
                    seit = max(seit, aktivitaet.angelernt)
                if len(liste) >= JE_AMPEL:
                    # frühere sind weggefallen
                    seit = max(seit, _strecken(liste[:1], jetzt)[0][0])
                zeitraeume = [
                    z
                    for z in self._zeitraeume(liste, seit, jetzt)
                    if z.bis > grenzen[0] or z.laeuft
                ]
                rot = [(z.von, z.bis) for z in zeitraeume]
                je_tag = {
                    i: round(dauer.total_seconds())
                    for i, dauer in enumerate(_je_tag(rot, grenzen))
                    if dauer
                }
                pausen, teilweise = self._ungeprueft(key, seit, jetzt)
                achse[sensor.entity_id] = {
                    "name": ampel.name,
                    "lernt": self._w.lernen.lernt_noch(ampel.sub_id),
                    "seit": seit.isoformat(),
                    "tage": je_tag,
                    **_quote(rot, [*luecken, *pausen], grenzen, teilweise),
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
                            z.zeile(grenzen[0]) for z in zeitraeume[-IM_BERICHT:][::-1]
                        ],
                    }
                )
        ampeln.sort(key=lambda a: (-a["anzahl"], -a["dauer"], a["name"].casefold()))
        return {
            "seit": max(self._seit, tage[0].isoformat()),
            "ampeln": ampeln,
            "zeitachse": {"heute": heute.isoformat(), "ampeln": achse},
        }

    def _ungeprueft(
        self, key: str, seit: datetime, jetzt: datetime
    ) -> tuple[list[Strecke], list[tuple[Strecke, float]]]:
        """Wann diese Ampel nicht überwacht wurde, auch vor ihrer Zeit.

        Getrennt davon, wo kurze Pausen verstreut liegen und welcher Anteil sie sind.
        """
        liste = self._pausen.get(key, [])
        pausen = []
        for (von, bis), pause in zip(_strecken(liste, jetzt), liste, strict=True):
            beginn = von
            if "seit" in pause:
                beginn -= _zeit(pause["von"]) - _zeit(pause["seit"])
            pausen.append((beginn, bis, bis - von))
        # Werden zwei Einträge einer, hat auch eine volle Liste kurz einen Platz frei
        if len(pausen) >= JE_AMPEL - 1:
            seit = max(seit, pausen[0][0])  # frühere sind weggefallen
        ganz = [(von, bis) for von, bis, dauer in pausen if dauer == bis - von]
        teilweise = [
            ((max(von, seit), bis), dauer / (bis - von))
            for von, bis, dauer in pausen
            if dauer < bis - von and seit < bis
        ]
        return [(dt_util.utc_from_timestamp(0), seit), *ganz], teilweise
