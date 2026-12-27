"""Umzug von HA Monitoring, so hieß die Integration bis 0.5."""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace

import pytest
from homeassistant.config_entries import (
    ConfigEntryDisabler,
    ConfigEntryState,
    ConfigFlow,
)
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from custom_components.ausfallwaechter import umzug

from .test_integration import DOMAIN, seite, setzen, spaeter

try:
    from pytest_homeassistant.common import (
        MockConfigEntry,
        MockModule,
        mock_config_flow,
        mock_integration,
        mock_platform,
    )
except ImportError:  # Home Assistant vor 2026.12
    from pytest_homeassistant_custom_component.common import (
        MockConfigEntry,
        MockModule,
        mock_config_flow,
        mock_integration,
        mock_platform,
    )

ALT = "ha_monitoring"
OPTIONEN = {"anlaufzeit": 77, "board": "karte", "neu_laden_knopf": False}
SEIT = dt_util.parse_datetime("2026-12-26T05:00:00+00:00")


def stand(kennung):
    """Was HA Monitoring sich gemerkt hat."""
    return {
        "laeuft": False,
        "ende": None,
        "aus": ["profil2"],
        "ausgeblendet": ["shelly"],
        "gelernt": {"sensor.a": 1234.0},
        "aussetzer": {"sensor.a": 99.0},
        "aktivitaet": {
            "profil1": {
                "seit": SEIT.isoformat(),
                "erneuert": SEIT.isoformat(),
                "angelernt": SEIT.isoformat(),
                "zahlen": {"sensor.a": 7},
                "pausen": {},
                "aussetzer": {},
                "lernt": True,
                "phase": "runde",
                "von_hand": False,
            }
        },
        "stoerungen": {
            f"profil1-{kennung}|sensor.a": {"seit": SEIT.isoformat(), "ausfall": True}
        },
    }


@pytest.fixture
async def alt(hass, freezer):
    """HA Monitoring, wie es vor dem Umzug läuft, mit zwei Profilen."""
    freezer.move_to("2026-12-27T12:00:00+00:00")
    registry = er.async_get(hass)
    fremd = MockConfigEntry(domain="sun")
    fremd.add_to_hass(hass)
    a = registry.async_get_or_create(
        "sensor", "sun", "a", config_entry=fremd, suggested_object_id="a"
    )
    await setzen(hass, "sensor.a", "unavailable")
    await setzen(hass, "sensor.b", "1")
    lernt = {"aussetzer_lernen": True, "modus": "lernen"}
    profile = [
        ("profil1", "Erstes", seite(["sensor.a"], **lernt)),
        ("profil2", "Zweites", seite(["sensor.b"])),
    ]
    entry = MockConfigEntry(
        domain=ALT,
        title="HA Monitoring",
        options=OPTIONEN,
        subentries_data=[
            {
                "subentry_id": kennung,
                "subentry_type": "profil",
                "title": titel,
                "unique_id": None,
                "data": {k: v for k, v in daten.items() if k != "name"},
            }
            for kennung, titel, daten in profile
        ],
    )
    entry.add_to_hass(hass)

    async def einrichten(hass, entry) -> bool:
        geraet = dr.async_get(hass).async_get_or_create(
            config_entry_id=entry.entry_id, identifiers={(ALT, entry.entry_id)}
        )
        for art, kennung, name, sub in (
            ("sensor", f"{entry.entry_id}-gesamt", "ampel_gesamt", None),
            ("sensor", f"profil1-{a.id}", "ampel_a", "profil1"),
            ("sensor", "profil1-betrieb", "ampel_betrieb_erstes", "profil1"),
            ("switch", "profil1-schalter", "ampel_erstes", "profil1"),
            ("sensor", "profil2-sensor.b", "ampel_b", "profil2"),
        ):
            registry.async_get_or_create(
                art,
                ALT,
                kennung,
                config_entry=entry,
                config_subentry_id=sub,
                device_id=geraet.id if sub is None else None,
                suggested_object_id=name,
            )
        return True

    async def entladen(hass, entry) -> bool:
        # Erst hier steht der letzte Stand auf der Platte
        ausfall = {"von": SEIT.isoformat(), "bis": None, "grund": "offline"}
        for teil, daten in (
            ("", stand(a.id)),
            (".verlauf", {"ausfaelle": {f"profil1-{a.id}": [ausfall]}}),
            (".ladezeiten", {"verlauf": [{"dauer": 12.5}]}),
        ):
            await Store(hass, 1, f"{ALT}.{entry.entry_id}{teil}").async_save(daten)
        return True

    mock_integration(
        hass,
        MockModule(ALT, async_setup_entry=einrichten, async_unload_entry=entladen),
        built_in=False,
    )
    mock_platform(hass, f"{ALT}.config_flow")
    hass.data[f"{ALT}_lauf"] = SimpleNamespace(
        miterlebt=True, gestartet=SEIT, letztes_ende=None, sauber=True, neues_feld=1
    )
    with mock_config_flow(ALT, type("Flow", (ConfigFlow,), {"VERSION": 1})):
        assert await hass.config_entries.async_setup(entry.entry_id)
        registry.async_update_entity(
            "sensor.ampel_a", new_entity_id="sensor.meine_ampel", name="Mein Name"
        )
        yield entry


async def hinzufuegen(hass):
    flows = hass.config_entries.flow
    f = await flows.async_init(DOMAIN, context={"source": "user"})
    vorgaben = {str(k): k.default() for k in f["data_schema"].schema}
    f = await flows.async_configure(f["flow_id"], vorgaben)
    await hass.async_block_till_done()
    return f["result"]


def ampeln(hass):
    return {
        reg.entity_id: (reg.id, reg.config_subentry_id)
        for reg in er.async_get(hass).entities.values()
        if "ampel" in reg.entity_id
    }


async def pruefen(hass, alt, neu, vorher) -> None:
    """Alles ist da und läuft weiter, von HA Monitoring ist nichts übrig."""
    assert neu.state is ConfigEntryState.LOADED
    assert (neu.title, dict(neu.data), dict(neu.options)) == (
        "Ausfallwächter",
        {},
        OPTIONEN,
    )
    assert {k: s.title for k, s in neu.subentries.items()} == {
        "profil1": "Erstes",
        "profil2": "Zweites",
    }
    registry = er.async_get(hass)
    # Dieselben Einträge, also auch dieselben Namen, Räume und Verläufe
    assert vorher.items() <= ampeln(hass).items()
    for entity_id in vorher:
        assert registry.async_get(entity_id).platform == DOMAIN
        assert registry.async_get(entity_id).config_entry_id == neu.entry_id
        assert hass.states.get(entity_id).state != "unavailable"
    a = hass.states.get("sensor.meine_ampel")
    assert registry.async_get("sensor.meine_ampel").name == "Mein Name"
    assert (a.state, a.attributes["seit"]) == ("ausfall", SEIT)
    assert hass.states.get("sensor.ampel_b").attributes["grund"] == "ausgeschaltet"
    waechter = neu.runtime_data
    assert waechter.gelernt == {"sensor.a": 1234.0}
    assert waechter.aussetzer == {"sensor.a": 99.0}
    assert waechter.aktivitaet["profil1"].zahlen == {"sensor.a": 7}
    assert not waechter.lernt_noch("profil1")
    assert waechter.verlauf.bericht()["ampeln"][0]["ausfaelle"][0]["von"] == (
        SEIT.isoformat()
    )
    assert waechter.ladezeiten.verlauf == [{"dauer": 12.5}]
    assert hass.states.get("sensor.ampel_home_assistant").attributes["gestartet"]

    assert hass.config_entries.async_entries(ALT) == []
    assert not er.async_entries_for_config_entry(registry, alt.entry_id)
    assert not dr.async_entries_for_config_entry(dr.async_get(hass), alt.entry_id)


async def test_alles_zieht_mit_um(hass, freezer, hass_storage, alt) -> None:
    vorher = ampeln(hass)
    assert len(vorher) == 5
    neu = await hinzufuegen(hass)
    await pruefen(hass, alt, neu, vorher)
    assert not [k for k in hass_storage if k.startswith(ALT)]
    # Und nach einem Neuladen ist es ein Eintrag wie jeder andere
    await hass.config_entries.async_reload(neu.entry_id)
    await hass.async_block_till_done()
    await pruefen(hass, alt, neu, vorher)


async def test_umzug_ohne_den_alten_ordner(hass, hass_storage, alt) -> None:
    """HA Monitoring ist schon deinstalliert, sein Eintrag steht aber noch da."""
    vorher = ampeln(hass)
    await hass.config_entries.async_unload(alt.entry_id)
    await pruefen(hass, alt, await hinzufuegen(hass), vorher)
    assert not [k for k in hass_storage if k.startswith(ALT)]


@pytest.mark.parametrize("stelle", ["speichern", "ampeln", "klemmt", "startet"])
async def test_abbruch_unterwegs(hass, freezer, monkeypatch, alt, stelle) -> None:
    """Der alte Eintrag bleibt bis zuletzt, der nächste Versuch holt alles nach."""
    vorher = ampeln(hass)
    mit_absicht = OSError("mit Absicht")
    with monkeypatch.context() as m:
        if stelle == "speichern":
            speichern = umzug.Store.async_save

            async def kaputt(self, data) -> None:
                if self.key.startswith(DOMAIN):
                    raise mit_absicht
                await speichern(self, data)

            m.setattr(umzug.Store, "async_save", kaputt)
        elif stelle == "ampeln":
            umziehen, rest = er.EntityRegistry.async_update_entity_platform, [1, 2]

            def mittendrin(self, *a, **k):
                if not rest:
                    raise mit_absicht
                rest.pop()
                return umziehen(self, *a, **k)

            m.setattr(er.EntityRegistry, "async_update_entity_platform", mittendrin)
        elif stelle == "klemmt":

            async def nein(self, *_a, **_k) -> bool:
                return False

            m.setattr(type(hass.config_entries), "async_unload", nein)
        else:
            alt.mock_state(hass, ConfigEntryState.SETUP_IN_PROGRESS)
        neu = await hinzufuegen(hass)
        # Liegt es nur am Zeitpunkt, versucht es Home Assistant von selbst noch einmal
        von_selbst = stelle in ("klemmt", "startet")
        assert neu.state is (
            ConfigEntryState.SETUP_RETRY if von_selbst else ConfigEntryState.SETUP_ERROR
        )
        assert hass.config_entries.async_get_entry(alt.entry_id) is alt
        assert len(alt.subentries) == 2
    if stelle == "startet":
        alt.mock_state(hass, ConfigEntryState.LOADED)
    if von_selbst:
        await spaeter(hass, freezer, seconds=30)
        await hass.async_block_till_done(wait_background_tasks=True)
    else:
        await hass.config_entries.async_reload(neu.entry_id)
        await hass.async_block_till_done()
    freezer.tick(timedelta(seconds=1))
    await pruefen(hass, alt, neu, vorher)


@pytest.mark.parametrize("fremd", [True, False])
async def test_fremdes_ha_monitoring_bleibt(hass, fremd) -> None:
    """Es gibt eine andere Integration mit derselben Domain, die geht uns nichts an."""
    andere = MockConfigEntry(
        domain=ALT,
        options={"scan_interval": 180} if fremd else OPTIONEN,
        disabled_by=None if fremd else ConfigEntryDisabler.USER,
    )
    andere.add_to_hass(hass)
    neu = await hinzufuegen(hass)
    assert neu.state is ConfigEntryState.LOADED
    assert (dict(neu.data), neu.options["anlaufzeit"]) == ({}, 120)
    assert hass.config_entries.async_entries(ALT) == [andere]
