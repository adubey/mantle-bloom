#!/usr/bin/env python3
"""Aggregate stacked_outlet_erosion.py runs: per-step paired % change vs control, mean and SE over seeds."""
import json, sys
from pathlib import Path
import numpy as np

d = Path(sys.argv[1])
arms = ("control", "wet", "ero10", "wet_ero10")
data = {}
for f in d.glob("*.json"):
    r = json.loads(f.read_text()); data.setdefault(r["arm"], {})[r["seed"]] = r["rows"]
seeds = sorted(set.intersection(*[set(data.get(a, {})) for a in arms])) if all(a in data for a in arms) else []
out = {"seeds": seeds, "arms": {}}
def series(arm, key, seed): return np.array([r[key] for r in data[arm][seed]], dtype=float)
for key in ("land_lake_area_mkm2", "volume_km3_total", "bodies_land"):
    for arm in arms[1:]:
        pct = np.array([100 * (series(arm, key, s) / series("control", key, s) - 1) for s in seeds])
        out["arms"].setdefault(arm, {})[key] = {"mean_pct": pct.mean(0).round(2).tolist(), "se_pct": (pct.std(0, ddof=1) / np.sqrt(len(seeds))).round(2).tolist()}
for arm in arms:
    out["arms"].setdefault(arm, {})["abs_area_mean"] = np.mean([series(arm, "land_lake_area_mkm2", s) for s in seeds], 0).round(3).tolist()
    out["arms"][arm]["channel_depth_p50_med_over_seeds"] = np.median([[r["channel_depth_p50_p90_river"][0] for r in data[arm][s]] for s in seeds], 0).round(2).tolist()
    out["arms"][arm]["channel_depth_p90_med_over_seeds"] = np.median([[r["channel_depth_p50_p90_river"][1] for r in data[arm][s]] for s in seeds], 0).round(2).tolist()
    out["arms"][arm]["max_abs_residuals"] = {k: float(max(abs(r[k]) for s in seeds for r in data[arm][s])) for k in ("land_water_residual_frac", "lake_ledger_residual_frac", "rock_residual_frac")}
    out["arms"][arm]["perturbation_applied_all"] = all(r["perturbation_applied"] for s in seeds for r in data[arm][s]) if "wet" in arm else None
    out["arms"][arm]["nodes_constant"] = all(len({r["nodes"] for r in data[arm][s]}) == 1 for s in seeds)
print(json.dumps(out, indent=1))
