"""Prüfung der 0.6.12, Teil Dialoge: Rennen, krumme Werte, Größen und Texte."""

from __future__ import annotations

import asyncio
import contextlib
import json
import re
from pathlib import Path

import pytest
import voluptuous as vol
import yaml
from homeassistant.components.recorder.db_schema import MAX_STATE_ATTRS_BYTES
from homeassistant.config_entries import ConfigEntries, ConfigEntryState
from homeassistant.const import (
    EVENT_HOMEASSISTANT_FINAL_WRITE,
    EVENT_HOMEASSISTANT_STOP,
)
from homeassistant.core import CoreState
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.json import json_bytes
from homeassistant.helpers.storage import Store
from homeassistant.setup import async_setup_component

from custom_components.ausfallwaechter import (
    binary_sensor,
    board,
    geraeteverwaltung,
    sensor,
    switch,
)
from custom_components.ausfallwaechter.regeln import dauer
from custom_components.ausfallwaechter.waechter import Waechter

from .test_erweitert import dienst
from .test_integration import (
    MockConfigEntry,
    ampel,
    dialog,
    einrichten,
    fremd,  # noqa: F401
    gestaffelt,
    profil,
    seite,
    setzen,
    spaeter,
)

INTEGRATION = Path(__file__).parent.parent / "custom_components/ausfallwaechter"


async def oeffnen(hass, entry, sub=None):
    """Nur aufmachen, noch nichts absenden."""
    flows = hass.config_entries.subentries
    if sub:
        kontext = {"source": "reconfigure", "subentry_id": sub.subentry_id}
        return await flows.async_init((entry.entry_id, "profil"), context=kontext)
    f = await flows.async_init((entry.entry_id, "profil"), context={"source": "user"})
    return await flows.async_configure(f["flow_id"], {"next_step_id": "entitaeten"})


async def senden(hass, f, angaben):
    return await hass.config_entries.subentries.async_configure(f["flow_id"], angaben)


def vorschlag(f, feld, abschnitt=None):
    felder = f["data_schema"].schema
    if abschnitt:
        felder = next(v for k, v in felder.items() if k == abschnitt).schema.schema
    return next(k for k in felder if k == feld).description["suggested_value"]


@pytest.fixture
def traege(hass, monkeypatch):
    """Platte, Plattformen und Board brauchen hier etwas, wie auf einem echten Rechner.

    Ohne das liefe im Test alles in einem Rutsch durch, und niemand käme dazwischen.
    """

    def bremsen(ziel, name):
        echt = getattr(ziel, name)

        async def langsam(*args, **kwargs):
            await asyncio.sleep(0)
            await asyncio.sleep(0)
            erg = await echt(*args, **kwargs)
            await asyncio.sleep(0)
            return erg

        monkeypatch.setattr(ziel, name, langsam)

    bremsen(Store, "async_load")
    bremsen(Store, "async_save")
    bremsen(ConfigEntries, "async_forward_entry_setups")
    bremsen(ConfigEntries, "async_unload_platforms")
    bremsen(geraeteverwaltung, "integrationsname")
    bremsen(board, "async_zeigen")
    for modul in (sensor, switch, binary_sensor):
        bremsen(modul, "async_setup_entry")


# --- Zwei Fenster ---------------------------------------------------------------------


async def test_b1_umbenannt_waehrend_der_dialog_offen_ist(hass, freezer, fremd) -> None:  # noqa: F811
    entry = await einrichten(hass)
    sub = await profil(hass, entry, ["sensor.dach_a"])
    f = await oeffnen(hass, entry, sub)
    er.async_get(hass).async_update_entity("sensor.dach_a", new_entity_id="sensor.neu")
    hass.states.async_remove("sensor.dach_a")
    hass.states.async_set("sensor.neu", "1")
    await hass.async_block_till_done()
    assert entry.subentries[sub.subentry_id].data["entitaeten"] == ["sensor.neu"]
    await senden(hass, f, gestaffelt(seite(["sensor.dach_a"], name="Anders")))
    await hass.async_block_till_done()
    await spaeter(hass, freezer, minutes=6)
    assert entry.subentries[sub.subentry_id].title == "Anders"
    assert entry.subentries[sub.subentry_id].data["entitaeten"] == ["sensor.neu"]


async def test_b2_gleicher_name_in_zwei_fenstern(hass) -> None:
    entry = await einrichten(hass)
    eins, zwei = await oeffnen(hass, entry), await oeffnen(hass, entry)
    s1 = gestaffelt(seite(["sensor.x"], ["bereich"], name="Keller"))
    eins, zwei = await senden(hass, eins, s1), await senden(hass, zwei, s1)
    assert eins["step_id"] == zwei["step_id"] == "details"
    await senden(hass, eins, {"wert_min": 1})
    await hass.async_block_till_done()
    await senden(hass, zwei, {"wert_min": 2})
    await hass.async_block_till_done()
    assert [s.title for s in entry.subentries.values()].count("Keller") == 1


@pytest.mark.parametrize("seite2", [False, True])
async def test_b9_profil_geloescht_waehrend_der_dialog_offen_ist(hass, seite2) -> None:
    """In 0.6.12 endete das mit UnknownSubEntry, also einem Serverfehler."""
    entry = await einrichten(hass)
    sub = await profil(hass, entry, ["sensor.x"])
    f = await oeffnen(hass, entry, sub)
    s1 = gestaffelt(seite(["sensor.x"], ["bereich"]))
    if seite2:
        f = await senden(hass, f, s1)
    hass.config_entries.async_remove_subentry(entry, sub.subentry_id)
    await hass.async_block_till_done()
    f = await senden(hass, f, {"wert_min": 1} if seite2 else s1)
    assert f["type"] == "abort"
    assert not entry.subentries


async def test_b3_dialog_waehrend_des_neuladens(hass, traege) -> None:
    """„Hängt ab von“ fehlt dann im Dialog, und beim Speichern ist es weg."""
    entry = await einrichten(hass)
    switch = await profil(hass, entry, ["sensor.switch"], name="Switch")
    key = f"{switch.subentry_id}-sensor.switch"
    sub = await profil(hass, entry, ["sensor.x"], haengt_ab_von=[key])
    assert sub.data["haengt_ab_von"] == [key]
    # Ein anderes Fenster hat gerade gespeichert: Es wird neu geladen
    hass.config_entries.async_schedule_reload(entry.entry_id)
    for _ in range(200):
        if entry.state is not ConfigEntryState.LOADED:
            break
        await asyncio.sleep(0)
    assert entry.state is not ConfigEntryState.LOADED
    f = await oeffnen(hass, entry, sub)
    angaben = seite(["sensor.x"], name="Nur umbenannt")
    await hass.async_block_till_done()
    f = await senden(hass, f, gestaffelt(angaben))
    await hass.async_block_till_done()
    neu = entry.subentries[sub.subentry_id]
    assert neu.title == "Nur umbenannt"
    assert neu.data["haengt_ab_von"] == [key]


async def test_zwei_fenster_ein_vollstaendiger_stand(hass) -> None:
    entry = await einrichten(hass)
    sub = await profil(
        hass, entry, ["sensor.x"], ["bereich"], {"wert_min": 1, "wert_max": 9}
    )
    a, b = await oeffnen(hass, entry, sub), await oeffnen(hass, entry, sub)
    a = await senden(hass, a, gestaffelt(seite(["sensor.x"], ["bereich"], name="A")))
    b = await senden(
        hass, b, gestaffelt(seite(["sensor.y"], ["zeitfenster", "wert"], name="B"))
    )
    await senden(
        hass, b, {"werte_gut": ["an"], "zeit_von": "01:00:00", "zeit_bis": "02:00:00"}
    )
    await hass.async_block_till_done()
    await senden(hass, a, {"wert_max": 5})
    await hass.async_block_till_done()
    daten = entry.subentries[sub.subentry_id]
    assert daten.title == "A"
    assert daten.data["entitaeten"] == ["sensor.x"]
    assert daten.data["wert_max"] == 5
    assert not {"wert_min", "werte_gut", "zeit_von", "zeit_bis"} & set(daten.data)


# --- Neuladen, Abbrechen, Beenden -----------------------------------------------------


@pytest.mark.parametrize("art", ["aendern", "loeschen", "dazu"])
async def test_b10_profil_aendert_sich_irgendwann_beim_laden_neustart(
    hass, traege, art
) -> None:
    """An jeder Stelle des Ladens einmal: Danach gilt der letzte Stand."""
    entry = await einrichten(hass)
    for x in "abc":
        await setzen(hass, f"sensor.{x}", "1")
    await profil(hass, entry, ["sensor.c"], name="C")
    falsch = []
    for schritt in range(0, 80):
        sub = await profil(hass, entry, ["sensor.a"], name="Weg")
        hass.config_entries.async_schedule_reload(entry.entry_id)
        for _ in range(schritt):
            await asyncio.sleep(0)
        wo = entry.state.value
        if art == "aendern":
            hass.config_entries.async_update_subentry(
                entry, sub, data={**sub.data, "entitaeten": ["sensor.b"]}
            )
            soll = {"sensor.b", "sensor.c"}
        elif art == "loeschen":
            hass.config_entries.async_remove_subentry(entry, sub.subentry_id)
            soll = {"sensor.c"}
        else:
            zweites = await profil(hass, entry, ["sensor.b"], name="Dazu")
            soll = {"sensor.a", "sensor.b", "sensor.c"}
        await hass.async_block_till_done()
        assert entry.state is ConfigEntryState.LOADED, schritt
        ist = {x for x in "abc" if ampel(hass, x) and ampel(hass, x).state == "ok"}
        if set(entry.runtime_data.je_entitaet) != soll or ist != {x[-1] for x in soll}:
            falsch.append((schritt, wo))
        if art == "dazu":
            hass.config_entries.async_remove_subentry(entry, zweites.subentry_id)
        if art != "loeschen":
            hass.config_entries.async_remove_subentry(entry, sub.subentry_id)
        await hass.async_block_till_done()
    assert not falsch


async def test_b4_beenden_waehrend_des_ladens_neustart(
    hass, traege, hass_storage
) -> None:
    """Wird Home Assistant dabei beendet, war das kein Absturz."""
    entry = await einrichten(hass)
    await profil(hass, entry, ["sensor.x"])
    schlecht = []
    for schritt in range(0, 80):
        hass.set_state(CoreState.running)
        hass.config_entries.async_schedule_reload(entry.entry_id)
        for _ in range(schritt):
            await asyncio.sleep(0)
        wo = entry.state.value
        hass.set_state(CoreState.stopping)
        hass.bus.async_fire(EVENT_HOMEASSISTANT_STOP)
        await hass.async_block_till_done()
        # Erst jetzt schreibt Home Assistant beim Beenden alles auf die Platte
        hass.set_state(CoreState.final_write)
        hass.bus.async_fire(EVENT_HOMEASSISTANT_FINAL_WRITE)
        await hass.async_block_till_done()
        (stand,) = [
            v["data"]
            for k, v in hass_storage.items()
            if k.startswith("ausfallwaechter") and "laeuft" in v["data"]
        ]
        if stand["laeuft"]:
            schlecht.append((schritt, wo))
    assert not schlecht


@pytest.mark.fangnetz  # das Abbrechen selbst steht als Fehler im Log
async def test_b11_einrichtung_abgebrochen_neustart(hass, traege, monkeypatch) -> None:
    """An jeder Stelle einmal: Danach geht es wieder, und es läuft nur ein Wächter."""
    alle = []
    echt = Waechter.async_starten

    def starten(self):
        alle.append(self)
        echt(self)

    monkeypatch.setattr(Waechter, "async_starten", starten)
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    await profil(hass, entry, ["sensor.x"])
    doppelt = []
    for schritt in range(80):
        await hass.config_entries.async_unload(entry.entry_id)
        t = hass.async_create_task(hass.config_entries.async_setup(entry.entry_id))
        for _ in range(schritt):
            await asyncio.sleep(0)
        t.cancel()
        await asyncio.gather(t, return_exceptions=True)
        await hass.async_block_till_done()
        if entry.state is not ConfigEntryState.LOADED:
            await hass.config_entries.async_reload(entry.entry_id)
            await hass.async_block_till_done()
        assert ampel(hass, "x").state == "ok", schritt
        if [w for w in alle if w._zuhoerer] != [entry.runtime_data]:
            doppelt.append(schritt)
            for w in alle:
                if w is not entry.runtime_data:
                    while w._zuhoerer:
                        w._zuhoerer.pop()()
    assert not doppelt


# --- Aktionen -------------------------------------------------------------------------


async def test_b5_zwei_ampeln_derselben_integration_neu_laden(
    hass,
    fremd,  # noqa: F811
    traege,
) -> None:
    """Sie lädt schon neu. „Hier hilft nur ein Neustart“ stimmt dann nicht."""
    assert await async_setup_component(hass, "sun", {})
    await hass.async_block_till_done()
    entry = await einrichten(hass)
    await profil(hass, entry, ["sensor.dach_a", "sensor.dach_b"])
    try:
        await dienst(
            hass,
            "integration_neu_laden",
            ["sensor.ampel_dach_a", "sensor.ampel_dach_b"],
        )
    finally:
        await hass.async_block_till_done()
        assert fremd.state is ConfigEntryState.LOADED
        for sonne in hass.config_entries.async_entries("sun"):
            await hass.config_entries.async_unload(sonne.entry_id)


async def test_b6_bestaetigen_mit_riesiger_dauer(hass) -> None:
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "unavailable")
    await profil(hass, entry, ["sensor.x"], meldezeit={"seconds": 0})
    with pytest.raises((vol.Invalid, HomeAssistantError)):
        await dienst(hass, "bestaetigen", "sensor.ampel_x", dauer={"days": 3_000_000})


async def test_b7_stillstand_unter_einer_sekunde(hass, freezer) -> None:
    """Gerundet wird daraus 0, und dann wäre jeder Wert sofort zu alt."""
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    sub = await profil(
        hass,
        entry,
        ["sensor.x"],
        ["unveraendert"],
        {"unveraendert_seit": {"hours": 1}},
        modus="manuell",
    )
    with contextlib.suppress(vol.Invalid, HomeAssistantError):  # ablehnen geht auch
        await dienst(hass, "zeiten", "switch.ampel_profil_a", stillstand=0.4)
    await hass.async_block_till_done()
    zeit = entry.subentries[sub.subentry_id].data["unveraendert_seit"]
    assert (ampel(hass, "x").state, any(zeit.values())) == ("ok", True)


async def test_b8_zwei_aktionen_hintereinander(hass, traege) -> None:
    """Ein Skript stellt auf Manuell und gleich danach die Meldezeit."""
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    sub = await profil(hass, entry, ["sensor.x"])
    fehlt = []

    async def ruf(name, **daten):
        await hass.services.async_call(
            "ausfallwaechter",
            name,
            {"entity_id": "switch.ampel_profil_a", **daten},
            blocking=True,
        )

    for schritt in range(0, 80):
        for modus in ("lernen", "manuell"):
            await ruf("lernmodus", modus=modus)
            if modus == "lernen":
                await hass.async_block_till_done()
        for _ in range(schritt):
            await asyncio.sleep(0)
        wo = entry.state.value
        await ruf("zeiten", meldezeit=100 + schritt)
        await hass.async_block_till_done()
        if (
            dauer(entry.subentries[sub.subentry_id].data["meldezeit"]).total_seconds()
            != 100 + schritt
        ):
            fehlt.append((schritt, wo))
    assert not fehlt


# --- Krumme Eingaben ------------------------------------------------------------------


async def test_eingaben_bleiben_nach_einem_fehler(hass) -> None:
    entry = await einrichten(hass)
    f = await oeffnen(hass, entry)
    s1 = seite(
        ["sensor.x"],
        ["bereich", "wert", "zeitfenster", "unveraendert"],
        name="  ",
        meldezeit={"hours": 3},
        zweck="geraet",
        modus="manuell",
        ladezeit=False,
        aussetzer_lernen=False,
        aktivste_erneuern=7,
    )
    f = await senden(hass, f, gestaffelt(s1))
    assert f["errors"] == {"name": "name_fehlt"}
    for feld in ("entitaeten", "pruefungen", "meldezeit", "zweck", "modus"):
        assert vorschlag(f, feld) == s1[feld]
    for feld in ("ladezeit", "aussetzer_lernen", "aktivste_erneuern"):
        assert vorschlag(f, feld, "mehr") == s1[feld]
    f = await senden(hass, f, gestaffelt({**s1, "name": "P"}))
    s2 = {
        "wert_min": 10.9,
        "wert_max": 3,
        "werte_gut": ["10,9"],
        "zeit_von": "08:00",
        "zeit_bis": "09:00",
        "unveraendert_seit": {"hours": 2},
    }
    f = await senden(hass, f, s2)
    assert f["errors"] == {"wert_max": "grenze_verdreht"}
    for feld, wert in s2.items():
        assert vorschlag(f, feld) == wert


async def test_geleertes_feld_bleibt_leer(hass) -> None:
    entry = await einrichten(hass)
    sub = await profil(
        hass, entry, ["sensor.x"], ["bereich"], {"wert_min": 1, "wert_max": 9}
    )
    f = await oeffnen(hass, entry, sub)
    f = await senden(hass, f, gestaffelt(seite(["sensor.x"], ["bereich"])))
    f = await senden(hass, f, {})
    feld = next(k for k in f["data_schema"].schema if k == "wert_max")
    assert (feld.description or {}).get("suggested_value") is None
    await senden(hass, f, {"wert_min": 1})
    await hass.async_block_till_done()
    assert "wert_max" not in entry.subentries[sub.subentry_id].data
    f = await oeffnen(hass, entry, sub)
    f = await senden(hass, f, gestaffelt(seite(["sensor.x"], ["bereich"])))
    feld = next(k for k in f["data_schema"].schema if k == "wert_max")
    assert (feld.description or {}).get("suggested_value") is None


@pytest.mark.parametrize(
    "alt",
    [
        {"modus": "gibtsnicht"},
        {"zweck": "x", "pruefungen": ["bereich", "alt"]},
        {"meldezeit": None},
        {"meldezeit": {"days": 3_000_000}},
        {"meldezeit": {"hours": None}},
        {"aktivste_erneuern": 9999},
        {"haengt_ab_von": ["weg-weg"]},
        {"unveraendert_seit": None, "zeit_von": None},
        {"zeit_von": "25:99"},
        {"werte_gut": [], "wert_min": "abc"},
    ],
)
async def test_dialog_mit_alten_werten(hass, alt) -> None:
    entry = await einrichten(hass)
    alle = ["offline", "wert", "bereich", "unveraendert", "zeitfenster"]
    s2 = {
        "werte_gut": ["1"],
        "wert_min": 1,
        "zeit_von": "08:00:00",
        "zeit_bis": "09:00:00",
        "unveraendert_seit": {"hours": 1},
    }
    sub = await profil(hass, entry, ["sensor.x"], alle, s2)
    hass.config_entries.async_update_subentry(entry, sub, data={**sub.data, **alt})
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    f = await oeffnen(hass, entry, sub)
    assert f["type"] == "form"
    f = await senden(hass, f, gestaffelt(seite(["sensor.x"], alle)))
    assert f["step_id"] == "details"
    f = await senden(hass, f, s2)
    assert f["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()


# --- Größen ---------------------------------------------------------------------------


@pytest.mark.parametrize("sprache", ["de", "el"])
async def test_attribute_bei_500_geraeten(hass, freezer, sprache) -> None:
    hass.config.language = sprache
    quelle = MockConfigEntry(domain="shelly", title="Häuschen 🏡" * 5)
    quelle.add_to_hass(hass)
    ziele = []
    for n in range(500):
        g = dr.async_get(hass).async_get_or_create(
            config_entry_id=quelle.entry_id,
            identifiers={("shelly", str(n))},
            name=f'{n} Überdachung größer 🔥🏡👨‍👩‍👧 "Süd" ' * 4,
        )
        r = er.async_get(hass).async_get_or_create(
            "sensor",
            "shelly",
            str(n),
            config_entry=quelle,
            device_id=g.id,
            suggested_object_id=f"s_{n}",
        )
        ziele.append(r.entity_id)
        hass.states.async_set(r.entity_id, "1")
    entry = await einrichten(hass)
    for name, zweck in (("🔥 Geräte", "geraet"), ("Alles", "integration")):
        f = await dialog(
            hass,
            entry,
            {**seite(ziele, ["offline", "bereich"], name=name), "zweck": zweck},
            {"wert_min": 0},
        )
        assert f["type"] == "create_entry"
    groesste: dict[str, int] = {}

    def messen():
        quellen = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        for e in quellen:
            s = hass.states.get(e.entity_id)
            ohne = s.state_info["unrecorded_attributes"] if s.state_info else set()
            art = e.unique_id if "gesamt" in e.unique_id else e.translation_key
            zahl = len(
                json_bytes({k: v for k, v in s.attributes.items() if k not in ohne})
            )
            groesste[art] = max(groesste.get(art, 0), zahl)

    messen()
    for z in ziele:
        hass.states.async_set(z, "ü" * 255)
    await hass.async_block_till_done()
    messen()
    await spaeter(hass, freezer, minutes=6)
    messen()
    assert ampel(hass, "gesamt").attributes["ausfall"] == 501
    assert max(groesste.values()) < MAX_STATE_ATTRS_BYTES


# --- Texte ----------------------------------------------------------------------------


def blaetter(d, vorne=""):
    for k, v in d.items() if isinstance(d, dict) else enumerate(d):
        if isinstance(v, dict | list):
            yield from blaetter(v, f"{vorne}{k}.")
        else:
            yield f"{vorne}{k}", v


@pytest.mark.parametrize("ordner", ["translations", "meldungen"])
def test_platzhalter_gleich(ordner) -> None:
    def lesen(datei):
        return dict(blaetter(json.loads(datei.read_text("utf-8"))))

    soll = lesen(INTEGRATION / ordner / "de.json")
    for datei in (INTEGRATION / ordner).glob("*.json"):
        texte = lesen(datei)
        assert texte.keys() == soll.keys(), datei.name
        for k, v in texte.items():
            assert v.strip() or not soll[k].strip(), (datei.name, k)
            assert set(re.findall(r"\{\w*\}", v)) == set(
                re.findall(r"\{\w*\}", soll[k])
            ), (datei.name, k)
            assert v.count("{") == v.count("}") == len(re.findall(r"\{\w*\}", v)), (
                datei.name,
                k,
            )


def test_aktionen_und_fehler_haben_text() -> None:
    texte = json.loads((INTEGRATION / "translations/de.json").read_text("utf-8"))
    dienste = yaml.safe_load((INTEGRATION / "services.yaml").read_text("utf-8"))
    assert dienste.keys() == texte["services"].keys()
    for name, d in dienste.items():
        felder = set(d.get("fields") or {})
        assert felder == set(texte["services"][name].get("fields", {}))
    code = "".join(p.read_text("utf-8") for p in INTEGRATION.glob("*.py"))
    genutzt = set(re.findall(r'translation_key="(\w+)"', code))
    assert set(texte["exceptions"]) <= genutzt
