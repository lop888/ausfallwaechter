"""Die Quote der Zeitachse: Anteil ohne Ausfall an der wirklich überwachten Zeit."""

from __future__ import annotations

from copy import deepcopy
from datetime import UTC, datetime, timedelta

import pytest
from homeassistant.config_entries import ConfigEntryDisabler
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import CoreState
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from custom_components.ausfallwaechter.lauf import LAUF
from custom_components.ausfallwaechter.verlauf import _je_tag, _quote, _vereint

from .test_erweitert import dienst, key, netz  # noqa: F401
from .test_integration import (
    ampel,
    einrichten,
    fremd,  # noqa: F401
    gestartet,
    neustart,
    profil,
    setzen,
    spaeter,
)
from .test_nacht import bis, haus  # noqa: F401
from .test_verlauf import gezaehlt, neu_laden, schalten

MITTAG = "2030-01-01 12:00:00+01:00"
HEUTE = 29


def test_rechnung() -> None:
    """Überschneidungen zählen einmal, Verdrehtes und alles außerhalb gar nicht."""
    tage = [datetime(2030, 1, tag, tzinfo=UTC) for tag in (1, 2, 3)]

    def stunden(*paare):
        return [tuple(tage[0] + timedelta(hours=h) for h in paar) for paar in paare]

    durcheinander = stunden((5, 9), (1, 3), (3, 4), (6, 7), (12, 11))
    assert _vereint(durcheinander) == stunden((1, 4), (5, 9))
    je_tag = _je_tag(stunden((-5, 1), (20, 30), (47, 90)), tage)
    assert je_tag == [timedelta(hours=5), timedelta(hours=7)]
    # 48 Stunden, davon 21 nicht überwacht; vom Ausfall fallen drei in die Pause
    a = _quote(stunden((0, 6)), stunden((3, 24)), tage)
    assert a == {"quote": 24 / 27, "ueberwacht": 27 * 3600, "ohne": []}
    a = _quote(stunden((0, 6)), stunden((-9, 24)), tage)
    assert a == {"quote": 1, "ueberwacht": 24 * 3600, "ohne": [0]}


def achse(entry, name="x"):
    ampeln = entry.runtime_data.verlauf.bericht()["zeitachse"]["ampeln"].values()
    return next(a for a in ampeln if a["name"] == name)


def pruefen(entry, ok, rot, name="x") -> None:
    """Minuten in Ordnung und im Ausfall; alles andere zählt nicht."""
    a = achse(entry, name)
    assert a["ueberwacht"] == (ok + rot) * 60
    assert a["quote"] == pytest.approx(ok / (ok + rot))


async def anlegen(hass, freezer, **mehr):
    await hass.config.async_set_time_zone("Europe/Berlin")
    freezer.move_to(MITTAG)
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    await profil(hass, entry, ["sensor.x"], modus="manuell", **mehr)
    return entry


async def ausfall(hass, freezer, minuten, name="x") -> None:
    await setzen(hass, f"sensor.{name}", "unavailable")
    await spaeter(hass, freezer, minutes=minuten)
    assert ampel(hass, name).state == "ausfall"
    await setzen(hass, f"sensor.{name}", "1")


# --- Was nicht als überwacht zählt ----------------------------------------------------


async def test_ohne_pause(hass, freezer) -> None:
    entry = await anlegen(hass, freezer)
    await spaeter(hass, freezer, minutes=45)
    pruefen(entry, 45, 0)
    assert achse(entry)["quote"] == 1
    await ausfall(hass, freezer, 15)
    pruefen(entry, 45, 15)


async def test_ohne_ueberwachte_zeit_keine_quote(hass, freezer) -> None:
    """Fehlende Überwachung ist kein Nachweis für Verfügbarkeit."""
    entry = await anlegen(hass, freezer)
    await schalten(hass, "profil_a", "off")
    for _ in range(3):
        await spaeter(hass, freezer, hours=20)
        a = achse(entry)
        assert (a["quote"], a["ueberwacht"]) == (None, 0)
        assert a["ohne"] == list(range(30))
    await schalten(hass, "profil_a", "on")
    await spaeter(hass, freezer, minutes=1)
    assert achse(entry)["quote"] == 1
    assert HEUTE not in achse(entry)["ohne"]


@pytest.mark.parametrize("laden", [False, True], ids=["durchgehend", "neu_laden"])
async def test_ausgeschaltet(hass, freezer, laden) -> None:
    entry = await anlegen(hass, freezer)
    await spaeter(hass, freezer, minutes=20)
    await schalten(hass, "profil_a", "off")
    for _ in range(2):
        await spaeter(hass, freezer, minutes=60)
        if laden:
            await neu_laden(hass, entry)
        pruefen(entry, 20, 0)
    await schalten(hass, "profil_a", "on")
    await ausfall(hass, freezer, 10)
    pruefen(entry, 20, 10)


async def test_folge(hass, freezer, netz) -> None:  # noqa: F811
    """Ob der Accesspoint ohne Switch liefe, weiß niemand."""
    null = dt_util.utcnow()
    await spaeter(hass, freezer, minutes=30)
    await setzen(hass, "sensor.switch", "unavailable")
    await setzen(hass, "sensor.ap", "unavailable")
    await spaeter(hass, freezer, minutes=60)
    await setzen(hass, "sensor.switch", "1")
    await spaeter(hass, freezer, minutes=10)
    await setzen(hass, "sensor.ap", "1")
    assert gezaehlt(netz, "ap", null) == [(90, 100)]
    pruefen(netz, 30, 10, "ap")
    pruefen(netz, 40, 60, "switch")
    # Lebt er trotz des Ausfalls, ist auch das beobachtet
    pruefen(netz, 100, 0, "shelly")


async def test_ohne_wert(hass, freezer) -> None:
    """Geprüft wird hier nur auf „offline“, „unbekannt“ sagt also nichts."""
    await hass.config.async_set_time_zone("Europe/Berlin")
    freezer.move_to(MITTAG)
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    sub = await profil(hass, entry, ["sensor.x"], ["offline"], modus="manuell")
    await spaeter(hass, freezer, minutes=10)
    null = dt_util.utcnow()
    await setzen(hass, "sensor.x", "unknown")
    await spaeter(hass, freezer, hours=5)
    assert ampel(hass, "x").attributes["grund"] == "kein_wert"
    pruefen(entry, 10, 0)
    # Wird es ab jetzt geprüft, ist es sofort rot, zählt aber nicht rückwirkend
    neu = {**sub.data, "pruefungen": ["offline", "unbekannt"]}
    hass.config_entries.async_update_subentry(entry, sub, data=neu)
    await hass.async_block_till_done()
    assert ampel(hass, "x").state == "ausfall"
    assert ampel(hass, "x").attributes["seit"] == null
    await spaeter(hass, freezer, minutes=10)
    assert gezaehlt(entry, "x", null) == [(300, 310)]
    pruefen(entry, 10, 10)


async def test_deaktiviert(hass, freezer, fremd) -> None:  # noqa: F811
    entry = await einrichten(hass)
    await profil(hass, entry, ["sensor.dach_a"])
    name = next(iter(entry.runtime_data.ampeln.values())).name
    await spaeter(hass, freezer, minutes=10)
    for wer in (er.RegistryEntryDisabler.USER, None):
        er.async_get(hass).async_update_entity("sensor.dach_a", disabled_by=wer)
        await hass.async_block_till_done()
        await spaeter(hass, freezer, minutes=30)
    pruefen(entry, 40, 0, name)


async def test_zeitfenster(hass, freezer) -> None:
    await hass.config.async_set_time_zone("Europe/Berlin")
    freezer.move_to("2030-01-01 06:00:00+01:00")
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    zeiten = {"zeit_von": "09:00:00", "zeit_bis": "16:00:00"}
    pruefungen = ["offline", "zeitfenster"]
    await profil(hass, entry, ["sensor.x"], pruefungen, zeiten, modus="manuell")
    assert achse(entry)["quote"] is None
    for tag in range(1, 4):
        # Genau ab neun, auch wenn die erste Prüfung danach auf sich warten lässt
        await spaeter(hass, freezer, hours=3, minutes=20)
        pruefen(entry, (tag - 1) * 360 + 20, (tag - 1) * 60)
        await spaeter(hass, freezer, minutes=40)
        await ausfall(hass, freezer, 60)
        await spaeter(hass, freezer, hours=5)
        await spaeter(hass, freezer, hours=14)
        pruefen(entry, tag * 360, tag * 60)


async def test_ausfall_beginnt_mit_dem_zeitfenster(hass, freezer) -> None:
    await hass.config.async_set_time_zone("Europe/Berlin")
    freezer.move_to("2030-01-01 06:00:00+01:00")
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "unavailable")
    zeiten = {"zeit_von": "09:00:00", "zeit_bis": "16:00:00"}
    pruefungen = ["offline", "zeitfenster"]
    await profil(hass, entry, ["sensor.x"], pruefungen, zeiten, modus="manuell")
    null = dt_util.utcnow()
    await spaeter(hass, freezer, hours=3, minutes=20)
    assert gezaehlt(entry, "x", null) == [(180, 200)]
    pruefen(entry, 0, 20)


async def test_nachts(hass, freezer, haus) -> None:  # noqa: F811
    """Weg sein darf er nur in der Nacht; was davor und danach war, zählt."""
    await dienst(hass, "nachts_offline", "sensor.ampel_growatt", normal=True)
    await bis(hass, freezer, "2030-12-27T17:00:00+01:00")
    vorher = achse(haus, "growatt")["ueberwacht"]
    assert vorher == 5 * 3600
    await setzen(hass, "sensor.growatt", "unavailable")
    await bis(hass, freezer, "2030-12-28T06:00:00+01:00")
    assert ampel(hass, "growatt").attributes["grund"] == "geplant_offline"
    assert achse(haus, "growatt")["ueberwacht"] == vorher
    await setzen(hass, "sensor.growatt", "5")
    await bis(hass, freezer, "2030-12-28T11:00:00+01:00")
    a = achse(haus, "growatt")
    assert (a["ueberwacht"], a["quote"]) == (vorher + 5 * 3600, 1)


# --- Anlernen -------------------------------------------------------------------------


@pytest.mark.anlernen
async def test_anlernen(hass, freezer) -> None:
    """Auch das zweite zählt nicht mit, und jedes endet auf die Sekunde genau."""
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    await profil(hass, entry, ["sensor.x"], aussetzer_lernen=True)
    await spaeter(hass, freezer, hours=12)
    assert achse(entry)["quote"] is None
    await spaeter(hass, freezer, hours=12)
    await spaeter(hass, freezer, minutes=90)
    pruefen(entry, 90, 0)
    await dienst(hass, "neu_anlernen", "switch.ampel_profil_a")
    await spaeter(hass, freezer, hours=24)
    pruefen(entry, 90, 0)
    await spaeter(hass, freezer, minutes=20)
    await ausfall(hass, freezer, 10)
    pruefen(entry, 110, 10)


@pytest.mark.anlernen
async def test_anlernen_waehrend_ausgeschaltet(hass, freezer) -> None:
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    await profil(hass, entry, ["sensor.x"], aussetzer_lernen=True)
    await spaeter(hass, freezer, hours=20)
    await schalten(hass, "profil_a", "off")
    await spaeter(hass, freezer, hours=4)  # angelernt ist es damit
    await spaeter(hass, freezer, hours=4)
    assert achse(entry)["quote"] is None
    await schalten(hass, "profil_a", "on")
    await spaeter(hass, freezer, minutes=30)
    pruefen(entry, 30, 0)


# --- Home Assistant oder die Integration läuft nicht ----------------------------------


async def test_neustart(hass, freezer, hass_storage) -> None:
    """Vom Beenden bis zum Ende der Anlaufzeit passt niemand auf."""
    entry = await anlegen(hass, freezer)
    await spaeter(hass, freezer, minutes=30)
    await neustart(hass, entry, hass_storage)
    ende = dt_util.utcnow().isoformat()
    datei = f"ausfallwaechter.{entry.entry_id}.verlauf"
    assert hass_storage[datei]["data"]["zuletzt"] == ende
    await spaeter(hass, freezer, hours=3)
    pruefen(entry, 30, 0)
    await gestartet(hass)
    await spaeter(hass, freezer, minutes=2)
    pruefen(entry, 30, 0)
    await spaeter(hass, freezer, minutes=30)
    pruefen(entry, 60, 0)


async def test_ausfall_ueber_den_neustart(hass, freezer, hass_storage) -> None:
    """In der Liste zählt er durch, in der Quote nur, was davon beobachtet ist."""
    entry = await anlegen(hass, freezer)
    null = dt_util.utcnow()
    await spaeter(hass, freezer, minutes=20)
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=10)
    await neustart(hass, entry, hass_storage)
    await gestartet(hass)
    await spaeter(hass, freezer, minutes=2)
    await spaeter(hass, freezer, minutes=10)
    assert gezaehlt(entry, "x", null) == [(20, 42)]
    pruefen(entry, 20, 20)


async def absturz(hass, freezer, entry, hass_storage, **dauer) -> None:
    """Ohne Vorwarnung weg: Es bleibt nur, was schon gespeichert war."""
    unsere = f"ausfallwaechter.{entry.entry_id}"
    namen = [n for n in hass_storage if n.startswith(unsere)]
    stand = {n: deepcopy(hass_storage[n]["data"]) for n in namen}
    assert await hass.config_entries.async_unload(entry.entry_id)
    for n, daten in stand.items():
        hass_storage[n]["data"] = daten
    del hass.data[LAUF]
    hass.set_state(CoreState.not_running)
    freezer.tick(timedelta(**dauer))
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await gestartet(hass)
    await spaeter(hass, freezer, minutes=2)


async def test_absturz(hass, freezer, hass_storage) -> None:
    """Bis wann überwacht wurde, ist dann auf eine Viertelstunde genau bekannt."""
    entry = await anlegen(hass, freezer)
    for _ in range(100):
        await spaeter(hass, freezer, minutes=1)
    await absturz(hass, freezer, entry, hass_storage, hours=8)
    vorher = achse(entry)["ueberwacht"]
    assert 84 * 60 <= vorher <= 100 * 60
    await spaeter(hass, freezer, minutes=30)
    assert achse(entry)["ueberwacht"] == vorher + 30 * 60


async def test_integration_deaktiviert(hass, freezer) -> None:
    entry = await anlegen(hass, freezer)
    await spaeter(hass, freezer, minutes=30)
    await hass.config_entries.async_set_disabled_by(
        entry.entry_id, ConfigEntryDisabler.USER
    )
    freezer.tick(timedelta(hours=5))
    await hass.config_entries.async_set_disabled_by(entry.entry_id, None)
    await hass.async_block_till_done()
    await spaeter(hass, freezer, minutes=10)
    pruefen(entry, 40, 0)


async def test_neu_laden_ist_keine_luecke(hass, freezer) -> None:
    entry = await anlegen(hass, freezer)
    for _ in range(5):
        await spaeter(hass, freezer, minutes=10)
        freezer.tick(timedelta(seconds=9))  # kurz vor dem nächsten Takt
        await neu_laden(hass, entry)
    a = achse(entry)
    assert (a["ueberwacht"], a["quote"]) == (5 * 609, 1)
    assert entry.runtime_data.verlauf._luecken == []


async def test_ende_waehrend_neustart(hass, freezer, hass_storage) -> None:
    """Wieder aus, noch bevor die Anlaufzeit vorbei war: Es bleibt eine Lücke."""
    entry = await anlegen(hass, freezer)
    await spaeter(hass, freezer, minutes=30)
    for _ in range(3):
        await neustart(hass, entry, hass_storage)
        await gestartet(hass)
        await spaeter(hass, freezer, minutes=1)
    await spaeter(hass, freezer, minutes=1)
    await spaeter(hass, freezer, minutes=30)
    pruefen(entry, 60, 0)
    assert len(entry.runtime_data.verlauf._luecken) == 1


# --- Die Tage der Zeitachse -----------------------------------------------------------


async def test_tage_ohne_ueberwachung(hass, freezer) -> None:
    """Drei ganze Tage aus: Die sind nicht „kein Ausfall“, sondern unbekannt."""
    entry = await anlegen(hass, freezer)
    await spaeter(hass, freezer, days=5)
    await schalten(hass, "profil_a", "off")
    await spaeter(hass, freezer, days=4)
    await schalten(hass, "profil_a", "on")
    await spaeter(hass, freezer, days=2)
    a = achse(entry)
    # Heute ist der 12.01., am 6. und 10. wurde wenigstens den halben Tag überwacht
    assert a["ohne"] == [*range(18), 24, 25, 26]
    assert (a["ueberwacht"], a["quote"]) == (7 * 86400, 1)


async def test_pause_reicht_ueber_den_rand(hass, freezer) -> None:
    """Vom ersten gezeigten Tag zählt nur, was nach Mitternacht überwacht wurde."""
    entry = await anlegen(hass, freezer)
    await schalten(hass, "profil_a", "off")
    await spaeter(hass, freezer, hours=18)  # am 2. um 6 Uhr
    await schalten(hass, "profil_a", "on")
    await spaeter(hass, freezer, days=28, hours=18)
    assert dt_util.now().isoformat() == "2030-01-31T00:00:00+01:00"
    a = achse(entry)
    assert a["ueberwacht"] == 29 * 86400 - 6 * 3600
    assert a["ohne"] == [HEUTE]  # der Tag hat eben erst begonnen
    await spaeter(hass, freezer, days=1)
    assert achse(entry)["ueberwacht"] == 29 * 86400


@pytest.mark.parametrize(
    ("beginn", "tage"),
    [("2030-03-30 12:00:00+01:00", 23), ("2030-10-26 12:00:00+02:00", 25)],
)
async def test_zeitumstellung(hass, freezer, beginn, tage) -> None:
    await hass.config.async_set_time_zone("Europe/Berlin")
    freezer.move_to(beginn)
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    await profil(hass, entry, ["sensor.x"], modus="manuell")
    await schalten(hass, "profil_a", "off")
    await spaeter(hass, freezer, hours=12)
    await schalten(hass, "profil_a", "on")
    await spaeter(hass, freezer, hours=tage)
    assert dt_util.now().hour == 0
    a = achse(entry)
    assert (a["ueberwacht"], a["quote"]) == (tage * 3600, 1)
    assert a["ohne"] == [*range(28), HEUTE]


# --- Speicher -------------------------------------------------------------------------


async def test_daten_aus_0_6_4(hass, freezer, hass_storage) -> None:
    """Von Pausen ist dort nichts bekannt, außer welcher Ausfall ins Anlernen fiel."""
    entry = await anlegen(hass, freezer)
    await spaeter(hass, freezer, hours=10)
    (ziel,) = entry.runtime_data.ampeln
    assert await hass.config_entries.async_unload(entry.entry_id)
    datei = hass_storage[f"ausfallwaechter.{entry.entry_id}.verlauf"]["data"]

    def eintrag(von, ende, **mehr) -> dict:
        beginn = dt_util.parse_datetime(MITTAG)
        zeiten = [(beginn + timedelta(hours=h)).isoformat() for h in (von, ende)]
        return {"von": zeiten[0], "bis": zeiten[1], "grund": "offline", **mehr}

    alt = {
        "seit": datei["seit"],
        "ausfaelle": {ziel: [eintrag(1, 2), eintrag(4, 6, lernt=True)]},
    }
    hass_storage[f"ausfallwaechter.{entry.entry_id}.verlauf"]["data"] = deepcopy(alt)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    pruefen(entry, 7 * 60, 60)
    assert await hass.config_entries.async_unload(entry.entry_id)
    datei = hass_storage[f"ausfallwaechter.{entry.entry_id}.verlauf"]["data"]
    assert {k: datei[k] for k in alt} == alt


async def test_wackelkontakt_fuellt_den_speicher_nicht(hass, freezer) -> None:
    """Kurze Pausen teilen sich einen Eintrag, von langen bleiben nur die letzten."""
    entry = await anlegen(hass, freezer)
    (ziel,) = entry.runtime_data.ampeln
    verlauf = entry.runtime_data.verlauf
    for sekunden, bleibt in ((9, 1), (10, 200)):
        for _ in range(210):
            await schalten(hass, "profil_a", "off")
            freezer.tick(timedelta(seconds=sekunden))
            await schalten(hass, "profil_a", "on")
            freezer.tick(timedelta(seconds=50))
        assert len(verlauf._pausen.get(ziel, [])) == bleibt
    # Was davor war, ist nicht mehr bekannt und zählt deshalb nicht mit
    assert achse(entry)["ueberwacht"] == 200 * 50
    # Das gilt auch noch, wenn danach wieder kurze kommen
    for _ in range(30):
        await schalten(hass, "profil_a", "off")
        freezer.tick(timedelta(seconds=9))
        await schalten(hass, "profil_a", "on")
        freezer.tick(timedelta(seconds=50))
        assert len(verlauf._pausen[ziel]) in (199, 200)
    assert achse(entry)["ueberwacht"] == (198 + 30) * 50


@pytest.mark.parametrize("laden", [False, True], ids=["durchgehend", "neu_laden"])
@pytest.mark.parametrize("pause", [0, 1, 9, 10, 37])
async def test_kurze_pausen_zaehlen_genau(hass, freezer, pause, laden) -> None:
    """Auch wenn das Gerät in den Sekunden dazwischen fehlt."""
    entry = await anlegen(hass, freezer)
    (ziel,) = entry.runtime_data.ampeln
    ok = rot = 0
    for weg in (False, True, False):
        await setzen(hass, "sensor.x", "unavailable" if weg else "1")
        if weg:
            await spaeter(hass, freezer, minutes=5)
            rot += 300
        for _ in range(40):
            await schalten(hass, "profil_a", "off")
            freezer.tick(timedelta(seconds=pause))
            await schalten(hass, "profil_a", "on")
            freezer.tick(timedelta(seconds=3))
        ok, rot = (ok, rot + 120) if weg else (ok + 120, rot)
        if laden:
            await neu_laden(hass, entry)
        a = achse(entry)
        assert a["ueberwacht"] == ok + rot
        assert a["quote"] == pytest.approx(ok / (ok + rot))
    # Auch im Speicher steht ihre ganze Dauer
    pausen = entry.runtime_data.verlauf._pausen[ziel]
    zeiten = [[dt_util.parse_datetime(p[z]) for z in ("von", "bis")] for p in pausen]
    dauer = sum((bis - von for von, bis in zeiten), timedelta())
    assert dauer == timedelta(seconds=120 * pause)
    assert len(pausen) == (1 if pause < 10 else 120)


async def test_kurze_pausen_ueber_tage(hass, freezer) -> None:
    """Zusammengelegt wird nur innerhalb eines Tages, damit jeder für sich stimmt."""
    entry = await anlegen(hass, freezer)
    (ziel,) = entry.runtime_data.ampeln
    await spaeter(hass, freezer, minutes=7)
    for _ in range(3 * 24):
        await schalten(hass, "profil_a", "off")
        freezer.tick(timedelta(seconds=6))
        await schalten(hass, "profil_a", "on")
        await spaeter(hass, freezer, seconds=3600 - 6)
    a = achse(entry)
    assert a["ueberwacht"] == 3 * 86400 + 7 * 60 - 3 * 24 * 6
    assert (a["quote"], a["ohne"]) == (1, list(range(26)))
    assert len(entry.runtime_data.verlauf._pausen[ziel]) == 4


async def aus_und_an(hass, freezer, sekunden) -> None:
    await schalten(hass, "profil_a", "off")
    freezer.tick(timedelta(seconds=sekunden))
    await schalten(hass, "profil_a", "on")


async def test_kurze_und_lange_pausen_gemischt(hass, freezer) -> None:
    """Nichts geht doppelt ab. Ein Ausfall beginnt erst nach der letzten Pause."""
    entry = await anlegen(hass, freezer)
    null = dt_util.utcnow()
    for sekunden in (3, 4, 600, 5, 9, 10, 0, 2, 7):
        await spaeter(hass, freezer, minutes=5)
        await aus_und_an(hass, freezer, sekunden)
    pruefen(entry, 45, 0)
    await setzen(hass, "sensor.x", "unavailable")
    await aus_und_an(hass, freezer, 6)
    await spaeter(hass, freezer, minutes=15)
    beginn = 45 + (3 + 4 + 600 + 5 + 9 + 10 + 2 + 7 + 6) / 60
    assert gezaehlt(entry, "x", null) == [pytest.approx((beginn, beginn + 15))]
    pruefen(entry, 45, 15)


async def test_kurze_pausen_ueber_wochen(hass, freezer) -> None:
    """Je Tag bleibt ein Eintrag, und mit dem Tag verschwindet er aus der Anzeige.

    Eine Pause liegt jedes Mal genau um Mitternacht. Sie bleibt für sich.
    """
    entry = await anlegen(hass, freezer)
    (ziel,) = entry.runtime_data.ampeln
    pausen = []
    await spaeter(hass, freezer, seconds=4)
    for _ in range(24 * 40):
        await spaeter(hass, freezer, seconds=3592)
        beginn = dt_util.utcnow()
        await aus_und_an(hass, freezer, 8)
        pausen.append((beginn, dt_util.utcnow()))
    rand = dt_util.start_of_local_day() - timedelta(days=29)
    soll = dt_util.utcnow() - rand
    for von, ende in pausen:
        soll -= max(ende - max(von, rand), timedelta())
    a = achse(entry)
    assert (a["ueberwacht"], a["quote"]) == (soll.total_seconds(), 1)
    assert len(entry.runtime_data.verlauf._pausen[ziel]) == 2 * 31 + 1


async def test_puls(hass, freezer, hass_storage) -> None:
    """Auch wenn nichts passiert, wird ab und zu gesichert, aber nicht dauernd."""
    entry = await anlegen(hass, freezer)
    datei = f"ausfallwaechter.{entry.entry_id}.verlauf"
    staende = set()
    for _ in range(4 * 60):
        await spaeter(hass, freezer, seconds=30)
        staende.add(hass_storage.get(datei, {}).get("data", {}).get("zuletzt"))
    assert 7 <= len(staende) <= 9


async def test_ende_beim_beenden_gesichert(hass, freezer, hass_storage) -> None:
    entry = await anlegen(hass, freezer)
    await spaeter(hass, freezer, minutes=3)
    freezer.tick(timedelta(seconds=7))
    hass.set_state(CoreState.stopping)
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STOP)
    await hass.async_block_till_done()
    assert entry.runtime_data.verlauf._zuletzt == dt_util.utcnow()
    hass.set_state(CoreState.running)
