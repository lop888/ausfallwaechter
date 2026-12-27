"""Jeder Schlüssel braucht in jeder Sprache einen Text."""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

import pytest

from custom_components.ausfallwaechter.const import (
    PRUEFUNGEN,
    ZWECKE,
    Betrieb,
    Grund,
    Status,
)
from custom_components.ausfallwaechter.texte import _TEXTE, _texte

INTEGRATION = Path(__file__).parent.parent / "custom_components/ausfallwaechter"
SPRACHEN = sorted(p.stem for p in (INTEGRATION / "translations").glob("*.json"))


def _lesen(sprache: str) -> dict:
    return json.loads((INTEGRATION / f"translations/{sprache}.json").read_text("utf-8"))


def _pfade(d: dict, vorne: str = "") -> set[str]:
    erg = set()
    for k, v in d.items():
        erg |= _pfade(v, f"{vorne}{k}.") if isinstance(v, dict) else {vorne + k}
    return erg


@pytest.mark.parametrize("sprache", SPRACHEN)
def test_vollstaendig(sprache: str) -> None:
    texte = _lesen(sprache)
    assert _pfade(texte) == _pfade(_lesen("de"))
    assert set(texte["selector"]["zweck"]["options"]) == set(ZWECKE)
    assert set(texte["selector"]["pruefungen"]["options"]) == set(PRUEFUNGEN)
    for name in ("ampel", "gesamt"):
        assert set(texte["entity"]["sensor"][name]["state"]) == set(Status)


def test_betrieb_hat_text() -> None:
    for sprache in SPRACHEN:
        sensor = _lesen(sprache)["entity"]["sensor"]["betrieb"]
        assert set(sensor["state"]) == set(Betrieb)


def test_fehlercodes_haben_text() -> None:
    quelle = (INTEGRATION / "config_flow.py").read_text("utf-8")
    codes = {
        k.value.value
        for k in ast.walk(ast.parse(quelle))
        if isinstance(k, ast.Assign)
        and isinstance(k.targets[0], ast.Subscript)
        and getattr(k.targets[0].value, "id", "") == "fehler"
        and isinstance(k.value, ast.Constant)
    }
    assert codes == set(_lesen("de")["config_subentries"]["profil"]["error"])


@pytest.mark.parametrize("sprache", list(_TEXTE))
def test_meldungen(sprache: str) -> None:
    gebraucht = {*Grund, Status.OK, Status.START} - {Grund.NICHT_BEWERTET}
    texte = _TEXTE[sprache]["meldung"]
    assert gebraucht <= set(texte)
    for key in gebraucht:
        assert "Haus" in texte[key].format(was="Haus", wert="1", ursache="x")


BOARD = INTEGRATION / "www/ausfallwaechter-board.js"
BOARD_SPRACHEN = {p.stem: p for p in (INTEGRATION / "www/sprachen").glob("*.json")}


def test_board_kennt_jede_sprache() -> None:
    """Was es als Dialog gibt, gibt es auch am Board und in den Meldungen."""
    dialoge = {s.partition("-")[0] for s in SPRACHEN}
    im_code = re.search(r"const SPRACHEN = \[(.*?)\]", BOARD.read_text("utf-8"))[1]
    assert set(re.findall(r'"(\w+)"', im_code)) == set(BOARD_SPRACHEN)
    assert {*BOARD_SPRACHEN, "de", "en"} == dialoge == set(_TEXTE)


@pytest.mark.parametrize("sprache", BOARD_SPRACHEN)
def test_board_texte(sprache: str) -> None:
    texte = json.loads(BOARD_SPRACHEN[sprache].read_text("utf-8"))
    text = r'"((?:[^"\\]|\\.)*)"'
    paare = rf"(?:_t\(|\[)\s*{text},\s*{text}\s*[\],)]"
    code = BOARD.read_text("utf-8").split("const SPRACHEN = ")
    gebraucht = {en for teil in code for _, en in re.findall(paare, teil)}
    keine_texte = {"aus", "English", "unavailable", "ring", "gelb", "laden", "da", ""}
    gebraucht -= {"Design", *keine_texte}
    assert len(gebraucht) > 90
    assert gebraucht <= set(texte)
    for en, uebersetzt in texte.items():
        assert set(re.findall(r"\{\d\}", en)) == set(re.findall(r"\{\d\}", uebersetzt))


def test_verwandte_sprachen() -> None:
    assert _texte("pt-BR", "meldung") is _TEXTE["pt"]["meldung"]
    assert _texte("nn", "meldung") is _TEXTE["nb"]["meldung"]
    assert _texte("gsw", "meldung") is _TEXTE["de"]["meldung"]
    assert _texte("ja", "meldung") is _TEXTE["en"]["meldung"]
