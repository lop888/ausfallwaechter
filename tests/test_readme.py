"""Die Beispiele aus der README müssen so funktionieren, wie sie dort stehen."""

from __future__ import annotations

import re
from pathlib import Path

import yaml
from homeassistant.core import HomeAssistant
from homeassistant.helpers.template import Template
from homeassistant.setup import async_setup_component

from .test_integration import einrichten, profil, setzen

SOFORT = {"seconds": 0}

WURZEL = Path(__file__).parent.parent
README = (WURZEL / "README.md").read_text(encoding="utf-8")
YAML = [yaml.safe_load(b) for b in re.findall(r"```yaml\n(.*?)```", README, re.DOTALL)]


def _beispiel(schluessel: str) -> dict:
    return next(b for b in YAML if schluessel in b)


async def test_automation_meldet_jeden_neuen_ausfall(
    hass: HomeAssistant, tmp_path: Path
) -> None:
    entry = await einrichten(hass)
    await setzen(hass, "sensor.a", "1")
    await setzen(hass, "sensor.b", "1")
    await profil(hass, entry, ["sensor.a", "sensor.b"], meldezeit=SOFORT)
    hass.config.config_dir = str(tmp_path)  # die Automationen legen Vorlagen ab
    assert await async_setup_component(
        hass, "automation", {"automation": _beispiel("triggers")}
    )
    assert await async_setup_component(hass, "persistent_notification", {})
    meldungen = []
    hass.bus.async_listen("call_service", lambda e: meldungen.append(e.data))
    texte = []
    for entity_id in ("sensor.a", "sensor.b"):
        await setzen(hass, entity_id, "unavailable")
        await hass.async_block_till_done()
        texte.append([m for m in meldungen if m["domain"] == "persistent_notification"])
    assert [len(t) for t in texte] == [1, 2]
    letzte = texte[-1][-1]["service_data"]["message"]
    assert letzte == "\n".join(
        hass.states.get("sensor.ampel_gesamt").attributes["meldungen"]
    )
    assert letzte.count("\n") == 1
    await setzen(hass, "sensor.a", "1")  # Entwarnung meldet nichts
    await hass.async_block_till_done()
    assert sum(m["domain"] == "persistent_notification" for m in meldungen) == 2


async def test_markdown_zeigt_alle_ampeln(hass: HomeAssistant) -> None:
    entry = await einrichten(hass)
    await setzen(hass, "sensor.a", "1")
    await setzen(hass, "sensor.b", "unavailable")
    await profil(hass, entry, ["sensor.a", "sensor.b"], meldezeit=SOFORT)
    karte = next(b for b in YAML if b.get("type") == "markdown")
    text = Template(karte["content"], hass).async_render(parse_result=False)
    assert text.count("🟢") == 1
    assert text.count("🔴") == 1
    assert " seit " in text


def test_ansichten_und_bilder_stimmen() -> None:
    board = (
        WURZEL / "custom_components/ausfallwaechter/www/ausfallwaechter-board.js"
    ).read_text(encoding="utf-8")
    block = re.search(r"const ANSICHTEN = \{(.*?)\n\};", board, re.DOTALL)
    assert block
    im_board = re.findall(r"^\s+(\w+):", block[1], re.MULTILINE)
    tabelle = README.split("| `ansicht` | zeigt |")[1].split("\n\n")[0]
    assert re.findall(r"^\| `(\w+)` \|", tabelle, re.MULTILINE) == im_board
    for bild in re.findall(r"images/[\w.-]+", README):
        assert (WURZEL / bild).is_file(), bild


def test_aktionen_stehen_alle_da() -> None:
    services = WURZEL / "custom_components/ausfallwaechter/services.yaml"
    dienste = yaml.safe_load(services.read_text(encoding="utf-8"))
    assert set(re.findall(r"`ausfallwaechter\.(\w+)`", README)) == set(dienste)
