#!/usr/bin/env python3
"""#1208 follow-up (scratch perturbation, not a candidate model): does erosion's neighbour-drop cap block 10x erosion?

erosion.compute_slope returns `drop_m = max(0, z - z_lowest_neighbour)` (cell means, 4 nearest neighbours), and
apply_erosion caps river and other subaerial erosion at it. Arm flag `cap` replaces that drop with the owner's version,
bed to bed:  max(0, (z - d) - min over the 4 neighbours of (z_n - d_n)), d = persisted channel_depth. The slope itself
is left alone. The same drop also bounds sea-side erosion and ice scour; the probe changes those too.
Every arm records, per step, how often the cap binds against the river erosion the stream-power term asks for
(read-only: it wraps erosion._river_erosion_amount and compute_slope).

Arms (flags joined by `_`): control, cap, ero10, ero10_cap, wet_ero10_cap   (wet = outlet_depth_probe at scale 1)

    backend/.venv/bin/python -I analysis/issue1208/cap_probe.py --seed S --arm ARM --out DIR [--density 2]
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "bin" / "debug"))
sys.path.insert(0, str(HERE))

import outlet_depth_probe as odp  # noqa: E402
import probe_arms  # noqa: E402

from app import world as world_mod  # noqa: E402
from app.hydroclimate import erosion  # noqa: E402
from app.plates import collect_all_channel_depth  # noqa: E402

KEEP = ("land_lake_area_mkm2", "land_lake_share_pct", "bodies_land", "volume_km3_total")
CAP: dict = {}


def install(use_owner_cap: bool) -> None:
    orig_gather, orig_slope, orig_river = erosion._gather_nodes, erosion.compute_slope, erosion._river_erosion_amount

    def gather(*a, **k):
        out = orig_gather(*a, **k)
        CAP["depth"] = np.asarray(out[2], dtype=float)
        return out

    def slope_fn(points, elevation, world=None):
        slope, drop = orig_slope(points, elevation, world=world)
        if use_owner_cap:
            n = len(points)
            tree = erosion.cached_node_position_tree(world, points)
            _, idx = tree.query(points, k=erosion.SLOPE_NEIGHBOR_COUNT + 1, workers=erosion.query_workers(n))
            idx = idx[:, 1:]
            bed = elevation - CAP["depth"]
            drop = np.clip(bed - bed[idx].min(axis=1), 0.0, None)
        CAP["drop"] = drop
        return slope, drop

    def river_fn(*a, **k):
        out = orig_river(*a, **k)
        CAP["demand"] = np.asarray(out, dtype=float)
        return out

    erosion._gather_nodes, erosion.compute_slope, erosion._river_erosion_amount = gather, slope_fn, river_fn


def cap_stats(is_ocean) -> dict:
    d, c = CAP["demand"], CAP["drop"]
    m = (d > 0) & ~np.asarray(is_ocean, dtype=bool)
    return {"demand_nodes": int(m.sum()), "share_cap_binds": float(np.mean(d[m] > c[m])) if m.any() else 0.0,
            "demand_total_m": float(d[m].sum()), "allowed_total_m": float(np.minimum(d[m], c[m]).sum()),
            "cap_median_m": float(np.median(c[m])) if m.any() else 0.0, "demand_median_m": float(np.median(d[m])) if m.any() else 0.0}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, required=True)
    ap.add_argument("--arm", required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--density", type=float, default=2.0)
    ap.add_argument("--steps", type=int, default=20)
    ap.add_argument("--step-years", type=float, default=10_000.0)
    args = ap.parse_args()
    flags = set(args.arm.split("_"))
    odp.install(1.0 if "wet" in flags else 0.0)
    install("cap" in flags)
    if "ero10" in flags:
        erosion.RIVER_EROSION_COEFFICIENT *= 10.0
    t0 = time.perf_counter()
    world = world_mod.generate_world(args.seed, cratons_first=True, synthetic_relief=True, node_density=args.density)
    world.simulate_plate_movement = False
    odp.STATE["world"] = world
    rows = []
    for i in range(args.steps):
        world_mod.step_world(world, args.step_years)
        m = probe_arms.metrics(world)
        h = world.hydrology_cache
        d = np.asarray(collect_all_channel_depth(h.plates_in_order), dtype=float)
        river = np.asarray(h.is_river, dtype=bool) & ~np.asarray(h.is_ocean, dtype=bool)
        row = {k: m[k] for k in KEEP}
        led = m["ledgers"]
        row.update(step=i + 1, cap=cap_stats(h.is_ocean), channel_depth_p50_p90_river=[float(x) for x in np.percentile(d[river], [50, 90])] if river.any() else [],
                   land_water_residual_frac=led["land_water_residual_frac"], lake_ledger_residual_frac=led["lake_ledger_residual_frac"],
                   rock_residual_frac=led["rock_residual_frac"], nodes=int(len(d)))
        rows.append(row)
        print(args.arm, args.seed, i + 1, round(row["land_lake_area_mkm2"], 3), round(row["cap"]["share_cap_binds"], 3), flush=True)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / f"{args.arm}_{args.seed}.json").write_text(json.dumps({"arm": args.arm, "seed": args.seed, "density": args.density,
        "seconds_total": round(time.perf_counter() - t0, 1), "rows": rows}, indent=1, default=float) + "\n")


if __name__ == "__main__":
    main()
