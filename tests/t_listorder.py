"""Eigene Reihenfolge der Smart-Home-Listen: persoenlich pro Konto, Rechte, Admin-Reihenfolge unberuehrt."""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ps_common
webapp, store, cfg, tmp = ps_common.setup(sys.argv[1])
from auth import UserStore

webapp.users = UserStore(os.path.join(tmp, "users_lo.json"))
webapp.users.create("admin", "adminpass1")
webapp.users.create("ina", "inapass123", {"settings_geraete": "read", "dashboard": "read", "account": "write"})
webapp.users.create("ohne", "ohnepass123", {"dashboard": "read", "account": "write"})                 # kein Zugriff auf die Smart-Home-Listen
webapp.users.create("lena", "lenapass12", {"settings_geraete": "read", "dashboard": "read", "account": "write"})
def login(u, p):
    c = webapp.app.test_client(); c.post("/login", data={"username": u, "password": p}, follow_redirects=True); return c
A, I, O, L = login("admin", "adminpass1"), login("ina", "inapass123"), login("ohne", "ohnepass123"), login("lena", "lenapass12")

for c in (A, I, L):
    assert c.get("/api/my-list-order").get_json() == {"orders": {}}
assert O.get("/api/my-list-order").status_code == 403                                                  # ohne Smart-Home-Recht nichts
assert O.post("/api/my-list-order", json={"list": "shelly-devs", "ids": ["a"]}).status_code == 403

# speichern (auch mit nur Lese-Recht): rein persoenlich
r = I.post("/api/my-list-order", json={"list": "shelly-devs", "ids": ["c", "a", "b", "a", 5, ""]}); assert r.status_code == 200, r.get_json()
assert I.get("/api/my-list-order").get_json()["orders"] == {"shelly-devs": ["c", "a", "b"]}            # doppelte/ungueltige entfernt
assert L.get("/api/my-list-order").get_json()["orders"] == {} and A.get("/api/my-list-order").get_json()["orders"] == {}
I.post("/api/my-list-order", json={"list": "hm-sensors", "ids": ["s2", "s1"]})
assert set(I.get("/api/my-list-order").get_json()["orders"]) == {"shelly-devs", "hm-sensors"}
# ungueltige Listen/Eingaben
assert I.post("/api/my-list-order", json={"list": "erfunden", "ids": ["a"]}).status_code == 400
assert I.post("/api/my-list-order", json={"list": "shelly-devs"}).status_code == 400
assert I.post("/api/my-list-order", json={"list": "../x", "ids": []}).status_code == 400
# leer = zurueck zur Reihenfolge des Administrators
I.post("/api/my-list-order", json={"list": "shelly-devs", "ids": []})
assert set(I.get("/api/my-list-order").get_json()["orders"]) == {"hm-sensors"}
# die Reihenfolge des Administrators (globale Liste) kann ein normales Konto weiterhin nicht aendern
assert I.post("/api/shelly/order", json={"ids": ["a"]}).status_code == 403
print("Eigene Listen-Reihenfolge OK")
