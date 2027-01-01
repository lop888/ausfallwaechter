"""Prüfung 0.6.12, rechnen: Regeln, Einheiten, Gespeichertes, Nacht, Ladezeit."""

from __future__ import annotations

import copy
import random
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import State
from homeassistant.util import dt as dt_util

from custom_components.ausfallwaechter import einheiten
from custom_components.ausfallwaechter import gespeichertes as g
from custom_components.ausfallwaechter.nacht import Nacht
from custom_components.ausfallwaechter.regeln import Regel, _bereich

from .test_erweitert import dienst
from .test_gespeichertes import MUELL, ersetzt, stellen
from .test_integration import (
    ampel,
    einrichten,
    gestartet,
    neustart,
    profil,
    setzen,
    spaeter,
)
from .test_ladezeit import beginn  # noqa: F401
from .test_nacht import bis, haus, nacht  # noqa: F401
from .test_uhr import verstellen

NAME = "sensor.ampel_growatt"


async def ja(hass, entry) -> float:
    """Von Hand „nachts normal offline“, ohne Beobachtung: 5 Grad."""
    await dienst(hass, "nachts_offline", NAME, normal=True)
    (grenze,) = entry.runtime_data.nacht.grenzen.values()
    assert grenze == 5
    return grenze


# --- B1: Die Nacht wächst ohne Ende ---------------------------------------------------


async def test_b1_mittags_kaputt_bleibt_nicht_still(hass, freezer, haus) -> None:  # noqa: F811
    """Zwei trübe Tage im Dezember, und der ganze Tag gilt als Nacht (Sonne: 13°)."""
    await ja(hass, haus)
    await nacht(hass, freezer, "2030-12-28T14:40:00+01:00", "2030-12-29T10:00:00+01:00")
    await nacht(hass, freezer, "2030-12-29T13:20:00+01:00", "2030-12-30T10:30:00+01:00")
    await bis(hass, freezer, "2030-12-30T12:00:00+01:00")
    await setzen(hass, "sensor.growatt", "unavailable")
    await bis(hass, freezer, "2030-12-30T13:00:00+01:00")
    assert ampel(hass, "growatt").state == "ausfall"


@pytest.mark.parametrize("saat", range(4))
async def test_b1_ein_jahr(hass, freezer, haus, saat) -> None:  # noqa: F811
    """Klar schaltet er bei 1,5° ab, trüb früher. Höher als 9° fängt keine Nacht an."""
    zufall = random.Random(saat)
    n = Nacht(SimpleNamespace(hass=hass))
    n.grenzen["k"] = 3.0
    for tag in range(365):
        zeit = datetime.fromisoformat("2026-03-01T12:30:00+01:00")
        zeit += timedelta(days=tag)
        aus = 1.5 + zufall.expovariate(1 / 1.5)
        while n.hoehe(zeit) > aus:
            zeit += timedelta(minutes=5)
        n.nachziehen("k", zeit)
    assert n.grenzen["k"] <= 9


# --- B2: Ein Ausfall über den ganzen Tag verschiebt die Nacht -------------------------


async def test_b2_den_ganzen_tag_kaputt(hass, freezer, haus) -> None:  # noqa: F811
    """Morgens um zehn ausgefallen, abends noch weg: Das war kein früher Abend."""
    grenze = await ja(hass, haus)
    await bis(hass, freezer, "2030-12-28T09:50:00+01:00")
    await setzen(hass, "sensor.growatt", "unavailable")
    await bis(hass, freezer, "2030-12-28T12:00:00+01:00")
    assert ampel(hass, "growatt").state == "ausfall"
    await bis(hass, freezer, "2030-12-28T18:00:00+01:00")
    assert ampel(hass, "growatt").state == "pause"
    assert list(haus.runtime_data.nacht.grenzen.values()) == [grenze]


async def test_b2_erst_am_nachmittag_wieder_da(hass, freezer, haus) -> None:  # noqa: F811
    """Morgens nicht gekommen, um drei repariert: Das war kein später Morgen."""
    grenze = await ja(hass, haus)
    await nacht(hass, freezer, "2030-12-28T16:30:00+01:00", "2030-12-29T15:00:00+01:00")
    assert list(haus.runtime_data.nacht.grenzen.values()) == [grenze]


# --- B3: Nachts ging die Uhr vor ------------------------------------------------------


async def eingefroren(hass, freezer, um) -> str:
    await hass.config.async_update(
        latitude=53.5, longitude=8.0, elevation=0, time_zone="Europe/Berlin"
    )
    freezer.move_to("2030-06-10 08:00:00+02:00")
    entry = await einrichten(hass)
    await setzen(hass, "sensor.growatt", "500")
    await profil(
        hass,
        entry,
        ["sensor.growatt"],
        ["offline", "unveraendert"],
        {"unveraendert_seit": {"hours": 2}, "zeit_automatisch": False},
    )
    await dienst(hass, "nachts_offline", NAME, normal=True)
    if um:
        await verstellen(hass, freezer, entry, hours=um)
        await verstellen(hass, freezer, entry, hours=-um)
    await setzen(hass, "sensor.growatt", "501")
    await bis(hass, freezer, "2030-06-10T12:00:00+02:00")
    return ampel(hass, "growatt").attributes["grund"]


@pytest.mark.parametrize("um", [0, 4, 16])
async def test_b3_uhr_ging_kurz_vor(hass, freezer, um) -> None:
    """Mit 16 Stunden zu viel war es für die Uhr Mitternacht, mit 4 noch Tag."""
    assert await eingefroren(hass, freezer, um) == "unveraendert"


# --- B4: Unmögliches im Speicher ------------------------------------------------------


@pytest.mark.parametrize("grenze", [90.5, 590, 3e9])
async def test_b4_sonne_hoeher_als_der_himmel(
    hass,
    freezer,
    hass_storage,
    haus,  # noqa: F811
    grenze,
) -> None:
    """Höher als 90° steht sie nie. Damit wäre immer Nacht, und nie würde etwas rot."""
    await ja(hass, haus)
    assert await hass.config_entries.async_unload(haus.entry_id)
    daten = hass_storage[f"ausfallwaechter.{haus.entry_id}"]["data"]
    (key,) = daten["nacht"]["grenzen"]
    daten["nacht"]["grenzen"][key] = grenze
    assert await hass.config_entries.async_setup(haus.entry_id)
    await hass.async_block_till_done()
    await setzen(hass, "sensor.growatt", "unavailable")
    await spaeter(hass, freezer, minutes=6)
    assert ampel(hass, "growatt").state == "ausfall"


@pytest.mark.parametrize("wert", [3601, 90_000, 3e9])
async def test_b4_ueblicher_aussetzer(hass, freezer, hass_storage, wert) -> None:
    """Länger als eine Stunde ist kein Aussetzer. So etwas kann nie gelernt werden."""
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    sub = await profil(hass, entry, ["sensor.x"], aussetzer_lernen=True)
    assert await hass.config_entries.async_unload(entry.entry_id)
    daten = hass_storage[f"ausfallwaechter.{entry.entry_id}"]["data"]
    stand = daten["aktivitaet"][sub.subentry_id]
    stand["ueblich"] = {"sensor.x": wert}
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=6)
    assert ampel(hass, "x").state == "ausfall"


async def test_ok_jeder_wert_verdorben(
    hass,
    freezer,
    hass_storage,
    caplog,
    haus,  # noqa: F811
) -> None:
    """Auch Nacht, Einheiten und Gelerntes. Ein anderes Gerät wird weiter rot."""
    await ja(hass, haus)
    hass.states.async_set("sensor.w", "350", {"unit_of_measurement": "W"})
    await setzen(hass, "sensor.x", "1")
    grenzen = {"wert_min": 100, "wert_max": 2000}
    await profil(hass, haus, ["sensor.w"], ["bereich"], grenzen, name="W")
    sub = await profil(hass, haus, ["sensor.x"], name="X", aussetzer_lernen=True)
    assert await hass.config_entries.async_unload(haus.entry_id)
    datei = f"ausfallwaechter.{haus.entry_id}"
    gut = copy.deepcopy(hass_storage[datei]["data"])
    (key,) = gut["nacht"]["grenzen"]
    jetzt = dt_util.utcnow().isoformat()
    gut["nacht"]["fragen"] = {key: {"von": jetzt, "bis": jetzt, "grenze": 3.0}}
    gut["nacht"]["nein"] = [key]
    lernt = gut["aktivitaet"][sub.subentry_id]
    lernt |= {"zahlen": {"sensor.x": 3}, "pausen": {"sensor.x": 9.0}}
    lernt |= {"aussetzer": {"sensor.x": [9.0]}, "gelernt": {"sensor.x": 9.0}}
    lernt["ueblich"] = {"sensor.x": 9.0}
    faelle = [
        weg
        for teil in ("nacht", "einheiten", "aktivitaet")
        for weg in stellen(gut[teil], (teil,))
    ]
    assert len(faelle) > 25
    for weg in faelle:
        for muell in MUELL:
            daten = ersetzt(gut, weg, copy.deepcopy(muell))
            hass_storage[datei]["data"] = daten
            await hass.config_entries.async_setup(haus.entry_id)
            await hass.async_block_till_done()
            assert haus.state is ConfigEntryState.LOADED, (weg, muell)
            haus.runtime_data.nacht.nachfragen()
            await setzen(hass, "sensor.x", "unavailable")
            await spaeter(hass, freezer, minutes=6)
            assert ampel(hass, "x").state == "ausfall", (weg, muell)
            await setzen(hass, "sensor.x", "1")
            assert ampel(hass, "x").state == "ok", (weg, muell)
            assert ampel(hass, "w").state == "ok", (weg, muell)
            assert await hass.config_entries.async_unload(haus.entry_id)
            freezer.tick(timedelta(minutes=-6))
    assert not [r for r in caplog.records if r.levelname == "ERROR"]


# --- B5: Genau an der Grenze ----------------------------------------------------------


@pytest.mark.parametrize(
    ("von", "nach", "klasse", "grenze", "wert"),
    [
        ("W", "kW", "power", 9, "0.009"),
        ("kW", "W", "power", 0.35, "350"),
        ("kW", "W", "power", 0.57, "570"),
        ("bar", "hPa", "pressure", 1.0, "1000.0"),
        ("°C", "°F", "temperature", -18.5, "-1.3"),
        ("kWh", "Wh", "energy", 2.01, "2010"),
    ],
)
def test_b5_genau_an_der_grenze(von, nach, klasse, grenze, wert) -> None:
    """Mindestens und höchstens schließen die Grenze ein, auch nach dem Umrechnen."""
    attribute = {"unit_of_measurement": nach, "device_class": klasse}
    state = State("sensor.x", wert, attribute)
    regel = Regel(frozenset({"bereich"}), min=grenze, max=grenze)
    assert _bereich(einheiten.angepasst(regel, state, von), wert) is None


# --- B6: Umbenannt auf einen Namen, den es schon einmal gab ---------------------------


@pytest.mark.parametrize("zuerst", ["sensor.neu_2", "sensor.neu"])
def test_b6_umbenannt_auf_alten_namen(zuerst) -> None:
    """Gerät getauscht: sensor.neu gibt es nicht mehr, sensor.neu_2 heißt jetzt so."""
    werte = {"sensor.neu_2": 120.0, "sensor.neu": 40_000.0}
    werte = {zuerst: werte[zuerst], **werte}
    daten = {
        "aktivitaet": {"p": {"gelernt": dict(werte)}},
        "einheiten": {f"p-g|{e}": w for e, w in werte.items()},
    }
    g.umbenennen(daten, {"sensor.neu_2": "sensor.neu"})
    assert daten["aktivitaet"]["p"]["gelernt"] == {"sensor.neu": 120.0}
    assert daten["einheiten"] == {"p-g|sensor.neu": 120.0}


def test_b6_getauscht() -> None:
    """Zwei tauschen ihre Namen: nichts geht verloren."""
    daten = {"aktivitaet": {"p": {"gelernt": {"a.a": 1, "a.b": 2}}}}
    g.umbenennen(daten, {"a.a": "a.b", "a.b": "a.a"})
    assert daten["aktivitaet"]["p"]["gelernt"] == {"a.b": 1, "a.a": 2}


# --- B7: Die Uhr ging vor, bis der Ausfallwächter lud ---------------------------------


async def test_b7_neustart_uhr_ging_beim_laden_vor(
    hass,
    freezer,
    hass_storage,
    beginn,  # noqa: F811
) -> None:
    """Kein Wert kann länger gebraucht haben, als der Start her ist."""
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "unavailable")
    await profil(hass, entry, ["sensor.x"])
    freezer.tick(timedelta(hours=1))
    await setzen(hass, "sensor.x", "1")  # kam, als die Uhr eine Stunde vorging
    freezer.tick(timedelta(hours=-1))
    await neustart(hass, entry, hass_storage)
    await spaeter(hass, freezer, seconds=5)
    await gestartet(hass)
    await spaeter(hass, freezer, seconds=5)
    (messung,) = entry.runtime_data.ladezeiten.verlauf
    assert messung["dauer"] <= 10


# --- In Ordnung -----------------------------------------------------------------------


@pytest.mark.parametrize(
    "wert", ["1,5", "", " ", "NaN", "-inf", "True", "1e999", "0x1"]
)
def test_ok_keine_zahl(wert) -> None:
    regel = Regel(frozenset({"bereich"}), min=-1e300, max=1e300)
    assert _bereich(regel, wert) == "keine_zahl"


@pytest.mark.parametrize("nach", ["kW", "MW", "BTU/h", "mW"])
def test_ok_hin_und_zurueck(nach) -> None:
    """Gemerkt bleibt die erste Einheit, also läuft beim Wechseln nichts davon."""
    regel, merk = Regel(frozenset(), min=100, max=2000), None
    for einheit in ["W", nach] * 200 + ["W"]:
        state = State("sensor.x", "1", {"unit_of_measurement": einheit})
        merk = einheiten.merken(regel, state, merk)
        neu = einheiten.angepasst(regel, state, merk["einheit"])
    assert neu == regel


@pytest.mark.parametrize(
    "jetzt", ["2026-10-25T00:00:00+00:00", "2027-03-28T00:00:00+00:00"]
)
@pytest.mark.parametrize(
    ("von", "bis_"),
    [("02:00", "05:00"), ("02:30", "02:45"), ("23:30", "02:30"), ("02:30", "02:30")],
)
def test_ok_umstellung(jetzt, von, bis_) -> None:
    """Sekundengenau gegen Abzählen; Beginn gleich Ende heißt immer offen."""
    dt_util.set_default_time_zone(dt_util.get_time_zone("Europe/Berlin"))
    daten = {"pruefungen": ["zeitfenster"], "zeit_von": von, "zeit_bis": bis_}
    regel = Regel.aus(daten)
    anfang = datetime.fromisoformat(jetzt) - timedelta(hours=4)
    seit = None
    for minute in range(12 * 60):
        zeit = anfang + timedelta(minutes=minute)
        uhr = dt_util.as_local(zeit).strftime("%H:%M")
        offen = von <= uhr < bis_ if von < bis_ else uhr >= von or uhr < bis_
        vorher, seit = seit, (seit or zeit) if offen else None
        ist, ab = regel.fenster(zeit + timedelta(seconds=30))
        assert ist is offen, zeit
        if vorher is None and offen and minute and von != bis_:
            assert ab == zeit
        assert ab is None or ab <= zeit


def test_ok_alte_daten_bleiben_lesbar() -> None:
    daten = {"nacht": {"grenzen": {"k": 5.9}, "nein": ["x"], "fragen": {}}}
    assert g.STAND(copy.deepcopy(daten)) == daten
