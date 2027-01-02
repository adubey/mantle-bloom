"""Hydrology's array and field contracts: routing, flow direction, ocean connectivity, river
networks and reservoirs, spill paths, lake-ice and seasonal helpers, called on supplied arrays.
Behaviour that needs a World (compute_hydrology, generated and stepped worlds) is in
test_hydrology_world.py (#1184)."""

import pickle

import numpy as np
import pytest
from app import geometry
from app.hydroclimate import breaching, climate, erosion, glacier_erosion, hydrology, ice_sheet, lakes, river_incision

from .river_fixtures import DRY_SPILL_PATH, segment_pairs, spill_hop_fields


def _normalize(v):
    v = np.asarray(v, dtype=float)
    return v / np.linalg.norm(v)


def test_precipitation_source_partition_accounts_for_dry_wet_and_partial_cells():
    precipitation_mm = np.array([800.0, 800.0, 800.0])
    evaporation_mm = np.array([600.0, 600.0, 600.0])
    areas_m2 = np.array([1.0e6, 2.0e6, 3.0e6])
    wet_fraction = np.array([0.0, 1.0, 0.25])

    wet_rain, dry_runoff, dry_et = hydrology._partition_precipitation_sources(
        precipitation_mm, evaporation_mm, areas_m2, wet_fraction
    )

    liquid_input = precipitation_mm / 1000.0 * areas_m2
    assert wet_rain[0] == 0.0 and dry_runoff[0] > 0.0
    assert wet_rain[1] == pytest.approx(liquid_input[1])
    assert dry_runoff[1] == 0.0 and dry_et[1] == 0.0
    assert wet_rain[2] == pytest.approx(liquid_input[2] * 0.25)
    assert dry_runoff[2] == pytest.approx(
        breaching.runoff_mm(precipitation_mm[2:3], evaporation_mm[2:3])[0] / 1000.0 * areas_m2[2] * 0.75
    )
    assert wet_rain + dry_runoff + dry_et == pytest.approx(liquid_input)


def test_glacier_water_fills_a_hydraulic_pit_and_reaches_the_margin():
    bed = np.array([5.0, 0.0, 4.0, 3.0])
    thickness = np.array([10.0, 10.0, 10.0, 0.0])
    neighbors = np.array([[1, 1], [0, 2], [1, 3], [2, 2]])
    on_ice = thickness >= hydrology.GLACIER_VISIBLE_DEPTH_M
    targets, levels = hydrology._glacier_water_targets(
        bed, thickness, thickness, on_ice, neighbors, np.full(4, -1),
    )

    assert targets.tolist() == [1, 2, 3, -1]
    assert levels[1] > bed[1] + ice_sheet.RHO_ICE / ice_sheet.RHO_WATER * thickness[1]
    source = np.array([2.0, 3.0, 4.0, 5.0])
    routed = hydrology._route_glacier_water_to_margin(source, on_ice, targets, levels)
    np.testing.assert_allclose(routed, [0.0, 0.0, 0.0, 14.0])
    diagnostics = hydrology._glacier_drainage_diagnostics(
        source, on_ice, on_ice, bed, thickness, neighbors, targets, levels, 2.0,
    )
    assert diagnostics.filled_pit_count == 1
    assert diagnostics.filled_region_count == 1
    assert diagnostics.filled_pit_throughput_m3 == pytest.approx(10.0)
    assert diagnostics.unresolved_m3 == 0.0


def test_cold_ice_joins_warm_based_drainage():
    bed = np.array([100.0, 50.0, 0.0, 0.0])
    thickness = np.array([20.0, 20.0, 20.0, 0.0])
    neighbors = np.array([[1, 1], [0, 2], [1, 3], [2, 2]])
    on_ice = thickness >= hydrology.GLACIER_VISIBLE_DEPTH_M
    warm = np.array([False, True, True, False])
    targets, levels = hydrology._glacier_water_targets(
        bed, thickness, thickness, warm, neighbors, np.full(4, -1),
    )

    assert targets.tolist() == [1, 2, 3, -1]
    routed = hydrology._route_glacier_water_to_margin(np.array([7.0, 0.0, 0.0, 0.0]), on_ice, targets, levels)
    np.testing.assert_allclose(routed, [0.0, 0.0, 0.0, 7.0])


def test_cold_surface_pit_follows_a_nonlocal_ground_spill_to_warm_ice():
    bed = np.array([0.0, 100.0, 10.0, 0.0])
    thickness = np.array([20.0, 20.0, 20.0, 0.0])
    neighbors = np.array([[1], [0], [3], [2]])
    ground = np.array([2, -1, -1, -1])
    on_ice = thickness >= hydrology.GLACIER_VISIBLE_DEPTH_M
    warm = np.array([False, False, True, False])
    targets, levels = hydrology._glacier_water_targets(bed, thickness, thickness, warm, neighbors, ground)

    assert targets[0] == 2
    routed = hydrology._route_glacier_water_to_margin(np.array([7.0, 0.0, 0.0, 0.0]), on_ice, targets, levels)
    np.testing.assert_allclose(routed, [0.0, 0.0, 0.0, 7.0])


@pytest.mark.parametrize("fallback", [-1, 1], ids=["missing", "cycle"])
def test_cold_pit_and_upstream_rain_take_the_lower_complete_pass(fallback):
    # The lower immediate saddle (25 m) leads to a 40 m exit. The other
    # path climbs to 30 m in total. Neither saddle can drain downhill (#1442).
    surface = np.array([20., 25., 28., 40., 30., 35.])
    ice = np.array([10., 10., 10., 0., 0., 10.])
    neighbors = np.array([[1, 2], [0, 3], [0, 4], [1, 1], [2, 2], [0, 0]])
    ground = np.array([fallback, -1, -1, -1, -1, 0])
    targets, levels = hydrology._glacier_water_targets(
        surface - ice, ice, ice, np.zeros(6, bool), neighbors, ground,
    )
    assert targets.tolist() == [2, 0, 4, -1, -1, 0]
    np.testing.assert_array_equal(levels[ice > 0], [30, 30, 30, 35])
    deposits = hydrology._route_glacier_water_to_margin(
        np.array([2., 1., 0., 3., 0., 7.]), ice > 0, targets, levels,
    )
    np.testing.assert_array_equal(deposits, [0, 0, 0, 3, 10, 0])


def test_cold_spill_counts_the_rest_of_an_existing_cold_route():
    # Cell 1 has a valid nonlocal ground shortcut to 60 m. Joining it
    # would cost more than crossing the 30 m margin directly.
    surface = np.array([20., 25., 30., 60.])
    ice = np.array([10., 10., 0., 0.])
    neighbors = np.array([[1, 2], [2, 2], [0, 0], [1, 1]])
    targets, levels = hydrology._glacier_water_targets(
        surface - ice, ice, ice, np.zeros(4, bool), neighbors, np.array([-1, 3, -1, -1]),
    )
    assert targets.tolist() == [2, 3, -1, -1]
    assert levels[0] == 30.


@pytest.mark.parametrize("reverse", [False, True])
def test_cold_flat_drains_deterministically_through_a_thawed_bed(reverse):
    ice = np.array([20., 20., 20., 20., 0.])
    warm = np.array([False, False, False, True, False])
    neighbors = np.array([[1, 2], [0, 3], [3, 0], [4, 4], [3, 3]])
    targets, levels = hydrology._glacier_water_targets(
        np.zeros(5), ice, ice, warm, neighbors[:, ::-1] if reverse else neighbors, np.full(5, -1),
    )
    assert targets.tolist() == [1, 3, 0, 4, -1]
    deposits = hydrology._route_glacier_water_to_margin(np.ones(5), ice > 0, targets, levels)
    np.testing.assert_array_equal(deposits, [0, 0, 0, 0, 5])


def test_cold_pit_can_reach_a_grounded_marine_sink_but_not_a_stranded_warm_bed():
    ice = np.full(4, 20.)
    warm = np.array([False, True, False, False])
    ocean = np.array([False, False, False, True])
    neighbors = np.array([[1, 2], [1, 1], [0, 3], [3, 3]])
    targets, levels = hydrology._glacier_water_targets(
        np.array([0., 1., 5., 10.]), ice, ice, warm, neighbors, np.full(4, -1), ocean,
    )
    assert targets.tolist() == [2, -1, 3, -1]
    assert np.isinf(levels[1])
    source = np.array([1., 2., 3., 4.])
    deposits = hydrology._route_glacier_water_to_margin(source, ice > 0, targets, levels)
    np.testing.assert_array_equal(deposits, [0, 2, 0, 8])


def test_warm_ice_pit_uses_the_lower_of_two_margin_spills():
    bed = np.array([0.0, 8.0, 0.0, 3.0, 0.0])
    thickness = np.array([0.0, 10.0, 10.0, 10.0, 0.0])
    neighbors = np.array([[1, 1], [0, 2], [1, 3], [2, 4], [3, 3]])
    on_ice = thickness >= hydrology.GLACIER_VISIBLE_DEPTH_M
    targets, levels = hydrology._glacier_water_targets(
        bed, thickness, thickness, on_ice, neighbors, np.full(5, -1),
    )

    assert targets[2] == 3
    routed = hydrology._route_glacier_water_to_margin(np.array([0.0, 0.0, 7.0, 0.0, 0.0]), on_ice, targets, levels)
    np.testing.assert_allclose(routed, [0.0, 0.0, 0.0, 0.0, 7.0])


def test_warm_margin_avoids_an_uphill_nunatak():
    bed = np.array([0.0, 2.0, 100.0, 0.0])
    thickness = np.array([10.0, 10.0, 0.0, 0.0])
    neighbors = np.array([[1, 2], [0, 3], [0, 0], [1, 1]])
    ice = thickness > 0
    targets, levels = hydrology._glacier_water_targets(
        bed, thickness, thickness, ice, neighbors, np.full(4, -1),
    )
    assert targets[:2].tolist() == [1, 3]
    routed = hydrology._route_glacier_water_to_margin(np.array([5.0, 0.0, 0.0, 0.0]), ice, targets, levels)
    np.testing.assert_allclose(routed, [0.0, 0.0, 0.0, 5.0])


def test_warm_margin_chooses_steeper_filled_route_past_an_exposed_neighbor():
    # Node 0 has two valid exits. Its exposed neighbor is at 90 m, while the warm
    # neighbor at 10 m drains to a 0 m margin. The flood level at node 0 is 100 m
    # either way; outlet selection must use the filled downhill surface (#1019).
    bed = np.array([91.0, 90.0, 1.0, 0.0])
    thickness = np.array([10.0, 0.0, 10.0, 0.0])
    neighbors = np.array([[1, 2], [0, 0], [0, 3], [2, 2]])
    angles = np.array([0.0, 0.01, -0.01, -0.02])
    points = np.column_stack((np.cos(angles), np.sin(angles), np.zeros(4)))
    on_ice = thickness >= hydrology.GLACIER_VISIBLE_DEPTH_M
    targets, levels = hydrology._glacier_water_targets(
        bed, thickness, thickness, on_ice, neighbors, np.full(4, -1), points=points,
    )

    assert targets[0] == 2
    routed = hydrology._route_glacier_water_to_margin(
        np.array([7.0, 0.0, 0.0, 0.0]), on_ice, targets, levels,
    )
    np.testing.assert_allclose(routed, [0.0, 0.0, 0.0, 7.0])


def test_interior_cold_sink_is_not_a_glacier_exit():
    bed = np.array([1.0, 0.0, 2.0])
    thickness = np.full(3, 10.0)
    neighbors = np.array([[1, 2], [0, 2], [0, 1]])
    warm = np.array([True, False, True])
    targets, levels = hydrology._glacier_water_targets(
        bed, thickness, thickness, warm, neighbors, np.full(3, -1),
    )
    assert np.all(np.isinf(levels))
    source = np.array([5.0, 0.0, 0.0])
    np.testing.assert_allclose(hydrology._route_glacier_water_to_margin(source, thickness > 0, targets, levels), source)


def test_grounded_marine_cold_sink_is_an_exit():
    bed = np.array([1.0, 0.0])
    thickness = np.full(2, 10.0)
    neighbors = np.array([[1], [0]])
    targets, levels = hydrology._glacier_water_targets(
        bed, thickness, thickness, np.array([True, False]), neighbors, np.full(2, -1),
        np.array([False, True]),
    )
    assert np.all(np.isfinite(levels))
    np.testing.assert_allclose(
        hydrology._route_glacier_water_to_margin(np.array([5.0, 0.0]), thickness > 0, targets, levels),
        [0.0, 5.0],
    )


def test_connected_filled_region_counts_both_local_pits():
    bed = np.array([5.0, 0.0, 2.0, 0.0, 4.0, 0.0])
    thickness = np.array([10.0, 10.0, 10.0, 10.0, 10.0, 0.0])
    neighbors = np.array([[1, 1], [0, 2], [1, 3], [2, 4], [3, 5], [4, 4]])
    on_ice = thickness >= hydrology.GLACIER_VISIBLE_DEPTH_M
    targets, levels = hydrology._glacier_water_targets(
        bed, thickness, thickness, on_ice, neighbors, np.full(6, -1),
    )
    diagnostics = hydrology._glacier_drainage_diagnostics(
        np.ones(6), on_ice, on_ice, bed, thickness, neighbors, targets, levels, 1.0,
    )

    assert diagnostics.filled_pit_count == 2
    assert diagnostics.filled_region_count == 1
    assert diagnostics.filled_pit_throughput_m3 == pytest.approx(4.0)


def test_flat_filled_pit_counts_once():
    bed = np.array([5.0, 0.0, 0.0, 4.0, 0.0])
    thickness = np.array([10.0, 10.0, 10.0, 10.0, 0.0])
    neighbors = np.array([[1, 1], [0, 2], [1, 3], [2, 4], [3, 3]])
    on_ice = thickness >= hydrology.GLACIER_VISIBLE_DEPTH_M
    targets, levels = hydrology._glacier_water_targets(
        bed, thickness, thickness, on_ice, neighbors, np.full(5, -1),
    )
    diagnostics = hydrology._glacier_drainage_diagnostics(
        np.ones(5), on_ice, on_ice, bed, thickness, neighbors, targets, levels, 1.0,
    )

    assert diagnostics.filled_pit_count == 1
    assert diagnostics.filled_region_count == 1


def test_glacier_water_without_a_margin_remains_accounted_for():
    bed = np.array([3.0, 1.0, 2.0])
    thickness = np.full(3, 20.0)
    neighbors = np.array([[1, 2], [0, 2], [0, 1]])
    on_ice = np.ones(3, dtype=bool)
    targets, levels = hydrology._glacier_water_targets(
        bed, thickness, thickness, on_ice, neighbors, np.full(3, -1),
    )

    source = np.array([2.0, 3.0, 4.0])
    routed = hydrology._route_glacier_water_to_margin(source, on_ice, targets, levels)
    np.testing.assert_allclose(routed, source)
    assert np.all(np.isinf(levels))
    diagnostics = hydrology._glacier_drainage_diagnostics(
        source, on_ice, on_ice, bed, thickness, neighbors, targets, levels, 2.0,
    )
    assert diagnostics.filled_pit_count == 0
    assert diagnostics.unresolved_m3 == pytest.approx(18.0)


def test_lake_temperature_uses_lagged_water_surface_and_connected_ocean_mask():
    elevation = np.array([-100.0, -100.0, 200.0])
    previous_depth = np.array([64.0, 64.0, 0.0])
    hypsometry = lakes.CellHypsometry(
        elevation=elevation,
        area_m2=np.ones(3),
        relief_m=np.array([100.0, 100.0, 0.0]),
        reference_area_m2=1.0,
    )

    water_temperature = hydrology._lake_water_surface_temperature_c(
        air_temperature_at_bed_c=np.full(3, 10.0),
        ocean_temperature_c=np.full(3, 5.0),
        is_ocean=np.array([False, True, False]),
        elevation_m=elevation,
        previous_lake_depth_m=previous_depth,
        hypsometry=hypsometry,
    )

    # A mean depth of 64 m in a cell with 100 m sub-cell relief puts its water surface at
    # -40 m, not bed elevation + mean depth (RFC 0014's shared hypsometry contract).
    # The enclosed below-sea-level lake uses air temperature there; connected ocean uses ocean.
    assert water_temperature[0] == pytest.approx(10.0 - climate.LAPSE_RATE_C_PER_KM * 0.06)
    assert water_temperature[1] == pytest.approx(5.0)
    # A newly formed lake has no previous water level, so this step uses the bed-level air temp.
    assert water_temperature[2] == pytest.approx(10.0)


def _river_inspector_fields():
    # A hand-built 9-node HydrologyFields for the River Inspector's grouping logic, not run
    # through compute_hydrology (small enough to hit its FLOW_NEIGHBOR_COUNT bail-out path
    # anyway). Three separate is_river-classified networks, one per mouth_type:
    #   Network A -- a Y-confluence: 0 and 1 (two headwaters) both flow into 2, which flows
    #   into 3 (the mouth, highest fallback discharge in the group), which flows onward into ocean
    #   node 4. mouth_type "ocean".
    #   Network B -- a single lone node 5, flowing into node 7, a real lake (lake_depth above
    #   the visible threshold). Node 7 itself is deliberately *not* is_river -- exactly the real
    #   invariant compute_hydrology enforces (a lake node is never classified is_river, see
    #   hydrology.compute_hydrology's own `~is_lake` term), unlike an earlier version of this
    #   fixture that fabricated is_river=True directly on the flooded node -- a state
    #   compute_hydrology can never actually produce, which had been masking a real group_rivers
    #   bug (mouth_type read the mouth's own, structurally-always-dry lake_depth instead of the
    #   target it flows into). mouth_type "lake".
    #   Network C -- a single lone node 8, a genuine unresolved dry sink (flow_target -1, no
    #   lake there yet). mouth_type "other".
    #   Network D -- a single lone node 9, ending at dry node 10 (still-dry basin floor, well
    #   above the lake's current shoreline) which itself flows onward one more hop into the
    #   same lake node 7 -- reproducing a real basin sitting near its own rim, with only its
    #   lowest node or two actually underwater: mouth_target alone reads as neither ocean nor
    #   lake, but the chain still reaches real lake water. mouth_type "lake" (confirmed
    #   directly against a real save -- see group_rivers's own docstring).
    # Node 6 is ordinary land with flow but deliberately *not* in the is_river mask, to check
    # grouping doesn't pull in non-river neighbors.
    points = np.array(
        [
            _normalize([1.0, 0.05, 0.0]),  # 0: headwater
            _normalize([1.0, -0.05, 0.02]),  # 1: headwater
            _normalize([1.0, 0.0, 0.03]),  # 2: confluence
            _normalize([1.0, 0.0, 0.06]),  # 3: mouth
            _normalize([1.0, 0.0, 0.09]),  # 4: ocean
            _normalize([-1.0, 0.0, 0.0]),  # 5: lone river node, ends at a lake
            _normalize([0.0, 1.0, 0.0]),  # 6: non-river land
            _normalize([-1.0, 0.02, 0.0]),  # 7: the lake node 5 flows into (not itself a river)
            _normalize([0.0, -1.0, 0.0]),  # 8: lone river node, a still-dry interior sink
            _normalize([0.0, -1.0, 0.02]),  # 9: lone river node, mouth of network D
            _normalize([0.0, -1.0, 0.04]),  # 10: dry basin floor between node 9 and the lake
        ]
    )
    n = len(points)
    elevation = np.array([100.0, 110.0, 80.0, 50.0, -10.0, 60.0, 40.0, 55.0, 70.0, 65.0, 58.0])
    is_ocean = np.array([False, False, False, False, True, False, False, False, False, False, False])
    flow_target = np.array([2, 2, 3, 4, -1, 7, -1, -1, -1, 10, 7])
    flow_accum = np.array([10.0, 12.0, 25.0, 40.0, 0.0, 5.0, 0.0, 0.0, 3.0, 4.0, 0.0])
    is_river = np.array([True, True, True, True, False, True, False, False, True, True, False])
    lake_depth = np.zeros(n)
    lake_depth[7] = 5.0  # node 7 well above LAKE_MIN_VISIBLE_DEPTH_M
    zeros = np.zeros(n)
    return hydrology.HydrologyFields(
        points=points,
        elevation=elevation,
        is_ocean=is_ocean,
        neighbor_idx=np.zeros((n, 1), dtype=np.int64),
        flow_target=flow_target,
        flow_accum=flow_accum,
        water_deposited=zeros.copy(),
        filled_elevation=zeros.copy(),
        spill_target=np.full(n, -1, dtype=np.int64),
        is_river=is_river,
        lake_depth=lake_depth,
        glacier_depth=zeros.copy(),
        plates_in_order=[],
    )


def test_lake_component_sizes_groups_connected_lake_nodes_and_ignores_dry_ones():
    # 0-1-2 chain all flooded, node 3 (also flooded) reachable only from node 1 via a
    # one-directional edge (1 lists 3 as a neighbor, 3 does not list 1 back) -- confirms
    # sizing treats neighbor_idx as undirected, not just whatever direction happens to be
    # listed. Node 4 is dry and must read 0 regardless of being graph-adjacent to lake nodes.
    is_lake = np.array([True, True, True, True, False])
    neighbor_idx = np.array([[1, 1], [2, 3], [1, 1], [1, 1], [2, 2]])

    sizes = hydrology._lake_component_sizes(is_lake, neighbor_idx)
    assert sizes.tolist() == [4, 4, 4, 4, 0]


def test_lake_component_sizes_splits_disconnected_lakes():
    # Two separate two-node ponds (0-1 and 2-3), never connected to each other.
    is_lake = np.array([True, True, True, True])
    neighbor_idx = np.array([[1], [0], [3], [2]])

    sizes = hydrology._lake_component_sizes(is_lake, neighbor_idx)
    assert sizes.tolist() == [2, 2, 2, 2]


def test_lake_ice_thickness_follows_its_stefan_trajectory():
    cap = hydrology.LAKE_ICE_MAX_THICKNESS_M
    thickness = hydrology._lake_ice_thickness_m
    # No loss: pure Stefan growth, sqrt(h0^2 + 2 q t), held at the cap.
    assert thickness(np.array([0.5, 0.5]), np.array([0.1, 10.0]), np.zeros(2), cap, 3.0) == pytest.approx(
        [np.sqrt(0.25 + 0.6), cap]
    )
    # No growth: a linear decline that stops at zero.
    assert thickness(np.array([1.0, 1.0]), np.zeros(2), np.array([0.2, 2.0]), cap, 2.0) == pytest.approx([0.6, 0.0])
    # A long step ends at equilibrium q/loss from either side, or at the cap below it.
    q, loss = np.array([0.5, 0.5, 4.0]), np.array([0.8, 0.8, 0.8])
    assert thickness(np.array([0.0, cap, 0.0]), q, loss, cap, 1_000.0) == pytest.approx([0.625, 0.625, cap])
    # A short step lands on the integrated trajectory of dh/dt = q/h - loss.
    for h0 in (0.1, 1.9):
        h, dt = h0, 1e-4
        for _ in range(int(round(1.5 / dt))):
            h += dt * (0.5 / h - 0.8)
        assert thickness(np.array([h0]), np.array([0.5]), np.array([0.8]), cap, 1.5)[0] == pytest.approx(h, rel=1e-3)


def test_nearly_balanced_lake_ice_rates_preserve_stefan_growth_and_close_phase_budget(monkeypatch):
    initial = np.array([0.0])
    q, loss = np.array([6.0]), np.array([1e-13])
    years = 0.1
    thickness = hydrology._lake_ice_thickness_m
    base = thickness(initial, q, loss, 2.0, years)
    snow = thickness(initial, q, loss, 2.0, years, accumulation_rate=1e-14)
    gain = thickness(initial, q, loss, 2.0, years, accumulation_rate=2e-13)
    expected = np.sqrt(2.0 * q * years)
    np.testing.assert_allclose([base, snow, gain], [expected] * 3, rtol=0.0, atol=1e-13)
    assert base[0] <= snow[0] <= gain[0]

    ratio = hydrology.LAKE_ICE_DENSITY_RATIO
    mean_c = -6.0 * (917.0 * 334_000.0) / (2.1 * 365.25 * 86_400.0)
    monkeypatch.setattr(hydrology, "LAKE_ICE_SUBLIMATION_M_PER_YR", loss[0] * ratio)
    column, area = np.array([3.0]), np.array([1e10])
    ice, liquid, budget = hydrology.advance_lake_ice(
        initial, column, area, np.array([mean_c]), initial, np.ones(1), years,
        frozen_snow_we_m=1e-14 * ratio * years,
    )
    np.testing.assert_allclose(ice + liquid, column)
    assert ice[0] == pytest.approx(expected[0] * ratio, abs=1e-13)
    assert budget["freezing_m3"] - budget["melting_m3"] + budget["snowfall_m3"] == pytest.approx(
        budget["ice_storage_change_m3"], rel=1e-15,
    )


def test_lake_ice_snow_accumulates_as_a_rate_without_step_size_dependence():
    thickness = hydrology._lake_ice_thickness_m
    cap = hydrology.LAKE_ICE_MAX_THICKNESS_M
    initial = np.array([0.1, 1.8, 0.0])
    q = np.array([0.5, 0.5, 0.1])
    loss = np.array([0.8, 0.8, 0.0])
    snowfall = np.array([0.2, 0.2, 0.03])
    one_step = thickness(initial, q, loss, cap, 100.0, snowfall)
    divided = initial.copy()
    for _ in range(100):
        divided = thickness(divided, q, loss, cap, 1.0, snowfall)
    np.testing.assert_allclose(one_step, divided, rtol=1e-11, atol=1e-11)


def test_advance_lake_ice_splits_the_solved_column_without_losing_water():
    rng = np.random.default_rng(757)
    n = 200
    prior = rng.uniform(0.0, 1.834, n)
    column = np.where(rng.random(n) < 0.2, 0.0, rng.uniform(0.0, 5.0, n))
    area = rng.uniform(1e8, 1e10, n)
    mean, amplitude, cover = rng.uniform(-20.0, 10.0, n), rng.uniform(0.0, 15.0, n), rng.random(n)
    ice, liquid, budget = hydrology.advance_lake_ice(prior, column, area, mean, amplitude, cover, 100_000.0)
    assert np.allclose(ice + liquid, column, rtol=0.0, atol=1e-12)
    assert np.all(ice >= 0.0) and np.all(liquid >= 0.0)
    assert np.all(ice <= np.minimum(hydrology.LAKE_ICE_MAX_THICKNESS_M * hydrology.LAKE_ICE_DENSITY_RATIO, column) + 1e-12)
    assert np.all(ice[column == 0.0] == 0.0)  # a cell the solve left dry keeps no ice
    assert "sublimation_m3" not in budget  # the solve books it
    assert budget["freezing_m3"] - budget["melting_m3"] == pytest.approx(budget["ice_storage_change_m3"], rel=1e-12)
    assert budget["ice_storage_change_m3"] == pytest.approx(float(np.dot(ice - prior, area)), rel=1e-12)
    # A zero-length step changes no phase.
    held, kept, _ = hydrology.advance_lake_ice(prior, prior + 1.0, area, mean, amplitude, cover, 0.0)
    assert np.array_equal(held, prior) and np.allclose(kept, 1.0)
    swept, liquid, _ = hydrology.advance_lake_ice(
        prior, prior + 1.0, area, mean, amplitude, cover, 0.0, glacier_covered=True,
    )
    assert np.all(swept == 0.0)
    assert np.allclose(liquid, prior + 1.0)


def test_wet_snow_adds_cap_mass_beyond_conductive_growth():
    area = np.array([20.0, 10.0])
    prior, column = np.array([0.2, 0.2]), np.array([3.0, 0.3])
    mean, amplitude, cover = np.array([-0.1, -0.1]), np.zeros(2), np.ones(2)
    conductive, _, _ = hydrology.advance_lake_ice(prior, column, area, mean, amplitude, cover, 1.0)
    cap, liquid, budget = hydrology.advance_lake_ice(
        prior, column, area, mean, amplitude, cover, 1.0, frozen_snow_we_m=np.array([0.1, 1.0]),
    )
    assert np.all(cap >= conductive)
    assert cap[0] < conductive[0] + 0.1  # some snowfall melts during this warm season
    np.testing.assert_allclose(cap + liquid, column)
    assert budget["snowfall_m3"] == pytest.approx(float(np.dot(cap - conductive, area)))
    assert budget["freezing_m3"] - budget["melting_m3"] + budget["snowfall_m3"] == pytest.approx(
        budget["ice_storage_change_m3"]
    )


def test_lake_cap_handoff_initializes_melt_diagnostics_when_march_is_disabled():
    step = ice_sheet.IceStep(
        thickness=np.array([20.0]),
        covered=np.array([1.0]),
        warm_based=np.array([False]),
        balance_flux_m3_per_yr=np.zeros(1),
        sliding_speed_m_per_yr=np.zeros(1),
        calved_m3=np.zeros(1),
        ledger=ice_sheet.IceLedger(),
    )
    lake_ice = np.array([1.0])
    glacier_depth = np.array([20.0])
    handoff = np.array([True])
    melt = np.zeros(1)

    hydrology._transfer_lake_cap(lake_ice, handoff, glacier_depth, step, np.ones(1), melt)

    assert step.ice_release_depth_m is not None
    assert step.ice_release_depth_m[0] == 0.0
    assert glacier_depth[0] > 20.0
    assert melt[0] == 0.0
    assert lake_ice[0] == 0.0


def test_lake_terrain_margin_relief_comes_from_rock_not_neighboring_glacier():
    bed = np.array([0.0, 100.0, 0.0])
    glacier = np.array([0.0, 2000.0, 0.0])
    neighbors = np.array([[1], [0], [1]])
    hypsometry = hydrology._lake_terrain(bed, glacier, np.ones(3), neighbors)

    np.testing.assert_allclose(hypsometry.relief_m, lakes.subcell_relief(bed, neighbors))
    assert hypsometry.relief_m[0] == pytest.approx(50.0)
    assert hypsometry.elevation[0] == pytest.approx(0.0)
    assert hypsometry.elevation[1] == pytest.approx(2100.0)
    assert hypsometry.level_from_depth(np.array([1.0]), np.array([1]))[0] == pytest.approx(2100.0)


def test_visible_cap_handoff_requires_closing_grounded_glacier_ice():
    glacier = np.array([20.0, 20.0, 0.0])
    lake_depth = np.zeros(3)
    lake_ice = np.ones(3)
    ocean = np.array([False, True, False])
    precipitation = np.zeros(3)
    temperature = np.full(3, -5.0)
    amplitude = np.zeros(3)

    handoff = hydrology._lake_cap_handoff_mask(
        glacier, lake_depth, lake_ice, ocean, precipitation, np.zeros(3), temperature, amplitude, allow_bare=False,
    )

    assert handoff.tolist() == [True, False, False]


def test_group_rivers_groups_confluence_and_finds_max_flow_mouth():
    fields = _river_inspector_fields()
    rivers = hydrology.group_rivers(fields)
    assert len(rivers) == 4

    network_a = next(r for r in rivers if len(r.member_idx) == 4)
    assert sorted(network_a.member_idx.tolist()) == [0, 1, 2, 3]
    assert network_a.mouth_idx == 3  # highest fallback discharge (converted from flow_accum)
    assert network_a.flow_rate == pytest.approx(
        float(hydrology.flow_accum_mm_yr_to_discharge_m3_s(40.0))
    )
    # Two headwaters (0 and 1) merging into one mainstem -- one tributary joins it.
    assert network_a.num_tributaries == 1


def test_group_rivers_classifies_mouth_type_ocean_lake_and_other():
    fields = _river_inspector_fields()
    rivers = hydrology.group_rivers(fields)

    network_a = next(r for r in rivers if len(r.member_idx) == 4)
    assert network_a.mouth_type == "ocean"  # mouth's flow_target (4) is an ocean node

    network_b = next(r for r in rivers if 5 in r.member_idx.tolist())
    assert network_b.mouth_idx == 5
    # lake_depth is read off *node 7* (what node 5 flows into), not node 5's own -- node 5
    # itself, like every real river node, is never itself is_lake.
    assert network_b.mouth_type == "lake"
    assert network_b.num_tributaries == 0  # a single unbranched node has no tributaries

    network_c = next(r for r in rivers if 8 in r.member_idx.tolist())
    assert network_c.mouth_idx == 8
    assert network_c.mouth_type == "other"  # flow_target -1: a still-dry, unresolved sink

    network_d = next(r for r in rivers if 9 in r.member_idx.tolist())
    assert network_d.mouth_idx == 9
    # flow_target[9] (node 10) is itself still dry -- only the chain's *next* hop (node 7)
    # actually carries standing water. Stopping at node 10 alone would misclassify this as
    # "other", the exact bug a real save reproduced (see group_rivers's own docstring).
    assert network_d.mouth_type == "lake"


def test_group_rivers_excludes_non_river_nodes():
    fields = _river_inspector_fields()
    rivers = hydrology.group_rivers(fields)
    all_members = {i for r in rivers for i in r.member_idx.tolist()}
    assert 4 not in all_members  # ocean node, never is_river
    assert 6 not in all_members  # land node deliberately not classified as a river
    assert 7 not in all_members  # the lake node itself -- is_river excludes it too
    assert 10 not in all_members  # dry basin floor between node 9 and the lake, not is_river


def test_group_rivers_on_no_rivers_returns_empty_list():
    fields = _river_inspector_fields()
    fields.is_river = np.zeros(len(fields.is_river), dtype=bool)
    assert hydrology.group_rivers(fields) == []


def test_river_at_finds_the_network_nearest_a_query_point():
    fields = _river_inspector_fields()
    rivers = hydrology.group_rivers(fields)
    network_a_id = next(i for i, r in enumerate(rivers) if len(r.member_idx) == 4)
    network_b_id = next(i for i, r in enumerate(rivers) if 5 in r.member_idx.tolist())

    near_a = hydrology.river_at(fields, rivers, fields.points[0])
    assert near_a == network_a_id

    near_b = hydrology.river_at(fields, rivers, fields.points[5])
    assert near_b == network_b_id


def test_river_at_returns_none_when_there_are_no_rivers():
    fields = _river_inspector_fields()
    assert hydrology.river_at(fields, [], fields.points[0]) is None


def _is_neighbour_pair(fields, a: int, b: int) -> bool:
    return b in fields.neighbor_idx[a] or a in fields.neighbor_idx[b]


def test_a_spill_hop_across_a_lake_ends_the_river_at_the_lake():
    fields = spill_hop_fields(lake_m=15.0)

    rivers = sorted(hydrology.group_rivers(fields), key=lambda r: r.mouth_idx)
    inflow, outflow = rivers
    assert sorted(inflow.member_idx.tolist()) == [0, 1, 2]
    assert (inflow.mouth_idx, inflow.mouth_type) == (2, "lake")
    assert outflow.member_idx.tolist() == [6]
    assert outflow.mouth_type == "ocean"

    _, _, _, crosses_lake = hydrology.flow_segments(fields, inflow.member_idx)
    pairs = segment_pairs(fields, inflow.member_idx)
    # Drawn into the lake's edge and no further: nothing across the water or beyond the rim.
    assert pairs == {(0, 1), (1, 2), (2, 3)}
    assert all(_is_neighbour_pair(fields, a, b) for a, b in pairs)
    assert crosses_lake.tolist() == [m == 2 for m in inflow.member_idx.tolist()]


def test_a_spill_hop_over_a_dry_basin_is_drawn_along_its_spill_path():
    # A pre-#520 cache has no should_spill; the hop is still found from spill_target.
    fields = spill_hop_fields(lake_m=0.0, store_should_spill=False)

    rivers = hydrology.group_rivers(fields)
    assert len(rivers) == 1
    assert sorted(rivers[0].member_idx.tolist()) == [0, 1, 2, 6]

    assert segment_pairs(fields, rivers[0].member_idx) == {(0, 1), (1, 2), (6, 7)} | DRY_SPILL_PATH
    step_m = geometry.angular_distance(fields.points[0], fields.points[1]) * hydrology.PLANET_RADIUS_KM * 1000.0
    assert rivers[0].length_m == pytest.approx(7 * step_m, rel=1e-3)


def test_a_united_lake_pooling_hop_is_found_from_should_spill():
    # A united lake's sinks are routed to its lowest sink, not to their spill_target
    # after same-step hierarchy resolution, so only should_spill marks the hop.
    fields = spill_hop_fields(lake_m=0.0)
    fields.spill_target[2] = 5

    assert segment_pairs(fields, [2]) == DRY_SPILL_PATH


def test_a_spill_hop_over_a_one_way_rim_edge_still_follows_its_spill_path():
    # k-NN is directed: here only node 6 lists rim 5 as a neighbour, not the other way round.
    fields = spill_hop_fields(lake_m=0.0)
    fields.neighbor_idx[5] = [4, 4]

    rivers = hydrology.group_rivers(fields)
    assert len(rivers) == 1
    assert rivers[0].mouth_type == "ocean"
    assert segment_pairs(fields, [2]) == DRY_SPILL_PATH


def test_a_spill_hop_with_no_spill_path_keeps_its_straight_segment():
    # Node 6 is reachable only through the ocean, so there's no spill path over land.
    fields = spill_hop_fields(lake_m=0.0)
    fields.neighbor_idx[5] = [4, 4]
    fields.neighbor_idx[6] = [7, 7]

    _, _, _, crosses_lake = hydrology.flow_segments(fields, np.array([2]))
    assert segment_pairs(fields, [2]) == {(2, 6)}
    assert not crosses_lake[0]
    rivers = hydrology.group_rivers(fields)
    assert len(rivers) == 1
    assert rivers[0].mouth_type == "ocean"


def test_a_spill_path_never_climbs_past_the_deepest_notch_above_the_spill_level():
    # The routed spill level is 40 m; a rim more than BREACH_MAX_NOTCH_M above that can't be
    # the pass routing used, so the search gives up and the straight segment stays.
    fields = spill_hop_fields(lake_m=0.0)
    fields.filled_elevation[2] = 40.0
    fields.elevation[5] = 40.0 + breaching.BREACH_MAX_NOTCH_M + 1.0

    assert segment_pairs(fields, [2]) == {(2, 6)}


def test_spill_paths_are_cached_per_fields_and_left_out_of_saves():
    fields = spill_hop_fields(lake_m=0.0)
    hydrology.group_rivers(fields)
    assert set(fields._spill_path_cache.paths) == {2}

    restored = pickle.loads(pickle.dumps(fields))
    assert "_spill_path_cache" not in restored.__dict__
    assert segment_pairs(restored, [2]) == DRY_SPILL_PATH


def test_a_spill_hop_from_a_sink_under_visible_water_draws_nothing():
    fields = spill_hop_fields(lake_m=15.0, sink_m=15.0)

    _, _, _, crosses_lake = hydrology.flow_segments(fields, np.array([2]))
    assert segment_pairs(fields, [2]) == set()
    assert crosses_lake[0]


def test_ice_flow_target_follows_the_ice_surface_on_the_ice_and_the_ground_off_it():
    # A dome on a flat bed: on the ice, material moves down the ice surface (away from the
    # divide), even where the bed under it doesn't slope; off the ice, the ground's own target.
    elevation = np.zeros(5)
    depth = np.array([0.0, 500.0, 1000.0, 500.0, 0.0])
    neighbor_idx = np.array([[1, 1], [0, 2], [1, 3], [2, 4], [3, 3]])
    ground = np.array([-1, 0, -1, 4, -1])
    target = hydrology._ice_surface_flow_target(elevation + depth, neighbor_idx, depth, ground)
    assert target[1] == 0 and target[3] == 4
    assert target[2] in (1, 3)
    assert target[0] == -1 and target[4] == -1


def test_stranded_overflow_warning_names_volume_and_node(caplog):
    hydrology._warn_if_stranded_overflow(12.5, 7)

    assert "12.5 m^3" in caplog.text
    assert "total; largest settlement at node 7" in caplog.text


def test_d1_precipitation_partition_sums_to_p():
    # Each cell's precipitation splits into disjoint parts that sum to it (RFC 0015 D1,
    # #789): the lake's wet share, and on the dry share the ice-covered part's snow and
    # rain plus the bare part's snow and rain. No liquid water is deleted.
    rng = np.random.default_rng(789)
    precipitation = rng.uniform(0.0, 2000.0, size=50)
    wet = rng.uniform(0.0, 1.0, size=50)
    cover = rng.uniform(0.0, 1.0, size=50)
    snow_ground = rng.uniform(0.0, 1.0, size=50)
    snow_ice = rng.uniform(0.0, 1.0, size=50)
    parts = hydrology.glacier_rain_partition_mm(precipitation, wet, cover, snow_ground, snow_ice)
    assert len(parts) == 5
    for part in parts:
        assert np.all(np.asarray(part) >= 0.0)
        assert np.all(np.asarray(part) <= precipitation)
    assert sum(np.asarray(p) for p in parts) == pytest.approx(precipitation)
    lake, ice_snow, ice_rain, bare_snow, bare_rain = (np.asarray(p) for p in parts)
    assert lake == pytest.approx(wet * precipitation)
    dry = (1.0 - wet) * precipitation
    assert ice_snow == pytest.approx(dry * cover * snow_ice)
    assert ice_rain == pytest.approx(dry * cover * (1.0 - snow_ice))
    assert bare_snow == pytest.approx(dry * (1.0 - cover) * snow_ground)
    assert bare_rain == pytest.approx(dry * (1.0 - cover) * (1.0 - snow_ground))


def _hold_input(acc, loss, retained=None):
    water = acc * ice_sheet.RHO_ICE / ice_sheet.RHO_WATER if retained is None else retained
    frozen = ice_sheet.FrozenPrecipitation(water, 0., water, 0.)
    ledger = ice_sheet.IceLedger(accumulation_m3=acc, calved_m3=loss)
    zeros = np.zeros(2)
    return (250., zeros, zeros, zeros, np.array([loss, 0.]), ledger, frozen, zeros)


@pytest.mark.parametrize("loss", [0., 5e-324])
def test_hold_remainder_refuses_unbalanceable_snow_before_mutation(loss):
    # #852: 10 m³ of held accumulation would disappear while 9.17 m³ of water stayed.
    window = [_hold_input(1., loss)]
    ledger = ice_sheet.IceLedger(opening_m3=10., closing_m3=11., accumulation_m3=1.)
    before = vars(ledger).copy()
    frozen = [0.917, 0., 0.917, 0.]
    with pytest.raises(ValueError, match="hold"):
        hydrology._hold_remainder(window, 2500., ledger, frozen)
    assert vars(ledger) == before
    assert frozen == [0.917, 0., 0.917, 0.]


@pytest.mark.parametrize(("acc", "loss", "retained"), [(0., 0., 0.), (6., 1.e-6, 5.), (1., 2., 0.917)])
def test_hold_preserves_supplied_partition_and_finite_scaling(acc, loss, retained):
    # A finite trace loss can still receive a large multiplier. #852 leaves that policy unchanged.
    ledger = ice_sheet.IceLedger()
    frozen = [0.] * 4
    *_, calved = hydrology._hold_remainder([_hold_input(acc, loss, retained)], 2500., ledger, frozen)
    assert ledger.accumulation_m3 == pytest.approx(10 * acc)
    assert ledger.calved_m3 == pytest.approx(10 * acc)
    assert ledger.residual_m3 == pytest.approx(0.)
    np.testing.assert_allclose(calved, [10 * acc, 0.])
    assert frozen[2] == pytest.approx(10 * retained)


def test_hold_uses_trailing_window_and_excludes_bare_snowmelt():
    recent = [_hold_input(1., 1.), _hold_input(1., 0.)]
    recent[-1][5].snow_melted_m3 = 3.
    assert hydrology._project_hold(recent, 2500.) is not None
    assert hydrology._project_hold(recent[-1:], 2500.) is None


def test_user_limit_retries_until_the_trailing_window_can_balance():
    from collections import deque

    # A past loss outside the current window cannot discharge the new snow.
    recent = deque([_hold_input(1., 1.), _hold_input(1., 0.)])
    watch = hydrology._SettleWatch(ice_sheet.MARCH_COST, np.ones(2), 250., hold_window=1, patience=1)
    stop = hydrology._MarchStop(enabled=True, limit=2)
    assert not stop.should_hold(recent, watch, 2, 750., 0., pair=True)
    assert not stop.should_hold(recent, watch, 2, 750., 0., pair=True, observed=True)
    assert stop.refused == 1 and not stop.user_capped
    assert stop.final_hold_loss_factor is None
    recent.append(_hold_input(1., 1.e-6))
    assert stop.should_hold(recent, watch, 3, 500., 0., pair=False)
    assert stop.user_capped and stop.refused_pair
    assert stop.final_hold_loss_factor == pytest.approx(1.e6)


def test_hold_remainder_closes_ice_stock_and_preserves_bare_snowmelt():
    # The held ice loss and bare snowmelt begin at different cells. Only the
    # ice loss can be adjusted to balance the held glacier stock (#1019).
    areas = np.array([2.0, 5.0])
    opening_ledger = ice_sheet.IceLedger(
        opening_m3=10.0,
        accumulation_m3=1.0,
        surface_melt_m3=2.0,
        snow_melted_m3=5.0,
        closing_m3=9.0,
    )
    sub_ledger = ice_sheet.IceLedger(
        opening_m3=10.0,
        accumulation_m3=1.0,
        surface_melt_m3=2.0,
        snow_melted_m3=5.0,
        closing_m3=9.0,
    )
    sub_ice_release = np.array([1.0, 0.0])  # 2 m³ glacial meltwater
    sub_bare_snowmelt = np.array([0.0, 1.0])
    sub_calved = np.zeros(2)
    sub_frozen = ice_sheet.FrozenPrecipitation(land_m3=6.0, ocean_retained_m3=0.0, retained_m3=1.0, bare_melted_m3=5.0)
    frozen = [6.0, 0.0, 1.0, 5.0]
    hold_ice_release, hold_surface_melt, hold_bare_snowmelt, hold_calved = hydrology._hold_remainder(
        [(250.0, sub_ice_release, sub_ice_release, sub_bare_snowmelt, sub_calved, sub_ledger, sub_frozen)],
        2_500.0,
        opening_ledger,
        frozen,
    )
    assert opening_ledger.residual_m3 == pytest.approx(0.0, abs=1e-9)
    # Bare-ground snowmelt scales by 10x (50.0), ice melt balances accumulation (10.0).
    assert opening_ledger.snow_melted_m3 == pytest.approx(55.0)
    assert opening_ledger.surface_melt_m3 == pytest.approx(12.0)
    np.testing.assert_allclose(hold_bare_snowmelt * areas, [0.0, 50.0])
    np.testing.assert_allclose(hold_ice_release * areas, [10.0, 0.0])
    np.testing.assert_allclose(hold_surface_melt, hold_ice_release)
    assert float(np.dot(hold_ice_release + hold_bare_snowmelt, areas)) == pytest.approx(60.0)
    assert float(hold_calved.sum()) == pytest.approx(0.0)
    assert frozen[3] == pytest.approx(55.0)


def test_recent_substep_entry_excludes_opening_deep_ocean_rejection():
    # Node 0: land inside body domain (recurring melt).
    # Node 1: eligible shallow-shelf ocean inside body domain (recurring marine calving — MUST be kept).
    # Node 2: deep ocean outside all body domains (one-time opening rejection of 1000 m³ — excluded).
    body = ice_sheet.BodyBalance(
        nodes=np.array([0, 1]), domain_nodes=np.array([0, 1]),
        opening_m3=20.0, accumulation_m3=2.0, surface_melt_m3=1.0, basal_melt_m3=0.0,
        calved_m3=1.0, overflow_m3=0.0, closing_m3=20.0, capped_m3=0.0,
        margin_m=0.0, saturated=False,
    )
    ledger = ice_sheet.IceLedger(
        opening_m3=1020.0, accumulation_m3=2.0, surface_melt_m3=1.0, basal_melt_m3=0.0,
        calved_m3=1001.0, overflow_m3=0.0, closing_m3=20.0, capped_m3=0.0,
    )
    frozen = ice_sheet.FrozenPrecipitation(land_m3=2.0, ocean_retained_m3=0.0, retained_m3=2.0, bare_melted_m3=0.0)
    ice = ice_sheet.IceStep(
        thickness=np.array([10.0, 10.0, 0.0]), covered=np.array([1.0, 1.0, 0.0]),
        warm_based=np.array([False, False, False]), balance_flux_m3_per_yr=np.zeros(3),
        sliding_speed_m_per_yr=np.zeros(3),
        bodies=[body], ledger=ledger,
        calved_m3=np.array([0.0, 1.0, 1000.0]),
        ice_release_depth_m=np.array([1.0, 0.0, 0.0]),
        surface_melt_depth_m=np.array([1.0, 0.0, 0.0]),
        bare_snowmelt_depth_m=np.zeros(3),
        frozen_precipitation=frozen,
    )
    entry = hydrology._recent_substep_entry(
        250.0, np.array([10.0, 10.0, 4500.0]), np.array([False, True, True]), ice,
    )
    # Original IceStep is never mutated.
    assert ice.ledger.calved_m3 == 1001.0
    assert ice.calved_m3[2] == 1000.0
    # Projection entry drops only node 2's 1000 m³ rejection, preserving node 1's recurring shelf calving.
    assert entry[5].calved_m3 == pytest.approx(1.0)
    np.testing.assert_allclose(entry[4], [0.0, 1.0, 0.0])

    # Holding splits held loss 50/50 between melt and shelf calving, zero on emptied deep-ocean node 2.
    out_ledger = ice_sheet.IceLedger()
    out_frozen = [0.0] * 4
    *_, hold_calved = hydrology._hold_remainder([entry], 2500.0, out_ledger, out_frozen)
    assert out_ledger.surface_melt_m3 == pytest.approx(10.0)
    assert out_ledger.calved_m3 == pytest.approx(10.0)
    np.testing.assert_allclose(hold_calved, [0.0, 10.0, 0.0])


def test_recent_substep_entry_refuses_hold_when_opening_rejection_is_only_loss():
    # Compensated total > NumPy sum of rejected cells ([1e16, 1.0, 1.0]): deriving the
    # projection scalar from `proj_calved.sum()` must yield exact 0.0 and refuse the hold.
    ledger = ice_sheet.IceLedger(
        opening_m3=1e16 + 2.0, accumulation_m3=5.0, surface_melt_m3=0.0, basal_melt_m3=0.0,
        calved_m3=1e16 + 2.0, overflow_m3=0.0, closing_m3=5.0, capped_m3=0.0,
    )
    frozen = ice_sheet.FrozenPrecipitation(land_m3=5.0, ocean_retained_m3=0.0, retained_m3=5.0, bare_melted_m3=0.0)
    ice = ice_sheet.IceStep(
        thickness=np.zeros(4), covered=np.zeros(4),
        warm_based=np.zeros(4, dtype=bool), balance_flux_m3_per_yr=np.zeros(4),
        sliding_speed_m_per_yr=np.zeros(4),
        bodies=[], ledger=ledger,
        calved_m3=np.array([0.0, 1e16, 1.0, 1.0]),
        ice_release_depth_m=np.zeros(4), surface_melt_depth_m=np.zeros(4), bare_snowmelt_depth_m=np.zeros(4),
        frozen_precipitation=frozen,
    )
    entry = hydrology._recent_substep_entry(
        250.0, np.array([0.0, 4500.0, 4500.0, 4500.0]), np.array([False, True, True, True]), ice,
    )
    assert entry[5].calved_m3 == 0.0
    assert hydrology._project_hold([entry], 2500.0) is None


def test_adaptive_substep_shrinks_back_on_a_jump():
    cost = ice_sheet.MarchCost(adaptive=True)
    assert hydrology._adapt_substep_years(cost, 250.0, 250.0, None) == 250.0
    assert hydrology._adapt_substep_years(cost, 250.0, 250.0, 1e-3) == 500.0
    assert hydrology._adapt_substep_years(cost, 4_000.0, 250.0, 1e-3) == 4_000.0
    assert hydrology._adapt_substep_years(cost, 2_000.0, 250.0, 2e-2) == 2_000.0
    assert hydrology._adapt_substep_years(cost, 2_000.0, 250.0, 0.1) == 250.0


def _watch(cost):
    return hydrology._SettleWatch(cost, np.ones(4), 250.0, ice_sheet.MARCH_HOLD_WINDOW, ice_sheet.MARCH_SETTLE_PATIENCE)


def _feed(watch, states, sub=250.0, remaining=1e5):
    volumes = [float(np.sum(states[0]))]
    for i, depth in enumerate(states[1:], start=1):
        volumes.append(float(np.sum(depth)))
        settled, next_sub = watch.observe(np.asarray(depth, dtype=float), volumes, sub, remaining)
        if settled:
            return i, next_sub
        sub = next_sub or sub
    return None, sub


def test_settle_watch_is_a_no_op_at_the_d2_default():
    watch = _watch(ice_sheet.MarchCost())
    assert watch.window == ice_sheet.MARCH_HOLD_WINDOW
    cycle = [np.array([1.0, 2.0, 3.0, 4.0]) * (1 + (i % 3)) for i in range(40)]
    assert _feed(watch, cycle) == (None, 250.0)
    assert watch.settled_by is None and watch.hold_window == ice_sheet.MARCH_HOLD_WINDOW


def test_recurrence_settles_an_exact_cycle_on_whole_periods():
    # #822: a period-4 cycle (pair means never coincide on it either) settles once it has
    # repeated MARCH_SETTLE_PATIENCE substeps running; the hold covers whole periods.
    base = np.array([10.0, 20.0, 30.0, 40.0])
    cycle = [base * (1.0, 1.01, 0.98, 1.03)[i % 4] for i in range(40)]
    watch = _watch(ice_sheet.MarchCost(recurrence=True))
    settled_at, _ = _feed(watch, cycle)
    # Substep 5 is the first to see its state 4 substeps back (the opening isn't kept).
    assert settled_at == 5 + ice_sheet.MARCH_SETTLE_PATIENCE - 1
    assert watch.settled_by == "recurrence" and watch.period == 4
    assert watch.hold_window == 4  # only one whole period has run when it settles


def test_recurrence_never_settles_a_drift():
    states = [np.array([10.0, 20.0, 30.0, 40.0]) * (1.0 + 1e-4 * i) for i in range(60)]
    watch = _watch(ice_sheet.MarchCost(recurrence=True))
    assert _feed(watch, states)[0] is None


def test_trend_holds_a_decaying_change_and_grows_while_it_shrinks():
    # Window means approach a fixed state geometrically (ratio 0.5): the first ratio
    # predicts ~D of change still to come, which is too much at first (grow), then holds.
    target = np.array([10.0, 20.0, 30.0, 40.0])
    states = [target * (1.0 + 0.2 * 0.5 ** (i // 2)) for i in range(40)]
    watch = _watch(ice_sheet.MarchCost(trend=True, trend_window=2))
    settled_at, _ = _feed(watch, states)
    assert watch.settled_by == "trend" and watch.hold_window == 2
    assert settled_at is not None and settled_at % 2 == 0
    grown = _watch(ice_sheet.MarchCost(trend=True, trend_window=2, trend_tol=1e-12))
    assert _feed(grown, states[:12])[1] > 250.0


def test_trend_drops_back_on_a_growing_change():
    states = [np.array([10.0, 20.0, 30.0, 40.0]) * (1.0 + 1e-3 * 3 ** (i // 2)) for i in range(12)]
    watch = _watch(ice_sheet.MarchCost(trend=True, trend_window=2))
    assert _feed(watch, states, sub=1_000.0) == (None, 250.0)


def test_march_cost_rejects_trend_with_adaptive():
    with pytest.raises(ValueError):
        ice_sheet.MarchCost(trend=True, adaptive=True)
    with pytest.raises(ValueError):
        ice_sheet.MarchCost(trend=True, trend_window=3)


def test_worst_substep_move_is_the_largest_relative_change():
    assert hydrology._worst_substep_move([100.0, 110.0, 55.0, 60.0]) == pytest.approx(0.5)
    assert hydrology._worst_substep_move([7.0]) == 0.0


def test_recurrence_keeps_enough_substeps_for_its_longest_period():
    assert _watch(ice_sheet.MarchCost(recurrence=True)).window == 2 * 64
    assert _watch(ice_sheet.MarchCost(trend=True)).window == 30


def test_trend_settles_a_still_growing_sheet_near_the_end_of_the_step():
    # A steadily growing sheet has no shrinking ratio, so the projection is the change
    # times the windows left: with a hundredth of a window left, it is below tolerance.
    states = [np.array([10.0, 20.0, 30.0, 40.0]) * (1.0 + 0.01 * i) for i in range(12)]
    cost = ice_sheet.MarchCost(trend=True, trend_window=2)
    assert _feed(_watch(cost), states, remaining=1e5)[0] is None
    near_end = _watch(cost)
    assert _feed(near_end, states, remaining=5.0)[0] is not None and near_end.settled_by == "trend"


def test_march_cost_rejects_a_recurrence_period_below_one():
    with pytest.raises(ValueError):
        ice_sheet.MarchCost(recurrence=True, recurrence_max_period=0)


def test_fast_ramp_substep_grows_and_shrinks_within_ceiling():
    cost = ice_sheet.MarchCost(trend=True, trend_max_substep_years=1_000.0, trend_fast_ramp=True)
    # Calm pair grows 250 -> 500 -> 1000 and clamps at ceiling.
    calm = [100.0, 100.1, 100.2, 100.25, 100.3]
    assert hydrology._fast_ramp_substep(cost, 250.0, 250.0, 1e-3, calm) == 500.0
    assert hydrology._fast_ramp_substep(cost, 500.0, 250.0, 1e-3, calm) == 1_000.0
    assert hydrology._fast_ramp_substep(cost, 1_000.0, 250.0, 1e-3, calm) == 1_000.0
    # Large single-substep jump shrinks back to base_sub even if pair mean looks small.
    jumpy = [100.0, 100.0, 100.0, 110.0, 100.0]
    assert hydrology._fast_ramp_substep(cost, 1_000.0, 250.0, 1e-3, jumpy) == 250.0


def test_bed_budget_jump_years_respects_max_cut_and_ignores_ocean_and_exhausted():
    # Node 0: ocean (ignored), node 1: no headroom (ignored), node 2: land with headroom.
    u = np.array([500.0, 500.0, 1.0])
    window = [(250.0, None, None, None, None, None, None, u)]
    ocean = np.array([True, False, False])
    cover = np.array([10.0, 0.0, 10.0])
    headroom = np.array([10.0, 0.0, 10.0])
    # At u=1.0 m/yr and mult=1.0 the rate is the law's coefficient, so this cut allows 50,000 yr.
    cut_m = glacier_erosion.GLACIAL_ABRASION_COEFFICIENT * 50_000.0
    dt_jump, u_mean = hydrology._bed_budget_jump_years(window, 100_000.0, 1_000.0, cut_m, 1.0, ocean, cover, headroom)
    assert dt_jump == pytest.approx(50_000.0)
    np.testing.assert_allclose(u_mean, u)


def test_neighbour_tables_reach_rust_without_a_copy_per_call():
    """The k-NN table and the spill-path adjacency are built contiguous int64, the form the
    Rust kernels take, so wrappers pass them through instead of copying them each call (#1043)."""
    rng = np.random.default_rng(0)
    points = rng.normal(size=(500, 3))
    points /= np.linalg.norm(points, axis=1, keepdims=True)
    neighbor_idx = hydrology._build_neighbor_graph(points)
    assert neighbor_idx.dtype == np.int64 and neighbor_idx.flags.c_contiguous
    assert np.ascontiguousarray(neighbor_idx, dtype=np.int64) is neighbor_idx
    indptr, indices = hydrology._undirected_neighbours(neighbor_idx)
    assert indptr.dtype == indices.dtype == np.int64
    assert indptr.flags.c_contiguous and indices.flags.c_contiguous

    # Verify bit-exact parity with SciPy's canonical sorted, deduplicated undirected CSR.
    from scipy.sparse import coo_matrix

    n, k = neighbor_idx.shape
    rows = np.repeat(np.arange(n), k)
    cols = neighbor_idx.ravel()
    ref = coo_matrix(
        (np.ones(2 * n * k, dtype=np.int8), (np.concatenate([rows, cols]), np.concatenate([cols, rows]))),
        shape=(n, n),
    ).tocsr()
    np.testing.assert_array_equal(indptr, ref.indptr.astype(np.int64))
    np.testing.assert_array_equal(indices, ref.indices.astype(np.int64))


def test_fixed_catchment_has_the_same_outlet_discharge_at_two_node_densities():
    # Split the same 10,000 km^2 rainy catchment into 4 or 64 accounting cells, the
    # fourfold linear-density change from density 1 to 4 (issue #355 step 5). Routing
    # area-weighted runoff must give the same outlet discharge and river forcing.
    catchment_area_m2 = 1e10
    runoff_m = breaching.runoff_mm(np.array([800.0]), breaching.open_water_evaporation_mm(np.array([15.0])))[0] / 1000.0
    outflows = []
    for density in (1, 4):
        source_count = 4 * density**2
        outlet, ocean = source_count, source_count + 1
        elevation = np.concatenate((np.full(source_count, 2.0), [1.0, 0.0]))
        is_ocean = np.arange(source_count + 2) == ocean
        target = np.concatenate((np.full(source_count, outlet), [ocean, -1]))
        source = np.concatenate((np.full(source_count, runoff_m * catchment_area_m2 / source_count), [0.0, 0.0]))
        through, settled = hydrology.route_downstream(elevation, is_ocean, target, source)
        assert settled[ocean] == pytest.approx(runoff_m * catchment_area_m2)
        outflows.append(through[outlet] / hydrology.SECONDS_PER_YEAR)

    assert outflows[0] == pytest.approx(outflows[1], rel=1e-12)
    assert outflows[0] == pytest.approx(runoff_m * catchment_area_m2 / hydrology.SECONDS_PER_YEAR)
    assert hydrology.discharge_m3_s_to_flow_accum_mm_yr(np.array(outflows))[0] == pytest.approx(
        hydrology.discharge_m3_s_to_flow_accum_mm_yr(np.array(outflows))[1]
    )
    assert hydrology.compute_river_speed(np.array([0.01, 0.01]), np.array(outflows))[0] == pytest.approx(
        hydrology.compute_river_speed(np.array([0.01, 0.01]), np.array(outflows))[1]
    )
    river = river_incision.stream_power_demand_m(
        np.array(outflows), np.zeros(2), np.array([0.01, 0.01]), np.zeros(2), 1.0, 1.0, erosion.RIVER_EROSION_COEFFICIENT,
    )
    width = erosion._channel_width_growth(np.array(outflows), 1.0)
    assert river[0] > 0.0 and river[0] == pytest.approx(river[1])
    assert width[0] > 0.0 and width[0] == pytest.approx(width[1])


def test_lake_ice_ice_contrast_changes_melt_rate():
    prior = np.array([1.0])
    column = np.array([3.0])
    area = np.array([1e10])
    mean = np.array([4.0])
    amplitude = np.array([8.0])
    cover = np.array([1.0])
    low = hydrology.advance_lake_ice(prior, column, area, mean, amplitude, cover, 100_000.0, ice_contrast=0.75)[0]
    high = hydrology.advance_lake_ice(prior, column, area, mean, amplitude, cover, 100_000.0, ice_contrast=1.25)[0]
    assert high[0] <= low[0]


def test_solve_lakes_self_consistent_temp_reduces_deep_basin_lag(monkeypatch):
    """A deep falling basin warms as its surface drops, so consistent temperature loses more (#769)."""
    elevation = np.array([-2000.0, 500.0, -5000.0])
    is_ocean = np.array([False, False, True])
    neighbors = np.array([[1, 1], [0, 2], [1, 1]], dtype=np.int64)
    hyps = lakes.CellHypsometry(
        elevation=elevation,
        area_m2=np.full(3, 1.0e10),
        relief_m=np.zeros(3),
        reference_area_m2=1.0e10,
    )
    forest = lakes.build_lake_hierarchy(elevation, is_ocean, neighbors)
    opening = np.array([1500.0, 0.0, 0.0])
    air_bed = np.array([18.0, 5.0, 0.0])
    ocean_t = np.zeros(3)
    amp = np.array([8.0, 8.0, 0.0])
    temp0, free0, evap0, sub0 = hydrology._lake_surface_losses(
        air_bed, ocean_t, is_ocean, elevation, opening, hyps, elevation, amp,
    )
    # Supply is far below the warm-bed loss rate, so the deep lake drops steeply.
    supply = np.array([1.0e9, 0.0, 0.0])
    climate0 = lakes.LakeClimate(
        inflow_m3_per_yr=supply,
        evaporation_m_per_yr=evap0,
        sublimation_m_per_yr=sub0,
        external_supply_m3_per_yr=supply,
    )
    kwargs = {"substeps": 1, "is_ocean": is_ocean, "planet_radius_km": 6371.0}
    monkeypatch.setattr(hydrology, "CONSISTENT_LAKE_TEMPERATURE", False)
    lagged, lagged_temp, _ = hydrology._solve_lakes_self_consistent_temp(
        forest, elevation, opening, 1000.0, climate0, hyps,
        air_temp_c=air_bed, ocean_temp_c=ocean_t, is_ocean=is_ocean,
        elevation_m=elevation, air_temp_elevation_m=elevation,
        seasonal_amplitude_c=amp, lake_temp_c=temp0, ice_free_fraction=free0,
        solve_kwargs=kwargs,
    )
    monkeypatch.setattr(hydrology, "CONSISTENT_LAKE_TEMPERATURE", True)
    consistent, cons_temp, _ = hydrology._solve_lakes_self_consistent_temp(
        forest, elevation, opening, 1000.0, climate0, hyps,
        air_temp_c=air_bed, ocean_temp_c=ocean_t, is_ocean=is_ocean,
        elevation_m=elevation, air_temp_elevation_m=elevation,
        seasonal_amplitude_c=amp, lake_temp_c=temp0, ice_free_fraction=free0,
        solve_kwargs=kwargs,
    )
    assert cons_temp[0] > lagged_temp[0]
    assert consistent.lake_depth[0] < lagged.lake_depth[0]
    scale = float(np.dot(opening, hyps.area_m2) + supply.sum() * 1000.0)
    assert abs(consistent.ledger.residual_m3) / scale <= 1e-12


def test_solve_lakes_self_consistent_temp_skips_extra_calls_when_settled(monkeypatch):
    """A basin already at equilibrium only runs solve_lakes_prognostic once (#769)."""
    elevation = np.array([-500.0, 500.0, -5000.0])
    is_ocean = np.array([False, False, True])
    neighbors = np.array([[1, 1], [0, 2], [1, 1]], dtype=np.int64)
    hyps = lakes.CellHypsometry(
        elevation=elevation,
        area_m2=np.full(3, 1.0e10),
        relief_m=np.zeros(3),
        reference_area_m2=1.0e10,
    )
    forest = lakes.build_lake_hierarchy(elevation, is_ocean, neighbors)
    opening = np.array([100.0, 0.0, 0.0])
    air_bed = np.array([15.0, 5.0, 0.0])
    ocean_t = np.zeros(3)
    amp = np.zeros(3)
    temp0, free0, evap0, sub0 = hydrology._lake_surface_losses(
        air_bed, ocean_t, is_ocean, elevation, opening, hyps, elevation, amp,
    )
    # Match supply exactly to loss at opening level so the lake does not move.
    supply = np.array([float((evap0[0] + sub0[0]) * hyps.area_m2[0]), 0.0, 0.0])
    climate0 = lakes.LakeClimate(
        inflow_m3_per_yr=supply,
        evaporation_m_per_yr=evap0,
        sublimation_m_per_yr=sub0,
        external_supply_m3_per_yr=supply,
    )
    calls = 0
    orig = lakes.solve_lakes_prognostic

    def counting_solve(*args, **kwargs):
        nonlocal calls
        calls += 1
        return orig(*args, **kwargs)

    monkeypatch.setattr(lakes, "solve_lakes_prognostic", counting_solve)
    hydrology._solve_lakes_self_consistent_temp(
        forest, elevation, opening, 1000.0, climate0, hyps,
        air_temp_c=air_bed, ocean_temp_c=ocean_t, is_ocean=is_ocean,
        elevation_m=elevation, air_temp_elevation_m=elevation,
        seasonal_amplitude_c=amp, lake_temp_c=temp0, ice_free_fraction=free0,
        solve_kwargs={"substeps": 1, "is_ocean": is_ocean, "planet_radius_km": 6371.0},
    )
    assert calls == 1


def test_lake_cap_handoff_mask_flips_with_snow_contrast():
    # A bare bed-frozen lake cap whose snow-melt rate straddles accumulation when snow_contrast moves.
    glacier_depth = np.array([0.0])
    lake_depth = np.array([0.0])
    lake_ice_m = np.array([1.0])
    is_ocean = np.array([False])
    dry_precip_mm = np.array([500.0])
    bed_frozen_snow_mm = np.array([100.0])
    temp_c = np.array([1.0])
    amp_c = np.array([8.0])
    keep = hydrology._lake_cap_handoff_mask(
        glacier_depth, lake_depth, lake_ice_m, is_ocean, dry_precip_mm, bed_frozen_snow_mm,
        temp_c, amp_c, allow_bare=True, ice_contrast=1.0, snow_contrast=0.0,
    )
    melt = hydrology._lake_cap_handoff_mask(
        glacier_depth, lake_depth, lake_ice_m, is_ocean, dry_precip_mm, bed_frozen_snow_mm,
        temp_c, amp_c, allow_bare=True, ice_contrast=1.0, snow_contrast=2.0,
    )
    assert bool(keep[0]) is True
    assert bool(melt[0]) is False


def test_compute_hydrology_propagates_split_snow_and_ice_gains(monkeypatch):
    from app import planet
    from app.hydroclimate import climate
    from app.world import generate_world

    w = generate_world(
        seed=5, num_plates=3, node_density=0.5, climate_density=0.5,
        star_temperature_k=3000.0, snow_albedo_short=0.5, ice_albedo_short=0.25,
    )
    w.simulate_glacier_march = True
    fields = climate.compute_climate(w, *climate.grid_dimensions(w.climate_density), skip_moisture=True)
    climate.publish_climate(w, fields)
    expected = planet.surface_spectral_gains(w)
    assert expected.snow.melt_gain != expected.ice.melt_gain

    march_calls = []
    orig_march = hydrology._march_substep_climate

    def _spy_march(*args, **kw):
        march_calls.append((kw.get("ice_contrast"), kw.get("snow_contrast")))
        return orig_march(*args, **kw)

    handoff_calls = []
    orig_handoff = hydrology._lake_cap_handoff_mask

    def _spy_handoff(*args, **kw):
        handoff_calls.append((kw.get("ice_contrast"), kw.get("snow_contrast")))
        return orig_handoff(*args, **kw)

    lake_calls = []
    orig_lake = hydrology.advance_lake_ice

    def _spy_lake(*args, **kw):
        lake_calls.append(kw.get("ice_contrast"))
        return orig_lake(*args, **kw)

    monkeypatch.setattr(hydrology, "MARCH_GLACIERS", True)
    monkeypatch.setattr(hydrology, "_march_substep_climate", _spy_march)
    monkeypatch.setattr(hydrology, "_lake_cap_handoff_mask", _spy_handoff)
    monkeypatch.setattr(hydrology, "advance_lake_ice", _spy_lake)

    node_count = sum(p.node_count() for p in w.plates)
    hydrology.compute_hydrology(w, np.full(node_count, 500.0), np.full(node_count, -2.0), 10_000.0)
    assert march_calls
    for ic, sc in march_calls:
        assert ic == pytest.approx(expected.ice.melt_gain)
        assert sc == pytest.approx(expected.snow.melt_gain)
    assert len(handoff_calls) == 2
    for ic, sc in handoff_calls:
        assert ic == pytest.approx(expected.ice.melt_gain)
        assert sc == pytest.approx(expected.snow.melt_gain)
    assert lake_calls == [pytest.approx(expected.ice.melt_gain)]
