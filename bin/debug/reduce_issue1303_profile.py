#!/usr/bin/env python3
"""Recompute Issue #1303 M1 ceilings from committed per-call profiles and timing JSONs.

Usage:
    backend/.venv/bin/python bin/debug/reduce_issue1303_profile.py \
        analysis/issue1303/profile-call-summary.json

The report caps each arm's summed body effort by the measured solve-stage wall time of each
step_ice call. This is a conservative stage ceiling; it does not assume all bodies run at once.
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


def _baseline_wall_seconds(summary: dict, base_dir: Path) -> tuple[float, float]:
    runs = []
    identities = set()
    controls = set()
    for filename in summary["baseline_timing_files"]:
        data = json.loads((base_dir / filename).read_text())
        build = data["build"]
        if build["selected_arm"] != "baseline":
            raise ValueError(f"{filename}: expected selected_arm=baseline")
        identities.add((build["source_revision"], build["extension_sha256"]))
        controls.add(json.dumps(data["controls"], sort_keys=True))
        if len(data["march_timings"]) != 1:
            raise ValueError(f"{filename}: expected one measured march")
        runs.append(float(data["march_timings"][0]["wall_seconds"]))
    if len(runs) < 3:
        raise ValueError("each workload needs at least three baseline timings")
    if len(identities) != 1 or len(controls) != 1:
        raise ValueError("baseline timing identity or controls differ across rounds")
    return statistics.median(runs), (max(runs) - min(runs)) / statistics.median(runs)


def reduce_workload(summary: dict, base_dir: Path) -> dict:
    baseline, noise = _baseline_wall_seconds(summary, base_dir)
    totals = {key: 0 for key, _ in ARMS}
    for call in summary["calls"]:
        solve_wall_ns = call["solve_wall_ns"]
        for key, _ in ARMS:
            work_ns = call["domain_gather_ns"] if key == "domain_gather" else call["body_sum_ns"][key]
            # Local-domain construction precedes the plastic solve and is timed directly
            # by the outer stage counter. Other terms are body-summed worker effort, so
            # cap them at the measured solve wall to avoid claiming parallel work twice.
            totals[key] += work_ns if key == "domain_gather" else min(work_ns, solve_wall_ns)
    return {
        "name": summary["name"],
        "baseline_median_wall_seconds": baseline,
        "baseline_range_over_median": noise,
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
    if data.get("schema") != 1:
        raise SystemExit("unsupported profile summary schema")
    results = [reduce_workload(workload, args.summary.parent) for workload in data["workloads"]]
    if args.json:
        print(json.dumps(results, indent=2))
        return
    print("| Workload | Ref median (s) | Ref spread | Cache budget | Endpoint builds | Lazy rates | Sparse linear | Repair | Speculation | Band |")
    print("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for result in results:
        cells = []
        for key, _ in ARMS:
            ceiling = result["ceilings"][key]
            cells.append(f"{ceiling['seconds']:.3f} s ({100 * ceiling['fraction_of_march']:.2f}%)")
        print(
            f"| {result['name']} | {result['baseline_median_wall_seconds']:.3f} | "
            f"{100 * result['baseline_range_over_median']:.2f}% | " + " | ".join(cells) + " |"
        )


if __name__ == "__main__":
    main()
