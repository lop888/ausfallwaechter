"""Befunde aus der Durchsicht der 0.6.2, damit sie nicht wiederkommen."""

from __future__ import annotations

from collections import Counter
from datetime import timedelta

import pytest
from homeassistant.core import callback
from homeassistant.util import dt as dt_util

from .test_erweitert import key, netz  # noqa: F401
from .test_integration import (
    ampel,
    einrichten,
    gestartet,
    neustart,
    profil,
    setzen,
    spaeter,
)


async def neu_laden(hass, entry) -> None:
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()


async def switch_weg(hass, freezer) -> None:
    """Switch und Accesspoint fallen zusammen aus, zehn Minuten lang."""
    await setzen(hass, "sensor.switch", "unavailable")
    await setzen(hass, "sensor.ap", "unavailable")
    await spaeter(hass, freezer, minutes=10)
    assert ampel(hass, "ap").attributes["grund"] == "folge"


# --- Meldezeit nach einem Folgeausfall ---------------------------------------------


async def test_restzeit(hass, freezer, netz) -> None:  # noqa: F811
    """Die fünf Minuten zählen ab der Behebung, nicht ab der Prüfung davor."""
    weg = dt_util.utcnow()
    await switch_weg(hass, freezer)
    freezer.tick(timedelta(seconds=8))
    await setzen(hass, "sensor.switch", "1")
    behoben = dt_util.utcnow()
    await spaeter(hass, freezer, seconds=292)
    a = ampel(hass, "ap")
    assert a.state == "gestoert"
    # An der Ampel steht daneben weiter, seit wann wirklich etwas nicht stimmt
    assert a.attributes["seit"] == weg
    assert a.attributes["meldung_ab"] == behoben + timedelta(minutes=5)
    await spaeter(hass, freezer, seconds=10)  # der nächste Takt
    assert ampel(hass, "ap").state == "ausfall"
    assert ampel(hass, "ap").attributes["seit"] == weg


async def test_pruefen_verlaengert_die_frist_nicht(hass, freezer, netz) -> None:  # noqa: F811
    await switch_weg(hass, freezer)
    await setzen(hass, "sensor.switch", "1")
    for _ in range(29):
        await spaeter(hass, freezer, seconds=10)
        await setzen(hass, "sensor.switch", str(dt_util.utcnow().timestamp()))
        assert ampel(hass, "ap").state == "gestoert"
    await spaeter(hass, freezer, seconds=10)
    assert ampel(hass, "ap").state == "ausfall"


async def test_erst_die_letzte_ursache_gibt_frei(hass, freezer) -> None:
    entry = await einrichten(hass)
    for n in ("switch", "router", "ap"):
        await setzen(hass, f"sensor.{n}", "1")
    await profil(hass, entry, ["sensor.switch", "sensor.router"], name="Netz")
    ursachen = [key(entry, "switch"), key(entry, "router")]
    await profil(hass, entry, ["sensor.ap"], name="WLAN", haengt_ab_von=ursachen)
    for n in ("switch", "router", "ap"):
        await setzen(hass, f"sensor.{n}", "unavailable")
    await spaeter(hass, freezer, minutes=10)
    await setzen(hass, "sensor.switch", "1")
    await spaeter(hass, freezer, minutes=10)
    assert ampel(hass, "ap").attributes["ursache"] == "router"
    await setzen(hass, "sensor.router", "1")
    await spaeter(hass, freezer, minutes=4, seconds=59)
    assert ampel(hass, "ap").state == "gestoert"
    # Wackelt eine davon nur, hält die Meldezeit so lange an
    await setzen(hass, "sensor.router", "unavailable")
    await spaeter(hass, freezer, minutes=4, seconds=50)
    assert ampel(hass, "ap").attributes["grund"] == "folge"
    await setzen(hass, "sensor.router", "1")
    assert ampel(hass, "ap").state == "gestoert"
    # Fällt sie noch einmal richtig aus, beginnt es danach wieder von vorn
    await setzen(hass, "sensor.router", "unavailable")
    await spaeter(hass, freezer, minutes=5)
    assert ampel(hass, "ap").attributes["grund"] == "folge"
    await setzen(hass, "sensor.router", "1")
    await spaeter(hass, freezer, minutes=4, seconds=59)
    assert ampel(hass, "ap").state == "gestoert"
    await spaeter(hass, freezer, seconds=10)
    assert ampel(hass, "ap").state == "ausfall"


# --- Dieselbe Frist über das Neuladen hinweg ----------------------------------------


async def test_reload_restzeit(hass, freezer, netz) -> None:  # noqa: F811
    """Neuladen macht die Frist nicht kürzer und nicht länger."""
    await switch_weg(hass, freezer)
    await setzen(hass, "sensor.switch", "1")
    faellig = dt_util.utcnow() + timedelta(minutes=5)
    for _ in range(4):
        await spaeter(hass, freezer, minutes=1)
        assert ampel(hass, "ap").state == "gestoert"
        await neu_laden(hass, netz)
        assert ampel(hass, "ap").state == "gestoert"
        assert ampel(hass, "ap").attributes["meldung_ab"] == faellig
    await spaeter(hass, freezer, seconds=50)
    assert ampel(hass, "ap").state == "gestoert"
    await spaeter(hass, freezer, seconds=10)
    assert ampel(hass, "ap").state == "ausfall"
    await neu_laden(hass, netz)
    assert ampel(hass, "ap").state == "ausfall"


@pytest.mark.parametrize("wann", ["danach", "solange nichts geladen ist"])
async def test_reload_solange_die_ursache_besteht(
    hass,
    freezer,
    netz,  # noqa: F811
    wann,
) -> None:
    await switch_weg(hass, freezer)
    await neu_laden(hass, netz)
    assert ampel(hass, "ap").attributes["grund"] == "folge"
    await spaeter(hass, freezer, minutes=10)
    if wann == "danach":
        await setzen(hass, "sensor.switch", "1")
    else:
        assert await hass.config_entries.async_unload(netz.entry_id)
        await setzen(hass, "sensor.switch", "1")
        await spaeter(hass, freezer, minutes=10)
        # Bemerkt wird die Behebung erst jetzt, also zählt es ab hier
        assert await hass.config_entries.async_setup(netz.entry_id)
        await hass.async_block_till_done()
    assert ampel(hass, "ap").state == "gestoert"
    await spaeter(hass, freezer, minutes=4, seconds=50)
    assert ampel(hass, "ap").state == "gestoert"
    await spaeter(hass, freezer, seconds=10)
    assert ampel(hass, "ap").state == "ausfall"


async def test_neustart_mit_daten_von_frueher(
    hass,
    freezer,
    netz,  # noqa: F811
    hass_storage,
) -> None:
    """Bis 0.6.2 standen nur Beginn und Ausfall im Speicher."""
    await setzen(hass, "sensor.shelly", "unavailable")
    seit = dt_util.utcnow()
    await spaeter(hass, freezer, minutes=6)
    assert ampel(hass, "shelly").state == "ausfall"
    await switch_weg(hass, freezer)

    def wie_frueher() -> None:
        alt = hass_storage[f"ausfallwaechter.{netz.entry_id}"]["data"]["stoerungen"]
        assert len(alt) == 3
        for stoerung in alt.values():
            del stoerung["folge"], stoerung["frei_ab"]
            assert stoerung.keys() == {"seit", "ausfall"}

    assert await hass.config_entries.async_unload(netz.entry_id)
    wie_frueher()
    assert await hass.config_entries.async_setup(netz.entry_id)
    await hass.async_block_till_done()
    assert ampel(hass, "switch").state == "ausfall"
    for n in ("ap", "shelly"):
        assert ampel(hass, n).attributes["grund"] == "folge"
    assert ampel(hass, "shelly").attributes["seit"] == seit

    # So kommt das Update in Wirklichkeit an: mit einem Neustart
    await setzen(hass, "sensor.switch", "1")
    await neustart(hass, netz, hass_storage)
    await gestartet(hass)
    await spaeter(hass, freezer, seconds=120)
    assert ampel(hass, "ap").state == "gestoert"
    await spaeter(hass, freezer, minutes=4, seconds=50)
    assert ampel(hass, "ap").state == "gestoert"
    await spaeter(hass, freezer, seconds=10)
    assert ampel(hass, "ap").state == "ausfall"


async def test_neustart_waehrend_die_ursache_besteht(
    hass,
    freezer,
    netz,  # noqa: F811
    hass_storage,
) -> None:
    """Der Folgeausfall war nie gemeldet und beginnt nach dem Start von vorn."""
    await switch_weg(hass, freezer)
    await neustart(hass, netz, hass_storage)
    hass.states.async_set("sensor.switch", "1")
    await gestartet(hass)
    await spaeter(hass, freezer, seconds=120)
    a = ampel(hass, "ap")
    assert (a.state, a.attributes["seit"]) == ("gestoert", dt_util.utcnow())
    await spaeter(hass, freezer, minutes=5)
    assert ampel(hass, "ap").state == "ausfall"


async def test_uhr_zurueckgestellt(hass, freezer, netz) -> None:  # noqa: F811
    """Sonst käme die Meldung erst, wenn die Uhr wieder so weit ist."""
    await switch_weg(hass, freezer)
    await setzen(hass, "sensor.switch", "1")
    freezer.tick(timedelta(hours=-3))
    await neu_laden(hass, netz)
    assert ampel(hass, "ap").state == "gestoert"
    await spaeter(hass, freezer, minutes=5)
    assert ampel(hass, "ap").state == "ausfall"


# --- Der Messwert in der Meldung ----------------------------------------------------


async def zu_hoch(hass) -> None:
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "10")
    await profil(hass, entry, ["sensor.x"], ["bereich"], {"wert_max": 30})
    await setzen(hass, "sensor.x", "31")


async def test_messwert(hass, freezer) -> None:
    """In der Meldung steht der aktuelle Wert, Beginn und Meldezeit bleiben gleich."""
    await zu_hoch(hass)
    seit = dt_util.utcnow()
    await setzen(hass, "sensor.x", "90")
    await spaeter(hass, freezer, minutes=1)
    a = ampel(hass, "x")
    assert (a.state, a.attributes["wert"]) == ("gestoert", "90")
    assert "90" in a.attributes["meldung"]
    assert a.attributes["seit"] == seit
    assert a.attributes["meldung_ab"] == seit + timedelta(minutes=5)

    # Wer beim Umspringen auf Rot benachrichtigt wird, bekommt den Wert von jetzt
    await spaeter(hass, freezer, minutes=3, seconds=55)
    await setzen(hass, "sensor.x", "95")
    assert ampel(hass, "x").attributes["wert"] == "90"
    await spaeter(hass, freezer, seconds=10)
    a = ampel(hass, "x")
    assert (a.state, a.attributes["wert"]) == ("ausfall", "95")
    assert a.attributes["seit"] == seit
    (meldung,) = ampel(hass, "gesamt").attributes["meldungen"]
    assert "95" in meldung

    # Danach bleibt er aktuell, auch wenn sich nichts mehr bewegt
    await setzen(hass, "sensor.x", "40")
    await spaeter(hass, freezer, minutes=1)
    assert ampel(hass, "x").attributes["wert"] == "40"


async def test_messwert_schreibt_hoechstens_jede_minute(hass, freezer) -> None:
    """Sonst landete jede Messung zusätzlich mit zwei Ampeln in der Datenbank."""
    await zu_hoch(hass)
    await spaeter(hass, freezer, minutes=6)
    assert ampel(hass, "x").state == "ausfall"
    geschrieben: Counter[str] = Counter()

    @callback
    def mitzaehlen(event) -> None:
        geschrieben[event.data["entity_id"]] += 1

    hass.bus.async_listen("state_changed", mitzaehlen)
    for n in range(10 * 60 // 5):
        await setzen(hass, "sensor.x", str(100 + n))
        await spaeter(hass, freezer, seconds=5)
    assert geschrieben.pop("sensor.x") == 120
    assert geschrieben == {"sensor.ampel_x": 10, "sensor.ampel_gesamt": 10}
