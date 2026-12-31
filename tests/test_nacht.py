"""Nachts normal offline: Nachfrage, Sonnenstand und Nachziehen."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from homeassistant.util import dt as dt_util

from .test_erweitert import dienst
from .test_integration import ampel, einrichten, profil, setzen, spaeter


@pytest.fixture
async def haus(hass, freezer):
    """Ein Ort in Norddeutschland, 27. Dezember, mittags."""
    await hass.config.async_update(
        latitude=53.5, longitude=8.0, elevation=0, time_zone="Europe/Berlin"
    )
    freezer.move_to("2030-12-27 12:00:00+01:00")
    entry = await einrichten(hass)
    await setzen(hass, "sensor.growatt", "500")
    await profil(hass, entry, ["sensor.growatt"])
    return entry


async def bis(hass, freezer, zeit):
    """In 5-Minuten-Schritten vorspulen, wie der Takt im Betrieb."""
    ziel = datetime.fromisoformat(zeit)
    while True:
        rest = ziel - dt_util.utcnow()
        if rest <= timedelta(0):
            return
        await spaeter(hass, freezer, seconds=min(rest.total_seconds(), 300))


async def nacht(hass, freezer, aus, an):
    await bis(hass, freezer, aus)
    await setzen(hass, "sensor.growatt", "unavailable")
    await bis(hass, freezer, an)
    await setzen(hass, "sensor.growatt", "5")


async def test_nachfrage_und_antwort(hass, freezer, haus) -> None:
    w = haus.runtime_data
    await nacht(hass, freezer, "2030-12-27T16:00:00+01:00", "2030-12-28T08:45:00+01:00")
    (frage,) = w.nacht.nachfragen()
    assert frage["entity_id"] == "sensor.ampel_growatt"
    await dienst(hass, "nachts_offline", "sensor.ampel_growatt", normal=True)
    assert w.nacht.nachfragen() == []
    # Die nächste Nacht: blau statt rot, und danach keine neue Frage
    await bis(hass, freezer, "2030-12-28T16:05:00+01:00")
    await setzen(hass, "sensor.growatt", "unavailable")
    for zeit in ("2030-12-28T17:00:00+01:00", "2030-12-29T06:00:00+01:00"):
        await bis(hass, freezer, zeit)
        a = ampel(hass, "growatt")
        assert (a.state, a.attributes["grund"]) == ("pause", "geplant_offline")
    await hass.config_entries.async_reload(haus.entry_id)
    await hass.async_block_till_done()
    assert ampel(hass, "growatt").state == "pause"
    # Bleibt er am Morgen weg, wird es nach der Meldezeit rot
    await bis(hass, freezer, "2030-12-29T11:00:00+01:00")
    assert ampel(hass, "growatt").state == "ausfall"


async def test_zweites_ja_behaelt_die_grenze(hass, freezer, haus) -> None:
    """Ging die Bestätigung verloren, wird am Board noch einmal gedrückt."""
    w = haus.runtime_data
    await nacht(hass, freezer, "2030-12-27T16:00:00+01:00", "2030-12-28T08:45:00+01:00")
    await dienst(hass, "nachts_offline", "sensor.ampel_growatt", normal=True)
    beobachtet = dict(w.nacht.grenzen)
    await dienst(hass, "nachts_offline", "sensor.ampel_growatt", normal=True)
    assert w.nacht.grenzen == beobachtet


async def test_im_sommer_gilt_der_sonnenstand(hass, freezer, haus) -> None:
    await nacht(hass, freezer, "2030-12-27T16:00:00+01:00", "2030-12-28T08:45:00+01:00")
    await dienst(hass, "nachts_offline", "sensor.ampel_growatt", normal=True)
    freezer.move_to("2031-06-21 19:00:00+02:00")
    await spaeter(hass, freezer, seconds=10)
    await setzen(hass, "sensor.growatt", "unavailable")
    await spaeter(hass, freezer, minutes=6)
    assert ampel(hass, "growatt").state == "ausfall"  # taghell


async def test_trueber_tag_zieht_nach(hass, freezer, haus) -> None:
    w = haus.runtime_data
    await nacht(hass, freezer, "2030-12-27T16:20:00+01:00", "2030-12-28T08:40:00+01:00")
    await dienst(hass, "nachts_offline", "sensor.ampel_growatt", normal=True)
    (grenze,) = w.nacht.grenzen.values()
    # Heute schon um 15:40 aus: erst rot, mit der Dämmerung blau und dazugelernt
    await nacht(hass, freezer, "2030-12-28T15:40:00+01:00", "2030-12-29T09:30:00+01:00")
    (neu,) = w.nacht.grenzen.values()
    assert grenze < neu <= grenze + 6
    await bis(hass, freezer, "2030-12-29T15:42:00+01:00")
    await setzen(hass, "sensor.growatt", "unavailable")
    await spaeter(hass, freezer, minutes=6)
    assert ampel(hass, "growatt").state == "pause"


@pytest.mark.parametrize(
    ("aus", "an"),
    [
        ("2030-12-27T12:05:00+01:00", "2030-12-27T15:00:00+01:00"),  # tagsüber
        ("2030-12-27T22:00:00+01:00", "2030-12-27T22:30:00+01:00"),  # nur kurz
        ("2030-12-27T13:00:00+01:00", "2030-12-28T08:45:00+01:00"),  # ab mittags
        ("2030-12-27T16:00:00+01:00", "2030-12-29T08:45:00+01:00"),  # zwei Nächte
    ],
)
async def test_keine_frage(hass, freezer, haus, aus, an) -> None:
    await nacht(hass, freezer, aus, an)
    assert haus.runtime_data.nacht.nachfragen() == []


async def test_nein_heisst_nein(hass, freezer, haus) -> None:
    w = haus.runtime_data
    await nacht(hass, freezer, "2030-12-27T16:00:00+01:00", "2030-12-28T08:45:00+01:00")
    await dienst(hass, "nachts_offline", "sensor.ampel_growatt", normal=False)
    await nacht(hass, freezer, "2030-12-28T16:00:00+01:00", "2030-12-29T08:45:00+01:00")
    assert w.nacht.nachfragen() == []
    assert w.verlauf.bericht()["ampeln"][0]["anzahl"] == 2


async def test_mittagsausfall_verschiebt_nichts(hass, freezer, haus) -> None:
    """Im Dezember steht die Sonne auch mittags tief; das darf nicht täuschen."""
    w = haus.runtime_data
    await dienst(hass, "nachts_offline", "sensor.ampel_growatt", normal=True)
    (grenze,) = w.nacht.grenzen.values()
    await nacht(hass, freezer, "2030-12-28T11:00:00+01:00", "2030-12-28T11:30:00+01:00")
    assert list(w.nacht.grenzen.values()) == [grenze]
