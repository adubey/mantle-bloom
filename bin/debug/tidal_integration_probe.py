#!/usr/bin/env python3
"""Coupled evidence for the tidal-mixing operator in real climate solves (#1288).

- Production climate at several tidal indices: SST change over ocean, currents unchanged.
- The same captured ocean inputs spun for 180/360/720 days: the response persists and grows
  with mixing.
- Cold-star (solar 0.5, 0.7) and glacial-maximum worlds: tides never warm the ocean by more than
  0.05 K over all ocean.
- Moon-only timing of the whole climate solve: T=32 and T=256 within 1.15x of T=1.

Exit status is 1 if any check fails.
"""
from __future__ import annotations

import argparse
import dataclasses
import statistics
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from planet_gate_lib import commit, write_report  # noqa: E402
from app import planet  # noqa: E402
from app.hydroclimate import climate, ocean  # noqa: E402
from app.hydroclimate.climate_grid import grid_dimensions  # noqa: E402
from planet_parameters_probe import _make_world  # noqa: E402

MOONS = {  # tidal index -> (moon_count, size, distance_km)
    0.0: (0, 1.0, 384_400.0), 1.0: (1, 1.0, 384_400.0), 2.0: (2, 1.0, 384_400.0),
    8.0: (1, 1.0, 192_200.0), 32.0: (4, 2.0, 384_400.0), 256.0: (4, 2.0, 192_200.0),
}


def _solve(world, climate_density: float, index: float, moisture: bool = True):
    world.moon_count, world.moon_size_earth_moons, world.moon_distance_km = MOONS[index]
    assert planet.tidal_index(world) == index
    world.climate_cache = None
    return climate.compute_climate(world, *grid_dimensions(climate_density), skip_moisture=not moisture)


def _ocean_mean(fields, values) -> float:
    weights = np.cos(np.radians(fields.lat_deg))[:, None] * fields.is_ocean
    return float((values * weights).sum() / weights.sum())


GLACIAL = {"ice_age_period_years": 100_000.0}  # half a period elapsed is the glacial maximum


def production_arms(seed: int, climate_density: float, name: str, solar: float, glacial: bool) -> dict:
    world = _make_world(seed, climate_density, solar_multiplier=solar)
    if glacial:
        world.ice_age_period_years = GLACIAL["ice_age_period_years"]
        world.elapsed_years = world.ice_age_period_years / 2
        assert climate.ice_age_cooling_c(world) > 0.0
    base = _solve(world, climate_density, 1.0)
    rows, checks = {}, {}
    for index in MOONS:
        fields = _solve(world, climate_density, index)
        change = _ocean_mean(fields, fields.ocean_temperature_c - base.ocean_temperature_c)
        label = f"T={index:g}"
        rows[label] = {
            "ocean_sst_change_k": change,
            "precipitation_mean_mm": float(np.mean(fields.precipitation_mm)),
            "biome_cells_changed": int(np.count_nonzero(fields.biome_ids != base.biome_ids)),
        }
        same = np.array_equal(fields.current_u, base.current_u) and np.array_equal(fields.current_v, base.current_v)
        checks[f"{label}_currents_unchanged"] = bool(same)
        checks[f"{label}_finite"] = all(bool(np.all(np.isfinite(values))) for values in (
            fields.ocean_temperature_c, fields.humidity_g_kg, fields.precipitation_mm))
        checks[f"{label}_nonnegative_moisture"] = bool(
            np.min(fields.humidity_g_kg) >= 0.0 and np.min(fields.precipitation_mm) >= 0.0)
        checks[f"{label}_no_warming"] = change <= 0.05
        if name == "earth_sun" and index >= 8.0:
            checks[f"{label}_cools_through_climate"] = change < -0.5
        if index <= 1.0:
            checks[f"{label}_identical_sst"] = bool(np.array_equal(
                fields.ocean_temperature_c, base.ocean_temperature_c))
    return {"seed": seed, "arm": name, "rows": rows, "checks": checks}


def duration_sweep(seed: int, climate_density: float) -> dict:
    world = _make_world(seed, climate_density)
    captured = {}
    original = ocean.solve_ocean_spinup

    def spy(mesh, wind_e, wind_n, sst_eq, **kwargs):
        captured.update(mesh=mesh, wind=(wind_e, wind_n), sst_eq=sst_eq, kwargs=kwargs)
        return original(mesh, wind_e, wind_n, sst_eq, **kwargs)

    ocean.solve_ocean_spinup = spy
    try:
        _solve(world, climate_density, 1.0, moisture=False)
    finally:
        ocean.solve_ocean_spinup = original
    mesh, sst_eq = captured["mesh"], captured["sst_eq"]
    area, eligible = mesh.area_m2, mesh.depth_m >= 2 * ocean.CLIMATE_OCEAN_PARAMS.mixed_layer_depth_m
    warm = eligible & (sst_eq > 15.0)
    near_threshold = float(area[(mesh.depth_m >= 90.0) & (mesh.depth_m < 150.0)].sum() / area.sum())
    table, checks = {}, {}
    for days in (180.0, 360.0, 720.0):
        states = {}
        for index in (1.0, 2.0, 8.0, 32.0, 256.0):
            kappa = planet.TIDAL_MIXING_REFERENCE_DIFFUSIVITY_M2_S * planet.tidal_mixing_factor(index)
            kwargs = {**captured["kwargs"], "days": days,
                      "params": dataclasses.replace(ocean.CLIMATE_OCEAN_PARAMS, tidal_diffusivity_m2_s=kappa)}
            states[index] = original(mesh, *captured["wind"], sst_eq, **kwargs).sst_c
        cooling = {f"T={t:g}": float(np.average((states[1.0] - sst)[warm], weights=area[warm]))
                   for t, sst in states.items()}
        absolute = float(np.average(np.abs(states[256.0] - states[1.0])[eligible], weights=area[eligible]))
        largest = float(np.max(np.abs(states[256.0] - states[1.0])[eligible]))
        table[f"{days:g}d"] = {"warm_eligible_cooling_k": cooling, "eligible_mean_abs_k_T256": absolute,
                               "eligible_max_abs_k_T256": largest}
        values = list(cooling.values())
        checks[f"{days:g}d_monotonic_in_T"] = bool(np.all(np.diff(values) > 0.0))
        checks[f"{days:g}d_T256_separates_from_T2"] = cooling["T=256"] - cooling["T=2"] > 0.2
        checks[f"{days:g}d_eligible_response_in_band"] = 0.05 < absolute < 5.0
        # Moving the shelf threshold over 90-150 m can change at most these cells' share.
        checks[f"{days:g}d_shelf_threshold_bound"] = near_threshold * largest <= 0.1
    retained = [table[f"{d:g}d"]["warm_eligible_cooling_k"]["T=256"] for d in (180.0, 720.0)]
    checks["response_does_not_fade"] = retained[1] >= 0.9 * retained[0]
    return {"seed": seed, "area_fraction_90_150m": near_threshold, "table": table, "checks": checks}


def moon_only_timing(seed: int, climate_density: float, repetitions: int = 5) -> dict:
    """Whole climate solve with only the moon controls changed (RFC 0025 §12, plan v2.1)."""
    world = _make_world(seed, climate_density)
    medians = {}
    for index in (1.0, 32.0, 256.0):
        samples = []
        for run in range(repetitions + 1):
            start = time.perf_counter()
            _solve(world, climate_density, index)
            if run:  # first run warms caches
                samples.append(time.perf_counter() - start)
        medians[f"T={index:g}"] = statistics.median(samples)
    ratios = {key: value / medians["T=1"] for key, value in medians.items()}
    return {"seed": seed, "climate_density": climate_density, "median_s": medians, "over_T1": ratios,
            "checks": {f"{key}_within_1_15x": ratio <= 1.15 for key, ratio in ratios.items()}}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--seed", type=int, default=11)
    parser.add_argument("--climate-density", type=float, default=0.5)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()
    report = {
        "issue": 1288,
        "commit": commit(),
        "production": [
            production_arms(args.seed, args.climate_density, name, solar, glacial)
            for name, solar, glacial in (("earth_sun", 1.0, False), ("solar_0.7", 0.7, False),
                                         ("solar_0.5", 0.5, False), ("glacial_maximum", 1.0, True))
        ],
        "durations": duration_sweep(args.seed, args.climate_density),
        "timing": [moon_only_timing(args.seed, density) for density in (1.0, 4.0)],
    }
    sections = [*report["production"], report["durations"], *report["timing"]]
    report["pass"] = all(all(section["checks"].values()) for section in sections)
    if args.out is not None:
        write_report(args.out, report)
    print({"pass": report["pass"], "failed": [k for s in sections for k, ok in s["checks"].items() if not ok]})
    return 0 if report["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
