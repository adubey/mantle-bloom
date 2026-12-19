"""Probe B (#1274): closed basins on generated planets at t = 0, by node density and knockout.

Read-only: generates worlds (cratons-first, synthetic relief) and fills every land node to its
outlet on the production 8-nearest-neighbour graph. See the preregistration on #1274.

Usage:
  backend/.venv/bin/python analysis/issue1274/probe_b_generated.py --out OUT.jsonl
"""

from __future__ import annotations

import argparse
import gc
import hashlib
import json
import math
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "backend"))
sys.path.insert(0, str(HERE))

from app import synthetic_relief, world as world_mod  # noqa: E402
from app.elevation_lines import line_spacing_rad  # noqa: E402
from app.hydroclimate import hydrology, hydrology_routing  # noqa: E402
from app.plates import collect_all_accounting_areas_m2, collect_all_channel_depth, collect_all_elevation, gather_node_positions  # noqa: E402
from coarse_fill import coarse_outlet_levels, graph_components  # noqa: E402

SEEDS = (1180873694, 1456841831, 2025224344, 204924154, 751460621, 825170081)
PONDED_DEPTH_M = 1.0
SMALL_KM2 = synthetic_relief.DRAIN_FILL_MIN_AREA_KM2
HIGH_SPILL_M = synthetic_relief.DRAIN_KEEP_SPILL_M

KNOCKOUTS = {
    "control": {},
    "K1-fill-all": {"DRAIN_FILL_MIN_AREA_KM2": 0.0, "DRAIN_KEEP_SPILL_M": math.inf},
    "K2-no-small-relief": {
        "SHIELD_HILLS_M": 0.0, "PLATFORM_HILLS_M": 0.0, "HILL_COUNTRY_M": 0.0, "PLAINS_HILLS_M": 0.0,
        "TEXTURE_M": 0.0, "GLACIAL_PIT_M": 0.0,
    },
}
PLAN = [("control", d) for d in (1.0, 2.0, 4.0, 6.0)] + [("K1-fill-all", 4.0), ("K2-no-small-relief", 4.0)]


def generate(seed: int, density: float, arm: str):
    saved = {k: getattr(synthetic_relief, k) for k in KNOCKOUTS[arm]}
    try:
        for k, v in KNOCKOUTS[arm].items():
            setattr(synthetic_relief, k, v)
        return world_mod.generate_world(seed, cratons_first=True, synthetic_relief=True, node_density=density)
    finally:
        for k, v in saved.items():
            setattr(synthetic_relief, k, v)


def measure(world) -> dict:
    points, plates = gather_node_positions(world.plates)
    z = collect_all_elevation(plates) - world.sea_level_m
    channel = collect_all_channel_depth(plates)
    nbr = hydrology._build_neighbor_graph(points, world=world)
    areas = collect_all_accounting_areas_m2(plates, line_spacing_rad(world.node_density)) / 1e6
    ocean = hydrology.connected_ocean_mask(points, z, 0.0, nbr, areas_m2=areas * 1e6)
    n = len(z)
    ea = np.repeat(np.arange(n), nbr.shape[1])
    eb = nbr.ravel()
    key = np.unique(np.minimum(ea, eb).astype(np.int64) * n + np.maximum(ea, eb))
    a, b = key // n, key % n
    level = coarse_outlet_levels(n, a, b, np.maximum(z[a], z[b]), ocean)
    pond = ~ocean & (level > z + PONDED_DEPTH_M)
    land = ~ocean
    land_km2 = float(areas[land].sum())
    target = hydrology_routing._downhill_flow_target(z, ocean, nbr, channel)
    minima = int(np.sum((target < 0) & land))

    lab = graph_components(pond, a, b, n)
    comps, inv = np.unique(lab[pond], return_inverse=True)
    c_area = np.bincount(inv, weights=areas[pond])
    c_nodes = np.bincount(inv)
    c_spill = np.full(len(comps), -np.inf)
    np.maximum.at(c_spill, inv, level[pond])
    small = (c_area < SMALL_KM2) & (c_spill < HIGH_SPILL_M)
    high = c_spill >= HIGH_SPILL_M
    pond_km2 = float(areas[pond].sum())

    def share(mask):
        return float(c_area[mask].sum() / pond_km2) if pond_km2 > 0 else 0.0

    return {
        "nodes": int(n),
        "land_km2": land_km2,
        "median_node_km2": float(np.median(areas)),
        "ponded_share": pond_km2 / land_km2,
        "ponded_km2": pond_km2,
        "land_minima": minima,
        "minima_per_Mkm2": minima / (land_km2 / 1e6),
        "basins": int(len(comps)),
        "basins_per_Mkm2": len(comps) / (land_km2 / 1e6),
        "share_small": share(small),
        "share_high": share(high),
        "share_large_low": share(~small & ~high),
        "basin_median_nodes": float(np.median(c_nodes)) if len(comps) else 0.0,
        "basin_median_km2": float(np.median(c_area)) if len(comps) else 0.0,
        "share_basins_1_2_nodes": float(np.mean(c_nodes <= 2)) if len(comps) else 0.0,
        "elevation_sha256": hashlib.sha256(np.ascontiguousarray(z).tobytes()).hexdigest()[:16],
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--determinism-seed", type=int, default=SEEDS[4])
    args = ap.parse_args()
    done = set()
    if args.out.exists():
        for line in args.out.read_text().splitlines():
            r = json.loads(line)
            done.add((r["arm"], r["density"], r["seed"]))
    with args.out.open("a") as f:
        for arm, density in PLAN:
            for seed in SEEDS:
                if (arm, density, seed) in done:
                    continue
                t = time.time()
                world = generate(seed, density, arm)
                row = {"arm": arm, "density": density, "seed": seed, **measure(world), "seconds": round(time.time() - t, 1)}
                f.write(json.dumps(row) + "\n")
                f.flush()
                print(json.dumps({k: row[k] for k in ("arm", "density", "seed", "ponded_share", "minima_per_Mkm2", "seconds")}), flush=True)
                del world
                gc.collect()
        if ("determinism", 1.0, args.determinism_seed) not in done:
            again = measure(generate(args.determinism_seed, 1.0, "control"))
            f.write(json.dumps({"arm": "determinism", "density": 1.0, "seed": args.determinism_seed, **again}) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
