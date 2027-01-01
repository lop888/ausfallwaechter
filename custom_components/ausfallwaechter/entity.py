"""Basis der Anzeigen, die für alle Ampeln zusammen gelten."""

from __future__ import annotations

from homeassistant.core import Context, callback
from homeassistant.exceptions import Unauthorized
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.typing import StateType

from .const import CONF_NUR_ADMIN, DOMAIN
from .waechter import Waechter


async def nur_admin(entity: Entity, context: Context | None) -> None:
    """Abweisen, wenn ein Benutzer ohne Administratorrechte dahintersteckt.

    Automationen haben keinen Benutzer und dürfen alles.
    """
    if context and context.user_id:
        nutzer = await entity.hass.auth.async_get_user(context.user_id)
        if nutzer is None or not nutzer.is_admin:
            raise Unauthorized(context=context, entity_id=entity.entity_id)


async def pruefe_sperre(entity: Entity, context: Context | None) -> None:
    """Zeiten, Lernen und An/Aus: auf Wunsch nur für Administratoren."""
    entry = entity.platform.config_entry
    if entry and entry.options.get(CONF_NUR_ADMIN, False):
        await nur_admin(entity, context)


class GesamtEntity(Entity):
    """Hängt am Haupteintrag und wird vom Wächter benachrichtigt."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _objekt: str
    _zuletzt: StateType = None

    def __init__(self, waechter: Waechter) -> None:
        self._waechter = waechter
        self.entity_id = self._objekt
        self._attr_unique_id = f"{waechter.entry.entry_id}-{self._attr_translation_key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, waechter.entry.entry_id)},
            name=waechter.entry.title,
            manufacturer="Ausfallwächter",
            entry_type=DeviceEntryType.SERVICE,
        )

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._waechter.zuhoeren(self._geaendert))

    @callback
    def _geaendert(self) -> None:
        self.async_write_ha_state()
        self._zuletzt = self.state
