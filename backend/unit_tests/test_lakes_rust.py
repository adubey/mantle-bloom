"""Native lake graph input and layout contracts (#1046)."""

from __future__ import annotations

import logging

import numpy as np
import pytest

from app.hydroclimate import hydrology, lakes


def test_native_entry_points_handle_fortran_and_strided_arrays():
    import math

    import mantle_bloom_rust

    # Fortran-order neighbor_idx and interface_pass (Codex review finding)
    nb_c = np.array([[1, 1], [0, 0], [2, 2]], dtype=np.int64)
    nb_f = np.asfortranarray(nb_c)
    is_lake = np.array([True, True, True], dtype=bool)
    ip_c, mem_c = mantle_bloom_rust.lake_components_rs(is_lake, nb_c)
    ip_f, mem_f = mantle_bloom_rust.lake_components_rs(is_lake, nb_f)
    np.testing.assert_array_equal(ip_f, ip_c)
    np.testing.assert_array_equal(mem_f, mem_c)

    elev = np.array([-0.0, 5.0, 0.0, -10.0], dtype=np.float64)
    is_ocean = np.array([False, False, False, True], dtype=bool)
    nb2_c = np.array([[1, 2], [0, 2], [1, 3], [2, 2]], dtype=np.int64)
    nb2_f = np.asfortranarray(nb2_c)
    pass_c = np.array([[5.0, 2.0], [5.0, 3.0], [3.0, 1.0], [1.0, -10.0]], dtype=np.float64)
    pass_f = np.asfortranarray(pass_c)

    np.testing.assert_array_equal(
        mantle_bloom_rust.catchment_roots_rs(elev, is_ocean, nb2_f, lakes._OCEAN_CATCHMENT),
        mantle_bloom_rust.catchment_roots_rs(elev, is_ocean, nb2_c, lakes._OCEAN_CATCHMENT),
    )

    ev_c = mantle_bloom_rust.lake_hierarchy_events_rs(elev, is_ocean, nb2_c, pass_c, lakes._OCEAN_CATCHMENT)
    ev_f = mantle_bloom_rust.lake_hierarchy_events_rs(elev, is_ocean, nb2_f, pass_f, lakes._OCEAN_CATCHMENT)
    for a, b in zip(ev_c, ev_f):
        np.testing.assert_array_equal(a, b)

    # Signed-zero endpoint maximum matches np.maximum(-0.0, +0.0) -> +0.0
    ev_z = mantle_bloom_rust.lake_hierarchy_events_rs(
        np.array([-0.0, 0.0]), np.array([False, True]), np.array([[1], [0]], dtype=np.int64), None, -2,
    )
    assert math.copysign(1.0, float(ev_z[4][0])) == 1.0


def test_lake_components_skips_dry_row_neighbors():
    is_lake = np.array([True, False], dtype=bool)
    nb = np.array([[0], [-1]], dtype=np.int64)
    rust_groups = hydrology.lake_components(is_lake, nb)
    assert len(rust_groups) == 1
    np.testing.assert_array_equal(rust_groups[0], [0])


def test_invalid_neighbor_indices_and_empty_columns_raise_value_error():
    import mantle_bloom_rust

    # Wet/land rows reject negative or >= n neighbor indices instead of wrapping like Python.
    for bad_idx in (-1, 3):
        with pytest.raises(ValueError, match="out of range"):
            hydrology.lake_components(np.array([True, True, False]), np.array([[bad_idx], [0], [0]], dtype=np.int64))
        with pytest.raises(ValueError, match="out of range"):
            lakes.build_lake_hierarchy(
                np.array([1.0, 2.0, -5.0]),
                np.array([False, False, True]),
                np.array([[bad_idx], [0], [0]], dtype=np.int64),
            )

    # Consistent k == 0, n > 0 error across both native hierarchy/catchment entry points.
    elev = np.array([1.0, 2.0])
    is_ocean = np.array([False, True])
    nb_empty_k = np.zeros((2, 0), dtype=np.int64)
    with pytest.raises(ValueError, match="at least one column"):
        mantle_bloom_rust.catchment_roots_rs(elev, is_ocean, nb_empty_k, lakes._OCEAN_CATCHMENT)
    with pytest.raises(ValueError, match="at least one column"):
        mantle_bloom_rust.lake_hierarchy_events_rs(elev, is_ocean, nb_empty_k, None, lakes._OCEAN_CATCHMENT)


def test_downhill_target_rejects_non_downhill():
    bad = np.array([1, 0], dtype=np.int64)
    with pytest.raises(ValueError, match="strictly downhill"):
        lakes.build_lake_hierarchy(
            np.array([10.0, 20.0]),
            np.array([False, False]),
            np.array([[1], [0]], dtype=np.int64),
            downhill_target=bad,
        )


@pytest.mark.parametrize("level", [2., np.nextafter(2., 3.), 3.75, 6.])
def test_project_lake_body_matches_cell_geometry_and_loss_order(level):
    from app.hydroclimate import _lakes_rust

    z = np.array([2., 4., 1., 0., 7.])
    area = np.array([3., 1.3, 2., 5., 9.])
    hyps = lakes.CellHypsometry(
        z, area, np.array([0., 2., 1., 3., 0.]), 1., np.array([False, False, False, True, False]),
    )
    evap = np.linspace(0., 1.2, 5)
    sub = np.linspace(.61, .1, 5)
    boost = lakes.SHALLOW_EVAPORATION_BOOST
    for members in (np.array([1]), np.arange(5)[::-1]):
        depth, evaporated, sublimated = _lakes_rust.project_lake_body(
            members, level, 23., boost, hyps, evap, sub,
        )
        wet = hyps.wet_fraction(level, members)
        np.testing.assert_array_equal(depth, hyps.mean_depth(level, members))
        np.testing.assert_array_equal(
            evaporated, area[members] * wet * evap[members] * (1. + boost * (1. - wet)) * 23.,
        )
        np.testing.assert_array_equal(sublimated, area[members] * wet * sub[members] * 23.)


def test_project_lake_body_checks_members_and_optional_fields():
    from app.hydroclimate import _lakes_rust

    hyps = lakes.CellHypsometry.whole_cells(np.zeros(2))
    for bad in (-1, 2):
        with pytest.raises(ValueError, match="out of range"):
            _lakes_rust.project_lake_body(np.array([bad]), 1., 1., .3, hyps, np.ones(2), None)
    with pytest.raises(ValueError, match="equal length"):
        _lakes_rust.project_lake_body(np.array([0]), 1., 1., .3, hyps, np.ones(2), np.zeros(1))


def test_native_spill_order_tracks_active_sequence_and_cycles():
    from app.hydroclimate import _lakes_rust

    # The first two bodies tie on both floor and public ID. The last two
    # form a cycle. The second lookup must not reuse the first tie order.
    terrain = np.array([5., 5., 2., 1.])
    bodies = [
        lakes.Lake(1, np.array([i]), z, z, z + 1., sink_node_idx=i, outlet_target_idx=target)
        for i, (z, target) in enumerate(zip(terrain, [-1, -1, 3, 2]))
    ]
    graph = _lakes_rust.LakeForest(
        bodies, bodies, lakes.CellHypsometry.whole_cells(terrain), np.zeros(4), np.arange(4),
        (1., 100., 10., 20.),
    )
    for indices in ([0, 1, 3, 2], [1, 0, 2, 3], [1, 0, 2, 3]):
        assert graph.native.ordered(indices) == [*indices[:2], 2, 3]


def test_native_saddle_rechecks_live_storage_and_exposed_floors():
    from app.hydroclimate import _lakes_rust

    z = np.array([0., 1., 2.])
    hyps = lakes.CellHypsometry(z, np.ones(3), np.zeros(3), 1., np.array([True, False, False]))
    a = lakes.Lake(1, np.array([0, 1]), 0., 0., 4., sink_node_idx=0)
    b = lakes.Lake(2, np.array([2]), 2., 2., 4., sink_node_idx=2)
    parent = lakes.Lake(3, np.arange(3), 0., 4., None, children=[a, b])
    graph = _lakes_rust.LakeForest(
        [parent], [parent, a, b], hyps, np.zeros(3), np.array([0, 0, 1]), (1., 100., 10., 20.),
    )
    for left, expected in [(2., [1, 2]), (3., [3]), (3. - 1e-7, [1, 2]), (3., [3])]:
        # The last split passes the 1e-6 level tolerance but lacks saddle storage.
        assert [x.lake_id for x in graph.active(np.array([0., left, 2.]))] == expected


@pytest.fixture
def check_fallback(caplog):
    caplog.set_level(logging.DEBUG, logger=lakes.__name__)

    def check(reason):
        messages = [
            record.getMessage() for record in caplog.records
            if record.name == lakes.__name__ and record.levelno == logging.DEBUG
        ]
        assert messages == ([] if reason is None else [f"Lake solver falling back to Python because {reason}"])

    return check


@pytest.mark.parametrize("n", [1, 7, 8, 15, 128, 129, 8193, 16401])
def test_slice_balance_matches_reference_reduction_order(n, check_fallback):
    # Exercise the pairwise reduction tree even beyond the NumPy iterator buffer.
    # Nonuniform, non-sorted values expose reassociation of either loss (#1474).
    rng = np.random.default_rng(1474)
    z = rng.uniform(0., 2., n)
    mask = rng.random(n) < .07
    mask[0] = False
    mask[-1] = False
    area = rng.uniform(.01, 1e6, n)
    hyps = lakes.CellHypsometry(z, area, rng.uniform(0., 5., n), float(area.mean()), mask)
    supply = area * rng.uniform(0., 4., n)
    zero = np.zeros(n)
    climate = lakes.LakeClimate(
        supply, rng.random(n), wet_precip_m3_per_yr=supply, dry_runoff_m3_per_yr=zero,
        meltwater_m3_per_yr=zero, sublimation_m_per_yr=rng.random(n),
    )
    members = rng.permutation(n)

    def solve(reference):
        body = lakes.Lake(5, members, 0., 0., 3., sink_node_idx=0)
        return lakes.solve_lakes_prognostic(
            [body], z, zero, 3., climate, hyps, substeps=3, diagnostic_trace=True,
            stop_on_settle=False, _reference=reference,
        )

    expected, actual = solve(True), solve(False)
    check_fallback(None)
    assert actual.ledger == expected.ledger
    assert actual.trace.transfers == expected.trace.transfers
    for a, b in ((actual, expected), (actual.trace, expected.trace)):
        for key, value in vars(a).items():
            if isinstance(value, np.ndarray):
                np.testing.assert_array_equal(value, getattr(b, key))


def test_native_stops_on_first_saddle_change_without_pending_water(monkeypatch, caplog):
    from app.hydroclimate import _lakes_rust

    # With no deferred transfers #1473 stops at the first new state. Another
    # pass would toggle the saddle back and record a spurious split (#1474).
    decisions = iter([True, False] * 10)
    monkeypatch.setattr(_lakes_rust.LakeForest, "supported", lambda *_: next(decisions))
    z = np.zeros(2)
    children = [lakes.Lake(i, np.array([i]), 0., 0., 3., sink_node_idx=i) for i in range(2)]
    parent = lakes.Lake(2, np.arange(2), 0., 1., 3., children=children)
    result = lakes.solve_lakes_prognostic(
        [parent], z, np.full(2, 2.), 1., lakes.LakeClimate(z, z), lakes.CellHypsometry.whole_cells(z),
    )
    assert "repeat a merge/split cycle" not in caplog.text
    assert [event.kind for event in result.events] == ["merge"]
    np.testing.assert_array_equal(result.lake_depth, [2., 2.])
    assert result.ledger.residual_m3 == 0.


@pytest.mark.parametrize("event", ["split", "merge"])
def test_saddle_change_without_deferred_water_matches_reference(event):
    # At this radius two wet cells qualify as a sea, one as a lake. On a split
    # the 1,800 m child cap must wait for the next slice (#1474, #1473).
    splitting = event == "split"
    z = np.array([0., 2200. if splitting else 1000., 0.])
    sea = np.zeros(3, dtype=bool)
    hyps = lakes.CellHypsometry.whole_cells(z, planet_radius_km=170.)
    zero = np.zeros(3)
    opening = np.array([2200., 0., 2200.]) if splitting else zero
    supply = zero if splitting else np.array([10., 0., 10.]) * hyps.area_m2
    climate = lakes.LakeClimate(
        supply, np.ones(3) if splitting else zero, wet_precip_m3_per_yr=supply,
        dry_runoff_m3_per_yr=zero, meltwater_m3_per_yr=zero,
    )

    def solve(reference):
        roots = lakes.build_lake_hierarchy(z, sea, np.array([[1, 1], [0, 2], [1, 1]]))
        return lakes.solve_lakes_prognostic(
            roots, z, opening, 100., climate, hyps, is_ocean=sea, planet_radius_km=170.,
            diagnostic_trace=True, _reference=reference,
        )

    expected, actual = solve(True), solve(False)
    assert [e.kind for e in expected.events] == [event]
    assert actual.events == expected.events
    assert actual.ledger.overflow_out_m3 == expected.ledger.overflow_out_m3 == 0.
    assert actual.ledger == expected.ledger
    assert actual.trace.transfers == expected.trace.transfers
    level = 2100. if splitting else 1000.
    np.testing.assert_allclose(actual.lake_depth, [level, 0., level], atol=1.e-10, rtol=0.)
    for field in ("lake_depth", "should_spill", "overflow_m3", "silt_deposited"):
        np.testing.assert_array_equal(getattr(actual, field), getattr(expected, field))


@pytest.mark.parametrize("source", ["wet_precip", "dry_runoff", "meltwater", "river_storage"])
def test_float32_source_keeps_ledger_and_trace_rounding(source, check_fallback):
    # A mixed-dtype solve must reduce and scale each component in its original
    # precision, even though the external supply is promoted to float64 (#1474).
    zero = np.zeros(2)
    rate = np.array([.1, .2], dtype=np.float32)
    components = dict(wet_precip_m3_per_yr=zero, dry_runoff_m3_per_yr=zero, meltwater_m3_per_yr=zero)
    components[source + "_m3_per_yr"] = rate
    climate = lakes.LakeClimate(rate, zero, **components)
    hyps = lakes.CellHypsometry(zero, np.ones(2), zero, 1.)

    def solve(reference):
        body = lakes.Lake(0, np.arange(2), 0., 0., 2., sink_node_idx=0)
        return lakes.solve_lakes_prognostic(
            [body], zero, zero, 3., climate, hyps, diagnostic_trace=True, _reference=reference,
        )

    expected, actual = solve(True), solve(False)
    check_fallback(f"{source}_m3_per_yr has dtype float32")
    assert getattr(actual.ledger, source + "_m3") == 0.9000000357627869
    assert actual.ledger == expected.ledger
    if source != "river_storage":
        field = source + "_m3"
        np.testing.assert_array_equal(getattr(actual.trace, field), getattr(expected.trace, field))
        np.testing.assert_array_equal(getattr(actual.trace, field), np.array([.3, .6], dtype=np.float32))


def test_float32_floor_level_keeps_sinks_separate_at_a_saddle(check_fallback):
    # In the partial-cell inverse, z - relief rounds before the square root
    # is added. Widening first connects these sinks for one pass (#1474).
    z = np.array([1000., 1000.05, 1000.], dtype=np.float32)
    neighbors = np.array([[1, 1], [0, 2], [1, 1]])
    hyps = lakes.CellHypsometry.from_terrain(z, np.ones(3), neighbors)
    climate = lakes.LakeClimate(np.zeros(3), np.full(3, .012))

    def solve(reference):
        forest = lakes.build_lake_hierarchy(
            z, np.zeros(3, bool), neighbors, interface_pass_elevation=np.full((3, 2), 1000.01),
        )
        return lakes.solve_lakes_prognostic(
            forest, z, np.array([.01225, 0., .02]), 1., climate, hyps, _reference=reference,
        )

    expected, actual = solve(True), solve(False)
    check_fallback("elevation has dtype float32")
    assert not expected.events
    assert actual.events == expected.events
    assert actual.lake_depth[0] < actual.lake_depth[2]
    np.testing.assert_array_equal(actual.lake_depth, expected.lake_depth)
    assert actual.ledger == expected.ledger


def test_float32_slice_duration_keeps_supply_rounding(check_fallback):
    zero = np.zeros(1)
    hyps = lakes.CellHypsometry(zero, np.ones(1), zero, 1.)
    climate = lakes.LakeClimate(np.array([.1]), zero)

    def solve(reference):
        body = lakes.Lake(0, np.array([0]), 0., 0., 10., sink_node_idx=0)
        return lakes.solve_lakes_prognostic(
            [body], zero, zero, np.float32(3.), climate, hyps, _reference=reference,
        )

    expected, actual = solve(True), solve(False)
    check_fallback("slice duration has dtype float32")
    assert actual.ledger.external_supply_m3 == float(np.float32(.3))
    assert actual.ledger == expected.ledger
    assert actual.events == expected.events
    np.testing.assert_array_equal(actual.lake_depth, expected.lake_depth)


def test_float32_rim_does_not_create_an_ocean_transfer(check_fallback):
    # Widening the rim before subtracting the floor changes the spill volume
    # by more than the routing threshold on a large cell (#1474).
    z = np.array([.1, -1.])
    zero = np.zeros(2)
    hyps = lakes.CellHypsometry(z, np.full(2, 1.e10), zero, 1.e10)
    supply = np.array([2_000_000_120., 0.])
    climate = lakes.LakeClimate(
        supply, zero, wet_precip_m3_per_yr=supply, dry_runoff_m3_per_yr=zero, meltwater_m3_per_yr=zero,
    )

    def solve(reference):
        lake = lakes.Lake(0, np.array([0]), .1, .1, np.float32(.3), sink_node_idx=0, outlet_target_idx=1)
        return lakes.solve_lakes_prognostic(
            [lake], z, zero, 1., climate, hyps, _reference=reference,
            diagnostic_trace=True, is_ocean=np.array([False, True]),
        )

    expected, actual = solve(True), solve(False)
    check_fallback("lake 0 max_depth has type float32")
    assert not expected.should_spill.any()
    np.testing.assert_array_equal(actual.should_spill, expected.should_spill)
    assert actual.ledger == expected.ledger
    assert actual.trace.transfers == expected.trace.transfers == ()


def test_outer_terrain_selects_the_governing_floor_for_publication(check_fallback):
    # The inner pass uses the storage surface. Final routing uses the supplied
    # terrain, where the lowest member of the merged child is different (#1474).
    z = np.array([999.9, 999.95, 999.91, 1000., 0.])
    terrain = np.array([1000.01, 1000.02, 999.91, 1000., 0.])
    neighbors = np.array([[1, 1], [0, 2], [1, 3], [2, 4], [3, 3]])
    zero = np.zeros(5)
    hyps = lakes.CellHypsometry(terrain, np.array([1., 1., 1., 1., 20.]), zero, 1.)
    opening = np.array([0., 0., .0899985, 0., 1000.])

    def solve(reference):
        forest = lakes.build_lake_hierarchy(z, np.zeros(5, bool), neighbors)
        return lakes.solve_lakes_prognostic(
            forest, z, opening, 1., lakes.LakeClimate(zero, zero), hyps, _reference=reference,
        )

    expected, actual = solve(True), solve(False)
    check_fallback("routing and storage terrain differ")
    assert np.all(expected.spill_target == -1)
    for field in ("spill_target", "rim_node_idx", "filled_elevation"):
        np.testing.assert_array_equal(getattr(actual, field), getattr(expected, field))
