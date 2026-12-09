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
