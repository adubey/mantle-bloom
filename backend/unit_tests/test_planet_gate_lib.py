"""Unit tests for the RFC 0025 gate helpers and stepped-gate traces."""

from __future__ import annotations

import importlib.util
import sys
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


class _FakeWorld:
    def __init__(self, elapsed_years: float = 0.0):
        self.elapsed_years = elapsed_years
        self.node_density = 1.0
        self.climate_density = 1.0
        self.events: list[tuple[float, str]] = []
        self.last_steps = 0


def test_prepare_starting_world_reconstructs_planned_age_when_no_save(monkeypatch):
    import app.world as world_mod

    monkeypatch.setattr(gate_lib, "load_saved_world", lambda entry: (None, None, None))
    steps: list[float] = []

    def fake_step(world, dt):
        steps.append(dt)
        world.elapsed_years += dt

    monkeypatch.setattr(world_mod, "step_world", fake_step)
    entry = {"seed": 7, "node_density": 1, "target_myr": 2.0, "step_years": 1_000_000.0}
    generated = []

    def generate_fn(overrides):
        generated.append(dict(overrides))
        return _FakeWorld()

    world, meta = gate_lib.prepare_starting_world(
        entry, generate_fn=generate_fn, overrides={"moon_count": 2}, age_step_years=1_000_000.0,
    )
    assert generated == [{"moon_count": 2}]
    assert steps == [1_000_000.0, 1_000_000.0]
    assert meta["source"] == "reconstructed"
    assert meta["planned_age_myr"] == 2.0
    assert meta["target_age_myr"] == 2.0
    assert meta["start_age_myr"] == pytest.approx(2.0)
    assert world.elapsed_years == pytest.approx(2_000_000.0)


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


def test_g7_reports_distinct_fine_and_coarse_schedule_metrics(monkeypatch):
    entry = {"seed": 11, "node_density": 1, "target_myr": 1.0, "filename": ""}
    monkeypatch.setattr(stepped, "cohort_entries", lambda cohort, max_worlds=None: [entry])
    monkeypatch.setattr(
        stepped, "prepare_starting_world",
        lambda entry, **kwargs: (
            _FakeWorld(elapsed_years=1_000_000.0),
            {"source": "reconstructed", "start_age_myr": 1.0},
        ),
    )
    monkeypatch.setattr(stepped, "_fork_world", lambda world: _FakeWorld(elapsed_years=world.elapsed_years))

    def fake_schedule(world, total_years, steps, trace=None):
        world.last_steps = steps
        world.elapsed_years += total_years

    monkeypatch.setattr(stepped, "_step_schedule", fake_schedule)
    monkeypatch.setattr(stepped, "_new_trace", lambda world=None: {"steps_observed": 1})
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
    args = SimpleNamespace(
        max_worlds=1, max_age_myr=None, age_step_years=1_000_000.0,
        g7_total_years=200_000.0, g7_fine_steps=2, g7_coarse_steps=1,
        render_width=64, render_height=32, skip_node_density=True,
        seed=11, node_density=1.0, climate_density=1.0, fluid_density=1.0,
    )
    report = stepped._run_g7(args, "smoke")
    assert len(report["worlds"]) == 3
    for row in report["worlds"]:
        assert row["metrics"]["relief_p95_m"] == 2.0
        assert row["coarse_metrics"]["relief_p95_m"] == 1.0
        assert row["relative_differences"]["relief_p95_m"] == pytest.approx(0.5)
        assert row["start"]["start_age_myr"] == 1.0
