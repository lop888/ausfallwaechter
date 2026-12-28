"""Starten und Beenden von Home Assistant erkennen.

Der Stand gilt für den ganzen Prozess. Er überlebt deshalb das Neuladen der
Integration und liegt in hass.data statt im Haupteintrag.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from time import monotonic
from typing import Any, NamedTuple

from homeassistant.core import CoreState, HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util
from homeassistant.util.hass_dict import HassKey

from .const import DOMAIN

NACHGEREGELT = timedelta(seconds=1)  # kleinere Schritte der Uhr gleichen sich aus
VERSTELLT = 100  # so viele Male reichen, um das Alter eines Werts zu kennen


class Verstellt(NamedTuple):
    """Einmal wurde die Uhr verstellt."""

    danach: datetime  # was sie danach frühestens zeigte
    davor: datetime  # was sie davor zuletzt zeigte
    um: timedelta  # um so viel vor; negativ: zurück
    stand: timedelta  # so viel davon stand in Wirklichkeit der Rechner still


@dataclass
class Lauf:
    """Dieser Lauf von Home Assistant und das Ende des vorigen."""

    miterlebt: bool  # False: kam erst im laufenden Betrieb dazu
    gestartet: datetime | None = None
    letztes_ende: datetime | None = None
    sauber: bool | None = None  # None: nicht bekannt
    beginn: datetime | None = None  # Start des Prozesses, nur wenn miterlebt
    erste: dict[str, float] = field(default_factory=dict)  # Sekunden bis zum Wert
    gemessen: bool = False
    bereit: bool = False  # Anlaufzeit vorbei; das bleibt so, was die Uhr auch macht
    verlauf: bool = False  # ob der Verlauf in diesem Lauf schon mitschreibt
    verstellt: list[Verstellt] = field(default_factory=list)
    # Ausfälle, die schon beim Anlaufen endeten, und der Stand von monotonic() dabei
    beendet: dict[str, float] = field(default_factory=dict)

    def __post_init__(self) -> None:
        # Bei der letzten Prüfung: die Uhrzeit und die Uhr, die niemand verstellt
        self._uhr, self._lief = dt_util.utcnow(), monotonic()
        self.angefangen = self._lief

    def bereit_ab(self, anlauf: timedelta) -> datetime | None:
        """Ab wann Ausfälle zählen; None heißt noch offen."""
        return self.gestartet + anlauf if self.gestartet else None

    def starten(self, jetzt: datetime) -> None:
        """Home Assistant ist fertig gestartet."""
        self._uhr_lesen(jetzt)
        self.gestartet = jetzt

    def anlaufen(self, jetzt: datetime, anlauf: timedelta) -> None:
        """Vor jeder Prüfung, bis die Anlaufzeit vorbei ist."""
        self._uhr_lesen(jetzt)
        ab = self.bereit_ab(anlauf)
        self.bereit = ab is not None and jetzt >= ab

    def _uhr_lesen(self, jetzt: datetime) -> None:
        """Oft bekommt ein Rechner die richtige Uhrzeit erst, während alles anläuft.

        Es gilt, wie viel Zeit wirklich verging. Sonst wäre die Anlaufzeit auf einmal
        vorbei, und was noch lädt, gälte als seit Stunden ausgefallen.
        """
        lief, self._lief = self._lief, monotonic()
        vergangen = timedelta(seconds=max(self._lief - lief, 0))
        um = jetzt - self._uhr - vergangen
        self._uhr = jetzt
        if abs(um) >= NACHGEREGELT:
            self.verlegen(um)
            self.merken(um, jetzt, vergangen)

    def verlegen(self, um: timedelta) -> None:
        """Die Uhr wurde verstellt: Der Start ist trotzdem so lange her wie bisher."""
        if self.beginn:
            self.beginn += um
        if self.gestartet:
            self.gestartet += um

    def merken(
        self,
        um: timedelta,
        jetzt: datetime,
        vergangen: timedelta,
        stand: timedelta = timedelta(),
    ) -> None:
        """Die Uhr wurde um so viel vorgestellt, oder zurück, wenn es negativ ist.

        vergangen: seit der letzten Prüfung; irgendwann in dieser Zeit war es
        stand: so viel davon stand in Wirklichkeit der Rechner still. Negativ: So viel
        weniger als bisher gedacht, in dieser Zeit ging also die Uhr vor
        """
        for i in range(len(self.verstellt) - 1, -1, -1):
            if stand >= timedelta():
                break
            teil = min(self.verstellt[i].stand, -stand)
            stand += teil
            bisher = self.verstellt[i]
            self.verstellt[i] = bisher._replace(stand=bisher.stand - teil)
        davor, danach = jetzt - um, jetzt - vergangen
        if um > timedelta():
            danach = max(danach, davor + timedelta.resolution)
        neu = Verstellt(danach, davor, um, max(stand, timedelta()))
        self.verstellt = [*self.verstellt[1 - VERSTELLT :], neu]

    def heutig(
        self, zeit: datetime, jetzt: datetime, *, still: bool = False
    ) -> datetime:
        """Eine Uhrzeit aus diesem Lauf, so wie die heutige Uhr sie gezeigt hätte.

        Home Assistant merkt sich zu jedem Wert, was die Uhr bei der letzten Änderung
        zeigte. Ging sie da falsch, sähe er zu alt aus oder käme erst noch. Gab es die
        Uhrzeit zweimal, gilt die spätere: lieber zu spät gemeldet als zu früh.

        still: Stand der Rechner still, zählt das auch nicht. Der Wert konnte sich
        solange nicht ändern.
        """
        dazu, bis = timedelta(), jetzt
        for mal in reversed(self.verstellt):
            if mal.danach <= zeit <= bis:
                break
            dazu += mal.um if still else mal.um - mal.stand
            bis = mal.davor
        return zeit + dazu


LAUF: HassKey[Lauf] = HassKey(f"{DOMAIN}_lauf")


def speicher(hass: HomeAssistant, entry_id: str) -> Store[dict[str, Any]]:
    return Store(hass, 1, f"{DOMAIN}.{entry_id}")


def lauf_holen(hass: HomeAssistant, gespeichert: dict[str, Any]) -> tuple[Lauf, bool]:
    """Stand dieses Laufs; das Zweite sagt, ob er gerade erst begonnen hat."""
    if lauf := hass.data.get(LAUF):
        return lauf, False
    if hass.state is CoreState.running:
        # Eben erst eingerichtet oder aktiviert: HA läuft längst, nichts abwarten
        lauf = Lauf(miterlebt=False, bereit=True)
    else:
        ende = gespeichert.get("ende")
        sauber = None
        if ende:
            sauber = True
        elif gespeichert.get("laeuft"):
            sauber = False
        lauf = Lauf(
            miterlebt=True,
            letztes_ende=dt_util.parse_datetime(ende) if ende else None,
            sauber=sauber,
        )
    hass.data[LAUF] = lauf
    return lauf, True
