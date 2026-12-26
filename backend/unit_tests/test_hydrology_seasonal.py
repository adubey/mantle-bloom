"""Supplied-array contracts for hydrology_seasonal (#1193)."""

import numpy as np
import pytest
from app.hydroclimate import hydrology_seasonal as hydrology


def test_seasonal_positive_degrees_matches_a_sampled_annual_cycle():
    mean = np.array([-20.0, -12.0, -5.0, 0.0, 3.0, 12.0, 25.0])
    amplitude = np.array([10.0, 15.0, 15.0, 8.0, 0.0, 10.0, 5.0])
    t = np.linspace(0.0, 2.0 * np.pi, 200_001)[:-1]
    sampled = np.mean(np.clip(mean[:, None] + amplitude[:, None] * np.cos(t)[None, :], 0.0, None), axis=1)
    assert hydrology.seasonal_positive_degrees(mean, amplitude) == pytest.approx(sampled, abs=1e-4)



def test_seasonal_positive_degrees_limits():
    # No swing: degrees above freezing of the annual mean itself. A swing that never reaches
    # the threshold: zero. A cycle centred on it: amplitude / pi. Fully above: the mean.
    assert np.array_equal(hydrology.seasonal_positive_degrees(np.array([-3.0, 0.0, 4.0]), np.zeros(3)), [0.0, 0.0, 4.0])
    assert hydrology.seasonal_positive_degrees(np.array([-15.0]), np.array([10.0]))[0] == 0.0
    assert hydrology.seasonal_positive_degrees(np.array([0.0]), np.array([9.0]))[0] == pytest.approx(9.0 / np.pi)
    assert hydrology.seasonal_positive_degrees(np.array([12.0]), np.array([10.0]))[0] == pytest.approx(12.0)
    # Increasing in both the mean and (once the swing reaches the threshold) the amplitude.
    means = np.linspace(-20.0, 5.0, 101)
    assert np.all(np.diff(hydrology.seasonal_positive_degrees(means, np.full_like(means, 12.0))[33:]) > 0.0)
    amps = np.linspace(0.0, 30.0, 101)
    assert np.all(np.diff(hydrology.seasonal_positive_degrees(np.full_like(amps, -6.0), amps)[21:]) > 0.0)



def test_seasonal_lake_ice_helpers_match_analytic_cycle_and_are_continuous():
    means = np.array([-2.0, -1.0, 0.0, 1.0, 2.0])
    amplitude = np.full_like(means, 2.0)
    fraction = hydrology.seasonal_fraction_above(means, amplitude)
    assert fraction == pytest.approx([0.0, 1.0 / 3.0, 0.5, 2.0 / 3.0, 1.0])
    assert hydrology.seasonal_open_mean_c(np.array([-1.0]), np.array([2.0]))[0] == pytest.approx(
        -1.0 + 2.0 * np.sin(np.pi / 3.0) / (np.pi / 3.0)
    )
    assert hydrology.seasonal_freezing_degrees(np.array([-1.0]), np.array([2.0]))[0] == pytest.approx(
        2.0 / 3.0 + np.sqrt(3.0) / np.pi
    )
    # Zero amplitude and threshold-touching limits are defined; the open-season mean tends
    # to the threshold as the ice-free fraction tends to zero.
    assert hydrology.seasonal_fraction_above(np.array([-1.0, 0.0, 1.0]), np.zeros(3)) == pytest.approx(
        [0.0, 0.5, 1.0]
    )
    epsilon = 1e-8
    near = hydrology.seasonal_open_mean_c(np.array([-2.0 - epsilon, -2.0, -2.0 + epsilon]), np.full(3, 2.0))
    assert np.all(np.isfinite(near))
    assert near[1] == pytest.approx(0.0)
    assert near[2] == pytest.approx(0.0, abs=1e-5)


def test_degree_day_helpers_earth_year_vs_per_orbit():
    values = np.array([0.0, 1.5, 12.0])
    assert np.array_equal(hydrology.degree_days_per_earth_year(values), 365.25 * values)
    assert np.array_equal(hydrology.degree_days_per_orbit(values, 1.0), hydrology.degree_days_per_earth_year(values))
    for period in (0.25, 2.5, 10.0):
        np.testing.assert_allclose(
            hydrology.degree_days_per_orbit(values, period) / period,
            hydrology.degree_days_per_earth_year(values),
            rtol=1e-12,
        )
    for bad in (0.0, -2.0, float("nan"), float("inf")):
        with pytest.raises(ValueError, match="year_length_earth_years"):
            hydrology.degree_days_per_orbit(values, bad)
