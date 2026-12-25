"""Regression coverage for #1303's conservative parallel-work ceiling."""

import importlib.util
import re
from pathlib import Path

import pytest


def _reducer():
    path = Path(__file__).resolve().parents[2] / "bin/debug/reduce_issue1303_profile.py"
    spec = importlib.util.spec_from_file_location("reduce_issue1303_profile", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _extractor():
    path = Path(__file__).resolve().parents[2] / "bin/debug/extract_issue1303_profile.py"
    spec = importlib.util.spec_from_file_location("extract_issue1303_profile", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _march_parity():
    path = Path(__file__).resolve().parents[2] / "bin/debug/march_parity.py"
    spec = importlib.util.spec_from_file_location("march_parity", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _profile_run(arm="C", run_kind="bench", profile_call_count=1):
    build = {
        "source_revision": "candidate-rev",
        "rust_source_tree_sha256": "tree-sha",
        "extension_sha256": "extension-sha",
        "selected_arm": arm,
    }
    capture_identity = "capture-sha"
    profile_run = {
        "run_id": "abcdef123456",
        "run_kind": run_kind,
        "source_revision": build["source_revision"],
        "rust_source_tree_sha256": build["rust_source_tree_sha256"],
        "extension_sha256": build["extension_sha256"],
        "selected_arm": arm,
        "capture_identity": capture_identity,
    }
    run = {
        "build": build,
        "controls": {"node_density": 4},
        "capture_identity": capture_identity,
        "runtime": {
            "profile_enabled": True,
            "audit_enabled": False,
            "profile_call_count": profile_call_count,
            "timing_only": run_kind == "digest",
        },
        "profile_run": profile_run,
    }
    if run_kind == "bench":
        run["step_ice"] = [{}] * profile_call_count
        run["repeat"] = 1
    else:
        run["counts"] = {"step_ice": profile_call_count}
        run["march_timings"] = []
    return run


def _profile_marker(run):
    import json

    return "MANTLE_BLOOM_ISSUE1303_PROFILE_RUN " + json.dumps(run["profile_run"], sort_keys=True)


def test_body_effort_ceiling_caps_sequential_worker_waves_by_solve_wall():
    reducer = _reducer()
    # 1,000 bodies each have 1 ms of worker effort. With ten workers, 100 sequential
    # waves take 100 ms; all body work cannot be counted as serial wall savings.
    assert reducer._body_work_ceiling(1_000_000_000, 100_000_000) == 100_000_000
    assert reducer._body_work_ceiling(50_000_000, 100_000_000) == 50_000_000


def test_speculation_ceiling_uses_dominant_body_and_caps_solve_wall():
    extractor_path = Path(__file__).resolve().parents[2] / "bin/debug/extract_issue1303_profile.py"
    spec = importlib.util.spec_from_file_location("extract_issue1303_profile", extractor_path)
    extractor = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(extractor)
    body = {
        "shape_ns_by_phase": [3, 5, 0, 7, 11, 0],
        "repeated_budget_ns": 13,
        "retention_insert_ns": 17,
        "allocation_ns": 19,
        "copy_ns": 23,
        "cache_setup_ns": 29,
        "unupgraded_rate_ns": 31,
        "scratch_reset_ns": 37,
        "clip_ns": 41,
        "flotation_check_ns": 43,
        "volume_reduction_ns": 47,
        "later_heap_ns": 53,
    }
    row = extractor.arm_work(body)
    assert extractor.speculation_critical_path_ceiling([row], 20) == 15
    assert extractor.speculation_critical_path_ceiling([row] * 10, 10) == 10


def test_profile_parser_keeps_nonfloating_first_pass_counts_and_time():
    fields = _extractor().parse_fields(
        "first_pass_floating_trials: 2, first_pass_floating_ns: 300, "
        "first_pass_nonfloating_trials: 4, first_pass_nonfloating_ns: 700"
    )
    assert fields == {
        "first_pass_floating_trials": 2,
        "first_pass_floating_ns": 300,
        "first_pass_nonfloating_trials": 4,
        "first_pass_nonfloating_ns": 700,
    }


def test_reducer_rejects_audit_shadow_work(tmp_path):
    import json

    reducer = _reducer()
    controls = {"node_density": 4}
    files = []
    for index in range(3):
        filename = f"baseline-{index}.json"
        files.append(filename)
        (tmp_path / filename).write_text(json.dumps({
            "build": {"source_revision": "base", "extension_sha256": "base-sha",
                      "selected_arm": "baseline"},
            "controls": controls,
            "march_timings": [{"wall_seconds": 10.0 + index}],
        }))
    summary = {
        "name": "audit regression",
        "profile_mode": {"profile": True, "audit": False},
        "profile_run": {"selected_arm": "R", "extension_sha256": "candidate-sha",
                        "controls": controls, "march_timings": [{"wall_seconds": 9.0}]},
        "denominator_timing_files": files,
        "calls": [{"solve_wall_ns": 1, "domain_gather_ns": 0,
                   "body_sum_ns": {key: 0 for key, _ in reducer.ARMS},
                   "speculation_idle_worker_ns": 0, "audit_shadow_ns": 1}],
    }
    with pytest.raises(ValueError, match="audit shadow work"):
        reducer.reduce_workload(summary, tmp_path)


def test_capture_reducer_reports_per_call_work_without_inflating_march_ceilings(tmp_path):
    reducer = _reducer()
    body_keys = {key: 40 for key, _ in reducer.ARMS}
    call = {
        "solve_wall_ns": 100,
        "domain_gather_ns": 10,
        "body_sum_ns": body_keys,
        "speculation_critical_path_ns": 30,
        "audit_shadow_ns": 0,
        "max_body_cache_capacity_bytes": 64,
        "summed_body_cache_capacity_bytes": 64,
        "sum_body_scalar_geometry_rebuilds": 0,
        "max_body_working_shape_capacity_bytes": 32,
        "max_body_scratch_growth_bytes": 16,
    }
    summary = {
        "name": "captured calls",
        "candidate_arm": "C",
        "profile_mode": {"profile": True, "audit": False},
        "profile_run": {
            "run_kind": "bench", "run_id": "run", "capture_identity": "capture",
            "selected_arm": "C", "extension_sha256": "extension",
            "source_revision": "source", "profile_call_count": 2,
            "captured_call_count": 1, "profile_repeats": 2,
        },
        "calls": [call, call],
    }

    first = reducer.reduce_capture_workload(summary)
    repeated = {**summary, "profile_run": {**summary["profile_run"],
                "profile_call_count": 4, "profile_repeats": 4},
                "calls": [call, call, call, call]}
    second = reducer.reduce_capture_workload(repeated)

    assert first["mean_profiled_work_seconds_per_call"]["repair_later_seed_heap"] == 40e-9
    assert second["mean_profiled_work_seconds_per_call"]["repair_later_seed_heap"] == 40e-9
    assert first["captured_calls"] == second["captured_calls"] == 1
    assert "fraction_of_march" not in first
    wrong_arm = {**summary, "profile_run": {**summary["profile_run"], "selected_arm": "CL"}}
    with pytest.raises(ValueError, match="missing candidate C profile provenance"):
        reducer.reduce_capture_workload(wrong_arm)
    missing_extension = {**summary, "profile_run": {**summary["profile_run"]}}
    missing_extension["profile_run"].pop("extension_sha256")
    with pytest.raises(ValueError, match="missing candidate C profile provenance"):
        reducer.reduce_capture_workload(missing_extension)
    with pytest.raises(ValueError, match="captured-kernel profiles cannot use a whole-march denominator"):
        reducer.reduce_workload(summary, tmp_path)


def test_capture_table_keeps_overlapping_profile_arms_separate():
    reducer = _reducer()
    result = {
        "name": "sample",
        "mean_profiled_work_seconds_per_call": {key: 1e-3 for key, _ in reducer.ARMS},
        "max_profiled_work_seconds_per_call": {key: 2e-3 for key, _ in reducer.ARMS},
    }
    rows = reducer.capture_table_rows([result])

    assert len(rows) == len(reducer.ARMS)
    assert rows[0] == ("sample", "Repeated cache budget", 1e-3, 2e-3)


def test_extractor_rejects_audit_enabled_profile_run(tmp_path):
    import json

    extractor = _extractor()
    run_path = tmp_path / "run.json"
    run_path.write_text(json.dumps({
        "runtime": {"profile_enabled": True, "audit_enabled": True},
        "build": {"selected_arm": "R"},
    }))
    with pytest.raises(ValueError, match="audit disabled"):
        extractor.extract(tmp_path / "profile.log", "workload", [], run_path)


def test_extractor_accepts_the_requested_c_profile_arm(tmp_path):
    import json

    extractor = _extractor()
    run_path = tmp_path / "run.json"
    run = _profile_run()
    run_path.write_text(json.dumps(run))
    extractor.validate_profile_run(run, run_path, "C")


def test_profile_stream_extractor_counts_body_rows_once_and_ignores_aggregate(tmp_path):
    import json

    extractor = _extractor()
    run = _profile_run(arm="C", run_kind="digest")
    run["runtime"]["timing_only"] = True
    run_path = tmp_path / "run.json"
    run_path.write_text(json.dumps(run))
    stream = tmp_path / "profile.log"
    stream.write_text("\n".join((
        _profile_marker(run),
        "MANTLE_BLOOM_ISSUE1303_STEP_START run_id=abcdef123456 index=0",
        "[ice-profile-body] body=0 nodes=7 PlasticProfile { shadow_ns: 0, shadow_edges: 0 }",
        "[ice-profile-bodies-total] PlasticProfile { shadow_ns: 0, shadow_edges: 0 }",
        "MANTLE_BLOOM_ICE_PROFILE setup_us=1 plastic_bodies=1",
        "MANTLE_BLOOM_ICE_PROFILE call_done plastic_bodies=1 setup_record=true",
        "MANTLE_BLOOM_ISSUE1303_STEP_END run_id=abcdef123456 index=0",
        "",
    )))

    records = extractor.validate_profile_stream(stream, run, run_path)

    assert len(records) == 1
    assert len(records[0][1]) == 1
    with pytest.raises(ValueError, match="expected the R implementation"):
        extractor.validate_profile_run(run, run_path, "R")


def test_speculation_profile_fields_reconcile_consumed_and_wasted_predictions(tmp_path):
    import json

    extractor = _extractor()
    run = _profile_run(arm="CLE", run_kind="digest")
    run["runtime"]["timing_only"] = True
    run_path = tmp_path / "cle-run.json"
    run_path.write_text(json.dumps(run))
    fields = {
        "shadow_ns": 0, "shadow_edges": 0,
        "unupgraded_rate_ns": 0, "scalar_geometry_rebuilds": 0,
        "scalar_geometry_rebuilds_by_phase": [0] * 6,
        "budget_cache_hits": 0, "budget_reductions": 0,
        "final_budget_cache_hits": 0, "final_budget_reductions": 0,
        "peak_working_shape_capacity_bytes": 0, "peak_scratch_growth_bytes": 0,
        "shape_ns_by_phase": [0] * 6, "repeated_budget_ns": 0,
        "allocation_ns": 0, "copy_ns": 0, "cache_setup_ns": 0,
        "retention_insert_ns": 0, "scratch_reset_ns": 0, "clip_ns": 0,
        "flotation_check_ns": 0, "volume_reduction_ns": 0, "later_heap_ns": 0,
        "profiles_by_phase": [0] * 6, "peak_shape_capacity_bytes": 0,
        "speculative_batches": 1, "speculative_predictions": 3,
        "speculative_consumed": 2, "speculative_wasted": 1,
        "speculative_cache_suppressed": 0,
        "speculative_single_worker_suppressed": 0,
        "speculative_suppressed_batches": 0,
        "speculative_shape_builds": 3,
        "speculative_consumed_rebuilt": 1,
        "speculative_ns": 12,
    }
    profile = ", ".join(f"{key}: {value!r}" for key, value in fields.items())
    stream = tmp_path / "cle-profile.log"
    stream.write_text("\n".join((
        _profile_marker(run),
        "MANTLE_BLOOM_ISSUE1303_STEP_START run_id=abcdef123456 index=0",
        f"[ice-profile-body] body=0 nodes=7 PlasticProfile {{ {profile} }}",
        "MANTLE_BLOOM_ICE_PROFILE setup_us=1 solve_us=10 plastic_bodies=1 rayon_workers=2",
        "MANTLE_BLOOM_ICE_PROFILE call_done plastic_bodies=1 setup_record=true",
        "MANTLE_BLOOM_ISSUE1303_STEP_END run_id=abcdef123456 index=0",
    )))

    result = extractor.extract(stream, "test", [], run_path, expected_arm="CLE")

    assert result["calls"][0]["speculation_totals"]["speculative_predictions"] == 3
    assert result["calls"][0]["speculation_totals"]["speculative_consumed"] == 2
    stream.write_text(stream.read_text().replace(
        "speculative_predictions: 3, speculative_consumed: 2, speculative_wasted: 1",
        "speculative_predictions: 3, speculative_consumed: 2, speculative_wasted: 0",
    ))
    with pytest.raises(ValueError, match="speculative results do not reconcile"):
        extractor.extract(stream, "test", [], run_path, expected_arm="CLE")


def test_extractor_accepts_clr_and_preserves_domain_size(tmp_path):
    import json

    extractor = _extractor()
    run = _profile_run(arm="CLR", run_kind="digest")
    run_path = tmp_path / "clr-run.json"
    run_path.write_text(json.dumps(run))
    fields = {
        "profiles": 4,
        "first_pass_floating_trials": 2, "first_pass_floating_ns": 30,
        "first_pass_nonfloating_trials": 2, "first_pass_nonfloating_ns": 70,
        "shadow_ns": 0, "shadow_edges": 0, "shape_ns_by_phase": [0] * 6,
        "repeated_budget_ns": 0, "allocation_ns": 0, "copy_ns": 0,
        "cache_setup_ns": 0, "retention_insert_ns": 0, "unupgraded_rate_ns": 0,
        "scratch_reset_ns": 0, "clip_ns": 0, "flotation_check_ns": 0,
        "volume_reduction_ns": 0, "later_heap_ns": 0, "profiles_by_phase": [0] * 6,
        "peak_shape_capacity_bytes": 0, "scalar_geometry_rebuilds": 0,
        "scalar_geometry_rebuilds_by_phase": [0] * 6, "budget_cache_hits": 0,
        "budget_reductions": 0, "final_budget_cache_hits": 0,
        "final_budget_reductions": 0, "peak_working_shape_capacity_bytes": 0,
        "peak_scratch_growth_bytes": 0,
        "repair_attempts": 3, "repair_successes": 2, "repair_full_fallbacks": 1,
        "repair_fallback_unsafe": 1, "repair_fallback_audit_forced": 0,
        "repair_fallback_unsupported_graph": 0,
        "repair_fallback_oversized_region": 0, "repair_fallback_mid_sweep": 0,
        "repair_unsafe_missing_source": 0, "repair_unsafe_nonfinite_margin": 0,
        "repair_nonpositive_step_observations": 2,
        "repair_unsafe_nonfinite_candidate": 0, "repair_unsafe_noncausal_candidate": 0,
        "repair_unsafe_settled_improvement": 0, "repair_unsafe_signed_zero_tie": 0,
        "repair_unsafe_unclassified": 0,
        "repair_unsafe_depth_clip": 1,
        "repair_depth_clipped_nodes": 3,
        "repair_prepare_ns": 10, "repair_local_sweep_ns": 20,
        "repair_aborted_sweep_ns": 30, "repair_fallback_sweep_ns": 40,
        "repair_invalidated_nodes": 4, "repair_invalidated_settled_nodes": 3,
        "repair_exterior_reopened_nodes": 1,
        "repair_boundary_checks": 5, "repair_outside_improvements": 2,
        "repair_alternative_witnesses": 0,
        "repair_causal_failures": 1,
    }
    profile = ", ".join(f"{key}: {value!r}" for key, value in fields.items())
    smaller_fields = {
        **fields,
        "profiles": 2,
        "first_pass_floating_trials": 1, "first_pass_floating_ns": 200,
        "first_pass_nonfloating_trials": 1, "first_pass_nonfloating_ns": 300,
        "repair_attempts": 1, "repair_successes": 0, "repair_full_fallbacks": 1,
        "repair_fallback_unsafe": 0, "repair_fallback_audit_forced": 0,
        "repair_fallback_mid_sweep": 1,
        "repair_unsafe_depth_clip": 0,
        "repair_unsafe_signed_zero_tie": 0,
        "repair_prepare_ns": 3, "repair_local_sweep_ns": 0,
        "repair_aborted_sweep_ns": 5, "repair_fallback_sweep_ns": 7,
    }
    smaller_profile = ", ".join(f"{key}: {value!r}" for key, value in smaller_fields.items())
    profile_log = tmp_path / "clr-profile.log"
    profile_log.write_text("\n".join((
        _profile_marker(run),
        "MANTLE_BLOOM_ISSUE1303_STEP_START run_id=abcdef123456 index=0",
        f"[ice-profile-body] body=0 nodes=7 PlasticProfile {{ {profile} }}",
        f"[ice-profile-body] body=1 nodes=3 PlasticProfile {{ {smaller_profile} }}",
        "MANTLE_BLOOM_ICE_PROFILE setup_us=1 solve_us=10 domain_gather_us=1 "
        "plastic_bodies=2 rayon_workers=1",
        "MANTLE_BLOOM_ICE_PROFILE call_done plastic_bodies=2 setup_record=true",
        "MANTLE_BLOOM_ISSUE1303_STEP_END run_id=abcdef123456 index=0",
    )))

    summary = extractor.extract(profile_log, "clr", [], run_path, "CLR")

    assert summary["calls"][0]["total_domain_nodes"] == 10
    assert summary["calls"][0]["max_body_domain_nodes"] == 7
    assert summary["calls"][0]["sum_body_repair_invalidated_nodes"] == 8
    assert summary["calls"][0]["sum_body_repair_invalidated_settled_nodes"] == 6
    assert summary["calls"][0]["sum_body_repair_exterior_reopened_nodes"] == 2
    assert summary["calls"][0]["sum_body_repair_boundary_checks"] == 10
    assert summary["calls"][0]["sum_body_repair_alternative_witnesses"] == 0
    assert summary["calls"][0]["sum_body_repair_causal_failures"] == 2
    assert summary["calls"][0]["repair_largest_domain_body"]["domain_nodes"] == 7
    assert summary["calls"][0]["repair_largest_domain_body"]["repair_prepare_ns"] == 10
    assert summary["calls"][0]["repair_largest_domain_body"]["first_pass_nonfloating_ns"] == 70
    assert summary["calls"][0]["repair_other_body_totals"]["repair_attempts"] == 1
    assert summary["calls"][0]["repair_other_body_totals"]["repair_aborted_sweep_ns"] == 5
    assert summary["calls"][0]["repair_other_body_totals"]["first_pass_nonfloating_ns"] == 300
    assert summary["calls"][0]["repair_totals"]["repair_attempts"] == 4
    assert summary["calls"][0]["repair_totals"]["repair_full_fallbacks"] == 2
    assert summary["calls"][0]["repair_totals"]["repair_unsafe_depth_clip"] == 1
    assert summary["calls"][0]["repair_totals"]["repair_nonpositive_step_observations"] == 4
    assert summary["calls"][0]["repair_totals"]["repair_depth_clipped_nodes"] == 6
    assert summary["calls"][0]["repair_totals"]["first_pass_nonfloating_trials"] == 3
    assert summary["calls"][0]["repair_totals"]["first_pass_nonfloating_ns"] == 370
    assert summary["calls"][0]["first_pass"] == {
        "floating_trials": 3,
        "floating_ns": 230,
        "nonfloating_trials": 3,
        "nonfloating_ns": 370,
    }

    noncontiguous_profile_log = tmp_path / "clr-profile-noncontiguous-body-ids.log"
    noncontiguous_profile_log.write_text(
        profile_log.read_text()
        .replace("body=0 nodes=7", "body=1 nodes=4")
        .replace("body=1 nodes=3", "body=3 nodes=12")
    )
    noncontiguous_summary = extractor.extract(
        noncontiguous_profile_log, "clr-noncontiguous", [], run_path, "CLR"
    )
    noncontiguous_call = noncontiguous_summary["calls"][0]
    assert [row["body"] for row in noncontiguous_call["repair_by_body"]] == [1, 3]
    assert noncontiguous_call["repair_largest_domain_body"]["body"] == 3
    assert noncontiguous_call["repair_largest_domain_body"]["first_pass_nonfloating_ns"] == 300
    assert noncontiguous_call["repair_other_body_totals"]["first_pass_nonfloating_ns"] == 70

    bad_noncontiguous_log = tmp_path / "clr-profile-bad-noncontiguous-body-id.log"
    bad_noncontiguous_log.write_text(
        noncontiguous_profile_log.read_text().replace(
            "first_pass_nonfloating_trials: 1", "first_pass_nonfloating_trials: 0"
        )
    )
    with pytest.raises(ValueError, match="body 3 first-pass trial counters"):
        extractor.extract(bad_noncontiguous_log, "clr-bad-body-id", [], run_path, "CLR")

    duplicate_body_id_log = tmp_path / "clr-profile-duplicate-body-id.log"
    duplicate_body_id_log.write_text(profile_log.read_text().replace("body=1 nodes=3", "body=0 nodes=3"))
    with pytest.raises(ValueError, match="duplicate Rust body ID 0"):
        extractor.extract(duplicate_body_id_log, "clr-duplicate-body", [], run_path, "CLR")

    legacy_profile_log = tmp_path / "clr-profile-before-first-pass-counters.log"
    legacy_text = profile_log.read_text()
    for key in extractor.FIRST_PASS_PROFILE_FIELDS:
        legacy_text = re.sub(rf"{key}: \d+, ", "", legacy_text)
    legacy_profile_log.write_text(legacy_text)
    legacy_summary = extractor.extract(legacy_profile_log, "clr-legacy", [], run_path, "CLR")
    assert legacy_summary["calls"][0]["first_pass"] is None
    assert "first_pass_nonfloating_ns" not in legacy_summary["calls"][0]["repair_totals"]

    partial_profile_log = tmp_path / "clr-profile-partial-first-pass-counters.log"
    partial_profile_log.write_text(
        profile_log.read_text().replace("first_pass_nonfloating_ns: 70, ", "")
    )
    with pytest.raises(ValueError, match="partial set of first-pass repair counters"):
        extractor.extract(partial_profile_log, "clr-partial", [], run_path, "CLR")

    missing_profiles_log = tmp_path / "clr-profile-without-profile-count.log"
    missing_profiles_log.write_text(profile_log.read_text().replace("profiles: 4, ", "", 1))
    with pytest.raises(ValueError, match="missing CLR-specific repair counters: profiles"):
        extractor.extract(missing_profiles_log, "clr-missing-profiles", [], run_path, "CLR")

    inconsistent_trials_log = tmp_path / "clr-profile-inconsistent-first-pass.log"
    inconsistent_trials_log.write_text(
        profile_log.read_text().replace("first_pass_nonfloating_trials: 2", "first_pass_nonfloating_trials: 1", 1)
    )
    with pytest.raises(ValueError, match="first-pass trial counters do not reconcile"):
        extractor.extract(inconsistent_trials_log, "clr-inconsistent-trials", [], run_path, "CLR")

    inconsistent_log = tmp_path / "clr-profile-inconsistent-cause.log"
    inconsistent_log.write_text(
        profile_log.read_text().replace(
            "repair_unsafe_depth_clip: 1", "repair_unsafe_depth_clip: 0", 1
        )
    )
    with pytest.raises(ValueError, match="unsafe causes do not reconcile"):
        extractor.extract(inconsistent_log, "clr-inconsistent", [], run_path, "CLR")


def test_extractor_rejects_bench_run_without_runtime_block(tmp_path):
    import json

    extractor = _extractor()
    run_path = tmp_path / "bench.json"
    run_path.write_text(json.dumps({"build": {"selected_arm": "C"}, "step_ice": []}))
    with pytest.raises(ValueError, match="profile enabled with audit disabled"):
        extractor.validate_profile_run(json.loads(run_path.read_text()), run_path, "C")


def test_extractor_rejects_mismatched_profile_log_and_bench_json(tmp_path):
    import json

    extractor = _extractor()
    run_path = tmp_path / "bench.json"
    run = _profile_run("C")
    run_path.write_text(json.dumps(run))
    mismatched = _profile_run("R")
    profile_path = tmp_path / "profile.log"
    profile_path.write_text(_profile_marker(mismatched) + "\n")

    with pytest.raises(ValueError, match="profile stream identity"):
        extractor.extract(profile_path, "mismatched", [], run_path, "C")


def test_extractor_rejects_missing_c_specific_profile_counters(tmp_path):
    import json

    extractor = _extractor()
    run_path = tmp_path / "bench.json"
    run = _profile_run("C")
    run_path.write_text(json.dumps(run))
    profile_path = tmp_path / "profile.log"
    profile_path.write_text("\n".join((
        _profile_marker(run),
        "MANTLE_BLOOM_ISSUE1303_STEP_START run_id=abcdef123456 index=0",
        "[ice-profile-body] body=0 nodes=1 PlasticProfile { shadow_ns: 0, shadow_edges: 0 }",
        "MANTLE_BLOOM_ICE_PROFILE setup_us=0 solve_us=1 domain_gather_us=0 plastic_bodies=1 rayon_workers=1",
        "MANTLE_BLOOM_ICE_PROFILE call_done plastic_bodies=1 setup_record=true",
        "MANTLE_BLOOM_ISSUE1303_STEP_END run_id=abcdef123456 index=0",
    )))

    with pytest.raises(ValueError, match="missing C-specific profile counters"):
        extractor.extract(profile_path, "missing-counters", [], run_path, "C")


def test_extractor_rejects_matching_profile_stream_with_a_missing_call(tmp_path):
    import json

    extractor = _extractor()
    run_path = tmp_path / "bench.json"
    run = _profile_run(profile_call_count=2)
    run_path.write_text(json.dumps(run))
    profile_path = tmp_path / "profile.log"
    profile_path.write_text("\n".join((
        _profile_marker(run),
        "MANTLE_BLOOM_ISSUE1303_STEP_START run_id=abcdef123456 index=0",
        "MANTLE_BLOOM_ICE_PROFILE call_done plastic_bodies=0 setup_record=false",
        "MANTLE_BLOOM_ISSUE1303_STEP_END run_id=abcdef123456 index=0",
    )))

    with pytest.raises(ValueError, match="expected 2 complete profile calls, found 1"):
        extractor.extract(profile_path, "truncated", [], run_path, "C")


def test_extractor_rejects_missing_rust_completion_summary_even_with_call_wrappers(tmp_path):
    import json

    extractor = _extractor()
    run_path = tmp_path / "bench.json"
    run = _profile_run("C")
    run_path.write_text(json.dumps(run))
    profile_path = tmp_path / "profile.log"
    profile_path.write_text("\n".join((
        _profile_marker(run),
        "MANTLE_BLOOM_ISSUE1303_STEP_START run_id=abcdef123456 index=0",
        "MANTLE_BLOOM_ISSUE1303_STEP_END run_id=abcdef123456 index=0",
    )))

    with pytest.raises(ValueError, match="Rust call has no explicit completion summary"):
        extractor.extract(profile_path, "missing-rust-summary", [], run_path, "C")


def test_extractor_rejects_missing_uniform_body_setup_profile(tmp_path):
    import json

    extractor = _extractor()
    run_path = tmp_path / "bench.json"
    run = _profile_run("C")
    run_path.write_text(json.dumps(run))
    profile_path = tmp_path / "profile.log"
    profile_path.write_text("\n".join((
        _profile_marker(run),
        "MANTLE_BLOOM_ISSUE1303_STEP_START run_id=abcdef123456 index=0",
        "MANTLE_BLOOM_ICE_PROFILE call_done plastic_bodies=0 setup_record=true",
        "MANTLE_BLOOM_ISSUE1303_STEP_END run_id=abcdef123456 index=0",
    )))

    with pytest.raises(ValueError, match="setup-record status does not match outer profile"):
        extractor.extract(profile_path, "missing-uniform-setup", [], run_path, "C")


def test_extractor_accepts_uniform_only_call_with_explicit_setup_record(tmp_path):
    import json

    extractor = _extractor()
    run_path = tmp_path / "bench.json"
    run = _profile_run("C")
    run_path.write_text(json.dumps(run))
    profile_path = tmp_path / "profile.log"
    profile_path.write_text("\n".join((
        _profile_marker(run),
        "MANTLE_BLOOM_ISSUE1303_STEP_START run_id=abcdef123456 index=0",
        "MANTLE_BLOOM_ICE_PROFILE setup_us=0 solve_us=1 domain_gather_us=0 plastic_bodies=0 rayon_workers=1",
        "MANTLE_BLOOM_ICE_PROFILE call_done plastic_bodies=0 setup_record=true",
        "MANTLE_BLOOM_ISSUE1303_STEP_END run_id=abcdef123456 index=0",
    )))

    summary = extractor.extract(profile_path, "uniform-only", [], run_path, "C")
    assert summary["calls"][0]["body_count"] == 0
    assert summary["calls"][0]["solve_wall_ns"] == 1000


def test_full_step_digest_profile_round_trips_through_extractor(tmp_path):
    import json

    extractor = _extractor()
    run_path = tmp_path / "digest.json"
    run = _profile_run(run_kind="digest")
    run_path.write_text(json.dumps(run))
    profile_path = tmp_path / "digest.log"
    profile_path.write_text("\n".join((
        _profile_marker(run),
        "MANTLE_BLOOM_ISSUE1303_STEP_START run_id=abcdef123456 index=0",
        "MANTLE_BLOOM_ICE_PROFILE call_done plastic_bodies=0 setup_record=false",
        "MANTLE_BLOOM_ISSUE1303_STEP_END run_id=abcdef123456 index=0",
    )))

    summary = extractor.extract(profile_path, "digest", [], run_path, "C")
    assert len(summary["calls"]) == 1
    assert summary["calls"][0]["body_count"] == 0
    assert summary["profile_run"]["run_id"] == run["profile_run"]["run_id"]
    assert summary["profile_run"]["capture_identity"] == run["capture_identity"]

    reducer = _reducer()
    baseline_files = []
    for index in range(3):
        filename = f"baseline-{index}.json"
        baseline_files.append(filename)
        (tmp_path / filename).write_text(json.dumps({
            "build": {"source_revision": "base", "extension_sha256": "base-sha",
                      "selected_arm": "baseline"},
            "controls": run["controls"],
            "capture_identity": run["capture_identity"],
            "runtime": {"profile_enabled": False, "audit_enabled": False},
            "march_timings": [{"wall_seconds": 10.0 + index}],
        }))
    summary["candidate_arm"] = "C"
    summary["denominator_timing_files"] = baseline_files
    summary["profile_run"]["march_timings"] = [{"wall_seconds": 12.0}]
    reduced = reducer.reduce_workload(summary, tmp_path)
    assert reduced["name"] == "digest"

    two_marches = {
        **summary,
        "profile_run": {**summary["profile_run"], "march_timings": [
            {"wall_seconds": 12.0}, {"wall_seconds": 12.0},
        ]},
    }
    with pytest.raises(ValueError, match="exactly one candidate march"):
        reducer.reduce_workload(two_marches, tmp_path)


def test_digest_disables_ice_profile_during_seed_world_opening(tmp_path, monkeypatch, capfd):
    import json
    import os
    import sys
    from types import SimpleNamespace

    parity = _march_parity()
    build = {
        "source_revision": "candidate-rev", "rust_source_tree_sha256": "tree-sha",
        "extension_sha256": "extension-sha", "selected_arm": "C",
    }
    monkeypatch.setenv("MANTLE_BLOOM_ICE_PROFILE", "1")
    monkeypatch.setenv("MANTLE_BLOOM_ICE_AUDIT", "0")

    def generate_opening_world(_args):
        if os.environ.get("MANTLE_BLOOM_ICE_PROFILE") == "1":
            print("MANTLE_BLOOM_ICE_PROFILE call_done plastic_bodies=0 setup_record=false",
                  file=sys.stderr)
        return SimpleNamespace()

    monkeypatch.setattr(parity, "_open_world", generate_opening_world)
    monkeypatch.setattr(parity, "_build_identity",
                        lambda arm: {**build, "selected_arm": arm or "C"})
    monkeypatch.setattr(parity, "_verify_expected_build", lambda _build, _args: None)
    monkeypatch.setattr(parity, "_controls", lambda *_args: {"node_density": 4})

    def rust_step():
        print("MANTLE_BLOOM_ICE_PROFILE call_done plastic_bodies=0 setup_record=false",
              file=sys.stderr)
        return None, None, None

    monkeypatch.setattr(parity._glacier_rust, "step_ice", rust_step)
    monkeypatch.setattr(parity.hydrology, "_march_glacier",
                        lambda: parity._glacier_rust.step_ice())
    monkeypatch.setattr(parity.world_mod, "step_world",
                        lambda *_args: parity.hydrology._march_glacier())
    run_path = tmp_path / "seeded-digest.json"
    args = SimpleNamespace(
        arm="C", seed=42, steps=1, timing_only=True, step_years=100_000.0,
        out=str(run_path),
    )

    parity.cmd_digest(args)
    profile_log = tmp_path / "seeded-digest.log"
    profile_log.write_text(capfd.readouterr().err)
    run = json.loads(run_path.read_text())
    summary = _extractor().extract(profile_log, "seeded digest", [], run_path, "C")

    assert run["runtime"]["profile_call_count"] == 1
    assert len(summary["calls"]) == 1
    assert summary["profile_run"]["run_kind"] == "digest"

    reducer = _reducer()
    baseline_files = []
    for index in range(3):
        filename = f"seed-baseline-{index}.json"
        baseline_files.append(filename)
        monkeypatch.setenv("MANTLE_BLOOM_ICE_PROFILE", "0")
        baseline_args = SimpleNamespace(
            arm="baseline", seed=42, steps=1, timing_only=True,
            step_years=100_000.0, out=str(tmp_path / filename),
        )
        parity.cmd_digest(baseline_args)
    summary["candidate_arm"] = "C"
    summary["denominator_timing_files"] = baseline_files
    summary["profile_run"]["march_timings"] = [{"wall_seconds": 12.0}]
    assert reducer.reduce_workload(summary, tmp_path)["name"] == "seeded digest"

    for filename in baseline_files:
        baseline_args = SimpleNamespace(
            arm="baseline", seed=43, steps=1, timing_only=True,
            step_years=100_000.0, out=str(tmp_path / filename),
        )
        parity.cmd_digest(baseline_args)
    with pytest.raises(ValueError, match="baseline and profile capture identities differ"):
        reducer.reduce_workload(summary, tmp_path)

    for filename in baseline_files:
        baseline_args = SimpleNamespace(
            arm="baseline", seed=42, steps=1, timing_only=True,
            step_years=100_000.0, out=str(tmp_path / filename),
        )
        parity.cmd_digest(baseline_args)
    additional_files = [f"seed-extra-{index}.json" for index in range(3)]
    for filename in additional_files:
        timing = json.loads((tmp_path / baseline_files[0]).read_text())
        (tmp_path / filename).write_text(json.dumps(timing))
    summary["additional_repeat_groups"] = {"secondary": additional_files}
    assert reducer.reduce_workload(summary, tmp_path)["name"] == "seeded digest"

    missing_profile_identity = {
        **summary,
        "profile_run": {**summary["profile_run"], "capture_identity": None},
    }
    with pytest.raises(ValueError, match="fresh profile summary is missing capture identity"):
        reducer.reduce_workload(missing_profile_identity, tmp_path)

    timing = json.loads((tmp_path / additional_files[0]).read_text())
    timing["runtime"]["profile_enabled"] = True
    (tmp_path / additional_files[0]).write_text(json.dumps(timing))
    with pytest.raises(ValueError, match="baseline timing must be profile-off"):
        reducer.reduce_workload(summary, tmp_path)

    for filename in baseline_files:
        timing = json.loads((tmp_path / filename).read_text())
        timing["runtime"]["profile_enabled"] = True
        (tmp_path / filename).write_text(json.dumps(timing))
    with pytest.raises(ValueError, match="baseline timing must be profile-off"):
        reducer.reduce_workload(summary, tmp_path)


def test_reducer_validates_registered_legacy_denominator_hashes_and_shape(tmp_path):
    import copy
    import hashlib
    import json

    reducer = _reducer()
    summary_path = Path(__file__).resolve().parents[2] / "analysis/issue1303/profile-call-summary.json"
    registered = json.loads(summary_path.read_text())["workloads"][0]
    summary = copy.deepcopy(registered)
    for filename in summary["denominator_timing_files"]:
        source = summary_path.parent / filename
        (tmp_path / filename).write_bytes(source.read_bytes())

    reduced = reducer.reduce_workload(summary, tmp_path)
    assert reduced["name"] == registered["name"]

    first = summary["denominator_timing_files"][0]
    first_path = tmp_path / first
    original = first_path.read_bytes()
    first_path.write_bytes(original + b" ")
    with pytest.raises(ValueError, match="legacy baseline timing lacks verified profile-off provenance"):
        reducer.reduce_workload(summary, tmp_path)

    for world_step_count, calls in ((2, []), (1, [{"kind": "step_ice"}])):
        timing = json.loads(original)
        timing["world_step_timings"] = [
            {"wall_seconds": 10.0 + index} for index in range(world_step_count)
        ]
        timing["calls"] = calls
        encoded = json.dumps(timing).encode()
        first_path.write_bytes(encoded)
        invalid = copy.deepcopy(summary)
        invalid["denominator_timing_sha256"][first] = hashlib.sha256(encoded).hexdigest()
        with pytest.raises(ValueError, match="legacy baseline timing lacks verified profile-off provenance"):
            reducer.reduce_workload(invalid, tmp_path)


def test_band_profile_counters_are_required_and_aggregated(tmp_path):
    import json

    extractor = _extractor()
    run = _profile_run(arm="CLF", run_kind="digest")
    run_path = tmp_path / "clf-run.json"
    run_path.write_text(json.dumps(run))
    fields = {
        "shadow_ns": 0, "shadow_edges": 0,
        "unupgraded_rate_ns": 0, "scalar_geometry_rebuilds": 0,
        "scalar_geometry_rebuilds_by_phase": [0] * 6,
        "budget_cache_hits": 0, "budget_reductions": 0,
        "final_budget_cache_hits": 0, "final_budget_reductions": 0,
        "peak_working_shape_capacity_bytes": 0, "peak_scratch_growth_bytes": 0,
        "shape_ns_by_phase": [0] * 6, "repeated_budget_ns": 0,
        "allocation_ns": 0, "copy_ns": 0, "cache_setup_ns": 0,
        "retention_insert_ns": 0, "scratch_reset_ns": 0, "clip_ns": 0,
        "flotation_check_ns": 0, "volume_reduction_ns": 0, "later_heap_ns": 0,
        "profiles_by_phase": [0] * 6, "peak_shape_capacity_bytes": 0,
        "speculative_band_suppressed": 0,
        "band_materialization_requests": 4,
        "band_materialized_rows": 12,
        "band_materialized_edges": 25,
        "band_initial_deferred_edges": 50,
        "band_full_fallbacks": 1,
        "band_materialization_ns": 75,
    }
    profile = ", ".join(f"{key}: {value!r}" for key, value in fields.items())
    stream = tmp_path / "clf-profile.log"
    stream.write_text("\n".join((
        _profile_marker(run),
        "MANTLE_BLOOM_ISSUE1303_STEP_START run_id=abcdef123456 index=0",
        f"[ice-profile-body] body=2 nodes=7 PlasticProfile {{ {profile} }}",
        "MANTLE_BLOOM_ICE_PROFILE setup_us=1 solve_us=10 plastic_bodies=1 rayon_workers=2",
        "MANTLE_BLOOM_ICE_PROFILE call_done plastic_bodies=1 setup_record=true",
        "MANTLE_BLOOM_ISSUE1303_STEP_END run_id=abcdef123456 index=0",
    )))

    result = extractor.extract(stream, "test", [], run_path, expected_arm="CLF")

    assert result["calls"][0]["band_totals"]["band_initial_deferred_edges"] == 50
    assert result["calls"][0]["band_totals"]["band_materialized_edges"] == 25
    stream.write_text(stream.read_text().replace("band_full_fallbacks: 1", ""))
    with pytest.raises(ValueError, match="missing band profile counters"):
        extractor.extract(stream, "test", [], run_path, expected_arm="CLF")
