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


def _step(save_bytes: bytes, years: float, climate: bool) -> dict:
    world = persistence.load_world_bytes(save_bytes)
    if not climate:
        world.simulate_climate_biomes = False
    from app.hydroclimate import climate as climate_module

    original_compute = climate_module.compute_climate
    climate_calls = {"count": 0, "seconds": 0.0}

    def timed_compute(*args, **kwargs):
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
    try:
        for event in world_module.step_world_progress(world, years):
            if event[0] == "progress":
                progress_events += 1
    finally:
        climate_module.compute_climate = original_compute
    return {
        "climate": climate,
        "step_years": years,
        "wall_seconds": time.perf_counter() - started,
        "elapsed_years_before": before_years,
        "elapsed_years_after": world.elapsed_years,
        "steps_before": before_steps,
        "steps_after": world.steps_taken,
        "progress_events": progress_events,
        "climate_compute_calls": climate_calls["count"],
        "climate_compute_seconds": climate_calls["seconds"],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("save", type=Path)
    parser.add_argument("--years", type=float, default=100_000.0)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    save_bytes = args.save.read_bytes()
    rows = [_step(save_bytes, args.years, climate=True),
            _step(save_bytes, args.years, climate=False)]
    result = {
        "save_sha256": hashlib.sha256(save_bytes).hexdigest(),
        "commit": __import__("subprocess").check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
        "peak_rss_bytes": int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss),
        "runs": rows,
        "climate_step_overhead_seconds": rows[0]["wall_seconds"] - rows[1]["wall_seconds"],
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
