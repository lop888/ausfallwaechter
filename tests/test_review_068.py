"""Befunde aus der Codeprüfung der 0.6.8: Jedes Profil lernt nur für sich.

Die ersten vier Fälle stehen so im Bericht; was davon das Board betrifft, steht in
board.test.mjs. Beim Nachstellen kam dazu: Auch Folgeausfälle, die Nachtruhe und alles
andere, was die Ampel gar nicht melden würde, wurde als regelmäßiger Aussetzer gelernt.
"""

from __future__ import annotations

import random
from datetime import timedelta

import pytest
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from custom_components.ausfallwaechter import gespeichertes as g
from custom_components.ausfallwaechter.regeln import Regel, vermisst

from .test_aussetzer import aussetzen
from .test_erweitert import dienst, key
from .test_integration import (
    MockConfigEntry,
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
    umbenennen,
)
from .test_nacht import bis
from .test_pruefzeit import takt
from .test_uhr import verstellen
from .test_verlauf import neu_laden, schalten

pytestmark = pytest.mark.anlernen

AUTO = {"zeit_automatisch": True}
STILL = ["offline", "unveraendert"]


# --- Wie im Bericht -------------------------------------------------------------------


async def vorbereiten(hass, freezer, **weitere):
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    for name, optionen in weitere.items():
        if optionen.get("modus") == "manuell":
            await profil(hass, entry, ["sensor.x"], name=name, **optionen)
            continue
        await profil(hass, entry, ["sensor.x"], STILL, AUTO, name=name, **optionen)
    for minuten in (6, 10, 8):
        await aussetzen(hass, freezer, minuten)
    await spaeter(hass, freezer, hours=24)
    await spaeter(hass, freezer, seconds=20)
    w = entry.runtime_data
    return w, {entry.subentries[a.sub_id].title: a for a in w.ampeln.values()}


async def test_aussetzer_abgewaehlt(hass, freezer) -> None:
    w, ampeln = await vorbereiten(hass, freezer, Auto={"aussetzer_lernen": False})
    assert w.lernen.meldezeit(ampeln["Auto"]) == timedelta(minutes=5)


async def test_manuell_bleibt_fest(hass, freezer) -> None:
    w, ampeln = await vorbereiten(
        hass, freezer, Auto={"aussetzer_lernen": True}, Fest={"modus": "manuell"}
    )
    assert w.lernen.meldezeit(ampeln["Auto"]) == timedelta(minutes=15)
    assert w.lernen.meldezeit(ampeln["Fest"]) == timedelta(minutes=5)


async def test_neu_anlernen_bleibt_lokal(hass, freezer) -> None:
    w, ampeln = await vorbereiten(
        hass, freezer, A={"aussetzer_lernen": True}, B={"aussetzer_lernen": True}
    )
    assert w.lernen.meldezeit(ampeln["B"]) == timedelta(minutes=15)
    assert w.lernen.neu_anlernen(ampeln["A"].sub_id)
    assert w.lernen.meldezeit(ampeln["B"]) == timedelta(minutes=15)


async def test_uhrsprung_im_aussetzer(hass, freezer) -> None:
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    await profil(hass, entry, ["sensor.x"], aussetzer_lernen=True)
    for _ in range(2):
        await aussetzen(hass, freezer, 10)
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=5)
    await verstellen(hass, freezer, entry, minutes=30)
    await spaeter(hass, freezer, minutes=5)
    await setzen(hass, "sensor.x", "1")
    await spaeter(hass, freezer, hours=24)
    w = entry.runtime_data
    assert w.lernen.meldezeit(next(iter(w.ampeln.values()))) == timedelta(minutes=15)


# --- Ein- und ausgeschaltet -----------------------------------------------------------


def stand(entry) -> dict[str, tuple[int, int | None]]:
    """Je Profil in Minuten: ab wann es meldet und wie lange ein Wert stehen darf."""
    w = entry.runtime_data
    minute = timedelta(minutes=1)
    return {
        entry.subentries[a.sub_id].title: (
            w.lernen.meldezeit(a) // minute,
            zeit // minute if a.lernt and (zeit := w.lernen.pruefzeit(a)) else None,
        )
        for a in w.ampeln.values()
    }


async def ab_wann_rot(hass, freezer, name="x", *entitaeten) -> int:
    for e in entitaeten or ("sensor.x",):
        await setzen(hass, e, "unavailable")
    minuten = 0
    while ampel(hass, name).state != "ausfall":
        assert minuten < 100
        await spaeter(hass, freezer, minutes=1)
        minuten += 1
    return minuten


async def test_im_dialog_abgewaehlt(hass, freezer) -> None:
    """Es wirkt sofort, auch auf das schon Gelernte, und bleibt so.

    Beobachtet wird weiter, damit es beim Einschalten gleich wieder da ist.
    """
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    sub = await profil(hass, entry, ["sensor.x"], STILL, AUTO, aussetzer_lernen=True)
    for minuten in (6, 10, 8):
        await aussetzen(hass, freezer, minuten)
    await spaeter(hass, freezer, hours=24)
    assert ampel(hass, "x").attributes["meldezeit_gelernt"] == 15 * 60
    s1 = seite(["sensor.x"], STILL, aussetzer_lernen=False)
    f = await dialog(hass, entry, s1, AUTO, sub.subentry_id)
    assert f["reason"] == "reconfigure_successful"
    for _ in range(3):
        assert "meldezeit_gelernt" not in ampel(hass, "x").attributes
        assert await aussetzen(hass, freezer, 5) == "rot"
        for minuten in (6, 10, 8):
            await aussetzen(hass, freezer, minuten)
        await spaeter(hass, freezer, days=3)
    assert stand(entry)["Profil A"][0] == 5
    s1 = seite(["sensor.x"], STILL, aussetzer_lernen=True)
    await dialog(hass, entry, s1, AUTO, sub.subentry_id)
    assert ampel(hass, "x").attributes["meldezeit_gelernt"] == 15 * 60


async def test_manuell_uebernimmt_nur_eigenes(hass, freezer) -> None:
    """Beim Umschalten am Board bleibt stehen, was das Profil selbst gelernt hat."""
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    for name, lernt in (("Ja", True), ("Nein", False)):
        mehr = {"name": name, "aussetzer_lernen": lernt}
        await profil(hass, entry, ["sensor.x"], STILL, AUTO, **mehr)
    for minuten in (6, 10, 8):
        await aussetzen(hass, freezer, minuten)
    await spaeter(hass, freezer, hours=24)
    await spaeter(hass, freezer, seconds=20)
    for name, minuten in (("ja", 15), ("nein", 5)):
        schalter = f"switch.ampel_{name}"
        await dienst(hass, "lernmodus", schalter, modus="manuell")
        assert hass.states.get(schalter).attributes["meldezeit"] == minuten * 60
    assert {k: v[0] for k, v in stand(entry).items()} == {"Ja": 15, "Nein": 5}


# --- Mehrere Profile, ein Gerät -------------------------------------------------------


def geraet(hass, name: str, *werte: str) -> None:
    eintrag = MockConfigEntry(domain="sun", title=name)
    eintrag.add_to_hass(hass)
    g_id = (
        dr.async_get(hass)
        .async_get_or_create(
            config_entry_id=eintrag.entry_id, identifiers={("sun", name)}, name=name
        )
        .id
    )
    for w in werte:
        er.async_get(hass).async_get_or_create(
            "sensor",
            "sun",
            f"{name}-{w}",
            config_entry=eintrag,
            device_id=g_id,
            suggested_object_id=f"{name}_{w}",
            original_name=w,
        )
        hass.states.async_set(f"sensor.{name}_{w}", "1")


async def zugleich(hass, name: str, zustand: str, *werte: str) -> None:
    for w in werte:
        await setzen(hass, f"sensor.{name}_{w}", zustand)


@pytest.mark.parametrize("anlass", ["neu_anlernen", "manuell", "gelöscht"])
async def test_nur_dasselbe_geraet(hass, freezer, anlass) -> None:
    """Kein gemeinsamer Sensor: Ein Profil je Gerät beobachtet aber alle seine Werte."""
    geraet(hass, "dose", "a", "b")
    entry = await einrichten(hass)
    lernt = {"aussetzer_lernen": True}
    je_geraet = {**lernt, "zweck": "geraet", "aktivste_erneuern": 3}
    a = await profil(
        hass, entry, ["sensor.dose_a"], STILL, AUTO, name="Geräte", **je_geraet
    )
    await profil(hass, entry, ["sensor.dose_b"], STILL, AUTO, name="Wert", **lernt)
    await profil(hass, entry, ["sensor.dose_b"], name="Fest", modus="manuell")
    for stunde in range(28):
        if minuten := {5: 6, 10: 10, 15: 8}.get(stunde):
            await zugleich(hass, "dose", "unavailable", "a", "b")
            await spaeter(hass, freezer, minutes=minuten)
        await zugleich(hass, "dose", str(stunde), "a", "b")
        await spaeter(hass, freezer, hours=1)
    vorher = stand(entry)
    assert vorher == {"Geräte": (15, 120), "Wert": (15, 120), "Fest": (5, None)}
    if anlass == "neu_anlernen":
        await dienst(hass, "neu_anlernen", "switch.ampel_gerate")
        assert stand(entry)["Geräte"] == (5, None)
    elif anlass == "manuell":
        await dienst(hass, "lernmodus", "switch.ampel_gerate", modus="manuell")
    else:
        hass.config_entries.async_remove_subentry(entry, a.subentry_id)
        await hass.async_block_till_done()
    for name in ("Wert", "Fest"):
        assert stand(entry)[name] == vorher[name]


async def test_neues_profil_nimmt_nichts_weg(hass, freezer) -> None:
    """Es kommt bloß dazu, und in seinen ersten 24 Stunden setzt nichts aus."""
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    mehr = {"aussetzer_lernen": True}
    await profil(hass, entry, ["sensor.x"], STILL, AUTO, name="A", **mehr)
    for minuten in (6, 10, 8):
        await aussetzen(hass, freezer, minuten)
    await spaeter(hass, freezer, hours=24)
    assert stand(entry)["A"][0] == 15
    await profil(hass, entry, ["sensor.x"], STILL, AUTO, name="B", **mehr)
    assert stand(entry)["B"] == (5, None)  # hat noch nichts gelernt
    await spaeter(hass, freezer, hours=24)
    await spaeter(hass, freezer, seconds=20)
    assert {k: v[0] for k, v in stand(entry).items()} == {"A": 15, "B": 5}


async def test_eingefroren_faellt_weiter_auf(hass, freezer) -> None:
    """Bis 0.6.8 blieb B danach grün, solange der Wert stand."""
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    for name in "AB":
        await profil(hass, entry, ["sensor.x"], STILL, AUTO, name=name)
    await takt(hass, freezer, "sensor.x", 60, 24)
    await spaeter(hass, freezer, seconds=20)
    assert stand(entry) == {"A": (5, 120), "B": (5, 120)}
    await dienst(hass, "neu_anlernen", "switch.ampel_a")
    assert stand(entry) == {"A": (5, None), "B": (5, 120)}
    await spaeter(hass, freezer, hours=2)
    ampeln = [s for s in hass.states.async_all("sensor") if "ziel" in s.attributes]
    zustand = {a.attributes["profil"]: a.state for a in ampeln}
    assert zustand == {"A": "ok", "B": "gestoert"}


async def test_fremde_stoerung_haelt_das_lernen_nicht_auf(hass, freezer) -> None:
    """Für das eine Profil ist der Wert zu hoch, das andere hat nichts daran."""
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    grenze = {"wert_max": 10}
    await profil(
        hass, entry, ["sensor.x"], ["bereich"], grenze, name="Zahl", modus="manuell"
    )
    await profil(hass, entry, ["sensor.x"], STILL, AUTO, name="Lernt")
    for n in range(24):
        await spaeter(hass, freezer, hours=1)
        await setzen(hass, "sensor.x", str(100 + n))
    await spaeter(hass, freezer, seconds=20)
    assert stand(entry)["Lernt"] == (5, 120)


# --- Nur eigene Aussetzer -------------------------------------------------------------


@pytest.mark.parametrize("zurueck", [("x", "switch"), ("switch", "x")], ids=str)
@pytest.mark.parametrize("weg", [("switch", "x"), ("x", "switch")], ids=str)
async def test_folgeausfaelle_in_jeder_reihenfolge(hass, freezer, weg, zurueck) -> None:
    """Meist kommt zuerst der Switch wieder, und die Geräte brauchen noch etwas."""
    entry = await einrichten(hass)
    for n in ("switch", "x"):
        await setzen(hass, f"sensor.{n}", "1")
    await profil(hass, entry, ["sensor.switch"], name="Netz", modus="manuell")
    haengt = {"haengt_ab_von": [key(entry, "switch")]}
    await profil(hass, entry, ["sensor.x"], aussetzer_lernen=True, **haengt)
    for _ in range(4):
        for reihe, zustand, danach in ((weg, "unavailable", 30), (zurueck, "1", 120)):
            for n in reihe:
                await setzen(hass, f"sensor.{n}", zustand)
                await spaeter(hass, freezer, seconds=30)
            await spaeter(hass, freezer, minutes=danach)
    await spaeter(hass, freezer, hours=24)
    assert "meldezeit_gelernt" not in ampel(hass, "x").attributes
    # Fällt es von selbst aus, wird das weiter gelernt
    for minuten in (6, 10, 8):
        assert await aussetzen(hass, freezer, minuten) == "rot"
    await spaeter(hass, freezer, days=3)
    assert ampel(hass, "x").attributes["meldezeit_gelernt"] == 15 * 60


@pytest.mark.parametrize("zuerst", ["a", "b"], ids=["Anzeiger", "Ersatz"])
async def test_folgeausfall_lehrt_auch_den_ersatz_nichts(hass, freezer, zuerst) -> None:
    """In derselben Runde löst ein anderer Wert den Anzeiger ab."""
    geraet(hass, "dose", "a", "b")
    entry = await einrichten(hass)
    await setzen(hass, "sensor.switch", "1")
    await profil(hass, entry, ["sensor.switch"], name="Netz", modus="manuell")
    mehr = {
        "zweck": "geraet",
        "aktivste_erneuern": 3,
        "aussetzer_lernen": True,
        "haengt_ab_von": [key(entry, "switch")],
    }
    sub = await profil(hass, entry, ["sensor.dose_a"], STILL, AUTO, **mehr)
    reihe = ("a", "b") if zuerst == "a" else ("b", "a")
    n = 0

    async def leben(minuten, lebhaft) -> None:
        nonlocal n
        for _ in range(minuten // 10):
            await spaeter(hass, freezer, minutes=10)
            n += 1
            await setzen(hass, f"sensor.dose_{lebhaft}", str(n))

    await leben(120, "a")
    for _ in range(4):
        await setzen(hass, "sensor.switch", "unavailable")
        for zustand in ("unavailable", "0"):
            for w in reihe:
                await zugleich(hass, "dose", zustand, w)
                await spaeter(hass, freezer, seconds=20)
            if zustand == "unavailable":
                assert ampel(hass, "dose").attributes["grund"] == "folge"
                await spaeter(hass, freezer, minutes=30)
                await setzen(hass, "sensor.switch", "1")
        await leben(60, "b")
    await leben(24 * 60, "b")
    assert entry.subentries[sub.subentry_id].data["entitaeten"] == ["sensor.dose_b"]
    assert stand(entry)["Profil A"][0] == 5
    beide = ("sensor.dose_a", "sensor.dose_b")
    assert await ab_wann_rot(hass, freezer, "dose", *beide) == 5


async def test_anzeiger_kommen_nacheinander(hass, freezer) -> None:
    """Ist der erste wieder da, ist die Ampel schon nicht mehr blau."""
    geraet(hass, "dose", "a", "b", "c")
    entry = await einrichten(hass)
    await setzen(hass, "sensor.switch", "1")
    await profil(hass, entry, ["sensor.switch"], name="Netz", modus="manuell")
    alle = [f"sensor.dose_{w}" for w in "abc"]
    haengt = {"haengt_ab_von": [key(entry, "switch")]}
    sub = await profil(
        hass, entry, alle, zweck="geraet", aussetzer_lernen=True, **haengt
    )
    for _ in range(4):
        await setzen(hass, "sensor.switch", "unavailable")
        await zugleich(hass, "dose", "unavailable", *"abc")
        await spaeter(hass, freezer, minutes=30)
        await setzen(hass, "sensor.switch", "1")
        for w in "abc":
            await spaeter(hass, freezer, seconds=15)
            await zugleich(hass, "dose", "1", w)
        await spaeter(hass, freezer, minutes=30)
    aktivitaet = entry.runtime_data.lernen.aktivitaet[sub.subentry_id]
    assert aktivitaet.aussetzer == aktivitaet.weg_seit == {}


@pytest.mark.parametrize("mitten", [False, True], ids=["in der Nacht", "davor"])
async def test_in_der_nachtruhe(hass, freezer, mitten) -> None:
    """Ein Wechselrichter geht in der Dämmerung ein paarmal aus und wieder an."""
    await hass.config.async_update(
        latitude=53.5, longitude=8.0, elevation=0, time_zone="Europe/Berlin"
    )
    freezer.move_to("2030-12-27 10:00:00+01:00")
    geraet(hass, "wr", "a", "b")
    entry = await einrichten(hass)
    mehr = {"zweck": "geraet", "aktivste_erneuern": 3, "aussetzer_lernen": True}
    sub = await profil(hass, entry, ["sensor.wr_a"], **mehr)
    await dienst(hass, "nachts_offline", "sensor.ampel_wr", normal=True)
    for i in range(18):
        await spaeter(hass, freezer, minutes=10)
        await setzen(hass, "sensor.wr_a", str(i))
    w = entry.runtime_data
    (a,) = w.ampeln.values()
    while not w.nacht.ruht(a.key, dt_util.utcnow()):
        await spaeter(hass, freezer, minutes=5)
        w = entry.runtime_data
        (a,) = w.ampeln.values()
    if mitten:
        # Am nächsten Tag geht er weg, kurz bevor die Nachtruhe beginnt
        beginn = dt_util.as_local(dt_util.utcnow()) + timedelta(days=1)
        await bis(hass, freezer, (beginn - timedelta(minutes=12)).isoformat())
        assert not w.nacht.ruht(a.key, dt_util.utcnow())
    for _ in range(3):
        await zugleich(hass, "wr", "unavailable", *"ab")
        await spaeter(hass, freezer, minutes=20)
        assert ampel(hass, "wr").attributes["grund"] == "geplant_offline"
        await zugleich(hass, "wr", "0", *"ba")
        await spaeter(hass, freezer, minutes=1)
    aktivitaet = w.lernen.aktivitaet[sub.subentry_id]
    assert aktivitaet.aussetzer == aktivitaet.weg_seit == {}


async def test_nur_der_ersatz_ist_kurz_weg(hass, freezer) -> None:
    """Seinetwegen wird nicht geprüft, und der nächste Takt kommt erst noch."""
    geraet(hass, "dose", "a", "b")
    entry = await einrichten(hass)
    mehr = {"zweck": "geraet", "aktivste_erneuern": 3, "aussetzer_lernen": True}
    sub = await profil(hass, entry, ["sensor.dose_a"], **mehr)
    gezaehlt = entry.runtime_data.lernen.aktivitaet[sub.subentry_id].aussetzer
    for wie in ("off", "on"):
        await schalten(hass, "profil_a", wie)
        await zugleich(hass, "dose", "unavailable", "b")
        freezer.tick(timedelta(seconds=7))
        await zugleich(hass, "dose", "1", "b")
        assert gezaehlt == ({} if wie == "off" else {"sensor.dose_b": [7]})


async def test_neustart_lehrt_nichts(hass, freezer, hass_storage) -> None:
    """Beim Laden zeigen manche ihren alten Wert, sind dann weg und kommen wieder."""
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    sub = await profil(hass, entry, ["sensor.x"], aussetzer_lernen=True)

    def gezaehlt() -> dict[str, list[float]]:
        return entry.runtime_data.lernen.aktivitaet[sub.subentry_id].aussetzer

    for beginn in ("davor", "danach"):
        await neustart(hass, entry, hass_storage)
        await setzen(hass, "sensor.x", "alt")
        if beginn == "davor":
            await setzen(hass, "sensor.x", "unavailable")
        await gestartet(hass)
        await spaeter(hass, freezer, seconds=60)
        await setzen(hass, "sensor.x", "unavailable")
        await spaeter(hass, freezer, minutes=9)
        assert entry.runtime_data.bereit
        await setzen(hass, "sensor.x", "1")
        assert gezaehlt() == {}
    await aussetzen(hass, freezer, 6)
    assert gezaehlt() == {"sensor.x": [6 * 60]}


async def test_ausserhalb_des_zeitfensters(hass, freezer) -> None:
    await hass.config.async_set_time_zone("Europe/Berlin")
    freezer.move_to("2030-01-15 07:00:00+01:00")
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    zeiten = {"zeit_von": "08:00:00", "zeit_bis": "20:00:00"}
    pruefungen = ["offline", "zeitfenster"]
    await profil(hass, entry, ["sensor.x"], pruefungen, zeiten, aussetzer_lernen=True)
    await spaeter(hass, freezer, hours=14)
    for _ in range(4):
        await aussetzen(hass, freezer, 30, danach=30)
    await spaeter(hass, freezer, hours=10)
    assert "meldezeit_gelernt" not in ampel(hass, "x").attributes
    for minuten in (6, 10, 8):
        assert await aussetzen(hass, freezer, minuten, danach=20) == "rot"
    await spaeter(hass, freezer, days=3)
    assert ampel(hass, "x").attributes["meldezeit_gelernt"] == 15 * 60


async def test_ausgeschaltet(hass, freezer) -> None:
    """Auch, wenn erst während eines Aussetzers ausgeschaltet wird."""
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    await profil(hass, entry, ["sensor.x"], aussetzer_lernen=True)
    for _ in range(4):
        await setzen(hass, "sensor.x", "unavailable")
        await spaeter(hass, freezer, minutes=2)
        await schalten(hass, "profil_a", "off")
        await spaeter(hass, freezer, minutes=30)
        await schalten(hass, "profil_a", "on")
        await setzen(hass, "sensor.x", "1")
        await spaeter(hass, freezer, minutes=30)
    await spaeter(hass, freezer, hours=24)
    assert "meldezeit_gelernt" not in ampel(hass, "x").attributes


@pytest.mark.parametrize(
    ("pruefungen", "zustand", "gemeldet"),
    [
        (["offline"], "unavailable", True),
        (["offline"], "unknown", False),
        (["unbekannt"], "unknown", True),
        (["unbekannt"], "unavailable", False),
        (["offline", "unbekannt"], "unknown", True),
        (["offline", "unbekannt"], "unavailable", True),
    ],
)
async def test_was_gar_nicht_geprueft_wird(
    hass, freezer, pruefungen, zustand, gemeldet
) -> None:
    """Die Ampel ist dabei blau. Dann darf sie bei einem Ausfall nicht länger warten."""
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    await profil(hass, entry, ["sensor.x"], pruefungen, aussetzer_lernen=True)
    for _ in range(3):
        await setzen(hass, "sensor.x", zustand)
        await spaeter(hass, freezer, minutes=10)
        assert ampel(hass, "x").state == "pause"
        lernt = ampel(hass, "x").attributes["grund"] == "lernt"
        assert lernt == gemeldet, ampel(hass, "x").attributes["grund"]
        await setzen(hass, "sensor.x", "1")
        await spaeter(hass, freezer, minutes=10)
    await spaeter(hass, freezer, hours=24)
    assert stand(entry)["Profil A"][0] == (15 if gemeldet else 5)


async def test_erst_weg_dann_unbekannt(hass, freezer) -> None:
    """Nach dem Neustart eines Geräts fehlt der Wert noch; das prüft keiner."""
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    sub = await profil(hass, entry, ["sensor.x"], ["offline"], aussetzer_lernen=True)
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=10)
    await setzen(hass, "sensor.x", "unknown")
    await spaeter(hass, freezer, minutes=20)
    await setzen(hass, "sensor.x", "1")
    aktivitaet = entry.runtime_data.lernen.aktivitaet[sub.subentry_id]
    assert aktivitaet.aussetzer == {"sensor.x": [10 * 60]}


def test_vermisst(hass) -> None:
    def regel(*pruefungen) -> Regel:
        return Regel(frozenset(pruefungen))

    hass.states.async_set("sensor.x", "unavailable")
    offline = hass.states.get("sensor.x")
    hass.states.async_set("sensor.x", "unknown")
    unbekannt = hass.states.get("sensor.x")
    hass.states.async_set("sensor.x", "1")
    da = hass.states.get("sensor.x")
    for zustand, wird_vermisst in ((None, True), (offline, True), (unbekannt, False)):
        assert vermisst(regel("offline", "wert"), zustand) is wird_vermisst
        assert vermisst(regel("wert", "unveraendert"), zustand) is False
    assert vermisst(regel("unbekannt"), unbekannt)
    assert not vermisst(regel("offline", "unbekannt"), da)


# --- Uhr ------------------------------------------------------------------------------


@pytest.mark.parametrize("wie", ["zwischendurch", "beim Weggehen", "beim Wiederkommen"])
@pytest.mark.parametrize("um", [30, 3, -3, -7, -30, 600, -600, 365 * 24 * 60])
async def test_uhr_verstellt(hass, freezer, um, wie) -> None:
    """Zehn Minuten sind zehn Minuten, egal was die Uhr macht."""
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    sub = await profil(hass, entry, ["sensor.x"], aussetzer_lernen=True)
    await spaeter(hass, freezer, minutes=90)
    if wie == "beim Weggehen":
        await verstellen(hass, freezer, entry, minutes=um)
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=5)
    if wie == "zwischendurch":
        await verstellen(hass, freezer, entry, minutes=um)
    await spaeter(hass, freezer, minutes=5)
    if wie == "beim Wiederkommen":
        await verstellen(hass, freezer, entry, minutes=um)
    gemessen = entry.runtime_data.lernen.aktivitaet[sub.subentry_id].aussetzer
    await setzen(hass, "sensor.x", "1")
    assert gemessen == {"sensor.x": [pytest.approx(600)]}


# --- Speicher -------------------------------------------------------------------------


async def test_bleibt_je_profil_ueber_einen_neustart(
    hass, freezer, hass_storage
) -> None:
    """Zwei Profile haben am selben Sensor Verschiedenes gelernt."""
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    mehr = {"aussetzer_lernen": True}
    for name, laengster in (("A", 10), ("B", 20)):
        await profil(hass, entry, ["sensor.x"], STILL, AUTO, name=name, **mehr)
        for minuten in (6, laengster, 8):
            await aussetzen(hass, freezer, minuten)
        for n in range(12):
            await spaeter(hass, freezer, minutes=laengster)
            await setzen(hass, "sensor.x", f"{name}{n}")
        await spaeter(hass, freezer, hours=24)
        await setzen(hass, "sensor.x", "1")
        await spaeter(hass, freezer, seconds=20)
    gelernt = stand(entry)
    assert {k: v[0] for k, v in gelernt.items()} == {"A": 15, "B": 30}
    await neu_laden(hass, entry)
    assert stand(entry) == gelernt
    for sauber in (True, False):
        await neustart(hass, entry, hass_storage, sauber=sauber)
        hass.states.async_set("sensor.x", "1")
        await gestartet(hass)
        await spaeter(hass, freezer, minutes=5)
        assert stand(entry) == gelernt


@pytest.mark.parametrize("umbenannt", [False, True])
async def test_gelerntes_aus_0_6_8(hass, freezer, hass_storage, fremd, umbenannt):  # noqa: F811
    """Dort galt es für alle. Es bekommt nur, wer selbst fertig angelernt war."""
    entry = await einrichten(hass)
    ziel = "sensor.dach_a"
    lernt = {"aussetzer_lernen": True}
    await profil(hass, entry, [ziel], STILL, AUTO, name="Beides", **lernt)
    await profil(hass, entry, [ziel], STILL, AUTO, name="Prüfzeit")
    fest = {"unveraendert_seit": {"hours": 3}}
    await profil(hass, entry, [ziel], STILL, fest, name="Aussetzer", **lernt)
    await profil(hass, entry, [ziel], name="Manuell", modus="manuell")
    await spaeter(hass, freezer, hours=24)
    await spaeter(hass, freezer, seconds=20)
    await dienst(hass, "neu_anlernen", "switch.ampel_prufzeit")
    await profil(hass, entry, [ziel], STILL, AUTO, name="Neu", **lernt)
    assert await hass.config_entries.async_unload(entry.entry_id)
    daten = hass_storage[f"ausfallwaechter.{entry.entry_id}"]["data"]
    for a in daten["aktivitaet"].values():
        assert a.pop("gelernt") == a.pop("ueblich") == {}
    assert "gelernt" not in daten
    assert "aussetzer" not in daten
    daten["gelernt"] = {ziel: 1800.0, "sensor.weg": 60.0}
    daten["aussetzer"] = {ziel: 600.0, "sensor.weg": 900.0}
    if umbenannt:
        umbenennen(hass, ziel, "sensor.anders")
        ziel = "sensor.anders"
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert stand(entry) == {
        "Beides": (15, 60),
        "Prüfzeit": (5, None),  # wird gerade neu angelernt
        "Aussetzer": (15, None),
        "Manuell": (5, None),
        "Neu": (5, None),
    }
    # Beim nächsten Mal steht es schon bei den Profilen, und nur noch dort
    vorher = stand(entry)
    await neu_laden(hass, entry)
    assert stand(entry) == vorher
    daten = hass_storage[f"ausfallwaechter.{entry.entry_id}"]["data"]
    assert not {"gelernt", "aussetzer"} & daten.keys()
    titel = {s.title: s.subentry_id for s in entry.subentries.values()}
    beides = daten["aktivitaet"][titel["Beides"]]
    assert (beides["gelernt"], beides["ueblich"]) == ({ziel: 1800.0}, {ziel: 600.0})


def test_unbrauchbares_faellt_einzeln_weg() -> None:
    gut = {"seit": "2030-01-01T00:00:00+00:00", "phase": "runde", "lernt": True}
    zahlen = {"a": 60.5, "b": 10**400, "c": "x", "d": float("nan"), "e": 7}
    roh = {"aktivitaet": {"p": {**gut, "gelernt": zahlen, "ueblich": dict(zahlen)}}}
    sauber = {"a": 60.5, "e": 7}
    erg = {**gut, "gelernt": sauber, "ueblich": sauber}
    assert g.STAND(roh) == {"aktivitaet": {"p": erg}}
    roh["aktivitaet"]["p"] |= {"gelernt": [1], "ueblich": None}
    assert g.STAND(roh) == {"aktivitaet": {"p": gut}}


# --- Zufall ---------------------------------------------------------------------------

WERTE = ("p", "q", "r")
LERNT = {"aussetzer_lernen": True}
FENSTER = {"zeit_von": "08:00:00", "zeit_bis": "20:00:00"}
PROFILE = {
    "beides": (STILL, AUTO, LERNT),
    "ohne": (STILL, AUTO, {}),
    "nur": (["offline", "unbekannt"], None, LERNT),
    "fest": (["offline"], None, {"modus": "manuell"}),
    "hoch": (["offline", "bereich"], {"wert_max": 50}, LERNT),
    "fenster": (["offline", "zeitfenster"], FENSTER, LERNT),
    "folge": (STILL, AUTO, LERNT),
    "geraet": (STILL, AUTO, {**LERNT, "zweck": "geraet", "aktivste_erneuern": 1}),
}
# Alle zusammen überwachen das Gerät „alle“, und jedes noch eins ganz für sich
GERAETE = ["alle", *(f"nur{n}" for n in range(len(PROFILE)))]


async def zwillinge(hass, entry) -> None:
    await setzen(hass, "sensor.switch", "1")
    await profil(hass, entry, ["sensor.switch"], name="Netz", modus="manuell")
    haengt = {"folge": {"haengt_ab_von": [key(entry, "switch")]}}
    for name in GERAETE:
        geraet(hass, name, *WERTE)
    for n, (name, (pruefungen, details, mehr)) in enumerate(PROFILE.items()):
        for wo in ("alle", f"nur{n}"):
            ziele = [f"sensor.{wo}_{w}" for w in WERTE[: 1 + n % 2]]
            voll = {"name": f"{name} {wo}", **mehr, **haengt.get(name, {})}
            await profil(hass, entry, ziele, pruefungen, details, **voll)


def bild(entry, titel: str) -> tuple[list, list]:
    """Alles, was ein Profil zeigt und weiß, ohne die Namen seiner Entitäten."""

    def kurz(je_entitaet: dict) -> dict:
        return {e.rpartition("_")[2]: x for e, x in je_entitaet.items()}

    w = entry.runtime_data
    (sub_id,) = (k for k, s in entry.subentries.items() if s.title == titel)
    ampeln = [
        (
            [e.rpartition("_")[2] for e in a.entitaeten],
            (a.ergebnis.status, a.ergebnis.grund, a.ergebnis.seit),
            (a.ergebnis.meldung_ab, w.lernen.meldezeit(a), w.lernen.pruefzeit(a)),
            (w.verlauf._ausfaelle.get(a.key), w.verlauf._pausen.get(a.key)),
        )
        for a in w.ampeln.values()
        if a.sub_id == sub_id
    ]
    if (x := w.lernen.aktivitaet.get(sub_id)) is None:
        return ampeln, []
    merklisten = (x.zahlen, x.pausen, x.aussetzer, x.weg_seit, x.gelernt, x.ueblich)
    return ampeln, [x.phase, x.seit, *map(kurz, merklisten)]


async def ueberall(hass, zustand: str, werte) -> None:
    for name in GERAETE:
        await zugleich(hass, name, zustand, *werte)


async def irgendetwas(hass, freezer, entry, zufall, schritt) -> None:
    tat = zufall.random()
    if tat < 0.45:
        # Meist setzt das ganze Gerät aus, manchmal nur ein Teil seiner Werte
        einige = zufall.choice([WERTE, WERTE, WERTE[:1], WERTE[1:]])
        weg = zufall.choice(["unavailable", "unavailable", "unknown", "77"])
        await ueberall(hass, weg, einige)
        if zufall.random() < 0.7:
            await spaeter(hass, freezer, minutes=zufall.choice([2, 7, 12]))
            await ueberall(hass, str(-schritt), einige)
    elif tat < 0.6:
        await setzen(hass, "sensor.switch", zufall.choice(["1", "1", "unavailable"]))
    elif tat < 0.68:
        # Von Hand an einem Profil und genauso an seinem Zwilling
        n = zufall.randrange(len(PROFILE))
        wie = zufall.choice(["on", "off", "on", "neu", "neu"])
        for wo in ("alle", f"nur{n}"):
            name = f"{list(PROFILE)[n]}_{wo}"
            if wie != "neu":
                await schalten(hass, name, wie)
            elif hass.states.get(f"switch.ampel_{name}").attributes["lernt"]:
                await dienst(hass, "neu_anlernen", f"switch.ampel_{name}")
    elif tat < 0.7:
        await neu_laden(hass, entry)
    elif tat < 0.72:
        await verstellen(hass, freezer, entry, minutes=zufall.choice([-20, -3, 4, 30]))
    else:
        await spaeter(hass, freezer, minutes=zufall.choice([1, 10, 45, 180, 720]))
    await spaeter(hass, freezer, seconds=10)


@pytest.mark.parametrize("saat", range(20))
async def test_zufall_allein_oder_zusammen(hass, freezer, saat) -> None:
    """Neben anderen verhält sich jedes Profil so, als gäbe es die anderen nicht."""
    await hass.config.async_set_time_zone("Europe/Berlin")
    freezer.move_to("2030-01-15 10:00:00+01:00")
    zufall = random.Random(saat)
    entry = await einrichten(hass)
    await zwillinge(hass, entry)

    def vergleichen(schritt) -> None:
        for n, name in enumerate(PROFILE):
            allein = bild(entry, f"{name} nur{n}")
            assert bild(entry, f"{name} alle") == allein, (saat, schritt, name)

    for stunde in range(32):
        if stunde % 4 == 1:
            await ueberall(hass, "unavailable", WERTE)
        await spaeter(hass, freezer, minutes=zufall.randrange(6, 20))
        await ueberall(hass, str(stunde), WERTE)
        await spaeter(hass, freezer, minutes=40)
        vergleichen(f"Stunde {stunde}")
    # Sonst wäre danach nichts zu verlieren
    assert all(bild(entry, f"{n} alle")[1][-1] for n in PROFILE if n[0] != "f")
    for schritt in range(60):
        await irgendetwas(hass, freezer, entry, zufall, schritt)
        vergleichen(schritt)
