"""Heating index and insolation flux (#522), without a world (#1184)."""

import numpy as np
import pytest
from app.hydroclimate import insolation


def test_insolation_peaks_at_equator_and_falls_toward_poles():
    lat_deg = np.array([-90.0, -45.0, 0.0, 45.0, 90.0])
    heating = insolation.compute_heating_index(lat_deg, axial_tilt_deg=0.0)
    assert heating[2] == heating.max()
    assert heating[0] < heating[2] and heating[4] < heating[2]
    # Symmetric with no tilt.
    assert np.isclose(heating[0], heating[4])
    assert np.isclose(heating[1], heating[3])


def test_axial_tilt_flattens_the_insolation_curve():
    lat_deg = np.linspace(-90, 90, 37)
    flat = insolation.compute_heating_index(lat_deg, axial_tilt_deg=0.0)
    tilted = insolation.compute_heating_index(lat_deg, axial_tilt_deg=23.5)
    # Tilt brings the poles' annual-mean insolation up (they catch some direct sun over the
    # sweep) without changing the equator much.
    pole_idx = 0
    equator_idx = len(lat_deg) // 2
    assert tilted[pole_idx] > flat[pole_idx]
    assert abs(tilted[equator_idx] - flat[equator_idx]) < abs(tilted[pole_idx] - flat[pole_idx])


def test_insolation_is_in_watts_per_square_metre():
    # Issue #522: daily-mean top-of-atmosphere flux. With no tilt it's S0/pi * cos(lat); at
    # Earth's tilt the annual mean is ~415 W/m² at the equator and ~172 at the poles.
    lat_deg = np.array([0.0, 60.0, 90.0])
    flat = insolation.compute_insolation_w_m2(lat_deg, axial_tilt_deg=0.0)
    np.testing.assert_allclose(flat, insolation.SOLAR_CONSTANT_W_M2 / np.pi * np.cos(np.radians(lat_deg)), atol=1e-9)
    earth = insolation.compute_insolation_w_m2(lat_deg, axial_tilt_deg=23.5)
    np.testing.assert_allclose(earth, [415.4, 236.4, 172.5], atol=0.5)
    brighter = insolation.compute_insolation_w_m2(lat_deg, axial_tilt_deg=23.5, solar_multiplier=1.1)
    np.testing.assert_allclose(brighter, 1.1 * earth)
    # Any shape of latitude array, including a scalar.
    assert insolation.compute_insolation_w_m2(np.full((2, 3), 60.0), 23.5).shape == (2, 3)
    assert float(insolation.compute_insolation_w_m2(0.0, 23.5)) == pytest.approx(earth[0])


def test_compute_insolation_kernel_refactor_is_bit_identical():
    lats = np.linspace(-90.0, 90.0, 721)
    for tilt in (0.0, 23.5, 40.0):
        got = insolation.compute_insolation_w_m2(lats, tilt, 1.0)
        lat_r = np.radians(lats)[..., None]
        solar_lon = np.linspace(0.0, 2.0 * np.pi, insolation.ANNUAL_INSOLATION_SAMPLES, endpoint=False)
        dec = np.arcsin(np.sin(np.radians(tilt)) * np.sin(solar_lon))
        h0 = np.arccos(np.clip(-np.tan(lat_r) * np.tan(dec), -1.0, 1.0))
        daily = h0 * np.sin(lat_r) * np.sin(dec) + np.cos(lat_r) * np.cos(dec) * np.sin(h0)
        ref = np.clip(daily.mean(axis=-1), 0.0, None) * (insolation.SOLAR_CONSTANT_W_M2 / np.pi)
        np.testing.assert_array_equal(got, ref)


def test_kappa_fit_and_tilt_cycle_table_properties():
    from app.hydroclimate import biomes

    lats = np.arange(-89.5, 90.0, 1.0)
    lat_r = np.radians(lats)[:, None]
    solar_lon = np.linspace(0.0, 2.0 * np.pi, 360, endpoint=False)
    dec = np.arcsin(np.sin(np.radians(23.5)) * np.sin(solar_lon))[None, :]
    daily = np.clip(insolation._daily_insolation_kernel(lat_r, dec), 0.0, None)
    q = daily * (insolation.SOLAR_CONSTANT_W_M2 / np.pi)
    h1 = 2.0 * np.mean(q * np.sin(solar_lon)[None, :], axis=1)
    a_obl = biomes.seasonal_temp_amplitude(lats, np.zeros_like(lats), 23.5)
    w = np.cos(np.radians(lats))
    kappa = float(np.sum(w * a_obl * np.abs(h1)) / np.sum(w * h1 * h1))
    assert kappa == pytest.approx(biomes._SEASON_ECCENTRIC_KAPPA_C_PER_W_M2, rel=1e-9)

    q_bar, h1_t, corr = insolation.annual_insolation_harmonic_w_m2(np.array([-45.0, 0.0, 45.0]), 23.5)
    assert corr[1] == 0.0
    assert h1_t[1] == 0.0
    assert corr[0] == pytest.approx(-corr[2], abs=1e-12)
    assert q_bar[0] == pytest.approx(q_bar[2], abs=1e-12)


@pytest.mark.parametrize("ecc", [0.0167, 0.2])
def test_eccentric_harmonic_matches_exact_kepler_orbit_bounds(ecc):
    # Compare the model's direct 2e*Q_bar harmonic against exact Keplerian time-sampling
    # across low, mid, high, and polar latitudes: omitted timing term is ~e*H2, plus O(e^2).
    n = 720
    mean_anom = np.linspace(0.0, 2.0 * np.pi, n, endpoint=False)
    ecc_anom = mean_anom.copy()
    for _ in range(8):
        ecc_anom -= (ecc_anom - ecc * np.sin(ecc_anom) - mean_anom) / (1.0 - ecc * np.cos(ecc_anom))
    nu = 2.0 * np.arctan2(np.sqrt(1.0 + ecc) * np.sin(ecc_anom / 2.0), np.sqrt(1.0 - ecc) * np.cos(ecc_anom / 2.0))
    varpi = np.radians(90.0)
    solar_lon = nu + varpi
    dist = 1.0 - ecc * np.cos(ecc_anom)
    flux_scale = 1.0 / (dist * dist)
    lats = np.array([0.0, 40.0, 60.0, 89.5])
    lat_r = np.radians(lats)[:, None]
    dec = np.arcsin(np.sin(np.radians(23.5)) * np.sin(solar_lon))[None, :]
    q_kepler = np.clip(insolation._daily_insolation_kernel(lat_r, dec), 0.0, None) * (
        insolation.SOLAR_CONSTANT_W_M2 / np.pi
    ) * flux_scale[None, :]
    # Circular second harmonic H2 for the omitted Kepler timing term bound H2 / (2 * Q_bar).
    dec_circ = np.arcsin(np.sin(np.radians(23.5)) * np.sin(mean_anom))[None, :]
    q_circ = np.clip(insolation._daily_insolation_kernel(lat_r, dec_circ), 0.0, None) * (
        insolation.SOLAR_CONSTANT_W_M2 / np.pi
    )
    h2_abs = np.abs(2.0 * np.mean(q_circ * np.cos(2.0 * mean_anom)[None, :], axis=1))
    q_bar, h1, _corr = insolation.annual_insolation_harmonic_w_m2(lats, 23.5)
    kepler_h1 = 2.0 * np.mean(q_kepler * np.sin(mean_anom + varpi)[None, :], axis=1)
    model_h1 = h1 + 2.0 * ecc * q_bar
    ecc_part = 2.0 * ecc * q_bar
    rel_err = np.abs(kepler_h1 - model_h1) / ecc_part
    timing_bound = h2_abs / (2.0 * q_bar)
    # Per-latitude bound: omitted timing term H2/(2*Q_bar) plus modest O(e) second-order margin.
    allowed = timing_bound + (0.04 if ecc < 0.05 else 0.12)
    assert np.all(rel_err < allowed), f"ecc={ecc} rel_err={rel_err} allowed={allowed}"
