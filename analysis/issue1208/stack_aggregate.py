#!/usr/bin/env python3
"""Aggregate stack5.py runs (args: run dir, decomp_json dir): each arm's paired difference against control, mean and SE over seeds."""
import json, sys
from pathlib import Path
import numpy as np
d, dj = Path(sys.argv[1]), Path(sys.argv[2])
R = {}
for f in d.glob("*.json"):
    r = json.loads(f.read_text()); R.setdefault(r["arm"], {})[r["seed"]] = r["rows"]
BASE = {"edge": "control", "edgedown": "control", "edgebed": "control", "ero10+cap+gw+capture+edge": "ero10+cap+gw+capture", "ero10+cap+gw+capture+edgedown": "ero10+cap+gw+capture", "ero10+cap+gw+capture+edgebed": "ero10+cap+gw+capture", "mfd": "control", "ero10+cap+gw+capture+mfd": "ero10+cap+gw+capture"}
arms = [a for a in ("ero10", "ero10+cap", "ero10+cap+gw", "ero10+cap+gw+capture", "edge", "ero10+cap+gw+capture+edge", "edgedown", "ero10+cap+gw+capture+edgedown", "edgebed", "ero10+cap+gw+capture+edgebed", "mfd", "ero10+cap+gw+capture+mfd") if a in R]
out = {"arms": arms, "seeds_per_arm": {a: len(R[a]) for a in R}}
def late(x): v = np.nanmean(x[:, 15:], 1); return {"mean": float(np.nanmean(v)), "se": float(np.nanstd(v, ddof=1) / len(v) ** .5)}
def get_below(r, key):
    g = r.get("depth", {}).get("below_outlet_1_3"); return np.nan if not g else (g[key[0]][key[1]] if isinstance(key, tuple) else g[key])
GETS = {"land_lake_area_mkm2": lambda r: r["metrics"]["land_lake_area_mkm2"], "lake_volume_km3": lambda r: r["metrics"]["lake_volume_km3"],
        "lake_bodies": lambda r: r["metrics"]["lake_bodies"], "ocean_discharge_m3_s": lambda r: r["metrics"]["ocean_discharge_m3_s"],
        "ocean_sediment_m3": lambda r: r["res"]["through_to_ocean_m3"], "land_erosion_km3": lambda r: r["depth"]["land_erosion_km3"],
        "lake_deposition_km3": lambda r: r["depth"]["lake_deposition_km3"], "river_depth_mean": lambda r: r["depth"]["river_depth_p50_mean_all"][1]}
DIFFS = {"below_outlet_depth_mean": lambda r: get_below(r, ("new_depth_p50_mean", 1)), "below_outlet_depth_median": lambda r: get_below(r, ("new_depth_p50_mean", 0)),
         "below_outlet_deposited": lambda r: get_below(r, "deposited_mean"), "below_outlet_applied_river": lambda r: get_below(r, "applied_river_mean")}
ctrl = R["control"]
for a in arms:
    base = BASE.get(a, "control")
    seeds = sorted(set(R[base]) & set(R[a]))
    o = {"seeds": len(seeds)}
    arr = lambda arm, g: np.array([[g(r) for r in R[arm][s]] for s in seeds], dtype=float)
    o["baseline"] = base
    for k, g in GETS.items():
        c, x = arr(base, g), arr(a, g)
        pct = 100 * (x / np.where(c == 0, np.nan, c) - 1)
        o[k] = {"paired_pct_late_16_20": late(pct), "pct_by_step": np.nanmean(pct, 0).round(2).tolist(), "arm_step20": float(np.nanmean(x[:, -1])), "control_step20": float(np.nanmean(c[:, -1]))}
    for k, g in DIFFS.items():
        c, x = arr(base, g), arr(a, g)
        o[k] = {"paired_diff_late_16_20": late(x - c), "arm_step20": float(np.nanmean(x[:, -1])), "control_step20": float(np.nanmean(c[:, -1]))}
    if "edge" in a:
        es = [r["edge"] for s in seeds for r in R[a][s] if r.get("edge")]
        o["edge_hook"] = {"steps_logged": len(es), "fallback_steps": sum(1 for e in es if e["fallback_node_rule"]), "edges_lowered_total": sum(e.get("edges_lowered", 0) for e in es if not e["fallback_node_rule"]),
                          "share_edges_raised_mean": float(np.mean([e["edges_raised"] / e["edges"] for e in es if not e["fallback_node_rule"]])), "share_edges_raised_max": float(np.max([e["edges_raised"] / e["edges"] for e in es if not e["fallback_node_rule"]])),
                          "mean_raise_m_mean": float(np.mean([e["mean_raise_m_on_raised"] for e in es if not e["fallback_node_rule"]]))}
    if "mfd" in a:
        ms = [r["mfd"] for s in seeds for r in R[a][s] if r.get("mfd")]
        o["mfd_hook"] = {"steps_logged": len(ms), "share_land_multi_edge_mean": float(np.mean([m["nodes_multi_max"] / max(m["land"], 1) for m in ms])),
                         "mean_edges_on_multi": float(np.mean([m["mean_edges_multi"] for m in ms])), "stuck_initial_max": max(m["stuck_initial_max"] for m in ms),
                         "stuck_final_max": max(m["stuck_final_max"] for m in ms), "route_residual_rel_max": max(m["route_residual_rel_max"] for m in ms)}
    out[a] = o
    out[a]["validity"] = {
        "max_land_water_residual": max(abs(r["ledgers"]["land_water_residual_frac"]) for s in seeds for r in R[a][s]),
        "max_lake_ledger_residual": max(abs(r["ledgers"]["lake_ledger_residual_frac"]) for s in seeds for r in R[a][s]),
        "max_rock_residual": max(abs(r["ledgers"]["rock_residual_frac"]) for s in seeds for r in R[a][s]),
        "max_sediment_route_residual": max(abs(r["res"]["residual_rel"]) for s in seeds for r in R[a][s]),
        "max_gw_runoff_conservation": max((r["gw"]["max_abs_runoff_conservation"] for s in seeds for r in R[a][s] if "gw" in r), default=None)}
rep = 0.0; n = 0
for s in ctrl:
    f = dj / f"control_{s}.json"
    if f.exists():
        old = json.loads(f.read_text())["rows"]; n += 1
        rep = max(rep, max(abs(o_["land_lake_area_mkm2"] - r["metrics"]["land_lake_area_mkm2"]) for o_, r in zip(old, ctrl[s])))
out["control_reproduction_max_area_diff_mkm2"] = {"max": rep, "seeds": n}
print(json.dumps(out))
