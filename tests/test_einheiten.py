"""Grenzwerte, wenn ein Sensor auf einmal in einer anderen Einheit meldet."""

from __future__ import annotations

import pytest
from homeassistant.core import State
from homeassistant.helpers import entity_registry as er

from custom_components.ausfallwaechter import einheiten
from custom_components.ausfallwaechter.regeln import Regel

from .test_integration import ampel, einrichten, profil

SOFORT = {"seconds": 0}


async def melden(hass, wert, einheit, klasse="power", wer="sensor.pumpe"):
    hass.states.async_set(
        wer, wert, {"unit_of_measurement": einheit, "device_class": klasse}
    )
    await hass.async_block_till_done()


async def pumpe(hass, grenzen, wer="sensor.pumpe", **mehr):
    entry = await einrichten(hass, **mehr)
    await profil(hass, entry, [wer], ["bereich"], grenzen, meldezeit=SOFORT)
    return entry


def stand(hass, name="pumpe"):
    a = ampel(hass, name)
    return a.state, a.attributes["grund"], a.attributes["meldung"]


async def test_watt_wird_kilowatt(hass) -> None:
    await melden(hass, "350", "W")
    await pumpe(hass, {"wert_min": 100, "wert_max": 2000})
    assert stand(hass)[0] == "ok"

    await melden(hass, "0.35", "kW")
    assert stand(hass)[0] == "ok"
    await melden(hass, "0.05", "kW")
    assert stand(hass)[:2] == ("ausfall", "zu_niedrig")
    assert "0.05 kW" in stand(hass)[2]
    await melden(hass, "2.5", "kW")
    assert stand(hass)[:2] == ("ausfall", "zu_hoch")
    await melden(hass, "350", "W")
    assert stand(hass)[0] == "ok"


async def test_gilt_auch_nach_dem_neuladen_und_umbenennen(hass) -> None:
    er.async_get(hass).async_get_or_create(
        "sensor", "test", "1", suggested_object_id="pumpe"
    )
    await melden(hass, "350", "W")
    entry = await pumpe(hass, {"wert_min": 100})
    await hass.config_entries.async_unload(entry.entry_id)
    await melden(hass, "0.35", "kW")
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert stand(hass)[0] == "ok"

    hass.states.async_remove("sensor.pumpe")
    er.async_get(hass).async_update_entity(
        "sensor.pumpe", new_entity_id="sensor.brunnen"
    )
    await melden(hass, "0.35", "kW", wer="sensor.brunnen")
    await hass.async_block_till_done()
    merk = entry.runtime_data._einheiten
    assert [k.rpartition("|")[2] for k in merk] == ["sensor.brunnen"]
    assert [m["einheit"] for m in merk.values()] == ["W"]


async def test_neue_grenzen_gelten_in_der_einheit_von_jetzt(hass) -> None:
    await melden(hass, "350", "W")
    entry = await pumpe(hass, {"wert_min": 100})
    await melden(hass, "0.35", "kW")
    sub = next(iter(entry.subentries.values()))
    hass.config_entries.async_update_subentry(
        entry, sub, data={**sub.data, "wert_min": 0.5}
    )
    await hass.async_block_till_done()
    assert stand(hass)[:2] == ("ausfall", "zu_niedrig")
    await melden(hass, "0.6", "kW")
    assert stand(hass)[0] == "ok"


@pytest.mark.parametrize(
    ("von", "nach", "klasse", "soll"),
    [
        ("°C", "°F", "temperature", (50, 86)),
        ("W", "kW", None, (0.01, 0.03)),
        ("Wh", "kWh", "energy", (0.01, 0.03)),
        ("W", "", "power", (10, 30)),  # Einheit fehlt kurz
        ("", "W", "power", (10, 30)),
        ("W", "kWh", "power", (10, 30)),  # nicht umrechenbar
        ("Stück", "Kisten", None, (10, 30)),
        ("W", "kW", "gibt_es_nicht", (0.01, 0.03)),
    ],
)
def test_umrechnen(von, nach, klasse, soll) -> None:
    regel = Regel(frozenset(), min=10, max=30)
    state = State(
        "sensor.x", "1", {"unit_of_measurement": nach, "device_class": klasse}
    )
    neu = einheiten.angepasst(regel, state, von)
    assert (neu.min, neu.max) == pytest.approx(soll)


def test_nur_eine_grenze_bleibt_eine() -> None:
    state = State("sensor.x", "1", {"unit_of_measurement": "kW"})
    neu = einheiten.angepasst(Regel(frozenset(), min=0), state, "W")
    assert (neu.min, neu.max) == (0, None)


def test_einheit_erst_spaeter_bekannt() -> None:
    regel = Regel(frozenset(), min=10)
    ohne = einheiten.merken(regel, State("sensor.x", "1"), None)
    assert ohne["einheit"] == ""
    mit = einheiten.merken(
        regel, State("sensor.x", "1", {"unit_of_measurement": "W"}), ohne
    )
    assert mit["einheit"] == "W"
