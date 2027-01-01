import numpy as np
import pytest

from app.hydroclimate import landslide, mobile_cover

# One link: node 0 fails toward node 1, 100 km away, which is submerged so keeps no debris.
RELIEF = 0.17
RATE = 0.02  # m/yr per unit slope
DISTANCE_M = 100_000.0
DROP_M = 4_000.0


def _solve(years, *, steps=1, z=None, cover=0.0, keep=1.0, limit=np.inf, rate=RATE):
    z = np.array([DROP_M, 0.0]) if z is None else z
    cover_left = np.array([cover, 0.0])
    total = np.zeros(2)
    for _ in range(steps):
        from_cover, substrate = landslide.integrate(
            elevation_m=z, neighbor_idx=np.array([[1], [0]]), distance_m=np.full((2, 1), DISTANCE_M), years=years / steps,
            bare_rate_m_per_yr=np.array([rate, 0.0]), height_weight=np.ones_like, relief_per_m=np.full(2, RELIEF),
            area_m2=np.ones(2), cover_m=cover_left, substrate_keep=np.full(2, keep), limit_m=np.full(2, limit) - total,
            is_ocean=np.array([False, True]), runout_slope=0.005,
        )
        removed = from_cover + substrate
        z = z - RELIEF * removed
        cover_left = cover_left - from_cover
        total += removed
    return total[0]


def test_one_link_matches_the_exponential_solution():
    # dx/dt = k (D - b x): x = D/b (1 - exp(-b k t)), k = rate / distance.
    expected = DROP_M / RELIEF * -np.expm1(-RELIEF * RATE / DISTANCE_M * 1e6)
    assert _solve(1e6) == pytest.approx(expected, rel=1e-9)


@pytest.mark.parametrize("steps", [2, 5, 10, 100])
def test_removal_does_not_depend_on_how_the_span_is_divided(steps):
    assert _solve(1e6, steps=steps) == pytest.approx(_solve(1e6), rel=1e-9)


def test_cover_goes_first_at_its_higher_rate_and_composes_across_steps():
    one, many = _solve(1e6, cover=50.0), _solve(1e6, cover=50.0, steps=100)
    assert one > _solve(1e6)
    assert many == pytest.approx(one, rel=1e-3)
    # Cover alone outlasting the step: everything comes from it, at the factor.
    assert _solve(1.0, cover=50.0) == pytest.approx(mobile_cover.MOBILE_COVER_ERODIBILITY_FACTOR * _solve(1.0), rel=1e-6)


def test_surface_never_falls_below_the_receiver_and_respects_the_limit():
    assert _solve(1e9, rate=10.0) <= DROP_M / RELIEF * (1 + 1e-12)
    assert _solve(1e6, limit=3.0) == pytest.approx(3.0)


def test_unequal_cells_raise_the_receiver_by_volume():
    # A flat receiver a quarter the source's size rises four times as much per metre removed,
    # closing the drop sooner.
    def removed(receiver_area):
        from_cover, substrate = landslide.integrate(
            elevation_m=np.array([400.0, 0.0]), neighbor_idx=np.array([[1], [1]]), distance_m=np.full((2, 1), DISTANCE_M),
            years=1e6, bare_rate_m_per_yr=np.array([10.0, 0.0]), height_weight=np.ones_like, relief_per_m=np.full(2, RELIEF),
            area_m2=np.array([1.0, receiver_area]), cover_m=np.zeros(2), substrate_keep=np.ones(2),
            limit_m=np.full(2, np.inf), is_ocean=np.zeros(2, dtype=bool), runout_slope=0.005,
        )
        return (from_cover + substrate)[0]

    assert removed(1.0) == pytest.approx(400.0 / (2 * RELIEF), rel=1e-3)
    assert removed(0.25) == pytest.approx(400.0 / (5 * RELIEF), rel=1e-3)
