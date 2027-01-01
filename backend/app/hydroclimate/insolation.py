"""Annual-mean insolation and the baseline temperature it drives.

A leaf module so wind and other kernels can compute the climate's heating index without
importing `climate` and, through it, the world-stepping import cycle (#1184). `climate`
re-exports every name here.
"""

from __future__ import annotations

from functools import lru_cache

import numpy as np

# Temperature is driven by a normalised heating index, not by W/m² (#522). The index is the
# annual mean of the noon zenith-angle cosine -- not a physical flux -- and the land/ocean
# temperature mappings below are calibrated against it. It stays the driver because a W/m²
# mapping calibrated at Earth's tilt misbehaves at other tilts: real annual insolation alone
# can't produce Earth's polar cold, which comes from ice albedo and longwave loss, so any
# T(W/m²) lookup either loses the poles at tilt 23.5 or swings them by many degrees per degree
# of tilt (#522's review). `compute_insolation_w_m2` is the physical flux, a readable field
# (`ClimateFields.insolation_w_m2`) for an energy-balance model to drive temperature from.
#
# Full sunlight. An earlier value of 0.85 dimmed the sun to pull the *displayed median*
# temperature toward a target (and humidity/precipitation down with it, since the evaporation
# ceiling is ocean-temperature-driven -- see compute_humidity). That coupled two things that
# shouldn't be coupled: it also crushed the equator-to-pole *land* temperature profile down to
# a near-glacial one (equatorial land ~18C, mid-latitude land already below freezing). The
# insolation->temperature mapping (LAND_TEMP_MIN_C/RANGE, WATER_TEMP_MIN_C/RANGE) is now
# calibrated directly against a realistic latitudinal profile instead, at full sun, and any
# residual over-wetness is a knob on the precipitation side (PRECIP_HUMIDITY_COEFFICIENT_MM).
# `solar_multiplier` (World.solar_multiplier, default 1.0 -- the UI's "Controls" window, see
# main.py's /world/controls) still scales this live.
from .._generated_constants import (
    AXIAL_TILT_DECLINATION_SAMPLES as AXIAL_TILT_DECLINATION_SAMPLES,
    INSOLATION_FLOOR as INSOLATION_FLOOR,
    LAND_TEMP_MIN_C as LAND_TEMP_MIN_C,
    LAND_TEMP_RANGE_C as LAND_TEMP_RANGE_C,
    SUNLIGHT as SUNLIGHT,
    WATER_TEMP_MIN_C as WATER_TEMP_MIN_C,
    WATER_TEMP_RANGE_C as WATER_TEMP_RANGE_C,
)
# Earth's total solar irradiance (Kopp & Lean 2011), W/m², scaled by `solar_multiplier`.
SOLAR_CONSTANT_W_M2 = 1361.0
# Solar-longitude samples over one (circular) orbit for the annual-mean flux. 48 is within
# 0.2 W/m² of a 360-sample mean at every latitude for Earth's tilt.
ANNUAL_INSOLATION_SAMPLES = 48
# High-resolution 1-D lookup table for orbital seasonal harmonics (#1290): avoids H×W×48
# temporaries when classifying biomes on large grids.
TILT_CYCLE_LAT_STEP_DEG = 0.25
TILT_CYCLE_SOLAR_SAMPLES = 360


def _daily_insolation_kernel(
    lat_r: np.ndarray, declination: np.ndarray,
) -> np.ndarray:
    """Unscaled daily-mean cos(zenith) integral (multiply by S/pi for W/m²)."""
    sunset_hour_angle = np.arccos(np.clip(-np.tan(lat_r) * np.tan(declination), -1.0, 1.0))
    return (
        sunset_hour_angle * np.sin(lat_r) * np.sin(declination)
        + np.cos(lat_r) * np.cos(declination) * np.sin(sunset_hour_angle)
    )


def compute_insolation_w_m2(lat_deg: np.ndarray, axial_tilt_deg: float, solar_multiplier: float = 1.0) -> np.ndarray:
    """Annual-mean top-of-atmosphere insolation in W/m², the shape of `lat_deg`: the
    daily-mean flux `S/pi * (h0 sin(lat) sin(dec) + cos(lat) cos(dec) sin(h0))`, with `h0` the
    sunset hour angle (polar day and night handled by clipping `cos h0`), averaged over a
    circular orbit's declinations `asin(sin(tilt) sin(solar longitude))`. With no tilt this is
    `S/pi * cos(lat)`: ~433 W/m² at the equator and 0 at the poles; at Earth's tilt it runs
    ~415 at the equator down to ~172 at the poles. Diagnostic only -- temperature reads
    `compute_heating_index` (see SUNLIGHT's comment)."""
    lat_r = np.radians(np.asarray(lat_deg, dtype=float))[..., None]
    solar_longitude = np.linspace(0.0, 2.0 * np.pi, ANNUAL_INSOLATION_SAMPLES, endpoint=False)
    declination = np.arcsin(np.sin(np.radians(axial_tilt_deg)) * np.sin(solar_longitude))
    daily = _daily_insolation_kernel(lat_r, declination)
    return np.clip(daily.mean(axis=-1), 0.0, None) * (SOLAR_CONSTANT_W_M2 * solar_multiplier / np.pi)


@lru_cache(maxsize=64)
def tilt_cycle_table(axial_tilt_deg: float) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Cached 1-D table of (lat_deg, q_bar_w_m2, h1_w_m2, corr) on a 0.25° grid (#1290).

    `h1` is the signed annual harmonic `2 * mean(q * sin L)`; `corr = h1 / (sqrt(2) * std(q))`
    is the odd, continuous correlation between the tilt-driven insolation cycle and `sin L`
    (0 at the equator and at zero tilt).
    """
    tilt_key = float(axial_tilt_deg)
    n_lats = int(round(180.0 / TILT_CYCLE_LAT_STEP_DEG)) + 1
    lats = np.linspace(-90.0, 90.0, n_lats)
    lat_r = np.radians(lats)[:, None]
    solar_lon = np.linspace(0.0, 2.0 * np.pi, TILT_CYCLE_SOLAR_SAMPLES, endpoint=False)
    sin_l = np.sin(solar_lon)[None, :]
    declination = np.arcsin(np.sin(np.radians(tilt_key)) * np.sin(solar_lon))[None, :]
    daily = np.clip(_daily_insolation_kernel(lat_r, declination), 0.0, None)
    q = daily * (SOLAR_CONSTANT_W_M2 / np.pi)
    q_bar = q.mean(axis=1)
    h1 = 2.0 * np.mean(q * sin_l, axis=1)
    sigma_q = np.std(q, axis=1)
    corr = np.zeros_like(q_bar)
    varying = sigma_q > 1e-12
    if np.any(varying):
        corr[varying] = np.clip(h1[varying] / (np.sqrt(2.0) * sigma_q[varying]), -1.0, 1.0)
    # Enforce exact oddness of h1/corr at the equator against floating-point noise.
    mid = n_lats // 2
    h1[mid] = 0.0
    corr[mid] = 0.0
    for arr in (lats, q_bar, h1, corr):
        arr.flags.writeable = False
    return lats, q_bar, h1, corr


def _interp_by_latitude(lat_arr: np.ndarray, lats_tbl: np.ndarray, values: np.ndarray) -> np.ndarray:
    """Interpolate a 1-D latitude table, collapsing constant-latitude 2-D grids to a zero-copy view."""
    if lat_arr.ndim == 2 and lat_arr.shape[1] > 1 and np.all(lat_arr == lat_arr[:, :1]):
        return np.broadcast_to(np.interp(lat_arr[:, :1], lats_tbl, values), lat_arr.shape)
    return np.interp(lat_arr, lats_tbl, values)


def annual_insolation_harmonic_w_m2(
    lat_deg: np.ndarray, axial_tilt_deg: float
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Interpolated (q_bar_w_m2, h1_w_m2, corr) from `tilt_cycle_table`, matching `lat_deg` shape."""
    lats_tbl, qbar_tbl, h1_tbl, corr_tbl = tilt_cycle_table(round(float(axial_tilt_deg), 6))
    lat_arr = np.asarray(lat_deg, dtype=float)
    q_bar = _interp_by_latitude(lat_arr, lats_tbl, qbar_tbl)
    h1 = _interp_by_latitude(lat_arr, lats_tbl, h1_tbl)
    corr = _interp_by_latitude(lat_arr, lats_tbl, corr_tbl)
    return q_bar, h1, corr


def orbital_amplitude_inputs(
    lat_deg: np.ndarray, axial_tilt_deg: float
) -> tuple[np.ndarray, np.ndarray]:
    """Interpolated (q_bar_w_m2, corr) without allocating the unused H1 harmonic array (#1290)."""
    lats_tbl, qbar_tbl, _h1_tbl, corr_tbl = tilt_cycle_table(round(float(axial_tilt_deg), 6))
    lat_arr = np.asarray(lat_deg, dtype=float)
    return _interp_by_latitude(lat_arr, lats_tbl, qbar_tbl), _interp_by_latitude(lat_arr, lats_tbl, corr_tbl)


def compute_heating_index(lat_deg: np.ndarray, axial_tilt_deg: float, solar_multiplier: float = 1.0) -> np.ndarray:
    """Annual-mean heating index (normalised, ~1 at the equator), (H,) broadcastable -- the
    temperature driver (see SUNLIGHT's comment; the physical flux is
    `compute_insolation_w_m2`). Flat zenith-angle cosine law with no tilt; with tilt, the mean of that same law (clipped at 0, sun below horizon) over
    `AXIAL_TILT_DECLINATION_SAMPLES` declinations swept between -tilt and +tilt -- the
    sub-solar latitude's annual sweep, not an actual season cycle (this model has no
    calendar; one step spans thousands to millions of years)."""
    sunlight = SUNLIGHT * solar_multiplier
    lat_r = np.radians(lat_deg)
    if axial_tilt_deg <= 1e-6:
        return np.clip(np.cos(lat_r), INSOLATION_FLOOR, 1.0) * sunlight
    declinations = np.radians(np.linspace(-axial_tilt_deg, axial_tilt_deg, AXIAL_TILT_DECLINATION_SAMPLES))
    cos_zenith = np.cos(lat_r[:, None] - declinations[None, :])
    return np.clip(np.clip(cos_zenith, 0.0, None).mean(axis=1), INSOLATION_FLOOR, 1.0) * sunlight


# insolation -> temperature. Calibrated at full sun (SUNLIGHT = 1.0) against a realistic
# annual-mean latitudinal profile: with axial tilt 23.5 the tilt-averaged insolation runs
# ~0.97 at the equator down to ~0.11 at the poles, so `MIN + RANGE * insol` gives land
# ~34C / ~18C / ~6C / ~-24C at lat 0 / 45 / 60 / 90 (before lapse cooling and air diffusion)
# and ocean ~27C / ~19C / ~1C over the same span (narrower range + a freezing floor for
# water's far greater thermal inertia). The wider land range was set by the retune that
# activated the HEALPix ocean solver (analysis/exploration-climate-retune/README.md).
