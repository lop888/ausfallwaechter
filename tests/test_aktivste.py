"""Die aktivsten Werte selbst wählen und regelmäßig erneuern."""

from __future__ import annotations

import pytest
from homeassistant.helpers import entity_registry as er

from .test_integration import (
    ampel,
    dialog,
    einrichten,
    gestaffelt,
    gestartet,
    integration_waehlen,
    neustart,
    setzen,
    shellys,  # noqa: F401
    spaeter,
)


async def anlegen(hass, entry, zweck="geraet", **mehr):
    f, _, vorschlag = await integration_waehlen(hass, entry, ["Shelly: Haus 1"], zweck)
    assert vorschlag["aktivste_erneuern"] == 3
    vorschlag["aussetzer_lernen"] = False
    vorschlag.update(mehr)
    f = await hass.config_entries.subentries.async_configure(
        f["flow_id"], gestaffelt(vorschlag)
    )
    assert f["type"] == "create_entry", f
    await hass.async_block_till_done()
    return next(iter(entry.subentries))


async def bewegen(hass, entity_id, mal, start=0):
    for n in range(mal):
        await setzen(hass, entity_id, str(1000 + start + n))


def liste(entry, sub_id):
    return entry.subentries[sub_id].data["entitaeten"]


async def test_wahl_und_erneuerung(hass, freezer, shellys) -> None:  # noqa: F811
    entry = await einrichten(hass)
    sub_id = await anlegen(hass, entry, "integration")
    vorher = ["sensor.dose_1a_leistung", "sensor.dose_1b_leistung"]
    assert liste(entry, sub_id) == vorher
    await bewegen(hass, "sensor.dose_1a_leistung", 2)
    await bewegen(hass, "switch.dose_1a_relais", 5)
    await bewegen(hass, "button.dose_1a_neustart", 9)  # Knöpfe zählen nie
    await spaeter(hass, freezer, hours=1, minutes=59)
    assert liste(entry, sub_id) == vorher
    await spaeter(hass, freezer, minutes=1)
    # 1a tauscht, 1b hat sich nicht gerührt und bleibt
    assert liste(entry, sub_id) == ["switch.dose_1a_relais", "sensor.dose_1b_leistung"]
    a = next(s for s in hass.states.async_all("sensor") if "ziel" in s.attributes)
    assert a.state == "ok"
    assert a.attributes["beobachtet_bis"] is not None

    # Ab jetzt zählt nur der neue Zeitraum, und erst nach 3 Tagen
    await bewegen(hass, "sensor.dose_1a_leistung", 3, start=50)
    await spaeter(hass, freezer, days=2, hours=23)
    assert liste(entry, sub_id)[0] == "switch.dose_1a_relais"
    await spaeter(hass, freezer, hours=1)
    assert liste(entry, sub_id)[0] == "sensor.dose_1a_leistung"


async def test_neustart_behaelt_zaehlung(hass, freezer, hass_storage, shellys) -> None:  # noqa: F811
    entry = await einrichten(hass)
    sub_id = await anlegen(hass, entry, "integration")
    await bewegen(hass, "switch.dose_1a_relais", 4)
    await spaeter(hass, freezer, hours=1)
    await neustart(hass, entry, hass_storage)
    await gestartet(hass)
    await spaeter(hass, freezer, hours=1)
    assert liste(entry, sub_id)[0] == "switch.dose_1a_relais"


async def test_stoerung_bleibt_stehen(hass, freezer, shellys) -> None:  # noqa: F811
    entry = await einrichten(hass)
    sub_id = await anlegen(hass, entry, "integration")
    await bewegen(hass, "switch.dose_1a_relais", 4)
    await bewegen(hass, "switch.dose_1b_relais", 4)
    await setzen(hass, "sensor.dose_1a_leistung", "unavailable")
    await spaeter(hass, freezer, hours=2)
    assert liste(entry, sub_id) == ["sensor.dose_1a_leistung", "switch.dose_1b_relais"]


async def test_ausfall_ist_keine_aktivitaet(hass, freezer, shellys) -> None:  # noqa: F811
    entry = await einrichten(hass)
    sub_id = await anlegen(hass, entry, "integration")
    for _ in range(5):
        await setzen(hass, "switch.dose_1a_relais", "unavailable")
        await setzen(hass, "switch.dose_1a_relais", "1")
    await spaeter(hass, freezer, hours=2)
    assert liste(entry, sub_id)[0] == "sensor.dose_1a_leistung"


@pytest.mark.parametrize(
    ("mehr", "seite2"),
    [
        ({"aktivste_erneuern": 0}, None),
        ({"zweck": "entitaet"}, None),
        ({"pruefungen": ["offline", "bereich"]}, {"wert_min": 0}),
    ],
)
async def test_ohne_wirkung(hass, freezer, shellys, mehr, seite2) -> None:  # noqa: F811
    entry = await einrichten(hass)
    seite1 = {
        "name": "P",
        "entitaeten": ["sensor.dose_1a_leistung"],
        "zweck": "geraet",
        "pruefungen": ["offline"],
        "meldezeit": {"minutes": 5},
        "aktivste_erneuern": 1,
        "aussetzer_lernen": False,
        **mehr,
    }
    f = await dialog(hass, entry, seite1, seite2)
    assert f["type"] == "create_entry"
    assert entry.runtime_data.aktivitaet == {}
    await bewegen(hass, "switch.dose_1a_relais", 4)
    await spaeter(hass, freezer, days=2)
    sub_id = next(iter(entry.subentries))
    assert liste(entry, sub_id) == ["sensor.dose_1a_leistung"]


async def test_ampel_bleibt_dieselbe(hass, freezer, shellys) -> None:  # noqa: F811
    entry = await einrichten(hass)
    await anlegen(hass, entry, "geraet", entitaeten=["sensor.dose_1a_leistung"])
    kennung = er.async_get(hass).async_get("sensor.ampel_dose_1a").unique_id
    await bewegen(hass, "switch.dose_1a_relais", 4)
    await spaeter(hass, freezer, hours=2)
    a = ampel(hass, "dose_1a")
    assert a.attributes["ziel"] == ["switch.dose_1a_relais"]
    assert er.async_get(hass).async_get("sensor.ampel_dose_1a").unique_id == kennung
