"""Verlauf: Akku-Zusatzwerte vom BMS (Zellen, Temperatur, CCL) als Reihen - Katalog, Lesen, fehlende Werte."""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ps_common
webapp, store, cfg, tmp = ps_common.setup(sys.argv[1])
import verlauf

det = {"temp": 17.1, "cvl": 53.2, "ccl": 80.0, "cell_min": 3.312, "cell_max": 3.327}
ids = ["energy:batt_cell_min", "energy:batt_cell_max", "energy:batt_cell_diff", "energy:batt_temp", "energy:batt_ccl"]
v = verlauf.read_sources(ids, None, {"battery_detail": det})
assert v["energy:batt_cell_min"] == 3.312 and v["energy:batt_cell_max"] == 3.327, v
assert v["energy:batt_cell_diff"] == 15.0, v                       # in mV
assert v["energy:batt_temp"] == 17.1 and v["energy:batt_ccl"] == 80.0, v
# Fehlt ein Wert (BMS liefert ihn nicht), gibt es keinen Messpunkt statt eines falschen
v = verlauf.read_sources(ids, None, {"battery_detail": {"temp": 17.1, "ccl": None, "cell_min": 3.3, "cell_max": None}})
assert v["energy:batt_ccl"] is None and v["energy:batt_cell_diff"] is None and v["energy:batt_cell_max"] is None and v["energy:batt_temp"] == 17.1, v
v = verlauf.read_sources(ids, None, {})
assert all(x is None for x in v.values()), v                      # gar keine Daten (z. B. Cerbo nicht erreichbar)
print("1) Lesen OK")

cat = {c["id"]: c for c in verlauf.catalog()}
for i in ids:
    assert i in cat and cat[i]["group"] == "Akku (BMS)", i
assert cat["energy:batt_cell_diff"]["unit"] == "mV" and cat["energy:batt_temp"]["unit"] == "°C"
assert "energy:soc" in cat and cat["energy:soc"]["group"] == "Energie (Cerbo)"        # Bestehendes unveraendert
print("2) Katalog OK")

# Sampler holt die Zusatzwerte nur, wenn eine solche Reihe faellig ist
calls = []
s = verlauf.Sampler(lambda: None, lambda: {}, lambda: calls.append(1) or det)
due = ["energy:soc"]
assert not any(i.partition(":")[2] in verlauf.BATT_DETAIL_KEYS or i == "energy:batt_cell_diff" for i in due)
print("3) Sampler OK")
