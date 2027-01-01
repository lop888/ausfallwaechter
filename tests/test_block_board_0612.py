"""Board gegen den echten Wächter: Rechte, Rückkehr nach Neustart, gleiche Namen."""

from __future__ import annotations

import pytest

from .test_integration import einrichten, profil, setzen


@pytest.mark.parametrize(
    "daten",
    [
        {"type": "ausfallwaechter/geraet", "geraet": "x", "aufnehmen": True},
        {"type": "ausfallwaechter/integration", "domain": "x", "ausblenden": True},
    ],
)
async def test_ohne_admin_laesst_sich_nichts_aendern(
    hass,
    hass_ws_client,
    hass_read_only_access_token,
    daten,
) -> None:
    entry = await einrichten(hass)
    client = await hass_ws_client(hass, hass_read_only_access_token)
    await client.send_json_auto_id(daten)
    antwort = await client.receive_json()
    assert antwort["success"] is False
    assert antwort["error"]["code"] == "unauthorized"
    assert not entry.runtime_data.geraete._ausgeblendet
    await client.send_json_auto_id({"type": "ausfallwaechter/board"})
    assert (await client.receive_json())["success"]


async def test_entladen_bleiben_ampeln_ohne_farbe_zurueck(hass) -> None:
    """Die Vorlage für den Browsertest: So stehen die Ampeln bis zum Laden da."""
    entry = await einrichten(hass)
    await setzen(hass, "sensor.a", "1")
    await profil(hass, entry, ["sensor.a"], name="P")
    assert hass.states.get("sensor.ampel_a").attributes["farbe"] == "gruen"
    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    stand = hass.states.get("sensor.ampel_a")
    assert stand.state == "unavailable"
    assert stand.attributes["restored"] is True
    assert "farbe" not in stand.attributes
    assert "ziel" not in stand.attributes


async def test_zwei_ampeln_duerfen_gleich_heissen(hass) -> None:
    """Die Vorlage für den Browsertest: Der Bericht nennt zweimal denselben Namen."""
    entry = await einrichten(hass)
    for n in ("a", "b"):
        hass.states.async_set(f"sensor.{n}", "1", {"friendly_name": "Temperatur"})
    await hass.async_block_till_done()
    for n in ("a", "b"):
        await profil(hass, entry, [f"sensor.{n}"], name=n)
    achse = entry.runtime_data.verlauf.bericht()["zeitachse"]["ampeln"]
    assert [a["name"] for a in achse.values()] == ["Temperatur", "Temperatur"]
