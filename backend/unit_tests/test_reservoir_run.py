"""The lesson's engine runner: convergence rules, damping and the atmosphere oracle (#1220)."""

import sys
from pathlib import Path

import numpy as np
import pytest

from app import plates
from app.hydroclimate import climate, reservoir_run as rr, reservoirs as rs
from app.world import generate_world


def _row(key, status=rs.QUALIFIED, years=1.0):
    return rr.Row(key, 1.0, 1.0, {}, status, "", years if status == rs.QUALIFIED else None)


def _pass(index, rain_change, **years):
    rows = {key: _row(key, years=years.get(key, 1.0)) for key in rr.ROW_KEYS}
    return rr.PassRecord(index, rain_change, rows)


def test_rain_l1_change_is_relative_and_handles_a_dry_planet():
    assert rr.rain_l1_change(np.array([2.0, 2.0]), np.array([2.0, 3.0])) == pytest.approx(0.25)
    assert rr.rain_l1_change(np.zeros(2), np.zeros(2)) == 0.0
    assert rr.rain_l1_change(np.zeros(2), np.ones(2)) == float("inf")


def test_damped_lagged_rain_pulls_toward_the_previous_input():
    before, after = np.array([10.0, 0.0]), np.array([0.0, 10.0])
    assert np.array_equal(rr.damped_lagged_rain(before, after, 0.0), after)
    assert np.array_equal(rr.damped_lagged_rain(before, after, 0.5), np.array([5.0, 5.0]))
    assert np.array_equal(rr.damped_lagged_rain(None, after, 0.5), after)
    assert rr.damped_lagged_rain(before, None, 0.5) is None
    assert np.array_equal(rr.damped_lagged_rain(np.zeros(3), after, 0.5), after)  # shape mismatch: no mixing


def test_two_consecutive_converged_comparisons_and_three_passes_are_required():
    quiet = [_pass(i, 1e-4) for i in range(3)]
    assert rr.converged(quiet)
    assert not rr.converged(quiet[:2])  # fewer than MIN_PASSES
    assert not rr.converged([_pass(0, 1e-4), _pass(1, 1e-4), _pass(2, 1e-2)])  # rain still moving
    assert not rr.converged([_pass(0, None), _pass(1, 1e-2), _pass(2, 1e-4)])  # first comparison fails
    assert rr.converged([_pass(0, None), _pass(1, 1e-4), _pass(2, 1e-4)])  # pass 0 has no input to compare


def test_atmosphere_must_hold_within_half_a_display_step_between_passes():
    year = 1.0 / rs.DAYS_PER_YEAR
    close = [_pass(0, 1e-4, atmosphere=6.04 * year), _pass(1, 1e-4, atmosphere=6.06 * year),
             _pass(2, 1e-4, atmosphere=6.08 * year)]  # each step under 0.05 day, even across a 0.1-day rounding edge
    assert rr.converged(close)
    moving = [_pass(0, 1e-4, atmosphere=6.00 * year), _pass(1, 1e-4, atmosphere=6.06 * year),
              _pass(2, 1e-4, atmosphere=6.12 * year)]
    assert not rr.converged(moving)


def test_other_residence_times_must_agree_to_half_a_percent():
    assert rr.converged([_pass(i, 1e-4, rivers=1.0 + 0.002 * (i % 2)) for i in range(3)])  # wobble below tolerance
    moving = [_pass(0, 1e-4, rivers=1.000), _pass(1, 1e-4, rivers=1.010), _pass(2, 1e-4, rivers=1.020)]
    assert not rr.converged(moving)


def test_a_change_of_exactly_the_tolerance_converges_for_both_kinds_of_row():
    year = 1.0 / rs.DAYS_PER_YEAR
    on_the_edge = [_pass(0, 1e-4, atmosphere=6.00 * year, rivers=1.0), _pass(1, 1e-4, atmosphere=6.05 * year, rivers=1.0),
                   _pass(2, 1e-4, atmosphere=6.10 * year, rivers=1.0)]
    assert rr.converged(on_the_edge)


def test_a_changed_status_between_passes_blocks_convergence():
    passes = [_pass(0, 1e-4), _pass(1, 1e-4), _pass(2, 1e-4)]
    passes[2].rows["lakes"] = _row("lakes", status=rs.STILL_FILLING)
    assert not rr.converged(passes)


@pytest.fixture(scope="module")
def small_world_bytes():
    from app import persistence

    return persistence.save_world_bytes(generate_world(seed=3, num_plates=8))


def test_atmosphere_rows_match_the_rfc0022_diagnostic_on_a_real_solve(small_world_bytes):
    """Oracle: `season_water_budget` (bin/debug) is the existing, independent atmospheric
    residence-time calculation; the lesson's per-season value must equal it."""
    from app import persistence

    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "bin" / "debug"))
    try:
        from rfc0022_climate_metrics import season_water_budget
    finally:
        sys.path.pop(0)

    world = persistence.load_world_bytes(small_world_bytes)
    seen = []
    climate.compute_climate(
        world, *climate.grid_dimensions(world.climate_density), node_cloud=plates.gather_node_positions(world.plates),
        on_moisture_solved=lambda surface, result: seen.append((surface, result)),
    )
    (surface, result), = seen
    for wind, solution in zip(surface.wind.seasons, result.seasons, strict=True):
        theirs = season_water_budget(wind.declination_rad, solution, surface.coarse_ocean)["residence_time_days"]
        ours = rs.atmosphere_season(
            solution.water.vapor_kg_m2, solution.water.cloud_kg_m2, solution.water.effective_precipitation_kg_m2_s,
            solution.water.evaporation_kg_m2_s, surface.geometry.coarse.pixel_area_m2,
        ).residence_days
        assert ours == pytest.approx(theirs, rel=1e-10)


def test_a_pass_reads_every_reservoir_and_the_ocean_masks_agree_on_a_fresh_world(small_world_bytes):
    read, rows, arm, fields = rr.run_pass(small_world_bytes, 1.0, None, 1.0)
    assert set(rows) == set(rr.ROW_KEYS)
    assert rows["atmosphere"].status == rs.QUALIFIED and rows["atmosphere"].residence_years > 0
    assert rows["ocean"].status == rs.QUALIFIED and rows["ocean"].notes["excluded_share"] <= rs.OCEAN_MASK_MISMATCH_MAX
    assert read.balance_ok and read.coarse_rain_mm is not None
    for key in ("rivers", "lakes", "ice"):
        assert rows[key].imbalance_m3 is not None
        assert abs(rows[key].imbalance_m3) <= rs.balance_tolerance_m3(
            arm.intervals[key].inputs_m3, arm.intervals[key].total_exits_m3), key


def test_scenario_order_does_not_change_a_result(small_world_bytes):
    first = rr.run_scenario(small_world_bytes, 0.0, longer_years=None, max_passes=3)
    rr.run_scenario(small_world_bytes, 4.0, longer_years=None, max_passes=3)
    again = rr.run_scenario(small_world_bytes, 0.0, longer_years=None, max_passes=3)
    for key in rr.ROW_KEYS:
        assert first.rows[key].status == again.rows[key].status
        assert first.rows[key].residence_years == again.rows[key].residence_years
