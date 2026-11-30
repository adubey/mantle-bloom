"""Rust RFC 0022 seasonal-wind diagnostic contract (G1)."""

import numpy as np

from app.hydroclimate import _climate_rust


def _run_wind(height=36, width=72, declination=0.0, seasonal_amplitude=12.0):
    lat = 90.0 - (np.arange(height) + 0.5) * 180.0 / height
    lon = -180.0 + (np.arange(width) + 0.5) * 360.0 / width
    lat_grid = np.broadcast_to(lat[:, None], (height, width))
    ocean = np.ones((height, width), dtype=bool)
    # A wide idealized continent gives the seasonal thermal pressure anomaly a clean test.
    ocean[:, (np.abs(lon) < 55.0)] = False
    temp = 24.0 - 0.55 * np.abs(lat_grid)
    temp += np.where(
        ocean, 0.0,
        seasonal_amplitude * np.sin(np.radians(lat_grid)) * np.sin(declination),
    )
    elevation = np.zeros((height, width), dtype=np.float64)
    winds = _climate_rust.compute_seasonal_winds(
        lat, elevation, temp.astype(np.float64), ocean, declination,
    )
    return (*winds, ocean)


def test_seasonal_wind_has_directed_trade_and_westerly_belts():
    u, v, u_eff, pressure, residual, ocean = _run_wind()
    height = u.shape[0]
    lat = 90.0 - (np.arange(height) + 0.5) * 180.0 / height
    assert np.mean(u[(lat > 12) & (lat < 27)]) < 0.0
    assert np.mean(u[(lat > 35) & (lat < 55)]) > 0.0
    assert np.all(np.isfinite(v))
    assert np.all(np.isfinite(pressure))
    assert residual < 1e-12
    median_ocean_speed = np.median(u_eff[ocean])
    assert 4.0 <= median_ocean_speed <= 12.0
    midlatitude = (lat > 35.0) & (lat < 55.0)
    speed = np.hypot(u[midlatitude], v[midlatitude])
    assert np.median(speed[:, ~ocean[0]]) < np.median(speed[:, ocean[0]])


def test_seasonal_wind_shifts_itcz_and_preserves_equatorial_continuity():
    winter, summer = _run_wind(declination=-0.25), _run_wind(declination=0.25)
    for field in (winter[0], winter[1], summer[0], summer[1]):
        assert np.all(np.isfinite(field))
    # The seasonal pressure trough follows the declination into opposite hemispheres.
    height = winter[3].shape[0]
    lat = 90.0 - (np.arange(height) + 0.5) * 180.0 / height
    tropics = np.abs(lat) < 25.0
    winter_min = lat[tropics][np.argmin(np.mean(winter[3][tropics], axis=1))]
    summer_min = lat[tropics][np.argmin(np.mean(summer[3][tropics], axis=1))]
    assert winter_min < 0.0 < summer_min

    equatorial = _run_wind(declination=0.0)
    nh_row, sh_row = int(np.argmin(np.abs(lat - 2.5))), int(np.argmin(np.abs(lat + 2.5)))
    assert np.mean(equatorial[1][nh_row]) < 0.0
    assert np.mean(equatorial[1][sh_row]) > 0.0
    assert abs(np.mean(equatorial[1][nh_row]) + np.mean(equatorial[1][sh_row])) < 1.0


def test_seasonal_wind_reverses_the_thermal_monsoon():
    winter = _run_wind(declination=-0.4, seasonal_amplitude=60.0)
    summer = _run_wind(declination=0.4, seasonal_amplitude=60.0)
    # The western coast of the synthetic continent is near lon=-55°. A warm NH summer
    # thermal low draws eastward onshore flow; the cold winter high reverses it.
    coast_col = 25
    lat = 90.0 - (np.arange(winter[0].shape[0]) + 0.5) * 180.0 / winter[0].shape[0]
    band = (lat > 20.0) & (lat < 40.0)
    assert np.mean(summer[0][band, coast_col]) > 0.0
    assert np.mean(winter[0][band, coast_col]) < 0.0


def test_high_ridge_froude_blocking_slows_wind_across_barrier():
    height, width = 36, 72
    lat = 90.0 - (np.arange(height) + 0.5) * 180.0 / height
    ocean = np.ones((height, width), dtype=bool)
    temp = np.broadcast_to(24.0 - 0.5 * np.abs(lat[:, None]), (height, width)).copy()
    flat = np.zeros((height, width), dtype=np.float64)
    low_ridge = flat.copy()
    low_ridge[:, 41:44] = (100.0, 100.0, 100.0)
    ridge = flat.copy()
    ridge[:, 41:44] = (500.0, 1500.0, 3000.0)
    ridge[:, 44:] = 3000.0
    flat_wind = _climate_rust.compute_seasonal_winds(lat, flat, temp, ocean, 0.0)[0:2]
    low_ridge_wind = _climate_rust.compute_seasonal_winds(lat, low_ridge, temp, ocean, 0.0)[0:2]
    ridge_wind = _climate_rust.compute_seasonal_winds(lat, ridge, temp, ocean, 0.0)[0:2]
    row = int(np.argmin(np.abs(lat - 40.0)))
    assert np.hypot(ridge_wind[0][row, 43], ridge_wind[1][row, 43]) < np.hypot(
        flat_wind[0][row, 43], flat_wind[1][row, 43],
    )
    assert np.isclose(low_ridge_wind[0][row, 43], flat_wind[0][row, 43])
    assert np.isclose(low_ridge_wind[1][row, 43], flat_wind[1][row, 43])


def test_meridional_pressure_gradient_uses_two_cell_distance():
    height, width = 90, 180
    lat = 90.0 - (np.arange(height) + 0.5) * 180.0 / height
    field = np.zeros((height, width))
    ocean = np.ones_like(field, dtype=bool)
    u, v, _, pressure, _ = _climate_rust.compute_seasonal_winds(lat, field, field, ocean, 0.0)
    row, col = 30, 20
    dy = 2 * 6_371_000.0 * np.pi / height
    dpdy = (pressure[row - 1, col] - pressure[row + 1, col]) / dy
    speed = np.hypot(u[row, col], v[row, col])
    cd = (0.4 / np.log(10.0 / 0.0002)) ** 2
    drag = 2e-5 + cd * speed / 1000.0
    f = 2 * 7.2921e-5 * np.sin(np.radians(lat[row]))
    assert np.isclose(f * u[row, col] + drag * v[row, col], -dpdy / 1.2, rtol=1e-10)


def test_equatorial_pressure_gradient_is_smooth_in_both_solstices():
    for declination in (-0.4, 0.4):
        jumps = []
        for height in (90, 180, 360):
            lat = 90.0 - (np.arange(height) + 0.5) * 180.0 / height
            field = np.zeros((height, 2 * height))
            p = _climate_rust.compute_seasonal_winds(lat, field, field, np.ones_like(field, dtype=bool), declination)[3]
            mid = height // 2
            jumps.append(abs((p[mid - 2, 0] - p[mid - 1, 0]) - (p[mid, 0] - p[mid + 1, 0])) / (180 / height))
        assert jumps[2] < jumps[0] * 0.4


def test_ridge_blocking_is_invariant_to_uniform_plateau_height():
    height, width = 36, 72
    lat = 90.0 - (np.arange(height) + 0.5) * 180.0 / height
    ocean = np.ones((height, width), dtype=bool)
    temp = np.zeros((height, width))
    terrain = np.zeros_like(temp)
    terrain[:, 41:44] = (500.0, 1500.0, 3000.0)
    terrain[:, 44:] = 3000.0
    low = _climate_rust.compute_seasonal_winds(lat, terrain, temp, ocean, 0.0)
    high = _climate_rust.compute_seasonal_winds(lat, terrain + 3000.0, temp, ocean, 0.0)
    np.testing.assert_allclose(low[0], high[0], atol=1e-12)
    np.testing.assert_allclose(low[1], high[1], atol=1e-12)

