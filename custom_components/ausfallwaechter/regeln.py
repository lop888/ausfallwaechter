"""Die Regeln: reine Rechnung ohne Home Assistant dahinter, dadurch gut prüfbar."""

from __future__ import annotations

from bisect import bisect_left
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from math import isfinite
from typing import Any, NamedTuple

from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import State
from homeassistant.util import dt as dt_util

from .const import (
    CONF_AUSSETZER,
    CONF_BIS,
    CONF_ERNEUERN,
    CONF_MAX,
    CONF_MELDEZEIT,
    CONF_MIN,
    CONF_MODUS,
    CONF_PRUEFUNGEN,
    CONF_UNVERAENDERT,
    CONF_VON,
    CONF_WERTE_GUT,
    CONF_WERTE_SCHLECHT,
    CONF_ZEIT_AUTO,
    CONF_ZWECK,
    MODUS_LERNEN,
    PRUEF_BEREICH,
    PRUEF_OFFLINE,
    PRUEF_UNBEKANNT,
    PRUEF_UNVERAENDERT,
    PRUEF_WERT,
    PRUEF_ZEITFENSTER,
    ZWECK_ENTITAET,
    Grund,
    Status,
)

DAUER_MAX = timedelta(days=36_500)  # 100 Jahre: praktisch nie, aber noch ein Datum
AUSSETZER_MAX = 60 * 60  # länger ist kein Aussetzer mehr, sondern ein Ausfall
PRUEFZEIT_MIN = 5 * 60  # darunter gäbe schon ein kurzes Stocken Gelb
PRUEFZEIT_MAX = 24 * 60 * 60
# Welche Prüfung es meldet, wenn eine Entität weg ist
WEG = {STATE_UNAVAILABLE: PRUEF_OFFLINE, STATE_UNKNOWN: PRUEF_UNBEKANNT}


def dauer(wert: Mapping[str, float] | None) -> timedelta:
    """Angabe aus dem Dauer-Feld; leere Teile zählen als null.

    Ab DAUER_MAX lehnen der Dialog und die Aktion „zeiten“ sie ab. Steht so etwas
    schon in einem Profil, wird es gekürzt: Sonst fiele die ganze Überwachung aus.
    """
    zeit = timedelta(**{k: v or 0 for k, v in (wert or {}).items()})
    return min(zeit, DAUER_MAX)


def lernt_selbst(daten: Mapping[str, Any]) -> bool:
    """Ob das Profil überhaupt lernen darf; „manuell“ schaltet alles davon ab."""
    return daten.get(CONF_MODUS, MODUS_LERNEN) == MODUS_LERNEN


def aussetzer_lernen(daten: Mapping[str, Any]) -> bool:
    return lernt_selbst(daten) and bool(daten.get(CONF_AUSSETZER))


def erneuern_tage(daten: Mapping[str, Any]) -> int:
    """Alle wie viele Tage die aktivsten Werte neu gewählt werden; 0 heißt nie.

    Nur wo die Entitäten bloße Anzeiger sind. Werte und Grenzen gelten dagegen für
    eine ganz bestimmte Entität, da darf nichts getauscht werden.
    """
    if not lernt_selbst(daten) or daten[CONF_ZWECK] == ZWECK_ENTITAET:
        return 0
    if {PRUEF_WERT, PRUEF_BEREICH} & set(daten[CONF_PRUEFUNGEN]):
        return 0
    return int(daten.get(CONF_ERNEUERN, 0))


def zeit_automatisch(daten: Mapping[str, Any]) -> bool:
    """Ob der Ausfallwächter selbst lernt, wie lange ein Wert stillstehen darf."""
    return (
        lernt_selbst(daten)
        and PRUEF_UNVERAENDERT in daten[CONF_PRUEFUNGEN]
        and bool(daten.get(CONF_ZEIT_AUTO))
    )


def pruefzeit(pausen: Iterable[float]) -> timedelta | None:
    """Erlaubter Stillstand: das Doppelte der längsten normalen Pause je Wert.

    Weil ein bewegter Wert für die ganze Gruppe genügt, zählt der lebhafteste. Steht
    auch der oft einen halben Tag, sagt Stillstand nichts aus: None, nicht prüfen.
    """
    pause = min(pausen, default=None)
    if pause is None or pause * 2 > PRUEFZEIT_MAX:
        return None
    return timedelta(seconds=round(max(pause * 2, PRUEFZEIT_MIN)))


def meldezeit(fest: timedelta, aussetzer: Iterable[float]) -> timedelta:
    """Die eingestellte Meldezeit, oder mehr, wenn längere Aussetzer üblich sind."""
    if (laengster := max(aussetzer, default=None)) is None:
        return fest
    return max(fest, timedelta(seconds=round(laengster * 1.5)))


def als_dauer(zeit: timedelta) -> dict[str, int]:
    """Gegenstück zu dauer(), so wie die Oberfläche es speichert."""
    minuten, sekunden = divmod(round(zeit.total_seconds()), 60)
    stunden, minuten = divmod(minuten, 60)
    tage, stunden = divmod(stunden, 24)
    return {"days": tage, "hours": stunden, "minutes": minuten, "seconds": sekunden}


def _norm(werte: Iterable[str] | None) -> frozenset[str]:
    """Zum Vergleichen; leere Einträge zählen wie im Dialog nicht."""
    return frozenset(w.strip().casefold() for w in werte or () if w.strip())


def _umstellung(von: datetime, bis: datetime) -> datetime:
    """Wann dazwischen die Uhr umgestellt wurde. Das passiert zur vollen Sekunde."""
    von = von.replace(microsecond=0)
    neu = dt_util.as_local(bis).utcoffset()

    def danach(sekunden: int) -> bool:
        return dt_util.as_local(von + timedelta(seconds=sekunden)).utcoffset() == neu

    alle = range(int((bis - von).total_seconds()) + 1)
    return von + timedelta(seconds=bisect_left(alle, True, key=danach))


class Fenster(NamedTuple):
    """Ein Zeitfenster an jedem Tag, auch über Mitternacht.

    Offen ist es allein nach der Uhrzeit. Die Zeitumstellung kann es deshalb öffnen und
    schließen, und im Herbst öffnet es manchmal zweimal.
    """

    von: time
    bis: time

    def offen(self, zeit: datetime) -> bool:
        uhr = dt_util.as_local(zeit).time()
        if self.von < self.bis:
            return self.von <= uhr < self.bis
        return uhr >= self.von or uhr < self.bis

    def seit(self, jetzt: datetime) -> datetime:
        """Seit wann (UTC) es ohne Unterbrechung offen ist. Jetzt ist es das."""
        lokal = dt_util.as_local(jetzt)
        uhr = lokal.replace(tzinfo=None)
        beginn = jetzt - (uhr - datetime.combine(uhr, self.von)) % timedelta(days=1)
        davor = beginn - timedelta.resolution
        if dt_util.as_local(davor).utcoffset() == lokal.utcoffset():
            return beginn
        # Seitdem wurde die Uhr umgestellt. War es davor zu, ging es genau dabei auf
        umgestellt = _umstellung(davor, jetzt)
        davor = umgestellt - timedelta.resolution
        return self.seit(davor) if self.offen(davor) else umgestellt


@dataclass(frozen=True)
class Regel:
    """Was ein Profil prüft."""

    pruefungen: frozenset[str]
    meldezeit: timedelta = timedelta()
    gut: frozenset[str] = frozenset()
    schlecht: frozenset[str] = frozenset()
    min: float | None = None
    max: float | None = None
    unveraendert: timedelta = timedelta()
    von: time | None = None
    bis: time | None = None

    @classmethod
    def aus(cls, daten: Mapping[str, Any]) -> Regel:
        zeiten = {
            feld: dt_util.parse_time(daten[feld]) if daten.get(feld) else None
            for feld in (CONF_VON, CONF_BIS)
        }
        return cls(
            pruefungen=frozenset(daten[CONF_PRUEFUNGEN]),
            meldezeit=dauer(daten.get(CONF_MELDEZEIT)),
            gut=_norm(daten.get(CONF_WERTE_GUT)),
            schlecht=_norm(daten.get(CONF_WERTE_SCHLECHT)),
            min=daten.get(CONF_MIN),
            max=daten.get(CONF_MAX),
            unveraendert=dauer(daten.get(CONF_UNVERAENDERT)),
            von=zeiten[CONF_VON],
            bis=zeiten[CONF_BIS],
        )

    def fenster(self, jetzt: datetime) -> tuple[bool, datetime | None]:
        """Ob gerade geprüft wird und seit wann (UTC)."""
        if PRUEF_ZEITFENSTER not in self.pruefungen or not self.von or not self.bis:
            return True, None
        fenster = Fenster(self.von, self.bis)
        if not fenster.offen(jetzt):
            return False, None
        return True, fenster.seit(dt_util.as_utc(jetzt))


@dataclass(frozen=True)
class Befund:
    """Ergebnis der Prüfung einer Entität in diesem Augenblick."""

    grund: Grund | None = None
    seit: datetime | None = None
    pause: bool = False


def pruefe(
    regel: Regel,
    state: State | None,
    jetzt: datetime,
    ab: datetime | None,
    *,
    geaendert: datetime | None = None,
    still_seit: datetime | None = None,
) -> Befund:
    """Eine Entität prüfen.

    ab: früher zählt nichts (Beginn des Zeitfensters, Ende der Anlaufzeit).
    geaendert, still_seit: seit wann der Zustand so ist und der Wert stillsteht, falls
    die Uhr seitdem verstellt wurde.
    """

    def seit(zeit: datetime) -> datetime:
        return min(max(zeit, ab) if ab else zeit, jetzt)

    if state is None:
        if PRUEF_OFFLINE in regel.pruefungen:
            return Befund(Grund.FEHLT, jetzt)
        return Befund(Grund.KEIN_WERT, pause=True)
    geaendert = geaendert or state.last_changed
    for zustand, pruefung, grund in (
        (STATE_UNAVAILABLE, PRUEF_OFFLINE, Grund.OFFLINE),
        (STATE_UNKNOWN, PRUEF_UNBEKANNT, Grund.UNBEKANNT),
    ):
        if state.state == zustand:
            if pruefung in regel.pruefungen:
                return Befund(grund, seit(geaendert))
            return Befund(Grund.KEIN_WERT, pause=True)

    if PRUEF_WERT in regel.pruefungen:
        wert = state.state.strip().casefold()
        if wert in regel.schlecht or (regel.gut and wert not in regel.gut):
            return Befund(Grund.WERT, seit(geaendert))
    if PRUEF_BEREICH in regel.pruefungen:
        if grund_bereich := _bereich(regel, state.state):
            return Befund(grund_bereich, seit(geaendert))
    if PRUEF_UNVERAENDERT in regel.pruefungen:
        faellig = seit(still_seit or geaendert) + regel.unveraendert
        if jetzt >= faellig:
            return Befund(Grund.UNVERAENDERT, faellig)
    return Befund()


def vermisst(regel: Regel, state: State | None) -> bool:
    """Ob eine Entität weg ist und die Regel das auch prüft."""
    return WEG.get(state.state if state else STATE_UNAVAILABLE) in regel.pruefungen


def _bereich(regel: Regel, wert: str) -> Grund | None:
    try:
        zahl = float(wert)
    except ValueError:
        return Grund.KEINE_ZAHL
    if not isfinite(zahl):
        return Grund.KEINE_ZAHL
    if regel.min is not None and zahl < regel.min:
        return Grund.ZU_NIEDRIG
    if regel.max is not None and zahl > regel.max:
        return Grund.ZU_HOCH
    return None


@dataclass(frozen=True)
class Ergebnis:
    """Stand einer Entität oder einer ganzen Ampel."""

    status: Status
    grund: Grund | None = None
    seit: datetime | None = None
    meldung_ab: datetime | None = None
    wert: str | None = None
    entitaet: str | None = None  # an welcher Entität es erkannt wurde
    ursache: str | None = None  # Name der Ampel, die schuld ist
    bekannt_bis: datetime | None = None
    einheit: str = ""  # zum Wert, für die Meldung


def zusammenfassen(teile: list[Ergebnis]) -> Ergebnis:
    """Mehrere Anzeiger derselben Integration zu einem Schluss verbinden.

    Offline ist die Integration erst, wenn kein geprüfter Anzeiger mehr lebt.
    Umgekehrt genügt ein Wert, der sich noch ändert: Dann lebt sie, auch wenn
    andere Werte stillstehen, weil sie sich von Natur aus kaum ändern.
    """
    if len(teile) == 1:
        return teile[0]
    geprueft = [t for t in teile if t.status is not Status.PAUSE]
    if not geprueft:
        return teile[0]
    still = [t for t in geprueft if t.grund is Grund.UNVERAENDERT]
    if still and any(t.status is Status.OK for t in geprueft):
        geprueft = [t for t in geprueft if t.grund is not Grund.UNVERAENDERT]
        still = []
    if len(still) == len(geprueft):
        return max(still, key=_seit)
    rot = [t for t in geprueft if t.status is Status.AUSFALL]
    if len(rot) == len(geprueft):
        return max(rot, key=_seit)  # erst mit dem letzten war sie ganz weg
    if start := [t for t in geprueft if t.status is Status.START]:
        return start[0]
    auffaellig = [t for t in geprueft if t.status is not Status.OK]
    if not auffaellig:
        return geprueft[0]
    erster = min(auffaellig, key=_seit)
    if len(auffaellig) == len(geprueft) and not still:
        # Alle weg, aber noch nicht alle lange genug
        letzter = max(auffaellig, key=lambda t: t.meldung_ab or _seit(t))
        return Ergebnis(
            Status.GESTOERT,
            letzter.grund,
            max(_seit(t) for t in auffaellig),
            letzter.meldung_ab,
            letzter.wert,
            letzter.entitaet,
            einheit=letzter.einheit,
        )
    return Ergebnis(
        Status.GESTOERT,
        Grund.TEILWEISE,
        erster.seit,
        None,
        erster.wert,
        erster.entitaet,
        einheit=erster.einheit,
    )


def _seit(ergebnis: Ergebnis) -> datetime:
    assert ergebnis.seit is not None  # rot und gelb haben immer einen Beginn
    return ergebnis.seit
