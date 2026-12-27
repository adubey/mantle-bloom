#!/usr/bin/env python3
"""Coupled evidence for the tidal-mixing operator in real climate solves (#1288).

- Production climate at several tidal indices: SST change over ocean, currents unchanged.
- The same captured ocean inputs spun for 180/360/720 days: the response persists and grows
  with mixing.
- Cold-star worlds (solar 0.5 and 0.7): tides never warm the ocean by more than 0.05 K.

Exit status is 1 if any check fails.
"""
from __future__ import annotations

import argparse
import dataclasses
import sys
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


def _solve(world, climate_density: float, index: float):
    world.moon_count, world.moon_size_earth_moons, world.moon_distance_km = MOONS[index]
    assert planet.tidal_index(world) == index
    world.climate_cache = None
    return climate.compute_climate(world, *grid_dimensions(climate_density), skip_moisture=True)


def _ocean_mean(fields, values) -> float:
    weights = np.cos(np.radians(fields.lat_deg))[:, None] * fields.is_ocean
    return float((values * weights).sum() / weights.sum())


def production_arms(seed: int, climate_density: float, solar: float) -> dict:
    world = _make_world(seed, climate_density, solar_multiplier=solar)
    base = _solve(world, climate_density, 1.0)
    rows, checks = {}, {}
    for index in MOONS:
        fields = _solve(world, climate_density, index)
        change = _ocean_mean(fields, fields.ocean_temperature_c - base.ocean_temperature_c)
        rows[f"T={index:g}"] = {"ocean_sst_change_k": change}
        same = np.array_equal(fields.current_u, base.current_u) and np.array_equal(fields.current_v, base.current_v)
        checks[f"T={index:g}_currents_unchanged"] = bool(same)
        checks[f"T={index:g}_finite"] = bool(np.all(np.isfinite(fields.ocean_temperature_c)))
        checks[f"T={index:g}_no_warming"] = change <= 0.05
        if index <= 1.0:
            checks[f"T={index:g}_identical_sst"] = bool(np.array_equal(
                fields.ocean_temperature_c, base.ocean_temperature_c))
    return {"seed": seed, "solar_multiplier": solar, "rows": rows, "checks": checks}


def duration_sweep(seed: int, climate_density: float) -> dict:
    world = _make_world(seed, climate_density)
    captured = {}
    original = ocean.solve_ocean_spinup

    def spy(mesh, wind_e, wind_n, sst_eq, **kwargs):
        captured.update(mesh=mesh, wind=(wind_e, wind_n), sst_eq=sst_eq, kwargs=kwargs)
        return original(mesh, wind_e, wind_n, sst_eq, **kwargs)

    ocean.solve_ocean_spinup = spy
    try:
        _solve(world, climate_density, 1.0)
    finally:
        ocean.solve_ocean_spinup = original
    mesh = captured["mesh"]
    table, checks = {}, {}
    for days in (180.0, 360.0, 720.0):
        row = []
        for index in (1.0, 2.0, 8.0, 32.0, 256.0):
            kappa = planet.TIDAL_MIXING_REFERENCE_DIFFUSIVITY_M2_S * planet.tidal_mixing_factor(index)
            kwargs = {**captured["kwargs"], "days": days,
                      "params": dataclasses.replace(ocean.CLIMATE_OCEAN_PARAMS, tidal_diffusivity_m2_s=kappa)}
            state = original(mesh, *captured["wind"], captured["sst_eq"], **kwargs)
            row.append(float(np.average(state.sst_c, weights=mesh.area_m2)))
        cooling = [row[0] - value for value in row]
        table[f"{days:g}d"] = dict(zip(("T=1", "T=2", "T=8", "T=32", "T=256"), cooling))
        checks[f"{days:g}d_monotonic_in_T"] = bool(np.all(np.diff(cooling) > 0.0))
    strongest = [table[f"{d:g}d"]["T=256"] for d in (180.0, 360.0, 720.0)]
    checks["response_does_not_fade"] = strongest[2] >= strongest[0] and strongest[0] > 0.05
    checks["response_within_band"] = max(strongest) < 5.0
    return {"seed": seed, "wet_mean_cooling_k": table, "checks": checks}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--seed", type=int, default=11)
    parser.add_argument("--climate-density", type=float, default=0.5)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()
    report = {
        "issue": 1288,
        "commit": commit(),
        "production": [production_arms(args.seed, args.climate_density, solar) for solar in (1.0, 0.7, 0.5)],
        "durations": duration_sweep(args.seed, args.climate_density),
    }
    sections = [*report["production"], report["durations"]]
    report["pass"] = all(all(section["checks"].values()) for section in sections)
    if args.out is not None:
        write_report(args.out, report)
    print({"pass": report["pass"], "failed": [k for s in sections for k, ok in s["checks"].items() if not ok]})
    return 0 if report["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
