"""
Offene Lese-Schnittstelle fuer andere Programme (API v1) - nur im lokalen Netz, nur lesend.

Gedacht fuer alles, was Zustaende aus BlueNexus lesen will: ein Info-Monitor, ein Skript, ein anderes Smart-Home-System, ein eigenes Projekt.
Mit Teilen (share.py, zwischen zwei BlueNexus-Anlagen, auch ueber das Internet) hat sie nichts zu tun: eigene Schluessel, eigene Datei,
eigener Pfad (/api/v1/...). Die Teilen-Funktion bleibt unveraendert.

Schluessel:
- Ein Administrator legt in den Einstellungen Schluessel an (Name, welche Sensoren/Geraete/Schalter, optional erlaubte Absenderadressen).
- Der Schluessel (bnxapi_...) wird nur EINMAL angezeigt, gespeichert wird nur ein Hash (api_keys.json, nicht im Repo).
- Rechte: nur lesen. Nichts schalten, nichts aendern, keine Zugangsdaten, keine internen Adressen oder PINs in der Antwort.

Nur lokales Netz (lan_request_ok):
- Die Absenderadresse der Verbindung muss aus einem privaten Netz kommen (10.x, 172.16-31.x, 192.168.x, 127.x, fe80::, fc00::/7) ...
- ... und die Anfrage darf nicht ueber Cloudflare (Tunnel) oder einen fremden Proxy hereinkommen. Der Tunnel verbindet von localhost, deshalb
  reicht die Adresse allein nicht: Cloudflare-Kopfzeilen (CF-Connecting-IP, CF-Ray ...) sowie weitergeleitete oeffentliche Adressen
  (X-Forwarded-For, X-Real-IP, Forwarded) fuehren zur Ablehnung. Auch bei laufendem Tunnel ist die Schnittstelle von aussen nicht erreichbar.

Aenderungszeitpunkt: BlueNexus merkt sich (api_changes.json), seit wann ein Eintrag seinen aktuellen Zustand hat ("changed_at"). Ein
Hintergrundlauf liest dazu alle paar Sekunden die freigegebenen Eintraege; nach einem Neustart bleibt der Zeitpunkt erhalten, solange sich
der Zustand nicht geaendert hat.
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import logging
import os
import re
import secrets
import threading
import time
from datetime import datetime

log = logging.getLogger("extapi")

API_VERSION = 1
_DIR = os.path.dirname(os.path.abspath(__file__))
KEYS_PATH = os.path.join(_DIR, "api_keys.json")
CHANGES_PATH = os.path.join(_DIR, "api_changes.json")
TOKEN_PREFIX = "bnxapi_"
MAX_KEYS = 20
MAX_REFS = 1000
MAX_ALLOW = 20
SAMPLE_S = 15                                       # so oft liest der Hintergrundlauf die freigegebenen Eintraege (fuer "changed_at")
REF_TYPES = ("device", "sensor", "virtual")         # Geraete (Aktoren), Sensoren, eigene Schalter/Knoepfe
_ID_RE = re.compile(r"[A-Za-z0-9_.\-]{1,64}")

_lock = threading.RLock()


class ApiKeyError(Exception):
    pass


# ---------------------------------------------------------------- Speicher
def _load(path: str):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _save(path: str, data) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def load_keys() -> list:
    d = _load(KEYS_PATH)
    return d if isinstance(d, list) else []


def _save_keys(keys: list) -> None:
    _save(KEYS_PATH, keys)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- Pruefung der Eingaben
def normalize_refs(refs) -> list:
    """Verweise "device:ID" / "sensor:ID" / "virtual:ID" - eindeutig, nur bekannte Arten."""
    out = []
    for r in refs if isinstance(refs, list) else []:
        t, _, i = str(r or "").partition(":")
        ref = f"{t}:{i}"
        if t in REF_TYPES and _ID_RE.fullmatch(i) and ref not in out:
            out.append(ref)
        if len(out) >= MAX_REFS:
            break
    return out


def normalize_allow(items) -> list:
    """Erlaubte Absenderadressen (einzelne Adresse oder Netz wie 192.168.2.0/24). Leer = jeder Rechner im lokalen Netz."""
    out = []
    for x in items if isinstance(items, list) else []:
        s = str(x or "").strip()
        if not s:
            continue
        try:
            net = ipaddress.ip_network(s, strict=False)
        except ValueError:
            raise ApiKeyError(f"„{s}“ ist keine gültige Adresse (z. B. 192.168.2.40 oder 192.168.2.0/24)")
        t = str(net.network_address) if net.num_addresses == 1 else str(net)
        if t not in out:
            out.append(t)
    if len(out) > MAX_ALLOW:
        raise ApiKeyError(f"Höchstens {MAX_ALLOW} erlaubte Adressen")
    return out


def _name(raw) -> str:
    n = " ".join(str(raw or "").split())[:60]
    if not n:
        raise ApiKeyError("Bitte dem Schlüssel einen Namen geben (z. B. den Namen des Programms, das ihn nutzt)")
    return n


def public(k: dict) -> dict:
    """Fuer den Browser: ohne Hash."""
    return {"id": k["id"], "name": k["name"], "prefix": k.get("prefix", ""), "created": k.get("created", 0), "last_used": k.get("last_used", 0),
            "last_ip": k.get("last_ip", ""), "all": bool(k.get("all")), "items": list(k.get("items") or []), "allow": list(k.get("allow") or []),
            "areas": list(k.get("areas") or [])}


# ---------------------------------------------------------------- Schluessel verwalten
def list_public() -> list:
    return [public(k) for k in load_keys()]


def create(name, all_items=False, items=None, allow=None, areas=None):
    """Neuen Schluessel anlegen. Rueckgabe (Eintrag, Schluessel im Klartext) - der Klartext wird nur dieses eine Mal geliefert."""
    nm = _name(name)
    refs, al = normalize_refs(items), normalize_allow(allow)
    with _lock:
        keys = load_keys()
        if len(keys) >= MAX_KEYS:
            raise ApiKeyError(f"Höchstens {MAX_KEYS} Schlüssel")
        token = TOKEN_PREFIX + secrets.token_urlsafe(30)
        k = {"id": "k-" + secrets.token_hex(4), "name": nm, "hash": _hash(token), "prefix": token[:len(TOKEN_PREFIX) + 4], "created": time.time(), "last_used": 0,
             "last_ip": "", "all": bool(all_items), "items": refs, "allow": al, "areas": normalize_areas(areas)}
        keys.append(k)
        _save_keys(keys)
    return public(k), token


def update(kid: str, name=None, all_items=None, items=None, allow=None, areas=None) -> dict | None:
    with _lock:
        keys = load_keys()
        k = next((x for x in keys if x["id"] == kid), None)
        if not k:
            return None
        if name is not None:
            k["name"] = _name(name)
        if all_items is not None:
            k["all"] = bool(all_items)
        if items is not None:
            k["items"] = normalize_refs(items)
        if allow is not None:
            k["allow"] = normalize_allow(allow)
        if areas is not None:
            k["areas"] = normalize_areas(areas)
        _save_keys(keys)
        return public(k)


def regenerate(kid: str):
    """Neuen Schluessel-Text vergeben (der alte ist sofort ungueltig). Rueckgabe (Eintrag, Klartext) oder None."""
    with _lock:
        keys = load_keys()
        k = next((x for x in keys if x["id"] == kid), None)
        if not k:
            return None
        token = TOKEN_PREFIX + secrets.token_urlsafe(30)
        k["hash"], k["prefix"] = _hash(token), token[:len(TOKEN_PREFIX) + 4]
        _save_keys(keys)
        return public(k), token


def remove(kid: str) -> bool:
    with _lock:
        keys = load_keys()
        rest = [k for k in keys if k["id"] != kid]
        if len(rest) == len(keys):
            return False
        _save_keys(rest)
        return True


def by_token(token: str, ip: str = "") -> dict | None:
    """Schluessel zum Text (zeitkonstanter Vergleich). Vermerkt nebenbei, wann und von wo er zuletzt benutzt wurde (hoechstens einmal pro Minute)."""
    token = (token or "").strip()
    if not token.startswith(TOKEN_PREFIX):
        return None
    h = _hash(token)
    found = None
    for k in load_keys():
        if hmac.compare_digest(k.get("hash", ""), h):
            found = k
    if found and (time.time() - float(found.get("last_used") or 0) > 60 or (ip and found.get("last_ip") != ip)):
        with _lock:
            keys = load_keys()
            for k in keys:
                if k["id"] == found["id"]:
                    k["last_used"], k["last_ip"] = time.time(), ip
            _save_keys(keys)
    return found


# ---------------------------------------------------------------- nur lokales Netz
_LAN_NETS = [ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8", "169.254.0.0/16", "::1/128", "fe80::/10", "fc00::/7")]


def _private(ip_text: str) -> bool:
    try:
        ip = ipaddress.ip_address(ip_text.strip().split("%")[0].strip("[]"))
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return any(ip in n for n in _LAN_NETS if n.version == ip.version)


def lan_request_ok(headers, remote_addr: str) -> bool:
    """True nur, wenn die Anfrage direkt aus dem lokalen Netz kommt (nicht ueber Cloudflare/Tunnel oder einen Proxy aus dem Internet)."""
    for h in ("CF-Connecting-IP", "CF-Ray", "CF-Visitor", "CF-IPCountry", "True-Client-IP", "CDN-Loop"):
        if headers.get(h):
            return False
    for h in ("X-Forwarded-For", "X-Real-IP"):
        v = headers.get(h)
        if v and not all(_private(p) for p in v.split(",") if p.strip()):
            return False
    fwd = headers.get("Forwarded")
    if fwd:
        for m in re.finditer(r'for="?\[?([^;,"\]]+)', fwd, re.I):
            if not _private(m.group(1)):
                return False
    return _private(remote_addr or "")


def lan_ip() -> str:
    """Adresse dieses Rechners im lokalen Netz (die, unter der andere Programme BlueNexus erreichen). Leer = nicht ermittelbar."""
    import socket
    for target in ("8.8.8.8", "192.168.0.1", "10.0.0.1", "172.16.0.1"):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect((target, 9))                           # UDP: es wird nichts gesendet, nur die Route bestimmt
                ip = s.getsockname()[0]
        except OSError:
            continue
        if _private(ip) and not ip.startswith("127."):
            return ip
    return ""


def ip_allowed(key: dict, ip: str) -> bool:
    """Hat der Schluessel eine Liste erlaubter Absender, muss die Adresse dazu passen."""
    allow = key.get("allow") or []
    if not allow:
        return True
    try:
        addr = ipaddress.ip_address(ip.split("%")[0])
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
    return any(addr in ipaddress.ip_network(a, strict=False) for a in allow)


# ---------------------------------------------------------------- Zustaende lesen
# Sensorart -> (Wort fuer "Wert wahr", Wort fuer "falsch", Anzeigetext wahr, Anzeigetext falsch) - wie die Dashboard-Kachel
_SENSOR_WORDS = {
    "lock": ("locked", "unlocked", "verriegelt", "entriegelt"),
    "contact": ("open", "closed", "offen", "geschlossen"),
    "motion": ("motion", "none", "Bewegung", "keine Bewegung"),
    "presence": ("present", "absent", "anwesend", "niemand da"),
    "smoke": ("alarm", "ok", "Alarm", "kein Alarm"),
    "input": ("active", "inactive", "aktiv", "nicht aktiv"),
    "running": ("on", "off", "an", "aus"),
    "key_short": ("pressed", "idle", "kurz gedrückt", "nicht gedrückt"),
    "key_long": ("pressed", "idle", "lang gedrückt", "nicht gedrückt"),
    "key_long_release": ("released", "idle", "lang losgelassen", "nicht losgelassen"),
}
# Kamera-Erkennungen (Reolink): je Erkennungsart eigene Worte (die Sensoren laufen intern alle als Art "motion")
_CAMERA_WORDS = {
    "md": ("motion", "none", "Bewegung", "keine Bewegung"),
    "people": ("person", "none", "Person erkannt", "keine Person"),
    "vehicle": ("vehicle", "none", "Fahrzeug erkannt", "kein Fahrzeug"),
    "dog_cat": ("animal", "none", "Tier erkannt", "kein Tier"),
    "visitor": ("ring", "none", "Klingel gedrückt", "nicht geklingelt"),
}
_track: dict = {}
_track_loaded = False
_track_saved = 0.0
_track_dirty = False


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts).astimezone().isoformat(timespec="seconds")


def _track_load() -> None:
    global _track_loaded, _track
    if _track_loaded:
        return
    d = _load(CHANGES_PATH)
    _track = d if isinstance(d, dict) else {}
    _track_loaded = True


def _observe(ref: str, sig, now: float) -> float:
    """Seit wann gilt dieser Zustand? (Zeitpunkt, an dem BlueNexus ihn zuerst gesehen hat.)"""
    global _track_dirty
    with _lock:
        _track_load()
        t = _track.get(ref)
        if t is None or t.get("sig") != sig:
            t = _track[ref] = {"sig": sig, "at": now}
            _track_dirty = True
        return float(t["at"])


def _track_flush(force: bool = False) -> None:
    global _track_saved, _track_dirty
    with _lock:
        if _track_dirty and (force or time.time() - _track_saved > 5):
            try:
                _save(CHANGES_PATH, _track)
                _track_saved, _track_dirty = time.time(), False
            except OSError as e:
                log.warning("api_changes.json nicht schreibbar: %s", e)


def _sensor_item(s: dict, now: float) -> dict:
    v = s.get("value")
    ok = v is not None
    binary = bool(s.get("binary"))
    state, text = None, "kein Wert"
    if ok and binary:
        w = _SENSOR_WORDS.get(s.get("kind"), ("on", "off", "Ja", "Nein"))
        if s.get("source") == "camera" and s.get("datapoint") in _CAMERA_WORDS:
            w = _CAMERA_WORDS[s["datapoint"]]
        if s.get("invert"):
            w = (w[1], w[0], w[3], w[2])
        state, text = (w[0], w[2]) if v else (w[1], w[3])
        v = bool(v)
    elif ok:
        text = str(v).replace(".", ",") + (" " + s["unit"] if s.get("unit") else "")
    ref = "sensor:" + s["id"]
    it = {"ref": ref, "id": s["id"], "type": "sensor", "kind": s.get("kind") or "", "name": s.get("name") or s["id"], "room": s.get("room") or "",
          "icon": s.get("icon") or "", "online": ok, "value": v, "state": state, "text": text, "unit": s.get("unit") or "", "binary": binary,
          "source": s.get("source") or ""}
    it["changed_at"] = _iso(_observe(ref, [v, state], now))
    return it


def _device_item(d: dict, now: float) -> dict:
    online = bool(d.get("online"))
    sw = d.get("switchable") is not False
    on = bool(d.get("on")) if online else None
    ref = "device:" + d["id"]
    it = {"ref": ref, "id": d["id"], "type": "device", "kind": d.get("rkind") or d.get("kind") or "", "name": d.get("name") or d["id"], "room": d.get("room") or "",
          "icon": d.get("icon") or "", "online": online, "value": on, "state": ("on" if on else "off") if online else None,
          "text": ("an" if on else "aus") if online else "nicht erreichbar", "unit": "", "binary": True, "switchable": sw}
    if online and d.get("power") is not None:
        it["power_w"] = d["power"]
    it["changed_at"] = _iso(_observe(ref, [online, on], now))
    return it


def _virtual_item(v: dict, now: float, snap: dict) -> dict:
    sn = snap.get(v["id"], {})
    kind = v.get("kind") or "switch"
    on = bool(sn.get("on"))
    ref = "virtual:" + v["id"]
    it = {"ref": ref, "id": v["id"], "type": "virtual", "kind": kind, "name": v.get("name") or v["id"], "room": "", "icon": v.get("icon") or "", "online": True,
          "unit": "", "binary": kind != "button"}
    if kind == "button":
        it.update(value=None, state="button", text="Knopf")
        sig = [bool(sn.get("pressed"))]
    else:
        it.update(value=on, state="on" if on else "off", text=("an" if on else "aus") if kind != "timer" else ("läuft" if on else "aus"))
        sig = [on]
    if kind == "timer" and on:
        it["remaining_s"] = sn.get("remaining_s", 0)
    it["changed_at"] = _iso(_observe(ref, sig, now))
    return it


def build_items(scope: dict, types=None, refs=None, now: float | None = None) -> list:
    """Die Eintraege, die ein Schluessel (scope = {"all": bool, "items": [refs]}) sehen darf, mit aktuellem Zustand.
    types: nur diese Arten (device/sensor/virtual); refs: nur diese Verweise. Reihenfolge: Sensoren, Geraete, Schalter."""
    import homematic
    import shelly
    import virtual
    now = time.time() if now is None else now
    allow_all = bool(scope.get("all"))
    want = set(normalize_refs(scope.get("items")))
    if refs is not None:
        refs = set(refs)
    def ids(t: str):
        pre = t + ":"
        got = None if allow_all else {r[len(pre):] for r in want if r.startswith(pre)}
        if refs is not None:
            only = {r[len(pre):] for r in refs if r.startswith(pre)}
            got = only if got is None else got & only
        return got
    out = []
    if not types or "sensor" in types:
        sid = ids("sensor")
        if sid is None or sid:
            sens = [s for s in homematic.load_sensors() if sid is None or s["id"] in sid]
            vals = homematic.read_values(sens) if sens else {}
            out += [_sensor_item({**s, "value": vals.get(s["id"])}, now) for s in sens]
    if not types or "device" in types:
        did = ids("device")
        if did is None or did:
            out += [_device_item(d, now) for d in shelly.list_with_status(ids=did, live=True)]
    if not types or "virtual" in types:
        vid = ids("virtual")
        if vid is None or vid:
            snap = virtual.snapshot()
            out += [_virtual_item(v, now, snap) for v in virtual.load() if vid is None or v["id"] in vid]
    _track_flush()
    stamp = _iso(now)
    for it in out:
        it["updated_at"] = stamp
    return out


# ---------------------------------------------------------------- Hintergrundlauf fuer "changed_at"
_sampler = None


def _union_scope(keys: list) -> dict:
    if any(k.get("all") for k in keys):
        return {"all": True}
    refs = []
    for k in keys:
        refs += k.get("items") or []
    return {"items": refs}


def sample_once() -> int:
    """Alle freigegebenen Eintraege einmal lesen (haelt "changed_at" aktuell). Rueckgabe: Anzahl."""
    keys = load_keys()
    if not keys:
        return 0
    return len(build_items(_union_scope(keys)))


def start_sampler(active=lambda: True) -> None:
    """Hintergrundlauf starten (einmal). active(): False im Demo-/Testmodus - dann wird nichts gelesen."""
    global _sampler
    if _sampler is not None:
        return

    def run():
        while True:
            time.sleep(SAMPLE_S)
            try:
                if active():
                    sample_once()
            except Exception as e:                     # noqa: BLE001
                log.warning("Schnittstelle: Hintergrundlauf: %s", e)
    _sampler = threading.Thread(target=run, daemon=True, name="extapi-sampler")
    _sampler.start()


# ---------------------------------------------------------------- Bereiche (Energie, Prognose, Status, Klima) - nur lesend
# Jeder Schluessel hat dafuer eigene Haken ("areas"); ohne Haken gibt es dort nichts. Das hat mit der Auswahl der Eintraege nichts zu tun.
AREAS = ("energy", "forecast", "status", "climate", "rules", "rule_drafts")
AREA_LABEL = {"energy": "Energie (aktuelle Anlagenwerte, Verlauf)", "forecast": "Prognose und Ladeplan", "status": "Betriebszustand",
              "climate": "Thermostate und Klimaanlagen", "rules": "Regeln lesen", "rule_drafts": "Regelentwürfe anlegen (immer ausgeschaltet)"}
AREA_PATH = {"energy": ["/api/v1/energy", "/api/v1/energy/history"], "forecast": ["/api/v1/forecast"], "status": ["/api/v1/status"],
             "climate": ["/api/v1/climate"], "rules": ["/api/v1/rules"], "rule_drafts": ["/api/v1/rules/drafts"]}


def normalize_areas(areas) -> list:
    out = []
    for a in areas if isinstance(areas, list) else []:
        a = str(a or "")
        if a in AREAS and a not in out:
            out.append(a)
    return out


def has_area(key: dict, area: str) -> bool:
    return area in (key.get("areas") or [])


def endpoints_for(key: dict) -> dict:
    ep = {"items": "/api/v1/items", "item": "/api/v1/items/<ref>"}
    for a in AREAS:
        if has_area(key, a):
            for p in AREA_PATH[a]:
                ep[p.split("/api/v1/")[1].replace("/", "_")] = p
    return ep


def _m(value, unit: str, digits: int | None = None) -> dict:
    """Messwert maschinenlesbar: Zahl + Einheit (None = nicht lesbar)."""
    if isinstance(value, (int, float)) and not isinstance(value, bool) and digits is not None:
        value = round(float(value), digits)
    return {"value": value, "unit": unit}


def _dir(v, plus: str, minus: str, limit: float = 20.0) -> str:
    if not isinstance(v, (int, float)) or abs(v) < limit:
        return "idle"
    return plus if v > 0 else minus


def energy_payload(live: dict, now: float | None = None) -> dict:
    """Aktuelle Anlagenwerte aus den Live-Werten des Cerbo (live = Antwort von /api/live). Vorzeichen:
    Batterie-Leistung positiv = laedt, negativ = entlaedt; Netz-Leistung positiv = Bezug, negativ = Einspeisung."""
    now = time.time() if now is None else now
    stamp = _iso(now)
    if not live or not live.get("ok"):
        return {"v": API_VERSION, "online": False, "error": str((live or {}).get("reason") or "Anlage nicht lesbar"), "updated_at": stamp}
    sysd = live.get("system") or {}
    bat = sysd.get("battery") or {}
    grid = sysd.get("grid") or {}
    gt = live.get("grid_today") or {}
    soc = live.get("soc", bat.get("soc"))
    bp = bat.get("power")
    state = bat.get("state")
    direction = {1: "charging", 2: "discharging", 0: "idle"}.get(state) or _dir(bp, "charging", "discharging")
    gp = grid.get("total")
    out = {"v": API_VERSION, "online": True, "updated_at": stamp,
           "battery": {"soc": _m(soc, "%", 1), "power": _m(bp, "W", 0), "direction": direction, "voltage": _m(bat.get("voltage"), "V", 2),
                       "current": _m(bat.get("current"), "A", 1), "usable_capacity": _m(live.get("battery_usable_kwh"), "kWh", 1),
                       "stored": _m(round(float(live["battery_usable_kwh"]) * float(soc) / 100, 2), "kWh", 2)
                       if isinstance(live.get("battery_usable_kwh"), (int, float)) and isinstance(soc, (int, float)) else _m(None, "kWh")},
           "pv": {"power": _m(sysd.get("solar_total"), "W", 0), "inverter": _m((sysd.get("pv_inverter") or {}).get("total"), "W", 0),
                  "charger": _m(sysd.get("pv_charger"), "W", 0),
                  "sources": [{"name": s.get("name"), "power": _m(s.get("power"), "W", 0)} for s in live.get("pv_sources") or []]},
           "grid": {"power": _m(gp, "W", 0), "direction": _dir(gp, "import", "export"),
                    "import_today": _m(gt.get("import"), "kWh", 2) if isinstance(gt, dict) else _m(None, "kWh"),
                    "export_today": _m(gt.get("export"), "kWh", 2) if isinstance(gt, dict) else _m(None, "kWh")},
           "load": {"power": _m((sysd.get("loads") or {}).get("total"), "W", 0)},
           "ess": {"mode": live.get("ess_mode")}}
    return out


def _day_rows(store, day: str, now) -> list:
    return store.energy_history_for_day(day, now)


def _sum_rows(rows: list) -> dict:
    s = {k: 0.0 for k in ("solar", "consumption", "grid_import", "grid_export", "battery_charge", "battery_discharge", "grid_cost_ct")}
    socs = [r["soc_avg"] for r in rows if r.get("soc_avg") is not None]
    mins = [r["soc_min"] for r in rows if r.get("soc_min") is not None]
    maxs = [r["soc_max"] for r in rows if r.get("soc_max") is not None]
    for r in rows:
        s["solar"] += r.get("solar", 0.0)
        s["consumption"] += r.get("verbrauch", 0.0)
        s["grid_import"] += r.get("g_load", 0.0) + r.get("g_batt", 0.0)
        s["grid_export"] += r.get("s_grid", 0.0) + r.get("b_grid", 0.0)
        s["battery_charge"] += r.get("s_batt", 0.0) + r.get("g_batt", 0.0)
        s["battery_discharge"] += r.get("b_load", 0.0) + r.get("b_grid", 0.0)
        s["grid_cost_ct"] += r.get("grid_cost_ct", 0.0)
    out = {k: round(v, 3) for k, v in s.items() if k != "grid_cost_ct"}
    out["grid_cost"] = round(s["grid_cost_ct"] / 100.0, 3)
    out["soc_avg"] = round(sum(socs) / len(socs), 1) if socs else None
    out["soc_min"] = min(mins) if mins else None
    out["soc_max"] = max(maxs) if maxs else None
    return out


HISTORY_UNITS = {"solar": "kWh", "consumption": "kWh", "grid_import": "kWh", "grid_export": "kWh", "battery_charge": "kWh", "battery_discharge": "kWh",
                 "grid_cost": "EUR", "soc_avg": "%", "soc_min": "%", "soc_max": "%"}
STEP_LIMIT_DAYS = {"day": 92, "hour": 8, "quarter": 3}


def history_payload(store, frm: str, to: str, step: str, now: datetime | None = None) -> dict:
    """Summen je Tag, Stunde oder Viertelstunde (kWh). Vorzeichenfrei: PV-Ertrag, Verbrauch, Netzbezug/-einspeisung, Batterie geladen/entladen."""
    from datetime import timedelta
    now = now or datetime.now()
    if step not in STEP_LIMIT_DAYS:
        raise ApiKeyError("step: day, hour oder quarter")
    try:
        d_to = datetime.strptime(to, "%Y-%m-%d").date() if to else now.date()
        d_from = datetime.strptime(frm, "%Y-%m-%d").date() if frm else d_to - timedelta(days=6 if step == "day" else 0)
    except ValueError:
        raise ApiKeyError("from/to: Datum im Format JJJJ-MM-TT")
    if d_from > d_to:
        raise ApiKeyError("from liegt nach to")
    days = (d_to - d_from).days + 1
    if days > STEP_LIMIT_DAYS[step]:
        raise ApiKeyError(f"Bei step={step} höchstens {STEP_LIMIT_DAYS[step]} Tage auf einmal")
    rows = []
    for i in range(days):
        day = (d_from + timedelta(days=i)).isoformat()
        q = _day_rows(store, day, now)
        if step == "day":
            rows.append({"day": day, "complete": day < now.date().isoformat(), **_sum_rows(q)})
        elif step == "quarter":
            for r in q:
                rows.append({"start": f"{day}T{r['hour']}", "complete": True, **_sum_rows([r])})
        else:
            for h in range(24):
                rows.append({"start": f"{day}T{h:02d}:00", "complete": True, **_sum_rows(q[h * 4:h * 4 + 4])})
    if step != "day":                                          # die laufende Viertelstunde/Stunde ist noch nicht abgeschlossen
        cur = now.strftime("%Y-%m-%dT%H:") + ("%02d" % (now.minute // 15 * 15) if step == "quarter" else "00")
        for r in rows:
            if r["start"] >= cur and r["start"][:10] >= now.date().isoformat():
                r["complete"] = r["start"] < cur
    return {"v": API_VERSION, "from": d_from.isoformat(), "to": d_to.isoformat(), "step": step, "units": HISTORY_UNITS, "rows": rows,
            "updated_at": _iso(time.time())}


def forecast_payload(vrm_data: dict, status: dict, prices: list | None = None) -> dict:
    """PV-Prognose (VRM) und was die Ladesteuerung daraus plant."""
    vd = vrm_data or {}
    now = time.time()

    def block(d: dict | None) -> dict | None:
        if not d:
            return None
        hrs = []
        for h in d.get("hours") or []:
            try:
                hrs.append({"start": datetime.fromtimestamp(int(h["ts"])).astimezone().isoformat(timespec="minutes"), "day": h.get("day"),
                            "energy": _m(round(float(h["wh"]) / 1000.0, 3), "kWh")})
            except (KeyError, TypeError, ValueError):
                continue
        return {"today": _m(d.get("today_kwh"), "kWh", 2), "tomorrow": _m(d.get("tomorrow_kwh"), "kWh", 2),
                "remaining_today": _m(d.get("remaining_today_kwh"), "kWh", 2), "hours": hrs}
    st = status or {}
    plan = None
    if st.get("ok"):
        plan = {"strategy": st.get("strategy"), "reason": st.get("reason"), "charging_allowed_now": bool(st.get("allow_now")),
                "windows": st.get("plan_windows") or "", "planned_slots": [{"start": s.get("start"), "price": _m(s.get("price"), "ct/kWh", 2)}
                                                                          for s in st.get("plan_slots") or []],
                "price_now": _m(st.get("now_price"), "ct/kWh", 2), "trial_run": bool(st.get("dry_run")), "manual_override": bool(st.get("override")),
                "pv_source": st.get("pv_source"), "pv_today": _m(st.get("pv_today"), "kWh", 2), "pv_tomorrow": _m(st.get("pv_tom"), "kWh", 2)}
    return {"v": API_VERSION, "configured": bool(vd.get("configured")), "error": vd.get("error"), "solar": block(vd) if vd.get("hours") else None,
            "consumption": block(vd.get("cons")), "plan": plan, "source_updated_at": vd.get("updated"), "updated_at": _iso(now)}


def status_payload(status: dict, last_tick, last_error, rules_enabled: bool, rule_states: list, offline: list, watchdog: dict | None) -> dict:
    """Zustand der Anlage in einem Objekt: laeuft alles, was wurde zuletzt gemacht, Warnungen."""
    st = status or {}
    warnings = []
    if not st.get("ok"):
        warnings.append(str(st.get("reason") or "Ladesteuerung nicht bereit"))
    if last_error:
        warnings.append(str(last_error))
    if watchdog and (watchdog.get("status") or {}).get("active"):
        warnings.append("Batterie-Watchdog aktiv: " + str((watchdog["status"] or {}).get("detail") or ""))
    if offline:
        warnings.append(f"{len(offline)} Gerät(e) nicht erreichbar")
    ok = not warnings
    return {"v": API_VERSION, "ok": ok, "warnings": warnings, "updated_at": _iso(time.time()),
            "control": {"ready": bool(st.get("ok")), "last_run": last_tick, "ess_mode": st.get("ess_text"), "strategy": st.get("strategy"),
                        "reason": st.get("reason"), "trial_run": bool(st.get("dry_run")), "manual_override": bool(st.get("override")),
                        "soc": _m(st.get("soc"), "%", 1), "ev_active": bool(st.get("ev_active"))},
            "rules": {"enabled": bool(rules_enabled), "active": rule_states},
            "offline_devices": offline}


def climate_payload(setpoints: list, ac: list) -> dict:
    """Thermostate (Solltemperatur) und Klimaanlagen (Modus, Soll, Innen), nur lesend."""
    now = _iso(time.time())
    th = [{"ref": "setpoint:" + s["id"], "id": s["id"], "name": s.get("name") or s["id"], "room": s.get("room") or "", "online": s.get("value") is not None,
           "target": _m(s.get("value"), "°C", 1)} for s in setpoints]
    acs = []
    for d in ac:
        acs.append({"ref": "device:" + d["id"], "id": d["id"], "name": d.get("name") or d["id"], "online": bool(d.get("online")), "on": d.get("on") if d.get("online") else None,
                    "mode": d.get("mode"), "fan": d.get("fan"), "target": _m(d.get("target_c"), "°C", 1), "indoor": _m(d.get("indoor_c"), "°C", 1),
                    "outdoor": _m(d.get("outdoor_c"), "°C", 1)})
    return {"v": API_VERSION, "thermostats": th, "air_conditioners": acs, "updated_at": now}


def rules_payload(rule_list: list, groups: list, states: dict) -> dict:
    """Alle Regeln in lesbarer Form (ohne Adressen von Web-Aufrufen). Entwuerfe von der KI sind mit draft=true gekennzeichnet."""
    import copy
    gname = {g["id"]: g.get("name") for g in groups}
    out = []
    for r in rule_list:
        r = copy.deepcopy(r)
        for br in ("then", "else"):
            for st in r.get(br) or []:
                if isinstance(st, dict) and st.get("type") == "http":
                    st["url"] = ""
        out.append({"id": r["id"], "name": r.get("name", ""), "group": gname.get(r.get("group")) or "", "enabled": bool(r.get("enabled", True)),
                    "mode": "flow" if r.get("mode") == "flow" else "state", "draft": r.get("source") == "ai-draft", "draft_at": r.get("draft_at"),
                    "state": (states.get(r["id"]) or {}).get("state"), "when": r.get("when"), "then": r.get("then") or [], "else": r.get("else") or []})
    return {"v": API_VERSION, "rules": out, "drafts": sum(1 for x in out if x["draft"]), "updated_at": _iso(time.time())}
