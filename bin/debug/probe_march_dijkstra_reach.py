#!/usr/bin/env python3
"""Issue #1100 lever 1: what a reach-bounded signed-distance search would do to the march.

The march calls `ice_sheet.step_ice` without a `MarchCost`, so `dijkstra_limit_m` (#822) has
never applied there: every substep's outside Dijkstra floods the whole eligible graph and
every eligible node joins some body's domain. This probe steps a world once per reach in
`--limits-km` (0 = unlimited, the production march), injecting
`MarchCost(dijkstra_limit_m=...)` into the march's step_ice calls, and reports per arm the
mean step_ice time, mean domain nodes per call, and how far the step's end state moved from
the unlimited arm: mean |glacier depth change| relative to mean depth, the largest
depth change, and sea level.

    backend/.venv/bin/python bin/debug/probe_march_dijkstra_reach.py --seed 0 \
        --limits-km 0,2000,1000,500 --out <outside-repo>/reach.json
    backend/.venv/bin/python bin/debug/probe_march_dijkstra_reach.py --load <save>.bloom ...

Each arm starts from the same opening world (a deep copy). Follow the compute-budget skill
first; arms run one after another in one process.
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, os.environ.get(
    "MANTLE_BLOOM_BACKEND", str(Path(__file__).resolve().parents[2] / "backend")
))

import numpy as np  # noqa: E402

from app import persistence  # noqa: E402
from app import world as world_mod  # noqa: E402
from app.hydroclimate import ice_sheet  # noqa: E402


def _state(world) -> dict:
    plates = world.plates
    depth = np.concatenate([np.asarray(p.collect("glacier_depth"), dtype=float) for p in plates])
    return {"depth": depth, "sea_level_m": float(world.sea_level_m)}


def _arm(opening, limit_m: float | None, step_years: float, jitter: float = 0.0) -> tuple[dict, dict]:
    world = copy.deepcopy(opening)
    if jitter:
        for plate in world.plates:
            plate.set_fields_on_plate(glacier_depth=np.asarray(plate.collect("glacier_depth"), dtype=float) * (1.0 + jitter))
    real = ice_sheet.step_ice
    stats = {"calls": 0, "seconds": 0.0, "domain_nodes": 0}
    cost = None if limit_m is None else ice_sheet.MarchCost(dijkstra_limit_m=limit_m)

    def step_ice(*args, **kwargs):
        if kwargs.get("rust_graph") is not None and cost is not None:
            kwargs["cost"] = cost
        start = time.perf_counter()
        out = real(*args, **kwargs)
        if kwargs.get("rust_graph") is not None:
            stats["calls"] += 1
            stats["seconds"] += time.perf_counter() - start
            stats["domain_nodes"] += sum(len(b.domain_nodes) for b in out[2].bodies)
        return out

    ice_sheet.step_ice = step_ice
    try:
        world_mod.step_world(world, step_years)
    finally:
        ice_sheet.step_ice = real
    return stats, _state(world)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--load")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--node-density", type=float, default=4.0)
    ap.add_argument("--warmup", type=int, default=1, help="steps before the probed one")
    ap.add_argument("--step-years", type=float, default=100_000.0)
    ap.add_argument("--limits-km", default="0,2000,1000,500")
    ap.add_argument("--noise-arm", action="store_true",
                    help="add an unlimited arm whose opening ice is scaled by 1 + 1e-12: the march's own sensitivity")
    ap.add_argument("--out")
    args = ap.parse_args()

    if args.load:
        with Path(args.load).expanduser().open("rb") as handle:
            world = persistence.load_world_file(handle)
    else:
        world = world_mod.generate_world(args.seed, node_density=args.node_density, climate_density=4.0, fluid_density=2.0)
    world.wind_model = "diagnostic"
    for _ in range(args.warmup):
        world_mod.step_world(world, args.step_years)

    rows, base = [], None
    arms = [(float(v), 0.0) for v in args.limits_km.split(",")]
    if args.noise_arm:
        arms.insert(1, (0.0, 1e-12))
    for km, jitter in arms:
        stats, state = _arm(world, None if km <= 0 else km * 1000.0, args.step_years, jitter)
        row = {
            "limit_km": km or None,
            "opening_ice_jitter": jitter,
            "step_ice_calls": stats["calls"],
            "step_ice_ms": round(1e3 * stats["seconds"] / max(stats["calls"], 1), 2),
            "domain_nodes_per_call": round(stats["domain_nodes"] / max(stats["calls"], 1)),
            "sea_level_m": state["sea_level_m"],
        }
        depth = state["depth"]
        if base is None:
            base = state
        else:
            diff = np.abs(depth - base["depth"])
            row["max_depth_change_m"] = float(diff.max())
            row["nodes_changed"] = int(np.count_nonzero(diff))
            row["mean_depth_change_over_mean_depth"] = float(diff.mean() / max(base["depth"].mean(), 1e-12))
            row["sea_level_change_m"] = state["sea_level_m"] - base["sea_level_m"]
        row["mean_glacier_depth_m"] = float(depth.mean())
        rows.append(row)
        print(json.dumps(row), flush=True)
    if args.out:
        Path(args.out).write_text(json.dumps(rows, indent=1))


if __name__ == "__main__":
    main()
