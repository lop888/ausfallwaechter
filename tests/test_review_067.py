"""Befunde aus der Nachprüfung der 0.6.7: Zeitumstellung, Speicher und Startmessung.

Die ersten vier Fälle stehen so im Bericht. Entschieden ist: Offen ist ein Zeitfenster
allein nach der Uhrzeit, und die Meldezeit beginnt mit jeder Öffnung von vorn.
"""

from __future__ import annotations

import json
import random
from copy import deepcopy
from datetime import UTC, datetime, timedelta

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from custom_components.ausfallwaechter import gespeichertes as g
from custom_components.ausfallwaechter.ladezeit import GRENZE, Ladezeiten
from custom_components.ausfallwaechter.regeln import Fenster, Regel
from custom_components.ausfallwaechter.waechter import TAKT

from .test_gespeichertes import dateien, ersetzt, gefuellt, stellen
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
from .test_ladezeit import beginn, weg  # noqa: F401
from .test_quote import achse, pruefen
from .test_verlauf import gezaehlt, neu_laden, schalten

RIESIG = json.loads("1" + "0" * 400)
FRUEHLING, HERBST = "2026-03-29T", "2026-10-25T"


def zone(name: str = "Europe/Berlin") -> None:
    dt_util.set_default_time_zone(dt_util.get_time_zone(name))


# --- Aus dem Bericht ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("jetzt", "seit"),
    [
        (datetime(2026, 3, 29, 1, 10, tzinfo=UTC), "2026-03-29T01:00:00+00:00"),
        (datetime(2026, 10, 25, 1, 35, tzinfo=UTC), "2026-10-25T01:30:00+00:00"),
    ],
    ids=["Frühling", "Herbst"],
)
def test_beginn_bei_der_umstellung(jetzt, seit) -> None:
    zone()
    daten = {"zeit_von": "02:30:00", "zeit_bis": "12:00:00"}
    regel = Regel.aus({"pruefungen": ["offline", "zeitfenster"], **daten})
    offen, ab = regel.fenster(jetzt)
    assert (offen, ab.isoformat()) == (True, seit)


@pytest.mark.parametrize("form", [g.zahl, g.grenzwert])
def test_riesige_zahl(form) -> None:
    assert form(RIESIG) is form(-RIESIG) is g.WEG


# --- Zeitfenster ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("von", "bis", "uhr", "seit"),
    [
        # Von 2 bis 3 Uhr gibt es im Frühling nicht. Das Fenster öffnet mit dem Sprung
        ("02:30", "12:00", f"{FRUEHLING}01:59+01:00", None),
        ("02:30", "12:00", f"{FRUEHLING}03:00+02:00", f"{FRUEHLING}03:00+02:00"),
        ("02:30", "12:00", f"{FRUEHLING}11:59+02:00", f"{FRUEHLING}03:00+02:00"),
        ("02:00", "12:00", f"{FRUEHLING}09:00+02:00", f"{FRUEHLING}03:00+02:00"),
        ("03:00", "12:00", f"{FRUEHLING}09:00+02:00", f"{FRUEHLING}03:00+02:00"),
        # Am nächsten Tag ist wieder alles normal
        ("02:30", "12:00", "2026-03-30T03:10+02:00", "2026-03-30T02:30+02:00"),
        # Es läge ganz in der fehlenden Stunde
        ("02:15", "02:45", f"{FRUEHLING}03:00+02:00", None),
        # Zu wäre es nur in der fehlenden Stunde, also bleibt es offen
        ("02:45", "02:15", f"{FRUEHLING}10:00+02:00", "2026-03-28T02:45+01:00"),
        # Im Herbst gibt es sie zweimal, und so oft öffnet es auch
        ("02:30", "12:00", f"{HERBST}02:35+02:00", f"{HERBST}02:30+02:00"),
        ("02:30", "12:00", f"{HERBST}02:29+01:00", None),
        ("02:30", "12:00", f"{HERBST}11:59+01:00", f"{HERBST}02:30+01:00"),
        # Um 2 Uhr war es eine Stunde vorher schon offen und seither nie zu
        ("02:00", "12:00", f"{HERBST}02:00+01:00", f"{HERBST}02:00+02:00"),
        ("01:00", "12:00", f"{HERBST}09:00+01:00", f"{HERBST}01:00+02:00"),
        # Um halb drei ging es zu und eine halbe Stunde später mit der Umstellung auf
        ("22:00", "02:30", f"{HERBST}02:29+02:00", "2026-10-24T22:00+02:00"),
        ("22:00", "02:30", f"{HERBST}02:40+02:00", None),
        ("22:00", "02:30", f"{HERBST}02:29+01:00", f"{HERBST}02:00+01:00"),
        ("22:00", "02:30", f"{HERBST}02:30+01:00", None),
        # Fast den ganzen Tag offen: über die Umstellung hinweg, dann noch einmal zu
        ("02:30", "02:15", f"{HERBST}02:05+01:00", f"{HERBST}02:30+02:00"),
        ("02:30", "02:15", f"{HERBST}02:20+01:00", None),
        ("02:30", "02:15", f"{HERBST}02:35+01:00", f"{HERBST}02:30+01:00"),
        # Über Mitternacht ändert die Umstellung nichts
        ("22:00", "06:00", f"{FRUEHLING}05:00+02:00", "2026-03-28T22:00+01:00"),
        ("22:00", "06:00", f"{HERBST}05:00+01:00", "2026-10-24T22:00+02:00"),
    ],
)
def test_letzte_oeffnung(von, bis, uhr, seit) -> None:
    zone()
    pruefungen = ["offline", "zeitfenster"]
    regel = Regel.aus({"pruefungen": pruefungen, "zeit_von": von, "zeit_bis": bis})
    # Mitten in der Minute, damit der Beginn nicht bloß zufällig stimmt
    jetzt = datetime.fromisoformat(uhr) + timedelta(seconds=17, microseconds=5)
    soll = seit and datetime.fromisoformat(seit)
    assert regel.fenster(jetzt) == (seit is not None, soll)


@pytest.mark.parametrize(
    ("name", "umstellung"),
    [
        ("Europe/Berlin", "2026-03-29T01:00+00:00"),
        ("Europe/Berlin", "2026-10-25T01:00+00:00"),
        ("America/Nuuk", "2026-10-25T01:00+00:00"),  # zurück auf den Tag davor
        ("Antarctica/Troll", "2026-10-25T01:00+00:00"),  # zwei Stunden
        ("Australia/Lord_Howe", "2026-04-04T15:00+00:00"),  # eine halbe
        ("America/Havana", "2026-03-08T05:00+00:00"),  # Mitternacht gibt es nicht
    ],
)
def test_wie_abgezaehlt(name, umstellung) -> None:
    """Zufällige Fenster: Minute für Minute zurück, bis es zu ist."""
    zone(name)
    zufall = random.Random(name)
    sprung = datetime.fromisoformat(umstellung)
    davor = dt_util.as_local(sprung - timedelta(minutes=1)).utcoffset()
    assert dt_util.as_local(sprung).utcoffset() != davor
    minute = timedelta(minutes=1)
    geprueft = 0
    while geprueft < 150:
        nahe = [sprung + minute * zufall.randrange(-180, 180) for _ in range(2)]
        fenster = Fenster(*(dt_util.as_local(z).time() for z in nahe))
        zuletzt = sprung + minute * zufall.randrange(-300, 1500)
        if fenster.von == fenster.bis or not fenster.offen(zuletzt):
            continue
        jetzt = zuletzt + timedelta(seconds=zufall.randrange(60))
        while fenster.offen(zuletzt - minute):
            zuletzt -= minute
        assert fenster.seit(jetzt) == zuletzt, (fenster, jetzt)
        geprueft += 1


async def fenster_anlegen(hass, freezer, start, von="02:30:00", bis="12:00:00"):
    """Ein Gerät, das schon lange weg ist. Geprüft wird nie genau zur vollen Minute."""
    await hass.config.async_set_time_zone("Europe/Berlin")
    freezer.move_to(datetime.fromisoformat(start))
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "unavailable")
    zeiten = {"zeit_von": von, "zeit_bis": bis}
    pruefungen = ["offline", "zeitfenster"]
    await profil(hass, entry, ["sensor.x"], pruefungen, zeiten, modus="manuell")
    return entry


async def mitschreiben(hass, freezer, minuten, entry=None) -> list[tuple[str, str]]:
    """Im Takt weiter. Zurück kommt, wann die Ampel auf was umsprang.

    entry: jede Minute wird neu geladen
    """
    vorher, erg = ampel(hass, "x").state, []
    for n in range(minuten * 6):
        await spaeter(hass, freezer, seconds=10)
        if entry and n % 6 == 0:
            await neu_laden(hass, entry)
        if (jetzt := ampel(hass, "x").state) != vorher:
            uhr = dt_util.now().isoformat(timespec="minutes")
            erg.append((uhr[11:], jetzt))
            vorher = jetzt
    return erg


@pytest.mark.parametrize("laden", [False, True], ids=["durchgehend", "neu_laden"])
async def test_meldezeit_im_fruehling(hass, freezer, laden) -> None:
    """Um 3 Uhr geht es los, um fünf nach drei wird gemeldet. Bisher erst 3:35 Uhr."""
    entry = await fenster_anlegen(hass, freezer, f"{FRUEHLING}01:50:03+01:00")
    null = dt_util.utcnow()
    assert ampel(hass, "x").state == "pause"
    ablauf = await mitschreiben(hass, freezer, 60, entry if laden else None)
    assert ablauf == [("03:00+02:00", "gestoert"), ("03:05+02:00", "ausfall")]
    offen = dt_util.parse_datetime(f"{FRUEHLING}03:00:00+02:00")
    assert ampel(hass, "x").attributes["seit"] == offen
    erster = (offen - null) / timedelta(minutes=1)
    assert gezaehlt(entry, "x", null) == [(erster, 60)]


@pytest.mark.parametrize("laden", [False, True], ids=["durchgehend", "neu_laden"])
async def test_meldezeit_im_herbst(hass, freezer, laden) -> None:
    """Auch nach der zweiten Öffnung gilt die volle Meldezeit. Bisher war sofort rot."""
    entry = await fenster_anlegen(hass, freezer, f"{HERBST}02:20:03+02:00")
    null = dt_util.utcnow()
    ablauf = await mitschreiben(hass, freezer, 90, entry if laden else None)
    assert ablauf == [
        ("02:30+02:00", "gestoert"),
        ("02:35+02:00", "ausfall"),
        ("02:00+01:00", "pause"),
        ("02:30+01:00", "gestoert"),
        ("02:35+01:00", "ausfall"),
    ]
    offen = dt_util.parse_datetime(f"{HERBST}02:30:00+01:00")
    assert ampel(hass, "x").attributes["seit"] == offen
    # Zu ist es, sobald eine Prüfung das merkt, wie an jedem anderen Tag
    erster, zweiter = gezaehlt(entry, "x", null)
    assert erster == (pytest.approx(9.95), 40)
    assert zweiter == (pytest.approx(69.95), 90)


async def test_erst_kurz_vor_der_umstellung_weg(hass, freezer) -> None:
    """Die Minuten vor der Pause zählen danach nicht mehr mit."""
    entry = await fenster_anlegen(hass, freezer, f"{HERBST}02:20:03+02:00")
    await setzen(hass, "sensor.x", "1")
    await mitschreiben(hass, freezer, 37)
    await setzen(hass, "sensor.x", "unavailable")
    assert await mitschreiben(hass, freezer, 50) == [
        ("02:00+01:00", "pause"),
        ("02:30+01:00", "gestoert"),
        ("02:35+01:00", "ausfall"),
    ]
    seit = dt_util.parse_datetime(f"{HERBST}02:30:00+01:00")
    assert ampel(hass, "x").attributes["seit"] == seit
    rot = (dt_util.utcnow() - seit).total_seconds()
    davor = 30 * 60 + 3  # zu ist es, sobald eine Prüfung das merkt
    a = achse(entry)
    assert a["ueberwacht"] == davor + rot
    assert a["quote"] == pytest.approx(davor / (davor + rot))


@pytest.mark.parametrize(
    ("start", "davor", "danach"),
    [
        (f"{FRUEHLING}01:00:03+01:00", 58, 60),
        (f"{HERBST}02:00:03+02:00", 58, 60),
    ],
    ids=["Frühling", "Herbst"],
)
async def test_durchgehend_offen(hass, freezer, start, davor, danach) -> None:
    """Von 22 bis 6 Uhr: Rot bleibt rot, und die Frist läuft einfach weiter."""
    entry = await fenster_anlegen(hass, freezer, start, "22:00:00", "06:00:00")
    await setzen(hass, "sensor.x", "1")
    await mitschreiben(hass, freezer, davor)
    await setzen(hass, "sensor.x", "unavailable")
    null = dt_util.utcnow()
    ablauf = await mitschreiben(hass, freezer, danach)
    assert [wie for _, wie in ablauf] == ["ausfall"]
    assert ampel(hass, "x").attributes["seit"] == null
    assert gezaehlt(entry, "x", null) == [(0, danach)]
    pruefen(entry, davor, danach)


async def test_umstellung_oeffnet_noch_einmal(hass, freezer) -> None:
    """Bis halb drei: Um drei Uhr ist es wieder zwei, und damit wieder offen."""
    await fenster_anlegen(hass, freezer, f"{HERBST}01:50:03+02:00", "22:00:00", "02:30")
    assert await mitschreiben(hass, freezer, 110) == [
        ("01:55+02:00", "ausfall"),
        ("02:30+02:00", "pause"),
        ("02:00+01:00", "gestoert"),
        ("02:05+01:00", "ausfall"),
        ("02:30+01:00", "pause"),
    ]


async def test_beim_lernen_zaehlt_nur_die_offene_zeit(hass, freezer) -> None:
    """Sonst wüchse die Prüfzeit in dieser Nacht um eine Stunde, die es nicht gab."""
    await hass.config.async_set_time_zone("Europe/Berlin")
    freezer.move_to(f"{HERBST}02:20:00+02:00")
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "0")
    zeiten = {"zeit_von": "02:30:00", "zeit_bis": "12:00:00", "zeit_automatisch": True}
    zeiten["unveraendert_seit"] = {"hours": 1}
    pruefungen = ["offline", "unveraendert", "zeitfenster"]
    await profil(hass, entry, ["sensor.x"], pruefungen, zeiten)
    (aktivitaet,) = entry.runtime_data.lernen.aktivitaet.values()
    await spaeter(hass, freezer, minutes=12)
    await setzen(hass, "sensor.x", "1")
    assert aktivitaet.pausen == {"sensor.x": 2 * 60}
    await spaeter(hass, freezer, minutes=61)
    assert dt_util.now().isoformat() == f"{HERBST}02:33:00+01:00"
    await setzen(hass, "sensor.x", "2")
    assert aktivitaet.pausen == {"sensor.x": 3 * 60}


# --- Kaputter Speicher ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("form", "gut", "schlecht"),
    [
        (g.zahl, [0, -5, 1.5, 3.1e9, 10**9], [3.2e9, -3.2e9, 1e300]),
        (g.grenzwert, [0, -5, 1.5, 3.2e9, 1e300, -1e300, 10**300], []),
    ],
    ids=["zahl", "grenzwert"],
)
def test_andere_zahlen_wie_bisher(form, gut, schlecht) -> None:
    for x in gut:
        assert form(x) is x
    nie = [float("nan"), float("inf"), float("-inf"), True, False, None, "1", [1]]
    for x in [*schlecht, *nie]:
        assert form(x) is g.WEG, x


@pytest.mark.parametrize(
    "x",
    [
        "2026-13-01T00:00:00+00:00",
        "2026-02-30T00:00:00+00:00",
        "2026-12-01T25:00:00+00:00",
        "2026-12-01T00:61:00+00:00",
        "2026-12-01T00:00:00+99:00",
    ],
)
def test_zeitpunkt_den_es_nicht_gibt(x) -> None:
    """Eine verdrehte Ziffer genügt. Bisher startete danach gar nichts mehr."""
    assert g.zeit(x) is g.WEG


def nachbarn(vorher, nachher, stelle, was) -> None:
    """Alles neben der kaputten Stelle ist noch da.

    Fehlt einem Eintrag dadurch eine nötige Angabe, fällt nur er weg.
    """
    k, *weiter = stelle
    if isinstance(vorher, dict):
        for x in vorher.keys() - {k}:
            assert nachher[x] == vorher[x], (was, x)
        if weiter and k in nachher:
            nachbarn(vorher[k], nachher[k], weiter, was)
        return
    uebrige = vorher[:k] + vorher[k + 1 :]
    if len(nachher) < len(vorher):
        assert nachher == uebrige, was
    else:
        assert nachher[:k] + nachher[k + 1 :] == uebrige, was
        nachbarn(vorher[k], nachher[k], weiter, was)


async def test_nachbarn_bleiben(hass, hass_storage, freezer) -> None:
    """Jede Zahl einmal riesig, jeder Zeitpunkt einmal im 13. Monat."""
    entry = await gefuellt(hass, freezer)
    gut = {d: deepcopy(hass_storage[d]["data"]) for d in dateien(entry)}
    # Was dieser Ablauf nicht von selbst füllt
    stand = gut[dateien(entry)[0]]
    ampeln = ["a", "b", "c"]
    gelernt = dict.fromkeys([f"sensor.{n}" for n in ampeln], 60.5)
    stand["gelernt"] = dict(gelernt)  # bis 0.6.8
    for aktivitaet in stand["aktivitaet"].values():
        aktivitaet |= {"gelernt": dict(gelernt), "ueblich": dict(gelernt)}
    grenzen = {"einheit": "W", "min": 1.5, "max": 100.0}
    stand["einheiten"] = {n: dict(grenzen) for n in ampeln}
    stand["nacht"]["grenzen"] = dict.fromkeys(ampeln, 4.5)
    arten = {"Zahl": 0, "Zeitpunkt": 0}
    for (d, alles), form in zip(gut.items(), (g.STAND, g.VERLAUF), strict=True):
        assert form(alles) == alles
        for stelle in stellen(alles):
            x = alles
            for k in stelle:
                x = x[k]
            if isinstance(x, int | float) and not isinstance(x, bool):
                art, kaputt = "Zahl", RIESIG
            elif isinstance(x, str) and dt_util.parse_datetime(x):
                art, kaputt = "Zeitpunkt", f"{x[:5]}13{x[7:]}"
            else:
                continue
            arten[art] += 1
            daten = ersetzt(alles, stelle, kaputt)
            nachher = form(daten)
            assert nachher != daten, (d[-8:], stelle)
            nachbarn(alles, nachher, stelle, (d[-8:], stelle))
    assert min(arten.values()) >= 15, arten


async def test_startet_trotzdem(hass, hass_storage, freezer, caplog) -> None:
    """Ein Ausfall von vieren ist nicht mehr zu lesen, die anderen gelten weiter."""
    entry = await gefuellt(hass, freezer)
    stand, verlauf = dateien(entry)
    ausfaelle = hass_storage[verlauf]["data"]["ausfaelle"]
    (key,) = ausfaelle
    vorher = deepcopy(ausfaelle[key])
    assert len(vorher) == 4
    von = vorher[1]["von"]
    ausfaelle[key][1]["von"] = f"{von[:5]}13{von[7:]}"
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert entry.runtime_data.verlauf._ausfaelle[key] == [vorher[0], *vorher[2:]]
    assert "unbrauchbar" in caplog.text
    liegt = hass_storage[verlauf + g.UNLESBAR]["data"]["ausfaelle"][key]
    assert liegt[1]["von"][5:7] == "13"
    assert stand + g.UNLESBAR not in hass_storage


# --- Startmessung ---------------------------------------------------------------------


@pytest.fixture
def berichte(monkeypatch) -> list[dict]:
    """Jeder Bericht, der gebaut wurde."""
    gebaut, bauen = [], Ladezeiten.bericht

    def bericht(self) -> dict:
        gebaut.append(bauen(self))
        return gebaut[-1]

    monkeypatch.setattr(Ladezeiten, "bericht", bericht)
    return gebaut


@pytest.mark.usefixtures("beginn")
async def test_neustart_baut_den_bericht_erst_am_ende(
    hass, freezer, hass_storage, berichte
) -> None:
    ziele = [f"sensor.x{n}" for n in range(8)]
    entry = await einrichten(hass)
    await profil(hass, entry, ziele, zweck="entitaet")
    await weg(hass, *ziele)
    await neustart(hass, entry, hass_storage)
    await gestartet(hass)
    berichte.clear()
    for ziel in ziele[:-1]:
        await spaeter(hass, freezer, seconds=1)
        for wert in "123":
            await setzen(hass, ziel, wert)
    assert entry.runtime_data.ladezeiten.misst
    assert berichte == []
    await spaeter(hass, freezer, seconds=1)
    await setzen(hass, ziele[-1], "1")
    assert berichte == entry.runtime_data.ladezeiten.verlauf
    (messung,) = berichte
    assert (messung["offen"], messung["dauer"]) == (0, 8)


@pytest.mark.usefixtures("beginn", "fremd")
@pytest.mark.parametrize("saat", range(15))
async def test_neustart_zufall(hass, freezer, hass_storage, saat) -> None:
    """Gemessen wird genau so lange, wie im Bericht noch etwas fehlt.

    Zwischendurch ändert sich, was überhaupt zählt: Profile gehen an und aus oder
    bewerten die Ladezeit nicht mehr, Entitäten werden deaktiviert.
    """
    zufall = random.Random(saat)
    registry = er.async_get(hass)
    entry = await einrichten(hass)
    gruppen = {
        "eins": [f"sensor.dach_{n}" for n in "abc"],
        "zwei": ["sensor.x", "sensor.y", "sensor.dach_a"],  # eine steckt in beiden
        "drei": ["sensor.z"],
    }
    subs = {
        name: (await profil(hass, entry, ziele, name=name)).subentry_id
        for name, ziele in gruppen.items()
    }
    alle = sorted({e for ziele in gruppen.values() for e in ziele})
    await weg(hass, *alle)
    await neustart(hass, entry, hass_storage)
    await spaeter(hass, freezer, seconds=zufall.randrange(20))
    await gestartet(hass)
    start = dt_util.utcnow()
    kommt = alle[: len(alle) - saat % 3]  # manche bleiben für immer weg
    schritt = 0
    while (zeiten := entry.runtime_data.ladezeiten).misst:
        assert zeiten.bericht()["offen"], (saat, schritt)
        assert dt_util.utcnow() < start + GRENZE + TAKT, (saat, schritt)
        schritt += 1
        tat = zufall.random()
        if tat < 0.3:
            await setzen(hass, zufall.choice(kommt), zufall.choice(["1", "unknown"]))
        elif tat < 0.4:
            (wie,) = zufall.choices(["on", "off"], [3, 1])
            await schalten(hass, zufall.choice([*subs]), wie)
        elif tat < 0.45:
            sub = entry.subentries[subs[zufall.choice([*subs])]]
            neu = {**sub.data, "ladezeit": zufall.random() < 0.7}
            hass.config_entries.async_update_subentry(entry, sub, data=neu)
            await hass.async_block_till_done()
        elif tat < 0.55:
            wer = zufall.choice([None, None, er.RegistryEntryDisabler.USER])
            wen = zufall.choice(gruppen["eins"])
            registry.async_update_entity(wen, disabled_by=wer)
            await hass.async_block_till_done()
        else:
            await spaeter(hass, freezer, seconds=zufall.choice([1, 10, 40]))
    if zeiten.verlauf and zeiten.verlauf[0]["offen"]:
        assert dt_util.utcnow() >= start + GRENZE


@pytest.mark.usefixtures("beginn")
async def test_neustart_mit_neuer_ausnahme(hass, freezer, hass_storage) -> None:
    """Das Gerät, auf das gerade gewartet wird, zählt auf einmal nicht mehr."""
    entry = await einrichten(hass)
    for name in ("eins", "zwei"):
        await profil(hass, entry, [f"sensor.{name}"], name=name)
    await weg(hass, "sensor.eins", "sensor.zwei")
    await neustart(hass, entry, hass_storage)
    await gestartet(hass)
    zeiten = entry.runtime_data.ladezeiten
    await spaeter(hass, freezer, seconds=10)
    await schalten(hass, "eins", "off")
    assert zeiten.misst
    # Kommt es wieder dazu, wird auch darauf wieder gewartet
    await schalten(hass, "eins", "on")
    await spaeter(hass, freezer, seconds=10)
    await setzen(hass, "sensor.zwei", "1")
    assert zeiten.misst
    await spaeter(hass, freezer, seconds=10)
    await schalten(hass, "eins", "off")
    (messung,) = zeiten.verlauf
    assert (messung["offen"], messung["dauer"]) == (0, 20)
    assert [w["grund"] for w in messung["ausgenommen"]] == ["ausgeschaltet"]
