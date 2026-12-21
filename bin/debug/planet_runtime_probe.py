#!/usr/bin/env python3
"""RFC 0025 G4/G7: climate runtime budget and persistent-state size probe.

Measures median climate wall time (five runs after one warmup) at climate densities 1 and
4 for Earth-default and all-controls-active worlds, records save size and persistent ndarray
field count, and can compare a baseline JSON against a current JSON.

Usage:
    PYTHONPATH=backend backend/.venv/bin/python bin/debug/planet_runtime_probe.py \
        --out <scratch>/runtime-current.json [--max-worlds 4] [--node-density 0.5]
    python3 bin/debug/planet_runtime_probe.py --compare \
        --baseline <scratch>/runtime-baseline.json \
        --current <scratch>/runtime-current.json \
        --out <scratch>/runtime-compare.json
"""

from __future__ import annotations

import argparse
import json
import os
import resource
import statistics
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

DEBUG_DIR = Path(__file__).resolve().parent
REPO_ROOT = DEBUG_DIR.parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))
if str(DEBUG_DIR) not in sys.path:
    sys.path.insert(0, str(DEBUG_DIR))

from app import persistence, world as world_mod  # noqa: E402
from app.hydroclimate import climate  # noqa: E402
from app.hydroclimate.climate_grid import grid_dimensions  # noqa: E402

ACTIVE_FORCING = {
    "solar_multiplier": 2.0,
    "greenhouse_optical_depth": 2.0,
    "star_temperature_k": 2500.0,
    "atmosphere_pressure_bar": 0.05,
    "water_inventory_multiplier": 5.0,
    "obliquity_wobble_deg": 30.0,
    "obliquity_wobble_period_years": 1000.0,
    "moon_count": 4,
    "moon_size_earth_moons": 2.0,
    "day_length_hours": 4.0,
    "year_length_earth_years": 20.0,
}


def _commit() -> str:
    try:
        return subprocess.run(
            ["git", "-C", str(REPO_ROOT), "rev-parse", "HEAD"],
            check=True, capture_output=True, text=True,
        ).stdout.strip()
    except Exception:  # noqa: BLE001
        return ""


def _cohort_entries(cohort: str, max_worlds: int | None) -> list[dict]:
    manifest = REPO_ROOT / "analysis" / "eval-corpus" / "v1.json"
    if manifest.is_file():
        data = json.loads(manifest.read_text(encoding="utf-8"))
        entries = [e for e in data.get("worlds", []) if cohort in e.get("cohorts", [])]
        if entries:
            return entries[:max_worlds] if max_worlds else entries
    from build_save_corpus import build_corpus_plan

    entries = [e for e in build_corpus_plan() if cohort in e["cohorts"]]
    # One entry per distinct seed (mature worlds reuse their young parent seed).
    unique = []
    seen = set()
    for entry in entries:
        seed = int(entry["seed"])
        if seed in seen:
            continue
        seen.add(seed)
        unique.append(entry)
    return unique[:max_worlds] if max_worlds else unique


def _generate_world(seed: int, node_density: float, climate_density: float, **overrides) -> world_mod.World:
    options = dict(
        seed=seed,
        node_density=node_density,
        climate_density=climate_density,
        fluid_density=0.3,
        cratons_first=False,
    )
    options.update(overrides)
    return world_mod.generate_world(**options)


def _time_climate(world: world_mod.World, density: float, warmups: int, repetitions: int) -> dict:
    height, width = grid_dimensions(density)
    samples = []
    for iteration in range(warmups + repetitions):
        world.climate_density = density
        world.climate_cache = None
        started = time.perf_counter()
        fields = climate.compute_climate(world, height, width)
        elapsed = time.perf_counter() - started
        if fields.wind_u.shape != (height, width):
            raise RuntimeError(f"unexpected wind shape: {fields.wind_u.shape}")
        if iteration >= warmups:
            samples.append(elapsed)
    median = statistics.median(samples)
    iqr = (
        statistics.quantiles(samples, n=4, method="inclusive")[2]
        - statistics.quantiles(samples, n=4, method="inclusive")[0]
        if len(samples) >= 4 else max(samples) - min(samples)
    )
    return {
        "climate_density": density,
        "shape": [height, width],
        "warmups": warmups,
        "repetitions": repetitions,
        "seconds": samples,
        "median_seconds": median,
        "iqr_seconds": iqr,
        "relative_iqr": iqr / median if median > 0.0 else 0.0,
    }


def _measure_world(world: world_mod.World, label: str, warmups: int, repetitions: int, densities: list[float]) -> dict:
    timings = [_time_climate(world, density, warmups, repetitions) for density in densities]
    saved = persistence.save_world_bytes(world)
    return {
        "label": label,
        "seed": int(world.seed),
        "node_density": float(world.node_density),
        "saved_bytes": len(saved),
        "ndarray_field_count": sum(isinstance(value, np.ndarray) for value in vars(world).values()),
        "timings": timings,
    }


def _measure(args: argparse.Namespace) -> dict:
    entries = _cohort_entries(args.cohort, args.max_worlds)
    if args.seed is not None:
        entries = [{"seed": args.seed, "node_density": args.node_density}]
    densities = [float(value) for value in args.densities]
    default_worlds = []
    for index, entry in enumerate(entries):
        seed = int(entry["seed"])
        node_density = float(args.node_density if args.node_density is not None else entry.get("node_density", 1.0))
        world = _generate_world(seed, node_density, 1.0)
        default_worlds.append(_measure_world(
            world, f"default-{index}", args.warmups, args.repetitions, densities,
        ))
        print(f"measured default world {index + 1}/{len(entries)} seed={seed} density={node_density}", file=sys.stderr)

    active_seed = int(entries[0]["seed"]) if entries else 11
    active_node_density = float(
        args.node_density if args.node_density is not None
        else (entries[0].get("node_density", 1.0) if entries else 1.0)
    )
    active_world = _generate_world(active_seed, active_node_density, 1.0, **ACTIVE_FORCING)
    active = _measure_world(active_world, "all-controls-active", args.warmups, args.repetitions, densities)
    print(f"measured active world seed={active_seed} density={active_node_density}", file=sys.stderr)

    usage = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    peak_rss_bytes = int(usage if sys.platform == "darwin" else usage * 1024)
    try:
        load_average = list(os.getloadavg())
    except OSError:
        load_average = None
    return {
        "rfc": "0025",
        "gate": "G4/G7",
        "script": "bin/debug/planet_runtime_probe.py",
        "commit": _commit(),
        "cohort": args.cohort,
        "worlds_requested": len(entries),
        "warmups": args.warmups,
        "repetitions": args.repetitions,
        "densities": densities,
        "active_forcing": ACTIVE_FORCING,
        "default_worlds": default_worlds,
        "active_world": active,
        "peak_rss_bytes": peak_rss_bytes,
        "load_average_after": load_average,
    }


def _aggregate(worlds: list[dict], density: float) -> dict:
    medians = []
    relative_iqrs = []
    for world in worlds:
        row = next(item for item in world["timings"] if item["climate_density"] == density)
        medians.append(row["median_seconds"])
        relative_iqrs.append(row["relative_iqr"])
    median = statistics.median(medians)
    return {
        "median_seconds": median,
        "relative_iqr": statistics.median(relative_iqrs),
        "per_world_medians": medians,
    }


def _compare(args: argparse.Namespace) -> dict:
    baseline = json.loads(Path(args.baseline).read_text(encoding="utf-8"))
    current = json.loads(Path(args.current).read_text(encoding="utf-8"))
    densities = current.get("densities", [1.0, 4.0])
    rows = []
    checks = {}
    for density in densities:
        base = _aggregate(baseline["default_worlds"], density)
        curr = _aggregate(current["default_worlds"], density)
        ratio = curr["median_seconds"] / base["median_seconds"]
        tolerance = max(0.01, 3.0 * max(base["relative_iqr"], curr["relative_iqr"]))
        passed = abs(ratio - 1.0) <= tolerance
        checks[f"defaults_density_{density:g}_within_budget"] = passed
        rows.append({
            "kind": "defaults",
            "climate_density": density,
            "baseline_median_seconds": base["median_seconds"],
            "current_median_seconds": curr["median_seconds"],
            "ratio": ratio,
            "baseline_relative_iqr": base["relative_iqr"],
            "current_relative_iqr": curr["relative_iqr"],
            "tolerance": tolerance,
            "pass": passed,
        })
        base_active = next(
            item for item in baseline["active_world"]["timings"] if item["climate_density"] == density
        )
        curr_active = next(
            item for item in current["active_world"]["timings"] if item["climate_density"] == density
        )
        active_ratio = curr_active["median_seconds"] / curr["median_seconds"]
        active_passed = active_ratio <= 1.15
        checks[f"active_density_{density:g}_within_1_15x_earth"] = active_passed
        rows.append({
            "kind": "all-controls-active",
            "climate_density": density,
            "baseline_default_median_seconds": base["median_seconds"],
            "current_default_median_seconds": curr["median_seconds"],
            "current_active_median_seconds": curr_active["median_seconds"],
            "active_over_default_ratio": active_ratio,
            "baseline_active_over_default_ratio": base_active["median_seconds"] / base["median_seconds"],
            "gate_ratio": 1.15,
            "pass": active_passed,
        })

    base_arrays = sorted({
        int(world["ndarray_field_count"]) for world in baseline["default_worlds"]
    })
    curr_arrays = sorted({
        int(world["ndarray_field_count"]) for world in current["default_worlds"]
    })
    arrays_equal = base_arrays == curr_arrays
    checks["no_new_persistent_arrays"] = arrays_equal
    base_bytes = max(int(world["saved_bytes"]) for world in baseline["default_worlds"])
    curr_bytes = max(int(world["saved_bytes"]) for world in current["default_worlds"])
    delta_bytes = curr_bytes - base_bytes
    checks["save_size_increase_negligible"] = abs(delta_bytes) <= max(4096, int(0.01 * base_bytes))
    return {
        "rfc": "0025",
        "gate": "G4/G7",
        "script": "bin/debug/planet_runtime_probe.py --compare",
        "baseline_commit": baseline.get("commit"),
        "current_commit": current.get("commit"),
        "checks": checks,
        "pass": all(checks.values()),
        "rows": rows,
        "persistent_arrays": {"baseline": base_arrays, "current": curr_arrays},
        "save_size_bytes": {
            "baseline_default_max": base_bytes,
            "current_default_max": curr_bytes,
            "delta": delta_bytes,
            "baseline_active": baseline["active_world"]["saved_bytes"],
            "current_active": current["active_world"]["saved_bytes"],
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--compare", action="store_true")
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--current", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--cohort", choices=("smoke", "eval20", "heldout"), default="eval20")
    parser.add_argument("--max-worlds", type=int, default=None)
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--node-density", type=float, default=None)
    parser.add_argument("--warmups", type=int, default=1)
    parser.add_argument("--repetitions", type=int, default=5)
    parser.add_argument("--densities", nargs="+", type=float, default=[1.0, 4.0])
    args = parser.parse_args()
    if args.compare:
        if args.baseline is None or args.current is None:
            parser.error("--compare requires --baseline and --current")
        result = _compare(args)
    else:
        result = _measure(args)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: result[key] for key in ("pass", "checks") if key in result}, indent=2))
    return 0 if result.get("pass", True) else 1


if __name__ == "__main__":
    raise SystemExit(main())
