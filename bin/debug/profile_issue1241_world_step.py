#!/usr/bin/env python3
"""Measure one climate-on/off world step from the same saved state for issue #1241.

Run from the repository root after ``./bin/setup.sh``:

    PYTHONPATH=backend backend/.venv/bin/python \
        bin/debug/profile_issue1241_world_step.py <save> --years 100000 --out <capture.json>

Each arm loads fresh bytes from the save. The climate-off arm mirrors the repository's
issue #1240 diagnostic and reports the climate-enabled step's incremental wall time.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import resource
import time
from pathlib import Path

from app import persistence, world as world_module


def _step(save_bytes: bytes, years: float, climate: bool, repeats: int, options: dict) -> dict:
    world = persistence.load_world_bytes(save_bytes)
    if not climate:
        world.simulate_climate_biomes = False
    from app.hydroclimate import climate as climate_module

    original_compute = climate_module.compute_climate
    climate_calls = {"count": 0, "seconds": 0.0}
    solver_rows = []

    def timed_compute(*args, **kwargs):
        original_observer = kwargs.get("on_moisture_solved")

        def capture_solver(surface, result):
            if original_observer is not None:
                original_observer(surface, result)
            solver_rows.extend({
                "krylov_steps": season.krylov_steps,
                "relaxation_sweeps": season.relaxation_sweeps,
                "closure_iterations": season.closure_iterations,
                "scaled_nonlinear_residual": season.relative_linear_residual,
                "water_ledger_residual": season.water.relative_ledger_residual,
                "minimum_vapor_kg_m2": min(
                    float(values.min()) for values in
                    ([season.water.vapor_kg_m2] if season.layer_states is None
                     else [layer[0] for layer in season.layer_states])
                ),
                "minimum_cloud_kg_m2": min(
                    float(values.min()) for values in
                    ([season.water.cloud_kg_m2] if season.layer_states is None
                     else [layer[1] for layer in season.layer_states])
                ),
                "seed_failures": season.seed_failures,
                "strict_retry": season.strict_retry,
                "warm_start_accepted": season.warm_start_accepted,
                "warm_start_rejected": season.warm_start_rejected,
                "coarse_start_used": season.coarse_start_used,
                "preconditioner_seconds": season.preconditioner_seconds,
            } for season in result.seasons)

        kwargs.update({
            "moisture_warm_start": options["warm_start"],
            "moisture_paired_preconditioner": options["paired_preconditioner"],
            "moisture_coarse_start": options["coarse_start"],
            "on_moisture_solved": capture_solver,
        })
        started = time.perf_counter()
        try:
            return original_compute(*args, **kwargs)
        finally:
            climate_calls["count"] += 1
            climate_calls["seconds"] += time.perf_counter() - started

    climate_module.compute_climate = timed_compute
    before_years = world.elapsed_years
    before_steps = world.steps_taken
    started = time.perf_counter()
    progress_events = 0
    per_step_wall = []
    try:
        for _ in range(repeats):
            step_start = time.perf_counter()
            for event in world_module.step_world_progress(world, years):
                if event[0] == "progress":
                    progress_events += 1
            per_step_wall.append(time.perf_counter() - step_start)
    finally:
        climate_module.compute_climate = original_compute
    return {
        "climate": climate,
        "step_years": years,
        "wall_seconds": time.perf_counter() - started,
        "per_step_wall_seconds": per_step_wall,
        "elapsed_years_before": before_years,
        "elapsed_years_after": world.elapsed_years,
        "steps_before": before_steps,
        "steps_after": world.steps_taken,
        "progress_events": progress_events,
        "climate_compute_calls": climate_calls["count"],
        "climate_compute_seconds": climate_calls["seconds"],
        "solver_rows": solver_rows,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("save", type=Path)
    parser.add_argument("--years", type=float, default=100_000.0)
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--warm-start", action=argparse.BooleanOptionalAction, default=False)
    parser.add_argument("--paired-preconditioner", action="store_true")
    parser.add_argument("--coarse-start", action="store_true")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("--repeats must be positive")
    save_bytes = args.save.read_bytes()
    options = {
        "warm_start": args.warm_start,
        "paired_preconditioner": args.paired_preconditioner,
        "coarse_start": args.coarse_start,
    }
    rows = [_step(save_bytes, args.years, climate=True, repeats=args.repeats, options=options),
            _step(save_bytes, args.years, climate=False, repeats=args.repeats, options=options)]
    result = {
        "save_sha256": hashlib.sha256(save_bytes).hexdigest(),
        "commit": __import__("subprocess").check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
        "peak_rss_bytes": int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss),
        "runs": rows,
        "solver_options": options,
        "climate_step_overhead_seconds": rows[0]["wall_seconds"] - rows[1]["wall_seconds"],
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
