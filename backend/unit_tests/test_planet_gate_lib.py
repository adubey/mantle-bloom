"""Unit tests for the RFC 0025 gate helpers and stepped-gate traces."""

from __future__ import annotations

import importlib.util
import itertools
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
DEBUG_DIR = REPO_ROOT / "bin" / "debug"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


gate_lib = _load("planet_gate_lib_for_tests", DEBUG_DIR / "planet_gate_lib.py")
stepped = _load("planet_stepped_gate_for_tests", DEBUG_DIR / "planet_stepped_gate.py")
runtime_probe = _load("planet_runtime_probe_for_tests", DEBUG_DIR / "planet_runtime_probe.py")


class _FakeWorld:
    def __init__(self, elapsed_years: float = 0.0):
        self.elapsed_years = elapsed_years
        self.node_density = 1.0
        self.climate_density = 1.0
        self.fluid_density = 1.0
        self.events: list[tuple[float, str]] = []
        self.last_steps = 0


def test_prepare_starting_world_reconstructs_planned_age_when_no_save(monkeypatch):
    import app.world as world_mod

    monkeypatch.setattr(gate_lib, "load_saved_world", lambda entry: (None, None, None))
    steps: list[float] = []
    applied: list[dict] = []

    def fake_step(world, dt):
        steps.append(dt)
        world.elapsed_years += dt

    def fake_apply(world, overrides):
        applied.append(dict(overrides))
        world.moon_count = overrides["moon_count"]
        return True, "applied"

    monkeypatch.setattr(world_mod, "step_world", fake_step)
    monkeypatch.setattr(gate_lib, "apply_live_overrides", fake_apply)
    entry = {"seed": 7, "node_density": 1, "target_myr": 2.0, "step_years": 1_000_000.0}
    generated = []

    def generate_fn(overrides):
        generated.append(dict(overrides))
        return _FakeWorld()

    world, meta = gate_lib.prepare_starting_world(
        entry, generate_fn=generate_fn, overrides={"moon_count": 2}, age_step_years=1_000_000.0,
    )
    assert generated == [{}]
    assert applied == [{"moon_count": 2}]
    assert steps == [1_000_000.0, 1_000_000.0]
    assert meta["source"] == "reconstructed"
    assert meta["planned_age_myr"] == 2.0
    assert meta["target_age_myr"] == 2.0
    assert meta["start_age_myr"] == pytest.approx(2.0)
    assert world.elapsed_years == pytest.approx(2_000_000.0)
    assert world.moon_count == 2


def test_prepare_starting_world_ages_creation_only_overrides_from_generation(monkeypatch):
    import app.world as world_mod

    monkeypatch.setattr(gate_lib, "load_saved_world", lambda entry: (None, None, None))
    monkeypatch.setattr(world_mod, "step_world", lambda world, dt: setattr(
        world, "elapsed_years", world.elapsed_years + dt,
    ))
    applied = []
    monkeypatch.setattr(
        gate_lib, "apply_live_overrides",
        lambda world, overrides: (applied.append(dict(overrides)) or True, "applied"),
    )
    entry = {"seed": 7, "node_density": 1, "target_myr": 1.0, "filename": ""}
    generated = []
    override = {"planet_radius_km": 12742.0}

    def generate_fn(overrides):
        generated.append(dict(overrides))
        return _FakeWorld()

    world, meta = gate_lib.prepare_starting_world(
        entry, generate_fn=generate_fn, overrides=override, age_step_years=1_000_000.0,
    )
    assert generated == [override]
    assert applied == []
    assert meta["start_age_myr"] == pytest.approx(1.0)


def test_prepare_starting_world_uses_matching_save_and_applies_live_overrides(monkeypatch):
    saved = _FakeWorld(elapsed_years=2_000_000.0)
    monkeypatch.setattr(gate_lib, "load_saved_world", lambda entry: (saved, "saved.bloom", None))
    applied = []
    monkeypatch.setattr(
        gate_lib, "apply_live_overrides",
        lambda world, overrides: (applied.append(dict(overrides)) or True, "applied"),
    )

    def unexpected_generate(overrides):
        raise AssertionError("matching save should not regenerate")

    entry = {"seed": 7, "node_density": 1, "target_myr": 2.0, "filename": "saved.bloom"}
    world, meta = gate_lib.prepare_starting_world(
        entry, generate_fn=unexpected_generate, overrides={"moon_count": 2},
    )
    assert world is saved
    assert applied == [{"moon_count": 2}]
    assert meta["source"] == "save+live_overrides"
    assert meta["save_filename"] == "saved.bloom"
    assert meta["start_age_myr"] == pytest.approx(2.0)


def test_apply_live_overrides_rejects_creation_only_fields():
    ok, reason = gate_lib.apply_live_overrides(_FakeWorld(), {"planet_radius_km": 12742.0})
    assert not ok and reason == "creation_only_override"


def test_prepare_starting_world_rejects_save_with_mismatched_config(monkeypatch):
    saved = _FakeWorld(elapsed_years=2_000_000.0)
    saved.node_density = 1.0
    monkeypatch.setattr(gate_lib, "load_saved_world", lambda entry: (saved, "saved.bloom", None))
    generated = []

    def generate_fn(overrides):
        world = _FakeWorld()
        world.node_density = 4.0
        generated.append(dict(overrides))
        return world

    entry = {"seed": 7, "node_density": 4, "target_myr": 0.0, "filename": "saved.bloom"}
    world, meta = gate_lib.prepare_starting_world(
        entry, generate_fn=generate_fn, expected_node_density=4.0,
    )
    assert world is not saved
    assert generated == [{}]
    assert meta["source"] == "reconstructed"
    assert meta["node_density"] == 4.0
    assert meta["override_error"] and "node_density" in meta["override_error"]


def test_cohort_entries_keep_mature_snapshots_sharing_a_young_seed():
    smoke = gate_lib.cohort_entries("smoke")
    eval20 = gate_lib.cohort_entries("eval20")
    assert len(smoke) == 4
    assert len(eval20) == 20
    assert sum(1 for entry in eval20 if entry["age_bucket"] == "mature") == 4
    mature = next(entry for entry in eval20 if entry["age_bucket"] == "mature")
    parent = next(entry for entry in eval20 if entry["filename"] == mature["parent_young_filename"])
    assert parent["seed"] == mature["seed"]
    assert parent["node_density"] == mature["node_density"]
    assert parent["target_myr"] != mature["target_myr"]


def test_gate_trace_counts_actual_topology_events_since_start():
    world = _FakeWorld(elapsed_years=3_000_000.0)
    world.events = [
        (0.0, "Plate 1 split into plates 2 and 3."),
        (1_000_000.0, "Plate 2 split into plates 4 and 5."),
        (2_000_000.0, "Plates 1 and 2 collided and merged into plate 1."),
    ]
    assert stepped._event_counts(world, 0.0) == (1, 1)
    assert stepped._event_counts(world, 1_000_000.0) == (0, 1)
    trace = stepped._new_trace(world)
    assert trace["start_elapsed_years"] == pytest.approx(3_000_000.0)
    assert trace["split_events"] == 0 and trace["merge_events"] == 0


def _schedule_metrics(land_fraction: float, **overrides) -> dict:
    metrics = {
        "global_mean_air_temperature_c": 10.0,
        "ice_fraction": 0.2,
        "precipitation_mean_mm": 1000.0,
        "land_fraction": land_fraction,
    }
    metrics.update(overrides)
    return metrics


def _compare_fake_schedules(monkeypatch, first: dict, second: dict):
    metrics = iter((first, second))
    monkeypatch.setattr(
        stepped, "_metrics",
        lambda world, since_elapsed_years=None: next(metrics),
    )
    return stepped._compare_schedules(
        _FakeWorld(), _FakeWorld(),
        ("global_mean_air_temperature_c", "ice_fraction", "precipitation_mean_mm", "land_fraction"),
    )


def test_step_size_accepts_small_absolute_land_fraction_difference(monkeypatch):
    _, _, passed, differences = _compare_fake_schedules(
        monkeypatch,
        _schedule_metrics(0.0018025478688249625),
        _schedule_metrics(0.002257972329664842),
    )
    assert passed
    assert differences["land_fraction"] == pytest.approx(0.20169620985013553)


def test_step_size_rejects_land_fraction_above_absolute_floor(monkeypatch):
    _, _, passed, _ = _compare_fake_schedules(
        monkeypatch, _schedule_metrics(0.001), _schedule_metrics(0.004),
    )
    assert not passed


def test_step_size_land_fraction_floor_does_not_relax_ordinary_land(monkeypatch):
    _, _, passed, _ = _compare_fake_schedules(
        monkeypatch, _schedule_metrics(0.30), _schedule_metrics(0.34),
    )
    assert not passed


def test_step_size_absolute_floor_applies_only_to_land_fraction(monkeypatch):
    _, _, passed, _ = _compare_fake_schedules(
        monkeypatch,
        _schedule_metrics(0.3, global_mean_air_temperature_c=0.001),
        _schedule_metrics(0.3, global_mean_air_temperature_c=0.0012),
    )
    assert not passed


def test_g7_reports_distinct_fine_and_coarse_schedule_metrics(monkeypatch):
    entry = {"seed": 11, "node_density": 1, "target_myr": 1.0, "filename": ""}
    monkeypatch.setattr(stepped, "cohort_entries", lambda cohort, max_worlds=None: [entry])
    def fake_prepare(entry, **kwargs):
        world = _FakeWorld(elapsed_years=1_000_000.0)
        world.overrides = dict(kwargs.get("overrides") or {})
        return world, {"source": "reconstructed", "start_age_myr": 1.0}

    monkeypatch.setattr(stepped, "prepare_starting_world", fake_prepare)
    monkeypatch.setattr(stepped, "_fork_world", lambda world: _FakeWorld(elapsed_years=world.elapsed_years))

    def fake_schedule(world, total_years, steps, trace=None):
        world.last_steps = steps
        world.elapsed_years += total_years

    monkeypatch.setattr(stepped, "_step_schedule", fake_schedule)
    monkeypatch.setattr(
        stepped, "_new_trace",
        lambda world=None: {"steps_observed": 1, "split_events": 0, "merge_events": 0},
    )
    monkeypatch.setattr(stepped, "_trace_passed", lambda trace: True)
    monkeypatch.setattr(
        stepped, "_metrics",
        lambda world, since_elapsed_years=None: {
            "elapsed_years": world.elapsed_years,
            "global_mean_air_temperature_c": 10.0,
            "ice_fraction": 0.1,
            "precipitation_mean_mm": 1000.0,
            "land_fraction": 0.3,
            "plate_speed_mean_cm_per_yr": 1.0,
            "plate_count": 5,
            "craton_continental_fraction": 0.4,
            "relief_p95_m": float(world.last_steps),
            "split_events": 0,
            "merge_events": 0,
            "finite": True,
            "temperatures_in_0_800k": True,
        },
    )
    monkeypatch.setattr(
        stepped, "_ledgers",
        lambda world: {
            "continental_balance_relative": 0.0,
            "craton_balance_relative": 0.0,
            "water_balance_relative": 0.0,
            "all_within_1e-6": True,
        },
    )
    monkeypatch.setattr(stepped, "_render_all_views", lambda world, width, height: {"elevation": {"ok": True}})
    clock = itertools.count(0.0, 1.0)
    monkeypatch.setattr(stepped.time, "perf_counter", lambda: next(clock))
    args = SimpleNamespace(
        max_worlds=1, max_age_myr=None, age_step_years=1_000_000.0,
        g7_total_years=200_000.0, g7_fine_steps=2, g7_coarse_steps=1,
        render_width=64, render_height=32, skip_node_density=True,
        seed=11, node_density=1.0, climate_density=1.0, fluid_density=1.0,
    )
    report = stepped._run_g7(args, "smoke")
    assert len(report["worlds"]) == 3
    assert "runtime_within_1_15x_earth" in report["checks"]
    for row in report["worlds"]:
        assert row["metrics"]["relief_p95_m"] == 2.0
        assert row["coarse_metrics"]["relief_p95_m"] == 1.0
        assert row["relative_differences"]["relief_p95_m"] == pytest.approx(0.5)
        assert row["start"]["start_age_myr"] == 1.0
    args.g7_workers = 2
    parallel_report = stepped._run_g7(args, "smoke")
    assert "runtime_within_1_15x_earth" not in parallel_report["checks"]
    assert parallel_report["checks"]["runtime_check_deferred_to_serial"] is True
    assert "runtime_within_1_15x_earth" in parallel_report["runtime_advisory"]


def _fake_g7_args() -> SimpleNamespace:
    return SimpleNamespace(
        max_worlds=1, max_age_myr=None, age_step_years=1_000_000.0,
        g7_total_years=200_000.0, g7_fine_steps=2, g7_coarse_steps=1,
        render_width=64, render_height=32, skip_node_density=True,
        seed=11, node_density=1.0, climate_density=1.0, fluid_density=1.0,
    )


def test_g7_fails_when_only_coarse_endpoint_violates_a_bound(monkeypatch):
    entry = {"seed": 11, "node_density": 1, "target_myr": 1.0, "filename": ""}
    monkeypatch.setattr(stepped, "cohort_entries", lambda cohort, max_worlds=None: [entry])

    def fake_prepare(entry, **kwargs):
        world = _FakeWorld(elapsed_years=1_000_000.0)
        world.overrides = dict(kwargs.get("overrides") or {})
        return world, {"source": "reconstructed", "start_age_myr": 1.0}

    monkeypatch.setattr(stepped, "prepare_starting_world", fake_prepare)

    def fake_fork(world):
        fork = _FakeWorld(elapsed_years=world.elapsed_years)
        fork.overrides = dict(world.overrides)
        return fork

    monkeypatch.setattr(stepped, "_fork_world", fake_fork)

    def fake_schedule(world, total_years, steps, trace=None):
        world.last_steps = steps
        world.elapsed_years += total_years

    monkeypatch.setattr(stepped, "_step_schedule", fake_schedule)
    monkeypatch.setattr(
        stepped, "_new_trace",
        lambda world=None: {"steps_observed": 1, "split_events": 0, "merge_events": 0},
    )
    monkeypatch.setattr(stepped, "_trace_passed", lambda trace: True)

    def fake_metrics(world, since_elapsed_years=None):
        non_earth = "planet_radius_km" in world.overrides
        relief = 5.0 if world.overrides.get("planet_radius_km", 6371.0) < 6371.0 else (
            20.0 if non_earth else 10.0
        )
        speed = 10.0 if (non_earth and world.last_steps == 1) else 1.0
        return {
            "elapsed_years": world.elapsed_years,
            "global_mean_air_temperature_c": 10.0,
            "ice_fraction": 0.1,
            "precipitation_mean_mm": 1000.0,
            "land_fraction": 0.3,
            "plate_speed_mean_cm_per_yr": speed,
            "plate_count": 5,
            "craton_continental_fraction": 0.4,
            "relief_p95_m": relief,
            "split_events": 0,
            "merge_events": 0,
            "finite": True,
            "temperatures_in_0_800k": True,
        }

    monkeypatch.setattr(stepped, "_metrics", fake_metrics)
    monkeypatch.setattr(
        stepped, "_ledgers",
        lambda world: {
            "continental_balance_relative": 0.0,
            "craton_balance_relative": 0.0,
            "water_balance_relative": 0.0,
            "all_within_1e-6": True,
        },
    )
    monkeypatch.setattr(stepped, "_render_all_views", lambda world, width, height: {"elevation": {"ok": True}})
    clock = itertools.count(0.0, 1.0)
    monkeypatch.setattr(stepped.time, "perf_counter", lambda: next(clock))
    report = stepped._run_g7(_fake_g7_args(), "smoke")
    assert report["checks"]["g7_worlds_valid"] is True
    assert report["checks"]["upper_tail_relief_direction"] is True
    assert report["checks"]["runtime_within_1_15x_earth"] is True
    assert report["checks"]["plate_dynamics_within_0_25_to_4x"] is False
    assert report["pass"] is False


def _runtime_row(seed, density, planned_age, target_age, median=1.0):
    return {
        "label": "default",
        "seed": seed,
        "node_density": density,
        "start": {
            "planned_age_myr": planned_age,
            "target_age_myr": target_age,
            "start_age_myr": target_age,
            "node_density": density,
            "source": "reconstructed",
        },
        "saved_bytes": 1000,
        "ndarray_field_count": 0,
        "timings": [
            {"climate_density": 0.5, "median_seconds": median, "relative_iqr": 0.01},
        ],
    }


def test_runtime_compare_keeps_same_seed_young_and_mature_worlds_distinct(tmp_path):
    rows = [
        _runtime_row(7, 1.0, 30.0, 30.0),
        _runtime_row(7, 1.0, 200.0, 200.0),
    ]
    baseline = {"commit": "base", "densities": [0.5], "default_worlds": rows, "active_worlds": []}
    current = {"commit": "cur", "densities": [0.5], "default_worlds": rows, "active_worlds": []}
    base_path = tmp_path / "base.json"
    curr_path = tmp_path / "cur.json"
    import json

    base_path.write_text(json.dumps(baseline))
    curr_path.write_text(json.dumps(current))
    result = runtime_probe._compare(SimpleNamespace(baseline=base_path, current=curr_path))
    assert result["checks"]["matched_default_cohort"] is True
    assert result["checks"]["start_ages_and_densities_match"] is True
    assert len(result["matched_worlds"]) == 2
    assert {row["planned_age_myr"] for row in result["matched_worlds"]} == {30.0, 200.0}
    assert result["pass"] is True


def test_gate_trace_gates_on_residual_growth_not_inherited_start():
    base = {
        "steps_observed": 4,
        "max_continental_balance_change": 1e-8,
        "max_craton_balance_change": 0.0,
        "max_water_balance_change": 0.0,
        "max_continental_balance_relative": 5e-5,
        "max_craton_balance_relative": 0.0,
        "max_water_balance_relative": 0.0,
        "start_continental_balance_relative": 5e-5,
        "inventory_checks": {"shoreline_matches_budget": True},
        "missing_ledgers": [],
        "first_nonfinite_step": None,
    }
    assert stepped._trace_passed(base) is True
    grown = dict(base, max_continental_balance_change=2e-6)
    assert stepped._trace_passed(grown) is False


def test_prepare_starting_world_caches_and_reuses_reconstructed_start(tmp_path, monkeypatch):
    import pickle

    import app.persistence as persistence
    import app.world as world_mod

    monkeypatch.setattr(gate_lib, "load_saved_world", lambda entry: (None, None, None))
    monkeypatch.setattr(world_mod, "step_world", lambda world, dt: setattr(
        world, "elapsed_years", world.elapsed_years + dt,
    ))
    monkeypatch.setattr(persistence, "save_world_bytes", pickle.dumps)
    monkeypatch.setattr(persistence, "load_world_bytes", pickle.loads)
    entry = {"seed": 7, "node_density": 1, "target_myr": 2.0, "filename": ""}
    generated = []

    def generate_fn(overrides):
        generated.append(dict(overrides))
        return _FakeWorld()

    cache_dir = tmp_path / "cache"
    world, meta = gate_lib.prepare_starting_world(
        entry, generate_fn=generate_fn, cache_dir=cache_dir, cache_tag="test",
        age_step_years=1_000_000.0,
    )
    assert meta["reconstruction_cache"] == "miss"
    assert meta["start_age_myr"] == pytest.approx(2.0)
    assert len(generated) == 1

    world2, meta2 = gate_lib.prepare_starting_world(
        entry, generate_fn=generate_fn, cache_dir=cache_dir, cache_tag="test",
        age_step_years=1_000_000.0,
    )
    assert meta2["reconstruction_cache"] == "hit"
    assert meta2["start_age_myr"] == pytest.approx(2.0)
    assert len(generated) == 1
    assert world2.elapsed_years == pytest.approx(world.elapsed_years)


def test_checkpoint_round_trip(tmp_path):
    path = tmp_path / "ckpt.json"
    assert gate_lib.load_checkpoint(path) == {}
    gate_lib.save_checkpoint(path, {"mode": "g7", "rows": [{"a": 1}]})
    assert gate_lib.load_checkpoint(path) == {"mode": "g7", "rows": [{"a": 1}]}


def test_runtime_probe_resumes_completed_worlds_from_checkpoint(tmp_path, monkeypatch):
    import argparse
    import json

    entry = {"seed": 7, "node_density": 1, "target_myr": 2.0, "step_years": 1_000_000.0}
    monkeypatch.setattr(runtime_probe, "cohort_entries", lambda cohort, max_worlds=None: [entry])
    prepared = []
    measured = []

    def fake_prepare(entry, **kwargs):
        prepared.append(dict(kwargs))
        return _FakeWorld(elapsed_years=2_000_000.0), {
            "planned_age_myr": 2.0, "target_age_myr": 2.0, "start_age_myr": 2.0,
            "node_density": 1.0, "source": "reconstructed",
        }

    def fake_measure(world, label, warmups, repetitions, densities, animation_frames=0, start_meta=None):
        measured.append(label)
        return {
            "label": label, "seed": 7, "node_density": 1.0, "start": start_meta,
            "saved_bytes": 1000, "ndarray_field_count": 0,
            "timings": [{"climate_density": d, "median_seconds": 1.0, "relative_iqr": 0.01} for d in densities],
        }

    monkeypatch.setattr(runtime_probe, "prepare_starting_world", fake_prepare)
    monkeypatch.setattr(runtime_probe, "_measure_world", fake_measure)
    ckpt = tmp_path / "runtime.ckpt.json"
    args = argparse.Namespace(
        cohort="smoke", max_worlds=None, seed=None, node_density=None,
        warmups=0, repetitions=1, densities=[0.5], baseline_only=False,
        animation_frames=0, checkpoint=ckpt, start_cache=None,
    )
    first = runtime_probe._measure(args)
    assert len(first["default_worlds"]) == 1 and len(first["active_worlds"]) == 1
    assert len(prepared) == 2 and len(measured) == 2
    second = runtime_probe._measure(args)
    assert len(second["default_worlds"]) == 1 and len(second["active_worlds"]) == 1
    assert len(prepared) == 2 and len(measured) == 2
    saved = json.loads(ckpt.read_text())
    assert saved["config"]["commit"] == gate_lib.commit()
    assert saved["config"]["repetitions"] == 1
    args.repetitions = 2
    third = runtime_probe._measure(args)
    assert len(third["default_worlds"]) == 1
    assert len(prepared) == 4 and len(measured) == 4


def test_global_mean_surface_temperature_weights_rows_by_area():
    import numpy as np

    fields = SimpleNamespace(
        air_temperature_c=np.array([[1.0], [3.0], [5.0]]),
        lat_deg=np.array([60.0, 0.0, -60.0]),
    )
    assert stepped._global_mean_surface_temperature(fields) == pytest.approx(3.0)


def test_trace_rejects_large_inherited_absolute_residual():
    base = {
        "steps_observed": 2,
        "max_continental_balance_change": 0.0,
        "max_craton_balance_change": 0.0,
        "max_water_balance_change": 0.0,
        "max_continental_balance_relative": 5e-5,
        "max_craton_balance_relative": 0.0,
        "max_water_balance_relative": 0.0,
        "start_continental_balance_relative": 5e-5,
        "inventory_checks": {"shoreline_matches_budget": True},
        "missing_ledgers": [],
        "first_nonfinite_step": None,
    }
    assert stepped._trace_passed(base) is True
    assert stepped._trace_passed(dict(base, max_continental_balance_relative=2e-3)) is False


def test_cache_hit_validates_age_and_density():
    world = _FakeWorld(elapsed_years=2_000_000.0)
    entry = {"seed": 7}
    assert gate_lib._cache_matches(world, entry, 2.0, 1.0, 1.0, 1.0) is True
    assert gate_lib._cache_matches(world, entry, 1.0, 1.0, 1.0, 1.0) is False
    world.climate_density = 4.0
    assert gate_lib._cache_matches(world, entry, 2.0, 1.0, 1.0, 1.0) is False


def test_checkpoint_config_does_not_let_args_mode_or_cohort_shadow(tmp_path):
    args = SimpleNamespace(
        mode="all", cohort="eval20", node_density=1.0, climate_density=None,
        fluid_density=None, max_age_myr=None, age_step_years=1_000_000.0,
        max_worlds=None, seed=None, world_step_years=20_000.0, world_steps=10,
        g7_total_years=50_000_000.0, g7_fine_steps=50, g7_coarse_steps=10,
        skip_node_density=False, render_width=96, render_height=48,
        checkpoint=tmp_path / "ckpt.json", out=None, start_cache=None,
    )
    step_cfg = gate_lib.checkpoint_config(args, mode="step-size", cohort="eval20")
    multi_cfg = gate_lib.checkpoint_config(args, mode="multimyr", cohort="eval20")
    held_cfg = gate_lib.checkpoint_config(args, mode="step-size", cohort="heldout")
    assert step_cfg["mode"] == "step-size"
    assert multi_cfg["mode"] == "multimyr"
    assert held_cfg["cohort"] == "heldout"
    assert step_cfg != multi_cfg
    gate_lib.save_checkpoint(args.checkpoint, {"config": step_cfg, "rows": [{"x": 1}]})
    data, rows = stepped._checkpoint_rows(args, "multimyr", "eval20")
    assert data == {} and rows == []
    data, rows = stepped._checkpoint_rows(args, "step-size", "eval20")
    assert rows == [{"x": 1}]


def test_reconstruction_cache_key_includes_expected_node_density(tmp_path):
    entry = {"seed": 7, "target_myr": 0.0}
    path1 = gate_lib._reconstruction_cache_path(
        tmp_path, "stepped", entry, 0.0, 1_000_000.0, {}, 1.0, 1.0, 1.0,
    )
    path4 = gate_lib._reconstruction_cache_path(
        tmp_path, "stepped", entry, 0.0, 1_000_000.0, {}, 4.0, 1.0, 1.0,
    )
    assert path1 != path4


def test_lake_ledger_scale_includes_exported_opening_water():
    lake = SimpleNamespace(external_supply_m3=0.0, overflow_out_m3=1e15,
                           storage_change_m3=-9e14, ice_storage_change_m3=-1e14)
    scale = stepped._lake_ledger_scale(lake)
    assert 0.2 / scale < 1e-6
    assert 1e13 / scale > 1e-3
    assert stepped._lake_ledger_scale(SimpleNamespace()) == 1.0


def test_water_ledger_gate_measures_flooded_lake_export_and_detects_loss(monkeypatch):
    monkeypatch.setattr(stepped.continental_ledger, "inventories", lambda world: {})
    monkeypatch.setattr(stepped.cratons, "diagnostics", lambda world: {})
    monkeypatch.setattr(stepped, "_inventory_metrics", lambda world: {"checks": {"inventory": True}})
    lake = SimpleNamespace(
        external_supply_m3=0.0, overflow_out_m3=1e15, storage_change_m3=-9e14,
        ice_storage_change_m3=-1e14, residual_m3=0.2,
    )
    world = SimpleNamespace(
        craton_ledger={}, simulate_climate_biomes=False,
        hydrology_cache=SimpleNamespace(lake_water_ledger=lake),
    )
    assert stepped._ledgers(world)["all_within_1e-6"]
    assert stepped._ledgers(world)["water_balance_relative"] == pytest.approx(2e-16)
    lake.residual_m3 = 1e13
    assert stepped._ledgers(world)["water_balance_relative"] == pytest.approx(0.01)
    assert not stepped._ledgers(world)["all_within_1e-6"]


def _g7_args(**overrides):
    base = dict(
        max_worlds=None, seed=None, node_density=None, climate_density=None,
        fluid_density=None, max_age_myr=None, age_step_years=1_000_000.0,
        world_step_years=20_000.0, world_steps=10, g7_total_years=50_000_000.0,
        g7_fine_steps=50, g7_coarse_steps=10, skip_node_density=False,
        render_width=96, render_height=48, start_cache=None, checkpoint=None,
        g7_workers=1, g7_shard_index=0, g7_shard_count=1, g7_worker_threads=None,
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def test_g7_shards_partition_world_and_density_tasks(monkeypatch):
    entries = [{"seed": 11, "node_density": 1}, {"seed": 22, "node_density": 1}]
    monkeypatch.setattr(stepped, "_g7_entries", lambda args, cohort: entries)
    monkeypatch.setattr(
        stepped, "_g7_world_row",
        lambda args, label, overrides, entry, index: {
            "label": label, "entry_index": index, "seed": int(entry["seed"]),
            "node_density": 1.0, "pass": True,
        },
    )
    monkeypatch.setattr(
        stepped, "_g7_density_row",
        lambda args, label, overrides, entry, density: {
            "label": label, "requested_node_density": density, "seed": int(entry["seed"]),
            "pass": True,
        },
    )
    shards = []
    for shard_index in range(2):
        args = _g7_args(g7_shard_index=shard_index, g7_shard_count=2)
        shards.append(stepped._run_g7_shard(args, "smoke"))
    world_keys = [
        (row["label"], row["entry_index"], row["seed"])
        for shard in shards for row in shard["worlds"]
    ]
    assert len(world_keys) == len(set(world_keys)) == 6
    density_keys = [
        (row["label"], row["requested_node_density"])
        for shard in shards for row in shard["density_rows"]
    ]
    assert len(density_keys) == len(set(density_keys)) == 6
    rows, density_rows = stepped._merge_g7_shards(
        entries, stepped._g7_worlds(), shards, skip_node_density=False,
    )
    assert len(rows) == 6 and len(density_rows) == 6
    assert [(r["label"], r["entry_index"]) for r in rows[:3]] == [
        ("small_high_g", 0), ("small_high_g", 1), ("large_low_g", 0),
    ]


def test_g7_child_argv_carries_shard_and_cache_options(tmp_path):
    args = _g7_args(
        start_cache=tmp_path / "cache", checkpoint=tmp_path / "ckpt.json",
        g7_workers=3, g7_shard_index=1, g7_shard_count=3,
    )
    argv = stepped._g7_child_argv(
        args, "eval20", 1, 3, tmp_path / "shard.json", tmp_path / "shard.ckpt",
        worker_threads=4,
    )
    assert "--g7-shard-index" in argv and argv[argv.index("--g7-shard-index") + 1] == "1"
    assert argv[argv.index("--g7-shard-count") + 1] == "3"
    assert argv[argv.index("--g7-workers") + 1] == "1"
    assert argv[argv.index("--g7-worker-threads") + 1] == "4"
    assert argv[argv.index("--start-cache") + 1] == str(tmp_path / "cache")
    assert argv[argv.index("--checkpoint") + 1] == str(tmp_path / "shard.ckpt")
    cfg2 = gate_lib.checkpoint_config(_g7_args(g7_worker_threads=2), mode="g7", cohort="eval20")
    cfg8 = gate_lib.checkpoint_config(_g7_args(g7_worker_threads=8), mode="g7", cohort="eval20")
    assert cfg2 != cfg8


@pytest.mark.parametrize("limit", [None, 3])
def test_g7_parallel_rejects_failed_shards_and_bounds_threads(monkeypatch, limit):
    monkeypatch.setattr(stepped.compute_threads, "LIMIT", limit)
    if limit is not None:
        monkeypatch.setenv("RAYON_NUM_THREADS", str(limit))
        monkeypatch.setenv("OPENBLAS_NUM_THREADS", "1")

    class FakeProcess:
        def __init__(self, exit_code):
            self.exit_code = exit_code
            self.terminated = False

        def wait(self, timeout=None):
            return self.exit_code

        def poll(self):
            if self.terminated:
                return 1
            return None if self.exit_code is None else self.exit_code

        def terminate(self):
            self.terminated = True

        def kill(self):
            self.terminated = True

    calls = []
    processes = []

    def fake_popen(argv, **kwargs):
        calls.append((argv, kwargs))
        code = None if len(calls) == 1 else 2
        process = FakeProcess(code)
        processes.append(process)
        return process

    monkeypatch.setattr(stepped.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(stepped, "_g7_entries", lambda args, cohort: [{"seed": 1}])
    args = _g7_args(g7_workers=2)
    started = time.monotonic()
    with pytest.raises(RuntimeError, match="G7 shard worker"):
        stepped._run_g7_parallel(args, "smoke")
    assert time.monotonic() - started < 2.0
    assert len(calls) == 2
    assert processes[0].terminated is True
    assert all(call[1]["stdout"] is stepped.subprocess.DEVNULL for call in calls)
    assert all("RAYON_NUM_THREADS" in call[1]["env"] for call in calls)
    if limit is not None:
        for argv, options in calls:
            assert options["env"]["RAYON_NUM_THREADS"] == str(limit)
            assert options["env"]["OPENBLAS_NUM_THREADS"] == "1"
            assert argv[argv.index("--g7-worker-threads") + 1] == str(limit)


def test_main_rejects_nonpositive_g7_workers(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "argv", [
        "planet_stepped_gate.py", "--mode", "g7", "--g7-workers", "0",
        "--out", str(tmp_path / "out.json"),
    ])
    with pytest.raises(SystemExit) as exc:
        stepped.main()
    assert exc.value.code == 2


def test_terminate_processes_stops_running_process():
    process = stepped.subprocess.Popen([
        sys.executable, "-c", "import time; time.sleep(30)",
    ])
    stepped._terminate_processes([process])
    assert process.poll() is not None


def _load_probe_1321():
    if str(DEBUG_DIR) not in sys.path:
        sys.path.insert(0, str(DEBUG_DIR))
    return _load("probe_1321_shoreline_for_tests", DEBUG_DIR / "probe_1321_shoreline.py")


def test_probe_1321_select_entry_validates_label_index_and_seed(monkeypatch):
    probe = _load_probe_1321()
    monkeypatch.setattr(probe.planet_gate_lib, "cohort_entries", lambda cohort: [{"seed": 11}, {"seed": 42}])
    label, index, entry, overrides = probe._select_entry("heldout", "large_low_g:1:42")
    assert label == "large_low_g"
    assert index == 1
    assert entry["seed"] == 42
    assert "planet_radius_km" in overrides
    with pytest.raises(ValueError, match="seed"):
        probe._select_entry("heldout", "large_low_g:1:999")
    with pytest.raises(ValueError, match="Unknown G7 label"):
        probe._select_entry("heldout", "bogus_label:0:11")
    with pytest.raises(ValueError, match="Expected row spec"):
        probe._select_entry("heldout", "large_low_g:1")


def test_probe_1321_assert_inside_root_rejects_outside_module(tmp_path):
    probe = _load_probe_1321()
    inside = tmp_path / "backend" / "app" / "world.py"
    outside = tmp_path.parent / "other" / "world.py"
    assert probe._assert_inside_root("app.world", str(inside), tmp_path) == str(inside.resolve())
    with pytest.raises(RuntimeError, match="provenance violation"):
        probe._assert_inside_root("app.world", str(outside), tmp_path)


def test_probe_1321_snapshots_differ_catches_sign_flip_and_transfer():
    probe = _load_probe_1321()
    base = {
        "sea_level_m": -100.0,
        "ocean_water_volume_m3": 1e15,
        "reference_water_volume_m3": 1e15,
        "water_inventory_multiplier": 1.0,
        "liquid_ocean_water_volume_m3": 9e14,
        "trapped_water_volume_m3": 1e14 + 5e10,
        "signed_residual_m3": 5e10,
        "shoreline_residual_m3": 5e10,
    }
    assert probe._snapshots_differ(base, dict(base)) is False
    flipped = dict(base, trapped_water_volume_m3=1e14 - 5e10, signed_residual_m3=-5e10)
    assert probe._snapshots_differ(base, flipped) is True
    transferred = dict(base, liquid_ocean_water_volume_m3=8e14, trapped_water_volume_m3=2e14 + 5e10)
    assert probe._snapshots_differ(base, transferred) is True
    ref_changed = dict(base, reference_water_volume_m3=2e15)
    assert probe._snapshots_differ(base, ref_changed) is True


def test_probe_1321_analyze_frozen_failure_saddle_and_occupied_basin(monkeypatch):
    import numpy as np

    probe = _load_probe_1321()
    # 4-cell chain matching test_eustasy's saddle fixture:
    # node 0: ocean floor -1000 m; node 1: sill 0 m; nodes 2, 3: closed basin -100 m.
    elev = np.array([-1000.0, 0.0, -100.0, -100.0])
    areas = np.array([1e10, 1e10, 1e10, 1e10])
    nbrs = np.array([
        [1, -1],
        [0, 2],
        [1, 3],
        [2, -1],
    ], dtype=int)
    seed = np.array([True, False, False, False])
    # Occupied basin: node 2 has 60 m visible lake (>= 1 m), node 3 has 0.5 m sub-1 m pond (< 1 m).
    lake_d = np.array([0.0, 0.0, 60.0, 0.5])
    lake_i = np.array([0.0, 0.0, 5.0, 0.0])
    river_d = np.zeros(4)
    glac_d = np.zeros(4)

    class _Plate:
        def node_count(self):
            return 4

    class _SaddleWorld:
        plates = [_Plate()]
        node_density = 1.0
        sea_level_m = 0.0
        ocean_water_volume_m3 = 1.1e13 + 60.0 * 1e10 + 5.0 * 1e10  # target liquid = 1.1e13
        hydrology_cache = SimpleNamespace(
            points=np.zeros((4, 3)), is_ocean=seed, neighbor_idx=nbrs,
        )

    w = _SaddleWorld()
    monkeypatch.setattr(probe.eustasy, "hypsometry", lambda _w: (elev, areas))
    monkeypatch.setattr(probe.eustasy, "ice_water_column_m", lambda _w: glac_d)
    monkeypatch.setattr(probe.eustasy, "trapped_water_volume_m3", lambda _w: 65.0 * 1e10)
    monkeypatch.setattr(probe, "collect_all_lake_depth", lambda _p: lake_d)
    monkeypatch.setattr(probe, "collect_all_lake_ice", lambda _p: lake_i)
    monkeypatch.setattr(probe, "collect_all_river_water", lambda _p: river_d)
    monkeypatch.setattr(probe.planet, "radius_km", lambda _w: 6371.0)

    detail = probe._analyze_frozen_failure(w)
    assert detail["has_anchor"] is True
    assert detail["flood_vs_observer_diff_nodes"] == 0
    assert detail["strict_resolve_error"] is not None
    sb = detail["spill_bracket"]
    assert sb["sill_elevation_m"] == pytest.approx(0.0)
    assert sb["capacity_below_sill_m3"] == pytest.approx(1.0e13)
    assert sb["capacity_at_sill_m3"] == pytest.approx(1.2e13)
    assert sb["jump_m3"] == pytest.approx(2.0e12)
    assert sb["excess_above_below_sill_m3"] == pytest.approx(1.0e12)
    assert sb["target_in_gap"] is True
    assert sb["newly_admitted_deep_nodes"] == 2
    assert sb["deep_booked_lake_liquid_m3"] == pytest.approx(60.0 * 1e10)
    assert sb["deep_sub1m_lake_liquid_m3"] == pytest.approx(0.5 * 1e10)
    assert sb["deep_lake_ice_m3"] == pytest.approx(5.0 * 1e10)
    # Free room above booked occupied floor: node 2 has 0 - (-100 + 65) = 35 m;
    # node 3 has a 0.5 m sub-1 m pond (excluded from trapped), so 0 - (-100) = 100 m.
    assert sb["deep_free_capacity_above_lake_m3"] == pytest.approx((35.0 + 100.0) * 1e10)
    assert sb["branch_b_eval"]["feasible"] is True
    assert sb["branch_b_eval"]["closure_residual_m3"] == pytest.approx(0.0, abs=1e4)
    assert sb["branch_b_eval"]["fill_level_m"] == pytest.approx(-17.5)
    assert sb["seed_retry"]["closed"] is True
    assert sb["seed_retry"]["below_sill"] is True


def test_probe_1321_apply_march_preset_validates():
    probe = _load_probe_1321()
    orig = probe.ice_sheet.MARCH_COST
    try:
        probe._apply_march_preset("trend-1k")
        assert probe.ice_sheet.MARCH_COST == probe.ice_sheet.MARCH_COST_PRESETS["trend-1k"]
        with pytest.raises(ValueError, match="Unknown --march-preset"):
            probe._apply_march_preset("nonexistent-preset")
    finally:
        probe.ice_sheet.MARCH_COST = orig


def test_probe_1321_observe_trace_retains_pass_fail_pass_transient(monkeypatch):
    probe = _load_probe_1321()
    monkeypatch.setattr(probe.planet_gate_lib, "cohort_entries", lambda cohort: [{"seed": 11}])

    class _StepWorld(_FakeWorld):
        def __init__(self):
            super().__init__()
            self.plates = []
            self.steps_taken = 0
            self.sea_level_m = 0.0
            self.ocean_water_volume_m3 = 1e12
            self.hydrology_cache = None
            self.climate_cache = None

    seq = [True, False, True]
    call_idx = itertools.count()

    def fake_ledgers(world):
        ok = seq[min(next(call_idx) % len(seq), len(seq) - 1)]
        res = 0.0 if ok else 5e8
        return {
            "continental_balance_relative": 0.0,
            "craton_balance_relative": 0.0,
            "water_balance_relative": 0.0,
            "water_ledgers_missing": [],
            "water_inventory": {
                "ocean_water_volume_m3": 1e12,
                "liquid_ocean_water_volume_m3": 1e12 + res,
                "trapped_water_volume_m3": 0.0,
                "solver_tolerance_m3": 1e6,
                "shoreline_residual_m3": res,
                "shoreline_residual_relative": res / 1e12,
                "budget_residual_relative": 0.0,
                "checks": {
                    "total_nonnegative": True,
                    "liquid_nonnegative": True,
                    "trapped_nonnegative": True,
                    "trapped_within_total": True,
                    "shoreline_matches_budget": ok,
                    "multiplier_matches_budget": True,
                },
            },
        }

    w = _StepWorld()
    monkeypatch.setattr(probe.gate, "_ledgers", fake_ledgers)
    trace = probe.gate._new_trace(w)
    for _ in range(3):
        probe.gate._observe_trace(w, trace)
    assert trace["steps_observed"] == 3
    assert trace["inventory_checks"]["shoreline_matches_budget"] is False
    assert probe.gate._trace_passed(trace) is False


def test_probe_1321_stop_after_recovery_captures_failing_step(monkeypatch, tmp_path):
    probe = _load_probe_1321()
    monkeypatch.setattr(probe.planet_gate_lib, "cohort_entries", lambda cohort: [{"seed": 11, "node_density": 1}])

    class _FakeRunWorld(_FakeWorld):
        def __init__(self):
            super().__init__()
            self.plates = []
            self.steps_taken = 0
            self.sea_level_m = 0.0
            self.ocean_water_volume_m3 = 1e12
            self.hydrology_cache = None
            self.climate_cache = None

    monkeypatch.setattr(
        probe.planet_gate_lib, "prepare_starting_world",
        lambda entry, **kw: (_FakeRunWorld(), {"planned_age_myr": 0.0}),
    )
    monkeypatch.setattr(probe.gate, "_fork_world", lambda w: _FakeRunWorld())
    monkeypatch.setattr(probe, "_collect_provenance", lambda root, sha=None, preset=None: {"head_sha": "abc"})
    monkeypatch.setattr(probe, "_analyze_frozen_failure", lambda w: {"stub": True})
    monkeypatch.setattr(probe.gate, "_event_counts", lambda w, since=None: (0, 0))

    forwarded_kwargs = []

    def fake_step(w, dt):
        w.steps_taken += 1
        w.elapsed_years += dt
        # Exercise real keyword forwarding of eustasy.update_sea_level(w, partial_fill=True).
        probe.eustasy.update_sea_level(w, partial_fill=True)

    monkeypatch.setattr(probe.world_mod, "step_world", fake_step)
    monkeypatch.setattr(
        probe.eustasy, "update_sea_level",
        lambda w, *, partial_fill=False: forwarded_kwargs.append(partial_fill),
    )

    def fake_inv(w):
        ok = w.steps_taken != 2
        res = 0.0 if ok else 5e8
        return {
            "ocean_water_volume_m3": 1e12,
            "liquid_ocean_water_volume_m3": 1e12 + res,
            "trapped_water_volume_m3": 0.0,
            "solver_tolerance_m3": 1e6,
            "shoreline_residual_m3": res,
            "shoreline_residual_relative": res / 1e12,
            "budget_residual_relative": 0.0,
            "checks": {
                "total_nonnegative": True,
                "liquid_nonnegative": True,
                "trapped_nonnegative": True,
                "trapped_within_total": True,
                "shoreline_matches_budget": ok,
                "multiplier_matches_budget": True,
            },
        }

    monkeypatch.setattr(probe.gate, "_inventory_metrics", fake_inv)
    monkeypatch.setattr(probe.gate, "_ledgers", lambda w: {
        "continental_balance_relative": 0.0,
        "craton_balance_relative": 0.0,
        "water_balance_relative": 0.0,
        "water_ledgers_missing": [],
        "water_inventory": fake_inv(w),
    })

    args = SimpleNamespace(
        expected_root=str(REPO_ROOT),
        expected_sha=None,
        march_preset=None,
        cohort="heldout",
        row="earth_control:0:11",
        steps=5,
        dt_years=1_000_000.0,
        stop_after_recovery=True,
        earth_parity=False,
        out=str(tmp_path / "out.json"),
    )
    report = probe._run_row(args)
    assert report["saw_failure"] is True
    assert report["stopped_after_recovery"] is True
    assert report["steps_executed"] == 3
    assert report["worst_step_index"] == 2
    assert report["trace_passed"] is False
    assert forwarded_kwargs == [True, True, True]


def test_probe_1321_real_step_world_and_observe_trace_across_spill_gap():
    """End-to-end 3-step real `step_world` + `_observe_trace` regression (sill 200 -> 0 -> 200 m)."""
    import numpy as np
    from app.hydroclimate import eustasy
    from app.plates import collect_all_accounting_areas_m2
    from app.elevation_lines import line_spacing_rad
    from app.world import World, step_world

    from .quad_fixtures import quad_plate

    plate = quad_plate(
        plate_id=1,
        elevation=np.array([-1000.0, 200.0, -100.0, -100.0]),
    )
    nbrs = np.array([[1, -1], [0, 2], [1, 3], [2, -1]], dtype=np.int64)
    seed = np.array([True, False, False, False])
    world = World(
        seed=1,
        plates=[plate],
        node_density=1.0,
        simulate_plate_movement=False,
        simulate_climate_biomes=False,
    )
    areas = collect_all_accounting_areas_m2(world.plates, line_spacing_rad(world.node_density))
    total = 1000.0 * float(areas[0]) + 50.0 * float(np.sum(areas[2:]))
    world.ocean_water_volume_m3 = total
    world.reference_water_volume_m3 = total
    world.water_inventory_multiplier = 1.0
    world.hydrology_cache = SimpleNamespace(
        points=np.zeros((4, 3)), neighbor_idx=nbrs, is_ocean=seed,
    )
    eustasy.update_sea_level(world, partial_fill=True)
    trace = stepped._new_trace(world)
    for sill in (200.0, 0.0, 200.0):
        elev = plate.collect("elevation").copy()
        elev[1] = sill
        plate.set_fields_on_plate(elevation=elev)
        step_world(world, 1_000_000.0)
        stepped._observe_trace(world, trace)
        inv = stepped._inventory_metrics(world)
        assert inv["checks"]["shoreline_matches_budget"] is True
        if sill == 0.0:
            assert world.partial_ocean_fill is not None
        else:
            assert world.partial_ocean_fill is None
    assert trace["steps_observed"] == 3
    assert trace["inventory_checks"]["shoreline_matches_budget"] is True
    assert stepped._trace_passed(trace) is True
