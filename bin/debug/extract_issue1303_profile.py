#!/usr/bin/env python3
"""Extract reproducible per-call work from four #1303 audit-off profile logs.

Usage:
    backend/.venv/bin/python bin/debug/extract_issue1303_profile.py \
      --young /private/captures/young.log --mature /private/captures/mature.log \
      --seed30-historical /private/captures/historical.log \
      --seed30-density4 /private/captures/d4.log \
      --young-run /private/captures/young.json --mature-run /private/captures/mature.json \
      --seed30-historical-run /private/captures/historical.json \
      --seed30-density4-run /private/captures/d4.json \
      --output analysis/issue1303/profile-call-summary.json

Each input is one full-step `MANTLE_BLOOM_ICE_PROFILE=1` run with
`MANTLE_BLOOM_ICE_AUDIT=0`. It parses every `[ice-profile-body]` record and its matching
outer `MANTLE_BLOOM_ICE_PROFILE setup_us=...` record. Formulas are explicit below: cache
work separates repeated budget requests, shape-array allocation/copying, and cache retention
insertion; lazy rates are
`unupgraded_rate_ns`; sparse linear work is scratch reset + clip + flotation check + volume
reduction; repair is `later_heap_ns` (pass seed plus heap propagation); speculation is hint + extent + bracket shape time
(phases 0 + 1 + 3). The audit shadow pass is excluded by the run mode. The summary retains
body sums and the sum of the largest `rayon_workers` body values per call so the reducer can
cap total worker effort by measured solve wall time. Speculation uses the dominant body's
hint/extent/bracket shape effort, capped by solve wall time, as a conservative critical-path
opportunity bound even after short bodies release their workers.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import re
from pathlib import Path


FIELD_RE = re.compile(r"([a-z][a-z0-9_]*): (\[[^\]]*\]|[^,}]+)")
OUTER_RE = re.compile(r"MANTLE_BLOOM_ICE_PROFILE (setup_us=.*)")
BODY_RE = re.compile(r"\[ice-profile-body\] body=(\d+) nodes=(\d+) PlasticProfile \{(.*)\}")
OUTER_FIELD_RE = re.compile(r"([a-z][a-z0-9_]*)=(\d+)")
RUN_RE = re.compile(r"^MANTLE_BLOOM_ISSUE1303_PROFILE_RUN (\{.*\})$")
C_PROFILE_FIELDS = {
    "unupgraded_rate_ns",
    "scalar_geometry_rebuilds",
    "scalar_geometry_rebuilds_by_phase",
    "budget_cache_hits",
    "budget_reductions",
    "final_budget_cache_hits",
    "final_budget_reductions",
    "peak_working_shape_capacity_bytes",
    "peak_scratch_growth_bytes",
}


def parse_fields(text: str) -> dict:
    fields = {}
    for name, raw in FIELD_RE.findall(text):
        value = raw.strip()
        if value.startswith("["):
            fields[name] = ast.literal_eval(value)
        elif value in ("true", "false"):
            fields[name] = value == "true"
        else:
            fields[name] = int(value)
    return fields


def arm_work(body: dict) -> dict[str, int]:
    phases = body["shape_ns_by_phase"]
    return {
        "cache_duplicate_budget": body["repeated_budget_ns"],
        "allocation_copy": body["allocation_ns"] + body["copy_ns"] + body["cache_setup_ns"],
        "cache_retention_insert": body["retention_insert_ns"],
        "lazy_rate": body["unupgraded_rate_ns"],
        "sparse_linear": (body["scratch_reset_ns"] + body["clip_ns"]
                          + body["flotation_check_ns"] + body["volume_reduction_ns"]),
        "repair_later_seed_heap": body["later_heap_ns"],
        "speculation_shape": phases[0] + phases[1] + phases[3],
    }


def speculation_critical_path_ceiling(per_body: list[dict], solve_wall_ns: int) -> int:
    """Bound dominant-body probe effort by the elapsed solve wall time."""
    return min(max((row["speculation_shape"] for row in per_body), default=0), solve_wall_ns)


def validate_profile_run(run: dict, run_path: Path, expected_arm: str = "R") -> None:
    runtime = run.get("runtime")
    if (
        not isinstance(runtime, dict)
        or runtime.get("profile_enabled") is not True
        or runtime.get("audit_enabled") is not False
    ):
        raise ValueError(f"{run_path}: expected profile enabled with audit disabled")
    if run.get("build", {}).get("selected_arm") != expected_arm:
        raise ValueError(f"{run_path}: expected the {expected_arm} implementation")
    profile_run = run.get("profile_run")
    if not isinstance(profile_run, dict) or not profile_run.get("run_id"):
        raise ValueError(f"{run_path}: missing profile stream identity")
    build = run["build"]
    expected_identity = {
        "run_id": profile_run["run_id"],
        "source_revision": build.get("source_revision"),
        "rust_source_tree_sha256": build.get("rust_source_tree_sha256"),
        "extension_sha256": build.get("extension_sha256"),
        "selected_arm": build.get("selected_arm"),
        "capture_identity": run.get("capture_identity"),
    }
    if profile_run != expected_identity:
        raise ValueError(f"{run_path}: profile stream identity does not match benchmark build/capture")


def validate_profile_stream(path: Path, run: dict, run_path: Path, expected_arm: str) -> None:
    markers = []
    for line in path.read_text().splitlines():
        match = RUN_RE.match(line)
        if match:
            markers.append(json.loads(match.group(1)))
    if len(markers) != 1 or markers[0] != run["profile_run"]:
        raise ValueError(f"{path}: profile stream identity does not match {run_path}")


def extract(path: Path, name: str, timings: list[str], run_path: Path, expected_arm: str = "R") -> dict:
    run = json.loads(run_path.read_text())
    validate_profile_run(run, run_path, expected_arm)
    validate_profile_stream(path, run, run_path, expected_arm)
    calls = []
    bodies = []
    def finish_call(outer: dict) -> None:
        nonlocal bodies
        if not bodies:
            raise ValueError(f"{path}: outer profile record has no body profiles")
        if any(body.get("shadow_ns", 0) != 0 or body.get("shadow_edges", 0) != 0 for body in bodies):
            raise ValueError(f"{path}: audit shadow data present in audit-off profile")
        if expected_arm in ("C", "CL"):
            for index, body in enumerate(bodies):
                missing = C_PROFILE_FIELDS - body.keys()
                if missing:
                    raise ValueError(
                        f"{path}: body {index} is missing {expected_arm}-specific profile counters: "
                        f"{', '.join(sorted(missing))}"
                    )
        workers = outer["rayon_workers"]
        per_body = [arm_work(body) for body in bodies]
        keys = per_body[0]
        calls.append({
            "solve_wall_ns": outer["solve_us"] * 1000,
            "domain_gather_ns": outer["domain_gather_us"] * 1000,
            "rayon_workers": workers,
            "body_count": len(bodies),
            "body_sum_ns": {key: sum(row[key] for row in per_body) for key in keys},
            "max_body_ns": {key: max(row[key] for row in per_body) for key in keys},
            "speculation_critical_path_ns": speculation_critical_path_ceiling(
                per_body, outer["solve_us"] * 1000,
            ),
            "max_body_cache_capacity_bytes": max(b["peak_shape_capacity_bytes"] for b in bodies),
            "summed_body_cache_capacity_bytes": sum(b["peak_shape_capacity_bytes"] for b in bodies),
            "max_body_scalar_geometry_rebuilds": max(b["scalar_geometry_rebuilds"] for b in bodies)
                if expected_arm in ("C", "CL") else max(b.get("scalar_geometry_rebuilds", 0) for b in bodies),
            "sum_body_scalar_geometry_rebuilds": sum(b["scalar_geometry_rebuilds"] for b in bodies)
                if expected_arm in ("C", "CL") else sum(b.get("scalar_geometry_rebuilds", 0) for b in bodies),
            "sum_body_budget_cache_hits": sum(b["budget_cache_hits"] for b in bodies)
                if expected_arm in ("C", "CL") else sum(b.get("budget_cache_hits", 0) for b in bodies),
            "sum_body_budget_reductions": sum(b["budget_reductions"] for b in bodies)
                if expected_arm in ("C", "CL") else sum(b.get("budget_reductions", 0) for b in bodies),
            "sum_body_final_budget_cache_hits": sum(b["final_budget_cache_hits"] for b in bodies)
                if expected_arm in ("C", "CL") else sum(b.get("final_budget_cache_hits", 0) for b in bodies),
            "sum_body_final_budget_reductions": sum(b["final_budget_reductions"] for b in bodies)
                if expected_arm in ("C", "CL") else sum(b.get("final_budget_reductions", 0) for b in bodies),
            "sum_scalar_geometry_rebuilds_by_phase": [
                sum(b.get("scalar_geometry_rebuilds_by_phase", [0] * 6)[i] for b in bodies)
                for i in range(6)
            ],
            "max_body_working_shape_capacity_bytes": max(
                b.get("peak_working_shape_capacity_bytes", 0) for b in bodies
            ),
            "max_body_scratch_growth_bytes": max(b.get("peak_scratch_growth_bytes", 0) for b in bodies),
            "audit_shadow_ns": sum(b.get("shadow_ns", 0) for b in bodies),
            "phase_shape_builds": [sum(b["profiles_by_phase"][i] for b in bodies) for i in range(6)],
        })
        bodies = []
        outer = None

    for line in path.read_text().splitlines():
        body_match = BODY_RE.search(line)
        if body_match:
            bodies.append(parse_fields(body_match.group(3)))
            continue
        outer_match = OUTER_RE.search(line)
        if outer_match:
            outer = {name: int(value) for name, value in OUTER_FIELD_RE.findall(outer_match.group(1))}
            finish_call(outer)
    if not calls:
        raise ValueError(f"{path}: no MANTLE_BLOOM_ICE_PROFILE records found")
    return {
        "name": name,
        "profile_source_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "profile_mode": {"profile": True, "audit": False},
        "baseline_timing_files": timings,
        "profile_run": {
            "source_revision": run["build"]["source_revision"],
            "rust_source_tree_sha256": run["build"]["rust_source_tree_sha256"],
            "extension_sha256": run["build"]["extension_sha256"],
            "selected_arm": run["build"]["selected_arm"],
            "controls": run["controls"],
            "march_timings": run.get("march_timings", []),
            "run_json_sha256": hashlib.sha256(run_path.read_bytes()).hexdigest(),
            "backend_dirty": run["build"].get("backend_dirty"),
        },
        "calls": calls,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--young", type=Path, required=True)
    parser.add_argument("--mature", type=Path, required=True)
    parser.add_argument("--seed30-historical", type=Path, required=True)
    parser.add_argument("--seed30-density4", type=Path, required=True)
    parser.add_argument("--young-run", type=Path, required=True)
    parser.add_argument("--mature-run", type=Path, required=True)
    parser.add_argument("--seed30-historical-run", type=Path, required=True)
    parser.add_argument("--seed30-density4-run", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--arm", choices=("R", "C", "CL"), default="R")
    args = parser.parse_args()
    specs = [
        ("Young Density-4", args.young, args.young_run, "young"),
        ("Mature replacement", args.mature, args.mature_run, "mature"),
        ("Seed-30 historical", args.seed30_historical, args.seed30_historical_run, "seed30-original"),
        ("Seed-30 Density-4", args.seed30_density4, args.seed30_density4_run, "seed30-d4"),
    ]
    workloads = []
    for name, path, run_path, key in specs:
        timings = [f"reference-noise-{key}-round{i}.json" for i in range(1, 4)]
        workload = extract(path, name, timings, run_path, args.arm)
        workload["candidate_arm"] = args.arm
        workload["denominator_timing_files"] = workload["baseline_timing_files"]
        workloads.append(workload)
    args.output.write_text(json.dumps({"schema": 3, "workloads": workloads}, separators=(",", ":")) + "\n")
    print(f"wrote {len(workloads)} workloads / {sum(len(w['calls']) for w in workloads)} calls to {args.output}")


if __name__ == "__main__":
    main()
