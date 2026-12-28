/**
 * Die offene Zeitachse in einem echten Browser mit fester Uhr. Start: node --test tests/browser.test.mjs
 *
 * Braucht Playwright mit Chromium oder Chrome. Fehlt es, wird alles übersprungen.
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

/** Steht in der Seite: ein Home Assistant, das nur Zustände und Antworten kennt. */
function buehne({ ansicht, zone }) {
  const attributes = { farbe: "rot", ziel: ["sensor.x"], meldung: "X ist offline", profil: "Profil A" };
  const zustaende = {
    "sensor.ampel_x": { entity_id: "sensor.ampel_x", state: "ausfall", attributes, last_updated: "1" },
    "sensor.ampel_gesamt": { entity_id: "sensor.ampel_gesamt", state: "ausfall", attributes: {}, last_updated: "1" },
    "sensor.fremd": { entity_id: "sensor.fremd", state: "0", attributes: {}, last_updated: "1" },
  };
  const entities = {
    "sensor.ampel_x": { platform: "ausfallwaechter" },
    "sensor.ampel_gesamt": { platform: "ausfallwaechter", translation_key: "gesamt" },
  };
  window.abfragen = 0;
  window.antwort = null;
  window.setzen = (states = zustaende) => {
    window.board.hass = {
      language: "de", entities, states, user: {}, config: { time_zone: zone },
      callWS: async () => {
        window.abfragen += 1;
        if (!window.antwort) throw new Error("Verbindung verloren");
        return structuredClone(window.antwort);
      },
    };
  };
  /** Nur ein Sensor, der die Ampeln nichts angeht, hat einen neuen Wert. */
  window.fremdes = () => window.setzen({ ...zustaende, "sensor.fremd": { ...zustaende["sensor.fremd"], state: "1" } });
  window.board = document.createElement("ausfallwaechter-board");
  window.board.setConfig({ type: "custom:ausfallwaechter-board", ansicht });
}

const bericht = (heute, tage, quote, dauer) => ({
  laufend: null, verlauf: [], namen: {}, neue_geraete: [], nachfragen: [], ohne_profil: [], neu_laden: true,
  ausfaelle: {
    seit: "2030-01-01T12:00:00+00:00",
    ampeln: [{ name: "X", integration: null, anzahl: 1, dauer, laeuft: true, ausfaelle: [{ von: "2030-01-31T23:49:30+00:00", bis: null, grund: "offline", dauer }] }],
    zeitachse: { heute, ampeln: { "sensor.ampel_x": { name: "X", lernt: false, tage, quote, ohne: [] } } },
  },
});
const VORHER = bericht("2030-01-31", { 29: 600 }, 0.5, 600);
const NACHHER = bericht("2030-02-01", { 28: 630, 29: 3570 }, 0.125, 4200);

/** Ein Board, das kurz vor Mitternacht geöffnet wurde und danach nichts mehr von seinen Ampeln hört. */
async function geoeffnet(t, { ansicht = "zeitachse", zone = "UTC", jetzt = "2030-01-31T23:59:30Z", timezoneId = "UTC" } = {}) {
  const kontext = await browser.newContext({ locale: "de-DE", timezoneId });
  t.after(() => kontext.close());
  const page = await kontext.newPage();
  await page.clock.install({ time: new Date(jetzt) });
  await page.route("http://ha.test/**", (route) =>
    route.request().url().endsWith(".js")
      ? route.fulfill({ contentType: "text/javascript", body: BOARD })
      : route.fulfill({ contentType: "text/html", body: "<!doctype html><html lang=de><body></body></html>" }),
  );
  await page.goto("http://ha.test/");
  await page.addScriptTag({ type: "module", url: "http://ha.test/board.js" });
  await page.waitForFunction(() => customElements.get("ausfallwaechter-board"));
  await page.evaluate(buehne, { ansicht, zone });
  await page.evaluate((antwort) => {
    window.antwort = antwort;
    window.setzen();
    document.body.append(window.board);
  }, VORHER);
  await page.waitForFunction(() => window.board.shadowRoot.querySelector("button, summary"));
  await page.evaluate((antwort) => void (window.antwort = antwort), NACHHER);
  return page;
}

const gefragt = (page, wie_oft) => page.waitForFunction((n) => window.abfragen === n && !window.board._holt, wie_oft);

/** Was wirklich dasteht: letztes Kästchen mit Datum und Dauer, und die Prozentzahl. */
const sichtbar = (page) =>
  page.evaluate(() => {
    const zeile = window.board.shadowRoot.querySelector(".achse button");
    const kaestchen = [...zeile.querySelectorAll(".tage i")];
    return {
      abfragen: window.abfragen,
      gestern: kaestchen.at(-2).title,
      heute: kaestchen.at(-1).title,
      quote: zeile.querySelector(".stand").textContent.replace(/\s/g, " "),
    };
  });

pruefen("Die offene Zeitachse zeigt den neuen Tag und die neue Quote von selbst", async (t) => {
  const page = await geoeffnet(t);
  assert.deepEqual(await sichtbar(page), { abfragen: 1, gestern: "30.01.: kein Ausfall", heute: "31.01.: 10 min", quote: "50 %" });
  await page.clock.fastForward("01:00:00");
  await page.evaluate(() => window.fremdes());
  await gefragt(page, 2);
  assert.deepEqual(await sichtbar(page), { abfragen: 2, gestern: "31.01.: 11 min", heute: "01.02.: 1 h", quote: "12,5 %" });
});

pruefen("Gleich gebliebenes wird nicht neu aufgebaut, sonst ginge beim Tippen der Knopf verloren", async (t) => {
  const page = await geoeffnet(t);
  const zeile = await page.evaluateHandle(() => window.board.shadowRoot.querySelector(".achse button"));
  const steht = () => zeile.evaluate((knopf) => knopf.isConnected);
  await page.evaluate((antwort) => void (window.antwort = antwort), VORHER);
  await page.clock.fastForward(61000);
  await gefragt(page, 2);
  assert.equal(await steht(), true);
  await page.evaluate((antwort) => void (window.antwort = antwort), NACHHER);
  await page.clock.fastForward(61000);
  await gefragt(page, 3);
  assert.equal(await steht(), false);
  assert.equal((await sichtbar(page)).quote, "12,5 %");
});

pruefen("Aufgeklapptes, Fokus und Scrollstand überstehen das Auffrischen", async (t) => {
  const page = await geoeffnet(t, { ansicht: "ausfaelle" });
  await page.evaluate(() => (document.body.style.paddingTop = document.body.style.paddingBottom = "2000px"));
  await page.locator("summary").click();
  const stand = () =>
    page.evaluate(() => {
      const wurzel = window.board.shadowRoot;
      return { offen: wurzel.querySelector("details").open, fokus: wurzel.activeElement?.tagName, oben: Math.round(window.scrollY) };
    });
  const vorher = await stand();
  assert.ok(vorher.offen && vorher.oben > 0);
  assert.equal(vorher.fokus, "SUMMARY");
  await page.clock.fastForward(61000);
  await gefragt(page, 2);
  await page.getByText("zusammen 1 h").waitFor(); // bis dahin 10 min
  assert.deepEqual(await stand(), vorher);
});

pruefen("Der neue Tag beginnt um Mitternacht bei Home Assistant, egal wo der Browser steht", async (t) => {
  const page = await geoeffnet(t, { zone: "Europe/Berlin", timezoneId: "America/New_York", jetzt: "2030-01-31T22:59:50Z" });
  await page.clock.fastForward(5000);
  assert.equal((await sichtbar(page)).heute, "31.01.: 10 min");
  await page.clock.fastForward(10000);
  await gefragt(page, 2);
  assert.equal((await sichtbar(page)).heute, "01.02.: 1 h");
});

pruefen("Eine kleine Karte fragt auch nach Stunden nichts ab", async (t) => {
  const page = await geoeffnet(t, { ansicht: "kachel" });
  await page.clock.fastForward("05:00:00");
  await page.evaluate(() => document.dispatchEvent(new Event("visibilitychange")));
  await gefragt(page, 0);
});
