"""Viele Ampeln dürfen Home Assistant nicht spürbar aufhalten."""

from __future__ import annotations

import time

from .test_integration import einrichten, profil


async def test_500_entitaeten(hass) -> None:
    ziele = [f"sensor.last_{n}" for n in range(500)]
    for z in ziele:
        hass.states.async_set(z, "1")
    entry = await einrichten(hass)
    await profil(hass, entry, ziele, ["offline", "bereich"], {"wert_min": 0})
    waechter = entry.runtime_data
    beginn = time.perf_counter()
    waechter._alle_pruefen()
    takt = time.perf_counter() - beginn
    beginn = time.perf_counter()
    for n in range(5000):
        hass.states.async_set(ziele[n % 500], str(n))
    await hass.async_block_till_done()
    je_aenderung = (time.perf_counter() - beginn) / 5000
    print(f"Takt {takt * 1000:.1f} ms, je Änderung {je_aenderung * 1e6:.0f} µs")
    assert takt < 0.25
    assert je_aenderung < 0.002
