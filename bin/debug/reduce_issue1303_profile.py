#!/usr/bin/env python3
"""Recompute Issue #1303 M1 ceilings from committed per-call profiles and timing JSONs.

Usage:
    backend/.venv/bin/python bin/debug/reduce_issue1303_profile.py \
        analysis/issue1303/profile-call-summary.json

The reducer caps all body worker effort per call by measured solve wall. That is a deliberately
broad operation upper bound across sequential worker waves, not a prediction of realized savings.
Speculation is handled separately: dominant-body probe work is capped by solve wall, which bounds
the critical-path opportunity even after workers finish shorter bodies.
Domain gathering is outside solve and is included directly. Cache rows separate duplicate
budgets, allocation/copy work, and retained-shape insertion; they overlap with other rows and
must not be added together.
"""

from __future__ import annotations

import argparse
import json
import statistics
from pathlib import Path


ARMS = (
    ("cache_duplicate_budget", "Repeated cache budget"),
    ("allocation_copy", "Allocation and copy"),
    ("cache_retention_insert", "Cache retention insertion"),
    ("lazy_rate", "Lazy rates"),
    ("sparse_linear", "Sparse linear passes"),
    ("repair_later_seed_heap", "Flotation repair"),
    ("speculation_critical_path", "Speculation critical path"),
    ("domain_gather", "Domain band"),
)


def _timing_group(files: list[str], base_dir: Path) -> tuple[float, float, list[float]]:
    runs = []
    identities = set()
    controls = set()
    for filename in files:
        data = json.loads((base_dir / filename).read_text())
        build = data["build"]
        if build.get("selected_arm") != "baseline":
            raise ValueError(f"{filename}: denominator timing is not from the baseline arm")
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


def _body_work_ceiling(body_effort_ns: int, solve_wall_ns: int) -> int:
    """Bound total removable body effort by the elapsed solve stage for one call."""
    return min(body_effort_ns, solve_wall_ns)


def reduce_workload(summary: dict, base_dir: Path) -> dict:
    build = summary["profile_run"]
    candidate_arm = summary.get("candidate_arm", "R")
    if build["selected_arm"] != candidate_arm or not build["extension_sha256"]:
        raise ValueError(f"{summary['name']}: missing candidate {candidate_arm} profile provenance")
    if summary.get("profile_mode") != {"profile": True, "audit": False}:
        raise ValueError(f"{summary['name']}: profile summary does not prove audit-off mode")
    for call in summary["calls"]:
        if call.get("audit_shadow_ns", 0) != 0 or call.get("audit_shadow_edges", 0) != 0:
            raise ValueError(f"{summary['name']}: audit shadow work is present in a profile call")
    baseline, noise, baseline_runs = _timing_group(summary["denominator_timing_files"], base_dir)
    for filename in summary["denominator_timing_files"]:
        data = json.loads((base_dir / filename).read_text())
        if data.get("controls") != build.get("controls"):
            raise ValueError(f"{summary['name']}: baseline and profile controls differ")
    repeat_groups = {"denominator": {"median": baseline, "spread": noise, "runs": baseline_runs}}
    for label, files in summary.get("additional_repeat_groups", {}).items():
        median, spread, runs = _timing_group(files, base_dir)
        repeat_groups[label] = {"median": median, "spread": spread, "runs": runs}
    max_noise = max(group["spread"] for group in repeat_groups.values())
    totals = {key: 0 for key, _ in ARMS}
    for call in summary["calls"]:
        solve_wall_ns = call["solve_wall_ns"]
        for key, _ in ARMS:
            if key == "domain_gather":
                work_ns = call["domain_gather_ns"]
            elif key == "speculation_critical_path":
                work_ns = call["speculation_critical_path_ns"]
            else:
                work_ns = call["body_sum_ns"][key]
            totals[key] += work_ns if key == "domain_gather" else _body_work_ceiling(work_ns, solve_wall_ns)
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
        "max_call_scalar_geometry_rebuilds": max(c.get("sum_body_scalar_geometry_rebuilds", 0) for c in summary["calls"]),
        "max_call_working_shape_capacity_bytes": max(c.get("max_body_working_shape_capacity_bytes", 0) for c in summary["calls"]),
        "max_call_scratch_growth_bytes": max(c.get("max_body_scratch_growth_bytes", 0) for c in summary["calls"]),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("summary", type=Path, help="committed profile-call-summary.json")
    parser.add_argument("--json", action="store_true", help="print machine-readable JSON")
    args = parser.parse_args()
    data = json.loads(args.summary.read_text())
    if data.get("schema") != 3:
        raise SystemExit("unsupported profile summary schema")
    results = [reduce_workload(workload, args.summary.parent) for workload in data["workloads"]]
    if args.json:
        print(json.dumps(results, indent=2))
        return
    print("| Workload | Base median (s) | Base spread | Max observed repeat spread | Repeat budget | Allocation/copy | Retention insert | Lazy rates | Sparse linear | Repair | Speculation critical path | Band |")
    print("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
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
