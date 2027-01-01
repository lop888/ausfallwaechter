/**
 * Ausfallwächter-Board: Seite in der Seitenleiste und Karte für eigene Dashboards.
 *
 * Findet alle Ampeln selbst (Sensoren mit den Attributen "farbe" und "ziel").
 * Ladezeiten, Ausfälle und neue Geräte kommen über die Abfrage "ausfallwaechter/board".
 * Texte stehen als _t("Deutsch", "English") im Code. Weitere Sprachen liegen unter
 * sprachen/<kürzel>.json, dort ist der englische Text der Schlüssel.
 */
const FARBEN = {
  rot: ["Ausfall", "Outage"],
  gelb: ["Gestört", "Disturbed"],
  gruen: ["In Ordnung", "OK"],
  blau: ["Nicht geprüft", "Not checked"],
  grau: ["Läuft an", "Starting"],
};
// Diese Gründe sagen mehr als „nicht geprüft“
const BLAU = {
  geplant_offline: ["Geplant offline", "Offline as planned"],
  folge: ["Folge", "Consequence"],
  bekannt: ["Bekannt", "Known"],
  lernt: ["Lernt noch", "Learning"],
};
const BETRIEB = {
  sucht: ["Entitäten finden", "Finding entities"],
  lernt: ["Lernen", "Learning"],
  lernt_neu: ["Lernt neu", "Learning again"],
  auto: ["Auto", "Auto"],
  manuell: ["Manuell", "Manual"],
  aus: ["Aus", "Off"],
};
// „Weiß ich schon“ für …; null heißt bis behoben
const DAUERN = [
  [{ hours: 8 }, "8 Stunden", "8 hours"],
  [{ days: 1 }, "1 Tag", "1 day"],
  [{ days: 7 }, "1 Woche", "1 week"],
  [null, "Bis behoben", "Until fixed"],
];
const RANG = { rot: 0, gelb: 1, gruen: 2, blau: 3, grau: 4 };
const AUSNAHME = {
  ausserhalb_zeitfenster: ["außerhalb des Zeitfensters", "outside its time window"],
  ausgeschaltet: ["Profil ausgeschaltet", "profile switched off"],
  nicht_bewertet: ["im Profil abgewählt", "deselected in the profile"],
  deaktiviert: ["deaktiviert", "disabled"],
};
const ZAHLWORT = { rot: ["rot", "red"], gelb: ["gelb", "yellow"], gruen: ["grün", "green"], blau: ["blau", "blue"], grau: ["grau", "grey"] };
// Was zuletzt gewählt war, je Browser
const MERKER = "ausfallwaechter-gruppen";
const MERKER_REITER = "ausfallwaechter-reiter";
const MERKER_DESIGN = "ausfallwaechter-design";
// Stufen für − und +, in Sekunden
const STUFEN = [0, 10, 30, 60, 120, 180, 300, 600, 900, 1200, 1800, 2700, 3600, 5400, 7200, 10800, 14400, 21600, 28800, 43200, 64800, 86400, 172800];
const ANSICHTEN = {
  alles: ["Alles", "Everything"],
  ampeln: ["Ampeln", "Lights"],
  gruppen: ["Kacheln je Integration", "Tiles per integration"],
  raster: ["Raster", "Grid"],
  zeitachse: ["Zeitachse, 30 Tage", "Timeline, 30 days"],
  offen: ["Nicht angelernt", "Not learning"],
  ausfaelle: ["Ausfälle", "Outages"],
  ladezeiten: ["Ladezeiten", "Loading times"],
  status: ["Status als Farbfläche", "Status as a coloured area"],
  ring: ["Ring", "Ring"],
  leiste: ["Schmale Leiste", "Slim bar"],
  kachel: ["Kleine Kachel", "Small tile"],
};
const KLEIN = ["status", "ring", "leiste", "kachel"]; // Karten für andere Boards; ein Tipp öffnet das große
const REITER = {
  alles: ["Übersicht", "Overview"],
  gruppen: ["Kacheln", "Tiles"],
  raster: ["Raster", "Grid"],
  zeitachse: ["Zeitachse", "Timeline"],
  ladezeiten: ["Ladezeiten", "Loading times"],
};
const DESIGNS = { standard: ["Wie Home Assistant", "Like Home Assistant"], glas: ["Glas", "Glass"] };
const SEITE = "ausfallwaechter";
const TAGE = 30;
// Dauer, Quote und Datum ändern sich hier mit der Zeit, auch wenn keine Ampel umspringt
const ZEITABHAENGIG = { alles: true, zeitachse: true, ausfaelle: true };
const FRISCH = 60000; // so viele Millisekunden genügt dort eine Antwort

// --- Sprachen ----------------------------------------------------------------

const SPRACHEN = ["cs", "da", "el", "es", "fi", "fr", "hu", "it", "nb", "nl", "pl", "pt", "ro", "sv"];
const VERWANDT = { gsw: "de", nn: "nb" }; // haben keine eigene Datei
const TEXTE = {}; // je Sprache die geladenen Texte; {} heißt: wird geholt oder fehlt

const kurz = (sprache) => {
  const k = (sprache || "en").split("-")[0];
  return VERWANDT[k] ?? k;
};

/** Holt die Texte einer Sprache einmal. Bis sie da sind, steht alles auf Englisch da. */
const laden = (sprache) => {
  const k = kurz(sprache);
  if (!SPRACHEN.includes(k)) return null;
  return (TEXTE[k] ??= {
    fertig: fetch(new URL(`sprachen/${k}.json${new URL(import.meta.url).search}`, import.meta.url))
      .then((antwort) => (antwort.ok ? antwort.json() : {}))
      .then((texte) => (TEXTE[k].texte = texte))
      .catch(() => delete TEXTE[k]),
  });
};

const uebersetzen = (sprache, de, en, ...werte) => {
  const k = kurz(sprache);
  const text = k === "de" ? de : (TEXTE[k]?.texte?.[en] ?? en);
  return text.replace(/\{(\d)\}/g, (_, i) => werte[i]);
};

laden(document.documentElement.lang); // für den Karten-Editor, der nicht warten kann

/** Kleine Merkposten je Browser; ohne Speicher gilt eben jedes Mal die Vorgabe. */
const merken = (schluessel, wert) => {
  try {
    if (wert === undefined) return localStorage.getItem(schluessel);
    localStorage.setItem(schluessel, wert);
  } catch {
    // siehe oben
  }
  return null;
};

const STIL = `
:host { display: block; overflow-wrap: anywhere; color: var(--primary-text-color); }
* { box-sizing: border-box; }
.rahmen { padding: 16px; display: grid; grid-template-columns: minmax(0, 1fr); gap: 20px; }
h2 { font-size: 1.05rem; font-weight: 600; margin: 0 0 8px; }
.kopf { display: flex; align-items: center; gap: 14px; }
.lampe { flex: none; width: 14px; height: 14px; border-radius: 50%; background: var(--f); }
.kopf .lampe { width: 40px; height: 40px; }
.kopf b { display: block; font-size: 1.35rem; font-weight: 600; line-height: 1.25; }
.neben { color: var(--secondary-text-color); font-size: .875rem; }
.rot { --f: var(--error-color, #db4437); }
.gelb { --f: var(--warning-color, #ffa600); }
.gruen { --f: var(--success-color, #43a047); }
.blau { --f: var(--info-color, #039be5); }
.grau { --f: #757575; }
.liste { display: grid; }
button.zeile { all: unset; box-sizing: border-box; cursor: pointer; display: flex; gap: 10px; align-items: center;
  width: 100%; min-height: 48px; padding: 6px 4px; border-radius: 8px; }
button.zeile:hover { background: var(--secondary-background-color); }
button:focus-visible, summary:focus-visible { outline: 2px solid var(--primary-color); outline-offset: 1px; }
.text { flex: 1; min-width: 0; overflow-wrap: anywhere; }
.text .neben { display: block; }
.stand { flex: none; font-size: .875rem; color: var(--secondary-text-color); }
details { border-top: 1px solid var(--divider-color); }
details:last-of-type { border-bottom: 1px solid var(--divider-color); }
details details, details details:last-of-type { border: 0; }
details > .liste, details > .baum { padding: 0 0 8px 26px; }
details details > .liste, details details > .baum { margin: 0 0 8px 11px; padding: 0 0 0 14px; border-left: 1px solid var(--divider-color); }
summary { cursor: pointer; list-style: none; display: flex; align-items: center; gap: 10px; min-height: 48px; padding: 4px; }
summary::-webkit-details-marker { display: none; }
summary::before { content: ""; flex: none; width: 7px; height: 7px; margin: 0 4px 0 3px; border: solid var(--secondary-text-color);
  border-width: 0 2px 2px 0; transform: rotate(-45deg); }
details[open] > summary::before { transform: rotate(45deg); }
.umbruch > summary { flex-wrap: wrap; row-gap: 0; }
.schalter { all: unset; cursor: pointer; flex: none; font-size: .875rem; padding: 8px 12px; border-radius: 16px;
  border: 1px solid var(--divider-color); }
.zahlen { flex: none; display: flex; gap: 5px; }
.zahlen span { min-width: 26px; padding: 3px 7px; border-radius: 12px; text-align: center; font-size: .875rem; font-weight: 600;
  line-height: 1.3; font-variant-numeric: tabular-nums; background: var(--f); background: color-mix(in srgb, var(--f) 78%, #000); color: #fff; }
.zahlen .gelb { background: var(--f); color: #212121; }
.reihe .aktionen, .geraet .aktionen { display: flex; flex-wrap: wrap; gap: 6px; padding: 0 4px 8px 28px; }
/* Eigene Zeile unter allen Knöpfen, auch wenn der betroffene vorn steht */
.aktionen .schalter { flex-shrink: 1; min-width: 0; }
.misslungen { flex: 1 0 100%; order: 1; display: flex; align-items: center; gap: 8px; padding: 2px 0; font-size: .875rem; }
.misslungen::before { content: "!"; flex: none; width: 18px; border-radius: 50%; background: var(--error-color, #db4437); color: #fff; font-size: .75rem; font-weight: 700; line-height: 18px; text-align: center; }
.lernstand { padding: 2px 4px; }
.lernstand .aktionen { padding: 6px 0 8px; }
.stellen { display: flex; align-items: center; gap: 8px; padding: 4px 0; }
.stellen b { min-width: 86px; text-align: center; font-weight: 600; font-variant-numeric: tabular-nums; }
.stellen .schalter { min-width: 44px; text-align: center; font-size: 1.1rem; }
.zeile-text { display: flex; gap: 10px; padding: 6px 4px; }
.geraet { padding: 6px 4px; }
.geraet .aktionen { padding: 6px 0 0; }
.wahl { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 8px; margin-bottom: 8px; }
.wahl h2 { margin: 0; }
.wahl div { display: flex; gap: 6px; }
.schalter.an { background: var(--primary-color); border-color: var(--primary-color); color: var(--text-primary-color, #fff); }
.runden { display: flex; justify-content: space-between; gap: 6px; max-width: 420px; margin-top: 14px; }
@media (max-width: 359px) { .runden { gap: 2px; } }
.runden button { all: unset; min-width: 0; grid-template-columns: minmax(0, 1fr); cursor: pointer; flex: 1; display: grid; justify-items: center; gap: 4px; padding: 4px 0; border-radius: 12px;
  font-size: .8125rem; color: var(--secondary-text-color); }
.runden b { display: grid; place-items: center; box-sizing: border-box; width: min(54px, 100%); aspect-ratio: 1; border-radius: 50%; background: var(--f); color: #fff;
  font-size: 1.25rem; font-weight: 600; font-variant-numeric: tabular-nums; }
.runden .gelb b { color: #212121; }
.runden .leer { cursor: default; }
.runden .leer b { background: none; border: 2px solid var(--divider-color); color: var(--secondary-text-color); }
.runden [aria-pressed="true"] { background: var(--secondary-background-color); color: var(--primary-text-color); }
.klein { all: unset; box-sizing: border-box; cursor: pointer; display: flex; align-items: center; gap: 16px; width: 100%; padding: 16px;
  border-radius: var(--ha-card-border-radius, 12px); }
.klein:focus-visible { outline: 2px solid var(--primary-color); outline-offset: -2px; }
.klein b { display: block; font-size: 1.15rem; font-weight: 600; line-height: 1.3; }
.klein .neben { display: block; }
.klein .hinweis { margin-top: 6px; }
.klein.kachel { padding: 12px; gap: 12px; }
.klein.kachel b { font-size: 1rem; }
.klein.kachel .lampe { width: 22px; height: 22px; }
/* Etwas dunkler als die Ampelfarben, damit weiße Schrift gut lesbar bleibt */
.klein.flaeche { display: block; background: var(--f); background: color-mix(in srgb, var(--f) 78%, #000); color: #fff; transition: background .4s; }
.klein.flaeche.gelb { background: var(--f); color: #212121; }
.klein.flaeche .neben { color: inherit; }
.klein.flaeche b { font-size: 1.5rem; margin: 2px 0 4px; }
@media (prefers-reduced-motion: reduce) { .klein.flaeche { transition: none; } }
.balken { display: block; position: relative; height: 8px; margin-top: 4px; border-radius: 4px; background: var(--divider-color); }
.balken i { position: absolute; inset: 0 auto 0 0; min-width: 3px; border-radius: 4px; background: var(--primary-color); }
.balken s { position: absolute; top: -3px; bottom: -3px; width: 2px; background: var(--primary-text-color); }
.zeit { flex: none; min-width: 64px; text-align: right; font-variant-numeric: tabular-nums; }
.fehlt { color: var(--error-color, #db4437); }
.wert { padding: 4px; min-height: 40px; }
.baum > .wert { padding-left: 30px; min-height: 48px; }
.reiter { display: flex; gap: 6px; overflow-x: auto; scrollbar-width: none; margin: -4px 0; padding: 4px 2px; }
.reiter .schalter { white-space: nowrap; }
.leitung { display: flex; align-items: center; gap: 8px; }
.leitung nav { flex: 1; min-width: 0; }
.kacheln { display: grid; grid-template-columns: repeat(auto-fill, minmax(140px, 1fr)); gap: 8px; }
.kacheln button { all: unset; box-sizing: border-box; cursor: pointer; display: grid; gap: 8px; align-content: space-between; min-height: 84px; padding: 10px 12px;
  border-radius: 12px; border: 1px solid var(--divider-color); border-left: 5px solid var(--f); overflow-wrap: anywhere; }
.kacheln [aria-expanded="true"] { background: var(--secondary-background-color); }
.kacheln .zahlen { flex-wrap: wrap; }
.auf { margin-top: 10px; }
/* Was nicht lernt, fällt durch den gestrichelten Rahmen auf */
.offen { padding: 12px; border: 2px dashed var(--warning-color, #ffa600); border-radius: 12px; }
.offen .zeile-text, .offen button.zeile { align-items: center; min-height: 44px; }
.offen .zeile-text { flex-wrap: wrap; }
.offen .schalter { padding: 6px 12px; }
.offen .blass { opacity: .6; }
.feld + .feld { margin-top: 12px; }
.punkte { display: flex; flex-wrap: wrap; gap: 4px; margin-top: 4px; }
.punkte button { all: unset; cursor: pointer; display: grid; place-items: center; width: 28px; height: 28px; border-radius: 7px; background: var(--f); color: #fff; font-weight: 700; }
.punkte .gelb { color: #212121; }
.legende { display: flex; flex-wrap: wrap; gap: 4px 14px; margin-top: 12px; }
.legende span { display: inline-flex; align-items: center; gap: 6px; }
.legende i { width: 12px; height: 12px; border-radius: 3px; background: var(--f); }
.achse button { all: unset; box-sizing: border-box; cursor: pointer; display: block; width: 100%; padding: 8px 4px; border-radius: 8px; }
.achse button:hover { background: var(--secondary-background-color); }
.achse .oben { display: flex; gap: 10px; align-items: baseline; }
.tage { display: flex; gap: 2px; height: 26px; margin-top: 5px; }
.tage i { flex: 1; position: relative; overflow: hidden; border-radius: 2px; background: var(--success-color, #43a047); }
.tage i.ohne { background: var(--divider-color); }
.tage u { position: absolute; inset: auto 0 0 0; background: var(--error-color, #db4437); border-top: 1px solid var(--card-background-color, #fff); }
.enden { display: flex; justify-content: space-between; padding: 0 4px; font-size: .75rem; color: var(--secondary-text-color); }
.legende .ohne { background: var(--divider-color); }
.klein.ring svg { flex: none; width: 112px; height: 112px; }
.ring circle { fill: none; stroke-width: 11; stroke: var(--f); }
.ring .bahn { stroke: var(--divider-color); }
.ring text { font-size: 26px; font-weight: 700; text-anchor: middle; fill: currentColor; }
.ring .neben { margin-top: 4px; }
.klein.leiste { padding: 8px 12px; gap: 10px; min-height: 48px; }
.klein.leiste b { font-size: .95rem; }
/* Glas: gleiche Werte wie im Energie-Atlas, dessen Farb-Einstellungen gelten hier mit */
:host([design="glas"]) { --secondary-text-color: color-mix(in srgb, currentColor 78%, transparent); --divider-color: rgba(var(--ea-rrgb, 255,255,255), .38);
  --secondary-background-color: rgba(var(--ea-krgb, 255,255,255), .22); color: var(--ea-text, var(--primary-text-color)); }
.glas { --ha-card-background: rgba(var(--ea-rgb, 255,255,255), var(--ea-glas, .01)); --ha-card-border-radius: 12px; --ha-card-box-shadow: none; --ha-card-border-width: 0;
  display: block; background: rgba(var(--ea-rgb, 255,255,255), var(--ea-glas, .01)); backdrop-filter: blur(var(--ea-blur, 10px)); -webkit-backdrop-filter: blur(var(--ea-blur, 10px));
  border: 1px solid rgba(var(--ea-rrgb, 255,255,255), var(--ea-rand, .2)); border-radius: 12px; color: inherit; }
.glas h2 { font-size: 1.2rem; font-weight: 700; }
.glas .kacheln button, .glas .feld, .glas .achse, .glas .runden button, .glas details { background: rgba(var(--ea-krgb, 255,255,255), var(--ea-kachel, .1));
  border: 1px solid rgba(var(--ea-rrgb, 255,255,255), var(--ea-krand, .2)); border-radius: 12px; }
.glas .kacheln button { border-left: 5px solid var(--f); }
.glas .feld { padding: 10px; }
.glas details { padding: 0 6px; margin-top: 8px; }
.glas details details { background: none; border: 0; margin: 0; padding: 0; }
.glas .achse { padding: 4px 6px; }
.glas .runden { max-width: none; }
.glas .klein.flaeche { border-radius: 11px; }
:host([seite][design="glas"]) { min-height: calc(100vh - var(--header-height, 56px)); padding: 16px; box-sizing: border-box; background: linear-gradient(135deg, #90c8ff, #a9c1ff 35%, #c6c0fc 70%, #e3c1fc) fixed; }
:host([seite][design="glas"][dunkel]) { background: linear-gradient(135deg, #10243d, #1a2348 40%, #2b2152 75%, #3a2050) fixed; }
@media (max-width: 599px) { :host([seite][design="glas"]) { padding: 8px; } }
@media (min-width: 900px) { .glas.breit { max-width: 1000px; margin: 0 auto; } }
@media (min-width: 900px) { .rahmen.breit { max-width: 1000px; margin: 0 auto; } }
`;

const sicher = (x) => String(x ?? "").replace(/[&<>"']/g, (z) => `&#${z.charCodeAt(0)};`);

class AusfallwaechterBoard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._offen = new Set();
    this._entwurf = {}; // verstellte, noch nicht gespeicherte Zeiten je Profil
    this._misslungen = new Set(); // Knöpfe, bei denen es zuletzt nicht geklappt hat
    this._zeiten = null;
    this._ansicht = "alles";
    this._design = "standard";
    this._gruppen = merken(MERKER) === "profil" ? "profil" : "integration";
    this._sichtbar = () => !document.hidden && (this._faellig ? this._holen() : this._auffrischen());
    this.shadowRoot.addEventListener("click", (e) => this._klick(e));
    // toggle steigt nicht auf, deshalb in der Fangphase
    this.shadowRoot.addEventListener("toggle", (e) => this._geklappt(e), true);
  }

  static getStubConfig() {
    return { ansicht: "alles" };
  }

  static getConfigForm() {
    const t = (paar) => uebersetzen(document.documentElement.lang, ...paar);
    const wahl = (liste) => ({ select: { mode: "dropdown", options: Object.entries(liste).map(([value, paar]) => ({ value, label: t(paar) })) } });
    const namen = { ansicht: ["Ansicht", "View"], design: ["Design", "Design"], titel: ["Titel der Farbfläche (leer: Status)", "Title of the coloured area (empty: Status)"] };
    return {
      schema: [
        { name: "ansicht", selector: wahl(ANSICHTEN) },
        { name: "design", default: "standard", selector: wahl(DESIGNS) },
        { name: "titel", selector: { text: {} } },
      ],
      computeLabel: ({ name }) => t(namen[name]),
    };
  }

  setConfig(config) {
    const ansicht = config.ansicht ?? "alles";
    const design = config.design ?? "standard";
    if (!Object.hasOwn(ANSICHTEN, ansicht)) throw new Error(`ansicht: ${Object.keys(ANSICHTEN).join(", ")}`);
    if (!Object.hasOwn(DESIGNS, design)) throw new Error(`design: ${Object.keys(DESIGNS).join(", ")}`);
    const holen = this._karte && this._ansicht !== ansicht;
    this._ansicht = ansicht;
    this._design = design;
    this._titel = config.titel;
    this._karte = true;
    this._zeichnen();
    if (holen && this._hass) this._holen(); // im Editor umgestellt
  }

  /** Als eigene Seite: mit Reitern, die Wahl bleibt im Browser. */
  set seite(_) {
    this._reiter = true;
    this.toggleAttribute("seite", true);
    const ansicht = merken(MERKER_REITER);
    if (Object.hasOwn(REITER, ansicht ?? "")) this._ansicht = ansicht;
    if (merken(MERKER_DESIGN) === "glas") this._design = "glas";
  }

  getCardSize() {
    return { status: 3, ring: 3, kachel: 1, leiste: 1 }[this._ansicht] ?? 6;
  }

  getGridOptions() {
    return { columns: this._ansicht === "kachel" ? 6 : 12, min_columns: 6 };
  }

  connectedCallback() {
    this._getrennt = false;
    this._uhr = setInterval(() => this._takt(), 5000);
    document.addEventListener?.("visibilitychange", this._sichtbar); // ohne Browser gibt es das nicht
    if (this._hass && !this._holt) this._holen(); // sonst läuft die erste Abfrage schon
  }

  disconnectedCallback() {
    this._getrennt = true;
    clearInterval(this._uhr);
    document.removeEventListener?.("visibilitychange", this._sichtbar);
  }

  set hass(hass) {
    const alt = this._hass;
    this._hass = hass;
    if (alt?.connected === false && hass.connected) {
      // Wieder verbunden: gleich beim nächsten Takt, und was ohne Verbindung misslang, noch einmal
      this._geholt = 0;
      this._faellig ||= this._fehler;
    }
    const sprache = laden(this._sprache());
    if (sprache && !sprache.texte && !sprache.wartet?.has(this)) {
      (sprache.wartet ??= new Set()).add(this); // die Texte kommen gleich, dann neu zeichnen
      sprache.fertig.then(() => this._zeichnen());
    }
    // Nicht nach der Anzahl gehen: Es kann eine Ampel verschwinden und zugleich eine andere dazukommen
    if (!this._ids || alt.states !== hass.states || alt.entities !== hass.entities) {
      this._ids = Object.keys(hass.states).filter((id) => this._gehoert(hass, id));
    }
    const neu = this._ids.map((id) => hass.states[id]);
    const gleich = alt && (alt.connected === false) === (hass.connected === false) && alt.language === hass.language && alt.themes?.darkMode === hass.themes?.darkMode
      && neu.length === this._stand?.length && neu.every((s, i) => s === this._stand[i]);
    if (gleich) return;
    this._stand = neu;
    this._zeichnen();
    // Ändert sich eine Farbe oder ist eine Messung fertig, gibt es Neues abzufragen
    const marke = hass.states[this._finde("ladezeit")]?.last_updated + (hass.states[this._finde("gesamt")]?.last_updated ?? "") + (hass.states[this._finde("home_assistant")]?.state ?? "");
    if (marke !== this._marke) {
      this._marke = marke;
      this._holen();
    }
  }

  _gehoert(hass, id) {
    const attr = hass.states[id].attributes;
    return hass.entities?.[id]?.platform === "ausfallwaechter" || (id.startsWith("sensor.") && attr.farbe && Array.isArray(attr.ziel));
  }

  /** Eine der festen Anzeigen, auch wenn sie umbenannt wurde. */
  _finde(schluessel) {
    return this._ids?.find((id) => this._hass.entities?.[id]?.translation_key === schluessel);
  }

  /** Eine laufende Messung sofort, sonst einmal pro Minute und zu Beginn eines neuen Tages. */
  _takt() {
    if (document.hidden) return; // beim Zurückkommen wird nachgeholt
    if ((this._zeiten?.laufend || this._faellig) && !this._holt) this._holen();
    const alter = Date.now() - this._geholt;
    if (!(alter >= 0 && alter < FRISCH) || this._heute() !== this._tag) this._auffrischen();
  }

  /** Neu abfragen, wenn die Ansicht von der Uhr abhängt und nicht ohnehin gerade gefragt wird. */
  _auffrischen() {
    if (this._hass && !this._holt && ZEITABHAENGIG[this._ansicht]) this._holen();
  }

  /** Welcher Tag bei Home Assistant gerade ist, nur zum Vergleichen. */
  _heute() {
    try {
      return new Intl.DateTimeFormat("en", { timeZone: this._hass.config?.time_zone }).format(Date.now());
    } catch {
      return ""; // kennt der Browser die Zeitzone nicht, genügt der Minutentakt
    }
  }

  /** Nie zwei Abfragen zugleich. Was währenddessen oder im Hintergrund dazukommt, holt danach genau eine weitere nach. */
  async _holen() {
    if (KLEIN.includes(this._ansicht)) return;
    this._faellig = true;
    if (this._holt) return;
    this._holt = true;
    try {
      while (this._faellig && !this._getrennt && !document.hidden) {
        this._faellig = false;
        this._tag = this._heute();
        try {
          this._zeiten = await this._hass.callWS({ type: "ausfallwaechter/board" });
          this._fehler = false;
        } catch {
          this._fehler = true;
        }
        this._geholt = Date.now();
        this._zeichnen();
      }
    } finally {
      this._holt = false;
    }
  }

  // --- Bedienung -------------------------------------------------------------

  _klick(e) {
    const schalter = e.target.closest("[data-schalter]");
    if (schalter) {
      e.preventDefault(); // sonst klappt die Gruppe mit
      const ziel = schalter.dataset.schalter;
      this._aktion({ aktion: "schalten", ziel, wahl: this._schaltdienst(ziel) });
      return;
    }
    const reiter = e.target.closest("[data-reiter]");
    if (reiter) {
      this._ansicht = reiter.dataset.reiter;
      merken(MERKER_REITER, this._ansicht);
      this._zeichnen();
      this._auffrischen();
      return;
    }
    if (e.target.closest("[data-design]")) {
      this._design = this._design === "glas" ? "standard" : "glas";
      merken(MERKER_DESIGN, this._design);
      this._zeichnen();
      return;
    }
    if (e.target.closest("[data-versteckte]")) {
      this._versteckte = !this._versteckte;
      this._zeichnen();
      return;
    }
    const kachel = e.target.closest("[data-kachel]");
    if (kachel) {
      this._kachel = this._kachel === kachel.dataset.kachel ? null : kachel.dataset.kachel;
      this._zeichnen();
      return;
    }
    const filter = e.target.closest("[data-filter]");
    if (filter) {
      this._filter = this._filter === filter.dataset.filter ? null : filter.dataset.filter || null;
      this._zeichnen();
      return;
    }
    if (e.target.closest(".klein")) {
      this._oeffnen();
      return;
    }
    const aktion = e.target.closest("[data-aktion]");
    if (aktion) {
      this._aktion(aktion.dataset);
      return;
    }
    const wahl = e.target.closest("[data-gruppen]");
    if (wahl) {
      this._gruppen = wahl.dataset.gruppen;
      merken(MERKER, this._gruppen);
      this._zeichnen();
      return;
    }
    const zeile = e.target.closest("[data-id]");
    if (!zeile) return;
    this.dispatchEvent(new CustomEvent("hass-more-info", { bubbles: true, composed: true, detail: { entityId: zeile.dataset.id } }));
  }

  /**
   * Was ein Druck auf den Schalter eines Profils bewirkt. Bewusst kein „umschalten“: Geht nur die Antwort
   * verloren, würde der nächste Versuch sonst alles wieder zurückdrehen.
   */
  _schaltdienst(id) {
    return this._hass.states[id]?.state === "on" ? "turn_off" : "turn_on";
  }

  /** Knöpfe an einer Ampel, einem Profil oder einem neuen Gerät. Klappt es nicht, bleibt alles stehen, und am Knopf steht ein Hinweis. */
  async _aktion({ aktion, ziel, wahl }) {
    const dienst = (name, daten = {}, entity_id = ziel) => this._hass.callService("ausfallwaechter", name, daten, { entity_id });
    this._misslungen.clear();
    if (aktion === "fragen") {
      const frage = `${wahl}:${ziel}`;
      this._frage = this._frage === frage ? null : frage;
      this._zeichnen();
      return;
    }
    if (aktion === "stellen" || aktion === "verwerfen") {
      if (aktion === "verwerfen") delete this._entwurf[ziel];
      else {
        const [name, richtung] = wahl.split(":");
        const entwurf = (this._entwurf[ziel] ??= {});
        const jetzt = entwurf[name] ?? this._hass.states[ziel].attributes[name];
        const stufen = STUFEN.slice(name === "stillstand" ? 1 : 0); // ohne Stillstandszeit gäbe es nichts zu prüfen
        entwurf[name] = (richtung === "1" ? stufen.find((x) => x > jetzt) : stufen.findLast((x) => x < jetzt)) ?? jetzt;
      }
      this._zeichnen();
      return;
    }
    const frage = this._frage;
    const knopf = `${aktion}|${ziel}|${wahl}`;
    this._frage = null;
    this._zeichnen();
    try {
      if (aktion === "schalten") {
        await this._hass.callService("switch", wahl, { entity_id: ziel });
      } else if (aktion === "zeiten") {
        const entwurf = { ...this._entwurf[ziel] };
        await dienst("zeiten", Object.fromEntries(Object.entries(entwurf).map(([n, seconds]) => [n, { seconds }])));
        // Nur weg, was wirklich gespeichert ist: Inzwischen kann schon wieder verstellt worden sein
        const jetzt = this._entwurf[ziel] ?? {};
        for (const n of Object.keys(entwurf)) if (jetzt[n] === entwurf[n]) delete jetzt[n];
        if (!Object.keys(jetzt).length) delete this._entwurf[ziel];
      } else if (aktion === "bestaetigen") {
        const dauer = DAUERN[Number(wahl)][0];
        await dienst("bestaetigen", dauer ? { dauer } : {});
      } else if (aktion === "lernmodus") {
        await dienst("lernmodus", { modus: wahl });
      } else if (aktion === "neu_anlernen") {
        await dienst("neu_anlernen");
      } else if (aktion === "wieder_melden" || aktion === "integration_neu_laden") {
        await dienst(aktion);
      } else if (aktion === "nacht") {
        await dienst("nachts_offline", { normal: wahl === "ja" }, ziel ? [ziel] : (this._zeiten?.nachfragen ?? []).map((f) => f.entity_id));
      } else if (aktion === "ausblenden") {
        await this._hass.callWS({ type: "ausfallwaechter/integration", domain: ziel, ausblenden: wahl === "ja" });
      } else if (aktion === "geraet") {
        await this._hass.callWS({ type: "ausfallwaechter/geraet", geraet: ziel, aufnehmen: wahl === "ja" });
      }
      this._misslungen.delete(knopf); // inzwischen kann ein früherer Versuch gescheitert sein
    } catch (fehler) {
      console.error("Ausfallwächter:", aktion, fehler);
      this._misslungen.add(knopf);
      this._frage ??= frage; // sonst wäre der Knopf für den nächsten Versuch weg
    }
    this._zeichnen();
    if (aktion === "nacht" || aktion === "ausblenden" || aktion === "geraet") await this._holen(); // steht nicht in den Ampeln
  }

  /** Zum großen Board; ohne Seite in der Seitenleiste wenigstens zu den Einzelheiten. */
  _oeffnen() {
    if (this._hass.panels?.[SEITE]) {
      history.pushState(null, "", `/${SEITE}`);
      window.dispatchEvent(new CustomEvent("location-changed", { detail: { replace: false } }));
      return;
    }
    const entityId = this._finde("gesamt");
    if (entityId) this.dispatchEvent(new CustomEvent("hass-more-info", { bubbles: true, composed: true, detail: { entityId } }));
  }

  _geklappt(e) {
    const key = e.target.dataset?.key;
    if (!key) return;
    if (e.target.open) this._offen.add(key);
    else this._offen.delete(key);
    if (e.target.open && e.target.children.length < 2) this._zeichnen(); // Inhalt fehlt noch
  }

  // --- Anzeige ---------------------------------------------------------------

  _sprache() {
    return this._hass.locale?.language ?? this._hass.language ?? "en";
  }

  _t(de, en, ...werte) {
    return uebersetzen(this._sprache(), de, en, ...werte);
  }

  _datum(iso, mitJahr) {
    const l = this._hass.locale;
    const optionen = { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" };
    if (mitJahr) Object.assign(optionen, { weekday: "short", year: "numeric" });
    if (l?.time_zone === "server") optionen.timeZone = this._hass.config.time_zone;
    if (l?.time_format === "24" || l?.time_format === "12") optionen.hour12 = l.time_format === "12";
    return new Intl.DateTimeFormat(l?.language, optionen).format(new Date(iso));
  }

  _dauer(sek) {
    if (sek == null) return "–";
    const l = this._sprache();
    if (sek < 60) return `${new Intl.NumberFormat(l, { minimumFractionDigits: 1, maximumFractionDigits: 1 }).format(sek)} s`;
    const ganz = Math.round(sek);
    return `${Math.floor(ganz / 60)}:${String(ganz % 60).padStart(2, "0")} min`;
  }

  /** Ist der Inhalt eine Funktion, entsteht er erst beim Aufklappen. */
  _klappe(key, kopf, inhalt, klasse = "") {
    const offen = this._offen.has(key);
    const innen = typeof inhalt !== "function" ? inhalt : offen ? inhalt() : "";
    return `<details data-key="${sicher(key)}" class="${klasse}" ${offen ? "open" : ""}><summary>${kopf}</summary>${innen}</details>`;
  }

  _zeichnen() {
    if (!this._hass || !this._ids) return;
    // Das Ereignis „toggle“ kommt erst kurz nach dem Antippen. Wird genau dazwischen neu
    // gezeichnet, klappte sonst wieder zu, was eben aufging
    for (const d of this.shadowRoot.querySelectorAll("details[data-key]")) this._offen[d.open ? "add" : "delete"](d.dataset.key);
    // Was gerade den Fokus hat, soll ihn nach dem Neuaufbau behalten
    const aktiv = this.shadowRoot.activeElement;
    const kennung = (e) => JSON.stringify([e.tagName, { ...e.dataset }, e.closest("details")?.dataset.key]);
    const fokus = aktiv && kennung(aktiv);
    const glas = this._design === "glas" ? "glas" : "";
    this.setAttribute("design", this._design);
    this.toggleAttribute("dunkel", Boolean(this._hass.themes?.darkMode));
    if (KLEIN.includes(this._ansicht)) {
      const neu = this._einsetzen(`<style>${STIL}</style><ha-card class="${glas}">${this._klein()}</ha-card>`);
      if (neu && aktiv) this.shadowRoot.querySelector("button")?.focus({ preventScroll: true });
      return;
    }
    const teile = this._reiter ? [this._reiterTeil()] : [];
    if (this._hass.connected === false) teile.push(`<div class="neben" role="status">${this._t("Keine Verbindung", "Not connected")}</div>`);
    const zeigen = (x) => this._ansicht === "alles" || this._ansicht === x;
    if (zeigen("ampeln")) teile.push(this._ampelTeil());
    if (this._ansicht === "gruppen") teile.push(this._kachelTeil());
    if (this._ansicht === "offen") teile.push(this._offenTeil(true));
    if (this._ansicht === "raster") teile.push(this._rasterTeil());
    if (this._ansicht === "zeitachse") teile.push(this._achseTeil());
    if (zeigen("ausfaelle")) teile.push(this._ausfallTeil());
    if (zeigen("ladezeiten")) teile.push(this._ladeTeil());
    const innen = `<div class="rahmen ${this._karte ? "" : "breit"}">${teile.join("")}</div>`;
    const hinten = this.shadowRoot.querySelector(".reiter")?.scrollLeft;
    const html = `<style>${STIL}</style>${this._karte ? `<ha-card class="${glas}">${innen}</ha-card>` : glas ? `<div class="glas breit">${innen}</div>` : innen}`;
    if (this._einsetzen(html)) {
      if (hinten) this.shadowRoot.querySelector(".reiter").scrollLeft = hinten;
      if (aktiv) [...this.shadowRoot.querySelectorAll("button, summary")].find((e) => kennung(e) === fokus)?.focus({ preventScroll: true });
    }
    // Ist der Knopf nicht mehr da, soll sein Hinweis nicht beim nächsten Ausfall wieder auftauchen
    if (!this.shadowRoot.querySelector(".misslungen")) this._misslungen.clear();
  }

  /** Nur wenn sich etwas geändert hat. Sonst verschwände bei jeder Abfrage, worauf gerade jemand drückt. */
  _einsetzen(html) {
    if (html === this._html) return false;
    this.shadowRoot.innerHTML = this._html = html;
    return true;
  }

  _zeile(s, knoepfe = true) {
    const a = s.attributes;
    const unter = [
      a.seit && this._t("seit {0}", "since {0}", this._datum(a.seit)),
      a.pruefzeit === null && this._t("lernt noch, wie oft sich der Wert ändert", "still learning how often the value changes"),
      a.pruefzeit && a.grund === "unveraendert" && this._t("üblich ist höchstens {0} Pause", "usually pauses for {0} at most", this._zeitspanne(a.pruefzeit / 2)),
      a.meldezeit_gelernt && a.farbe === "gelb" && a.grund !== "fehler" && this._t("setzt öfter aus, Meldung erst nach {0}", "often drops out, reported after {0}", this._zeitspanne(a.meldezeit_gelernt)),
      a.grund === "bekannt" && (a.bekannt_bis ? this._t("wieder melden ab {0}", "report again from {0}", this._datum(a.bekannt_bis)) : this._t("bis behoben", "until fixed")),
    ].filter(Boolean);
    return `<div class="reihe"><button class="zeile ${sicher(a.farbe)}" data-id="${sicher(s.entity_id)}"><span class="lampe"></span>
      <span class="text">${sicher(a.meldung)}${unter.length ? `<span class="neben">${sicher(unter.join(" · "))}</span>` : ""}</span>
      <span class="stand">${sicher(this._t(...((a.farbe === "blau" && BLAU[a.grund]) || FARBEN[a.farbe] || ["", ""])))}</span></button>${knoepfe ? this._aktionen(s) : ""}</div>`;
  }

  _knopf(aktion, ziel, text, wahl = "", an) {
    const druck = an === undefined ? "" : `aria-pressed="${an}"`;
    return `<button class="schalter ${an ? "an" : ""}" data-aktion="${aktion}" data-ziel="${sicher(ziel)}" data-wahl="${sicher(wahl)}" ${druck}>${sicher(text)}</button>${this._hinweis(aktion, ziel, wahl)}`;
  }

  /** Steht am Knopf, solange sein letzter Versuch misslungen ist; Vorlesehilfen melden ihn sofort. */
  _hinweis(aktion, ziel, wahl) {
    if (!this._misslungen.has(`${aktion}|${ziel}|${wahl}`)) return "";
    return `<span class="misslungen" role="alert">${this._t("Das hat nicht geklappt. Bitte noch einmal versuchen.", "That did not work. Please try again.")}</span>`;
  }

  _aktionen(s) {
    const { farbe, grund, integration } = s.attributes;
    const id = s.entity_id;
    let knoepfe = "";
    if (grund === "geplant_offline" && s.attributes.nachts_offline) knoepfe = this._zeiten?.gesperrt ? "" : this._knopf("nacht", id, this._t("Nachts doch melden", "Report at night after all"), "nein");
    else if (grund === "bekannt") knoepfe = this._knopf("wieder_melden", id, this._t("Wieder melden", "Report again"));
    else if (farbe === "rot" || farbe === "gelb") {
      const [bekannt, laden] = ["bekannt", "laden"].map((x) => this._frage === `${x}:${id}`);
      knoepfe = this._knopf("fragen", id, this._t("Weiß ich schon", "I know already"), "bekannt", bekannt);
      if (this._zeiten?.neu_laden && integration && this._hass.user?.is_admin) knoepfe += this._knopf("fragen", id, this._t("Neu laden", "Reload"), "laden", laden);
      if (bekannt) knoepfe += `</div><div class="aktionen">${DAUERN.map(([, de, en], i) => this._knopf("bestaetigen", id, this._t(de, en), i)).join("")}`;
      if (laden) {
        knoepfe += `</div><div class="aktionen">${this._knopf("integration_neu_laden", id, this._t("Ja, {0} neu laden", "Yes, reload {0}", integration))}${this._knopf("fragen", id, this._t("Abbrechen", "Cancel"), "laden")}`;
      }
    }
    return knoepfe && `<div class="aktionen">${knoepfe}</div>`;
  }

  _nachfragen() {
    const liste = this._zeiten?.nachfragen ?? [];
    if (!liste.length || this._zeiten.gesperrt) return "";
    const zeilen = liste.map(
      (f) => `<div class="geraet"><b>${sicher(f.name)}</b><div class="neben">${sicher(this._t("offline von {0} bis {1}", "offline from {0} to {1}", this._datum(f.von), this._datum(f.bis)))}</div>
        <div class="aktionen">${this._knopf("nacht", f.entity_id, this._t("Ja, ist normal", "Yes, that is normal"), "ja")}${this._knopf("nacht", f.entity_id, this._t("Nein, melden", "No, report it"), "nein")}</div></div>`,
    );
    const alle = liste.length > 1 ? `<div class="aktionen">${this._knopf("nacht", "", this._t("Für alle {0}: ist normal", "For all {0}: that is normal", liste.length), "ja")}</div>` : "";
    return `<section class="reihe"><h2>${this._t("Ist das nachts normal?", "Is this normal at night?")}</h2>${zeilen.join("")}${alle}</section>`;
  }

  _neueGeraete() {
    const liste = this._zeiten?.neue_geraete ?? [];
    if (!liste.length || !this._hass.user?.is_admin) return "";
    const zeilen = liste.map(
      (g) => `<div class="geraet"><b>${sicher(g.name)}</b><div class="neben">${sicher(g.integration)}</div><div class="aktionen">${this._knopf(
        "geraet", g.geraet, this._t("In „{0}“ aufnehmen", "Add to “{0}”", g.profil), "ja",
      )}${this._knopf("geraet", g.geraet, this._t("Ausblenden", "Hide"), "nein")}</div></div>`,
    );
    return `<section><h2>${this._t("Neue Geräte ohne Überwachung", "New devices not monitored")}</h2>${zeilen.join("")}</section>`;
  }

  /** 4200 → „1 h 10 min“, 7200 → „2 h“, 20 → „1 min“; ohne bekannte Dauer „–“ */
  _zeitspanne(sek) {
    if (sek == null || !(sek >= 0)) return "–";
    const min = Math.round(sek / 60);
    if (min < 60) return `${sek ? Math.max(min, 1) : 0} min`;
    const h = Math.floor(min / 60);
    return h < 48 ? `${h} h${min % 60 ? ` ${min % 60} min` : ""}` : this._t("{0} Tage", "{0} days", Math.round(h / 24));
  }

  _ausfallTeil() {
    const { seit, ampeln = [] } = this._zeiten?.ausfaelle ?? {};
    if (!seit) return this._fehler && this._ansicht === "ausfaelle" ? `<section><h2>${this._t("Ausfälle der letzten 30 Tage", "Outages in the last 30 days")}</h2><div class="neben">${this._t("Der Verlauf ist gerade nicht erreichbar.", "The history is not available right now.")}</div></section>` : "";
    const titel = `<h2>${this._t("Ausfälle der letzten 30 Tage", "Outages in the last 30 days")}</h2>
      <div class="neben">${this._t("Aufgezeichnet seit {0}. Folgeausfälle zählen nicht.", "Recorded since {0}. Consequences do not count.", this._datum(seit))}</div>`;
    if (!ampeln.length) return `<section>${titel}<p>${this._t("Bisher kein Ausfall.", "No outages so far.")}</p></section>`;
    const klappen = ampeln.map((a, i) => {
      const gleiche = ampeln.slice(0, i).filter((b) => b.name === a.name).length; // zwei Ampeln dürfen gleich heißen
      const anzahl = a.anzahl === 1 ? this._t("1 Ausfall", "1 outage") : this._t("{0} Ausfälle", "{0} outages", a.anzahl);
      const kopf = `<span class="text">${sicher(a.name)}<span class="neben">${sicher([anzahl, this._t("zusammen {0}", "{0} in total", this._zeitspanne(a.dauer)), a.laeuft && this._t("läuft noch", "ongoing")].filter(Boolean).join(" · "))}</span></span>`;
      const zeilen = a.ausfaelle.map((x) => {
        // Reicht er weiter zurück als die 30 Tage, zählt nur der Teil darin. Wann er wirklich begann, steht darunter
        const frueher = x.beginn ? `<span class="neben">${sicher(this._t("begann schon am {0}", "had already started on {0}", this._datum(x.beginn)))}</span>` : "";
        return `<div class="zeile-text"><span class="text">${sicher(this._datum(x.von))}${frueher}</span><span class="stand">${x.bis ? this._zeitspanne(x.dauer) : this._t("läuft noch", "ongoing")}</span></div>`;
      });
      return this._klappe(`v:${a.name}${gleiche ? `:${gleiche}` : ""}`, kopf, `<div class="liste">${zeilen.join("")}</div>`);
    });
    return `<section>${titel}${klappen.join("")}</section>`;
  }

  _ampeln() {
    const ampeln = this._stand.filter((s) => s?.attributes.farbe && Array.isArray(s.attributes.ziel));
    return ampeln.sort((a, b) => RANG[a.attributes.farbe] - RANG[b.attributes.farbe] || a.attributes.meldung.localeCompare(b.attributes.meldung));
  }

  /** Die Hauptampel: eine Farbe und eine kurze Meldung für alles zusammen. */
  _lage(ampeln) {
    const zahl = Object.fromEntries(Object.keys(RANG).map((f) => [f, ampeln.filter((s) => s.attributes.farbe === f).length]));
    const ha = this._hass.states[this._finde("home_assistant")];
    let farbe = "gruen", titel = this._t("Alles in Ordnung", "Everything is fine");
    if (this._hass.connected === false) [farbe, titel] = ["grau", this._t("Keine Verbindung", "Not connected")];
    else if (!ampeln.length) [farbe, titel] = ["grau", this._geladen() ? this._t("Noch keine Ampel", "No lights yet") : this._t("Ausfallwächter ist noch nicht bereit", "Ausfallwächter is not ready yet")];
    else if (zahl.rot) [farbe, titel] = ["rot", zahl.rot === 1 ? this._t("1 Ausfall", "1 outage") : this._t("{0} Ausfälle", "{0} outages", zahl.rot)];
    else if (zahl.gelb) [farbe, titel] = ["gelb", this._t("{0} gestört", "{0} disturbed", zahl.gelb)];
    else if (zahl.grau || (ha && !["laeuft", "unavailable"].includes(ha.state))) [farbe, titel] = ["grau", this._t("Home Assistant läuft an", "Home Assistant is starting up")];
    else if (!zahl.gruen) [farbe, titel] = ["blau", this._t("Wird gerade nicht geprüft", "Not being checked")];
    return { farbe, titel, zahl, ha };
  }

  _klein() {
    const ampeln = this._ampeln();
    const { farbe, titel, zahl } = this._lage(ampeln);
    const betroffen = ampeln.filter((s) => s.attributes.farbe === farbe && ["rot", "gelb"].includes(farbe));
    if (this._ansicht === "kachel") {
      const text = betroffen.length
        ? this._t("seit {0}", "since {0}", this._datum(betroffen.map((s) => s.attributes.seit).filter(Boolean).sort().pop() ?? Date.now()))
        : this._t("{0} überwacht", "{0} monitored", ampeln.length);
      return `<button class="klein kachel ${farbe}"><span class="lampe"></span><span class="text"><b>${sicher(titel)}</b><span class="neben">${sicher(text)}</span></span></button>`;
    }
    const zeilen = betroffen.slice(0, 3).map((s) => `<span class="neben">${sicher(s.attributes.meldung)}</span>`);
    if (betroffen.length > 3) zeilen.push(`<span class="neben">${this._t("und {0} weitere", "and {0} more", betroffen.length - 3)}</span>`);
    if (farbe !== "blau" && zahl.blau) zeilen.push(`<span class="neben">${this._t("{0} ohne Alarm", "{0} without alarm", zahl.blau)}</span>`);
    if (this._ansicht === "leiste") {
      return `<button class="klein leiste ${farbe}"><span class="lampe"></span><span class="text"><b>${sicher(titel)}</b></span>${this._zahlen(ampeln)}</button>`;
    }
    if (this._ansicht === "ring") {
      return `<button class="klein ring ${farbe}">${this._ring(zahl, ampeln.length)}<span class="text"><b>${sicher(titel)}</b>${zeilen.join("")}</span></button>`;
    }
    const hinweis = this._t("Zeigt den Zustand von {0} überwachten Geräten und Werten. Antippen für Einzelheiten.", "Shows the state of {0} monitored devices and values. Tap for details.", ampeln.length);
    return `<button class="klein flaeche ${farbe}"><span class="neben">${sicher(this._titel || "Status")}</span><b>${sicher(titel)}</b>${zeilen.join("")}
      <span class="neben hinweis">${hinweis}</span></button>`;
  }

  /** Anteile der Farben. Auch eine einzige rote Ampel unter hundert bleibt sichtbar. */
  _ring(zahl, gesamt) {
    const farben = Object.keys(RANG).filter((f) => zahl[f]);
    const roh = farben.map((f) => Math.max(zahl[f] / gesamt, 0.04));
    const summe = roh.reduce((a, b) => a + b, 0);
    const luecke = farben.length > 1 ? 1.5 : 0;
    let ab = 0;
    const boegen = farben.map((f, i) => {
      const anteil = (roh[i] / summe) * 100;
      const bogen = `<circle class="${f}" cx="50" cy="50" r="42" pathLength="100" stroke-dasharray="${anteil - luecke} ${100 - anteil + luecke}" stroke-dashoffset="${-ab}"/>`;
      ab += anteil;
      return bogen;
    });
    const wort = farben.map((f) => `${zahl[f]} ${this._t(...ZAHLWORT[f])}`).join(", ");
    return `<svg viewBox="0 0 100 100" role="img" aria-label="${sicher(wort)}"><g transform="rotate(-90 50 50)"><circle class="bahn" cx="50" cy="50" r="42"/>${boegen.join("")}</g>
      <text x="50" y="59">${gesamt}</text></svg>`;
  }

  _reiterTeil() {
    const reiter = Object.entries(REITER).map(
      ([wert, paar]) => `<button class="schalter ${this._ansicht === wert ? "an" : ""}" data-reiter="${wert}" aria-pressed="${this._ansicht === wert}">${this._t(...paar)}</button>`,
    );
    const glas = this._design === "glas";
    return `<div class="leitung"><nav class="reiter">${reiter.join("")}</nav><button class="schalter ${glas ? "an" : ""}" data-design aria-pressed="${glas}">${this._t(...DESIGNS.glas)}</button></div>`;
  }

  /** Was gerade nicht lernt: Integrationen ohne Profil und Profile auf Manuell oder Aus. */
  _offenTeil(eigeneKarte = false) {
    const alle = this._zeiten?.ohne_profil ?? [];
    const admin = this._hass.user?.is_admin;
    const versteckt = alle.filter((i) => i.ausgeblendet);
    const profile = this._ids
      .filter((id) => id.startsWith("switch."))
      .map((id) => this._hass.states[id])
      .filter((s) => ["manuell", "aus"].includes(s?.attributes.betrieb));
    const titel = `<h2>${this._t("Nicht angelernt", "Not learning")}</h2>`;
    const integration = (i) => `<div class="zeile-text ${i.ausgeblendet ? "blass" : ""}"><span class="text">${sicher(i.name)}<span class="neben">${sicher(
      `${this._t("Noch in keinem Profil", "Not in any profile yet")} · ${this._t("Geräte: {0}", "Devices: {0}", i.geraete)}`,
    )}</span></span>${admin ? this._knopf("ausblenden", i.domain, i.ausgeblendet ? this._t("Wieder zeigen", "Show again") : this._t("Ausblenden", "Hide"), i.ausgeblendet ? "nein" : "ja") : ""}</div>`;
    const zeilen = [
      ...profile.map((s) => {
        const name = this._ids.map((id) => this._hass.states[id]?.attributes).find((a) => a?.profil && this._gleichesProfil(s, a.profil))?.profil;
        return `<button class="zeile" data-id="${sicher(s.entity_id)}"><span class="text">${sicher(name ?? s.attributes.friendly_name ?? s.entity_id)}</span>
          <span class="stand">${this._t(...BETRIEB[s.attributes.betrieb])}</span></button>`;
      }),
      ...alle.filter((i) => !i.ausgeblendet || this._versteckte).map(integration),
    ];
    const mehr = versteckt.length
      ? `<div class="aktionen"><button class="schalter" data-versteckte aria-pressed="${Boolean(this._versteckte)}">${this._t("Ausgeblendete: {0}", "Hidden: {0}", versteckt.length)}</button></div>`
      : "";
    if (!zeilen.length) {
      if (!eigeneKarte) return "";
      return this._zeiten ? `<section>${titel}<p>${this._t("Alles wird angelernt.", "Everything is learning.")}</p>${mehr}</section>` : "";
    }
    const hinweis = alle.some((i) => !i.ausgeblendet)
      ? `<div class="neben">${this._t(
          "Anlernen unter Einstellungen → Geräte & Dienste → Ausfallwächter → Profil hinzufügen.",
          "To start learning: Settings → Devices & services → Ausfallwächter → Add profile.",
        )}</div>`
      : "";
    return `<section class="offen reihe">${titel}${hinweis}${zeilen.join("")}${mehr}</section>`;
  }

  /** Gehört der Schalter zu diesem Profil? Beide hängen am selben Gerät. */
  _gleichesProfil(schalter, profil) {
    const geraet = this._hass.entities?.[schalter.entity_id]?.device_id;
    return geraet && this._ids.some((id) => this._hass.entities[id]?.device_id === geraet && this._hass.states[id]?.attributes.profil === profil);
  }

  /** Nach einem Neustart stehen die Ampeln erst einmal ohne Farbe als „nicht verfügbar“ da. */
  _geladen() {
    return !this._stand.some((s) => s?.state === "unavailable");
  }

  _leer() {
    if (!this._geladen()) return `<section><b>${this._t("Ausfallwächter ist noch nicht bereit", "Ausfallwächter is not ready yet")}</b></section>`;
    return `<section><b>${this._t("Noch keine Ampel", "No lights yet")}</b><div class="neben">${this._t(
      "Lege unter Einstellungen → Geräte & Dienste → Ausfallwächter ein Profil an.",
      "Add a profile under Settings → Devices & services → Ausfallwächter.",
    )}</div></section>`;
  }

  /** Ampeln je Integration (oder Profil), Gruppen mit Ausfällen zuerst. */
  _gruppiert(ampeln, nachProfil = false) {
    const gruppen = new Map();
    for (const s of ampeln) {
      const name = nachProfil ? s.attributes.profil : s.attributes.integration || this._t("Ohne Integration", "No integration");
      gruppen.set(name, [...(gruppen.get(name) ?? []), s]);
    }
    const rang = (liste) => Math.min(RANG[liste[0].attributes.farbe], 2); // die Ampeln selbst sind schon sortiert
    return [...gruppen].sort(([a, x], [b, y]) => rang(x) - rang(y) || a.localeCompare(b));
  }

  _kachelTeil() {
    const ampeln = this._ampeln();
    if (!ampeln.length) return this._leer();
    const gruppen = this._gruppiert(ampeln);
    const kacheln = gruppen.map(
      ([name, liste]) => `<button class="${sicher(liste[0].attributes.farbe)}" data-kachel="${sicher(name)}" aria-expanded="${this._kachel === name}">
        <span>${sicher(name)}</span>${this._zahlen(liste)}</button>`,
    );
    const offen = gruppen.find(([name]) => name === this._kachel);
    const liste = offen ? `<div class="auf"><h2>${sicher(offen[0])}</h2><div class="liste">${offen[1].map((s) => this._zeile(s)).join("")}</div></div>` : "";
    return `<section><h2>${this._t("Integrationen", "Integrations")}</h2><div class="kacheln">${kacheln.join("")}</div>${liste}</section>`;
  }

  _rasterTeil() {
    const ampeln = this._ampeln();
    if (!ampeln.length) return this._leer();
    const zeichen = { rot: "!", gelb: "–" }; // nicht nur an der Farbe zu erkennen
    const felder = this._gruppiert(ampeln).map(([name, liste]) => {
      const punkte = liste.map((s) => {
        const text = sicher(s.attributes.meldung);
        return `<button class="${sicher(s.attributes.farbe)}" data-id="${sicher(s.entity_id)}" title="${text}" aria-label="${text}">${zeichen[s.attributes.farbe] ?? ""}</button>`;
      });
      return `<div class="feld"><div class="neben">${sicher(name)}</div><div class="punkte">${punkte.join("")}</div></div>`;
    });
    const farben = Object.keys(RANG).filter((f) => ampeln.some((s) => s.attributes.farbe === f));
    const legende = farben.map((f) => `<span class="${f}"><i></i>${f === "blau" ? this._t("Ohne Alarm", "No alarm") : this._t(...FARBEN[f])}</span>`);
    return `<section>${felder.join("")}<div class="legende neben">${legende.join("")}</div></section>`;
  }

  /** Je Ampel 30 Kästchen, eins pro Tag. Der rote Anteil zeigt, wie lange sie an dem Tag rot war. Grau: gar nicht überwacht. */
  _achseTeil() {
    const titel = `<h2>${this._t("Letzte 30 Tage", "Last 30 days")}</h2>`;
    const achse = this._zeiten?.ausfaelle?.zeitachse;
    const ampeln = this._ampeln();
    if (!ampeln.length) return this._leer();
    if (!achse) return this._fehler ? `<section>${titel}<div class="neben">${this._t("Der Verlauf ist gerade nicht erreichbar.", "The history is not available right now.")}</div></section>` : "";
    const l = this._sprache();
    const [jahr, monat, tag] = achse.heute.split("-").map(Number);
    const tage = Array.from({ length: TAGE }, (_, i) => new Date(Date.UTC(jahr, monat - 1, tag - TAGE + 1 + i)));
    const datum = new Intl.DateTimeFormat(l, { day: "2-digit", month: "2-digit", timeZone: "UTC" });
    // Abgerundet, damit 100 % wirklich „kein Ausfall“ heißt
    const prozent = (q) => new Intl.NumberFormat(l, { style: "percent", maximumFractionDigits: 1 }).format(Math.floor(q * 1000) / 1000);
    const zeile = (s) => {
      const a = achse.ampeln[s.entity_id];
      const kaestchen = tage.map((d, i) => {
        const rot = a.tage[i];
        if (a.lernt || (!rot && a.ohne.includes(i))) return `<i class="ohne" title="${datum.format(d)}"></i>`;
        const text = `${datum.format(d)}: ${rot ? this._zeitspanne(rot) : this._t("kein Ausfall", "no outage")}`;
        return `<i title="${sicher(text)}">${rot ? `<u style="height:${Math.min(Math.max((rot / 86400) * 100, 25), 100)}%"></u>` : ""}</i>`;
      });
      return `<button data-id="${sicher(s.entity_id)}"><span class="oben"><span class="text">${sicher(a.name)}</span>
        <span class="stand">${a.lernt ? this._t(...BLAU.lernt) : a.quote == null ? "–" : prozent(a.quote)}</span></span><span class="tage" aria-hidden="true">${kaestchen.join("")}</span></button>`;
    };
    const da = ampeln.filter((s) => achse.ampeln[s.entity_id]);
    const quote = (s) => achse.ampeln[s.entity_id].quote ?? 1; // ohne überwachte Zeit gibt es keine
    const schlecht = da.filter((s) => !achse.ampeln[s.entity_id].lernt && Object.keys(achse.ampeln[s.entity_id].tage).length).sort((a, b) => quote(a) - quote(b));
    const gut = da.filter((s) => !schlecht.includes(s));
    const block = (liste) => `<div class="achse">${liste.map(zeile).join("")}<div class="enden"><span>${datum.format(tage[0])}</span><span>${this._t("heute", "today")}</span></div></div>`;
    const legende = `<div class="legende neben"><span class="gruen"><i></i>${this._t("Kein Ausfall", "No outage")}</span><span class="rot"><i></i>${this._t("Ausfall", "Outage")}</span>
      <span><i class="ohne"></i>${this._t("Nicht überwacht", "Not monitored")}</span></div>`;
    const prozente = `<div class="neben">${this._t("Prozent: Anteil der überwachten Zeit ohne Ausfall", "Percentage: share of monitored time without an outage")}</div>`;
    return `<section>${titel}${prozente}${schlecht.length ? block(schlecht) : `<p>${this._t("Bisher kein Ausfall.", "No outages so far.")}</p>`}${
      gut.length ? this._klappe("z:gut", `<span class="text">${this._t("Ohne Ausfall", "Without outages")}</span><span class="stand">${gut.length}</span>`, block(gut)) : ""
    }${legende}</section>`;
  }

  _ampelTeil() {
    const ampeln = this._ampeln();
    const { farbe, titel, zahl, ha } = this._lage(ampeln);
    if (!ampeln.length) return this._leer() + this._offenTeil();
    if (this._filter && !zahl[this._filter]) this._filter = null; // die letzte dieser Farbe ist weg
    const neueste = ampeln.filter((s) => s.attributes.farbe === farbe).map((s) => s.attributes.seit).filter(Boolean).sort().pop();
    const lauf = ha ? `Home Assistant: ${this._hass.formatEntityState?.(ha) ?? ha.state}` : "";
    const unter = [neueste && this._t("zuletzt seit {0}", "latest since {0}", this._datum(neueste)), lauf].filter(Boolean).join(" · ");
    // Grau gibt es nur kurz nach dem Start, danach braucht es dafür keinen Platz
    const runden = Object.keys(RANG).filter((f) => f !== "grau" || zahl.grau).map((f) => {
      const wort = f === "blau" ? this._t("Ohne Alarm", "No alarm") : this._t(...FARBEN[f]);
      return `<button class="${f} ${zahl[f] ? "" : "leer"}" data-filter="${zahl[f] ? f : ""}" aria-pressed="${this._filter === f}"><b>${zahl[f]}</b>${wort}</button>`;
    });
    let html = `<div><div class="kopf ${farbe}"><span class="lampe"></span><div><b>${sicher(titel)}</b><span class="neben">${sicher(unter)}</span></div></div>
      <div class="runden">${runden.join("")}</div></div>`;
    if (this._filter) {
      const liste = ampeln.filter((s) => s.attributes.farbe === this._filter);
      return `${html}<section><div class="wahl"><h2>${this._t("Nur diese Farbe", "This colour only")}</h2><div>
        <button class="schalter" data-filter="">${this._t("Alle zeigen", "Show all")}</button></div></div>
        <div class="liste">${liste.map((s) => this._zeile(s)).join("")}</div></section>`;
    }
    const auffaellig = ampeln.filter((s) => ["rot", "gelb"].includes(s.attributes.farbe));
    if (auffaellig.length) {
      html += `<section><h2>${this._t("Auffällig", "Needs attention")}</h2><div class="liste">${auffaellig.map((s) => this._zeile(s)).join("")}</div></section>`;
    }
    html += this._nachfragen() + this._neueGeraete() + this._offenTeil();
    const nachProfil = this._gruppen === "profil";
    const klappen = this._gruppiert(ampeln, nachProfil).map(([name, liste]) => this._gruppe(name, liste, nachProfil));
    const knopf = (wert, text) =>
      `<button class="schalter ${this._gruppen === wert ? "an" : ""}" data-gruppen="${wert}" aria-pressed="${this._gruppen === wert}">${text}</button>`;
    return `${html}<section><div class="wahl"><h2>${this._t("Übersicht", "Overview")}</h2><div>${knopf(
      "integration",
      this._t("Integrationen", "Integrations"),
    )}${knopf("profil", this._t("Profile", "Profiles"))}</div></div>${klappen.join("")}</section>`;
  }

  /** Anzahl je Farbe in farbigen Kästchen, vorgelesen als „2 rot“, „40 grün“. */
  _zahlen(liste) {
    const teile = Object.keys(RANG).map((farbe) => {
      const n = liste.filter((s) => s.attributes.farbe === farbe).length;
      return n ? `<span class="${farbe}" role="img" aria-label="${n} ${this._t(...ZAHLWORT[farbe])}" title="${n} ${this._t(...ZAHLWORT[farbe])}">${n}</span>` : "";
    });
    return `<span class="zahlen">${teile.join("")}</span>`;
  }

  /** Modus und Lernstand eines Profils. */
  _lernen(schalter) {
    const { modus, lernt, naechster_schritt: wann } = this._hass.states[schalter].attributes;
    if (!modus) return "";
    const frage = this._frage === `neu:${schalter}`;
    const stand = {
      wahl: ["beobachtet, wählt die aktivsten Werte am {0}", "watching, picks the most active values on {0}"],
      lernen: ["beobachtet, Zeiten stehen am {0} fest", "watching, times will be set on {0}"],
      runde: ["angelernt, nächste Kontrolle am {0}", "learned, next check on {0}"],
    }[lernt];
    const text = modus === "manuell" ? this._t("Es gelten nur deine eigenen Angaben.", "Only your own settings apply.")
      : stand ? this._t(...stand, this._datum(wann)) : this._t("Für dieses Profil gibt es nichts zu lernen.", "There is nothing to learn for this profile.");
    const zeiten = modus === "manuell" ? this._stellen(schalter) : "";
    if (this._zeiten?.gesperrt) return `<div class="reihe lernstand"><div class="neben">${sicher(text)}</div>${zeiten}</div>`;
    let knoepfe = this._knopf("lernmodus", schalter, this._t("Lernen", "Learning"), "lernen", modus === "lernen")
      + this._knopf("lernmodus", schalter, this._t("Manuell", "Manual"), "manuell", modus === "manuell");
    if (stand && modus === "lernen") knoepfe += this._knopf("fragen", schalter, this._t("Neu anlernen", "Learn again"), "neu", frage);
    if (frage) {
      knoepfe += `</div><div class="aktionen">${this._knopf("neu_anlernen", schalter, this._t("Ja, Gelerntes vergessen", "Yes, forget what was learned"))}${this._knopf("fragen", schalter, this._t("Abbrechen", "Cancel"), "neu")}`;
    }
    return `<div class="reihe lernstand"><div class="neben">${sicher(text)}</div><div class="aktionen">${knoepfe}</div>${zeiten}</div>`;
  }

  /** Zeiten eines manuellen Profils mit − und + verstellen, dann speichern. */
  _stellen(schalter) {
    const a = this._hass.states[schalter].attributes;
    const entwurf = this._entwurf[schalter] ?? {};
    const zeile = (name, de, en) => {
      if (a[name] == null) return "";
      const wert = entwurf[name] ?? a[name];
      if (this._zeiten?.gesperrt) return `<div class="stellen"><span class="text">${this._t(de, en)}</span><b>${sicher(this._lang(a[name]))}</b></div>`;
      return `<div class="stellen"><span class="text">${this._t(de, en)}</span>
        ${this._knopf("stellen", schalter, "−", `${name}:-1`)}<b>${sicher(this._lang(wert))}</b>${this._knopf("stellen", schalter, "+", `${name}:1`)}</div>`;
    };
    const geaendert = !this._zeiten?.gesperrt && Object.keys(entwurf).some((n) => entwurf[n] !== a[n]);
    return zeile("meldezeit", "Ausfall melden nach", "Report an outage after") + zeile("stillstand", "Stillstand erlaubt bis", "Standstill allowed up to")
      + (geaendert ? `<div class="aktionen">${this._knopf("zeiten", schalter, this._t("Speichern", "Save"))}${this._knopf("verwerfen", schalter, this._t("Verwerfen", "Discard"))}</div>` : "");
  }

  /** 5400 → „1 h 30 min“ */
  _lang(sek) {
    const teile = [[Math.floor(sek / 86400), this._t("Tage", "days")], [Math.floor(sek / 3600) % 24, "h"], [Math.floor(sek / 60) % 60, "min"], [Math.round(sek) % 60, "s"]];
    return teile.filter(([n]) => n).map(([n, e]) => `${n} ${e}`).join(" ") || this._t("sofort", "at once");
  }

  _gruppe(name, liste, nachProfil) {
    const geraet = nachProfil && this._hass.entities?.[liste[0].entity_id]?.device_id;
    const schalter = geraet && this._ids.find((id) => id.startsWith("switch.") && this._hass.entities[id]?.device_id === geraet);
    const an = schalter && this._hass.states[schalter]?.state === "on";
    const knopf = schalter && !this._zeiten?.gesperrt
      ? `<button class="schalter" data-schalter="${sicher(schalter)}" aria-pressed="${an}" aria-label="${sicher(
          this._t("Überwachung {0}", "Monitoring {0}", name),
        )}">${an ? this._t("An", "On") : this._t("Aus", "Off")}</button>`
      : "";
    // Meldet Home Assistant doch noch den gewünschten Zustand, passt der Hinweis nicht mehr und verschwindet
    const hinweis = schalter ? this._hinweis("schalten", schalter, this._schaltdienst(schalter)) : "";
    const betrieb = schalter && BETRIEB[this._hass.states[schalter]?.attributes.betrieb];
    const kopf = `<span class="text">${sicher(name)}${betrieb ? `<span class="neben">${this._t(...betrieb)}</span>` : ""}</span>${this._zahlen(liste)}${knopf}${hinweis}`;
    return this._klappe(`${nachProfil ? "p" : "g"}:${name}`, kopf, `<div class="liste">${schalter ? this._lernen(schalter) : ""}${liste.map((s) => this._zeile(s, false)).join("")}</div>`, hinweis && "umbruch");
  }

  _ladeTeil() {
    const titel = `<h2>${this._t("Ladezeiten nach dem Start", "Loading times after startup")}</h2>`;
    const { laufend, verlauf = [] } = this._zeiten ?? {};
    const starts = [...(laufend?.integrationen.length ? [{ ...laufend, laufend: true }] : []), ...verlauf];
    if (!starts.length) {
      if (!this._zeiten && !this._fehler) return `<section>${titel}</section>`; // die erste Antwort steht noch aus
      const text = this._fehler
        ? this._t("Die Ladezeiten sind gerade nicht erreichbar.", "Loading times are not available right now.")
        : this._t("Gemessen wird ab dem nächsten Start von Home Assistant.", "Measuring begins with the next start of Home Assistant.");
      return `<section>${titel}<div class="neben">${text}</div></section>`;
    }
    return `<section>${titel}${starts.map((s) => this._start(s)).join("")}</section>`;
  }

  /** Gemessen wird je Eintrag. Gezeigt wird je Integration, darin ihre Geräte, darin die Werte. */
  _ladeBaum(eintraege) {
    const baum = new Map();
    for (const e of eintraege) {
      const domain = e.domain ?? "";
      const name = this._zeiten.namen?.[domain] ?? e.name;
      if (!baum.has(domain)) baum.set(domain, { key: domain, name: name || this._t("Ohne Integration", "No integration"), werte: [], geraete: new Map() });
      const { werte, geraete } = baum.get(domain);
      werte.push(...e.werte);
      for (const w of e.werte) {
        const key = `${e.name}|${w.geraet ?? w.entity_id}`;
        if (!geraete.has(key)) geraete.set(key, { key, name: w.geraet ?? w.name, titel: e.name.startsWith(`${name} `) ? e.name.slice(name.length + 1) : e.name, werte: [] });
        geraete.get(key).werte.push(w);
      }
    }
    const messen = (x) => {
      const dauern = x.werte.map((w) => w.dauer).filter((d) => d != null);
      return { ...x, dauer: dauern.length ? Math.max(...dauern) : null, offen: x.werte.length - dauern.length };
    };
    // Was gar nichts geliefert hat, steht oben, darunter das Langsamste zuerst
    const sortiert = (liste) =>
      liste.map(messen).sort((a, b) => (a.dauer != null) - (b.dauer != null) || b.dauer - a.dauer || a.name.localeCompare(b.name));
    return sortiert([...baum.values()]).map((i) => {
      // Ein einzelner Wert steht selbst da, etwa ein Helfer, der nur an einem fremden Gerät hängt
      const geraete = sortiert([...i.geraete.values()].map((g) => (g.werte.length > 1 ? g : { ...g, name: g.werte[0].name, geraet: g.name })));
      const doppelt = (g) => geraete.filter((x) => x.name === g.name).length > 1;
      const titel = (g) => (g.geraet && !g.name.startsWith(g.geraet) ? g.geraet : doppelt(g) && g.titel !== g.name ? g.titel : "");
      return { ...i, geraete: geraete.map((g) => ({ ...g, titel: titel(g) })) };
    });
  }

  _start(s) {
    const laengste = Math.max(s.dauer ?? 0, s.gestartet ?? 0, 0.1);
    const balken = (dauer) =>
      `<span class="balken" aria-hidden="true">${dauer == null ? "" : `<i style="width:${Math.min((dauer / laengste) * 100, 100)}%"></i>`}${
        s.gestartet == null ? "" : `<s style="left:calc(${(s.gestartet / laengste) * 100}% - 1px)"></s>`
      }</span>`;
    const zeit = (x) =>
      x.dauer == null
        ? `<span class="zeit ${s.laufend ? "" : "fehlt"}">${s.laufend ? this._t("lädt …", "loading …") : this._t("kein Wert", "no value")}</span>`
        : `<span class="zeit">${this._dauer(x.dauer)}</span>`;
    const zeile = (x, name = x.name) => {
      const teils = x.offen && x.dauer != null && this._t("{0} von {1} ohne Wert", "{0} of {1} without a value", x.offen, x.werte.length);
      const neben = [x.titel, teils].filter(Boolean).join(" · ");
      return `<span class="text">${sicher(name)}${neben ? `<span class="neben">${sicher(neben)}</span>` : ""}${balken(x.dauer)}</span>${zeit(x)}`;
    };
    const wert = (w, inhalt) => `<button class="zeile wert" data-id="${sicher(w.entity_id)}">${inhalt}</button>`;
    // Was schon in der Überschrift steht, muss nicht in jeder Zeile noch einmal stehen
    const werte = ({ name, werte }) =>
      `<div class="liste">${werte.map((w) => wert(w, zeile(w, w.name.startsWith(`${name} `) ? w.name.slice(name.length + 1) : w.name))).join("")}</div>`;
    const integration = (i) => {
      const key = `${s.beginn}:${i.key}`;
      const geraet = (g) => (g.werte.length > 1 ? this._klappe(`w:${key}:${g.key}`, zeile(g), () => werte(g)) : wert(g.werte[0], zeile(g)));
      return this._klappe(`i:${key}`, zeile(i), () => (i.geraete.length > 1 ? `<div class="baum">${i.geraete.map(geraet).join("")}</div>` : werte(i)));
    };
    const angaben = [
      s.laufend ? this._t("Messung läuft", "Measuring") : this._t("alles da nach {0}", "all there after {0}", this._dauer(s.dauer)),
      s.gestartet != null && this._t("Home Assistant bereit nach {0}", "Home Assistant ready after {0}", this._dauer(s.gestartet)),
      s.offen && !s.laufend && this._t("{0} ohne Wert", "{0} without a value", s.offen),
    ];
    if (s.offen && !s.laufend) angaben[0] = this._t("letzter Wert nach {0}", "last value after {0}", this._dauer(s.dauer));
    const kopf = `<span class="text">${sicher(this._datum(s.beginn, true))}<span class="neben">${sicher(angaben.filter(Boolean).join(" · "))}</span></span>`;
    const innen = () => {
      const legende = s.gestartet == null ? "" : `<div class="neben" style="padding:0 4px 8px">${this._t("Senkrechter Strich: Home Assistant ist bereit.", "Vertical line: Home Assistant is ready.")}</div>`;
      let baum = legende + this._ladeBaum(s.integrationen).map(integration).join("");
      if (s.ausgenommen?.length) {
        const liste = s.ausgenommen.map(
          (w) => `<button class="zeile wert" data-id="${sicher(w.entity_id)}"><span class="text">${sicher(w.name)}<span class="neben">${sicher(
            this._t(...(AUSNAHME[w.grund] ?? [w.grund, w.grund])),
          )}</span></span>${w.dauer == null ? "" : zeit(w)}</button>`,
        );
        baum += this._klappe(`a:${s.beginn}`, `<span class="text">${this._t("Nicht bewertet", "Not rated")}</span><span class="stand">${liste.length}</span>`, `<div class="liste">${liste.join("")}</div>`);
      }
      return `<div class="baum">${baum}</div>`;
    };
    return this._klappe(`s:${s.beginn}`, kopf, innen);
  }
}

/** Seite in der Seitenleiste: Kopfzeile von Home Assistant und darunter das Board. */
class AusfallwaechterSeite extends HTMLElement {
  connectedCallback() {
    if (this._board) return;
    this.attachShadow({ mode: "open" }).innerHTML = `<style>
      :host { display: block; min-height: 100vh; background: var(--primary-background-color); }
      header { position: sticky; top: 0; z-index: 2; display: flex; align-items: center; height: var(--header-height, 56px); padding: 0 12px;
        background: var(--app-header-background-color, var(--primary-color)); color: var(--app-header-text-color, #fff); font-size: 1.25rem; }
      header span { margin-left: 12px; }
      </style><header><ha-menu-button></ha-menu-button><span>Ausfallwächter</span></header>`;
    this._menu = this.shadowRoot.querySelector("ha-menu-button");
    this._board = document.createElement("ausfallwaechter-board");
    this._board.seite = true;
    this.shadowRoot.append(this._board);
    this._weitergeben();
  }

  set hass(hass) {
    this._hass = hass;
    this._weitergeben();
  }

  set narrow(narrow) {
    this._narrow = narrow;
    this._weitergeben();
  }

  _weitergeben() {
    if (!this._board || !this._hass) return;
    this._menu.hass = this._hass;
    this._menu.narrow = this._narrow;
    this._board.hass = this._hass;
  }
}

if (!customElements.get("ausfallwaechter-board")) {
  customElements.define("ausfallwaechter-board", AusfallwaechterBoard);
  customElements.define("ausfallwaechter-seite", AusfallwaechterSeite);
  (window.customCards ||= []).push({
    type: "ausfallwaechter-board",
    name: "Ausfallwächter",
    description: "Ampeln und Ladezeiten / Lights and loading times",
  });
}
