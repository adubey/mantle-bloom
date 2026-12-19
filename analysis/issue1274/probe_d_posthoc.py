"""Post-hoc (not preregistered) look at probe D: does pond depth separate real sinks from river nodes?

Probe D scored each arm at one depth threshold (1 m). This asks whether any threshold does better,
using the depth each arm assigns a node (outlet level minus ground) as a score:
- positives: nodes holding a HydroRIVERS endorheic sink (B set), which should be deep;
- negatives: nodes crossed by an exorheic reach (A set), which should be shallow.
AUC = probability that a random sink node is deeper than a random river node (ties count half).
Only the arms that need no fine grid are recomputed: point (8-NN graph) and through-node (saved levels).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
from scipy.spatial import cKDTree
from scipy.stats import rankdata

from coarse_fill import coarse_outlet_levels

BIG_SINK_KM2 = 10_000.0


def auc(pos: np.ndarray, neg: np.ndarray) -> float:
    r = rankdata(np.concatenate([pos, neg]))
    return float((r[: len(pos)].sum() - len(pos) * (len(pos) + 1) / 2) / (len(pos) * len(neg)))


def sweep(depth: np.ndarray, a_set: np.ndarray, b_set: np.ndarray, areas: np.ndarray) -> list[dict]:
    rows = []
    for t in (1, 5, 10, 25, 50, 100, 200):
        p = depth > t
        A = float(areas[a_set & p].sum() / areas[a_set].sum())
        B = float((b_set & p).sum() / b_set.sum())
        rows.append({"threshold_m": t, "A": A, "B": B, "C": 0.5 * ((1 - A) + B)})
    return rows


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--nodes", type=Path, required=True)
    ap.add_argument("--probe-d-nodes", type=Path, required=True)
    ap.add_argument("--rivers", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()

    nd = np.load(args.nodes)
    pts, z_save, areas = nd["points"], nd["elevation"], nd["areas_m2"] / 1e6
    is_ocean, nbr = nd["is_ocean"], nd["neighbor_idx"]
    n = len(pts)
    ea = np.repeat(np.arange(n), nbr.shape[1])
    eb = nbr.ravel()
    ekey = np.unique(np.minimum(ea, eb).astype(np.int64) * n + np.maximum(ea, eb))
    edges_a, edges_b = ekey // n, ekey % n
    level_pt = coarse_outlet_levels(n, edges_a, edges_b, np.maximum(z_save[edges_a], z_save[edges_b]), is_ocean)

    d = np.load(args.probe_d_nodes)
    included, exo_node, lake_frac = d["included"], d["exo_node"], d["lake_frac"]
    depth = {"point": level_pt - z_save, "through-node": d["t_level"] - d["z_floor"],
             "fine-direct": d["fine_floor_fill"] - d["z_floor"]}

    rv = np.load(args.rivers)
    xy, reach, endo, nxt_down, up = rv["xy"], rv["reach"], rv["endorheic"], rv["next_down"], rv["upland_km2"]
    lon, lat = np.radians(xy[:, 0]), np.radians(xy[:, 1])
    _, vnode = cKDTree(pts).query(np.column_stack((np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat))),
                                  k=1, workers=8)
    last = np.searchsorted(reach, np.arange(len(endo)), side="right") - 1
    sink_reach = np.flatnonzero((nxt_down == 0) & (endo > 0.5))
    b_set = np.zeros(n, dtype=bool)
    b_set[vnode[last[sink_reach]]] = True
    b_set &= included
    b_big = np.zeros(n, dtype=bool)
    b_big[vnode[last[sink_reach[up[sink_reach] >= BIG_SINK_KM2]]]] = True
    b_big &= included
    a_set = exo_node & included & (lake_frac < 0.25)
    # Sink nodes are also crossed by endorheic reaches only; drop any overlap from the negatives.
    a_neg = a_set & ~b_set

    out = {"note": "post-hoc, not preregistered", "a_nodes": int(a_neg.sum()), "b_nodes": int(b_set.sum()),
           "b_big_nodes": int(b_big.sum()), "arms": {}}
    for name, dep in depth.items():
        dep = np.nan_to_num(np.maximum(dep, 0.0), nan=0.0)
        out["arms"][name] = {
            "auc_all_sinks": auc(dep[b_set], dep[a_neg]),
            "auc_big_sinks": auc(dep[b_big], dep[a_neg]),
            "median_depth_sink_m": float(np.median(dep[b_set])),
            "median_depth_river_m": float(np.median(dep[a_neg])),
            "sweep": sweep(dep, a_set, b_set, areas),
        }
    args.out.write_text(json.dumps(out, indent=2) + "\n")
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
