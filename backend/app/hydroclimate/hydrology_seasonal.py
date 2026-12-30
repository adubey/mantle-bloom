"""Closed-form seasonal temperature integrals over supplied arrays (#1193).

Unit convention (RFC 0025 §8, #1290): `seasonal_positive_degrees` and
`seasonal_freezing_degrees` are cycle-averaged temperatures (degrees C). Use
`degree_days_per_earth_year` for steady rates on the Earth-year clock (glacier melt rates,
lake-ice growth/melt rates), and `degree_days_per_orbit` for single-orbit integrals (sea-ice
Stefan growth vs orbit loss).
"""

from __future__ import annotations

import math

import numpy as np

from .. import planet

# Glaciers use flat per-Myr rates (linear in dt_myr), not an exponential-decay formula like
# the lake evaporation rate above -- so they don't blow up the same way at mantle-bloom's
# larger typical step size -- a bigger step just melts/grows proportionally more, same
# character as every other elevation delta in this codebase (boundary.py's uplift/trench
# rates are also flat per-Myr rates applied directly).
#
# A step spans far more than a year, so seasons aren't stepped through, but their effect on
# melt is imputed. Each node's annual cycle is taken as a sinusoid of its annual-mean
# temperature with a half-amplitude synthesized from latitude, continentality, relief and
# axial tilt (`biomes.seasonal_temp_amplitude`, passed in by erosion.py), and surface melt
# scales with that cycle's mean positive degrees above GLACIER_MELT_THRESHOLD_C
# (`seasonal_positive_degrees`) -- a positive-degree-day melt model. A valley whose annual
# mean is -8C but whose summer peaks at +7C melts every summer; a maritime cell at the same
# -8C with a 4C swing never thaws. With zero amplitude (a tilt-0 world, or a caller that
# passes none) this reduces to melt above an annual mean of 0C.
#
# Melt still competes with accumulation every step, so the ice margin settles where a
# summer's positive degrees just balance that node's snowfall -- for typical precipitation,
# where the warmest-month mean is a degree or two above freezing (about an annual mean of
# -12.5C under a 15C half-amplitude), close to where real glacier equilibrium lines sit.
#
# FREEZE_POINT_C is the real phase-change point: precipitation on a node whose annual mean is
# below it falls as snow rather than rain (see compute_hydrology). It doesn't freeze liquid
# water: rivers and lakes stay liquid at any temperature (RFC 0014 D2(b), #539). Snow on a node
# between the two thresholds (annual mean below 0C, summer above it) still melts back every
# step, so it doesn't build a permanent glacier.
FREEZE_POINT_C = 0.0


GLACIER_MELT_THRESHOLD_C = 0.0


def seasonal_positive_degrees(mean_c: np.ndarray, amplitude_c: np.ndarray, threshold_c: float = GLACIER_MELT_THRESHOLD_C) -> np.ndarray:
    """Year-averaged degrees above `threshold_c` of a sinusoidal annual cycle with annual mean
    `mean_c` and half-amplitude `amplitude_c`: mean of max(mean + amplitude * cos(t) -
    threshold, 0) over t. Closed form, with d = mean - threshold and phi = arccos(-d /
    amplitude) the half-width of the above-threshold part of the cycle:
    (d * phi + sqrt(amplitude^2 - d^2)) / pi when |d| < amplitude, d when the whole year is
    above, 0 when it's all below. Zero amplitude reduces to max(d, 0). Smooth and increasing
    in both `mean_c` and `amplitude_c` (for d < amplitude)."""
    d = np.asarray(mean_c, dtype=float) - threshold_c
    amp = np.clip(np.asarray(amplitude_c, dtype=float), 0.0, None)
    d, amp = np.broadcast_arrays(d, amp)
    out = np.clip(d, 0.0, None)
    partial = np.abs(d) < amp
    if np.any(partial):
        dp, ap = d[partial], amp[partial]
        out[partial] = (dp * np.arccos(-dp / ap) + np.sqrt(ap * ap - dp * dp)) / np.pi
    return out


def seasonal_fraction_above(mean_c: np.ndarray, amplitude_c: np.ndarray, threshold_c: float = FREEZE_POINT_C) -> np.ndarray:
    """Fraction of a sinusoidal year spent above `threshold_c` (issue #608).

    The above-threshold interval is `2 * phi`, where `phi = arccos(-d / amplitude)` and
    `d = mean - threshold`. With no seasonal swing, the whole year is above only when the
    mean is strictly above the threshold. At exactly the threshold with zero amplitude, use
    the 0.5 limit as amplitude approaches zero from above.
    """
    d = np.asarray(mean_c, dtype=float) - threshold_c
    amp = np.clip(np.asarray(amplitude_c, dtype=float), 0.0, None)
    d, amp = np.broadcast_arrays(d, amp)
    fraction = np.where(d > 0.0, 1.0, np.where((d == 0.0) & (amp == 0.0), 0.5, 0.0))
    partial = (amp > 0.0) & (np.abs(d) < amp)
    if np.any(partial):
        fraction[partial] = np.arccos(np.clip(-d[partial] / amp[partial], -1.0, 1.0)) / np.pi
    return np.clip(fraction, 0.0, 1.0)


def seasonal_open_mean_c(mean_c: np.ndarray, amplitude_c: np.ndarray, threshold_c: float = FREEZE_POINT_C) -> np.ndarray:
    """Mean temperature during the above-threshold part of a sinusoidal year (#608)."""
    mean = np.asarray(mean_c, dtype=float)
    amp = np.clip(np.asarray(amplitude_c, dtype=float), 0.0, None)
    mean, amp = np.broadcast_arrays(mean, amp)
    d = mean - threshold_c
    open_mean = np.full(d.shape, threshold_c, dtype=float)
    always_open = d >= amp
    open_mean[always_open] = mean[always_open]
    partial = (amp > 0.0) & (d > -amp) & (d < amp)
    if np.any(partial):
        phi = np.arccos(np.clip(-d[partial] / amp[partial], -1.0, 1.0))
        open_mean[partial] = mean[partial] + amp[partial] * np.sin(phi) / phi
    return open_mean


def seasonal_freezing_degrees(mean_c: np.ndarray, amplitude_c: np.ndarray, threshold_c: float = FREEZE_POINT_C) -> np.ndarray:
    """Year-averaged degrees below `threshold_c` in a sinusoidal cycle (#608)."""
    return seasonal_positive_degrees(threshold_c - np.asarray(mean_c, dtype=float), amplitude_c, 0.0)


def degree_days_per_earth_year(cycle_mean_deg_c: np.ndarray) -> np.ndarray:
    """Scale cycle-averaged degrees to degree-days per Earth year (365.25 days, #1290)."""
    return planet.EARTH_YEAR_DAYS * cycle_mean_deg_c


def degree_days_per_orbit(
    cycle_mean_deg_c: np.ndarray, year_length_earth_years: float = 1.0
) -> np.ndarray:
    """Scale cycle-averaged degrees to degree-days per planetary orbit (365.25 * P days, #1290)."""
    period = float(year_length_earth_years)
    if not math.isfinite(period) or period <= 0.0:
        raise ValueError(
            f"year_length_earth_years must be finite and positive, got {year_length_earth_years!r}"
        )
    if period == 1.0:
        return degree_days_per_earth_year(cycle_mean_deg_c)
    return (planet.EARTH_YEAR_DAYS * period) * cycle_mean_deg_c
