"""Die Uhr wird verstellt. Keine Dauer darf sich dadurch ändern.

Anlass war V05 aus der Nachprüfung der 0.6.5. Weitere Fälle stehen in test_verlauf.py,
zufällige Abläufe in test_uhr_zufall.py.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from homeassistant.util import dt as dt_util

from .conftest import Verstellt
from .test_erweitert import dienst, netz  # noqa: F401
from .test_integration import (
    ampel,
    async_fire_time_changed,
    einrichten,
    fremd,  # noqa: F401
    gestartet,
    neustart,
    profil,
    setzen,
    spaeter,
)
from .test_nacht import bis, haus  # noqa: F401
from .test_quote import absturz, achse, anlegen, ausfall, pruefen
from .test_verlauf import gezaehlt, neu_laden, schalten, takt


def zeilen(entry) -> list[dict]:
    """Die gezählten Ausfälle, älteste zuerst; die Zeitachse muss dazu passen."""
    erg = [
        zeile
        for a in entry.runtime_data.verlauf.bericht()["ampeln"]
        for zeile in reversed(a["ausfaelle"])
    ]
    assert sum(z["dauer"] for z in erg) == sum(achse(entry)["tage"].values())
    return erg


def dauern(entry) -> list[float]:
    return [z["dauer"] / 60 for z in zeilen(entry)]


def entgegen(um) -> dict:
    return {einheit: -wert for einheit, wert in um.items()}


def stellen(freezer, entry, **dauer) -> None:
    """Nur die Uhr, Zeit vergeht dabei keine."""
    um = timedelta(**dauer)
    freezer.tick(um)
    Verstellt.um += um.total_seconds()


async def verstellen(hass, freezer, entry, **dauer) -> None:
    stellen(freezer, entry, **dauer)
    await takt(hass, freezer, entry)


async def zurueck(hass, freezer, entry, minuten) -> None:
    await verstellen(hass, freezer, entry, minutes=-minuten)


async def weiter(hass, freezer, entry, um=0, **dauer) -> None:
    """Zeit vergeht, und noch vor der nächsten Prüfung wird die Uhr verstellt."""
    freezer.tick(timedelta(**dauer))
    await verstellen(hass, freezer, entry, seconds=um)


async def aus_und_ein(hass, freezer, entry, **dauer) -> None:
    """Der Ausfallwächter läuft eine Weile nicht; so weit ist die Uhr danach."""
    assert await hass.config_entries.async_unload(entry.entry_id)
    freezer.tick(timedelta(**dauer))
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


@pytest.mark.parametrize("weiter", ["wieder da", "bleibt weg", "neu geladen"])
@pytest.mark.parametrize("vorher", [0, 180], ids=["seit Beginn", "nach drei Stunden"])
@pytest.mark.parametrize("rueck", [1, 5, 10, 15, 60])
async def test_ausfall(hass, freezer, rueck, vorher, weiter) -> None:
    """Auch wenn er mit der Aufzeichnung begann und die Uhr davor zurückspringt."""
    entry = await anlegen(hass, freezer)
    await spaeter(hass, freezer, minutes=vorher)
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=10)
    pruefen(entry, vorher, 10)
    freezer.tick(timedelta(minutes=-rueck))
    rot = 10
    if weiter != "wieder da":
        await takt(hass, freezer, entry)
        pruefen(entry, vorher, rot)
        for _ in range(20):
            if weiter == "neu geladen":
                await neu_laden(hass, entry)
            # Sie bleibt rot, sonst würde derselbe Ausfall zweimal gemeldet
            assert ampel(hass, "x").state == "ausfall"
            assert dauern(entry) == [rot]
            await takt(hass, freezer, entry, minutes=1)
            rot += 1
        pruefen(entry, vorher, rot)
    await setzen(hass, "sensor.x", "1")
    pruefen(entry, vorher, rot)
    assert sum(dauern(entry)) == rot
    await takt(hass, freezer, entry, minutes=90)
    await neu_laden(hass, entry)
    pruefen(entry, vorher + 90, rot)
    assert sum(dauern(entry)) == rot


@pytest.mark.parametrize("abstand", [2, 60])
@pytest.mark.parametrize("rueck", [5, 10, 15, 30])
async def test_frueherer_ausfall(hass, freezer, rueck, abstand) -> None:
    """Er zählt weder doppelt noch weniger, auch wenn es seine Uhrzeit zweimal gibt."""
    entry = await anlegen(hass, freezer)
    await spaeter(hass, freezer, minutes=60)
    await ausfall(hass, freezer, 10)
    (vorher,) = zeilen(entry)
    await spaeter(hass, freezer, minutes=abstand)
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=10)
    freezer.tick(timedelta(minutes=-rueck))
    await setzen(hass, "sensor.x", "1")
    ok = 60 + abstand
    for _ in range(2):
        erster, zweiter = zeilen(entry)
        assert dauern(entry) == [10, 10]
        pruefen(entry, ok, 20)
        assert erster == vorher  # auch wenn die Uhr noch gar nicht wieder so weit ist
        assert zweiter["von"] < zweiter["bis"]
        await neu_laden(hass, entry)
    await takt(hass, freezer, entry, hours=2)
    assert dauern(entry) == [10, 10]
    assert zeilen(entry)[0] == vorher
    pruefen(entry, ok + 120, 20)


@pytest.mark.parametrize("rueck", [2, 5, 11, 15, 40])
async def test_danach_noch_ein_ausfall(hass, freezer, rueck) -> None:
    """Womöglich zu denselben Uhrzeiten. Frühere bleiben trotzdem, wie sie sind."""
    entry = await anlegen(hass, freezer)
    await spaeter(hass, freezer, minutes=180)
    for _ in range(2):
        await ausfall(hass, freezer, 10)
        await spaeter(hass, freezer, minutes=1)
    vorher = zeilen(entry)
    await zurueck(hass, freezer, entry, rueck)
    assert zeilen(entry) == vorher
    await setzen(hass, "sensor.x", "unavailable")
    for _ in range(12):
        await takt(hass, freezer, entry, minutes=1)
    await neu_laden(hass, entry)
    await setzen(hass, "sensor.x", "1")
    assert zeilen(entry)[:2] == vorher
    assert dauern(entry) == [10, 10, 12]
    pruefen(entry, 182, 32)


async def test_zwischen_zwei_pruefungen(hass, freezer) -> None:
    """Der Taktgeber des Rechners weiß, wie viel seit der letzten wirklich verging.

    Zurückgestellt wird in drei Schritten, vorgestellt auch. Das zählt erst, wenn die
    Uhr weiter ist, als sie ohne all das wäre.
    """
    entry = await anlegen(hass, freezer)
    await setzen(hass, "sensor.x", "unavailable")
    await takt(hass, freezer, entry, minutes=10)
    for i, um in enumerate([-3, -25, -7200, 3600, 60, 3568, 20, 600], start=1):
        await weiter(hass, freezer, entry, um, seconds=10)
        (zeile,) = zeilen(entry)
        spruenge = 20 * (i >= 7) + 600 * (i >= 8)
        assert zeile["dauer"] == 600 + i * 10 + spruenge
        assert ampel(hass, "x").state == "ausfall"


async def test_gleich_danach_weg(hass, freezer, monkeypatch) -> None:
    """Noch vor der nächsten Prüfung: Er beginnt nicht schon beim ersten Mal."""
    entry = await anlegen(hass, freezer)
    await spaeter(hass, freezer, minutes=180)
    freezer.tick(timedelta(seconds=3))
    stellen(freezer, entry, minutes=-10)
    null = dt_util.utcnow()
    with monkeypatch.context() as m:
        # Zwischen einer Meldung und ihrer Prüfung vergeht immer etwas Zeit
        m.setattr(dt_util, "utcnow", lambda: null + timedelta(milliseconds=2))
        await setzen(hass, "sensor.x", "unavailable")
    await takt(hass, freezer, entry, minutes=8)
    assert gezaehlt(entry, "x", null) == [(0, 8)]


@pytest.mark.parametrize("rueck", [1, 5, 10, 15, 60])
async def test_pause(hass, freezer, rueck) -> None:
    """Ausgeschaltet bleibt ausgeschaltet; was davor war, wird davon nicht verdrängt."""
    entry = await anlegen(hass, freezer)
    await spaeter(hass, freezer, minutes=20)
    await ausfall(hass, freezer, 10)
    await schalten(hass, "profil_a", "off")
    await spaeter(hass, freezer, minutes=10)
    await zurueck(hass, freezer, entry, rueck)
    pruefen(entry, 20, 10)
    await takt(hass, freezer, entry, minutes=5)
    await schalten(hass, "profil_a", "on")
    pruefen(entry, 20, 10)
    ((pause,),) = entry.runtime_data.verlauf._pausen.values()
    von, bis = (dt_util.parse_datetime(pause[z]) for z in ("von", "bis"))
    assert bis - von == timedelta(minutes=15)
    await takt(hass, freezer, entry, minutes=30)
    pruefen(entry, 50, 10)


@pytest.mark.parametrize("ab", [1, 60], ids=["gleich am Anfang", "später, neu_laden"])
@pytest.mark.parametrize("rueck", [2, 3, 4, 60])
async def test_noch_nicht_rot(hass, freezer, rueck, ab) -> None:
    """Drei Minuten fehlt das Gerät schon, gemeldet wird es nach fünf.

    Daran ändert die Uhr nichts, auch wenn es nach ihr erst später verschwindet.
    """
    entry = await anlegen(hass, freezer)
    await spaeter(hass, freezer, minutes=ab)
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=3)
    await zurueck(hass, freezer, entry, rueck)
    if ab == 60:
        await neu_laden(hass, entry)
    await takt(hass, freezer, entry, seconds=119)
    assert ampel(hass, "x").state == "gestoert"
    seit = dt_util.utcnow() - timedelta(minutes=3, seconds=119)
    assert ampel(hass, "x").attributes["seit"] == seit
    await takt(hass, freezer, entry, seconds=1)
    assert ampel(hass, "x").state == "ausfall"
    await takt(hass, freezer, entry, minutes=8)
    assert dauern(entry) == [13]
    pruefen(entry, ab, 13)


async def test_noch_nicht_rot_zwei_anzeiger(hass, freezer, fremd) -> None:  # noqa: F811
    """Weg ist die Integration erst, seit auch der zweite fehlt, also seit 3 Minuten."""
    entry = await einrichten(hass)
    anzeiger = ["sensor.dach_a", "sensor.dach_b"]
    await profil(hass, entry, anzeiger, zweck="integration", modus="manuell")
    (name,) = (a.name for a in entry.runtime_data.ampeln.values())
    await spaeter(hass, freezer, minutes=60)
    for entity_id, minuten in zip(anzeiger, (10, 3), strict=True):
        await setzen(hass, entity_id, "unavailable")
        await spaeter(hass, freezer, minutes=minuten)
    await zurueck(hass, freezer, entry, 30)
    await takt(hass, freezer, entry, minutes=10)
    assert gezaehlt(entry, name, dt_util.utcnow()) == [(-13, 0)]


async def test_noch_nicht_rot_nach_dem_switch(hass, freezer, netz) -> None:  # noqa: F811
    """Seit drei Minuten ist der Switch wieder da, der Accesspoint aber nicht."""
    for name in ("switch", "ap"):
        await setzen(hass, f"sensor.{name}", "unavailable")
    await spaeter(hass, freezer, minutes=20)
    await setzen(hass, "sensor.switch", "1")
    await spaeter(hass, freezer, minutes=3)
    await zurueck(hass, freezer, netz, 10)
    for minuten, state in ((1, "gestoert"), (1, "ausfall"), (8, "ausfall")):
        await takt(hass, freezer, netz, minutes=minuten)
        assert ampel(hass, "ap").state == state
    assert gezaehlt(netz, "ap", dt_util.utcnow()) == [(-13, 0)]


@pytest.mark.parametrize("dazwischen", [0, 5])
async def test_zweimal_dieselbe_uhrzeit(hass, freezer, dazwischen) -> None:
    """Beide Male war das Gerät ab 13:00 Uhr weg. Es sind trotzdem zwei Ausfälle."""
    entry = await anlegen(hass, freezer)
    await spaeter(hass, freezer, minutes=60)
    beginn = dt_util.utcnow()
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=10)
    await zurueck(hass, freezer, entry, 10 + dazwischen)
    await setzen(hass, "sensor.x", "1")
    await takt(hass, freezer, entry, minutes=dazwischen)
    assert dt_util.utcnow() == beginn
    await setzen(hass, "sensor.x", "unavailable")
    await takt(hass, freezer, entry, minutes=10)
    for _ in range(2):
        assert dauern(entry) == [10, 10]
        pruefen(entry, 60 + dazwischen, 20)
        await neu_laden(hass, entry)


async def test_zeitfenster(hass, freezer) -> None:
    """Es öffnet um 13:00 Uhr, und fünf Minuten später noch einmal."""
    zeiten = {"zeit_von": "13:00:00", "zeit_bis": "18:00:00"}
    pruefungen = ["offline", "zeitfenster"]
    entry = await anlegen(hass, freezer, pruefungen=pruefungen, details=zeiten)
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=70)
    pruefen(entry, 0, 10)
    await zurueck(hass, freezer, entry, 15)
    assert ampel(hass, "x").state == "pause"
    await takt(hass, freezer, entry, minutes=25)
    assert dauern(entry) == [10, 20]
    pruefen(entry, 0, 30)


async def test_vor_die_nacht(hass, freezer, haus) -> None:  # noqa: F811
    """Eben durfte es noch weg sein: Es bekommt die volle Meldezeit."""
    await dienst(hass, "nachts_offline", "sensor.ampel_growatt", normal=True)
    await setzen(hass, "sensor.growatt", "unavailable")
    await bis(hass, freezer, "2030-12-27T18:00:00+01:00")
    assert ampel(hass, "growatt").attributes["grund"] == "geplant_offline"
    await verstellen(hass, freezer, haus, hours=-4)
    a = ampel(hass, "growatt")
    assert (a.state, a.attributes["seit"]) == ("gestoert", dt_util.utcnow())
    await takt(hass, freezer, haus, minutes=5)
    assert ampel(hass, "growatt").state == "ausfall"


@pytest.mark.parametrize("laden", [False, True], ids=["durchgehend", "neu_laden"])
async def test_zeitfenster_eben_erst_offen(hass, freezer, laden) -> None:
    """Seit 13:05 Uhr weg, um 13:30 Uhr ist es wieder 13:02 Uhr: Rot bleibt rot."""
    zeiten = {"zeit_von": "13:00:00", "zeit_bis": "18:00:00"}
    pruefungen = ["offline", "zeitfenster"]
    entry = await anlegen(hass, freezer, pruefungen=pruefungen, details=zeiten)
    await spaeter(hass, freezer, minutes=65)
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=25)
    await zurueck(hass, freezer, entry, 28)
    for minuten in (25, 35):
        if laden:
            await neu_laden(hass, entry)
        assert ampel(hass, "x").state == "ausfall"
        assert dauern(entry) == [minuten]
        pruefen(entry, 5, minuten)
        await takt(hass, freezer, entry, minutes=10)


async def test_laengere_meldezeit(hass, freezer) -> None:
    """Der Ausfall war schon abgeschlossen, geht nach dem Zurückstellen aber weiter."""
    entry = await anlegen(hass, freezer)
    await spaeter(hass, freezer, minutes=60)
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=10)
    schalter = "switch.ampel_profil_a"
    await dienst(hass, "zeiten", schalter, meldezeit={"minutes": 30})
    assert ampel(hass, "x").state == "gestoert"
    await zurueck(hass, freezer, entry, 5)
    assert dauern(entry) == [10]
    await takt(hass, freezer, entry, minutes=30)
    assert ampel(hass, "x").state == "ausfall"
    for _ in range(2):
        assert dauern(entry) == [40]
        pruefen(entry, 60, 40)
        await neu_laden(hass, entry)


@pytest.mark.anlernen
async def test_waehrenddessen_angelernt(hass, freezer) -> None:
    """Wie oben, nur wird er erst wieder rot, als schon angelernt wird.

    Der Ausfall endet dann rückwirkend mit dem Beginn des Lernens, nach zwölf Minuten.
    """
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    await profil(hass, entry, ["sensor.x"], modus="manuell", aussetzer_lernen=True)
    schalter = "switch.ampel_profil_a"
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=10)
    await dienst(hass, "zeiten", schalter, meldezeit={"minutes": 30})
    await spaeter(hass, freezer, minutes=2)
    await dienst(hass, "lernmodus", schalter, modus="lernen")
    await spaeter(hass, freezer, minutes=3)
    await zurueck(hass, freezer, entry, 2)
    await takt(hass, freezer, entry, minutes=20)
    assert dauern(entry) == [12]


async def test_kurze_pausen(hass, freezer) -> None:
    """Zusammengelegt werden nur solche, die nach derselben Uhr notiert sind."""
    entry = await anlegen(hass, freezer)
    for rueck in (0, 5, 5):
        await zurueck(hass, freezer, entry, rueck)
        for _ in range(3):
            await takt(hass, freezer, entry, seconds=57)
            await schalten(hass, "profil_a", "off")
            freezer.tick(timedelta(seconds=3))
            await schalten(hass, "profil_a", "on")
        await takt(hass, freezer, entry, seconds=600)
    assert achse(entry)["ueberwacht"] == 9 * 57 + 3 * 600
    (pausen,) = entry.runtime_data.verlauf._pausen.values()
    assert len(pausen) == 3


async def test_kurze_pausen_und_ein_sprung(hass, freezer) -> None:
    """Der Eintrag für alle reicht über den Sprung, auch wenn der wieder wegfällt."""
    entry = await anlegen(hass, freezer)
    for um in (0, 10, -10):
        await verstellen(hass, freezer, entry, minutes=um)
        await takt(hass, freezer, entry, minutes=10)
        await schalten(hass, "profil_a", "off")
        freezer.tick(timedelta(seconds=6))
        await schalten(hass, "profil_a", "on")
    (pausen,) = entry.runtime_data.verlauf._pausen.values()
    anfang = dt_util.utcnow() - timedelta(minutes=20, seconds=18)
    assert [p.get("seit") for p in pausen] == [anfang.isoformat()]
    assert achse(entry)["ueberwacht"] == 30 * 60


async def test_immer_wieder(hass, freezer) -> None:
    entry = await anlegen(hass, freezer)
    await spaeter(hass, freezer, minutes=30)
    ok, rot = 30, 0
    for rueck in (5, 5, 40, 1, 12, 90, 7):
        await setzen(hass, "sensor.x", "unavailable")
        await takt(hass, freezer, entry, minutes=10)
        await zurueck(hass, freezer, entry, rueck)
        await takt(hass, freezer, entry, minutes=6)
        await setzen(hass, "sensor.x", "1")
        await takt(hass, freezer, entry, minutes=3)
        await zurueck(hass, freezer, entry, rueck / 2)
        await takt(hass, freezer, entry, minutes=4)
        ok, rot = ok + 7, rot + 16
        pruefen(entry, ok, rot)
        assert sum(dauern(entry)) == rot


async def test_nachgeregelt(hass, freezer) -> None:
    """Hält der Rechner seine Uhr mit winzigen Schritten richtig, stimmt sie einfach."""
    entry = await anlegen(hass, freezer)
    beginn = dt_util.utcnow()
    await spaeter(hass, freezer, minutes=60)
    await setzen(hass, "sensor.x", "unavailable")
    for _ in range(600):
        await takt(hass, freezer, entry, seconds=10)
        await takt(hass, freezer, entry, milliseconds=-400)
    vergangen = dt_util.utcnow() - beginn
    assert vergangen == timedelta(minutes=60, seconds=600 * 9.6)
    pruefen(entry, 60, 96)
    assert dauern(entry) == [96]
    assert entry.runtime_data.verlauf._spruenge == []


async def hin_und_her(hass, freezer, entry, dauer) -> None:
    for vorzeichen in (1, -1):
        um = {einheit: vorzeichen * wert for einheit, wert in dauer.items()}
        await verstellen(hass, freezer, entry, **um)


danach_auch_noch = pytest.mark.parametrize(
    "danach",
    [{"milliseconds": 400}, {"days": 300}],
    ids=["nachgeregelt", "falsches Datum"],
)


@danach_auch_noch
async def test_gleich_nach_dem_zurueckstellen(hass, freezer, danach) -> None:
    """Der Ausfall endete nach der alten Uhr um 13:18, jetzt ist es erst 13:15."""
    entry = await anlegen(hass, freezer)
    await spaeter(hass, freezer, minutes=70)
    await ausfall(hass, freezer, 8)
    await schalten(hass, "profil_a", "off")
    await spaeter(hass, freezer, minutes=1)
    await schalten(hass, "profil_a", "on")
    await zurueck(hass, freezer, entry, 4)
    vorher = zeilen(entry)
    await hin_und_her(hass, freezer, entry, danach)
    assert zeilen(entry) == vorher
    pruefen(entry, 70, 8)


@danach_auch_noch
async def test_profil_juenger_als_der_sprung(hass, freezer, danach) -> None:
    """Vor seinem Anlegen wurde nicht überwacht, egal was die Uhr seitdem macht."""
    entry = await anlegen(hass, freezer)
    await spaeter(hass, freezer, minutes=60)
    await setzen(hass, "sensor.y", "1")
    await profil(hass, entry, ["sensor.y"], name="B", modus="manuell")
    await takt(hass, freezer, entry, minutes=3)
    await zurueck(hass, freezer, entry, 10)
    await hin_und_her(hass, freezer, entry, danach)
    await takt(hass, freezer, entry, minutes=20)
    pruefen(entry, 23, 0, "y")
    pruefen(entry, 83, 0)


async def test_ueber_mitternacht(hass, freezer) -> None:
    """Um 0:05 ist wieder 23:55 Uhr: Der alte Tag wird eine Viertelstunde länger."""
    entry = await anlegen(hass, freezer)
    await spaeter(hass, freezer, hours=11, minutes=50)
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=10)
    await spaeter(hass, freezer, minutes=5)
    verlauf = entry.runtime_data.verlauf
    assert achse(entry)["tage"] == {28: 600, 29: 300}
    assert verlauf.bericht()["zeitachse"]["heute"] == "2030-01-02"
    await zurueck(hass, freezer, entry, 10)
    assert achse(entry)["tage"] == {29: 900}
    assert verlauf.bericht()["zeitachse"]["heute"] == "2030-01-01"
    await takt(hass, freezer, entry, minutes=7)
    await setzen(hass, "sensor.x", "1")
    assert achse(entry)["tage"] == {28: 1200, 29: 120}
    pruefen(entry, 11 * 60 + 50, 22)


async def test_tage_danach(hass, freezer) -> None:
    """Ging die Uhr nur eine Weile vor, gelten für die Tage wieder die alten Grenzen.

    Auch wenn sie währenddessen schon einmal ein wenig zurückgestellt wurde.
    """
    entry = await anlegen(hass, freezer)
    await spaeter(hass, freezer, minutes=60)
    for um in (2 * 24 * 60, -5, 5 - 2 * 24 * 60):
        await verstellen(hass, freezer, entry, minutes=um)
        await takt(hass, freezer, entry, minutes=5)
    await takt(hass, freezer, entry, hours=10, minutes=35)
    await setzen(hass, "sensor.x", "unavailable")  # von 23:50 bis 0:15 Uhr
    await takt(hass, freezer, entry, minutes=25)
    assert achse(entry)["tage"] == {28: 600, 29: 900}


async def test_tage_davor(hass, freezer) -> None:
    """Was an früheren Tagen war, bleibt an diesen Tagen."""
    entry = await anlegen(hass, freezer)
    await spaeter(hass, freezer, hours=12)
    await schalten(hass, "profil_a", "off")  # den ganzen 2. Januar
    await spaeter(hass, freezer, days=1)
    await schalten(hass, "profil_a", "on")
    await spaeter(hass, freezer, hours=23, minutes=50)
    await ausfall(hass, freezer, 25)
    await spaeter(hass, freezer, hours=5)
    vorher = achse(entry)
    assert (vorher["ohne"], vorher["tage"]) == ([*range(26), 27], {28: 600, 29: 900})
    for rueck in (15, 120):
        await zurueck(hass, freezer, entry, rueck)
        for _ in range(2):
            assert {**achse(entry), "seit": vorher["seit"]} == vorher
            await neu_laden(hass, entry)


@pytest.mark.parametrize("rueck", [5, 10, 15, 600])
async def test_neustart(hass, freezer, hass_storage, rueck) -> None:
    """Nach dem Start geht die Uhr nach. Was vorher bekannt war, bleibt es."""
    entry = await anlegen(hass, freezer)
    await spaeter(hass, freezer, minutes=180)
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=10)
    await neustart(hass, entry, hass_storage)
    stellen(freezer, entry, minutes=-rueck)
    await gestartet(hass)
    await takt(hass, freezer, entry, minutes=2, seconds=30)
    pruefen(entry, 180, 10)
    await setzen(hass, "sensor.x", "1")
    assert dauern(entry) == [12.5]  # der Start zählt mit, wie nach jedem Neustart
    # Bei der ersten Prüfung war das Gerät noch da, seit dem Ende der Anlaufzeit nicht
    await setzen(hass, "sensor.x", "unavailable")
    await takt(hass, freezer, entry, minutes=20)
    assert dauern(entry) == [12.5, 20]
    pruefen(entry, 180, 30)


async def test_neustart_danach(hass, freezer, hass_storage) -> None:
    """War Home Assistant eine Stunde aus, bleibt die Uhr trotzdem zurückgestellt."""
    entry = await anlegen(hass, freezer)
    for rueck in (5, 0):
        await takt(hass, freezer, entry, minutes=60)
        await setzen(hass, "sensor.x", "unavailable")
        await takt(hass, freezer, entry, minutes=10)
        await setzen(hass, "sensor.x", "1")
        await zurueck(hass, freezer, entry, rueck)
    vorher = zeilen(entry)
    await neustart(hass, entry, hass_storage)
    stellen(freezer, entry, hours=1)
    await gestartet(hass)
    await takt(hass, freezer, entry, minutes=2)
    assert zeilen(entry) == vorher
    pruefen(entry, 120, 20)


async def test_beim_neustart_schon_weg(hass, freezer, hass_storage) -> None:
    """Gezählt wird ab dem Ende der Anlaufzeit, auch wenn die Prüfung später kommt."""
    entry = await anlegen(hass, freezer)
    await spaeter(hass, freezer, minutes=180)
    await neustart(hass, entry, hass_storage)
    stellen(freezer, entry, minutes=-60)
    await setzen(hass, "sensor.x", "unavailable")
    await gestartet(hass)
    await takt(hass, freezer, entry, minutes=2, seconds=30)
    await takt(hass, freezer, entry, minutes=9, seconds=30)
    assert dauern(entry) == [10]


@pytest.mark.anlernen
@pytest.mark.parametrize("wie", ["neu_laden", "neustart", "absturz"])
async def test_eben_erst_angelernt(hass, freezer, hass_storage, wie) -> None:
    """Ab da zählt die Quote. Das steht in einer anderen Datei als der Verlauf.

    Auch wenn erst beim Beenden auffällt, dass die Uhr zurückgestellt wurde, müssen
    beide danach zusammenpassen.
    """
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    await profil(hass, entry, ["sensor.x"], aussetzer_lernen=True)
    await spaeter(hass, freezer, hours=24)
    await spaeter(hass, freezer, minutes=4)
    pruefen(entry, 4, 0)
    freezer.tick(timedelta(minutes=-10))
    if wie == "neu_laden":
        await neu_laden(hass, entry)
    elif wie == "neustart":
        await neustart(hass, entry, hass_storage)
        assert entry.runtime_data.lauf.sauber
        await gestartet(hass)
        await takt(hass, freezer, entry, minutes=2)
    else:
        await takt(hass, freezer, entry)
        await spaeter(hass, freezer, seconds=15)  # inzwischen ist es gespeichert
        await absturz(hass, freezer, entry, hass_storage, hours=1)
    pruefen(entry, 4, 0)
    await takt(hass, freezer, entry, minutes=20)
    pruefen(entry, 24, 0)


async def test_absturz_danach(hass, freezer, hass_storage) -> None:
    """Dass die Uhr vorging, wird gleich gesichert und nicht erst mit dem Puls."""
    entry = await anlegen(hass, freezer)
    for sekunden in (3600, 15, 600):  # der letzte Puls ist da zehn Minuten her
        await spaeter(hass, freezer, seconds=sekunden)
    await zurueck(hass, freezer, entry, 5)
    await spaeter(hass, freezer, seconds=15)
    await absturz(hass, freezer, entry, hass_storage, hours=1)
    pruefen(entry, 70.25, 0)


# --- Während Home Assistant anläuft ---------------------------------------------------


@pytest.mark.parametrize("vor", [30, 24 * 60])
async def test_neustart_davor_zurueck(hass, freezer, hass_storage, vor) -> None:
    """Bis 0.6.5 blieben die Ampeln dann so lange grau, wie die Uhr vorging."""
    entry = await anlegen(hass, freezer)
    await neustart(hass, entry, hass_storage)
    await gestartet(hass)
    await spaeter(hass, freezer, minutes=5)
    assert ampel(hass, "x").state == "ok"
    freezer.tick(timedelta(minutes=-vor))
    await setzen(hass, "sensor.x", "unavailable")
    for state in ("gestoert", "ausfall"):
        assert ampel(hass, "home_assistant").state == "laeuft"
        assert ampel(hass, "x").state == state
        await takt(hass, freezer, entry, minutes=5)
    assert dauern(entry) == [10]


@pytest.mark.parametrize("wieder_da", [False, True], ids=["bleibt weg", "lädt noch"])
@pytest.mark.parametrize("wann", ["vor dem Ende des Starts", "danach"])
@pytest.mark.parametrize(
    "um",
    [{"hours": 1}, {"days": 300}, {"hours": -1}, {"days": -300}],
    ids=["ging nach", "altes Datum", "ging vor", "Datum in der Zukunft"],
)
async def test_neustart_mittendrin_gestellt(
    hass, freezer, hass_storage, monkeypatch, *, um, wann, wieder_da
) -> None:
    """Oft bekommt ein Rechner die richtige Uhrzeit erst, während alles anläuft.

    Die Anlaufzeit dauert trotzdem zwei Minuten. Bis 0.6.5 war sie auf einmal vorbei und
    alles gemeldet, was bloß noch lud. Oder sie nahm lange kein Ende.
    """
    # Freezegun ließe den Zeitgeber mitspringen
    waechter = "custom_components.ausfallwaechter.waechter"
    monkeypatch.setattr(f"{waechter}.async_call_later", lambda *_: lambda: None)
    entry = await anlegen(hass, freezer)
    await spaeter(hass, freezer, minutes=60)
    await neustart(hass, entry, hass_storage)
    stellen(freezer, entry, minutes=30)  # so lange war alles aus
    stellen(freezer, entry, **entgegen(um))
    await setzen(hass, "sensor.x", "unavailable")
    if wann != "danach":
        stellen(freezer, entry, **um)
    await gestartet(hass)
    await takt(hass, freezer, entry, seconds=30)
    if wann == "danach":
        await verstellen(hass, freezer, entry, **um)
    await takt(hass, freezer, entry, seconds=30)
    assert ampel(hass, "x").state == "start"
    if wieder_da:
        await setzen(hass, "sensor.x", "1")
    await takt(hass, freezer, entry, seconds=60)
    assert ampel(hass, "x").state == ("ok" if wieder_da else "gestoert")
    await takt(hass, freezer, entry, minutes=5)
    assert ampel(hass, "x").state == ("ok" if wieder_da else "ausfall")
    assert dauern(entry) == ([] if wieder_da else [5])
    pruefen(entry, 65 if wieder_da else 60, 0 if wieder_da else 5)


@pytest.mark.parametrize("wann", [60, 121, 3600])
async def test_neustart_dann_zwei_stunden_zurueck(
    hass, freezer, hass_storage, wann
) -> None:
    """Bis vor den Start: Überwacht wird trotzdem weiter, auch nach dem Neuladen."""
    entry = await einrichten(hass)
    for name in "xyz":
        await setzen(hass, f"sensor.{name}", "1")
    await profil(hass, entry, ["sensor.x", "sensor.y"])
    still = {"unveraendert_seit": {"minutes": 10}}
    await profil(hass, entry, ["sensor.z"], ["unveraendert"], still, name="Still")
    await neustart(hass, entry, hass_storage)
    await gestartet(hass)
    await setzen(hass, "sensor.x", "unavailable")
    await takt(hass, freezer, entry, seconds=wann)
    await verstellen(hass, freezer, entry, hours=-2)
    await takt(hass, freezer, entry, seconds=max(120 - wann, 0))
    assert ampel(hass, "home_assistant").state == "laeuft"
    for _ in range(2):
        assert ampel(hass, "x").state == ("ausfall" if wann == 3600 else "gestoert")
        assert ampel(hass, "y").state == "ok"
        await neu_laden(hass, entry)
    await setzen(hass, "sensor.y", "unavailable")
    await setzen(hass, "sensor.z", "2")
    await takt(hass, freezer, entry, minutes=5)
    assert [ampel(hass, n).state for n in "xyz"] == ["ausfall", "ausfall", "ok"]
    await takt(hass, freezer, entry, minutes=5)
    assert ampel(hass, "z").attributes["grund"] == "unveraendert"


async def test_neustart_mit_zeitgeber(hass, freezer, hass_storage) -> None:
    """Die Anlaufzeit endet pünktlich, auch wenn die Uhr zurückgestellt wurde."""
    entry = await anlegen(hass, freezer)
    await neustart(hass, entry, hass_storage)
    await gestartet(hass)
    freezer.tick(timedelta(hours=-2))
    assert ampel(hass, "home_assistant").state == "laeuft_an"
    # Der Zeitgeber hängt nicht an der Uhr und ist deshalb jetzt dran
    async_fire_time_changed(hass, fire_all=True)
    await hass.async_block_till_done()
    assert ampel(hass, "home_assistant").state == "laeuft"
    assert entry.runtime_data.lauf.gestartet <= dt_util.utcnow()


# --- Und wieder zurück ----------------------------------------------------------------

lange = pytest.mark.parametrize(
    "um",
    [{"minutes": 20}, {"hours": 6}, {"days": 300}],
    ids=["zwanzig Minuten", "sechs Stunden", "falsches Datum"],
)


@pytest.mark.parametrize("wie_lange", [10, 180])
@lange
@pytest.mark.parametrize("zuerst", ["vor", "zurück"])
async def test_nur_voruebergehend(hass, freezer, zuerst, um, wie_lange) -> None:
    """Geht die Uhr eine Weile falsch, ist danach alles so, als wäre nichts gewesen."""
    entry = await anlegen(hass, freezer)
    await spaeter(hass, freezer, minutes=180)
    await ausfall(hass, freezer, 10)
    (vorher,) = zeilen(entry)
    await spaeter(hass, freezer, minutes=60)
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=10)
    um = um if zuerst == "vor" else entgegen(um)
    await verstellen(hass, freezer, entry, **um)
    for _ in range(2):
        await takt(hass, freezer, entry, minutes=wie_lange / 2)
        await neu_laden(hass, entry)
    await verstellen(hass, freezer, entry, **entgegen(um))
    await takt(hass, freezer, entry, minutes=5)
    assert ampel(hass, "x").state == "ausfall"
    assert zeilen(entry)[0] == vorher
    rot = 10 + 10 + wie_lange + 5
    assert sum(dauern(entry)) == rot
    pruefen(entry, 240, rot)
    await setzen(hass, "sensor.x", "1")
    await takt(hass, freezer, entry, minutes=30)
    pruefen(entry, 270, rot)


@pytest.mark.parametrize("laden", [False, True], ids=["durchgehend", "neu_laden"])
@pytest.mark.parametrize("um", [-10, -90, -3 * 24 * 60, 10, 90, 365 * 24 * 60])
async def test_in_der_zwischenzeit(hass, freezer, um, laden) -> None:
    """Auch was begann oder endete, während sie falsch ging, stimmt danach.

    Verglichen werden Minuten seit dem Einrichten, Tag, überwachte Zeit und Quote.
    """
    entry = await anlegen(hass, freezer)
    null = dt_util.utcnow()
    for name in ("y", "z"):
        await setzen(hass, f"sensor.{name}", "1")
        await profil(hass, entry, [f"sensor.{name}"], modus="manuell", name=name)
    await takt(hass, freezer, entry, minutes=60)
    await ausfall(hass, freezer, 10)
    await takt(hass, freezer, entry, minutes=10)
    await setzen(hass, "sensor.x", "unavailable")
    await takt(hass, freezer, entry, minutes=10)
    await verstellen(hass, freezer, entry, minutes=um)  # ab hier geht sie falsch
    await schalten(hass, "z", "off")
    await takt(hass, freezer, entry, minutes=5)
    await setzen(hass, "sensor.y", "unavailable")
    if laden:
        await neu_laden(hass, entry)
    await takt(hass, freezer, entry, minutes=10)
    assert ampel(hass, "x").state == ampel(hass, "y").state == "ausfall"
    await weiter(hass, freezer, entry, -um * 60, minutes=5)  # und jetzt wieder richtig
    await schalten(hass, "z", "on")
    assert dt_util.utcnow() == null + timedelta(minutes=110)
    await takt(hass, freezer, entry, minutes=10)
    for name in ("x", "y"):
        await setzen(hass, f"sensor.{name}", "1")
    if laden:
        await neu_laden(hass, entry)
    assert gezaehlt(entry, "x", null) == [(60, 70), (80, 120)]
    assert gezaehlt(entry, "y", null) == [(95, 120)]
    for name, ok, rot in (("x", 70, 50), ("y", 95, 25), ("z", 100, 0)):
        pruefen(entry, ok, rot, name)
        assert achse(entry, name)["tage"] == ({29: rot * 60} if rot else {})
        assert achse(entry, name)["seit"] == null.isoformat()


async def test_neustart_zweimal_ein_jahr_vor(hass, freezer, hass_storage) -> None:
    """Was beim ersten Mal war, spielt beim zweiten keine Rolle mehr."""
    entry = await anlegen(hass, freezer)
    null = dt_util.utcnow()
    await spaeter(hass, freezer, minutes=60)
    await ausfall(hass, freezer, 10)
    vorsprung = timedelta(days=365)
    for _ in range(2):
        aus = vorsprung + timedelta(hours=8)
        await neustart(hass, entry, hass_storage, aus=lambda t=aus: freezer.tick(t))
        await gestartet(hass)
        await takt(hass, freezer, entry, minutes=2)
        # Zuerst nur zwei Tage zu wenig, dann den Rest
        await takt(hass, freezer, entry, minutes=30)
        await verstellen(hass, freezer, entry, days=-363)
        await takt(hass, freezer, entry, hours=5)
        await verstellen(hass, freezer, entry, days=-2)
        assert gezaehlt(entry, "x", null) == [(60, 70)]
        assert achse(entry)["seit"] == null.isoformat()
    pruefen(entry, 60 + 2 * 330, 10)


async def test_neustart_zweimal_mit_falschem_datum(hass, freezer, hass_storage) -> None:
    """Es war schon beim vorletzten Start falsch. Danach geht sie noch kurz vor.

    Wird nur zum Teil vorgestellt, geht es an derselben Stelle wieder zurück.
    """
    entry = await anlegen(hass, freezer)
    null = dt_util.utcnow()
    await spaeter(hass, freezer, minutes=60)
    await ausfall(hass, freezer, 10)
    for aus in (timedelta(days=365), timedelta()):
        await neustart(hass, entry, hass_storage, aus=lambda t=aus: freezer.tick(t))
        await gestartet(hass)
        await takt(hass, freezer, entry, minutes=2)
        await takt(hass, freezer, entry, minutes=100)
    for um in (-365 * 24 * 60, 60, -20, -40):
        await verstellen(hass, freezer, entry, minutes=um)
        await takt(hass, freezer, entry, minutes=90)
    assert gezaehlt(entry, "x", null) == [(60, 70)]
    assert achse(entry)["seit"] == null.isoformat()


async def test_neustart_nach_einem_tag_voller_spruenge(
    hass, freezer, hass_storage
) -> None:
    """Was da an der Lücke des Starts geändert wurde, gilt beim nächsten Mal nicht."""
    entry = await anlegen(hass, freezer)
    null = dt_util.utcnow()
    await spaeter(hass, freezer, minutes=60)
    await ausfall(hass, freezer, 10)
    await neustart(hass, entry, hass_storage)
    await gestartet(hass)
    await takt(hass, freezer, entry, minutes=2)
    for stunden in (48, -16, -32):
        await takt(hass, freezer, entry, minutes=30)
        await verstellen(hass, freezer, entry, hours=stunden)
    aus = timedelta(days=365, hours=8)
    await neustart(hass, entry, hass_storage, aus=lambda: freezer.tick(aus))
    await gestartet(hass)
    await takt(hass, freezer, entry, minutes=2)
    await takt(hass, freezer, entry, hours=5)
    await verstellen(hass, freezer, entry, days=-365)
    assert gezaehlt(entry, "x", null) == [(60, 70)]
    assert achse(entry)["seit"] == null.isoformat()


@pytest.mark.parametrize(("schritte", "minuten"), [([180], 181), ([120, -120], 1)])
async def test_eingeschaltet_nach_einem_stillstand(
    hass, freezer, schritte, minuten
) -> None:
    """Stand der Rechner still, fehlt das Gerät so viel länger. Ging bloß die Uhr vor,
    dann nicht.
    """
    entry = await anlegen(hass, freezer)
    await spaeter(hass, freezer, minutes=60)
    await schalten(hass, "profil_a", "off")
    await setzen(hass, "sensor.x", "unavailable")
    await takt(hass, freezer, entry, minutes=1)
    for um in schritte:
        await verstellen(hass, freezer, entry, minutes=um)
    await schalten(hass, "profil_a", "on")
    a = ampel(hass, "x")
    assert a.state == ("ausfall" if minuten > 5 else "gestoert")
    assert a.attributes["seit"] == dt_util.utcnow() - timedelta(minutes=minuten)


@pytest.mark.parametrize("schritte", [[90, -30, -60], [-90, 30, 60]], ids=str)
async def test_in_mehreren_schritten(hass, freezer, schritte) -> None:
    """Dazwischen vergehen Stunden, es bleibt aber derselbe Tag."""
    entry = await anlegen(hass, freezer)
    null = dt_util.utcnow()
    await spaeter(hass, freezer, minutes=60)
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=10)
    for um in schritte:
        await verstellen(hass, freezer, entry, minutes=um)
        await takt(hass, freezer, entry, minutes=200)
    assert gezaehlt(entry, "x", null) == [(60, 670)]
    assert achse(entry)["seit"] == null.isoformat()
    pruefen(entry, 60, 610)


async def test_halb_zurueck_und_noch_einmal(hass, freezer) -> None:
    """Vom Sprung bleibt am Ende eine Lücke von fünf Minuten."""
    entry = await anlegen(hass, freezer)
    await spaeter(hass, freezer, minutes=60)
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=10)
    await verstellen(hass, freezer, entry, minutes=20)
    await takt(hass, freezer, entry, minutes=5)
    await verstellen(hass, freezer, entry, minutes=-10)
    await takt(hass, freezer, entry, minutes=60)
    assert dauern(entry) == [85]
    await verstellen(hass, freezer, entry, minutes=-5)
    assert dauern(entry) == [80]
    pruefen(entry, 60, 75)


@pytest.mark.parametrize("genau", [-30, 0, 30])
async def test_ungefaehr_so_weit_zurueck(hass, freezer, genau) -> None:
    """Von Hand trifft man es nicht genau. Falsch bleibt höchstens der Rest."""
    entry = await anlegen(hass, freezer)
    await spaeter(hass, freezer, minutes=60)
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=10)
    await verstellen(hass, freezer, entry, hours=1)
    await takt(hass, freezer, entry, hours=3)
    await verstellen(hass, freezer, entry, hours=-1, seconds=genau)
    (dauer,) = dauern(entry)
    assert dauer == 190 + max(genau, 0) / 60
    pruefen(entry, 60, 190)


@pytest.mark.parametrize("nach", [15, 30, 600])
async def test_ausgeschaltet_und_alte_zeit(hass, freezer, nach) -> None:
    """Zwanzig Minuten war der Ausfallwächter aus, und danach geht die Uhr nach."""
    entry = await anlegen(hass, freezer)
    await spaeter(hass, freezer, minutes=60)
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=10)
    await aus_und_ein(hass, freezer, entry, minutes=20 - nach)
    await takt(hass, freezer, entry, minutes=7)
    await verstellen(hass, freezer, entry, minutes=nach)
    await takt(hass, freezer, entry, minutes=3)
    assert sum(dauern(entry)) == 40
    pruefen(entry, 60, 20)


@pytest.mark.parametrize("schritte", [[-20, 20], [-20, 5, 15], [30, -30]], ids=str)
async def test_eben_erst_weg_und_eingeschaltet(hass, freezer, schritte) -> None:
    """Seit einer Minute, auch wenn es nach der alten Uhrzeit schon länger wäre."""
    entry = await anlegen(hass, freezer)
    await spaeter(hass, freezer, minutes=60)
    await schalten(hass, "profil_a", "off")
    erster, *weitere = schritte
    await verstellen(hass, freezer, entry, minutes=erster)
    await setzen(hass, "sensor.x", "unavailable")
    for um in weitere:
        await takt(hass, freezer, entry, seconds=30)
        await verstellen(hass, freezer, entry, minutes=um)
    seit = dt_util.utcnow() - timedelta(seconds=30 * len(weitere))
    await schalten(hass, "profil_a", "on")
    a = ampel(hass, "x")
    assert a.state == "gestoert"
    if schritte != [30, -30]:  # da ist die Uhrzeit noch gar nicht wieder erreicht
        assert a.attributes["seit"] == seit
    await takt(hass, freezer, entry, minutes=5)
    assert ampel(hass, "x").state == "ausfall"


async def test_jedes_mal_eine_alte_zeit(hass, freezer) -> None:
    """Beim zweiten Mal geht sie um genau so viel nach, wie sie davor gestellt wurde.

    Das nimmt den ersten Sprung nicht zurück, und was seither war, bleibt stehen.
    """
    entry = await anlegen(hass, freezer)
    null = dt_util.utcnow()
    await takt(hass, freezer, entry, minutes=60)
    await aus_und_ein(hass, freezer, entry, minutes=20 - 15)
    await takt(hass, freezer, entry, minutes=5)
    await verstellen(hass, freezer, entry, minutes=15)
    await takt(hass, freezer, entry, minutes=15)
    await setzen(hass, "sensor.x", "unavailable")
    await takt(hass, freezer, entry, minutes=10)
    await setzen(hass, "sensor.x", "1")
    await takt(hass, freezer, entry, minutes=10)
    assert gezaehlt(entry, "x", null) == [(100, 110)]
    await aus_und_ein(hass, freezer, entry, minutes=2 - 17)
    await takt(hass, freezer, entry, minutes=5)
    await verstellen(hass, freezer, entry, minutes=17)
    assert dt_util.utcnow() == null + timedelta(minutes=127)
    assert gezaehlt(entry, "x", null) == [(100, 110)]
    pruefen(entry, 95, 10)


@pytest.mark.parametrize("aus", [2, 10, 90])
async def test_zurueck_und_dann_eine_weile_aus(hass, freezer, aus) -> None:
    """Auch wenn sie den Vorsprung inzwischen aufgeholt hat, zählt jede Minute."""
    entry = await anlegen(hass, freezer)
    await takt(hass, freezer, entry, minutes=60)
    await setzen(hass, "sensor.x", "unavailable")
    await takt(hass, freezer, entry, minutes=20)
    await weiter(hass, freezer, entry, -5 * 60, minutes=1)
    null = dt_util.utcnow()
    await aus_und_ein(hass, freezer, entry, minutes=aus)
    assert gezaehlt(entry, "x", null) == [(-21, aus)]
    pruefen(entry, 60, 21)


async def test_inzwischen_selbst_schuld(hass, freezer, netz) -> None:  # noqa: F811
    """Der Switch war wieder da, als die Uhr noch nachging.

    Ab da hat der Accesspoint seine volle Meldezeit, auch wenn sie dabei vorspringt.
    """
    for name in ("ap", "switch"):
        await setzen(hass, f"sensor.{name}", "unavailable")
    await spaeter(hass, freezer, minutes=30)
    await zurueck(hass, freezer, netz, 20)
    await takt(hass, freezer, netz, minutes=10)
    await setzen(hass, "sensor.switch", "1")
    await takt(hass, freezer, netz, minutes=1)
    await verstellen(hass, freezer, netz, minutes=20)
    assert ampel(hass, "ap").state == "gestoert"
    await takt(hass, freezer, netz, minutes=4)
    assert ampel(hass, "ap").state == "ausfall"
    pruefen(netz, 0, 5, "ap")


async def test_nur_am_falschen_datum(hass, freezer) -> None:
    """Was in dieser Zeit begann und endete, liegt danach nicht in der Zukunft."""
    entry = await anlegen(hass, freezer)
    await spaeter(hass, freezer, minutes=60)
    await verstellen(hass, freezer, entry, days=300)
    await ausfall(hass, freezer, 10)
    await schalten(hass, "profil_a", "off")
    await spaeter(hass, freezer, minutes=20)
    await schalten(hass, "profil_a", "on")
    await spaeter(hass, freezer, minutes=5)
    await verstellen(hass, freezer, entry, days=-300)
    beginn = dt_util.utcnow() - timedelta(minutes=35)
    for _ in range(2):
        (zeile,) = zeilen(entry)
        assert (zeile["von"], zeile["dauer"]) == (beginn.isoformat(), 600)
        pruefen(entry, 65, 10)
        await neu_laden(hass, entry)


async def test_am_falschen_datum_angelegt(hass, freezer) -> None:
    """Das Profil stammt nach der richtigen Uhr nicht aus der Zukunft."""
    entry = await anlegen(hass, freezer)
    await verstellen(hass, freezer, entry, days=300)
    await setzen(hass, "sensor.y", "1")
    await profil(hass, entry, ["sensor.y"], name="B", modus="manuell")
    await takt(hass, freezer, entry, minutes=5)
    await verstellen(hass, freezer, entry, days=-300)
    await takt(hass, freezer, entry, minutes=20)
    for _ in range(2):
        pruefen(entry, 25, 0, "y")
        await neu_laden(hass, entry)


@pytest.mark.anlernen
async def test_am_falschen_datum_angelernt(hass, freezer) -> None:
    """Das Anlernen endete in einem Jahr. Überwacht wird trotzdem ab sofort."""
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    await profil(hass, entry, ["sensor.x"], aussetzer_lernen=True)
    await spaeter(hass, freezer, hours=2)
    await verstellen(hass, freezer, entry, days=365)
    # Seit 0.6.13 zählt nur, was wirklich beobachtet wurde
    assert hass.states.get("sensor.ampel_betrieb_profil_a").state != "auto"
    await spaeter(hass, freezer, hours=22, minutes=1)
    assert hass.states.get("sensor.ampel_betrieb_profil_a").state == "auto"
    await verstellen(hass, freezer, entry, days=-365)
    await takt(hass, freezer, entry, minutes=30)
    pruefen(entry, 30, 0)


async def test_nur_vorgestellt(hass, freezer) -> None:
    """Etwa weil eine virtuelle Maschine drei Stunden stand: Da passte niemand auf.

    In der Liste zählt der Ausfall durch, wie bei einem Neustart.
    """
    entry = await anlegen(hass, freezer)
    await spaeter(hass, freezer, minutes=60)
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=10)
    await verstellen(hass, freezer, entry, hours=3)
    await takt(hass, freezer, entry, minutes=10)
    pruefen(entry, 60, 20)
    assert dauern(entry) == [200]
    await setzen(hass, "sensor.x", "1")
    await verstellen(hass, freezer, entry, hours=1)
    await takt(hass, freezer, entry, minutes=20)
    pruefen(entry, 80, 20)


async def test_datum_ging_vor_die_liste(hass, freezer) -> None:
    """Uhrzeiten bleiben, wie sie waren. War das Datum falsch, stehen sie richtig da."""
    entry = await anlegen(hass, freezer)
    await spaeter(hass, freezer, minutes=60)
    beginn = dt_util.utcnow()
    await ausfall(hass, freezer, 10)
    await spaeter(hass, freezer, minutes=30)
    await zurueck(hass, freezer, entry, 15)
    assert zeilen(entry)[0]["von"] == beginn.isoformat()
    await verstellen(hass, freezer, entry, days=-300)
    (zeile,) = zeilen(entry)
    richtig = beginn - timedelta(days=300, minutes=15)
    assert (zeile["von"], zeile["dauer"]) == (richtig.isoformat(), 600)


async def test_neustart_und_die_tage(hass, freezer, hass_storage) -> None:
    """Beim Start ging sie einen halben Tag vor. Was davor war, bleibt an seinem Tag."""
    entry = await anlegen(hass, freezer)
    await spaeter(hass, freezer, hours=11, minutes=30)
    await ausfall(hass, freezer, 60)  # von 23:30 bis 0:30 Uhr
    vorher = achse(entry)["tage"]
    assert vorher == {28: 1800, 29: 1800}
    await neustart(hass, entry, hass_storage, aus=lambda: freezer.tick(12 * 3600))
    await gestartet(hass)
    await takt(hass, freezer, entry, minutes=2)
    await takt(hass, freezer, entry, minutes=5)
    await verstellen(hass, freezer, entry, hours=-12)
    assert achse(entry)["tage"] == vorher


async def test_doch_kein_stillstand(hass, freezer) -> None:
    """Weg, seit die Uhr zwei Stunden vorging. Das war kein Stillstand."""
    entry = await anlegen(hass, freezer)
    await spaeter(hass, freezer, minutes=60)
    await schalten(hass, "profil_a", "off")
    await verstellen(hass, freezer, entry, hours=2)
    await takt(hass, freezer, entry, minutes=5)
    await setzen(hass, "sensor.x", "unavailable")
    await takt(hass, freezer, entry, minutes=6)
    await verstellen(hass, freezer, entry, hours=-2)
    await schalten(hass, "profil_a", "on")
    a = ampel(hass, "x")
    assert (a.state, a.attributes["seit"]) == (
        "ausfall",
        dt_util.utcnow() - timedelta(minutes=6),
    )


async def test_uebersprungene_uhrzeit(hass, freezer) -> None:
    """Weg um 13:20 Uhr. Dann ist es kurz 13:00 Uhr und gleich darauf 14:00 Uhr.

    Um 13:20 Uhr war es dabei kein zweites Mal, also fehlt es seit einer Minute.
    """
    entry = await anlegen(hass, freezer)
    await spaeter(hass, freezer, minutes=70)
    await schalten(hass, "profil_a", "off")
    await verstellen(hass, freezer, entry, minutes=10)
    await setzen(hass, "sensor.x", "unavailable")
    await takt(hass, freezer, entry, seconds=30)
    await verstellen(hass, freezer, entry, minutes=-20)
    await takt(hass, freezer, entry, seconds=30)
    await verstellen(hass, freezer, entry, minutes=60)
    lauf = entry.runtime_data.lauf
    jetzt = dt_util.utcnow()
    (alt,) = {lauf.heutig(hass.states.get("sensor.x").last_changed, jetzt, still=True)}
    assert jetzt - alt == timedelta(minutes=1)


async def test_ueber_nacht_im_ruhezustand(hass, freezer) -> None:
    """Der Ausfall ging weiter, überwacht wurde solange nicht."""
    entry = await anlegen(hass, freezer)
    await takt(hass, freezer, entry, hours=10)
    null = dt_util.utcnow()
    await setzen(hass, "sensor.x", "unavailable")
    await takt(hass, freezer, entry, hours=1)
    await verstellen(hass, freezer, entry, hours=8)  # von 23 bis 7 Uhr
    await takt(hass, freezer, entry, hours=1)
    await setzen(hass, "sensor.x", "1")
    assert gezaehlt(entry, "x", null) == [(0, 600)]
    assert achse(entry)["tage"] == {28: 2 * 3600, 29: 8 * 3600}
    pruefen(entry, 600, 120)


async def test_ging_schon_immer_ein_jahr_vor(hass, freezer) -> None:
    """Danach ist alles wieder da, und Neues zählt erst ab seiner Einrichtung."""
    entry = await anlegen(hass, freezer)
    await spaeter(hass, freezer, hours=2)
    await ausfall(hass, freezer, 30)
    await verstellen(hass, freezer, entry, days=-365)
    await takt(hass, freezer, entry, days=3)
    await setzen(hass, "sensor.y", "1")
    await profil(hass, entry, ["sensor.y"], name="Neu", modus="manuell")
    await takt(hass, freezer, entry, hours=5)
    assert dauern(entry) == [30]
    pruefen(entry, (3 * 24 + 7) * 60, 30)
    pruefen(entry, 5 * 60, 0, "y")
    # Was mit der falschen Uhr war, steht am Tag, an dem sie gestellt wurde
    assert (achse(entry)["tage"], achse(entry)["ohne"]) == ({26: 1800}, [*range(26)])
    assert achse(entry, "y")["ohne"] == [*range(29)]


@pytest.mark.parametrize("wann", ["mittendrin", "neustart"])
async def test_zurueck_und_viel_spaeter_vor(hass, freezer, hass_storage, wann) -> None:
    """Zwei Tage danach stand der Rechner eine Weile, das gehört nicht zusammen."""
    entry = await anlegen(hass, freezer)
    await spaeter(hass, freezer, minutes=60)
    await ausfall(hass, freezer, 10)
    if wann == "neustart":
        await neustart(hass, entry, hass_storage)
    stellen(freezer, entry, minutes=-5)
    await gestartet(hass)
    await takt(hass, freezer, entry, minutes=2)
    await spaeter(hass, freezer, hours=48)
    await ausfall(hass, freezer, 10)
    vorher = zeilen(entry)
    ueberwacht = achse(entry)["ueberwacht"]
    await verstellen(hass, freezer, entry, minutes=30)
    assert zeilen(entry) == vorher
    assert achse(entry)["ueberwacht"] == ueberwacht


# --- Beim Start stimmt sie nicht ------------------------------------------------------


@lange
@pytest.mark.parametrize("laeuft", [False, True], ids=["vorbei", "läuft noch"])
async def test_neustart_mit_alter_zeit(hass, freezer, hass_storage, um, laeuft) -> None:
    """Ein Rechner ohne eigene Uhr war eine Stunde aus und kennt nur eine alte Zeit.

    Sobald er die richtige bekommt, ist alles wie nach jedem anderen Neustart.
    """
    entry = await anlegen(hass, freezer)
    await spaeter(hass, freezer, minutes=180)
    await ausfall(hass, freezer, 10)
    (vorher,) = zeilen(entry)
    await spaeter(hass, freezer, minutes=60)
    if laeuft:
        await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=10)
    ende = dt_util.utcnow()
    await neustart(hass, entry, hass_storage)
    stellen(freezer, entry, **entgegen(um))
    await gestartet(hass)
    await takt(hass, freezer, entry, minutes=2)
    await takt(hass, freezer, entry, minutes=5)
    stellen(freezer, entry, hours=1)
    await verstellen(hass, freezer, entry, **um)
    assert dt_util.utcnow() == ende + timedelta(minutes=67)
    for _ in range(2):
        await takt(hass, freezer, entry, minutes=5)
        await neu_laden(hass, entry)
    assert zeilen(entry)[0] == vorher
    if laeuft:
        assert ampel(hass, "x").state == "ausfall"
        assert dauern(entry) == [10, 87]
        pruefen(entry, 240, 35)
    else:
        assert dauern(entry) == [10]
        pruefen(entry, 265, 10)


@pytest.mark.parametrize("tage", [-300, 300], ids=["alt", "in der Zukunft"])
async def test_neustart_mit_falschem_datum_und_noch_einer(
    hass, freezer, hass_storage, tage
) -> None:
    """Berichtigt wird es erst, während der Rechner noch einmal startet."""
    entry = await anlegen(hass, freezer)
    await spaeter(hass, freezer, minutes=180)
    await ausfall(hass, freezer, 10)
    (vorher,) = zeilen(entry)
    await spaeter(hass, freezer, minutes=60)
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=10)
    for um in (tage, -tage):
        await neustart(hass, entry, hass_storage)
        stellen(freezer, entry, days=um, hours=1)
        await gestartet(hass)
        await takt(hass, freezer, entry, minutes=2)
        await takt(hass, freezer, entry, minutes=20)
    assert zeilen(entry)[0] == vorher
    assert sum(dauern(entry)[1:]) == 10 + 2 * (62 + 20)
    pruefen(entry, 240, 10 + 10 + 2 * 20)


@pytest.mark.parametrize("wie", ["berichtigt", "beide Uhren springen"])
async def test_neustart_und_tagelang_ein_altes_datum(
    hass, freezer, hass_storage, wie
) -> None:
    entry = await anlegen(hass, freezer)
    await spaeter(hass, freezer, minutes=180)
    await ausfall(hass, freezer, 10)
    vorher = zeilen(entry)
    await neustart(hass, entry, hass_storage)
    stellen(freezer, entry, days=-300)
    await gestartet(hass)
    await takt(hass, freezer, entry, minutes=2)
    await takt(hass, freezer, entry, hours=50)
    if wie == "berichtigt":
        await verstellen(hass, freezer, entry, days=300, hours=1)
    else:
        await takt(hass, freezer, entry, days=300, hours=1)
    assert zeilen(entry) == vorher
    pruefen(entry, (3 + 50) * 60, 10)


async def test_neustart_mit_zeit_aus_einer_luecke(hass, freezer, hass_storage) -> None:
    """Zwei Stromausfälle nacheinander; die alte Zeit stammt von mitten im ersten."""
    entry = await anlegen(hass, freezer)
    await spaeter(hass, freezer, minutes=60)
    for falsch in (0, 13):
        await neustart(hass, entry, hass_storage)
        stellen(freezer, entry, minutes=-falsch)
        await gestartet(hass)
        await takt(hass, freezer, entry, minutes=2)
        if not falsch:
            await ausfall(hass, freezer, 10)
            vorher = zeilen(entry)
    await verstellen(hass, freezer, entry, minutes=13, hours=1)
    assert zeilen(entry) == vorher
    pruefen(entry, 60, 10)


async def test_neustart_mit_datum_aus_dem_urlaub(hass, freezer, hass_storage) -> None:
    """Zehn Tage war alles aus. Drei Tage danach startet der Rechner mit so einem Datum.

    Trotzdem ist nicht seit dem Urlaub alles falsch, sondern erst seit diesem Start.
    """
    entry = await anlegen(hass, freezer)
    await spaeter(hass, freezer, minutes=60)
    await neustart(hass, entry, hass_storage)
    stellen(freezer, entry, days=10)
    await gestartet(hass)
    await takt(hass, freezer, entry, minutes=2)
    await spaeter(hass, freezer, days=3)
    await ausfall(hass, freezer, 10)
    vorher = zeilen(entry)
    await neustart(hass, entry, hass_storage)
    stellen(freezer, entry, days=-5)
    await gestartet(hass)
    await takt(hass, freezer, entry, minutes=2)
    await verstellen(hass, freezer, entry, days=5, hours=1)
    assert zeilen(entry) == vorher
    pruefen(entry, 60 + 3 * 24 * 60, 10)


async def test_neustart_eben_erst_weg(hass, freezer, hass_storage) -> None:
    """Das Gerät fehlt seit einer Minute und nicht schon seit letztem Jahr."""
    entry = await anlegen(hass, freezer)
    await spaeter(hass, freezer, minutes=60)
    await neustart(hass, entry, hass_storage)
    stellen(freezer, entry, days=-300)
    await gestartet(hass)
    await takt(hass, freezer, entry, minutes=2)
    await takt(hass, freezer, entry, minutes=10)
    await setzen(hass, "sensor.x", "unavailable")
    await takt(hass, freezer, entry, minutes=1)
    await verstellen(hass, freezer, entry, days=300, hours=1)
    assert ampel(hass, "x").state == "gestoert"
    seit = dt_util.utcnow() - timedelta(minutes=1)
    assert ampel(hass, "x").attributes["seit"] == seit
    await takt(hass, freezer, entry, minutes=4)
    assert ampel(hass, "x").state == "ausfall"
    assert dauern(entry) == [5]
    pruefen(entry, 70, 5)


@pytest.mark.parametrize("wann", [3, 12, 50, 90])
async def test_neustart_ohne_netz(hass, freezer, hass_storage, wann) -> None:
    """Nach einer Stunde Stromausfall läuft die Uhr einfach beim alten Stand weiter.

    Gestellt wird sie erst, wenn auch der Router wieder da ist. In der ersten Stunde ist
    klar, woran es liegt. Danach stand eher der ganze Rechner still.
    """
    entry = await anlegen(hass, freezer)
    await spaeter(hass, freezer, minutes=60)
    await neustart(hass, entry, hass_storage)
    await gestartet(hass)
    await takt(hass, freezer, entry, minutes=2)
    await takt(hass, freezer, entry, minutes=wann - 2)
    await setzen(hass, "sensor.x", "unavailable")
    await takt(hass, freezer, entry, minutes=1)
    await verstellen(hass, freezer, entry, minutes=60)
    ab = 1 if wann < 60 else 61
    for minuten in range(ab, ab + 5):
        assert ampel(hass, "x").state == ("ausfall" if minuten >= 5 else "gestoert")
        await takt(hass, freezer, entry, minutes=1)
    assert dauern(entry) == [ab + 5]
    pruefen(entry, 60 + wann - 2, 6)


@pytest.mark.parametrize("wann", [1, 5], ids=["beim Anlaufen", "danach"])
@pytest.mark.parametrize("um", [60, 365 * 24 * 60, -40, -300 * 24 * 60])
@pytest.mark.parametrize("laden", [False, True], ids=["durchgehend", "neu_laden"])
async def test_neustart_und_schon_wieder_da(
    hass, freezer, hass_storage, *, um, wann, laden
) -> None:
    """Der Ausfall endet beim Anlaufen, und erst danach wird die Uhr gestellt.

    Ging sie vor, verschwand er bis 0.6.5 aus der Liste und kam zu lang wieder.
    """
    entry = await anlegen(hass, freezer)
    null = dt_util.utcnow()
    await spaeter(hass, freezer, minutes=60)
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=30)
    aus = timedelta(minutes=10 + um)
    await neustart(hass, entry, hass_storage, aus=lambda: freezer.tick(aus))
    await gestartet(hass)
    await takt(hass, freezer, entry, seconds=30)
    await setzen(hass, "sensor.x", "1")
    freezer.tick(timedelta(seconds=10))
    if laden:
        await neu_laden(hass, entry)
    await takt(hass, freezer, entry, minutes=wann, seconds=-10)
    await verstellen(hass, freezer, entry, minutes=-um)
    await takt(hass, freezer, entry, minutes=5 - wann)
    await takt(hass, freezer, entry, minutes=10)
    for _ in range(2):
        assert gezaehlt(entry, "x", null) == [(60, 100.5)]
        await neu_laden(hass, entry)
    pruefen(entry, 70, 30)


@pytest.mark.parametrize(
    "schritte", [[60, -60], [60, -20, -40], [-60, 20, 40]], ids=str
)
async def test_neustart_mit_datum_und_danach_kurz_falsch(
    hass, freezer, hass_storage, schritte
) -> None:
    """Auch direkt hintereinander nimmt sich alles genau so zurück, wie es kam."""
    entry = await anlegen(hass, freezer)
    null = dt_util.utcnow()
    await spaeter(hass, freezer, minutes=60)
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=30)
    await neustart(hass, entry, hass_storage, aus=lambda: freezer.tick(timedelta(365)))
    await gestartet(hass)
    await takt(hass, freezer, entry, minutes=2)
    await takt(hass, freezer, entry, minutes=10)
    await setzen(hass, "sensor.x", "1")
    await verstellen(hass, freezer, entry, days=-365)
    for um in schritte:
        await takt(hass, freezer, entry, minutes=5)
        await verstellen(hass, freezer, entry, minutes=um)
    await takt(hass, freezer, entry, minutes=5)
    ende = 60 + 30 + 12
    assert gezaehlt(entry, "x", null) == [(60, ende)]
    assert achse(entry)["seit"] == null.isoformat()
    pruefen(entry, 60 + 5 * len(schritte) + 5, 40)


@pytest.mark.parametrize("wieder", [[30], [10, 20], [20, -10, 20]], ids=str)
@pytest.mark.parametrize("nach", [30, 120, 26 * 60])
async def test_neustart_und_danach_kurz_falsch(
    hass, freezer, hass_storage, nach, wieder
) -> None:
    """Eine halbe Stunde zurück und wieder vor. Das hat mit dem Neustart nichts zu tun.

    Obwohl es zuerst so aussieht, als wäre die Uhr seitdem vorgegangen.
    """
    entry = await anlegen(hass, freezer)
    await spaeter(hass, freezer, minutes=60)
    await neustart(hass, entry, hass_storage, aus=lambda: freezer.tick(3600))
    await gestartet(hass)
    await takt(hass, freezer, entry, minutes=2)
    await takt(hass, freezer, entry, minutes=nach - 2)
    await setzen(hass, "sensor.x", "unavailable")
    await takt(hass, freezer, entry, minutes=1)
    for um in (-30, *wieder):
        await verstellen(hass, freezer, entry, minutes=um)
        assert ampel(hass, "x").state == "gestoert"
    await neu_laden(hass, entry)
    await takt(hass, freezer, entry, minutes=3)
    assert ampel(hass, "x").state == "gestoert"
    await takt(hass, freezer, entry, minutes=3)
    assert ampel(hass, "x").state == "ausfall"
    assert dauern(entry) == [7]
    pruefen(entry, 60 + nach - 2, 7)
    # Noch einmal vor: In der ersten Stunde ging wohl die Uhr nach. Später stand der
    # Rechner still, und so viel Zeit ist wirklich vergangen
    await verstellen(hass, freezer, entry, minutes=20)
    assert dauern(entry) == [7 if nach == 30 else 27]
    pruefen(entry, 60 + nach - 2, 7)


@pytest.mark.parametrize("wann", ["beim Start", "im Betrieb"])
async def test_neustart_ein_jahr_vor_und_neue_ausfaelle(
    hass, freezer, hass_storage, wann
) -> None:
    """Solange das Datum falsch ist, gilt Früheres nicht als veraltet."""
    entry = await anlegen(hass, freezer)
    null = dt_util.utcnow()
    await spaeter(hass, freezer, minutes=60)
    await ausfall(hass, freezer, 10)
    await schalten(hass, "profil_a", "off")
    await spaeter(hass, freezer, minutes=20)
    await schalten(hass, "profil_a", "on")
    await neustart(hass, entry, hass_storage)
    if wann == "beim Start":
        stellen(freezer, entry, days=365)
    await gestartet(hass)
    await takt(hass, freezer, entry, minutes=2)
    if wann != "beim Start":
        await verstellen(hass, freezer, entry, days=365)
    for _ in range(3):
        await ausfall(hass, freezer, 10)
        await schalten(hass, "profil_a", "off")
        await takt(hass, freezer, entry, minutes=5)
        await schalten(hass, "profil_a", "on")
    await verstellen(hass, freezer, entry, days=-365)
    for _ in range(2):
        zeiten = [(60, 70), (92, 102), (107, 117), (122, 132)]
        assert gezaehlt(entry, "x", null) == zeiten
        pruefen(entry, 60, 40)
        await neu_laden(hass, entry)


@pytest.mark.parametrize(("stunden", "minuten"), [(1, 8), (1, 23 * 60), (365 * 24, 8)])
async def test_neustart_mit_vorgehender_zeit(
    hass, freezer, hass_storage, stunden, minuten
) -> None:
    """Die Lücke seit dem Beenden darf danach nicht um so viel zu lang sein.

    Eine Stunde ist es etwa, wenn die Uhr des Rechners nicht nach UTC geht. Meist wird
    sie gleich richtig gestellt, ohne Netz aber erst nach Stunden.
    """
    entry = await anlegen(hass, freezer)
    await spaeter(hass, freezer, minutes=60)
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=10)
    await neustart(hass, entry, hass_storage)
    stellen(freezer, entry, hours=stunden)
    await gestartet(hass)
    await takt(hass, freezer, entry, minutes=2)
    await takt(hass, freezer, entry, minutes=minuten - 2)
    await verstellen(hass, freezer, entry, hours=-stunden)
    for ok in (60, 90):
        assert dauern(entry) == [10 + minuten]
        pruefen(entry, ok, 10 + minuten - 2)
        await setzen(hass, "sensor.x", "1")
        await takt(hass, freezer, entry, minutes=30)


# --- Steht der Wert noch still? -------------------------------------------------------


@pytest.mark.parametrize("laden", [False, True], ids=["durchgehend", "neu_laden"])
@pytest.mark.parametrize(
    "schritte",
    [[60], [300 * 24 * 60], [20, 40], [90, -30], [90, -90, 60], [-7, 7], [-60, 20, 40]],
    ids=str,
)
async def test_stillstand(hass, freezer, schritte, laden) -> None:
    """Zehn Minuten darf er stehen. Wird die Uhr vorgestellt, sind das noch keine.

    Steht er dagegen schon zu lange, macht das Vorstellen ihn nicht wieder gut.
    """
    still = {"unveraendert_seit": {"minutes": 10}}
    entry = await anlegen(
        hass, freezer, pruefungen=["offline", "unveraendert"], details=still
    )
    await takt(hass, freezer, entry, minutes=30)
    await setzen(hass, "sensor.x", "2")
    await takt(hass, freezer, entry, minutes=8)

    async def alle_stellen() -> None:
        for um in schritte:
            await verstellen(hass, freezer, entry, minutes=um)
            if laden:
                await neu_laden(hass, entry)

    await alle_stellen()
    assert ampel(hass, "x").state == "ok"
    await takt(hass, freezer, entry, seconds=119)
    assert ampel(hass, "x").state == "ok"
    await takt(hass, freezer, entry, seconds=1)
    a = ampel(hass, "x")
    assert (a.state, a.attributes["grund"]) == ("gestoert", "unveraendert")
    assert a.attributes["seit"] == dt_util.utcnow()
    await takt(hass, freezer, entry, minutes=5)
    await alle_stellen()
    assert ampel(hass, "x").state == "gestoert"
    assert dauern(entry) == []


@pytest.mark.anlernen
@pytest.mark.parametrize("wann", [1, 7, 9])
@pytest.mark.parametrize("um", [{"hours": 1}, {"days": 300}], ids=["Stunde", "Datum"])
async def test_neustart_und_gelernt(hass, freezer, hass_storage, um, wann) -> None:
    """Der Wert ändert sich alle fünf Minuten. Wird die Uhr gestellt, bleibt das so.

    Bis 0.6.5 galt danach eine Stunde Stillstand als normal. Nach einem falschen Datum
    war die Prüfung für Wochen ganz aus.
    """

    def gelernt() -> dict[str, float]:
        (aktivitaet,) = entry.runtime_data.lernen.aktivitaet.values()
        return aktivitaet.gelernt

    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "0")
    pruefungen = ["offline", "unveraendert"]
    await profil(hass, entry, ["sensor.x"], pruefungen, {"zeit_automatisch": True})
    for zahl in range(27 * 12):
        await setzen(hass, "sensor.x", str(zahl))
        await spaeter(hass, freezer, minutes=5)
    assert gelernt() == {"sensor.x": 300}
    await neustart(hass, entry, hass_storage)
    stellen(freezer, entry, **entgegen(um))
    await setzen(hass, "sensor.x", "neu 0")
    await gestartet(hass)
    for minute in range(1, 21):
        if minute % 5 == 0:
            await setzen(hass, "sensor.x", f"neu {minute}")
        freezer.tick(timedelta(minutes=1))
        if minute == wann:
            stellen(freezer, entry, **um)
        if minute != 9:  # dann merkt es zuerst, wer die Änderungen zählt
            await takt(hass, freezer, entry)
        assert ampel(hass, "x").state in ("start", "ok")
    assert gelernt() == {"sensor.x": 300}
    assert ampel(hass, "x").attributes["pruefzeit"] == 600
