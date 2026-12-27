"""Zufällige Abläufe gegen ein eigenes, bewusst einfaches Vergleichsmodell."""

from __future__ import annotations

import random

import pytest

from .test_integration import ampel, einrichten, profil, setzen, spaeter

WERTE = ["1", "5", "9", "20", "-3", "nan", "text", "unavailable", "unknown"]
MELDEZEIT = 60


def schlecht(wert: str | None) -> bool:
    if wert in (None, "unavailable", "unknown"):
        return True
    try:
        return not 0 <= float(wert) <= 10
    except ValueError:
        return True


@pytest.mark.parametrize("saat", range(25))
async def test_zufall(hass, freezer, saat) -> None:
    zufall = random.Random(saat)
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    await profil(
        hass,
        entry,
        ["sensor.x"],
        ["offline", "unbekannt", "bereich"],
        {"wert_min": 0, "wert_max": 10},
        meldezeit={"seconds": MELDEZEIT},
    )
    wert: str | None = "1"
    dauer: int | None = None  # Sekunden seit Beginn der Auffälligkeit
    for schritt in range(60):
        tat = zufall.random()
        if tat < 0.45:
            wert = zufall.choice(WERTE)
            await setzen(hass, "sensor.x", wert)
        elif tat < 0.5:
            wert = None
            hass.states.async_remove("sensor.x")
            await hass.async_block_till_done()
        elif tat < 0.55:
            await hass.config_entries.async_reload(entry.entry_id)
            await hass.async_block_till_done()
        else:
            sekunden = zufall.choice([10, 20, 30, 70])
            if dauer is not None:
                dauer += sekunden
            await spaeter(hass, freezer, seconds=sekunden)
        if not schlecht(wert):
            dauer = None
        elif dauer is None:
            dauer = 0
        soll = "ok"
        if dauer is not None:
            soll = "ausfall" if dauer >= MELDEZEIT else "gestoert"
        ist = ampel(hass, "x")
        assert ist.state == soll, (saat, schritt, wert, dauer, ist)
        problem = hass.states.get("binary_sensor.ampel_ausfall").state
        assert problem == ("on" if soll == "ausfall" else "off")
