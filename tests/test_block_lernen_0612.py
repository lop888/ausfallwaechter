"""Blockprüfung „lernen“ der 0.6.12: Was falsch gelernt wurde, macht blind oder ruft."""

from __future__ import annotations

from datetime import timedelta

import pytest
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from .test_erweitert import dienst, key
from .test_integration import (
    ampel,
    einrichten,
    fremd,  # noqa: F401
    gestartet,
    neustart,
    profil,
    setzen,
    spaeter,
    umbenennen,
)
from .test_review_068 import AUTO, STILL, geraet, stand, zugleich
from .test_uhr import verstellen
from .test_verlauf import schalten

pytestmark = pytest.mark.anlernen


async def leben(hass, freezer, stunden, *entitaeten, alle=10) -> None:
    """Alle paar Minuten ein neuer Wert."""
    for _ in range(round(stunden * 60 / alle)):
        await spaeter(hass, freezer, minutes=alle)
        for e in entitaeten:
            await setzen(hass, e, str(dt_util.utcnow().timestamp()))


async def warten(hass, freezer, stunden) -> None:
    """Zeit vergeht, und nichts ändert sich."""
    for _ in range(round(stunden * 12)):
        await spaeter(hass, freezer, minutes=5)


async def auto(hass, *entitaeten, **mehr):
    entry = await einrichten(hass)
    for e in entitaeten:
        await setzen(hass, e, "1")
    sub = await profil(hass, entry, entitaeten, STILL, AUTO, **mehr)
    return entry, sub


# --- B1: Am Ende einer Runde zählt die Zeit ohne Wert als Stillstand ---


async def test_b1_ohne_wert_ist_kein_stillstand(hass, freezer) -> None:
    """Alle 10 Minuten ein Wert, dann „unbekannt“ bis nach dem Ende des Lernens."""
    entry, _ = await auto(hass, "sensor.x")
    await leben(hass, freezer, 11, "sensor.x")
    await setzen(hass, "sensor.x", "unknown")
    await warten(hass, freezer, 14)
    await leben(hass, freezer, 1, "sensor.x")
    assert stand(entry)["Profil A"][1] == 20  # das Doppelte von 10 Minuten
    await warten(hass, freezer, 6)
    assert ampel(hass, "x").attributes["farbe"] == "gelb"


async def test_b1_nachts_offline(hass, freezer) -> None:
    """Die Runde endet jeden dritten Abend, und der Wechselrichter schläft da schon."""
    await hass.config.async_update(
        latitude=53.5, longitude=8.0, elevation=0, time_zone="Europe/Berlin"
    )
    freezer.move_to("2030-12-27 21:00:00+01:00")
    entry, _ = await auto(hass, "sensor.wr")
    await dienst(hass, "nachts_offline", "sensor.ampel_wr", normal=True)
    for _ in range(4):
        await setzen(hass, "sensor.wr", "unavailable")
        await warten(hass, freezer, 13)  # bis 10 Uhr
        await leben(hass, freezer, 6, "sensor.wr")  # bis 16 Uhr
        await setzen(hass, "sensor.wr", "unavailable")
        await warten(hass, freezer, 5)
    assert stand(entry)["Profil A"][1] == 20


# --- B2: Was nicht geprüft wurde, lehrt auch über den Stillstand nichts ---


@pytest.mark.parametrize("warum", ["Ursache", "ausgeschaltet"])
async def test_b2_ungepruefter_stillstand(hass, freezer, warum) -> None:
    """Der Broker ist 13 Stunden weg, die Werte dahinter bleiben solange stehen."""
    entry = await einrichten(hass)
    for n in ("broker", "x"):
        await setzen(hass, f"sensor.{n}", "1")
    await profil(hass, entry, ["sensor.broker"], name="Netz", modus="manuell")
    haengt = {"haengt_ab_von": [key(entry, "broker")]}
    await profil(hass, entry, ["sensor.x"], STILL, AUTO, name="Auto", **haengt)
    await leben(hass, freezer, 25, "sensor.x")
    assert stand(entry)["Auto"][1] == 20
    if warum == "Ursache":
        await setzen(hass, "sensor.broker", "unavailable")
    else:
        await schalten(hass, "auto", "off")
    await warten(hass, freezer, 13)
    farbe = ampel(hass, "x").attributes
    assert farbe["grund"] == ("folge" if warum == "Ursache" else "ausgeschaltet")
    if warum == "Ursache":
        await setzen(hass, "sensor.broker", "1")
    else:
        await schalten(hass, "auto", "on")
    await leben(hass, freezer, 1, "sensor.x")
    assert stand(entry)["Auto"][1] == 20
    await warten(hass, freezer, 6)  # jetzt hängt es selbst
    assert ampel(hass, "x").attributes["farbe"] == "gelb"


async def test_b2_nachts_steht_der_wert(hass, freezer) -> None:
    """Nachts normal offline, aber der Logger zeigt weiter eine Null."""
    await hass.config.async_update(
        latitude=53.5, longitude=8.0, elevation=0, time_zone="Europe/Berlin"
    )
    freezer.move_to("2030-12-27 10:00:00+01:00")
    entry, _ = await auto(hass, "sensor.wr")
    await dienst(hass, "nachts_offline", "sensor.ampel_wr", normal=True)
    for _ in range(2):
        await leben(hass, freezer, 6, "sensor.wr")
        await warten(hass, freezer, 18)
    await leben(hass, freezer, 1, "sensor.wr")
    pruefzeit = stand(entry)["Profil A"][1]
    # Nachtruhe heißt Sonne unter 5 Grad: bis etwa 10 Uhr und ab etwa 15 Uhr
    assert pruefzeit is not None
    assert pruefzeit <= 4 * 60


# --- B3: Ein wackliger Anzeiger verzögert den Ausfall des ganzen Geräts ---


async def test_b3_ein_wackliger_anzeiger(hass, freezer) -> None:
    """Nur a setzt aus, b lebt. Rot wäre die Ampel dabei nie geworden."""
    geraet(hass, "dose", "a", "b")
    entry = await einrichten(hass)
    beide = ["sensor.dose_a", "sensor.dose_b"]
    await profil(hass, entry, beide, zweck="geraet", aussetzer_lernen=True)
    for _ in range(3):
        await zugleich(hass, "dose", "unavailable", "a")
        await spaeter(hass, freezer, minutes=50)
        await zugleich(hass, "dose", "1", "a")
        await spaeter(hass, freezer, minutes=60)
    await spaeter(hass, freezer, hours=24)
    assert entry.runtime_data.verlauf.bericht()["ampeln"] == []
    await zugleich(hass, "dose", "unavailable", "a", "b")
    await spaeter(hass, freezer, minutes=5)
    assert ampel(hass, "dose").state == "ausfall"


async def test_b3_beide_zugleich_wird_weiter_gelernt(hass, freezer) -> None:
    """Gegenprobe: Setzt das ganze Gerät aus, gelten 10 Minuten plus 50 %."""
    geraet(hass, "dose", "a", "b")
    entry = await einrichten(hass)
    beide = ["sensor.dose_a", "sensor.dose_b"]
    await profil(hass, entry, beide, zweck="geraet", aussetzer_lernen=True)
    for _ in range(3):
        await zugleich(hass, "dose", "unavailable", "a", "b")
        await spaeter(hass, freezer, minutes=10)
        await zugleich(hass, "dose", "1", "a", "b")
        await spaeter(hass, freezer, minutes=60)
    await spaeter(hass, freezer, hours=24)
    assert stand(entry)["Profil A"][0] == 15


# --- B4: Der lebhafteste Anzeiger fällt weg, seine kurze Prüfzeit gilt weiter ---


@pytest.mark.parametrize("wie", ["unbekannt", "deaktiviert"])
async def test_b4_der_lebhafteste_faellt_weg(hass, freezer, wie) -> None:
    """a kommt alle 2 Minuten, b jede Stunde. Ohne a ist eine Stunde normal."""
    geraet(hass, "dose", "a", "b")
    entry = await einrichten(hass)
    beide = ["sensor.dose_a", "sensor.dose_b"]
    await profil(hass, entry, beide, STILL, AUTO, zweck="geraet")
    for stunde in range(25):
        await zugleich(hass, "dose", str(stunde), "b")
        for n in range(30):
            await spaeter(hass, freezer, minutes=2)
            await zugleich(hass, "dose", f"{stunde}.{n}", "a")
    assert stand(entry)["Profil A"][1] == 5
    if wie == "unbekannt":
        await zugleich(hass, "dose", "unknown", "a")
    else:
        er.async_get(hass).async_update_entity(
            "sensor.dose_a", disabled_by=er.RegistryEntryDisabler.USER
        )
        hass.states.async_remove("sensor.dose_a")
        await hass.async_block_till_done()
    farben = set()
    for stunde in range(6):
        await zugleich(hass, "dose", f"neu {stunde}", "b")
        for _ in range(6):
            await spaeter(hass, freezer, minutes=10)
            farben.add(ampel(hass, "dose").attributes["farbe"])
    assert farben == {"gruen"}


# --- B5: Auf „Manuell“ werden plötzlich Werte geprüft, die es vorher nicht wurden ---


async def test_b5_manuell_prueft_ploetzlich_mehr(hass, freezer) -> None:
    """Das Licht ist selten an und war deshalb ausgenommen. Es brennt gleich gelb."""
    await auto(hass, "sensor.x", "sensor.licht")
    await leben(hass, freezer, 25, "sensor.x")
    assert ampel(hass, "licht").state == "ok"
    await dienst(hass, "lernmodus", "switch.ampel_profil_a", modus="manuell")
    await leben(hass, freezer, 1, "sensor.x")
    assert ampel(hass, "x").state == "ok"
    await setzen(hass, "sensor.licht", "an")
    await leben(hass, freezer, 1, "sensor.x")
    assert ampel(hass, "licht").state == "ok"


# --- B6: Nach „Neu anlernen“ zählt trotzdem die Zeit davor ---


async def test_b6_neu_anlernen_vergisst_nicht_alles(hass, freezer) -> None:
    """Es hing zwei Tage. Erst der Knopf, dann das Gerät, und es läuft wieder."""
    entry, _ = await auto(hass, "sensor.x")
    await leben(hass, freezer, 25, "sensor.x")
    await warten(hass, freezer, 48)
    assert ampel(hass, "x").attributes["farbe"] == "gelb"
    await dienst(hass, "neu_anlernen", "switch.ampel_profil_a")
    await leben(hass, freezer, 25, "sensor.x")
    assert stand(entry)["Profil A"][1] == 20


# --- B7: 24 Stunden nach der Uhr sind nicht 24 Stunden beobachtet ---


@pytest.mark.parametrize("wie", ["Uhr vorgestellt", "neustart nach einem Tag"])
async def test_b7_neustart_oder_uhr_beim_lernen(
    hass, freezer, hass_storage, wie
) -> None:
    """Zwei Stunden beobachtet. Danach ist das Lernen noch lange nicht vorbei."""
    entry, sub = await auto(hass, "sensor.x")
    await leben(hass, freezer, 2, "sensor.x")
    if wie == "Uhr vorgestellt":
        await verstellen(hass, freezer, entry, days=1)
    else:

        def aus() -> None:
            freezer.tick(timedelta(days=1))
            hass.states.async_remove("sensor.x")

        await neustart(hass, entry, hass_storage, aus=aus)
        await setzen(hass, "sensor.x", "1")
        await gestartet(hass)
        await spaeter(hass, freezer, minutes=3)
    await leben(hass, freezer, 1, "sensor.x")
    noch = entry.runtime_data.lernen.lernt_noch(sub.subentry_id)
    await warten(hass, freezer, 5)  # die erste ruhige Nacht
    assert (noch, ampel(hass, "x").attributes["farbe"]) == (True, "gruen")


# --- B8: Getauscht und umbenannt: Der Neue erbt vom Alten ---


@pytest.mark.parametrize("zuerst", ["a", "b"])
async def test_b8_der_neue_bekommt_den_alten_namen(
    hass,
    freezer,
    fremd,  # noqa: F811
    zuerst,
) -> None:
    """Beide standen im Profil. a wird gelöscht, b heißt jetzt wie a."""
    entry = await einrichten(hass)
    a, b = "sensor.dach_a", "sensor.dach_b"
    sub = await profil(hass, entry, [a, b], STILL, AUTO)
    await spaeter(hass, freezer, hours=24)
    lernen = entry.runtime_data.lernen
    gelernt = lernen.aktivitaet[sub.subentry_id].gelernt
    for e in (a, b) if zuerst == "a" else (b, a):
        gelernt[e] = {a: 40_000.0, b: 600.0}[e]
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    er.async_get(hass).async_remove(a)
    hass.states.async_remove(a)
    await hass.async_block_till_done()
    umbenennen(hass, b, a)
    await hass.async_block_till_done()
    assert entry.subentries[sub.subentry_id].data["entitaeten"] == [a]
    gelernt = entry.runtime_data.lernen.aktivitaet[sub.subentry_id].gelernt
    assert gelernt == {a: 600.0}
