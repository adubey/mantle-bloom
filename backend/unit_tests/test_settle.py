"""Settling a saved world's lakes and ice before the water lesson measures it (#1220, milestone 8)."""

import numpy as np
import pytest

from app import persistence, plates
from app.elevation_lines import line_spacing_rad
from app.hydroclimate import settle
from app.world import generate_world


def _point(years, lake=100.0, ice=200.0):
    return settle.SettlePoint(years, lake, ice, 1.0, 0.0)


def test_relative_change_is_a_share_of_the_mean_and_two_empty_stores_did_not_change():
    assert settle.relative_change(100.0, 110.0) == pytest.approx(10.0 / 105.0)
    assert settle.relative_change(110.0, 100.0) == settle.relative_change(100.0, 110.0)
    assert settle.relative_change(0.0, 0.0) == 0.0
    assert settle.relative_change(0.0, 5.0) == 2.0


def test_nothing_is_settled_before_a_whole_window_has_run():
    history = [_point(100.0), _point(200.0)]
    assert not settle.is_settled(history, window_years=1000.0)
    assert not settle.is_settled([], window_years=100.0)
    assert settle.is_settled(history, window_years=100.0), "two flat points a window apart are settled"


def test_one_store_still_moving_blocks_settling():
    flat = [_point(100.0), _point(200.0)]
    assert settle.is_settled(flat, window_years=100.0)
    lakes_moving = [_point(100.0, lake=100.0), _point(200.0, lake=101.0)]
    assert not settle.is_settled(lakes_moving, window_years=100.0, tolerance=5e-3)
    ice_moving = [_point(100.0, ice=200.0), _point(200.0, ice=202.0)]
    assert not settle.is_settled(ice_moving, window_years=100.0, tolerance=5e-3)
    assert settle.is_settled(ice_moving, window_years=100.0, tolerance=2e-2), "a looser bound accepts the same history"


def test_the_window_looks_back_from_the_last_point_not_from_the_start():
    """A store that moved early and then stopped is settled; one that is moving now is not."""
    history = [_point(100.0, lake=50.0), _point(200.0, lake=100.0), _point(300.0, lake=100.0), _point(400.0, lake=100.0)]
    assert settle.is_settled(history, window_years=200.0)
    assert not settle.is_settled(history[:2], window_years=100.0)


def test_a_store_that_swings_inside_the_window_is_not_settled_even_if_its_two_ends_agree():
    """The climate is refreshed once a window, so a swing between refreshes could pass an endpoint-only test."""
    history = [_point(100.0, lake=100.0), _point(200.0, lake=110.0), _point(300.0, lake=100.0)]
    assert settle.window_change(history, 200.0, lambda p: p.lake_m3) == 0.0
    assert settle.window_swing(history, 200.0, lambda p: p.lake_m3) == pytest.approx(10.0 / (310.0 / 3.0))
    assert not settle.is_settled(history, window_years=200.0, tolerance=5e-3)
    assert settle.is_settled(history, window_years=200.0, tolerance=0.2), "a looser bound accepts the same history"
    assert settle.window_swing([], 100.0, lambda p: p.lake_m3) is None
    assert settle.window_swing([settle.SettlePoint(100.0, 5.0, None, None, 0.0)], 100.0, lambda p: p.ice_m3) is None


def test_a_world_with_no_ice_is_settled_when_its_lakes_are():
    no_ice = [settle.SettlePoint(100.0, 5.0, None, None, 0.0), settle.SettlePoint(200.0, 5.0, None, None, 0.0)]
    assert settle.is_settled(no_ice, window_years=100.0)
    assert settle.window_change(no_ice, 100.0, lambda p: p.ice_m3) is None


@pytest.fixture(scope="module")
def small_world_bytes():
    return persistence.save_world_bytes(generate_world(seed=3, num_plates=8))


def test_bad_settings_are_refused(small_world_bytes):
    for bad in ({"chunk_years": 0.0}, {"refresh_years": 10.0, "chunk_years": 50.0}, {"window_years": 10.0, "chunk_years": 50.0},
                {"max_years": 10.0, "chunk_years": 50.0}, {"damping": 1.0}, {"tolerance": 0.0}, {"tolerance": -1e-3}):
        with pytest.raises(ValueError):
            settle.settle_hydrology(small_world_bytes, **{"chunk_years": 50.0, **bad})


def test_a_world_that_is_still_changing_is_returned_unsettled_at_the_year_limit(small_world_bytes):
    result = settle.settle_hydrology(
        small_world_bytes, chunk_years=50.0, refresh_years=100.0, window_years=100.0, max_years=150.0, tolerance=1e-9,
    )
    assert not result.settled
    assert result.years == 150.0
    assert [p.years for p in result.history] == [50.0, 100.0, 150.0]
    assert result.lake_change is not None and result.lake_change > 1e-9
    # The small world's ice does not move under the test configuration, so only the lakes drive this.
    assert result.ice_change is not None


def test_a_loose_rule_stops_at_the_first_full_window_and_the_settled_save_carries_the_water(small_world_bytes):
    """The save is what the lesson starts from, so it must hold the stores the loop measured, with the
    geography unchanged. Fails if `commit_hydrology_state` misses a field or the loop saves the unsettled world."""
    result = settle.settle_hydrology(
        small_world_bytes, chunk_years=50.0, refresh_years=100.0, window_years=100.0, max_years=500.0, tolerance=10.0,
    )
    assert result.settled and result.years == 150.0, "stops once the history reaches back a whole window (first point at 50, last at 150)"
    before = persistence.load_world_bytes(small_world_bytes)
    after = persistence.load_world_bytes(result.save_bytes)
    _, order_after = plates.gather_node_positions(after.plates)
    _, order_before = plates.gather_node_positions(before.plates)
    areas = plates.collect_all_accounting_areas_m2(order_after, line_spacing_rad(after.node_density))
    held = float(np.dot(areas, plates.collect_all_lake_depth(order_after)) + np.dot(areas, plates.collect_all_lake_ice(order_after)))
    assert held == pytest.approx(result.history[-1].lake_m3, rel=1e-9)
    assert held > 0.0 and np.dot(areas, plates.collect_all_lake_depth(order_before)) == 0.0, "the saved world started with no standing water"
    assert after.glacier_water_account_m3 is not None, "the ice account is written back with the other stores"
    assert np.array_equal(plates.collect_all_elevation(order_after), plates.collect_all_elevation(order_before)), "geography is held fixed"


def test_the_settled_save_floats_its_shoreline_on_the_stores_it_holds(small_world_bytes):
    """A live step re-solves sea level after its hydrology. Without that, water that moved into lakes or out of
    ice would leave the saved inventory unbalanced and the shoreline stale. Fails without `update_sea_level`."""
    from app.hydroclimate import eustasy

    result = settle.settle_hydrology(
        small_world_bytes, chunk_years=50.0, refresh_years=100.0, window_years=100.0, max_years=150.0, tolerance=10.0,
    )
    after = persistence.load_world_bytes(result.save_bytes)
    readout = eustasy.water_inventory_readout(after)
    assert abs(readout["water_inventory_residual_m3"]) <= eustasy.solver_tolerance_m3(after)
    assert all(abs(p.inventory_residual_m3) <= eustasy.solver_tolerance_m3(after) for p in result.history)
    assert after.sea_level_m == pytest.approx(result.history[-1].sea_level_m)
    start = persistence.load_world_bytes(small_world_bytes)
    assert after.sea_level_m != start.sea_level_m, "the lakes took water from the ocean, so the shoreline moved"
    assert result.history[-1].max_lake_depth_m > 0.0


def test_the_settled_save_keeps_the_last_solve_as_its_hydrology_cache(small_world_bytes):
    """The next measurement seeds its ice from this cache, so it must be the settled solve and not the start's."""
    result = settle.settle_hydrology(
        small_world_bytes, chunk_years=50.0, refresh_years=100.0, window_years=100.0, max_years=150.0, tolerance=10.0,
    )
    after = persistence.load_world_bytes(result.save_bytes)
    assert after.hydrology_cache is not None
    assert after.hydrology_cache_step == after.steps_taken
    held = float(np.max(after.hydrology_cache.lake_depth))
    assert held == pytest.approx(result.history[-1].max_lake_depth_m)
