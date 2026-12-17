"""Regelentwuerfe per Schnittstelle: lesen (rules), anlegen (rule_drafts) - immer ausgeschaltet, gesperrte Aktionen, Obergrenze, Loeschen nur eigener Entwuerfe."""
import sys, os, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ps_common
webapp, store, cfg, tmp = ps_common.setup(sys.argv[1])
import extapi, shelly, homematic, rules
from auth import UserStore
extapi.KEYS_PATH = os.path.join(tmp, "api_keys.json"); extapi.CHANGES_PATH = os.path.join(tmp, "api_changes.json")
json.dump([{"id": "lampe", "name": "Flurlicht", "kind": "zigbee", "uniqueid": "x", "icon": "💡", "ip": "1.2.3.4", "model": "m", "show": True}], open(shelly.DEVICES_PATH, "w"))
homematic._save_sensors([{"id": "temp", "name": "Außen", "kind": "temperature", "binary": False, "unit": "°C", "source": "homematic", "address": "b", "model": "m"}])
webapp.users = UserStore(os.path.join(tmp, "u.json")); webapp.users.create("admin", "adminpass1")
A = webapp.app.test_client(); A.post("/login", data={"username": "admin", "password": "adminpass1"}, follow_redirects=True)
anon = webapp.app.test_client()
tok_r = A.post("/api/apikeys", json={"name": "Lesen", "areas": ["rules"]}).get_json()["token"]
k = A.post("/api/apikeys", json={"name": "Schreiben", "areas": ["rule_drafts"]}).get_json(); tok_w = k["token"]
tok_0 = A.post("/api/apikeys", json={"name": "Nichts", "all": True}).get_json()["token"]
B = lambda t: {"Authorization": "Bearer " + t}
P = lambda body, t=tok_w, p="/api/v1/rules/drafts": anon.post(p, json=body, headers=B(t))

# eigene Regel von Hand
mine = A.post("/api/rules", json={"name": "Meine", "when": {"mode": "all", "conds": [{"type": "soc", "op": "above", "pct": 90}]}, "then": [{"device_id": "lampe", "state": "on"}], "else": []}).get_json()
assert mine["enabled"] is True

# Bereiche: ohne Haken 404, Lesen darf nicht schreiben und umgekehrt
assert anon.get("/api/v1/rules").status_code == 401 and anon.get("/api/v1/rules", headers=B(tok_0)).status_code == 404
assert anon.get("/api/v1/rules", headers=B(tok_w)).status_code == 404 and P({}, tok_r).status_code == 404 and P({}, tok_0).status_code == 404
rl = anon.get("/api/v1/rules", headers=B(tok_r)).get_json()
assert [r["name"] for r in rl["rules"]] == ["Meine"] and rl["rules"][0]["draft"] is False and rl["drafts"] == 0
info = anon.get("/api/v1/", headers=B(tok_w)).get_json(); assert info["scopes"] == ["rule_drafts"] and "rules_drafts" in info["endpoints"], info

good = {"name": "Flur bei Akku voll", "enabled": True, "group": "egal", "id": "abc", "source": "nix", "mode": "flow",
        "when": {"mode": "all", "conds": [{"type": "soc", "op": "above", "pct": 90}, {"type": "time", "from": "10:00", "to": "16:00"}]},
        "then": [{"device_id": "lampe", "state": "on"}], "else": [{"device_id": "lampe", "state": "off"}]}
good["mode"] = "state"
r = P(good); assert r.status_code == 201, r.get_data(as_text=True)
d = r.get_json(); assert d["enabled"] is False and d["name"] == "KI: Flur bei Akku voll" and d["id"] != "abc"
rl = anon.get("/api/v1/rules", headers=B(tok_r)).get_json()
dr = [x for x in rl["rules"] if x["draft"]]; assert len(dr) == 1 and dr[0]["enabled"] is False and dr[0]["group"] == "KI-Entwürfe" and rl["drafts"] == 1
assert [x for x in rules.load()["rules"] if x["id"] == d["id"]][0]["source"] == "ai-draft"
assert "KI-Entwürfe" in [g["name"] for g in rules.load()["groups"]]
# UI-Liste zeigt den Marker; ein Speichern der Liste behaelt ihn, solange ausgeschaltet
ui = A.get("/api/rules").get_json(); assert any(x.get("source") == "ai-draft" for x in ui["rules"])
A.put("/api/rules", json={"rules": ui["rules"], "groups": ui["groups"]})
assert [x for x in rules.load()["rules"] if x["id"] == d["id"]][0].get("source") == "ai-draft"

# Pruefung und Sperren
assert "Gerät" in P({**good, "then": [{"device_id": "gibtsnicht", "state": "on"}]}).get_json()["error"]
bad = P({**good, "mode": "flow", "then": [{"type": "http", "url": "http://192.168.1.5/x", "method": "GET"}]}); assert bad.status_code == 400 and "gesperrt" in bad.get_json()["error"], bad.get_data(as_text=True)
assert P({**good, "mode": "flow", "then": [{"type": "rule", "id": mine["id"], "state": "on"}]}).status_code == 400
assert P({**good, "when": {"mode": "all", "conds": []}}).status_code == 400
assert P({**good, "name": ""}).status_code == 400 and P([1]).status_code == 400
ok = P({**good, "mode": "flow", "name": "KI: Flur Ablauf", "then": [{"type": "switch", "device_id": "lampe", "state": "on"}, {"type": "wait", "seconds": 60}, {"device_id": "lampe", "state": "off"}], "else": []})
assert ok.status_code == 201 and ok.get_json()["name"] == "KI: Flur Ablauf", ok.get_data(as_text=True)

# ueberschreiben nur eigener ausgeschalteter Entwurf
webapp._draft_hits.clear(); r2 = P({**good, "name": "Neu", "replace": d["id"]}); assert r2.status_code == 201 and r2.get_json()["id"] == d["id"]
assert P({**good, "replace": mine["id"]}).status_code == 400
# loeschen
assert anon.delete("/api/v1/rules/drafts/" + mine["id"], headers=B(tok_w)).status_code == 404
assert anon.delete("/api/v1/rules/drafts/" + d["id"], headers=B(tok_w)).status_code == 200
assert anon.delete("/api/v1/rules/drafts/" + d["id"], headers=B(tok_r)).status_code == 404
assert any(x["id"] == mine["id"] for x in rules.load()["rules"]) and mine["id"] in [x["id"] for x in rules.load()["rules"]]
# eingeschalteter Entwurf ist nicht mehr loesch-/ueberschreibbar
webapp._draft_hits.clear(); e = ok.get_json()["id"]; rules.set_enabled(e, "on")
assert anon.delete("/api/v1/rules/drafts/" + e, headers=B(tok_w)).status_code == 404 and P({**good, "replace": e}).status_code == 400
# Obergrenze (Bremse gegen Raten ist getrennt: erst Tabelle leeren)
webapp._draft_hits.clear()
n = sum(1 for x in rules.load()["rules"] if x.get("source") == "ai-draft")
for i in range(rules.DRAFT_MAX - n):
    webapp._draft_hits.clear(); assert P({**good, "name": f"X{i}"}).status_code == 201
webapp._draft_hits.clear(); r = P(good); assert r.status_code == 400 and "Entwürfe" in r.get_json()["error"]
for i in range(11):
    r = P(good)
assert r.status_code == 429
# Logbuch
import autolog
assert any("Entwurf von KI" in x.get("text", "") for x in autolog.recent("rules", 50))
print("OK")
