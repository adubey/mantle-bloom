#!/usr/bin/env python3
"""Verify production HEALPix rainfall on a registered RFC 0022 tuning world.

Usage: backend/.venv/bin/python bin/debug/rfc0022_phase2_moisture.py --out analysis/issue1111/phase2.json

Check density 1 and 4 rainfall against WorldExperiment.run(full_fields=True).
At density 4, alternate warm repetitions of Phase 2 and the G3 full snapshot
on the same host. Only the G3 snapshot includes fresh surface and wind work.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
from experiment_threads import EXPERIMENT_WORKERS
from functools import partial
import json
import os
from pathlib import Path
import platform
import statistics
import time

import numpy as np

from rfc0022_g3_worlds import KNOWN_TUNING_SEEDS, ROOT, WorldExperiment, _base_params, world_module
from rfc0022_runtime import water_budget

from app.hydroclimate.climate_moisture import MoistureSurface, compute_seasonal_moisture
from app.hydroclimate.climate_wind import SeasonalWindSnapshot, solstice_declinations, wind_geometry_for_density


def _summary(samples):
    return {"median_s": statistics.median(samples), "min_s": min(samples), "max_s": max(samples), "samples_s": samples}


def _paired_timing(production, snapshot):
    timings = {"production_moisture": [], "g3_full_snapshot": []}
    arms = [("production_moisture", production), ("g3_full_snapshot", snapshot)]
    for repeat in range(5):
        for name, run in (arms if repeat % 2 == 0 else reversed(arms)):
            start = time.perf_counter()
            run()
            timings[name].append(time.perf_counter() - start)
    return {name: _summary(samples) for name, samples in timings.items()}


def _verify(experiment, density, pool):
    world = experiment.world
    params = experiment.params
    declinations = solstice_declinations(world.axial_tilt_deg)
    _, _, preceding_rain, reference_winds, _ = experiment.run(declinations, pool, capture=True)

    def snapshot():
        experiment.refresh_surface()
        experiment.configure(params)
        experiment.set_lagged_recycling(preceding_rain)
        return experiment.run(declinations, pool, full_fields=True)

    fields = snapshot()
    geometry = wind_geometry_for_density(density)
    # Replay the reference forcing to compare moisture kernels independently of #1119.
    winds = tuple(
        SeasonalWindSnapshot(dec, *wind) for dec, wind in zip(declinations, reference_winds, strict=True)
    )
    surface = MoistureSurface(
        experiment.terrain, experiment.coarse_ocean,
        experiment._project_sst(fields.ocean_temperature_c), experiment.land_temperature,
        experiment.land_water_fraction, experiment.recycling,
    )
    production = partial(compute_seasonal_moisture, winds, geometry, surface)
    result = production()
    expected = fields.precipitation_mm
    np.testing.assert_allclose(result.precipitation_mm, expected, rtol=1e-12, atol=1e-9)
    delta = abs(result.precipitation_mm - expected)
    report = {
        "density": density, "max_difference_mm_yr": float(delta.max()),
        "max_difference_relative_to_peak": float(delta.max() / expected.max()),
        "max_parent_transfer_residual": result.max_parent_transfer_residual,
        "global_prolongation_residual": abs(float(result.fine_rain_kg_m2_s.mean()) /
                                            np.mean([a.water.effective_precipitation_kg_m2_s.mean()
                                                     for a in result.seasons]) - 1.0),
        "interface_residual": result.interface_residual,
        "seasons": [water_budget(season) for season in result.seasons],
    }
    for residual in ("max_parent_transfer_residual", "global_prolongation_residual", "interface_residual"):
        assert report[residual] < 1e-12, (density, residual, report[residual])
    for season in report["seasons"]:
        limit = 1e-8 if season["tier"] == "S3" else 1e-12
        assert max(season["ledger"], season["independent_ledger"], season["linear_residual"]) < limit, season
        assert min(season["min_vapor_kg_m2"], season["min_cloud_kg_m2"]) >= 0, season
    if density == 4:
        report["timing"] = _paired_timing(production, snapshot)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, choices=sorted(KNOWN_TUNING_SEEDS), default=910211954)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    params_path = ROOT / "analysis/issue1093/g3b-params.json"
    params = _base_params() | json.loads(params_path.read_text())
    world = world_module.generate_world(args.seed, node_density=1.0, climate_density=1.0, fluid_density=0.5)
    world.wind_model = "diagnostic"
    report = {"seed": args.seed, "platform": platform.platform(), "logical_cpus": os.cpu_count(),
              "load_before": os.getloadavg(), "cases": []}
    with ThreadPoolExecutor(max_workers=EXPERIMENT_WORKERS) as pool:
        for density in (1, 4):
            world.climate_density = float(density)
            report["cases"].append(_verify(WorldExperiment(world, density, params=params), density, pool))
    report["load_after"] = os.getloadavg()
    args.out.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
    print(json.dumps(report["cases"], indent=2))


if __name__ == "__main__":
    main()
