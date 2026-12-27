"""Gemeinsames für alle Tests."""

import pytest


@pytest.fixture(autouse=True)
def _eigene_integrationen(enable_custom_integrations):
    return


@pytest.fixture
def expected_lingering_timers(request) -> bool:
    """Manche Zeitgeber gehören Home Assistant selbst.

    Nach einem Start räumt es seine Geräteliste verzögert auf, und die Sonne, die
    als fremde Integration dient, rechnet ihren Stand laufend nach.
    """
    ausnahmen = ("neustart", "absturz", "neu_laden", "entladbare")
    return any(a in request.node.name for a in ausnahmen)


@pytest.fixture(autouse=True)
def _schon_angelernt(request, monkeypatch) -> None:
    """Die meisten Tests prüfen das Melden, das es erst nach dem Anlernen gibt."""
    if "anlernen" not in request.keywords:
        monkeypatch.setattr(
            "custom_components.ausfallwaechter.waechter.Waechter.lernt_noch",
            lambda *_: False,
        )
