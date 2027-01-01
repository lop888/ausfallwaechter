"""Welche Entität zu welchem Gerät gehört, was neu ist und was jetzt anders heißt."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.config_entries import ConfigSubentry
from homeassistant.core import callback, split_entity_id
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from . import gespeichertes
from .ampel import Ampel, Info
from .auswahl import (
    beste,
    geraete_der_eintraege,
    integrationsname,
    mit_titel,
    ohne_profil,
)
from .const import (
    CONF_ABHAENGIG,
    CONF_ENTITAETEN,
    CONF_LADEZEIT,
    CONF_ZWECK,
    ZWECK_ENTITAET,
    ZWECK_GERAET,
    ZWECK_INTEGRATION,
)
from .regeln import Regel, aussetzer_lernen, zeit_automatisch

if TYPE_CHECKING:
    from .waechter import Waechter


class Geraeteverwaltung:
    """Baut aus jedem Profil seine Ampeln und behält die Geräte dahinter im Blick."""

    def __init__(self, waechter: Waechter) -> None:
        self._w = waechter
        self.info: dict[str, Info] = {}
        self._geraete: dict[str, set[str]] = {}  # je Eintrag die gesehenen Geräte
        # Integrationen, die keiner überwachen will
        self._ausgeblendet: set[str] = set()
        # Überwachte Entität → ihre Kennung, die auch beim Umbenennen gleich bleibt
        self._kennungen: dict[str, str] = {}
        self._stand = self._profile()

    def laden(self, daten: dict[str, Any]) -> None:
        """Erst, wenn alle Ampeln aufgebaut sind."""
        self._geraete = {k: set(v) for k, v in daten.get("geraete", {}).items()}
        self._ausgeblendet = set(daten.get("ausgeblendet", ()))
        # Was beim Anlegen des Profils schon da war, wurde mit Absicht (ab)gewählt
        for eintrag_id, geraete in geraete_der_eintraege(
            self._w.hass, self._eintraege().keys() - self._geraete.keys()
        ).items():
            self._geraete[eintrag_id] = set(geraete)

    def daten(self) -> dict[str, Any]:
        return {
            "kennungen": self._kennungen,
            "geraete": {k: sorted(v) for k, v in self._geraete.items()},
            "ausgeblendet": sorted(self._ausgeblendet),
        }

    # --- Zuordnung -----------------------------------------------------------------

    async def aufbauen(self, sub: ConfigSubentry) -> dict[str, Ampel]:
        """Die Ampeln eines Profils: je Entität, je Gerät oder je Integration eine."""
        ampeln: dict[str, Ampel] = {}
        regel = Regel.aus(sub.data)
        registry = er.async_get(self._w.hass)
        for entity_id in sub.data[CONF_ENTITAETEN]:
            reg = registry.async_get(entity_id)
            eintrag = (
                self._w.hass.config_entries.async_get_entry(reg.config_entry_id)
                if reg and reg.config_entry_id
                else None
            )
            integration = (
                await integrationsname(self._w.hass, reg.platform) if reg else None
            )
            kennung, name = reg.id if reg else entity_id, self._name(entity_id, reg)
            zweck = sub.data[CONF_ZWECK]
            geraet = (
                dr.async_get(self._w.hass).async_get(reg.device_id)
                if reg and reg.device_id
                else None
            )
            if zweck == ZWECK_GERAET and geraet:
                kennung = geraet.id
                name = geraet.name_by_user or geraet.name or name
            elif zweck != ZWECK_ENTITAET and reg and integration:
                # Ohne Gerät dahinter steht der Anzeiger für seine Integration
                zweck = ZWECK_INTEGRATION
                kennung = eintrag.entry_id if eintrag else reg.platform
                name = mit_titel(integration, eintrag.title) if eintrag else integration
            else:
                zweck = ZWECK_ENTITAET
            self.info[entity_id] = Info(
                name=self._name(entity_id, reg),
                kennung=eintrag.entry_id if eintrag else reg.platform if reg else "",
                integration=(
                    mit_titel(integration, eintrag.title) if eintrag else integration
                )
                if integration
                else "",
                domain=reg.platform if reg else None,
                geraet=(geraet.name_by_user or geraet.name) if geraet else None,
            )
            key = f"{sub.subentry_id}-{kennung}"
            if ampel := ampeln.get(key):
                ampel.entitaeten.append(entity_id)
                continue
            ampeln[key] = Ampel(
                key=key,
                sub_id=sub.subentry_id,
                regel=regel,
                zweck=zweck,
                entitaeten=[entity_id],
                name=name,
                integration=integration,
                eintrag_id=eintrag.entry_id if eintrag else None,
                ladezeit=sub.data.get(CONF_LADEZEIT, True),
                lernt=zeit_automatisch(sub.data),
                nachsichtig=aussetzer_lernen(sub.data),
                abhaengig=list(sub.data.get(CONF_ABHAENGIG, [])),
            )
        return ampeln

    def _name(self, entity_id: str, reg: er.RegistryEntry | None) -> str:
        """Name wie in der Oberfläche, auch wenn die Entität noch nicht da ist."""
        if reg:
            if reg.name:
                return reg.name
            eigen = reg.original_name
            geraet = (
                dr.async_get(self._w.hass).async_get(reg.device_id)
                if reg.has_entity_name and reg.device_id
                else None
            )
            teile = [geraet and (geraet.name_by_user or geraet.name), eigen]
            if name := " ".join(t for t in teile if t):
                return name
        if state := self._w.hass.states.get(entity_id):
            return str(state.name)
        return split_entity_id(entity_id)[1].replace("_", " ").capitalize()

    def deaktiviert(self, entity_id: str) -> bool:
        """Entität oder ihre Integration wurde mit Absicht abgeschaltet."""
        if (reg := er.async_get(self._w.hass).async_get(entity_id)) is None:
            return False
        if reg.disabled_by:
            return True
        if not reg.config_entry_id:
            return False
        eintrag = self._w.hass.config_entries.async_get_entry(reg.config_entry_id)
        return bool(eintrag and eintrag.disabled_by)

    @callback
    def listen_setzen(self, listen: dict[str, list[str]]) -> None:
        for sub_id, liste in listen.items():
            sub = self._w.entry.subentries[sub_id]
            self._w.hass.config_entries.async_update_subentry(
                self._w.entry, sub, data={**sub.data, CONF_ENTITAETEN: liste}
            )

    # --- Neue Geräte ---------------------------------------------------------------

    def _eintraege(self) -> dict[str, Ampel]:
        """Integrationseinträge, die als Ganzes oder je Gerät überwacht werden."""
        return {
            a.eintrag_id: a
            for a in self._w.ampeln.values()
            if a.eintrag_id and a.zweck != ZWECK_ENTITAET
        }

    @callback
    def neue_geraete(self) -> list[dict[str, str]]:
        """Geräte überwachter Integrationen, die in keinem Profil stecken."""
        erg = []
        eintraege = self._eintraege()
        registry = dr.async_get(self._w.hass)
        for eintrag_id, geraete in geraete_der_eintraege(
            self._w.hass, eintraege
        ).items():
            ampel = eintraege[eintrag_id]
            for geraet_id, regs in geraete.items():
                if geraet_id in self._geraete.get(eintrag_id, ()) or any(
                    r.entity_id in self._w.je_entitaet for r in regs
                ):
                    continue
                if geraet := registry.async_get(geraet_id):
                    erg.append(
                        {
                            "geraet": geraet_id,
                            "name": geraet.name_by_user or geraet.name or geraet_id,
                            "integration": ampel.integration or "",
                            "profil": self._w.entry.subentries[ampel.sub_id].title,
                        }
                    )
        return sorted(erg, key=lambda g: g["name"].casefold())

    @callback
    def geraet_erledigen(self, geraet_id: str, *, aufnehmen: bool) -> bool:
        """Ein neues Gerät ins Profil seiner Integration nehmen oder ausblenden."""
        eintraege = self._eintraege()
        for eintrag_id, geraete in geraete_der_eintraege(
            self._w.hass, eintraege
        ).items():
            if geraet_id not in geraete:
                continue
            self._geraete.setdefault(eintrag_id, set()).add(geraet_id)
            self._w.spaeter_speichern()
            if aufnehmen:
                sub = self._w.entry.subentries[eintraege[eintrag_id].sub_id]
                dazu = beste(self._w.hass, geraete[geraet_id], sub.data[CONF_ZWECK])
                liste = list(dict.fromkeys([*sub.data[CONF_ENTITAETEN], *dazu]))
                self._w.hass.config_entries.async_update_subentry(
                    self._w.entry, sub, data={**sub.data, CONF_ENTITAETEN: liste}
                )
            return True
        return False

    # --- Integrationen ohne Profil -------------------------------------------------

    async def ohne_profil(self) -> list[dict[str, Any]]:
        """Integrationen, die in keinem Profil stecken und deshalb nichts lernen."""
        return [
            {**i, "ausgeblendet": i["domain"] in self._ausgeblendet}
            for i in await ohne_profil(self._w.hass, self._w.je_entitaet)
        ]

    @callback
    def ausblenden(self, domain: str, *, ja: bool) -> None:
        """Eine Integration ohne Profil nicht mehr hervorheben, oder doch wieder."""
        if ja:
            self._ausgeblendet.add(domain)
        else:
            self._ausgeblendet.discard(domain)
        self._w.spaeter_speichern()

    # --- Umbenannt oder gelöscht ---------------------------------------------------

    @callback
    def umbenannte_nachziehen(self, daten: dict[str, Any]) -> None:
        """Neue Namen in die Profile und in alles Gemerkte übernehmen.

        Verglichen wird bei jedem Laden über die Kennung. So geht nichts verloren, wenn
        viele Entitäten zugleich anders heißen oder die Integration gerade aus war.
        """
        registry = er.async_get(self._w.hass)
        namen = {
            alt: reg.entity_id
            for alt, kennung in daten.get("kennungen", {}).items()
            if (reg := registry.entities.get_entry(kennung)) and reg.entity_id != alt
        }
        if not namen:
            return
        listen = {}
        for sub in self._w.entry.subentries.values():
            liste = sub.data.get(CONF_ENTITAETEN, [])
            if namen.keys() & set(liste):
                listen[sub.subentry_id] = list(
                    dict.fromkeys(namen.get(e, e) for e in liste)
                )
        self.listen_setzen(listen)
        gespeichertes.umbenennen(daten, namen)

    def _profile(self) -> tuple[dict[str, Any], Any]:
        """Home Assistant ändert Profile an Ort und Stelle, deshalb der Inhalt."""
        subs = self._w.entry.subentries
        return {k: (s.title, s.data) for k, s in subs.items()}, self._w.entry.options

    def festhalten(self) -> None:
        """Womit gleich aufgebaut wird.

        Alles in einem Augenblick: Beim Aufbauen kann sich schon wieder etwas ändern.
        """
        self._stand = self._profile()
        registry = er.async_get(self._w.hass)
        self._kennungen = {
            entity_id: reg.id
            for sub in self._w.entry.subentries.values()
            for entity_id in sub.data.get(CONF_ENTITAETEN, [])
            if (reg := registry.async_get(entity_id))
        }

    @property
    def veraltet(self) -> bool:
        """Ob sich während des Ladens etwas geändert hat; da hört noch keiner zu."""
        entities = er.async_get(self._w.hass).entities
        return self._stand != self._profile() or any(
            (reg := entities.get_entry(kennung)) is None or reg.entity_id != entity_id
            for entity_id, kennung in self._kennungen.items()
        )
