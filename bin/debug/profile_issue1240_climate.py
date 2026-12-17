#!/usr/bin/env python3
"""Profile repeated climate updates on a fixed saved world for issue #1240.

Run from the repository root after ``./bin/setup.sh``:

    PYTHONPATH=backend backend/.venv/bin/python bin/debug/profile_issue1240_climate.py \
        <earth-etopo2022.bloom> --runs 4 --out <captures>/climate.json

The first call includes cold geometry/cache construction; later calls measure warm
updates in the same process. Timings for nested stages are inclusive and can overlap.
This diagnostic does not step or mutate the saved world.
"""

from __future__ import annotations

import argparse
import json
import resource
import time
from collections import defaultdict
from pathlib import Path

import numpy as np

from app import persistence
from app.hydroclimate import climate, climate_moisture, climate_wind, lfpm
from app.hydroclimate import coupled_climate
from app.hydroclimate import biomes
from rfc0022_climate_metrics import distance_to_mask


def _time_calls(timings: dict, obj, attribute: str, label: str) -> None:
    original = getattr(obj, attribute)

    def wrapped(*args, **kwargs):
        start = time.perf_counter()
        try:
            return original(*args, **kwargs)
        finally:
            row = timings[label]
            row["calls"] += 1
            row["seconds"] += time.perf_counter() - start

    setattr(obj, attribute, wrapped)


def _solver_row(solution) -> dict:
    water = solution.water
    if solution.layer_states is None:
        vapor = water.vapor_kg_m2
        cloud = water.cloud_kg_m2
    else:
        vapor = np.concatenate([state[0] for state in solution.layer_states])
        cloud = np.concatenate([state[1] for state in solution.layer_states])
    # In the profiled two-layer branch, Rust returns the final scaled humidity
    # residual in the same slot that holds the linear residual on main (#1240).
    humidity = getattr(solution, "layer_states", None) is not None or bool(
        getattr(solution, "closure_iterations", 0)
    )
    iteration_key = "closure_iterations" if humidity else "active_set_iterations"
    residual_key = "scaled_nonlinear_residual" if humidity else "relative_linear_residual"
    return {
        "tier": solution.solver_tier,
        "cells": int(water.vapor_kg_m2.size),
        iteration_key: int(solution.closure_iterations if humidity else water.iterations),
        "krylov_steps": int(solution.krylov_steps),
        "relaxation_sweeps": int(solution.relaxation_sweeps),
        "seed_failures": int(solution.seed_failures),
        "strict_retry": bool(solution.strict_retry),
        residual_key: solution.relative_linear_residual,
        "water_ledger_residual": float(water.relative_ledger_residual),
        "minimum_vapor_kg_m2": float(np.min(vapor)),
        "minimum_cloud_kg_m2": float(np.min(cloud)),
        "warm_start_accepted": bool(solution.warm_start_accepted),
        "warm_start_rejected": bool(solution.warm_start_rejected),
        "coarse_start_used": bool(solution.coarse_start_used),
        "preconditioner_seconds": float(solution.preconditioner_seconds),
    }


def _climate_metrics(world, fields) -> dict:
    area = np.broadcast_to(np.cos(np.radians(fields.lat_deg))[:, None], fields.precipitation_mm.shape)
    ocean = fields.is_ocean
    land = ~ocean
    ocean_distance_km = distance_to_mask(fields.world_xyz, ocean)
    coastal = land & (ocean_distance_km < 500.0)
    inland = land & (ocean_distance_km > 1500.0)

    def mean(mask):
        return float(np.average(fields.precipitation_mm[mask], weights=area[mask])) if mask.any() else None

    koppen = biomes.classify_koppen(
        fields.land_temperature_c,
        fields.precipitation_mm,
        np.broadcast_to(fields.lat_deg[:, None], fields.precipitation_mm.shape),
        biomes.grid_continentality(ocean),
        axial_tilt_deg=world.axial_tilt_deg,
    )
    return {
        "rainfall_mean_mm_yr": {
            "ocean": mean(ocean),
            "coastal_land_under_500km": mean(coastal),
            "inland_over_1500km": mean(inland),
        },
        "koppen_land_counts": np.bincount(koppen[land], minlength=len(biomes.KOPPEN_CODES)).tolist(),
        "koppen_land_cells": int(land.sum()),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("save", type=Path)
    parser.add_argument("--runs", type=int, default=4, help="total calls, including the cold first call")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--warm-start", action=argparse.BooleanOptionalAction, default=False)
    parser.add_argument("--paired-preconditioner", action="store_true")
    parser.add_argument("--coarse-start", action="store_true")
    parser.add_argument("--field-out", type=Path)
    parser.add_argument("--reference-fields", type=Path)
    parser.add_argument("--carry-cache", action="store_true",
                        help="carry solved climate history into the next fixed-world call")
    args = parser.parse_args()
    if args.runs < 2:
        parser.error("--runs must include at least one cold call and one warm call")

    world = persistence.load_world_bytes(args.save.read_bytes())
    shape = climate.grid_dimensions(world.climate_density)
    stages: dict = defaultdict(lambda: {"calls": 0, "seconds": 0.0})
    hooks = [
        (climate, "_build_grid", "interface_grid_build"),
        (climate, "_sample_elevation_and_crust", "interface_surface_remap"),
        (coupled_climate, "_sample_wind_surface", "wind_surface_remap"),
        (climate_wind, "compute_seasonal_winds", "seasonal_wind_solve"),
        (coupled_climate.SeasonalSurface, "__init__", "layered_surface_and_exchange_setup"),
        (coupled_climate.SeasonalSurface, "solve_moisture", "moisture_closure_and_interface_remap"),
        (climate_moisture, "_solve_season", "per_season_transport_setup_and_solve"),
        (lfpm, "solve_lfpm_rates", "native_lfpm_solve"),
        (lfpm, "solve_lfpm_humidity_rates", "humidity_lfpm_python_setup"),
        (lfpm, "solve_lfpm_rs", "native_lfpm_kernel"),
        (climate_moisture, "_solve_layered_season", "layered_exchange_setup_and_closure"),
        (climate_moisture, "_project_column_winds", "layered_column_wind_projection"),
        (climate_moisture, "_vertical_exchange_rates", "vertical_exchange_rates"),
    ]
    for obj, attribute, label in hooks:
        if not hasattr(obj, attribute):
            continue
        _time_calls(stages, obj, attribute, label)

    rows = []
    for index in range(args.runs):
        stages.clear()
        solved = []
        cpu_start = time.process_time()
        wall_start = time.perf_counter()
        fields = climate.compute_climate(
            world, *shape, on_moisture_solved=lambda surface, result: solved.append((surface, result)),
            moisture_warm_start=args.warm_start,
            moisture_paired_preconditioner=args.paired_preconditioner,
            moisture_coarse_start=args.coarse_start,
        )
        wall = time.perf_counter() - wall_start
        cpu = time.process_time() - cpu_start
        row = {
            "run": index + 1,
            "cache_state": "cold" if index == 0 else "warm",
            "wall_seconds": wall,
            "process_cpu_seconds": cpu,
            "interface_shape": list(fields.precipitation_mm.shape),
            "interface_cells": int(fields.precipitation_mm.size),
            "wind_nside": int(solved[0][0].geometry.fine.nside),
            "moisture_nside": int(solved[0][0].geometry.coarse.nside),
            "moisture_cells_per_layer": int(solved[0][0].geometry.coarse.npix),
            "seasons": [_solver_row(season) for season in solved[0][1].seasons],
            "stages": {key: value.copy() for key, value in stages.items()},
        }
        if index == args.runs - 1:
            metrics = _climate_metrics(world, fields)
            row["climate_metrics"] = metrics
            if args.field_out is not None:
                args.field_out.parent.mkdir(parents=True, exist_ok=True)
                koppen = biomes.classify_koppen(
                    fields.land_temperature_c, fields.precipitation_mm,
                    np.broadcast_to(fields.lat_deg[:, None], fields.precipitation_mm.shape),
                    biomes.grid_continentality(fields.is_ocean),
                    axial_tilt_deg=world.axial_tilt_deg,
                )
                np.savez_compressed(args.field_out, rain=fields.precipitation_mm, ocean=fields.is_ocean,
                                    koppen=koppen,
                                    rainfall=np.asarray(list(metrics["rainfall_mean_mm_yr"].values()), dtype=float))
            if args.reference_fields is not None:
                with np.load(args.reference_fields) as reference:
                    if reference["rain"].shape != fields.precipitation_mm.shape:
                        raise ValueError("reference climate grid does not match this save")
                    same_land = ~fields.is_ocean & ~reference["ocean"]
                    row["climate_differences"] = {
                        "rainfall_max_abs_mm_yr": float(np.max(np.abs(fields.precipitation_mm - reference["rain"]))),
                        "koppen_changed_land_cells": int(np.count_nonzero(
                            same_land
                            & (biomes.classify_koppen(
                                fields.land_temperature_c, fields.precipitation_mm,
                                np.broadcast_to(fields.lat_deg[:, None], fields.precipitation_mm.shape),
                                biomes.grid_continentality(fields.is_ocean),
                                axial_tilt_deg=world.axial_tilt_deg,
                            ) != reference["koppen"])
                        )),
                        "koppen_land_cells_compared": int(same_land.sum()),
                        "rainfall_regional_shifts_mm_yr": {
                            key: None if row["climate_metrics"]["rainfall_mean_mm_yr"][key] is None else
                            row["climate_metrics"]["rainfall_mean_mm_yr"][key] - float(reference["rainfall"][i])
                            for i, key in enumerate(("ocean", "coastal_land_under_500km", "inland_over_1500km"))
                        } if "rainfall" in reference else None,
                    }
        rows.append(row)
        if args.carry_cache:
            # Reuse the just-solved humidity as the next call's initial state while
            # holding the saved world and its lagged rainfall forcing fixed.
            world.climate_cache = fields
        print(json.dumps({"event": "run_complete", **row}), flush=True)

    result = {
        "commit": __import__("subprocess").check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
        "save_sha256": __import__("hashlib").sha256(args.save.read_bytes()).hexdigest(),
        "climate_density": float(world.climate_density),
        "interface_shape": list(shape),
        "process_peak_rss_bytes": int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss),
        "solver_options": {
            "warm_start": args.warm_start,
            "paired_preconditioner": args.paired_preconditioner,
            "coarse_start": args.coarse_start,
            "carry_cache": args.carry_cache,
        },
        "runs": rows,
        "note": "Stage timings are inclusive; seasonal solves may run concurrently. Process RSS includes imports and the loaded world.",
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
