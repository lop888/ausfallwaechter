"""„Weiß ich schon“: Was bekannt ist, wird nicht mehr gemeldet, bis es behoben ist."""

from __future__ import annotations

from collections.abc import Callable, Container
from dataclasses import replace
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from homeassistant.core import callback
from homeassistant.util import dt as dt_util

from .ampel import Ampel
from .const import Grund, Status
from .regeln import Ergebnis

if TYPE_CHECKING:
    from .waechter import Waechter


class Bestaetigungen:
    """Welche Ampeln jemand bestätigt hat und bis wann das gilt."""

    def __init__(self, waechter: Waechter) -> None:
        self._w = waechter
        self.bekannt: dict[str, datetime | None] = {}  # Ampel → bis; None: bis behoben

    def laden(self, daten: dict[str, str], gueltig: Container[str]) -> None:
        self.bekannt = {
            k: dt_util.parse_datetime(v) if v else None
            for k, v in daten.items()
            if k in gueltig
        }

    def daten(self) -> dict[str, str]:
        return {k: b.isoformat() if b else "" for k, b in self.bekannt.items()}

    def uhr_verstellt(self, neu: Callable[[datetime], datetime]) -> None:
        self.bekannt = {k: bis and neu(bis) for k, bis in self.bekannt.items()}

    def bestaetigt(self, ampel: Ampel, jetzt: datetime, bereit: bool) -> Ergebnis:
        """Der Stand der Ampel: blau statt gelb oder rot, solange es bekannt ist."""
        if ampel.key not in self.bekannt:
            return ampel.roh
        bis = self.bekannt[ampel.key]
        erholt = ampel.roh.status is Status.OK
        if ampel.roh.grund in (Grund.AUSSERHALB, Grund.AUSGESCHALTET):
            # Gemeldet wird gerade nichts, aber behoben ist es trotzdem
            erholt = self._w.laeuft_wieder(ampel, jetzt)
        erholt = erholt and bereit
        if erholt or (bis and jetzt >= bis):
            del self.bekannt[ampel.key]
            self._w.spaeter_speichern()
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
        self._w.spaeter_speichern()
        self._w.pruefen([ampel])

    @callback
    def wieder_melden(self, ampel: Ampel) -> None:
        if ampel.key in self.bekannt:
            del self.bekannt[ampel.key]
            self._w.spaeter_speichern()
            self._w.pruefen([ampel])
