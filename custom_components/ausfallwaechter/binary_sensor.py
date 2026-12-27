"""Sammelmeldung für Automationen."""

from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import Status
from .entity import GesamtEntity
from .waechter import AusfallwaechterEntry

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AusfallwaechterEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([Ausfall(entry.runtime_data)])


class Ausfall(GesamtEntity, BinarySensorEntity):
    """An, sobald mindestens eine Ampel rot ist."""

    _attr_translation_key = "ausfall"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _objekt = "binary_sensor.ampel_ausfall"

    @property
    def is_on(self) -> bool:
        return any(
            a.ergebnis.status is Status.AUSFALL for a in self._waechter.ampeln.values()
        )
