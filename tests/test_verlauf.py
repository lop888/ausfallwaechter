"""Wie lange ein Ausfall dauerte: ohne Folgezeit, und keine Sekunde doppelt.

Die ersten drei Tests stammen aus der Nachprüfung der 0.6.3.
"""

from __future__ import annotations

from copy import deepcopy
from datetime import timedelta
from itertools import pairwise

import pytest
from homeassistant.util import dt as dt_util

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


async def test_folgezeit(hass, freezer, netz):  # noqa: F811
    await setzen(hass, "sensor.switch", "unavailable")
    await setzen(hass, "sensor.ap", "unavailable")
    await spaeter(hass, freezer, minutes=30)
    assert ampel(hass, "ap").attributes["grund"] == "folge"
    await setzen(hass, "sensor.switch", "1")
    await spaeter(hass, freezer, minutes=6)
    assert ampel(hass, "ap").state == "ausfall"
    await setzen(hass, "sensor.ap", "1")
    b = netz.runtime_data.verlauf.bericht()
    ap = next(a for a in b["ampeln"] if a["name"] == "ap")
    assert ap["dauer"] == 360
    assert sum(b["zeitachse"]["ampeln"]["sensor.ampel_ap"]["tage"].values()) == 360


async def test_keine_ueberlappung(hass, freezer, netz):  # noqa: F811
    await setzen(hass, "sensor.ap", "unavailable")
    await spaeter(hass, freezer, minutes=6)
    assert ampel(hass, "ap").state == "ausfall"
    await setzen(hass, "sensor.switch", "unavailable")
    for _ in range(10):
        await spaeter(hass, freezer, minutes=1)
    await setzen(hass, "sensor.switch", "1")
    await spaeter(hass, freezer, minutes=6)
    await setzen(hass, "sensor.ap", "1")
    b = netz.runtime_data.verlauf.bericht()
    ap = next(a for a in b["ampeln"] if a["name"] == "ap")
    assert ap["dauer"] <= 22 * 60  # absolute Obergrenze
    assert (
        ap["dauer"] == 17 * 60
    )  # elf Minuten, bis der Switch rot ist, und sechs danach
    assert sum(b["zeitachse"]["ampeln"]["sensor.ampel_ap"]["tage"].values()) == 1020


async def test_zwei_freigaben(hass, freezer, netz):  # noqa: F811
    await setzen(hass, "sensor.switch", "unavailable")
    await setzen(hass, "sensor.ap", "unavailable")
    for i in range(2):
        await spaeter(hass, freezer, minutes=6)
        await setzen(hass, "sensor.switch", "1")
        await spaeter(hass, freezer, minutes=4)
        assert ampel(hass, "ap").state == "gestoert"
        if i == 0:
            await setzen(hass, "sensor.switch", "unavailable")
    await spaeter(hass, freezer, minutes=1)
    assert ampel(hass, "ap").state == "ausfall"


# --- Gemeinsames ----------------------------------------------------------------------


def gezaehlt(entry, name, null) -> list[tuple[float, float]]:
    """Beginn und Ende der gezählten Ausfälle in Minuten seit „null“, älteste zuerst.

    Dabei darf sich nie etwas überschneiden, und Liste, Summe und Zeitachse müssen
    dasselbe sagen.
    """
    bericht = entry.runtime_data.verlauf.bericht()
    (achse,) = (a for a in bericht["zeitachse"]["ampeln"].values() if a["name"] == name)
    liste = [a for a in bericht["ampeln"] if a["name"] == name]
    if not liste:
        assert achse["tage"] == {}
        return []
    (a,) = liste
    jetzt = dt_util.utcnow()
    zeiten = [
        (
            dt_util.parse_datetime(x["von"]),
            dt_util.parse_datetime(x["bis"]) if x["bis"] else jetzt,
        )
        for x in reversed(a["ausfaelle"])
    ]
    assert a["anzahl"] == len(zeiten)
    assert a["laeuft"] is (a["ausfaelle"][0]["bis"] is None)
    assert all(von <= ende for von, ende in zeiten)
    assert all(davor[1] <= danach[0] for davor, danach in pairwise(zeiten))
    summe = sum((ende - von).total_seconds() for von, ende in zeiten)
    assert a["dauer"] == sum(achse["tage"].values()) == pytest.approx(summe, abs=1)
    return [tuple((z - null) / timedelta(minutes=1) for z in paar) for paar in zeiten]


async def neu_laden(hass, entry) -> None:
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()


async def schalten(hass, name, wie) -> None:
    ziel = {"entity_id": f"switch.ampel_{name}"}
    await hass.services.async_call("switch", f"turn_{wie}", ziel, blocking=True)
    await hass.async_block_till_done()


# --- Folgeausfälle --------------------------------------------------------------------


@pytest.mark.parametrize("laden", [False, True], ids=["durchgehend", "neu_laden"])
async def test_folge_unterbricht_den_eigenen_ausfall(
    hass,
    freezer,
    netz,  # noqa: F811
    laden,
) -> None:
    """Zweimal Folge, dazwischen einmal rot; auch wenn jedes Mal neu geladen wird.

    Folge ist es erst, wenn auch der Switch rot ist. Bis dahin zählt der Ausfall weiter.
    """

    async def weiter(minuten: int) -> None:
        # Drei Sekunden nach einem Ereignis ist noch nichts von selbst gespeichert
        freezer.tick(timedelta(seconds=3))
        if laden:
            await neu_laden(hass, netz)
        await spaeter(hass, freezer, seconds=7)
        for _ in range(minuten * 6 - 1):  # im Takt: Der Switch wird zwischendurch rot
            await spaeter(hass, freezer, seconds=10)

    null = dt_util.utcnow()
    await setzen(hass, "sensor.ap", "unavailable")
    await weiter(6)
    await setzen(hass, "sensor.switch", "unavailable")
    await weiter(10)
    assert gezaehlt(netz, "ap", null) == [(0, 11)]
    await setzen(hass, "sensor.switch", "1")
    await weiter(8)
    assert ampel(hass, "ap").state == "ausfall"
    assert gezaehlt(netz, "ap", null) == [(0, 11), (16, 24)]
    await setzen(hass, "sensor.switch", "unavailable")
    await weiter(20)
    await setzen(hass, "sensor.switch", "1")
    await weiter(2)
    # Fällt der Switch gleich wieder aus, war dazwischen kein eigener Ausfall
    await setzen(hass, "sensor.switch", "unavailable")
    await weiter(4)
    await setzen(hass, "sensor.switch", "1")
    await weiter(5)
    # An der Ampel steht weiter, seit wann wirklich etwas nicht stimmt
    assert ampel(hass, "ap").attributes["seit"] == null
    await setzen(hass, "sensor.ap", "1")
    await weiter(5)
    assert gezaehlt(netz, "ap", null) == [(0, 11), (16, 29), (50, 55)]


async def test_erst_die_letzte_ursache_zaehlt(hass, freezer) -> None:
    entry = await einrichten(hass)
    for n in ("switch", "router", "ap"):
        await setzen(hass, f"sensor.{n}", "1")
    await profil(hass, entry, ["sensor.switch", "sensor.router"], name="Netz")
    ursachen = [key(entry, "switch"), key(entry, "router")]
    await profil(hass, entry, ["sensor.ap"], name="WLAN", haengt_ab_von=ursachen)
    null = dt_util.utcnow()
    for n in ("switch", "router", "ap"):
        await setzen(hass, f"sensor.{n}", "unavailable")
    await spaeter(hass, freezer, minutes=10)
    await setzen(hass, "sensor.switch", "1")
    await spaeter(hass, freezer, minutes=10)
    assert gezaehlt(entry, "ap", null) == []
    await setzen(hass, "sensor.router", "1")
    await spaeter(hass, freezer, minutes=7)
    assert gezaehlt(entry, "ap", null) == [(20, 27)]


async def test_folge_ueber_zwei_stufen(hass, freezer, netz) -> None:  # noqa: F811
    """Shelly hängt am Accesspoint, der am Switch."""
    null = dt_util.utcnow()
    for n in ("switch", "ap", "shelly"):
        await setzen(hass, f"sensor.{n}", "unavailable")
    await spaeter(hass, freezer, minutes=30)
    await setzen(hass, "sensor.switch", "1")
    await spaeter(hass, freezer, minutes=10)
    await setzen(hass, "sensor.ap", "1")
    await spaeter(hass, freezer, minutes=6)
    await setzen(hass, "sensor.shelly", "1")
    assert gezaehlt(netz, "switch", null) == [(0, 30)]
    assert gezaehlt(netz, "ap", null) == [(30, 40)]
    assert gezaehlt(netz, "shelly", null) == [(40, 46)]


async def test_mehrere_anzeiger(hass, freezer, fremd) -> None:  # noqa: F811
    """Eine Ampel mit zwei Anzeigern ist erst weg, wenn beide weg sind."""
    entry = await einrichten(hass)
    await setzen(hass, "sensor.switch", "1")
    await profil(hass, entry, ["sensor.switch"], name="Netz")
    dach = ["sensor.dach_a", "sensor.dach_b"]
    ursache = [key(entry, "switch")]
    await profil(
        hass, entry, dach, name="Dach", zweck="integration", haengt_ab_von=ursache
    )
    name = next(a.name for a in entry.runtime_data.ampeln.values() if "Dach" in a.name)
    null = dt_util.utcnow()
    await setzen(hass, "sensor.switch", "unavailable")
    await setzen(hass, dach[0], "unavailable")
    await spaeter(hass, freezer, minutes=10)
    await setzen(hass, dach[1], "unavailable")
    await spaeter(hass, freezer, minutes=10)
    # Ab Minute 20 sind beide aus eigener Schuld weg
    await setzen(hass, "sensor.switch", "1")
    await spaeter(hass, freezer, minutes=6)
    assert gezaehlt(entry, name, null) == [(20, 26)]
    # Einer lebt wieder, das genügt. Fällt er noch einmal aus, zählt es von da an
    await setzen(hass, dach[0], "1")
    await spaeter(hass, freezer, minutes=10)
    await setzen(hass, dach[0], "unavailable")
    await spaeter(hass, freezer, minutes=9)
    assert gezaehlt(entry, name, null) == [(20, 26), (36, 45)]


async def test_nacht_kennt_den_wirklichen_beginn(hass, freezer, haus) -> None:  # noqa: F811
    """Bei „nachts normal?“ zählt, wann das Gerät wegging, und nicht, wer schuld war."""
    await setzen(hass, "sensor.switch", "1")
    await profil(hass, haus, ["sensor.switch"], name="Netz")
    sub = next(s for s in haus.subentries.values() if s.title == "Profil A")
    hass.config_entries.async_update_subentry(
        haus, sub, data={**sub.data, "haengt_ab_von": [key(haus, "switch")]}
    )
    await hass.async_block_till_done()
    await bis(hass, freezer, "2030-12-27T16:00:00+01:00")
    await setzen(hass, "sensor.growatt", "unavailable")
    weg = dt_util.utcnow()
    await setzen(hass, "sensor.switch", "unavailable")
    await bis(hass, freezer, "2030-12-27T20:00:00+01:00")
    await setzen(hass, "sensor.switch", "1")
    await bis(hass, freezer, "2030-12-28T08:45:00+01:00")
    await setzen(hass, "sensor.growatt", "5")
    fragen = {f["name"]: f for f in haus.runtime_data.nacht.nachfragen()}
    assert fragen["growatt"]["von"] == weg.isoformat()
    # Im Verlauf steht trotzdem nur der eigene Ausfall ab 20 Uhr
    assert gezaehlt(haus, "growatt", weg) == [(4 * 60, 16.75 * 60)]


# --- Andere Unterbrechungen -----------------------------------------------------------


async def test_neustart_zaehlt_nicht_noch_einmal(hass, freezer, hass_storage) -> None:
    """Beim Start steht oft kurz der alte Wert da, der Ausfall geht aber weiter."""
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    await profil(hass, entry, ["sensor.x"])
    null = dt_util.utcnow()
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=60)
    for _ in range(3):
        await neustart(hass, entry, hass_storage)
        await setzen(hass, "sensor.x", "1")
        await gestartet(hass)
        await setzen(hass, "sensor.x", "unavailable")
        await spaeter(hass, freezer, minutes=2)
        await spaeter(hass, freezer, minutes=58)
    assert gezaehlt(entry, "x", null) == [(0, 240)]
    # Ist er dagegen wirklich zurück, endet der Ausfall mit seinem ersten Wert
    await neustart(hass, entry, hass_storage)
    await gestartet(hass)
    await spaeter(hass, freezer, minutes=1)
    await setzen(hass, "sensor.x", "1")
    await spaeter(hass, freezer, minutes=30)
    assert gezaehlt(entry, "x", null) == [(0, 241)]


async def test_laengere_meldezeit_teilt_den_ausfall_nicht(hass, freezer) -> None:
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    await profil(hass, entry, ["sensor.x"], modus="manuell")
    null = dt_util.utcnow()
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=10)
    schalter = "switch.ampel_profil_a"
    await dienst(hass, "zeiten", schalter, meldezeit={"minutes": 30})
    assert ampel(hass, "x").state == "gestoert"
    assert gezaehlt(entry, "x", null) == [(0, 10)]
    await spaeter(hass, freezer, minutes=20)
    assert ampel(hass, "x").state == "ausfall"
    assert gezaehlt(entry, "x", null) == [(0, 30)]


async def test_ausgeschaltetes_profil_zaehlt_nicht(hass, freezer) -> None:
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    await profil(hass, entry, ["sensor.x"])
    null = dt_util.utcnow()
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=10)
    await schalten(hass, "profil_a", "off")
    await spaeter(hass, freezer, minutes=60)
    freezer.tick(timedelta(seconds=6))  # zwischen zwei Takten
    await schalten(hass, "profil_a", "on")
    # Was schon so lange weg ist, wird wie bisher sofort rot
    assert ampel(hass, "x").state == "ausfall"
    assert ampel(hass, "x").attributes["seit"] == null
    await schalten(hass, "profil_a", "on")  # noch einmal ändert nichts
    await spaeter(hass, freezer, minutes=10)
    assert gezaehlt(entry, "x", null) == [(0, 10), (70.1, 80.1)]


async def test_folge_und_ausgeschaltet_und_neu_geladen(
    hass,
    freezer,
    netz,  # noqa: F811
) -> None:
    """Auch mit langer Meldezeit bleibt bekannt, ab wann der eigene Ausfall zählt."""
    sub = next(s for s in netz.subentries.values() if s.title == "WLAN")
    hass.config_entries.async_update_subentry(
        netz, sub, data={**sub.data, "meldezeit": {"hours": 2}}
    )
    await hass.async_block_till_done()
    null = dt_util.utcnow()
    for n in ("switch", "ap"):
        await setzen(hass, f"sensor.{n}", "unavailable")
    await spaeter(hass, freezer, minutes=60)
    await schalten(hass, "wlan", "off")
    await setzen(hass, "sensor.switch", "1")
    await spaeter(hass, freezer, minutes=10)
    await schalten(hass, "wlan", "on")
    assert ampel(hass, "ap").state == "gestoert"
    for _ in range(2):
        await neu_laden(hass, netz)
    await spaeter(hass, freezer, minutes=50)
    assert ampel(hass, "ap").state == "ausfall"
    await neu_laden(hass, netz)
    await spaeter(hass, freezer, minutes=10)
    assert gezaehlt(netz, "ap", null) == [(70, 130)]


async def test_neu_laden_verliert_nichts(hass, freezer, netz) -> None:  # noqa: F811
    """Geschrieben wird sonst erst nach zehn Sekunden."""
    null = dt_util.utcnow()
    await setzen(hass, "sensor.ap", "unavailable")
    await spaeter(hass, freezer, minutes=6)
    await setzen(hass, "sensor.ap", "1")
    freezer.tick(timedelta(seconds=2))
    seit = netz.runtime_data.verlauf.bericht()["seit"]
    await neu_laden(hass, netz)
    assert gezaehlt(netz, "ap", null) == [(0, 6)]
    assert netz.runtime_data.verlauf.bericht()["seit"] == seit


# --- Gespeichertes aus früheren Fassungen ---------------------------------------------


async def test_altdaten(hass, freezer, netz, hass_storage) -> None:  # noqa: F811
    """Doppeltes zählt einmal, im Speicher bleibt aber alles, wie es war."""
    await spaeter(hass, freezer, hours=20)
    null = dt_util.utcnow() - timedelta(hours=10)

    def eintrag(von, ende, **mehr) -> dict:
        zeiten = [(null + timedelta(minutes=m)).isoformat() for m in (von, ende)]
        return {"von": zeiten[0], "bis": zeiten[1], "grund": "offline", **mehr}

    alt = {
        # Wie im Prüfbericht zu 0.6.3: 28 Minuten Ausfall in 22 Minuten
        "ap": [eintrag(0, 6), eintrag(0, 22), eintrag(60, 70)],
        # Nach drei Neustarts, und einer steckt ganz in einem anderen
        "switch": [eintrag(0, 60), eintrag(0, 90), eintrag(30, 80), eintrag(0, 120)],
        # Was beim Anlernen auffiel, zählt nicht, auch nicht über den nächsten
        "shelly": [eintrag(0, 40, lernt=True), eintrag(0, 50, lernt=False)],
    }
    alt = {key(netz, n): liste for n, liste in alt.items()}
    assert await hass.config_entries.async_unload(netz.entry_id)
    datei = hass_storage[f"ausfallwaechter.{netz.entry_id}.verlauf"]["data"]
    datei["ausfaelle"] = alt
    vorher = deepcopy(datei)
    assert await hass.config_entries.async_setup(netz.entry_id)
    await hass.async_block_till_done()
    assert gezaehlt(netz, "ap", null) == [(0, 6), (6, 22), (60, 70)]
    assert gezaehlt(netz, "switch", null) == [(0, 60), (60, 90), (90, 120)]
    assert gezaehlt(netz, "shelly", null) == [(40, 50)]
    await neu_laden(hass, netz)
    datei = hass_storage[f"ausfallwaechter.{netz.entry_id}.verlauf"]["data"]
    assert datei == vorher


async def test_laufender_ausfall_aus_0_6_3(hass, freezer, netz, hass_storage) -> None:  # noqa: F811
    """Wann die Ursache behoben war, stand dort schon bei der Störung."""
    null = dt_util.utcnow()
    for n in ("switch", "ap"):
        await setzen(hass, f"sensor.{n}", "unavailable")
    await spaeter(hass, freezer, minutes=30)
    await setzen(hass, "sensor.switch", "1")
    await spaeter(hass, freezer, minutes=6)
    ap = key(netz, "ap")
    assert await hass.config_entries.async_unload(netz.entry_id)
    # So hat es 0.6.3 abgelegt: Der Ausfall beginnt mit der Störung
    gespeichert = hass_storage[f"ausfallwaechter.{netz.entry_id}"]["data"]
    (stoerung,) = gespeichert["stoerungen"].values()
    assert stoerung.keys() == {"seit", "ausfall", "folge", "frei_ab"}
    verlauf = hass_storage[f"ausfallwaechter.{netz.entry_id}.verlauf"]["data"]
    (laufend,) = verlauf["ausfaelle"][ap]
    laufend["von"] = laufend.pop("seit")
    assert laufend["von"] == null.isoformat()
    assert await hass.config_entries.async_setup(netz.entry_id)
    await hass.async_block_till_done()
    await spaeter(hass, freezer, minutes=4)
    assert gezaehlt(netz, "ap", null) == [(30, 40)]


async def test_ungueltige_zeiten_aus_0_6_4(hass, freezer, netz, hass_storage) -> None:  # noqa: F811
    """Ging die Uhr falsch, blieb ein Ende vor dem Beginn oder in der Zukunft stehen."""
    await spaeter(hass, freezer, hours=20)
    null = dt_util.utcnow() - timedelta(hours=1)

    def eintrag(von, ende) -> dict:
        zeiten = [(null + timedelta(minutes=m)).isoformat() for m in (von, ende)]
        return {"von": zeiten[0], "bis": zeiten[1], "grund": "offline"}

    ap = key(netz, "ap")
    assert await hass.config_entries.async_unload(netz.entry_id)
    datei = hass_storage[f"ausfallwaechter.{netz.entry_id}.verlauf"]["data"]
    kaputt = [eintrag(50, 0), eintrag(10, 10), eintrag(20, 500), eintrag(90, 200)]
    datei["ausfaelle"] = {ap: deepcopy(kaputt)}
    assert await hass.config_entries.async_setup(netz.entry_id)
    await hass.async_block_till_done()
    assert gezaehlt(netz, "ap", null) == []
    # Was danach kommt, zählt von Anfang an, auch mitten in so einem Eintrag
    await spaeter(hass, freezer, minutes=5)
    await setzen(hass, "sensor.ap", "unavailable")
    await spaeter(hass, freezer, minutes=10)
    assert gezaehlt(netz, "ap", null) == [(65, 75)]
    await setzen(hass, "sensor.ap", "1")
    assert gezaehlt(netz, "ap", null) == [(65, 75)]
    assert netz.runtime_data.verlauf._ausfaelle[ap][:4] == kaputt


# --- Uhr zurückgestellt ---------------------------------------------------------------


async def takt(hass, freezer, entry, **dauer) -> None:
    """Der Takt läuft auch dann weiter, wenn die Uhr rückwärts springt."""
    freezer.tick(timedelta(**dauer))
    entry.runtime_data._takt(dt_util.utcnow())
    await hass.async_block_till_done()


async def test_uhr_zurueck_und_wieder_da(hass, freezer) -> None:
    """Der Ausfall behält seine Dauer, und der nächste zählt ganz normal."""
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    await profil(hass, entry, ["sensor.x"], modus="manuell")
    await spaeter(hass, freezer, hours=3)
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=10)
    freezer.tick(timedelta(hours=-1))
    null = dt_util.utcnow()
    await setzen(hass, "sensor.x", "1")
    assert gezaehlt(entry, "x", null) == [(-10, 0)]
    (eintrag,) = next(iter(entry.runtime_data.verlauf._ausfaelle.values()))
    assert eintrag["von"] < eintrag["bis"]
    await takt(hass, freezer, entry, minutes=20)
    await setzen(hass, "sensor.x", "unavailable")
    await takt(hass, freezer, entry, minutes=10)
    assert gezaehlt(entry, "x", null) == [(-10, 0), (20, 30)]
    await setzen(hass, "sensor.x", "1")
    # Auch wenn die Uhr wieder da ist, wo sie falsch ging
    await takt(hass, freezer, entry, hours=1)
    assert gezaehlt(entry, "x", null) == [(-10, 0), (20, 30)]


@pytest.mark.parametrize("laden", [False, True], ids=["durchgehend", "neu_laden"])
async def test_uhr_zurueck_und_weiter_weg(hass, freezer, laden) -> None:
    """Er bleibt gemeldet, und es bleibt ein einziger Ausfall."""
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    await profil(hass, entry, ["sensor.x"], modus="manuell")
    await spaeter(hass, freezer, hours=3)
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=10)
    freezer.tick(timedelta(hours=-1))
    null = dt_util.utcnow()
    await takt(hass, freezer, entry)
    for minuten in range(0, 20, 5):
        if laden:
            await neu_laden(hass, entry)
        assert ampel(hass, "x").state == "ausfall"
        assert gezaehlt(entry, "x", null) == [(-10, minuten)]
        await takt(hass, freezer, entry, minutes=5)


async def test_uhr_zurueck_beim_neustart(hass, freezer, hass_storage) -> None:
    """Ein Rechner ohne eigene Uhr startet mit einer alten Zeit."""
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    await profil(hass, entry, ["sensor.x"], modus="manuell")
    await spaeter(hass, freezer, hours=3)
    null = dt_util.utcnow()
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=10)
    await neustart(hass, entry, hass_storage)
    freezer.tick(timedelta(minutes=-30))
    await setzen(hass, "sensor.x", "1")
    freezer.tick(timedelta(minutes=35))  # inzwischen stimmt sie wieder
    await gestartet(hass)
    await spaeter(hass, freezer, minutes=2)
    # Beobachtet war er zehn Minuten lang, mehr ist nicht bekannt
    assert gezaehlt(entry, "x", null) == [(0, 10)]


# --- Der Rand der 30 Tage -------------------------------------------------------------


async def test_ueber_den_rand(hass, freezer) -> None:
    """Zeile, Anzahl und Summe zeigen denselben Ausschnitt, gespeichert bleibt alles."""
    await hass.config.async_set_time_zone("Europe/Berlin")
    freezer.move_to("2030-01-01T10:00:00+01:00")
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    await profil(hass, entry, ["sensor.x"], modus="manuell")
    await spaeter(hass, freezer, hours=13)
    beginn = dt_util.utcnow()
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, days=29, hours=2)
    rand = dt_util.start_of_local_day() - timedelta(days=29)
    assert gezaehlt(entry, "x", rand) == [(0, 29 * 24 * 60 + 60)]
    (a,) = entry.runtime_data.verlauf.bericht()["ampeln"]
    (zeile,) = a["ausfaelle"]
    assert (a["laeuft"], zeile["bis"]) == (True, None)
    # Wann er wirklich begann, geht dabei nicht verloren
    assert zeile["beginn"] == beginn.isoformat()
    assert zeile["dauer"] == a["dauer"]
    (eintrag,) = next(iter(entry.runtime_data.verlauf._ausfaelle.values()))
    assert eintrag["von"] == beginn.isoformat()
    # Am nächsten Tag rückt der Rand weiter, eine Woche nach dem Ende ist er raus
    await setzen(hass, "sensor.x", "1")
    await spaeter(hass, freezer, days=1)
    assert gezaehlt(entry, "x", rand) == [(24 * 60, 29 * 24 * 60 + 60)]
    await spaeter(hass, freezer, days=29)
    assert gezaehlt(entry, "x", rand) == []


async def test_eben_erst_begonnen(hass, freezer) -> None:
    """Dauert noch null Sekunden, ist aber schon ein Ausfall."""
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    sofort = {"seconds": 0}
    await profil(hass, entry, ["sensor.x"], modus="manuell", meldezeit=sofort)
    null = dt_util.utcnow()
    await setzen(hass, "sensor.x", "unavailable")
    assert gezaehlt(entry, "x", null) == [(0, 0)]
    # War er im selben Augenblick wieder da, gab es ihn nicht
    await setzen(hass, "sensor.x", "1")
    assert gezaehlt(entry, "x", null) == []


async def test_laengster_tag_im_herbst(hass, freezer) -> None:
    """Mit der Zeitumstellung sind 30 Tage eine Stunde länger als 30 mal 24."""
    await hass.config.async_set_time_zone("Europe/Berlin")
    freezer.move_to("2030-10-10T00:00:00+02:00")
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    await profil(hass, entry, ["sensor.x"], modus="manuell")
    null = dt_util.utcnow()
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=30)
    await setzen(hass, "sensor.x", "1")
    for zeit in ("2030-11-08T22:50:00+01:00", "2030-11-08T23:59:59+01:00"):
        freezer.move_to(zeit)
        assert gezaehlt(entry, "x", null) == [(0, 30)]
    freezer.move_to("2030-11-09T00:00:00+01:00")
    assert gezaehlt(entry, "x", null) == []


# --- Lernzeit -------------------------------------------------------------------------


@pytest.mark.anlernen
async def test_lernzeit_zaehlt_nirgends(hass, freezer) -> None:
    """Weder in der Liste noch auf der Zeitachse."""
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "unavailable")
    await profil(hass, entry, ["sensor.x"])
    null = dt_util.utcnow()
    for _ in range(24):
        assert gezaehlt(entry, "x", null) == []
        await spaeter(hass, freezer, hours=1)
    await spaeter(hass, freezer, hours=2)
    assert ampel(hass, "x").state == "ausfall"
    assert gezaehlt(entry, "x", null) == [(24 * 60, 26 * 60)]


@pytest.mark.anlernen
async def test_neu_anlernen_mitten_im_ausfall(hass, freezer) -> None:
    """Davor und danach zählt er, dazwischen nicht."""
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    await profil(hass, entry, ["sensor.x"], aussetzer_lernen=True)
    for _ in range(25):
        await spaeter(hass, freezer, hours=1)
    null = dt_util.utcnow()
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, hours=1)
    await dienst(hass, "neu_anlernen", "switch.ampel_profil_a")
    for _ in range(26):
        await spaeter(hass, freezer, hours=1)
    assert ampel(hass, "x").state == "ausfall"
    assert ampel(hass, "x").attributes["seit"] == null
    assert gezaehlt(entry, "x", null) == [(0, 60), (25 * 60, 27 * 60)]


@pytest.mark.anlernen
async def test_ausfaelle_vor_dem_anlernen_bleiben(hass, freezer) -> None:
    """Ein Profil war erst auf „Manuell“ und lernt jetzt."""
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    await profil(hass, entry, ["sensor.x"], modus="manuell", aussetzer_lernen=True)
    null = dt_util.utcnow()
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=30)
    await setzen(hass, "sensor.x", "1")
    await dienst(hass, "lernmodus", "switch.ampel_profil_a", modus="lernen")
    for _ in range(27):
        await spaeter(hass, freezer, hours=1)
    assert hass.states.get("sensor.ampel_betrieb_profil_a").state == "auto"
    assert gezaehlt(entry, "x", null) == [(0, 30)]
    # Der alte Ausfall drückt aber nicht die Quote der Zeit danach
    achse = entry.runtime_data.verlauf.bericht()["zeitachse"]["ampeln"]
    assert achse["sensor.ampel_x"]["quote"] == 1


@pytest.mark.anlernen
@pytest.mark.parametrize("laden", [False, True], ids=["durchgehend", "neu_laden"])
@pytest.mark.parametrize("wie", ["manuell", "angelernt", "noch einmal angelernt"])
async def test_lernende_vor_der_meldung(hass, freezer, wie, laden) -> None:
    """Beim Ende des Anlernens schon weg, aber noch nicht rot.

    Gezählt wird ab dem Ende des Anlernens. Seit wann das Gerät fehlt und wann es
    gemeldet wird, bleibt davon unberührt.
    """
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    schalter = "switch.ampel_profil_a"
    lang = {"minutes": 10}
    mehr = {"aussetzer_lernen": True, "meldezeit": lang}
    await profil(hass, entry, ["sensor.x"], **mehr)
    if wie == "noch einmal angelernt":
        await spaeter(hass, freezer, hours=25)
        await dienst(hass, "neu_anlernen", schalter)
    await spaeter(hass, freezer, hours=23, minutes=57)
    weg = dt_util.utcnow()
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=3)
    null = dt_util.utcnow()
    if wie == "manuell":
        await dienst(hass, "lernmodus", schalter, modus="manuell")
    for minuten in (0, 2, 4, 6):
        if laden:
            await neu_laden(hass, entry)
        else:
            await spaeter(hass, freezer, seconds=10)
            freezer.tick(timedelta(seconds=-10))
        a = ampel(hass, "x")
        assert (a.state, a.attributes["seit"]) == ("gestoert", weg), minuten
        assert a.attributes["meldung_ab"] == weg + timedelta(**lang)
        assert gezaehlt(entry, "x", null) == []
        await spaeter(hass, freezer, minutes=2)
    assert ampel(hass, "x").state == "ausfall"
    assert ampel(hass, "x").attributes["seit"] == weg
    assert gezaehlt(entry, "x", null) == [(0, 8)]
    await setzen(hass, "sensor.x", "1")
    assert gezaehlt(entry, "x", null) == [(0, 8)]


@pytest.mark.anlernen
async def test_freigabe_vor_dem_lernende(hass, freezer) -> None:
    """Es gilt die letzte Grenze: erst war der Switch schuld, dann wurde angelernt."""
    entry = await einrichten(hass)
    for n in ("switch", "ap"):
        await setzen(hass, f"sensor.{n}", "1")
    await profil(hass, entry, ["sensor.switch"], name="Netz", modus="manuell")
    ursache = [key(entry, "switch")]
    mehr = {"aussetzer_lernen": True, "haengt_ab_von": ursache}
    await profil(hass, entry, ["sensor.ap"], name="WLAN", **mehr)
    for n in ("switch", "ap"):
        await setzen(hass, f"sensor.{n}", "unavailable")
    await spaeter(hass, freezer, minutes=27)
    await setzen(hass, "sensor.switch", "1")
    frei = dt_util.utcnow()
    await spaeter(hass, freezer, minutes=3)
    null = dt_util.utcnow()
    await dienst(hass, "lernmodus", "switch.ampel_wlan", modus="manuell")
    # Die Meldezeit läuft seit der Behebung, das Anlernen ändert daran nichts
    faellig = frei + timedelta(minutes=5)
    assert ampel(hass, "ap").attributes["meldung_ab"] == faellig
    await spaeter(hass, freezer, minutes=2)
    assert ampel(hass, "ap").state == "ausfall"
    assert gezaehlt(entry, "ap", null) == [(0, 2)]


@pytest.mark.anlernen
async def test_laengere_meldezeit_dann_anlernen(hass, freezer) -> None:
    """Ein gültiger Ausfall geht weiter, die Lernzeit gehört trotzdem nicht dazu."""
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    await profil(hass, entry, ["sensor.x"], modus="manuell", aussetzer_lernen=True)
    schalter = "switch.ampel_profil_a"
    null = dt_util.utcnow()
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=10)
    await dienst(hass, "zeiten", schalter, meldezeit={"minutes": 30})
    await spaeter(hass, freezer, minutes=2)
    await dienst(hass, "lernmodus", schalter, modus="lernen")
    await spaeter(hass, freezer, minutes=18)
    # Wieder da, noch vor dem nächsten Takt
    freezer.tick(timedelta(seconds=5))
    await setzen(hass, "sensor.x", "1")
    assert gezaehlt(entry, "x", null) == [(0, 12)]
