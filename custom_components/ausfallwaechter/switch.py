"""Je Profil ein Schalter: Überwachung an oder aus."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import voluptuous as vol
from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigSubentry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import (
    AddConfigEntryEntitiesCallback,
    async_get_current_platform,
)
from homeassistant.util import slugify

from .const import (
    CONF_MELDEZEIT,
    CONF_MODUS,
    CONF_PRUEFUNGEN,
    CONF_UNVERAENDERT,
    DOMAIN,
    MODI,
    MODUS_LERNEN,
    PRUEF_UNVERAENDERT,
    SCHALTER,
    SUBENTRY_PROFIL,
)
from .entity import pruefe_sperre
from .regeln import DAUER_MAX, als_dauer, dauer, erneuern_tage, lernt_selbst
from .waechter import AusfallwaechterEntry, Waechter

PARALLEL_UPDATES = 0

DAUER = vol.All(cv.positive_time_period, vol.Range(max=DAUER_MAX, max_included=False))


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AusfallwaechterEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    platform = async_get_current_platform()
    platform.async_register_entity_service(
        "lernmodus", {vol.Required("modus"): vol.In(MODI)}, "lernmodus"
    )
    platform.async_register_entity_service("neu_anlernen", None, "neu_anlernen")
    platform.async_register_entity_service(
        "zeiten",
        {vol.Optional("meldezeit"): DAUER, vol.Optional("stillstand"): DAUER},
        "zeiten",
    )
    for sub in entry.subentries.values():
        if sub.subentry_type == SUBENTRY_PROFIL:
            async_add_entities(
                [ProfilSchalter(entry.runtime_data, sub)],
                config_subentry_id=sub.subentry_id,
            )


class ProfilSchalter(SwitchEntity):
    """Aus heißt: alle Ampeln des Profils blau, keine Meldung, keine Ladezeit."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "ueberwachung"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, waechter: Waechter, sub: ConfigSubentry) -> None:
        self._waechter = waechter
        self._sub_id = sub.subentry_id
        self._attr_unique_id = f"{sub.subentry_id}{SCHALTER}"
        self.entity_id = f"switch.ampel_{slugify(sub.title)}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, sub.subentry_id)},
            name=sub.title,
            manufacturer="Ausfallwächter",
            entry_type=DeviceEntryType.SERVICE,
        )

    async def async_added_to_hass(self) -> None:
        # Lernstand als Attribut: ändert sich mit den Ampeln des Profils
        self.async_on_remove(self._waechter.zuhoeren(self.async_write_ha_state))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        daten = self._waechter.entry.subentries[self._sub_id].data
        aktivitaet = self._waechter.lernen.aktivitaet.get(self._sub_id)
        return {
            "betrieb": self._waechter.lernen.betrieb(self._sub_id),
            "modus": daten.get(CONF_MODUS, MODUS_LERNEN),
            "meldezeit": dauer(daten.get(CONF_MELDEZEIT)).total_seconds(),
            "stillstand": dauer(daten.get(CONF_UNVERAENDERT)).total_seconds()
            if PRUEF_UNVERAENDERT in daten[CONF_PRUEFUNGEN]
            else None,
            "lernt": aktivitaet and aktivitaet.phase,
            "beobachtet_seit": aktivitaet and aktivitaet.seit,
            "naechster_schritt": aktivitaet
            and aktivitaet.seit + aktivitaet.dauer(erneuern_tage(daten)),
        }

    async def _erlaubt(self) -> None:
        await pruefe_sperre(self, self._context)

    async def lernmodus(self, modus: str) -> None:
        await self._erlaubt()
        self._waechter.lernen.modus_setzen(self._sub_id, modus)
        await self._neu_geladen()

    async def _neu_geladen(self) -> None:
        """Erst fertig, wenn die nächste Aktion den Schalter wieder findet."""
        async with self._waechter.entry.setup_lock:
            pass

    async def zeiten(self, **angaben: timedelta) -> None:
        """Feste Zeiten eines manuellen Profils ändern."""
        await self._erlaubt()
        entry = self._waechter.entry
        sub = entry.subentries[self._sub_id]
        if lernt_selbst(sub.data):
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="nicht_manuell"
            )
        neu = dict(sub.data)
        if "meldezeit" in angaben:
            neu[CONF_MELDEZEIT] = als_dauer(angaben["meldezeit"])
        if "stillstand" in angaben and round(angaben["stillstand"].total_seconds()):
            neu[CONF_UNVERAENDERT] = als_dauer(angaben["stillstand"])
        self.hass.config_entries.async_update_subentry(entry, sub, data=neu)
        await self._neu_geladen()

    async def neu_anlernen(self) -> None:
        await self._erlaubt()
        if not self._waechter.lernen.neu_anlernen(self._sub_id):
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="lernt_nicht"
            )

    @property
    def is_on(self) -> bool:
        return self._sub_id not in self._waechter.aus

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._erlaubt()
        self._waechter.schalten(self._sub_id, an=True)
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._erlaubt()
        self._waechter.schalten(self._sub_id, an=False)
        self.async_write_ha_state()
