"""Supplied-array contracts for hydrology_routing (#1193)."""

import numpy as np
import pytest
from app.hydroclimate import hydrology_routing as hydrology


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


def test_route_downstream_residual_balances_all_destinations_and_empty_input():
    # Exercises every destination bucket (retained, sink, ocean export, cycle, evaporated)
    # and confirms empty inputs return a zero residual without error.
    elevation = np.array([100.0, 60.0, 0.0, 40.0, 20.0, 25.0])
    is_ocean = np.array([False, False, True, False, False, False])
    flow_target = np.array([1, 2, -1, -1, 5, 4])
    source = np.array([10.0, 5.0, 99.0, 7.0, 3.0, 4.0])
    retain = np.array([0.2, 0.1, 0.0, 0.25, 0.1, 0.0])
    loss = np.array([0.1, 0.05, 0.0, 0.1, 0.05, 0.05])
    routed = hydrology.route_downstream(
        elevation, is_ocean, flow_target, source, retain_fraction=retain, loss_fraction=loss
    )
    assert routed.retained.sum() > 0.0
    assert routed.sink_settlement.sum() > 0.0
    assert routed.ocean_export.sum() > 0.0
    assert routed.cycle_settlement.sum() > 0.0
    assert routed.evaporated.sum() > 0.0
    assert routed.residual == pytest.approx(0.0, abs=1e-12)

    empty = hydrology.route_downstream(
        np.zeros(0), np.zeros(0, dtype=bool), np.zeros(0, dtype=np.int64), np.zeros(0)
    )
    assert empty.residual == 0.0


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
