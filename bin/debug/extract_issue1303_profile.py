#!/usr/bin/env python3
"""Extract reproducible per-call work from four #1303 audit-off profile logs.

Usage:
    backend/.venv/bin/python bin/debug/extract_issue1303_profile.py \
      --young /private/captures/young.log --mature /private/captures/mature.log \
      --seed30-historical /private/captures/historical.log \
      --seed30-density4 /private/captures/d4.log \
      --output analysis/issue1303/profile-call-summary.json

Each input is one full-step `MANTLE_BLOOM_ICE_PROFILE=1` run with
`MANTLE_BLOOM_ICE_AUDIT=0`. It parses every `[ice-profile-body]` record and its matching
outer `MANTLE_BLOOM_ICE_PROFILE setup_us=...` record. Formulas are explicit below: budget
work is `budget_ns`; endpoint geometry is phase 2 + 5 shape time; lazy rates are
`unupgraded_rate_ns`; sparse linear work is scratch reset + clip + flotation check + volume
reduction; repair is `later_heap_ns`; speculation is hint + extent + bracket shape time
(phases 0 + 1 + 3). The audit shadow pass is excluded by the run mode. The summary retains
body sums and the sum of the largest `rayon_workers` body values per call so the reducer can
cap the parallel work estimate by measured solve wall time.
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
        "cache_budget": body["budget_ns"],
        "cache_endpoint_shape": phases[2] + phases[5],
        "lazy_rate": body["unupgraded_rate_ns"],
        "sparse_linear": (body["scratch_reset_ns"] + body["clip_ns"]
                          + body["flotation_check_ns"] + body["volume_reduction_ns"]),
        "repair_later_heap": body["later_heap_ns"],
        "speculation_shape": phases[0] + phases[1] + phases[3],
    }


def extract(path: Path, name: str, timings: list[str]) -> dict:
    calls = []
    bodies = []
    def finish_call(outer: dict) -> None:
        nonlocal bodies
        if not bodies:
            raise ValueError(f"{path}: outer profile record has no body profiles")
        workers = outer["rayon_workers"]
        per_body = [arm_work(body) for body in bodies]
        keys = per_body[0]
        calls.append({
            "solve_wall_ns": outer["solve_us"] * 1000,
            "domain_gather_ns": outer["domain_gather_us"] * 1000,
            "rayon_workers": workers,
            "body_count": len(bodies),
            "body_sum_ns": {key: sum(row[key] for row in per_body) for key in keys},
            "worker_upper_ns": {
                key: sum(sorted((row[key] for row in per_body), reverse=True)[:workers])
                for key in keys
            },
            "max_body_cache_capacity_bytes": max(b["peak_shape_capacity_bytes"] for b in bodies),
            "summed_body_cache_capacity_bytes": sum(b["peak_shape_capacity_bytes"] for b in bodies),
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
        "calls": calls,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--young", type=Path, required=True)
    parser.add_argument("--mature", type=Path, required=True)
    parser.add_argument("--seed30-historical", type=Path, required=True)
    parser.add_argument("--seed30-density4", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    specs = [
        ("Young Density-4", args.young, "young"),
        ("Mature replacement", args.mature, "mature"),
        ("Seed-30 historical", args.seed30_historical, "seed30-original"),
        ("Seed-30 Density-4", args.seed30_density4, "seed30-d4"),
    ]
    workloads = []
    for name, path, key in specs:
        timings = [f"reference-noise-{key}-round{i}.json" for i in range(1, 4)]
        workload = extract(path, name, timings)
        if key == "seed30-original":
            workload["baseline_timing_files"] = [f"reference-noise-seed30-original-round{i}.json" for i in range(1, 4)]
        elif key == "seed30-d4":
            workload["baseline_timing_files"] = [f"reference-noise-seed30-d4-round{i}.json" for i in range(1, 4)]
        if key in ("young", "mature"):
            workload["additional_repeat_groups"] = {
                "origin-main-583-baseline": [f"reference-noise-{key}-round{i}.json" for i in range(1, 4)],
                "origin-main-704-baseline": [f"r_vs_baseline-{key}-round{i}-base.json" for i in range(1, 4)],
                "candidate-R-704": [f"r_vs_baseline-{key}-round{i}-r.json" for i in range(1, 4)],
            }
            workload["denominator_timing_files"] = workload["additional_repeat_groups"]["origin-main-704-baseline"]
        else:
            workload["denominator_timing_files"] = workload["baseline_timing_files"]
        workloads.append(workload)
    args.output.write_text(json.dumps({"schema": 2, "workloads": workloads}, separators=(",", ":")) + "\n")
    print(f"wrote {len(workloads)} workloads / {sum(len(w['calls']) for w in workloads)} calls to {args.output}")


if __name__ == "__main__":
    main()
