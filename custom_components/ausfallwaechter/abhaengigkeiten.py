"""Welche Ampel an welcher anderen hängt und wer schuld ist, wenn mehrere ausfallen."""

from __future__ import annotations

from .ampel import Ampel
from .const import Grund, Status


class Abhaengigkeiten:
    """Rechnet nur mit den Ampeln, ohne Home Assistant dahinter."""

    def __init__(self) -> None:
        self._ampeln: dict[str, Ampel] = {}
        self._abhaengige: dict[str, list[Ampel]] = {}

    def sortieren(self, ampeln: dict[str, Ampel]) -> dict[str, Ampel]:
        """Ursachen vor ihre Folgen stellen, damit ein Durchgang genügt."""
        fertig: dict[str, Ampel] = {}

        def rein(key: str, weg: tuple[str, ...]) -> None:
            if key in fertig:
                return
            ampel = ampeln[key]
            # Einen Kreis verhindert schon der Dialog; hier würde er alles verstecken
            ampel.abhaengig = [
                k for k in ampel.abhaengig if k in ampeln and k != key and k not in weg
            ]
            for k in ampel.abhaengig:
                rein(k, (*weg, key))
            fertig[key] = ampel

        for key in ampeln:
            rein(key, ())
        self._ampeln = fertig
        for ampel in fertig.values():
            for k in ampel.abhaengig:
                self._abhaengige.setdefault(k, []).append(ampel)
        return fertig

    def mit_abhaengigen(self, ampeln: list[Ampel]) -> list[Ampel]:
        """Dazu alle, die an ihnen hängen, auch über mehrere Stufen."""
        if not self._abhaengige or len(ampeln) == len(self._ampeln):
            return ampeln
        keys: set[str] = set()
        offen = list(ampeln)
        while offen:
            ampel = offen.pop()
            if ampel.key not in keys:
                keys.add(ampel.key)
                offen += self._abhaengige.get(ampel.key, [])
        if len(keys) == len(ampeln):
            return ampeln
        return [a for k, a in self._ampeln.items() if k in keys]

    def ursache(self, ampel: Ampel) -> str | None:
        """Name dessen, was schuld ist, wenn die Ampel jetzt ausfällt."""
        for key in ampel.abhaengig:
            andere = self._ampeln[key]
            roh = andere.roh
            if roh.grund is Grund.FOLGE:
                return roh.ursache
            if roh.status is Status.AUSFALL or roh.meldung_ab:
                return andere.name
        return None
