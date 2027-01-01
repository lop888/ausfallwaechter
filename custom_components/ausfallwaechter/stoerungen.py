"""Laufende Störungen: seit wann etwas auffällt, wer schuld ist, ab wann es rot wird."""

from __future__ import annotations

from collections.abc import Callable, Container
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.core import State
from homeassistant.util import dt as dt_util

from . import einheiten
from .ampel import Ampel
from .const import Grund, Status
from .regeln import Befund, Ergebnis

if TYPE_CHECKING:
    from .abhaengigkeiten import Ursache
    from .waechter import Waechter

WERTE_TAKT = timedelta(minutes=1)  # öfter steht kein neuer Messwert an der Ampel
UNGEPRUEFT = (Grund.AUSGESCHALTET, Grund.DEAKTIVIERT)  # von Hand abgeschaltet


@dataclass
class Stoerung:
    """Eine laufende Auffälligkeit einer Entität."""

    seit: datetime  # wann sie wirklich begann; so steht es an der Ampel
    ausfall: bool = False
    grund: Grund | None = None
    wert: str | None = None  # der aktuelle; None: bei der nächsten Prüfung neu nehmen
    einheit: str = ""  # gehört zu diesem Wert
    folge: bool = False  # gerade ist etwas anderes schuld
    frei_ab: datetime | None = None  # als das behoben war; ab da zählt die Meldezeit
    # Ab da zählt sie im Verlauf: Vorher war etwas anderes schuld oder das Profil aus
    eigen_ab: datetime | None = None
    # Seit wann die Meldezeit anhält, weil die Ursache wackelt. Wird die Ursache selbst
    # rot, steht hier nichts mehr, und nach ihr beginnt die Meldezeit neu
    folge_seit: datetime | None = None

    @property
    def zaehlt_ab(self) -> datetime:
        """Ab wann die Meldezeit läuft."""
        return max(self.seit, self.frei_ab or self.seit)

    def wert_merken(self, state: State | None) -> None:
        self.wert = state.state if state else None
        self.einheit = einheiten.einheit(state)


class Stoerungen:
    """Was gerade auffällt, je Ampel und Entität, bis es vorbei ist."""

    def __init__(self, waechter: Waechter) -> None:
        self._w = waechter
        self._laufend: dict[str, Stoerung] = {}
        self._werte_vom = dt_util.utcnow()

    # --- Merken --------------------------------------------------------------------

    def laden(
        self, daten: dict[str, Any], gueltig: Container[str], *, neu: bool
    ) -> None:
        """neu: Home Assistant ist eben erst gestartet."""
        for key, alt in daten.items():
            seit = dt_util.parse_datetime(alt["seit"])
            # Über einen Neustart zählt nur weiter, was schon gemeldet war
            if key in gueltig and seit and (alt["ausfall"] or not neu):
                # Bis 0.6.2 standen nur Beginn und Ausfall im Speicher
                frei_ab = alt.get("frei_ab") or ""
                self._laufend[key] = Stoerung(
                    seit,
                    alt["ausfall"],
                    folge=alt.get("folge", False),
                    frei_ab=dt_util.parse_datetime(frei_ab),
                    eigen_ab=dt_util.parse_datetime(alt.get("eigen_ab") or frei_ab),
                    folge_seit=dt_util.parse_datetime(alt.get("folge_seit") or ""),
                )

    def daten(self) -> dict[str, Any]:
        return {
            key: {
                "seit": s.seit.isoformat(),
                "ausfall": s.ausfall,
                "folge": s.folge,
                "frei_ab": s.frei_ab.isoformat() if s.frei_ab else None,
                # Meist ist es derselbe Zeitpunkt, dann genügt der eine
                **(
                    {"eigen_ab": s.eigen_ab.isoformat()}
                    if s.eigen_ab and s.eigen_ab != s.frei_ab
                    else {}
                ),
                **({"folge_seit": s.folge_seit.isoformat()} if s.folge_seit else {}),
            }
            for key, s in self._laufend.items()
        }

    def vergessen(self, key: str) -> None:
        if self._laufend.pop(key, None):
            self._w.spaeter_speichern()

    def uhr_verstellt(self, neu: Callable[[datetime], datetime]) -> None:
        for stoerung in self._laufend.values():
            stoerung.seit = neu(stoerung.seit)
            if stoerung.frei_ab:
                stoerung.frei_ab = neu(stoerung.frei_ab)
            if stoerung.eigen_ab:
                stoerung.eigen_ab = neu(stoerung.eigen_ab)
            if stoerung.folge_seit:
                stoerung.folge_seit = neu(stoerung.folge_seit)

    # --- Gelb oder rot -------------------------------------------------------------

    def verfolgen(
        self,
        ampel: Ampel,
        entity_id: str,
        state: State | None,
        befund: Befund,
        jetzt: datetime,
        *,
        beginn: datetime | None,
        ursache: Ursache | None,
    ) -> Ergebnis:
        """Eine Entität fällt auf: bis zur Meldezeit gelb, danach rot.

        beginn: seit wann das Zeitfenster offen ist, falls es eins gibt.
        ursache: was gerade schuld ist. Solange läuft keine Meldezeit.
        """
        key = ampel.schluessel(entity_id)
        stoerung = self._laufend.get(key)
        if stoerung and beginn and stoerung.seit < self._w.verlauf.heutig(beginn):
            stoerung = None  # stammt aus einem früheren Zeitfenster
        neu = stoerung is None
        if stoerung is None:
            assert befund.seit is not None
            stoerung = self._laufend[key] = Stoerung(
                befund.seit,
                # Eben erst wieder eingeschaltet: Die Zeit davor zählt nicht
                eigen_ab=jetzt if ampel.roh.grund in UNGEPRUEFT else None,
            )
            self._w.spaeter_speichern()
        elif stoerung.seit > jetzt:  # Uhr wurde ein klein wenig zurückgestellt
            stoerung.seit = jetzt
        frist = self._w.lernen.meldezeit(ampel, entity_id)
        if stoerung.ausfall and ursache and not ursache.rot:
            # Längst gemeldet, ein Schluckauf davor ändert daran nichts. Außer die Uhr
            # ging nur vor und wurde eben zurückgestellt
            if jetzt >= stoerung.zaehlt_ab + frist:
                ursache = None
        if stoerung.folge != bool(ursache):
            # Nur beim Wechsel, sonst liefe die Frist schon seit der Prüfung davor
            stoerung.folge = bool(ursache)
            if ursache:
                # Kam beides zusammen, lief davor noch keine eigene Zeit
                stoerung.folge_seit = stoerung.seit if neu else jetzt
            elif stoerung.folge_seit:  # nur ein Schluckauf: die Meldezeit läuft weiter
                angehalten = jetzt - min(stoerung.folge_seit, jetzt)
                bisher = stoerung.zaehlt_ab + angehalten
                stoerung.frei_ab = stoerung.eigen_ab = min(bisher, jetzt)
                stoerung.folge_seit = None
            else:
                stoerung.frei_ab = stoerung.eigen_ab = jetzt
            self._w.spaeter_speichern()
        elif stoerung.frei_ab and stoerung.frei_ab > jetzt:  # wie oben
            stoerung.frei_ab = stoerung.eigen_ab = jetzt
        if ursache and ursache.rot and stoerung.folge_seit:
            stoerung.folge_seit = stoerung.frei_ab = stoerung.eigen_ab = None
            self._w.spaeter_speichern()
        # Nach einem Ausfall der Ursache gilt noch einmal die volle Meldezeit
        meldung_ab = stoerung.zaehlt_ab + frist
        ausfall = not ursache and jetzt >= meldung_ab
        if ausfall != stoerung.ausfall:
            stoerung.ausfall = ausfall
            stoerung.wert = None  # die Meldung soll den Wert von jetzt nennen
            self._w.spaeter_speichern()
        if stoerung.grund != befund.grund or stoerung.wert is None:
            stoerung.grund = befund.grund
            stoerung.wert_merken(state)
        return Ergebnis(
            Status.AUSFALL if ausfall else Status.GESTOERT,
            befund.grund,
            stoerung.seit,
            None if ausfall else meldung_ab,
            stoerung.wert,
            entity_id,
            einheit=stoerung.einheit,
        )

    def werte_nachfuehren(self, jetzt: datetime) -> None:
        """Höchstens einmal pro Minute, sonst schriebe jede Messung die Ampel neu."""
        if not self._werte_vom <= jetzt < self._werte_vom + WERTE_TAKT:
            # Alle zusammen: Jeder neue Wert schreibt auch die Gesamtampel neu
            self._werte_vom = jetzt
            for stoerung in self._laufend.values():
                stoerung.wert = None

    # --- Auskunft ------------------------------------------------------------------

    def eigen_ab(self, ampel: Ampel) -> datetime | None:
        """Ab wann eine laufende Störung der Ampel selbst zählt; None: von Anfang an."""
        stoerungen = (self._laufend.get(ampel.schluessel(e)) for e in ampel.entitaeten)
        return max((s.eigen_ab for s in stoerungen if s and s.eigen_ab), default=None)

    def ist_ausfall(self, ampel: Ampel, entity_id: str) -> bool:
        stoerung = self._laufend.get(ampel.schluessel(entity_id))
        return bool(stoerung and stoerung.ausfall)

    def entitaeten(self, sub_id: str) -> set[str]:
        """Woran in diesem Profil gerade etwas auffällt."""
        eigene = (k for k in self._laufend if k.startswith(f"{sub_id}-"))
        return {k.rpartition("|")[2] for k in eigene}
