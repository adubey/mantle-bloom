#!/usr/bin/env python3
"""Aggregate cap_probe.py runs (arg: run dir; optional second arg: stacked_json dir for the reproduction check)."""
import json, sys
from pathlib import Path
import numpy as np
d = Path(sys.argv[1]); arms = ("control", "cap", "ero10", "ero10_cap", "wet_ero10_cap")
data = {}
for f in d.glob("*.json"):
    r = json.loads(f.read_text()); data.setdefault(r["arm"], {})[r["seed"]] = r["rows"]
seeds = sorted(set.intersection(*[set(data[a]) for a in arms]))
S = lambda a, k, s: np.array([r[k] for r in data[a][s]], dtype=float)
out = {"seeds": seeds, "arms": {}}
for a in arms:
    o = out["arms"][a] = {}
    o["area_abs_mean"] = np.mean([S(a, "land_lake_area_mkm2", s) for s in seeds], 0).round(3).tolist()
    for k in ("share_cap_binds", "demand_total_m", "allowed_total_m", "cap_median_m", "demand_median_m"):
        o[k] = np.mean([[r["cap"][k] for r in data[a][s]] for s in seeds], 0).round(4).tolist()
    o["allowed_over_demanded"] = (np.array(o["allowed_total_m"]) / np.array(o["demand_total_m"])).round(3).tolist()
    for j, nm in enumerate(("depth_p50", "depth_p90")):
        o[nm] = np.median([[r["channel_depth_p50_p90_river"][j] for r in data[a][s]] for s in seeds], 0).round(2).tolist()
    for k in ("land_lake_area_mkm2", "volume_km3_total", "bodies_land"):
        pct = np.array([100 * (S(a, k, s) / S("control", k, s) - 1) for s in seeds])
        o[k + "_pct"] = {"mean": pct.mean(0).round(2).tolist(), "se": (pct.std(0, ddof=1) / np.sqrt(len(seeds))).round(2).tolist()}
    o["max_abs_residuals"] = {k: float(max(abs(r[k]) for s in seeds for r in data[a][s])) for k in ("land_water_residual_frac", "lake_ledger_residual_frac", "rock_residual_frac")}
if len(sys.argv) > 2:
    st = Path(sys.argv[2]); diffs = {}
    for a in ("control", "ero10"):
        m = 0.0
        for s in seeds:
            old = json.loads((st / f"{a}_{s}.json").read_text())["rows"]
            m = max(m, max(abs(o["land_lake_area_mkm2"] - r["land_lake_area_mkm2"]) for o, r in zip(old, data[a][s])))
        diffs[a] = m
    out["max_abs_area_diff_vs_stacked_mkm2"] = diffs
print(json.dumps(out, indent=1))
