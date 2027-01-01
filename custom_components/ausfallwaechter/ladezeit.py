"""Wie lange nach dem Start jede Integration braucht, bis ihre Werte da sind.

Gemessen wird vom Start des Prozesses bis zum ersten gültigen Zustand.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from . import gespeichertes
from .ampel import Ampel
from .const import DOMAIN, Grund

if TYPE_CHECKING:
    from .waechter import Waechter

AUFHEBEN = 10  # so viele Starts bleiben gespeichert
# Wer so lange nach dem Start nichts liefert, gilt für diesen Start als nicht geladen
GRENZE = timedelta(minutes=10)


def prozessbeginn() -> datetime:
    """Wann dieser Home-Assistant-Prozess gestartet wurde (blockiert kurz)."""
    jetzt = dt_util.utcnow()
    try:
        # Feld 22 hinter dem Namen, der selbst Klammern enthalten darf
        stat = Path("/proc/self/stat").read_text().rpartition(")")[2].split()
        laufzeit = float(Path("/proc/uptime").read_text().split()[0])
        alter = laufzeit - int(stat[19]) / os.sysconf("SC_CLK_TCK")
    except OSError, ValueError, IndexError:
        return jetzt
    return jetzt - timedelta(seconds=max(alter, 0))


def speicher(hass: HomeAssistant, entry_id: str) -> Store[dict[str, Any]]:
    return Store(hass, 1, f"{DOMAIN}.{entry_id}.ladezeiten")


def _laengste(teile: list[dict[str, Any]]) -> float | None:
    return max((t["dauer"] for t in teile if t["dauer"] is not None), default=None)


def _rang(teil: dict[str, Any]) -> tuple[bool, float, str]:
    """Nicht Geladenes zuerst, dann das Langsamste."""
    offen = bool(teil.get("offen", teil["dauer"] is None))
    return (not offen, -(teil["dauer"] or 0), teil["name"].casefold())


class Ladezeiten:
    """Misst diesen Start und bewahrt die letzten auf."""

    def __init__(self, waechter: Waechter) -> None:
        self._w = waechter
        self._speicher = speicher(waechter.hass, waechter.entry.entry_id)
        self.verlauf: list[dict[str, Any]] = []
        self._wartet_auf: str | None = None  # eine genügt, solange sie fehlt

    async def async_laden(self) -> None:
        daten = await gespeichertes.lesen(
            self._w.hass, self._speicher, gespeichertes.LADEZEITEN
        )
        self.verlauf = daten.get("verlauf", [])

    @property
    def misst(self) -> bool:
        lauf = self._w.lauf
        return lauf.beginn is not None and not lauf.gemessen

    def messen(self, ampeln: list[Ampel], jetzt: datetime) -> bool:
        """Bei jeder Prüfung. True heißt: Eben ist die Messung fertig geworden."""
        if not self.misst:
            return False
        for ampel in ampeln:
            for entity_id in ampel.entitaeten:
                self.erfassen(entity_id, self._w.hass.states.get(entity_id))
        return self.pruefen(jetzt)

    def erfassen(self, entity_id: str, state: State | None) -> None:
        """Den ersten gültigen Zustand einer Entität festhalten."""
        lauf = self._w.lauf
        if (
            state is None
            or entity_id in lauf.erste
            or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN)
        ):
            return
        assert lauf.beginn is not None
        # Ging die Uhr bis eben vor, käme der Wert sonst aus der Zukunft
        da = min(state.last_changed, dt_util.utcnow())
        dauer = (da - lauf.beginn).total_seconds()
        lauf.erste[entity_id] = round(max(dauer, 0), 1)

    def pruefen(self, jetzt: datetime) -> bool:
        """Messung beenden, sobald alles da ist oder die Zeit um ist.

        Das läuft bei jeder Änderung. Den ganzen Bericht braucht es erst am Ende.
        """
        gestartet = self._w.lauf.gestartet
        if not self.misst or gestartet is None:
            return False
        if jetzt < gestartet + GRENZE and self._wartet():
            return False
        self._abschliessen(self.bericht())
        return True

    def _wartet(self) -> bool:
        """Ob noch etwas fehlt. Dafür genügt eine Entität, bis auch sie da ist."""
        if self._wartet_auf is None or not self._fehlt(self._wartet_auf):
            self._wartet_auf = next(filter(self._fehlt, self._w.je_entitaet), None)
        return self._wartet_auf is not None

    def _fehlt(self, entity_id: str) -> bool:
        return entity_id not in self._w.lauf.erste and not all(self._gruende(entity_id))

    def _gruende(self, entity_id: str) -> list[Grund | None]:
        """Je Ampel, warum die Entität nicht zählt. Das kann sich jederzeit ändern."""
        beginn = self._w.lauf.beginn
        assert beginn is not None
        return [
            self._nicht_bewertet(ampel, entity_id, beginn)
            for ampel in self._w.je_entitaet[entity_id]
        ]

    def _nicht_bewertet(
        self, ampel: Ampel, entity_id: str, beginn: datetime
    ) -> Grund | None:
        """Warum eine Entität bei den Ladezeiten dieses Starts nicht zählt."""
        if ampel.sub_id in self._w.aus:
            return Grund.AUSGESCHALTET
        if not ampel.ladezeit:
            return Grund.NICHT_BEWERTET
        if self._w.geraete.deaktiviert(entity_id):
            return Grund.DEAKTIVIERT
        if not ampel.regel.fenster(beginn)[0]:
            return Grund.AUSSERHALB
        if self._w.nacht.ruht(ampel.key, beginn):
            return Grund.GEPLANT_OFFLINE
        return None

    def abbrechen(self) -> None:
        """Home Assistant endet: festhalten, was bis dahin gemessen ist."""
        if self.misst and self._w.lauf.gestartet:
            self._abschliessen(self.bericht())

    def _abschliessen(self, bericht: dict[str, Any]) -> None:
        self._w.lauf.gemessen = True
        if not bericht["integrationen"]:
            return
        self.verlauf = [bericht, *self.verlauf][:AUFHEBEN]
        self._speicher.async_delay_save(lambda: {"verlauf": self.verlauf}, 1)

    def bericht(self) -> dict[str, Any]:
        """Der Baum: Integrationen nach Dauer, darin ihre Werte nach Dauer."""
        lauf = self._w.lauf
        assert lauf.beginn is not None
        baum: dict[str, dict[str, Any]] = {}
        ausgenommen = []
        for entity_id in self._w.je_entitaet:
            info = self._w.geraete.info[entity_id]
            wert = {
                "entity_id": entity_id,
                "name": info.name,
                "geraet": info.geraet,
                "dauer": lauf.erste.get(entity_id),
            }
            gruende = self._gruende(entity_id)
            if all(gruende):
                ausgenommen.append(
                    {**wert, "grund": gruende[0], "integration": info.integration}
                )
                continue
            zweig = baum.setdefault(
                info.kennung,
                {"name": info.integration, "domain": info.domain, "werte": []},
            )
            zweig["werte"].append(wert)
        for zweig in baum.values():
            zweig["werte"].sort(key=_rang)
            zweig["dauer"] = _laengste(zweig["werte"])
            zweig["offen"] = sum(w["dauer"] is None for w in zweig["werte"])
        integrationen = sorted(baum.values(), key=_rang)
        return {
            "beginn": lauf.beginn.isoformat(),
            "gestartet": round((lauf.gestartet - lauf.beginn).total_seconds(), 1)
            if lauf.gestartet
            else None,
            "dauer": _laengste(integrationen),
            "offen": sum(z["offen"] for z in integrationen),
            "integrationen": integrationen,
            "ausgenommen": sorted(ausgenommen, key=lambda w: w["name"].casefold()),
        }
