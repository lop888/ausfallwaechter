# Änderungen

## 0.6.13

Alles aus der Prüfung der 0.6.12 ist behoben.

**Neu**

- Option „Zeiten und Lernen nur für Administratoren“ am Zahnrad des Haupteintrags, ab Werk aus. Sie sperrt für andere
  Benutzer Lernmodus, Zeiten, „Neu anlernen“, das Ein- und Ausschalten von Profilen und „nachts normal“

**Melden**

- Nachts offline: Die gelernte Grenze steigt höchstens bis 9 Grad Sonnenstand. Bisher galt nach ein paar trüben Tagen
  im Winter der ganze Tag als Nacht, und ein echter Ausfall blieb blau. Zu hoch gelernte Grenzen sinken beim Update
  von selbst. Auch ein Defekt über Mittag verschiebt die Nacht nicht mehr
- Wackelt die Ursache nur, hält die Meldezeit der Geräte dahinter an und beginnt nicht mehr von vorn. Hinter einem
  Router, der alle paar Minuten kurz weg war, wurde ein totes Gerät bisher nie rot. Was schon rot ist, bleibt rot und
  wird nicht jedes Mal neu gemeldet
- Lernt die Ursache noch, melden sich die Geräte dahinter selbst. Bisher meldete sich dann niemand
- Ist eine Zwischenstufe ausgeschaltet, zählt trotzdem, was davor ausgefallen ist
- „Weiß ich schon“ bis zur Behebung endet auch, wenn das Gerät außerhalb des Zeitfensters oder bei ausgeschaltetem
  Profil wiederkommt. Bisher blieb der nächste Ausfall blau
- Heißt eine Entität nur „1234“ oder ist ihr Name eine Liste, startet der Ausfallwächter trotzdem
- Die Uhr ging kurz vor: Danach fallen eingefrorene Werte wieder sofort auf, und „Weiß ich schon“ dauert nicht länger
- Grenzwerte: kein Fehlalarm mehr durch Rundung, wenn ein Sensor von kW auf W wechselt

**Lernen**

- Steht ein Wert nur, weil die Ursache weg, das Profil aus oder Nacht ist, wird das nicht mehr als Pause gelernt.
  Dasselbe gilt, wenn das Gerät am Ende der Lernzeit gerade keinen Wert hat
- Ein einzelner wackliger Anzeiger verlängert nicht mehr die Meldezeit des ganzen Geräts
- Fällt der lebhafteste Anzeiger weg, wird die Ampel nicht mehr dauernd gelb
- Beim Wechsel auf „Manuell“ werden Geräte ohne gelernte Prüfzeit nicht plötzlich streng geprüft
- Die 24 Stunden zählen nur, solange Home Assistant läuft. „Neu anlernen“ beginnt wirklich von vorn
- Bekommt ein neues Gerät den Namen des alten, gilt immer das Gelernte des umbenannten

**Verlauf**

- Auch wenn sich alle paar Sekunden etwas ändert, wird regelmäßig gespeichert. Bisher fehlte nach einem Absturz alles
- Die Quote wird nie negativ, ein geändertes Zeitfenster gilt nicht mehr rückwirkend, und Ladezeiten stimmen auch,
  wenn die Uhr beim Start falsch ging

**Dialoge und Aktionen**

- Ein Profil, das während des Ladens gespeichert wird, gilt sofort und nicht erst nach dem nächsten Laden
- Wird eine Entität umbenannt, während der Dialog offen ist, schreibt „Speichern“ den alten Namen nicht mehr zurück.
  Auch „Hängt ab von“ geht dabei nicht mehr verloren
- Zwei Aktionen direkt hintereinander, etwa `lernmodus` und `zeiten`, wirken beide
- Zwei Ampeln derselben Integration zugleich neu laden gibt keine falsche Fehlermeldung mehr
- Doppelte Profilnamen, gelöschte Profile bei offenem Dialog und überlange Zeiten werden sauber abgewiesen

**Board**

- Ist die Verbindung zu Home Assistant weg, steht das auch da. Bisher blieb „Alles in Ordnung“ stehen. Ebenso während
  des Ladens: „Ausfallwächter ist noch nicht bereit“ statt „Noch keine Ampel“
- Sicherheit: Ein fremder Sensor konnte in der Ansicht „Kacheln“ über das Attribut `farbe` eigenen Code unterbringen
- Passt auch auf ein schmales Handy, die Tastaturauswahl springt nicht mehr, und die Zahlen sind besser lesbar

## 0.6.12

- Nur der Code ist neu geordnet, am Verhalten ändert sich nichts. `waechter.py` war auf über 1.500 Zeilen gewachsen und
  ist jetzt nach Themen aufgeteilt: Störungen, Lernen, Abhängigkeiten, Geräte und Bestätigungen haben jeweils ihre
  eigene Datei. Was wo steht, zeigt die [README](README.md#entwicklung-und-tests)
- Entitäten, Einstellungen, Gelerntes und Verlauf bleiben, wie sie sind

## 0.6.11

- Geht beim Prüfen einer Ampel etwas schief, wird nur noch sie gelb: „lässt sich nicht prüfen, Näheres steht im Log“.
  Alle anderen laufen weiter. Bisher genügte dafür ein einziges seltsames Gerät, und danach wurde nichts mehr rot
- Dasselbe gilt für alles drumherum: Auch wenn Verlauf, Lernen, Ladezeiten oder eine Anzeige einmal nicht gehen, wird
  weiter gemeldet. Hakte es bisher zum Beispiel beim Anlernen eines Profils, wurden andere nie damit fertig
- Im Log steht so ein Fehler nur noch einmal und nicht mehr alle zehn Sekunden
- Zeitachse: Solange sich eine Ampel nicht prüfen lässt, zählt das nicht als überwacht
- Sonst ist alles wie in 0.6.10

## 0.6.10

- Grenzwerte: Steht bei einem Sensor als Geräteklasse kein Text, sondern etwa eine Liste, werden die Grenzen trotzdem
  richtig umgerechnet. Bisher blieb seine Ampel stehen, und auch bei allen anderen Geräten wurde nichts mehr rot
- Grenzwerte: Wechselt ein Sensor zwischen kWh/100 km und km/kWh, passen sie jetzt. Aus „höchstens“ wird dabei
  „mindestens“. Bisher gab das Fehlalarm, und mit einer Grenze von 0 wurde auch sonst nichts mehr rot
- Überlange Zeiten: Ab 100 Jahren lehnen der Dialog und die Aktion `ausfallwaechter.zeiten` sie ab. Bisher ließen sich
  auch 3.000.000 Tage speichern, und danach fiel die ganze Überwachung aus. Steht so etwas schon in einem Profil,
  läuft sie jetzt trotzdem
- Bestimmte Werte: Leere Einträge zählen nicht mehr mit. Stand unter „Nur diese Werte sind in Ordnung“ bloß ein
  Leerzeichen, war bisher jeder Wert ein Ausfall
- Bestimmte Werte: Der Dialog öffnet sich auch, wenn das Attribut `options` einer Entität keine Liste ist, sondern zum
  Beispiel eine Zahl. Bisher brach er dann ab
- Zeitfenster: 08:00 bis 08:00:00 gilt jetzt auch als gleich und wird abgelehnt
- Sonst ist alles wie in 0.6.9

## 0.6.9

- „Regelmäßige Aussetzer anlernen“ ausgeschaltet: Jetzt gilt wirklich die eingestellte Meldezeit. Bisher wurde trotzdem
  gelernt, solange das Profil seine Prüfzeit selbst bestimmte. Eingestellt waren zum Beispiel 5 Minuten, rot wurde es
  erst nach 15
- Mehrere Profile für dasselbe Gerät: Jedes lernt jetzt nur für sich. Bisher galt eine gelernte Meldezeit auch in
  Profilen auf „Manuell“. „Neu anlernen“ löschte sie überall, und ein eingefrorener Wert fiel in den anderen Profilen
  danach nicht mehr auf
- Aussetzer lernen: Es zählt nur noch, was die Ampel auch selbst melden würde. Fiel bisher der Switch öfter aus und
  kamen die Geräte erst nach ihm wieder, galt das als ihr eigener Aussetzer, und ihr nächster echter Ausfall wurde zu
  spät rot. Genauso war es außerhalb des Zeitfensters, bei ausgeschaltetem Profil, bei „unbekannt“, wenn das Profil
  nur auf „offline“ prüft, und zum Teil in der Nachtruhe
- Wird die Uhr verstellt, während ein Gerät kurz weg ist, wird seine Zeit trotzdem richtig gemessen
- Board: Im Hintergrund fragt es jetzt gar nichts mehr ab, auch wenn sich eine Ampel ändert. Bei der Rückkehr holt es
  das einmal nach
- Beim Update bleibt das Gelernte erhalten. Was davon bisher falsch gelernt wurde, verschwindet mit den nächsten
  Lernrunden (alle paar Tage) oder sofort mit „Neu anlernen“
- Sonst ist alles wie in 0.6.8

## 0.6.8

- Zeitfenster, die zwischen 2 und 3 Uhr beginnen: In den Nächten der Zeitumstellung stimmt jetzt auch die Meldezeit.
  Im Frühling fehlt diese Stunde, das Fenster öffnet dann um 3 Uhr. Bisher kam die Meldung danach bis zu eine Stunde
  zu spät. Im Herbst gibt es die Stunde zweimal, und das Fenster geht zwischendurch kurz zu. Danach beginnt die
  Meldezeit jetzt von vorn. Bisher galt sofort als ausgefallen, was dann fehlte
- Speicherdateien: Ist darin nur eine Ziffer in einem Zeitpunkt verdreht, sodass es ihn nicht gibt (etwa im
  13. Monat), startet der Ausfallwächter jetzt trotzdem. Übergangen wird nur dieser eine Eintrag. Zahlen, die zum
  Rechnen zu groß sind, stören ebenfalls nicht mehr
- Start von Home Assistant: Solange noch auf Geräte gewartet wird, macht jede Änderung viel weniger Arbeit. Am
  Ergebnis der Ladezeiten ändert sich nichts
- Sonst ist alles wie in 0.6.7

## 0.6.7

- Speicherdateien: Steht darin Unsinn, etwa nach einer vollen Platte, startet der Ausfallwächter trotzdem. Übergangen
  wird nur, was nicht zu lesen ist. Der alte Inhalt liegt daneben in einer Datei mit der Endung `.unlesbar`, und im
  Log steht ein Hinweis. Bisher lief danach gar keine Überwachung mehr
- „Neu laden“: Das dürfen jetzt nur noch Administratoren und Automationen, wie bei Home Assistant selbst. Wer keiner
  ist, sieht den Knopf nicht mehr. Bisher konnte auch ein einfacher Benutzer Integrationen neu laden
- `sensor.ampel_gesamt`: Fallen sehr viele Geräte zugleich aus (ab etwa 180), stehen in `meldungen` nur noch die ersten
  und in `weitere`, wie viele fehlen. Bisher wurden die Attribute so groß, dass Home Assistant sie nicht mehr
  aufzeichnete. Die Anzahl in `ausfall` stimmt immer
- Grenzwerte: Meldet ein Sensor auf einmal in einer anderen Einheit, etwa kW statt W, rechnet der Ausfallwächter die
  Grenzen um. Bisher galt „mindestens 100“ dann für 0,35 kW, und das gab Fehlalarm. Maßgeblich ist die Einheit, die
  der Sensor beim Einstellen hatte, nach dem Update zuerst die von jetzt. Wer die Grenzen danach ändert, gibt sie in
  der neuen Einheit an
- Meldungen nennen zum Messwert jetzt auch die Einheit: „Pumpe ist zu niedrig: 0.05 kW“
- Board: Wird genau in dem Moment neu gezeichnet, in dem man etwas aufklappt, bleibt es jetzt offen
- Sonst ist alles wie in 0.6.6

## 0.6.6

- Board: Prozentzahl, Dauer und Datum bleiben aktuell, auch wenn sich an keiner Ampel etwas ändert. Übersicht,
  Ausfälle und Zeitachse holen sich den Stand jetzt einmal pro Minute, nach Mitternacht, beim Wechsel der Ansicht
  und bei der Rückkehr zum Tab. Im Hintergrund ruhen sie, und die kleinen Karten fragen wie bisher nicht nach
- Board: Hat sich nichts geändert, wird auch nicht neu gezeichnet
- Falsche Uhrzeit nach dem Start, etwa nach einem Stromausfall: Wird die Uhr richtig gestellt, während noch alles
  lädt oder kurz danach, gibt das keine Fehlalarme mehr. Bisher war sofort rot, was noch fehlte, und die Zeit ohne
  Strom zählte als Ausfall
- Ging die Uhr beim Start vor, blieben nach dem Stellen alle Ampeln grau, bis die alte Uhrzeit wieder erreicht war.
  Jetzt wird gleich weiter überwacht und gemeldet
- Uhr zurückgestellt: Ausfälle behalten ihre Dauer jetzt auch bei wenigen Minuten, und was rot ist, bleibt rot.
  Bisher fehlte ein Teil der Zeit, beendete Ausfälle verschwanden für eine Weile aus der Liste, und nach einem
  großen Sprung wurde derselbe Ausfall ein zweites Mal gemeldet und auch als zweiter gezählt
- Falsches Datum: Es löscht keine früheren Ausfälle mehr. Sobald es wieder stimmt, stimmt auch der Verlauf
- „Wert muss sich regelmäßig ändern“: Wird die Uhr vorgestellt, sieht das nicht mehr wie ein langer Stillstand aus.
  Bisher waren danach viele Ampeln kurz gelb, und beim Lernen konnte die Prüfzeit so lang werden, dass Stillstand
  für Wochen nicht mehr auffiel
- Zeitachse: Auch viele ganz kurze Pausen, etwa wenn eine Automation ein Profil ständig aus- und einschaltet,
  zählen nicht mehr als überwacht. Bisher galt das nur ab zehn Sekunden. Der Speicherbedarf bleibt begrenzt
- Zeitachse: Stand der Rechner still, etwa im Ruhezustand, zählt auch das nicht mehr als überwacht
- Sonst wird wie bisher gemeldet, und bereits Gespeichertes bleibt, wie es ist

## 0.6.5

- Zeitachse: Die Prozentzahl gilt jetzt nur noch für die Zeit, in der wirklich überwacht wurde. Nicht mitgerechnet
  wird, solange das Profil aus ist oder angelernt wird, außerhalb des Zeitfensters, nachts geplant offline, als
  Folge eines anderen Ausfalls, ohne Wert und solange Home Assistant aus ist oder anläuft. Gibt es noch keine
  überwachte Zeit, steht dort „–“
- Zeitachse: Tage ganz ohne Überwachung sind grau statt grün
- Verlauf: Fällt ein Gerät kurz vor dem Ende des Anlernens aus, zählt es jetzt immer erst ab diesem Ende als
  Ausfall. Bisher zählte ein Teil der Lernzeit mit, wenn das Profil dabei auf „Manuell“ gestellt oder nicht zum
  ersten Mal angelernt wurde. Wann gemeldet wird, ist unverändert
- Verlauf: Wird eine Prüfung erst später eingeschaltet, zählt die Zeit davor nicht mehr rückwirkend als Ausfall
- Ausfälle: Anzahl, Summe und einzelne Zeilen zeigen jetzt dieselben 30 Tage, auch rund um die Zeitumstellung.
  Reicht ein Ausfall weiter zurück, zählt nur der Teil darin, und darunter steht, wann er wirklich begann
- Uhr zurückgestellt: Ein laufender Ausfall behält seine Dauer. Bisher konnte er enden, bevor er begann, und
  zählte dann gar nicht
- Bereits Gespeichertes bleibt unverändert. Wann vor diesem Update nicht überwacht wurde, ist nicht bekannt;
  diese Zeit zählt weiter als überwacht und ist nach 30 Tagen aus der Anzeige verschwunden

## 0.6.4

- Verlauf: Bleibt ein Gerät weg, nachdem die Ursache eines Folgeausfalls behoben ist, zählt sein eigener Ausfall
  erst ab diesem Augenblick. Bisher kam die Zeit als Folge dazu, teils sogar doppelt. An der Ampel steht weiter,
  seit wann es wirklich fehlt
- Verlauf: Keine Zeit zählt mehr doppelt. Das kam auch vor, wenn nach einem Neustart von Home Assistant kurz der
  alte Wert dastand, wenn ein Profil aus- und wieder eingeschaltet oder die Meldezeit verlängert wurde
- Verlauf: Solange ein Profil ausgeschaltet ist oder angelernt wird, zählt nichts. Liste und Zeitachse zeigen
  jetzt immer dieselben Zeiten
- Bereits Gespeichertes bleibt erhalten, Überschneidungen darin zählen nur noch einmal. Wie lange ein schon
  beendeter Ausfall nur Folge war, ist nicht mehr bekannt; diese Einträge verschwinden nach 30 Tagen
- Neu laden direkt nach einem Ausfall: Er fehlt danach nicht mehr im Verlauf
- Board: Verschwindet eine Ampel und kommt zugleich eine andere dazu, steht die neue sofort da. Bisher konnte
  die Anzeige dabei hängen bleiben
- Board: Lässt sich ein Profil nicht ein- oder ausschalten, steht ein Hinweis am Schalter. Ein zweiter Versuch
  macht den ersten nicht rückgängig

## 0.6.3

- Folgeausfälle: Ist die Ursache behoben, gilt die volle Meldezeit jetzt wirklich ab diesem Augenblick. Bisher
  zählte sie schon ab der letzten Prüfung davor, die Ampel wurde also einige Sekunden zu früh rot
- Wird der Ausfallwächter während dieser Zeit neu geladen, läuft sie weiter. Bisher konnte die Ampel dabei
  sofort rot werden
- Die Meldung und das Attribut `wert` nennen den aktuellen Messwert statt den vom Beginn der Störung.
  Nachgeführt wird er höchstens einmal pro Minute, damit die Datenbank nicht vollläuft
- Board: Lässt sich etwas nicht speichern, steht ein Hinweis am Knopf, und verstellte Zeiten bleiben stehen
- Board: Was sich während einer Abfrage ändert, wird gleich danach nachgeholt
- Zweimal „Ja, ist normal“ gedrückt: Die beobachtete Grenze für die Nacht bleibt erhalten

## 0.6.2

- Ladezeiten: Ein Start zeigt zuerst nur die Integrationen mit ihrer Zeit. Aufgeklappt zeigt jede ihre Geräte
  und darin die einzelnen Werte. Bisher stand jeder Eintrag einzeln da, bei Shelly also jedes Gerät

## 0.6.1

- Viel weniger falsches Gelb bei selten benutzten Geräten: Ein Wert darf jetzt doppelt so lange stillstehen wie
  in seiner längsten Pause (bisher plus 20 %). Was öfter einen halben Tag steht, wird nicht mehr auf Stillstand
  geprüft. Nachgespielt mit vier Wochen echter Daten von 42 ruhigen Geräten sind das rund 2 statt 34 Fehlalarme
  pro Woche
- „lernt noch, wie oft sich der Wert ändert“ steht nur noch da, solange wirklich gelernt wird
- Umschalten auf „Manuell“, bevor etwas gelernt ist: Stillstand ist dann 24 Stunden erlaubt statt einer

## 0.6.0

- Solange Home Assistant noch anläuft, sind die Ampeln grau. Blau heißt damit nur noch „kein Alarm“

## 0.5.3

- Statistik, Verbrauchszähler und andere Helfer am Gerät werden nicht mehr als Anzeiger gewählt. Sie liefern
  weiter Werte, wenn das Gerät schon weg ist, die Ampel blieb dann gelb statt rot. Bereits gewählte Helfer
  werden beim nächsten Erneuern ausgetauscht
- Gerät umbenannt: Die Profile übernehmen alle neuen Namen, auch wenn viele Entitäten auf einmal anders heißen
  oder die Integration gerade aus war. Bisher gingen einzelne verloren und wurden als Ausfall gemeldet
- Ändern sich mehrere Profile zugleich, wird nur einmal neu geladen, und nichts geht dabei verloren

## 0.5.2

- Während der Lernzeit (24 Stunden) wird kein Ausfall gemeldet, auffällige Ampeln sind so lange blau
- Zeitachse: kürzere Namen

## 0.5.1

- Board hebt hervor, was gerade nicht angelernt wird, auch als eigene Karte (`ansicht: offen`)

## 0.5.0

- Neue Karten-Ansichten: Kacheln je Integration, Raster, Zeitachse über 30 Tage, Ring und schmale Leiste
- Design „Glas“, passend zum Energie-Atlas
- Seite mit Reitern für die Ansichten
- 14 weitere Sprachen für Board, Dialoge und Meldungen

## 0.4.1

- Nach der Anlaufzeit prüfen die Ampeln sofort statt erst beim nächsten Takt

## 0.3.2

- Sensor „Betrieb“ je Profil: Entitäten finden, Lernen, Lernt neu, Auto, Manuell, Aus

## 0.3.1

- Profil-Dialog: „Neu anlernen“ und Anzeige der gelernten Zeiten
- Board: Zeiten manueller Profile mit − und + ändern

## 0.3.0

- Modus je Profil: Lernen oder Manuell, im Profil und am Board
- „Neu anlernen“: Gelerntes vergessen und von vorn beobachten

## 0.2.4

- Sonnenstand über die aktuelle Schnittstelle von Home Assistant

## 0.2.3

- Regelmäßige kurze Aussetzer anlernen und die Meldezeit dafür verlängern

## 0.2.2

- Nachts offline: Das Board fragt nach, ob das normal ist, und richtet sich nach dem Sonnenstand

## 0.2.1

- „Wert muss sich regelmäßig ändern“: Prüfzeit nach 24 Stunden Beobachtung selbst bestimmen
- Integrations-Auswahl: Stillstand-Prüfung und freier Profilname sind vorgeschlagen

## 0.2.0

- Folgeausfälle: Profile können von anderen Ampeln abhängen
- Ausfälle der letzten 30 Tage je Ampel
- „Weiß ich schon“ für bekannte Ausfälle
- Neue Geräte überwachter Integrationen im Board aufnehmen oder ausblenden
- Knopf „Neu laden“ an roten und gelben Ampeln (abschaltbar)
- Profil: seltener gebrauchte Einstellungen stecken in einem aufklappbaren Teil

## 0.1.5

- Aktivste Werte je Gerät selbst wählen und alle x Tage erneuern

## 0.1.4

- Ein Wert, der stillsteht, macht die Ampel gelb statt rot. Rot heißt: offline oder Wert falsch
- Geräte und Integrationen: Ein Wert, der sich ändert, genügt für Grün

## 0.1.3

- Status-Karte: runde Ecken wie die anderen Karten

## 0.1.2

- Neue Karten: Status als Farbfläche fürs Startboard und kleine Kachel
- Board: große Zahlen je Farbe, antippen filtert die Liste

## 0.1.1

- Board: Übersicht wahlweise nach Integrationen oder Profilen
- Board: farbige Zahlen je Gruppe, auch eingeklappt

## 0.1.0

Erste Fassung: Profile, Ampeln für Entitäten, Geräte und Integrationen, Auswahl ganzer
Integrationen, Zeitfenster, Meldezeit, Erkennung von Start und Ende von Home Assistant,
Ladezeiten nach dem Start, Board als Seite und Karte.
