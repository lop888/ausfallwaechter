"""Geht bei einer Ampel etwas schief, wird nur sie gelb. Alles andere läuft weiter.

Bis 0.6.10 genügte dafür ein einziges seltsames Gerät: Danach wurde nichts mehr rot. Die
Fehler hier sind eingebaut. Einen echten Auslöser kennen wir gerade nicht.
"""

from __future__ import annotations

import logging
import random
from datetime import timedelta
from inspect import iscoroutinefunction, isfunction

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.util import dt as dt_util

from custom_components.ausfallwaechter import lernen, sensor, switch, waechter
from custom_components.ausfallwaechter.abhaengigkeiten import Abhaengigkeiten
from custom_components.ausfallwaechter.ampel import Ampel
from custom_components.ausfallwaechter.bestaetigung import Bestaetigungen
from custom_components.ausfallwaechter.geraeteverwaltung import Geraeteverwaltung
from custom_components.ausfallwaechter.ladezeit import Ladezeiten
from custom_components.ausfallwaechter.lauf import Lauf
from custom_components.ausfallwaechter.lernen import Lernen
from custom_components.ausfallwaechter.nacht import Nacht
from custom_components.ausfallwaechter.stoerungen import Stoerungen
from custom_components.ausfallwaechter.verlauf import Verlauf
from custom_components.ausfallwaechter.waechter import Waechter

from .test_erweitert import dienst, netz  # noqa: F401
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
from .test_pruefzeit import AUTO, takt
from .test_quote import MITTAG, achse
from .test_quote import pruefen as quote
from .test_verlauf import gezaehlt, neu_laden, schalten

pytestmark = pytest.mark.fangnetz

GELB = ("gestoert", "gelb", "fehler")


@pytest.fixture
def kaputt(monkeypatch) -> set[str]:
    """Entitäten, deren Wert sich gerade nicht prüfen lässt. Offline geht immer."""
    betroffen: set[str] = set()
    echt = waechter.pruefe

    def pruefe(regel, state, *args, **kwargs):
        if state and state.entity_id in betroffen and state.state != "unavailable":
            raise RuntimeError(f"Probe {state.entity_id}")
        return echt(regel, state, *args, **kwargs)

    monkeypatch.setattr(waechter, "pruefe", pruefe)
    return betroffen


def scheitern(monkeypatch, wo, name, wann=lambda *_: True) -> None:
    """Diese Stelle geht ab jetzt schief, für alles oder nur, wenn „wann“ zutrifft."""
    echt = getattr(wo, name)

    def neu(*args, **kwargs):
        if wann(*args):
            raise RuntimeError(f"Probe {name}")
        return echt(*args, **kwargs)

    monkeypatch.setattr(wo, name, neu)


def im_log(caplog) -> list[str]:
    return [
        r.getMessage().split(":")[0]
        for r in caplog.records
        if r.levelno >= logging.ERROR and "ausfallwaechter" in r.name
    ]


def stand(hass, name="x") -> tuple[str, str, str | None]:
    a = ampel(hass, name)
    return a.state, a.attributes["farbe"], a.attributes["grund"]


async def zwei(hass, freezer, **mehr):
    """Zwei Geräte, jedes mit eigenem Profil. Kaputt ist immer nur das erste."""
    await hass.config.async_set_time_zone("Europe/Berlin")
    freezer.move_to(MITTAG)
    entry = await einrichten(hass)
    for n in "xy":
        await setzen(hass, f"sensor.{n}", "1")
        angaben = {"name": n.upper(), "modus": "manuell", **mehr}
        await profil(hass, entry, [f"sensor.{n}"], **angaben)
    return entry


async def beide_rot(hass, freezer) -> None:
    """Das ist die Hauptsache: Was ausfällt, wird auch gemeldet."""
    for n in "xy":
        await setzen(hass, f"sensor.{n}", "unavailable")
    await spaeter(hass, freezer, minutes=5)
    assert ampel(hass, "x").state == ampel(hass, "y").state == "ausfall"
    gesamt = ampel(hass, "gesamt")
    assert (gesamt.state, gesamt.attributes["ausfall"]) == ("ausfall", 2)
    assert hass.states.get("binary_sensor.ampel_ausfall").state == "on"


# --- Eine Ampel lässt sich nicht prüfen -----------------------------------------------


async def test_nur_diese_eine(hass, freezer, caplog, kaputt) -> None:
    await zwei(hass, freezer)
    kaputt.add("sensor.x")
    await setzen(hass, "sensor.x", "2")
    x = ampel(hass, "x")
    assert stand(hass) == GELB
    assert x.attributes["meldung"] == "x cannot be checked, see the log for details"
    assert x.attributes["erkannt_an"] == "sensor.x"
    assert x.attributes["seit"] == dt_util.utcnow()
    assert x.attributes["meldung_ab"] is None
    assert ampel(hass, "gesamt").state == "gestoert"

    await setzen(hass, "sensor.y", "unavailable")
    await spaeter(hass, freezer, minutes=5)
    assert ampel(hass, "y").state == "ausfall"
    gesamt = ampel(hass, "gesamt").attributes
    assert (gesamt["ausfall"], gesamt["gestoert"]) == (1, 1)
    await spaeter(hass, freezer, hours=9)
    # Gelb bleibt gelb, und nichts davon füllt die Datenbank oder das Log
    assert ampel(hass, "x").last_updated == x.last_updated
    assert im_log(caplog) == ["x (sensor.x)"]
    (eintrag,) = (r for r in caplog.records if r.levelno >= logging.ERROR)
    assert "Probe sensor.x" in str(eintrag.exc_info[1])

    kaputt.clear()
    await spaeter(hass, freezer, seconds=10)
    assert ampel(hass, "x").state == "ok"


async def test_auf_deutsch(hass, freezer, kaputt) -> None:
    hass.config.language = "de"
    await zwei(hass, freezer)
    kaputt.add("sensor.x")
    await setzen(hass, "sensor.x", "2")
    meldung = ampel(hass, "x").attributes["meldung"]
    assert meldung == "x lässt sich nicht prüfen, Näheres steht im Log"


async def test_ausfall_davor_und_danach(hass, freezer, kaputt) -> None:
    """Dazwischen lief das Gerät. Der nächste Ausfall ist deshalb ein neuer."""
    entry = await zwei(hass, freezer)
    null = dt_util.utcnow()
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=10)
    assert ampel(hass, "x").state == "ausfall"
    kaputt.add("sensor.x")
    await setzen(hass, "sensor.x", "2")
    assert stand(hass) == GELB
    await spaeter(hass, freezer, minutes=10)
    await setzen(hass, "sensor.x", "unavailable")
    weg = dt_util.utcnow()
    x = ampel(hass, "x")
    assert (x.state, x.attributes["seit"]) == ("gestoert", weg)
    assert x.attributes["meldung_ab"] == weg + timedelta(minutes=5)
    await spaeter(hass, freezer, minutes=5)
    assert ampel(hass, "x").state == "ausfall"
    assert gezaehlt(entry, "x", null) == [(0, 10), (20, 25)]
    # Was sich nicht prüfen ließ, zählt weder als in Ordnung noch als Ausfall
    quote(entry, 0, 15)


async def test_zaehlt_nicht_als_ueberwacht(hass, freezer, kaputt) -> None:
    entry = await zwei(hass, freezer)
    await spaeter(hass, freezer, minutes=10)
    kaputt.add("sensor.x")
    await setzen(hass, "sensor.x", "2")
    await spaeter(hass, freezer, minutes=30)
    quote(entry, 10, 0)
    kaputt.clear()
    await setzen(hass, "sensor.x", "3")
    await spaeter(hass, freezer, minutes=5)
    quote(entry, 15, 0)
    quote(entry, 45, 0, "y")


async def test_weiss_ich_schon(hass, freezer, kaputt) -> None:
    await zwei(hass, freezer)
    kaputt.add("sensor.x")
    await setzen(hass, "sensor.x", "2")
    await dienst(hass, "bestaetigen", "sensor.ampel_x")
    assert stand(hass) == ("pause", "blau", "bekannt")
    await spaeter(hass, freezer, hours=1)
    assert stand(hass) == ("pause", "blau", "bekannt")
    await dienst(hass, "wieder_melden", "sensor.ampel_x")
    assert stand(hass) == GELB


async def test_ausgeschaltet_bleibt_aus(hass, freezer, monkeypatch) -> None:
    """Auch wenn es schon schiefgeht, bevor überhaupt danach gefragt wird."""
    await zwei(hass, freezer)
    scheitern(monkeypatch, Waechter, "_entitaet", lambda s, a, *_: a.name == "x")
    await spaeter(hass, freezer, seconds=10)
    assert stand(hass) == GELB
    await schalten(hass, "x", "off")
    assert stand(hass) == ("pause", "blau", "ausgeschaltet")
    await schalten(hass, "x", "on")
    assert stand(hass) == GELB


@pytest.mark.anlernen
async def test_beim_anlernen(hass, freezer, kaputt) -> None:
    """Das gibt sich nicht von selbst, also steht es gleich da."""
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    await profil(hass, entry, ["sensor.x"])
    kaputt.add("sensor.x")
    await setzen(hass, "sensor.x", "2")
    assert stand(hass) == GELB
    await setzen(hass, "sensor.x", "unavailable")
    assert stand(hass) == ("pause", "blau", "lernt")


async def test_nach_dem_neustart(hass, freezer, hass_storage, kaputt) -> None:
    """Da fehlt manchen noch die Hälfte. Gelb wird es erst nach der Anlaufzeit."""
    entry = await zwei(hass, freezer)
    kaputt.add("sensor.x")
    await neustart(hass, entry, hass_storage)
    assert stand(hass) == ("start", "grau", None)
    await gestartet(hass)
    assert stand(hass) == ("start", "grau", None)
    await spaeter(hass, freezer, seconds=130)
    assert stand(hass) == GELB
    assert ampel(hass, "y").state == "ok"


async def test_neu_laden(hass, freezer, caplog, kaputt) -> None:
    entry = await zwei(hass, freezer)
    kaputt.add("sensor.x")
    await setzen(hass, "sensor.x", "2")
    await neu_laden(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    assert stand(hass) == GELB
    assert im_log(caplog) == ["x (sensor.x)"] * 2  # nach jedem Laden einmal


async def test_schreibt_nicht_staendig_auf_die_platte(
    hass, freezer, monkeypatch
) -> None:
    """Auch dann nicht, wenn die Störung schon angelegt ist, bevor es schiefgeht.

    Die Meldezeit gehört auch zu den Angaben an der Ampel. Gelb wird sie trotzdem.
    """
    await zwei(hass, freezer)
    scheitern(monkeypatch, Lernen, "meldezeit", lambda _, a: a.name == "x")
    await setzen(hass, "sensor.x", "unavailable")
    assert stand(hass) == GELB
    assert "cannot be checked" in ampel(hass, "x").attributes["meldung"]
    await spaeter(hass, freezer, seconds=10)
    gespeichert = []
    monkeypatch.setattr(Waechter, "spaeter_speichern", gespeichert.append)
    for _ in range(20):
        await spaeter(hass, freezer, seconds=10)
    assert stand(hass) == GELB
    assert gespeichert == []


async def test_uhr_zurueckgestellt(hass, freezer, kaputt) -> None:
    await zwei(hass, freezer)
    kaputt.add("sensor.x")
    await setzen(hass, "sensor.x", "2")
    freezer.tick(timedelta(hours=-1))
    await setzen(hass, "sensor.x", "3")
    assert ampel(hass, "x").attributes["seit"] == dt_util.utcnow()


async def test_einer_von_drei_anzeigern(hass, freezer, fremd, kaputt) -> None:  # noqa: F811
    """Rot wird sie trotzdem, sobald alle drei weg sind."""
    entry = await einrichten(hass)
    alle = [f"sensor.dach_{n}" for n in "abc"]
    await profil(hass, entry, alle, zweck="integration")
    (name,) = (
        s.entity_id.removeprefix("sensor.ampel_")
        for s in hass.states.async_all("sensor")
        if "ziel" in s.attributes
    )
    kaputt.add("sensor.dach_b")
    await setzen(hass, "sensor.dach_b", "2")
    assert stand(hass, name) == GELB
    assert "(detected by sensor.dach_b)" in ampel(hass, name).attributes["meldung"]
    for e in alle:
        await setzen(hass, e, "unavailable")
    await spaeter(hass, freezer, minutes=5)
    assert ampel(hass, name).state == "ausfall"


async def test_ist_keine_ursache(hass, freezer, netz, kaputt) -> None:  # noqa: F811
    """Vom Switch ist nichts bekannt. Also wird gemeldet, was an ihm hängt."""
    kaputt.add("sensor.switch")
    await setzen(hass, "sensor.switch", "2")
    assert stand(hass, "switch") == GELB
    await setzen(hass, "sensor.ap", "unavailable")
    await spaeter(hass, freezer, minutes=5)
    assert ampel(hass, "ap").state == "ausfall"


# --- Etwas anderes geht schief: Gemeldet wird trotzdem --------------------------------


@pytest.mark.parametrize(
    "stelle",
    [
        (Verlauf, "notieren", lambda _, a, *__: a.name == "x"),
        (Verlauf, "wach"),
        (Lernen, "fremdes_verwerfen", lambda _, a: a.name == "x"),
        (Bestaetigungen, "bestaetigt", lambda _, a, *__: a.name == "x"),
        (Ladezeiten, "messen"),
    ],
    ids=["Verlauf", "Uhr", "Lernen", "Bekannt", "Ladezeit"],
)
async def test_nebensachen(hass, freezer, caplog, monkeypatch, stelle) -> None:
    entry = await zwei(hass, freezer)
    scheitern(monkeypatch, *stelle)
    await beide_rot(hass, freezer)
    assert len(im_log(caplog)) == 1
    await neu_laden(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    assert ampel(hass, "x").state == ampel(hass, "y").state == "ausfall"


async def test_eine_anzeige(hass, freezer, caplog, monkeypatch) -> None:
    await zwei(hass, freezer)
    kaputt = property(lambda _: 1 / 0)
    monkeypatch.setattr(switch.ProfilSchalter, "extra_state_attributes", kaputt)
    monkeypatch.setattr(sensor.HomeAssistantLauf, "native_value", kaputt)
    await beide_rot(hass, freezer)
    assert im_log(caplog) == ["Gesamtanzeigen"]


async def test_wo_es_sonst_noch_hakt(hass, freezer, caplog, monkeypatch) -> None:
    """Dann bleibt diese Ampel, wie sie ist, und die andere läuft weiter."""
    await zwei(hass, freezer)
    scheitern(monkeypatch, Waechter, "_stellen", lambda _, a, *__: a.name == "x")
    for n in "xy":
        await setzen(hass, f"sensor.{n}", "unavailable")
    await spaeter(hass, freezer, minutes=5)
    assert (ampel(hass, "x").state, ampel(hass, "y").state) == ("ok", "ausfall")
    assert im_log(caplog) == ["x"]


async def test_eine_laesst_sich_nicht_schreiben(
    hass, freezer, caplog, monkeypatch
) -> None:
    await zwei(hass, freezer)
    farben = property(lambda s: {} if s._ampel.name == "y" else 1 / 0)
    monkeypatch.setattr(sensor.AmpelSensor, "extra_state_attributes", farben)
    for n in "xy":
        await setzen(hass, f"sensor.{n}", "unavailable")
    await spaeter(hass, freezer, minutes=5)
    assert (ampel(hass, "x").state, ampel(hass, "y").state) == ("ok", "ausfall")
    assert ampel(hass, "gesamt").attributes["ausfall"] == 2
    assert im_log(caplog) == ["x"]


async def test_eine_meldung_fehlt(hass, freezer, monkeypatch) -> None:
    """Rot wird sie trotzdem, und in der Gesamtampel zählt sie mit."""
    await zwei(hass, freezer)
    scheitern(monkeypatch, sensor, "meldung", lambda a, _: a.name == "x")
    await beide_rot(hass, freezer)
    assert ampel(hass, "x").attributes["meldung"] == "x"
    gesamt = ampel(hass, "gesamt").attributes
    assert (gesamt["meldungen"], gesamt["weitere"]) == (["y is offline"], 1)


async def test_verlauf_am_board(hass, freezer, caplog, monkeypatch) -> None:
    entry = await zwei(hass, freezer)
    await beide_rot(hass, freezer)
    scheitern(monkeypatch, Verlauf, "_ungeprueft", lambda _, k, *__: k in erste)
    erste = [a.key for a in entry.runtime_data.ampeln.values() if a.name == "x"]
    bericht = entry.runtime_data.verlauf.bericht()
    assert [a["name"] for a in bericht["ampeln"]] == ["y"]
    assert achse(entry, "y")["quote"] == 0
    assert im_log(caplog) == ["x"]


# --- Lernen, Starten und Beenden ------------------------------------------------------


@pytest.mark.anlernen
@pytest.mark.parametrize(
    "stelle",
    [
        (Lernen, "_auffaellig"),
        (Lernen, "_lernen"),
        (lernen, "aktivste"),
        (lernen, "erneuern_tage"),
    ],
    ids=lambda s: s[1],
)
async def test_lernen(hass, freezer, caplog, monkeypatch, stelle) -> None:
    """Sonst bliebe alles beim Anlernen stehen, und niemand meldete je etwas."""
    entry = await einrichten(hass)
    pruefungen = ["offline", "unveraendert"]
    for n in "xy":
        await setzen(hass, f"sensor.{n}", "0")
        mehr = {"zweck": "geraet", "aktivste_erneuern": 3, "name": n}
        await profil(hass, entry, [f"sensor.{n}"], pruefungen, AUTO, **mehr)
    # Lässt sich nicht einmal sagen, was ansteht, trifft es nur dieses eine Profil
    haengt = stelle[1] == "erneuern_tage"
    erste = [s.data for s in entry.subentries.values()][:1]
    scheitern(monkeypatch, *stelle, lambda *a: not haengt or a[0] in erste)
    for _ in range(26):
        await takt(hass, freezer, "sensor.x", 30, 1)
        await takt(hass, freezer, "sensor.y", 30, 1)
    betrieb = [hass.states.get(f"sensor.ampel_betrieb_{n}").state for n in "xy"]
    assert betrieb == ["sucht" if haengt else "auto", "auto"]
    assert im_log(caplog) == ["Profil x", "Profil y"][: 1 if haengt else 2]
    for n in "xy":
        await setzen(hass, f"sensor.{n}", "unavailable")
    await spaeter(hass, freezer, minutes=5)
    assert ampel(hass, "x").state == ("pause" if haengt else "ausfall")
    assert ampel(hass, "y").state == "ausfall"


async def test_ladezeiten_beim_neustart(
    hass, freezer, caplog, monkeypatch, hass_storage
) -> None:
    entry = await zwei(hass, freezer)
    scheitern(monkeypatch, Ladezeiten, "bericht")
    await neustart(hass, entry, hass_storage)
    await gestartet(hass)
    await spaeter(hass, freezer, seconds=130)
    await beide_rot(hass, freezer)
    assert set(im_log(caplog)) == {"Ladezeiten"}


async def test_beenden_und_neustart(hass, freezer, monkeypatch, hass_storage) -> None:
    """Der Stand wird gesichert, was auch immer beim Beenden schiefgeht."""
    entry = await zwei(hass, freezer)
    await beide_rot(hass, freezer)
    seit = ampel(hass, "x").attributes["seit"]
    scheitern(monkeypatch, Ladezeiten, "abbrechen")
    scheitern(monkeypatch, Verlauf, "wach")
    for a in entry.runtime_data.ampeln.values():
        monkeypatch.setattr(a, "melden", lambda: 1 / 0)
    ende = dt_util.utcnow()
    await neustart(hass, entry, hass_storage)
    lauf = ampel(hass, "home_assistant").attributes
    assert (lauf["sauber_beendet"], lauf["letztes_ende"]) == (True, ende)
    await gestartet(hass)
    await spaeter(hass, freezer, seconds=130)
    x = ampel(hass, "x")
    assert (x.state, x.attributes["seit"]) == ("ausfall", seit)


# --- Alles einmal ---------------------------------------------------------------------

# Die verteilen nur, was zu tun ist. Ohne sie geht wirklich nichts
GERUEST = {
    "Waechter._takt",
    "Waechter.pruefen",
    "Waechter.alle_pruefen",
    "Waechter._stellen",
    "Waechter.schreiben",
    "Waechter.uhr_lesen",
    "Waechter.gesamt_melden",
    "Waechter.bereit",
    "Waechter.fuer_sich",
    "Abhaengigkeiten.mit_abhaengigen",
}
# Die ruft Home Assistant beim Speichern auf und meldet selbst, was dabei schiefgeht
SPEICHERN = ("_daten", "daten")
TEILE = (
    Waechter,
    Abhaengigkeiten,
    Ampel,
    Bestaetigungen,
    Geraeteverwaltung,
    Ladezeiten,
    Lauf,
    Lernen,
    Nacht,
    Stoerungen,
    Verlauf,
)


def alle_funktionen():
    for klasse in TEILE:
        for name, was in vars(klasse).items():
            voll = f"{klasse.__name__}.{name}"
            if name.startswith("__") or name in SPEICHERN or voll in GERUEST:
                continue
            if iscoroutinefunction(was):
                continue
            if isfunction(was) or isinstance(was, property):
                yield pytest.param(klasse, name, id=voll)


@pytest.mark.parametrize(("klasse", "name"), alle_funktionen())
async def test_jede_einmal(hass, freezer, monkeypatch, klasse, name) -> None:
    """Jede scheitert einmal, nur nicht gerade dann, wenn es um y geht."""
    zeiten = {"unveraendert_seit": {"hours": 3}, "zeit_von": "12:00"}
    zeiten["zeit_bis"] = "11:00"
    entry = await zwei(
        hass,
        freezer,
        pruefungen=["offline", "unveraendert", "zeitfenster"],
        details=zeiten,
    )
    um_y = []

    def merken(stelle) -> None:
        echt = getattr(Waechter, stelle)

        def neu(self, a, *args):
            um_y.append(a.name == "y")
            try:
                return echt(self, a, *args)
            finally:
                um_y.pop()

        monkeypatch.setattr(Waechter, stelle, neu)

    def kaputt(echt):
        def neu(*args, **kwargs):
            if um_y and um_y[-1]:
                return echt(*args, **kwargs)
            raise RuntimeError(f"Probe {name}")

        return neu

    merken("_stellen")
    merken("schreiben")
    was = vars(klasse)[name]
    neu = property(kaputt(was.fget)) if isinstance(was, property) else kaputt(was)
    monkeypatch.setattr(klasse, name, neu)
    for n in "xy":
        hass.states.async_set(f"sensor.{n}", "unavailable")
        await hass.async_block_till_done()
    await spaeter(hass, freezer, minutes=5)
    assert ampel(hass, "y").state == "ausfall"
    assert hass.states.get("binary_sensor.ampel_ausfall").state == "on"
    assert entry.state is ConfigEntryState.LOADED


# --- Zufällige Abläufe ----------------------------------------------------------------


@pytest.mark.parametrize("saat", range(20))
async def test_zufall(hass, freezer, monkeypatch, kaputt, saat) -> None:
    """Was auch immer bei x schiefgeht: y meldet jedes Mal auf die Sekunde genau."""
    zufall = random.Random(saat)
    entry = await zwei(hass, freezer, meldezeit={"seconds": 60})
    stoert: set[str] = set()
    for wo, name in (
        (Verlauf, "notieren"),
        (Lernen, "fremdes_verwerfen"),
        (Bestaetigungen, "bestaetigt"),
        (Waechter, "_entitaet"),
    ):
        scheitern(
            monkeypatch,
            wo,
            name,
            lambda _, a, *__, name=name: a.name == "x" and name in stoert,
        )
    for name in ("wach", "bericht"):
        scheitern(monkeypatch, Verlauf, name, lambda *_, name=name: name in stoert)
    weg: dict[str, int | None] = {"x": None, "y": None}
    for schritt in range(60):
        tat = zufall.random()
        if tat < 0.35:
            n = zufall.choice("xy")
            if zufall.random() < 0.5:
                weg[n] = None
                await setzen(hass, f"sensor.{n}", zufall.choice("123"))
            else:
                weg[n] = weg[n] or 0
                await setzen(hass, f"sensor.{n}", "unavailable")
        elif tat < 0.6:
            stelle = zufall.choice(
                ["notieren", "fremdes_verwerfen", "bestaetigt", "_entitaet", "wach"]
            )
            stoert ^= {stelle}
            if zufall.random() < 0.5:
                kaputt ^= {"sensor.x"}
        elif tat < 0.65:
            await neu_laden(hass, entry)
        else:
            sekunden = zufall.choice([10, 20, 30, 70])
            weg = {n: d if d is None else d + sekunden for n, d in weg.items()}
            await spaeter(hass, freezer, seconds=sekunden)
        soll = "ok"
        if weg["y"] is not None:
            soll = "ausfall" if weg["y"] >= 60 else "gestoert"
        assert ampel(hass, "y").state == soll, (saat, schritt, weg, stoert)
        assert ampel(hass, "gesamt").attributes["ausfall"] >= (soll == "ausfall")
    # Ist alles wieder in Ordnung, stimmt auch x wieder
    stoert.clear()
    kaputt.clear()
    await setzen(hass, "sensor.x", "4")
    await spaeter(hass, freezer, seconds=10)
    assert ampel(hass, "x").state == "ok"
