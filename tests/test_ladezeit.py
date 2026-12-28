"""Ladezeiten nach dem Start, Profilschalter und Board."""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

import pytest
from homeassistant.core import CoreState
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util

from custom_components.ausfallwaechter import ladezeit
from custom_components.ausfallwaechter.lauf import LAUF

from .test_integration import (
    ampel,
    dialog,
    einrichten,
    fremd,  # noqa: F401
    gestartet,
    neustart,
    profil,
    seite,
    setzen,
    spaeter,
)
from .test_quote import anlegen
from .test_uhr import stellen, verstellen
from .test_verlauf import takt


@pytest.fixture
def beginn(freezer, monkeypatch):
    """Der Prozess startet genau dann, wenn der Test neu startet."""
    monkeypatch.setattr(
        "custom_components.ausfallwaechter.waechter.prozessbeginn", dt_util.utcnow
    )


@pytest.mark.parametrize(
    ("rechner_laeuft", "alter"),
    [("2620.50", 120.5), ("2499.99", 0)],  # gerundet darf er nie später beginnen
)
def test_prozessbeginn(freezer, monkeypatch, rechner_laeuft, alter) -> None:
    """Der Prozess startete 2500 Sekunden nach dem Rechner."""
    # Der Name in Klammern darf selbst Klammern und Leerzeichen enthalten
    dateien = {
        "stat": f"17 (python3 (HA) x) S {'0 ' * 18}250000 0 0",
        "uptime": f"{rechner_laeuft} 9999.99",
    }
    monkeypatch.setattr(Path, "read_text", lambda pfad: dateien[pfad.name])
    # Gibt es unter Windows nicht
    monkeypatch.setattr(ladezeit.os, "sysconf", lambda _: 100, raising=False)
    assert ladezeit.prozessbeginn() == dt_util.utcnow() - timedelta(seconds=alter)


@pytest.mark.parametrize("inhalt", [None, "", "quatsch"])
def test_prozessbeginn_ohne_proc(freezer, monkeypatch, inhalt) -> None:
    """Ohne Linux oder mit unlesbaren Angaben zählt es ab jetzt."""

    def lesen(pfad: Path) -> str:
        if inhalt is None:
            raise FileNotFoundError(pfad)
        return inhalt

    monkeypatch.setattr(Path, "read_text", lesen)
    assert ladezeit.prozessbeginn() == dt_util.utcnow()


async def weg(hass, *ids):
    for e in ids:
        hass.states.async_set(e, "unavailable")
    await hass.async_block_till_done()


async def test_neustart_baum(hass, freezer, hass_storage, beginn, fremd) -> None:  # noqa: F811
    entry = await einrichten(hass)
    await setzen(hass, "sensor.y", "1", friendly_name="Y")
    await profil(hass, entry, ["sensor.dach_a", "sensor.dach_b", "sensor.y"])
    await profil(hass, entry, ["sensor.dach_c"], name="Nie", ladezeit=False)
    zeiten = entry.runtime_data.ladezeiten
    assert not zeiten.misst
    assert zeiten.verlauf == []

    await weg(hass, "sensor.dach_a", "sensor.dach_b", "sensor.dach_c", "sensor.y")
    await neustart(hass, entry, hass_storage)
    zeiten = entry.runtime_data.ladezeiten
    assert zeiten.misst
    await spaeter(hass, freezer, seconds=3)
    await setzen(hass, "sensor.dach_a", "1")
    await gestartet(hass)
    await spaeter(hass, freezer, seconds=4)
    await setzen(hass, "sensor.y", "1", friendly_name="Y")
    # Neuladen mitten in der Messung verliert nichts
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    zeiten = entry.runtime_data.ladezeiten
    assert zeiten.misst
    await spaeter(hass, freezer, seconds=13)
    await setzen(hass, "sensor.dach_a", "2")  # spätere Änderungen zählen nicht
    await setzen(hass, "sensor.dach_b", "1")
    assert not zeiten.misst

    (b,) = zeiten.verlauf
    assert (b["gestartet"], b["dauer"], b["offen"]) == (3.0, 20.0, 0)
    assert [z["dauer"] for z in b["integrationen"]] == [20.0, 7.0]
    dach = b["integrationen"][0]
    assert "Dach Süd" in dach["name"]
    assert [(w["name"], w["dauer"]) for w in dach["werte"]] == [
        ("Dach b", 20.0),
        ("Dach a", 3.0),
    ]
    assert [(w["name"], w["grund"]) for w in b["ausgenommen"]] == [
        ("Dach c", "nicht_bewertet")
    ]
    s = ampel(hass, "ladezeit")
    assert float(s.state) == 20
    assert s.attributes["langsamste_integration"] == dach["name"]
    json.dumps(b)


@pytest.mark.parametrize("danach", [4, 200], ids=["beim Anlaufen", "später"])
async def test_neustart_mit_altem_datum(
    hass, freezer, hass_storage, beginn, danach
) -> None:
    """Die Uhr wird erst gestellt, während noch gemessen wird."""
    entry = await anlegen(hass, freezer)
    await setzen(hass, "sensor.x", "unavailable")
    await neustart(hass, entry, hass_storage)
    stellen(freezer, entry, days=-300)
    await spaeter(hass, freezer, seconds=3)
    await gestartet(hass)
    await takt(hass, freezer, entry, seconds=danach)
    await verstellen(hass, freezer, entry, days=300, minutes=30)
    await takt(hass, freezer, entry, seconds=5)
    await setzen(hass, "sensor.x", "1")
    (messung,) = entry.runtime_data.ladezeiten.verlauf
    assert (messung["gestartet"], messung["dauer"]) == (3, 3 + danach + 5)


async def test_neustart_zeitfenster_und_grenze(
    hass, freezer, hass_storage, beginn
) -> None:
    await hass.config.async_set_time_zone("Europe/Berlin")
    freezer.move_to("2030-12-27 02:00:00+01:00")
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    await profil(
        hass,
        entry,
        ["sensor.pv"],
        ["offline", "zeitfenster"],
        {"zeit_von": "09:00:00", "zeit_bis": "16:00:00"},
        name="PV",
    )
    await profil(hass, entry, ["sensor.x", "sensor.tot"])
    await neustart(hass, entry, hass_storage)
    await gestartet(hass)
    zeiten = entry.runtime_data.ladezeiten
    await spaeter(hass, freezer, minutes=9, seconds=50)
    assert zeiten.misst
    await spaeter(hass, freezer, seconds=10)
    assert not zeiten.misst
    b = zeiten.verlauf[0]
    assert b["offen"] == 1
    assert b["integrationen"][0]["werte"][0]["entity_id"] == "sensor.tot"
    assert [w["grund"] for w in b["ausgenommen"]] == ["ausserhalb_zeitfenster"]


async def test_neustart_nur_zehn_starts(hass, freezer, hass_storage, beginn) -> None:
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    await profil(hass, entry, ["sensor.x"])
    for _ in range(12):
        await neustart(hass, entry, hass_storage)
        await gestartet(hass)
        await spaeter(hass, freezer, seconds=150)
    verlauf = entry.runtime_data.ladezeiten.verlauf
    assert len(verlauf) == ladezeit.AUFHEBEN
    assert verlauf == sorted(verlauf, key=lambda b: b["beginn"], reverse=True)


async def test_schalter(hass, freezer) -> None:
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "unavailable")
    await profil(hass, entry, ["sensor.x"])
    await spaeter(hass, freezer, minutes=6)
    assert ampel(hass, "x").state == "ausfall"

    async def schalte(was):
        await hass.services.async_call(
            "switch", was, {"entity_id": "switch.ampel_profil_a"}, blocking=True
        )
        await hass.async_block_till_done()

    await schalte("turn_off")
    a = ampel(hass, "x")
    assert (a.state, a.attributes["grund"]) == ("pause", "ausgeschaltet")
    assert hass.states.get("binary_sensor.ampel_ausfall").state == "off"
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("switch.ampel_profil_a").state == "off"
    assert ampel(hass, "x").state == "pause"
    await schalte("turn_on")
    assert ampel(hass, "x").state != "pause"


async def test_abfrage(hass, hass_ws_client) -> None:
    assert await async_setup_component(hass, "websocket_api", {})
    entry = await einrichten(hass)
    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": "ausfallwaechter/board"})
    antwort = await client.receive_json()
    ergebnis = antwort["result"]
    assert ergebnis["laufend"] is None
    assert ergebnis["verlauf"] == ergebnis["neue_geraete"] == []
    assert ergebnis["ausfaelle"]["ampeln"] == []
    await hass.config_entries.async_unload(entry.entry_id)
    await client.send_json_auto_id({"type": "ausfallwaechter/board"})
    assert not (await client.receive_json())["success"]


async def test_abfrage_namen(hass, hass_ws_client, monkeypatch) -> None:
    """Eine Zeile je Integration braucht deren Namen ohne den Titel des Eintrags."""

    def start(*domains: str | None) -> dict:
        return {"integrationen": [{"domain": d} for d in domains]}

    assert await async_setup_component(hass, "websocket_api", {})
    entry = await einrichten(hass)
    zeiten = entry.runtime_data.ladezeiten
    monkeypatch.setattr(zeiten, "verlauf", [start("sun", None), start("ausgebaut")])
    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": "ausfallwaechter/board"})
    namen = (await client.receive_json())["result"]["namen"]
    assert namen == {"sun": "Sun", "ausgebaut": "ausgebaut"}
    # Die laufende Messung steht noch nicht im Verlauf
    monkeypatch.setattr(ladezeit.Ladezeiten, "misst", True)
    monkeypatch.setattr(zeiten, "bericht", lambda: start("person"))
    await client.send_json_auto_id({"type": "ausfallwaechter/board"})
    ergebnis = (await client.receive_json())["result"]
    assert ergebnis["laufend"] == start("person")
    assert ergebnis["namen"] == namen | {"person": "Person"}


async def test_board(hass, hass_client) -> None:
    assert await async_setup_component(hass, "frontend", {})
    entry = await einrichten(hass)
    panels = hass.data["frontend_panels"]
    assert "ausfallwaechter" in panels
    antwort = await (await hass_client()).get(
        "/ausfallwaechter_static/ausfallwaechter-board.js"
    )
    assert "ausfallwaechter-board" in await antwort.text()

    async def board(wahl):
        f = await hass.config_entries.options.async_init(entry.entry_id)
        await hass.config_entries.options.async_configure(
            f["flow_id"], {"anlaufzeit": 60, "board": wahl}
        )
        await hass.async_block_till_done()

    for wahl, da in (("karte", False), ("seite", True), ("aus", False)):
        await board(wahl)
        assert ("ausfallwaechter" in panels) is da
    await board("seite")
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert "ausfallwaechter" not in panels


async def test_neustart_im_laufenden_betrieb_eingerichtet(hass) -> None:
    """Ohne miterlebten Start gibt es nichts zu messen."""
    hass.set_state(CoreState.running)
    entry = await einrichten(hass)
    assert hass.data[LAUF].beginn is None
    f = await dialog(hass, entry, seite(["sensor.x"]))
    assert f["type"] == "create_entry"
    assert ampel(hass, "ladezeit").state == "unknown"
    assert er.async_get(hass).async_get("switch.ampel_profil_a")
