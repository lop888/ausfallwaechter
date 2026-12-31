"""Solange ein Profil angelernt wird, gibt es keine Ausfallmeldung."""

from __future__ import annotations

import pytest

from .test_erweitert import dienst
from .test_integration import (
    ampel,
    einrichten,
    gestartet,
    neustart,
    profil,
    setzen,
    spaeter,
)
from .test_nacht import haus, nacht  # noqa: F401

pytestmark = pytest.mark.anlernen


async def test_erst_nach_24_stunden(hass, freezer, hass_storage) -> None:
    entry = await einrichten(hass)
    await setzen(hass, "sensor.tot", "unavailable")
    await setzen(hass, "sensor.lebt", "1")
    await profil(hass, entry, ["sensor.tot", "sensor.lebt"])
    verlauf = entry.runtime_data.verlauf

    def achse():
        return verlauf.bericht()["zeitachse"]["ampeln"]["sensor.ampel_tot"]

    await spaeter(hass, freezer, hours=1)
    # Auch ein Aussetzer mittendrin zählt nicht als Ausfall
    await setzen(hass, "sensor.lebt", "unavailable")
    await spaeter(hass, freezer, hours=2)
    for name in ("tot", "lebt"):
        a = ampel(hass, name)
        assert (a.state, a.attributes["grund"]) == ("pause", "lernt")
        assert a.attributes["farbe"] == "blau"
    assert hass.states.get("binary_sensor.ampel_ausfall").state == "off"
    await setzen(hass, "sensor.lebt", "1")
    assert ampel(hass, "lebt").state == "ok"
    assert verlauf.bericht()["ampeln"] == []
    assert achse()["lernt"]

    # Ein Neustart beginnt nicht von vorn und meldet auch nichts früher
    await neustart(hass, entry, hass_storage)
    hass.states.async_set("sensor.tot", "unavailable")
    hass.states.async_set("sensor.lebt", "1")
    await gestartet(hass)
    await spaeter(hass, freezer, hours=20)
    assert ampel(hass, "tot").attributes["grund"] == "lernt"

    verlauf = entry.runtime_data.verlauf
    await spaeter(hass, freezer, hours=2)
    await spaeter(hass, freezer, seconds=10)
    assert ampel(hass, "tot").state == "ausfall"
    assert ampel(hass, "lebt").state == "ok"
    assert hass.states.get("binary_sensor.ampel_ausfall").state == "on"
    # In die Statistik kommt nur die Zeit nach dem Anlernen
    assert [a["name"] for a in verlauf.bericht()["ampeln"]] == ["tot"]
    assert not achse()["lernt"]
    assert sum(achse()["tage"].values()) <= 10
    await spaeter(hass, freezer, hours=1)
    assert sum(achse()["tage"].values()) == pytest.approx(3610, abs=1)


async def test_nur_beim_lernen_heisst_es_lernt_noch(hass, freezer) -> None:
    """Das Board zeigt „lernt noch“, solange die Prüfzeit da, aber leer ist."""
    entry = await einrichten(hass)
    await setzen(hass, "sensor.ram", "1")
    await profil(
        hass,
        entry,
        ["sensor.ram"],
        ["offline", "unveraendert"],
        {"zeit_automatisch": True},
    )
    await spaeter(hass, freezer, hours=23)
    assert ampel(hass, "ram").attributes["pruefzeit"] is None
    await spaeter(hass, freezer, hours=1)
    assert "pruefzeit" not in ampel(hass, "ram").attributes


async def test_manuell_meldet_sofort(hass, freezer) -> None:
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "unavailable")
    await profil(hass, entry, ["sensor.x"], modus="manuell")
    await spaeter(hass, freezer, minutes=10)
    assert ampel(hass, "x").state == "ausfall"


async def test_neu_anlernen_behaelt_alte_ausfaelle(hass, freezer) -> None:
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    sub = await profil(hass, entry, ["sensor.x"])
    for _ in range(2):
        await spaeter(hass, freezer, hours=25)
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=30)
    assert ampel(hass, "x").state == "ausfall"
    await setzen(hass, "sensor.x", "1")
    await dienst(hass, "neu_anlernen", "switch.ampel_profil_a")
    assert entry.runtime_data.lernen.lernt_noch(sub.subentry_id)
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=30)
    assert ampel(hass, "x").attributes["grund"] == "lernt"
    (a,) = entry.runtime_data.verlauf.bericht()["ampeln"]
    assert a["anzahl"] == 1


async def test_nachfrage_kommt_trotzdem(hass, freezer, haus) -> None:  # noqa: F811
    """Schon die erste Nacht führt zur Frage, aber ohne Rot."""
    await nacht(hass, freezer, "2030-12-27T16:00:00+01:00", "2030-12-28T08:45:00+01:00")
    assert haus.runtime_data.verlauf.bericht()["ampeln"] == []
    (frage,) = haus.runtime_data.nacht.nachfragen()
    assert frage["entity_id"] == "sensor.ampel_growatt"
