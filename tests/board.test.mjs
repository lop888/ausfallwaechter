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
globalThis.document = Object.assign(new EventTarget(), { documentElement: { lang: "de" }, hidden: false });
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

function brett(t, anfangs = hass()) {
  const ws = leitung();
  const dienste = leitung();
  const setzen = (stand) => (board.hass = { ...stand, callWS: ws.rufen, callService: dienste.rufen });
  const board = new klassen["ausfallwaechter-board"]();
  board._gruppen = "profil"; // nur dort gibt es die Zeiten zu verstellen
  setzen(anfangs);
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

// --- Was sich mit der Zeit ändert --------------------------------------------------------

/** Ein geladenes Board, dessen Uhr nur der Test weiterstellt; sein Takt kommt alle 5 Sekunden. */
async function mitUhr(t, { ansicht = "zeitachse", jetzt = "2030-01-31T12:00:00Z", zone = "Europe/Berlin" } = {}) {
  let uhr = Date.parse(jetzt);
  const takte = new Set();
  t.mock.method(Date, "now", () => uhr);
  t.mock.method(globalThis, "setInterval", (rueckruf, abstand) => {
    assert.equal(abstand, 5000);
    takte.add(rueckruf);
    return rueckruf;
  });
  t.mock.method(globalThis, "clearInterval", (rueckruf) => takte.delete(rueckruf));
  t.after(() => (document.hidden = false));
  const b = brett(t, { ...hass(), config: { time_zone: zone } });
  b.board._ansicht = ansicht;
  /** Beantwortet jede Abfrage sofort, außer es heißt „offen“ oder „fehler“. */
  const antworten = async (wie = "ok") => {
    while (wie !== "offen" && b.abfragen.some((a) => !a.fertig)) {
      const a = b.abfragen.find((x) => !x.fertig);
      a.fertig = true;
      a[wie](ZEITEN);
      await gleich();
    }
  };
  const weiter = async (sekunden, wie) => {
    for (let s = 0; s < sekunden; s += 5) {
      uhr += 5000;
      for (const takt of takte) takt();
      await antworten(wie);
    }
  };
  const zeigen = (hidden) => {
    document.hidden = hidden;
    document.dispatchEvent(new Event("visibilitychange"));
  };
  const reiter = (ziel) => b.board._klick({ target: { closest: (s) => (s === "[data-reiter]" ? { dataset: { reiter: ziel } } : null) } });
  await antworten();
  b.abfragen.length = 0;
  return { ...b, takte, antworten, weiter, zeigen, reiter, stellen: (ms) => (uhr += ms) };
}

for (const ansicht of ["alles", "zeitachse", "ausfaelle"]) {
  test(`„${ansicht}“ fragt einmal pro Minute nach, auch wenn sich keine Ampel ändert`, async (t) => {
    const { abfragen, weiter } = await mitUhr(t, { ansicht });
    await weiter(55);
    assert.equal(abfragen.length, 0);
    await weiter(5);
    assert.equal(abfragen.length, 1);
    await weiter(600);
    assert.equal(abfragen.length, 11);
  });
}

for (const ansicht of ["ampeln", "gruppen", "raster", "offen", "ladezeiten", "status", "ring", "leiste", "kachel"]) {
  test(`„${ansicht}“ hängt nicht von der Uhr ab und fragt nicht nach`, async (t) => {
    const { abfragen, weiter, zeigen } = await mitUhr(t, { ansicht });
    await weiter(3600);
    zeigen(true);
    zeigen(false);
    assert.equal(abfragen.length, 0);
  });
}

test("Der neue Tag beginnt mit dem von Home Assistant und wird sofort geholt", async (t) => {
  // In Tokio ist es 23:59:40, hier irgendetwas anderes
  const { abfragen, weiter } = await mitUhr(t, { zone: "Asia/Tokyo", jetzt: "2030-01-31T14:59:40Z" });
  await weiter(15);
  assert.equal(abfragen.length, 0);
  await weiter(5);
  assert.equal(abfragen.length, 1);
  // Geht die Uhr des Browsers vor, kommt noch der alte Tag. Dann gilt wieder der Minutentakt
  await weiter(55);
  assert.equal(abfragen.length, 1);
  await weiter(5);
  assert.equal(abfragen.length, 2);
});

test("Kennt der Browser die Zeitzone nicht, bleibt es beim Minutentakt", async (t) => {
  const { abfragen, weiter } = await mitUhr(t, { zone: "Mond/Tycho" });
  await weiter(120);
  assert.equal(abfragen.length, 2);
});

test("Dauert eine Antwort, wird nicht noch einmal gefragt, nach einem Fehler erst in einer Minute", async (t) => {
  const { board, abfragen, weiter, antworten } = await mitUhr(t);
  await weiter(60, "offen");
  await weiter(300, "offen");
  assert.equal(abfragen.length, 1);
  await antworten("fehler");
  assert.equal(board._fehler, true);
  await weiter(55);
  assert.equal(abfragen.length, 1);
  await weiter(5);
  assert.equal(abfragen.length, 2);
  assert.equal(board._fehler, false);
});

test("Wechsel zur Zeitachse und Rückkehr zum Tab holen einmal den neuen Stand", async (t) => {
  const { abfragen, weiter, antworten, zeigen, reiter } = await mitUhr(t, { ansicht: "raster" });
  await weiter(3600);
  reiter("ladezeiten");
  assert.equal(abfragen.length, 0);
  reiter("zeitachse");
  reiter("alles"); // gefragt ist schon
  assert.equal(abfragen.length, 1);
  await antworten();
  zeigen(true);
  await weiter(3600); // sieht gerade niemand
  assert.equal(abfragen.length, 1);
  zeigen(false);
  assert.equal(abfragen.length, 2);
  await antworten();
  await weiter(55);
  assert.equal(abfragen.length, 2);
});

test("Im Editor umgestellt: Die neue Ansicht bekommt ihre Daten, ein neuer Titel fragt nichts ab", async (t) => {
  const { board, abfragen, antworten } = await mitUhr(t, { ansicht: "raster" });
  board.setConfig({ ansicht: "raster" });
  board.setConfig({ ansicht: "zeitachse" });
  assert.equal(abfragen.length, 1);
  await antworten();
  board.setConfig({ ansicht: "zeitachse", titel: "Haus" });
  board.setConfig({ ansicht: "status", titel: "Haus" });
  assert.equal(abfragen.length, 1);
});

test("Ist die Verbindung wieder da, wartet es keine Minute", async (t) => {
  const { board, setzen, abfragen, weiter } = await mitUhr(t);
  const verbunden = (connected) => setzen({ ...board._hass, connected });
  verbunden(false);
  await weiter(10);
  assert.equal(abfragen.length, 0);
  verbunden(true);
  await weiter(5);
  assert.equal(abfragen.length, 1);
  await weiter(55);
  assert.equal(abfragen.length, 1);
});

test("Die neue Antwort steht auch da, und gleich Gebliebenes wird nicht neu aufgebaut", async (t) => {
  const { board, abfragen, html, weiter } = await mitUhr(t, { jetzt: "2030-01-31T22:59:30Z" }); // 23:59:30 Uhr
  const mit = (heute, tage, quote) => ({ ...ZEITEN, ausfaelle: { seit: "2030-01-01T00:00:00+00:00", ampeln: [], zeitachse: { heute, ampeln: { [AMPEL]: { name: "X", lernt: false, tage, quote, ohne: [] } } } } });
  const antwort = async (...stand) => {
    abfragen.at(-1).ok(mit(...stand));
    await gleich();
    return [html().match(/[\d,]+\s%/)[0].replace(/\s/, " "), ...[...html().matchAll(/<i title="([^"]*)">/g)].slice(-2).map((m) => m[1])];
  };
  await weiter(30, "offen");
  assert.deepEqual(await antwort("2030-02-01", { 28: 630, 29: 5 }, 0.49), ["49 %", "31.01.: 11 min", "01.02.: 1 min"]);
  let neu = 0;
  let inhalt = board.shadowRoot.innerHTML;
  Object.defineProperty(board.shadowRoot, "innerHTML", { get: () => inhalt, set: (x) => ((inhalt = x), (neu += 1)) });
  await weiter(60, "offen");
  await antwort("2030-02-01", { 28: 630, 29: 5 }, 0.49);
  assert.equal(neu, 0);
  await weiter(60, "offen");
  assert.deepEqual(await antwort("2030-02-01", { 28: 630, 29: 3570 }, 0.125), ["12,5 %", "31.01.: 11 min", "01.02.: 1 h"]);
  assert.equal(neu, 1);
});

test("Wird die Uhr des Browsers zurückgestellt, geht es trotzdem weiter", async (t) => {
  const { abfragen, weiter, stellen } = await mitUhr(t);
  stellen(-3600000);
  await weiter(5);
  assert.equal(abfragen.length, 1);
  await weiter(55);
  assert.equal(abfragen.length, 1);
  await weiter(5);
  assert.equal(abfragen.length, 2);
});

test("Nach dem Trennen bleibt nichts zurück", async (t) => {
  const zuhoerer = new Set();
  t.mock.method(document, "addEventListener", (name, rueckruf) => zuhoerer.add(rueckruf));
  t.mock.method(document, "removeEventListener", (name, rueckruf) => zuhoerer.delete(rueckruf));
  const { board, abfragen, takte, stellen, zeigen } = await mitUhr(t);
  assert.deepEqual([takte.size, zuhoerer.size], [1, 1]);
  board.disconnectedCallback();
  assert.deepEqual([takte.size, zuhoerer.size], [0, 0]);
  stellen(3600000);
  zeigen(true);
  zeigen(false);
  assert.equal(abfragen.length, 0);
  board.connectedCallback();
  assert.deepEqual([takte.size, zuhoerer.size], [1, 1]);
  assert.equal(abfragen.length, 1);
});

// --- Im Hintergrund ----------------------------------------------------------------------

test("Im Hintergrund löst eine neue Gesamtampel keine Abfrage aus", async (t) => {
  // Wie in der Codeprüfung der 0.6.8
  const b = await geladen(t);
  document.hidden = true;
  try {
    b.setzen(hass("2"));
    assert.equal(b.abfragen.length, 0);
  } finally {
    document.hidden = false;
  }
  document.dispatchEvent(new Event("visibilitychange"));
  assert.equal(b.abfragen.length, 1);
});

for (const ansicht of ["alles", "ampeln", "gruppen", "raster", "zeitachse", "offen", "ausfaelle", "ladezeiten"]) {
  test(`„${ansicht}“ holt bei der Rückkehr genau einmal nach, was sich inzwischen änderte`, async (t) => {
    const { board, abfragen, setzen, weiter, antworten, zeigen } = await mitUhr(t, { ansicht });
    zeigen(true);
    for (const n of ["2", "3", "4"]) {
      setzen({ ...hass(n), config: board._hass.config });
      await weiter(600);
    }
    assert.equal(abfragen.length, 0);
    zeigen(false);
    assert.equal(abfragen.length, 1);
    await antworten();
    await weiter(55);
    assert.equal(abfragen.length, 1);
  });
}

for (const ansicht of ["status", "ring", "leiste", "kachel"]) {
  test(`„${ansicht}“ fragt auch dann nichts ab`, async (t) => {
    const { abfragen, setzen, weiter, zeigen } = await mitUhr(t, { ansicht });
    zeigen(true);
    setzen(hass("2"));
    zeigen(false);
    await weiter(60);
    assert.equal(abfragen.length, 0);
  });
}

for (const wie of ["ok", "fehler"]) {
  test(`Eine laufende Abfrage zieht im Hintergrund keine weitere nach sich (Antwort: ${wie})`, async (t) => {
    const { board, abfragen, setzen, weiter, antworten, zeigen } = await mitUhr(t);
    const neu = (n) => setzen({ ...hass(n), config: board._hass.config });
    await weiter(60, "offen");
    neu("2"); // da ist es noch zu sehen
    zeigen(true);
    neu("3");
    await antworten(wie);
    await weiter(600);
    assert.equal(abfragen.length, 1);
    zeigen(false);
    assert.equal(abfragen.length, 2);
    await antworten();
    assert.equal(abfragen.length, 2);
  });
}

test("Ist es wieder zu sehen, bevor die Antwort da ist, kommt danach genau eine weitere", async (t) => {
  const { board, abfragen, setzen, weiter, antworten, zeigen } = await mitUhr(t);
  await weiter(60, "offen");
  zeigen(true);
  setzen({ ...hass("2"), config: board._hass.config });
  zeigen(false);
  assert.equal(abfragen.length, 1);
  await antworten();
  assert.equal(abfragen.length, 2);
});

test("Im Hintergrund geöffnet, holt es seine Daten mit dem ersten Blick darauf", async (t) => {
  t.after(() => (document.hidden = false));
  document.hidden = true;
  const { abfragen } = brett(t);
  assert.equal(abfragen.length, 0);
  document.hidden = false;
  document.dispatchEvent(new Event("visibilitychange"));
  assert.equal(abfragen.length, 1);
});

test("Steht die Verbindung bei der Rückkehr noch nicht, kommt die Abfrage danach noch einmal", async (t) => {
  const { board, abfragen, setzen, weiter, antworten, zeigen } = await mitUhr(t, { ansicht: "raster" });
  const verbunden = (connected) => setzen({ ...board._hass, connected });
  zeigen(true);
  setzen(hass("2"));
  verbunden(false);
  zeigen(false);
  await antworten("fehler");
  assert.equal(abfragen.length, 1);
  await weiter(600); // ohne Verbindung wäre jeder Versuch vergebens
  assert.equal(abfragen.length, 1);
  verbunden(true);
  await weiter(5);
  assert.equal(abfragen.length, 2);
  assert.equal(board._fehler, false);
  // War nichts misslungen, gibt es in dieser Ansicht auch nichts nachzuholen
  verbunden(false);
  verbunden(true);
  await weiter(600);
  assert.equal(abfragen.length, 2);
});

test("Meldet der Browser die Rückkehr nicht, holt es der nächste Takt nach", async (t) => {
  const { abfragen, setzen, weiter } = await mitUhr(t, { ansicht: "raster" });
  document.hidden = true;
  setzen(hass("2"));
  document.hidden = false;
  assert.equal(abfragen.length, 0);
  await weiter(5);
  assert.equal(abfragen.length, 1);
  await weiter(600);
  assert.equal(abfragen.length, 1);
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

test("Was sich nicht prüfen lässt, kündigt keinen Ausfall an", async (t) => {
  const { setzen, html } = await geladen(t);
  const gelb = (grund, meldung) => {
    const h = hass();
    h.states[AMPEL] = zustand(AMPEL, "gestoert", { ...h.states[AMPEL].attributes, farbe: "gelb", grund, meldung, meldezeit_gelernt: 900 }, grund);
    setzen(h);
    return html();
  };
  assert.match(gelb("offline", "X ist offline"), /Meldung erst nach 15 min/);
  const seite = gelb("fehler", "X lässt sich nicht prüfen, Näheres steht im Log");
  assert.ok(seite.includes("X lässt sich nicht prüfen, Näheres steht im Log"));
  assert.ok(!seite.includes("Meldung erst nach"));
  assert.ok(seite.includes("Weiß ich schon"));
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

test("Scheitert ein Knopf erst, wenn er schon weg ist, bleibt davon nichts übrig", async (t) => {
  const { board, setzen, dienste, html } = await geladen(t);
  const faerben = (farbe) => {
    const h = hass();
    h.states[AMPEL] = { ...h.states[AMPEL], attributes: { ...h.states[AMPEL].attributes, farbe } };
    setzen(h);
  };
  board._aktion({ aktion: "fragen", ziel: AMPEL, wahl: "bekannt" });
  assert.match(html(), /data-aktion="bestaetigen"/);
  const fertig = board._aktion({ aktion: "bestaetigen", ziel: AMPEL, wahl: "0" });
  faerben("gruen");
  dienste[0].fehler();
  await fertig;
  assert.doesNotMatch(html(), /data-aktion="bestaetigen"/);
  faerben("rot"); // der nächste Ausfall
  assert.match(html(), /data-aktion="bestaetigen"/);
  assert.ok(!html().includes(HINWEIS));
});

// --- Rechte ----------------------------------------------------------------------------

for (const admin of [true, false]) {
  test(`„Neu laden“ gibt es ${admin ? "für Administratoren" : "nicht für einfache Benutzer"}`, async (t) => {
    const stand = hass();
    stand.user = { is_admin: admin };
    stand.states[AMPEL].attributes.integration = "Shelly";
    const b = brett(t, stand);
    b.abfragen[0].ok({ ...ZEITEN, neu_laden: true });
    await gleich();
    assert.ok(b.html().includes("Weiß ich schon"));
    assert.equal(b.html().includes("Neu laden"), admin);
  });
}

for (const gesperrt of [false, true]) {
  test(`Zeiten, Lernen und An/Aus sind ${gesperrt ? "gesperrt" : "für alle offen"}`, async (t) => {
    const stand = hass();
    stand.user = { is_admin: false };
    const a = stand.states[AMPEL].attributes;
    Object.assign(a, { profil: "Haus", farbe: "blau", grund: "geplant_offline", nachts_offline: true });
    stand.entities[AMPEL].device_id = "p";
    const schalter = "switch.ampel_haus";
    stand.entities[schalter] = { entity_id: schalter, platform: "ausfallwaechter", device_id: "p" };
    stand.states[schalter] = { entity_id: schalter, state: "on", last_updated: "1", attributes: { modus: "manuell", meldezeit: 300, stillstand: null, betrieb: "manuell" } };
    const b = brett(t, stand);
    b.abfragen[0].ok({ ...ZEITEN, gesperrt, nachfragen: [{ entity_id: AMPEL, name: "Dach", von: "2030-01-01T17:00:00Z", bis: "2030-01-02T07:00:00Z" }] });
    await gleich();
    b.board._gruppen = "profil";
    b.board._zeichnen();
    for (const knopf of ['data-aktion="lernmodus"', 'data-aktion="stellen"', 'data-aktion="nacht"', "data-schalter="]) {
      assert.equal(b.html().includes(knopf), !gesperrt, knopf);
    }
    assert.ok(b.html().includes("5 min")); // zu sehen sind die Zeiten weiterhin
  });
}
