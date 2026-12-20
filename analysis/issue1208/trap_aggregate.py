#!/usr/bin/env python3
"""Aggregate lake_trap.py runs: mean over seeds of per-seed means over steps 5-20, with the range of seed means."""
import json, sys
from pathlib import Path
import numpy as np
d = Path(sys.argv[1]); R = {}
for f in sorted(d.glob("seed_*.json")):
    r = json.loads(f.read_text()); R[r["seed"]] = [x for x in r["rows"] if x["step"] >= 5 and "overflowing_all" in x]
def seedmeans(get):
    v = []
    for s, rows in R.items():
        xs = [get(r) for r in rows]; xs = [x for x in xs if x is not None]
        if xs: v.append(float(np.mean(xs)))
    v = np.array(v); return {"mean": float(v.mean()), "se": float(v.std(ddof=1) / len(v) ** .5), "min": float(v.min()), "max": float(v.max()), "seeds": len(v)}
out = {"seeds": sorted(R)}
for k in ("overflowing_all", "overflowing_nodes_1_2", "overflowing_nodes_3_10", "overflowing_nodes_gt10", "closed"):
    out[k] = {m: seedmeans(lambda r, k=k, m=m: r[k][m]) for m in ("trap_eff_flow_weighted", "trap_eff_median", "share_bodies_below_50pct", "bodies")}
out["balance_resid_median"] = seedmeans(lambda r: r["balance_resid_median"]); out["balance_resid_max"] = seedmeans(lambda r: r["balance_resid_max"])
out["by_hop"] = {str(h): {"retained_share": seedmeans(lambda r, h=h: r["below_outlet_by_hop"][str(h)]["mean_retained_share"]),
                          "retained_m": seedmeans(lambda r, h=h: r["below_outlet_by_hop"][str(h)]["mean_retained_m"])} for h in range(1, 11)}
out["other_river_nodes"] = {"retained_share": seedmeans(lambda r: r["other_river_nodes"]["mean_retained_share"]), "retained_m": seedmeans(lambda r: r["other_river_nodes"]["mean_retained_m"])}
out["hops_1_3_mean_retained_m"] = seedmeans(lambda r: r["below_outlet_hops_1_3_mean_retained_m"])
# paired ratio hops 1-3 over other river nodes per seed
ratios = []
for s, rows in R.items():
    a = [r["below_outlet_hops_1_3_mean_retained_m"] for r in rows if r["below_outlet_hops_1_3_mean_retained_m"] is not None]
    b = [r["other_river_nodes"]["mean_retained_m"] for r in rows if r["other_river_nodes"]["mean_retained_m"]]
    if a and b: ratios.append(np.mean(a) / np.mean(b))
ratios = np.array(ratios); out["ratio_hops_1_3_over_other"] = {"mean": float(ratios.mean()), "se": float(ratios.std(ddof=1) / len(ratios) ** .5), "min": float(ratios.min()), "max": float(ratios.max())}
print(json.dumps(out, indent=1))
