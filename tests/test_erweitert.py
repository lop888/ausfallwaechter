"""Folgeausfälle, Verlauf, „Weiß ich schon“, neue Geräte und Neuladen von Hand."""

from __future__ import annotations

from datetime import timedelta

import pytest
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util

from .test_integration import (
    ampel,
    dialog,
    einrichten,
    fremd,  # noqa: F401
    gestaffelt,
    gestartet,
    integration_waehlen,
    neustart,
    profil,
    seite,
    setzen,
    shellys,  # noqa: F401
    spaeter,
)


async def dienst(hass, name, ziel, **daten):
    await hass.services.async_call(
        "ausfallwaechter", name, {"entity_id": ziel, **daten}, blocking=True
    )
    await hass.async_block_till_done()


def key(entry, name):
    return next(a.key for a in entry.runtime_data.ampeln.values() if a.name == name)


@pytest.fixture
async def netz(hass):
    """Shelly hängt am Accesspoint, der am Switch."""
    entry = await einrichten(hass)
    for n in ("switch", "ap", "shelly"):
        await setzen(hass, f"sensor.{n}", "1")
    await profil(hass, entry, ["sensor.switch"], name="Netz")
    await profil(
        hass, entry, ["sensor.ap"], name="WLAN", haengt_ab_von=[key(entry, "switch")]
    )
    await profil(
        hass, entry, ["sensor.shelly"], name="Shelly", haengt_ab_von=[key(entry, "ap")]
    )
    return entry


async def test_folge(hass, freezer, netz) -> None:
    for n in ("shelly", "ap", "switch"):
        await setzen(hass, f"sensor.{n}", "unavailable")
    assert ampel(hass, "switch").state == "gestoert"
    for n in ("ap", "shelly"):
        a = ampel(hass, n)
        assert (a.state, a.attributes["grund"]) == ("pause", "folge")
        assert a.attributes["ursache"] == "switch"
        assert "switch" in a.attributes["meldung"]
    await spaeter(hass, freezer, minutes=30)
    assert ampel(hass, "switch").state == "ausfall"
    assert ampel(hass, "shelly").attributes["grund"] == "folge"
    assert ampel(hass, "gesamt").attributes["ausfall"] == 1

    # Switch wieder da: Die anderen bekommen ihre volle Meldezeit zum Verbinden
    await setzen(hass, "sensor.switch", "1")
    for n in ("ap", "shelly"):
        assert ampel(hass, n).attributes["grund"] in ("offline", "folge")
    await setzen(hass, "sensor.ap", "1")
    assert ampel(hass, "shelly").state == "gestoert"
    await spaeter(hass, freezer, minutes=4)
    assert ampel(hass, "shelly").state == "gestoert"
    await spaeter(hass, freezer, minutes=1)
    assert ampel(hass, "shelly").state == "ausfall"
    # Nur eigene Ausfälle stehen im Verlauf
    bericht = netz.runtime_data.verlauf.bericht()
    assert {a["name"]: a["anzahl"] for a in bericht["ampeln"]} == {
        "switch": 1,
        "shelly": 1,
    }


async def test_ohne_ursache_wird_gemeldet(hass, freezer, netz) -> None:
    await setzen(hass, "sensor.shelly", "unavailable")
    await spaeter(hass, freezer, minutes=5)
    assert ampel(hass, "shelly").state == "ausfall"
    # Fällt danach auch der Switch aus, ist er die Hauptsache
    await setzen(hass, "sensor.switch", "unavailable")
    assert ampel(hass, "shelly").state == "ausfall"  # der AP lebt ja noch
    await setzen(hass, "sensor.ap", "unavailable")
    assert ampel(hass, "shelly").state == "ausfall"  # vielleicht wackelt er nur
    await spaeter(hass, freezer, minutes=5)
    assert ampel(hass, "shelly").attributes["ursache"] == "switch"


async def test_kein_kreis(hass, netz) -> None:
    subs = {s.title: s for s in netz.subentries.values()}
    with pytest.raises(Exception, match=r"mehr|haengt_ab_von|value"):
        await dialog(
            hass,
            netz,
            seite(["sensor.switch"], name="Netz", haengt_ab_von=[key(netz, "shelly")]),
            sub_id=subs["Netz"].subentry_id,
        )


async def test_kreis_im_speicher_schadet_nicht(hass, freezer, netz) -> None:
    subs = {s.title: s for s in netz.subentries.values()}
    hass.config_entries.async_update_subentry(
        netz,
        subs["Netz"],
        data={**subs["Netz"].data, "haengt_ab_von": [key(netz, "shelly")]},
    )
    await hass.async_block_till_done()
    for n in ("shelly", "ap", "switch"):
        await setzen(hass, f"sensor.{n}", "unavailable")
    await spaeter(hass, freezer, minutes=6)
    assert ampel(hass, "gesamt").state == "ausfall"


async def test_ursache_geloescht(hass, freezer, netz) -> None:
    subs = {s.title: s for s in netz.subentries.values()}
    hass.config_entries.async_remove_subentry(netz, subs["WLAN"].subentry_id)
    await hass.async_block_till_done()
    await setzen(hass, "sensor.shelly", "unavailable")
    await spaeter(hass, freezer, minutes=5)
    assert ampel(hass, "shelly").state == "ausfall"
    f = await dialog(
        hass,
        netz,
        seite(["sensor.shelly"], name="Shelly"),
        sub_id=subs["Shelly"].subentry_id,
    )
    assert f["reason"] == "reconfigure_successful"


# --- Verlauf --------------------------------------------------------------------


async def test_verlauf(hass, freezer, hass_storage) -> None:
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    await profil(hass, entry, ["sensor.x"])
    for _ in range(3):
        await setzen(hass, "sensor.x", "unavailable")
        await spaeter(hass, freezer, minutes=10)
        await setzen(hass, "sensor.x", "1")
        await spaeter(hass, freezer, hours=1)
    # Kurze Aussetzer sind kein Ausfall
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=2)
    await setzen(hass, "sensor.x", "1")
    bericht = entry.runtime_data.verlauf.bericht()
    (a,) = bericht["ampeln"]
    assert (a["anzahl"], a["dauer"], a["laeuft"]) == (3, 1800, False)
    achse = bericht["zeitachse"]["ampeln"]["sensor.ampel_x"]
    assert sum(achse["tage"].values()) == 1800
    assert set(achse["tage"]) <= {28, 29}  # heute, über Mitternacht auch gestern
    assert 0 < achse["quote"] < 1

    # Ein laufender Ausfall geht über den Neustart weiter und zählt einmal
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=10)
    await neustart(hass, entry, hass_storage)
    hass.states.async_set("sensor.x", "unavailable")
    await gestartet(hass)
    await spaeter(hass, freezer, minutes=10)
    (a,) = entry.runtime_data.verlauf.bericht()["ampeln"]
    assert (a["anzahl"], a["laeuft"]) == (4, True)
    await setzen(hass, "sensor.x", "1")
    (a,) = entry.runtime_data.verlauf.bericht()["ampeln"]
    assert (a["anzahl"], a["dauer"], a["laeuft"]) == (4, 1800 + 1200, False)

    await spaeter(hass, freezer, days=31)
    await spaeter(hass, freezer, hours=1)
    bericht = entry.runtime_data.verlauf.bericht()
    assert bericht["ampeln"] == []
    assert bericht["zeitachse"]["ampeln"]["sensor.ampel_x"]["tage"] == {}
    assert bericht["zeitachse"]["ampeln"]["sensor.ampel_x"]["quote"] == 1


# --- „Weiß ich schon“ --------------------------------------------------------------


async def test_bestaetigen(hass, freezer) -> None:
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    await profil(hass, entry, ["sensor.x"])
    with pytest.raises(ServiceValidationError):
        await dienst(hass, "bestaetigen", "sensor.ampel_x")
    with pytest.raises(ServiceValidationError):
        await dienst(hass, "bestaetigen", "sensor.ampel_gesamt")
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=6)
    await dienst(hass, "bestaetigen", "sensor.ampel_x", dauer={"hours": 8})
    a = ampel(hass, "x")
    assert (a.state, a.attributes["farbe"]) == ("pause", "blau")
    assert a.attributes["grund"] == "bekannt"
    assert a.attributes["bekannt_bis"] == dt_util.utcnow() + timedelta(hours=8)
    assert hass.states.get("binary_sensor.ampel_ausfall").state == "off"
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert ampel(hass, "x").attributes["grund"] == "bekannt"
    await spaeter(hass, freezer, hours=8)
    assert ampel(hass, "x").state == "ausfall"

    # Ohne Dauer gilt es, bis alles wieder läuft; der nächste Ausfall zählt neu
    await dienst(hass, "bestaetigen", "sensor.ampel_x")
    await spaeter(hass, freezer, days=20)
    assert ampel(hass, "x").attributes["grund"] == "bekannt"
    await setzen(hass, "sensor.x", "1")
    assert ampel(hass, "x").state == "ok"
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=6)
    assert ampel(hass, "x").state == "ausfall"
    await dienst(hass, "bestaetigen", "sensor.ampel_x")
    await dienst(hass, "wieder_melden", "sensor.ampel_x")
    assert ampel(hass, "x").state == "ausfall"


async def test_bestaetigte_ursache_bleibt_ursache(hass, freezer, netz) -> None:
    for n in ("switch", "ap"):
        await setzen(hass, f"sensor.{n}", "unavailable")
    await spaeter(hass, freezer, minutes=6)
    await dienst(hass, "bestaetigen", "sensor.ampel_switch")
    assert ampel(hass, "ap").attributes["grund"] == "folge"
    assert ampel(hass, "gesamt").state == "ok"


# --- Neue Geräte -----------------------------------------------------------------


async def test_neue_geraete(hass, shellys, hass_ws_client) -> None:  # noqa: F811
    entry = await einrichten(hass)
    f, _, vorschlag = await integration_waehlen(
        hass, entry, ["Shelly: Haus 1"], "geraet"
    )
    # 1b bewusst abgewählt: gilt als bekannt, nicht als neu
    vorschlag["entitaeten"] = ["sensor.dose_1a_leistung"]
    await hass.config_entries.subentries.async_configure(
        f["flow_id"], gestaffelt(vorschlag)
    )
    await hass.async_block_till_done()
    waechter = entry.runtime_data
    assert waechter.geraete.neue_geraete() == []

    quelle = hass.config_entries.async_entries("shelly")[0]
    for n in ("neu", "egal"):
        geraet = dr.async_get(hass).async_get_or_create(
            config_entry_id=quelle.entry_id, identifiers={("shelly", n)}, name=n
        )
        er.async_get(hass).async_get_or_create(
            "sensor",
            "shelly",
            n,
            config_entry=quelle,
            device_id=geraet.id,
            suggested_object_id=n,
        )
        hass.states.async_set(f"sensor.{n}", "1")
    await hass.async_block_till_done()
    client = await hass_ws_client(hass)

    async def frage(**daten):
        await client.send_json_auto_id(daten)
        antwort = await client.receive_json()
        await hass.async_block_till_done()
        return antwort

    neue = (await frage(type="ausfallwaechter/board"))["result"]["neue_geraete"]
    ids = {g["name"]: g["geraet"] for g in neue}
    assert set(ids) == {"neu", "egal"}
    assert (
        await frage(type="ausfallwaechter/geraet", geraet=ids["neu"], aufnehmen=True)
    )["success"]
    assert (
        await frage(type="ausfallwaechter/geraet", geraet=ids["egal"], aufnehmen=False)
    )["success"]
    assert not (
        await frage(type="ausfallwaechter/geraet", geraet="gibtsnicht", aufnehmen=True)
    )["success"]
    assert entry.runtime_data.geraete.neue_geraete() == []
    assert ampel(hass, "neu").state == "ok"
    assert ampel(hass, "egal") is None
    # Bleibt auch nach dem Neuladen erledigt
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.runtime_data.geraete.neue_geraete() == []


async def test_ohne_profil(hass, shellys, hass_ws_client) -> None:  # noqa: F811
    entry = await einrichten(hass)
    client = await hass_ws_client(hass)

    async def frage(**daten):
        await client.send_json_auto_id(daten)
        antwort = await client.receive_json()
        await hass.async_block_till_done()
        return antwort["result"]

    async def offen():
        return (await frage(type="ausfallwaechter/board"))["ohne_profil"]

    shelly = {"domain": "shelly", "name": "Shelly", "geraete": 4, "ausgeblendet": False}
    assert await offen() == [shelly]
    await frage(type="ausfallwaechter/integration", domain="shelly", ausblenden=True)
    assert await offen() == [{**shelly, "ausgeblendet": True}]
    await frage(type="ausfallwaechter/integration", domain="shelly", ausblenden=False)

    # Mit Haus 1 im Profil fehlen nur noch die zwei Geräte aus Haus 2
    f, _, vorschlag = await integration_waehlen(
        hass, entry, ["Shelly: Haus 1"], "geraet"
    )
    await hass.config_entries.subentries.async_configure(
        f["flow_id"], gestaffelt(vorschlag)
    )
    await hass.async_block_till_done()
    assert await offen() == [{**shelly, "geraete": 2}]


# --- Neuladen von Hand -------------------------------------------------------------


async def test_neu_laden(hass, fremd) -> None:  # noqa: F811
    assert await async_setup_component(hass, "sun", {})
    await hass.async_block_till_done()
    entry = await einrichten(hass)
    await profil(hass, entry, ["sensor.dach_a"])
    vorher = fremd.modified_at, fremd.state
    await dienst(hass, "integration_neu_laden", "sensor.ampel_dach_a")
    assert fremd.state.value == "loaded", vorher
    await setzen(hass, "sensor.ohne", "1")
    await profil(hass, entry, ["sensor.ohne"], name="Ohne")
    with pytest.raises(ServiceValidationError):
        await dienst(hass, "integration_neu_laden", "sensor.ampel_ohne")
    for sonne in hass.config_entries.async_entries("sun"):
        await hass.config_entries.async_unload(sonne.entry_id)


async def test_nicht_entladbare_bleiben_verschont(hass, fremd, monkeypatch) -> None:  # noqa: F811
    assert await async_setup_component(hass, "sun", {})
    await hass.async_block_till_done()
    entry = await einrichten(hass)
    await profil(hass, entry, ["sensor.dach_a"])
    if fremd.state.value != "loaded":
        await hass.config_entries.async_setup(fremd.entry_id)
    object.__setattr__(fremd, "supports_unload", False)
    with pytest.raises(ServiceValidationError):
        await dienst(hass, "integration_neu_laden", "sensor.ampel_dach_a")
    object.__setattr__(fremd, "supports_unload", True)
    for sonne in hass.config_entries.async_entries("sun"):
        await hass.config_entries.async_unload(sonne.entry_id)
