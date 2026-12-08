"""Hydrology's array and field contracts: routing, flow direction, ocean connectivity, river
networks and reservoirs, spill paths, lake-ice and seasonal helpers, called on supplied arrays.
Behaviour that needs a World (compute_hydrology, generated and stepped worlds) is in
test_hydrology_world.py (#1184)."""

import pickle

import numpy as np
import pytest
from app import geometry
from app.hydroclimate import breaching, erosion, hydrology, ice_sheet, lakes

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


def test_external_water_sources_keep_their_own_transit_loss_rules():
    elevation = np.array([2.0, 1.0, 0.0])
    is_ocean = np.zeros(3, dtype=bool)
    targets = np.array([1, 2, -1])
    dry_loss = np.array([0.1, 0.2, 0.3])
    transit_loss = np.full(3, 0.2)
    routed = hydrology._route_external_water_sources(
        elevation, is_ocean, targets, np.array([100.0, 0.0, 0.0]),
        np.array([100.0, 0.0, 0.0]), np.array([100.0, 0.0, 0.0]), dry_loss, transit_loss,
    )

    assert routed["dry_runoff"][1][2] == pytest.approx(100.0 * 0.9 * 0.8 * 0.7)
    assert routed["meltwater"][1][2] == pytest.approx(100.0 * 0.8**3)
    assert routed["wet_precip"][1][2] == pytest.approx(100.0)


def test_meltwater_source_ledgers_close_with_storage_loss_and_distinct_destinations():
    angles = np.array([0.0, 0.01, 0.02, 0.03])
    points = np.column_stack((np.cos(angles), np.sin(angles), np.zeros(4)))
    elevation = np.array([4.0, 3.0, 2.0, 1.0])
    ocean = np.array([False, False, False, True])
    targets = np.array([1, -1, 3, -1])
    reaches = np.array([True, False, True, False])
    discharge = np.ones(4)
    losses = np.array([0.1, 0.2, 0.3, 0.0])
    lake_owned = np.array([False, True, False, False])
    glacier_source = np.array([100.0, 0.0, 200.0, 0.0])
    snow_source = np.array([40.0, 0.0, 60.0, 0.0])
    years = 0.01

    glacier = hydrology._meltwater_source_ledger(
        glacier_source, losses, points, elevation, ocean, targets, reaches, discharge, years, lake_owned,
    )
    snow = hydrology._meltwater_source_ledger(
        snow_source, losses, points, elevation, ocean, targets, reaches, discharge, years, lake_owned,
    )
    zeros = np.zeros(4)
    total = hydrology.route_river_reservoirs(
        points, elevation, ocean, targets, reaches, zeros, glacier_source + snow_source,
        zeros, discharge, years, losses, losses,
    )

    for ledger in (glacier, snow):
        assert ledger.lake_supply_m3 > 0.0
        assert ledger.ocean_export_m3 > 0.0
        assert ledger.transit_loss_m3 > 0.0
        assert ledger.river_storage_m3 > 0.0
        assert abs(ledger.residual_m3) < 1e-12 * ledger.input_m3
    assert glacier.river_storage_m3 + snow.river_storage_m3 == pytest.approx(total.ledger.final_storage_m3)
    assert glacier.transit_loss_m3 + snow.transit_loss_m3 == pytest.approx(total.ledger.evaporation_m3)
    assert glacier.lake_supply_m3 + snow.lake_supply_m3 == pytest.approx(total.ledger.land_settlement_m3)
    assert glacier.ocean_export_m3 + snow.ocean_export_m3 == pytest.approx(total.ledger.ocean_export_m3)

    lost_at_ice_handoff = hydrology._meltwater_source_ledger(
        np.zeros(4), losses, points, elevation, ocean, targets, reaches, discharge, years, lake_owned,
        input_m3_per_yr=100.0,
    )
    assert lost_at_ice_handoff.input_m3 == pytest.approx(100.0 * years)
    assert lost_at_ice_handoff.residual_m3 == pytest.approx(100.0 * years)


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
    assert water_temperature[0] == pytest.approx(10.0 - 6.5 * 0.06)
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


def test_compute_flow_direction_sink_redirects_once_lake_reaches_spill_point():
    # Same 4-node setup as above. Node 0 has no lower neighbor (its only neighbor, node 1,
    # is higher) so it's a sink candidate -- unless its current water surface has already
    # reached the basin's true spill point (50, from the test above).
    elevation = np.array([30.0, 50.0, 20.0, -10.0])
    is_ocean = np.array([False, False, False, True])
    neighbor_idx = np.array([[1, 1], [0, 2], [1, 3], [2, 2]])
    filled = np.array([50.0, 50.0, 20.0, -10.0])
    spill = np.array([2, 2, 3, -1])

    not_yet_full, not_yet_spilling = hydrology._compute_flow_direction(
        elevation, is_ocean, neighbor_idx, np.zeros(4), filled, spill, np.zeros(4)
    )
    assert not_yet_full[0] == -1  # water surface 30 < 50, still a plain sink
    assert not not_yet_spilling[0]

    now_full, now_spilling = hydrology._compute_flow_direction(
        elevation, is_ocean, neighbor_idx, np.array([25.0, 0.0, 0.0, 0.0]), filled, spill, np.zeros(4)
    )
    assert now_full[0] == 2  # water surface 30+25=55 >= 50 -- redirects to spill_target
    assert now_spilling[0]


def test_compute_flow_direction_a_wet_sink_spills_over_a_rim_at_its_own_floor():
    # Node 0's rim is notched down to its own centre (filled == elevation). Holding a little
    # water, its hypsometric water surface sits 0.7 m below that centre. It still spills: a
    # floor-level rim holds no water at all (#503, a breached pit that held rivers forever).
    elevation = np.array([30.0, 50.0, 20.0, -10.0])
    is_ocean = np.array([False, False, False, True])
    neighbor_idx = np.array([[1, 1], [0, 2], [1, 3], [2, 2]])
    filled = np.array([30.0, 50.0, 20.0, -10.0])
    spill = np.array([2, 2, 3, -1])

    flow_target, should_spill = hydrology._compute_flow_direction(
        elevation, is_ocean, neighbor_idx, np.array([-0.7, 0.0, 0.0, 0.0]), filled, spill, np.zeros(4)
    )
    assert flow_target[0] == 2
    assert should_spill[0]


def test_flow_cycles_lists_each_cycle_once():
    flow_target = np.array([1, 2, 0, 2, -1, 6, 5, 4])
    cycles = sorted(sorted(c.tolist()) for c in hydrology.flow_cycles(flow_target))
    assert cycles == [[0, 1, 2], [5, 6]]
    assert hydrology.flow_cycles(np.array([-1, 0, 1])) == []


def test_route_downstream_accumulates_along_a_chain():
    # A straight 4-node downhill chain (0 -> 1 -> 2 -> ocean-adjacent 3), each node
    # contributing 1.0 of its own -- accumulated flux at each node should be its own
    # contribution plus everything upstream of it.
    elevation = np.array([40.0, 30.0, 20.0, -5.0])
    is_ocean = np.array([False, False, False, True])
    flow_target = np.array([1, 2, 3, -1])
    source = np.array([1.0, 1.0, 1.0, 0.0])

    through_flux, deposited = hydrology.route_downstream(elevation, is_ocean, flow_target, source)
    assert through_flux.tolist() == [1.0, 2.0, 3.0, 0.0]
    assert deposited[3] == 3.0  # everything reaching the ocean-adjacent node's target settles there
    assert deposited[0] == 0.0 and deposited[1] == 0.0 and deposited[2] == 0.0


def test_route_downstream_retain_fraction_deposits_partway():
    # Same chain, but node 1 retains half of whatever passes through it.
    elevation = np.array([40.0, 30.0, 20.0, -5.0])
    is_ocean = np.array([False, False, False, True])
    flow_target = np.array([1, 2, 3, -1])
    source = np.array([1.0, 1.0, 1.0, 0.0])
    retain = np.array([0.0, 0.5, 0.0, 0.0])

    through_flux, deposited = hydrology.route_downstream(elevation, is_ocean, flow_target, source, retain_fraction=retain)
    # Node 1 receives 1.0 (its own) + 1.0 (from node 0) = 2.0, retains half (1.0) locally,
    # passes 1.0 onward.
    assert deposited[1] == 1.0
    assert through_flux[1] == 1.0
    # Node 2 receives 1.0 (its own) + 1.0 (passed on from node 1) = 2.0, all continues on.
    assert through_flux[2] == 2.0
    assert deposited[3] == 2.0
    # Conservation: total deposited equals total source.
    assert np.isclose(deposited.sum(), source.sum())


def test_route_downstream_loss_fraction_evaporates_without_depositing():
    # Same chain, but node 1 evaporates half of whatever passes through it -- unlike
    # retain_fraction, that half must simply vanish (not show up in `deposited` anywhere),
    # since it left as atmospheric moisture, not as material staying in the channel.
    elevation = np.array([40.0, 30.0, 20.0, -5.0])
    is_ocean = np.array([False, False, False, True])
    flow_target = np.array([1, 2, 3, -1])
    source = np.array([1.0, 1.0, 1.0, 0.0])
    loss = np.array([0.0, 0.5, 0.0, 0.0])

    through_flux, deposited = hydrology.route_downstream(elevation, is_ocean, flow_target, source, loss_fraction=loss)
    # Node 1 receives 1.0 (its own) + 1.0 (from node 0) = 2.0, evaporates half (1.0), passes
    # 1.0 onward -- none of the evaporated half is deposited anywhere.
    assert through_flux[1] == 1.0
    assert deposited[1] == 0.0
    assert through_flux[2] == 2.0  # node 2's own 1.0 + the 1.0 that made it past node 1
    assert deposited[3] == 2.0
    # Conservation is broken on purpose here: 1.0 of the original 3.0 total source evaporated
    # away instead of ending up in `deposited`.
    assert np.isclose(deposited.sum(), source.sum() - 1.0)


def test_connected_ocean_mask_excludes_an_enclosed_interior_pit():
    # 40 nodes along an arc: a wide ocean (0-14), a thick land ridge (15-27), a small
    # sub-sea-level pocket (28-30), then more land. The ridge is far wider than the k-NN
    # neighbour count, so no below-sea-level edge ever bridges it.
    theta = 0.05 * np.arange(40)
    xyz = np.stack([np.cos(theta), np.sin(theta), np.zeros_like(theta)], axis=1)
    elevation = np.full(40, 300.0)
    elevation[0:15] = -100.0   # the world ocean
    elevation[28:31] = -60.0   # an enclosed interior depression

    # Real cells, not 1/40 of the sphere each: at that size the pit would be an ocean basin.
    mask = hydrology.connected_ocean_mask(xyz, elevation, sea_level_m=0.0, areas_m2=np.full(40, 4.0e9))

    assert mask[0:15].all()          # the ocean is ocean
    assert not mask[28:31].any()     # the enclosed pit is not
    assert not mask[15:28].any() and not mask[31:].any()  # dry land never is


def test_connected_ocean_mask_leaves_a_single_connected_ocean_untouched():
    theta = 0.05 * np.arange(20)
    xyz = np.stack([np.cos(theta), np.sin(theta), np.zeros_like(theta)], axis=1)
    elevation = np.full(20, 100.0)
    elevation[0:12] = -200.0  # one contiguous below-sea-level body

    mask = hydrology.connected_ocean_mask(xyz, elevation, sea_level_m=0.0)
    assert mask.tolist() == [True] * 12 + [False] * 8


def _enclosed_basin_arc(basin_nodes: int, cell_km2: float = 1.0e6):
    """60 nodes along an arc, each `cell_km2`: a 20-node ocean (0-19), a land ridge far wider
    than the k-NN neighbour count (20-34), then an enclosed basin of `basin_nodes` nodes at
    -3,000 m starting at node 35. Returns (xyz, elevation, areas_m2, basin slice)."""
    theta = 0.05 * np.arange(60)
    xyz = np.stack([np.cos(theta), np.sin(theta), np.zeros_like(theta)], axis=1)
    elevation = np.full(60, 500.0)
    elevation[0:20] = -4_000.0
    basin = slice(35, 35 + basin_nodes)
    elevation[basin] = -3_000.0
    return xyz, elevation, np.full(60, cell_km2 * 1e6), basin


def test_connected_ocean_mask_counts_an_ocean_sized_enclosed_basin_as_ocean():
    # #758: a body cut off from the main ocean is ocean when it is ocean-sized, by its area in
    # km^2: 9 million km^2 here. A small enclosed pit is still a lake (3 million km^2).
    xyz, elevation, areas, basin = _enclosed_basin_arc(9)
    mask = hydrology.connected_ocean_mask(xyz, elevation, 0.0, areas_m2=areas)
    assert mask[basin].all() and mask[0:20].all()

    xyz, elevation, areas, pit = _enclosed_basin_arc(3)
    mask = hydrology.connected_ocean_mask(xyz, elevation, 0.0, areas_m2=areas)
    assert not mask[pit].any() and mask[0:20].all()


def test_connected_ocean_mask_keeps_a_basin_near_the_threshold_in_its_class():
    # An 8.1 million km^2 basin crosses the threshold when sea level, or a few metres of uplift
    # on its rim cell, moves one cell's worth of area. Its class follows last step's ocean,
    # so it doesn't flip with each small elevation change (design principle 10).
    xyz, elevation, areas, basin = _enclosed_basin_arc(5, cell_km2=1.62e6)
    rim = basin.stop - 1

    def classify(rim_elevation_m, prior):
        z = elevation.copy()
        z[rim] = rim_elevation_m
        return hydrology.connected_ocean_mask(xyz, z, 0.0, areas_m2=areas, prior_ocean=prior)

    entered = classify(-5.0, None)
    assert entered[basin].all()
    # The rim cell rises 10 m above the sea: 6.48 million km^2 left, but it was ocean.
    kept = classify(5.0, entered)
    assert kept[basin.start : rim].all() and not kept[rim]
    assert classify(-5.0, kept)[basin].all()
    # Without that history the same 6.48 million km^2 basin is a lake, and it stays one.
    assert not classify(5.0, None)[basin].any()
    assert not classify(5.0, np.zeros(60, dtype=bool))[basin].any()
    # The hysteresis has a floor: a former ocean cut down to 3.24 million km^2 is a lake.
    z = elevation.copy()
    z[basin.start + 2 : basin.stop] = 5.0
    shrunk = hydrology.connected_ocean_mask(xyz, z, 0.0, areas_m2=areas, prior_ocean=entered)
    assert not shrunk[basin].any()


def test_connected_ocean_mask_one_prior_ocean_cell_does_not_latch_hysteresis():
    # #758 review: `prior_ocean` is a nearest-neighbour resample, so a stray cell can alias
    # across a one-cell ridge. One aliased cell must not drop a lake between the keep and
    # entry areas (6.5 million km^2 here) to the keep threshold -- latched, its own cells
    # would become next step's prior and hold it ocean. Most of the body having been ocean
    # does keep it.
    xyz, elevation, areas, basin = _enclosed_basin_arc(5, cell_km2=1.3e6)

    stray = np.zeros(60, dtype=bool)
    stray[basin.start] = True
    assert not hydrology.connected_ocean_mask(xyz, elevation, 0.0, areas_m2=areas, prior_ocean=stray)[basin].any()

    majority = np.zeros(60, dtype=bool)
    majority[basin.start : basin.start + 3] = True
    assert hydrology.connected_ocean_mask(xyz, elevation, 0.0, areas_m2=areas, prior_ocean=majority)[basin].all()


def test_connected_ocean_mask_keeps_a_sea_that_splits_off_the_main_ocean():
    # A 5 million km^2 sea joined to the main ocean across a shallow sill (cells 20-25) is part
    # of the largest component. When the sill rises 20 m above the sea, the sea stays ocean: it
    # held last step's ocean, so it doesn't become a dry lake that eustasy must refill when the
    # sill next drops (the flicker test_sea_level_and_land_carry_over_and_the_world_keeps_
    # stepping caught, with a 41-47 million km^2 shelf sea and the earlier crust rule).
    xyz, elevation, areas, _ = _enclosed_basin_arc(0)
    sea = slice(26, 31)
    elevation[sea] = -3_000.0

    def classify(sill_elevation_m, prior):
        z = elevation.copy()
        z[20:26] = sill_elevation_m
        return hydrology.connected_ocean_mask(xyz, z, 0.0, areas_m2=areas, prior_ocean=prior)

    joined = classify(-10.0, None)
    assert joined[sea].all()
    assert classify(10.0, joined)[sea].all()
    assert not classify(10.0, None)[sea].any()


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
    river = erosion._river_erosion_amount(
        np.array(outflows), np.zeros(2), np.array([0.01, 0.01]), np.zeros(2), 1.0, 1.0,
    )
    width = erosion._channel_width_growth(np.array(outflows), 1.0)
    assert river[0] > 0.0 and river[0] == pytest.approx(river[1])
    assert width[0] > 0.0 and width[0] == pytest.approx(width[1])


def test_compute_flow_direction_prefers_an_existing_channel_over_the_literal_steepest_neighbor():
    # Node 0's two downhill candidates: node 1 (elevation 20, steeper, no channel) and node 2
    # (elevation 25, less steep, but already has a real established channel).
    elevation = np.array([30.0, 20.0, 25.0])
    is_ocean = np.zeros(3, dtype=bool)
    neighbor_idx = np.array([[1, 2], [0, 2], [0, 1]])
    filled = np.array([30.0, 20.0, 25.0])
    spill = np.full(3, -1)

    steepest, _ = hydrology._compute_flow_direction(elevation, is_ocean, neighbor_idx, np.zeros(3), filled, spill, np.zeros(3))
    assert steepest[0] == 1  # no channel anywhere -- plain steepest descent

    channel_depth = np.array([0.0, 0.0, 50.0])  # node 2's channel is well-established
    channelized, _ = hydrology._compute_flow_direction(elevation, is_ocean, neighbor_idx, np.zeros(3), filled, spill, channel_depth)
    assert channelized[0] == 2  # prefers the channelized neighbor even though it's less steep


def test_compute_flow_direction_ignores_a_barely_established_channel():
    # Same setup, but node 2's channel is below CHANNEL_PREFERENCE_THRESHOLD_M -- too new/
    # shallow to count as "an existing channel," so plain steepest descent still wins.
    elevation = np.array([30.0, 20.0, 25.0])
    is_ocean = np.zeros(3, dtype=bool)
    neighbor_idx = np.array([[1, 2], [0, 2], [0, 1]])
    filled = np.array([30.0, 20.0, 25.0])
    spill = np.full(3, -1)
    channel_depth = np.array([0.0, 0.0, hydrology.CHANNEL_PREFERENCE_THRESHOLD_M - 1.0])

    result, _ = hydrology._compute_flow_direction(elevation, is_ocean, neighbor_idx, np.zeros(3), filled, spill, channel_depth)
    assert result[0] == 1


def test_seasonal_positive_degrees_matches_a_sampled_annual_cycle():
    mean = np.array([-20.0, -12.0, -5.0, 0.0, 3.0, 12.0, 25.0])
    amplitude = np.array([10.0, 15.0, 15.0, 8.0, 0.0, 10.0, 5.0])
    t = np.linspace(0.0, 2.0 * np.pi, 200_001)[:-1]
    sampled = np.mean(np.clip(mean[:, None] + amplitude[:, None] * np.cos(t)[None, :], 0.0, None), axis=1)
    assert hydrology.seasonal_positive_degrees(mean, amplitude) == pytest.approx(sampled, abs=1e-4)


def test_seasonal_positive_degrees_limits():
    # No swing: degrees above freezing of the annual mean itself. A swing that never reaches
    # the threshold: zero. A cycle centred on it: amplitude / pi. Fully above: the mean.
    assert np.array_equal(hydrology.seasonal_positive_degrees(np.array([-3.0, 0.0, 4.0]), np.zeros(3)), [0.0, 0.0, 4.0])
    assert hydrology.seasonal_positive_degrees(np.array([-15.0]), np.array([10.0]))[0] == 0.0
    assert hydrology.seasonal_positive_degrees(np.array([0.0]), np.array([9.0]))[0] == pytest.approx(9.0 / np.pi)
    assert hydrology.seasonal_positive_degrees(np.array([12.0]), np.array([10.0]))[0] == pytest.approx(12.0)
    # Increasing in both the mean and (once the swing reaches the threshold) the amplitude.
    means = np.linspace(-20.0, 5.0, 101)
    assert np.all(np.diff(hydrology.seasonal_positive_degrees(means, np.full_like(means, 12.0))[33:]) > 0.0)
    amps = np.linspace(0.0, 30.0, 101)
    assert np.all(np.diff(hydrology.seasonal_positive_degrees(np.full_like(amps, -6.0), amps)[21:]) > 0.0)


def test_seasonal_lake_ice_helpers_match_analytic_cycle_and_are_continuous():
    means = np.array([-2.0, -1.0, 0.0, 1.0, 2.0])
    amplitude = np.full_like(means, 2.0)
    fraction = hydrology.seasonal_fraction_above(means, amplitude)
    assert fraction == pytest.approx([0.0, 1.0 / 3.0, 0.5, 2.0 / 3.0, 1.0])
    assert hydrology.seasonal_open_mean_c(np.array([-1.0]), np.array([2.0]))[0] == pytest.approx(
        -1.0 + 2.0 * np.sin(np.pi / 3.0) / (np.pi / 3.0)
    )
    assert hydrology.seasonal_freezing_degrees(np.array([-1.0]), np.array([2.0]))[0] == pytest.approx(
        2.0 / 3.0 + np.sqrt(3.0) / np.pi
    )
    # Zero amplitude and threshold-touching limits are defined; the open-season mean tends
    # to the threshold as the ice-free fraction tends to zero.
    assert hydrology.seasonal_fraction_above(np.array([-1.0, 0.0, 1.0]), np.zeros(3)) == pytest.approx(
        [0.0, 0.5, 1.0]
    )
    epsilon = 1e-8
    near = hydrology.seasonal_open_mean_c(np.array([-2.0 - epsilon, -2.0, -2.0 + epsilon]), np.full(3, 2.0))
    assert np.all(np.isfinite(near))
    assert near[1] == pytest.approx(0.0)
    assert near[2] == pytest.approx(0.0, abs=1e-5)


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


def test_river_selection_stays_connected_through_positive_downstream_discharge():
    # Transit evaporation can reduce discharge below the percentile cutoff along a real river.
    # Once selected upstream, its positive-flow path remains connected to the mouth.
    selected = hydrology._extend_river_mask_downstream(
        np.array([True, False, False, False, False]),
        np.array([1, 2, 3, 4, -1]),
        np.array([10.0, 0.5, 0.01, 0.0, 0.0]),
        np.zeros(5, dtype=bool),
        np.zeros(5, dtype=bool),
    )
    assert selected.tolist() == [True, True, True, False, False]

    # Multiple selected headwaters may share a mainstem; walking it once must still retain the
    # whole shared path without revisiting it for every tributary.
    confluence = hydrology._extend_river_mask_downstream(
        np.array([True, True, False, False, False]),
        np.array([2, 2, 3, 4, -1]),
        np.array([10.0, 5.0, 0.5, 0.01, 0.0]),
        np.zeros(5, dtype=bool),
        np.zeros(5, dtype=bool),
    )
    assert confluence.tolist() == [True, True, True, True, False]


def test_river_selection_stops_downstream_extension_at_lakes_and_oceans():
    flow_target = np.array([1, 2, 3, 4, -1])
    discharge = np.ones(5)
    is_ocean = np.zeros(5, dtype=bool)
    is_lake = np.zeros(5, dtype=bool)
    is_lake[2] = True
    lake_path = hydrology._extend_river_mask_downstream(
        np.array([True, False, False, False, False]), flow_target, discharge, is_ocean, is_lake
    )
    assert lake_path.tolist() == [True, True, False, False, False]

    ocean = np.zeros(5, dtype=bool)
    ocean[2] = True
    ocean_path = hydrology._extend_river_mask_downstream(
        np.array([True, False, False, False, False]), flow_target, discharge, ocean, np.zeros(5, dtype=bool)
    )
    assert ocean_path.tolist() == [True, True, False, False, False]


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


def test_compute_river_speed_increases_with_slope_and_flow():
    base = hydrology.compute_river_speed(np.array([0.01]), np.array([1.0]))[0]
    steeper = hydrology.compute_river_speed(np.array([0.1]), np.array([1.0]))[0]
    more_flow = hydrology.compute_river_speed(np.array([0.01]), np.array([100.0]))[0]
    assert steeper > base
    assert more_flow > base


def test_route_downstream_conserves_across_uphill_edges_and_cycles():
    # Issue #275: spill/ice routing can point a node at a *higher* neighbour. An elevation
    # sweep used to add that flux to a node it had already visited, so it was never passed on.
    elevation = np.array([100.0, 50.0, 80.0, 10.0, 0.0, 30.0, 31.0])
    is_ocean = np.array([False, False, False, False, True, False, False])
    # 0 -> 1 -> 2 (uphill spill) -> 3 -> ocean 4; 5 <-> 6 is a cycle.
    flow_target = np.array([1, 2, 3, 4, -1, 6, 5])
    source = np.array([1.0, 2.0, 3.0, 4.0, 0.0, 5.0, 6.0])
    retain = np.array([0.0, 0.0, 0.0, 0.5, 0.0, 0.0, 0.0])
    routed = hydrology.route_downstream(elevation, is_ocean, flow_target, source, retain_fraction=retain)
    flux, deposited = routed
    assert np.isclose(deposited.sum(), source.sum())
    assert np.isclose(flux[2], 6.0)  # nodes 0 and 1 both reached the spill node
    assert np.isclose(deposited[3], 5.0) and np.isclose(deposited[4], 5.0)
    assert np.isclose(deposited[5] + deposited[6], 11.0)  # a cycle keeps its own load
    assert routed.cycle_settlement[5:].sum() == pytest.approx(11.0)
    assert routed.sink_settlement.sum() == 0.0
    assert routed.residual == pytest.approx(0.0)
    assert (
        routed.retained.sum() + routed.sink_settlement.sum() + routed.ocean_export.sum()
        + routed.cycle_settlement.sum() + routed.evaporated.sum()
    ) == pytest.approx(source.sum())


def test_route_downstream_names_overflow_stopping_at_a_spilling_leaf_sink():
    # A leaf sink's spill edge can send exported lake water through an uphill cycle. The route
    # result names the exact per-node remainder so the caller can transfer it through the lake
    # hierarchy instead of silently treating it as an ordinary terminal deposit (#731).
    elevation = np.array([10.0, 20.0, 0.0])
    is_ocean = np.array([False, False, True])
    target = np.array([1, 0, -1])  # node 1 is the spilling leaf sink; 1 -> 0 is its spill edge
    overflow = np.array([0.0, 7.0, 0.0])

    routed = hydrology.route_downstream(elevation, is_ocean, target, overflow)

    assert routed.cycle_settlement[[0, 1]].sum() == pytest.approx(7.0)
    assert routed.sink_settlement.sum() == 0.0
    assert routed.ocean_export.sum() == 0.0
    assert routed.residual == pytest.approx(0.0)


def test_route_downstream_names_water_reaching_a_spilling_leaf_outlet():
    # When the spill edge has an ocean receiver, the same exported volume is credited to that
    # reservoir and not left on the leaf sink (#731).
    elevation = np.array([20.0, 10.0, 0.0])
    is_ocean = np.array([False, False, True])
    target = np.array([1, 2, -1])
    overflow = np.array([0.0, 5.0, 0.0])

    routed = hydrology.route_downstream(elevation, is_ocean, target, overflow)

    assert routed.ocean_export[2] == pytest.approx(5.0)
    assert routed.cycle_settlement.sum() == 0.0
    assert routed.sink_settlement.sum() == 0.0
    assert routed.residual == pytest.approx(0.0)


def test_route_downstream_conserves_on_an_all_downhill_graph():
    rng = np.random.default_rng(0)
    n = 200
    elevation = rng.uniform(0.0, 1000.0, n)
    is_ocean = elevation < 100.0
    order = np.argsort(elevation)
    flow_target = np.full(n, -1)
    for rank, i in enumerate(order[1:], start=1):
        flow_target[i] = order[rng.integers(0, rank)]  # always a strictly lower node
    source = rng.uniform(0.0, 1.0, n)
    flux, deposited = hydrology.route_downstream(elevation, is_ocean, flow_target, source)
    assert np.isclose(deposited.sum(), source[~is_ocean].sum())


def test_route_downstream_applies_loss_and_retention_on_cycle_nodes():
    # Review on #278: a node on a flow cycle must still evaporate/retain like any other node
    # before keeping its remainder -- otherwise river water skips evaporation there.
    elevation = np.array([100.0, 30.0, 31.0, 0.0])
    is_ocean = np.array([False, False, False, True])
    flow_target = np.array([1, 2, 1, -1])  # 0 feeds the 1 <-> 2 cycle
    source = np.array([4.0, 2.0, 2.0, 0.0])
    loss = np.array([0.0, 0.5, 0.25, 0.0])
    retain = np.array([0.0, 0.5, 0.0, 0.0])
    flux, deposited = hydrology.route_downstream(
        elevation, is_ocean, flow_target, source, retain_fraction=retain, loss_fraction=loss
    )
    # Node 1 receives 2 + 4 = 6, loses half (3), retains half the rest; node 2 loses a quarter.
    assert np.isclose(deposited[1], 3.0) and np.isclose(flux[1], 1.5)
    assert np.isclose(deposited[2], 1.5) and np.isclose(flux[2], 1.5)
    assert np.isclose(deposited.sum(), 4.5)  # 8 in, 3.5 evaporated

    # Without loss, the cycle still conserves everything it received.
    _, kept = hydrology.route_downstream(elevation, is_ocean, flow_target, source, retain_fraction=retain)
    assert np.isclose(kept.sum(), source.sum())


def test_physical_water_accounts_for_transit_loss_lake_retention_and_ocean_arrival():
    # Three land nodes drain through a lake (node 1) to the ocean. The yearly source volume
    # must end in atmospheric loss, lake retention or ocean arrival exactly once (#355).
    elevation = np.array([30.0, 20.0, 10.0, 0.0])
    is_ocean = np.array([False, False, False, True])
    target = np.array([1, 2, 3, -1])
    source_m3_per_yr = np.array([10.0, 5.0, 2.0, 0.0])
    loss = np.array([0.1, 0.2, 0.0, 0.0])
    lake_retention = np.array([0.0, 0.25, 0.0, 0.0])
    through, settled = hydrology.route_downstream(
        elevation, is_ocean, target, source_m3_per_yr,
        retain_fraction=lake_retention, loss_fraction=loss,
    )
    evaporated = through[0] * loss[0] / (1.0 - loss[0]) + (
        through[1] + settled[1]
    ) * loss[1] / (1.0 - loss[1])
    assert settled[1] == pytest.approx(2.8)
    assert settled[3] == pytest.approx(10.4)
    assert source_m3_per_yr.sum() == pytest.approx(evaporated + settled.sum())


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


def _river_network():
    """Twelve nodes in a line on the unit sphere's equator, draining east to an ocean at node
    11, with a lake-covered reach at node 5 and a tributary (6) joining node 7."""
    theta = np.arange(12) * 0.002
    points = np.column_stack([np.cos(theta), np.sin(theta), np.zeros(12)])
    elevation = 2000.0 - 150.0 * np.arange(12.0)
    is_ocean = np.zeros(12, dtype=bool)
    is_ocean[11] = True
    target = np.array([1, 2, 3, 4, 5, 7, 7, 8, 9, 10, 11, -1], dtype=np.int64)
    stores = ~is_ocean & (target >= 0)
    stores[5] = False
    return points, elevation, is_ocean, target, stores


def _route_rivers(runoff, melt, prior, years=100_000.0, loss=0.0, melt_loss=None, **kw):
    points, elevation, is_ocean, target, stores = _river_network()
    q = np.full(12, 50.0)
    runoff_loss = np.full(12, loss)
    meltwater_loss = runoff_loss if melt_loss is None else np.full(12, melt_loss)
    return hydrology.route_river_reservoirs(
        points, elevation, is_ocean, target, stores, runoff, melt, prior, q, years,
        runoff_loss, meltwater_loss, **kw,
    )


def test_steady_river_reservoirs_deliver_what_route_downstream_does():
    # The reservoir only delays water: in steady state each source reaches the same place, with
    # the same source-specific transit loss, as the control's sweep (RFC 0016 G0, #725). A long
    # interval makes the stored volume a negligible share of what passes.
    points, elevation, is_ocean, target, _ = _river_network()
    runoff = np.array([9.0, 1, 0, 4, 0, 2, 7, 0, 3, 0, 1, 5]) * 1e9
    melt = np.array([0.0, 2, 0, 0, 1, 0, 0, 3, 0, 0, 0, 0]) * 1e8
    runoff_loss = np.linspace(0.0, 0.02, 12)
    melt_loss = np.linspace(0.03, 0.0, 12)
    through_runoff, deposited_runoff = hydrology.route_downstream(
        elevation, is_ocean, target, runoff, loss_fraction=runoff_loss
    )
    through_melt, deposited_melt = hydrology.route_downstream(
        elevation, is_ocean, target, melt, loss_fraction=melt_loss
    )
    route = _route_rivers(runoff, melt, np.zeros(12), years=1e7)
    route = hydrology.route_river_reservoirs(
        points, elevation, is_ocean, target, np.where(is_ocean, False, target >= 0), runoff, melt,
        route.storage_m3, np.full(12, 50.0), 1e7, runoff_loss, melt_loss,
    )
    assert route.routed_m3[:11] / 1e7 == pytest.approx((through_runoff + through_melt)[:11], rel=1e-6)
    assert route.settled_runoff_m3[11] / 1e7 == pytest.approx(deposited_runoff[11], rel=1e-6)
    assert route.settled_meltwater_m3[11] / 1e7 == pytest.approx(deposited_melt[11], rel=1e-6)


def test_river_reach_update_is_exact_and_each_reach_closes():
    runoff = np.full(12, 3e8)
    prior = np.linspace(1e12, 2e12, 12)
    prior[[5, 11]] = 0.0
    route = _route_rivers(runoff, np.zeros(12), prior, years=2e-5, loss=0.01)
    _, _, _, target, stores = _river_network()
    points = _river_network()[0]
    tau = hydrology.river_residence_time_s(hydrology._flow_edge_length_m(points, target), np.full(12, 50.0))
    dt = 2e-5 * hydrology.SECONDS_PER_YEAR
    decay = np.exp(-dt / tau)
    inflow_rate = route.inflow_m3 / dt
    expected = prior * decay + inflow_rate * tau * (1.0 - decay)
    assert route.storage_m3[stores] == pytest.approx(expected[stores], rel=1e-12)
    # V1 - V0 = I dt - O at every reach, and the transit loss is charged after the outflow.
    assert np.allclose(route.storage_m3 - prior, route.inflow_m3 - route.outflow_m3, atol=1e-2, rtol=1e-12)
    assert route.evaporation_m3 == pytest.approx(route.outflow_m3 * 0.01, rel=1e-12)
    ledger = route.ledger
    assert abs(ledger.residual_m3) <= 1e-10 * (ledger.initial_storage_m3 + ledger.input_m3)


def test_river_reservoir_is_independent_of_step_partition_for_steady_inflow():
    runoff = np.zeros(12)
    runoff[0] = 4e9
    prior = np.zeros(12)
    prior[3] = 7e11
    whole = _route_rivers(runoff, np.zeros(12), prior, years=4e-5)
    half = _route_rivers(runoff, np.zeros(12), prior, years=2e-5)
    second = _route_rivers(runoff, np.zeros(12), half.storage_m3, years=2e-5)
    # Upstream delay within an interval is first order in dt/tau, so compare a reach whose
    # own inflow is the steady source: the head of the river.
    assert second.storage_m3[0] == pytest.approx(whole.storage_m3[0], rel=1e-12)
    # Every drop is accounted for either way.
    assert whole.ledger.final_storage_m3 + whole.ledger.ocean_export_m3 == pytest.approx(
        second.ledger.final_storage_m3 + half.ledger.ocean_export_m3 + second.ledger.ocean_export_m3, rel=1e-12
    )


def test_river_water_never_rests_on_lake_or_ocean_nodes():
    # Inventory stranded by a rising lake or sea moves into that reservoir as an interval
    # transfer; a volume has one owner (RFC 0016 G0, #725).
    prior = np.zeros(12)
    prior[5] = 6e10
    prior[11] = 2e10
    route = _route_rivers(np.zeros(12), np.zeros(12), prior, years=1e5)
    assert route.storage_m3[5] == 0.0
    assert route.storage_m3[11] == 0.0
    # The lake node's water carries on downstream; only the reaches below it hold any now.
    assert route.storage_m3[:5].sum() == 0.0
    assert route.ledger.ocean_export_m3 + route.ledger.final_storage_m3 == pytest.approx(8e10, rel=1e-12)
    assert route.outflow_m3[11] == pytest.approx(2e10, rel=1e-12)
    assert route.ledger.residual_m3 == pytest.approx(0.0, abs=1e-3)


def test_river_water_on_a_sink_or_flow_cycle_settles_there_without_being_lost():
    points, elevation, is_ocean, target, stores = _river_network()
    target = target.copy()
    target[3], target[4] = 4, 3  # a two-node cycle
    target[9] = -1  # a land sink
    route = hydrology.route_river_reservoirs(
        points, elevation, is_ocean, target, stores, np.full(12, 1e9), np.zeros(12),
        np.full(12, 1e10), np.full(12, 50.0), 1.0, np.zeros(12), np.zeros(12),
    )
    assert route.storage_m3[[3, 4, 9]].sum() == 0.0
    assert route.settled_m3[[3, 4, 9]].min() > 0.0
    assert route.cycle_settlement_m3[[3, 4]].sum() == pytest.approx(route.settled_m3[[3, 4]].sum())
    assert route.cycle_settlement_m3[9] == 0.0
    assert route.ledger.residual_m3 == pytest.approx(0.0, abs=1e-2)
    assert (
        route.storage_m3.sum() + route.ledger.evaporation_m3 + route.ledger.ocean_export_m3
        + route.ledger.land_settlement_m3
    ) == pytest.approx(route.ledger.input_m3 + route.ledger.initial_storage_m3, abs=1e-2)


def test_exported_river_overflow_cycle_and_sink_settlement_transfer_to_ocean():
    points, elevation, is_ocean, target, stores = _river_network()
    target = target.copy()
    target[3], target[4] = 4, 3
    target[9] = -1
    route = hydrology.route_river_reservoirs(
        points, elevation, is_ocean, target, stores, np.full(12, 1e9), np.zeros(12),
        np.full(12, 1e10), np.full(12, 50.0), 1.0, np.zeros(12), np.zeros(12),
    )
    ocean_settlement_before = route.settled_m3[is_ocean].copy()
    ocean_export_before = route.ocean_export_m3.copy()
    stranded_m3, stranded_node = hydrology._deliver_unowned_river_overflow_to_ocean(route, is_ocean)

    assert stranded_m3 == 0.0 and stranded_node == -1
    assert route.ledger.unlocated_ocean_export_m3 > 0.0
    assert np.array_equal(route.settled_m3[is_ocean], ocean_settlement_before)
    assert np.array_equal(route.ocean_export_m3, ocean_export_before)
    assert route.ledger.ocean_export_m3 == pytest.approx(
        route.ocean_export_m3.sum() + route.ledger.unlocated_ocean_export_m3
    )
    assert route.ledger.land_settlement_m3 == 0.0
    assert route.ledger.ocean_export_m3 > 0.0
    assert route.cycle_settlement_m3.sum() == 0.0
    assert route.settled_m3[~is_ocean].sum() == 0.0
    assert route.ledger.residual_m3 == pytest.approx(0.0, abs=1e-2)


def test_exported_river_settlement_without_ocean_is_reported_at_largest_node():
    points, elevation, is_ocean, target, stores = _river_network()
    is_ocean = np.zeros_like(is_ocean)
    target = target.copy()
    target[3], target[4] = 4, 3
    route = hydrology.route_river_reservoirs(
        points, elevation, is_ocean, target, stores, np.full(12, 1e9), np.zeros(12),
        np.full(12, 1e10), np.full(12, 50.0), 1.0, np.zeros(12), np.zeros(12),
    )

    stranded_m3, stranded_node = hydrology._deliver_unowned_river_overflow_to_ocean(route, is_ocean)

    assert stranded_m3 == pytest.approx(route.ledger.land_settlement_m3)
    assert stranded_node in np.flatnonzero(route.settled_m3 > 0.0)


def test_stranded_overflow_warning_names_volume_and_node(caplog):
    hydrology._warn_if_stranded_overflow(12.5, 7)

    assert "12.5 m^3" in caplog.text
    assert "total; largest settlement at node 7" in caplog.text


def test_dry_reach_drains_its_stored_water_at_the_residence_cap():
    assert hydrology.river_residence_time_s(np.array([20_000.0]), np.array([0.0]))[0] == hydrology.RIVER_MAX_RESIDENCE_SECONDS
    points, elevation, is_ocean, target, stores = _river_network()
    prior = np.zeros(12)
    prior[2] = 1e9
    route = hydrology.route_river_reservoirs(
        points, elevation, is_ocean, target, stores, np.zeros(12), np.zeros(12), prior,
        np.zeros(12), 1.0, np.zeros(12), np.zeros(12),
    )
    assert route.storage_m3[2] == pytest.approx(1e9 * np.exp(-1.0), rel=1e-3)


def test_river_initial_state_is_q_tau_and_not_an_interval_input():
    points, _, _, target, stores = _river_network()
    q = np.full(12, 50.0)
    tau = hydrology.river_residence_time_s(hydrology._flow_edge_length_m(points, target), q)
    route = _route_rivers(np.zeros(12), np.zeros(12), np.zeros(12), initial_discharge_m3_s=q)
    assert route.ledger.initial_storage_m3 == pytest.approx((q * tau)[stores].sum(), rel=1e-12)
    assert route.ledger.input_m3 == 0.0
    assert route.ledger.residual_m3 == pytest.approx(0.0, abs=1e-3)
    # The per-reach readout starts from that state, so each reach's identity holds on step one.
    assert np.allclose(
        route.storage_m3 - route.initial_storage_m3, route.inflow_m3 - route.outflow_m3,
        atol=1e-2, rtol=1e-12,
    )


def test_precipitation_partition_sums_to_diagnostic_precipitation_per_node():
    precipitation = np.array([0.0, 300.0, 700.0, 1200.0])
    is_frozen = np.array([True, True, False, False])
    area = np.array([1e9, 2e9, 3e9, 4e9])
    liquid, frozen = hydrology.partition_precipitation_m3(precipitation, is_frozen, area, 1000.0)
    assert np.array_equal(frozen > 0.0, np.array([False, True, False, False]))
    np.testing.assert_allclose(liquid + frozen, precipitation / 1000.0 * area * 1000.0, rtol=1e-15)


def test_precipitation_partition_clips_negative_precipitation_like_the_liquid_sources():
    liquid, frozen = hydrology.partition_precipitation_m3(np.array([-5.0, -5.0]), np.array([True, False]), np.ones(2), 1.0)
    assert np.all(frozen == 0.0) and np.all(liquid == 0.0)


def test_routing_stuck_nodes_are_cycle_members_not_separate_terminal_sinks():
    target = np.array([1, 0, 0, -1, 3])
    ocean = np.zeros(5, dtype=bool)
    elevation = np.arange(5, dtype=float)
    _, stuck = hydrology._routing_order(elevation, ocean, target)
    cycle_members = np.concatenate(hydrology.flow_cycles(target))
    assert sorted(stuck) == sorted(cycle_members) == [0, 1]
    result = hydrology.route_downstream(elevation, ocean, target, np.ones(5))
    assert result.cycle_settlement.sum() == pytest.approx(3.0)
    assert result.sink_settlement[3] == pytest.approx(2.0)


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


def test_below_sea_components_labels_match_scipy():
    # #147: the union-find must number components as scipy's connected_components did
    # (by lowest node), since callers pick the ocean by label.
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    rng = np.random.default_rng(147)
    for n, k, share in ((1, 1, 1.0), (40, 3, 0.5), (400, 6, 0.6), (400, 4, 0.0), (400, 5, 1.0)):
        neighbor_idx = rng.integers(0, n, size=(n, k))
        below = rng.random(n) < share
        rows = np.repeat(np.arange(n), k)
        cols = neighbor_idx.ravel()
        keep = below[rows] & below[cols]
        graph = coo_matrix((np.ones(keep.sum()), (rows[keep], cols[keep])), shape=(n, n))
        _, expected = connected_components(graph, directed=False)
        labels = hydrology._below_sea_components(below, neighbor_idx)
        assert labels.dtype == expected.dtype
        np.testing.assert_array_equal(labels, expected)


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


def test_breach_surge_accum_leaves_no_flux_stranded_on_flow_cycles():
    # Issue #506: if breach_surge enters a flow cycle, route_downstream clears erosion_only_flux
    # on the cycle nodes alongside settling through_flux into cycle_settlement.
    elevation = np.array([40.0, 30.0, 20.0, 10.0, -10.0])
    is_ocean = np.array([False, False, False, False, True])
    # Node 0 drains into the 1 <-> 2 cycle; node 3 drains to ocean 4.
    flow_target = np.array([1, 2, 1, 4, -1])
    source = np.array([100.0, 10.0, 10.0, 50.0, 0.0])
    surge = np.array([100.0, 0.0, 10.0, 50.0, 0.0])

    routed = hydrology.route_downstream(
        elevation, is_ocean, flow_target, source, erosion_only_source_amount=surge
    )
    _, _, breach_surge_accum = routed
    assert routed.cycle_settlement[[1, 2]].sum() == pytest.approx(120.0)
    assert breach_surge_accum[0] == pytest.approx(100.0)
    assert np.all(breach_surge_accum[[1, 2]] == 0.0)
    assert breach_surge_accum[3] == pytest.approx(50.0)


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
