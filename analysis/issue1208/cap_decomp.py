#!/usr/bin/env python3
"""#1208 follow-up (read-only instrumentation): what moves channel depth, carving or fill, and why does the owner's cap make it shallower?

Reuses cap_probe's arms `control` and `cap`. At the point where apply_erosion has just computed new_channel_depth, a wrapper on
erosion._channel_width_growth reads the caller's locals (read-only) and records, over river land nodes, the step's
carved depth (river, glacier, ice scour), fill (deposition, lake silt, uplift), net change, and the share of nodes
whose depth sits at zero; over all land nodes the total erosion and deposition volumes; and the share of river nodes
where the cap is zero while a river demand exists.

    backend/.venv/bin/python -I analysis/issue1208/cap_decomp.py --seed S --arm control|cap --out DIR [--density 2]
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

import cap_probe  # noqa: E402
import outlet_depth_probe as odp  # noqa: E402

import probe_arms  # noqa: E402

from app import world as world_mod  # noqa: E402
from app.plates import collect_all_channel_depth  # noqa: E402
from app.hydroclimate import erosion  # noqa: E402

REC: dict = {}


def install_capture() -> None:
    orig = erosion._channel_width_growth

    def wrapped(discharge, dt_myr):
        f = sys._getframe(1).f_locals
        if "carved_m" in f and "channel_fill_m" in f:
            hydro, ocean = f["hydro"], np.asarray(f["is_ocean_node"], dtype=bool)
            river = np.asarray(hydro.is_river, dtype=bool) & ~ocean
            land = ~ocean
            prior, new = np.asarray(f["prior_channel_depth"], dtype=float), np.asarray(f["new_channel_depth"], dtype=float)
            area = np.asarray(f["area"], dtype=float) if "area" in f else np.ones(len(prior))
            q = lambda x: [float(v) for v in np.percentile(np.asarray(x, dtype=float)[river], [50, 90])] if river.any() else [0.0, 0.0]  # noqa: E731
            m = lambda x: float(np.mean(np.asarray(x, dtype=float)[river])) if river.any() else 0.0  # noqa: E731
            dep = np.clip(np.asarray(f["total_deposited"], dtype=float), 0.0, None)
            drop = cap_probe.CAP.get("drop")
            dem = cap_probe.CAP.get("demand")
            REC.update({
                "river_nodes": int(river.sum()),
                "applied_river_m": [q(f["applied_river"]), m(f["applied_river"])],
                "applied_glacier_plus_scour_m": [q(np.asarray(f["applied_glacier"]) + np.asarray(f["carry"].scour_m)), m(np.asarray(f["applied_glacier"]) + np.asarray(f["carry"].scour_m))],
                "carved_total_m": [q(f["carved_m"]), m(f["carved_m"])],
                "fill_after_notch_m": [q(f["channel_fill_m"]), m(f["channel_fill_m"])],
                "deposited_m": [q(dep), m(dep)],
                "silt_m": [q(hydro.silt_deposited), m(hydro.silt_deposited)],
                "uplift_m": [q(f["uplift_m"]), m(f["uplift_m"])],
                "net_change_m": [q(new - prior), m(new - prior)],
                "share_depth_zero": float(np.mean(new[river] <= 0.0)) if river.any() else 0.0,
                "land_erosion_total_km3": float(np.sum(np.asarray(f["erosion_amount"], dtype=float)[land] * area[land]) / 1e9),
                "land_deposition_total_km3": float(np.sum(dep[land] * area[land]) / 1e9),
                "share_cap_zero_with_demand": float(np.mean((drop[river] <= 0.0) & (dem[river] > 0))) if drop is not None and dem is not None and river.any() else None,
            })
        return orig(discharge, dt_myr)

    erosion._channel_width_growth = wrapped


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, required=True)
    ap.add_argument("--arm", choices=("control", "cap"), required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--density", type=float, default=2.0)
    ap.add_argument("--steps", type=int, default=20)
    ap.add_argument("--step-years", type=float, default=10_000.0)
    args = ap.parse_args()
    odp.install(0.0)
    cap_probe.install(args.arm == "cap")
    install_capture()
    t0 = time.perf_counter()
    world = world_mod.generate_world(args.seed, cratons_first=True, synthetic_relief=True, node_density=args.density)
    world.simulate_plate_movement = False
    odp.STATE["world"] = world
    rows = []
    for i in range(args.steps):
        REC.clear()
        world_mod.step_world(world, args.step_years)
        h = world.hydrology_cache
        d = np.asarray(collect_all_channel_depth(h.plates_in_order), dtype=float)
        river = np.asarray(h.is_river, dtype=bool) & ~np.asarray(h.is_ocean, dtype=bool)
        rows.append({"step": i + 1, **REC, "land_lake_area_mkm2": probe_arms.metrics(world)["land_lake_area_mkm2"], "nodes": int(len(d)),
                     "persisted_depth_p50_p90_river": [float(x) for x in np.percentile(d[river], [50, 90])] if river.any() else []})
        print(args.arm, args.seed, i + 1, REC.get("river_nodes"), REC.get("net_change_m", [None])[0], flush=True)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / f"{args.arm}_{args.seed}.json").write_text(json.dumps({"arm": args.arm, "seed": args.seed, "seconds": round(time.perf_counter() - t0, 1), "rows": rows}, indent=1) + "\n")


if __name__ == "__main__":
    main()
