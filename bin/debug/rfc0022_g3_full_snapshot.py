#!/usr/bin/env python3
"""Compare full climate-field construction with current compute_climate.

Usage: backend/.venv/bin/python bin/debug/rfc0022_g3_full_snapshot.py --params candidate.json --out timing.json
       backend/.venv/bin/python bin/debug/rfc0022_g3_full_snapshot.py --phase heldout --seeds 1,2,3,4,5 --params frozen.json --out timing.json
This static probe includes fresh terrain sampling on every call. Sphere geometry and sparse
remap weights are reused. The candidate calls an experimental ClimateFields adapter.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from experiment_threads import EXPERIMENT_WORKERS
import json
import os
from pathlib import Path
import statistics
import time

import numpy as np

from rfc0022_g3_worlds import KNOWN_TUNING_SEEDS, WorldExperiment, _base_params, climate, world_module


def benchmark(call, shape):
    call()
    samples = []
    for _ in range(5):
        start = time.perf_counter()
        fields = call()
        elapsed = time.perf_counter() - start
        if fields.precipitation_mm.shape != shape or not np.isfinite(fields.precipitation_mm).all():
            raise RuntimeError("invalid climate output")
        samples.append(elapsed)
    return {"samples_s": samples, "median_s": statistics.median(samples), "max_s": max(samples)}


def measure(seed, params, pool):
    world = world_module.generate_world(seed, node_density=1.0, climate_density=1.0, fluid_density=0.5)
    world.wind_model = "diagnostic"
    world.climate_density = 4.0
    exp = WorldExperiment(world, 4, params=params)
    tilt = np.radians(world.axial_tilt_deg)
    solstices = (-tilt, tilt)
    preceding_rain = exp.run(solstices, pool, capture=True)[2]

    def candidate():
        exp.refresh_surface()
        exp.configure(params)
        if params["vegetation"]:
            exp.set_lagged_recycling(preceding_rain)
        return exp.run(solstices, pool, full_fields=True)

    return {"seed": seed, "density": 4, "legacy_compute_climate": benchmark(
        lambda: climate.compute_climate(world, *exp.shape), exp.shape),
        "candidate_full_climate_fields": benchmark(candidate, exp.shape)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phase", choices=("tuning", "heldout"), default="tuning")
    parser.add_argument("--seeds", help="comma-separated seed list (required for heldout)")
    parser.add_argument("--params", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    params = _base_params() | json.loads(args.params.read_text())
    seeds = ([int(value) for value in args.seeds.split(",") if value]
             if args.seeds else sorted(KNOWN_TUNING_SEEDS))
    if len(set(seeds)) != len(seeds) or (args.phase == "heldout" and (len(seeds) < 5 or not args.seeds)):
        parser.error("heldout timing needs at least five unique explicit seeds")
    if args.phase == "heldout" and KNOWN_TUNING_SEEDS.intersection(seeds):
        parser.error("heldout timing cannot reuse known tuning seeds")
    load_before = os.getloadavg()
    with ThreadPoolExecutor(max_workers=EXPERIMENT_WORKERS) as pool:
        records = [measure(seed, params, pool) for seed in seeds]
    output = {"phase": args.phase, "seeds": seeds, "parameters": params, "worlds": records,
              "warmups": 1, "load_before": load_before, "load_after": os.getloadavg()}
    args.out.write_text(json.dumps(output, indent=2, allow_nan=False) + "\n")


if __name__ == "__main__":
    main()
