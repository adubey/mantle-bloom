#!/usr/bin/env python3
"""Candidate against baseline climate time on active-forcing worlds, T=32 and T=256 (#1288).

Loads saved starting worlds (for example `planet_runtime_probe.py --start-cache`), applies the
RFC 0025 all-controls-active forcing with each moon setting, and times the whole climate solve.
Run once per backend with the same saves, then `--compare`.

    python bin/debug/tidal_active_timing.py --backend-root <tree>/backend --saves DIR --out a.json
    python bin/debug/tidal_active_timing.py --compare a.json b.json
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from backend_origin import select_backend  # noqa: E402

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
            world = persistence.load_world_bytes(path.read_bytes())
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
                rows.append({"save": path.name, "tidal_index": index, "climate_density": density,
                             "median_s": statistics.median(samples)})
    return rows


def compare(baseline: dict, current: dict) -> dict:
    key = ("save", "tidal_index", "climate_density")
    base = {tuple(r[k] for k in key): r for r in baseline["rows"]}
    cur = {tuple(r[k] for k in key): r for r in current["rows"]}
    if set(base) != set(cur) or len(base) != len(baseline["rows"]):
        return {"pass": False, "error": "arms do not match one to one"}
    rows = [{**dict(zip(key, k)), "ratio": cur[k]["median_s"] / base[k]["median_s"]} for k in sorted(base)]
    return {"rows": rows, "limit": LIMIT, "pass": all(r["ratio"] <= LIMIT for r in rows)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--backend-root", type=Path)
    parser.add_argument("--saves", type=Path, nargs="+", help="saved worlds")
    parser.add_argument("--repetitions", type=int, default=3)
    parser.add_argument("--compare", type=Path, nargs=2, metavar=("BASELINE", "CURRENT"))
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()
    if args.compare:
        report = compare(*(json.loads(p.read_text(encoding="utf-8")) for p in args.compare))
    else:
        identity = select_backend(args.backend_root)
        report = {"issue": 1288, "backend": identity, "rows": measure(args.saves, args.repetitions)}
    text = json.dumps(report, indent=2)
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0 if report.get("pass", True) else 1


if __name__ == "__main__":
    raise SystemExit(main())
