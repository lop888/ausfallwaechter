"""Blockprüfung „melden“ der 0.6.12: feste Proben (test_p…) und Befunde (test_b…)."""

from __future__ import annotations

import time
from datetime import datetime, timedelta
from itertools import permutations

import pytest
from homeassistant.core import Context
from homeassistant.exceptions import HomeAssistantError, Unauthorized
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from .test_erweitert import dienst, key, netz  # noqa: F401
from .test_integration import (
    ampel,
    async_fire_time_changed,
    einrichten,
    fremd,  # noqa: F401
    gestartet,
    neustart,
    profil,
    setzen,
    spaeter,
)
from .test_uhr import verstellen
from .test_verlauf import neu_laden, schalten

HEUTE = "2027-01-01"


def echt() -> float:
    """Sekunden nach einer Uhr, die freezegun nicht anhält."""
    return time.clock_gettime(time.CLOCK_PROCESS_CPUTIME_ID)


async def los(hass, freezer, tag=HEUTE, uhr="11:00:00"):
    await hass.config.async_set_time_zone("Europe/Berlin")
    freezer.move_to(f"{tag}T{uhr}+01:00")
    return await einrichten(hass)


async def um(hass, freezer, uhr, tag=HEUTE, zone="+01:00"):
    """In Takten von zehn Sekunden bis zu dieser Uhrzeit, wie im Betrieb."""
    ziel = datetime.fromisoformat(f"{tag}T{uhr}{zone}")
    while dt_util.utcnow() < ziel:
        rest = ziel - dt_util.utcnow()
        freezer.tick(min(rest, timedelta(seconds=10)))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()


def verfolgt(hass, name):
    """Jeder Wechsel der Ampel, auch die kurzen."""
    liste = []

    def merken(event):
        alt, neu = event.data["old_state"], event.data["new_state"]
        if event.data["entity_id"] == f"sensor.ampel_{name}" and neu:
            if alt is None or alt.state != neu.state:
                liste.append((neu.state, dt_util.utcnow()))

    hass.bus.async_listen("state_changed", merken)
    return liste


# --- Feste Proben -----------------------------------------------------------------


async def test_p1_meldezeit(hass, freezer) -> None:
    entry = await los(hass, freezer)
    await setzen(hass, "sensor.x", "1")
    await profil(hass, entry, ["sensor.x"], modus="manuell")
    await um(hass, freezer, "12:00:00")
    wechsel = verfolgt(hass, "x")
    await setzen(hass, "sensor.x", "unavailable")
    await um(hass, freezer, "12:04:59")
    assert ampel(hass, "x").state == "gestoert"
    await um(hass, freezer, "12:05:10")
    assert ampel(hass, "x").state == "ausfall"
    await um(hass, freezer, "12:30:00")
    assert [w[0] for w in wechsel] == ["gestoert", "ausfall"]


async def test_p2_kurz_zurueck(hass, freezer) -> None:
    entry = await los(hass, freezer)
    await setzen(hass, "sensor.x", "1")
    await profil(hass, entry, ["sensor.x"], modus="manuell")
    await um(hass, freezer, "12:00:00")
    await setzen(hass, "sensor.x", "unavailable")
    await um(hass, freezer, "12:04:50")
    await setzen(hass, "sensor.x", "1")
    await um(hass, freezer, "12:04:52")
    await setzen(hass, "sensor.x", "unavailable")
    await um(hass, freezer, "12:09:51")
    assert ampel(hass, "x").state == "gestoert"
    await um(hass, freezer, "12:10:02")
    assert ampel(hass, "x").state == "ausfall"


async def test_p3_weiss_ich_schon_neustart(hass, freezer, hass_storage) -> None:
    entry = await los(hass, freezer)
    await setzen(hass, "sensor.x", "1")
    await profil(hass, entry, ["sensor.x"], modus="manuell")
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=6)
    await dienst(hass, "bestaetigen", "sensor.ampel_x", dauer={"hours": 8})
    ende = dt_util.utcnow() + timedelta(hours=8)
    await spaeter(hass, freezer, hours=3)
    await neustart(hass, entry, hass_storage)
    hass.states.async_set("sensor.x", "unavailable")
    await gestartet(hass)
    await spaeter(hass, freezer, minutes=3)
    assert ampel(hass, "x").attributes["grund"] == "bekannt"
    assert ampel(hass, "x").attributes["bekannt_bis"] == ende
    await spaeter(hass, freezer, hours=4, minutes=56)
    assert ampel(hass, "x").attributes["grund"] == "bekannt"
    await spaeter(hass, freezer, minutes=1, seconds=1)
    assert ampel(hass, "x").state == "ausfall"


async def test_p4_tausend_hinter_einem_router(hass, freezer) -> None:
    entry = await los(hass, freezer)
    alle = [f"sensor.g{n}" for n in range(1000)]
    for e in ["sensor.router", *alle]:
        hass.states.async_set(e, "1")
    await profil(hass, entry, ["sensor.router"], name="Netz", modus="manuell")
    haengt = [key(entry, "router")]
    await profil(
        hass, entry, alle, name="Geräte", modus="manuell", haengt_ab_von=haengt
    )
    w = entry.runtime_data

    def rot():
        return {
            a.entitaeten[0] for a in w.ampeln.values() if a.ergebnis.status == "ausfall"
        }

    def messen(was, tun):
        t = echt()
        tun()
        print(f"{was}: {(echt() - t) * 1000:.0f} ms")

    messen("Takt ruhig", w.alle_pruefen)
    messen("Router weg", lambda: hass.states.async_set("sensor.router", "unavailable"))
    await hass.async_block_till_done()
    t = echt()
    for e in alle:
        hass.states.async_set(e, "unavailable")
    await hass.async_block_till_done()
    print(f"1000 Geräte weg: {(echt() - t) * 1000:.0f} ms")
    messen("Takt alles weg", w.alle_pruefen)
    await spaeter(hass, freezer, minutes=6)
    assert rot() == {"sensor.router"}
    assert ampel(hass, "gesamt").attributes["ausfall"] == 1
    messen("Router da", lambda: hass.states.async_set("sensor.router", "1"))
    await hass.async_block_till_done()
    for e in alle[20:]:
        hass.states.async_set(e, "1")
    await hass.async_block_till_done()
    await spaeter(hass, freezer, minutes=4, seconds=59)
    assert rot() == set()
    await spaeter(hass, freezer, seconds=11)
    assert rot() == set(alle[:20])
    t = echt()
    for n in range(200):
        hass.states.async_set("sensor.router", "unavailable" if n % 2 else "2")
        hass.states.async_set("sensor.router", "1")
    await hass.async_block_till_done()
    print(f"Router 100-mal weg und da: {(echt() - t) * 1000:.0f} ms")


async def test_p5_hundertmal_weg_und_da(hass, freezer) -> None:
    entry = await los(hass, freezer)
    for n in "xy":
        await setzen(hass, f"sensor.{n}", "1")
    await profil(hass, entry, ["sensor.x", "sensor.y"], modus="manuell")
    await setzen(hass, "sensor.y", "unavailable")
    for _ in range(100):
        await setzen(hass, "sensor.x", "unavailable")
        await spaeter(hass, freezer, seconds=0.3)
        await setzen(hass, "sensor.x", "1")
        await spaeter(hass, freezer, seconds=0.3)
        assert ampel(hass, "x").state == "ok"
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=4, seconds=1)
    assert ampel(hass, "x").state == "gestoert"
    assert ampel(hass, "y").state == "ausfall"
    await spaeter(hass, freezer, minutes=1)
    assert ampel(hass, "x").state == "ausfall"


# --- Seltsame Geräte neben einem gesunden -----------------------------------------


@pytest.mark.fangnetz
@pytest.mark.parametrize(
    "attr",
    [
        {"unit_of_measurement": ["W", "kW"]},
        {"unit_of_measurement": {"a": 1}},
        {"unit_of_measurement": 7},
        {"device_class": ["power"], "unit_of_measurement": "W"},
        {"friendly_name": None},
    ],
    ids=str,
)
async def test_p6_seltsam_neben_gesund(hass, freezer, attr) -> None:
    entry = await los(hass, freezer)
    await setzen(hass, "sensor.a", "5", **attr)
    await setzen(hass, "sensor.b", "5")
    await profil(
        hass,
        entry,
        ["sensor.a", "sensor.b"],
        ["offline", "bereich"],
        {"wert_min": 0, "wert_max": 10},
        modus="manuell",
    )
    for wert in ("1e999", "9" * 250, "99", "unavailable", "-5", "5"):
        await setzen(hass, "sensor.a", wert, **attr)
        await setzen(hass, "sensor.b", "unavailable")
        await spaeter(hass, freezer, minutes=4, seconds=59)
        assert ampel(hass, "b").state == "gestoert"
        await spaeter(hass, freezer, seconds=11)
        assert ampel(hass, "b").state == "ausfall"
        assert ampel(hass, "gesamt").state == "ausfall"
        await setzen(hass, "sensor.b", "5")
        assert ampel(hass, "b").state == "ok"


@pytest.mark.fangnetz
@pytest.mark.parametrize("name", [1234, ["a", "b"]], ids=str)
async def test_b6_name_ist_kein_text(hass, freezer, name) -> None:
    """Von außen angelegt (REST, AppDaemon), ohne Eintrag im Entitätenregister."""
    entry = await los(hass, freezer)
    for n in "ab":
        await setzen(hass, f"sensor.{n}", "5")
    await profil(hass, entry, ["sensor.a", "sensor.b"], modus="manuell")
    await setzen(hass, "sensor.a", "5", friendly_name=name)
    await neu_laden(hass, entry)
    await setzen(hass, "sensor.b", "unavailable")
    await spaeter(hass, freezer, minutes=5, seconds=10)
    assert ampel(hass, "b").state == "ausfall"


# --- Meldezeit: ab wann -----------------------------------------------------------


@pytest.mark.parametrize(
    ("tag", "zone", "von"),
    [("2026-10-25", "+01:00", "08:00:00"), ("2027-03-28", "+02:00", "08:00:00")],
)
async def test_p7_fenster_nach_der_umstellung(hass, freezer, tag, zone, von) -> None:
    await hass.config.async_set_time_zone("Europe/Berlin")
    freezer.move_to(datetime.fromisoformat(f"{tag}T07:59:30{zone}"))
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "unavailable")
    await profil(
        hass,
        entry,
        ["sensor.x"],
        ["offline", "zeitfenster"],
        {"zeit_von": von, "zeit_bis": "20:00:00"},
        modus="manuell",
    )
    assert ampel(hass, "x").state == "pause"
    await um(hass, freezer, "08:04:59", tag, zone)
    assert ampel(hass, "x").state == "gestoert"
    await um(hass, freezer, "08:05:10", tag, zone)
    assert ampel(hass, "x").state == "ausfall"


@pytest.mark.parametrize("tag", ["2026-10-25", "2027-03-28"])
async def test_p8_meldezeit_ueber_die_umstellung(hass, freezer, tag) -> None:
    await hass.config.async_set_time_zone("Europe/Berlin")
    freezer.move_to(f"{tag}T00:58:00+00:00")
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    await profil(hass, entry, ["sensor.x"], modus="manuell")
    await setzen(hass, "sensor.x", "unavailable")
    await um(hass, freezer, "01:02:59", tag, "+00:00")
    assert ampel(hass, "x").state == "gestoert"
    await um(hass, freezer, "01:03:10", tag, "+00:00")
    assert ampel(hass, "x").state == "ausfall"


# --- Folge und Ursache ------------------------------------------------------------


async def test_p9_ursache_umbenannt(hass, freezer, fremd) -> None:  # noqa: F811
    entry = await los(hass, freezer)
    await setzen(hass, "sensor.x", "1")
    await profil(hass, entry, ["sensor.dach_a"], name="Netz", modus="manuell")
    (ursache,) = entry.runtime_data.ampeln
    await profil(
        hass, entry, ["sensor.x"], name="X", modus="manuell", haengt_ab_von=[ursache]
    )
    er.async_get(hass).async_update_entity("sensor.dach_a", new_entity_id="sensor.neu")
    hass.states.async_set("sensor.neu", "1")
    await hass.async_block_till_done()
    await setzen(hass, "sensor.x", "unavailable")
    await setzen(hass, "sensor.neu", "unavailable")
    assert ampel(hass, "x").attributes["grund"] == "folge"
    await spaeter(hass, freezer, minutes=6)
    assert ampel(hass, "gesamt").attributes["ausfall"] == 1
    # Ganz gelöscht: dann meldet sich x selbst
    er.async_get(hass).async_remove("sensor.neu")
    await hass.async_block_till_done()
    await setzen(hass, "sensor.neu", "1")
    await spaeter(hass, freezer, minutes=6)
    assert ampel(hass, "x").state == "ausfall"


async def test_p10_alle_reihenfolgen(hass, freezer, netz) -> None:  # noqa: F811
    namen = ("switch", "ap", "shelly")
    for hin in permutations(namen):
        for her in permutations(namen):
            for n in hin:
                await setzen(hass, f"sensor.{n}", "unavailable")
                await spaeter(hass, freezer, seconds=20)
            await spaeter(hass, freezer, minutes=6)
            rot = [n for n in namen if ampel(hass, n).state == "ausfall"]
            assert rot == ["switch"], hin
            for n in her:
                await setzen(hass, f"sensor.{n}", "1")
                await spaeter(hass, freezer, seconds=20)
                assert ampel(hass, n).state == "ok"
            assert ampel(hass, "gesamt").state == "ok"


async def test_b1_bis_behoben_ausserhalb_des_fensters(hass, freezer) -> None:
    """Abends behoben, morgens neu kaputt: Das ist der nächste Ausfall."""
    entry = await los(hass, freezer)
    await setzen(hass, "sensor.x", "1")
    await profil(
        hass,
        entry,
        ["sensor.x"],
        ["offline", "zeitfenster"],
        {"zeit_von": "08:00:00", "zeit_bis": "20:00:00"},
        modus="manuell",
    )
    await um(hass, freezer, "19:00:00")
    await setzen(hass, "sensor.x", "unavailable")
    await um(hass, freezer, "19:06:00")
    await dienst(hass, "bestaetigen", "sensor.ampel_x")
    await um(hass, freezer, "22:00:00")
    await setzen(hass, "sensor.x", "1")  # behoben
    await um(hass, freezer, "07:30:00", "2027-01-02")
    await setzen(hass, "sensor.x", "unavailable")
    await um(hass, freezer, "08:06:00", "2027-01-02")
    assert ampel(hass, "x").state == "ausfall"


async def test_b1_bis_behoben_bei_ausgeschaltetem_profil(hass, freezer) -> None:
    entry = await los(hass, freezer)
    await setzen(hass, "sensor.x", "1")
    await profil(hass, entry, ["sensor.x"], modus="manuell")
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=6)
    await dienst(hass, "bestaetigen", "sensor.ampel_x")
    await schalten(hass, "profil_a", "off")
    await spaeter(hass, freezer, hours=1)
    await setzen(hass, "sensor.x", "1")
    await spaeter(hass, freezer, hours=1)
    await setzen(hass, "sensor.x", "unavailable")
    await schalten(hass, "profil_a", "on")
    await spaeter(hass, freezer, minutes=6)
    assert ampel(hass, "x").state == "ausfall"


async def test_b2_acht_stunden_und_die_uhr(hass, freezer) -> None:
    """Zurückgestellt ist keine Zeit vergangen. Vorgestellt gilt es als Stillstand."""
    entry = await los(hass, freezer)
    await setzen(hass, "sensor.x", "1")
    await profil(hass, entry, ["sensor.x"], modus="manuell")
    await spaeter(hass, freezer, hours=30)
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=6)
    await dienst(hass, "bestaetigen", "sensor.ampel_x", dauer={"hours": 8})
    await spaeter(hass, freezer, hours=1)
    await verstellen(hass, freezer, entry, hours=-3)
    await spaeter(hass, freezer, hours=6, minutes=59)
    davor = ampel(hass, "x").state
    await spaeter(hass, freezer, minutes=2)
    assert (davor, ampel(hass, "x").state) == ("pause", "ausfall")


@pytest.mark.anlernen
async def test_b3_ursache_lernt_noch(hass, freezer) -> None:
    """Das Gerät ist angelernt. Einer von beiden muss sich melden."""
    entry = await los(hass, freezer)
    for n in ("router", "x"):
        await setzen(hass, f"sensor.{n}", "1")
    await profil(hass, entry, ["sensor.router"], name="Netz", aussetzer_lernen=True)
    haengt = [key(entry, "router")]
    await profil(
        hass, entry, ["sensor.x"], name="X", modus="manuell", haengt_ab_von=haengt
    )
    for n in ("router", "x"):
        await setzen(hass, f"sensor.{n}", "unavailable")
    await spaeter(hass, freezer, hours=3)
    assert ampel(hass, "gesamt").state == "ausfall"


async def test_b4_zwischenstufe_ausgeschaltet(hass, freezer, netz) -> None:  # noqa: F811
    await schalten(hass, "wlan", "off")
    for n in ("switch", "ap", "shelly"):
        await setzen(hass, f"sensor.{n}", "unavailable")
    await spaeter(hass, freezer, minutes=6)
    rot = [n for n in ("switch", "ap", "shelly") if ampel(hass, n).state == "ausfall"]
    assert rot == ["switch"]


async def test_b5_wackelnder_router(hass, freezer) -> None:
    """Alle vier Minuten 10 s weg. Das Gerät dahinter ist seit Stunden ganz aus."""
    entry = await los(hass, freezer)
    for n in ("router", "x"):
        await setzen(hass, f"sensor.{n}", "1")
    await profil(hass, entry, ["sensor.router"], name="Netz", modus="manuell")
    haengt = [key(entry, "router")]
    await profil(
        hass, entry, ["sensor.x"], name="X", modus="manuell", haengt_ab_von=haengt
    )
    farben = verfolgt(hass, "x")
    rot = verfolgt(hass, "router")
    await setzen(hass, "sensor.x", "unavailable")
    for _ in range(90):  # sechs Stunden
        await spaeter(hass, freezer, minutes=3, seconds=50)
        await setzen(hass, "sensor.router", "unavailable")
        await spaeter(hass, freezer, seconds=10)
        await setzen(hass, "sensor.router", "1")
    assert "ausfall" in {s for s, _ in [*farben, *rot]}


async def test_b5_schon_rot_dann_router_kurz_weg(hass, freezer) -> None:
    """Ein einziger Ausfall, aber jeder Schluckauf des Routers meldet ihn neu."""
    entry = await los(hass, freezer)
    for n in ("router", "x"):
        await setzen(hass, f"sensor.{n}", "1")
    await profil(hass, entry, ["sensor.router"], name="Netz", modus="manuell")
    haengt = [key(entry, "router")]
    await profil(
        hass, entry, ["sensor.x"], name="X", modus="manuell", haengt_ab_von=haengt
    )
    farben = verfolgt(hass, "x")
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, hours=1)
    for _ in range(5):
        await setzen(hass, "sensor.router", "unavailable")
        await spaeter(hass, freezer, seconds=10)
        await setzen(hass, "sensor.router", "1")
        await spaeter(hass, freezer, minutes=30)
    assert [s for s, _ in farben].count("ausfall") == 1


# --- Rechte -----------------------------------------------------------------------


@pytest.mark.parametrize("gruppe", ["system-read-only", "system-users"])
async def test_p11_rechte(hass, freezer, gruppe) -> None:
    entry = await los(hass, freezer)
    await setzen(hass, "sensor.x", "1")
    await profil(hass, entry, ["sensor.x"], modus="manuell")
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=6)
    await hass.auth.async_create_user("Besitzer")  # der erste darf immer alles
    nutzer = await hass.auth.async_create_user("Gast", group_ids=[gruppe])
    erg = {}
    for name, ziel, daten in (
        ("bestaetigen", "sensor.ampel_x", {}),
        ("wieder_melden", "sensor.ampel_x", {}),
        ("nachts_offline", "sensor.ampel_x", {"normal": True}),
        ("integration_neu_laden", "sensor.ampel_x", {}),
        ("zeiten", "switch.ampel_profil_a", {"meldezeit": {"days": 300}}),
        ("lernmodus", "switch.ampel_profil_a", {"modus": "lernen"}),
        ("neu_anlernen", "switch.ampel_profil_a", {}),
    ):
        try:
            await hass.services.async_call(
                "ausfallwaechter",
                name,
                {"entity_id": ziel, **daten},
                blocking=True,
                context=Context(user_id=nutzer.id),
            )
            erg[name] = "erlaubt"
        except Unauthorized:
            erg[name] = "verboten"
        except HomeAssistantError as f:
            erg[name] = type(f).__name__
        await hass.async_block_till_done()
    print(gruppe, erg)
    if gruppe == "system-read-only":
        assert set(erg.values()) == {"verboten"}
    else:
        assert erg["integration_neu_laden"] == "verboten"


async def test_p12_profil_ein_und_lange_weg(hass, freezer) -> None:
    entry = await los(hass, freezer)
    await setzen(hass, "sensor.x", "1")
    await profil(hass, entry, ["sensor.x"], modus="manuell")
    await schalten(hass, "profil_a", "off")
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, hours=3)
    await schalten(hass, "profil_a", "on")
    print("gleich nach dem Einschalten:", ampel(hass, "x").state)
    await spaeter(hass, freezer, minutes=5, seconds=1)
    assert ampel(hass, "x").state == "ausfall"


async def test_p13_neu_laden_haelt_die_frist(hass, freezer) -> None:
    entry = await los(hass, freezer)
    await setzen(hass, "sensor.x", "1")
    await profil(hass, entry, ["sensor.x"], modus="manuell")
    await setzen(hass, "sensor.x", "unavailable")
    for _ in range(4):
        await spaeter(hass, freezer, minutes=1)
        await neu_laden(hass, entry)
        assert ampel(hass, "x").state == "gestoert"
    await spaeter(hass, freezer, minutes=1)
    assert ampel(hass, "x").state == "ausfall"
