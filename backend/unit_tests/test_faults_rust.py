"""Fault kernel geometry, tie-breaking, and conservation (#1046)."""

import numpy as np
import pytest

from app import _faults_rust


def test_nearest_trace_takes_first_tie():
    rng = np.random.default_rng(1046)
    points = np.vstack((rng.normal(size=(200, 3)), [0.0, 0.0, 0.0]))
    trace = np.vstack(([[1.0, 0.0, 0.0], [-1.0, 0.0, 0.0]], rng.normal(size=(12, 3)) * 3))
    native = _faults_rust.nearest_trace(points, trace)
    assert native[1][-1] == 0


def test_foreign_nearest_ties_and_empty_neighborhoods():
    points = np.array([[0., 0., 0.], [1., 0., 0.], [-1., 0., 0.], [5., 0., 0.]])
    outline = np.array([[0., 0., 0.], [3., 0., 0.], [0., 0., 0.]])
    owners = np.array([0, 1, 2, 0])
    offsets = np.array([0, 3, 4, 4])
    ids = np.array([0, 1, 2, 3])
    args = (points, outline, owners, offsets, ids, 0)
    native = _faults_rust.foreign_nearest(*args)
    np.testing.assert_array_equal(native[1], [1, -1, -1])


def test_foreign_nearest_selects_first_nan_distance():
    points = np.array([[1., 0., 0.], [np.nan, 0., 0.]])
    distances, indices = _faults_rust.foreign_nearest(
        points, np.zeros((1, 3)), np.ones(2, dtype=np.int64), np.array([0, 2]), np.array([0, 1]), 0,
    )
    assert np.isnan(distances[0])
    assert indices[0] == 1


@pytest.mark.parametrize("overlap", [False, True])
def test_quake_magnitude_includes_overlap_bonus_and_scatter(overlap):
    params = dict(base=3.4, length_coefficient=1.15, slip_coefficient=0.35,
                  overlap_bonus=0.4, lower=4., upper=9.3)
    magnitude = _faults_rust.quake_magnitude(137., 4500., overlap, 0.19, **params)
    expected = 3.4 + 1.15 * np.log10(137.) + 0.35 * np.log10(4500.) + (0.4 if overlap else 0.) + 0.19
    assert magnitude == pytest.approx(expected, abs=2e-15)


def test_normal_relief_contribution_has_explicit_hanging_wall_throw_sign():
    points = np.array([[1., 0., 0.], [-1., 0., 0.]])
    actual = _faults_rust.relief_contrib(
        points, np.zeros(2), np.zeros(3), np.array([1., 0., 0.]),
        reach=1., slip_norm=1., years_myr=1., rate_scale=1., fault_scale=1.,
        positive=-100., negative=50., bend=1.,
    )
    # Positive dip side is the hanging wall: normal throw lowers it; shoulder uplift raises
    # the other side.
    np.testing.assert_array_equal(actual, [-100., 50.])


@pytest.mark.parametrize("count", [0, 1, 19, 1000])
def test_relief_transfer_conservation(count):
    rng = np.random.default_rng(1046 + count)
    hc = rng.uniform(5000, 80000, count)
    material = rng.uniform(0, 1, count) * hc
    areas = rng.uniform(1e6, 1e11, count)
    kinds = rng.integers(-1, 3, count, dtype=np.int8)
    request = rng.uniform(-40000, 40000, count)
    args = (hc, material, areas, kinds, request, 6000., 75000.)
    native = _faults_rust.relief_transfer(*args)
    for kind in np.unique(kinds):
        mask = kinds == kind
        for before, after in zip((hc, material), native, strict=True):
            assert np.dot(before[mask], areas[mask]) == pytest.approx(np.dot(after[mask], areas[mask]), rel=2e-14)


@pytest.mark.parametrize("regime,owners", [([], []), ([0, 0], [1, 1]),
    ([1, 1, 1, 0, 2, 2, 3], [1, 1, 2, 2, 2, 2, 2])])
def test_boundary_runs_preserve_order_and_splits(regime, owners):
    regime = np.array(regime, dtype=np.int8)
    owners = np.array(owners, dtype=np.int64)
    native = _faults_rust.boundary_runs(regime, owners)
    starts, ends = native
    np.testing.assert_array_equal(starts, [0, 2, 4, 6] if regime.size > 2 else [])
    np.testing.assert_array_equal(ends, [2, 3, 6, 7] if regime.size > 2 else [])


def test_boundary_regime_thresholds_and_nan():
    distances = np.array([0., 1., 1., 1., 1.1, np.nan, 0.])
    closing = np.array([0., 1., -1., 0.5, 2., 2., np.nan])
    native = _faults_rust.boundary_regime(distances, closing, 1., 0.5)
    np.testing.assert_array_equal(native, [3, 1, 2, 3, 0, 0, 0])


def test_tectonic_earthquake_events_exclude_inactive_faults():
    import copy
    from app import faults
    from .test_faults import _fault, _unloading_world

    fault = _fault(kind="reverse", fault_id=4)
    world, points, _ = _unloading_world(fault, 0.)
    fault.world_polyline = points
    boundary = copy.deepcopy(fault)
    boundary.fault_id = 5
    boundary.boundary = True
    world.boundary_faults = [boundary]
    inactive = copy.deepcopy(fault)
    inactive.fault_id = 6
    inactive.active = False
    world.faults.append(inactive)
    faults._generate_earthquakes(world, 1.)
    assert sorted(event.fault_id for event in world.earthquakes) == [4, 5]


def test_shear_nonfinite_sense_uses_numpy_semantics():
    points = np.array([[1., 0., 0.]])
    trace = np.array([[1., 0., 0.], [0., 1., 0.]])
    args = (points, trace, np.array([0., 0., 1.]), 1., 0.1, np.nan)
    native = _faults_rust.shear_backtrace(*args)
    assert native[0].size == 0
