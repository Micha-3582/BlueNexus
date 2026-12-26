"""Benutzerverwaltung: Anmeldung, Passwort-Hashes.

- Passwoerter werden **nie** im Klartext gespeichert, nur als Hash
  (werkzeug/scrypt -- kommt mit Flask mit, keine Extra-Abhaengigkeit).
- Speicherung atomar mit Sperre.
- Beim allerersten Start wird ein Benutzer mit Zufallspasswort angelegt und
  dieses einmalig ins Log + nach initial-password.txt geschrieben.
"""
from __future__ import annotations

import re
import json
import os
import secrets
import threading
import time

from datetime import date

from werkzeug.security import check_password_hash, generate_password_hash

MIN_PASSWORD_LEN = 8
LEVELS = ("none", "read", "write")
_LEVEL_ORDER = {"none": 0, "read": 1, "write": 2}

# Rechte-Baukasten: pro Bereich einzeln "Kein Zugriff" / "Lesen" / "Schreiben".
# "Lesen" zeigt die Seite/Karte inkl. aller Werte (Zugangsdaten/Tokens ausgenommen -
# die bleiben ausschliesslich bei "Schreiben" sichtbar), "Schreiben" erlaubt Aendern.
AREAS = [
    # --- Menue "Dashboard"
    ("dashboard", "Dashboard", "Live-Werte, Verlauf, Preis/Ladeplan. Schreiben = Geräte schalten, eigene Schalter bedienen, Rechner aufwecken, Sofort-laden-Override, Ladetermine anlegen."),
    # --- Menue "Kameras"
    ("kameras", "Kameras", "Der Menüpunkt Kameras: Standbilder und Live-Ansicht der Kameras ansehen, die dieses Konto sehen darf (pro Kamera vom Administrator freigegeben). Kameras anlegen, umbenennen, Zugangsdaten ändern und entfernen darf nur ein Administrator."),
    # --- Menue "Verlaeufe"
    ("verlauf", "Verläufe", "Der Menüpunkt Verläufe: Diagramme der aufgezeichneten Messwerte (Netz, Verbrauch, Geräte, Sensoren) ansehen. Welche Werte aufgezeichnet werden und die Diagramme zusammenstellen darf nur ein Administrator."),
    # --- Menue "Smart Home"
    ("settings_geraete", "Smart Home: Aktoren, Soundmodule, Rollläden, Sensoren, Thermostate & Wake-on-LAN",
     "Die Reiter Aktoren (mit den Soundmodulen und Rollläden), Sensoren, Thermostate und Wake-on-LAN. Schreiben = die Geräte bedienen (schalten, drücken, aufwecken, Sound abspielen, Rollläden fahren). Anlegen, umbenennen, Symbol, „schaltbar“/„Dashboard“, Sichtbarkeit, PIN und entfernen darf immer nur ein Administrator."),
    ("smarthome_wol", "Smart Home: Wake-on-LAN",
     "Der Reiter Wake-on-LAN und die Rechner auf dem Dashboard. Lesen = die freigegebenen Rechner ansehen, Schreiben = aufwecken. Rechner anlegen, ändern, PIN setzen und löschen darf nur ein Administrator."),
    ("smarthome_logbuch", "Smart Home: Logbuch",
     "Der Reiter Logbuch: wer hat wann was bedient oder gemeldet. Ein Konto sieht nur die Einträge zu den Dingen, die ihm freigegeben sind (Türschlösser nur mit dem Recht Sicherheit); Meldungen zu Regeln, NFC und Anmeldungen bleiben Administratoren vorbehalten. Es gibt nur Ansehen – Lesen und Schreiben sind gleich. Standardmäßig hat kein Konto Zugriff."),
    ("smarthome_sicherheit", "Smart Home: Sicherheit (Türschlösser)",
     "Der Reiter Sicherheit (Türschlösser ansehen). Anlegen, umbenennen, entfernen und „Regeln dürfen öffnen“ festlegen darf nur ein Administrator."),
    ("rules", "Smart Home: Regeln",
     "Der Reiter Regeln (Wenn/Dann-Schaltungen und Abläufe). Achtung: Regeln schalten auch PIN-geschützte Geräte ohne PIN-Abfrage – „Schreiben“ nur an vertrauenswürdige Konten."),
    ("smarthome_einrichten", "Smart Home: Geräte suchen & einrichten",
     "Die Reiter Geräte suchen, Alexa (falls das Modul an ist) und Sonstiges: Systeme auswählen, Geräte suchen/hinzufügen, Zugangsdaten (CCU, Tuya, Zigbee), Homematic-Push und Alexa-Status; Freigaben für Alexa legt nur ein Administrator an. Zugangsdaten und Geräte-IP-Adressen sind nur bei „Schreiben“ im Klartext sichtbar."),
    ("smarthome_teilen", "Smart Home: Teilen (Fremde Quellen)",
     "Der Reiter Teilen: die Fremden Quellen ansehen. Schreiben = Einladungscodes anderer Anlagen einfügen, Quellen verbinden/löschen und Geräte von dort holen. „Lesen“ zeigt nur die Liste. Das Vergeben von Zugang an andere (Personen anlegen, Einladungscodes erzeugen, Geräte freigeben) darf immer nur ein Administrator. Die geholten Geräte bedienen darf, wer Geräte bedienen darf (Aktoren/Dashboard)."),
    ("smarthome_nfc", "Smart Home: NFC + QR",
     "Der Reiter NFC + QR: Tags, registrierte Handys und Freigaben ansehen. Die Adressen der Tags (damit kann ein Tag beschrieben werden) und die Adresse der Zentrale sind nur bei „Schreiben“ sichtbar. Schreiben = Tags anlegen/umbenennen/löschen, Handys registrieren und Freigaben ändern."),
    # --- Menue "Einstellungen"
    ("settings_anlage", "Einstellungen: Anlage", "Cerbo-Zugang, Batteriekapazität, Inbetriebnahme-Datum. Die Cerbo-IP-Adresse ist nur bei „Schreiben“ im Klartext sichtbar."),
    ("settings_tarif", "Einstellungen: Tarif & Laden", "Tibber/fester Tarif, Ladestrategie, Vertragskosten. Der Tibber-Zugangs-Token ist nur bei „Schreiben“ sichtbar."),
    ("settings_vrm", "Einstellungen: VRM", "Victron-VRM-Anbindung. Zugangsdaten nur bei „Schreiben“ sichtbar."),
    ("automation", "Einstellungen: Automatik (Überschuss)", "Überschuss-Automatik (Geräte bei PV-Überschuss zuschalten)."),
    ("settings_wetter", "Einstellungen: Wetter", "Standort für die Wettervorhersage."),
    ("settings_meldungen", "Einstellungen: Meldungen", "Telegram-Benachrichtigungen. Bot-Token nur bei „Schreiben“ sichtbar."),
    ("settings_anzeige", "Einstellungen: Dashboard", "Welche Kacheln das Dashboard zeigt und in welcher Reihenfolge."),
    ("settings_system", "Einstellungen: System", "Trockenlauf, Abfrage-Intervalle, App-Update."),
    # --- Konto & Verwaltung
    ("account", "Eigenes Konto", "Eigenen Benutzernamen und eigenes Passwort ändern können. Bei „Kein Zugriff“ bleiben Name und Passwort fest (z.B. für einen geteilten Demo-Zugang)."),
    ("user_management", "Benutzerverwaltung", "Andere Zugänge anlegen/ändern/löschen. Mindestens ein Zugang muss „Schreiben“ behalten."),
]
AREA_IDS = [a[0] for a in AREAS]

# Anzeige-Gruppen = Menuepunkte der App (fuer die Rechteverwaltung)
AREA_GROUPS = [
    ("dashboard", "Dashboard", ["dashboard"]),
    ("kameras", "Kameras", ["kameras"]),
    ("verlauf", "Verläufe", ["verlauf"]),
    ("smarthome", "Smart Home", ["settings_geraete", "smarthome_wol", "smarthome_logbuch", "smarthome_sicherheit", "rules", "smarthome_einrichten", "smarthome_teilen", "smarthome_nfc"]),
    ("einstellungen", "Einstellungen", ["settings_anlage", "settings_tarif", "settings_vrm", "automation", "settings_wetter",
                                          "settings_meldungen", "settings_anzeige", "settings_system"]),
    ("konto", "Konto & Verwaltung", ["account", "user_management"]),
]

# Neue Bereiche, die es frueher nicht gab: Fehlt der Eintrag in gespeicherten Rechten, gilt der Wert des alten Bereichs,
# damit bestehende Konten nach dem Update unveraendert weiterarbeiten koennen.
_INHERIT = {"smarthome_logbuch": "user_management", "smarthome_wol": "settings_geraete", "smarthome_sicherheit": "settings_geraete", "smarthome_einrichten": "settings_geraete", "smarthome_nfc": "user_management", "smarthome_teilen": "user_management", "verlauf": "user_management"}

PRESETS = {
    "admin": {a: "write" for a in AREA_IDS},
    "user": {a: ("write" if a in ("dashboard", "account") else "none") for a in AREA_IDS},
    "smarthome": {a: {"dashboard": "write", "account": "write", "settings_geraete": "write", "smarthome_wol": "write", "rules": "read", "automation": "read"}.get(a, "none") for a in AREA_IDS},
    "demo": {a: ("none" if a in ("user_management", "account", "kameras", "verlauf") else "read") for a in AREA_IDS},          # Kameras: nie standardmaessig fuer Demo-Konten
}
PRESET_LABELS = {
    "admin": ("Admin", "alles"),
    "user": ("Benutzer", "nur Dashboard"),
    "smarthome": ("Smart-Home-Nutzer", "Dashboard + Geräte, Regeln ansehen"),
    "demo": ("Demo", "alles ansehen"),
}


def normalize_permissions(perms: dict | None) -> dict:
    """Vervollstaendigt/bereinigt ein Rechte-Dict: unbekannte Bereiche raus, fehlende = 'none'."""
    perms = perms or {}
    out = {}
    for a in AREA_IDS:
        v = perms.get(a)
        if v not in LEVELS and a in _INHERIT:
            v = perms.get(_INHERIT[a])
        out[a] = v if v in LEVELS else "none"
    if out.get("user_management") == "write":              # Administratoren: Logbuch und Wake-on-LAN gehoeren immer dazu (auch wenn beim Aendern eines Kontos "Kein" gespeichert wurde)
        out["smarthome_logbuch"] = out["smarthome_wol"] = "write"
    return out


# Dashboard-Kacheln, die sich zusaetzlich zur globalen Einstellung (Einstellungen ->
# Dashboard-Kacheln) PRO BENUTZER weiter einschraenken lassen - muss zu TILE_IDS in
# index.html bzw. TILE_DEFS in admin.html passen.
DASHBOARD_TILES = [
    ("show_live_values", "Live-Werte (Victron)", "Momentanwerte von Netz/Verbrauch/Solar/Batterie."),
    ("show_energy_chart", "Energie (Verlauf)", "Balken-Diagramm Verbrauch/Solar/Batterie-SOC."),
    ("show_flow_chart", "Energieflüsse", "Woher der Strom kam und wohin er ging."),
    ("show_week_overview", "Wochenrückblick", "Solar/Verbrauch/Netz/Autarkie/Kosten der letzten 7 Tage."),
    ("show_month_overview", "Monatsüberblick", "Gleiche Werte je Kalendermonat, dauerhaft archiviert."),
    ("show_tibber_card", "Tibber-Kachel", "Preis jetzt, ESS-Modus, Bilanz. Nur bei dynamischem Tarif verfügbar."),
    ("show_override_card", "Sofort laden (Override)", "Erzwingt Netzladen unabhängig vom Preis."),
    ("show_price_plan", "Strompreis & Ladeplan", "Preiskurve mit Ladeplan, manuelle Termine markieren."),
    ("show_charge_log", "Ladevorgänge (heute)", "Protokoll geplanter/durchgeführter Ladungen."),
    ("show_ev_card", "Manuelle Ladetermine", "Formular zum Anlegen eines Ladetermins."),
    ("show_favorites_card", "Favoriten", "Die mit einem Stern markierten Geräte, Schalter und Sensoren an einer Stelle."),
    ("show_shelly_card", "Geräte (Smart Home)", "Schalter für Steckdosen, Lichter und andere Aktoren (Shelly, Tasmota, Tuya, Homematic)."),
    ("show_virtual_card", "Eigene Schalter & Aktionen (Software)", "Selbst angelegte Knöpfe und Schalter sowie „Rechner aufwecken“ (Wake-on-LAN)."),
    ("show_sensors_card", "Sensoren (Smart Home)", "Ja/Nein-Anzeige und Messwerte der Sensoren (z. B. Fenster, Bewegung, Temperatur)."),
    ("show_verlauf_card", "Verlauf (Diagramme)", "Die im Menüpunkt Verläufe mit „Auf dem Dashboard zeigen“ markierten Diagramme (braucht das Recht „Verläufe“)."),
    ("show_savings_card", "Ersparnis", "Was PV, Akku und Steuerung gegenüber „alles aus dem Netz“ sparen."),
    ("show_plansim_card", "Ladeplan-Simulation (Test)", "Vorschlag des EMS-Planers im Vergleich zur bisherigen Steuerung – steuert nichts. Nur bei dynamischem Tarif."),
    ("show_weather_card", "Wetter", "Wettervorhersage für den Standort (Standort im Reiter „Wetter“)."),
]
DASHBOARD_TILE_KEYS = [k for k, _, _ in DASHBOARD_TILES]
ALWAYS_TILES = {"show_favorites_card"}          # fuer jedes Konto da: die Admin-Obergrenze und die Kachel-Liste in "Meine Ansicht" nehmen sie nicht weg; abschalten kann sie nur das Konto selbst (hide_favorites)

# Module (siehe store.modules): welche Rechte-Bereiche und Dashboard-Kacheln nur zu einem Modul gehoeren. Ist ein Modul aus, gelten seine
# Bereiche fuer alle Konten als "Kein Zugriff" (gespeicherte Rechte bleiben unveraendert und wirken wieder, sobald das Modul an ist).
MODULE_AREAS = {
    "energy": ("settings_anlage", "settings_tarif", "settings_vrm", "automation"),
    "smarthome": ("settings_geraete", "smarthome_wol", "smarthome_logbuch", "smarthome_sicherheit", "rules", "smarthome_einrichten", "smarthome_teilen", "smarthome_nfc", "automation"),      # Ueberschuss-Automatik schaltet Geraete: braucht Energie UND Smart Home
    "cameras": ("kameras",),
    "verlauf": ("verlauf",),
}
MODULE_TILES = {
    "energy": ("show_live_values", "show_energy_chart", "show_flow_chart", "show_week_overview", "show_month_overview", "show_tibber_card",
               "show_override_card", "show_price_plan", "show_charge_log", "show_ev_card", "show_savings_card", "show_plansim_card"),
    "smarthome": ("show_favorites_card", "show_shelly_card", "show_virtual_card", "show_sensors_card"),
    "cameras": (),
    "verlauf": ("show_verlauf_card",),
}


def _off(mods: dict, table: dict) -> set:
    return {x for m, items in table.items() if not mods.get(m, True) for x in items}


def mask_permissions(perms: dict, mods: dict) -> dict:
    """Kopie der Rechte, in der die Bereiche ausgeschalteter Module auf 'none' stehen."""
    off = _off(mods, MODULE_AREAS)
    return {k: ("none" if k in off else v) for k, v in perms.items()} if off else perms


def visible_groups(mods: dict) -> list:
    off = _off(mods, MODULE_AREAS)
    out = []
    for gid, label, areas in AREA_GROUPS:
        keep = [a for a in areas if a not in off]
        if keep:
            out.append((gid, label, keep))
    return out


def visible_areas(mods: dict) -> list:
    off = _off(mods, MODULE_AREAS)
    return [a for a in AREAS if a[0] not in off]


def visible_tiles(mods: dict) -> list:
    off = _off(mods, MODULE_TILES)
    return [t for t in DASHBOARD_TILES if t[0] not in off]


def normalize_tiles(tiles) -> list | None:
    """None = keine zusaetzliche Einschraenkung (zeigt, was die globale Einstellung erlaubt).
    Sonst eine Liste bekannter Kachel-Schluessel - unbekannte fallen raus."""
    if tiles is None:
        return None
    if not isinstance(tiles, list):
        return None
    keep = [k for k in tiles if k in DASHBOARD_TILE_KEYS]
    return keep if len(keep) < len(DASHBOARD_TILE_KEYS) else None    # alles angehakt = keine Einschraenkung


FAVORITE_KINDS = ("shelly", "sensor", "virtual", "wol")


def normalize_favorites(refs) -> list:
    """Favoriten-Liste bereinigen: nur "art:id" mit bekannter Art, eindeutig, begrenzt."""
    out = []
    for r in refs if isinstance(refs, list) else []:
        if isinstance(r, str) and ":" in r and r.split(":", 1)[0] in FAVORITE_KINDS and 0 < len(r.split(":", 1)[1]) <= 64 and r not in out and len(out) < 300:
            out.append(r)
    return out


def complete_tile_order(order) -> list:
    """Immer eine vollstaendige Reihenfolge aller bekannten Kacheln (unbekannte raus, fehlende hinten in Standardreihenfolge)."""
    known = []
    for k in order or []:
        if k in DASHBOARD_TILE_KEYS and k not in known:
            known.append(k)
    return known + [k for k in DASHBOARD_TILE_KEYS if k not in known]


def normalize_tile_order(order) -> list | None:
    """None = Standardreihenfolge. Sonst eine vollstaendige Reihenfolge aller bekannten Kacheln -
    unbekannte Schluessel fallen raus, fehlende werden hinten angehaengt."""
    if not isinstance(order, list):
        return None
    known = [k for k in order if k in DASHBOARD_TILE_KEYS]
    result = known + [k for k in DASHBOARD_TILE_KEYS if k not in known]
    return None if result == DASHBOARD_TILE_KEYS else result


def has_level(perms: dict, area: str, need: str) -> bool:
    return _LEVEL_ORDER.get((perms or {}).get(area, "none"), 0) >= _LEVEL_ORDER[need]


def is_full_admin(perms: dict) -> bool:
    """Kann Benutzer verwalten - die einzige Faehigkeit, die nie ganz verschwinden darf
    (sonst kaeme niemand mehr an die Benutzerverwaltung heran)."""
    return (perms or {}).get("user_management") == "write"


class UserError(Exception):
    """Fachlicher Fehler, dessen Text direkt dem Nutzer gezeigt werden darf."""


def _norm(username: str) -> str:
    return (username or "").strip().lower()


ACTIVE_WRITE_EVERY_S = 600.0                                      # "zuletzt aktiv" wird hoechstens alle 10 Minuten gespeichert
USERNAME_RE = re.compile(r"[A-Za-z0-9ÄÖÜäöüß][A-Za-z0-9ÄÖÜäöüß ._@-]{0,39}")      # neue Benutzernamen: Buchstaben, Ziffern, Leerzeichen und . _ @ - (keine HTML-/Sonderzeichen)
_DUMMY_HASH = generate_password_hash("kein-solcher-benutzer")                   # fuer gleiche Rechenzeit bei unbekanntem Konto (kein Raten, welche Namen es gibt)


def is_expired(user: dict) -> bool:
    """True, wenn der Zugang ein gesetztes Ablaufdatum hat und das heute schon vorbei ist.
    `expires` = "YYYY-MM-DD", gueltig bis einschliesslich diesem Tag (23:59)."""
    expires = user.get("expires")
    if not expires:
        return False
    try:
        return date.today().isoformat() > expires
    except Exception:                                    # noqa: BLE001
        return False


_RECOVERY_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"                  # ohne I, O, 0, 1 (Verwechslungsgefahr beim Abschreiben)


def new_recovery_key() -> str:
    """20 Zeichen (100 Bit) in 4er-Gruppen zu je 5: XXXXX-XXXXX-XXXXX-XXXXX."""
    raw = "".join(secrets.choice(_RECOVERY_ALPHABET) for _ in range(20))
    return "-".join(raw[i:i + 5] for i in range(0, 20, 5))


def _norm_recovery(key: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(key or "").upper())


class UserStore:
    """Benutzerspeicher, der sich mit der Datei auf der Platte abgleicht."""

    def __init__(self, path: str):
        self.path = path
        self._lock = threading.RLock()
        self._users: dict[str, dict] = {}
        self._stamp = None
        self._active_seen: dict[str, float] = {}                  # Konto -> zuletzt gespeicherter Zeitpunkt von "zuletzt aktiv" (spart das Anfassen der Datei)
        self._load()

    def _file_stamp(self):
        try:
            st = os.stat(self.path)
            return (st.st_mtime_ns, st.st_size)
        except OSError:
            return None

    def _load(self) -> None:
        stamp = self._file_stamp()
        if os.path.exists(self.path):
            try:
                with open(self.path, "r", encoding="utf-8-sig") as fh:
                    data = json.load(fh)
                self._users = data.get("users", {}) if isinstance(data, dict) else {}
            except Exception:
                self._users = {}
        else:
            self._users = {}
        for u in self._users.values():
            self._migrate(u)
        self._stamp = stamp
        changed = self._ensure_owner()
        changed = self._ensure_session_ids() or changed
        if changed and os.path.exists(self.path):
            self._write()

    def _ensure_session_ids(self) -> bool:
        """Jedes Konto hat eine zufaellige Kennung (uid, entsteht beim Anlegen neu - auch bei einem spaeteren Konto mit gleichem Namen) und einen
        Sitzungszaehler (sess_epoch, steigt bei jeder Passwortaenderung). Beides steht im Anmelde-Cookie: so endet eine Sitzung, wenn das Konto
        geloescht und neu angelegt oder das Passwort geaendert wird. Aeltere Datensaetze bekommen beides beim Einlesen. True, wenn etwas geaendert wurde."""
        changed = False
        for u in self._users.values():
            if not u.get("uid"):
                u["uid"] = secrets.token_hex(8)
                changed = True
            if "sess_epoch" not in u:
                u["sess_epoch"] = 0
                changed = True
            if "legacy_session_ok" not in u:          # Konto bestand schon vor dieser Funktion: Anmeldungen ohne Kennung (Cookie von frueher) gelten noch, solange sich das Passwort nicht geaendert hat
                u["legacy_session_ok"] = True
                changed = True
        return changed

    def _ensure_owner(self) -> bool:
        """Das erste angelegte Konto ist das Hauptkonto (owner): immer Administrator, nie loeschbar. Aeltere Datenbestaende ohne Kennzeichen:
        der aelteste Administrator (sonst das aelteste Konto) wird Hauptkonto. True, wenn etwas geaendert wurde."""
        if not self._users:
            return False
        changed = False
        owners = [u for u in self._users.values() if u.get("owner")]
        if not owners:
            first = sorted(self._users.values(), key=lambda u: (not is_full_admin(u.get("permissions")), u.get("created") or 0))[0]
            first["owner"] = True
            owners, changed = [first], True
        for o in owners[1:]:                                     # nur eines (z. B. nach dem Zusammenfuehren zweier Dateien)
            o.pop("owner", None)
            changed = True
        o = owners[0]
        if not is_full_admin(o.get("permissions")):
            o["permissions"] = dict(PRESETS["admin"])
            o["expires"] = None
            changed = True
        return changed

    @staticmethod
    def _migrate(user: dict) -> None:
        """Alte Datensaetze (nur `role`, oder noch aelter: gar nichts) auf das
        Rechte-Baukasten-Modell heben - einmalig beim Einlesen, ohne extra Migrationsschritt."""
        if "permissions" in user:
            user["permissions"] = normalize_permissions(user["permissions"])
            return
        role = user.pop("role", None) or "admin"
        user["permissions"] = dict(PRESETS.get(role, PRESETS["admin"]))

    def _sync(self) -> None:
        if self._file_stamp() != self._stamp:
            self._load()

    def _write(self) -> None:
        tmp = f"{self.path}.tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"users": self._users}, fh, indent=2, ensure_ascii=False)
        try:
            os.chmod(tmp, 0o600)                                  # Passwort-Hashes: nur der Besitzer darf lesen (unter Windows wirkungslos)
        except OSError:
            pass
        os.replace(tmp, self.path)
        self._stamp = self._file_stamp()

    def get(self, username: str):
        with self._lock:
            self._sync()
            return self._users.get(_norm(username))

    def is_empty(self) -> bool:
        with self._lock:
            self._sync()
            return not self._users

    def usernames(self) -> list[str]:
        with self._lock:
            self._sync()
            return [u["username"] for u in self._users.values()]

    def list(self) -> list[dict]:
        """Alle Benutzer (ohne Passwort-Hash) fuer die Verwaltung im Adminbereich."""
        with self._lock:
            self._sync()
            out = []
            for u in self._users.values():
                d = dict(u)
                d["has_recovery"] = bool(d.get("recovery_hash"))
                d["twofa"] = bool(d.get("totp_secret"))
                for k in ("pw_hash", "recovery_hash", "totp_secret", "totp_pending", "totp_last", "recovery2fa"):
                    d.pop(k, None)
                d["permissions"] = normalize_permissions(d.get("permissions"))
                d["dashboard_tiles"] = normalize_tiles(d.get("dashboard_tiles"))
                d["dashboard_order"] = normalize_tile_order(d.get("dashboard_order"))
                out.append(d)
            return sorted(out, key=lambda d: d.get("created") or 0)

    def full_admin_count(self) -> int:
        with self._lock:
            self._sync()
            return self._full_admin_count_locked()

    def _full_admin_count_locked(self) -> int:
        """Wie full_admin_count(), aber ohne erneut den Lock zu holen (nur intern, Lock ist schon gehalten)."""
        return sum(1 for u in self._users.values() if is_full_admin(u.get("permissions")))

    def verify(self, username: str, password: str):
        """Gibt den Benutzer zurueck oder None. Aktualisiert last_login. Ein
        abgelaufener Zugang (siehe `expires`) wird wie ein falsches Passwort behandelt."""
        with self._lock:
            self._sync()
            user = self._users.get(_norm(username))
            if not user or not password:
                check_password_hash(_DUMMY_HASH, password or "x")                 # gleich lange Pruefung wie bei einem echten Konto
                return None
            if not check_password_hash(user["pw_hash"], password):
                return None
            if is_expired(user):
                return None
            user["last_login"] = time.time()
            self._write()
            return dict(user)

    def touch(self, username: str, now: float | None = None) -> bool:
        """Merkt, dass dieses Konto gerade etwas bedient hat („zuletzt aktiv“). Gespeichert wird hoechstens alle ACTIVE_WRITE_EVERY_S Sekunden,
        sonst wuerde jede Bedienung die Benutzerdatei neu schreiben. True, wenn gespeichert wurde."""
        key = _norm(username)
        now = time.time() if now is None else now
        if now - self._active_seen.get(key, 0.0) < ACTIVE_WRITE_EVERY_S:
            return False
        with self._lock:
            self._sync()
            user = self._users.get(key)
            if not user:
                return False
            last = float(user.get("last_active") or 0)
            if now - last < ACTIVE_WRITE_EVERY_S:
                self._active_seen[key] = last
                return False
            user["last_active"] = now
            self._write()
        self._active_seen[key] = now
        return True

    def create(self, username: str, password: str, permissions: dict | None = None,
               expires: str | None = None, dashboard_tiles=None, dashboard_order=None, admin: bool | None = None) -> dict:
        """admin=None: wie bisher aus den Rechten ableiten (Benutzerverwaltung = Schreiben). Sonst entscheidet allein das Kennzeichen:
        True = Administrator (alle Rechte), False = normales Konto (Benutzerverwaltung nie 'Schreiben')."""
        key = _norm(username)
        if not key:
            raise UserError("Benutzername darf nicht leer sein.")
        if not USERNAME_RE.fullmatch(username.strip()):
            raise UserError("Benutzername: 1 bis 40 Zeichen – Buchstaben, Ziffern, Leerzeichen und . _ @ - (keine anderen Sonderzeichen).")
        if len(password or "") < MIN_PASSWORD_LEN:
            raise UserError(f"Passwort muss mindestens {MIN_PASSWORD_LEN} Zeichen haben.")
        perms = normalize_permissions(permissions if permissions is not None else PRESETS["admin"])
        with self._lock:
            self._sync()
            if key in self._users:
                raise UserError("Benutzername ist bereits vergeben.")
            first = not self._users                  # das erste Konto ueberhaupt = Hauptkonto
            is_admin = True if first else (is_full_admin(perms) if admin is None else bool(admin))
            perms = dict(PRESETS["admin"]) if is_admin else self._clamp(perms)
            if is_admin:
                expires = None                        # Administratoren laufen nie ab
            user = {
                "username": username.strip(),
                "pw_hash": generate_password_hash(password),
                "uid": secrets.token_hex(8),
                "sess_epoch": 0,
                "legacy_session_ok": False,           # neues Konto: nie eine Anmeldung ohne Kennung annehmen
                "created": time.time(),
                "last_login": None,
                "permissions": perms,
                "expires": expires or None,          # "YYYY-MM-DD" oder None (unbegrenzt)
                "dashboard_tiles": normalize_tiles(dashboard_tiles),
                "dashboard_order": normalize_tile_order(dashboard_order),
            }
            if first:
                user["owner"] = True
            self._users[key] = user
            self._write()
            return dict(user)

    def set_dashboard_tiles(self, username: str, tiles) -> dict:
        """Admin-Obergrenze: was dieses Konto ueberhaupt sehen KANN (siehe Weitere Benutzer)."""
        key = _norm(username)
        with self._lock:
            self._sync()
            user = self._users.get(key)
            if not user:
                raise UserError("Benutzer nicht gefunden.")
            user["dashboard_tiles"] = normalize_tiles(tiles)
            self._write()
            return dict(user)

    def set_dashboard_order(self, username: str, order) -> dict:
        """Vom Administrator vorgegebene Kachel-Reihenfolge fuer dieses Konto (None = die globale Reihenfolge)."""
        key = _norm(username)
        with self._lock:
            self._sync()
            user = self._users.get(key)
            if not user:
                raise UserError("Benutzer nicht gefunden.")
            user["dashboard_order"] = normalize_tile_order(order)
            self._write()
            return dict(user)

    def set_hide_favorites(self, username: str, hide: bool) -> dict:
        """Das Konto will die Favoriten-Kachel (und die Sterne) nicht sehen - rein persoenliche Wahl ("Meine Ansicht")."""
        key = _norm(username)
        with self._lock:
            self._sync()
            user = self._users.get(key)
            if not user:
                raise UserError("Benutzer nicht gefunden.")
            if hide:
                user["hide_favorites"] = True
            else:
                user.pop("hide_favorites", None)
            self._write()
            return dict(user)

    def set_hidden_items(self, username: str, refs) -> dict:
        """Geraete/Sensoren/Schalter/Rechner, die dieses Konto auf SEINEM Dashboard nicht sehen will - rein persoenlich (Auge in der Geraeteliste)."""
        key = _norm(username)
        clean = normalize_favorites(refs)
        with self._lock:
            self._sync()
            user = self._users.get(key)
            if not user:
                raise UserError("Benutzer nicht gefunden.")
            if clean:
                user["hidden_items"] = clean
            else:
                user.pop("hidden_items", None)
            self._write()
            return dict(user)

    def set_favorites(self, username: str, refs) -> dict:
        """Favoriten des Kontos (Sterne): geordnete Liste wie "shelly:ID", "sensor:ID", "virtual:ID", "wol:ID" - rein persoenlich."""
        key = _norm(username)
        clean = normalize_favorites(refs)
        with self._lock:
            self._sync()
            user = self._users.get(key)
            if not user:
                raise UserError("Benutzer nicht gefunden.")
            if clean:
                user["favorites"] = clean
            else:
                user.pop("favorites", None)
            self._write()
            return dict(user)

    def set_camera_order(self, username: str, ids) -> dict:
        """Eigene Reihenfolge der Kameras auf der Kameras-Seite (nur Kamera-IDs, eindeutig, begrenzt)."""
        key = _norm(username)
        clean = []
        for i in ids if isinstance(ids, list) else []:
            if isinstance(i, str) and i and i not in clean and len(clean) < 200:
                clean.append(i[:64])
        with self._lock:
            self._sync()
            user = self._users.get(key)
            if not user:
                raise UserError("Benutzer nicht gefunden.")
            user["camera_order"] = clean
            self._write()
            return dict(user)

    LIST_ORDER_KEYS = ("shelly-devs", "ac-devs", "hm-sensors", "hm-setpoints", "hm-locks", "hm-sounds", "hm-blinds", "virtual-list", "wol-list")

    def set_list_order(self, username: str, key: str, ids) -> dict:
        """Eigene Reihenfolge einer Liste auf der Smart-Home-Seite (Geraete, Sensoren, ...) - rein persoenlich, aendert die Reihenfolge des Administrators nicht."""
        if key not in self.LIST_ORDER_KEYS:
            raise UserError("Unbekannte Liste.")
        clean = []
        for i in ids if isinstance(ids, list) else []:
            if isinstance(i, str) and i and i not in clean and len(clean) < 300:
                clean.append(i[:64])
        norm = _norm(username)
        with self._lock:
            self._sync()
            user = self._users.get(norm)
            if not user:
                raise UserError("Benutzer nicht gefunden.")
            orders = user.get("list_orders") if isinstance(user.get("list_orders"), dict) else {}
            if clean:
                orders[key] = clean
            else:
                orders.pop(key, None)
            if orders:
                user["list_orders"] = orders
            else:
                user.pop("list_orders", None)
            self._write()
            return dict(user)

    def set_my_tiles(self, username: str, tiles) -> dict:
        """Eigene Wahl des Kontos selbst ("Meine Ansicht") - schraenkt innerhalb der Admin-
        Obergrenze (dashboard_tiles) weiter ein, kann sie aber nie ueberschreiben/erweitern."""
        key = _norm(username)
        with self._lock:
            self._sync()
            user = self._users.get(key)
            if not user:
                raise UserError("Benutzer nicht gefunden.")
            user["my_tiles"] = normalize_tiles(tiles)
            self._write()
            return dict(user)

    def set_my_order(self, username: str, order, explicit: bool = True) -> dict:
        """Eigene Kachel-Reihenfolge des Kontos ("Meine Ansicht"). explicit=True: bewusst gewaehlt (nur so gespeichert, wenn sie von der Grundlage abweicht);
        aeltere Eintraege ohne diese Markierung gelten als vermutlich unveraendert gespeicherte Standardreihenfolge."""
        key = _norm(username)
        with self._lock:
            self._sync()
            user = self._users.get(key)
            if not user:
                raise UserError("Benutzer nicht gefunden.")
            user["my_order"] = normalize_tile_order(order)
            if user["my_order"] is not None and explicit:
                user["my_order_explicit"] = True
            else:
                user.pop("my_order_explicit", None)
            self._write()
            return dict(user)

    def set_permissions(self, username: str, permissions: dict) -> dict:
        key = _norm(username)
        with self._lock:
            self._sync()
            user = self._users.get(key)
            if not user:
                raise UserError("Benutzer nicht gefunden.")
            if is_full_admin(user.get("permissions")):                  # Administratoren haben immer alle Rechte; ob jemand Administrator ist, aendert nur set_admin
                return dict(user)
            user["permissions"] = self._clamp(normalize_permissions(permissions))
            self._write()
            return dict(user)

    @staticmethod
    def _clamp(perms: dict) -> dict:
        """Normale Konten bekommen die Benutzerverwaltung nie auf 'Schreiben' (das ist allein Administratoren vorbehalten)."""
        perms = dict(perms)
        if perms.get("user_management") == "write":
            perms["user_management"] = "read"
        return perms

    def set_admin(self, username: str, admin: bool) -> dict:
        key = _norm(username)
        with self._lock:
            self._sync()
            user = self._users.get(key)
            if not user:
                raise UserError("Benutzer nicht gefunden.")
            if admin:
                user["permissions"] = dict(PRESETS["admin"])
                user["expires"] = None
            else:
                if user.get("owner"):
                    raise UserError("Das Hauptkonto bleibt immer Administrator.")
                if is_full_admin(user.get("permissions")):
                    if self._full_admin_count_locked() <= 1:
                        raise UserError("Mindestens ein Zugang muss Administrator bleiben.")
                    user["permissions"] = self._clamp(user["permissions"])
                    user["permissions"]["user_management"] = "none"
            self._write()
            return dict(user)

    def owner_key(self):
        with self._lock:
            self._sync()
            return next((k for k, u in self._users.items() if u.get("owner")), None)

    def set_expires(self, username: str, expires: str | None) -> dict:
        key = _norm(username)
        with self._lock:
            self._sync()
            user = self._users.get(key)
            if not user:
                raise UserError("Benutzer nicht gefunden.")
            if expires and is_full_admin(user.get("permissions")):
                raise UserError("Ein Administrator-Zugang kann nicht ablaufen.")
            user["expires"] = expires or None
            self._write()
            return dict(user)

    def delete(self, username: str) -> None:
        key = _norm(username)
        with self._lock:
            self._sync()
            user = self._users.get(key)
            if not user:
                raise UserError("Benutzer nicht gefunden.")
            if user.get("owner"):
                raise UserError("Das Hauptkonto (der erste Administrator) kann nicht gelöscht werden.")
            if is_full_admin(user.get("permissions")) and self._full_admin_count_locked() <= 1:
                raise UserError("Der letzte Administrator kann nicht gelöscht werden.")
            del self._users[key]
            self._write()

    # ---- Wiederherstellungsschluessel: einmal angezeigt, nur als Hash gespeichert; setzt das Passwort dieses Kontos zurueck (siehe pwreset.py)
    def set_recovery(self, username: str) -> str:
        key = new_recovery_key()
        with self._lock:
            self._sync()
            user = self._users.get(_norm(username))
            if not user:
                raise UserError("Benutzer nicht gefunden.")
            user["recovery_hash"] = generate_password_hash(_norm_recovery(key))
            self._write()
        return key

    def has_recovery(self, username: str) -> bool:
        with self._lock:
            self._sync()
            return bool((self._users.get(_norm(username)) or {}).get("recovery_hash"))

    def verify_recovery(self, username: str, key: str) -> bool:
        with self._lock:
            self._sync()
            user = self._users.get(_norm(username))
            h = (user or {}).get("recovery_hash")
            ok = check_password_hash(h or _DUMMY_HASH, _norm_recovery(key) or "x")      # gleich lange Pruefung, auch ohne Konto/Schluessel
            return bool(user and h and ok and not is_expired(user))

    # ---- Zwei-Faktor-Anmeldung (TOTP, siehe totp.py): Geheimnis im Klartext (der Server muss es kennen), Rettungscodes nur als Hash
    def has_2fa(self, username: str) -> bool:
        with self._lock:
            self._sync()
            return bool((self._users.get(_norm(username)) or {}).get("totp_secret"))

    def set_pending_2fa(self, username: str, secret: str) -> None:
        with self._lock:
            self._sync()
            user = self._users.get(_norm(username))
            if not user:
                raise UserError("Benutzer nicht gefunden.")
            user["totp_pending"] = secret
            self._write()

    def pending_2fa(self, username: str) -> str:
        with self._lock:
            self._sync()
            return str((self._users.get(_norm(username)) or {}).get("totp_pending") or "")

    def enable_2fa(self, username: str, recovery_hashes: list, step: int) -> None:
        with self._lock:
            self._sync()
            user = self._users.get(_norm(username))
            if not user or not user.get("totp_pending"):
                raise UserError("Keine Einrichtung offen.")
            user["totp_secret"] = user.pop("totp_pending")
            user["totp_last"] = int(step)
            user["recovery2fa"] = list(recovery_hashes)
            self._write()

    def disable_2fa(self, username: str) -> None:
        with self._lock:
            self._sync()
            user = self._users.get(_norm(username))
            if not user:
                raise UserError("Benutzer nicht gefunden.")
            for k in ("totp_secret", "totp_pending", "totp_last", "recovery2fa"):
                user.pop(k, None)
            self._write()

    def recovery_left_2fa(self, username: str) -> int:
        with self._lock:
            self._sync()
            return len((self._users.get(_norm(username)) or {}).get("recovery2fa") or [])

    def check_second_factor(self, username: str, code: str, verify_totp, hash_recovery) -> bool:
        """6-stelliger Code (nur einmal je Zeitschritt) oder einer der Rettungscodes (nur einmal)."""
        with self._lock:
            self._sync()
            user = self._users.get(_norm(username))
            if not user or not user.get("totp_secret"):
                return False
            step = verify_totp(user["totp_secret"], code, int(user.get("totp_last") or 0))
            if step:
                user["totp_last"] = step
                self._write()
                return True
            h = hash_recovery(code)
            if h in (user.get("recovery2fa") or []) and len("".join(c for c in (code or "") if c.isalnum())) == 8:
                user["recovery2fa"].remove(h)
                self._write()
                return True
            return False

    def update_password(self, username: str, password: str) -> dict:
        key = _norm(username)
        if len(password or "") < MIN_PASSWORD_LEN:
            raise UserError(f"Passwort muss mindestens {MIN_PASSWORD_LEN} Zeichen haben.")
        with self._lock:
            self._sync()
            user = self._users.get(key)
            if not user:
                raise UserError("Benutzer nicht gefunden.")
            user["pw_hash"] = generate_password_hash(password)
            user["sess_epoch"] = int(user.get("sess_epoch") or 0) + 1        # alle bestehenden Sitzungen (Cookies) dieses Kontos enden
            self._write()
            return dict(user)

    def rename(self, old_username: str, new_username: str) -> dict:
        """Aendert den Benutzernamen (Passwort-Hash bleibt erhalten)."""
        old_key = _norm(old_username)
        new_key = _norm(new_username)
        if not new_key:
            raise UserError("Benutzername darf nicht leer sein.")
        with self._lock:
            self._sync()
            user = self._users.get(old_key)
            if not user:
                raise UserError("Benutzer nicht gefunden.")
            if new_key != old_key and new_key in self._users:
                raise UserError("Benutzername ist bereits vergeben.")
            user["username"] = new_username.strip()
            if new_key != old_key:
                del self._users[old_key]
                self._users[new_key] = user
            self._write()
            return dict(user)



def new_secret_key(path: str) -> bytes:
    """Signaturschluessel fuer Sitzungs-Cookies -- muss Neustarts ueberleben,
    sonst wird bei jedem Restart jeder abgemeldet."""
    if os.path.exists(path):
        try:
            with open(path, "rb") as fh:
                key = fh.read().strip()
            if len(key) >= 32:
                return key
        except OSError:
            pass
    key = secrets.token_hex(32).encode()
    tmp = f"{path}.tmp"
    with open(tmp, "wb") as fh:
        fh.write(key)
    os.replace(tmp, path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return key
