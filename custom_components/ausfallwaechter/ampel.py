"""Eine Ampel und woher ihre Entitäten stammen. Damit arbeiten alle Teile."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from homeassistant.core import CALLBACK_TYPE

from .const import Status
from .regeln import Ergebnis, Regel


@dataclass
class Ampel:
    """Eine Ampel: Entität, Gerät oder Integration mit ihren Anzeigern."""

    key: str
    sub_id: str
    regel: Regel
    zweck: str
    entitaeten: list[str]
    name: str
    integration: str | None = None
    eintrag_id: str | None = None
    ergebnis: Ergebnis = field(default_factory=lambda: Ergebnis(Status.START))
    melden: CALLBACK_TYPE | None = None
    ladezeit: bool = True
    nacht_bis: datetime | None = None  # zuletzt in der Nachtruhe
    lernt: bool = False  # Prüfzeit für „ändert sich“ selbst bestimmen
    nachsichtig: bool = False  # Meldezeit nach den üblichen Aussetzern verlängern
    abhaengig: list[str] = field(default_factory=list)  # Schlüssel anderer Ampeln
    # Vor der Bestätigung von Hand; danach richten sich Verlauf und Abhängige
    roh: Ergebnis = field(default_factory=lambda: Ergebnis(Status.START))
    # Die Anzeiger und was für sie einspringen könnte, falls das Profil etwas lernt
    beobachtet: set[str] = field(default_factory=set, repr=False)

    def schluessel(self, entity_id: str) -> str:
        """Unter diesem Namen steht, was sich die Teile zu einem Anzeiger merken."""
        return f"{self.key}|{entity_id}"


@dataclass(frozen=True)
class Info:
    """Woher eine Entität stammt, für den Baum der Ladezeiten."""

    name: str
    kennung: str
    integration: str
    domain: str | None
    geraet: str | None
