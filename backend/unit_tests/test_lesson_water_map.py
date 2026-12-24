"""The builder side of the water lesson's map (#1220, milestone 9): what `lesson_water_map` reads from a settled world.

A small generated world is settled for a few years so it has lakes and a hydrology result; the committed Earth map is
checked in `test_lesson_water.py`."""

import numpy as np
import pytest
from scipy.spatial import cKDTree

from app import geometry, lesson_water_map as wm, lesson_water_map_format as fmt, persistence, plates
from app.elevation_lines import line_spacing_rad
from app.hydroclimate import hydrology, settle
from app.world import generate_world

STOPS = ["-4", "-2", "0", "2", "4"]


@pytest.fixture(scope="module")
def settled_world():
    start = persistence.save_world_bytes(generate_world(seed=3, num_plates=8))
    result = settle.settle_hydrology(
        start, chunk_years=50.0, refresh_years=100.0, window_years=100.0, max_years=150.0, tolerance=10.0,
    )
    return persistence.load_world_bytes(result.save_bytes)


@pytest.fixture(scope="module")
def built(settled_world):
    shared, mouths = wm.build_shared_map(settled_world)
    return shared, mouths, hydrology.display_cache(settled_world)


def _with_flows(shared: dict) -> dict:
    return {**shared, "river_flow_m3_s": {stop: [1.0] * len(shared["rivers"]) for stop in STOPS}}


def test_the_built_map_passes_the_servers_own_checks(built):
    shared, mouths, _ = built
    assert fmt.check_map(_with_flows(shared), STOPS)
    assert len(mouths) == len(shared["rivers"])


def test_a_world_without_a_current_hydrology_result_has_no_map(settled_world):
    stale = persistence.load_world_bytes(persistence.save_world_bytes(settled_world))
    stale.hydrology_cache = None
    with pytest.raises(wm.MapSourceMissing):
        wm.build_shared_map(stale)
    stale.hydrology_cache = settled_world.hydrology_cache
    stale.hydrology_cache_step = stale.steps_taken - 1  # a routing that no longer describes the world is not drawn
    with pytest.raises(wm.MapSourceMissing):
        wm.build_shared_map(stale)


def test_the_lakes_listed_and_the_rest_hold_all_the_standing_water(settled_world, built):
    shared, _, h = built
    areas = plates.collect_all_accounting_areas_m2(h.plates_in_order, line_spacing_rad(settled_world.node_density))
    wet = h.lake_depth > hydrology.LAKE_MIN_VISIBLE_DEPTH_M
    assert wet.any(), "the settled small world has lakes"
    expected_km3 = float(np.dot(areas[wet], h.lake_depth[wet]) / 1e9)
    got = sum(lake["volume_km3"] for lake in shared["lakes"]) + shared["other_lakes_km3"]
    assert got == pytest.approx(expected_km3, rel=1e-9)
    assert [lake["volume_km3"] for lake in shared["lakes"]] == sorted((lake["volume_km3"] for lake in shared["lakes"]), reverse=True)
    deepest = max(lake["max_depth_m"] for lake in shared["lakes"])
    assert deepest == pytest.approx(float(h.lake_depth.max()))


def test_a_lake_body_is_the_connected_standing_water_the_lake_inspector_shows(settled_world, built):
    shared, _, h = built
    bodies = hydrology.lake_components(h.lake_depth > hydrology.LAKE_MIN_VISIBLE_DEPTH_M, h.neighbor_idx)
    assert len(shared["lakes"]) == min(len(bodies), fmt.MAX_LAKES)
    areas = plates.collect_all_accounting_areas_m2(h.plates_in_order, line_spacing_rad(settled_world.node_density))
    largest = max(bodies, key=lambda members: float(np.dot(areas[members], h.lake_depth[members])))
    assert shared["lakes"][0]["volume_km3"] == pytest.approx(float(np.dot(areas[largest], h.lake_depth[largest]) / 1e9))
    assert shared["lakes"][0]["area_km2"] == pytest.approx(float(areas[largest].sum() / 1e6))


def test_the_raster_shows_the_ocean_where_the_mesh_has_it(built):
    shared, _, h = built
    weights = np.cos(np.radians(90.0 - (np.arange(fmt.GRID_ROWS) + 0.5) * (180.0 / fmt.GRID_ROWS)))
    ocean = 0.0
    for row, runs in enumerate(shared["rows"]):
        ocean += weights[row] * sum(length for value, length in zip(runs[0::2], runs[1::2]) if value == fmt.CLASS_OCEAN)
    raster_share = ocean / (weights.sum() * fmt.GRID_COLS)
    mesh_share = float(h.is_ocean.mean())
    assert raster_share == pytest.approx(mesh_share, abs=0.03), "a node stands for about the same area as a raster cell does"
    assert shared["ocean"]["area_km2"] > 0.0


def test_a_raster_cell_takes_the_class_of_the_node_nearest_its_centre(built):
    shared, _, h = built
    tree = cKDTree(np.asarray(h.points))
    rng = np.random.default_rng(1)
    lake_nodes = set(np.flatnonzero(h.lake_depth > hydrology.LAKE_MIN_VISIBLE_DEPTH_M).tolist())
    for _ in range(300):
        row, col = int(rng.integers(fmt.GRID_ROWS)), int(rng.integers(fmt.GRID_COLS))
        lat = 90.0 - (row + 0.5) * (180.0 / fmt.GRID_ROWS)
        lon = -180.0 + (col + 0.5) * (360.0 / fmt.GRID_COLS)
        _, node = tree.query(geometry.latlon_to_xyz(np.radians(lat), np.radians(lon)))
        got = fmt.cell_class(shared, row, col)
        assert (got == fmt.CLASS_OCEAN) == bool(h.is_ocean[node])
        assert (got >= fmt.CLASS_FIRST_LAKE) == (int(node) in lake_nodes and not h.is_ocean[node])


def test_the_ice_figures_describe_every_node_that_holds_ice(settled_world, built):
    shared, _, h = built
    areas = plates.collect_all_accounting_areas_m2(h.plates_in_order, line_spacing_rad(settled_world.node_density))
    ice = h.glacier_depth > 0.0
    ice_block = shared["ice"]
    if not ice.any():
        assert ice_block == {"area_km2": 0.0, "mean_thickness_m": 0.0, "max_thickness_m": 0.0, "water_km3": 0.0}
        return
    assert ice_block["area_km2"] == pytest.approx(float(areas[ice].sum() / 1e6))
    assert ice_block["water_km3"] == pytest.approx(0.917 * float(np.dot(areas[ice], h.glacier_depth[ice]) / 1e9))
    assert ice_block["mean_thickness_m"] * ice_block["area_km2"] * 1e6 == pytest.approx(float(np.dot(areas[ice], h.glacier_depth[ice])))


def test_river_edges_are_whole_tenths_of_a_degree_that_land_on_mesh_nodes(built):
    shared, mouths, h = built
    tree = cKDTree(np.asarray(h.points))
    for river in shared["rivers"]:
        for lon1, lat1, lon2, lat2 in river["segments"]:
            for lon, lat in ((lon1, lat1), (lon2, lat2)):
                distance, _ = tree.query(geometry.latlon_to_xyz(np.radians(lat * fmt.RIVER_UNIT_DEG), np.radians(lon * fmt.RIVER_UNIT_DEG)))
                assert distance < 0.002, "within the 0.05 degree rounding of a node"
    assert all(0 <= m < len(h.points) for m in mouths)
    discharges = [float(h.discharge_m3_s[m]) for m in mouths]
    assert discharges == sorted(discharges, reverse=True), "the largest rivers by mouth discharge, largest first"


def test_river_flows_are_read_at_the_listed_mouths():
    discharge = np.array([5.0, 7.0, 0.0, 11.0])
    assert wm.river_flows(discharge, [3, 0]) == [11.0, 5.0]
    assert wm.river_flows(discharge, []) == []


def test_run_lengths_round_trip_and_cell_lookups_fold_the_poles_and_the_seam():
    rng = np.random.default_rng(0)
    for row in (np.zeros(fmt.GRID_COLS, dtype=np.uint8), rng.integers(0, 4, fmt.GRID_COLS).astype(np.uint8)):
        runs = wm._run_lengths(row)
        rebuilt = np.concatenate([np.full(length, value) for value, length in zip(runs[0::2], runs[1::2])])
        assert np.array_equal(rebuilt, row)
    assert fmt.cell_at(90.0, -180.0) == (0, 0)
    assert fmt.cell_at(-90.0, 179.99) == (fmt.GRID_ROWS - 1, fmt.GRID_COLS - 1)
    assert fmt.cell_at(0.0, 180.0) == (fmt.GRID_ROWS // 2, 0), "the antimeridian folds to the first column"
    assert fmt.cell_at(10.0, -180.0)[1] == 0
    assert fmt.cell_class({"rows": [[1, 5, 2, 5]]}, 0, 4) == 1 and fmt.cell_class({"rows": [[1, 5, 2, 5]]}, 0, 5) == 2
    with pytest.raises(IndexError):
        fmt.cell_class({"rows": [[1, 5]]}, 0, 5)
