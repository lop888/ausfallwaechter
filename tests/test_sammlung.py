# ruff: noqa: F811
"""Fälle aus der Testideen-Sammlung, die es hier noch nicht gab."""

from __future__ import annotations

import asyncio

import pytest
from homeassistant.auth.const import GROUP_ID_READ_ONLY, GROUP_ID_USER
from homeassistant.config_entries import ConfigEntryDisabler, ConfigEntryState
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
from homeassistant.core import Context, CoreState, callback
from homeassistant.exceptions import Unauthorized
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.json import json_bytes

from .test_integration import (
    MockConfigEntry,
    ampel,
    dialog,
    einrichten,
    fremd,  # noqa: F401
    profil,
    seite,
    setzen,
    spaeter,
)

# --- Rechte --------------------------------------------------------------------------


async def test_neu_laden_nur_fuer_administratoren(
    hass, fremd, hass_admin_user, monkeypatch
) -> None:
    entry = await einrichten(hass)
    await profil(hass, entry, ["sensor.dach_a"])
    geladen = []

    async def neu_laden(eintrag_id):
        geladen.append(eintrag_id)

    fremd.mock_state(hass, ConfigEntryState.SETUP_ERROR)
    monkeypatch.setattr(hass.config_entries, "async_reload", neu_laden)

    async def ruf(user_id):
        await hass.services.async_call(
            "ausfallwaechter",
            "integration_neu_laden",
            {"entity_id": "sensor.ampel_dach_a"},
            blocking=True,
            context=Context(user_id=user_id),
        )

    for gruppe in (GROUP_ID_USER, GROUP_ID_READ_ONLY):
        user = await hass.auth.async_create_user("Tablet", group_ids=[gruppe])
        with pytest.raises(Unauthorized):
            await ruf(user.id)
    with pytest.raises(Unauthorized):
        await ruf("gibt-es-nicht")
    assert not geladen
    await ruf(hass_admin_user.id)
    await ruf(None)  # eine Automation
    assert geladen == [fremd.entry_id] * 2


# --- Viele auf einmal ----------------------------------------------------------------


@pytest.mark.parametrize("anzahl", [100, 400])
async def test_alles_faellt_gleichzeitig_aus(hass, freezer, anzahl) -> None:
    """Home Assistant zeichnet nur Attribute bis 16 KB auf."""
    quelle = MockConfigEntry(domain="shelly", title="Haus")
    quelle.add_to_hass(hass)
    ziele = []
    for n in range(anzahl):
        g = dr.async_get(hass).async_get_or_create(
            config_entry_id=quelle.entry_id,
            identifiers={("shelly", str(n))},
            name=f"Shelly Überdachung {n}",
        )
        r = er.async_get(hass).async_get_or_create(
            "sensor",
            "shelly",
            str(n),
            config_entry=quelle,
            device_id=g.id,
            suggested_object_id=f"shelly_{n}_leistung",
        )
        ziele.append(r.entity_id)
        hass.states.async_set(r.entity_id, "1")
    entry = await einrichten(hass)
    f = await dialog(hass, entry, {**seite(ziele), "zweck": "geraet"})
    assert f["type"] == "create_entry"
    geschrieben = []

    @callback
    def merken(event):
        if event.data["entity_id"] == "sensor.ampel_gesamt":
            geschrieben.append(event.data["new_state"])

    hass.bus.async_listen("state_changed", merken)
    for z in ziele:
        hass.states.async_set(z, "unavailable")
    await hass.async_block_till_done()
    await spaeter(hass, freezer, minutes=6)
    g = ampel(hass, "gesamt").attributes
    assert g["ausfall"] == anzahl
    assert len(g["meldungen"]) + g.get("weitere", 0) == anzahl
    assert ("weitere" in g) == (anzahl == 400)
    assert all(len(json_bytes(dict(s.attributes))) < 16384 for s in geschrieben)
    assert len([s for s in geschrieben if s.state == "ausfall"]) == 1


# --- Start, Neustart, Entfernen ------------------------------------------------------


@pytest.mark.parametrize("art", ["laden", "schalten"])
async def test_zwanzigmal(hass, freezer, art) -> None:
    """Danach läuft nichts doppelt, und der Ausfall steht einmal da."""
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    await profil(hass, entry, ["sensor.x"])
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=6)

    async def einmal():
        if art == "laden":
            assert await hass.config_entries.async_reload(entry.entry_id)
        else:
            for wer in (ConfigEntryDisabler.USER, None):
                await hass.config_entries.async_set_disabled_by(entry.entry_id, wer)
        await hass.async_block_till_done()

    def zaehlen():
        zeiten = sum(not h.cancelled() for h in hass.loop._scheduled)
        return {k: len(v) for k, v in hass.bus._listeners.items()}, zeiten

    await einmal()
    vorher, zeiten = zaehlen()
    for _ in range(20):
        await einmal()
    nachher, danach = zaehlen()
    assert nachher == vorher
    assert danach <= zeiten + 2
    assert ampel(hass, "x").state == "ausfall"
    (zeile,) = entry.runtime_data.verlauf.bericht()["ampeln"]
    assert zeile["anzahl"] == 1


async def test_loeschen_und_neu_anlegen(hass, freezer, hass_storage) -> None:
    async def anlegen():
        entry = await einrichten(hass)
        await profil(hass, entry, ["sensor.x"])
        eigene = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        return entry, {e.entity_id for e in eigene}

    await setzen(hass, "sensor.x", "1")
    entry, vorher = await anlegen()
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=6)
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert not [k for k in hass_storage if k.startswith("ausfallwaechter")]
    assert ampel(hass, "x") is None
    neu, nachher = await anlegen()
    assert nachher == vorher
    # Weg ist x schon länger als die Meldezeit, gezählt wird aber erst ab dem Anlegen
    assert ampel(hass, "x").state == "ausfall"
    await spaeter(hass, freezer, minutes=2)
    (zeile,) = neu.runtime_data.verlauf.bericht()["ampeln"]
    assert (zeile["anzahl"], zeile["dauer"]) == (1, 120)


async def test_entfernen_waehrend_ha_startet(hass, freezer, hass_storage) -> None:
    hass.set_state(CoreState.starting)
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    await profil(hass, entry, ["sensor.x"])
    await hass.config_entries.async_remove(entry.entry_id)
    hass.set_state(CoreState.running)
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STARTED)
    await spaeter(hass, freezer, minutes=20)
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=20)
    assert not [k for k in hass_storage if k.startswith("ausfallwaechter")]


async def test_eigene_ampel_umbenannt(hass, freezer) -> None:
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    await profil(hass, entry, ["sensor.x"])
    registry = er.async_get(hass)
    registry.async_update_entity("sensor.ampel_x", new_entity_id="sensor.mein_name")
    registry.async_update_entity("sensor.ampel_gesamt", new_entity_id="sensor.alles")
    await hass.async_block_till_done()
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=6)
    for _ in range(2):
        assert hass.states.get("sensor.mein_name").state == "ausfall"
        assert hass.states.get("sensor.alles").state == "ausfall"
        assert ampel(hass, "x") is None
        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()


# --- Meldezeit, Grenzen, Namen -------------------------------------------------------


@pytest.mark.parametrize("sekunden", [0, 10, 300])
async def test_meldezeit_auf_die_sekunde(hass, freezer, sekunden) -> None:
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    await profil(hass, entry, ["sensor.x"], meldezeit={"seconds": sekunden})
    wechsel = []

    @callback
    def merken(event):
        neu = event.data["new_state"]
        if event.data["entity_id"] == "sensor.ampel_x" and neu.state == "ausfall":
            wechsel.append(neu)

    hass.bus.async_listen("state_changed", merken)
    await setzen(hass, "sensor.x", "unavailable")
    if sekunden:
        await spaeter(hass, freezer, seconds=sekunden - 1)
        assert ampel(hass, "x").state == "gestoert"
        await spaeter(hass, freezer, seconds=1)
        await spaeter(hass, freezer, seconds=10)
    assert ampel(hass, "x").state == "ausfall"
    await spaeter(hass, freezer, minutes=5)
    assert len(wechsel) == 1


async def test_neuer_ausfall_kurz_vor_der_frist(hass, freezer) -> None:
    """4:59 weg, einen Augenblick da, wieder weg: Die Frist beginnt neu."""
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    await profil(hass, entry, ["sensor.x"])
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=4, seconds=59)
    await setzen(hass, "sensor.x", "1")
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=4, seconds=50)
    assert ampel(hass, "x").state == "gestoert"
    await spaeter(hass, freezer, seconds=10)
    assert ampel(hass, "x").state == "ausfall"


async def test_zwei_profile_heissen_nie_gleich(hass) -> None:
    """Schalter und Ampeln wären sonst nicht zu unterscheiden."""
    entry = await einrichten(hass)
    for x in "ab":
        await setzen(hass, f"sensor.{x}", "1")
    await profil(hass, entry, ["sensor.a"])
    f = await dialog(hass, entry, seite(["sensor.b"]))
    assert f["type"] == "form"
    assert f["errors"]
    assert len(entry.subentries) == 1


# --- Zusammenspiel mit anderen -------------------------------------------------------


async def test_nur_attribute_aendern_sich(hass, freezer) -> None:
    """Der Sensor funkt, sein Wert steht: Die Ampel wird nicht neu geschrieben."""
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1", rssi=0)
    await profil(hass, entry, ["sensor.x"])
    vorher = ampel(hass, "x")
    for n in range(50):
        await setzen(hass, "sensor.x", "1", rssi=n)
    assert ampel(hass, "x") is vorher


async def test_kein_kreislauf_mit_einem_mitschreiber(hass, freezer) -> None:
    """Ein Sensor zählt jede Änderung der Ampeln und wird selbst überwacht."""
    entry = await einrichten(hass)
    await setzen(hass, "sensor.zeilen", "0")
    await setzen(hass, "sensor.x", "1")
    await profil(hass, entry, ["sensor.zeilen", "sensor.x"])
    zeilen = 0

    @callback
    def mitschreiben(event):
        nonlocal zeilen
        if event.data["entity_id"].startswith(("sensor.ampel", "binary_sensor.ampel")):
            zeilen += 1
            hass.states.async_set("sensor.zeilen", str(zeilen))

    hass.bus.async_listen("state_changed", mitschreiben)
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=6)
    await setzen(hass, "sensor.x", "1")
    bis_hier = zeilen
    assert 0 < bis_hier < 20
    for _ in range(60):
        await spaeter(hass, freezer, seconds=10)
    assert zeilen == bis_hier


async def test_zwei_profile_zugleich_geaendert(hass) -> None:
    """Zwei Dialoge sind offen: Beide Änderungen bleiben."""
    entry = await einrichten(hass)
    for x in "abcd":
        await setzen(hass, f"sensor.{x}", "1")
    eins = await profil(hass, entry, ["sensor.a"])
    zwei = await profil(hass, entry, ["sensor.b"], name="Zwei")
    await asyncio.gather(
        dialog(hass, entry, seite(["sensor.a", "sensor.c"]), sub_id=eins.subentry_id),
        dialog(
            hass,
            entry,
            seite(["sensor.b", "sensor.d"], name="Zwei"),
            sub_id=zwei.subentry_id,
        ),
    )
    await hass.async_block_till_done()
    assert all(ampel(hass, x) and ampel(hass, x).state == "ok" for x in "abcd")
