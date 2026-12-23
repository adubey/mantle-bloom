#!/usr/bin/env python3
"""Recompute Issue #1303 M1 ceilings from committed per-call profiles and timing JSONs.

Usage:
    backend/.venv/bin/python bin/debug/reduce_issue1303_profile.py \
        analysis/issue1303/profile-call-summary.json

The extractor records body effort and the sum of the largest `rayon_workers` body values per
call. The reducer caps that worker-aware upper bound by measured solve wall. Domain gathering
is outside the solve and is included directly. These are operation ceilings, not measured
savings or complete upper bounds for allocation/copy-sensitive arms.
"""

from __future__ import annotations

import argparse
import json
import statistics
from pathlib import Path


ARMS = (
    ("cache_budget", "Cache budget work"),
    ("cache_endpoint_shape", "Cache endpoint rebuilds"),
    ("lazy_rate", "Lazy rates"),
    ("sparse_linear", "Sparse linear passes"),
    ("repair_later_heap", "Flotation repair"),
    ("speculation_shape", "Speculation"),
    ("domain_gather", "Domain band"),
)


def _timing_group(files: list[str], base_dir: Path) -> tuple[float, float, list[float]]:
    runs = []
    identities = set()
    controls = set()
    for filename in files:
        data = json.loads((base_dir / filename).read_text())
        build = data["build"]
        identities.add((build["source_revision"], build["extension_sha256"], build["selected_arm"]))
        controls.add(json.dumps(data["controls"], sort_keys=True))
        if len(data["march_timings"]) != 1:
            raise ValueError(f"{filename}: expected one measured march")
        runs.append(float(data["march_timings"][0]["wall_seconds"]))
    if len(runs) < 3:
        raise ValueError("each workload needs at least three repeat timings")
    if len(identities) != 1 or len(controls) != 1:
        raise ValueError("timing identity or controls differ within a repeat group")
    return statistics.median(runs), (max(runs) - min(runs)) / statistics.median(runs), runs


def reduce_workload(summary: dict, base_dir: Path) -> dict:
    baseline, noise, baseline_runs = _timing_group(summary["denominator_timing_files"], base_dir)
    repeat_groups = {"denominator": {"median": baseline, "spread": noise, "runs": baseline_runs}}
    for label, files in summary.get("additional_repeat_groups", {}).items():
        median, spread, runs = _timing_group(files, base_dir)
        repeat_groups[label] = {"median": median, "spread": spread, "runs": runs}
    max_noise = max(group["spread"] for group in repeat_groups.values())
    totals = {key: 0 for key, _ in ARMS}
    for call in summary["calls"]:
        solve_wall_ns = call["solve_wall_ns"]
        for key, _ in ARMS:
            work_ns = call["domain_gather_ns"] if key == "domain_gather" else call["worker_upper_ns"][key]
            totals[key] += work_ns if key == "domain_gather" else min(work_ns, solve_wall_ns)
    return {
        "name": summary["name"],
        "baseline_median_wall_seconds": baseline,
        "baseline_range_over_median": noise,
        "max_observed_same_workload_repeat_range": max_noise,
        "repeat_groups": repeat_groups,
        "ceilings": {
            key: {"seconds": ns / 1e9, "fraction_of_march": ns / 1e9 / baseline}
            for key, ns in totals.items()
        },
        "max_call_single_body_cache_bytes": max(c["max_body_cache_capacity_bytes"] for c in summary["calls"]),
        "max_call_summed_body_cache_bytes": max(c["summed_body_cache_capacity_bytes"] for c in summary["calls"]),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("summary", type=Path, help="committed profile-call-summary.json")
    parser.add_argument("--json", action="store_true", help="print machine-readable JSON")
    args = parser.parse_args()
    data = json.loads(args.summary.read_text())
    if data.get("schema") != 2:
        raise SystemExit("unsupported profile summary schema")
    results = [reduce_workload(workload, args.summary.parent) for workload in data["workloads"]]
    if args.json:
        print(json.dumps(results, indent=2))
        return
    print("| Workload | Base median (s) | Base spread | Max observed repeat spread | Cache budget | Endpoint builds | Lazy rates | Sparse linear | Repair | Speculation | Band |")
    print("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for result in results:
        cells = []
        for key, _ in ARMS:
            ceiling = result["ceilings"][key]
            cells.append(f"{ceiling['seconds']:.3f} s ({100 * ceiling['fraction_of_march']:.2f}%)")
        print(
            f"| {result['name']} | {result['baseline_median_wall_seconds']:.3f} | "
            f"{100 * result['baseline_range_over_median']:.2f}% | "
            f"{100 * result['max_observed_same_workload_repeat_range']:.2f}% | "
            + " | ".join(cells) + " |"
        )


if __name__ == "__main__":
    main()
