import numpy as np
import pytest

from app import range_tectonics as t


@pytest.mark.parametrize("seed", [0, 2, 3])
def test_thickening_adds_exactly_the_crust_that_converged(seed):
    collision = t.Collision(np.random.default_rng(seed), 100, 1_000_000.0)

    added = collision.thickening(0.02, 10_000.0)

    expected = t.THICKENING_SHARE * t.CRUST_THICKNESS_M * 0.02 * 10_000.0 * 1_000_000.0
    np.testing.assert_allclose(added.sum() * collision.dx**2, expected)
    assert collision.shortening_m == 200.0


def test_wedge_widens_as_plates_converge():
    collision = t.Collision(np.random.default_rng(0), 50, 1_000_000.0)
    start = collision.width_m

    collision.thickening(0.05, 2e6)

    assert collision.width_m > start


def test_long_wavelength_load_is_isostatically_compensated():
    deflection = t.flexure(np.full((32, 32), 1000.0), 4000.0)

    np.testing.assert_allclose(deflection, 1000.0 * t.CRUST_DENSITY / t.MANTLE_DENSITY)


def test_spreading_lowers_overthick_crust_and_conserves_volume():
    height = np.full((20, 20), 1000.0)
    height[8:12, 8:12] = t.CEILING_M + 2000.0

    change = t.gravitational_spreading(height, 4000.0, 200_000.0)

    assert change[10, 10] < 0
    assert abs(change.sum()) < 1e-6 * np.abs(change).sum()


def test_nothing_spreads_below_the_ceiling():
    height = np.random.default_rng(0).uniform(0, t.CEILING_M, (10, 10))

    assert not t.gravitational_spreading(height, 4000.0, 1e5).any()


def test_frontal_thrust_trace_is_the_centre_of_the_frontal_band():
    collision = t.Collision(np.random.default_rng(0), 400, 1_000_000.0)
    collision.thrusts[:] = 1.0  # isolate the fault band from the random sheet shares
    collision.strength[:] = 1.0
    t.FRONT_SHARE, share = 1.0, t.FRONT_SHARE  # front band alone, wedge term removed
    try:
        added = collision.thickening(0.02, 10_000.0)
    finally:
        t.FRONT_SHARE = share

    y = (np.arange(collision.n) + 0.5) * collision.dx
    centroid = (added * y[:, None]).sum(axis=0) / added.sum(axis=0)
    np.testing.assert_allclose(centroid, collision.front_y(), atol=collision.dx)


def test_frontal_thrust_trace_moves_south_as_the_wedge_widens():
    collision = t.Collision(np.random.default_rng(1), 50, 1_000_000.0)
    before = collision.front_y().copy()

    collision.thickening(0.05, 2e6)

    assert np.all(collision.front_y() < before)


def test_set_suture_segment_interpolates_and_clamps():
    collision = t.Collision(np.random.default_rng(0), 50, 1_000_000.0)
    # Drawn right-to-left (600 km -> 200 km) should still interpolate linearly.
    collision.set_suture_segment(600.0, 800.0, 200.0, 400.0)

    assert collision.suture_y[10] == pytest.approx(400_000.0)
    assert collision.suture_y[20] == pytest.approx(600_000.0)
    assert collision.suture_y[30] == pytest.approx(800_000.0)

    collision.set_suture_segment(500.0, 1500.0, 500.0, -50.0)
    assert collision.suture_y[25] == 0.0
