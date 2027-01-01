"""Blockprüfung 0.6.12, Teil Verlauf. Sollwerte stammen aus eigener Rechnung."""

from __future__ import annotations

import random
from copy import deepcopy
from datetime import UTC, datetime, timedelta

import pytest
from homeassistant.const import (
    EVENT_HOMEASSISTANT_FINAL_WRITE,
    EVENT_HOMEASSISTANT_STOP,
)
from homeassistant.core import CoreState
from homeassistant.util import dt as dt_util

from custom_components.ausfallwaechter.lauf import LAUF

from .test_integration import (
    einrichten,
    gestartet,
    profil,
    setzen,
    spaeter,
)
from .test_quote import absturz, achse, anlegen, ausfall, pruefen
from .test_uhr import verstellen, zeilen
from .test_verlauf import gezaehlt, neu_laden, schalten, takt

SOFORT = {"seconds": 0}


async def ab(hass, freezer, zeit, **mehr):
    await hass.config.async_set_time_zone("Europe/Berlin")
    freezer.move_to(zeit)
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    await profil(hass, entry, ["sensor.x"], modus="manuell", **mehr)
    return entry


def bericht(entry) -> dict:
    (a,) = entry.runtime_data.verlauf.bericht()["ampeln"]
    return a


# --- Feste Proben -------------------------------------------------------------------


async def test_f1_vierzehn_stunden_aus(hass, freezer) -> None:
    """Ein Tag: 14 h aus, 10 h überwacht, davon 1 h Ausfall: 9 von 10 sind 90 %."""
    entry = await ab(hass, freezer, "2026-11-10T00:00:00+01:00")
    await schalten(hass, "profil_a", "off")
    await spaeter(hass, freezer, hours=14)
    await schalten(hass, "profil_a", "on")
    await spaeter(hass, freezer, hours=4)
    await ausfall(hass, freezer, 60)
    await spaeter(hass, freezer, hours=5)
    for _ in range(2):
        a = achse(entry)
        assert a["quote"] == pytest.approx(0.9)
        assert (a["ueberwacht"], a["tage"]) == (36000, {28: 3600})
        await neu_laden(hass, entry)


async def test_f2_ueber_mitternacht_und_monatswechsel(hass, freezer) -> None:
    entry = await ab(hass, freezer, "2026-11-30T12:00:00+01:00")
    await spaeter(hass, freezer, hours=11, minutes=30)
    await ausfall(hass, freezer, 90)
    a = bericht(entry)
    assert (a["anzahl"], a["dauer"], len(a["ausfaelle"])) == (1, 5400, 1)
    assert a["ausfaelle"][0]["dauer"] == 5400
    assert achse(entry)["tage"] == {28: 1800, 29: 3600}


@pytest.mark.parametrize(
    ("beginn", "minuten"),
    [
        ("2026-10-25T02:30:00+02:00", 90),  # erste 2-Uhr-Stunde
        ("2026-10-25T02:30:00+01:00", 90),  # zweite
        ("2026-10-24T23:30:00+02:00", 26 * 60),  # über den ganzen langen Tag
        ("2027-03-28T01:30:00+01:00", 90),
        ("2027-03-27T23:30:00+01:00", 24 * 60),  # über den ganzen kurzen Tag
    ],
)
async def test_f3_umstellung(hass, freezer, beginn, minuten) -> None:
    von = datetime.fromisoformat(beginn)
    entry = await ab(hass, freezer, (von - timedelta(hours=30)).isoformat())
    await spaeter(hass, freezer, hours=30)
    await ausfall(hass, freezer, minuten)
    ende = dt_util.utcnow()
    for tage in (0, 5, 27):
        if tage:
            await spaeter(hass, freezer, days=tage - (5 if tage == 27 else 0))
            await neu_laden(hass, entry)
        heute = dt_util.now().date()
        soll: dict[int, int] = {}
        zeit = von.astimezone(UTC)
        while zeit < ende:  # Minute für Minute ausgezählt
            tag = 29 - (heute - dt_util.as_local(zeit).date()).days
            soll[tag] = soll.get(tag, 0) + 60
            zeit += timedelta(minutes=1)
        soll = {t: s for t, s in soll.items() if t >= 0}
        assert achse(entry)["tage"] == soll
        a = bericht(entry)
        assert (a["anzahl"], a["dauer"]) == (1, sum(soll.values()))
        assert a["ausfaelle"][0]["dauer"] == a["dauer"]
        rand = dt_util.as_utc(dt_util.start_of_local_day(heute - timedelta(days=29)))
        start = max(rand, von.astimezone(UTC) - timedelta(hours=30))
        gesamt = (dt_util.utcnow() - start).total_seconds()
        assert achse(entry)["ueberwacht"] == round(gesamt)


async def test_f4_herunterfahren(hass, freezer, hass_storage) -> None:
    """Alles fällt beim Beenden weg, auch lange: kein Eintrag, auch danach nicht."""
    entry = await ab(hass, freezer, "2026-11-10T12:00:00+01:00", meldezeit=SOFORT)
    await spaeter(hass, freezer, minutes=30)
    hass.set_state(CoreState.stopping)
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STOP)
    await hass.async_block_till_done()
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=5)
    hass.set_state(CoreState.final_write)
    hass.bus.async_fire(EVENT_HOMEASSISTANT_FINAL_WRITE)
    await hass.async_block_till_done()
    datei = f"ausfallwaechter.{entry.entry_id}.verlauf"
    stand = deepcopy(hass_storage[datei]["data"])
    assert stand["ausfaelle"] == {}
    assert await hass.config_entries.async_unload(entry.entry_id)
    # Der Helfer entlädt, was es beim echten Beenden nicht gibt: Es gilt der Stand davor
    hass_storage[datei]["data"] = stand
    del hass.data[LAUF]
    hass.set_state(CoreState.not_running)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await setzen(hass, "sensor.x", "1")
    await gestartet(hass)
    await spaeter(hass, freezer, minutes=2)
    await spaeter(hass, freezer, minutes=10)
    assert entry.runtime_data.verlauf.bericht()["ampeln"] == []
    pruefen(entry, 40, 0)


async def test_f5_viele_nachkommastellen(hass, freezer) -> None:
    """Zeile, Summe und Tage weichen höchstens um eine halbe Sekunde je Ausfall ab."""
    entry = await ab(hass, freezer, "2026-11-10T20:00:00+01:00", meldezeit=SOFORT)
    wuerfel = random.Random(612)
    summe = 0.0
    for _ in range(20):
        await setzen(hass, "sensor.x", "unavailable")
        dauer = wuerfel.uniform(1, 900)
        summe += dauer
        await spaeter(hass, freezer, seconds=dauer)
        await setzen(hass, "sensor.x", "1")
        await spaeter(hass, freezer, seconds=wuerfel.uniform(1, 900))
    a = bericht(entry)
    assert a["anzahl"] == len(a["ausfaelle"]) == 20
    assert a["dauer"] == pytest.approx(summe, abs=1.1)
    assert sum(z["dauer"] for z in a["ausfaelle"]) == pytest.approx(summe, abs=10)


# --- Befunde --------------------------------------------------------------------------


@pytest.fixture
def echte_schleife(hass, freezer, monkeypatch):
    """Im Betrieb geht die Uhr der Ereignisschleife mit der Zeit mit, hier stünde sie.

    Danach richtet sich Home Assistant, wenn es verzögert speichert.
    """
    null, start = dt_util.utcnow().timestamp(), hass.loop.time()
    monkeypatch.setattr(
        hass.loop, "time", lambda: start + dt_util.utcnow().timestamp() - null
    )


@pytest.mark.parametrize("abstand", [5, 15])
async def test_b1_dauerndes_wackeln_und_absturz(
    hass, freezer, hass_storage, echte_schleife, abstand
) -> None:
    """Eine halbe Stunde lang alle paar Sekunden weg oder da, dann geht der Strom aus.

    Höchstens die letzte Minute darf fehlen. Alle 15 Sekunden klappt es.
    """
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    await profil(hass, entry, ["sensor.x"], modus="manuell", meldezeit=SOFORT)
    await spaeter(hass, freezer, seconds=30)
    male = 1800 // abstand // 2
    for _ in range(male):
        for wert in ("unavailable", "1"):
            await setzen(hass, "sensor.x", wert)
            await spaeter(hass, freezer, seconds=abstand)
    assert bericht(entry)["anzahl"] == male
    await absturz(hass, freezer, entry, hass_storage, seconds=60)
    ampeln = entry.runtime_data.verlauf.bericht()["ampeln"]
    anzahl = ampeln[0]["anzahl"] if ampeln else 0
    assert anzahl >= male - 60 // (2 * abstand)


async def test_b1_schalter_vergessen(
    hass, freezer, hass_storage, echte_schleife
) -> None:
    """Dasselbe im Hauptspeicher, schon mit der üblichen Meldezeit von fünf Minuten."""
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    await setzen(hass, "sensor.y", "1")
    await profil(hass, entry, ["sensor.x"], modus="manuell")
    await profil(hass, entry, ["sensor.y"], name="B", modus="manuell")
    await spaeter(hass, freezer, seconds=30)
    for i in range(360):
        await setzen(hass, "sensor.x", "1" if i % 2 else "unavailable")
        await spaeter(hass, freezer, seconds=5)
        if i == 10:
            await schalten(hass, "b", "off")
    await absturz(hass, freezer, entry, hass_storage, seconds=60)
    assert hass.states.get("switch.ampel_b").state == "off"


async def test_b2_quote_nie_negativ(hass, freezer) -> None:
    """Durchgehend weg, dazwischen kurz pausiert: 0 % und nicht weniger."""
    entry = await ab(hass, freezer, "2026-11-10T08:00:00+01:00", meldezeit=SOFORT)
    await setzen(hass, "sensor.x", "unavailable")
    for lang in (1, 60):
        for _ in range(205):
            await schalten(hass, "profil_a", "off")
            freezer.tick(timedelta(seconds=9))
            await schalten(hass, "profil_a", "on")
            freezer.tick(timedelta(seconds=lang))
    a = achse(entry)
    assert a["quote"] == pytest.approx(0, abs=1e-6)


async def test_b3_zeitfenster_frueher_gestellt(hass, freezer) -> None:
    """Um 8.30 Uhr auf „ab 6 Uhr“ gestellt: Davor hat trotzdem niemand aufgepasst."""
    await hass.config.async_set_time_zone("Europe/Berlin")
    freezer.move_to("2026-11-10T10:00:00+01:00")
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    zeiten = {"zeit_von": "09:00:00", "zeit_bis": "16:00:00"}
    sub = await profil(
        hass, entry, ["sensor.x"], ["offline", "zeitfenster"], zeiten, modus="manuell"
    )
    await spaeter(hass, freezer, hours=6)
    await spaeter(hass, freezer, hours=16, minutes=30)
    pruefen(entry, 360, 0)
    hass.config_entries.async_update_subentry(
        entry, sub, data={**sub.data, "zeit_von": "06:00:00"}
    )
    await hass.async_block_till_done()
    await spaeter(hass, freezer, minutes=10)
    pruefen(entry, 370, 0)


async def test_b3_nicht_rueckwirkend_rot(hass, freezer) -> None:
    """Bis 8.30 Uhr durfte er weg sein. Als Ausfall zählt es erst ab da."""
    await hass.config.async_set_time_zone("Europe/Berlin")
    freezer.move_to("2026-11-10T10:00:00+01:00")
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    zeiten = {"zeit_von": "09:00:00", "zeit_bis": "16:00:00"}
    sub = await profil(
        hass, entry, ["sensor.x"], ["offline", "zeitfenster"], zeiten, modus="manuell"
    )
    await spaeter(hass, freezer, hours=6)
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, hours=16, minutes=30)
    null = dt_util.utcnow()
    hass.config_entries.async_update_subentry(
        entry, sub, data={**sub.data, "zeit_von": "06:00:00"}
    )
    await hass.async_block_till_done()
    await spaeter(hass, freezer, minutes=10)
    assert gezaehlt(entry, "x", null) == [(0, 10)]


async def test_f6_falsches_datum_und_die_tage(hass, freezer) -> None:
    """Drei Tage lang ging das Datum vor. Liste und Zeitachse nennen denselben Tag."""
    entry = await anlegen(hass, freezer)
    await spaeter(hass, freezer, hours=1)
    await verstellen(hass, freezer, entry, days=3)
    for _ in range(3):
        await ausfall(hass, freezer, 10)
        await spaeter(hass, freezer, hours=23, minutes=50)
    await verstellen(hass, freezer, entry, days=-3)
    await takt(hass, freezer, entry, minutes=1)
    heute = dt_util.now().date()
    soll: dict[int, int] = {}
    for z in zeilen(entry):
        tag = dt_util.as_local(dt_util.parse_datetime(z["von"])).date()
        i = 29 - (heute - tag).days
        soll[i] = soll.get(i, 0) + z["dauer"]
    assert soll == {26: 600, 27: 600, 28: 600}
    assert achse(entry)["tage"] == soll
