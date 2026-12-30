"""Gemeinsames für alle Tests."""

import logging
import time

import pytest

from custom_components.ausfallwaechter import lauf, verlauf, waechter


@pytest.fixture(autouse=True)
def _eigene_integrationen(enable_custom_integrations):
    return


class Verstellt:
    """Um wie viele Sekunden die Uhr in diesem Test bisher vorgestellt wurde."""

    um = 0.0


@pytest.fixture(autouse=True)
def _monotonic_verstellt_niemand(monkeypatch) -> None:
    """Freezegun bewegt mit der Uhr auch monotonic(). Das kommt hier wieder heraus."""
    monkeypatch.setattr(Verstellt, "um", 0.0)
    for modul in (lauf, verlauf, waechter):
        monkeypatch.setattr(modul, "monotonic", lambda: time.monotonic() - Verstellt.um)


@pytest.fixture
def expected_lingering_timers(request) -> bool:
    """Manche Zeitgeber gehören Home Assistant selbst.

    Nach einem Start räumt es seine Geräteliste verzögert auf, und die Sonne, die
    als fremde Integration dient, rechnet ihren Stand laufend nach.
    """
    ausnahmen = ("neustart", "absturz", "neu_laden", "entladbare")
    return any(a in request.node.name for a in ausnahmen)


@pytest.fixture(autouse=True)
def _nichts_verschluckt(request, caplog):
    """Was der Ausfallwächter im Betrieb abfängt, soll hier trotzdem auffallen."""
    yield
    if "fangnetz" not in request.keywords:
        assert not [
            eintrag.getMessage()
            for eintrag in caplog.get_records("call")
            if eintrag.levelno >= logging.ERROR
            and eintrag.name.startswith("custom_components.ausfallwaechter")
        ]


@pytest.fixture(autouse=True)
def _schon_angelernt(request, monkeypatch) -> None:
    """Die meisten Tests prüfen das Melden, das es erst nach dem Anlernen gibt."""
    if "anlernen" not in request.keywords:
        monkeypatch.setattr(
            "custom_components.ausfallwaechter.waechter.Waechter.lernt_noch",
            lambda *_: False,
        )
