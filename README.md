<h1>
  <a href="https://lop888.github.io/ausfallwaechter/">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/lop888/ausfallwaechter/main/images/titel-dunkel.svg">
      <img src="https://raw.githubusercontent.com/lop888/ausfallwaechter/main/images/titel-hell.svg" width="100%" alt="Ausfallwächter – Was ist ausgefallen, seit wann, und was ist nur die Folge?">
    </picture>
  </a>
</h1>

Home-Assistant-Integration, die Integrationen, Geräte und einzelne Entitäten überwacht und jede mit
einer **Ampel** zeigt: Was ist ausgefallen, seit wann, und was ist nur die Folge davon? Welche Werte
sich als Anzeiger eignen und welche Pausen normal sind, lernt sie in den ersten 24 Stunden selbst.

> **Status: frühe Version (0.6.x).** Sie ist neu und bisher nur in einem Haushalt im Einsatz. Lernzeit
> und Nächte sind bisher nur mit vorgespulter Uhr getestet. Rückmeldungen gern als
> [Issue](https://github.com/lop888/ausfallwaechter/issues).

*English summary: see [below](#english-summary).*

![Board mit Hauptampel, auffälligen Geräten und allen Integrationen](images/board.webp)

## Was es kann

- **Schnell eingerichtet:** Integration aus der Liste wählen und bestätigen. Passende Entitäten sucht
  der Ausfallwächter selbst heraus.
- **Lernt mit:** wählt die aktivsten Werte, misst die üblichen Pausen und merkt sich Geräte, die
  regelmäßig kurz aussetzen. Wer das nicht möchte, stellt ein Profil auf „Manuell“.
- **Kein Fehlalarm beim Neustart:** Start und Ende von Home Assistant werden erkannt, gemeldet wird
  erst nach einer Anlaufzeit.
- **Ursache statt Folgen:** Fällt der Switch aus, wird nur er rot und nicht alles, was daran hängt.
- **Nachts offline:** Ein Wechselrichter darf weg sein, solange die Sonne tief steht. Das Board fragt
  einmal nach.
- **Board und Karten:** Übersicht, Kacheln, Raster, Zeitachse über 30 Tage und kleine Karten fürs
  eigene Dashboard.
- **Ladezeiten:** welche Integration nach einem Start wie lange braucht und welcher Wert sie aufhält.
- **Alles vor Ort:** keine Zusatzpakete, keine Verbindung nach außen.

## Die Ampel

| Farbe | Zustand | Bedeutung |
|---|---|---|
| Grün | `ok` | alles in Ordnung |
| Gelb | `gestoert` | Wert steht still, die Meldezeit läuft noch, nur ein Teil der Anzeiger ist weg, oder die Ampel lässt sich nicht prüfen |
| Rot | `ausfall` | Ausfall, länger als die Meldezeit |
| Blau | `pause` | kein Alarm: lernt noch, geplant offline, bekannt, Folge eines anderen Ausfalls oder nicht geprüft |
| Grau | `start` | Home Assistant läuft noch an |

## Voraussetzungen

Home Assistant **2026.8** oder neuer. Weitere Hardware oder Dienste sind nicht nötig.

## Installation

**Marketplace (ab Home Assistant 2026.11)**

1. Einstellungen → Marketplace → **Über Link hinzufügen**
2. `https://github.com/lop888/ausfallwaechter` eintragen und **Hinzufügen** wählen. Dafür muss Home
   Assistant einmalig mit GitHub verbunden werden.
3. „Ausfallwächter“ öffnen und installieren. Verlangt Home Assistant danach einen Neustart, neu starten.

Direkt dorthin führt auch dieser Link:
[Ausfallwächter im eigenen Home Assistant öffnen](https://my.home-assistant.io/redirect/hacs_repository/?owner=lop888&repository=ausfallwaechter&category=integration)

**HACS (Home Assistant 2026.8 bis 2026.10)**

HACS → ⋮ → Benutzerdefinierte Repositories → den Link von oben mit Typ *Integration* hinzufügen,
„Ausfallwächter“ herunterladen, Home Assistant neu starten.

**Von Hand**

Den Ordner `custom_components/ausfallwaechter` nach `/config/custom_components/` kopieren und Home
Assistant neu starten.

## Einrichtung

1. Einstellungen → Geräte & Dienste → **Integration hinzufügen** → „Ausfallwächter“
2. **Profil hinzufügen** und wählen:
   - **Integration auswählen:** eine oder mehrere Integrationen aus der Liste. Passende Entitäten
     sind auf der nächsten Seite schon eingetragen und lassen sich ändern.
   - **Entitäten selbst auswählen**

<img src="images/profil.webp" width="500" alt="Dialog: Integration auswählen und festlegen, wofür die Ampel steht">

| Was | Wo |
|---|---|
| Profil ändern oder neu anlernen | Zahnrad am Profil |
| Profil entfernen | ⋮ am Profil → Löschen |
| Anlaufzeit, Board, Knopf „Neu laden“, Sperre für Zeiten und Lernen | Zahnrad am Haupteintrag |

### Wofür steht die Ampel?

- **Die Entität selbst:** jede Entität bekommt eine eigene Ampel.
- **Das Gerät dahinter:** eine Ampel je Gerät.
- **Die Integration dahinter:** eine Ampel je Integrationseintrag.

Bei Gerät und Integration sind die Entitäten nur Anzeiger. Rot wird die Ampel erst, wenn alle
Anzeiger ausfallen; fällt nur ein Teil aus, bleibt sie gelb.

### Prüfungen

| Prüfung | Ausfall, wenn |
|---|---|
| Offline | die Entität nicht verfügbar ist oder fehlt |
| Unbekannt | sie keinen Wert hat |
| Bestimmte Werte | der Wert nicht erlaubt oder ausdrücklich verboten ist |
| Zahl von – bis | die Zahl außerhalb der Grenzen liegt oder keine Zahl ist. Meldet der Sensor später kW statt W, rechnet der Ausfallwächter die Grenzen um |

**Wert muss sich regelmäßig ändern** erkennt eingefrorene Geräte. Steht der Wert länger still als
erlaubt, wird die Ampel gelb, nicht rot. Bei Gerät und Integration genügt ein Wert, der sich ändert.
Für Werte, die sich kaum ändern, wie die Größe des Arbeitsspeichers, die Prüfung weglassen: Dann ist
die Ampel grün, solange ein Wert da ist.

**Nur zu bestimmten Uhrzeiten prüfen** schränkt alle Prüfungen ein.

**Ausfall erst melden nach** legt fest, wie lange die Ampel gelb bleibt, bevor sie rot wird.

## Lernen

Jedes Profil hat einen Modus, einstellbar im Profil und am Board (Übersicht → „Profile“ → Gruppe
aufklappen):

- **Lernen:** Der Ausfallwächter wählt Werte und Zeiten selbst und passt sie an.
- **Manuell:** Es gelten nur die eigenen Angaben. Beim Umschalten am Board bleiben die gelernten Zeiten
  als feste Werte stehen und lassen sich dort mit − und + ändern.
- **Neu anlernen** vergisst das Gelernte und beobachtet von vorn, zum Beispiel nach dem Umzug eines
  Geräts. Die Antworten zu „nachts normal“ bleiben erhalten.

Jedes Profil lernt nur für sich. Überwachen mehrere dasselbe Gerät, ändert keines etwas am anderen.

Ab Werk darf das jeder Benutzer. Mit **Zeiten und Lernen nur für Administratoren** am Zahnrad des
Haupteintrags sind Lernmodus, Zeiten, „Neu anlernen“, das Ein- und Ausschalten von Profilen und „nachts
normal“ für alle anderen gesperrt. „Weiß ich schon“ geht weiter für alle. Automationen dürfen immer alles.

Was gerade gilt, zeigt der Sensor **Betrieb** am Gerät des Profils:

| Betrieb | Bedeutung |
|---|---|
| Entitäten finden | erste 2 Stunden, wählt die aktivsten Werte |
| Lernen | bis 24 Stunden, bestimmt die Zeiten |
| Lernt neu | wie oben, von Hand angestoßen |
| Auto | angelernt, passt sich alle paar Tage an |
| Manuell | es gelten nur die eigenen Angaben |
| Aus | Überwachung ausgeschaltet |

**In der Lernzeit wird nichts gemeldet.** Solange ein Profil angelernt wird, normalerweise 24 Stunden,
werden auffällige Ampeln blau („Lernt noch“) statt gelb oder rot. Sie zählen nicht als Ausfall und
stehen nicht im Verlauf. Was danach noch weg ist, wird nach der normalen Meldezeit rot. Profile auf
„Manuell“ melden sofort. Es zählt nur die Zeit, in der Home Assistant wirklich lief.

<details>
<summary><b>Was genau gelernt wird</b></summary>

Alles lässt sich im Profil einzeln abschalten.

**Aktivste Werte:** Der Ausfallwächter zählt mit, welche Werte eines Geräts sich am häufigsten ändern,
und nimmt diese als Anzeiger. Zum ersten Mal nach 2 Stunden, danach im eingestellten Abstand (vorgeschlagen
sind 3 Tage).

- Getauscht wird nur innerhalb desselben Geräts, die Anzahl der Anzeiger bleibt gleich.
- Aus der Liste genommene Geräte kommen nicht zurück, neue kommen nicht von selbst dazu.
- Ein Gerät mit laufender Störung bleibt bis zur nächsten Runde unverändert.
- Ohne Wirkung bei „Die Entität selbst“, bei bestimmten Werten und bei Zahlengrenzen.

**Prüfzeit:** Nach 24 Stunden, also einmal Tag und Nacht, darf jeder Wert doppelt so lange stillstehen wie
in seiner längsten Pause, mindestens 5 Minuten. Alle paar Tage wird neu gemessen, frühere lange Pausen
klingen dabei langsam ab.

- Bis dahin wird der Stillstand nicht geprüft.
- Steht ein Wert länger als gelernt und bewegt sich dann von selbst weiter, war die Pause normal: Die
  Zeit wird sofort verlängert.
- Werte, die sich kaum ändern oder öfter einen halben Tag stehen, zum Beispiel bei einem selten benutzten
  Licht, werden gar nicht auf Stillstand geprüft.
- Von gestörten Geräten wird nichts gelernt.

**Regelmäßige Aussetzer:** Ist ein Gerät in den ersten 24 Stunden mindestens dreimal kurz weg, gilt das
als normal. Die Meldezeit wird für diese Ampel auf den längsten Aussetzer plus 50 % verlängert, so lange
bleibt sie gelb. Danach wird alle paar Tage neu gelernt; läuft das Gerät wieder ruhig, gilt wieder die
eingestellte Meldezeit. Hat ein Gerät mehrere Anzeiger, zählt der ruhigste: Erst wenn alle weg sind, ist
es das Gerät auch.

- Ausfälle über einer Stunde werden nie angelernt.
- Es zählt nur, was die Ampel auch selbst melden würde, also keine Folgeausfälle, nichts aus der Nachtruhe,
  nichts außerhalb des Zeitfensters und nichts, solange das Profil ausgeschaltet ist.

</details>

## Nachts offline

War ein Gerät über Nacht weg, zum Beispiel ein Wechselrichter, fragt das Board: „Ist das nachts
normal?“ Bei Ja wird die Ampel künftig blau statt rot, solange die Sonne tief steht. Gemerkt wird der
Sonnenstand und nicht die Uhrzeit, deshalb passt es im Sommer wie im Winter. Geht das Gerät an trüben
Tagen etwas früher aus oder später an, zieht der Ausfallwächter die Grenze selbst nach, höchstens bis zu einem
Sonnenstand von 9 Grad. Steht die Sonne höher, wird ein Ausfall immer gemeldet. Rückgängig geht es
am Board über „Nachts doch melden“.

Hat ein Profil ein festes Zeitfenster, gilt dieses, und es wird nicht gefragt.

## Folgeausfälle

Unter „Weitere Einstellungen“ legt **Hängt ab von** fest, wovon ein Profil abhängt, zum Beispiel vom
Switch oder vom Router. Fällt das aus, werden die abhängigen Ampeln blau statt rot, und nur die Ursache
wird gemeldet. Das geht auch über mehrere Stufen (Switch → Accesspoint → Shelly). Ist die Ursache
behoben, haben die Geräte noch einmal die volle Meldezeit, um sich zu verbinden.

War die Ursache nur kurz weg und selbst noch nicht rot, hält die Meldezeit der abhängigen Geräte so lange
an und läuft danach weiter. Was schon rot war, bleibt dabei rot. Solange eine Ursache selbst noch angelernt
wird, melden sich die Geräte dahinter einzeln, denn sonst meldete sich niemand.

Bleibt eines danach weg, zählt sein eigener Ausfall im Verlauf ab der Behebung der Ursache. An der Ampel
steht weiter, seit wann es wirklich fehlt.

## Start und Ende von Home Assistant

Beim Beenden friert der Ausfallwächter ein. Nach dem Start wartet er, bis Home Assistant fertig ist, und
dann noch die Anlaufzeit (Vorgabe 120 Sekunden). Ein schon gemeldeter Ausfall behält über den Neustart
seinen Beginn. Bekommt der Rechner die richtige Uhrzeit erst danach, etwa nach einem Stromausfall, gibt das
keine Fehlalarme.

## Board und Karten

Die Seite „Ausfallwächter“ in der Seitenleiste findet alle Ampeln selbst. Die Reiter oben wechseln die
Ansicht, „Glas“ schaltet auf das durchsichtige Design um. Beides merkt sich der Browser.

| | |
|---|---|
| ![Kacheln](images/kacheln.webp)<br>**Kacheln:** eine je Integration, ein Tipp klappt ihre Ampeln auf | ![Raster](images/raster.webp)<br>**Raster:** ein Kästchen je Ampel, gut bei vielen Geräten |
| ![Zeitachse](images/zeitachse.webp)<br>**Zeitachse:** 30 Tage je Ampel, der rote Anteil ist die Dauer des Ausfalls. Grau heißt nicht überwacht | ![Ladezeiten](images/ladezeiten.webp)<br>**Ladezeiten:** je Start eine Liste der Integrationen, das Langsamste oben. Aufgeklappt zeigt jede ihre Geräte |

An roten und gelben Ampeln gibt es zwei Knöpfe:

- **Weiß ich schon:** macht die Ampel für 8 Stunden, 1 Tag, 1 Woche oder bis zur Behebung blau. Läuft
  alles wieder, endet das von selbst, und der nächste Ausfall wird normal gemeldet.
- **Neu laden:** lädt die Integration dahinter nach einer Rückfrage neu. Von selbst lädt der
  Ausfallwächter nie etwas neu. Den Knopf sehen und benutzen nur Administratoren.

Kommt bei einer überwachten Integration ein **neues Gerät** dazu, bietet das Board an, es ins Profil
aufzunehmen oder auszublenden. Ein gestrichelter Rahmen **„Nicht angelernt“** zeigt Integrationen, die
in keinem Profil stecken, und Profile auf Manuell oder Aus. Was nicht überwacht werden soll, lässt sich
ausblenden.

### Als Karte im eigenen Dashboard

Karte hinzufügen → „Nach Karte“ → „Ausfallwächter“, oder in YAML:

```yaml
type: custom:ausfallwaechter-board
ansicht: gruppen
design: glas      # weglassen für das normale Aussehen
```

<img src="images/klein.webp" width="420" alt="Kleine Karten im Glas-Design: Status, Ring, Leiste und Kachel">

| `ansicht` | zeigt |
|---|---|
| `alles` | Ampeln, Ausfälle und Ladezeiten untereinander (Vorgabe) |
| `ampeln` | nur die Ampeln mit Übersicht |
| `gruppen` | Kacheln je Integration |
| `raster` | ein farbiges Kästchen je Ampel |
| `zeitachse` | 30 Tage je Ampel; Grau heißt nicht überwacht |
| `offen` | nur, was gerade nicht lernt |
| `ausfaelle` | nur die Ausfälle der letzten 30 Tage |
| `ladezeiten` | nur die Ladezeiten |
| `status` | Farbfläche mit kurzer Meldung fürs Startboard; Titel änderbar mit `titel: …` |
| `ring` | Ring mit den Anteilen der Farben und kurzer Meldung |
| `leiste` | eine schmale Zeile mit Meldung und Zahlen |
| `kachel` | kleine Kachel |

`status`, `ring`, `leiste` und `kachel` öffnen beim Antippen die Seite „Ausfallwächter“.

`design: glas` ist durchsichtig und für Dashboards mit Hintergrundbild oder Farbverlauf gedacht. Es
passt zum [Energie-Atlas](https://github.com/lop888/energie-atlas).

Fehlt die Karte in der Auswahl oder zeigt sie „Konfigurationsfehler“, die Seite im Browser einmal neu
laden. Am Zahnrad des Haupteintrags lässt sich wählen, ob es Seite und Karte, nur die Karte oder keins
von beiden gibt.

## Ladezeiten nach dem Start

Nach jedem Start misst der Ausfallwächter, wann jede überwachte Entität ihren ersten Wert hat, gerechnet
vom Start des Home-Assistant-Prozesses. Die letzten 10 Starts bleiben gespeichert. Was 10 Minuten nach dem
Start noch keinen Wert hat, steht als „kein Wert“ ganz oben.

Ein Start zeigt zuerst nur die Integrationen mit ihrer Zeit, das Langsamste zuerst. Jede lässt sich
aufklappen: Darin stehen ihre Geräte und in den Geräten die einzelnen Werte. Die Zeit ist immer die des
langsamsten Werts darunter.

Nicht bewertet wird, was beim Start außerhalb seines Zeitfensters liegt, was im Profil unter „Ladezeit
nach dem Start bewerten“ abgewählt ist und alles in ausgeschalteten Profilen.

## Entitäten

| Entität | Inhalt |
|---|---|
| `sensor.ampel_…` | eine je Ampel, mit den Attributen `farbe`, `meldung` (fertiger Satz), `grund`, `seit`, `meldung_ab`, `erkannt_an`, `wert`, `zweck`, `profil`, `ziel` und `integration` |
| `sensor.ampel_gesamt` | der schlechteste Zustand, dazu die Anzahl je Zustand und in `meldungen` alle Ausfälle als Text. Sind es sehr viele, stehen dort die ersten, und `weitere` nennt, wie viele fehlen |
| `sensor.ampel_home_assistant` | startet, läuft an, läuft, wird beendet; dazu letzter Start, letztes Ende und ob sauber beendet wurde |
| `sensor.ampel_ladezeit` | Dauer des letzten Starts bis zum letzten Wert |
| `sensor.ampel_betrieb_…` | je Profil: wie es gerade arbeitet |
| `switch.ampel_…` | je Profil: Überwachung an oder aus |
| `binary_sensor.ampel_ausfall` | an, sobald eine Ampel rot ist |

`wert` ist der aktuelle Messwert, auch in der `meldung`, dort mit Einheit. Solange eine Störung läuft, wird er höchstens
einmal pro Minute nachgeführt, sonst schriebe jede Messung die Ampel neu in die Datenbank. Wird die Ampel
rot, steht dort immer der Wert von diesem Moment.

## Aktionen

| Aktion | Ziel | Wirkung |
|---|---|---|
| `ausfallwaechter.bestaetigen` | Ampel | „Weiß ich schon“, mit oder ohne `dauer` |
| `ausfallwaechter.wieder_melden` | Ampel | hebt das wieder auf |
| `ausfallwaechter.nachts_offline` | Ampel | `normal: true` oder `false` |
| `ausfallwaechter.integration_neu_laden` | Ampel | lädt die Integration dahinter neu |
| `ausfallwaechter.lernmodus` | Schalter eines Profils | `modus: lernen` oder `manuell` |
| `ausfallwaechter.neu_anlernen` | Schalter eines Profils | vergisst das Gelernte |
| `ausfallwaechter.zeiten` | Schalter eines Profils | `meldezeit` und `stillstand` eines manuellen Profils |

## Beispiele

<details>
<summary><b>Automation: jeden neuen Ausfall melden</b></summary>

`persistent_notification.create` zeigt die Meldung in Home Assistant an. Für das Handy dort die eigene
`notify`-Aktion eintragen.

```yaml
alias: Der Ausfallwächter meldet Ausfälle
triggers:
  - trigger: state
    entity_id: sensor.ampel_gesamt
    attribute: ausfall
conditions:
  - condition: template
    value_template: >
      {{ trigger.from_state is not none and trigger.to_state is not none
         and trigger.to_state.attributes.get('ausfall') | int(0)
             > trigger.from_state.attributes.get('ausfall') | int(0) }}
actions:
  - action: persistent_notification.create
    data:
      title: Ausfallwächter
      message: "{{ state_attr('sensor.ampel_gesamt', 'meldungen') | join('\n') }}"
mode: queued
```

</details>

<details>
<summary><b>Übersicht ohne eigene Karte</b></summary>

Eine Markdown-Karte, die sich alle Ampeln selbst holt:

```yaml
type: markdown
title: Ausfallwächter
content: |
  {% set f = {'gruen': '🟢', 'gelb': '🟡', 'rot': '🔴', 'blau': '🔵', 'grau': '⚪'} %}
  {% for e in integration_entities('ausfallwaechter') | sort if state_attr(e, 'ziel') %}
  {{ f[state_attr(e, 'farbe')] }} {{ state_attr(e, 'meldung') }}
  {%- if state_attr(e, 'seit') %} seit {{ (state_attr(e, 'seit') | as_datetime | as_local).strftime('%d.%m. %H:%M') }}{% endif %}

  {% endfor %}
```

</details>

## Sprachen

Deutsch, Englisch, Spanisch, Französisch, Italienisch, Portugiesisch, Niederländisch, Polnisch,
Tschechisch, Schwedisch, Dänisch, Norwegisch, Finnisch, Ungarisch, Rumänisch und Griechisch. Das Board
richtet sich nach der Sprache des Benutzers, die Meldungen der Ampeln nach der Sprache von Home
Assistant. In allen anderen Sprachen erscheint Englisch.

> **Korrekturen willkommen.** Außer Deutsch hat Claude alle Sprachen übersetzt, Muttersprachler haben
> sie noch nicht geprüft. Dialoge und Entitäten stehen in `translations/`, die Meldungen in
> `meldungen/`, die Texte des Boards in `www/sprachen/`.

## Gut zu wissen

- Home Assistant kann seinen eigenen Ausfall nicht melden. Steht der ganze Rechner, steht auch das
  Board. Wer das sofort wissen will, muss Home Assistant von außen überwachen.
- Entitäten, die eine Integration nicht mehr liefert, führt Home Assistant als „nicht verfügbar“
  weiter. Sie gelten als offline, bis sie dort gelöscht oder aus dem Profil genommen werden.
- Geht beim Prüfen einer Ampel etwas schief, weil ein Gerät zum Beispiel etwas völlig Unerwartetes liefert, wird
  nur sie gelb: „lässt sich nicht prüfen“, auch während des Anlernens. Alle anderen laufen weiter. Was los war, steht
  einmal im Log. Das gehört nicht so, also bitte [melden](#fehler-melden).
- Kurze Aussetzer unterhalb der Meldezeit und Folgeausfälle zählen nicht als Ausfall. Dasselbe gilt für
  die Zeit, in der ein Profil ausgeschaltet ist oder angelernt wird.
- Die Prozentzahl der Zeitachse ist der Anteil ohne Ausfall, gerechnet nur über die Zeit, in der wirklich
  überwacht wurde. Nicht mitgerechnet wird, solange das Profil aus ist oder angelernt wird, außerhalb des
  Zeitfensters, nachts geplant offline, als Folge eines anderen Ausfalls, ohne Wert, solange sich die Ampel nicht
  prüfen lässt, solange Home Assistant aus ist oder anläuft und solange der Rechner stillsteht, etwa im Ruhezustand.
  Gibt es noch keine überwachte Zeit, steht dort „–“. Nach einem Absturz ist nur auf etwa 15 Minuten genau bekannt,
  bis wann überwacht wurde.
- Ausfälle und Zeitachse zeigen heute und die 29 Tage davor. Reicht ein Ausfall weiter zurück, zählt nur der
  Teil darin. Je Ampel bleiben höchstens 200 Ausfälle und 200 längere Unterbrechungen der Überwachung
  gespeichert. Sind es mehr, zählt die Zeit davor nicht mit.
- Ein offenes Board holt sich Dauer, Prozentzahl und Datum einmal pro Minute neu. Im Hintergrund ruht es, bei der
  Rückkehr steht gleich der aktuelle Stand da.
- Ein Zeitfenster gilt nach der Uhrzeit. Beginnt oder endet es zwischen 2 und 3 Uhr, macht sich deshalb die
  Zeitumstellung bemerkbar: Im Frühling fehlt diese Stunde, dann öffnet oder schließt es um 3 Uhr. Im Herbst gibt es
  sie zweimal, dann geht es zwischendurch zu und wieder auf, und die Meldezeit beginnt von vorn.
- Wird die Uhr des Rechners verstellt, behalten Ausfälle ihre Dauer, und auch die Meldezeit bleibt gleich lang. In
  der Liste stehen sie mit den Zeiten, die damals auf der Uhr standen.
- Springt die Uhr nur vor, ohne dass sie davor zurückgestellt wurde, zählt das als vergangene Zeit, in der niemand
  überwacht hat. Nach einem Ruhezustand oder einer angehaltenen virtuellen Maschine sieht es nämlich genauso aus.
  Nur in der ersten Stunde nach einem Start gilt es als Stellen der Uhr, denn da bekommen viele Rechner erst die
  richtige Zeit.
- Manche Integrationen zeigen nach dem Start zuerst ihren zuletzt gespeicherten Wert. Er zählt als
  erster Wert, ihre Ladezeit wirkt dann kürzer.
- Geprüft wird bei jeder Änderung und zusätzlich alle 10 Sekunden.

## Entfernen

Einstellungen → Geräte & Dienste → Ausfallwächter → ⋮ am Haupteintrag → Löschen. Damit verschwinden auch
alle Ampeln, der Verlauf und die Ladezeiten. Danach lässt sich der Ausfallwächter im
Marketplace deinstallieren.

## Fehler melden

Bitte als [Issue](https://github.com/lop888/ausfallwaechter/issues) mit Home-Assistant-Version, der
überwachten Integration und den Log-Zeilen, in denen `ausfallwaechter` vorkommt.

## Entwicklung und Tests

| Datei | Aufgabe |
|---|---|
| `waechter.py` | zentrale Steuerung und Prüfablauf: hält alle Ampeln, verteilt Änderungen und entscheidet, was gemeldet wird |
| `ampel.py` | was zu einer Ampel gehört |
| `stoerungen.py` | laufende Störungen: seit wann, wer schuld ist, ab wann rot |
| `lernen.py` | Lernverhalten und automatische Profilanpassung |
| `abhaengigkeiten.py` | Ursachen und Abhängigkeiten |
| `geraeteverwaltung.py` | Geräteerkennung und Zuordnung, auch von neuen und umbenannten Geräten |
| `bestaetigung.py` | „Weiß ich schon“ und erneutes Melden |
| `regeln.py` | die Prüfungen selbst, ohne Home Assistant |
| `einheiten.py` | rechnet Grenzwerte um, wenn ein Sensor die Einheit wechselt |
| `gespeichertes.py` | liest die Speicherdateien und lässt Unbrauchbares weg |
| `auswahl.py` | sucht passende Entitäten zu einer Integration |
| `nacht.py` | Sonnenstand und Nachfrage „nachts normal“ |
| `verlauf.py` | Ausfälle und Zeitachse der letzten 30 Tage, auch wenn die Uhr verstellt wird |
| `ladezeit.py`, `lauf.py` | Ladezeiten, Start und Ende von Home Assistant |
| `config_flow.py` | Einrichtung und Profile |
| `board.py`, `www/` | Seite und Karte |

`waechter.py` verbindet die übrigen Teile. Jeder merkt sich selbst, was zu seinem Thema gehört. Die anderen fragen ihn
danach und ändern daran nichts, so lässt sich jeder für sich prüfen. `tests/test_aufbau.py` achtet darauf.

Die Tests laufen gegen ein echtes Home Assistant (Python 3.14):

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements_test.txt
.venv/bin/python -m pytest
```

Ist Node.js installiert, prüfen sie auch das Board (`tests/board.test.mjs`), mit Playwright dazu in einem echten
Browser (`tests/browser.test.mjs`):

```bash
npm install --no-save playwright
npx playwright install chromium
```

Geprüft mit Home Assistant 2026.8.3, 2026.10.4, 2026.12.3 und 2026.12.4. Änderungen je Version stehen im
[Changelog](CHANGELOG.md).

## Entstehung

Der Ausfallwächter ist ein privates Projekt von [lop888](https://github.com/lop888) für das eigene Smart
Home. **Code, Tests und Texte wurden zusammen mit [Claude](https://claude.ai) (KI-Assistent von
Anthropic) geschrieben**; Idee, Anforderungen und Entscheidungen kamen vom Autor.

Es ist kein offizielles Produkt von Home Assistant. Nutzung auf eigene Verantwortung.

### Mitwirkende

- [lop888](https://github.com/lop888) – Idee, Anforderungen, Entscheidungen und Tests im echten Betrieb
- [Claude](https://claude.ai) (KI-Assistent von Anthropic) – Code, Tests und Dokumentation

## English summary

**Ausfallwächter** (German for “outage guard”) is a Home Assistant custom
integration that watches integrations, devices and single entities and shows each of them as a
**traffic light**.

- Pick an integration from a list; suitable entities are selected for you. A light can stand for an
  entity, for the device behind it or for the whole integration.
- Checks: offline, unknown, certain values, numeric range, value has to change regularly, time window.
- **Learns for 24 hours** which values are most active, how long they normally pause and which devices
  often drop out briefly. Nothing is reported while learning. Every profile can be switched to manual.
- Detects start and shutdown of Home Assistant, so restarts do not cause false alarms.
- Consequences are not reported: if the switch fails, only the switch turns red, not everything behind it.
- If a single light cannot be checked, only that light turns yellow. All others keep running.
- Devices that are offline at night, such as solar inverters, are handled by the position of the sun.
- Dashboard page and card (`custom:ausfallwaechter-board`) with overview, tiles, grid, 30-day timeline and
  small cards. *I know already* silences a known outage.
- Load times: how long each integration takes after a start, and which value was the slowest.
- `binary_sensor.ampel_ausfall` and `sensor.ampel_gesamt` for your own automations.
- No extra packages, no connections to the outside.

Requires Home Assistant 2026.8 or newer. Install it in *Settings → Marketplace → Add from link* with
this repository's URL (HACS custom repository before 2026.11), then add the integration *Ausfallwächter*.

Available in 16 languages. Apart from German they were translated by Claude and have not been checked by
native speakers yet. Entity IDs, attributes and action names are German.

Early version, so far used in one household only. Written together with Claude (Anthropic's AI
assistant). Not affiliated with Home Assistant. Use at your own risk.

## Lizenz

[MIT](LICENSE)
