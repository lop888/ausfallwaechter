"""Befunde aus der Nachprüfung der 0.6.5, wie sie dort stehen: V05, Q02 und B03.

Bei Q02 ist entschieden: Auch kurze Pausen zählen genau. Was B03 am Board betrifft,
steht in board.test.mjs und browser.test.mjs; hier nur die Quote dahinter.
"""

from datetime import timedelta

import pytest

from .test_integration import ampel, setzen, spaeter
from .test_quote import achse, anlegen, ausfall
from .test_verlauf import schalten


@pytest.mark.parametrize("rueck", [5, 10, 15])
async def test_korrektur(hass, freezer, rueck):
    e = await anlegen(hass, freezer)
    await spaeter(hass, freezer, hours=3)
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=10)
    assert ampel(hass, "x").state == "ausfall"
    freezer.tick(timedelta(minutes=-rueck))
    await setzen(hass, "sensor.x", "1")
    assert sum(a["dauer"] for a in e.runtime_data.verlauf.bericht()["ampeln"]) == 600


@pytest.mark.parametrize("pause", [9, 10])
async def test_pausen(hass, freezer, pause):
    e = await anlegen(hass, freezer)
    await ausfall(hass, freezer, 10)
    for _ in range(60):
        await schalten(hass, "profil_a", "off")
        freezer.tick(timedelta(seconds=pause))
        await schalten(hass, "profil_a", "on")
        freezer.tick(timedelta(seconds=1))
    a = achse(e)
    print("PAUSEN", pause, a)
    assert a["ueberwacht"] == 660
    assert a["quote"] == pytest.approx(60 / 660)


async def test_ohne_ereignis(hass, freezer):
    e = await anlegen(hass, freezer)
    await spaeter(hass, freezer, minutes=10)
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=10)

    def marke():
        return [
            ampel(hass, name).last_updated
            for name in ("gesamt", "ladezeit")
            if ampel(hass, name)
        ]

    alt = marke()
    assert achse(e)["quote"] == pytest.approx(0.5)
    for _ in range(60):
        await spaeter(hass, freezer, minutes=1)
    print("MARKEN", alt, marke(), achse(e))
    assert achse(e)["quote"] == pytest.approx(0.125)
