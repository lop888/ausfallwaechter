"""Jeder Teil des Wächters bleibt für sich, sonst lässt er sich nicht einzeln prüfen.

Schlägt hier etwas fehl, ist gerade eine Querverbindung entstanden. Was ein Teil von
einem anderen braucht, fragt er über den Wächter. Ändern darf nur, wem es gehört.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

ORDNER = Path(__file__).parent.parent / "custom_components/ausfallwaechter"
DATEIEN = {
    datei.stem: ast.parse(datei.read_text(encoding="utf-8"))
    for datei in ORDNER.glob("*.py")
}
# So heißen sie am Wächter, und da stehen sie
TEILE = {
    "abhaengigkeiten": "abhaengigkeiten",
    "bestaetigungen": "bestaetigung",
    "geraete": "geraeteverwaltung",
    "ladezeiten": "ladezeit",
    "lernen": "lernen",
    "nacht": "nacht",
    "stoerungen": "stoerungen",
    "verlauf": "verlauf",
}
AENDERT = {
    *("add", "append", "clear", "discard", "extend", "insert"),
    *("pop", "popitem", "remove", "setdefault", "update"),
}


def geladen(baum: ast.Module) -> set[str]:
    """Was eine Datei von hier lädt, ohne das, was nur für die Typen da ist."""
    nur_typen = {id(n) for w in baum.body if isinstance(w, ast.If) for n in ast.walk(w)}
    return {
        name
        for n in ast.walk(baum)
        if isinstance(n, ast.ImportFrom) and n.level and id(n) not in nur_typen
        for name in ([n.module] if n.module else [a.name for a in n.names])
    }


def aenderungen(baum: ast.AST):
    """Alles, was zugewiesen, gelöscht oder in seiner Liste geändert wird."""
    for n in ast.walk(baum):
        ziele = []
        if isinstance(n, ast.Assign | ast.Delete):
            ziele = n.targets
        elif isinstance(n, ast.AugAssign | ast.AnnAssign):
            ziele = [n.target]
        elif isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute):
            ziele = [n.func.value] if n.func.attr in AENDERT else []
        for ziel in ziele:
            einzeln = ziel.elts if isinstance(ziel, ast.Tuple | ast.List) else [ziel]
            yield from map(ast.unparse, einzeln)


@pytest.mark.parametrize("datei", TEILE.values())
def test_kein_teil_laedt_einen_anderen(datei) -> None:
    """Den Wächter kennen sie nur als Typ, denn er lädt sie."""
    assert not geladen(DATEIEN[datei]) & {*TEILE.values(), "waechter"}


@pytest.mark.parametrize("datei", sorted(DATEIEN))
def test_niemand_greift_in_andere_hinein(datei) -> None:
    """Was mit _ beginnt, gehört dem Objekt selbst."""
    eigen = ("self", "cls", "super()")
    fremd = {
        ast.unparse(n)
        for n in ast.walk(DATEIEN[datei])
        if isinstance(n, ast.Attribute) and n.attr[0] == "_" and n.attr[1] != "_"
        if ast.unparse(n.value) not in eigen and n.attr != "_replace"
    }
    assert not fremd


@pytest.mark.parametrize("datei", sorted(DATEIEN))
def test_nur_der_besitzer_aendert_etwas(datei) -> None:
    """Der Lauf von Home Assistant ist die Ausnahme: Er gehört allen zusammen."""
    vorne = ("self._w.", "self._waechter.", *(f"self.{teil}." for teil in TEILE))
    fremd = {
        ziel
        for ziel in aenderungen(DATEIEN[datei])
        if ziel.startswith(vorne) and not ziel.startswith("self._w.lauf.")
    }
    assert not fremd
