"""Befunde aus der Codeprüfung der 0.6.9: ungewöhnliche Angaben und Attribute.

Die ersten sechs Fälle stehen so im Bericht. Beim Nachstellen kam dazu: Ein einziger
Sensor oder ein einziges Profil damit hielt die ganze Überwachung auf, nicht nur seine
eigene Ampel.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
import voluptuous as vol
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import State

from custom_components.ausfallwaechter import einheiten
from custom_components.ausfallwaechter.const import Grund
from custom_components.ausfallwaechter.regeln import DAUER_MAX, Regel, dauer

from .test_einheiten import melden, pumpe, stand
from .test_erweitert import dienst
from .test_integration import (
    ampel,
    dialog,
    einrichten,
    profil,
    seite,
    setzen,
    spaeter,
)
from .test_regeln import JETZT, pruefe, regel, zustand

EWIG = {"days": 3_000_000}
STILL = ["offline", "unveraendert"]


# --- Aus dem Bericht ------------------------------------------------------------------


async def test_leere_freigabe(hass) -> None:
    hass.states.async_set("sensor.pumpe", "normal")
    entry = await einrichten(hass)
    s1 = seite(["sensor.pumpe"], ["wert"], meldezeit={"seconds": 0})
    werte = {"werte_gut": ["   "], "werte_schlecht": ["defekt"]}
    f = await dialog(hass, entry, s1, werte)
    assert f["type"] == "form" or stand(hass)[0] == "ok"


async def test_zeitgleich(hass) -> None:
    hass.states.async_set("sensor.pumpe", "normal")
    entry = await einrichten(hass)
    s1 = seite(["sensor.pumpe"], ["offline", "zeitfenster"])
    f = await dialog(hass, entry, s1, {"zeit_von": "08:00", "zeit_bis": "08:00:00"})
    assert f["type"] == "form"
    assert f["errors"].get("zeit_bis") == "zeit_gleich"


async def test_optionen_zahl(hass) -> None:
    hass.states.async_set("sensor.pumpe", "normal", {"options": 2})
    entry = await einrichten(hass)
    f = await dialog(hass, entry, seite(["sensor.pumpe"], ["wert"]))
    assert f["step_id"] == "details"


async def test_meldezeit_extrem(hass) -> None:
    hass.states.async_set("sensor.pumpe", "unavailable")
    entry = await einrichten(hass)
    f = await dialog(hass, entry, seite(["sensor.pumpe"], meldezeit=EWIG))
    assert f["type"] == "form"


async def test_klasse_liste(hass) -> None:
    await melden(hass, "350", "W")
    await pumpe(hass, {"wert_min": 100})
    await melden(hass, "0.05", "kW", klasse=["power"])
    assert stand(hass)[0] == "ausfall"


async def test_stillstand_extrem(hass) -> None:
    hass.states.async_set("sensor.pumpe", "normal")
    entry = await einrichten(hass)
    s1 = seite(["sensor.pumpe"], ["unveraendert"])
    s2 = {"unveraendert_seit": EWIG, "zeit_automatisch": False}
    f = await dialog(hass, entry, s1, s2)
    assert f["type"] == "form"
    assert "unveraendert_seit" in f["errors"]


# --- Überlange Zeiten -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("angabe", "soll"),
    [
        (None, timedelta()),
        ({"days": 0, "minutes": 5}, timedelta(minutes=5)),
        ({"days": 36_499, "hours": 23}, timedelta(days=36_499, hours=23)),
        ({"days": 36_500}, DAUER_MAX),
        ({"hours": 24 * 36_500, "seconds": 1}, DAUER_MAX),
        (EWIG, DAUER_MAX),
        ({"days": 999_999_999}, DAUER_MAX),
    ],
)
def test_dauer(angabe, soll) -> None:
    assert dauer(angabe) == soll


@pytest.mark.parametrize("auto", [False, True])
async def test_laengste_zeit_im_dialog(hass, freezer, auto) -> None:
    """Die Grenze ist fest. Hinge sie von heute ab, gäbe es den Fehler nur später."""
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    knapp, zu_lang = {"days": 36_499}, {"days": 36_500}
    f = await dialog(hass, entry, seite(["sensor.x"], STILL, meldezeit=zu_lang))
    assert f["errors"] == {"meldezeit": "dauer_zu_lang"}
    s1 = seite(["sensor.x"], STILL, meldezeit=knapp)
    s2 = {"unveraendert_seit": zu_lang, "zeit_automatisch": auto}
    f = await dialog(hass, entry, s1, s2)
    assert f["errors"] == {"unveraendert_seit": "dauer_zu_lang"}
    f = await dialog(hass, entry, s1, {**s2, "unveraendert_seit": knapp})
    assert f["type"] == "create_entry"
    await spaeter(hass, freezer, days=3)
    assert ampel(hass, "x").state == "ok"
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, days=3)
    assert ampel(hass, "x").state == "gestoert"


@pytest.mark.parametrize("feld", ["meldezeit", "stillstand"])
async def test_aktion_zeiten(hass, feld) -> None:
    """Auch dort, wo das Board und Automationen die Zeiten ändern."""
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    zeit = {"unveraendert_seit": {"hours": 1}}
    sub = await profil(hass, entry, ["sensor.x"], STILL, zeit, modus="manuell")
    for zu_lang in (EWIG, {"days": 36_500}):
        with pytest.raises(vol.Invalid):
            await dienst(hass, "zeiten", "switch.ampel_profil_a", **{feld: zu_lang})
    assert entry.subentries[sub.subentry_id].data == sub.data
    jahr = {"days": 365}
    await dienst(hass, "zeiten", "switch.ampel_profil_a", **{feld: jahr})
    attribute = hass.states.get("switch.ampel_profil_a").attributes
    assert attribute[feld] == timedelta(**jahr).total_seconds()


@pytest.mark.parametrize(
    ("feld", "wert"), [("meldezeit", "unavailable"), ("unveraendert_seit", "1")]
)
async def test_schon_gespeichert(hass, freezer, feld, wert) -> None:
    """Steht so etwas schon im Profil, laufen trotzdem alle Ampeln."""
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", wert)
    await setzen(hass, "sensor.y", "1")
    zeit = {"unveraendert_seit": {"hours": 1}}
    sub = await profil(hass, entry, ["sensor.x"], STILL, zeit, modus="manuell")
    await profil(hass, entry, ["sensor.y"], name="B")
    hass.config_entries.async_update_subentry(entry, sub, data={**sub.data, feld: EWIG})
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert entry.subentries[sub.subentry_id].data[feld] == EWIG
    erwartet = "ok" if wert == "1" else "gestoert"
    assert ampel(hass, "x").state == erwartet
    await setzen(hass, "sensor.y", "unavailable")
    await spaeter(hass, freezer, minutes=5)
    assert ampel(hass, "y").state == "ausfall"
    await spaeter(hass, freezer, days=400)
    assert ampel(hass, "x").state == erwartet


# --- Bestimmte Werte ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("gut", "schlecht", "wert", "grund"),
    [
        ([" "], ["defekt"], "normal", None),
        ([" "], ["defekt"], "defekt", Grund.WERT),
        (["", "  "], [], "normal", None),
        # Neben anderen zählt ein leerer Eintrag auch nicht mit
        (["", "normal"], [], "normal", None),
        (["", "normal"], [], "anders", Grund.WERT),
        (["normal"], [" "], "", Grund.WERT),
        ([], ["", "defekt"], "", None),
    ],
)
def test_leere_eintraege(gut, schlecht, wert, grund) -> None:
    r = regel("wert", werte_gut=gut, werte_schlecht=schlecht)
    assert pruefe(r, zustand(wert), JETZT, None).grund == grund


@pytest.mark.parametrize(
    ("optionen", "dazu"),
    [
        (["an", "aus", 3], ["an", "aus", "3"]),
        (("an", "aus"), ["an", "aus"]),
        ({"an": "Ein", "aus": "Aus"}, ["an", "aus"]),
        ([], []),
        (None, []),
        (0, []),
        (2.5, []),
        (True, []),
        ("an", []),
    ],
)
async def test_vorschlaege(hass, optionen, dazu) -> None:
    hass.states.async_set("sensor.x", "normal", {"options": optionen})
    entry = await einrichten(hass)
    f = await dialog(hass, entry, seite(["sensor.x"], ["wert"]))
    feld = f["data_schema"].schema["werte_gut"]
    assert feld.config["options"] == ["normal", *dazu]


# --- Zeitfenster ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("von", "bis", "gleich"),
    [
        ("08:00:00", "08:00:00", True),
        ("8:00", "08:00:00", True),
        ("00:00", "0:0:0", True),
        ("08:00", "08:00:01", False),
        ("08:00", "20:00", False),
        ("20:00", "08:00", False),
    ],
)
async def test_fenster_im_dialog(hass, von, bis, gleich) -> None:
    entry = await einrichten(hass)
    s1 = seite(["sensor.x"], ["offline", "zeitfenster"])
    f = await dialog(hass, entry, s1, {"zeit_von": von, "zeit_bis": bis})
    if gleich:
        assert f["errors"] == {"zeit_bis": "zeit_gleich"}
    else:
        assert f["type"] == "create_entry"


# --- Einheiten ------------------------------------------------------------------------


@pytest.mark.parametrize("klasse", [["power"], {"power": 1}, 5, None])
async def test_andere_geraete_laufen_weiter(hass, freezer, klasse) -> None:
    """Bisher wurde danach auch bei allen anderen nichts mehr rot."""
    await melden(hass, "350", "W")
    entry = await pumpe(hass, {"wert_min": 100})
    await setzen(hass, "sensor.y", "1")
    await profil(hass, entry, ["sensor.y"], name="B")
    await melden(hass, "0.05", "kW", klasse=klasse)
    assert stand(hass)[:2] == ("ausfall", "zu_niedrig")
    await setzen(hass, "sensor.y", "unavailable")
    await spaeter(hass, freezer, minutes=5)
    assert ampel(hass, "y").state == "ausfall"
    await melden(hass, "0.35", "kW", klasse=klasse)
    assert stand(hass)[0] == "ok"


@pytest.mark.parametrize(
    ("von", "nach", "grenzen", "soll"),
    [
        # Höchstens 20 kWh auf 100 km heißt mindestens 5 km je kWh
        ("kWh/100km", "km/kWh", (10, 20), (5, 10)),
        ("kWh/100km", "km/kWh", (None, 20), (5, None)),
        ("kWh/100km", "km/kWh", (10, None), (None, 10)),
        ("kWh/100km", "km/kWh", (0, 20), (5, None)),
        ("kWh/100km", "km/kWh", (-5, 20), (5, None)),
        ("kWh/100km", "km/kWh", (0, None), (0, None)),
        ("km/kWh", "kWh/100km", (5, 10), (10, 20)),
        ("km/kWh", "Wh/km", (5, None), (None, 200)),
        # Gleiche Richtung, also bleibt unten unten
        ("kWh/100km", "Wh/km", (0, 20), (0, 200)),
        ("km/kWh", "mi/kWh", (0, 1.609344), (0, 1)),
        # Windstärke −1 gibt es nicht, und die größte ist auch endlich
        ("Beaufort", "m/s", (-1, 4), (None, 6.688)),
        ("Beaufort", "m/s", (0, 1e300), (0, None)),
        ("Beaufort", "m/s", (-1, None), (-1, None)),
    ],
)
def test_umkehrung(von, nach, grenzen, soll) -> None:
    state = State("sensor.x", "1", {"unit_of_measurement": nach})
    alt = Regel(frozenset(), min=grenzen[0], max=grenzen[1])
    neu = einheiten.angepasst(alt, state, von)
    assert (neu.min, neu.max) == (
        soll[0] if soll[0] is None else pytest.approx(soll[0]),
        soll[1] if soll[1] is None else pytest.approx(soll[1]),
    )


async def test_verbrauch_in_der_anderen_einheit(hass) -> None:
    await melden(hass, "18", "kWh/100km", klasse="energy_distance")
    await pumpe(hass, {"wert_min": 0, "wert_max": 20})
    assert stand(hass)[0] == "ok"
    for wert, soll in (("5.5", "ok"), ("4", "ausfall"), ("5.5", "ok")):
        await melden(hass, wert, "km/kWh", klasse="energy_distance")
        assert stand(hass)[0] == soll
