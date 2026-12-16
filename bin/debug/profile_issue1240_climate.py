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

from app import persistence
from app.hydroclimate import climate, climate_moisture, climate_wind, lfpm
from app.hydroclimate import coupled_climate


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
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("save", type=Path)
    parser.add_argument("--runs", type=int, default=4, help="total calls, including the cold first call")
    parser.add_argument("--out", type=Path, required=True)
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
        rows.append(row)
        print(json.dumps({"event": "run_complete", **row}), flush=True)

    result = {
        "commit": __import__("subprocess").check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
        "save_sha256": __import__("hashlib").sha256(args.save.read_bytes()).hexdigest(),
        "climate_density": float(world.climate_density),
        "interface_shape": list(shape),
        "process_peak_rss_bytes": int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss),
        "runs": rows,
        "note": "Stage timings are inclusive; seasonal solves may run concurrently. Process RSS includes imports and the loaded world.",
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
