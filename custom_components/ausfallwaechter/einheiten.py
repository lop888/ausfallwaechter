"""Grenzwerte in die Einheit umrechnen, in der ein Sensor gerade meldet."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from homeassistant.components.sensor.const import UNIT_CONVERTERS
from homeassistant.const import ATTR_DEVICE_CLASS, ATTR_UNIT_OF_MEASUREMENT
from homeassistant.core import State
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util.unit_conversion import BaseUnitConverter

from .regeln import Regel


def einheit(state: State | None) -> str:
    wert = state.attributes.get(ATTR_UNIT_OF_MEASUREMENT) if state else None
    return wert if isinstance(wert, str) else ""


def merken(regel: Regel, state: State, alt: Mapping[str, Any] | None) -> dict[str, Any]:
    """In welcher Einheit die Grenzen gemeint sind.

    Es ist die, die der Sensor meldete, als sie eingestellt wurden. Andere Grenzen
    gelten deshalb wieder in der Einheit von jetzt.
    """
    if alt and alt["einheit"] and (alt["min"], alt["max"]) == (regel.min, regel.max):
        return dict(alt)
    return {"einheit": einheit(state), "min": regel.min, "max": regel.max}


def angepasst(regel: Regel, state: State, gemeint: str) -> Regel:
    """Dieselben Grenzen in der Einheit von jetzt, soweit sich das umrechnen lässt."""
    jetzt = einheit(state)
    if not gemeint or not jetzt or gemeint == jetzt:
        return regel

    def neu(zahl: float | None) -> float | None:
        return None if zahl is None else _umrechnen(zahl, gemeint, jetzt, state)

    unten, oben = neu(regel.min), neu(regel.max)
    if (neu(1) or 0) > (neu(2) or 0):
        # Kehrwert: Höchstens 20 kWh auf 100 km heißt mindestens 5 km je kWh. Was nicht
        # über null liegt, begrenzt dort nichts
        unten, oben = (z if z and z > 0 else None for z in (oben, unten))
    if unten is None and oben is None:
        return regel
    return replace(regel, min=unten, max=oben)


def _umrechnen(zahl: float, von: str, nach: str, state: State) -> float | None:
    klasse = state.attributes.get(ATTR_DEVICE_CLASS)
    eigene = UNIT_CONVERTERS.get(klasse) if isinstance(klasse, str) else None
    # Ohne Geräteklasse kommen alle infrage, die beide Einheiten kennen
    for umrechner in [eigene] if eigene else BaseUnitConverter.__subclasses__():
        if {von, nach} <= umrechner.VALID_UNITS:
            try:
                # Ohne den Rundungsfehler, sonst wäre 570 W mehr als 0,57 kW
                return float(f"{umrechner.convert(zahl, von, nach):.12g}")
            except HomeAssistantError, ArithmeticError, TypeError:
                # Etwa der Kehrwert von null oder Windstärke −1
                return None
    return None
