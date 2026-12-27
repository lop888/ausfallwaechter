"""Ausfälle der letzten 30 Tage, je Ampel."""

from __future__ import annotations

from datetime import datetime, timedelta
from itertools import pairwise
from typing import TYPE_CHECKING, Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DOMAIN, Status

if TYPE_CHECKING:
    from .waechter import Ampel, Waechter

ZEITRAUM = timedelta(days=30)
JE_AMPEL = 200  # Wackelkontakte sollen den Speicher nicht füllen
IM_BERICHT = 20
TAGE = 30


def speicher(hass: HomeAssistant, entry_id: str) -> Store[dict[str, Any]]:
    return Store(hass, 1, f"{DOMAIN}.{entry_id}.verlauf")


class Verlauf:
    """Schreibt mit, wann eine Ampel rot war. Folgeausfälle zählen nicht."""

    def __init__(self, waechter: Waechter) -> None:
        self._w = waechter
        self._speicher = speicher(waechter.hass, waechter.entry.entry_id)
        self._seit = dt_util.utcnow().isoformat()
        self._ausfaelle: dict[str, list[dict[str, Any]]] = {}

    async def async_laden(self) -> None:
        daten = await self._speicher.async_load() or {}
        self._seit = daten.get("seit", self._seit)
        self._ausfaelle = daten.get("ausfaelle", {})

    def aufraeumen(self) -> None:
        """Ampeln vergessen, die es nicht mehr gibt."""
        self._ausfaelle = {
            k: v for k, v in self._ausfaelle.items() if k in self._w.ampeln
        }

    def notieren(self, ampel: Ampel, jetzt: datetime) -> None:
        """Beginn und Ende eines Ausfalls festhalten."""
        liste = self._ausfaelle.get(ampel.key, [])
        laeuft = bool(liste) and liste[-1]["bis"] is None
        rot = ampel.roh.status is Status.AUSFALL
        lernt = self._w.lernt_noch(ampel.sub_id)
        if rot and laeuft and liste[-1].get("lernt", False) != lernt:
            # Was beim Anlernen begann und danach noch besteht, ist ein Ausfall
            liste[-1]["lernt"] = lernt
            self._speicher.async_delay_save(self._daten, 10)
        if rot == laeuft or ampel.roh.status is Status.START:
            return
        if rot:
            seit = ampel.roh.seit or jetzt
            neu = {"von": seit.isoformat(), "bis": None, "grund": ampel.roh.grund}
            if lernt:
                neu["lernt"] = True  # zählt nicht, aber die Nachtruhe braucht es
            self._ausfaelle[ampel.key] = [*self._gueltige(liste, jetzt), neu]
        else:
            liste[-1]["bis"] = jetzt.isoformat()
            self._w.ausfall_zu_ende(ampel, liste[-1], jetzt)
        self._speicher.async_delay_save(self._daten, 10)

    def _daten(self) -> dict[str, Any]:
        return {"seit": self._seit, "ausfaelle": self._ausfaelle}

    @staticmethod
    def _gueltige(liste: list[dict[str, Any]], jetzt: datetime) -> list[dict[str, Any]]:
        grenze = (jetzt - ZEITRAUM).isoformat()
        return [a for a in liste if a["bis"] is None or a["bis"] > grenze][-JE_AMPEL:]

    def _gezaehlte(
        self, liste: list[dict[str, Any]], jetzt: datetime
    ) -> list[dict[str, Any]]:
        """Ohne das, was während des Anlernens auffiel."""
        return [a for a in self._gueltige(liste, jetzt) if not a.get("lernt")]

    def bericht(self) -> dict[str, Any]:
        """Je Ampel Anzahl und Dauer, die häufigsten Ausfälle zuerst."""
        jetzt = dt_util.utcnow()
        grenze = jetzt - ZEITRAUM
        ampeln = []
        for key, liste in self._ausfaelle.items():
            if (ampel := self._w.ampeln.get(key)) is None:
                continue
            gueltig = self._gezaehlte(liste, jetzt)
            if not gueltig:
                continue
            dauer = 0.0
            for a in gueltig:
                von = dt_util.parse_datetime(a["von"], raise_on_error=True)
                bis = dt_util.parse_datetime(a["bis"]) if a["bis"] else jetzt
                dauer += ((bis or jetzt) - max(von, grenze)).total_seconds()
            ampeln.append(
                {
                    "name": ampel.name,
                    "integration": ampel.integration,
                    "anzahl": len(gueltig),
                    "dauer": round(max(dauer, 0)),
                    "laeuft": gueltig[-1]["bis"] is None,
                    "ausfaelle": gueltig[-IM_BERICHT:][::-1],
                }
            )
        ampeln.sort(key=lambda a: (-a["anzahl"], -a["dauer"], a["name"].casefold()))
        return {
            "seit": max(self._seit, grenze.isoformat()),
            "ampeln": ampeln,
            "zeitachse": self._zeitachse(jetzt),
        }

    def _zeitachse(self, jetzt: datetime) -> dict[str, Any]:
        """Je Ampel und Tag, wie viele Sekunden sie rot war, heute zuletzt."""
        heute = dt_util.now().date()
        tage = [
            dt_util.as_utc(dt_util.start_of_local_day(heute - timedelta(days=i)))
            for i in range(TAGE - 1, -1, -1)
        ]
        registry = er.async_get(self._w.hass)
        ampeln = {}
        for key, ampel in self._w.ampeln.items():
            entity_id = registry.async_get_entity_id("sensor", DOMAIN, key)
            if entity_id is None or (eintrag := registry.async_get(entity_id)) is None:
                continue
            liste = self._gezaehlte(self._ausfaelle.get(key, []), jetzt)
            # Davor wurde nicht aufgezeichnet: nicht als „kein Ausfall“ ausgeben
            seit = max(dt_util.parse_datetime(self._seit) or jetzt, eintrag.created_at)
            aktivitaet = self._w.aktivitaet.get(ampel.sub_id)
            if aktivitaet and aktivitaet.angelernt:
                seit = max(seit, aktivitaet.angelernt)
            if len(self._ausfaelle.get(key, [])) >= JE_AMPEL and liste:
                seit = max(seit, dt_util.parse_datetime(liste[0]["von"]) or jetzt)
            rot = dict.fromkeys(range(TAGE), 0.0)
            for a in liste:
                von = max(dt_util.parse_datetime(a["von"]) or jetzt, seit)
                bis = (dt_util.parse_datetime(a["bis"]) if a["bis"] else None) or jetzt
                for i, (ab, ende) in enumerate(pairwise([*tage, jetzt])):
                    rot[i] += max((min(bis, ende) - max(von, ab)).total_seconds(), 0)
            dauer = (jetzt - max(seit, tage[0])).total_seconds()
            ampeln[entity_id] = {
                "name": ampel.name,
                "lernt": self._w.lernt_noch(ampel.sub_id),
                "seit": seit.isoformat(),
                "quote": max(1 - sum(rot.values()) / dauer, 0) if dauer > 0 else None,
                "tage": {i: round(sek) for i, sek in rot.items() if sek},
            }
        return {"heute": heute.isoformat(), "ampeln": ampeln}
