"""Lernen, Manuell und Neu anlernen."""

from __future__ import annotations

import pytest
from homeassistant.exceptions import ServiceValidationError

from .test_aussetzer import aussetzen
from .test_erweitert import dienst
from .test_integration import ampel, dialog, einrichten, seite, setzen, spaeter
from .test_pruefzeit import anlegen, takt

SCHALTER = "switch.ampel_profil_a"


def daten(entry):
    return next(iter(entry.subentries.values())).data


async def test_manuell_uebernimmt_gelerntes(hass, freezer) -> None:
    entry = await anlegen(hass, ["sensor.x"], aussetzer_lernen=True)
    for _ in range(3):
        await aussetzen(hass, freezer, 10)
    await takt(hass, freezer, "sensor.x", 60, 24)
    a = ampel(hass, "x")
    assert (a.attributes["pruefzeit"], a.attributes["meldezeit_gelernt"]) == (8640, 900)
    await dienst(hass, "lernmodus", SCHALTER, modus="manuell")
    assert daten(entry)["unveraendert_seit"] == {
        "days": 0,
        "hours": 2,
        "minutes": 24,
        "seconds": 0,
    }
    assert daten(entry)["meldezeit"]["minutes"] == 15
    assert entry.runtime_data.aktivitaet == {}
    s = hass.states.get(SCHALTER)
    assert (s.attributes["modus"], s.attributes["lernt"]) == ("manuell", None)
    await setzen(hass, "sensor.x", "neu")
    await spaeter(hass, freezer, minutes=143)
    assert ampel(hass, "x").state == "ok"
    await spaeter(hass, freezer, minutes=1)
    assert ampel(hass, "x").state == "gestoert"
    with pytest.raises(ServiceValidationError):
        await dienst(hass, "neu_anlernen", SCHALTER)
    # Zurück auf Lernen: von vorn
    await dienst(hass, "lernmodus", SCHALTER, modus="lernen")
    assert ampel(hass, "x").state == "ok"
    assert ampel(hass, "x").attributes["pruefzeit"] is None


async def test_neu_anlernen(hass, freezer) -> None:
    entry = await anlegen(hass, ["sensor.x"])
    await takt(hass, freezer, "sensor.x", 60, 24)
    assert ampel(hass, "x").attributes["pruefzeit"] == 4320
    assert hass.states.get(SCHALTER).attributes["lernt"] == "runde"
    await dienst(hass, "neu_anlernen", SCHALTER)
    assert ampel(hass, "x").attributes["pruefzeit"] is None
    s = hass.states.get(SCHALTER)
    assert s.attributes["lernt"] == "lernen"
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert ampel(hass, "x").attributes["pruefzeit"] is None
    await takt(hass, freezer, "sensor.x", 120, 12)
    assert ampel(hass, "x").attributes["pruefzeit"] == 8640


async def test_manuell_im_dialog(hass) -> None:
    entry = await einrichten(hass)
    s1 = seite(["sensor.x"], ["offline", "unveraendert"], modus="manuell")
    f = await dialog(hass, entry, s1, {})
    assert f["errors"] == {"unveraendert_seit": "dauer_fehlt"}
    assert "zeit_automatisch" not in f["data_schema"].schema
    f = await hass.config_entries.subentries.async_configure(
        f["flow_id"], {"unveraendert_seit": {"minutes": 30}}
    )
    assert f["type"] == "create_entry"
    await hass.async_block_till_done()
    assert entry.runtime_data.aktivitaet == {}


async def test_neu_anlernen_im_dialog(hass, freezer) -> None:
    entry = await anlegen(hass, ["sensor.x"])
    await takt(hass, freezer, "sensor.x", 60, 24)
    sub_id = next(iter(entry.subentries))
    flows = hass.config_entries.subentries
    f = await flows.async_init(
        (entry.entry_id, "profil"),
        context={"source": "reconfigure", "subentry_id": sub_id},
    )
    assert f["description_placeholders"]["gelernt"] == (
        "Learned so far: standstill up to 1 h 12 min."
    )
    s1 = seite(["sensor.x"], ["offline", "unveraendert"], modus="neu")
    f = await dialog(hass, entry, s1, {"zeit_automatisch": True}, sub_id)
    assert f["reason"] == "reconfigure_successful"
    assert daten(entry)["modus"] == "lernen"
    assert ampel(hass, "x").attributes["pruefzeit"] is None


async def test_anhalten_im_dialog_schlaegt_gelerntes_vor(hass, freezer) -> None:
    entry = await anlegen(hass, ["sensor.x"])
    await takt(hass, freezer, "sensor.x", 60, 24)
    s1 = seite(["sensor.x"], ["offline", "unveraendert"], modus="manuell")
    f = await dialog(hass, entry, s1, sub_id=next(iter(entry.subentries)))
    assert f["step_id"] == "details"
    feld = next(k for k in f["data_schema"].schema if k == "unveraendert_seit")
    vorschlag = feld.description["suggested_value"]
    assert (vorschlag["hours"], vorschlag["minutes"]) == (1, 12)


async def test_zeiten_am_board_aendern(hass, freezer) -> None:
    entry = await anlegen(hass, ["sensor.x"])
    with pytest.raises(ServiceValidationError):
        await dienst(hass, "zeiten", SCHALTER, meldezeit={"minutes": 1})
    await dienst(hass, "lernmodus", SCHALTER, modus="manuell")
    await dienst(
        hass, "zeiten", SCHALTER, meldezeit={"seconds": 60}, stillstand={"seconds": 600}
    )
    a = hass.states.get(SCHALTER).attributes
    assert (a["meldezeit"], a["stillstand"]) == (60, 600)
    await spaeter(hass, freezer, minutes=10)
    assert ampel(hass, "x").state == "gestoert"
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=1)
    assert ampel(hass, "x").state == "ausfall"
    # Null hieße „immer still“ und wird nicht übernommen
    await dienst(hass, "zeiten", SCHALTER, stillstand={"seconds": 0})
    assert hass.states.get(SCHALTER).attributes["stillstand"] == 600
    assert daten(entry)["modus"] == "manuell"


async def test_betrieb(hass, freezer) -> None:
    """Vom Finden über das Lernen bis Auto, und von Hand dazwischen."""

    def betrieb():
        return hass.states.get("sensor.ampel_betrieb_profil_a").state

    entry = await anlegen(hass, ["sensor.x"], zweck="geraet", aktivste_erneuern=3)
    assert betrieb() == "sucht"
    await spaeter(hass, freezer, hours=2)
    assert betrieb() == "lernt"
    await spaeter(hass, freezer, hours=22)
    assert betrieb() == "auto"
    await dienst(hass, "neu_anlernen", SCHALTER)
    assert betrieb() == "lernt_neu"
    await spaeter(hass, freezer, hours=2)
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert betrieb() == "lernt_neu"
    await spaeter(hass, freezer, hours=22)
    assert betrieb() == "auto"
    await dienst(hass, "lernmodus", SCHALTER, modus="manuell")
    assert betrieb() == "manuell"
    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": SCHALTER}, blocking=True
    )
    assert betrieb() == "aus"
    hass.config_entries.async_remove_subentry(entry, next(iter(entry.subentries)))
    await hass.async_block_till_done()
    assert hass.states.get("sensor.ampel_betrieb_profil_a") is None
