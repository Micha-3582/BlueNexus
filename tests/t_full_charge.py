"""Periodische Vollladung (webapp._apply_periodic_full_charge, seit 1.71.0): faellig -> nur im Niedrigtarif-Fenster (0-7 Uhr) wird am Stueck
geladen (Rueckgabe True, Ladegrenze auf Ziel). Tagsueber: normale Grenze, kein Halten, kein Warten auf Sonne. Erreicht ab Ziel - 1."""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ps_common
webapp, store, cfg, tmp = ps_common.setup(sys.argv[1])
from logic import Params, PersistentState
from datetime import datetime

apply_fc = webapp.Controller._apply_periodic_full_charge
P = lambda **kw: Params(max_charge_soc=95.0, periodic_full_charge_days=kw.pop("days", 30), periodic_full_charge_target_soc=100.0, **kw)
NIGHT, DAY = datetime(2026, 12, 20, 2, 30), datetime(2026, 12, 20, 11, 30)

p = P(days=0); s = PersistentState()
assert apply_fc(s, p, 60.0, NIGHT) is False and p.max_charge_soc == 95.0 and s.full_charge_pending is False          # aus

p = P(); s = PersistentState()
assert apply_fc(s, p, 60.0, DAY) is False and p.max_charge_soc == 95.0 and s.full_charge_pending is True            # faellig, aber Tag: nichts anheben
p = P(); assert apply_fc(s, p, 60.0, NIGHT) is True and p.max_charge_soc == 100.0                                     # Nacht: Sitzung
p = P(); assert apply_fc(s, p, 60.0, datetime(2026, 12, 20, 7, 0)) is False and p.max_charge_soc == 95.0              # ab 7 Uhr vorbei
p = P(); assert apply_fc(s, p, 60.0, datetime(2026, 12, 20, 0, 0)) is True                                            # ab 0 Uhr

# nicht faellig (vor 5 Tagen erreicht)
p = P(); s2 = PersistentState(last_full_charge_date="2026-12-15")
assert apply_fc(s2, p, 60.0, NIGHT) is False and p.max_charge_soc == 95.0 and s2.full_charge_pending is False
# genau nach Intervall faellig
p = P(); s3 = PersistentState(last_full_charge_date="2026-11-20")
assert apply_fc(s3, p, 60.0, NIGHT) is True

# erreicht ab 99 % (Ziel - 1): Zyklus zu, Datum heute, keine Sitzung mehr
p = P(); s4 = PersistentState(last_full_charge_date="2026-11-04"); apply_fc(s4, p, 60.0, DAY)
assert s4.full_charge_pending is True
p = P(); assert apply_fc(s4, p, 99.0, NIGHT) is False and s4.last_full_charge_date == "2026-12-20" and s4.full_charge_pending is False
p = P(); assert apply_fc(s4, p, 60.0, NIGHT) is False and p.max_charge_soc == 95.0                                    # direkt danach nicht wieder faellig
p = P(); s5 = PersistentState(last_full_charge_date="2026-11-04")
apply_fc(s5, p, 98.0, DAY); assert s5.full_charge_pending is True                                                       # 98 % reicht nicht

# Sonne schafft es von selbst
p = P(); s6 = PersistentState(); apply_fc(s6, p, 100.0, DAY); assert s6.last_full_charge_date == "2026-12-20"
print("FULL CHARGE OK")
