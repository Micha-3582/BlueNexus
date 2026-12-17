"""Lese-API Bereiche: Energie, Verlauf, Prognose, Status, Klima - Freigabe pro Schluessel, 404 ohne Haken, nur lesend."""
import sys, os, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ps_common
webapp, store, cfg, tmp = ps_common.setup(sys.argv[1])
import extapi, shelly, homematic, vrm
from auth import UserStore
extapi.KEYS_PATH = os.path.join(tmp, "api_keys.json"); extapi.CHANGES_PATH = os.path.join(tmp, "api_changes.json")

assert extapi.normalize_areas(["energy", "x", "energy", "climate", 3]) == ["energy", "climate"]

live = {"ok": True, "soc": 63.4, "ess_mode": 1, "battery_usable_kwh": 10.0, "grid_today": {"import": 1.234, "export": 0.5},
        "pv_sources": [{"name": "Dach", "power": 812.4}],
        "system": {"battery": {"soc": 63, "power": -450, "state": 2, "voltage": 52.31, "current": -8.6}, "grid": {"total": 120},
                   "loads": {"total": 570}, "pv_inverter": {"total": 812}, "pv_charger": 0, "solar_total": 812.4}}
webapp.api_live = lambda: webapp.jsonify(live)
e = extapi.energy_payload(live)
assert e["online"] and e["battery"]["soc"] == {"value": 63.4, "unit": "%"} and e["battery"]["direction"] == "discharging"
assert e["battery"]["power"]["unit"] == "W" and e["grid"]["direction"] == "import" and e["load"]["power"]["value"] == 570
assert e["battery"]["stored"]["value"] == 6.34 and e["pv"]["sources"][0]["power"]["value"] == 812
assert extapi.energy_payload({"ok": False, "reason": "x"})["online"] is False

webapp.users = UserStore(os.path.join(tmp, "users_api2.json")); webapp.users.create("admin", "adminpass1")
A = webapp.app.test_client(); A.post("/login", data={"username": "admin", "password": "adminpass1"}, follow_redirects=True)
anon = webapp.app.test_client()
r = A.post("/api/apikeys", json={"name": "Nur Dinge"}); tok0 = r.get_json()["token"]
r = A.post("/api/apikeys", json={"name": "Mit Bereichen", "areas": ["energy", "forecast", "status", "climate", "quatsch"]}); k = r.get_json(); tok = k["token"]
assert k["key"]["areas"] == ["energy", "forecast", "status", "climate"]
B = lambda t: {"Authorization": "Bearer " + t}
G = lambda p, t: anon.get(p, headers=B(t))

for p in ("/api/v1/energy", "/api/v1/energy/history", "/api/v1/forecast", "/api/v1/status", "/api/v1/climate"):
    assert anon.get(p).status_code == 401, p                                   # ohne Schluessel
    assert G(p, tok0).status_code == 404, p                                    # Schluessel ohne Haken: nicht vorhanden
info = G("/api/v1/", tok0).get_json(); assert info["scopes"] == [] and set(info["endpoints"]) == {"items", "item"}
info = G("/api/v1/", tok).get_json(); assert info["scopes"] == ["energy", "forecast", "status", "climate"] and "energy_history" in info["endpoints"], info
assert [a["id"] for a in info["areas"] if a["granted"]] == ["energy", "forecast", "status", "climate"]

d = G("/api/v1/energy", tok).get_json()
assert d["online"] and d["battery"]["soc"]["value"] == 63.4 and d["updated_at"], d
h = G("/api/v1/energy/history?step=day", tok).get_json()
assert h["step"] == "day" and len(h["rows"]) == 7 and h["units"]["solar"] == "kWh" and "grid_import" in h["rows"][0], h
assert G("/api/v1/energy/history?step=quarter&from=2020-01-01&to=2020-01-09", tok).status_code == 400
assert G("/api/v1/energy/history?step=hour&from=2026-01-02&to=2026-01-01", tok).status_code == 400
assert G("/api/v1/energy/history?step=woche", tok).status_code == 400
q = G("/api/v1/energy/history?step=quarter", tok).get_json(); assert len(q["rows"]) == 96
hh = G("/api/v1/energy/history?step=hour", tok).get_json(); assert len(hh["rows"]) == 24

vrm.forecast = lambda force=False: {"configured": True, "error": None, "hours": [{"ts": 1800000000, "day": "today", "hour": 12, "wh": 1500}],
                                    "today_kwh": 7.5, "tomorrow_kwh": 9.1, "remaining_today_kwh": 3.2, "updated": "2026-12-17T10:00:00"}
webapp.ctrl.status = {"ok": True, "strategy": "preis", "reason": "x", "allow_now": False, "plan_windows": "02:00-03:30", "plan_slots": [{"start": "2026-12-18T02:00", "price": 18.2}],
                      "now_price": 30.1, "dry_run": False, "override": False, "pv_source": "VRM", "pv_today": 7.4, "pv_tom": 9.0, "soc": 50, "ess_text": "Optimiert"}
f = G("/api/v1/forecast", tok).get_json()
assert f["solar"]["today"] == {"value": 7.5, "unit": "kWh"} and f["solar"]["hours"][0]["energy"]["value"] == 1.5 and f["plan"]["windows"] == "02:00-03:30", f

s = G("/api/v1/status", tok).get_json(); assert "ok" in s and s["control"]["soc"]["unit"] == "%" and "warnings" in s, s
c = G("/api/v1/climate", tok).get_json(); assert c["thermostats"] == [] and c["air_conditioners"] == [], c

for m in ("post", "put", "delete"):
    assert getattr(anon, m)("/api/v1/energy", headers=B(tok)).status_code in (401, 405)
# Bereich wieder entziehen
A.patch("/api/apikeys/" + k["key"]["id"], json={"areas": ["status"]})
assert G("/api/v1/energy", tok).status_code == 404 and G("/api/v1/status", tok).status_code == 200
print("OK")
