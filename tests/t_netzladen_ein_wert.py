"""Laden aus dem Netz mit einem Wert (1.65.0): Die Einstellungskarte hat "Netzladen bis (%)"; die frueher getrennte PV-Reserve ist ein Zusatz hinter einem Haken.
Ohne Haken speichert die Seite beide Werte gleich (Verhalten der Steuerung: Planung und Limit stoppen am selben Wert), mit Haken bleibt die PV-Reserve eigen."""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ps_common
webapp, store, cfg, tmp = ps_common.setup(sys.argv[1])
from logic import Params
import planner

src = open(os.path.join(os.path.dirname(os.path.abspath(webapp.__file__)), "templates", "admin.html"), encoding="utf-8").read()
assert 'id="pv_reserve_own"' in src and 'id="pv-reserve-box"' in src and "Netzladen bis (%)" in src and "Planung stoppt bei (%)" in src
assert "body.pv_reserve_soc = body.max_charge_soc" in src and "r < l" in src          # Speichern gleicht an, Laden leitet den Haken ab
assert "Ladelimit / max. SOC" not in src

# Steuerung: PV-Reserve = Limit  ->  Planung darf bis zum Limit (98 % von 20 kWh = 19,6 kWh)
p = Params.from_config({"battery_usable_kwh": 20.0, "pv_reserve_soc": 98, "max_charge_soc": 98})
assert abs(p.battery_usable_kwh - p.pv_reserve_kwh - 19.6) < 1e-6 and p.max_charge_soc == 98
# Mit Haken (eigene Reserve 80 %): Planung stoppt frueher, Limit bleibt
p = Params.from_config({"battery_usable_kwh": 20.0, "pv_reserve_soc": 80, "max_charge_soc": 98})
assert abs(p.battery_usable_kwh - p.pv_reserve_kwh - 16.0) < 1e-6 and p.max_charge_soc == 98
print("t_netzladen_ein_wert OK")
