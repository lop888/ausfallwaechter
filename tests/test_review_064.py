"""Befunde aus der Nachprüfung der 0.6.4, wie sie dort stehen: L01, V03, V04 und Q01.

Bei Q01 ist inzwischen entschieden: Die Quote gilt nur für die überwachte Zeit.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from homeassistant.util import dt as dt_util

from .test_erweitert import dienst
from .test_integration import ampel, einrichten, profil, setzen, spaeter
from .test_verlauf import schalten


async def start(hass, freezer):
    await hass.config.async_set_time_zone("Europe/Berlin")
    freezer.move_to("2030-01-01T10:00:00+01:00")
    e = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    await profil(hass, e, ["sensor.x"], modus="manuell")
    return e


async def test_rand(hass, freezer):
    e = await start(hass, freezer)
    await spaeter(hass, freezer, hours=13)
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, hours=2)
    await setzen(hass, "sensor.x", "1")
    await spaeter(hass, freezer, days=29)
    b = e.runtime_data.verlauf.bericht()
    a = b["ampeln"][0]
    z = a["ausfaelle"][0]
    assert a["dauer"] == 3600
    assert (
        dt_util.parse_datetime(z["bis"]) - dt_util.parse_datetime(z["von"])
    ).total_seconds() == a["dauer"]


async def test_rand_genau(hass, freezer):
    e = await start(hass, freezer)
    await spaeter(hass, freezer, hours=13)
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, hours=1)
    await setzen(hass, "sensor.x", "1")
    await spaeter(hass, freezer, days=29, hours=1)
    b = e.runtime_data.verlauf.bericht()
    assert b["ampeln"] == []


async def test_uhr(hass, freezer):
    e = await start(hass, freezer)
    await spaeter(hass, freezer, hours=3)
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=10)
    freezer.tick(timedelta(hours=-1))
    await setzen(hass, "sensor.x", "1")
    b = e.runtime_data.verlauf.bericht()
    for a in b["ampeln"]:
        for z in a["ausfaelle"]:
            assert dt_util.parse_datetime(z["von"]) <= dt_util.parse_datetime(z["bis"])


async def test_pause_quote(hass, freezer):
    e = await start(hass, freezer)
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=10)
    await schalten(hass, "profil_a", "off")
    await spaeter(hass, freezer, minutes=80)
    await schalten(hass, "profil_a", "on")
    await spaeter(hass, freezer, minutes=10)
    b = e.runtime_data.verlauf.bericht()
    a = b["zeitachse"]["ampeln"]["sensor.ampel_x"]
    assert b["ampeln"][0]["dauer"] == 1200
    assert a["quote"] == pytest.approx(0, abs=0.001)


@pytest.mark.anlernen
async def test_lernende(hass, freezer):
    e = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    await profil(hass, e, ["sensor.x"], aussetzer_lernen=True)
    await spaeter(hass, freezer, hours=23, minutes=58)
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=2)
    await spaeter(hass, freezer, minutes=1)
    assert ampel(hass, "x").state == "gestoert"
    await spaeter(hass, freezer, minutes=5)
    b = e.runtime_data.verlauf.bericht()
    assert b["ampeln"][0]["dauer"] == 360


async def test_wieder_ein(hass, freezer):
    e = await start(hass, freezer)
    await schalten(hass, "profil_a", "off")
    await spaeter(hass, freezer, minutes=20)
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=20)
    await schalten(hass, "profil_a", "on")
    await spaeter(hass, freezer, minutes=7)
    b = e.runtime_data.verlauf.bericht()
    assert b["ampeln"][0]["dauer"] == 420


@pytest.mark.anlernen
async def test_manuell_nach_lernen(hass, freezer):
    e = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    await profil(hass, e, ["sensor.x"], aussetzer_lernen=True)
    await spaeter(hass, freezer, minutes=30)
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=3)
    await dienst(hass, "lernmodus", "switch.ampel_profil_a", modus="manuell")
    await spaeter(hass, freezer, minutes=6)
    a = e.runtime_data.verlauf.bericht()["ampeln"][0]
    assert a["dauer"] == 360


@pytest.mark.parametrize(
    ("day", "seconds"), [("2030-03-31", 23 * 3600), ("2030-10-27", 25 * 3600)]
)
async def test_zeitwechsel(hass, freezer, day, seconds):
    await hass.config.async_set_time_zone("Europe/Berlin")
    freezer.move_to(
        day + ("T00:00:00+01:00" if seconds == 82800 else "T00:00:00+02:00")
    )
    e = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    await profil(hass, e, ["sensor.x"], modus="manuell")
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, seconds=seconds)
    await setzen(hass, "sensor.x", "1")
    b = e.runtime_data.verlauf.bericht()
    assert b["ampeln"][0]["dauer"] == seconds
    assert b["zeitachse"]["ampeln"]["sensor.ampel_x"]["tage"] == {28: seconds}


@pytest.mark.anlernen
async def test_zweites_lernende(hass, freezer):
    e = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    await profil(hass, e, ["sensor.x"], aussetzer_lernen=True)
    await spaeter(hass, freezer, hours=25)
    await dienst(hass, "neu_anlernen", "switch.ampel_profil_a")
    await spaeter(hass, freezer, hours=23, minutes=58)
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=2)
    await spaeter(hass, freezer, minutes=6)
    a = e.runtime_data.verlauf.bericht()["ampeln"][0]
    assert a["dauer"] == 360


@pytest.mark.anlernen
async def test_lernen_bereits_rot(hass, freezer):
    e = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    await profil(hass, e, ["sensor.x"], aussetzer_lernen=True)
    await spaeter(hass, freezer, minutes=30)
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=10)
    await dienst(hass, "lernmodus", "switch.ampel_profil_a", modus="manuell")
    await spaeter(hass, freezer, minutes=6)
    a = e.runtime_data.verlauf.bericht()["ampeln"][0]
    assert a["dauer"] == 360
