"""Elevation vs distance from the suture and the frontal thrust, in the /range model (#1199).

Runs MountainRange at 2 km resolution (default seed/controls, 20 mm/yr) and, at each snapshot,
averages elevation over columns in bins of signed distance from (a) the suture and (b) the
frontal thrust trace. Writes profile.json beside this script; plot.py draws profile.png from it.
"""
import json
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
from app import range_model as rm  # noqa: E402

HERE = Path(__file__).parent
SNAPSHOTS_MYR = (2, 5, 10, 20)
rng_ = rm.MountainRange(n=int(rm.SIZE_M // 2000), seed=1, controls=rm.RangeControls(convergence_mm_per_yr=20.0))
bins = np.arange(-300, 300.1, 10.0)
out = {}
t0 = time.time()
for target in SNAPSHOTS_MYR:
    while rng_.years < target * 1e6:
        rng_.step(20_000.0)
    c = rng_.collision
    n = rng_.n
    y = (np.arange(n) + 0.5) * rng_.dx / 1000.0
    k = n // c.n
    suture = np.repeat(c.suture_y / 1000.0, k)
    front = np.repeat(c.front_y() / 1000.0, k)
    rec = {"width_km": c.width_m / 1000.0, "max_m": float(rng_.z.max())}
    for name, ref in (("suture", suture), ("front", front)):
        d = y[:, None] - ref[None, :]
        idx = np.digitize(d.ravel(), bins) - 1
        z = rng_.z.ravel()
        ok = (idx >= 0) & (idx < len(bins) - 1)
        sums = np.bincount(idx[ok], z[ok], len(bins) - 1)
        cnt = np.bincount(idx[ok], minlength=len(bins) - 1)
        rec[name] = [float(s / m) if m else None for s, m in zip(sums, cnt)]
    out[str(target)] = rec
    print(target, "Myr", f"{time.time() - t0:.0f}s", rec["width_km"], rec["max_m"], flush=True)
out["bins_km"] = bins[:-1].tolist()
(HERE / "profile.json").write_text(json.dumps(out))
