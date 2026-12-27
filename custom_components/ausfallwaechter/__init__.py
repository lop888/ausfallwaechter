"""Ausfallwächter: Entitäten und Integrationen nach Profilen überwachen."""

from __future__ import annotations

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from . import board, ladezeit, umzug, verlauf
from .const import BETRIEB, BOARD_SEITE, CONF_BOARD, SCHALTER
from .lauf import speicher
from .waechter import AusfallwaechterEntry, Waechter

PLATFORMS = [Platform.BINARY_SENSOR, Platform.SENSOR, Platform.SWITCH]


async def async_setup_entry(hass: HomeAssistant, entry: AusfallwaechterEntry) -> bool:
    if umzug.MERKER in entry.data:
        await umzug.async_umziehen(hass, entry)
    waechter = Waechter(hass, entry)
    await waechter.async_vorbereiten()
    entry.runtime_data = waechter
    _alte_entfernen(hass, entry, waechter)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    waechter.async_starten()
    await board.async_zeigen(hass, entry.options.get(CONF_BOARD, BOARD_SEITE))
    entry.async_on_unload(entry.add_update_listener(_geaendert))
    if waechter.veraltet:
        waechter.neu_laden()
    return True


async def async_unload_entry(hass: HomeAssistant, entry: AusfallwaechterEntry) -> bool:
    if ok := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        await entry.runtime_data.async_beenden()
        # Beim Neuladen bleibt das Board stehen, sonst springt eine offene Seite weg
        if entry.disabled_by:
            board.async_entfernen(hass)
    return ok


async def async_remove_entry(hass: HomeAssistant, entry: AusfallwaechterEntry) -> None:
    board.async_entfernen(hass)
    await speicher(hass, entry.entry_id).async_remove()
    await ladezeit.speicher(hass, entry.entry_id).async_remove()
    await verlauf.speicher(hass, entry.entry_id).async_remove()


async def _geaendert(hass: HomeAssistant, entry: AusfallwaechterEntry) -> None:
    entry.runtime_data.neu_laden()


def _alte_entfernen(
    hass: HomeAssistant, entry: AusfallwaechterEntry, waechter: Waechter
) -> None:
    """Ampeln löschen, deren Entität nicht mehr im Profil steht."""
    registry = er.async_get(hass)
    gueltig = waechter.ampeln.keys() | {
        f"{s}{ende}" for s in entry.subentries for ende in (SCHALTER, BETRIEB)
    }
    for eintrag in er.async_entries_for_config_entry(registry, entry.entry_id):
        if eintrag.config_subentry_id and eintrag.unique_id not in gueltig:
            registry.async_remove(eintrag.entity_id)
