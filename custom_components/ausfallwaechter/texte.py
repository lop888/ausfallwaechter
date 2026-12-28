"""Die Schlussfolgerung in einem Satz, fertig fürs Board."""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import timedelta
from pathlib import Path
from typing import Any

from .const import ZWECK_ENTITAET, Status
from .regeln import Grund
from .waechter import Ampel

# Je Sprache eine Datei. Home Assistant lädt Integrationen in einem eigenen Thread,
# deshalb darf hier beim Import gelesen werden.
_TEXTE: dict[str, dict[str, Any]] = {
    datei.stem: json.loads(datei.read_text("utf-8"))
    for datei in (Path(__file__).parent / "meldungen").glob("*.json")
}
MIT_EINHEIT = {Grund.ZU_NIEDRIG, Grund.ZU_HOCH, Grund.UNVERAENDERT}
_VERWANDT = {"gsw": "de", "nn": "nb"}


def _texte(sprache: str, teil: str) -> dict[str, Any]:
    """pt-BR → pt, nn → nb; was es nicht gibt, wird Englisch."""
    kurz = sprache.partition("-")[0]
    return _TEXTE.get(_VERWANDT.get(kurz, kurz), _TEXTE["en"])[teil]


def meldung(ampel: Ampel, sprache: str) -> str:
    texte = _texte(sprache, "meldung")
    ergebnis = ampel.ergebnis
    wert = ergebnis.wert
    if ergebnis.einheit and ergebnis.grund in MIT_EINHEIT:
        wert = f"{wert} {ergebnis.einheit}"
    was = texte[ampel.zweck].format(name=ampel.name)
    satz = texte[ergebnis.grund or ergebnis.status].format(
        was=was, wert=wert, ursache=ergebnis.ursache
    )
    if ergebnis.status not in (Status.GESTOERT, Status.AUSFALL):
        return satz
    if ampel.zweck != ZWECK_ENTITAET and ergebnis.entitaet:
        satz = texte["erkannt"].format(satz=satz, entitaet=ergebnis.entitaet)
    if ergebnis.meldung_ab:
        satz = texte["wartet"].format(satz=satz)
    return satz


def zeiten_text(zeiten: Mapping[str, timedelta], sprache: str) -> str:
    """Die gelernten Zeiten für den Dialog; leer, solange es keine gibt."""
    if not zeiten:
        return ""
    texte = _texte(sprache, "zeiten")
    teile = []
    for name, zeit in zeiten.items():
        minuten, sekunden = divmod(round(zeit.total_seconds()), 60)
        stunden, minuten = divmod(minuten, 60)
        tage, stunden = divmod(stunden, 24)
        werte = zip((tage, stunden, minuten, sekunden), texte["einheiten"], strict=True)
        text = " ".join(f"{zahl} {einheit}" for zahl, einheit in werte if zahl)
        teile.append(texte[name].format(zeit=text))
    return texte["satz"].format(teile=", ".join(teile))
