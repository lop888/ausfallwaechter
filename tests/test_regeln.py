"""Die reine Regelrechnung."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from homeassistant.core import State
from homeassistant.util import dt as dt_util

from custom_components.ausfallwaechter.const import Grund, Status
from custom_components.ausfallwaechter.regeln import (
    Ergebnis,
    Regel,
    pruefe,
    zusammenfassen,
)

JETZT = datetime(2026, 12, 27, 12, 0, tzinfo=UTC)
ALLE = ["offline", "unbekannt"]


def stunden(h: float) -> datetime:
    return JETZT - timedelta(hours=h)


def regel(*pruefungen: str, **mehr) -> Regel:
    return Regel.aus({"pruefungen": list(pruefungen), **mehr})


def zustand(wert: str, alt: float = 1) -> State:
    return State("sensor.x", wert, last_changed=stunden(alt))


@pytest.mark.parametrize(
    ("r", "wert", "grund"),
    [
        (regel(*ALLE), "unavailable", Grund.OFFLINE),
        (regel(*ALLE), "unknown", Grund.UNBEKANNT),
        (regel(*ALLE), "5", None),
        (regel("wert", werte_gut=["on"]), "off", Grund.WERT),
        (regel("wert", werte_gut=[" ON "]), "on", None),
        (regel("wert", werte_schlecht=["Fehler"]), "fehler", Grund.WERT),
        (regel("wert", werte_schlecht=["Fehler"]), "gut", None),
        (regel("bereich", wert_min=0), "-0.1", Grund.ZU_NIEDRIG),
        (regel("bereich", wert_min=0, wert_max=10), "0", None),
        (regel("bereich", wert_min=0, wert_max=10), "10.0", None),
        (regel("bereich", wert_max=0), "0.1", Grund.ZU_HOCH),
        (regel("bereich", wert_max=1), "abc", Grund.KEINE_ZAHL),
        (regel("bereich", wert_max=1), "nan", Grund.KEINE_ZAHL),
        (regel("bereich", wert_max=1), "inf", Grund.KEINE_ZAHL),
        (regel("bereich", wert_max=1), "", Grund.KEINE_ZAHL),
    ],
)
def test_grund(r: Regel, wert: str, grund: Grund | None) -> None:
    befund = pruefe(r, zustand(wert), JETZT, None)
    assert befund.grund == grund
    assert not befund.pause
    if grund:
        assert befund.seit == stunden(1)


@pytest.mark.parametrize("wert", ["unavailable", "unknown"])
def test_nicht_gewaehlt_ist_pause(wert: str) -> None:
    befund = pruefe(regel("bereich", wert_min=1), zustand(wert), JETZT, None)
    assert befund.pause
    assert befund.grund == Grund.KEIN_WERT


def test_fehlt() -> None:
    assert pruefe(regel("offline"), None, JETZT, None).grund == Grund.FEHLT
    assert pruefe(regel("wert", werte_gut=["a"]), None, JETZT, None).pause


def test_unveraendert() -> None:
    r = regel("unveraendert", unveraendert_seit={"hours": 2})
    assert pruefe(r, zustand("5", 1.9), JETZT, None).grund is None
    befund = pruefe(r, zustand("5", 3), JETZT, None)
    assert befund.grund == Grund.UNVERAENDERT
    assert befund.seit == stunden(1)
    # Erst seit einer Stunde wird überhaupt geprüft
    assert pruefe(r, zustand("5", 3), JETZT, stunden(1)).grund is None


def test_seit_nie_vor_beginn_und_nie_in_der_zukunft() -> None:
    r = regel("offline")
    assert pruefe(r, zustand("unavailable", 9), JETZT, stunden(1)).seit == stunden(1)
    assert pruefe(r, zustand("unavailable", -1), JETZT, None).seit == JETZT


@pytest.mark.parametrize(
    ("von", "bis", "uhr", "offen", "beginn"),
    [
        ("08:00:00", "18:00:00", "07:59:59", False, None),
        ("08:00:00", "18:00:00", "08:00:00", True, "2026-06-10T08:00:00"),
        ("08:00:00", "18:00:00", "18:00:00", False, None),
        ("22:00:00", "06:00:00", "23:00:00", True, "2026-06-10T22:00:00"),
        ("22:00:00", "06:00:00", "05:59:00", True, "2026-06-09T22:00:00"),
        ("22:00:00", "06:00:00", "06:00:00", False, None),
        ("00:00:00", "06:00:00", "00:00:00", True, "2026-06-10T00:00:00"),
        ("18:00:00", "00:00:00", "23:59:59", True, "2026-06-10T18:00:00"),
        ("18:00:00", "00:00:00", "00:00:00", False, None),
    ],
)
def test_fenster(von, bis, uhr, offen, beginn) -> None:
    zone = dt_util.get_time_zone("Europe/Berlin")
    dt_util.set_default_time_zone(zone)
    r = regel("offline", "zeitfenster", zeit_von=von, zeit_bis=bis)
    jetzt = datetime.fromisoformat(f"2026-06-10T{uhr}").replace(tzinfo=zone)
    ist, ab = r.fenster(jetzt.astimezone(UTC))
    assert ist is offen
    soll = beginn and datetime.fromisoformat(beginn).replace(tzinfo=zone)
    assert ab == (soll or None)


def test_fenster_zeitumstellung() -> None:
    """In der Nacht der Umstellung liegt der Beginn nie in der Zukunft."""
    zone = dt_util.get_time_zone("Europe/Berlin")
    dt_util.set_default_time_zone(zone)
    r = regel("offline", "zeitfenster", zeit_von="02:30:00", zeit_bis="12:00:00")
    for tag in (datetime(2026, 3, 29, tzinfo=UTC), datetime(2026, 10, 25, tzinfo=UTC)):
        for minute in range(0, 24 * 60, 5):
            jetzt = tag + timedelta(minutes=minute)
            offen, ab = r.fenster(jetzt)
            if offen:
                assert ab <= jetzt, jetzt


def _e(status: Status, h: float = 1, **mehr) -> Ergebnis:
    return Ergebnis(status, Grund.OFFLINE, stunden(h), **mehr)


def test_stillstand() -> None:
    ok, rot = Ergebnis(Status.OK), _e(Status.AUSFALL, 3)
    still = Ergebnis(Status.GESTOERT, Grund.UNVERAENDERT, stunden(2))
    still2 = Ergebnis(Status.GESTOERT, Grund.UNVERAENDERT, stunden(1))
    pause = Ergebnis(Status.PAUSE, Grund.KEIN_WERT)
    assert zusammenfassen([still, still2, ok]).status is Status.OK
    assert zusammenfassen([still, still2, pause]) == still2
    assert zusammenfassen([still, Ergebnis(Status.START)]).status is Status.START
    for teile in ([still, rot], [still, rot, ok]):
        erg = zusammenfassen(teile)
        assert (erg.status, erg.grund) == (Status.GESTOERT, Grund.TEILWEISE)
        assert erg.seit == stunden(3)


def test_zusammenfassen() -> None:
    ok, pause = Ergebnis(Status.OK), Ergebnis(Status.PAUSE, Grund.KEIN_WERT)
    rot, rot2 = _e(Status.AUSFALL, 3), _e(Status.AUSFALL, 2)
    gelb = _e(Status.GESTOERT, 1, meldung_ab=JETZT + timedelta(hours=1))
    start = Ergebnis(Status.START)
    assert zusammenfassen([rot, rot2]) == rot2
    assert zusammenfassen([rot, pause]) == rot
    assert zusammenfassen([pause, pause]).status is Status.PAUSE
    assert zusammenfassen([ok, pause]).status is Status.OK
    assert zusammenfassen([ok, start]).status is Status.START
    teil = zusammenfassen([ok, rot, gelb])
    assert (teil.status, teil.grund) == (Status.GESTOERT, Grund.TEILWEISE)
    assert teil.seit == stunden(3)
    alle = zusammenfassen([rot, gelb])
    assert (alle.status, alle.grund) == (Status.GESTOERT, Grund.OFFLINE)
    assert (alle.seit, alle.meldung_ab) == (stunden(1), gelb.meldung_ab)
