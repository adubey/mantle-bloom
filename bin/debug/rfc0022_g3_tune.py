#!/usr/bin/env python3
"""Screen named RFC 0022 parameter overrides on the registered tuning worlds.

Usage: backend/.venv/bin/python bin/debug/rfc0022_g3_tune.py --candidates candidates.json --out tuning.json
The input maps names to parameter overrides. Each world and density reuses static geometry
across candidates. This command derives its seed list from the established tuning pool.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from experiment_threads import EXPERIMENT_WORKERS
import json
import os
from pathlib import Path

from rfc0022_g3_worlds import KNOWN_TUNING_SEEDS, WorldExperiment, _base_params, _checks, _run_case, world_module


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidates", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.timing_samples = 3
    args.maps_dir = None
    defaults = _base_params()
    overrides = json.loads(args.candidates.read_text())
    if not overrides or any(set(values) - set(defaults) for values in overrides.values()):
        parser.error("provide one or more candidates with known parameter keys")
    candidates = {name: {"parameters": defaults | values, "worlds": []} for name, values in overrides.items()}
    before = os.getloadavg()
    with ThreadPoolExecutor(max_workers=EXPERIMENT_WORKERS) as pool:
        for seed in sorted(KNOWN_TUNING_SEEDS):
            world = world_module.generate_world(seed, node_density=1.0, climate_density=1.0, fluid_density=0.5)
            for density in (1, 4):
                experiment = WorldExperiment(world, density, params=defaults)
                for name, candidate in candidates.items():
                    experiment.configure(candidate["parameters"])
                    result = _run_case(experiment, args, pool)
                    candidate["worlds"].append(result)
                    print(f"{seed} density {density} {name}", flush=True)
    for candidate in candidates.values():
        candidate["checks"] = _checks(candidate["worlds"])
    output = {"phase": "tuning", "timing_samples": args.timing_samples,
              "load_before": before, "load_after": os.getloadavg(), "candidates": candidates}
    args.out.write_text(json.dumps(output, indent=2, allow_nan=False) + "\n")


if __name__ == "__main__":
    main()
