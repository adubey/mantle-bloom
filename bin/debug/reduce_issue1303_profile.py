#!/usr/bin/env python3
"""Reduce Issue #1303 full-march and captured-kernel profiles.

Usage:
    backend/.venv/bin/python bin/debug/reduce_issue1303_profile.py \
        analysis/issue1303/profile-call-summary.json

Full-march digest profiles produce whole-march operation ceilings, capping body effort per call
by measured solve wall. Captured-kernel bench profiles produce mean profiled work per captured
call; repeats never become extra whole-march work. Neither result predicts realized savings.
Speculation is handled separately: dominant-body probe work is capped by solve wall. Domain
gathering is outside solve. Cache rows overlap and must not be added together.
"""

from __future__ import annotations

import argparse
import hashlib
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


def _digest_capture_identity(controls: dict, steps: int, timing_only: bool, seed: int | None) -> str:
    payload = {"kind": "digest", "controls": controls, "steps": steps,
               "timing_only": timing_only, "seed": seed}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _timing_group(files: list[str], base_dir: Path) -> tuple[float, float, list[float]]:
    runs = []
    identities = set()
    controls = set()
    for filename in files:
        data = json.loads((base_dir / filename).read_text())
        build = data["build"]
        if build.get("selected_arm") != "baseline":
            raise ValueError(f"{filename}: denominator timing is not from the baseline arm")
        identities.add((build["source_revision"], build["extension_sha256"], build["selected_arm"],
                        data.get("capture_identity")))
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


def _call_work(call: dict, key: str) -> int:
    if key == "domain_gather":
        return call["domain_gather_ns"]
    if key == "speculation_critical_path":
        return call["speculation_critical_path_ns"]
    return _body_work_ceiling(call["body_sum_ns"][key], call["solve_wall_ns"])


def _baseline_capture_identity(summary: dict, filename: str, data: dict, base_dir: Path) -> tuple[str, bool]:
    runtime = data.get("runtime")
    if runtime is not None:
        if not isinstance(runtime, dict) or runtime.get("profile_enabled") is not False:
            raise ValueError(f"{summary['name']}: baseline timing must be profile-off")
        identity = data.get("capture_identity")
        if not isinstance(identity, str) or not identity:
            raise ValueError(f"{summary['name']}: baseline timing is missing capture identity")
        return identity, False

    expected = summary.get("denominator_timing_sha256", {}).get(filename)
    actual = hashlib.sha256((base_dir / filename).read_bytes()).hexdigest()
    if expected != actual or len(data.get("world_step_timings", [])) != 1 or data.get("calls"):
        raise ValueError(f"{summary['name']}: legacy baseline timing lacks verified profile-off provenance")
    return _digest_capture_identity(data["controls"], steps=1, timing_only=True, seed=None), True


def _validate_timing_matches_profile(summary: dict, filename: str, data: dict, base_dir: Path,
                                     profile_capture_identity: str | None, controls: dict) -> None:
    if data.get("controls") != controls:
        raise ValueError(f"{summary['name']}: baseline and profile controls differ")
    baseline_identity, is_legacy = _baseline_capture_identity(summary, filename, data, base_dir)
    if profile_capture_identity is None and not is_legacy:
        raise ValueError(f"{summary['name']}: fresh profile summary is missing capture identity")
    if profile_capture_identity is not None and baseline_identity != profile_capture_identity:
        raise ValueError(f"{summary['name']}: baseline and profile capture identities differ")


def _validate_profile_calls(summary: dict) -> None:
    build = summary["profile_run"]
    if build.get("run_kind") != "bench":
        raise ValueError(f"{summary['name']}: expected a captured-kernel bench profile")
    candidate_arm = summary.get("candidate_arm", "C")
    if build.get("selected_arm") != candidate_arm or not build.get("extension_sha256"):
        raise ValueError(f"{summary['name']}: missing candidate {candidate_arm} profile provenance")
    sample_count = build.get("profile_call_count")
    capture_count = build.get("captured_call_count")
    repeats = build.get("profile_repeats")
    if any(type(value) is not int or value <= 0 for value in (sample_count, capture_count, repeats)):
        raise ValueError(f"{summary['name']}: missing capture sample counts")
    if sample_count != len(summary["calls"]) or capture_count * repeats != sample_count:
        raise ValueError(f"{summary['name']}: captured profile sample counts are inconsistent")
    if summary.get("profile_mode") != {"profile": True, "audit": False}:
        raise ValueError(f"{summary['name']}: profile summary does not prove audit-off mode")
    for call in summary["calls"]:
        if call.get("audit_shadow_ns", 0) != 0 or call.get("audit_shadow_edges", 0) != 0:
            raise ValueError(f"{summary['name']}: audit shadow work is present in a profile call")


def _max_profile_metrics(calls: list[dict]) -> dict:
    return {
        "max_call_single_body_cache_bytes": max(c["max_body_cache_capacity_bytes"] for c in calls),
        "max_call_summed_body_cache_bytes": max(c["summed_body_cache_capacity_bytes"] for c in calls),
        "max_call_scalar_geometry_rebuilds": max(c.get("sum_body_scalar_geometry_rebuilds", 0) for c in calls),
        "max_call_working_shape_capacity_bytes": max(c.get("max_body_working_shape_capacity_bytes", 0) for c in calls),
        "max_call_scratch_growth_bytes": max(c.get("max_body_scratch_growth_bytes", 0) for c in calls),
    }


def reduce_capture_workload(summary: dict) -> dict:
    """Report captured profile work per call, independent of the number of repeats."""
    _validate_profile_calls(summary)
    sample_count = len(summary["calls"])
    totals = {
        key: sum(_call_work(call, key) for call in summary["calls"])
        for key, _ in ARMS
    }
    maxima = {
        key: max(_call_work(call, key) for call in summary["calls"])
        for key, _ in ARMS
    }
    return {
        "name": summary["name"],
        "run_id": summary["profile_run"]["run_id"],
        "capture_identity": summary["profile_run"]["capture_identity"],
        "source_revision": summary["profile_run"]["source_revision"],
        "profile_samples": sample_count,
        "captured_calls": summary["profile_run"]["captured_call_count"],
        "repeats_per_call": summary["profile_run"]["profile_repeats"],
        "mean_profiled_work_seconds_per_call": {
            key: ns / sample_count / 1e9 for key, ns in totals.items()
        },
        "max_profiled_work_seconds_per_call": {
            key: ns / 1e9 for key, ns in maxima.items()
        },
        **_max_profile_metrics(summary["calls"]),
    }


def reduce_workload(summary: dict, base_dir: Path) -> dict:
    build = summary["profile_run"]
    if build.get("run_kind") == "bench":
        raise ValueError(f"{summary['name']}: captured-kernel profiles cannot use a whole-march denominator")
    if not isinstance(build.get("march_timings"), list) or len(build["march_timings"]) != 1:
        raise ValueError(f"{summary['name']}: whole-march profile must contain exactly one candidate march")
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
        _validate_timing_matches_profile(summary, filename, data, base_dir,
                                         build.get("capture_identity"), build.get("controls"))
    repeat_groups = {"denominator": {"median": baseline, "spread": noise, "runs": baseline_runs}}
    for label, files in summary.get("additional_repeat_groups", {}).items():
        median, spread, runs = _timing_group(files, base_dir)
        for filename in files:
            data = json.loads((base_dir / filename).read_text())
            _validate_timing_matches_profile(summary, filename, data, base_dir,
                                             build.get("capture_identity"), build.get("controls"))
        repeat_groups[label] = {"median": median, "spread": spread, "runs": runs}
    max_noise = max(group["spread"] for group in repeat_groups.values())
    totals = {key: 0 for key, _ in ARMS}
    for call in summary["calls"]:
        for key, _ in ARMS:
            totals[key] += _call_work(call, key)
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
        **_max_profile_metrics(summary["calls"]),
    }


def capture_table_rows(results: list[dict]) -> list[tuple[str, str, float, float]]:
    """Return per-arm values without adding overlapping profile intervals."""
    return [
        (
            result["name"], label,
            result["mean_profiled_work_seconds_per_call"][key],
            result["max_profiled_work_seconds_per_call"][key],
        )
        for result in results
        for key, label in ARMS
    ]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("summary", type=Path, help="committed profile-call-summary.json")
    parser.add_argument("--json", action="store_true", help="print machine-readable JSON")
    args = parser.parse_args()
    data = json.loads(args.summary.read_text())
    if data.get("schema") != 3:
        raise SystemExit("unsupported profile summary schema")
    run_kinds = {workload["profile_run"].get("run_kind") for workload in data["workloads"]}
    if run_kinds == {"bench"}:
        results = [reduce_capture_workload(workload) for workload in data["workloads"]]
        if args.json:
            print(json.dumps(results, indent=2))
            return
        print("| Workload | Profile arm | Mean work/call (s) | Max measured arm interval/call (s) |")
        print("|---|---|---:|---:|")
        for result in results:
            for _, label, mean_s, max_s in capture_table_rows([result]):
                print(f"| {result['name']} | {label} | {mean_s:.6f} | {max_s:.6f} |")
        return
    if "bench" in run_kinds:
        raise SystemExit("cannot mix captured-kernel and full-march profiles")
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
