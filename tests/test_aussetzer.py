"""Regelmäßige kurze Aussetzer anlernen."""

from __future__ import annotations

from datetime import timedelta

from custom_components.ausfallwaechter.regeln import meldezeit

from .test_erweitert import key
from .test_integration import ampel, einrichten, profil, setzen, spaeter


def test_rechnung() -> None:
    fest = timedelta(minutes=5)
    assert meldezeit(fest, []) == fest
    assert meldezeit(fest, [60, 120]) == fest
    assert meldezeit(fest, [60, 600]) == timedelta(minutes=15)


async def aussetzen(hass, freezer, minuten, *, danach=60, entity_id="sensor.x"):
    await setzen(hass, entity_id, "unavailable")
    await spaeter(hass, freezer, minutes=minuten)
    farbe = ampel(hass, entity_id.partition(".")[2]).attributes["farbe"]
    await setzen(hass, entity_id, "1")
    await spaeter(hass, freezer, minutes=danach)
    return farbe


async def anlegen(hass, **mehr):
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    await profil(hass, entry, ["sensor.x"], aussetzer_lernen=True, **mehr)
    return entry


async def test_anlernen_und_verlernen(hass, freezer) -> None:
    entry = await anlegen(hass)
    for minuten in (6, 10, 8):
        assert await aussetzen(hass, freezer, minuten) == "rot"
    await spaeter(hass, freezer, hours=24)
    # Längster 10 Minuten, plus 50 %
    assert ampel(hass, "x").attributes["meldezeit_gelernt"] == 15 * 60
    assert await aussetzen(hass, freezer, 14) == "gelb"
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert ampel(hass, "x").attributes["meldezeit_gelernt"] == 15 * 60
    assert await aussetzen(hass, freezer, 15) == "rot"
    # Drei ruhige Tage: wieder die eingestellte Meldezeit
    await spaeter(hass, freezer, days=3)
    await spaeter(hass, freezer, days=3)
    assert "meldezeit_gelernt" not in ampel(hass, "x").attributes
    assert await aussetzen(hass, freezer, 6) == "rot"


async def test_zwei_sind_nicht_regelmaessig(hass, freezer) -> None:
    await anlegen(hass)
    for _ in range(2):
        await aussetzen(hass, freezer, 10)
    await spaeter(hass, freezer, hours=24)
    assert "meldezeit_gelernt" not in ampel(hass, "x").attributes


async def test_lange_ausfaelle_werden_nicht_angelernt(hass, freezer) -> None:
    await anlegen(hass)
    for _ in range(4):
        await aussetzen(hass, freezer, 61)
    await spaeter(hass, freezer, hours=24)
    assert "meldezeit_gelernt" not in ampel(hass, "x").attributes


async def test_abgeschaltet(hass, freezer) -> None:
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    await profil(hass, entry, ["sensor.x"], aussetzer_lernen=False)
    for _ in range(4):
        await aussetzen(hass, freezer, 10)
    await spaeter(hass, freezer, hours=24)
    assert entry.runtime_data.lernen.aktivitaet == {}
    assert "meldezeit_gelernt" not in ampel(hass, "x").attributes


async def test_folgeausfaelle_lehren_nichts(hass, freezer) -> None:
    entry = await einrichten(hass)
    for n in ("switch", "x"):
        await setzen(hass, f"sensor.{n}", "1")
    await profil(hass, entry, ["sensor.switch"], name="Netz")
    await profil(
        hass,
        entry,
        ["sensor.x"],
        aussetzer_lernen=True,
        haengt_ab_von=[key(entry, "switch")],
    )
    for _ in range(4):
        await setzen(hass, "sensor.switch", "unavailable")
        await aussetzen(hass, freezer, 10)
        await setzen(hass, "sensor.switch", "1")
        await spaeter(hass, freezer, minutes=10)
    await spaeter(hass, freezer, hours=24)
    assert "meldezeit_gelernt" not in ampel(hass, "x").attributes
