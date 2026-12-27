"""Starten und Beenden von Home Assistant erkennen.

Der Stand gilt für den ganzen Prozess. Er überlebt deshalb das Neuladen der
Integration und liegt in hass.data statt im Haupteintrag.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from homeassistant.core import CoreState, HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util
from homeassistant.util.hass_dict import HassKey

from .const import DOMAIN


@dataclass
class Lauf:
    """Dieser Lauf von Home Assistant und das Ende des vorigen."""

    miterlebt: bool  # False: HA Monitoring kam erst im laufenden Betrieb dazu
    gestartet: datetime | None = None
    letztes_ende: datetime | None = None
    sauber: bool | None = None  # None: nicht bekannt
    beginn: datetime | None = None  # Start des Prozesses, nur wenn miterlebt
    erste: dict[str, float] = field(default_factory=dict)  # Sekunden bis zum Wert
    gemessen: bool = False

    def bereit_ab(self, anlauf: timedelta) -> datetime | None:
        """Ab wann Ausfälle zählen; None heißt noch offen."""
        return self.gestartet + anlauf if self.gestartet else None


LAUF: HassKey[Lauf] = HassKey(f"{DOMAIN}_lauf")


def speicher(hass: HomeAssistant, entry_id: str) -> Store[dict[str, Any]]:
    return Store(hass, 1, f"{DOMAIN}.{entry_id}")


def lauf_holen(hass: HomeAssistant, gespeichert: dict[str, Any]) -> tuple[Lauf, bool]:
    """Stand dieses Laufs; das Zweite sagt, ob er gerade erst begonnen hat."""
    if lauf := hass.data.get(LAUF):
        return lauf, False
    if hass.state is CoreState.running:
        # Eben erst eingerichtet oder aktiviert: HA läuft längst, nichts abwarten
        lauf = Lauf(miterlebt=False)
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
