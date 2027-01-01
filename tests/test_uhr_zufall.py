"""Zufällige Abläufe, während die Uhr immer wieder verstellt wird."""

from __future__ import annotations

import random

import pytest

from custom_components.ausfallwaechter.lauf import LAUF

from .test_erweitert import key
from .test_integration import (
    ampel,
    einrichten,
    gestartet,
    neustart,
    profil,
    setzen,
)
from .test_uhr import stellen
from .test_verlauf import neu_laden, schalten, takt

MELDEZEIT = 300
TAG = 24 * 3600


def laenge(strecken) -> int:
    """Wie viel sie zusammen abdecken; Überschneidungen zählen nur einmal."""
    summe = bis = 0
    for von, ende in sorted(strecken):
        summe += max(ende - max(von, bis), 0)
        bis = max(bis, ende)
    return summe


class Modell:
    """Ein Accesspoint, der am Switch hängt. Alles in Sekunden.

    Uhrzeiten taugen nicht zum Vergleich: Manche gibt es zweimal, andere nie. Gerechnet
    wird deshalb mit der Zeit, die wirklich vergangen ist.

    zeit: wirklich vergangen, dazu die Lücken, die ein Vorstellen reißt
    uhr: was die Uhr anzeigt
    """

    def __init__(self) -> None:
        self.zeit = self.uhr = 0
        self.geprueft = 0  # die Anzeige bei der letzten Prüfung
        self.weg = {"switch": False, "ap": False}
        self.an = True
        self.weg_seit = 0  # wann der Accesspoint ausfiel
        # Ob es diese Uhrzeit seitdem noch einmal gab. Wird das Profil erst danach
        # eingeschaltet, ist nicht mehr bekannt, welche es war
        self.zweimal = False
        # Ab wann die Meldezeit läuft: seit er weg oder wieder selbst schuld ist
        self.fristen: dict[str, int] = {}
        # Der Switch: seit wann er weg ist, und ob er schon als Ausfall galt
        self.switch_seit = 0
        self.switch_rot = False
        self.haelt: int | None = None  # seit wann die Meldezeit seinetwegen anhält
        self.rot = False
        self.laufend: list[int] = []  # Beginn und bis wann er sicher rot war
        self.ausfaelle: list[list[int]] = []
        self.pausen: list[list[int]] = []
        self.pausiert = False
        self.luecken: list[list[int]] = []
        self.spruenge: list[list[int]] = []  # davon die, die noch keiner aufhob
        self.zurueck: list[tuple[int, int]] = []  # Anzeige danach und um wie viel

    def vergehen(self, sekunden: int) -> None:
        self.zeit += sekunden
        self.uhr += sekunden

    def wechseln(self, name: str) -> None:
        self.weg[name] = not self.weg[name]
        if name == "ap":
            self.weg_seit, self.zweimal = self.zeit, False
            self.fristen = {"weg": self.zeit} if self.weg["ap"] else {}
            self.haelt = self.zeit
        elif self.weg["switch"]:
            self.switch_seit = self.haelt = self.zeit
        else:
            if self.weg["ap"] and self.an and not self.rot:
                # Nur gewackelt: weiter, wo es stehen blieb. Sonst von vorn
                davor = (
                    0 if self.switch_rot else self.haelt - max(self.fristen.values())
                )
                self.fristen["frei"] = self.zeit - max(davor, 0)
            self.switch_rot = False

    def schalten(self) -> None:
        self.an = not self.an
        if self.weg["ap"]:
            # Wieder an, wird schon lange Fehlendes sofort rot
            self.fristen = {"weg": self.weg_seit}
            self.haelt = self.weg_seit

    def zurueckstellen(self, um: int) -> None:
        """Keine Dauer ändert sich."""
        self.zweimal = True
        self.uhr -= um
        if luecke := self._ging_vor(um):
            while self.zurueck and self.zurueck[-1][0] > self.uhr:
                um += self.zurueck.pop()[1]  # das gehörte schon dazu
            teil = min(um, luecke[1] - luecke[0])
            self._kuerzen(luecke, teil)
            um -= teil
        if um:
            self.zurueck.append((self.uhr, um))

    def vorstellen(self, um: int) -> None:
        """Erst hebt es das Zurückstellen auf, für den Rest bleibt eine Lücke."""
        while self._ging_nach(um):
            anzeige, weit = self.zurueck.pop()
            teil = min(um, weit)
            um -= teil
            self.uhr += teil
            self.geprueft += teil
            if teil < weit:
                self.zurueck.append((anzeige + teil, weit - teil))
        self.uhr += um
        if um >= 10:
            neu = [self.zeit, self.zeit + um]
            self.luecken.append(neu)
            jung = [s for s in self.spruenge if s[1] > self.zeit - 31 * TAG]
            self.spruenge = [*jung, neu]
        self.zeit += um

    def _ging_nach(self, um: int) -> bool:
        """Ob es zum Zurückstellen passt: zu allem vom selben Tag oder zum letzten.

        Stand einmal das Datum falsch, passt es auch, wenn es mehr ist.
        """
        if not um or not self.zurueck:
            return False
        summe = zusammen = 0
        frisch = True
        for anzeige, weit in reversed(self.zurueck):
            frisch = frisch and anzeige - summe >= self.geprueft - TAG
            summe += weit
            if weit >= TAG and um >= summe * 0.99:
                return True
            zusammen = summe if frisch else zusammen
        if zusammen:
            return um <= zusammen + max(zusammen / 100, 1)
        letztes = self.zurueck[-1][1]
        return abs(um - letztes) <= max(letztes / 100, 1)

    def _ging_vor(self, um: int) -> list[int] | None:
        """Welches Vorstellen das Zurückstellen aufhebt."""
        for luecke in reversed(self.spruenge):
            if abs(luecke[1] - luecke[0] - um) <= max(um / 100, 1):
                return luecke
        for luecke in self.luecken:
            # Bis in die Lücke: So weit hätte die Uhr nicht vorgestellt werden dürfen
            if luecke[0] <= self.zeit - um < luecke[1]:
                return luecke
        for luecke in [x for x in self.luecken if x[0] < x[1]][-1:]:
            # Am selben Tag gehört es auch dann zusammen, wenn es nur ein Teil ist
            if luecke[1] - luecke[0] >= um and self.zeit - luecke[1] < TAG:
                return luecke
        return None

    def _kuerzen(self, luecke: list[int], um: int) -> None:
        self.spruenge = [s for s in self.spruenge if s is not luecke]
        ab = luecke[1]
        self.zeit -= um
        for paar in (self.laufend, *self.ausfaelle, *self.pausen, *self.luecken):
            paar[:] = [z - um if z >= ab else z for z in paar]
        self.fristen = {n: z - um if z >= ab else z for n, z in self.fristen.items()}
        self.weg_seit -= um if self.weg_seit >= ab else 0
        self.switch_seit -= um if self.switch_seit >= ab else 0
        if self.haelt is not None and self.haelt >= ab:
            self.haelt -= um

    def _abschliessen(self) -> None:
        if len(self.laufend) == 2:
            if self.rot:
                self.laufend[1] = self.zeit
            if self.laufend[0] < self.laufend[1]:
                self.ausfaelle.append(self.laufend)
        self.laufend = []
        self.rot = False

    def pruefen(self) -> str:
        """Den Augenblick auswerten; zurück kommt, was die Ampel zeigen muss."""
        self.geprueft = self.uhr
        if self.weg["switch"]:
            self.switch_rot = self.zeit >= self.switch_seit + MELDEZEIT
        doch_nicht = False
        if self.rot and self.fristen and self.weg["switch"]:
            # Ging die Uhr nur vor, war es doch noch kein Ausfall
            if self.zeit < max(self.fristen.values()) + MELDEZEIT:
                self.haelt = self.zeit
                doch_nicht = True
        folge = self.weg["switch"] and (self.switch_rot or doch_nicht or not self.rot)
        pause = not self.an or (folge and self.weg["ap"])
        if pause and not self.pausiert:
            self.pausen.append([self.zeit, self.zeit])
        elif self.pausiert:
            self.pausen[-1][1] = self.zeit
        self.pausiert = pause
        if pause or not self.weg["ap"]:
            self._abschliessen()
            return "pause" if pause else "ok"
        self.laufend = self.laufend or [self.zeit]
        war_rot = self.rot
        self.rot = self.zeit >= max(self.fristen.values()) + MELDEZEIT
        if self.rot or war_rot:
            self.laufend[1:] = [self.zeit]
        if not self.rot and self.laufend[-1] == self.laufend[0]:
            del self.laufend[1:]
        return "ausfall" if self.rot else "gestoert"

    def ergebnis(self) -> tuple[list[int], int, float | None]:
        """Dauer der Ausfälle, überwachte Sekunden und welcher Anteil ohne Ausfall."""
        # Fiel er ganz in eine Lücke, die es doch nie gab, gab es ihn auch nicht
        vorbei = [a for a in self.ausfaelle if a[0] < a[1]]
        rot = [*vorbei, *([self.laufend] if len(self.laufend) == 2 else [])]
        ohne = laenge([*self.luecken, *self.pausen])
        ueberwacht = self.zeit - ohne
        davon_rot = laenge([*self.luecken, *self.pausen, *rot]) - ohne
        quote = 1 - davon_rot / ueberwacht if ueberwacht else None
        return [bis - von for von, bis in rot], ueberwacht, quote


def wie_weit(zufall: random.Random, m: Modell) -> int:
    """Um so viel wird die Uhr verstellt. Jedes dritte Mal stimmt sie danach wieder.

    Oder wenigstens zum Teil, oder ungefähr, denn von Hand trifft man es nicht genau.
    """
    um = zufall.choice([1, 5, 60, 290, 300, 600, 900, 3600, 3 * TAG, 300 * TAG])
    wohin = zufall.choice(["vor", "zurück", "wieder richtig"])
    if wohin == "zurück":
        return -um
    if wohin == "wieder richtig" and m.zurueck:
        alles = sum(weit for _, weit in m.zurueck)
        letztes = m.zurueck[-1][1]
        return zufall.choice(
            [letztes, letztes, alles, alles + alles // 200, -(-alles // 3)]
        )
    if wohin == "wieder richtig" and m.luecken:
        von, bis = m.luecken[-1]
        return von - bis
    return min(um, 20 * TAG)  # sonst fällt Älteres als veraltet weg


@pytest.mark.parametrize("saat", range(60))
async def test_zufall_uhr(hass, freezer, saat) -> None:
    zufall = random.Random(saat)
    freezer.move_to("2030-01-01 20:00:00+00:00")
    entry = await einrichten(hass)
    for name in ("switch", "ap"):
        await setzen(hass, f"sensor.{name}", "1")
    await profil(hass, entry, ["sensor.switch"], name="Netz", modus="manuell")
    abhaengig = {"haengt_ab_von": [key(entry, "switch")], "modus": "manuell"}
    await profil(hass, entry, ["sensor.ap"], name="WLAN", **abhaengig)
    m = Modell()
    for schritt in range(80):
        tat = zufall.random()
        if tat < 0.6:
            sekunden = zufall.randrange(10)  # irgendwo zwischen zwei Takten
        else:
            sekunden = zufall.choice([13, 100, 290, 300, 900, 3600])
        m.vergehen(sekunden)
        freezer.tick(sekunden)
        if tat < 0.28:
            name = zufall.choice(["ap", "ap", "switch"])
            m.wechseln(name)
            await setzen(hass, f"sensor.{name}", "unavailable" if m.weg[name] else "1")
        elif tat < 0.34 and (m.an or not m.weg["ap"] or not m.zweimal):
            m.schalten()
            await schalten(hass, "wlan", "on" if m.an else "off")
        elif tat < 0.4:
            await neu_laden(hass, entry)
        elif tat < 0.6:
            um = wie_weit(zufall, m)
            if um < 0:
                m.zurueckstellen(-um)
            else:
                m.vorstellen(um)
            stellen(freezer, entry, seconds=um)
        await takt(hass, freezer, entry)
        assert ampel(hass, "ap").state == m.pruefen(), (saat, schritt)
        if any(bis - von > TAG for von, bis in m.luecken):
            continue  # So lange liegt alles Frühere außerhalb der 30 Tage
        dauern, ueberwacht, quote = m.ergebnis()
        bericht = entry.runtime_data.verlauf.bericht()
        achse = bericht["zeitachse"]["ampeln"]["sensor.ampel_ap"]
        listen = [a["ausfaelle"] for a in bericht["ampeln"] if a["name"] == "ap"]
        ist = [z["dauer"] for liste in listen for z in reversed(liste)]
        assert ist == dauern[-20:], (saat, schritt)
        assert sum(achse["tage"].values()) == sum(dauern), (saat, schritt)
        assert achse["ueberwacht"] == ueberwacht, (saat, schritt)
        assert achse["quote"] == (quote if quote is None else pytest.approx(quote))


# --- Nach einem Neustart geht sie falsch ----------------------------------------------


def wie_falsch(zufall: random.Random, aus: int) -> tuple[int, int]:
    """Um wie viel, und wie lange nach dem Start sie gestellt wird."""
    bald = [20, 100, 240, 720, 3000]
    return zufall.choice(
        [
            (0, 0),
            (-aus, zufall.choice(bald)),  # sie lief beim alten Stand weiter
            (-aus - zufall.choice([600, 3 * 3600]), zufall.choice([*bald, 18000])),
            (-300 * TAG, zufall.choice([*bald, 18000])),
            (3600, zufall.choice([*bald, 18000])),
            (365 * TAG, zufall.choice([*bald, 18000])),
        ]
    )


def neustarts(saat: int) -> list[tuple[int, str, int, int]]:
    """Was wann passiert, in Sekunden seit dem Einrichten."""
    abstaende = [25, 70, 180, 480, 2700, 18000]
    zufall = random.Random(saat)
    zeit, weg, erg = 0, False, []
    for lauf in range(3):
        gestellt = um = 0
        if lauf:
            aus = zufall.choice([60, 600, 3600, 8 * 3600])
            um, gestellt = wie_falsch(zufall, aus)
            erg.append((zeit, "neustart", aus, um))
            zeit += aus
            erg += [(zeit + 120, "bereit", 0, 0), (zeit + gestellt, "stellen", 0, 0)]
        lang = gestellt + zufall.choice([600, 1500, 5400, 24000])
        wann, weg_seit = zufall.randrange(1, 200), 0
        while wann < lang:
            was = zufall.choice(["weg", "da", "weg", "da", "aus", "an", "laden"])
            # Ging sie vor, gibt es Uhrzeiten zweimal. Von welcher an das Gerät fehlt,
            # ist nicht bekannt, wenn das Profil erst danach eingeschaltet wird
            if not (weg and was == "an" and um > 0 and weg_seit <= gestellt):
                erg.append((zeit + wann, was, 0, 0))
            if was in ("weg", "da"):
                weg_seit = weg_seit if weg else wann
                weg = was == "weg"
            wann += zufall.choice(abstaende) + zufall.randrange(30)
        zeit += lang
        erg.append((zeit, "stand", 0, 0))
    return sorted(erg, key=lambda x: x[0])


@pytest.mark.parametrize("saat", range(25))
async def test_neustart_zufall(hass, freezer, hass_storage, monkeypatch, saat) -> None:
    """Sobald sie wieder stimmt, ist alles so, als hätte sie immer gestimmt.

    Deshalb läuft alles zweimal, zuerst mit einer richtigen Uhr.
    """
    waechter = "custom_components.ausfallwaechter.waechter"
    monkeypatch.setattr(f"{waechter}.async_call_later", lambda *_: lambda: None)
    staende: list[list] = [[], []]
    for falsch, stand in enumerate(staende):
        freezer.move_to("2030-06-01 10:00:00+00:00")
        hass.data.pop(LAUF, None)
        entry = await einrichten(hass)
        await setzen(hass, "sensor.x", "1")
        await profil(hass, entry, ["sensor.x"], modus="manuell")
        zeit = fehler = 0
        for wann, was, aus, um in neustarts(saat):
            while zeit < wann:
                schritt = min(wann - zeit, 30 if wann - zeit < 3600 else 600)
                zeit += schritt
                await takt(hass, freezer, entry, seconds=schritt)
            if was == "neustart":
                fehler = um * falsch
                zeit += aus
                wert = hass.states.get("sensor.x").state

                def dunkel(sekunden=aus + fehler) -> None:
                    hass.states.async_remove("sensor.x")
                    freezer.tick(sekunden)

                await neustart(hass, entry, hass_storage, aus=dunkel)
                await setzen(hass, "sensor.x", wert)
                await gestartet(hass)
            elif was == "stellen":
                stellen(freezer, entry, seconds=-fehler)
                fehler = 0
                await takt(hass, freezer, entry)
            elif was == "laden":
                await neu_laden(hass, entry)
            elif was in ("an", "aus"):
                await schalten(hass, "profil_a", "on" if was == "an" else "off")
            elif was in ("weg", "da"):
                await setzen(hass, "sensor.x", "unavailable" if was == "weg" else "1")
            elif was == "stand":
                bericht = entry.runtime_data.verlauf.bericht()
                (achse,) = bericht["zeitachse"]["ampeln"].values()
                zeilen = [z for a in bericht["ampeln"] for z in a["ausfaelle"]]
                for zeile in zeilen:
                    zeile.pop("seit", None)
                stand.append((zeit, ampel(hass, "x").state, zeilen, achse))
        await hass.config_entries.async_remove(entry.entry_id)
    richtig, falsch = staende
    assert falsch == richtig
