#!/usr/bin/env python3
"""Benchmark static `compute_climate` snapshots for RFC 0022 G0.

Usage from the repository root:
    backend/.venv/bin/python bin/debug/benchmark_climate_snapshot.py <save> \
        --out /path/to/climate-benchmark.json

This does not step the world. Diagnostic mode computes its closed-form wind; CFD mode uses
the save's persisted `AtmosphereCFDState` unchanged. Each measurement times one complete
`compute_climate` call, including field sampling, moisture, precipitation, and biomes.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import resource
import statistics
import subprocess
import time
from pathlib import Path

import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from app import persistence  # noqa: E402
from app.hydroclimate import climate  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("save", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--warmups", type=int, default=1)
    parser.add_argument("--repetitions", type=int, default=3)
    args = parser.parse_args()

    save = args.save.expanduser().resolve()
    data = save.read_bytes()
    world = persistence.load_world_bytes(data)
    if world.atmosphere_cfd_state is None:
        raise SystemExit("save has no persisted AtmosphereCFDState; initialize a control separately")
    initial_density = world.climate_density
    state_type = type(world.atmosphere_cfd_state).__name__
    records = []

    for density in (1.0, 4.0):
        height, width = climate.grid_dimensions(density)
        world.climate_density = density
        for mode in ("diagnostic", "cfd"):
            world.wind_model = mode
            samples = []
            for iteration in range(args.warmups + args.repetitions):
                started = time.perf_counter()
                fields = climate.compute_climate(world, height, width)
                elapsed = time.perf_counter() - started
                if fields.wind_u.shape != (height, width):
                    raise RuntimeError(f"unexpected wind shape: {fields.wind_u.shape}")
                if iteration >= args.warmups:
                    samples.append(elapsed)
            records.append({
                "mode": mode,
                "climate_density": density,
                "shape": [height, width],
                "warmups": args.warmups,
                "repetitions": args.repetitions,
                "seconds": samples,
                "median_seconds": statistics.median(samples),
            })

    usage = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    # macOS reports ru_maxrss in bytes; Linux reports KiB.
    peak_rss_bytes = int(usage if sys.platform == "darwin" else usage * 1024)
    try:
        load_average = list(os.getloadavg())
    except OSError:
        load_average = None
    commit = subprocess.check_output(
        ["git", "-C", str(ROOT), "rev-parse", "HEAD"], text=True
    ).strip()
    result = {
        "commit": commit,
        "save": save.name,
        "save_sha1": hashlib.sha1(data).hexdigest(),
        "elapsed_years": world.elapsed_years,
        "saved_climate_density": initial_density,
        "saved_wind_model": "diagnostic",
        "cfd_state_type": state_type,
        "cfd_state_policy": "use persisted state unchanged; no CFD step or initialization",
        "timed_boundary": "one full climate.compute_climate(world, height, width) call",
        "peak_rss_bytes": peak_rss_bytes,
        "load_average_after": load_average,
        "results": records,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
