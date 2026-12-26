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


def test_a_scenario_hands_on_its_final_river_discharge_for_the_lesson_map(small_world_bytes):
    """The water lesson's map draws each river's weight from the stop's own discharge (#1220); it is the final pass's
    measured interval, one value per mesh node in the order the saved world's nodes are gathered."""
    import numpy as np

    from app import persistence

    world = persistence.load_world_bytes(small_world_bytes)
    nodes = len(plates.gather_node_positions(world.plates)[0])
    sunny = rr.run_scenario(small_world_bytes, 4.0, longer_years=None, max_passes=2)
    dim = rr.run_scenario(small_world_bytes, -4.0, longer_years=None, max_passes=2)
    for result in (sunny, dim):
        discharge = result.river_discharge_m3_s
        assert discharge is not None and discharge.shape == (nodes,)
        assert np.all(np.isfinite(discharge)) and np.all(discharge >= 0.0) and discharge.max() > 0.0
    assert not np.array_equal(sunny.river_discharge_m3_s, dim.river_discharge_m3_s), "the stops carry their own discharge"
    assert sunny.river_discharge_m3_s is not dim.river_discharge_m3_s


def test_scenario_order_does_not_change_a_result(small_world_bytes, monkeypatch):
    from types import SimpleNamespace

    # Observe the inputs to each pass. The nightly test checks the real solver's
    # order independence, including values withheld from an unconverged result (#1340).
    inputs = []

    def controlled_pass(save_bytes, multiplier, lagged_rain_mm, years, spinup_years):
        inputs.append(None if lagged_rain_mm is None else lagged_rain_mm.item())
        rain = 100 * multiplier + 0.2 * (len(inputs) - 1)
        read = SimpleNamespace(coarse_rain_mm=np.array([rain]))
        rows = {key: _row(key, years=multiplier) for key in rr.ROW_KEYS}
        return read, rows, rr.HydrologyArm({}, None, None, 0.0, 0.0), None

    monkeypatch.setattr(rr, "run_pass", controlled_pass)
    # Unequal weights expose a reversal or an ignored damping argument. For +4%,
    # pass two gets 0.25 * 103.8 + 0.75 * 104, and pass three mixes in 104.2.
    for change, initial, expected in [
        (0.0, None, [100.0, 100.15]),
        (4.0, 103.8, [103.95, 104.1375]),
        (0.0, None, [100.0, 100.15]),
    ]:
        inputs.clear()
        saved = None if initial is None else np.array([initial])
        monkeypatch.setattr(rr, "_saved_lagged_rain", lambda world: saved)
        result = rr.run_scenario(small_world_bytes, change, longer_years=None, max_passes=3, damping=0.25)
        assert result.converged
        assert inputs[0] == initial
        assert inputs[1:] == pytest.approx(expected)


def _steady(years=1.0, residence=10.0, **over):
    flow = 10.0 * years
    base = dict(years=years, opening_m3=residence * 10.0, closing_m3=residence * 10.0, inputs_m3=flow, exits_m3={"a": flow})
    base.update(over)
    return rs.Interval(**base)


def test_a_row_reports_a_longer_residence_time_only_when_that_interval_qualifies():
    one = _steady()
    qualified = rr._row_from_interval("rivers", one, _steady(years=5.0))
    assert qualified.status == rs.QUALIFIED and qualified.longer_residence_years == pytest.approx(10.0)
    # Still filling over the longer interval: no residence time is reported for it, and the row is not qualified.
    filling = rs.Interval(years=5.0, opening_m3=100.0, closing_m3=400.0, inputs_m3=350.0, exits_m3={"a": 50.0})
    unqualified = rr._row_from_interval("rivers", one, filling)
    assert unqualified.status == rs.STILL_FILLING and unqualified.longer_residence_years is None
    assert unqualified.residence_years is None
    none_given = rr._row_from_interval("rivers", one, None)
    assert none_given.status == rs.QUALIFIED and none_given.longer_residence_years is None
    missing = rr._row_from_interval("lakes", None, None)
    assert missing.status == rs.UNAVAILABLE and missing.reason == "missing_ledger"


def test_a_longer_interval_that_disagrees_marks_the_row_interval_sensitive():
    slower = rs.Interval(years=5.0, opening_m3=100.0, closing_m3=100.0, inputs_m3=34.0, exits_m3={"a": 34.0})
    row = rr._row_from_interval("rivers", _steady(), slower)
    assert row.status == rs.INTERVAL_SENSITIVE and row.residence_years is None


def test_the_atmosphere_row_tells_empty_from_no_outflow():
    empty = rs.AtmosphereAnnual(stock_m3=0.0, outflow_m3_per_year=0.0)
    dry = rs.AtmosphereAnnual(stock_m3=5.0, outflow_m3_per_year=0.0)

    def read(annual):
        audit = rs.OceanMaskAudit(1.0, 1.0, 0.0, 0.0)
        return rr.AtmosphereRead(annual, audit, None, [], True, 0.0, [])

    assert (rr._atmosphere_row(read(empty)).status, rr._atmosphere_row(read(empty)).reason) == (rs.EMPTY, "no_stock")
    assert (rr._atmosphere_row(read(dry)).status, rr._atmosphere_row(read(dry)).reason) == (rs.NO_OUTFLOW, "no_exits")


def test_a_spin_up_hands_its_water_state_to_the_next_interval(small_world_bytes):
    from app import persistence

    world = persistence.load_world_bytes(small_world_bytes)
    node_cloud = plates.gather_node_positions(world.plates)
    _, plates_in_order = node_cloud
    fields, _read = rr.solve_climate(world, node_cloud, None, np.zeros(climate.grid_dimensions(world.climate_density), dtype=bool))
    hydro = rr._solve_hydrology(world, node_cloud, fields, 1.0)
    assert plates.collect_all_river_water(plates_in_order).sum() == 0.0
    rr.commit_hydrology_state(world, plates_in_order, hydro)
    assert np.array_equal(plates.collect_all_river_water(plates_in_order), hydro.river_water_m)
    assert np.array_equal(plates.collect_all_lake_depth(plates_in_order), hydro.lake_depth)
    assert np.array_equal(plates.collect_all_glacier_depth(plates_in_order), hydro.glacier_depth)
    assert np.array_equal(plates.collect_all_lake_ice(plates_in_order), np.asarray(hydro.lake_ice_m))
    assert world.glacier_water_account_m3 == hydro.glacier_water_ledger.closing_m3
    assert plates.collect_all_river_water(plates_in_order).sum() > 0.0


def test_the_spin_up_opens_the_rivers_relaxed(small_world_bytes):
    cold = rr.run_scenario(small_world_bytes, 0.0, longer_years=None, max_passes=2, spinup_years=0.0)
    spun = rr.run_scenario(small_world_bytes, 0.0, longer_years=None, max_passes=2, spinup_years=1.0)
    assert cold.provenance["plates_river_water_m3_at_open"] == 0.0
    assert spun.provenance["plates_river_water_m3_at_open"] > 0.0
    river = spun.rows["rivers"]
    # Relaxed rivers hold roughly the same stock at both ends of the measured interval.
    assert abs(river.notes["closing_m3"] - river.notes["opening_m3"]) <= 0.1 * river.notes["opening_m3"]
    assert cold.rows["rivers"].longer_residence_years is None  # no longer interval was asked for


def test_run_scenario_feeds_the_longer_interval_through_to_the_rivers(small_world_bytes):
    """The longer arm must run (a different interval, its own hydrology) and reach `_row_from_interval`. Deleting the
    block, or handing it the one-year intervals twice, makes the rivers' longer time None or equal to the one-year time."""
    result = rr.run_scenario(small_world_bytes, 0.0, years=1.0, longer_years=2.0, max_passes=2)
    assert result.longer_interval_years == 2.0
    river = result.rows["rivers"]
    one_year = river.notes["unconverged_residence_years"]  # two passes cannot converge: withheld, number kept
    assert river.longer_residence_years is not None and one_year is not None
    assert river.longer_residence_years != one_year
    assert river.longer_residence_years == pytest.approx(one_year, rel=0.5)  # the same reservoir, a similar time
    assert river.interval_years == 1.0  # the displayed interval is the one-year one


def test_a_scenario_that_did_not_converge_serves_no_quotients(small_world_bytes):
    unsettled = rr.run_scenario(small_world_bytes, 0.0, longer_years=None, max_passes=2)
    assert not unsettled.converged
    for key in ("atmosphere", "ocean", "rivers"):
        row = unsettled.rows[key]
        assert row.status == rs.UNAVAILABLE and row.reason == "not_converged" and row.residence_years is None, key
        assert row.notes["unconverged_residence_years"] > 0.0, key
    settled = rr.run_scenario(small_world_bytes, 0.0, longer_years=None, max_passes=8)
    assert settled.converged
    assert settled.rows["rivers"].status == rs.QUALIFIED and settled.rows["rivers"].residence_years > 0.0


def test_withholding_leaves_the_pass_records_as_measured(small_world_bytes):
    """The atmosphere and ocean rows of the last pass are the rows withheld: the record must keep what the
    pass measured, or a reader cannot check the convergence claim from it."""
    unsettled = rr.run_scenario(small_world_bytes, 0.0, longer_years=None, max_passes=2)
    assert not unsettled.converged
    last = unsettled.passes[-1].rows
    for key in ("atmosphere", "ocean", "rivers"):
        assert last[key].status == rs.QUALIFIED and last[key].residence_years > 0.0, key
        assert "unconverged_residence_years" not in last[key].notes, key
        assert unsettled.rows[key].status == rs.UNAVAILABLE, key


@pytest.mark.parametrize("kwargs", [
    {"years": 0.0}, {"years": -1.0}, {"max_passes": 0},
    {"spinup_years": -1.0}, {"longer_years": -2.0}, {"years": 2.0, "longer_years": 2.0},
])
def test_other_numeric_arguments_are_validated_too(small_world_bytes, kwargs):
    with pytest.raises(ValueError):
        rr.run_scenario(small_world_bytes, 0.0, **kwargs)


@pytest.mark.parametrize("damping", [-0.1, 1.0, 1.5])
def test_damping_outside_zero_to_one_is_rejected(small_world_bytes, damping):
    with pytest.raises(ValueError):
        rr.run_scenario(small_world_bytes, 0.0, damping=damping)


def test_connected_only_share_is_zero_on_a_fresh_world(small_world_bytes):
    _read, rows, _arm, _fields = rr.run_pass(small_world_bytes, 1.0, None, 1.0)
    assert rows["ocean"].notes["connected_only_share"] <= rs.OCEAN_MASK_MISMATCH_MAX


def test_every_engine_file_a_scenario_runs_is_in_the_staleness_fingerprint(small_world_bytes):
    """The prepared dataset is only as fresh as its fingerprint is wide. Profile one real scenario (a changed
    sunlight, two climate passes so the lagged rain and damping run, the spin-up, the measured interval and the
    longer interval) and fail on any executed engine file that is neither fingerprinted nor excused. A profile
    sees called code, not constants: `test_lesson_water.py` reads the imports."""
    import cProfile
    import pstats

    from app import lesson_water

    root = Path(__file__).resolve().parents[2]
    app_dir = root / "backend" / "app"
    profile = cProfile.Profile()
    profile.enable()
    try:
        rr.run_scenario(small_world_bytes, 4.0, years=1.0, longer_years=2.0, max_passes=2)
    finally:
        profile.disable()
    executed = {
        Path(filename).resolve().relative_to(root).as_posix()
        for filename, _line, _name in pstats.Stats(profile).stats
        if filename.startswith(str(app_dir))
    }
    assert "backend/app/hydroclimate/reservoir_run.py" in executed  # the profile saw this checkout's files
    watched = {p.relative_to(root).as_posix() for p in lesson_water.manifest_files(root)}
    missing = executed - watched - set(lesson_water.EXECUTED_BUT_NOT_FINGERPRINTED)
    assert not missing, f"add to lesson_water.FINGERPRINT_MANIFEST (or excuse with a reason): {sorted(missing)}"
