"""The #1287 pressure probe fails a solve that breaches any of its limits."""

import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "bin" / "debug"))

import planet_pressure_checks  # noqa: E402
from planet_pressure_checks import solve_passes  # noqa: E402

PASSING = {
    "solved_vapour_mean_kg_m2": 10.0, "nonnegative": True, "wind_finite": True,
    "temperature_min_c": -60.0, "temperature_max_c": 40.0, "wind_force_residual": 1e-15,
    "linear_residual": 1e-9, "closure_iterations": 9, "ledger_residual": 1e-12,
    "interface_residual": 0.0, "parent_residual": 0.0, "strict_retries": 0, "seed_failures": 0,
    "boiling_warning": False, "boiling_expected": False, "saturation_used_world_atmosphere": True,
    "saturation_depth_is_production": True, "saturation_within_ceiling": True,
    "humidity_column_ratio": 1.0,
}


def test_a_clean_solve_passes():
    assert solve_passes(PASSING)


@pytest.mark.parametrize("name, breach", [
    ("nonnegative", False), ("wind_finite", False), ("temperature_max_c", 600.0), ("temperature_min_c", -300.0),
    ("temperature_min_c", float("nan")),
    ("wind_force_residual", 1e-11), ("linear_residual", 2e-8), ("linear_residual", float("nan")),
    ("closure_iterations", 201), ("ledger_residual", 1e-7), ("interface_residual", 1e-11),
    ("parent_residual", 1e-11), ("strict_retries", 1), ("seed_failures", 1),
    ("boiling_warning", True), ("saturation_used_world_atmosphere", False),
    ("saturation_depth_is_production", False), ("saturation_within_ceiling", False),
    ("humidity_column_ratio", 1.5),
])
def test_each_limit_fails_the_solve(name, breach):
    assert not solve_passes({**PASSING, name: breach})


@pytest.mark.parametrize("failing", [None, 1, 2])
def test_a_failed_intermediate_solve_fails_the_repeatability_section(monkeypatch, failing):
    from types import SimpleNamespace

    calls = []

    def solve(_world, _density):
        fields = SimpleNamespace(**{
            name: np.zeros(1) for name in ("humidity_g_kg", "precipitation_mm", "wind_u", "wind_v")
        })
        calls.append(None)
        return {"ok": len(calls) - 1 != failing, "strict_retries": 0, "seed_failures": 0}, fields

    monkeypatch.setattr(planet_pressure_checks, "_solve", solve)
    report = planet_pressure_checks._interleaved(SimpleNamespace(), 0.5)
    assert report["earth_repeats_exactly_after_thin_and_thick"]
    assert report["pass"] is (failing is None)


CLEAN_STEP = {
    "nonnegative": True, "wind_finite": True, "published_fields_ok": True,
    "ledger_residual": 1e-12, "linear_residual": 1e-9, "closure_iterations": 9,
    "interface_residual": 0.0, "parent_residual": 0.0, "wind_force_residual": 1e-15,
    "strict_retries": 0, "seed_failures": 0,
}


@pytest.mark.parametrize("name, breach", [
    ("ledger_residual", 1e-7), ("linear_residual", 2e-8), ("closure_iterations", 201),
    ("interface_residual", 1e-10), ("parent_residual", 1e-5), ("wind_force_residual", 1e-5),
    ("strict_retries", 1), ("seed_failures", 1),
])
def test_a_bad_first_step_fails_even_when_the_second_is_clean(name, breach):
    assert planet_pressure_checks.step_passes([CLEAN_STEP])
    steps = [[{**CLEAN_STEP, name: breach}], [CLEAN_STEP]]
    assert not all(planet_pressure_checks.step_passes(step) for step in steps)


def test_a_step_without_a_climate_solve_fails():
    assert not planet_pressure_checks.step_passes([])


def _fake_solver(monkeypatch, failing):
    from types import SimpleNamespace

    calls = []

    def solve(_world, _density):
        fields = SimpleNamespace(**{
            name: np.zeros(1) for name in ("humidity_g_kg", "precipitation_mm", "wind_u", "wind_v")
        })
        calls.append(None)
        row = {"ok": len(calls) - 1 != failing, "strict_retries": 0, "seed_failures": 0, "seconds": 1.0}
        return row, fields

    monkeypatch.setattr(planet_pressure_checks, "_solve", solve)
    monkeypatch.setattr(planet_pressure_checks, "_apply", lambda _world, _settings: None)


@pytest.mark.parametrize("failing", [None, 0, 1])
def test_a_failed_solve_fails_the_composition_row(monkeypatch, failing):
    from types import SimpleNamespace

    from app.world import World

    _fake_solver(monkeypatch, failing)
    monkeypatch.setattr(
        planet_pressure_checks.planet, "effective_atmosphere",
        lambda _w: SimpleNamespace(pressure_bar=2.0, greenhouse_optical_depth=1.0),
    )
    rows = planet_pressure_checks._composition(World(seed=1), 0.5)
    assert rows[0]["ok"] is (failing is None)


@pytest.mark.parametrize("failing", [None, 7])
def test_a_failed_repeat_fails_the_timing_section(monkeypatch, failing):
    from types import SimpleNamespace

    _fake_solver(monkeypatch, failing)
    assert planet_pressure_checks._timing(SimpleNamespace(), 0.5)["pass"] is (failing is None)


@pytest.mark.parametrize("fault", [None, "vapour", "current", "humidity", "temperature"])
def test_stepped_rejects_a_bad_first_step_followed_by_a_clean_one(monkeypatch, fault):
    from types import SimpleNamespace

    steps = []

    def cache(bad):
        fields = {name: np.ones((2, 2)) for name in (
            "air_temperature_c", "ocean_temperature_c", "humidity_g_kg", "precipitation_mm",
            "wind_u", "wind_v", "current_u", "current_v",
        )}
        if bad == "current":
            fields["current_u"] = np.full((2, 2), np.nan)
        if bad == "humidity":
            fields["humidity_g_kg"] = np.full((2, 2), -1.0)
        if bad == "temperature":
            fields["air_temperature_c"] = np.full((2, 2), 600.0)
        return SimpleNamespace(lat_deg=np.array([45.0, -45.0]), **fields)

    def moisture(winds):
        bad = fault == "vapour" and len(steps) == 1
        vapour = np.array([-1.0 if bad else 1.0])
        water = SimpleNamespace(
            vapor_kg_m2=vapour, cloud_kg_m2=np.zeros(1), evaporation_kg_m2_s=np.zeros(1),
            precipitation_kg_m2_s=np.zeros(1), relative_ledger_residual=0.0,
        )
        season = SimpleNamespace(
            water=water, relative_linear_residual=0.0, closure_iterations=1,
            strict_retry=False, seed_failures=0,
        )
        return SimpleNamespace(seasons=(season,), interface_residual=0.0, max_parent_transfer_residual=0.0)

    def step(world, _dt):
        steps.append(None)
        wind = SimpleNamespace(u=np.zeros(1), v=np.zeros(1), max_force_residual=0.0)
        planet_pressure_checks.climate_moisture.compute_seasonal_moisture((wind,))
        world.climate_cache = cache(fault if len(steps) == 1 else None)

    monkeypatch.setattr(planet_pressure_checks.climate_moisture, "compute_seasonal_moisture", moisture)
    monkeypatch.setattr(planet_pressure_checks.world_mod, "generate_world", lambda **_kw: SimpleNamespace())
    monkeypatch.setattr(planet_pressure_checks.world_mod, "step_world", step)
    report = planet_pressure_checks._stepped(1, 0.5)
    assert report["cases"][0]["ok"] is (fault is None)
    assert report["pass"] is (fault is None)


@pytest.mark.parametrize("hydrostatic", [True, False])
def test_the_general_probe_saturates_with_either_backend_signature(monkeypatch, hydrostatic):
    from types import SimpleNamespace

    import planet_parameters_probe as probe

    seen = {}

    def column(_temps, _hmix, **kwargs):
        seen.update(kwargs)
        return np.zeros(1)

    planet = SimpleNamespace(effective_atmosphere=lambda _w: SimpleNamespace(pressure_bar=2.0))
    if hydrostatic:
        planet.world_atmosphere = lambda _w: "atmosphere"
    monkeypatch.setattr(probe, "planet", planet)
    monkeypatch.setattr(probe.lfpm, "saturation_column", column)
    probe._saturation_columns(object(), np.zeros(1))
    assert seen == ({"atmosphere": "atmosphere"} if hydrostatic else {"surface_pressure_pa": 2e5})
