#!/usr/bin/env python3
"""#1208 follow-up (read-only): could a channel cross-section limit how fast water leaves a node?

The owner's picture: a node's channel stands for all the rivers leaving a ~70 km cell, its cross-section
is a triangle of area A = w d / 2, and the water it can carry depends on that area. Today the model never
uses width (it only colours rivers), so changing the width rule cannot change a lake. This probe asks
whether a cross-section limit would ever bind, under three width rules, before anyone couples it.

Widths (all from the same stepped run, plates off so the nodes stay fixed):
  R0  the model's own width (discharge-only growth, capped at 5 km)
  R1  the same growth with no cap
  R2  the depth rule: width grows by the same increment as depth (dw = dd each step, no cap, never narrows)
Depth d is `channel_depth` (carved rock); `with notch` adds the persisted breach notch.
Capacity Q = (w d / 2) v for an assumed mean velocity v (0.5, 1, 2 m/s). Compared with the node's own
discharge from the hydrology step.

    backend/.venv/bin/python -I analysis/issue1208/channel_capacity.py --save <earth.bloom> --out <dir> [--steps 10]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app import persistence  # noqa: E402
from app import world as world_mod  # noqa: E402
from app.hydroclimate import erosion, hydrology  # noqa: E402
from app.plates import collect_all_breach_notch_depth, collect_all_channel_depth, collect_all_channel_width  # noqa: E402

VELOCITIES = (0.5, 1.0, 2.0)
BIG_DISCHARGE_M3_S = 1000.0


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--save", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--steps", type=int, default=10)
    ap.add_argument("--step-years", type=float, default=10_000.0)
    args = ap.parse_args()
    data = args.save.read_bytes()
    world = persistence.load_world_bytes(data)
    world.simulate_plate_movement = False
    dt_myr = args.step_years / 1e6
    # R1 and R2 start from the save's own width and depth, so they differ from R0 only in their growth rule.
    start_plates = [pl for pl in world.plates if pl.node_count() > 0]
    w1 = w2 = np.asarray(collect_all_channel_width(start_plates), dtype=float)
    depth_prev = np.asarray(collect_all_channel_depth(start_plates), dtype=float)
    n_start = len(w1)
    rows = []
    for step in range(1, args.steps + 1):
        world_mod.step_world(world, args.step_years)
        h = world.hydrology_cache
        plates = h.plates_in_order
        d = np.asarray(collect_all_channel_depth(plates), dtype=float)
        notch = np.asarray(collect_all_breach_notch_depth(plates), dtype=float)
        w0 = np.asarray(collect_all_channel_width(plates), dtype=float)
        q = np.asarray(h.discharge_m3_s, dtype=float)
        ocean = np.asarray(h.is_ocean, dtype=bool)
        if not (len(w1) == len(d) == len(q) == n_start):
            raise SystemExit("node count changed between steps; this probe needs fixed nodes")
        w1 = np.where(ocean, 0.0, w1 + erosion._channel_width_growth(q, dt_myr))
        w2 = np.where(ocean, 0.0, w2 + np.clip(d - depth_prev, 0.0, None))
        depth_prev = d
        if step not in (1, 5, args.steps):
            continue
        land = ~ocean
        river = land & np.asarray(h.is_river, dtype=bool)
        big = land & (q >= BIG_DISCHARGE_M3_S)

        def stats(mask, w, depth):
            area = 0.5 * w * depth
            out = {"nodes": int(mask.sum()), "width_m_quantiles_10_50_90": [float(x) for x in np.percentile(w[mask], [10, 50, 90])] if mask.any() else [],
                   "depth_m_quantiles_10_50_90": [float(x) for x in np.percentile(depth[mask], [10, 50, 90])] if mask.any() else [],
                   "area_m2_quantiles_10_50_90": [float(x) for x in np.percentile(area[mask], [10, 50, 90])] if mask.any() else []}
            for v in VELOCITIES:
                cap = area * v
                with np.errstate(divide="ignore", invalid="ignore"):
                    ratio = np.where(cap > 0, q / cap, np.inf)
                out[f"share_discharge_exceeds_capacity_v{v:g}"] = float(np.mean(ratio[mask] > 1.0)) if mask.any() else 0.0
                out[f"median_discharge_over_capacity_v{v:g}"] = float(np.median(ratio[mask])) if mask.any() else 0.0
            return out

        arms = {}
        for name, w, dd in (("R0_model", w0, d), ("R1_uncapped", w1, d), ("R2_depth_rule", w2, d),
                            ("R0_model_with_notch", w0, d + notch), ("R2_depth_rule_with_notch", w2, d + notch)):
            arms[name] = {"river_nodes": stats(river, w, dd), "nodes_over_1000_m3_s": stats(big, w, dd)}
        rows.append({"step": step, "river_nodes": int(river.sum()), "nodes_over_1000_m3_s": int(big.sum()),
                     "median_discharge_river_nodes": float(np.median(q[river])), "p90_discharge_river_nodes": float(np.percentile(q[river], 90)),
                     "lake_land_area_mkm2": float(h.hypsometry.area_m2[(h.lake_depth > hydrology.LAKE_MIN_VISIBLE_DEPTH_M) & land].sum() / 1e12),
                     "arms": arms})
        print(step, rows[-1]["river_nodes"], rows[-1]["nodes_over_1000_m3_s"],
              {n: round(a["nodes_over_1000_m3_s"]["share_discharge_exceeds_capacity_v1"], 3) for n, a in arms.items()}, flush=True)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "channel_capacity.json").write_text(json.dumps({"save_sha256": hashlib.sha256(data).hexdigest(), "step_years": args.step_years, "steps": args.steps, "rows": rows}, indent=1) + "\n")


if __name__ == "__main__":
    main()
