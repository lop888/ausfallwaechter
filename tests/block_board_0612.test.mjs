/**
 * Board 0.6.12 im echten Browser: Verbindung weg, Handybreite, Fokus, fremdes HTML, gleiche Namen.
 * Start: node --test tests/block_board_0612.test.mjs (ohne Playwright wird alles übersprungen)
 */
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { createRequire } from "node:module";
import test from "node:test";

let chromium;
try {
  ({ chromium } = createRequire(import.meta.url)("playwright"));
} catch {
  // dann eben nur die Tests ohne Browser
}
const browser = await chromium?.launch().catch(() => chromium.launch({ channel: "chrome" }).catch(() => undefined));
const BOARD = await readFile(new URL("../custom_components/ausfallwaechter/www/ausfallwaechter-board.js", import.meta.url), "utf8");
const pruefen = (name, ablauf) => test(name, { skip: !browser && "Playwright mit Chromium oder Chrome fehlt" }, ablauf);
test.after(() => browser?.close());

const FARBEN = `--primary-color:#009ac7;--error-color:#db4437;--warning-color:#ffa600;--success-color:#43a047;--info-color:#039be5;
  --card-background-color:#1c1c1c;--primary-text-color:#e1e1e1;--secondary-text-color:#9b9b9b;--secondary-background-color:#282828;--divider-color:rgba(225,225,225,.12)`;

/** Steht in der Seite. ampeln: [Farbe, Meldung, Integration] */
function buehne({ ansicht, design, ampeln, profil }) {
  const states = {}, entities = {};
  ampeln.forEach(([farbe, meldung, integration], i) => {
    const entity_id = `sensor.ampel_${i}`;
    entities[entity_id] = { platform: "ausfallwaechter", device_id: "p" };
    states[entity_id] = { entity_id, state: farbe, last_updated: "1", attributes: { farbe, meldung, integration, ziel: ["sensor.x"], profil, seit: "2030-01-31T10:00:00Z" } };
  });
  const dauer = (name) => ({ name, integration: "Shelly", anzahl: 1, dauer: 300, laeuft: false, ausfaelle: [{ von: "2030-01-31T10:00:00Z", bis: "2030-01-31T10:05:00Z", dauer: 300 }] });
  window.antwort = {
    laufend: null, verlauf: [], namen: {}, neu_laden: true, nachfragen: [], ohne_profil: [],
    neue_geraete: [{ geraet: "neu", name: "Neu", integration: "Shelly", profil }],
    ausfaelle: { seit: "2030-01-01T12:00:00Z", ampeln: [dauer("Temperatur"), dauer("Temperatur")], zeitachse: { heute: "2030-01-31", ampeln: {} } },
  };
  window.stand = {
    connected: true, language: "de", locale: { language: "de" }, entities, states, user: { is_admin: true }, config: { time_zone: "Europe/Berlin" },
    callWS: async () => structuredClone(window.antwort), callService: async () => {},
  };
  window.setzen = (neu) => (window.board.hass = window.stand = { ...window.stand, ...neu });
  window.board = document.createElement("ausfallwaechter-board");
  window.board.setConfig({ ansicht, design });
  window.setzen({});
  document.body.append(window.board);
}

const GRUEN = [["gruen", "Küche", "Shelly"], ["gruen", "Bad", "Shelly"]];
const BUNT = [["rot", "Küche ist offline", "Shelly"], ["gelb", "Bad hängt", "Shelly"], ["gruen", "Flur", "Shelly"], ["blau", "Keller", "ESPHome"], ["grau", "Dach", "ESPHome"]];

async function geoeffnet(t, { ansicht = "alles", design = "standard", ampeln = GRUEN, profil = "Haus", breite = 360 } = {}) {
  const kontext = await browser.newContext({ locale: "de-DE", timezoneId: "Europe/Berlin", viewport: { width: breite, height: 780 }, isMobile: true });
  t.after(() => kontext.close());
  const page = await kontext.newPage();
  await page.route("http://ha.test/**", (route) =>
    route.request().url().endsWith(".js")
      ? route.fulfill({ contentType: "text/javascript", body: BOARD })
      : route.fulfill({
          contentType: "text/html",
          body: `<!doctype html><html lang=de><meta name=viewport content="width=device-width,initial-scale=1"><style>html{${FARBEN}}
            body{margin:8px;font:14px/20px Roboto,Arial,sans-serif}</style><body></body></html>`,
        }),
  );
  await page.goto("http://ha.test/");
  await page.addScriptTag({ type: "module", url: "http://ha.test/board.js" });
  await page.waitForFunction(() => customElements.get("ausfallwaechter-board"));
  await page.evaluate(buehne, { ansicht, design, ampeln, profil });
  await page.waitForFunction(() => window.board._html && !window.board._holt);
  return page;
}

const text = (page) => page.evaluate(() => window.board.shadowRoot.querySelector("ha-card").innerText.replace(/\s+/g, " "));

// --- B1, B2: Verbindung ---------------------------------------------------------------------

for (const ansicht of ["alles", "raster", "status", "ring", "leiste", "kachel"]) {
  pruefen(`test_b1 „${ansicht}“: Ohne Verbindung steht nicht unverändert der alte Stand da`, async (t) => {
    const page = await geoeffnet(t, { ansicht });
    const bild = () => page.evaluate(() => window.board.shadowRoot.innerHTML);
    const vorher = await bild();
    await page.evaluate(() => window.setzen({ connected: false }));
    assert.notEqual(await bild(), vorher, "ohne Verbindung sieht es genauso aus wie mit");
    await page.evaluate(() => window.setzen({ connected: true }));
    await page.waitForFunction(() => !window.board._holt);
    assert.equal(await bild(), vorher);
  });
}

for (const ansicht of ["alles", "gruppen", "raster", "zeitachse", "status", "kachel"]) {
  pruefen(`test_b2 „${ansicht}“: Nach einem Neustart heißt es nicht, es gäbe keine Ampeln`, async (t) => {
    const page = await geoeffnet(t, { ansicht });
    // So stehen sie da, bis der Ausfallwächter geladen ist (tests/test_block_board_0612.py)
    await page.evaluate(() => {
      const weg = Object.entries(window.stand.states).map(([id, s]) => [id, { ...s, state: "unavailable", attributes: { restored: true, friendly_name: "x" } }]);
      window.setzen({ states: Object.fromEntries(weg) });
    });
    assert.doesNotMatch(await text(page), /Noch keine Ampel|ein Profil an/);
  });
}

// --- B3: Fokus --------------------------------------------------------------------------------

pruefen("test_b3 Kommt eine Ampel dazu, bleibt der Fokus am selben Knopf", async (t) => {
  const page = await geoeffnet(t, { ampeln: BUNT });
  const ziel = () => page.evaluate(() => window.board.shadowRoot.activeElement?.dataset.ziel);
  await page.evaluate(() => window.board.shadowRoot.querySelector('[data-aktion="fragen"][data-wahl="bekannt"]').focus());
  assert.equal(await ziel(), "sensor.ampel_0");
  await page.evaluate(() => {
    const neu = window.stand.states["sensor.ampel_2"];
    window.setzen({ states: { ...window.stand.states, "sensor.ampel_2": { ...neu, attributes: { ...neu.attributes, farbe: "rot", meldung: "AAA" } } } });
  });
  assert.equal(await ziel(), "sensor.ampel_0");
});

// --- B4: Fremdes HTML --------------------------------------------------------------------------

for (const ansicht of ["alles", "gruppen", "raster", "zeitachse", "offen", "ausfaelle", "ladezeiten", "status", "ring", "leiste", "kachel"]) {
  pruefen(`test_b4 „${ansicht}“: HTML in den Attributen eines fremden Sensors bleibt Text`, async (t) => {
    const page = await geoeffnet(t, { ansicht });
    await page.evaluate(() => {
      const boese = '"><img src=x onerror="window.ausgefuehrt=1">';
      const attributes = Object.fromEntries(["farbe", "meldung", "integration", "profil", "grund"].map((n) => [n, boese]));
      const fremd = { entity_id: "sensor.mqtt", state: "1", last_updated: "1", attributes: { ...attributes, ziel: [boese] } };
      window.setzen({ states: { ...window.stand.states, "sensor.mqtt": fremd } });
    });
    await page.waitForTimeout(100);
    assert.deepEqual(await page.evaluate(() => [window.ausgefuehrt, window.board.shadowRoot.querySelectorAll("img").length]), [undefined, 0]);
  });
}

// --- B5: Gleiche Namen ---------------------------------------------------------------------------

pruefen("test_b5 Heißen zwei Ampeln gleich, bleibt der aufgeklappte Ausfall offen", async (t) => {
  const page = await geoeffnet(t, { ansicht: "ausfaelle" });
  const offen = () => page.evaluate(() => [...window.board.shadowRoot.querySelectorAll("details")].map((d) => d.open));
  await page.locator("summary").first().click();
  await page.waitForTimeout(50);
  assert.deepEqual(await offen(), [true, false]);
  await page.evaluate(async () => {
    window.antwort.ausfaelle.ampeln[0].dauer = 900;
    await window.board._holen();
  });
  await page.waitForTimeout(50);
  assert.deepEqual(await offen(), [true, false]);
});

// --- B6: Handybreite -------------------------------------------------------------------------------

for (const breite of [320, 360, 390]) {
  for (const [was, angaben] of [
    ["alle fünf Farben", { ampeln: BUNT }],
    ["alle fünf Farben, Glas", { ampeln: BUNT, design: "glas" }],
    ["langer Profilname", { profil: "Wechselrichter, Speicher und Wallbox" }],
    ["langes Wort in der Meldung", { ansicht: "status", ampeln: [["rot", "sensor.wechselrichter_batteriespeicher_temperatur_2", "Solarman"]] }],
    ["langes Wort als Integration", { ansicht: "raster", ampeln: [["rot", "X", "wechselrichter_batteriespeicher_temperatur_dach"]] }],
  ]) {
    pruefen(`test_b6 ${breite} px, ${was}: nichts ragt aus der Karte`, async (t) => {
      const page = await geoeffnet(t, { ansicht: "ampeln", breite, ...angaben });
      const raus = await page.evaluate((breite) => {
        const rand = window.board.getBoundingClientRect().right + 0.5;
        const teile = [...window.board.shadowRoot.querySelectorAll("button, b, span, div")];
        const zuWeit = teile.filter((e) => e.getBoundingClientRect().right > rand).map((e) => e.textContent.trim().slice(0, 40));
        return { zuWeit, rollt: document.documentElement.scrollWidth > breite };
      }, breite);
      assert.deepEqual(raus, { zuWeit: [], rollt: false });
    });
  }
}

// --- B7: Abfrage misslingt oder dauert ----------------------------------------------------------------

pruefen("test_b7 Lässt sich der Verlauf nicht holen, ist die Karte „Ausfälle“ nicht leer", async (t) => {
  const page = await geoeffnet(t, { ansicht: "ausfaelle" });
  await page.evaluate(async () => {
    window.stand.callWS = async () => Promise.reject(new Error("weg"));
    window.board.remove();
    window.board = document.createElement("ausfallwaechter-board");
    window.board.setConfig({ ansicht: "ausfaelle" });
    window.setzen({});
    document.body.append(window.board);
    await new Promise((weiter) => setTimeout(weiter, 50));
  });
  assert.match(await text(page), /nicht erreichbar/);
});

pruefen("test_b7 Solange die Antwort aussteht, behauptet das Board nichts über die Ladezeiten", async (t) => {
  const page = await geoeffnet(t, { ansicht: "ladezeiten" });
  await page.evaluate(() => {
    window.stand.callWS = () => new Promise(() => {});
    window.board.remove();
    window.board = document.createElement("ausfallwaechter-board");
    window.board.setConfig({ ansicht: "ladezeiten" });
    window.setzen({});
    document.body.append(window.board);
  });
  assert.doesNotMatch(await text(page), /nächsten Start/);
});

// --- B8: Kontrast ------------------------------------------------------------------------------------

pruefen("test_b8 Die Zahlen je Farbe sind lesbar (Kontrast mindestens 4,5)", async (t) => {
  const page = await geoeffnet(t, { ansicht: "leiste", ampeln: BUNT });
  const schlecht = await page.evaluate(() => {
    const cv = Object.assign(document.createElement("canvas"), { width: 1, height: 1 }).getContext("2d");
    const hell = (farbe) => {
      cv.fillStyle = farbe;
      cv.fillRect(0, 0, 1, 1);
      const [r, g, b] = [...cv.getImageData(0, 0, 1, 1).data].map((x) => (x / 255 <= 0.04045 ? x / 255 / 12.92 : ((x / 255 + 0.055) / 1.055) ** 2.4));
      return 0.2126 * r + 0.7152 * g + 0.0722 * b + 0.05;
    };
    return [...window.board.shadowRoot.querySelectorAll(".zahlen span")]
      .map((e) => {
        const [a, b] = [hell(getComputedStyle(e).color), hell(getComputedStyle(e).backgroundColor)];
        return [e.className, Math.round((Math.max(a, b) / Math.min(a, b)) * 100) / 100];
      })
      .filter(([, k]) => k < 4.5);
  });
  assert.deepEqual(schlecht, []);
});

// --- Hält heute schon --------------------------------------------------------------------------------

pruefen("Zwei Karten nebeneinander: Was in der einen verstellt ist, lässt die andere in Ruhe", async (t) => {
  const page = await geoeffnet(t, { ampeln: BUNT });
  const zwei = await page.evaluate(async () => {
    const b = document.createElement("ausfallwaechter-board");
    b.setConfig({ ansicht: "alles" });
    b.hass = window.stand;
    document.body.append(b);
    window.board.shadowRoot.querySelector('[data-filter="rot"]').click();
    await new Promise((weiter) => setTimeout(weiter, 50));
    return [window.board, b].map((x) => x.shadowRoot.textContent.includes("Nur diese Farbe"));
  });
  assert.deepEqual(zwei, [true, false]);
});

pruefen("Entfernt und wieder eingehängt: Aufgeklapptes und Verstelltes ist noch da", async (t) => {
  const page = await geoeffnet(t, { ampeln: BUNT });
  const nachher = await page.evaluate(async () => {
    const auf = () => window.board.shadowRoot.querySelector('details[data-key="g:Shelly"]').open;
    window.board.shadowRoot.querySelector('details[data-key="g:Shelly"] > summary').click();
    window.board._entwurf = { "switch.x": { meldezeit: 600 } };
    window.board.remove();
    await new Promise((weiter) => setTimeout(weiter, 30));
    document.body.append(window.board);
    await new Promise((weiter) => setTimeout(weiter, 30));
    return [auf(), window.board._entwurf];
  });
  assert.deepEqual(nachher, [true, { "switch.x": { meldezeit: 600 } }]);
});

pruefen("Mit der Tastatur allein: Kachel öffnen, schließen, Gruppe aufklappen", async (t) => {
  const page = await geoeffnet(t, { ansicht: "gruppen", ampeln: BUNT });
  const auf = () => page.evaluate(() => window.board.shadowRoot.activeElement?.getAttribute("aria-expanded"));
  await page.keyboard.press("Tab");
  assert.equal(await auf(), "false");
  await page.keyboard.press("Enter");
  assert.equal(await auf(), "true");
  await page.keyboard.press("Space");
  assert.equal(await auf(), "false");
});

pruefen("Geht die Uhr des Tablets falsch, zeigt die Zeitachse trotzdem den Tag von Home Assistant", async (t) => {
  const page = await geoeffnet(t, { ansicht: "zeitachse" }); // der Browser lebt heute, die Antwort 2030
  const ende = await page.evaluate(async () => {
    window.antwort.ausfaelle.zeitachse.ampeln = { "sensor.ampel_0": { name: "Küche", lernt: false, tage: { 29: 600 }, quote: 0.5, ohne: [] } };
    await window.board._holen();
    return [...window.board.shadowRoot.querySelectorAll(".achse button .tage i")].at(-1).title;
  });
  assert.equal(ende, "31.01.: 10 min");
});

pruefen("Sprache ohne Übersetzung: alles auf Englisch", async (t) => {
  const page = await geoeffnet(t);
  await page.evaluate(() => window.setzen({ language: "zh-Hans", locale: { language: "zh-Hans" } }));
  assert.match(await text(page), /Everything is fine/);
});
