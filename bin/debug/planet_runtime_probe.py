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
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

from planet_gate_lib import (  # noqa: E402
    cohort_entries, commit, load_checkpoint, prepare_starting_world, save_checkpoint, write_report,
)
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


def _generate_world(seed: int, node_density: float, climate_density: float, **overrides) -> world_mod.World:
    options = dict(
        seed=seed,
        node_density=node_density,
        climate_density=climate_density,
        fluid_density=1.0,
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


def _time_controls_state(world: world_mod.World, repetitions: int) -> dict:
    """Median wall time of the per-frame controls snapshot (`_controls_state`, which now
    includes the RFC 0025 planet diagnostics and validity warnings)."""
    from app import main

    samples = []
    for _ in range(repetitions):
        started = time.perf_counter()
        main._controls_state(world)
        samples.append(time.perf_counter() - started)
    return {
        "repetitions": repetitions,
        "seconds": samples,
        "median_seconds": statistics.median(samples),
    }


def _measure_world(
    world: world_mod.World, label: str, warmups: int, repetitions: int, densities: list[float],
    animation_frames: int = 0, start_meta: dict | None = None,
) -> dict:
    timings = [_time_climate(world, density, warmups, repetitions) for density in densities]
    saved = persistence.save_world_bytes(world)
    row = {
        "label": label,
        "seed": int(world.seed),
        "node_density": float(world.node_density),
        "start": start_meta or {},
        "saved_bytes": len(saved),
        "ndarray_field_count": sum(isinstance(value, np.ndarray) for value in vars(world).values()),
        "timings": timings,
    }
    if animation_frames > 0:
        row["controls_state"] = _time_controls_state(world, animation_frames)
    return row


def _measure(args: argparse.Namespace) -> dict:
    entries = cohort_entries(args.cohort, args.max_worlds)
    if args.seed is not None:
        entries = [{"seed": args.seed, "node_density": args.node_density or 1.0}]
    densities = [float(value) for value in args.densities]
    ckpt_path = getattr(args, "checkpoint", None)
    ckpt = load_checkpoint(ckpt_path)
    if (
        ckpt.get("mode") != "runtime" or ckpt.get("cohort") != args.cohort
        or ckpt.get("commit") != commit()
        or bool(ckpt.get("baseline_only")) != bool(args.baseline_only)
    ):
        ckpt = {}
    saved_default = {_world_key(row): row for row in ckpt.get("default_worlds", [])}
    saved_active = {_world_key(row): row for row in ckpt.get("active_worlds", [])}
    default_worlds = []
    active_worlds = []

    def write_ckpt():
        if ckpt_path is not None:
            save_checkpoint(ckpt_path, {
                "mode": "runtime", "cohort": args.cohort, "commit": commit(),
                "baseline_only": bool(args.baseline_only),
                "default_worlds": default_worlds, "active_worlds": active_worlds,
            })

    cache_kwargs = dict(
        cache_dir=getattr(args, "start_cache", None),
        cache_tag="runtime",
    )
    for index, entry in enumerate(entries):
        seed = int(entry["seed"])
        node_density = float(
            args.node_density if args.node_density is not None else entry.get("node_density", 1.0)
        )
        planned_myr = float(entry.get("target_myr", 0.0))
        key = (seed, node_density, planned_myr, planned_myr)
        age_step_years = float(entry.get("step_years", 1_000_000.0))
        expected_config = dict(
            expected_node_density=node_density,
            expected_climate_density=1.0,
            expected_fluid_density=1.0,
        )
        if key in saved_default:
            default_worlds.append(saved_default[key])
            print(f"measured default world {index + 1}/{len(entries)} seed={seed} density={node_density} resumed", file=sys.stderr)
        else:
            world, default_meta = prepare_starting_world(
                entry,
                generate_fn=lambda opts, seed=seed, node_density=node_density: _generate_world(
                    seed, node_density, 1.0, **opts,
                ),
                overrides={},
                age_step_years=age_step_years,
                **expected_config,
                **cache_kwargs,
            )
            row = _measure_world(
                world, f"default-{index}", args.warmups, args.repetitions, densities,
                animation_frames=args.animation_frames, start_meta=default_meta,
            )
            default_worlds.append(row)
            saved_default[_world_key(row)] = row
            write_ckpt()
            print(f"measured default world {index + 1}/{len(entries)} seed={seed} density={node_density}", file=sys.stderr)
        if not args.baseline_only:
            if key in saved_active:
                active_worlds.append(saved_active[key])
                print(f"measured active world {index + 1}/{len(entries)} seed={seed} density={node_density} resumed", file=sys.stderr)
            else:
                active_world, active_meta = prepare_starting_world(
                    entry,
                    generate_fn=lambda opts, seed=seed, node_density=node_density: _generate_world(
                        seed, node_density, 1.0, **opts,
                    ),
                    overrides=ACTIVE_FORCING,
                    age_step_years=age_step_years,
                    **expected_config,
                    **cache_kwargs,
                )
                row = _measure_world(
                    active_world, f"active-{index}", args.warmups, args.repetitions, densities,
                    animation_frames=args.animation_frames, start_meta=active_meta,
                )
                active_worlds.append(row)
                saved_active[_world_key(row)] = row
                write_ckpt()
                print(f"measured active world {index + 1}/{len(entries)} seed={seed} density={node_density}", file=sys.stderr)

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
        "commit": commit(),
        "cohort": args.cohort,
        "worlds_requested": len(entries),
        "warmups": args.warmups,
        "repetitions": args.repetitions,
        "densities": densities,
        "baseline_only": bool(args.baseline_only),
        "active_forcing": {} if args.baseline_only else ACTIVE_FORCING,
        "default_worlds": default_worlds,
        "active_worlds": active_worlds,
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


def _world_key(row: dict) -> tuple[int, float, float, float]:
    start = row.get("start") or {}
    planned = float(start.get("planned_age_myr", 0.0))
    target = float(start.get("target_age_myr", planned))
    return (int(row["seed"]), float(row["node_density"]), planned, target)


def _start_matches_planned(row: dict) -> bool:
    start = row.get("start") or {}
    if not start:
        return True
    actual = float(start.get("start_age_myr", 0.0))
    target = float(start.get("target_age_myr", start.get("planned_age_myr", 0.0)))
    density = float(start.get("node_density", row["node_density"]))
    return abs(actual - target) <= 0.01 and abs(density - float(row["node_density"])) <= 1e-9


def _compare(args: argparse.Namespace) -> dict:
    baseline = json.loads(Path(args.baseline).read_text(encoding="utf-8"))
    current = json.loads(Path(args.current).read_text(encoding="utf-8"))
    densities = current.get("densities", [1.0, 4.0])
    base_keys = [_world_key(row) for row in baseline["default_worlds"]]
    curr_keys = [_world_key(row) for row in current["default_worlds"]]
    base_by_key = dict(zip(base_keys, baseline["default_worlds"]))
    curr_by_key = dict(zip(curr_keys, current["default_worlds"]))
    unique_complete = (
        len(base_keys) == len(set(base_keys))
        and len(curr_keys) == len(set(curr_keys))
        and set(base_keys) == set(curr_keys)
    )
    matched_keys = sorted(set(base_keys) & set(curr_keys)) if unique_complete else []
    matched = bool(matched_keys) and unique_complete
    rows = []
    checks = {"matched_default_cohort": matched}
    base_matched = [base_by_key[key] for key in matched_keys]
    curr_matched = [curr_by_key[key] for key in matched_keys]
    if matched:
        for density in densities:
            base = _aggregate(base_matched, density)
            curr = _aggregate(curr_matched, density)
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

    active_worlds = current.get("active_worlds", [])
    active_rows = []
    if active_worlds:
        active_keys = [_world_key(row) for row in active_worlds]
        active_pairs_complete = (
            len(active_keys) == len(set(active_keys))
            and all(key in curr_by_key for key in active_keys)
        )
        for density in densities:
            ratios = []
            for active in active_worlds:
                key = _world_key(active)
                default = curr_by_key.get(key)
                if default is None:
                    continue
                active_row = next(item for item in active["timings"] if item["climate_density"] == density)
                default_row = next(item for item in default["timings"] if item["climate_density"] == density)
                ratios.append(active_row["median_seconds"] / default_row["median_seconds"])
            if ratios:
                median_ratio = statistics.median(ratios)
                passed = median_ratio <= 1.15 and active_pairs_complete
                checks[f"active_density_{density:g}_within_1_15x_same_seed_default"] = passed
                active_rows.append({
                    "kind": "all-controls-active-vs-same-seed-default",
                    "climate_density": density,
                    "ratios": ratios,
                    "median_active_over_default_ratio": median_ratio,
                    "gate_ratio": 1.15,
                    "pass": passed,
                })
        checks["active_cohort_present"] = bool(active_rows)
        checks["active_pairs_complete"] = active_pairs_complete
        # Animation-frame controls snapshot cost (per frame `_controls_state`).
        active_controls = [
            row["controls_state"]["median_seconds"] for row in active_worlds
            if "controls_state" in row
        ]
        default_controls = [
            row["controls_state"]["median_seconds"] for row in current["default_worlds"]
            if "controls_state" in row
        ]
        if active_controls and default_controls:
            ratio = statistics.median(active_controls) / statistics.median(default_controls)
            checks["animation_controls_snapshot_within_1_15x_default"] = ratio <= 1.15
            rows.append({
                "kind": "animation-frame-controls-snapshot",
                "baseline_default_median_seconds": statistics.median(default_controls),
                "current_active_median_seconds": statistics.median(active_controls),
                "active_over_default_ratio": ratio,
                "gate_ratio": 1.15,
                "pass": ratio <= 1.15,
            })

    base_arrays = sorted({
        int(world["ndarray_field_count"]) for world in base_matched
    })
    curr_arrays = sorted({
        int(world["ndarray_field_count"]) for world in curr_matched
    })
    arrays_equal = base_arrays == curr_arrays
    checks["no_new_persistent_arrays"] = arrays_equal
    checks["start_ages_and_densities_match"] = all(
        _start_matches_planned(row)
        for row in base_matched + curr_matched + active_worlds
    )
    base_bytes = max((int(world["saved_bytes"]) for world in base_matched), default=0)
    curr_bytes = max((int(world["saved_bytes"]) for world in curr_matched), default=0)
    delta_bytes = curr_bytes - base_bytes
    checks["save_size_increase_negligible"] = bool(
        base_bytes > 0 and abs(delta_bytes) <= max(4096, int(0.01 * base_bytes))
    )
    return {
        "rfc": "0025",
        "gate": "G4/G7",
        "script": "bin/debug/planet_runtime_probe.py --compare",
        "baseline_commit": baseline.get("commit"),
        "current_commit": current.get("commit"),
        "matched_worlds": [
            {
                "seed": key[0], "node_density": key[1],
                "planned_age_myr": key[2], "target_age_myr": key[3],
            }
            for key in matched_keys
        ],
        "checks": checks,
        "pass": all(checks.values()),
        "rows": rows,
        "active_rows": active_rows,
        "persistent_arrays": {"baseline": base_arrays, "current": curr_arrays},
        "save_size_bytes": {
            "baseline_default_max": base_bytes,
            "current_default_max": curr_bytes,
            "delta": delta_bytes,
            "current_active_max": max(
                (int(world["saved_bytes"]) for world in active_worlds), default=0,
            ),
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
    parser.add_argument("--baseline-only", action="store_true")
    parser.add_argument("--animation-frames", type=int, default=5)
    parser.add_argument("--densities", nargs="+", type=float, default=[1.0, 4.0])
    parser.add_argument(
        "--start-cache", type=Path, default=None,
        help="Scratch directory for cached reconstructed starting worlds (keyed by commit/entry).",
    )
    parser.add_argument(
        "--checkpoint", type=Path, default=None,
        help="Per-world checkpoint JSON; resumes matching completed worlds and updates after each.",
    )
    args = parser.parse_args()
    if args.compare:
        if args.baseline is None or args.current is None:
            parser.error("--compare requires --baseline and --current")
        result = _compare(args)
    else:
        result = _measure(args)
    write_report(args.out, result)
    print(json.dumps({key: result[key] for key in ("pass", "checks") if key in result}, indent=2))
    return 0 if result.get("pass", True) else 1


if __name__ == "__main__":
    raise SystemExit(main())
