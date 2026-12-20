#!/usr/bin/env python3
"""Aggregate lake_capture_all.py runs (args: run dir, decomp_json dir): paired capture-minus-control per step, mean and SE over seeds."""
import json, sys
from pathlib import Path
import numpy as np
d, dj = Path(sys.argv[1]), Path(sys.argv[2])
R = {"control": {}, "capture": {}}
for f in d.glob("*.json"):
    r = json.loads(f.read_text()); R[r["arm"]][r["seed"]] = r["rows"]
seeds = sorted(set(R["control"]) & set(R["capture"]))
def arr(a, get):
    return np.array([[get(r) for r in R[a][s]] for s in seeds], dtype=float)
def stat(x): return {"mean_by_step": np.nanmean(x, 0).round(4).tolist(), "se_by_step": (np.nanstd(x, 0, ddof=1) / len(seeds) ** .5).round(4).tolist()}
def late(x, lo=15): v = np.nanmean(x[:, lo:], 1); return {"mean": float(np.nanmean(v)), "se": float(np.nanstd(v, ddof=1) / len(v) ** .5)}
out = {"seeds": seeds}
for name, get in (("land_lake_area_mkm2", lambda r: r["metrics"]["land_lake_area_mkm2"]), ("lake_volume_km3", lambda r: r["metrics"]["lake_volume_km3"]),
                  ("lake_bodies", lambda r: r["metrics"]["lake_bodies"]), ("lake_deposition_km3", lambda r: r["depth"]["lake_deposition_km3"]),
                  ("land_deposition_km3", lambda r: r["depth"]["land_deposition_km3"]), ("land_erosion_km3", lambda r: r["depth"]["land_erosion_km3"]),
                  ("ocean_export_m3", lambda r: r["res"]["through_to_ocean_m3"]), ("lake_nodes", lambda r: r["depth"]["lake_nodes"]),
                  ("river_depth_p50_all", lambda r: r["depth"]["river_depth_p50_mean_all"][0]), ("river_depth_mean_all", lambda r: r["depth"]["river_depth_p50_mean_all"][1])):
    c, k = arr("control", get), arr("capture", get)
    pct = 100 * (k / np.where(c == 0, np.nan, c) - 1)
    out[name] = {"control": stat(c), "capture": stat(k), "paired_pct_diff": stat(pct), "paired_pct_late_16_20": late(pct)}
for grp in ("below_outlet_1_3", "other_river"):
    for key, idx in (("deposited_mean", None), ("fill_mean", None), ("applied_river_mean", None), ("carved_mean", None), ("share_depth_zero", None),
                     ("new_depth_p50", ("new_depth_p50_mean", 0)), ("new_depth_mean", ("new_depth_p50_mean", 1)), ("nodes", None)):
        def get(r, grp=grp, key=key, idx=idx):
            g = r.get("depth", {}).get(grp)
            if not g: return np.nan
            return g[idx[0]][idx[1]] if idx else g[key]
        c, k = arr("control", get), arr("capture", get)
        out[f"{grp}.{key}"] = {"control": stat(c), "capture": stat(k), "paired_diff": stat(k - c), "paired_diff_late_16_20": late(k - c)}
res = max(abs(r["res"]["residual_rel"]) for a in R for s in seeds for r in R[a][s])
out["max_abs_route_residual_rel"] = res
rep = 0.0; nrep = 0
for s in seeds:
    f = dj / f"control_{s}.json"
    if f.exists():
        old = json.loads(f.read_text())["rows"]; nrep += 1
        rep = max(rep, max(abs(o["land_lake_area_mkm2"] - r["metrics"]["land_lake_area_mkm2"]) for o, r in zip(old, R["control"][s])))
out["control_reproduction_max_area_diff_vs_decomp_control"] = {"max_abs_mkm2": rep, "seeds_compared": nrep}
print(json.dumps(out))
