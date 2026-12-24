"""Regression coverage for #1303's conservative parallel-work ceiling."""

import importlib.util
from pathlib import Path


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


def test_speculation_requires_idle_workers_in_profile_summary():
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
    assert extractor.speculation_idle_worker_ceiling([row], 10) == 15
    assert extractor.speculation_idle_worker_ceiling([row] * 10, 10) == 0
