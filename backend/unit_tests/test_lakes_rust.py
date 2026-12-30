"""Native lake graph input and layout contracts (#1046)."""

from __future__ import annotations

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
