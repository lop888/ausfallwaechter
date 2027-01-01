"""Konstanten des Ausfallwächters."""

from __future__ import annotations

from enum import StrEnum

DOMAIN = "ausfallwaechter"
SUBENTRY_PROFIL = "profil"

CONF_ANLAUF = "anlaufzeit"
ANLAUF_STANDARD = 120
ANLAUF_MAX = 3600

CONF_ENTITAETEN = "entitaeten"
CONF_INTEGRATIONEN = "integrationen"
CONF_ZWECK = "zweck"
CONF_PRUEFUNGEN = "pruefungen"
CONF_MELDEZEIT = "meldezeit"
CONF_WERTE_GUT = "werte_gut"
CONF_WERTE_SCHLECHT = "werte_schlecht"
CONF_MIN = "wert_min"
CONF_MAX = "wert_max"
CONF_UNVERAENDERT = "unveraendert_seit"
CONF_ZEIT_AUTO = "zeit_automatisch"
CONF_VON = "zeit_von"
CONF_BIS = "zeit_bis"
CONF_LADEZEIT = "ladezeit"
CONF_ERNEUERN = "aktivste_erneuern"  # Tage; 0 heißt aus
ERNEUERN_STANDARD = 3
ERNEUERN_MAX = 365
CONF_MODUS = "modus"
MODUS_LERNEN = "lernen"
MODUS_MANUELL = "manuell"
MODI = [MODUS_LERNEN, MODUS_MANUELL]
MODUS_NEU = "neu"  # nur im Dialog: von vorn lernen
CONF_AUSSETZER = "aussetzer_lernen"
CONF_ABHAENGIG = "haengt_ab_von"
ABSCHNITT = "mehr"  # aufklappbarer Teil des Profils

CONF_BOARD = "board"
CONF_KNOPF = "neu_laden_knopf"
CONF_NUR_ADMIN = "nur_admin"
BOARD_AUS = "aus"
BOARD_SEITE = "seite"
BOARD_KARTE = "karte"
BOARDS = [BOARD_AUS, BOARD_SEITE, BOARD_KARTE]

BETRIEB = "-betrieb"  # Ende der Kennung des Betriebssensors
SCHALTER = "-schalter"  # Ende der Kennung des Profilschalters

ZWECK_ENTITAET = "entitaet"
ZWECK_INTEGRATION = "integration"
ZWECK_GERAET = "geraet"
ZWECKE = [ZWECK_ENTITAET, ZWECK_GERAET, ZWECK_INTEGRATION]

PRUEF_OFFLINE = "offline"
PRUEF_UNBEKANNT = "unbekannt"
PRUEF_WERT = "wert"
PRUEF_BEREICH = "bereich"
PRUEF_UNVERAENDERT = "unveraendert"
PRUEF_ZEITFENSTER = "zeitfenster"
# Das Zeitfenster schränkt nur ein; für sich allein prüft es nichts
PRUEF_ECHT = [
    PRUEF_OFFLINE,
    PRUEF_UNBEKANNT,
    PRUEF_WERT,
    PRUEF_BEREICH,
    PRUEF_UNVERAENDERT,
]
PRUEFUNGEN = [*PRUEF_ECHT, PRUEF_ZEITFENSTER]
# Diese Prüfungen brauchen Angaben auf der zweiten Seite
PRUEF_DETAILS = {PRUEF_WERT, PRUEF_BEREICH, PRUEF_UNVERAENDERT, PRUEF_ZEITFENSTER}


class Status(StrEnum):
    """Farbe der Ampel."""

    OK = "ok"  # grün
    GESTOERT = "gestoert"  # gelb: auffällig, Meldezeit läuft noch
    AUSFALL = "ausfall"  # rot
    PAUSE = "pause"  # blau: wird gerade nicht geprüft
    START = "start"  # grau: Home Assistant läuft erst an


class Betrieb(StrEnum):
    """Wie ein Profil gerade arbeitet."""

    SUCHT = "sucht"  # findet die aktivsten Entitäten
    LERNT = "lernt"  # bestimmt die Zeiten
    LERNT_NEU = "lernt_neu"  # von Hand neu angestoßen
    AUTO = "auto"  # angelernt, passt sich weiter an
    MANUELL = "manuell"
    AUS = "aus"


class Grund(StrEnum):
    """Warum die Ampel nicht grün ist."""

    FEHLT = "fehlt"
    OFFLINE = "offline"
    UNBEKANNT = "unbekannt"
    WERT = "wert"
    KEINE_ZAHL = "keine_zahl"
    ZU_NIEDRIG = "zu_niedrig"
    ZU_HOCH = "zu_hoch"
    UNVERAENDERT = "unveraendert"
    TEILWEISE = "teilweise"
    AUSSERHALB = "ausserhalb_zeitfenster"
    GEPLANT_OFFLINE = "geplant_offline"  # weg, aber außerhalb des Zeitfensters
    DEAKTIVIERT = "deaktiviert"
    LERNT = "lernt"  # auffällig, aber das Profil wird noch angelernt
    KEIN_WERT = "kein_wert"
    FOLGE = "folge"  # etwas, wovon es abhängt, ist ausgefallen
    BEKANNT = "bekannt"  # von Hand bestätigt
    AUSGESCHALTET = "ausgeschaltet"
    FEHLER = "fehler"  # ließ sich nicht prüfen; warum, steht im Log
    NICHT_BEWERTET = "nicht_bewertet"  # nur bei den Ladezeiten
