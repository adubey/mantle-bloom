"""Reservoir stocks, flows and residence times from hand-built budgets (#1220)."""

from types import SimpleNamespace

import numpy as np
import pytest

from app import lithosphere
from app.hydroclimate import reservoirs as r
from app.hydroclimate.climate_moisture import SECONDS_PER_YEAR


def _interval(**over):
    base = dict(years=1.0, opening_m3=100.0, closing_m3=100.0, inputs_m3=10.0,
                exits_m3={"a": 6.0, "b": 4.0}, guard_loss_m3=0.0)
    base.update(over)
    return r.Interval(**base)


def test_steady_reservoir_has_stock_over_outflow_as_residence_time():
    iv = _interval()
    assert iv.imbalance_m3 == 0.0
    out = r.assess_interval(iv)
    assert out.status == r.QUALIFIED and out.residence_years == pytest.approx(10.0)
    assert iv.annual_outflow_m3 == 10.0


def test_annualizes_by_the_actual_interval_not_one_year():
    iv = _interval(years=5.0, inputs_m3=50.0, exits_m3={"a": 50.0})
    assert iv.annual_outflow_m3 == 10.0
    assert r.assess_interval(iv).residence_years == pytest.approx(10.0)


def test_mean_of_opening_and_closing_stock_is_used():
    iv = _interval(opening_m3=99.6, closing_m3=100.4, inputs_m3=10.8)
    assert iv.mean_stock_m3 == pytest.approx(100.0) and abs(iv.imbalance_m3) < 1e-9
    out = r.assess_interval(iv)
    assert out.status == r.QUALIFIED and out.residence_years == pytest.approx(10.0)


@pytest.mark.parametrize(
    "iv, status",
    [
        (_interval(closing_m3=150.0, inputs_m3=60.0), r.STILL_FILLING),
        (_interval(closing_m3=60.0, inputs_m3=0.0, exits_m3={"a": 40.0}), r.STILL_DRAINING),
    ],
)
def test_a_reservoir_still_filling_or_draining_gets_no_quotient(iv, status):
    assert abs(iv.imbalance_m3) < 1e-9
    out = r.assess_interval(iv)
    assert out.status == status and out.residence_years is None


def test_storage_change_threshold_is_ten_percent_of_what_left():
    inside = _interval(closing_m3=100.9, inputs_m3=10.9)
    outside = _interval(closing_m3=101.1, inputs_m3=11.1)
    assert r.assess_interval(inside).status == r.QUALIFIED
    assert r.assess_interval(outside).status == r.STILL_FILLING


def test_empty_and_no_outflow_and_nonfinite_are_distinct():
    assert r.assess_interval(_interval(opening_m3=0.0, closing_m3=0.0, inputs_m3=0.0,
                                       exits_m3={"a": 0.0})).status == r.EMPTY
    assert r.assess_interval(_interval(inputs_m3=0.0, exits_m3={"a": 0.0})).status == r.NO_OUTFLOW
    assert r.assess_interval(_interval(inputs_m3=float("nan"))).status == r.UNAVAILABLE
    assert r.assess_interval(_interval(years=0.0)).status == r.UNAVAILABLE


def test_a_budget_that_does_not_close_is_unavailable_not_silently_used():
    out = r.assess_interval(_interval(inputs_m3=12.0))  # 2 m^3 unaccounted of a 10 m^3 throughput
    assert out.status == r.UNAVAILABLE and out.reason == "accounting"


def test_guard_loss_above_a_thousandth_of_exits_is_unavailable():
    ok = _interval(exits_m3={"a": 10000.0}, inputs_m3=10000.0 + 9.0, guard_loss_m3=9.0)
    assert r.assess_interval(ok).status == r.QUALIFIED
    bad = _interval(exits_m3={"a": 10000.0}, inputs_m3=10000.0 + 11.0, guard_loss_m3=11.0)
    out = r.assess_interval(bad)
    assert out.status == r.UNAVAILABLE and out.reason == "guard_loss"


def test_interval_pair_accepts_residence_times_within_a_quarter_and_displays_the_one_year_value():
    one = _interval()
    near = _interval(years=5.0, inputs_m3=40.0, exits_m3={"a": 40.0})  # 100 / 8 = 12.5 y, ratio 1.25
    out = r.assess_pair(one, near)
    assert out.status == r.QUALIFIED and out.residence_years == pytest.approx(10.0)


def test_a_longer_interval_that_is_still_filling_disqualifies_the_pair():
    one = _interval()
    filling = _interval(years=5.0, inputs_m3=50.0, exits_m3={"a": 38.0}, closing_m3=112.0)
    out = r.assess_pair(one, filling)
    assert out.status == r.STILL_FILLING and out.residence_years is None


def test_interval_ratio_alone_marks_interval_sensitive():
    one = _interval()
    longer = _interval(years=5.0, inputs_m3=34.0, exits_m3={"a": 34.0}, opening_m3=100.0, closing_m3=100.0)
    # residence 100 / 6.8 = 14.7 y vs 10 y; balanced storage, so only the ratio disqualifies it.
    out = r.assess_pair(one, longer)
    assert out.status == r.INTERVAL_SENSITIVE and out.residence_years is None


def test_the_first_failing_interval_decides_the_status():
    filling = _interval(closing_m3=150.0, inputs_m3=60.0)
    assert r.assess_pair(filling, _interval()).status == r.STILL_FILLING
    assert r.assess_pair(_interval(), filling).status == r.STILL_FILLING


def test_river_budget_excludes_gross_outflow_and_counts_lake_overflow_as_input():
    ledger = SimpleNamespace(
        input_m3=90.0, lake_overflow_m3=10.0, initial_storage_m3=5.0, final_storage_m3=5.0,
        gross_outflow_m3=10_000.0, evaporation_m3=20.0, land_settlement_m3=30.0, ocean_export_m3=50.0,
    )
    iv = r.river_interval(ledger, years=2.0)
    assert iv.inputs_m3 == 100.0 and iv.total_exits_m3 == 100.0
    assert iv.annual_outflow_m3 == 50.0 and iv.imbalance_m3 == 0.0
    assert r.assess_interval(iv).residence_years == pytest.approx(0.1)


def test_lake_budget_excludes_internal_transfer_and_downstream_overflow():
    ledger = SimpleNamespace(
        external_supply_m3=100.0, evaporation_m3=30.0, sublimation_m3=5.0, overflow_out_m3=60.0,
        glacier_transfer_m3=5.0, internal_transfer_m3=9_999.0, overflow_to_ocean_m3=55.0,
    )
    iv = r.lake_interval(ledger, opening_m3=200.0, closing_m3=200.0, years=1.0)
    assert iv.total_exits_m3 == 100.0 and set(iv.exits_m3) == {"evaporation", "sublimation", "overflow", "to_glacier"}
    assert iv.imbalance_m3 == 0.0


def test_ice_budget_is_in_water_equivalent_and_excludes_bare_snowmelt():
    ledger = SimpleNamespace(
        opening_m3=1000.0, closing_m3=1000.0, accumulation_m3=100.0, lake_cap_transfer_m3=0.0,
        surface_melt_m3=60.0, basal_melt_m3=10.0, calved_m3=20.0, overflow_m3=10.0,
        snow_melted_m3=7_777.0, capped_m3=0.0,
    )
    iv = r.ice_interval(ledger, years=1.0)
    k = lithosphere.RHO_ICE / lithosphere.RHO_WATER
    assert iv.opening_m3 == pytest.approx(1000.0 * k)
    assert iv.total_exits_m3 == pytest.approx(100.0 * k) and iv.imbalance_m3 == pytest.approx(0.0)
    assert r.assess_interval(iv).residence_years == pytest.approx(10.0)  # density cancels in the ratio


def test_atmosphere_season_integrates_columns_over_equal_area_pixels():
    area = 4.0e6
    vapor, cloud = np.array([20.0, 30.0]), np.array([1.0, 1.0])
    rain = np.array([1.0e-5, 3.0e-5])
    season = r.atmosphere_season(vapor, cloud, rain, rain, pixel_area_m2=area)
    assert season.stock_m3 == pytest.approx(52.0 * area / lithosphere.RHO_WATER)
    assert season.outflow_m3_per_year == pytest.approx(4.0e-5 * area / lithosphere.RHO_WATER * SECONDS_PER_YEAR)


def test_atmosphere_season_matches_the_rfc0022_diagnostic_formula():
    # season_water_budget: (vapor.sum() + cloud.sum()) / rain.sum() / 86400, in days.
    rng = np.random.default_rng(3)
    vapor, cloud = rng.uniform(5, 30, 50), rng.uniform(0, 2, 50)
    rain, evap = rng.uniform(1e-6, 4e-5, 50), rng.uniform(1e-6, 4e-5, 50)
    season = r.atmosphere_season(vapor, cloud, rain, evap, pixel_area_m2=1.3e11)
    expected_days = (vapor.sum() + cloud.sum()) / rain.sum() / 86400.0
    assert season.residence_days == pytest.approx(expected_days, rel=1e-10)


def test_annual_atmosphere_is_ratio_of_means_not_mean_of_ratios():
    wet = r.AtmosphereSeason(stock_m3=10.0, outflow_m3_per_year=100.0, evaporation_m3_per_year=100.0)
    dry = r.AtmosphereSeason(stock_m3=10.0, outflow_m3_per_year=10.0, evaporation_m3_per_year=10.0)
    annual = r.atmosphere_annual([wet, dry])
    assert annual.residence_years == pytest.approx(10.0 / 55.0)
    mean_of_ratios = 0.5 * (wet.stock_m3 / wet.outflow_m3_per_year + dry.stock_m3 / dry.outflow_m3_per_year)
    assert annual.residence_years != pytest.approx(mean_of_ratios)
    with pytest.raises(ValueError):
        r.atmosphere_annual([])


def test_ocean_audit_separates_an_enclosed_basin_from_the_connected_ocean():
    evap = [np.array([1e-5, 1e-5, 1e-5, 1e-5])]
    moisture = np.array([True, True, True, False])
    connected = np.array([True, True, False, True])
    audit = r.ocean_mask_audit(evap, moisture, connected, pixel_area_m2=1e12)
    unit = 1e-5 * 1e12 / lithosphere.RHO_WATER * SECONDS_PER_YEAR
    assert audit.connected_evaporation_m3_per_year == pytest.approx(2 * unit)
    assert audit.moisture_ocean_evaporation_m3_per_year == pytest.approx(3 * unit)
    assert audit.excluded_evaporation_m3_per_year == pytest.approx(unit)
    assert audit.connected_only_evaporation_m3_per_year == pytest.approx(unit)
    assert audit.excluded_share == pytest.approx(1 / 3) and not audit.passes
    out = r.ocean_assessment(1.0e18, audit)
    assert out.status == r.UNAVAILABLE and out.reason == "ocean_mask_mismatch"


def test_ocean_turnover_uses_connected_evaporation_when_masks_agree():
    evap = [np.full(4, 2e-5), np.full(4, 4e-5)]
    mask = np.array([True, True, True, True])
    audit = r.ocean_mask_audit(evap, mask, mask, pixel_area_m2=1e12)
    out = r.ocean_assessment(1.0e17, audit)
    flow = 3e-5 * 4 * 1e12 / lithosphere.RHO_WATER * SECONDS_PER_YEAR
    assert out.status == r.QUALIFIED and out.residence_years == pytest.approx(1.0e17 / flow)
    assert r.ocean_assessment(0.0, audit).status == r.EMPTY
    assert r.ocean_assessment(float("nan"), audit).status == r.UNAVAILABLE


def test_ocean_with_no_connected_evaporation_has_no_outflow():
    audit = r.ocean_mask_audit([np.zeros(3)], np.array([True] * 3), np.array([True] * 3), pixel_area_m2=1e12)
    assert r.ocean_assessment(1.0e17, audit).status == r.NO_OUTFLOW


def test_balance_tolerance_scales_with_throughput_and_has_an_absolute_floor():
    assert r.balance_tolerance_m3(0.0, 0.0) == 1.0
    assert r.balance_tolerance_m3(1e12, 5.0) == pytest.approx(1e4)


def test_annual_atmosphere_reports_the_mean_evaporation_beside_its_outflow():
    wet = r.AtmosphereSeason(stock_m3=10.0, outflow_m3_per_year=100.0, evaporation_m3_per_year=120.0)
    dry = r.AtmosphereSeason(stock_m3=10.0, outflow_m3_per_year=10.0, evaporation_m3_per_year=20.0)
    assert r.atmosphere_annual([wet, dry]).evaporation_m3_per_year == 70.0


def test_ocean_gate_also_fails_when_connected_ocean_is_called_land_by_the_moisture_grid():
    # Equal evaporation on four pixels; the moisture grid calls two connected pixels land, so half the
    # connected ocean's flow is missing from the quotient while nothing is "excluded".
    evap = [np.full(4, 1e-5)]
    moisture = np.array([True, True, False, False])
    connected = np.array([True, True, True, True])
    audit = r.ocean_mask_audit(evap, moisture, connected, pixel_area_m2=1e12)
    assert audit.excluded_share == 0.0
    assert audit.connected_only_share == pytest.approx(0.5)
    assert not audit.passes
    out = r.ocean_assessment(1.0e18, audit)
    assert out.status == r.UNAVAILABLE and out.reason == "ocean_mask_mismatch"


def test_ocean_gate_tolerates_a_one_percent_miss_in_either_direction():
    evap = [np.concatenate([np.full(99, 1e-5), np.full(1, 1e-5)])]
    base = np.ones(100, dtype=bool)
    small_excluded = r.ocean_mask_audit(evap, base, np.concatenate([base[:99], [False]]), 1e12)
    small_connected_only = r.ocean_mask_audit(evap, np.concatenate([base[:99], [False]]), base, 1e12)
    assert small_excluded.passes and small_connected_only.passes


def test_a_fast_reservoir_whose_stock_is_still_moving_gets_no_midpoint_quotient():
    # Rivers in the ETOPO pilot: stock 232 -> 381 (about +49% of its mean) against 35,960 of annual
    # outflow, so the change is 0.4% of the throughput. The midpoint of a reservoir that relaxes in
    # days is not its time-mean stock, so the stock-relative rule must catch it.
    iv = _interval(opening_m3=232.0, closing_m3=381.0, inputs_m3=35_960.0 + 149.0, exits_m3={"a": 35_960.0})
    assert abs(iv.imbalance_m3) < 1e-9
    assert iv.storage_change_fraction < r.STEADY_STORAGE_CHANGE
    out = r.assess_interval(iv)
    assert out.status == r.STILL_FILLING and out.residence_years is None and out.reason == "storage_change"


def test_a_fast_reservoir_that_has_relaxed_still_qualifies():
    iv = _interval(opening_m3=380.0, closing_m3=381.0, inputs_m3=35_960.0 + 1.0, exits_m3={"a": 35_960.0})
    out = r.assess_interval(iv)
    assert out.status == r.QUALIFIED and out.residence_years == pytest.approx(380.5 / 35_960.0)
