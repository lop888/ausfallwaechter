"""Geräte, die nachts ganz normal weg sind, zum Beispiel Wechselrichter.

Gemerkt wird nicht die Uhrzeit, sondern wie hoch die Sonne stand. Das passt im
Dezember wie im Juni. Eingeschaltet wird die Nachtruhe nur nach einer Rückfrage.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from astral.sun import elevation
from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.sun import get_astral_observer
from homeassistant.util import dt as dt_util

from .ampel import Ampel
from .const import DOMAIN, PRUEF_ZEITFENSTER, Grund

if TYPE_CHECKING:
    from .waechter import Waechter

DAUER = (timedelta(hours=2), timedelta(hours=20))
MITTE = -3.0  # in der Mitte des Ausfalls muss es Nacht sein
RAND = 8.0  # höher steht die Sonne an den Rändern einer Nacht nicht
RESERVE = 1.0
NACHZIEHEN = 4.0  # so weit darf ein trüber Tag die Grenze auf einmal verschieben
HOECHSTENS = RAND + RESERVE  # sonst wäre im Winter irgendwann der ganze Tag Nacht
VORGABE = 5.0  # ohne vorherige Beobachtung


class Nacht:
    """Grenzen je Ampel, offene Fragen und was abgelehnt wurde."""

    def __init__(self, waechter: Waechter) -> None:
        self._w = waechter
        self._jetzt: tuple[datetime | None, float] = (None, 0.0)
        self.grenzen: dict[str, float] = {}
        self.fragen: dict[str, dict[str, Any]] = {}
        self._nein: set[str] = set()

    def laden(self, daten: dict[str, Any], gueltig: set[str]) -> None:
        self.grenzen = {
            k: min(v, HOECHSTENS)
            for k, v in daten.get("grenzen", {}).items()
            if k in gueltig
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
            self._jetzt = (zeit, elevation(get_astral_observer(self._w.hass), zeit))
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
        neu = min(round(hoehe + RESERVE, 1), HOECHSTENS)
        self.grenzen[key] = max(grenze, neu)
        return neu > grenze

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

    def ausfall_zu_ende(
        self, ampel: Ampel, ausfall: dict[str, Any], jetzt: datetime
    ) -> None:
        """Aus dem Verlauf: Ein Ausfall ist vorbei oder ging in die Nacht über."""
        if ausfall["grund"] not in (Grund.OFFLINE, Grund.UNBEKANNT, Grund.FEHLT):
            return
        # Für die Nacht zählt, wann das Gerät wirklich wegging, egal wer schuld war
        weg_seit = ausfall.get("seit", ausfall["von"])
        von = dt_util.parse_datetime(weg_seit, raise_on_error=True)
        if ampel.key in self.grenzen:
            # Stand die Sonne dazwischen höher, war das Gerät über Mittag weg
            mitte = self.hoehe(von + (jetzt - von) / 2)
            abends = ampel.roh.grund is Grund.GEPLANT_OFFLINE and mitte <= self.hoehe(
                von
            )
            morgens = (
                ampel.nacht_bis
                and von - ampel.nacht_bis < timedelta(minutes=1)
                and mitte <= self.hoehe(jetzt)
            )
            neu = (abends and self.nachziehen(ampel.key, von)) or (
                morgens and self.nachziehen(ampel.key, jetzt)
            )
        else:
            neu = PRUEF_ZEITFENSTER not in ampel.regel.pruefungen and (
                self.ausfall_war(ampel.key, von, jetzt)
            )
        if neu:
            self._w.spaeter_speichern()

    @callback
    def nachts_offline(self, ampel: Ampel, *, normal: bool) -> None:
        """Antwort auf die Nachfrage, oder von Hand gesetzt."""
        self.antwort(ampel.key, normal=normal)
        ampel.nacht_bis = None
        self._w.spaeter_speichern()
        self._w.pruefen([ampel])
        self._w.gesamt_melden()

    @callback
    def nachfragen(self) -> list[dict[str, Any]]:
        """Ampeln, die über Nacht weg waren, für das Board."""
        registry = er.async_get(self._w.hass)
        erg = []
        for key, frage in self.fragen.items():
            entity_id = registry.async_get_entity_id("sensor", DOMAIN, key)
            if entity_id:
                erg.append(
                    {
                        "entity_id": entity_id,
                        "name": self._w.ampeln[key].name,
                        "von": frage["von"],
                        "bis": frage["bis"],
                    }
                )
        return sorted(erg, key=lambda f: f["name"].casefold())
