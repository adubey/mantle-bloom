import numpy as np
import pytest

from app import range_climate as c


def _ridge():
    """A 3 km west-east ridge across the middle of a 400 km square."""
    y = np.arange(100)
    return np.tile(3000.0 * np.exp(-(((y - 50) / 8.0) ** 2))[:, None], (1, 100))


@pytest.mark.parametrize("asked", [0.3, 1.0, 3.0])
def test_level_ground_gets_the_rainfall_asked_for(asked):
    rain = c.precipitation(np.full((100, 100), 200.0), 10_000.0, 200.0, asked)

    np.testing.assert_allclose(rain, asked, rtol=1e-6)


def test_windward_slope_is_wetter_than_the_rain_shadow():
    rain = c.precipitation(_ridge(), 4000.0, 180.0, 1.0)  # wind from the south, row 0

    assert rain[42, 50] > 3 * rain[62, 50]


def test_reversing_the_wind_moves_the_shadow():
    rain = c.precipitation(_ridge(), 4000.0, 0.0, 1.0)

    assert rain[58, 50] > 3 * rain[38, 50]


def test_high_cold_ground_keeps_more_snow_than_it_can_melt():
    height = np.array([0.0, 6500.0])

    snow, melt = c.snow_and_melt(height, np.array([1.0, 1.0]), 32.0, 0.0)

    assert snow[0] < melt[0]
    assert snow[1] > melt[1]


def test_snowline_elevation_matches_zero_balance_and_rises_when_warmer():
    precip = np.array([1.5, 1.5])
    ela_cool = c.snowline_elevation_m(precip, 32.0, -2.0)
    ela_warm = c.snowline_elevation_m(precip, 32.0, +2.0)

    snow, melt = c.snow_and_melt(ela_cool, precip, 32.0, -2.0)
    np.testing.assert_allclose(snow, melt, atol=1e-3)
    assert np.all(ela_warm > ela_cool)
    assert np.isinf(c.snowline_elevation_m(0.0, 32.0, 0.0))
