"""Zufällige Abläufe gegen ein eigenes, bewusst einfaches Vergleichsmodell."""

from __future__ import annotations

import random
from datetime import timedelta

import pytest
from homeassistant.util import dt as dt_util

from custom_components.ausfallwaechter.lernen import Lernen

from .test_erweitert import dienst, key, netz  # noqa: F401
from .test_integration import (
    ampel,
    einrichten,
    fremd,  # noqa: F401
    profil,
    setzen,
    spaeter,
)
from .test_verlauf import gezaehlt, neu_laden, schalten

WERTE = ["1", "5", "9", "20", "-3", "nan", "text", "unavailable", "unknown"]
MELDEZEIT = 60


def schlecht(wert: str | None) -> bool:
    if wert in (None, "unavailable", "unknown"):
        return True
    try:
        return not 0 <= float(wert) <= 10
    except ValueError:
        return True


@pytest.mark.parametrize("saat", range(25))
async def test_zufall(hass, freezer, saat) -> None:
    zufall = random.Random(saat)
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    await profil(
        hass,
        entry,
        ["sensor.x"],
        ["offline", "unbekannt", "bereich"],
        {"wert_min": 0, "wert_max": 10},
        meldezeit={"seconds": MELDEZEIT},
    )
    wert: str | None = "1"
    dauer: int | None = None  # Sekunden seit Beginn der Auffälligkeit
    for schritt in range(60):
        tat = zufall.random()
        if tat < 0.45:
            wert = zufall.choice(WERTE)
            await setzen(hass, "sensor.x", wert)
        elif tat < 0.5:
            wert = None
            hass.states.async_remove("sensor.x")
            await hass.async_block_till_done()
        elif tat < 0.55:
            await hass.config_entries.async_reload(entry.entry_id)
            await hass.async_block_till_done()
        else:
            sekunden = zufall.choice([10, 20, 30, 70])
            if dauer is not None:
                dauer += sekunden
            await spaeter(hass, freezer, seconds=sekunden)
        if not schlecht(wert):
            dauer = None
        elif dauer is None:
            dauer = 0
        soll = "ok"
        if dauer is not None:
            soll = "ausfall" if dauer >= MELDEZEIT else "gestoert"
        ist = ampel(hass, "x")
        assert ist.state == soll, (saat, schritt, wert, dauer, ist)
        problem = hass.states.get("binary_sensor.ampel_ausfall").state
        assert problem == ("on" if soll == "ausfall" else "off")


@pytest.mark.parametrize("saat", range(25))
async def test_zufall_folge(hass, freezer, netz, saat) -> None:  # noqa: F811
    """Der Accesspoint hängt am Switch.

    Wackelt der nur, hält die Meldezeit an. Wurde er rot, beginnt sie danach neu.
    """
    zufall = random.Random(saat)
    weg = {"switch": False, "ap": False}
    gelaufen = 0  # so viel der Meldezeit des Accesspoints ist schon um
    fehlt = 0  # so lange ist der Switch weg
    rot = switch_rot = False
    for schritt in range(80):
        tat = zufall.random()
        if tat < 0.35:
            sekunden = zufall.randrange(10)  # irgendwo zwischen zwei Takten
            freezer.tick(sekunden)
            gelaufen += sekunden * (weg["ap"] and not weg["switch"])
            fehlt += sekunden * weg["switch"]
            n = zufall.choice(list(weg))
            weg[n] = not weg[n]
            if n == "ap":
                gelaufen, rot = 0, False
            else:
                fehlt, switch_rot = 0, False
            await setzen(hass, f"sensor.{n}", "unavailable" if weg[n] else "1")
        elif tat < 0.5:
            await hass.config_entries.async_reload(netz.entry_id)
            await hass.async_block_till_done()
        else:
            sekunden = zufall.choice([13, 47, 100, 290, 300])
            gelaufen += sekunden * (weg["ap"] and not weg["switch"])
            fehlt += sekunden * weg["switch"]
            await spaeter(hass, freezer, seconds=sekunden)
        if tat >= 0.35:  # nur dann wird auch der Switch geprüft
            switch_rot = fehlt >= 300
        if switch_rot:
            gelaufen, rot = 0, False
        soll = "ok"
        if weg["ap"]:
            rot = rot or (not weg["switch"] and gelaufen >= 300)
            soll = "ausfall" if rot else "pause" if weg["switch"] else "gestoert"
        ist = ampel(hass, "ap")
        assert ist.state == soll, (saat, schritt, weg, gelaufen, ist)
        if soll == "gestoert":
            faellig = dt_util.utcnow() + timedelta(seconds=300 - gelaufen)
            assert ist.attributes["meldung_ab"] == faellig, (saat, schritt)


def laenge(strecken: list[tuple[int, int]], ab: int = 0) -> int:
    return sum(max(ende - max(beginn, ab), 0) for beginn, ende in strecken)


class Mitschrift:
    """Was der Verlauf aufheben soll: gezählte Ausfälle und die Pausen dazwischen."""

    def __init__(self) -> None:
        self.uhr = 0
        self.beginn: int | None = None  # ab da zählt der laufende Ausfall
        self.rot = False
        self.vorbei: list[tuple[int, int]] = []
        self.pause_ab: int | None = None
        self.pausen: list[tuple[int, int]] = []

    def notieren(self, *, zaehlt: bool, faellig: int, pause: bool) -> None:
        if zaehlt:
            self.beginn = self.uhr if self.beginn is None else self.beginn
            self.rot = self.rot or self.uhr >= faellig
        else:
            if self.rot and self.uhr > self.beginn:
                self.vorbei.append((self.beginn, self.uhr))
            self.beginn, self.rot = None, False
        if pause and self.pause_ab is None:
            self.pause_ab = self.uhr
        elif not pause and self.pause_ab is not None:
            self.pausen.append((self.pause_ab, self.uhr))
            self.pause_ab = None

    @property
    def ausfaelle(self) -> list[tuple[int, int]]:
        return [*self.vorbei, *([(self.beginn, self.uhr)] if self.rot else [])]

    def quote(self, ab: int = 0) -> tuple[int, float | None]:
        """Überwachte Sekunden, und welcher Anteil davon ohne Ausfall war."""
        offen = [] if self.pause_ab is None else [(self.pause_ab, self.uhr)]
        ueberwacht = self.uhr - ab - laenge([*self.pausen, *offen], ab)
        if not ueberwacht:
            return 0, None
        return ueberwacht, 1 - laenge(self.ausfaelle, ab) / ueberwacht


def verlauf_stimmt(entry, name, null, mitschrift, ab=0) -> bool:
    zeiten = [tuple(round(x * 60) for x in z) for z in gezaehlt(entry, name, null)]
    ampeln = entry.runtime_data.verlauf.bericht()["zeitachse"]["ampeln"].values()
    (achse,) = (a for a in ampeln if a["name"] == name)
    ueberwacht, quote = mitschrift.quote(ab)
    return (zeiten, achse["ueberwacht"], achse["quote"]) == (
        mitschrift.ausfaelle,
        ueberwacht,
        quote if quote is None else pytest.approx(quote),
    )


class Modell(Mitschrift):
    """Eine Ampel, deren Anzeiger alle am Switch hängen; Zeiten in Sekunden."""

    def __init__(self, anzeiger: list[str]) -> None:
        super().__init__()
        self.anzeiger = anzeiger
        self.weg = dict.fromkeys(["sensor.switch", *anzeiger], False)
        self.seit = dict.fromkeys(anzeiger, 0)  # als ein Anzeiger wegging
        self.gelaufen = dict(self.seit)  # so viel seiner Meldezeit ist schon um
        self.gemeldet = dict.fromkeys(anzeiger, False)  # oder wäre es allein
        self.switch_seit = 0
        self.switch_rot = False
        self.an = True

    def vergehen(self, sekunden: int) -> None:
        self.uhr += sekunden
        for a in self.anzeiger:
            if self.weg[a] and self.an and not self.weg["sensor.switch"]:
                self.gelaufen[a] += sekunden

    def wechseln(self, n: str) -> None:
        self.weg[n] = not self.weg[n]
        if n in self.anzeiger:
            self.seit[n] = self.uhr
            self.gelaufen[n], self.gemeldet[n] = 0, False
        else:
            self.switch_seit, self.switch_rot = self.uhr, False

    def schalten(self) -> None:
        self.an = not self.an
        for a in self.anzeiger:
            # Wieder an, wird schon lange Fehlendes sofort rot
            selbst = self.weg[a] and not self.weg["sensor.switch"]
            self.gelaufen[a] = self.uhr - self.seit[a] if selbst else 0
            self.gemeldet[a] = False

    def pruefen(self, *, switch: bool = True) -> str:
        """Den Augenblick auswerten; zurück kommt, was die Ampel zeigen muss."""
        weg = [self.weg[a] for a in self.anzeiger]
        folge = self.weg["sensor.switch"]
        if switch:
            self.switch_rot = folge and self.uhr >= self.switch_seit + 300
        for a in self.anzeiger:
            if self.switch_rot:
                self.gelaufen[a], self.gemeldet[a] = 0, False
            elif self.an and self.weg[a] and not folge and self.gelaufen[a] >= 300:
                self.gemeldet[a] = True
        if all(self.gemeldet.values()):
            folge = False  # schon gemeldet, ein Wackler des Switches ändert nichts
        pause = not self.an or (folge and any(weg))
        self.notieren(
            zaehlt=self.an and all(weg) and not folge,
            faellig=self.uhr + 300 - min(self.gelaufen.values()),
            pause=pause,
        )
        if pause:
            return "pause"
        if not any(weg):
            return "ok"
        return "ausfall" if self.rot else "gestoert"


@pytest.mark.parametrize("saat", range(25))
async def test_zufall_verlauf(hass, freezer, fremd, saat) -> None:  # noqa: F811
    """Gezählt wird genau die Zeit, in der eine Ampel weg und selbst schuld war.

    Zwischendurch wird ihr Profil aus- und eingeschaltet und alles neu geladen. Die
    Quote bezieht sich auf die Zeit, in der überwacht wurde.
    """
    zufall = random.Random(saat)
    entry = await einrichten(hass)
    await setzen(hass, "sensor.switch", "1")
    await profil(hass, entry, ["sensor.switch"], name="Netz")
    m = Modell(["sensor.dach_a", "sensor.dach_b"][: 1 + saat % 2])
    switch = [key(entry, "switch")]
    await profil(
        hass, entry, m.anzeiger, name="Dach", zweck="integration", haengt_ab_von=switch
    )
    name = next(a.name for a in entry.runtime_data.ampeln.values() if "Dach" in a.name)
    null = dt_util.utcnow()
    for schritt in range(100):
        tat = zufall.random()
        if tat < 0.4:
            sekunden = zufall.randrange(10)  # irgendwo zwischen zwei Takten
            m.vergehen(sekunden)
            freezer.tick(sekunden)
        if tat < 0.35:
            # Anzeiger bleiben lange weg, damit der Switch oft dazwischenkommt
            haeufig = [1 if m.weg[n] and n in m.anzeiger else 5 for n in m.weg]
            (n,) = zufall.choices(list(m.weg), haeufig)
            m.wechseln(n)
            await setzen(hass, n, "unavailable" if m.weg[n] else "1")
        elif tat < 0.4:
            m.schalten()
            await schalten(hass, "dach", "on" if m.an else "off")
        elif tat < 0.5:
            await neu_laden(hass, entry)
        else:
            sekunden = zufall.choice([13, 290, 300, 900])
            m.vergehen(sekunden)
            await spaeter(hass, freezer, seconds=sekunden)
        soll = m.pruefen(switch=tat >= 0.4)
        (ist,) = (
            s.state
            for s in hass.states.async_all("sensor")
            if s.attributes.get("ziel") == m.anzeiger
        )
        assert ist == soll, (saat, schritt, m.weg, m.an)
        assert verlauf_stimmt(entry, name, null, m), (saat, schritt)


class Lernmodell(Mitschrift):
    """Eine Ampel, deren Profil zwischendurch immer wieder angelernt wird."""

    TAG = 24 * 3600

    def __init__(self) -> None:
        super().__init__()
        self.weg = False
        self.seit = 0
        self.an = True
        self.modus = "lernen"
        self.lernt_ab: int | None = 0
        self.angelernt: int | None = None  # zum ersten Mal; davor zählt die Quote nicht

    def lernen(self, modus: str) -> None:
        self.modus = modus
        self.lernt_ab = self.uhr if modus == "lernen" else None
        self.angelernt = None

    def takt(self) -> None:
        if self.lernt_ab is not None and self.uhr >= self.lernt_ab + self.TAG:
            self.lernt_ab = None
            self.angelernt = self.uhr if self.angelernt is None else self.angelernt

    def pruefen(self) -> str:
        lernt = self.lernt_ab is not None
        faellig = self.seit + 300
        self.notieren(
            zaehlt=self.an and self.weg and not lernt,
            faellig=faellig,
            pause=not self.an or lernt,
        )
        if not self.an or (self.weg and lernt):
            return "pause"
        if not self.weg:
            return "ok"
        return "ausfall" if self.uhr >= faellig else "gestoert"


@pytest.mark.anlernen
@pytest.mark.parametrize("saat", range(25))
async def test_zufall_lernen(hass, freezer, monkeypatch, saat) -> None:
    """Lernzeit ist weder Ausfall noch überwachte Zeit, egal wie sie beginnt und endet.

    Gemeldet wird davon unabhängig fünf Minuten nach dem wirklichen Beginn.
    """
    # Angelernte Aussetzer würden die Meldezeit verlängern, darum geht es hier nicht
    monkeypatch.setattr(
        Lernen, "meldezeit", lambda _, ampel, e=None: ampel.regel.meldezeit
    )
    freezer.move_to("2030-01-01 12:00:00+00:00")
    zufall = random.Random(saat)
    schalter = "switch.ampel_profil_a"
    entry = await einrichten(hass)
    await setzen(hass, "sensor.x", "1")
    await profil(hass, entry, ["sensor.x"], aussetzer_lernen=True)
    m = Lernmodell()
    m.pruefen()
    null = dt_util.utcnow()
    for schritt in range(100):
        tat = zufall.random()
        if tat < 0.45:
            sekunden = zufall.randrange(10)  # irgendwo zwischen zwei Takten
            m.uhr += sekunden
            freezer.tick(sekunden)
        if tat < 0.25:
            m.weg = not m.weg
            m.seit = m.uhr
            await setzen(hass, "sensor.x", "unavailable" if m.weg else "1")
        elif tat < 0.3:
            m.an = not m.an
            await schalten(hass, "profil_a", "on" if m.an else "off")
        elif tat < 0.35 and m.modus == "lernen":
            m.lernt_ab = m.uhr
            await dienst(hass, "neu_anlernen", schalter)
        elif tat < 0.4:
            m.lernen("manuell" if m.modus == "lernen" else "lernen")
            await dienst(hass, "lernmodus", schalter, modus=m.modus)
        elif tat < 0.45:
            await neu_laden(hass, entry)
        else:
            sekunden = zufall.choice([13, 290, 300, 3600, 6 * 3600])
            m.uhr += sekunden
            await spaeter(hass, freezer, seconds=sekunden)
            soll = m.pruefen()
            assert ampel(hass, "x").state == soll, (saat, schritt)
            m.takt()  # Das Anlernen endet erst nach der Prüfung
        soll = m.pruefen()
        if tat < 0.45:
            assert ampel(hass, "x").state == soll, (saat, schritt)
        assert verlauf_stimmt(entry, "x", null, m, m.angelernt or 0), (saat, schritt)
