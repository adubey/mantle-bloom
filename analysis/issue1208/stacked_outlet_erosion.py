#!/usr/bin/env python3
"""#1208 follow-up (scratch perturbation, not a candidate model): wetted-depth spill passages stacked on 10x river erosion.

Arms (one generated world per seed, plates off, 20 steps of 10,000 years, per-step lake metrics):
  control   unperturbed
  wet       passage lowered at river nodes by 0.27 * Q**0.39 m (outlet_depth_probe.py's scale 1)
  ero10     erosion.RIVER_EROSION_COEFFICIENT x 10 (stands in for rare catastrophic floods)
  wet_ero10 both

    backend/.venv/bin/python -I analysis/issue1208/stacked_outlet_erosion.py --seed S --arm ARM --out DIR [--density 2]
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

from app import synthetic_relief, world as world_mod  # noqa: E402,F401
from app.hydroclimate import erosion  # noqa: E402
from app.plates import collect_all_channel_depth  # noqa: E402

KEEP = ("land_lake_area_mkm2", "land_lake_share_pct", "bodies_land", "volume_km3_total", "area_mkm2_lt10m",
        "depth_share_lt10m", "area_mkm2_nodes_1_2", "area_mkm2_nodes_3_10", "area_mkm2_nodes_gt10")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, required=True)
    ap.add_argument("--arm", choices=("control", "wet", "ero10", "wet_ero10"), required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--density", type=float, default=2.0)
    ap.add_argument("--steps", type=int, default=20)
    ap.add_argument("--step-years", type=float, default=10_000.0)
    args = ap.parse_args()
    odp.install(1.0 if "wet" in args.arm else 0.0)
    if "ero10" in args.arm:
        erosion.RIVER_EROSION_COEFFICIENT *= 10.0
    t0 = time.perf_counter()
    world = world_mod.generate_world(args.seed, cratons_first=True, synthetic_relief=True, node_density=args.density)
    world.simulate_plate_movement = False
    odp.STATE["world"] = world
    t_gen = time.perf_counter() - t0
    rows = []
    for i in range(args.steps):
        world_mod.step_world(world, args.step_years)
        m = probe_arms.metrics(world)
        h = world.hydrology_cache
        d = np.asarray(collect_all_channel_depth(h.plates_in_order), dtype=float)
        river = np.asarray(h.is_river, dtype=bool) & ~np.asarray(h.is_ocean, dtype=bool)
        row = {k: m[k] for k in KEEP}
        led = m["ledgers"]
        row.update(step=i + 1, channel_depth_p50_p90_river=[float(x) for x in np.percentile(d[river], [50, 90])] if river.any() else [],
                   land_water_residual_frac=led["land_water_residual_frac"], lake_ledger_residual_frac=led["lake_ledger_residual_frac"],
                   rock_residual_frac=led["rock_residual_frac"], nodes=int(len(d)), perturbation_applied=bool(odp.LOG and odp.LOG[-1].get("applied")))
        rows.append(row)
        print(args.arm, args.seed, i + 1, round(row["land_lake_area_mkm2"], 3), row["bodies_land"], flush=True)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / f"{args.arm}_{args.seed}.json").write_text(json.dumps({
        "arm": args.arm, "seed": args.seed, "density": args.density, "step_years": args.step_years,
        "seconds_generate": round(t_gen, 1), "seconds_total": round(time.perf_counter() - t0, 1), "rows": rows}, indent=1, default=float) + "\n")


if __name__ == "__main__":
    main()
