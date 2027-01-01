"""Einrichtung: ein Haupteintrag, jedes Profil als Untereintrag."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import timedelta
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import (
    SOURCE_RECONFIGURE,
    ConfigEntry,
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentryFlow,
    OptionsFlow,
    SubentryFlowResult,
)
from homeassistant.const import CONF_NAME, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import callback
from homeassistant.data_entry_flow import section
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.selector import (
    BooleanSelector,
    DurationSelector,
    DurationSelectorConfig,
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TimeSelector,
)
from homeassistant.util import dt as dt_util

from .auswahl import anzeiger, integrationen
from .const import (
    ABSCHNITT,
    ANLAUF_MAX,
    ANLAUF_STANDARD,
    BOARD_SEITE,
    BOARDS,
    CONF_ABHAENGIG,
    CONF_ANLAUF,
    CONF_AUSSETZER,
    CONF_BIS,
    CONF_BOARD,
    CONF_ENTITAETEN,
    CONF_ERNEUERN,
    CONF_INTEGRATIONEN,
    CONF_KNOPF,
    CONF_LADEZEIT,
    CONF_MAX,
    CONF_MELDEZEIT,
    CONF_MIN,
    CONF_MODUS,
    CONF_NUR_ADMIN,
    CONF_PRUEFUNGEN,
    CONF_UNVERAENDERT,
    CONF_VON,
    CONF_WERTE_GUT,
    CONF_WERTE_SCHLECHT,
    CONF_ZEIT_AUTO,
    CONF_ZWECK,
    DOMAIN,
    ERNEUERN_MAX,
    ERNEUERN_STANDARD,
    MODI,
    MODUS_LERNEN,
    MODUS_NEU,
    PRUEF_BEREICH,
    PRUEF_DETAILS,
    PRUEF_ECHT,
    PRUEF_OFFLINE,
    PRUEF_UNBEKANNT,
    PRUEF_UNVERAENDERT,
    PRUEF_WERT,
    PRUEF_ZEITFENSTER,
    PRUEFUNGEN,
    SUBENTRY_PROFIL,
    ZWECK_ENTITAET,
    ZWECK_GERAET,
    ZWECK_INTEGRATION,
    ZWECKE,
)
from .regeln import DAUER_MAX, als_dauer, dauer, lernt_selbst
from .texte import zeiten_text

ANLAUF_FELD = vol.All(
    NumberSelector(
        NumberSelectorConfig(
            min=0,
            max=ANLAUF_MAX,
            step=1,
            unit_of_measurement="s",
            mode=NumberSelectorMode.BOX,
        )
    ),
    vol.Coerce(int),
)
ERNEUERN_FELD = vol.All(
    NumberSelector(
        NumberSelectorConfig(
            min=0, max=ERNEUERN_MAX, step=1, mode=NumberSelectorMode.BOX
        )
    ),
    vol.Coerce(int),
)
DAUER_FELD = DurationSelector(DurationSelectorConfig(enable_day=True))
ZAHL_FELD = NumberSelector(
    NumberSelectorConfig(step="any", mode=NumberSelectorMode.BOX)
)
VORGABEN: dict[str, Any] = {
    CONF_ENTITAETEN: [],
    CONF_ZWECK: ZWECK_ENTITAET,
    CONF_PRUEFUNGEN: [PRUEF_OFFLINE, PRUEF_UNBEKANNT],
    CONF_MELDEZEIT: {"days": 0, "hours": 0, "minutes": 5, "seconds": 0},
}
DETAIL_VORGABEN: dict[str, Any] = {
    CONF_UNVERAENDERT: {"days": 0, "hours": 1, "minutes": 0, "seconds": 0},
    CONF_VON: "08:00:00",
    CONF_BIS: "20:00:00",
}
VORSCHLAEGE_MAX = 30


def _liste(optionen: list[str], key: str, *, mehrere: bool) -> SelectSelector:
    return SelectSelector(
        SelectSelectorConfig(
            options=optionen,
            multiple=mehrere,
            mode=SelectSelectorMode.LIST,
            translation_key=key,
        )
    )


class AusfallwaechterConfigFlow(ConfigFlow, domain=DOMAIN):
    """Haupteintrag anlegen."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(
                title="Ausfallwächter", data={}, options=user_input
            )
        return self.async_show_form(step_id="user", data_schema=_optionen({}))

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return AusfallwaechterOptionsFlow()

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: ConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        return {SUBENTRY_PROFIL: ProfilFlow}


def _optionen(bisher: Mapping[str, Any]) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(
                CONF_ANLAUF, default=bisher.get(CONF_ANLAUF, ANLAUF_STANDARD)
            ): ANLAUF_FELD,
            vol.Required(
                CONF_BOARD, default=bisher.get(CONF_BOARD, BOARD_SEITE)
            ): _liste(BOARDS, "board", mehrere=False),
            vol.Required(
                CONF_KNOPF, default=bisher.get(CONF_KNOPF, True)
            ): BooleanSelector(),
            vol.Required(
                CONF_NUR_ADMIN, default=bisher.get(CONF_NUR_ADMIN, False)
            ): BooleanSelector(),
        }
    )


class AusfallwaechterOptionsFlow(OptionsFlow):
    """Anlaufzeit, Board und Rechte ändern."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        return self.async_show_form(
            step_id="init", data_schema=_optionen(self.config_entry.options)
        )


class ProfilFlow(ConfigSubentryFlow):
    """Profil anlegen oder ändern.

    Seite 1: Entitäten und Prüfungen. Seite 2 fragt nur ab, was die gewählten
    Prüfungen brauchen, und entfällt sonst.
    """

    def __init__(self) -> None:
        self._eingabe: dict[str, Any] = {}
        self._neu_anlernen = False
        self._vorgabe: dict[str, Any] = VORGABEN
        self._kennungen: dict[str, str] = {}  # wie in Geraeteverwaltung
        self._einzelheiten: dict[str, Any] = {}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        return self.async_show_menu(
            step_id="user", menu_options=["entitaeten", "integration"]
        )

    async def async_step_entitaeten(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        return self._profil("entitaeten", user_input)

    async def async_step_integration(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Integration wählen; ihre Entitäten stehen dann auf der nächsten Seite."""
        fehler: dict[str, str] = {}
        optionen = await integrationen(self.hass)
        if not optionen:
            return self.async_abort(reason="keine_integration")
        if user_input is not None:
            gewaehlt = user_input[CONF_INTEGRATIONEN]
            zweck = user_input[CONF_ZWECK]
            gefunden = anzeiger(self.hass, gewaehlt, zweck)
            if gefunden:
                namen = [o["label"] for o in optionen if o["value"] in gewaehlt]
                self._vorgabe = {
                    **VORGABEN,
                    CONF_NAME: self._freier_name(", ".join(namen[:3])),
                    CONF_ENTITAETEN: gefunden,
                    CONF_ZWECK: zweck,
                    CONF_PRUEFUNGEN: [PRUEF_OFFLINE, PRUEF_UNVERAENDERT],
                    CONF_ERNEUERN: ERNEUERN_STANDARD,
                }
                return self._profil("entitaeten", None)
            fehler[CONF_INTEGRATIONEN] = "integration_fehlt"
        schema = vol.Schema(
            {
                # Ohne leere Vorgabe wählt die Oberfläche die erste Integration vor
                vol.Required(CONF_INTEGRATIONEN, default=[]): SelectSelector(
                    SelectSelectorConfig(
                        options=optionen,
                        multiple=True,
                        mode=SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Required(CONF_ZWECK, default=ZWECK_INTEGRATION): _liste(
                    [ZWECK_INTEGRATION, ZWECK_GERAET], "zweck", mehrere=False
                ),
            }
        )
        return self.async_show_form(
            step_id="integration",
            data_schema=self.add_suggested_values_to_schema(schema, user_input),
            errors=fehler,
            last_step=False,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        return self._weg() or self._profil("reconfigure", user_input)

    def _weg(self) -> SubentryFlowResult | None:
        """In einem anderen Fenster gelöscht, während dieser Dialog offen war."""
        if self.source != SOURCE_RECONFIGURE:
            return None
        if self._reconfigure_subentry_id in self._get_entry().subentries:
            return None
        return self.async_abort(reason="profil_weg")

    def _heutige(self, entitaeten: list[str]) -> list[str]:
        """Neue Namen, falls seit dem Öffnen etwas umbenannt wurde."""
        regs = er.async_get(self.hass).entities
        return list(
            dict.fromkeys(
                reg.entity_id
                if (reg := regs.get_entry(self._kennungen.get(e, "")))
                else e
                for e in entitaeten
            )
        )

    @property
    def _bisher(self) -> Mapping[str, Any]:
        if self.source != SOURCE_RECONFIGURE:
            return {}
        sub = self._get_reconfigure_subentry()
        return {CONF_NAME: sub.title, **sub.data}

    def _profil(
        self, step: str, user_input: dict[str, Any] | None
    ) -> SubentryFlowResult:
        eigene = [
            e.entity_id
            for e in er.async_entries_for_config_entry(
                er.async_get(self.hass), self._get_entry().entry_id
            )
        ]
        fehler: dict[str, str] = {}
        if user_input is not None:
            mehr = user_input[ABSCHNITT]
            user_input = {k: v for k, v in user_input.items() if k != ABSCHNITT} | mehr
            user_input[CONF_ENTITAETEN] = self._heutige(user_input[CONF_ENTITAETEN])
            fehler = self._profil_fehler(user_input, eigene)
            if not fehler:
                if user_input[CONF_MODUS] == MODUS_NEU:
                    user_input[CONF_MODUS] = MODUS_LERNEN
                    self._neu_anlernen = True
                self._eingabe = user_input
                self._merken(user_input[CONF_ENTITAETEN])
                if PRUEF_DETAILS & set(user_input[CONF_PRUEFUNGEN]):
                    return self._details(None)
                return self._fertig({})
        vorgabe = dict(user_input or self._bisher or self._vorgabe)
        self._merken(vorgabe[CONF_ENTITAETEN])
        moeglich = {o["value"] for o in self._andere_ampeln()}
        vorgabe[CONF_ABHAENGIG] = [
            k for k in vorgabe.get(CONF_ABHAENGIG, []) if k in moeglich
        ]
        if self._bisher:
            # Fehlt es, stammt das Profil aus einer Fassung, die es nicht gab
            vorgabe.setdefault(CONF_AUSSETZER, False)
        vorgabe[ABSCHNITT] = dict(vorgabe)
        schema = vol.Schema(
            {
                vol.Required(CONF_NAME): TextSelector(),
                vol.Required(CONF_ENTITAETEN): EntitySelector(
                    EntitySelectorConfig(multiple=True, exclude_entities=eigene)
                ),
                vol.Required(CONF_ZWECK): _liste(ZWECKE, "zweck", mehrere=False),
                vol.Required(CONF_PRUEFUNGEN): _liste(
                    PRUEFUNGEN, "pruefungen", mehrere=True
                ),
                vol.Required(CONF_MODUS, default=MODUS_LERNEN): _liste(
                    [*MODI, MODUS_NEU] if self._bisher else MODI,
                    "modus",
                    mehrere=False,
                ),
                vol.Required(CONF_MELDEZEIT): DAUER_FELD,
                vol.Required(ABSCHNITT): section(
                    vol.Schema(self._mehr()), {"collapsed": True}
                ),
            }
        )
        return self.async_show_form(
            step_id=step,
            data_schema=self.add_suggested_values_to_schema(schema, vorgabe),
            errors=fehler,
            last_step=False,
            description_placeholders={"gelernt": self._gelernt_text()},
        )

    def _merken(self, entitaeten: list[str]) -> None:
        registry = er.async_get(self.hass)
        self._kennungen = {
            e: reg.id for e in entitaeten if (reg := registry.async_get(e))
        }

    def _gelernte_zeiten(self) -> dict[str, timedelta]:
        entry = self._get_entry()
        if not self._bisher or entry.state is not ConfigEntryState.LOADED:
            return {}
        sub_id = self._get_reconfigure_subentry().subentry_id
        return entry.runtime_data.lernen.gelernte_zeiten(sub_id)

    def _gelernt_text(self) -> str:
        return zeiten_text(self._gelernte_zeiten(), self.hass.config.language)

    def _freier_name(self, name: str) -> str:
        """Den vorgeschlagenen Namen durchzählen, falls es ihn schon gibt."""
        vergeben = {s.title.casefold() for s in self._get_entry().subentries.values()}
        frei, nr = name, 1
        while frei.casefold() in vergeben:
            nr += 1
            frei = f"{name} {nr}"
        return frei

    def _mehr(self) -> dict[Any, Any]:
        """Der aufklappbare Teil: selten gebraucht, mit brauchbarer Vorgabe."""
        felder: dict[Any, Any] = {
            vol.Required(CONF_LADEZEIT, default=True): BooleanSelector(),
            vol.Required(CONF_AUSSETZER, default=True): BooleanSelector(),
            vol.Required(CONF_ERNEUERN, default=0): ERNEUERN_FELD,
        }
        if andere := self._andere_ampeln():
            felder[vol.Optional(CONF_ABHAENGIG, default=[])] = SelectSelector(
                SelectSelectorConfig(
                    options=andere, multiple=True, mode=SelectSelectorMode.DROPDOWN
                )
            )
        return felder

    def _andere_ampeln(self) -> list[SelectOptionDict]:
        """Ampeln, von denen dieses Profil abhängen darf, ohne einen Kreis zu bilden."""
        entry = self._get_entry()
        if entry.state is not ConfigEntryState.LOADED:
            return []
        tabu: set[str] = set()
        if self.source == SOURCE_RECONFIGURE:
            offen = {self._get_reconfigure_subentry().subentry_id}
            while offen:
                tabu |= offen
                offen = {
                    s.subentry_id
                    for s in entry.subentries.values()
                    if {k.partition("-")[0] for k in s.data.get(CONF_ABHAENGIG, [])}
                    & tabu
                } - tabu
        optionen = [
            SelectOptionDict(
                value=a.key, label=f"{a.name} ({entry.subentries[a.sub_id].title})"
            )
            for a in entry.runtime_data.ampeln.values()
            if a.sub_id not in tabu
        ]
        return sorted(optionen, key=lambda o: o["label"].casefold())

    def _profil_fehler(
        self, eingabe: dict[str, Any], eigene: list[str]
    ) -> dict[str, str]:
        fehler = {}
        name = eingabe[CONF_NAME] = eingabe[CONF_NAME].strip()
        selbst = (
            self._get_reconfigure_subentry().subentry_id
            if self.source == SOURCE_RECONFIGURE
            else None
        )
        vergeben = {
            s.title.casefold()
            for s in self._get_entry().subentries.values()
            if s.subentry_id != selbst
        }
        if not name:
            fehler[CONF_NAME] = "name_fehlt"
        elif name.casefold() in vergeben:
            fehler[CONF_NAME] = "name_vergeben"
        eingabe[CONF_ENTITAETEN] = list(dict.fromkeys(eingabe[CONF_ENTITAETEN]))
        if not eingabe[CONF_ENTITAETEN]:
            fehler[CONF_ENTITAETEN] = "entitaet_fehlt"
        elif set(eingabe[CONF_ENTITAETEN]) & set(eigene):
            fehler[CONF_ENTITAETEN] = "eigene_entitaet"
        if not set(eingabe[CONF_PRUEFUNGEN]) & set(PRUEF_ECHT):
            fehler[CONF_PRUEFUNGEN] = "nichts_zu_pruefen"
        if dauer(eingabe[CONF_MELDEZEIT]) >= DAUER_MAX:
            fehler[CONF_MELDEZEIT] = "dauer_zu_lang"
        return fehler

    async def async_step_details(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        return self._weg() or self._details(user_input)

    def _details(self, user_input: dict[str, Any] | None) -> SubentryFlowResult:
        gewaehlt = self._eingabe[CONF_PRUEFUNGEN]
        fehler: dict[str, str] = {}
        if user_input is not None:
            fehler = _detail_fehler(gewaehlt, user_input)
            if not fehler:
                return self._fertig(user_input)
        vorgabe = user_input
        if vorgabe is None:
            vorgabe = {
                **DETAIL_VORGABEN,
                # Wer früher eine Zeit eingetragen hat, behält sie
                CONF_ZEIT_AUTO: CONF_UNVERAENDERT not in self._bisher,
                **self._bisher,
                **self._einzelheiten,
            }
            gelernt = self._gelernte_zeiten().get(CONF_UNVERAENDERT)
            if gelernt and not lernt_selbst(self._eingabe):
                # Beim Anhalten ist das Gelernte der beste Startwert
                vorgabe[CONF_UNVERAENDERT] = als_dauer(gelernt)
        felder: dict[Any, Any] = {}
        if PRUEF_WERT in gewaehlt:
            werte = SelectSelector(
                SelectSelectorConfig(
                    options=self._vorschlaege(vorgabe),
                    multiple=True,
                    custom_value=True,
                    mode=SelectSelectorMode.DROPDOWN,
                )
            )
            felder[vol.Optional(CONF_WERTE_GUT)] = werte
            felder[vol.Optional(CONF_WERTE_SCHLECHT)] = werte
        if PRUEF_BEREICH in gewaehlt:
            felder[vol.Optional(CONF_MIN)] = ZAHL_FELD
            felder[vol.Optional(CONF_MAX)] = ZAHL_FELD
        if PRUEF_UNVERAENDERT in gewaehlt:
            if lernt_selbst(self._eingabe):
                felder[vol.Required(CONF_ZEIT_AUTO, default=False)] = BooleanSelector()
            felder[vol.Optional(CONF_UNVERAENDERT)] = DAUER_FELD
        if PRUEF_ZEITFENSTER in gewaehlt:
            felder[vol.Required(CONF_VON)] = TimeSelector()
            felder[vol.Required(CONF_BIS)] = TimeSelector()
        return self.async_show_form(
            step_id="details",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(felder), vorgabe
            ),
            errors=fehler,
            last_step=True,
        )

    def _vorschlaege(self, vorgabe: Mapping[str, Any]) -> list[str]:
        """Zustände, wie Home Assistant sie intern führt, zum Antippen."""
        werte = [
            *vorgabe.get(CONF_WERTE_GUT, []),
            *vorgabe.get(CONF_WERTE_SCHLECHT, []),
        ]
        for entity_id in self._eingabe[CONF_ENTITAETEN]:
            if state := self.hass.states.get(entity_id):
                if state.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN, ""):
                    werte.append(state.state)
                if state.state in ("on", "off"):
                    werte += ["on", "off"]
                # In einem eigenen Attribut kann auch etwas ganz anderes stehen
                optionen = state.attributes.get("options")
                if isinstance(optionen, Iterable) and not isinstance(optionen, str):
                    werte += [str(o) for o in optionen]
        return list(dict.fromkeys(werte))[:VORSCHLAEGE_MAX]

    def _fertig(self, details: dict[str, Any]) -> SubentryFlowResult:
        # Auf der zweiten Seite kann ein anderes Fenster den Namen schon vergeben haben
        self._eingabe[CONF_ENTITAETEN] = self._heutige(self._eingabe[CONF_ENTITAETEN])
        if self._profil_fehler(dict(self._eingabe), []):
            self._einzelheiten = details
            wieder = self.source == SOURCE_RECONFIGURE
            return self._profil(
                "reconfigure" if wieder else "entitaeten",
                {**self._eingabe, ABSCHNITT: {}},
            )
        daten = {**self._eingabe, **details}
        if CONF_ABHAENGIG not in daten and CONF_ABHAENGIG in self._bisher:
            # Beim Neuladen sind die anderen Ampeln kurz weg, und das Feld fehlt
            daten[CONF_ABHAENGIG] = self._bisher[CONF_ABHAENGIG]
        name = daten.pop(CONF_NAME)
        if self.source == SOURCE_RECONFIGURE:
            entry = self._get_entry()
            if self._neu_anlernen and entry.state is ConfigEntryState.LOADED:
                entry.runtime_data.lernen.neu_anlernen(
                    self._get_reconfigure_subentry().subentry_id
                )
            return self.async_update_and_abort(
                self._get_entry(),
                self._get_reconfigure_subentry(),
                title=name,
                data=daten,
            )
        return self.async_create_entry(title=name, data=daten)


def _detail_fehler(gewaehlt: list[str], eingabe: dict[str, Any]) -> dict[str, str]:
    fehler = {}
    if PRUEF_WERT in gewaehlt:
        listen = {
            feld: {w.strip().casefold() for w in eingabe.get(feld, []) if w.strip()}
            for feld in (CONF_WERTE_GUT, CONF_WERTE_SCHLECHT)
        }
        if not any(listen.values()):
            fehler[CONF_WERTE_GUT] = "wert_fehlt"
        elif listen[CONF_WERTE_GUT] & listen[CONF_WERTE_SCHLECHT]:
            fehler[CONF_WERTE_SCHLECHT] = "wert_doppelt"
    if PRUEF_BEREICH in gewaehlt:
        unten, oben = eingabe.get(CONF_MIN), eingabe.get(CONF_MAX)
        if unten is None and oben is None:
            fehler[CONF_MIN] = "grenze_fehlt"
        elif unten is not None and oben is not None and unten > oben:
            fehler[CONF_MAX] = "grenze_verdreht"
    if PRUEF_UNVERAENDERT in gewaehlt:
        still = dauer(eingabe.get(CONF_UNVERAENDERT))
        if still >= DAUER_MAX:
            fehler[CONF_UNVERAENDERT] = "dauer_zu_lang"
        elif not still and not eingabe.get(CONF_ZEIT_AUTO):
            fehler[CONF_UNVERAENDERT] = "dauer_fehlt"
    if PRUEF_ZEITFENSTER in gewaehlt:
        # 08:00 und 08:00:00 sind dieselbe Uhrzeit
        von, bis = (dt_util.parse_time(eingabe[feld]) for feld in (CONF_VON, CONF_BIS))
        if von == bis:
            fehler[CONF_BIS] = "zeit_gleich"
    return fehler
