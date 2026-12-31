"""Profile, Ampeln, Start und Stopp in einem echten Home Assistant."""

from __future__ import annotations

import asyncio
from datetime import timedelta

import pytest
from homeassistant.config_entries import ConfigEntryDisabler, ConfigEntryState
from homeassistant.const import (
    EVENT_HOMEASSISTANT_FINAL_WRITE,
    EVENT_HOMEASSISTANT_STARTED,
    EVENT_HOMEASSISTANT_STOP,
)
from homeassistant.core import CoreState
from homeassistant.data_entry_flow import InvalidData
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from custom_components.ausfallwaechter.geraeteverwaltung import Geraeteverwaltung
from custom_components.ausfallwaechter.lauf import LAUF
from custom_components.ausfallwaechter.waechter import Waechter

try:
    from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed
except ImportError:  # Home Assistant vor 2026.12
    from pytest_homeassistant_custom_component.common import (
        MockConfigEntry,
        async_fire_time_changed,
    )

DOMAIN = "ausfallwaechter"
MELDEZEIT = {"minutes": 5}


async def einrichten(hass, anlauf=120):
    f = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    f = await hass.config_entries.flow.async_configure(
        f["flow_id"], {"anlaufzeit": anlauf}
    )
    assert f["type"] == "create_entry"
    await hass.async_block_till_done()
    entry = f["result"]
    assert entry.state is ConfigEntryState.LOADED
    return entry


MEHR = ("ladezeit", "aussetzer_lernen", "aktivste_erneuern", "haengt_ab_von")


def gestaffelt(angaben):
    """Wie die Oberfläche: der aufklappbare Teil steckt in „mehr“."""
    oben = {k: v for k, v in angaben.items() if k not in (*MEHR, "mehr")}
    mehr = {**angaben.get("mehr", {})}
    mehr |= {k: v for k, v in angaben.items() if k in MEHR}
    return {**oben, "mehr": mehr}


async def dialog(hass, entry, seite1, seite2=None, sub_id=None):
    flows = hass.config_entries.subentries
    kontext = {"source": "user"}
    if sub_id:
        kontext = {"source": "reconfigure", "subentry_id": sub_id}
    f = await flows.async_init((entry.entry_id, "profil"), context=kontext)
    if not sub_id:
        assert f["type"] == "menu"
        f = await flows.async_configure(f["flow_id"], {"next_step_id": "entitaeten"})
    assert f["type"] == "form"
    f = await flows.async_configure(f["flow_id"], gestaffelt(seite1))
    if seite2 is not None:
        assert f["step_id"] == "details", f
        f = await flows.async_configure(f["flow_id"], seite2)
    await hass.async_block_till_done()
    return f


def seite(entitaeten, pruefungen=("offline", "unbekannt"), **mehr):
    return {
        "name": "Profil A",
        "entitaeten": list(entitaeten),
        "zweck": "entitaet",
        "pruefungen": list(pruefungen),
        "meldezeit": MELDEZEIT,
        **mehr,
    }


async def profil(
    hass, entry, entitaeten, pruefungen=("offline", "unbekannt"), details=None, **mehr
):
    f = await dialog(hass, entry, seite(entitaeten, pruefungen, **mehr), details)
    assert f["type"] == "create_entry", f
    return list(entry.subentries.values())[-1]


async def spaeter(hass, freezer, **dauer):
    freezer.tick(timedelta(**dauer))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def setzen(hass, entity_id, wert, **attr):
    hass.states.async_set(entity_id, wert, attr)
    await hass.async_block_till_done()


def ampel(hass, name):
    return hass.states.get(f"sensor.ampel_{name}")


@pytest.fixture
def fremd(hass):
    """Eine fremde Integration mit drei Entitäten."""
    eintrag = MockConfigEntry(domain="sun", title="Dach Süd")
    eintrag.add_to_hass(hass)
    registry = er.async_get(hass)
    for n in "abc":
        registry.async_get_or_create(
            "sensor",
            "sun",
            n,
            config_entry=eintrag,
            suggested_object_id=f"dach_{n}",
            original_name=f"Dach {n}",
        )
        hass.states.async_set(f"sensor.dach_{n}", "1", {"friendly_name": f"Dach {n}"})
    return eintrag


async def test_ablauf_gruen_gelb_rot_gruen(hass, freezer) -> None:
    await setzen(hass, "sensor.zaehler", "5", friendly_name="Zähler")
    entry = await einrichten(hass)
    assert ampel(hass, "gesamt").state == "unknown"
    await profil(hass, entry, ["sensor.zaehler"])
    assert ampel(hass, "zahler").state == "ok"
    assert ampel(hass, "zahler").attributes["farbe"] == "gruen"

    await setzen(hass, "sensor.zaehler", "unavailable", friendly_name="Zähler")
    weg = dt_util.utcnow()
    a = ampel(hass, "zahler")
    assert (a.state, a.attributes["farbe"]) == ("gestoert", "gelb")
    assert a.attributes["seit"] == weg
    assert a.attributes["meldung_ab"] == weg + timedelta(minutes=5)
    assert hass.states.get("binary_sensor.ampel_ausfall").state == "off"

    await spaeter(hass, freezer, minutes=4, seconds=50)
    assert ampel(hass, "zahler").state == "gestoert"
    await spaeter(hass, freezer, seconds=10)
    a = ampel(hass, "zahler")
    assert (a.state, a.attributes["farbe"]) == ("ausfall", "rot")
    assert a.attributes["seit"] == weg
    assert a.attributes["grund"] == "offline"
    assert "Zähler" in a.attributes["meldung"]
    assert hass.states.get("binary_sensor.ampel_ausfall").state == "on"
    g = ampel(hass, "gesamt")
    assert g.state == "ausfall"
    assert g.attributes["ausfall"] == 1
    assert g.attributes["meldungen"] == [a.attributes["meldung"]]

    await setzen(hass, "sensor.zaehler", "6", friendly_name="Zähler")
    assert ampel(hass, "zahler").state == "ok"
    assert hass.states.get("binary_sensor.ampel_ausfall").state == "off"


async def test_kurzer_aussetzer_wird_nie_rot(hass, freezer) -> None:
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    await profil(hass, entry, ["sensor.x"])
    for _ in range(5):
        await setzen(hass, "sensor.x", "unavailable")
        await spaeter(hass, freezer, minutes=4)
        await setzen(hass, "sensor.x", "1")
        assert ampel(hass, "x").state == "ok"


async def test_meldezeit_null_meldet_sofort(hass) -> None:
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    await profil(hass, entry, ["sensor.x"], meldezeit={"seconds": 0})
    await setzen(hass, "sensor.x", "unavailable")
    assert ampel(hass, "x").state == "ausfall"


async def test_grundwechsel_behaelt_beginn(hass, freezer) -> None:
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    await profil(hass, entry, ["sensor.x"])
    await setzen(hass, "sensor.x", "unavailable")
    beginn = dt_util.utcnow()
    await spaeter(hass, freezer, minutes=3)
    await setzen(hass, "sensor.x", "unknown")
    await spaeter(hass, freezer, minutes=2)
    a = ampel(hass, "x")
    assert (a.state, a.attributes["grund"]) == ("ausfall", "unbekannt")
    assert a.attributes["seit"] == beginn


async def test_wert_bereich_unveraendert(hass, freezer) -> None:
    entry = await einrichten(hass)
    for n in ("tuer", "temp", "still"):
        await setzen(hass, f"sensor.{n}", "20")
    null = {"seconds": 0}
    await profil(
        hass,
        entry,
        ["sensor.tuer"],
        ["wert"],
        {"werte_schlecht": ["Fehler"]},
        name="W",
        meldezeit=null,
    )
    await profil(
        hass,
        entry,
        ["sensor.temp"],
        ["bereich"],
        {"wert_min": 5, "wert_max": 30},
        name="B",
        meldezeit=null,
    )
    await profil(
        hass,
        entry,
        ["sensor.still"],
        ["unveraendert"],
        {"unveraendert_seit": {"hours": 1}},
        name="U",
        meldezeit=null,
    )
    await setzen(hass, "sensor.tuer", "fehler")
    assert ampel(hass, "tuer").attributes["grund"] == "wert"
    await setzen(hass, "sensor.temp", "31")
    assert ampel(hass, "temp").attributes["grund"] == "zu_hoch"
    # Laufende Werte im Ausfall schreiben die Ampel nicht jedes Mal neu
    vorher = ampel(hass, "temp").last_updated
    await spaeter(hass, freezer, seconds=1)
    await setzen(hass, "sensor.temp", "32")
    assert ampel(hass, "temp").last_updated == vorher
    await setzen(hass, "sensor.temp", "4")
    assert ampel(hass, "temp").attributes["grund"] == "zu_niedrig"
    await setzen(hass, "sensor.temp", "unavailable")
    assert ampel(hass, "temp").state == "pause"

    await spaeter(hass, freezer, minutes=58)
    assert ampel(hass, "still").state == "ok"
    await spaeter(hass, freezer, minutes=2)
    still = ampel(hass, "still")
    assert still.attributes["grund"] == "unveraendert"
    # Der Wert ist noch da: gelb, auch nach langer Zeit nie rot
    assert (still.state, still.attributes["farbe"]) == ("gestoert", "gelb")
    await spaeter(hass, freezer, hours=9)
    assert ampel(hass, "still").state == "gestoert"
    assert ampel(hass, "still").last_updated == still.last_updated
    await setzen(hass, "sensor.still", "unavailable")
    assert ampel(hass, "still").state == "pause"
    await setzen(hass, "sensor.still", "21")
    assert ampel(hass, "still").state == "ok"


async def test_zeitfenster(hass, freezer) -> None:
    await hass.config.async_set_time_zone("Europe/Berlin")
    freezer.move_to("2030-12-27 06:00:00+01:00")
    entry = await einrichten(hass)
    await setzen(hass, "sensor.pv", "unavailable")
    await profil(
        hass,
        entry,
        ["sensor.pv"],
        ["offline", "zeitfenster"],
        {"zeit_von": "09:00:00", "zeit_bis": "16:00:00"},
    )
    a = ampel(hass, "pv")
    assert (a.state, a.attributes["farbe"]) == ("pause", "blau")
    assert a.attributes["grund"] == "geplant_offline"
    await setzen(hass, "sensor.pv", "5")
    assert ampel(hass, "pv").attributes["grund"] == "ausserhalb_zeitfenster"
    await setzen(hass, "sensor.pv", "unavailable")
    # Die Nacht zählt nicht mit: erst ab 9 Uhr läuft die Meldezeit
    await spaeter(hass, freezer, hours=3)
    assert ampel(hass, "pv").state == "gestoert"
    await spaeter(hass, freezer, minutes=5)
    assert ampel(hass, "pv").state == "ausfall"
    # Neu laden mitten im Fenster ändert nichts
    seit = ampel(hass, "pv").attributes["seit"]
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert ampel(hass, "pv").state == "ausfall"
    assert ampel(hass, "pv").attributes["seit"] == seit
    await spaeter(hass, freezer, hours=7)
    assert ampel(hass, "pv").state == "pause"
    await spaeter(hass, freezer, hours=16, minutes=55)
    assert ampel(hass, "pv").state == "gestoert"


async def test_integration_als_ziel(hass, freezer, fremd) -> None:
    entry = await einrichten(hass)
    alle = [f"sensor.dach_{n}" for n in "abc"]
    await profil(hass, entry, alle, zweck="integration")
    ampeln = [s for s in hass.states.async_all("sensor") if "ziel" in s.attributes]
    assert len(ampeln) == 1
    name = ampeln[0].entity_id.removeprefix("sensor.ampel_")
    assert "Dach Süd" in ampeln[0].attributes["friendly_name"]

    await setzen(hass, "sensor.dach_a", "unavailable")
    a = ampel(hass, name)
    assert (a.state, a.attributes["grund"]) == ("gestoert", "teilweise")
    await spaeter(hass, freezer, minutes=30)
    assert ampel(hass, name).state == "gestoert"  # sie lebt ja noch
    await setzen(hass, "sensor.dach_b", "unavailable")
    await setzen(hass, "sensor.dach_c", "unavailable")
    letzter = dt_util.utcnow()
    await spaeter(hass, freezer, minutes=5)
    a = ampel(hass, name)
    assert (a.state, a.attributes["grund"]) == ("ausfall", "offline")
    assert a.attributes["seit"] == letzter
    assert "Integration" in a.attributes["meldung"]
    assert a.attributes["integration_zustand"] == "not_loaded"


async def test_mit_absicht_deaktiviert_ist_pause(hass, freezer, fremd) -> None:
    entry = await einrichten(hass)
    await profil(hass, entry, ["sensor.dach_a"], zweck="integration")
    await hass.config_entries.async_set_disabled_by(
        fremd.entry_id, ConfigEntryDisabler.USER
    )
    hass.states.async_remove("sensor.dach_a")
    await spaeter(hass, freezer, minutes=10)
    a = next(s for s in hass.states.async_all("sensor") if "ziel" in s.attributes)
    assert (a.state, a.attributes["grund"]) == ("pause", "deaktiviert")


async def test_umbenennen(hass, freezer, fremd) -> None:
    entry = await einrichten(hass)
    sub = await profil(hass, entry, ["sensor.dach_a", "sensor.dach_b"])
    await setzen(hass, "sensor.dach_a", "unavailable")
    await spaeter(hass, freezer, minutes=6)
    seit = ampel(hass, "dach_a").attributes["seit"]
    hass.states.async_remove("sensor.dach_a")
    er.async_get(hass).async_update_entity(
        "sensor.dach_a", new_entity_id="sensor.neu_a"
    )
    hass.states.async_set("sensor.neu_a", "unavailable")
    await hass.async_block_till_done()
    sub = entry.subentries[sub.subentry_id]
    assert sub.data["entitaeten"] == ["sensor.neu_a", "sensor.dach_b"]
    a = ampel(hass, "dach_a")
    assert a.state == "ausfall"
    assert a.attributes["ziel"] == ["sensor.neu_a"]
    assert a.attributes["seit"] == seit


def umbenennen(hass, alt, neu):
    zustand = hass.states.get(alt)
    hass.states.async_remove(alt)
    er.async_get(hass).async_update_entity(alt, new_entity_id=neu)
    hass.states.async_set(neu, zustand.state)


@pytest.mark.parametrize("wann", ["davor", "mittendrin", "danach"])
async def test_umbenennen_waehrend_des_ladens(hass, fremd, monkeypatch, wann) -> None:
    """Mit dem Gerät benennt Home Assistant seine Entitäten kurz nacheinander um."""
    entry = await einrichten(hass)
    sub = await profil(hass, entry, ["sensor.dach_a", "sensor.dach_b"], zweck="geraet")
    offen = [("sensor.dach_b", "sensor.neu_b")]

    async def zweite() -> None:
        while offen:
            umbenennen(hass, *offen.pop())
            for _ in range(5):  # Die Meldung geht raus, solange keiner zuhört
                await asyncio.sleep(0)

    vorbereiten = Waechter.async_vorbereiten
    aufbauen = Geraeteverwaltung.aufbauen

    async def laden(self) -> None:
        if wann == "davor":
            await zweite()
        await vorbereiten(self)
        if wann == "danach":
            await zweite()

    async def bauen(self, sub):
        if wann == "mittendrin":
            await zweite()
        return await aufbauen(self, sub)

    monkeypatch.setattr(Waechter, "async_vorbereiten", laden)
    monkeypatch.setattr(Geraeteverwaltung, "aufbauen", bauen)
    umbenennen(hass, "sensor.dach_a", "sensor.neu_a")
    await hass.async_block_till_done()
    assert not offen
    assert entry.subentries[sub.subentry_id].data["entitaeten"] == [
        "sensor.neu_a",
        "sensor.neu_b",
    ]
    ampeln = [s for s in hass.states.async_all("sensor") if "ziel" in s.attributes]
    assert [a.state for a in ampeln] == ["ok"]


async def test_umbenannt_waehrend_die_integration_aus_war(hass, freezer, fremd) -> None:
    """Auch vertauschte Namen, und das Gelernte zieht mit um."""
    entry = await einrichten(hass)
    sub = await profil(
        hass, entry, ["sensor.dach_a", "sensor.dach_b"], aussetzer_lernen=True
    )
    aktivitaet = entry.runtime_data.lernen.aktivitaet[sub.subentry_id]
    aktivitaet.ueblich["sensor.dach_a"] = 1234.0
    for _ in range(3):
        await setzen(hass, "sensor.dach_a", "unavailable")
        await spaeter(hass, freezer, seconds=7)
        await setzen(hass, "sensor.dach_a", "1")
    gezaehlt = aktivitaet.aussetzer["sensor.dach_a"]
    assert gezaehlt == [7, 7, 7]
    assert await hass.config_entries.async_unload(entry.entry_id)
    umbenennen(hass, "sensor.dach_a", "sensor.zwischen")
    umbenennen(hass, "sensor.dach_b", "sensor.dach_a")
    umbenennen(hass, "sensor.zwischen", "sensor.dach_b")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.subentries[sub.subentry_id].data["entitaeten"] == [
        "sensor.dach_b",
        "sensor.dach_a",
    ]
    aktivitaet = entry.runtime_data.lernen.aktivitaet[sub.subentry_id]
    assert aktivitaet.ueblich == {"sensor.dach_b": 1234.0}
    assert aktivitaet.aussetzer == {"sensor.dach_b": gezaehlt}


async def test_geloescht_wird_gemeldet(hass, freezer, fremd) -> None:
    entry = await einrichten(hass)
    await profil(hass, entry, ["sensor.dach_a"])
    er.async_get(hass).async_remove("sensor.dach_a")
    hass.states.async_remove("sensor.dach_a")
    await hass.async_block_till_done()
    await spaeter(hass, freezer, minutes=6)
    ampeln = [s for s in hass.states.async_all("sensor") if "ziel" in s.attributes]
    assert [(a.state, a.attributes["grund"]) for a in ampeln] == [("ausfall", "fehlt")]


async def test_profil_aendern_und_loeschen(hass, freezer) -> None:
    entry = await einrichten(hass)
    for n in "xyz":
        await setzen(hass, f"sensor.{n}", "1")
    sub = await profil(hass, entry, ["sensor.x", "sensor.y"])
    f = await dialog(
        hass, entry, seite(["sensor.y", "sensor.z"], name="Neu"), sub_id=sub.subentry_id
    )
    assert (f["type"], f["reason"]) == ("abort", "reconfigure_successful")
    assert ampel(hass, "x") is None
    assert ampel(hass, "y").state == ampel(hass, "z").state == "ok"
    assert entry.subentries[sub.subentry_id].title == "Neu"
    assert "mehr" not in entry.subentries[sub.subentry_id].data
    assert ampel(hass, "y").attributes["profil"] == "Neu"
    hass.config_entries.async_remove_subentry(entry, sub.subentry_id)
    await hass.async_block_till_done()
    assert ampel(hass, "y") is None
    assert not [
        d
        for d in dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
        if d.name == "Neu"
    ]


@pytest.mark.parametrize(
    ("aenderung", "feld", "code"),
    [
        ({"name": "  "}, "name", "name_fehlt"),
        ({"name": "schon da"}, "name", "name_vergeben"),
        ({"entitaeten": []}, "entitaeten", "entitaet_fehlt"),
        ({"pruefungen": []}, "pruefungen", "nichts_zu_pruefen"),
        ({"pruefungen": ["zeitfenster"]}, "pruefungen", "nichts_zu_pruefen"),
    ],
)
async def test_fehler_seite_1(hass, aenderung, feld, code) -> None:
    entry = await einrichten(hass)
    await profil(hass, entry, ["sensor.x"], name="Schon da")
    f = await dialog(hass, entry, {**seite(["sensor.x"]), **aenderung})
    assert f["type"] == "form"
    assert f["errors"] == {feld: code}


@pytest.mark.parametrize(
    ("pruefung", "eingabe", "feld", "code"),
    [
        ("wert", {}, "werte_gut", "wert_fehlt"),
        ("wert", {"werte_gut": [" "]}, "werte_gut", "wert_fehlt"),
        (
            "wert",
            {"werte_gut": ["An"], "werte_schlecht": ["an"]},
            "werte_schlecht",
            "wert_doppelt",
        ),
        ("bereich", {}, "wert_min", "grenze_fehlt"),
        ("bereich", {"wert_min": 5, "wert_max": 4}, "wert_max", "grenze_verdreht"),
        (
            "unveraendert",
            {"unveraendert_seit": {"hours": 0}},
            "unveraendert_seit",
            "dauer_fehlt",
        ),
        (
            "zeitfenster",
            {"zeit_von": "08:00:00", "zeit_bis": "08:00:00"},
            "zeit_bis",
            "zeit_gleich",
        ),
    ],
)
async def test_fehler_seite_2(hass, pruefung, eingabe, feld, code) -> None:
    entry = await einrichten(hass)
    f = await dialog(hass, entry, seite(["sensor.x"], ["offline", pruefung]), eingabe)
    assert f["type"] == "form"
    assert f["errors"] == {feld: code}


async def test_eigene_ampel_nicht_waehlbar(hass) -> None:
    entry = await einrichten(hass)
    flows = hass.config_entries.subentries
    f = await flows.async_init((entry.entry_id, "profil"), context={"source": "user"})
    f = await flows.async_configure(f["flow_id"], {"next_step_id": "entitaeten"})
    with pytest.raises(InvalidData):
        await flows.async_configure(
            f["flow_id"], gestaffelt(seite(["sensor.ampel_gesamt"]))
        )


async def test_details_werden_beim_abwaehlen_geloescht(hass) -> None:
    entry = await einrichten(hass)
    sub = await profil(hass, entry, ["sensor.x"], ["bereich"], {"wert_min": 1})
    await dialog(hass, entry, seite(["sensor.x"]), sub_id=sub.subentry_id)
    assert "wert_min" not in entry.subentries[sub.subentry_id].data
    f = await dialog(
        hass,
        entry,
        seite(["sensor.x"], ["bereich"]),
        {"wert_max": 1},
        sub_id=sub.subentry_id,
    )
    assert f["reason"] == "reconfigure_successful"
    assert "wert_min" not in entry.subentries[sub.subentry_id].data


# --- Integration auswählen ----------------------------------------------------


@pytest.fixture
def shellys(hass):
    """Zwei Einträge einer Integration mit je zwei Geräten und einem Knopf."""
    entitaeten = er.async_get(hass)
    for nr in (1, 2):
        eintrag = MockConfigEntry(domain="shelly", title=f"Haus {nr}")
        eintrag.add_to_hass(hass)
        for g in "ab":
            geraet = dr.async_get(hass).async_get_or_create(
                config_entry_id=eintrag.entry_id,
                identifiers={("shelly", f"{nr}{g}")},
                name=f"Dose {nr}{g}",
            )
            for art, was in (
                ("button", "neustart"),
                ("sensor", "leistung"),
                ("sensor", "tot"),
                ("switch", "relais"),
            ):
                reg = entitaeten.async_get_or_create(
                    art,
                    "shelly",
                    f"{nr}{g}{was}",
                    config_entry=eintrag,
                    device_id=geraet.id,
                    suggested_object_id=f"dose_{nr}{g}_{was}",
                )
                hass.states.async_set(
                    reg.entity_id, "unavailable" if was == "tot" else "1"
                )


async def integration_waehlen(hass, entry, wahl, zweck):
    flows = hass.config_entries.subentries
    f = await flows.async_init((entry.entry_id, "profil"), context={"source": "user"})
    f = await flows.async_configure(f["flow_id"], {"next_step_id": "integration"})
    felder = {str(k): v for k, v in f["data_schema"].schema.items()}
    optionen = {
        o["label"]: o["value"] for o in felder["integrationen"].config["options"]
    }
    f = await flows.async_configure(
        f["flow_id"], {"integrationen": [optionen[w] for w in wahl], "zweck": zweck}
    )
    schema = f["data_schema"].schema
    unten = next((v.schema.schema for k, v in schema.items() if k == "mehr"), {})
    vorschlag = {
        str(k): k.description["suggested_value"]
        for k in (*schema, *unten)
        if k.description
    }
    if "pruefungen" in vorschlag:
        assert vorschlag["pruefungen"] == ["offline", "unveraendert"]
        vorschlag["pruefungen"] = ["offline"]
    return f, optionen, vorschlag


async def test_integration_im_dropdown(hass, freezer, shellys) -> None:
    entry = await einrichten(hass)
    f, optionen, vorschlag = await integration_waehlen(
        hass, entry, ["Shelly (× 2)"], "integration"
    )
    assert list(optionen) == ["Shelly (× 2)", "Shelly: Haus 1", "Shelly: Haus 2"]
    assert f["step_id"] == "entitaeten"
    # Je Gerät einer, der gerade lebt; kein Knopf
    assert vorschlag["entitaeten"] == [
        f"sensor.dose_{n}_leistung" for n in ("1a", "1b", "2a", "2b")
    ]
    f = await hass.config_entries.subentries.async_configure(
        f["flow_id"], gestaffelt(vorschlag)
    )
    assert f["type"] == "create_entry", f
    _, _, noch_einmal = await integration_waehlen(
        hass, entry, ["Shelly (× 2)"], "integration"
    )
    assert noch_einmal["name"] == "Shelly (× 2) 2"
    await hass.async_block_till_done()
    ampeln = [s for s in hass.states.async_all("sensor") if "ziel" in s.attributes]
    assert len(ampeln) == 2
    assert {a.state for a in ampeln} == {"ok"}
    for n in ("1a", "1b", "2a"):
        await setzen(hass, f"sensor.dose_{n}_leistung", "unavailable")
    await spaeter(hass, freezer, minutes=6)
    ampeln = [s for s in hass.states.async_all("sensor") if "ziel" in s.attributes]
    assert sorted(a.state for a in ampeln) == ["ausfall", "gestoert"]


async def test_eine_ampel_je_geraet(hass, freezer, shellys) -> None:
    entry = await einrichten(hass)
    f, _, vorschlag = await integration_waehlen(
        hass, entry, ["Shelly: Haus 1"], "geraet"
    )
    assert vorschlag["entitaeten"] == [
        "sensor.dose_1a_leistung",
        "sensor.dose_1b_leistung",
        "switch.dose_1a_relais",
        "switch.dose_1b_relais",
    ]
    f = await hass.config_entries.subentries.async_configure(
        f["flow_id"], gestaffelt(vorschlag)
    )
    await hass.async_block_till_done()
    await setzen(hass, "sensor.dose_1a_leistung", "unavailable")
    await setzen(hass, "switch.dose_1a_relais", "unavailable")
    await spaeter(hass, freezer, minutes=6)
    assert ampel(hass, "dose_1a").state == "ausfall"
    assert ampel(hass, "dose_1a").attributes["meldung"].startswith("Device Dose 1a")
    assert ampel(hass, "dose_1b").state == "ok"


async def test_geraet_mit_allen_pruefungen(hass, freezer, shellys) -> None:
    """Auch je Gerät gelten Meldezeit, Zeitfenster und jede Prüfung."""
    await hass.config.async_set_time_zone("Europe/Berlin")
    freezer.move_to("2030-12-27 08:00:00+01:00")
    entry = await einrichten(hass)
    f, _, vorschlag = await integration_waehlen(
        hass, entry, ["Shelly: Haus 1"], "geraet"
    )
    flows = hass.config_entries.subentries
    f = await flows.async_configure(
        f["flow_id"],
        {
            **gestaffelt(vorschlag),
            "pruefungen": ["offline", "bereich", "unveraendert", "zeitfenster"],
            "meldezeit": {"minutes": 10},
        },
    )
    f = await flows.async_configure(
        f["flow_id"],
        {
            "wert_max": 100,
            "unveraendert_seit": {"hours": 1},
            "zeit_von": "08:00:00",
            "zeit_bis": "20:00:00",
        },
    )
    assert f["type"] == "create_entry", f
    await hass.async_block_till_done()
    # 1a meldet weiter Leistung, 1b steht still
    for minute in range(7):
        await setzen(hass, "sensor.dose_1a_leistung", str(minute))
        assert ampel(hass, "dose_1b").state == ("gestoert" if minute == 6 else "ok")
        await spaeter(hass, freezer, minutes=10)
    # Bei 1a steht nur das Relais still, ein Wert in Bewegung genügt
    assert ampel(hass, "dose_1a").state == "ok"
    b = ampel(hass, "dose_1b")
    assert (b.state, b.attributes["grund"]) == ("gestoert", "unveraendert")
    # Fällt bei 1b etwas aus, ist es mehr als Stillstand
    await setzen(hass, "sensor.dose_1b_leistung", "unavailable")
    assert ampel(hass, "dose_1b").attributes["grund"] == "teilweise"
    await setzen(hass, "sensor.dose_1a_leistung", "101")
    await setzen(hass, "switch.dose_1a_relais", "unavailable")
    assert ampel(hass, "dose_1a").state == "gestoert"
    await spaeter(hass, freezer, minutes=10)
    assert ampel(hass, "dose_1a").state == "ausfall"
    await spaeter(hass, freezer, hours=11)
    assert ampel(hass, "dose_1a").state == ampel(hass, "dose_1b").state == "pause"


async def test_integration_leer_gewaehlt(hass, shellys) -> None:
    entry = await einrichten(hass)
    f, _, _ = await integration_waehlen(hass, entry, [], "integration")
    assert f["errors"] == {"integrationen": "integration_fehlt"}


async def test_ohne_integrationen(hass) -> None:
    entry = await einrichten(hass)
    flows = hass.config_entries.subentries
    f = await flows.async_init((entry.entry_id, "profil"), context={"source": "user"})
    f = await flows.async_configure(f["flow_id"], {"next_step_id": "integration"})
    assert (f["type"], f["reason"]) == ("abort", "keine_integration")


# --- Starten und Beenden ------------------------------------------------------


async def neustart(hass, entry, hass_storage, *, sauber=True, aus=lambda: None):
    """HA beenden und so weit wieder hochfahren, dass es noch lädt.

    aus: was passiert, während es aus ist
    """
    if sauber:
        hass.set_state(CoreState.stopping)
        hass.bus.async_fire(EVENT_HOMEASSISTANT_STOP)
        await hass.async_block_till_done()
        hass.set_state(CoreState.final_write)
        hass.bus.async_fire(EVENT_HOMEASSISTANT_FINAL_WRITE)
        await hass.async_block_till_done()
    gespeichert = dict(hass_storage[f"ausfallwaechter.{entry.entry_id}"]["data"])
    hass.set_state(CoreState.running)
    await hass.config_entries.async_unload(entry.entry_id)
    hass_storage[f"ausfallwaechter.{entry.entry_id}"]["data"] = gespeichert
    del hass.data[LAUF]
    aus()
    hass.set_state(CoreState.not_running)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def gestartet(hass):
    hass.set_state(CoreState.running)
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STARTED)
    await hass.async_block_till_done()


async def test_beenden_loest_nichts_aus(hass, freezer) -> None:
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    await profil(hass, entry, ["sensor.x"], meldezeit={"seconds": 0})
    hass.set_state(CoreState.stopping)
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STOP)
    await setzen(hass, "sensor.x", "unavailable")
    assert ampel(hass, "x").state == "ok"
    assert ampel(hass, "home_assistant").state == "wird_beendet"
    hass.set_state(CoreState.running)


async def test_neustart_mit_anlaufzeit(hass, freezer, hass_storage) -> None:
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    await setzen(hass, "sensor.y", "1")
    await profil(hass, entry, ["sensor.x", "sensor.y"])
    ende = dt_util.utcnow()
    await neustart(hass, entry, hass_storage)
    hass.states.async_set("sensor.x", "unavailable")
    hass.states.async_set("sensor.y", "unavailable")
    await hass.async_block_till_done()
    assert ampel(hass, "home_assistant").state == "startet"
    assert ampel(hass, "home_assistant").attributes["sauber_beendet"] is True
    assert ampel(hass, "home_assistant").attributes["letztes_ende"] == ende
    a = ampel(hass, "x")
    assert (a.state, a.attributes["farbe"]) == ("start", "grau")
    await spaeter(hass, freezer, minutes=10)  # langer Start: zählt nicht
    assert ampel(hass, "x").state == "start"
    await gestartet(hass)
    assert ampel(hass, "home_assistant").state == "laeuft_an"
    await setzen(hass, "sensor.y", "1")
    assert ampel(hass, "y").state == "ok"
    await spaeter(hass, freezer, seconds=119)
    assert ampel(hass, "x").state == "start"
    await spaeter(hass, freezer, seconds=2)  # vor dem nächsten Takt
    assert ampel(hass, "home_assistant").state == "laeuft"
    assert ampel(hass, "x").state == "gestoert"
    await spaeter(hass, freezer, minutes=5)
    assert ampel(hass, "x").state == "ausfall"


async def test_ausfall_ueberdauert_neustart(hass, freezer, hass_storage) -> None:
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "unavailable")
    await setzen(hass, "sensor.y", "1")
    await profil(hass, entry, ["sensor.x", "sensor.y"])
    seit = dt_util.utcnow()
    await spaeter(hass, freezer, minutes=6)
    await setzen(hass, "sensor.y", "unavailable")  # noch gelb beim Beenden
    assert ampel(hass, "x").state == "ausfall"
    await neustart(hass, entry, hass_storage)
    assert ampel(hass, "x").state == "start"
    await gestartet(hass)
    await spaeter(hass, freezer, seconds=130)
    assert ampel(hass, "x").state == "ausfall"
    assert ampel(hass, "x").attributes["seit"] == seit
    assert ampel(hass, "y").state == "gestoert"


@pytest.mark.parametrize("am_ende", ["unavailable", "2"])
async def test_alter_wert_beim_neustart(hass, freezer, hass_storage, am_ende) -> None:
    """Kurz wiederhergestellte Werte setzen den Beginn eines Ausfalls nicht zurück."""
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "unavailable")
    await profil(hass, entry, ["sensor.x"])
    seit = dt_util.utcnow()
    await spaeter(hass, freezer, minutes=6)
    await neustart(hass, entry, hass_storage)
    await setzen(hass, "sensor.x", "1")
    assert ampel(hass, "x").state == "ok"
    await gestartet(hass)
    await setzen(hass, "sensor.x", am_ende)
    await spaeter(hass, freezer, seconds=130)
    if am_ende == "2":
        assert ampel(hass, "x").state == "ok"
        await setzen(hass, "sensor.x", "unavailable")
        assert ampel(hass, "x").state == "gestoert"
    else:
        assert ampel(hass, "x").state == "ausfall"
        assert ampel(hass, "x").attributes["seit"] == seit


async def test_absturz_wird_erkannt(hass, hass_storage) -> None:
    entry = await einrichten(hass)
    await neustart(hass, entry, hass_storage, sauber=False)
    a = ampel(hass, "home_assistant")
    assert a.attributes["sauber_beendet"] is False
    assert a.attributes["letztes_ende"] is None
    await gestartet(hass)


async def test_neu_laden_ohne_neue_anlaufzeit(hass, freezer) -> None:
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    await profil(hass, entry, ["sensor.x"])
    await setzen(hass, "sensor.x", "unavailable")
    seit = dt_util.utcnow()
    await spaeter(hass, freezer, minutes=2)
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    a = ampel(hass, "x")
    assert (a.state, a.attributes["seit"]) == ("gestoert", seit)


async def test_entfernen_raeumt_auf(hass, hass_storage) -> None:
    entry = await einrichten(hass)
    await profil(hass, entry, ["sensor.x"])
    assert await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert f"ausfallwaechter.{entry.entry_id}" not in hass_storage
    assert not [s for s in hass.states.async_entity_ids() if ".ampel_" in s]


async def test_nur_einmal(hass) -> None:
    await einrichten(hass)
    f = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert (f["type"], f["reason"]) == ("abort", "single_instance_allowed")
