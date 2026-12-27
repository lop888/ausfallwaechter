# Änderungen

## 0.6.1

- Viel weniger falsches Gelb bei selten benutzten Geräten: Ein Wert darf jetzt doppelt so lange stillstehen wie
  in seiner längsten Pause (bisher plus 20 %). Was öfter einen halben Tag steht, wird nicht mehr auf Stillstand
  geprüft. Nachgespielt mit vier Wochen echter Daten von 42 ruhigen Geräten sind das rund 2 statt 34 Fehlalarme
  pro Woche
- „lernt noch, wie oft sich der Wert ändert“ steht nur noch da, solange wirklich gelernt wird
- Umschalten auf „Manuell“, bevor etwas gelernt ist: Stillstand ist dann 24 Stunden erlaubt statt einer

## 0.6.0

- Neuer Name: Ausfallwächter, bis 0.5.3 „HA Monitoring“. Beim Hinzufügen der Integration ziehen Profile,
  Gelerntes, Verlauf und Ampeln von selbst mit um. Karten heißen jetzt `custom:ausfallwaechter-board`, Aktionen
  beginnen mit `ausfallwaechter.`
- Solange Home Assistant noch anläuft, sind die Ampeln grau. Blau heißt damit nur noch „kein Alarm“

## 0.5.3

- Statistik, Verbrauchszähler und andere Helfer am Gerät werden nicht mehr als Anzeiger gewählt. Sie liefern
  weiter Werte, wenn das Gerät schon weg ist, die Ampel blieb dann gelb statt rot. Bereits gewählte Helfer
  tauscht HA Monitoring beim nächsten Erneuern aus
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

## 0.4.0

- Neuer Name: HA Monitoring, bis 0.3.2 „Statusampel“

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
