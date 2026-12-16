"""Precipitation and temperature for the regional mountain-range view (range_model.py).

Moist air enters from one side and is marched downwind. Rising ground wrings water out of it,
and what is rained out is no longer there for the lee side: the rain shadow. Rain on level
ground evaporates back into the air, so flat lowland gets the rainfall asked for.
"""

from __future__ import annotations

import numpy as np
from scipy.ndimage import gaussian_filter, gaussian_filter1d, map_coordinates

# The air carries as much water as falls on level ground over this distance.
BACKGROUND_REACH_M = 900_000.0
# Climb that removes 1 - 1/e of the remaining moisture.
LIFT_SCALE_M = 5000.0
# Descending air warms and dries: rain falls to this share once the ground drops this steeply.
LEE_SUPPRESSION = 0.35
LEE_FULL_SLOPE = 0.01
CONVECTIVE_SHARE = 0.08
LAPSE_K_PER_M = 0.0065
DEGREE_DAY_M = 0.006


def precipitation(
    height: np.ndarray, dx: float, wind_from_deg: float, background_m_per_yr: float,
) -> np.ndarray:
    """Annual precipitation (m/yr) on the square grid `height` (row 0 is the south edge).

    `wind_from_deg` is a compass bearing: 180 is a wind from the south."""
    n = height.shape[0]
    bearing = np.radians(wind_from_deg)
    downwind = np.array([-np.sin(bearing), -np.cos(bearing)])  # (east, north)
    across = np.array([downwind[1], -downwind[0]])
    # A wind-aligned grid large enough to cover the map at any bearing.
    m = int(np.ceil(n * np.sqrt(2))) + 2
    centre = (n - 1) / 2
    s = np.arange(m) - (m - 1) / 2
    east = centre + s[:, None] * downwind[0] + s[None, :] * across[0]
    north = centre + s[:, None] * downwind[1] + s[None, :] * across[1]
    along = map_coordinates(gaussian_filter(height, 5.0), [north, east], order=1, mode="nearest")

    inflow = (1 - CONVECTIVE_SHARE) * background_m_per_yr * BACKGROUND_REACH_M
    flux = np.full(m, inflow)
    rain = np.empty_like(along)
    previous = along[0]
    for row in range(m):
        climb = along[row] - previous
        previous = along[row]
        lifted = flux * -np.expm1(-np.maximum(climb, 0.0) / LIFT_SCALE_M)
        descent = np.clip(-climb / (dx * LEE_FULL_SLOPE), 0.0, 1.0)
        drizzle = flux * dx / BACKGROUND_REACH_M * (1 - (1 - LEE_SUPPRESSION) * descent)
        fallen = np.minimum(lifted + drizzle, flux)
        # Local convection still rains a little on ground the incoming air has left dry.
        rain[row] = fallen / dx + CONVECTIVE_SHARE * background_m_per_yr
        # Only what the climb wrings out is lost to the air downwind (drizzle is recycled), and
        # mixing from the sides slowly restores it.
        flux = flux - np.minimum(lifted, flux) + (inflow - flux) * dx / (3 * BACKGROUND_REACH_M)
        flux = gaussian_filter1d(flux, 1.0, mode="nearest")

    rows, cols = np.mgrid[0:n, 0:n] - centre
    back_row = rows * downwind[1] + cols * downwind[0] + (m - 1) / 2
    back_col = rows * across[1] + cols * across[0] + (m - 1) / 2
    return gaussian_filter(map_coordinates(rain, [back_row, back_col], order=1, mode="nearest"), 3.0)


def sea_level_temperature(latitude_deg: float) -> float:
    """Annual-mean sea-level temperature (deg C)."""
    return 27.0 - 45.0 * np.sin(np.radians(latitude_deg)) ** 2


def _seasonal_snow_melt_table(latitude_deg: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(table_t, snow_fraction, melt_m_per_yr) over a sinusoidal year at `latitude_deg`."""
    table_t = np.linspace(-60.0, 45.0, 421)
    amplitude = 3.0 + 0.2 * abs(latitude_deg)
    months = table_t[:, None] + amplitude * np.cos(2 * np.pi * (np.arange(12) + 0.5) / 12)[None, :]
    snow_fraction = np.clip((2.0 - months) / 2.0, 0.0, 1.0).mean(axis=1)
    melt = DEGREE_DAY_M * (365.0 / 12) * np.maximum(months, 0.0).sum(axis=1)
    return table_t, snow_fraction, melt


def snow_and_melt(
    height: np.ndarray, precip: np.ndarray, latitude_deg: float, temperature_offset_c: float,
) -> tuple[np.ndarray, np.ndarray]:
    """(snowfall, melt potential), both metres of water per year, from a sinusoidal year."""
    table_t, snow_fraction, melt = _seasonal_snow_melt_table(latitude_deg)
    mean_t = sea_level_temperature(latitude_deg) + temperature_offset_c - LAPSE_K_PER_M * height
    return precip * np.interp(mean_t, table_t, snow_fraction), np.interp(mean_t, table_t, melt)


def snowline_elevation_m(
    precip_m_per_yr: np.ndarray | float, latitude_deg: float, temperature_offset_c: float,
) -> np.ndarray:
    """Elevation (m) where annual snowfall equals melt potential (`inf` where precip <= 0)."""
    table_t, snow_fraction, melt = _seasonal_snow_melt_table(latitude_deg)
    valid = snow_fraction > 0.0
    ratio = melt[valid] / snow_fraction[valid]
    precip = np.asarray(precip_m_per_yr, dtype=np.float64)
    t_ela = np.interp(np.maximum(precip, 0.0), ratio, table_t[valid])
    z_ela = (sea_level_temperature(latitude_deg) + temperature_offset_c - t_ela) / LAPSE_K_PER_M
    return np.where(precip > 0.0, z_ela, np.inf)
