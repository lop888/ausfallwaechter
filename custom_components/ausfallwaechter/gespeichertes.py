"""Gespeichertes lesen und Unbrauchbares dabei weglassen, statt nicht zu starten.

Kaputt gehen die Dateien selten, etwa durch eine volle Platte oder eine Änderung von
Hand. Was nicht passt, bleibt vollständig in einer eigenen Datei liegen.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from math import isfinite
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .regeln import AUSSETZER_MAX

_LOGGER = logging.getLogger(__name__)

UNLESBAR = ".unlesbar"
WEG = object()  # passt nicht und fällt weg
# Was ein Profil je Entität beobachtet und daraus gelernt hat; so steht es im Speicher
JE_ENTITAET = ("zahlen", "pausen", "aussetzer", "gelernt", "ueblich")

type Form = Callable[[Any], Any]


def text(x: Any) -> Any:
    return x if isinstance(x, str) else WEG


def ja_nein(x: Any) -> Any:
    return x if isinstance(x, bool) else WEG


def zahl(x: Any) -> Any:
    # Eine Zahl, mit der sich rechnen lässt. True ist keine, und 100 Jahre reichen
    gut = isinstance(x, int | float) and not isinstance(x, bool)
    return x if gut and abs(x) < 3.2e9 else WEG  # NaN ist nie kleiner


def grenzwert(x: Any) -> Any:
    # So, wie er im Dialog steht, auch sehr groß
    gut = isinstance(x, int | float) and not isinstance(x, bool)
    try:
        return x if gut and isfinite(x) else WEG
    except OverflowError:  # so groß, dass sich damit nicht mehr rechnen lässt
        return WEG


def bis_hoechstens(grenze: float) -> Form:
    return lambda x: x if zahl(x) is not WEG and abs(x) <= grenze else WEG


AUSSETZER = bis_hoechstens(AUSSETZER_MAX)
SONNE = bis_hoechstens(90)  # Grad


def zeit(x: Any) -> Any:
    try:
        wann = dt_util.parse_datetime(x) if isinstance(x, str) else None
    except ValueError:  # sieht aus wie eine Zeit, aber etwa im 13. Monat
        return WEG
    # Ohne Zeitzone ließe sie sich nicht vergleichen, ganz am Rand nicht verschieben
    gut = wann and wann.tzinfo and 1970 < wann.year < 9000
    return x if gut else WEG


def oder_nichts(form: Form) -> Form:
    return lambda x: None if x is None else form(x)


def liste(form: Form) -> Form:
    def lesen(x: Any) -> Any:
        if not isinstance(x, list):
            return WEG
        return [y for y in map(form, x) if y is not WEG]

    return lesen


def nach_namen(form: Form) -> Form:
    def lesen(x: Any) -> Any:
        if not isinstance(x, dict):
            return WEG
        return {k: y for k, v in x.items() if (y := form(v)) is not WEG}

    return lesen


def eintrag(noetig: dict[str, Form], **mehr: Form) -> Form:
    """Ein Verzeichnis mit festen Feldern. Was hier nicht steht, bleibt, wie es ist."""
    formen = noetig | mehr

    def lesen(x: Any) -> Any:
        if not isinstance(x, dict):
            return WEG
        erg = {k: formen[k](v) if k in formen else v for k, v in x.items()}
        erg = {k: v for k, v in erg.items() if v is not WEG}
        return erg if noetig.keys() <= erg.keys() else WEG

    return lesen


STRECKE = eintrag(
    {"von": zeit, "bis": oder_nichts(zeit), "grund": text},
    seit=zeit,
    lernt=ja_nein,
    vor=zahl,
)
WERT = eintrag({"entity_id": text, "name": text, "dauer": oder_nichts(zahl)})
VERLAUF = eintrag(
    {},
    seit=zeit,
    zuletzt=zeit,
    ausfaelle=nach_namen(liste(STRECKE)),
    pausen=nach_namen(liste(STRECKE)),
    luecken=liste(eintrag({"von": zeit, "bis": zeit}, vor=zahl)),
    spruenge=liste(
        eintrag({"bis": zeit, "vor": zahl}, start=zeit, luecke=zeit, ganz=zahl)
    ),
    angelegt=nach_namen(zeit),
)
LADEZEITEN = eintrag(
    {},
    verlauf=liste(
        eintrag(
            {
                "beginn": zeit,
                "gestartet": oder_nichts(zahl),
                "dauer": oder_nichts(zahl),
                "offen": zahl,
                "integrationen": liste(
                    eintrag(
                        {
                            "name": text,
                            "domain": oder_nichts(text),
                            "dauer": oder_nichts(zahl),
                            "werte": liste(WERT),
                        }
                    )
                ),
                "ausgenommen": liste(WERT),
            }
        )
    ),
)
STAND = eintrag(
    {},
    laeuft=ja_nein,
    ende=oder_nichts(zeit),
    aus=liste(text),
    kennungen=nach_namen(text),
    bekannt=nach_namen(lambda x: x if x == "" else zeit(x)),
    geraete=nach_namen(liste(text)),
    ausgeblendet=liste(text),
    gelernt=nach_namen(zahl),  # beides steht seit 0.6.9 bei den Profilen
    aussetzer=nach_namen(AUSSETZER),
    einheiten=nach_namen(
        eintrag(
            {
                "einheit": text,
                "min": oder_nichts(grenzwert),
                "max": oder_nichts(grenzwert),
            }
        )
    ),
    nacht=eintrag(
        {},
        grenzen=nach_namen(SONNE),
        fragen=nach_namen(eintrag({"von": zeit, "bis": zeit, "grenze": SONNE})),
        nein=liste(text),
    ),
    aktivitaet=nach_namen(
        eintrag(
            {"seit": zeit},
            erneuert=oder_nichts(zeit),
            angelernt=oder_nichts(zeit),
            zahlen=nach_namen(zahl),
            pausen=nach_namen(zahl),
            aussetzer=nach_namen(liste(AUSSETZER)),
            gelernt=nach_namen(zahl),
            ueblich=nach_namen(AUSSETZER),
            lernt=ja_nein,
            von_hand=ja_nein,
            phase=lambda x: x if x in ("wahl", "lernen", "runde") else WEG,
        )
    ),
    stoerungen=nach_namen(
        eintrag(
            {"seit": zeit, "ausfall": ja_nein},
            folge=ja_nein,
            frei_ab=oder_nichts(zeit),
            eigen_ab=oder_nichts(zeit),
            folge_seit=oder_nichts(zeit),
        )
    ),
)


async def lesen(
    hass: HomeAssistant, speicher: Store[dict[str, Any]], form: Form
) -> dict[str, Any]:
    roh = await speicher.async_load()
    if roh is None:
        return {}
    daten = form(roh)
    if daten == roh:
        return daten
    beiseite = Store[Any](hass, 1, f"{speicher.key}{UNLESBAR}")
    _LOGGER.warning(
        "Ein Teil von .storage/%s ist unbrauchbar und wird übergangen. "
        "Der alte Inhalt liegt in .storage/%s",
        speicher.key,
        beiseite.key,
    )
    await beiseite.async_save(roh)
    return {} if daten is WEG else daten


def umbenennen(daten: dict[str, Any], namen: dict[str, str]) -> None:
    """Entitäten heißen jetzt anders: überall eintragen, wo etwas zu ihnen steht."""

    def neu(alt: dict[str, Any], feld: str) -> dict[str, Any]:
        # Umbenannte zuletzt: Unter ihrem neuen Namen steht vielleicht noch etwas Altes
        werte = sorted(alt.get(feld, {}).items(), key=lambda w: w[0] in namen)
        return {namen.get(e, e): wert for e, wert in werte}

    for feld in ("gelernt", "aussetzer"):
        daten[feld] = neu(daten, feld)
    for aktivitaet in daten.get("aktivitaet", {}).values():
        for feld in aktivitaet.keys() & set(JE_ENTITAET):
            aktivitaet[feld] = neu(aktivitaet, feld)
    for feld in ("stoerungen", "einheiten"):
        je_ampel = {}
        werte = daten.get(feld, {}).items()
        for key, wert in sorted(werte, key=lambda w: w[0].rpartition("|")[2] in namen):
            ampel, _, entity_id = key.rpartition("|")
            je_ampel[f"{ampel}|{namen.get(entity_id, entity_id)}"] = wert
        daten[feld] = je_ampel


async def entfernen(hass: HomeAssistant, speicher: Store[dict[str, Any]]) -> None:
    """Mit allem, was beiseitegelegt wurde."""
    await speicher.async_remove()
    await Store[Any](hass, 1, f"{speicher.key}{UNLESBAR}").async_remove()
