"""Integrationen zum Auswählen und die passenden Entitäten dazu."""

from __future__ import annotations

from collections.abc import Container, Iterable
from typing import Any

from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.selector import SelectOptionDict
from homeassistant.loader import (
    IntegrationNotFound,
    IntegrationNotLoaded,
    async_get_integration,
    async_get_loaded_integration,
)

from .const import DOMAIN, ZWECK_GERAET

ALLE = "alle:"  # davor steht die Domain
EINTRAG = "eintrag:"  # davor steht die Kennung des Eintrags
JE_GERAET = 3
# Bleiben oft verfügbar oder ohne Wert, obwohl das Gerät weg ist (oder umgekehrt)
UNGEEIGNET = {
    "ai_task",
    "assist_satellite",
    "button",
    "conversation",
    "event",
    "image",
    "notify",
    "scene",
    "stt",
    "tag",
    "tts",
    "update",
    "wake_word",
}
REIHENFOLGE = ["sensor", "binary_sensor", "switch", "light", "climate", "cover"]


async def integrationsname(hass: HomeAssistant, domain: str) -> str:
    try:
        return (await async_get_integration(hass, domain)).name
    except IntegrationNotFound:
        return domain


def mit_titel(integration: str, titel: str) -> str:
    """„Shelly“ und „Waschmaschine“ zusammen, ohne den Namen zu doppeln."""
    if integration.casefold() in titel.casefold():
        return titel
    return f"{integration} {titel}"


@callback
def _entitaeten(
    hass: HomeAssistant, regs: Iterable[er.RegistryEntry] | None = None
) -> list[er.RegistryEntry]:
    eintraege = hass.config_entries
    erg = []
    for reg in er.async_get(hass).entities.values() if regs is None else regs:
        if reg.platform == DOMAIN or reg.disabled_by:
            continue
        if reg.config_entry_id:
            eintrag = eintraege.async_get_entry(reg.config_entry_id)
            if eintrag is None or eintrag.disabled_by:
                continue
        erg.append(reg)
    return erg


async def integrationen(hass: HomeAssistant) -> list[SelectOptionDict]:
    """Alle Integrationen mit Entitäten, dazu ihre einzelnen Einträge."""
    je_domain: dict[str, set[str | None]] = {}
    for reg in _entitaeten(hass):
        je_domain.setdefault(reg.platform, set()).add(reg.config_entry_id)
    optionen = []
    for domain, kennungen in je_domain.items():
        name = await integrationsname(hass, domain)
        if len(kennungen) == 1:
            kennung = next(iter(kennungen))
            eintrag = kennung and hass.config_entries.async_get_entry(kennung)
            label = mit_titel(name, eintrag.title) if eintrag else f"{name} (YAML)"
            optionen.append(SelectOptionDict(value=f"{ALLE}{domain}", label=label))
            continue
        optionen.append(
            SelectOptionDict(
                value=f"{ALLE}{domain}", label=f"{name} (× {len(kennungen)})"
            )
        )
        for kennung in kennungen:
            if kennung and (eintrag := hass.config_entries.async_get_entry(kennung)):
                optionen.append(
                    SelectOptionDict(
                        value=f"{EINTRAG}{kennung}", label=f"{name}: {eintrag.title}"
                    )
                )
    return sorted(optionen, key=lambda o: o["label"].casefold())


@callback
def anzeiger(hass: HomeAssistant, gewaehlt: Iterable[str], zweck: str) -> list[str]:
    """Je Gerät ein paar Entitäten, die sein Leben gut anzeigen."""
    gewaehlt = set(gewaehlt)
    gruppen: dict[tuple[str, str | None], dict[str | None, list[er.RegistryEntry]]] = {}
    for reg in _entitaeten(hass):
        if {f"{ALLE}{reg.platform}", f"{EINTRAG}{reg.config_entry_id}"} & gewaehlt:
            geraete = gruppen.setdefault((reg.platform, reg.config_entry_id), {})
            geraete.setdefault(reg.device_id, []).append(reg)
    erg = []
    for geraete in gruppen.values():
        # Bei vielen Geräten genügt für die Integration eins je Gerät
        anzahl = JE_GERAET
        if zweck != ZWECK_GERAET:
            anzahl = max(1, JE_GERAET // len(geraete))
        for regs in geraete.values():
            erg += [r.entity_id for r in _beste(hass, regs)[:anzahl]]
    return sorted(erg)


def _beste(hass: HomeAssistant, regs: list[er.RegistryEntry]) -> list[er.RegistryEntry]:
    def rang(reg: er.RegistryEntry) -> tuple[bool, bool, int, str]:
        state = hass.states.get(reg.entity_id)
        art = reg.domain
        return (
            state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN),
            reg.entity_category is not None,
            REIHENFOLGE.index(art) if art in REIHENFOLGE else len(REIHENFOLGE),
            reg.entity_id,
        )

    regs = sorted(regs, key=rang)
    geeignet = [r for r in regs if r.domain not in UNGEEIGNET] or regs[:1]
    # Tote nur nehmen, wenn das ganze Gerät gerade nichts liefert
    lebende = [r for r in geeignet if not rang(r)[0]]
    return lebende or geeignet


@callback
def _helfer(hass: HomeAssistant, reg: er.RegistryEntry) -> bool:
    """Statistik, Verbrauchszähler und andere, die nur mit Werten weiterrechnen."""
    try:
        integration = async_get_loaded_integration(hass, reg.platform)
    except IntegrationNotLoaded:
        return False
    return integration.integration_type == "helper"


@callback
def _je_geraet(
    hass: HomeAssistant, entitaeten: Iterable[str]
) -> dict[str, list[er.RegistryEntry]]:
    """Was als Anzeiger der Geräte in Frage kommt, die in der Liste vertreten sind.

    Nur aus denselben Integrationen: Am Gerät hängen oft auch Helfer oder Entitäten
    des Routers. Die leben weiter, wenn das Gerät selbst längst weg ist.
    """
    registry = er.async_get(hass)
    regs = [r for e in entitaeten if (r := registry.async_get(e)) and r.device_id]
    echte = [r for r in regs if not _helfer(hass, r)] or regs
    herkunft: dict[str | None, set[tuple[str, str | None]]] = {}
    for reg in echte:
        herkunft.setdefault(reg.device_id, set()).add(
            (reg.platform, reg.config_entry_id)
        )
    # Hat ein Gerät nur noch Helfer in der Liste, zeigen die übrigen, wohin es gehört
    arten = {r.platform for r in echte}
    geraete = {r.device_id for r in regs}
    erg: dict[str, list[er.RegistryEntry]] = {}
    for reg in _entitaeten(
        hass, (r for g in geraete for r in er.async_entries_for_device(registry, g))
    ):
        if reg.device_id not in geraete or reg.domain in UNGEEIGNET:
            continue
        if eigene := herkunft.get(reg.device_id):
            passt = (reg.platform, reg.config_entry_id) in eigene
        else:
            passt = reg.platform in arten
        if passt and reg.device_id:
            erg.setdefault(reg.device_id, []).append(reg)
    return erg


@callback
def geraet_von(hass: HomeAssistant, entitaeten: Iterable[str]) -> dict[str, str]:
    """Entität → Gerät; ohne Gerät dahinter gibt es nichts zum Tauschen."""
    registry = er.async_get(hass)
    regs = {e: registry.async_get(e) for e in entitaeten}
    return {e: r.device_id for e, r in regs.items() if r and r.device_id}


@callback
def kandidaten(hass: HomeAssistant, entitaeten: Iterable[str]) -> set[str]:
    """Alle Entitäten, die für die Geräte in der Liste einspringen könnten."""
    return {r.entity_id for rs in _je_geraet(hass, entitaeten).values() for r in rs}


@callback
def aktivste(
    hass: HomeAssistant,
    entitaeten: list[str],
    zahlen: dict[str, int],
    behalten: set[str],
) -> list[str]:
    """Je Gerät dieselbe Anzahl Anzeiger, aber die mit den meisten Änderungen.

    behalten: Geräte dieser Entitäten bleiben, wie sie sind (laufende Störung).
    """
    zuordnung = geraet_von(hass, entitaeten)
    fest = {zuordnung[e] for e in behalten if e in zuordnung}
    alle = {g: r for g, r in _je_geraet(hass, entitaeten).items() if g not in fest}
    registry = er.async_get(hass)
    helfer = {e for e in zuordnung if _helfer(hass, registry.entities[e])}
    ersatz: dict[str, list[str]] = {}
    for geraet, regs in alle.items():
        bisher = [e for e in entitaeten if zuordnung.get(e) == geraet]
        moeglich = {r.entity_id for r in regs}
        bleibt = {e for e in bisher if e in moeglich or e not in helfer}
        # Bei Gleichstand bleibt der bisherige; was nie zählte, verdrängt keinen
        rang = sorted(
            {e for e in moeglich if zahlen.get(e)} | bleibt,
            key=lambda e: (-zahlen.get(e, 0), e not in bisher, e),
        )
        # Fiel ein Helfer weg (bis 0.5.2 wurden sie mitgewählt), rückt etwas nach
        rang += [r.entity_id for r in _beste(hass, regs) if r.entity_id not in rang]
        ersatz[geraet] = rang[: len(bisher)]
    erg: list[str] = []
    for entity_id in entitaeten:
        geraet = zuordnung.get(entity_id)
        if geraet in ersatz:
            erg += ersatz.pop(geraet)
        elif geraet not in alle:
            erg.append(entity_id)
    return erg


@callback
def geraete_der_eintraege(
    hass: HomeAssistant, eintraege: Iterable[str]
) -> dict[str, dict[str, list[er.RegistryEntry]]]:
    """Je Integrationseintrag seine Geräte mit den Entitäten, die etwas anzeigen."""
    erg: dict[str, dict[str, list[er.RegistryEntry]]] = {e: {} for e in eintraege}
    for reg in _entitaeten(hass):
        if reg.config_entry_id in erg and reg.device_id:
            if reg.domain not in UNGEEIGNET:
                geraete = erg[reg.config_entry_id]
                geraete.setdefault(reg.device_id, []).append(reg)
    return erg


async def ohne_profil(
    hass: HomeAssistant, ueberwacht: Container[str]
) -> list[dict[str, Any]]:
    """Integrationen mit echten Geräten, von denen nichts überwacht wird.

    Helfer, Dienste und Home Assistants eigene Teile bleiben außen vor.
    """
    drin: set[str | None] = set()
    geraete: dict[str, dict[str, set[str]]] = {}
    for reg in _entitaeten(hass):
        if reg.entity_id in ueberwacht:
            drin.add(reg.config_entry_id)
        if reg.config_entry_id and reg.device_id and reg.domain not in UNGEEIGNET:
            eintraege = geraete.setdefault(reg.platform, {})
            eintraege.setdefault(reg.config_entry_id, set()).add(reg.device_id)
    erg = []
    for domain, eintraege in geraete.items():
        offen = {k: v for k, v in eintraege.items() if k not in drin}
        try:
            integration = await async_get_integration(hass, domain)
        except IntegrationNotFound:
            continue
        if offen and integration.integration_type in ("device", "hub"):
            anzahl = len(set().union(*offen.values()))
            erg.append({"domain": domain, "name": integration.name, "geraete": anzahl})
    return sorted(erg, key=lambda i: i["name"].casefold())


@callback
def beste(hass: HomeAssistant, regs: list[er.RegistryEntry], zweck: str) -> list[str]:
    anzahl = JE_GERAET if zweck == ZWECK_GERAET else 1
    return [r.entity_id for r in _beste(hass, regs)[:anzahl]]
