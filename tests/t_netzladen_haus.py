"""Intelligente Planung, Netzladen (1.66.0): In einer Lade-Viertelstunde haengt das Haus am Netz - der Akku wird nicht entladen und bekommt die Ladeleistung.
Mit Netzgrenze (Eingangsstrombegrenzung) bleibt fuers Laden nur, was das Haus nicht braucht."""
import sys, os
from datetime import datetime
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ps_common
webapp, store, cfg, tmp = ps_common.setup(sys.argv[1])
import planner
from logic import Params

s = planner.Step(start=datetime(2026, 1, 1), dur_h=0.25, price=40.0, pv_kwh=0.0, cons_kwh=0.4)      # Haus 1,6 kW
b = planner.Battery(cap=20.0, grid_cap=19.6, floor=2.0, charge_kw=3.5)
e, g, gd, c = planner._advance(b, 5.0, s, True)
assert abs(g - 0.875) < 1e-9 and abs(e - (5.0 + 0.875 * 0.95)) < 1e-9, (g, e)                       # voller Ladestrom, nichts fuers Haus abgezogen
assert abs(gd - 0.4) < 1e-9 and abs(c - 40.0 * (0.875 + 0.4)) < 1e-9, (gd, c)                      # Haus kommt aus dem Netz und kostet
e2, g2, gd2, _ = planner._advance(b, 5.0, s, False)
assert g2 == 0 and e2 < 5.0 and gd2 == 0                                                           # ohne Laden versorgt der Akku das Haus
b.grid_kw = 4.6                                                                                     # Netzgrenze: 4,6 kW - 1,6 kW Haus = 3,0 kW fuers Laden
e, g, _, _ = planner._advance(b, 5.0, s, True)
assert abs(g - 0.75) < 1e-9, g
b.grid_kw = 1.0                                                                                     # Haus braucht mehr als die Grenze: kein Laden, aber auch kein Entladen
e, g, gd, _ = planner._advance(b, 5.0, s, True)
assert g == 0 and abs(e - 5.0) < 1e-9 and abs(gd - 0.4) < 1e-9
b.grid_kw = 0.0
e, g, _, _ = planner._advance(b, 19.55, s, True)                                                    # Ladegrenze: nur bis grid_cap
assert abs(e - 19.6) < 1e-9
e, g, _, _ = planner._advance(b, 19.6, s, True)                                                     # voll: wie ohne Laden (Akku versorgt das Haus)
assert g == 0 and e < 19.6

p = Params.from_config({"grid_charge_limit_w": 4600, "charge_power_w": 3504})
assert planner.battery_from_params(p).grid_kw == 4.6
assert planner.battery_from_params(Params.from_config({})).grid_kw == 0.0
src = open(os.path.join(os.path.dirname(os.path.abspath(webapp.__file__)), "templates", "admin.html"), encoding="utf-8").read()
assert 'id="grid_charge_limit_w"' in src and "'grid_charge_limit_w'" in src
print("t_netzladen_haus OK")
