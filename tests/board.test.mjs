/** Speichern, Fehler und Abfragen am Board, ohne Browser. Start: node --test tests/board.test.mjs */
import assert from "node:assert/strict";
import { copyFile, mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { pathToFileURL } from "node:url";

// --- So viel Browser, wie das Board braucht ------------------------------------------

class Schatten {
  innerHTML = "";
  activeElement = null;
  addEventListener() {}
  querySelector(wahl) {
    return this.innerHTML.includes(`class="${wahl.slice(1)}"`) ? {} : null;
  }
  querySelectorAll() {
    return [];
  }
}

const klassen = {};
globalThis.window = globalThis;
globalThis.document = { documentElement: { lang: "de" } };
globalThis.customElements = { get: () => undefined, define: (name, klasse) => (klassen[name] = klasse) };
globalThis.HTMLElement = class {
  attachShadow() {
    return (this.shadowRoot = new Schatten());
  }
  setAttribute() {}
  toggleAttribute() {}
};
// Ältere Node-Fassungen erkennen Module nur an der Endung .mjs
const ordner = await mkdtemp(join(tmpdir(), "ausfallwaechter-"));
const kopie = join(ordner, "board.mjs");
await copyFile(new URL("../custom_components/ausfallwaechter/www/ausfallwaechter-board.js", import.meta.url), kopie);
await import(pathToFileURL(kopie));
await rm(ordner, { recursive: true });

const HINWEIS = "Das hat nicht geklappt";
const SCHALTER = "switch.ampel_profil_a";
const AMPEL = "sensor.ampel_x";

const zustand = (entity_id, state, attributes, last_updated = "1") => ({ entity_id, state, attributes, last_updated });

function hass(gesamt = "1") {
  return {
    language: "de",
    user: { is_admin: true },
    entities: {
      [SCHALTER]: { platform: "ausfallwaechter", device_id: "a" },
      [AMPEL]: { platform: "ausfallwaechter", device_id: "a" },
      "sensor.ampel_gesamt": { platform: "ausfallwaechter", translation_key: "gesamt" },
    },
    states: {
      [SCHALTER]: zustand(SCHALTER, "on", { betrieb: "manuell", modus: "manuell", meldezeit: 300, stillstand: 30 }),
      [AMPEL]: zustand(AMPEL, "ausfall", { farbe: "rot", ziel: ["sensor.x"], meldung: "X ist offline", profil: "Profil A" }),
      "sensor.ampel_gesamt": zustand("sensor.ampel_gesamt", "ausfall", {}, gesamt),
    },
  };
}

const ZEITEN = {
  verlauf: [],
  nachfragen: [{ entity_id: AMPEL, name: "X", von: "2030-12-27T16:00:00Z", bis: "2030-12-28T08:00:00Z" }],
  ohne_profil: [{ domain: "shelly", name: "Shelly", geraete: 4, ausgeblendet: false }],
  neue_geraete: [{ geraet: "neu", name: "Neu", integration: "Shelly", profil: "Profil A" }],
};

/** Jeder Aufruf bleibt offen, bis der Test ihn mit ok() oder fehler() beendet. */
function leitung() {
  const aufrufe = [];
  const rufen = (...angaben) =>
    new Promise((ok, nein) => {
      aufrufe.push({ angaben, ok, fehler: () => nein(new Error("Verbindung verloren")) });
    });
  return { aufrufe, rufen };
}

const gleich = () => new Promise((weiter) => setTimeout(weiter));

function brett(t) {
  const ws = leitung();
  const dienste = leitung();
  const setzen = (stand) => (board.hass = { ...stand, callWS: ws.rufen, callService: dienste.rufen });
  const board = new klassen["ausfallwaechter-board"]();
  board._gruppen = "profil"; // nur dort gibt es die Zeiten zu verstellen
  setzen(hass());
  board.connectedCallback();
  t.after(() => board.disconnectedCallback());
  return { board, setzen, abfragen: ws.aufrufe, dienste: dienste.aufrufe, html: () => board.shadowRoot.innerHTML };
}

async function geladen(t) {
  const b = brett(t);
  b.abfragen[0].ok(ZEITEN);
  await gleich();
  b.abfragen.length = 0;
  t.mock.method(console, "error", () => {});
  return b;
}

// --- Speichern -------------------------------------------------------------------------

test("Misslingt das Speichern, bleibt der Entwurf für den nächsten Versuch", async (t) => {
  const { board, dienste, html } = await geladen(t);
  board._aktion({ aktion: "stellen", ziel: SCHALTER, wahl: "stillstand:1" });
  for (const klappt of [false, true]) {
    const fertig = board._aktion({ aktion: "zeiten", ziel: SCHALTER, wahl: "" });
    const [bereich, name, daten, ziel] = dienste.at(-1).angaben;
    assert.deepEqual([bereich, name, daten, ziel], ["ausfallwaechter", "zeiten", { stillstand: { seconds: 60 } }, { entity_id: SCHALTER }]);
    assert.ok(!html().includes(HINWEIS)); // der neue Versuch läuft noch
    if (klappt) dienste.at(-1).ok();
    else dienste.at(-1).fehler();
    await fertig;
    assert.deepEqual(board._entwurf, klappt ? {} : { [SCHALTER]: { stillstand: 60 } });
    assert.equal(html().includes(HINWEIS), !klappt);
    assert.equal(html().includes("Speichern"), !klappt);
  }
  assert.equal(dienste.length, 2);
});

test("Was während des Speicherns verstellt wird, geht nicht verloren", async (t) => {
  const { board, dienste } = await geladen(t);
  board._aktion({ aktion: "stellen", ziel: SCHALTER, wahl: "stillstand:1" });
  board._aktion({ aktion: "stellen", ziel: SCHALTER, wahl: "meldezeit:1" });
  const fertig = board._aktion({ aktion: "zeiten", ziel: SCHALTER, wahl: "" });
  board._aktion({ aktion: "stellen", ziel: SCHALTER, wahl: "stillstand:1" });
  dienste[0].ok();
  await fertig;
  assert.deepEqual(board._entwurf, { [SCHALTER]: { stillstand: 120 } });
});

for (const [aktion, ziel, wahl] of [
  ["nacht", AMPEL, "ja"],
  ["ausblenden", "shelly", "ja"],
  ["geraet", "neu", "nein"],
]) {
  test(`Fehler bei „${aktion}“ steht am Knopf, danach wird neu abgefragt`, async (t) => {
    const { board, abfragen, dienste, html } = await geladen(t);
    board._aktion({ aktion, ziel, wahl });
    const aufruf = aktion === "nacht" ? dienste.shift() : abfragen.shift();
    aufruf.fehler();
    await gleich();
    assert.ok(html().includes(HINWEIS));
    assert.deepEqual(abfragen.map((a) => a.angaben[0].type), ["ausfallwaechter/board"]);
    abfragen[0].ok({ ...ZEITEN, nachfragen: [], ohne_profil: [], neue_geraete: [] });
    await gleich();
    // Der Eintrag ist weg, sein Hinweis auch und kommt mit ihm nicht wieder
    assert.ok(!html().includes(HINWEIS));
    assert.equal(board._misslungen.size, 0);
  });
}

test("Nach einem Fehler ist die Rückfrage noch offen", async (t) => {
  const { board, dienste, html } = await geladen(t);
  board._aktion({ aktion: "fragen", ziel: AMPEL, wahl: "bekannt" });
  const fertig = board._aktion({ aktion: "bestaetigen", ziel: AMPEL, wahl: "0" });
  assert.ok(!html().includes("8 Stunden"));
  dienste[0].fehler();
  await fertig;
  assert.ok(html().includes("8 Stunden"));
  assert.ok(html().includes(HINWEIS));
  board._aktion({ aktion: "fragen", ziel: AMPEL, wahl: "bekannt" });
  assert.ok(!html().includes(HINWEIS));
});

// --- Abfragen ----------------------------------------------------------------------------

test("Beim Öffnen wird nur einmal gefragt", async (t) => {
  const { abfragen } = brett(t);
  abfragen[0].ok(ZEITEN);
  await gleich();
  assert.equal(abfragen.length, 1);
});

for (const erste of ["ok", "fehler"]) {
  test(`Änderungen während einer Abfrage holt genau eine weitere nach (erste: ${erste})`, async (t) => {
    const { board, setzen, abfragen } = brett(t);
    for (const n of ["2", "3", "4"]) setzen(hass(n));
    board._holen();
    await gleich();
    assert.equal(abfragen.length, 1); // nie zwei zugleich
    abfragen[0][erste]({ ...ZEITEN, stand: "alt" });
    await gleich();
    assert.equal(abfragen.length, 2);
    abfragen[1].ok({ ...ZEITEN, stand: "neu" });
    await gleich();
    assert.equal(abfragen.length, 2);
    assert.equal(board._zeiten.stand, "neu");
    assert.equal(board._fehler, false);
  });
}

test("Fehler führen zu keiner Endlosschleife, die nächste Änderung fragt wieder", async (t) => {
  const { board, setzen, abfragen } = brett(t);
  setzen(hass("2"));
  for (const n of [0, 1]) {
    abfragen[n].fehler();
    await gleich();
  }
  assert.equal(abfragen.length, 2);
  assert.equal(board._fehler, true);
  setzen(hass("3"));
  assert.equal(abfragen.length, 3);
});

test("Ein getrenntes Board fragt nicht weiter, beim Einhängen holt es alles nach", async (t) => {
  const { board, setzen, abfragen } = brett(t);
  setzen(hass("2"));
  board.disconnectedCallback();
  abfragen[0].ok(ZEITEN);
  await gleich();
  setzen(hass("3"));
  assert.equal(abfragen.length, 1);
  board.connectedCallback();
  assert.equal(abfragen.length, 2);
  abfragen[1].ok(ZEITEN);
  await gleich();
  assert.equal(abfragen.length, 2);
});

test("Getrennt und wieder eingehängt, bevor die Antwort da ist", async (t) => {
  const { board, setzen, abfragen } = brett(t);
  board.disconnectedCallback();
  setzen(hass("2"));
  board.connectedCallback();
  assert.equal(abfragen.length, 1);
  abfragen[0].ok(ZEITEN);
  await gleich();
  assert.equal(abfragen.length, 2);
});

test("Eine laufende Messung fragt nicht schneller, als die Antworten kommen", async (t) => {
  let takt;
  t.mock.method(globalThis, "setInterval", (rueckruf) => void (takt = rueckruf));
  const { abfragen } = brett(t);
  abfragen[0].ok({ ...ZEITEN, laufend: { integrationen: [] } });
  await gleich();
  for (const _ of [1, 2, 3]) takt(); // so lange lässt die zweite Antwort auf sich warten
  assert.equal(abfragen.length, 2);
  abfragen[1].ok({ ...ZEITEN, laufend: { integrationen: [] } });
  await gleich();
  assert.equal(abfragen.length, 2);
  takt();
  assert.equal(abfragen.length, 3);
});

// --- Ausfälle und Zeitachse ---------------------------------------------------------------

/** Zeichnet einen Bericht vom 31.01.2030 um 1 Uhr; gezeigt wird ab dem 02.01. um Mitternacht. */
function verlauf(t, ansicht, ampeln, achse) {
  const { board, setzen, html } = brett(t);
  const h = hass();
  for (const id of Object.keys(achse)) h.states[id] = { ...h.states[AMPEL], entity_id: id };
  board._ansicht = ansicht;
  board._zeiten = { ...ZEITEN, ausfaelle: { seit: "2030-01-01T23:00:00+00:00", ampeln, zeitachse: { heute: "2030-01-31", ampeln: achse } } };
  setzen({ ...h, locale: { language: "de", time_zone: "server", time_format: "24" }, config: { time_zone: "Europe/Berlin" } });
  return html();
}

const zeilen = (html) => [...html.matchAll(/class="zeile-text"><span class="text">(.*?)<\/span><span class="stand">(.*?)<\/span>/g)].map((m) => m.slice(1).map((x) => x.replace(/<[^>]*>/g, " ").trim()));

test("Ein Ausfall über den Rand der 30 Tage zeigt überall dieselbe Dauer", (t) => {
  const html = verlauf(t, "ausfaelle", [
    { name: "X", integration: null, anzahl: 1, dauer: 3600, laeuft: false, ausfaelle: [
      { von: "2030-01-01T23:00:00+00:00", bis: "2030-01-02T00:00:00+00:00", beginn: "2030-01-01T22:00:00+00:00", grund: "offline", dauer: 3600 },
    ] },
  ], {});
  assert.match(html, /1 Ausfall · zusammen 1 h</);
  // Wann er wirklich begann, steht getrennt darunter
  assert.deepEqual(zeilen(html), [["02.01., 00:00 begann schon am 01.01., 23:00", "1 h"]]);
});

test("Ein laufender Ausfall bleibt „läuft noch“, auch wenn er eben erst begann", (t) => {
  const html = verlauf(t, "ausfaelle", [
    { name: "X", integration: null, anzahl: 1, dauer: 0, laeuft: true, ausfaelle: [{ von: "2030-01-31T00:00:00+00:00", bis: null, grund: "offline", dauer: 0 }] },
  ], {});
  assert.match(html, /1 Ausfall · zusammen 0 min · läuft noch/);
  assert.deepEqual(zeilen(html), [["31.01., 01:00", "läuft noch"]]);
});

test("Null Sekunden sind keine Minute, und Unbekanntes ist keine Dauer", async (t) => {
  const { board } = await geladen(t);
  assert.deepEqual([0, 20, 89, 5400, 7200].map((x) => board._zeitspanne(x)), ["0 min", "1 min", "1 min", "1 h 30 min", "2 h"]);
  for (const x of [undefined, null, NaN, -3000]) assert.equal(board._zeitspanne(x), "–");
});

test("Tage ohne Überwachung sind grau und nicht grün", (t) => {
  const html = verlauf(t, "zeitachse", [], {
    [AMPEL]: { name: "X", lernt: false, tage: { 1: 3600, 5: 43200 }, quote: 0.9375, ohne: [0, 1, 2, 29] },
  });
  const [reihe] = html.match(/<span class="tage".*?<\/span>/);
  // An Tag 1 lief Home Assistant nicht, der Ausfall ging aber über ihn hinweg: Rot ist wichtiger
  const farben = [...reihe.matchAll(/<i( class="ohne")? title="[^"]*">(<u )?/g)].map((m) => (m[2] ? "rot" : m[1] ? "grau" : "grün"));
  assert.deepEqual(farben, Array.from({ length: 30 }, (_, i) => ({ 0: "grau", 1: "rot", 2: "grau", 5: "rot", 29: "grau" })[i] ?? "grün"));
  assert.match(html, /93,7\s%/);
  assert.match(html, /Anteil der überwachten Zeit ohne Ausfall/);
  assert.match(html, /Nicht überwacht/);
});

test("Ohne überwachte Zeit steht statt der Quote ein Strich", (t) => {
  const ohne = Array.from({ length: 30 }, (_, i) => i);
  const html = verlauf(t, "zeitachse", [], {
    [AMPEL]: { name: "Alt", lernt: false, tage: { 3: 600 }, quote: null, ohne },
    "sensor.ampel_y": { name: "Schlimm", lernt: false, tage: { 4: 600 }, quote: 0.5, ohne: [] },
    "sensor.ampel_z": { name: "Aus", lernt: false, tage: {}, quote: null, ohne },
  });
  const quoten = [...html.matchAll(/class="oben"><span class="text">(.*?)<\/span>\s*<span class="stand">(.*?)<\/span>/g)].map((m) => [m[1], m[2].replace(/\s/g, " ")]);
  assert.deepEqual(quoten, [["Schlimm", "50 %"], ["Alt", "–"], ["Aus", "–"]]);
});

// --- Welche Ampeln da sind ---------------------------------------------------------------

test("Zustandstausch ohne Registry-Änderung übernimmt die neue Ampel", async (t) => {
  const { board, setzen } = await geladen(t);
  const h = hass();
  const neu = "sensor.ampel_y";
  h.entities[neu] = { ...h.entities[AMPEL] };
  setzen(h);
  const states = { ...h.states };
  delete states[AMPEL];
  states[neu] = zustand(neu, "ausfall", {
    farbe: "rot", ziel: ["sensor.y"], meldung: "Y ist offline", profil: "Profil A"
  });
  setzen({ ...h, states });
  assert.deepEqual(board._ampeln().map(s => s.entity_id), [neu]);
});

test("Ampeln getauscht und zugleich dunkel geworden", async (t) => {
  // So kommt es an, wenn das Board eine Weile nicht zu sehen war
  const { setzen, html } = await geladen(t);
  const h = hass();
  const { [AMPEL]: weg, ...states } = h.states;
  h.entities["sensor.ampel_y"] = { ...h.entities[AMPEL] };
  setzen(h);
  states["sensor.ampel_y"] = zustand("sensor.ampel_y", "ausfall", { ...weg.attributes, meldung: "Y ist offline" });
  setzen({ ...h, states, themes: { darkMode: true } });
  assert.ok(html().includes("Y ist offline"));
  assert.ok(!html().includes("X ist offline"));
  assert.ok(html().includes("Profil A")); // auch der Name am Schalter kommt von der neuen
});

test("Ein fehlender Zustand hält die Anzeige nicht auf", async (t) => {
  const { board, html } = await geladen(t);
  board._ids.unshift("sensor.ampel_weg");
  board._hass.entities["sensor.ampel_weg"] = { platform: "ausfallwaechter", device_id: "a" };
  board._zeichnen();
  assert.ok(html().includes("X ist offline"));
});

// --- Schalter eines Profils --------------------------------------------------------------

test("Fehlgeschlagener Profilschalter zeigt Hinweis", async (t) => {
  const { board, dienste, html } = await geladen(t);
  const schalter = { dataset: { schalter: SCHALTER } };
  const e = { preventDefault() {}, target: {
    closest: (s) => s === "[data-schalter]" ? schalter : null
  }};
  const klick = board._klick(e);
  dienste.at(-1).fehler();
  await klick;
  await gleich();
  assert.ok(html().includes(HINWEIS));
});

function druecken(board) {
  const schalter = { dataset: { schalter: SCHALTER } };
  board._klick({ preventDefault() {}, target: { closest: (s) => (s === "[data-schalter]" ? schalter : null) } });
}

test("Der zweite Versuch dreht den ersten nicht zurück", async (t) => {
  const { board, dienste, html } = await geladen(t);
  for (const klappt of [false, true]) {
    druecken(board);
    assert.ok(!html().includes(HINWEIS)); // der neue Versuch läuft noch
    if (klappt) dienste.at(-1).ok();
    else dienste.at(-1).fehler();
    await gleich();
    assert.equal(html().includes(HINWEIS), !klappt);
    assert.match(html(), /data-schalter="[^"]+" aria-pressed="true"/); // es gilt, was Home Assistant meldet
  }
  // Je Druck genau ein Aufruf, und beide wollen dasselbe
  assert.deepEqual(dienste.map((d) => d.angaben), Array(2).fill(["switch", "turn_off", { entity_id: SCHALTER }]));
});

test("Ging nur die Antwort verloren, verschwindet der Hinweis mit dem neuen Zustand", async (t) => {
  const { board, setzen, dienste, html } = await geladen(t);
  druecken(board);
  dienste[0].fehler();
  await gleich();
  assert.match(html(), /class="misslungen" role="alert"/);
  const h = hass();
  h.states[SCHALTER] = { ...h.states[SCHALTER], state: "off" };
  setzen(h);
  assert.ok(!html().includes(HINWEIS));
  assert.equal(board._misslungen.size, 0);
  druecken(board);
  assert.equal(dienste.at(-1).angaben[1], "turn_on");
});
