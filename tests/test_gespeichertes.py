"""Kaputte Speicherdateien: Der Ausfallwächter startet trotzdem und wirft nichts weg."""

from __future__ import annotations

import copy
import random
from datetime import timedelta

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.util import dt as dt_util

from custom_components.ausfallwaechter import gespeichertes as g

from .test_integration import ampel, einrichten, profil, setzen, spaeter

MUELL = [
    None,
    "",
    "kaputt",
    0,
    -1,
    1e30,
    True,
    [],
    {},
    [1],
    {"x": 1},
    [[]],
    [None],
    "2026-12-01",
    "2026-12-01T00:00:00",
    "2026-13-01T00:00:00+00:00",
    "0001-01-01T00:00:00+00:00",
]


async def gefuellt(hass, freezer):
    """Ein Eintrag mit allem, was gespeichert werden kann."""
    entry = await einrichten(hass)
    for x in "abc":
        await setzen(hass, f"sensor.{x}", "1")
    await profil(hass, entry, ["sensor.a", "sensor.b"], aktivste_erneuern="7")
    await profil(hass, entry, ["sensor.c"], name="Zwei")
    for _ in range(3):
        await setzen(hass, "sensor.c", "unavailable")
        await spaeter(hass, freezer, minutes=6)
        await setzen(hass, "sensor.c", "2")
        await spaeter(hass, freezer, minutes=3)
    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": "switch.ampel_profil_a"}, blocking=True
    )
    await spaeter(hass, freezer, minutes=3)
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": "switch.ampel_profil_a"}, blocking=True
    )
    await setzen(hass, "sensor.c", "unavailable")
    await spaeter(hass, freezer, minutes=6)
    freezer.tick(timedelta(minutes=-20))
    await spaeter(hass, freezer, seconds=10)
    assert await hass.config_entries.async_unload(entry.entry_id)
    return entry


def dateien(entry):
    return [f"ausfallwaechter.{entry.entry_id}{e}" for e in ("", ".verlauf")]


def stellen(x, weg=()):
    yield weg
    if isinstance(x, (dict, list)):
        for k in x if isinstance(x, dict) else range(len(x)):
            yield from stellen(x[k], (*weg, k))


def ersetzt(x, weg, durch):
    if not weg:
        return durch
    x = copy.deepcopy(x)
    ziel = x
    for k in weg[:-1]:
        ziel = ziel[k]
    ziel[weg[-1]] = durch
    return x


async def laeuft(hass, freezer, entry, was):
    """Laden, prüfen, Störung, Erholung, Bericht und wieder entladen."""
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED, was
    await setzen(hass, "sensor.c", "3")
    await setzen(hass, "sensor.a", "unavailable")
    await spaeter(hass, freezer, minutes=1)
    await setzen(hass, "sensor.a", "4")
    await spaeter(hass, freezer, seconds=10)
    assert ampel(hass, "c").state == "ok", was
    w = entry.runtime_data
    for zeile in w.verlauf.bericht()["ampeln"]:
        assert zeile["dauer"] >= 0, was
    assert await hass.config_entries.async_unload(entry.entry_id), was


async def test_jede_stelle_einmal_kaputt(hass, hass_storage, freezer, caplog) -> None:
    entry = await gefuellt(hass, freezer)
    wuerfel = random.Random(67)
    gut = {d: copy.deepcopy(hass_storage[d]["data"]) for d in dateien(entry)}
    faelle = [(d, weg) for d in gut for weg in stellen(gut[d])]
    assert len(faelle) > 80
    for d, weg in faelle:
        for muell in wuerfel.sample(MUELL, 3):
            for name, daten in gut.items():
                hass_storage[name]["data"] = copy.deepcopy(daten)
            hass_storage[d]["data"] = ersetzt(gut[d], weg, copy.deepcopy(muell))
            await laeuft(hass, freezer, entry, (d[-8:], weg, muell))
    assert not [
        r
        for r in caplog.records
        if r.levelname == "ERROR" and "ausfallwaechter" in r.getMessage()
    ]


async def test_heile_daten_bleiben_wie_sie_sind(hass, hass_storage, freezer) -> None:
    entry = await gefuellt(hass, freezer)
    for d, form in zip(dateien(entry), (g.STAND, g.VERLAUF), strict=True):
        assert form(hass_storage[d]["data"]) == hass_storage[d]["data"]
    await hass.config_entries.async_setup(entry.entry_id)
    assert not [k for k in hass_storage if k.endswith(g.UNLESBAR)]


async def test_kaputtes_bleibt_liegen(hass, hass_storage, freezer, caplog) -> None:
    """Der Rest gilt weiter, das Alte liegt daneben, Löschen räumt beides auf."""
    entry = await gefuellt(hass, freezer)
    stand, verlauf = dateien(entry)
    kaputt = copy.deepcopy(hass_storage[verlauf]["data"])
    ampeln = list(kaputt["ausfaelle"])
    kaputt["luecken"] = "kaputt"
    hass_storage[verlauf]["data"] = copy.deepcopy(kaputt)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass_storage[verlauf + g.UNLESBAR]["data"] == kaputt
    assert "unbrauchbar" in caplog.text
    assert stand + g.UNLESBAR not in hass_storage
    bericht = entry.runtime_data.verlauf.bericht()["ampeln"]
    assert [k.rpartition("-")[2] for k in ampeln] == ["sensor.c"]
    assert [z["name"] for z in bericht if z["anzahl"]] == ["c"]
    await hass.config_entries.async_remove(entry.entry_id)
    assert not [k for k in hass_storage if k.startswith("ausfallwaechter")]


@pytest.mark.parametrize("muell", MUELL, ids=repr)
async def test_ladezeiten(hass, hass_storage, muell) -> None:
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    await profil(hass, entry, ["sensor.x"])
    assert await hass.config_entries.async_unload(entry.entry_id)
    start = {
        "beginn": dt_util.utcnow().isoformat(),
        "gestartet": 3.0,
        "dauer": 2.0,
        "offen": 0,
        "ausgenommen": [],
        "integrationen": [
            {
                "name": "Shelly",
                "domain": "shelly",
                "dauer": 2.0,
                "offen": 0,
                "werte": [
                    {"entity_id": "sensor.x", "name": "X", "geraet": None, "dauer": 2.0}
                ],
            }
        ],
    }
    key = f"ausfallwaechter.{entry.entry_id}.ladezeiten"
    for weg in [(), *stellen({"verlauf": [start]})]:
        daten = ersetzt({"verlauf": [start]}, weg, copy.deepcopy(muell))
        hass_storage[key] = {
            "version": 1,
            "minor_version": 1,
            "key": key,
            "data": daten,
        }
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert entry.state is ConfigEntryState.LOADED, weg
        assert hass.states.get("sensor.ampel_ladezeit"), weg
        for s in entry.runtime_data.ladezeiten.verlauf:
            assert {"beginn", "integrationen", "ausgenommen", "offen"} <= s.keys()
        assert await hass.config_entries.async_unload(entry.entry_id)
