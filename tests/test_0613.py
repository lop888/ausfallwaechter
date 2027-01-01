"""Neu in 0.6.13: Sperre für Administratoren, wackelnde Ursache, ruhige Anzeiger."""

from __future__ import annotations

import pytest
from homeassistant.core import Context
from homeassistant.exceptions import Unauthorized
from homeassistant.helpers import entity_registry as er

from .test_erweitert import key
from .test_integration import (
    ampel,
    einrichten,
    fremd,  # noqa: F401
    profil,
    setzen,
    spaeter,
)
from .test_verlauf import neu_laden

SCHALTER = "switch.ampel_profil_a"
GESPERRT = [
    ("ausfallwaechter", "lernmodus", SCHALTER, {"modus": "manuell"}),
    ("ausfallwaechter", "zeiten", SCHALTER, {"meldezeit": {"minutes": 7}}),
    ("ausfallwaechter", "neu_anlernen", SCHALTER, {}),
    ("switch", "turn_off", SCHALTER, {}),
    ("switch", "turn_on", SCHALTER, {}),
    ("switch", "toggle", SCHALTER, {}),
    ("ausfallwaechter", "nachts_offline", "sensor.ampel_x", {"normal": True}),
]


async def rufen(hass, aktion, nutzer) -> None:
    domain, name, ziel, daten = aktion
    await hass.services.async_call(
        domain,
        name,
        {"entity_id": ziel, **daten},
        blocking=True,
        context=Context(user_id=nutzer and nutzer.id),
    )
    await hass.async_block_till_done()


@pytest.mark.parametrize("gesperrt", [None, False, True])
@pytest.mark.parametrize("aktion", GESPERRT, ids=lambda a: a[1])
async def test_sperre(hass, aktion, gesperrt) -> None:
    """Ab Werk darf es jeder, mit der Sperre nur Administratoren und Automationen."""
    await hass.async_block_till_done()
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    modus = "manuell" if aktion[1] == "zeiten" else "lernen"
    await profil(hass, entry, ["sensor.x"], modus=modus, aussetzer_lernen=True)
    if gesperrt is not None:
        hass.config_entries.async_update_entry(
            entry, options={**entry.options, "nur_admin": gesperrt}
        )
        await hass.async_block_till_done()
    await hass.auth.async_create_user("Besitzer")
    gast = await hass.auth.async_create_user("Gast", group_ids=["system-users"])
    chef = await hass.auth.async_create_user("Chef", group_ids=["system-admin"])
    vorher = hass.states.get(SCHALTER)
    if gesperrt:
        with pytest.raises(Unauthorized):
            await rufen(hass, aktion, gast)
        nachher = hass.states.get(SCHALTER)
        assert (nachher.state, nachher.attributes) == (vorher.state, vorher.attributes)
    else:
        await rufen(hass, aktion, gast)
    for wer in (chef, None):
        if aktion[1] != "zeiten" and wer is None:
            lernen = ("ausfallwaechter", "lernmodus", SCHALTER, {"modus": "lernen"})
            await rufen(hass, lernen, None)
        await rufen(hass, aktion, wer)


async def test_bestaetigen_darf_jeder(hass, freezer) -> None:
    entry = await einrichten(hass)
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "nur_admin": True}
    )
    await hass.async_block_till_done()
    await setzen(hass, "sensor.x", "1")
    await profil(hass, entry, ["sensor.x"], modus="manuell")
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, minutes=6)
    await hass.auth.async_create_user("Besitzer")
    gast = await hass.auth.async_create_user("Gast", group_ids=["system-users"])
    for name, grund in (("bestaetigen", "bekannt"), ("wieder_melden", "offline")):
        await rufen(hass, ("ausfallwaechter", name, "sensor.ampel_x", {}), gast)
        assert ampel(hass, "x").attributes["grund"] == grund


# --- Die Ursache wackelt -------------------------------------------------------------


async def hinter_router(hass):
    entry = await einrichten(hass)
    for n in ("router", "x"):
        await setzen(hass, f"sensor.{n}", "1")
    await profil(hass, entry, ["sensor.router"], name="Netz", modus="manuell")
    haengt = [key(entry, "router")]
    await profil(
        hass, entry, ["sensor.x"], name="X", modus="manuell", haengt_ab_von=haengt
    )
    return entry


@pytest.mark.parametrize("laden", [False, True])
@pytest.mark.parametrize(("router_weg", "rest"), [(200, 180), (300, 300)])
async def test_meldezeit_haelt_an(hass, freezer, laden, router_weg, rest) -> None:
    """Zwei Minuten waren um. Nur wenn der Router rot war, zählen sie nicht mehr."""
    entry = await hinter_router(hass)
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, seconds=120)
    await setzen(hass, "sensor.router", "unavailable")
    for _ in range(router_weg // 20):
        await spaeter(hass, freezer, seconds=20)
        if laden:
            await neu_laden(hass, entry)
    assert ampel(hass, "x").attributes["grund"] == "folge"
    await setzen(hass, "sensor.router", "1")
    await spaeter(hass, freezer, seconds=rest - 1)
    assert ampel(hass, "x").state == "gestoert"
    await spaeter(hass, freezer, seconds=10)  # der nächste Takt
    assert ampel(hass, "x").state == "ausfall"


async def test_zusammen_weg_volle_meldezeit(hass, freezer) -> None:
    """Der Router war vier Minuten weg, das Gerät braucht danach noch vier."""
    await hinter_router(hass)
    for n in ("x", "router"):
        await setzen(hass, f"sensor.{n}", "unavailable")
    await spaeter(hass, freezer, seconds=240)
    await setzen(hass, "sensor.router", "1")
    await spaeter(hass, freezer, seconds=299)
    assert ampel(hass, "x").state == "gestoert"


# --- Mehrere Anzeiger ----------------------------------------------------------------


async def dose(hass, freezer, *wackelt):
    for n in ("a", "b"):
        er.async_get(hass).async_get_or_create(
            "sensor", "fremd", n, suggested_object_id=f"dose_{n}"
        )
    entry = await einrichten(hass)
    beide = ["sensor.dose_a", "sensor.dose_b"]
    for e in beide:
        await setzen(hass, e, "1")
    await profil(
        hass, entry, beide, name="Dose", zweck="integration", aussetzer_lernen=True
    )
    return entry, beide


@pytest.mark.parametrize("wie", ["deaktiviert", "tot"])
async def test_nur_lebende_anzeiger_zaehlen(hass, freezer, fremd, wie) -> None:  # noqa: F811
    """b ist für immer weg. Dann gelten die üblichen Aussetzer von a, kein Fehlalarm."""
    entry, (a, b) = await dose(hass, freezer)
    if wie == "deaktiviert":
        er.async_get(hass).async_update_entity(
            b, disabled_by=er.RegistryEntryDisabler.USER
        )
        hass.states.async_remove(b)
        await hass.async_block_till_done()
    else:
        await setzen(hass, b, "unavailable")
    for _ in range(4):
        await setzen(hass, a, "unavailable")
        await spaeter(hass, freezer, minutes=10)
        await setzen(hass, a, "1")
        await spaeter(hass, freezer, minutes=60)
    await spaeter(hass, freezer, hours=24)
    (w,) = entry.runtime_data.ampeln.values()
    assert w.ergebnis.status != "ausfall"
    await setzen(hass, a, "unavailable")
    await spaeter(hass, freezer, minutes=14)
    assert w.ergebnis.status != "ausfall"
    await spaeter(hass, freezer, minutes=2)
    assert w.ergebnis.status == "ausfall"


async def test_erster_anzeiger_deaktiviert_lernt_trotzdem(hass, freezer, fremd) -> None:  # noqa: F811
    """Seine Nachbarn lernen weiter, wie lange sie stillstehen."""
    entry = await einrichten(hass)
    for n in ("a", "b"):
        er.async_get(hass).async_get_or_create(
            "sensor", "fremd", n, suggested_object_id=f"dose_{n}"
        )
        await setzen(hass, f"sensor.dose_{n}", "0")
    await profil(
        hass,
        entry,
        ["sensor.dose_a", "sensor.dose_b"],
        ["offline", "unveraendert"],
        {"zeit_automatisch": True},
        name="Dose",
        zweck="integration",
    )
    er.async_get(hass).async_update_entity(
        "sensor.dose_a", disabled_by=er.RegistryEntryDisabler.USER
    )
    await hass.async_block_till_done()
    for i in range(60):
        await spaeter(hass, freezer, minutes=30)
        await setzen(hass, "sensor.dose_b", str(i + 1))
    (w,) = entry.runtime_data.ampeln.values()
    zeit = entry.runtime_data.lernen.pruefzeit(w)
    assert zeit is not None
    assert zeit.total_seconds() == 3600
