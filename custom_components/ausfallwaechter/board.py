"""Board: eine Seite in der Seitenleiste und eine Karte für eigene Dashboards.

Das Board holt sich alle Ampeln selbst. Hier wird es nur bei Home Assistant
angemeldet. Steht es auf „aus“, lädt der Browser nichts davon.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import voluptuous as vol
from homeassistant.components import frontend, websocket_api
from homeassistant.components.http import StaticPathConfig
from homeassistant.core import HomeAssistant, callback
from homeassistant.loader import async_get_integration
from homeassistant.util.hass_dict import HassKey

from .auswahl import integrationsname
from .const import BOARD_AUS, BOARD_SEITE, CONF_KNOPF, CONF_NUR_ADMIN, DOMAIN
from .waechter import Waechter

SEITE = "ausfallwaechter"  # Adresse der Seite
DATEIEN = "/ausfallwaechter_static"


@dataclass
class Stand:
    """Was gerade bei Home Assistant angemeldet ist."""

    url: str
    board: str = BOARD_AUS


STAND: HassKey[Stand] = HassKey(f"{DOMAIN}_board")


async def async_zeigen(hass: HomeAssistant, board: str) -> None:
    """Board so anmelden, wie es in den Optionen steht."""
    websocket_api.async_register_command(hass, ws_board)
    websocket_api.async_register_command(hass, ws_geraet)
    websocket_api.async_register_command(hass, ws_integration)
    if "frontend" not in hass.config.components:
        return  # Home Assistant ohne Oberfläche
    if (stand := hass.data.get(STAND)) is None:
        if board == BOARD_AUS:
            return
        version = (await async_get_integration(hass, DOMAIN)).version
        # Der Pfad lässt sich bis zum nächsten Start nicht wieder abmelden
        await hass.http.async_register_static_paths(
            [StaticPathConfig(DATEIEN, str(Path(__file__).parent / "www"), True)]
        )
        stand = hass.data[STAND] = Stand(
            f"{DATEIEN}/ausfallwaechter-board.js?v={version}"
        )
    _anmelden(hass, stand, board)


@callback
def async_entfernen(hass: HomeAssistant) -> None:
    """Seite und Karte wieder abmelden."""
    if stand := hass.data.get(STAND):
        _anmelden(hass, stand, BOARD_AUS)


@callback
def _anmelden(hass: HomeAssistant, stand: Stand, board: str) -> None:
    if board == stand.board:
        return
    if stand.board == BOARD_AUS:
        frontend.add_extra_js_url(hass, stand.url)
    elif board == BOARD_AUS:
        frontend.remove_extra_js_url(hass, stand.url)
    if board == BOARD_SEITE:
        frontend.async_register_built_in_panel(
            hass,
            "custom",
            sidebar_title="Ausfallwächter",
            sidebar_icon="mdi:traffic-light",
            frontend_url_path=SEITE,
            config={
                "_panel_custom": {
                    "name": "ausfallwaechter-seite",
                    "module_url": stand.url,
                    "embed_iframe": False,
                    "trust_external": False,
                }
            },
            update=True,
        )
    elif stand.board == BOARD_SEITE:
        frontend.async_remove_panel(hass, SEITE)
    stand.board = board


def _waechter(hass: HomeAssistant) -> Waechter | None:
    eintraege = hass.config_entries.async_loaded_entries(DOMAIN)
    return eintraege[0].runtime_data if eintraege else None


def _nicht_da(connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    connection.send_error(msg["id"], websocket_api.ERR_NOT_FOUND, "Nicht gefunden")


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/board"})
@websocket_api.async_response
async def ws_board(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Alles, was nicht in den Ampeln selbst steht."""
    if (waechter := _waechter(hass)) is None:
        _nicht_da(connection, msg)
        return
    zeiten = waechter.ladezeiten
    laufend = zeiten.bericht() if zeiten.misst else None
    starts = [*zeiten.verlauf, *([laufend] if laufend else [])]
    domains = {z["domain"] for s in starts for z in s["integrationen"] if z["domain"]}
    connection.send_result(
        msg["id"],
        {
            "laufend": laufend,
            "verlauf": zeiten.verlauf,
            # In den Starts steht jeder Eintrag mit seinem Titel, etwa „Shelly Küche“
            "namen": {d: await integrationsname(hass, d) for d in domains},
            "ausfaelle": waechter.verlauf.bericht(),
            "neue_geraete": waechter.geraete.neue_geraete(),
            "nachfragen": waechter.nacht.nachfragen(),
            "ohne_profil": await waechter.geraete.ohne_profil(),
            "neu_laden": waechter.entry.options.get(CONF_KNOPF, True),
            "gesperrt": waechter.entry.options.get(CONF_NUR_ADMIN, False)
            and not connection.user.is_admin,
        },
    )


@websocket_api.require_admin
@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/geraet",
        vol.Required("geraet"): str,
        vol.Required("aufnehmen"): bool,
    }
)
@callback
def ws_geraet(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Ein neu gefundenes Gerät ins Profil aufnehmen oder ausblenden."""
    waechter = _waechter(hass)
    if waechter and waechter.geraete.geraet_erledigen(
        msg["geraet"], aufnehmen=msg["aufnehmen"]
    ):
        connection.send_result(msg["id"])
    else:
        _nicht_da(connection, msg)


@websocket_api.require_admin
@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/integration",
        vol.Required("domain"): str,
        vol.Required("ausblenden"): bool,
    }
)
@callback
def ws_integration(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Eine Integration ohne Profil am Board aus- oder wieder einblenden."""
    if waechter := _waechter(hass):
        waechter.geraete.ausblenden(msg["domain"], ja=msg["ausblenden"])
        connection.send_result(msg["id"])
    else:
        _nicht_da(connection, msg)
