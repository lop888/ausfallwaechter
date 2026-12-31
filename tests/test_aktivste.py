"""Die aktivsten Werte selbst wählen und regelmäßig erneuern."""

from __future__ import annotations

from types import MappingProxyType

import pytest
from homeassistant.config_entries import ConfigSubentry
from homeassistant.helpers import entity_registry as er

from custom_components.ausfallwaechter.waechter import Waechter

try:
    from pytest_homeassistant.common import (
        MockConfigEntry,
        MockModule,
        mock_integration,
    )
except ImportError:  # Home Assistant vor 2026.12
    from pytest_homeassistant_custom_component.common import (
        MockConfigEntry,
        MockModule,
        mock_integration,
    )

from .test_integration import (
    ampel,
    dialog,
    einrichten,
    gestaffelt,
    gestartet,
    integration_waehlen,
    neustart,
    seite,
    setzen,
    shellys,  # noqa: F401
    spaeter,
)


async def anlegen(hass, entry, zweck="geraet", **mehr):
    f, _, vorschlag = await integration_waehlen(hass, entry, ["Shelly: Haus 1"], zweck)
    assert vorschlag["aktivste_erneuern"] == 3
    vorschlag["aussetzer_lernen"] = False
    vorschlag.update(mehr)
    f = await hass.config_entries.subentries.async_configure(
        f["flow_id"], gestaffelt(vorschlag)
    )
    assert f["type"] == "create_entry", f
    await hass.async_block_till_done()
    return next(iter(entry.subentries))


async def bewegen(hass, entity_id, mal, start=0):
    for n in range(mal):
        await setzen(hass, entity_id, str(1000 + start + n))


def liste(entry, sub_id):
    return entry.subentries[sub_id].data["entitaeten"]


async def test_wahl_und_erneuerung(hass, freezer, shellys) -> None:  # noqa: F811
    entry = await einrichten(hass)
    sub_id = await anlegen(hass, entry, "integration")
    vorher = ["sensor.dose_1a_leistung", "sensor.dose_1b_leistung"]
    assert liste(entry, sub_id) == vorher
    await bewegen(hass, "sensor.dose_1a_leistung", 2)
    await bewegen(hass, "switch.dose_1a_relais", 5)
    await bewegen(hass, "button.dose_1a_neustart", 9)  # Knöpfe zählen nie
    await spaeter(hass, freezer, hours=1, minutes=59)
    assert liste(entry, sub_id) == vorher
    await spaeter(hass, freezer, minutes=1)
    # 1a tauscht, 1b hat sich nicht gerührt und bleibt
    assert liste(entry, sub_id) == ["switch.dose_1a_relais", "sensor.dose_1b_leistung"]
    a = next(s for s in hass.states.async_all("sensor") if "ziel" in s.attributes)
    assert a.state == "ok"
    assert a.attributes["beobachtet_bis"] is not None

    # Ab jetzt zählt nur der neue Zeitraum, und erst nach 3 Tagen
    await bewegen(hass, "sensor.dose_1a_leistung", 3, start=50)
    await spaeter(hass, freezer, days=2, hours=23)
    assert liste(entry, sub_id)[0] == "switch.dose_1a_relais"
    await spaeter(hass, freezer, hours=1)
    assert liste(entry, sub_id)[0] == "sensor.dose_1a_leistung"


async def test_neustart_behaelt_zaehlung(hass, freezer, hass_storage, shellys) -> None:  # noqa: F811
    entry = await einrichten(hass)
    sub_id = await anlegen(hass, entry, "integration")
    await bewegen(hass, "switch.dose_1a_relais", 4)
    await spaeter(hass, freezer, hours=1)
    await neustart(hass, entry, hass_storage)
    await gestartet(hass)
    await spaeter(hass, freezer, hours=1)
    assert liste(entry, sub_id)[0] == "switch.dose_1a_relais"


async def test_stoerung_bleibt_stehen(hass, freezer, shellys) -> None:  # noqa: F811
    entry = await einrichten(hass)
    sub_id = await anlegen(hass, entry, "integration")
    await bewegen(hass, "switch.dose_1a_relais", 4)
    await bewegen(hass, "switch.dose_1b_relais", 4)
    await setzen(hass, "sensor.dose_1a_leistung", "unavailable")
    await spaeter(hass, freezer, hours=2)
    assert liste(entry, sub_id) == ["sensor.dose_1a_leistung", "switch.dose_1b_relais"]


async def test_ausfall_ist_keine_aktivitaet(hass, freezer, shellys) -> None:  # noqa: F811
    entry = await einrichten(hass)
    sub_id = await anlegen(hass, entry, "integration")
    for _ in range(5):
        await setzen(hass, "switch.dose_1a_relais", "unavailable")
        await setzen(hass, "switch.dose_1a_relais", "1")
    await spaeter(hass, freezer, hours=2)
    assert liste(entry, sub_id)[0] == "sensor.dose_1a_leistung"


@pytest.mark.parametrize(
    ("mehr", "seite2"),
    [
        ({"aktivste_erneuern": 0}, None),
        ({"zweck": "entitaet"}, None),
        ({"pruefungen": ["offline", "bereich"]}, {"wert_min": 0}),
    ],
)
async def test_ohne_wirkung(hass, freezer, shellys, mehr, seite2) -> None:  # noqa: F811
    entry = await einrichten(hass)
    seite1 = {
        "name": "P",
        "entitaeten": ["sensor.dose_1a_leistung"],
        "zweck": "geraet",
        "pruefungen": ["offline"],
        "meldezeit": {"minutes": 5},
        "aktivste_erneuern": 1,
        "aussetzer_lernen": False,
        **mehr,
    }
    f = await dialog(hass, entry, seite1, seite2)
    assert f["type"] == "create_entry"
    assert entry.runtime_data.lernen.aktivitaet == {}
    await bewegen(hass, "switch.dose_1a_relais", 4)
    await spaeter(hass, freezer, days=2)
    sub_id = next(iter(entry.subentries))
    assert liste(entry, sub_id) == ["sensor.dose_1a_leistung"]


async def test_ampel_bleibt_dieselbe(hass, freezer, shellys) -> None:  # noqa: F811
    entry = await einrichten(hass)
    await anlegen(hass, entry, "geraet", entitaeten=["sensor.dose_1a_leistung"])
    kennung = er.async_get(hass).async_get("sensor.ampel_dose_1a").unique_id
    await bewegen(hass, "switch.dose_1a_relais", 4)
    await spaeter(hass, freezer, hours=2)
    a = ampel(hass, "dose_1a")
    assert a.attributes["ziel"] == ["switch.dose_1a_relais"]
    assert er.async_get(hass).async_get("sensor.ampel_dose_1a").unique_id == kennung


@pytest.fixture
def helfer(hass, shellys):  # noqa: F811
    """Statistik und Tageszähler, die Home Assistant an die Dosen 1a und 1b hängt."""
    registry = er.async_get(hass)
    namen = []
    for geraet, art in (
        ("1a", "statistics"),
        ("1a", "utility_meter"),
        ("1b", "statistics"),
    ):
        quelle = registry.async_get(f"sensor.dose_{geraet}_leistung")
        eintrag = MockConfigEntry(domain=art, title=f"Dose {geraet} {art}")
        eintrag.add_to_hass(hass)
        reg = registry.async_get_or_create(
            "sensor",
            art,
            f"{geraet}{art}",
            config_entry=eintrag,
            device_id=quelle.device_id,
            suggested_object_id=f"dose_{geraet}_{art}",
        )
        hass.states.async_set(reg.entity_id, "1")
        namen.append(reg.entity_id)
        mock_integration(
            hass, MockModule(art, partial_manifest={"integration_type": "helper"})
        )
    return namen


async def test_helfer_zeigen_kein_geraet_an(hass, freezer, helfer) -> None:
    """Ein Mittelwert lebt weiter, wenn die Dose weg ist: Sie wäre nie rot."""
    entry = await einrichten(hass)
    sub_id = await anlegen(hass, entry, entitaeten=["sensor.dose_1a_leistung"])
    for e in helfer:
        await bewegen(hass, e, 30)
    await bewegen(hass, "switch.dose_1a_relais", 4)
    await spaeter(hass, freezer, hours=2)
    assert liste(entry, sub_id) == ["switch.dose_1a_relais"]


async def test_nur_die_eigene_integration(hass, freezer, shellys) -> None:  # noqa: F811
    """Auch was der Router über die Dose weiß, sagt nichts über Shelly."""
    registry = er.async_get(hass)
    router = MockConfigEntry(domain="fritz", title="Router")
    router.add_to_hass(hass)
    dose = registry.async_get("sensor.dose_1a_leistung").device_id
    registry.async_get_or_create(
        "switch",
        "fritz",
        "wlan",
        config_entry=router,
        device_id=dose,
        suggested_object_id="dose_1a_internet",
    )
    hass.states.async_set("switch.dose_1a_internet", "1")
    entry = await einrichten(hass)
    sub_id = await anlegen(hass, entry, entitaeten=["sensor.dose_1a_leistung"])
    await bewegen(hass, "switch.dose_1a_internet", 30)
    await bewegen(hass, "switch.dose_1a_relais", 4)
    await spaeter(hass, freezer, hours=2)
    assert liste(entry, sub_id) == ["switch.dose_1a_relais"]


async def test_helfer_aus_alten_fassungen_verschwinden(hass, freezer, helfer) -> None:
    """Bis 0.5.2 konnten sie hineingeraten, bei manchen Geräten sogar als einzige."""
    entry = await einrichten(hass)
    alt = ["sensor.dose_1a_leistung", *helfer]
    sub_id = await anlegen(hass, entry, entitaeten=alt)
    for e in helfer:
        await bewegen(hass, e, 30)
    await bewegen(hass, "switch.dose_1a_relais", 4)
    await spaeter(hass, freezer, hours=2)
    # Aufgefüllt wird mit dem, was am Gerät gerade lebt
    assert liste(entry, sub_id) == [
        "switch.dose_1a_relais",
        "sensor.dose_1a_leistung",
        "sensor.dose_1b_leistung",
    ]


async def test_reines_helferprofil_bleibt(hass, freezer, helfer) -> None:
    """Wer ausdrücklich Helfer überwacht, bekommt nichts anderes untergeschoben."""
    entry = await einrichten(hass)
    sub_id = await anlegen(hass, entry, entitaeten=[helfer[0]])
    await bewegen(hass, "switch.dose_1a_relais", 30)
    await bewegen(hass, helfer[1], 30)
    await spaeter(hass, freezer, hours=2)
    assert liste(entry, sub_id) == [helfer[0]]


async def test_ein_neuladen_fuer_alle(hass, freezer, shellys, monkeypatch) -> None:  # noqa: F811
    """Tauschen mehrere Profile zugleich, sind die Ampeln nur einmal kurz weg."""
    entry = await einrichten(hass)
    for dose in ("1a", "1b", "2a"):
        await dialog(
            hass,
            entry,
            seite(
                [f"sensor.dose_{dose}_leistung"],
                name=dose,
                zweck="geraet",
                aktivste_erneuern=3,
            ),
        )
        await bewegen(hass, f"switch.dose_{dose}_relais", 4)
    geladen = []
    vorbereiten = Waechter.async_vorbereiten

    async def zaehlen(self) -> None:
        geladen.append(self)
        await vorbereiten(self)

    monkeypatch.setattr(Waechter, "async_vorbereiten", zaehlen)
    await spaeter(hass, freezer, hours=2)
    assert [liste(entry, s) for s in entry.subentries] == [
        [f"switch.dose_{d}_relais"] for d in ("1a", "1b", "2a")
    ]
    assert len(geladen) == 1
    # Auch danach reagiert es noch auf Änderungen
    await dialog(hass, entry, seite(["sensor.dose_2b_leistung"], name="neu"))
    assert len(geladen) == 2
    assert ampel(hass, "dose_2b_leistung").state == "ok"
    assert [
        ampel(hass, f"dose_{d}").attributes["ziel"] for d in ("1a", "1b", "2a")
    ] == [[f"switch.dose_{d}_relais"] for d in ("1a", "1b", "2a")]


async def test_profil_waehrend_des_ladens(hass, freezer, shellys, monkeypatch) -> None:  # noqa: F811
    """Was hinzukommt, während noch geladen wird, darf nicht verloren gehen."""
    entry = await einrichten(hass)
    vorbereiten = Waechter.async_vorbereiten
    neu = [
        ConfigSubentry(
            data=MappingProxyType(seite(["sensor.dose_1b_leistung"])),
            subentry_type="profil",
            title="dazwischen",
            unique_id=None,
        )
    ]

    async def stoeren(self) -> None:
        await vorbereiten(self)
        if neu:
            hass.config_entries.async_add_subentry(entry, neu.pop())

    monkeypatch.setattr(Waechter, "async_vorbereiten", stoeren)
    await dialog(hass, entry, seite(["sensor.dose_1a_leistung"], name="erstes"))
    assert ampel(hass, "dose_1a_leistung").state == "ok"
    assert ampel(hass, "dose_1b_leistung").state == "ok"
