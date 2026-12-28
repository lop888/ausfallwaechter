"""Geräte, die nachts ganz normal weg sind, zum Beispiel Wechselrichter.

Gemerkt wird nicht die Uhrzeit, sondern wie hoch die Sonne stand. Das passt im
Dezember wie im Juni. Eingeschaltet wird die Nachtruhe nur nach einer Rückfrage.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from astral.sun import elevation
from homeassistant.core import HomeAssistant
from homeassistant.helpers.sun import get_astral_observer

DAUER = (timedelta(hours=2), timedelta(hours=20))
MITTE = -3.0  # in der Mitte des Ausfalls muss es Nacht sein
RAND = 8.0  # höher steht die Sonne an den Rändern einer Nacht nicht
RESERVE = 1.0
NACHZIEHEN = 4.0  # so weit darf ein trüber Tag die Grenze auf einmal verschieben
VORGABE = 5.0  # ohne vorherige Beobachtung


class Nacht:
    """Grenzen je Ampel, offene Fragen und was abgelehnt wurde."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._hass = hass
        self._jetzt: tuple[datetime | None, float] = (None, 0.0)
        self.grenzen: dict[str, float] = {}
        self.fragen: dict[str, dict[str, Any]] = {}
        self._nein: set[str] = set()

    def laden(self, daten: dict[str, Any], gueltig: set[str]) -> None:
        self.grenzen = {
            k: v for k, v in daten.get("grenzen", {}).items() if k in gueltig
        }
        self.fragen = {k: v for k, v in daten.get("fragen", {}).items() if k in gueltig}
        self._nein = set(daten.get("nein", [])) & gueltig

    def daten(self) -> dict[str, Any]:
        return {
            "grenzen": self.grenzen,
            "fragen": self.fragen,
            "nein": sorted(self._nein),
        }

    def hoehe(self, zeit: datetime) -> float:
        """Sonnenhöhe in Grad; für denselben Augenblick nur einmal gerechnet."""
        zeit = zeit.replace(second=0, microsecond=0)
        if self._jetzt[0] != zeit:
            self._jetzt = (zeit, elevation(get_astral_observer(self._hass), zeit))
        return self._jetzt[1]

    def ruht(self, key: str, zeit: datetime) -> bool:
        grenze = self.grenzen.get(key)
        return grenze is not None and self.hoehe(zeit) < grenze

    def ausfall_war(self, key: str, von: datetime, bis: datetime) -> bool:
        """Sah der Ausfall nach Nacht aus? Dann eine Frage vormerken."""
        if key in self._nein or key in self.grenzen:
            return False
        if not DAUER[0] <= bis - von <= DAUER[1]:
            return False
        rand = max(self.hoehe(von), self.hoehe(bis))
        if rand > RAND or self.hoehe(von + (bis - von) / 2) > MITTE:
            return False
        self.fragen[key] = {
            "von": von.isoformat(),
            "bis": bis.isoformat(),
            "grenze": round(rand + RESERVE, 1),
        }
        return True

    def nachziehen(self, key: str, zeit: datetime) -> bool:
        """Das Gerät ging früher oder kam später als gedacht, direkt an der Nacht."""
        grenze, hoehe = self.grenzen[key], self.hoehe(zeit)
        if not grenze <= hoehe <= grenze + NACHZIEHEN:
            return False
        self.grenzen[key] = round(hoehe + RESERVE, 1)
        return True

    def antwort(self, key: str, *, normal: bool) -> None:
        frage = self.fragen.pop(key, None)
        if normal:
            # Ohne offene Frage: Eine schon beobachtete Grenze bleibt, wie sie ist
            bisher = self.grenzen.get(key, VORGABE)
            self.grenzen[key] = frage["grenze"] if frage else bisher
            self._nein.discard(key)
        else:
            self.grenzen.pop(key, None)
            self._nein.add(key)
