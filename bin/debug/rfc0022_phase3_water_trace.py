#!/usr/bin/env python3
"""Compare the first production and prototype hydrology step on the same G4 start.

Usage: backend/.venv/bin/python bin/debug/rfc0022_phase3_water_trace.py SAVE --out JSON
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from experiment_threads import EXPERIMENT_WORKERS
import functools
import hashlib
import inspect
import json
from pathlib import Path
import sys
from unittest.mock import patch

import numpy as np

from rfc0022_g4_coupled import ROOT, CandidateClimate


class WaterTrace:
    """Keep the first arm's arrays in memory and report numbered calls that differ."""

    def __init__(self):
        self.baseline = defaultdict(list)
        self.comparisons = defaultdict(list)
        self.compare = False

    def observe(self, name, **arrays):
        if not self.compare:
            if len(self.baseline[name]) < 48:
                self.baseline[name].append({key: np.array(value, copy=True) for key, value in arrays.items()})
            return
        comparisons = self.comparisons[name]
        index = len(comparisons)
        if index >= len(self.baseline[name]):
            return
        comparisons.append({
            key: delta(self.baseline[name][index][key], value) for key, value in arrays.items()
        })

    def capture(self, module, name, inputs=(), outputs=()):
        original = getattr(module, name)
        signature = inspect.signature(original)

        @functools.wraps(original)
        def measure(*args, **kwargs):
            if inputs:
                values = signature.bind(*args, **kwargs).arguments
                self.observe(name + " inputs", **{key: values[key] for key in inputs})
            result = original(*args, **kwargs)
            if outputs:
                self.observe(name + " outputs", **dict(zip(outputs, result)))
            return result

        return patch.object(module, name, measure)


def delta(reference, value):
    actual = np.asarray(value)
    if reference.shape != actual.shape:
        return {"shapes": [reference.shape, actual.shape]}
    if reference.dtype.kind in "biu" and actual.dtype.kind in "biu":
        return {"different": int(np.count_nonzero(reference != actual))}
    difference = np.abs(actual - reference)
    return float(difference.max(initial=0.0))


def run_arm(data, use_candidate, trace, params):
    from contextlib import ExitStack

    from app import persistence, world
    from app.hydroclimate import climate, hydrology, ice_sheet

    with ExitStack() as contexts:
        pool = contexts.enter_context(ThreadPoolExecutor(max_workers=EXPERIMENT_WORKERS))
        if use_candidate:
            contexts.enter_context(patch.object(climate, "compute_climate", CandidateClimate(climate.compute_climate, params, pool)))
        state = persistence.load_world_bytes(data)
        stages = (
            (hydrology, "compute_hydrology", ("precipitation_at_nodes", "temperature_at_nodes"), ()),
            (hydrology, "glacier_rain_partition_mm", (), ("wet", "ice_snow", "ice_rain", "bare_snow", "bare_rain")),
            (hydrology, "_march_glacier", ("elevation", "is_ocean", "prev_glacier_depth", "dry_precip_mm", "dry_snow_mm",
                                          "bed_frozen_snow_mm", "temperature_at_nodes"), ("depth", "melt")),
            (ice_sheet, "step_ice", ("elevation", "sea_level_m", "prev_depth", "is_ocean", "years"), ("depth", "melt")),
            (hydrology, "_march_sea_level", (), ("sea_level", "ocean_mask")),
        )
        for module, name, inputs, outputs in stages:
            contexts.enter_context(trace.capture(module, name, inputs, outputs))
        world.step_world(state, 500_000)
        hydro = state.hydrology_cache
        trace.observe("closing water", lake=hydro.lake_depth, lake_ice=hydro.lake_ice_m, glacier=hydro.glacier_depth)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("save", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    sys.path.insert(0, str(ROOT / "backend"))
    data = args.save.read_bytes()
    params = json.loads((ROOT / "analysis/issue1093/g3b-params.json").read_text())
    trace = WaterTrace()
    run_arm(data, False, trace, params)
    trace.compare = True
    run_arm(data, True, trace, params)
    result = {
        "save_sha256": hashlib.sha256(data).hexdigest(),
        "production_call_counts": {key: len(value) for key, value in trace.baseline.items()},
        "candidate_differences_from_production": trace.comparisons,
    }
    args.out.write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
