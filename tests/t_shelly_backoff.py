"""Ein dauerhaft nicht erreichbares Geraet (ausgesteckt) zaehlt Fehlversuche ueber Tage weiter: die Wartezeit darf dabei nicht ueberlaufen (OverflowError riss
frueher die ganze Geraeteliste und die Ueberschuss-Automatik mit)."""
import sys, os, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ps_common
webapp, store, cfg, tmp = ps_common.setup(sys.argv[1])
import shelly

d = {"id": "weg", "name": "Ausgesteckt", "kind": "shelly", "gen": 1, "ip": "192.168.77.9"}
shelly._status_live = lambda dev: {"online": False, "on": None, "power": None}
shelly._down["weg"] = (0, {"online": False}, 5000)          # seit langem nicht erreichbar
st = shelly.status(d)
assert st["online"] is False, st
until, _, fails = shelly._down["weg"]
assert fails == 5001
assert 0 < until - time.time() <= shelly.DOWN_BACKOFF_MAX_S + 1
print("OK")
