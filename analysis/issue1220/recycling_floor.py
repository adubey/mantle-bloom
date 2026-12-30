"""Does the lagged-rain recycling iteration settle, or floor? (#1220)

Runs 16 passes (each one climate solve and one hydrology year; hydrology does not feed the rain) on the ETOPO world for baseline sunlight with two damping values and prints the
pass-to-pass relative L1 change of the coarse rain field (percent). Also feeds the same input twice to show the
solve is deterministic. The multiplier 1.0 is absolute: it is the ETOPO save's own sunlight, so it equals saved x 1.0.

  backend/.venv/bin/python analysis/issue1220/recycling_floor.py > analysis/issue1220/recycling_floor.txt
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
from app.hydroclimate import reservoir_run as rr  # noqa: E402

data = Path(os.path.expanduser("~/Documents/Mantle-Bloom Saves/earth-etopo2022.bloom")).read_bytes()
first, *_ = rr.run_pass(data, 1.0, None, 1.0)
second, *_ = rr.run_pass(data, 1.0, None, 1.0)
print("same cold input twice, rain L1 change:", rr.rain_l1_change(first.coarse_rain_mm, second.coarse_rain_mm))
for damping in (0.5, 0.8):
    previous, series = None, []
    for _ in range(16):
        read, *_ = rr.run_pass(data, 1.0, previous, 1.0)
        change = None if previous is None else rr.rain_l1_change(previous, read.coarse_rain_mm)
        series.append(None if change is None else round(change * 100, 3))
        previous = rr.damped_lagged_rain(previous, read.coarse_rain_mm, damping)
    print(f"damping {damping}: rain L1 % by pass: {series}")
