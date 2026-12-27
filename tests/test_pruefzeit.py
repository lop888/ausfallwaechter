"""Wie lange ein Wert stillstehen darf, aus der Beobachtung gelernt."""

from __future__ import annotations

from datetime import timedelta

import pytest

from custom_components.ausfallwaechter.regeln import pruefzeit

from .test_integration import (
    ampel,
    dialog,
    einrichten,
    gestaffelt,
    integration_waehlen,
    seite,
    setzen,
    shellys,  # noqa: F401
    spaeter,
)

AUTO = {"zeit_automatisch": True}


@pytest.mark.parametrize(
    ("pausen", "soll"),
    [
        ([], None),
        ([10], 300),
        ([600], 1200),
        ([600, 3600], 1200),
        ([12 * 3600], 24 * 3600),
        ([12 * 3600 + 1], None),
        ([12 * 3600 + 1, 600], 1200),
    ],
)
def test_rechnung(pausen, soll) -> None:
    assert pruefzeit(pausen) == (timedelta(seconds=soll) if soll else None)


async def anlegen(hass, entitaeten, pruefungen=(), details=None, **mehr):
    entry = await einrichten(hass)
    for e in entitaeten:
        await setzen(hass, e, "0")
    f = await dialog(
        hass,
        entry,
        seite(entitaeten, ["offline", "unveraendert", *pruefungen], **mehr),
        {**AUTO, **(details or {})},
    )
    assert f["type"] == "create_entry", f
    return entry


async def takt(hass, freezer, entity_id, minuten, mal):
    for _ in range(mal):
        await spaeter(hass, freezer, minutes=minuten)
        await setzen(hass, entity_id, str(freezer.time_to_freeze))


async def test_lernen_und_pruefen(hass, freezer) -> None:
    entry = await anlegen(hass, ["sensor.x"])
    assert "pruefzeit" not in ampel(hass, "x").attributes
    # Längste Pause 3 Stunden; vorher gibt es keinen Stillstand
    await takt(hass, freezer, "sensor.x", 60, 21)
    assert "pruefzeit" not in ampel(hass, "x").attributes
    await spaeter(hass, freezer, hours=1)
    await takt(hass, freezer, "sensor.x", 120, 1)
    a = ampel(hass, "x")
    assert (a.state, a.attributes["pruefzeit"]) == ("ok", 360 * 60)
    await spaeter(hass, freezer, minutes=359)
    assert ampel(hass, "x").state == "ok"
    await spaeter(hass, freezer, minutes=1)
    a = ampel(hass, "x")
    assert (a.state, a.attributes["grund"]) == ("gestoert", "unveraendert")

    # Von selbst weiter nach 7 Stunden: Das war normal und wird übernommen
    await spaeter(hass, freezer, minutes=60)
    await setzen(hass, "sensor.x", "neu")
    a = ampel(hass, "x")
    assert (a.state, a.attributes["pruefzeit"]) == ("ok", 840 * 60)
    await spaeter(hass, freezer, hours=13)
    assert ampel(hass, "x").state == "ok"
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert ampel(hass, "x").attributes["pruefzeit"] == 840 * 60


async def test_ausfall_lehrt_nichts(hass, freezer) -> None:
    await anlegen(hass, ["sensor.x"])
    await takt(hass, freezer, "sensor.x", 60, 24)
    assert ampel(hass, "x").attributes["pruefzeit"] == 120 * 60
    await setzen(hass, "sensor.x", "unavailable")
    await spaeter(hass, freezer, hours=5)
    await setzen(hass, "sensor.x", "1")
    await spaeter(hass, freezer, minutes=1)
    await setzen(hass, "sensor.x", "2")
    assert ampel(hass, "x").attributes["pruefzeit"] == 120 * 60


async def test_eingefroren_bleibt_gelb(hass, freezer) -> None:
    """Auch die nächste Lernrunde macht aus einem Hänger nichts Normales."""
    await anlegen(hass, ["sensor.x"])
    await takt(hass, freezer, "sensor.x", 60, 25)
    for _ in range(8):
        await spaeter(hass, freezer, days=1)
        assert ampel(hass, "x").state == "gestoert"
    assert ampel(hass, "x").attributes["pruefzeit"] == 120 * 60


async def test_starre_werte_werden_nicht_geprueft(hass, freezer) -> None:
    await anlegen(hass, ["sensor.ram"])
    await spaeter(hass, freezer, days=10)
    a = ampel(hass, "ram")
    assert a.state == "ok"
    assert "pruefzeit" not in a.attributes
    await setzen(hass, "sensor.ram", "unavailable")
    await spaeter(hass, freezer, minutes=5)
    assert ampel(hass, "ram").state == "ausfall"


async def test_selten_benutzt_wird_nicht_geprueft(hass, freezer) -> None:
    """Ein Licht, das auch mal über einen halben Tag aus bleibt, hängt nicht."""
    await anlegen(hass, ["sensor.licht"])
    await takt(hass, freezer, "sensor.licht", 30, 4)
    await takt(hass, freezer, "sensor.licht", 13 * 60, 1)
    await takt(hass, freezer, "sensor.licht", 60, 9)
    assert "pruefzeit" not in ampel(hass, "licht").attributes
    for _ in range(10):
        await spaeter(hass, freezer, days=1)
        assert ampel(hass, "licht").state == "ok"
    await setzen(hass, "sensor.licht", "unavailable")
    await spaeter(hass, freezer, minutes=5)
    assert ampel(hass, "licht").state == "ausfall"


async def test_laufende_pause_zaehlt_mit(hass, freezer) -> None:
    """Endet das Lernen mitten in der Nacht, gehört sie trotzdem dazu."""
    await anlegen(hass, ["sensor.x"])
    await takt(hass, freezer, "sensor.x", 60, 14)
    await spaeter(hass, freezer, hours=10)
    assert ampel(hass, "x").attributes["pruefzeit"] == 20 * 3600


async def test_lange_pause_klingt_langsam_ab(hass, freezer) -> None:
    """Nach ein paar lebhaften Tagen ist das nächste ruhige Wochenende kein Hänger."""
    await anlegen(hass, ["sensor.x"])
    await takt(hass, freezer, "sensor.x", 60, 19)
    await takt(hass, freezer, "sensor.x", 5 * 60, 1)
    zeiten = [ampel(hass, "x").attributes["pruefzeit"] / 3600]
    for _ in range(9):
        await takt(hass, freezer, "sensor.x", 60, 72)
        zeiten.append(round(ampel(hass, "x").attributes["pruefzeit"] / 3600, 2))
    # Die Pause endete erst in der zweiten Runde, deshalb zählt sie dort noch voll
    assert zeiten == [10, 10, 8, 6.4, 5.12, 4.1, 3.28, 2.62, 2.1, 2]


async def test_nacht_ausserhalb_des_fensters_zaehlt_nicht(hass, freezer) -> None:
    await hass.config.async_set_time_zone("Europe/Berlin")
    freezer.move_to("2030-12-27 10:00:00+01:00")
    await anlegen(
        hass,
        ["sensor.pv"],
        ["zeitfenster"],
        {"zeit_von": "09:00:00", "zeit_bis": "16:00:00"},
    )
    await takt(hass, freezer, "sensor.pv", 60, 5)
    await spaeter(hass, freezer, hours=19)  # 10:00 am nächsten Tag
    await setzen(hass, "sensor.pv", "7")
    a = ampel(hass, "pv")
    assert (a.state, a.attributes["pruefzeit"]) == ("ok", 120 * 60)


async def test_alte_profile_behalten_ihre_zeit(hass, freezer) -> None:
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    s1 = seite(["sensor.x"], ["unveraendert"])
    await dialog(hass, entry, s1, {"unveraendert_seit": {"hours": 1}})
    sub = next(iter(entry.subentries.values()))
    daten = {k: v for k, v in sub.data.items() if k != "zeit_automatisch"}
    hass.config_entries.async_update_subentry(entry, sub, data=daten)
    await hass.async_block_till_done()
    await spaeter(hass, freezer, hours=1)
    assert ampel(hass, "x").state == "gestoert"
    assert "pruefzeit" not in ampel(hass, "x").attributes


async def test_zusammen_mit_den_aktivsten_werten(hass, freezer, shellys) -> None:  # noqa: F811
    """Nach 2 Stunden der lebhafteste Wert, nach 24 Stunden seine Prüfzeit."""
    entry = await einrichten(hass)
    f, _, vorschlag = await integration_waehlen(
        hass, entry, ["Shelly: Haus 1"], "geraet"
    )
    flows = hass.config_entries.subentries
    f = await flows.async_configure(
        f["flow_id"],
        gestaffelt(
            {
                **vorschlag,
                "entitaeten": ["sensor.dose_1a_leistung"],
                "pruefungen": ["offline", "unveraendert"],
            }
        ),
    )
    assert f["step_id"] == "details"
    automatik = next(k for k in f["data_schema"].schema if k == "zeit_automatisch")
    assert automatik.description["suggested_value"] is True
    f = await flows.async_configure(f["flow_id"], AUTO)
    assert f["type"] == "create_entry", f
    await hass.async_block_till_done()

    await takt(hass, freezer, "switch.dose_1a_relais", 30, 5)
    a = ampel(hass, "dose_1a")
    assert a.attributes["ziel"] == ["switch.dose_1a_relais"]
    assert a.state == "ok"
    assert "pruefzeit" not in a.attributes
    await takt(hass, freezer, "switch.dose_1a_relais", 30, 44)
    a = ampel(hass, "dose_1a")
    assert (a.state, a.attributes["pruefzeit"]) == ("ok", 60 * 60)
    await spaeter(hass, freezer, minutes=60)
    assert ampel(hass, "dose_1a").attributes["farbe"] == "gelb"
