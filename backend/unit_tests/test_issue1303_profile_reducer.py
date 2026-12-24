"""Regression coverage for #1303's conservative parallel-work ceiling."""

import importlib.util
from pathlib import Path

import pytest


def _reducer():
    path = Path(__file__).resolve().parents[2] / "bin/debug/reduce_issue1303_profile.py"
    spec = importlib.util.spec_from_file_location("reduce_issue1303_profile", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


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
                        "controls": controls},
        "denominator_timing_files": files,
        "calls": [{"solve_wall_ns": 1, "domain_gather_ns": 0,
                   "body_sum_ns": {key: 0 for key, _ in reducer.ARMS},
                   "speculation_idle_worker_ns": 0, "audit_shadow_ns": 1}],
    }
    with pytest.raises(ValueError, match="audit shadow work"):
        reducer.reduce_workload(summary, tmp_path)


def test_extractor_rejects_audit_enabled_profile_run(tmp_path):
    import importlib.util
    import json

    path = Path(__file__).resolve().parents[2] / "bin/debug/extract_issue1303_profile.py"
    spec = importlib.util.spec_from_file_location("extract_issue1303_profile", path)
    extractor = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(extractor)
    run_path = tmp_path / "run.json"
    run_path.write_text(json.dumps({
        "runtime": {"profile_enabled": True, "audit_enabled": True},
        "build": {"selected_arm": "R"},
    }))
    with pytest.raises(ValueError, match="audit disabled"):
        extractor.extract(tmp_path / "profile.log", "workload", [], run_path)


def test_extractor_accepts_the_requested_c_profile_arm(tmp_path):
    import importlib.util
    import json

    path = Path(__file__).resolve().parents[2] / "bin/debug/extract_issue1303_profile.py"
    spec = importlib.util.spec_from_file_location("extract_issue1303_profile", path)
    extractor = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(extractor)
    run_path = tmp_path / "run.json"
    run_path.write_text(json.dumps({
        "runtime": {"profile_enabled": True, "audit_enabled": False},
        "build": {"selected_arm": "C"},
    }))
    extractor.validate_profile_run(json.loads(run_path.read_text()), run_path, "C")
    with pytest.raises(ValueError, match="expected the R implementation"):
        extractor.validate_profile_run(json.loads(run_path.read_text()), run_path, "R")


def test_extractor_accepts_bench_run_without_runtime_block(tmp_path):
    import importlib.util
    import json

    path = Path(__file__).resolve().parents[2] / "bin/debug/extract_issue1303_profile.py"
    spec = importlib.util.spec_from_file_location("extract_issue1303_profile", path)
    extractor = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(extractor)
    run_path = tmp_path / "bench.json"
    run_path.write_text(json.dumps({"build": {"selected_arm": "C"}, "step_ice": []}))
    extractor.validate_profile_run(json.loads(run_path.read_text()), run_path, "C")
