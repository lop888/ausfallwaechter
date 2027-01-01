"""Die Ampeln, die Gesamtampel und der Zustand von Home Assistant."""

from __future__ import annotations

from collections import Counter
from datetime import timedelta
from typing import Any

import voluptuous as vol
from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.config_entries import ConfigEntryState, ConfigSubentry
from homeassistant.const import EntityCategory, UnitOfTime
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import (
    AddConfigEntryEntitiesCallback,
    async_get_current_platform,
)
from homeassistant.helpers.json import json_bytes
from homeassistant.util import slugify

from .ampel import Ampel
from .const import BETRIEB, DOMAIN, SUBENTRY_PROFIL, Betrieb, Grund, Status
from .entity import GesamtEntity, nur_admin, pruefe_sperre
from .regeln import DAUER_MAX, erneuern_tage
from .texte import meldung
from .waechter import AusfallwaechterEntry, Waechter

PARALLEL_UPDATES = 0

DAUER = vol.All(cv.positive_time_period, vol.Range(max=DAUER_MAX, max_included=False))

FARBEN = {
    Status.OK: "gruen",
    Status.GESTOERT: "gelb",
    Status.AUSFALL: "rot",
    Status.PAUSE: "blau",
    Status.START: "grau",
}
# Das Schlimmste zuerst; Pause zählt nur, wenn sonst nichts geprüft wird
# Ab 16 KB zeichnet Home Assistant die Attribute einer Entität gar nicht mehr auf
MELDUNGEN_BYTES = 12_000

RANG = [Status.AUSFALL, Status.GESTOERT, Status.START, Status.OK, Status.PAUSE]


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AusfallwaechterEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    waechter = entry.runtime_data
    platform = async_get_current_platform()
    platform.async_register_entity_service(
        "bestaetigen", {vol.Optional("dauer"): DAUER}, _bestaetigen
    )
    platform.async_register_entity_service("wieder_melden", None, _wieder_melden)
    platform.async_register_entity_service(
        "nachts_offline", {vol.Required("normal"): cv.boolean}, _nachts_offline
    )
    platform.async_register_entity_service("integration_neu_laden", None, _neu_laden)
    async_add_entities(
        [Gesamt(waechter), HomeAssistantLauf(waechter), Ladezeit(waechter)]
    )
    for sub in entry.subentries.values():
        if sub.subentry_type != SUBENTRY_PROFIL:
            continue
        async_add_entities(
            [
                BetriebSensor(waechter, sub),
                *(
                    AmpelSensor(waechter, ampel, sub.title)
                    for ampel in waechter.ampeln.values()
                    if ampel.sub_id == sub.subentry_id
                ),
            ],
            config_subentry_id=sub.subentry_id,
        )


async def _bestaetigen(entity: Entity, call: ServiceCall) -> None:
    """„Weiß ich schon“: bis zum Ablauf oder bis zur Erholung nicht mehr melden."""
    _nur_ampel(entity).bestaetigen(call.data.get("dauer"))


async def _wieder_melden(entity: Entity, call: ServiceCall) -> None:
    _nur_ampel(entity).wieder_melden()


async def _nachts_offline(entity: Entity, call: ServiceCall) -> None:
    """Festlegen, ob es normal ist, dass nachts nichts kommt."""
    ampel = _nur_ampel(entity)
    await pruefe_sperre(entity, call.context)
    ampel.nachts_offline(call.data["normal"])


async def _neu_laden(entity: Entity, call: ServiceCall) -> None:
    """Die Integration hinter der Ampel von Hand neu laden."""
    # Wie bei Home Assistant selbst dürfen das nur Administratoren und Automationen
    await nur_admin(entity, call.context)
    eintraege = entity.hass.config_entries
    eintrag = eintraege.async_get_entry(_nur_ampel(entity).eintrag_id or "")
    if eintrag and eintrag.state in (
        ConfigEntryState.SETUP_IN_PROGRESS,
        ConfigEntryState.UNLOAD_IN_PROGRESS,
    ):
        async with eintrag.setup_lock:  # lädt schon, mehr war nicht gewollt
            return
    # Was sich nicht entladen lässt, wäre danach bis zum nächsten Neustart kaputt
    if (
        eintrag is None
        or eintrag.disabled_by
        or (eintrag.state is ConfigEntryState.LOADED and not eintrag.supports_unload)
        or not eintrag.state.recoverable
    ):
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="nicht_neu_ladbar"
        )
    await eintraege.async_reload(eintrag.entry_id)


def _nur_ampel(entity: Entity) -> AmpelSensor:
    if not isinstance(entity, AmpelSensor):
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="keine_ampel"
        )
    return entity


class AmpelSensor(SensorEntity):
    """Eine Ampel."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "ampel"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = [s.value for s in Status]
    # Kann lang sein und ändert sich nur mit dem Profil: nicht in den Verlauf
    _unrecorded_attributes = frozenset({"ziel"})

    def __init__(self, waechter: Waechter, ampel: Ampel, profil: str) -> None:
        self._waechter = waechter
        self._ampel = ampel
        self._profil = profil
        self._attr_name = ampel.name
        self._attr_unique_id = ampel.key
        # Einheitlicher Anfang, damit sich alle mit sensor.ampel_* greifen lassen
        self.entity_id = f"sensor.ampel_{slugify(ampel.name)}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, ampel.sub_id)},
            name=profil,
            manufacturer="Ausfallwächter",
            entry_type=DeviceEntryType.SERVICE,
        )

    async def async_added_to_hass(self) -> None:
        self._ampel.melden = self.async_write_ha_state

    async def async_will_remove_from_hass(self) -> None:
        self._ampel.melden = None

    @property
    def eintrag_id(self) -> str | None:
        return self._ampel.eintrag_id

    @callback
    def bestaetigen(self, dauer: timedelta | None) -> None:
        if self._ampel.roh.status not in (Status.GESTOERT, Status.AUSFALL):
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="nichts_zu_bestaetigen"
            )
        self._waechter.bestaetigungen.bestaetigen(self._ampel, dauer)

    @callback
    def nachts_offline(self, normal: bool) -> None:
        self._waechter.nacht.nachts_offline(self._ampel, normal=normal)

    @callback
    def wieder_melden(self) -> None:
        self._waechter.bestaetigungen.wieder_melden(self._ampel)

    @property
    def native_value(self) -> str:
        return self._ampel.ergebnis.status

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        ampel, ergebnis = self._ampel, self._ampel.ergebnis
        attribute: dict[str, Any] = {
            "farbe": FARBEN[ergebnis.status],
            "meldung": ampel.name,
            "grund": ergebnis.grund,
            "seit": ergebnis.seit,
            "meldung_ab": ergebnis.meldung_ab,
            "erkannt_an": ergebnis.entitaet,
            "wert": ergebnis.wert,
            "zweck": ampel.zweck,
            "profil": self._profil,
            "ziel": ampel.entitaeten,
            "integration": ampel.integration,
        }
        # Geht davon etwas nicht, fehlt nur das. Die Farbe muss immer stimmen
        with self._waechter.fuer_sich(ampel.name):
            self._ergaenzen(attribute)
        return attribute

    def _ergaenzen(self, attribute: dict[str, Any]) -> None:
        ampel, ergebnis = self._ampel, self._ampel.ergebnis
        attribute["meldung"] = meldung(ampel, self.hass.config.language)
        if ampel.lernt:
            erlaubt = self._waechter.lernen.pruefzeit(ampel)
            # Angelernt und doch keine Zeit: Der Stillstand wird hier nicht geprüft
            if erlaubt or self._waechter.lernen.lernt_noch(ampel.sub_id):
                attribute["pruefzeit"] = erlaubt and erlaubt.total_seconds()
        erwartet = self._waechter.lernen.meldezeit(ampel)
        if erwartet != ampel.regel.meldezeit:
            attribute["meldezeit_gelernt"] = erwartet.total_seconds()
        if ampel.key in self._waechter.nacht.grenzen:
            attribute["nachts_offline"] = True
        if ergebnis.ursache:
            attribute["ursache"] = ergebnis.ursache
        if ergebnis.grund is Grund.BEKANNT:
            attribute["bekannt_bis"] = ergebnis.bekannt_bis
        if aktivitaet := self._waechter.lernen.aktivitaet.get(ampel.sub_id):
            attribute["beobachtet_bis"] = aktivitaet.erneuert
        if ergebnis.status in (Status.GESTOERT, Status.AUSFALL) and ampel.eintrag_id:
            eintrag = self.hass.config_entries.async_get_entry(ampel.eintrag_id)
            attribute["integration_zustand"] = eintrag.state.value if eintrag else None


class BetriebSensor(SensorEntity):
    """Ob ein Profil noch sucht, lernt, von selbst läuft oder fest eingestellt ist."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "betrieb"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = [b.value for b in Betrieb]

    def __init__(self, waechter: Waechter, sub: ConfigSubentry) -> None:
        self._waechter = waechter
        self._sub_id = sub.subentry_id
        self._attr_unique_id = f"{sub.subentry_id}{BETRIEB}"
        self.entity_id = f"sensor.ampel_betrieb_{slugify(sub.title)}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, sub.subentry_id)},
            name=sub.title,
            manufacturer="Ausfallwächter",
            entry_type=DeviceEntryType.SERVICE,
        )

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._waechter.zuhoeren(self.async_write_ha_state))

    @property
    def native_value(self) -> str:
        return self._waechter.lernen.betrieb(self._sub_id)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        aktivitaet = self._waechter.lernen.aktivitaet.get(self._sub_id)
        if aktivitaet is None:
            return {}
        tage = erneuern_tage(self._waechter.entry.subentries[self._sub_id].data)
        return {
            "beobachtet_seit": aktivitaet.seit,
            "naechster_schritt": aktivitaet.seit + aktivitaet.dauer(tage),
        }


class Gesamt(GesamtEntity, SensorEntity):
    """Die schlechteste Farbe aller Ampeln."""

    _attr_translation_key = "gesamt"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = [s.value for s in Status]
    _objekt = "sensor.ampel_gesamt"

    @property
    def native_value(self) -> str | None:
        vorhanden = {a.ergebnis.status for a in self._waechter.ampeln.values()}
        return next((s for s in RANG if s in vorhanden), None)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        ampeln = self._waechter.ampeln.values()
        zahl = Counter(a.ergebnis.status for a in ampeln)
        status = self.native_value
        meldungen, platz = [], MELDUNGEN_BYTES
        for a in ampeln:
            if a.ergebnis.status is not Status.AUSFALL:
                continue
            with self._waechter.fuer_sich(a.name):  # gezählt wird sie auch so
                satz = meldung(a, self.hass.config.language)
                platz -= len(json_bytes(satz)) + 1
                if platz < 0:
                    break
                meldungen.append(satz)
        # Fällt fast alles aus, stehen nur die ersten da und die Zahl der übrigen
        weitere = zahl[Status.AUSFALL] - len(meldungen)
        return {
            "farbe": FARBEN[Status(status)] if status else None,
            **{s.value: zahl[s] for s in Status},
            "meldungen": meldungen,
            **({"weitere": weitere} if weitere else {}),
        }


class HomeAssistantLauf(GesamtEntity, SensorEntity):
    """Startet, läuft an, läuft oder wird beendet."""

    _attr_translation_key = "home_assistant"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_options = ["startet", "laeuft_an", "laeuft", "wird_beendet"]
    _objekt = "sensor.ampel_home_assistant"

    @property
    def native_value(self) -> str:
        if self.hass.is_stopping:
            return "wird_beendet"
        if self._waechter.bereit:
            return "laeuft"
        return "laeuft_an" if self._waechter.lauf.gestartet else "startet"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        lauf = self._waechter.lauf
        return {
            "gestartet": lauf.gestartet,
            "letztes_ende": lauf.letztes_ende,
            "sauber_beendet": lauf.sauber,
        }

    @callback
    def _geaendert(self) -> None:
        if self.native_value != self._zuletzt:
            super()._geaendert()


class Ladezeit(GesamtEntity, SensorEntity):
    """Wie lange der letzte Start bis zum letzten Wert gebraucht hat."""

    _attr_translation_key = "ladezeit"
    _attr_device_class = SensorDeviceClass.DURATION
    _attr_native_unit_of_measurement = UnitOfTime.SECONDS
    _attr_suggested_display_precision = 1
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _objekt = "sensor.ampel_ladezeit"

    @property
    def _letzter(self) -> dict[str, Any]:
        return next(iter(self._waechter.ladezeiten.verlauf), {})

    @property
    def native_value(self) -> float | None:
        return self._letzter.get("dauer")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        letzter = self._letzter
        geladen = [
            z for z in letzter.get("integrationen", []) if z["dauer"] is not None
        ]
        langsamste = max(geladen, key=lambda z: z["dauer"], default=None)
        return {
            "beginn": letzter.get("beginn"),
            "home_assistant_gestartet": letzter.get("gestartet"),
            "langsamste_integration": langsamste and langsamste["name"],
            "nicht_geladen": letzter.get("offen"),
        }
