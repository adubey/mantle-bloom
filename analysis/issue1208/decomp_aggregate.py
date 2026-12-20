#!/usr/bin/env python3
"""Aggregate cap_decomp.py runs: paired cap-minus-control per step, mean and SE over seeds (args: run dir, cap_json dir)."""
import json, sys
from pathlib import Path
import numpy as np
d, cj = Path(sys.argv[1]), Path(sys.argv[2])
R = {a: {} for a in ("control", "cap")}
for f in d.glob("*.json"):
    r = json.loads(f.read_text()); R[r["arm"]][r["seed"]] = r["rows"]
seeds = sorted(set(R["control"]) & set(R["cap"]))
def get(a, s, key, j=None):
    return np.array([(r[key][j] if j is not None else r[key]) if not isinstance(r[key], list) or j is not None else r[key] for r in R[a][s]], dtype=float)
def comp(key, j):  # j indexes [p50/p90 list or mean]; pair = ([p50,p90], mean)
    out = {}
    for a in R:
        out[a] = np.array([[ (r[key][0][j] if j < 2 else r[key][1]) for r in R[a][s]] for s in seeds])
    return out
out = {"seeds": seeds}
def stat(x): return {"mean_by_step": x.mean(0).round(4).tolist(), "se_by_step": (x.std(0, ddof=1) / len(seeds) ** .5).round(4).tolist()}
for key in ("applied_river_m", "carved_total_m", "fill_after_notch_m", "deposited_m", "net_change_m", "applied_glacier_plus_scour_m", "silt_m", "uplift_m"):
    for j, nm in ((0, "p50"), (2, "mean")):
        c = comp(key, j)
        out[f"{key}_{nm}"] = {"control": stat(c["control"]), "cap": stat(c["cap"]), "paired_diff": stat(c["cap"] - c["control"])}
for key in ("land_erosion_total_km3", "land_deposition_total_km3", "share_depth_zero", "share_cap_zero_with_demand"):
    c = {a: np.array([[r[key] if r[key] is not None else np.nan for r in R[a][s]] for s in seeds]) for a in R}
    out[key] = {"control": stat(c["control"]), "cap": stat(c["cap"]), "paired_pct_diff": stat(100 * (c["cap"] / np.where(c["control"] == 0, np.nan, c["control"]) - 1))}
# validity: reproduce cap_probe areas/depth
rep = {}
for a in R:
    da = dp = 0.0
    for s in seeds:
        old = json.loads((cj / f"{a}_{s}.json").read_text())["rows"]
        da = max(da, max(abs(o["land_lake_area_mkm2"] - r["land_lake_area_mkm2"]) for o, r in zip(old, R[a][s])))
        dp = max(dp, max(abs(o["channel_depth_p50_p90_river"][0] - r["persisted_depth_p50_p90_river"][0]) for o, r in zip(old, R[a][s])))
    rep[a] = {"max_area_diff": da, "max_p50_depth_diff": dp}
out["reproduction"] = rep
# net_change vs persisted depth change (median of per-step differences is not exactly comparable; report mean net change p50 vs persisted p50 change)
print(json.dumps(out))
