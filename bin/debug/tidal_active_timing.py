#!/usr/bin/env python3
"""Candidate against baseline climate time on active-forcing worlds, T=32 and T=256 (#1288).

Loads saved starting worlds (for example `planet_runtime_probe.py --start-cache`), applies the
RFC 0025 all-controls-active forcing with each moon setting, and times the whole climate solve.
Run once per backend with the same saves, then `--compare`.

    python bin/debug/tidal_active_timing.py --backend-root <tree>/backend --saves DIR/*.bloom --out a.json
    python bin/debug/tidal_active_timing.py --compare a.json b.json
"""
from __future__ import annotations

import hashlib
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from backend_origin import comparison_parser, run_comparison  # noqa: E402

MOONS = {32: {"moon_distance_km": 384_400.0}, 256: {"moon_distance_km": 192_200.0}}
LIMIT = 1.15


def measure(saves: list[Path], repetitions: int) -> list[dict]:
    from app import persistence, planet
    from app.hydroclimate import climate
    from app.hydroclimate.climate_grid import grid_dimensions
    from planet_runtime_probe import ACTIVE_FORCING

    rows = []
    for path in saves:
        for index, moon in MOONS.items():
            data = path.read_bytes()
            world = persistence.load_world_bytes(data)
            for name, value in {**ACTIVE_FORCING, **moon}.items():
                setattr(world, name, value)
            realized = planet.tidal_index(world)
            if abs(realized - index) > 1e-9 * index:
                raise RuntimeError(f"{path.name}: asked for T={index}, got {realized}")
            for density in (1.0, 4.0):
                samples = []
                for run in range(repetitions + 1):
                    world.climate_cache = None
                    start = time.perf_counter()
                    climate.compute_climate(world, *grid_dimensions(density))
                    if run:
                        samples.append(time.perf_counter() - start)
                rows.append({"save": path.name, "save_sha256": hashlib.sha256(data).hexdigest(), "tidal_index": index, "climate_density": density,
                             "median_s": statistics.median(samples)})
    return rows


def compare(baseline: dict, current: dict) -> dict:
    # Keyed by save contents, so two files that only share a name cannot stand in for each other.
    key = ("save_sha256", "tidal_index", "climate_density")
    base = {tuple(r[k] for k in key): r for r in baseline["rows"]}
    cur = {tuple(r[k] for k in key): r for r in current["rows"]}
    unique = len(base) == len(baseline["rows"]) and len(cur) == len(current["rows"])
    if not base or not unique or set(base) != set(cur):
        return {"pass": False, "error": "arms are empty, repeat a row or do not match one to one"}
    rows = [{**dict(zip(key, k)), "ratio": cur[k]["median_s"] / base[k]["median_s"]} for k in sorted(base)]
    return {"rows": rows, "limit": LIMIT, "pass": all(r["ratio"] <= LIMIT for r in rows)}


def main() -> int:
    parser = comparison_parser(__doc__)
    parser.add_argument("--saves", type=Path, nargs="+", help="saved worlds")
    parser.add_argument("--repetitions", type=int, default=3)
    args = parser.parse_args()
    if not args.compare and (args.backend_root is None or not args.saves):
        parser.error("--backend-root and --saves are required unless --compare is given")
    return run_comparison(args, compare, lambda identity: {
        "issue": 1288, "backend": identity, "rows": measure(args.saves, args.repetitions),
    })


if __name__ == "__main__":
    raise SystemExit(main())
