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
CALL_DONE_RE = re.compile(
    r"^MANTLE_BLOOM_ICE_PROFILE call_done plastic_bodies=(\d+) setup_record=(true|false)$"
)
BODY_RE = re.compile(r"\[ice-profile-body\] body=(\d+) nodes=(\d+) PlasticProfile \{(.*)\}")
OUTER_FIELD_RE = re.compile(r"([a-z][a-z0-9_]*)=(\d+)")
RUN_RE = re.compile(r"^MANTLE_BLOOM_ISSUE1303_PROFILE_RUN (\{.*\})$")
STEP_RE = re.compile(r"^MANTLE_BLOOM_ISSUE1303_STEP_(START|END) run_id=([a-f0-9]+) index=(\d+)$")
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
OPTIMIZED_CACHE_ARMS = {"C", "CL", "CLE", "CLF", "CLEF", "CLS", "CLR", "CLSR"}
REPAIR_ARMS = {"CLR", "CLSR"}
SPECULATIVE_ARMS = {"CLE", "CLEF"}
SPECULATION_PROFILE_FIELDS = {
    "speculative_batches",
    "speculative_predictions",
    "speculative_consumed",
    "speculative_wasted",
    "speculative_cache_suppressed",
    "speculative_single_worker_suppressed",
    "speculative_suppressed_batches",
    "speculative_shape_builds",
    "speculative_consumed_rebuilt",
    "speculative_ns",
}
BAND_ARMS = {"CLF", "CLEF"}
BAND_PROFILE_FIELDS = {
    "speculative_band_suppressed",
    "band_materialization_requests",
    "band_materialized_rows",
    "band_materialized_edges",
    "band_initial_deferred_edges",
    "band_full_fallbacks",
    "band_materialization_ns",
}
FIRST_PASS_PROFILE_FIELDS = {
    "first_pass_floating_trials",
    "first_pass_floating_ns",
    "first_pass_nonfloating_trials",
    "first_pass_nonfloating_ns",
}
REPAIR_PROFILE_FIELDS = {
    "profiles",
    "repair_attempts",
    "repair_successes",
    "repair_full_fallbacks",
    "repair_fallback_unsafe",
    "repair_fallback_audit_forced",
    "repair_unsafe_missing_source",
    "repair_unsafe_nonfinite_margin",
    "repair_nonpositive_step_observations",
    "repair_unsafe_nonfinite_candidate",
    "repair_unsafe_noncausal_candidate",
    "repair_unsafe_settled_improvement",
    "repair_unsafe_signed_zero_tie",
    "repair_unsafe_unclassified",
    "repair_unsafe_depth_clip",
    "repair_depth_clipped_nodes",
    "repair_fallback_unsupported_graph",
    "repair_fallback_oversized_region",
    "repair_fallback_mid_sweep",
    "repair_prepare_ns",
    "repair_local_sweep_ns",
    "repair_aborted_sweep_ns",
    "repair_fallback_sweep_ns",
    "repair_invalidated_nodes",
    "repair_invalidated_settled_nodes",
    "repair_exterior_reopened_nodes",
    "repair_boundary_checks",
    "repair_outside_improvements",
    "repair_alternative_witnesses",
    "repair_causal_failures",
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
        "run_kind": profile_run.get("run_kind"),
        "source_revision": build.get("source_revision"),
        "rust_source_tree_sha256": build.get("rust_source_tree_sha256"),
        "extension_sha256": build.get("extension_sha256"),
        "selected_arm": build.get("selected_arm"),
        "capture_identity": run.get("capture_identity"),
    }
    if profile_run != expected_identity or profile_run.get("run_kind") not in ("bench", "digest"):
        raise ValueError(f"{run_path}: profile stream identity does not match benchmark build/capture")
    if not isinstance(run.get("capture_identity"), str) or not run["capture_identity"]:
        raise ValueError(f"{run_path}: missing profile capture identity")
    if type(runtime.get("profile_call_count")) is not int or runtime["profile_call_count"] < 0:
        raise ValueError(f"{run_path}: missing expected profile call count")
    if profile_run["run_kind"] == "bench":
        expected_count = len(run.get("step_ice", [])) * run.get("repeat", 0)
        if expected_count != runtime["profile_call_count"]:
            raise ValueError(f"{run_path}: benchmark profile call count is inconsistent")
    elif not runtime.get("timing_only", False):
        if "counts" not in run or run["counts"].get("step_ice") != runtime["profile_call_count"]:
            raise ValueError(f"{run_path}: digest profile call count is inconsistent")


def _validate_completed_profile_call(
    path: Path, outer: dict | None, bodies: list[dict], plastic_body_count: int | None,
    setup_record_emitted: bool | None,
) -> None:
    if plastic_body_count is None:
        raise ValueError(f"{path}: Rust call has no explicit completion summary")
    if setup_record_emitted is None:
        raise ValueError(f"{path}: Rust completion summary omits setup-record status")
    if setup_record_emitted != (outer is not None):
        raise ValueError(f"{path}: Rust setup-record status does not match outer profile")
    if plastic_body_count != len(bodies):
        raise ValueError(f"{path}: Rust completion body count does not match body profiles")
    if outer is not None and outer.get("plastic_bodies") != len(bodies):
        raise ValueError(f"{path}: body profile count does not match Rust call")
    if outer is None and bodies:
        raise ValueError(f"{path}: body profiles have no matching Rust call summary")


def validate_profile_stream(path: Path, run: dict, run_path: Path) -> list[tuple[dict | None, list[dict]]]:
    markers = []
    records: list[tuple[dict | None, list[dict]]] = []
    current_index = None
    bodies: list[dict] = []
    outer = None
    plastic_body_count = None
    setup_record_emitted = None
    expected_id = run["profile_run"]["run_id"]
    for line in path.read_text().splitlines():
        match = RUN_RE.match(line)
        if match:
            markers.append(json.loads(match.group(1)))
            continue
        step_match = STEP_RE.match(line)
        if step_match:
            stage, run_id, index_text = step_match.groups()
            index = int(index_text)
            if run_id != expected_id:
                raise ValueError(f"{path}: profile call belongs to a different run")
            if stage == "START":
                if current_index is not None or index != len(records):
                    raise ValueError(f"{path}: profile call sequence is incomplete or out of order")
                current_index = index
                bodies = []
                outer = None
                plastic_body_count = None
                setup_record_emitted = None
            else:
                if current_index != index:
                    raise ValueError(f"{path}: profile call end has no matching start")
                _validate_completed_profile_call(
                    path, outer, bodies, plastic_body_count, setup_record_emitted,
                )
                records.append((outer, bodies))
                current_index = None
                bodies = []
                outer = None
                plastic_body_count = None
                setup_record_emitted = None
            continue
        completion_match = CALL_DONE_RE.search(line)
        if completion_match:
            if current_index is None or plastic_body_count is not None:
                raise ValueError(f"{path}: Rust completion summary is outside or duplicated")
            plastic_body_count = int(completion_match.group(1))
            setup_record_emitted = completion_match.group(2) == "true"
            continue
        body_match = BODY_RE.search(line)
        if body_match:
            if current_index is None or outer is not None:
                raise ValueError(f"{path}: body profile is outside its Rust call")
            body_id = int(body_match.group(1))
            if any(body["body"] == body_id for body in bodies):
                raise ValueError(f"{path}: duplicate Rust body ID {body_id} in profile call")
            body = parse_fields(body_match.group(3))
            body["body"] = body_id
            body["domain_nodes"] = int(body_match.group(2))
            bodies.append(body)
            continue
        outer_match = OUTER_RE.search(line)
        if outer_match:
            if current_index is None or outer is not None:
                raise ValueError(f"{path}: Rust call summary is outside or duplicated")
            outer = {name: int(value) for name, value in OUTER_FIELD_RE.findall(outer_match.group(1))}
    if len(markers) != 1 or markers[0] != run["profile_run"]:
        raise ValueError(f"{path}: profile stream identity does not match {run_path}")
    if current_index is not None:
        raise ValueError(f"{path}: truncated profile call {current_index}")
    expected_count = run["runtime"]["profile_call_count"]
    if len(records) != expected_count:
        raise ValueError(f"{path}: expected {expected_count} complete profile calls, found {len(records)}")
    return records


def validate_speculation_profiles(path: Path, bodies: list[dict], expected_arm: str) -> None:
    if expected_arm not in SPECULATIVE_ARMS:
        return
    for body in bodies:
        missing = SPECULATION_PROFILE_FIELDS - body.keys()
        if missing:
            raise ValueError(
                f"{path}: body {body['body']} is missing speculative profile counters: "
                f"{', '.join(sorted(missing))}"
            )
        if body["speculative_predictions"] != (
            body["speculative_consumed"] + body["speculative_wasted"]
        ):
            raise ValueError(
                f"{path}: body {body['body']} speculative results do not reconcile"
            )
        if body["speculative_shape_builds"] != body["speculative_predictions"]:
            raise ValueError(f"{path}: body {body['body']} speculative build count does not reconcile")
        if body["speculative_consumed_rebuilt"] > body["speculative_consumed"]:
            raise ValueError(f"{path}: body {body['body']} speculative rebuild count exceeds consumption")


def validate_band_profiles(path: Path, bodies: list[dict], expected_arm: str) -> None:
    if expected_arm not in BAND_ARMS:
        return
    for body in bodies:
        missing = BAND_PROFILE_FIELDS - body.keys()
        if missing:
            raise ValueError(
                f"{path}: body {body['body']} is missing band profile counters: "
                f"{', '.join(sorted(missing))}"
            )


def extract(path: Path, name: str, timings: list[str], run_path: Path, expected_arm: str = "R") -> dict:
    run = json.loads(run_path.read_text())
    validate_profile_run(run, run_path, expected_arm)
    profile_records = validate_profile_stream(path, run, run_path)
    calls = []
    def finish_call(outer: dict | None, bodies: list[dict]) -> None:
        if any(body.get("shadow_ns", 0) != 0 or body.get("shadow_edges", 0) != 0 for body in bodies):
            raise ValueError(f"{path}: audit shadow data present in audit-off profile")
        if expected_arm in OPTIMIZED_CACHE_ARMS:
            for body in bodies:
                body_id = body["body"]
                missing = C_PROFILE_FIELDS - body.keys()
                if missing:
                    raise ValueError(
                        f"{path}: body {body_id} is missing {expected_arm}-specific profile counters: "
                        f"{', '.join(sorted(missing))}"
                    )
        validate_speculation_profiles(path, bodies, expected_arm)
        validate_band_profiles(path, bodies, expected_arm)
        first_pass_availability = []
        if expected_arm in REPAIR_ARMS:
            for body in bodies:
                body_id = body["body"]
                missing = REPAIR_PROFILE_FIELDS - body.keys()
                if missing == {"repair_unsafe_signed_zero_tie"}:
                    body["repair_unsafe_signed_zero_tie"] = 0
                    missing.clear()
                first_pass_present = FIRST_PASS_PROFILE_FIELDS & body.keys()
                if not first_pass_present:
                    first_pass_availability.append(False)
                elif first_pass_present != FIRST_PASS_PROFILE_FIELDS:
                    raise ValueError(
                        f"{path}: body {body_id} has a partial set of first-pass repair counters: "
                        f"{', '.join(sorted(FIRST_PASS_PROFILE_FIELDS - first_pass_present))}"
                    )
                else:
                    first_pass_availability.append(True)
                if missing:
                    raise ValueError(
                        f"{path}: body {body_id} is missing {expected_arm}-specific repair counters: "
                        f"{', '.join(sorted(missing))}"
                    )
                if body["repair_attempts"] != body["repair_successes"] + body["repair_full_fallbacks"]:
                    raise ValueError(f"{path}: body {body_id} repair attempt outcomes do not reconcile")
                if first_pass_availability[-1]:
                    first_pass_trials = (
                        body["first_pass_floating_trials"] + body["first_pass_nonfloating_trials"]
                    )
                    if first_pass_trials != body["profiles"]:
                        raise ValueError(
                            f"{path}: body {body_id} first-pass trial counters do not reconcile with shape builds"
                        )
                reason_total = sum(body[field] for field in (
                    "repair_fallback_unsafe",
                    "repair_fallback_audit_forced",
                    "repair_fallback_unsupported_graph",
                    "repair_fallback_oversized_region",
                    "repair_fallback_mid_sweep",
                ))
                if reason_total != body["repair_full_fallbacks"]:
                    raise ValueError(f"{path}: body {body_id} fallback reasons do not reconcile")
                unsafe_cause_total = sum(body[field] for field in (
                    "repair_unsafe_missing_source",
                    "repair_unsafe_nonfinite_margin",
                    "repair_unsafe_nonfinite_candidate",
                    "repair_unsafe_noncausal_candidate",
                    "repair_unsafe_settled_improvement",
                    "repair_unsafe_signed_zero_tie",
                    "repair_unsafe_unclassified",
                    "repair_unsafe_depth_clip",
                ))
                if unsafe_cause_total != body["repair_fallback_unsafe"]:
                    raise ValueError(f"{path}: body {body_id} unsafe causes do not reconcile")
            if first_pass_availability and any(first_pass_availability) and not all(first_pass_availability):
                raise ValueError(f"{path}: first-pass repair counters are present for only some bodies")
        workers = outer.get("rayon_workers", 0) if outer else 0
        per_body = [arm_work(body) for body in bodies]
        repair_fields = sorted(
            REPAIR_PROFILE_FIELDS
            | (FIRST_PASS_PROFILE_FIELDS if first_pass_availability and all(first_pass_availability) else set())
        )
        repair_by_body = [
            {"body": body["body"], "domain_nodes": body["domain_nodes"],
             **{field: body[field] for field in repair_fields}}
            for body in bodies
        ] if expected_arm in REPAIR_ARMS else []
        largest_repair_body = max(repair_by_body, key=lambda row: row["domain_nodes"], default=None)
        other_repair_bodies = [row for row in repair_by_body if row is not largest_repair_body]
        keys = per_body[0] if per_body else {
            "cache_duplicate_budget": 0, "allocation_copy": 0, "cache_retention_insert": 0,
            "lazy_rate": 0, "sparse_linear": 0, "repair_later_seed_heap": 0,
            "speculation_shape": 0,
        }
        calls.append({
            "solve_wall_ns": outer.get("solve_us", 0) * 1000 if outer else 0,
            "domain_gather_ns": outer.get("domain_gather_us", 0) * 1000 if outer else 0,
            "rayon_workers": workers,
            "body_count": len(bodies),
            "first_pass": ({
                "floating_trials": sum(b.get("first_pass_floating_trials", 0) for b in bodies),
                "floating_ns": sum(b.get("first_pass_floating_ns", 0) for b in bodies),
                "nonfloating_trials": sum(b.get("first_pass_nonfloating_trials", 0) for b in bodies),
                "nonfloating_ns": sum(b.get("first_pass_nonfloating_ns", 0) for b in bodies),
            } if expected_arm not in REPAIR_ARMS or not first_pass_availability or all(first_pass_availability) else None),
            "total_domain_nodes": sum(b["domain_nodes"] for b in bodies),
            "max_body_domain_nodes": max((b["domain_nodes"] for b in bodies), default=0),
            "sum_body_repair_invalidated_nodes": sum(b.get("repair_invalidated_nodes", 0) for b in bodies),
            "sum_body_repair_invalidated_settled_nodes": sum(
                b.get("repair_invalidated_settled_nodes", 0) for b in bodies
            ),
            "sum_body_repair_exterior_reopened_nodes": sum(
                b.get("repair_exterior_reopened_nodes", 0) for b in bodies
            ),
            "sum_body_repair_boundary_checks": sum(b.get("repair_boundary_checks", 0) for b in bodies),
            "sum_body_repair_alternative_witnesses": sum(
                b.get("repair_alternative_witnesses", 0) for b in bodies
            ),
            "sum_body_repair_causal_failures": sum(
                b.get("repair_causal_failures", 0) for b in bodies
            ),
            "repair_by_body": repair_by_body,
            "repair_totals": {
                field: sum(row[field] for row in repair_by_body)
                for field in repair_fields
            } if expected_arm in REPAIR_ARMS else {},
            "repair_largest_domain_body": largest_repair_body,
            "repair_other_body_totals": {
                field: sum(row[field] for row in other_repair_bodies)
                for field in repair_fields
            } if expected_arm in REPAIR_ARMS else {},
            "speculation_totals": {
                field: sum(body[field] for body in bodies)
                for field in sorted(SPECULATION_PROFILE_FIELDS)
            } if expected_arm in SPECULATIVE_ARMS else {},
            "band_totals": {
                field: sum(body[field] for body in bodies)
                for field in sorted(BAND_PROFILE_FIELDS)
            } if expected_arm in BAND_ARMS else {},
            "body_sum_ns": {key: sum(row[key] for row in per_body) for key in keys},
            "max_body_ns": {key: max((row[key] for row in per_body), default=0) for key in keys},
            "speculation_critical_path_ns": speculation_critical_path_ceiling(
                per_body, outer.get("solve_us", 0) * 1000 if outer else 0,
            ),
            "max_body_cache_capacity_bytes": max((b["peak_shape_capacity_bytes"] for b in bodies), default=0),
            "summed_body_cache_capacity_bytes": sum(b["peak_shape_capacity_bytes"] for b in bodies),
            "max_body_scalar_geometry_rebuilds": max(b["scalar_geometry_rebuilds"] for b in bodies)
                if expected_arm in OPTIMIZED_CACHE_ARMS and bodies else
                max((b.get("scalar_geometry_rebuilds", 0) for b in bodies), default=0),
            "sum_body_scalar_geometry_rebuilds": sum(b["scalar_geometry_rebuilds"] for b in bodies)
                if expected_arm in OPTIMIZED_CACHE_ARMS else sum(b.get("scalar_geometry_rebuilds", 0) for b in bodies),
            "sum_body_budget_cache_hits": sum(b["budget_cache_hits"] for b in bodies)
                if expected_arm in OPTIMIZED_CACHE_ARMS else sum(b.get("budget_cache_hits", 0) for b in bodies),
            "sum_body_budget_reductions": sum(b["budget_reductions"] for b in bodies)
                if expected_arm in OPTIMIZED_CACHE_ARMS else sum(b.get("budget_reductions", 0) for b in bodies),
            "sum_body_final_budget_cache_hits": sum(b["final_budget_cache_hits"] for b in bodies)
                if expected_arm in OPTIMIZED_CACHE_ARMS else sum(b.get("final_budget_cache_hits", 0) for b in bodies),
            "sum_body_final_budget_reductions": sum(b["final_budget_reductions"] for b in bodies)
                if expected_arm in OPTIMIZED_CACHE_ARMS else sum(b.get("final_budget_reductions", 0) for b in bodies),
            "sum_scalar_geometry_rebuilds_by_phase": [
                sum(b.get("scalar_geometry_rebuilds_by_phase", [0] * 6)[i] for b in bodies)
                for i in range(6)
            ],
            "max_body_working_shape_capacity_bytes": max(
                (b.get("peak_working_shape_capacity_bytes", 0) for b in bodies), default=0
            ),
            "max_body_scratch_growth_bytes": max(
                (b.get("peak_scratch_growth_bytes", 0) for b in bodies), default=0
            ),
            "audit_shadow_ns": sum(b.get("shadow_ns", 0) for b in bodies),
            "phase_shape_builds": [sum(b["profiles_by_phase"][i] for b in bodies) for i in range(6)],
        })
    for outer, bodies in profile_records:
        finish_call(outer, bodies)
    return {
        "name": name,
        "profile_source_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "profile_mode": {"profile": True, "audit": False},
        "baseline_timing_files": timings,
        "profile_run": {
            "run_id": run["profile_run"]["run_id"],
            "run_kind": run["profile_run"]["run_kind"],
            "capture_identity": run["capture_identity"],
            "profile_call_count": run["runtime"]["profile_call_count"],
            "captured_call_count": len(run.get("step_ice", [])),
            "profile_repeats": run.get("repeat"),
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
    parser.add_argument("--arm", choices=("R", *sorted(OPTIMIZED_CACHE_ARMS)), default="R")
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
