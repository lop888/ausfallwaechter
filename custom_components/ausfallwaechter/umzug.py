"""Umzug von HA Monitoring: So hieß die Integration bis Version 0.5."""

from __future__ import annotations

from dataclasses import fields

from homeassistant.config_entries import ConfigEntry, OperationNotAllowed
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store

from .const import CONF_ANLAUF, DOMAIN
from .lauf import LAUF, Lauf

ALT = "ha_monitoring"
MERKER = "umzug"  # steht im neuen Eintrag, bis alles übernommen ist
SPEICHER = ("", ".ladezeiten", ".verlauf")


@callback
def vorgaenger(hass: HomeAssistant) -> ConfigEntry | None:
    """Der Eintrag von HA Monitoring.

    Unter derselben Domain gibt es auch eine fremde Integration, die bleibt unberührt.
    """
    for entry in hass.config_entries.async_entries(ALT):
        if CONF_ANLAUF in entry.options and not entry.disabled_by:
            return entry
    return None


async def async_umziehen(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Profile, Gelerntes, Verlauf und Ampeln übernehmen.

    Der alte Eintrag verschwindet erst ganz am Ende. Bricht vorher etwas ab, fängt der
    nächste Versuch von vorn an, und es geht nichts verloren.
    """
    if alt := vorgaenger(hass):
        try:
            # Dabei schreibt er seinen letzten Stand auf
            entladen = await hass.config_entries.async_unload(alt.entry_id)
        except OperationNotAllowed as err:
            raise ConfigEntryNotReady("HA Monitoring startet noch") from err
        if not entladen:
            raise ConfigEntryNotReady("HA Monitoring lässt sich nicht beenden")

        for sub in alt.subentries.values():
            hass.config_entries.async_add_subentry(entry, sub)
        for teil in SPEICHER:
            if daten := await _speicher(hass, ALT, alt, teil).async_load():
                await _speicher(hass, DOMAIN, entry, teil).async_save(daten)
        _lauf_uebernehmen(hass)

        registry = er.async_get(hass)
        for reg in er.async_entries_for_config_entry(registry, alt.entry_id):
            kennung = reg.unique_id.replace(alt.entry_id, entry.entry_id)
            neu = {"new_unique_id": kennung} if kennung != reg.unique_id else {}
            registry.async_update_entity_platform(
                reg.entity_id,
                DOMAIN,
                new_config_entry_id=entry.entry_id,
                new_config_subentry_id=reg.config_subentry_id,
                **neu,
            )
        await hass.config_entries.async_remove(alt.entry_id)
        for teil in SPEICHER:
            await _speicher(hass, ALT, alt, teil).async_remove()
    hass.config_entries.async_update_entry(entry, data={})


def _speicher(hass: HomeAssistant, domain: str, entry: ConfigEntry, teil: str) -> Store:
    return Store(hass, 1, f"{domain}.{entry.entry_id}{teil}")


@callback
def _lauf_uebernehmen(hass: HomeAssistant) -> None:
    """Wann Home Assistant gestartet ist, hat nur HA Monitoring miterlebt."""
    if LAUF not in hass.data and (alt := hass.data.get(f"{ALT}_lauf")):
        hass.data[LAUF] = Lauf(
            **{
                f.name: getattr(alt, f.name)
                for f in fields(Lauf)
                if hasattr(alt, f.name)
            }
        )
