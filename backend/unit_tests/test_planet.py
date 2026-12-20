"""RFC 0025 planet parameter helpers: constants, bounds, and pure physics proxies."""

import math
import pickle

import pytest

from app import persistence, planet
from app.world import World


def _world(**overrides) -> World:
    world = World(seed=1)
    for name, value in overrides.items():
        setattr(world, name, value)
    return world


def test_earth_defaults_are_exact_and_short_circuited():
    world = _world()
    assert planet.radius_km(world) == planet.EARTH_RADIUS_KM
    assert planet.radius_m(world) == planet.EARTH_RADIUS_M
    assert planet.gravity_m_s2(world) == planet.EARTH_GRAVITY_M_S2
    assert planet.radiative_factor(world) == 1.0
    assert planet.radiative_temperature_c(world, 12.5) == 12.5
    assert planet.pressure_factor(world) == 1.0
    assert planet.year_seasonal_factor(world, "land") == 1.0
    assert planet.year_seasonal_factor(world, "ocean") == 1.0
    assert planet.tidal_index(world) == 1.0
    assert planet.tidal_erosion_factor(1.0) == 1.0
    assert planet.effective_axial_tilt_deg(world) == world.axial_tilt_deg
    assert planet.angular_velocity_rad_s(world, "wind") == 7.2921e-5
    assert planet.angular_velocity_rad_s(world, "fluid") == 7.292e-5


def test_angular_velocity_uses_sidereal_day_and_rejects_unknown_solver():
    world = _world(day_length_hours=48.0)
    expected = 2.0 * math.pi / (48.0 * 3600.0)
    assert planet.angular_velocity_rad_s(world, "wind") == pytest.approx(expected)
    assert planet.angular_velocity_rad_s(world, "fluid") == pytest.approx(expected)
    with pytest.raises(ValueError):
        planet.angular_velocity_rad_s(world, "unknown")


def test_radiative_factor_is_bounded_fourth_root_product():
    world = _world(solar_multiplier=2.0)
    assert planet.radiative_factor(world) == pytest.approx(2.0**0.25)
    assert planet.radiative_factor(world, spectral_gain=0.5) == pytest.approx((1.0) ** 0.25)
    tau_world = _world(greenhouse_optical_depth=1.24)
    expected = ((1.0 + 1.24) / (1.0 + 0.62)) ** 0.25
    assert planet.radiative_factor(tau_world) == pytest.approx(expected)
    cold = _world(solar_multiplier=0.25, greenhouse_optical_depth=0.0)
    assert planet.radiative_factor(cold) == pytest.approx(0.25**0.25 * (1.0 / 1.62) ** 0.25)
    assert planet.radiative_factor(cold, spectral_gain=0.0) == planet.RADIATIVE_FACTOR_MIN
    hot = _world(solar_multiplier=2.0, greenhouse_optical_depth=2.0)
    assert planet.radiative_factor(hot, spectral_gain=100.0) == planet.RADIATIVE_FACTOR_MAX
    # Kelvin scaling, not Celsius, at the sea-level baseline.
    assert planet.radiative_temperature_c(_world(solar_multiplier=2.0), 15.0) == pytest.approx(
        (15.0 + 273.15) * 2.0**0.25 - 273.15
    )


def test_star_spectrum_fractions_sum_to_one_and_defaults_are_exact():
    for temp in (2500.0, 3000.0, 5772.0, 10000.0, 15000.0):
        spectrum = planet.star_spectrum(temp)
        assert spectrum.short_fraction + spectrum.long_fraction == pytest.approx(1.0, abs=1e-12)
        assert 0.0 <= spectrum.short_fraction <= 1.0
    sun = planet.star_spectrum(5772.0)
    assert sun.spectral_gain == 1.0
    assert sun.ice_contrast == 1.0
    assert planet.spectral_gains(5772.0) == (1.0, 1.0)
    # Cooler stars are redder with more NIR (higher ice contrast); hotter are bluer.
    cool = planet.star_spectrum(2500.0)
    hot = planet.star_spectrum(15000.0)
    assert cool.short_fraction < sun.short_fraction < hot.short_fraction
    assert cool.ice_contrast > 1.0 > hot.ice_contrast
    assert cool.spectral_gain < 1.0 < hot.spectral_gain
    assert all(planet.SPECTRAL_GAIN_RANGE[0] <= s.spectral_gain <= planet.SPECTRAL_GAIN_RANGE[1]
               for s in (cool, sun, hot))
    assert cool.rgb[0] > cool.rgb[2] and hot.rgb[2] > hot.rgb[0]


def test_pressure_factor_is_monotonic_and_clipped():
    factors = [planet.pressure_factor(_world(atmosphere_pressure_bar=p))
               for p in (0.05, 0.5, 1.01325, 10.0)]
    assert factors == sorted(factors, reverse=True)
    assert factors[2] == 1.0
    assert planet.pressure_factor(_world(atmosphere_pressure_bar=1e-12)) == planet.PRESSURE_FACTOR_RANGE[1]
    assert planet.pressure_factor(_world(atmosphere_pressure_bar=1e12)) == planet.PRESSURE_FACTOR_RANGE[0]


def test_tidal_index_and_erosion_factor_are_monotonic_with_exact_earth_anchor():
    assert planet.tidal_index(_world(moon_count=0)) == 0.0
    assert planet.tidal_index(_world(moon_count=4, moon_size_earth_moons=2.0)) == 32.0
    assert planet.tidal_index(_world(moon_count=2, moon_size_earth_moons=0.5)) == 0.25
    values = [planet.tidal_erosion_factor(t) for t in (0.0, 1.0, 2.0, 4.0, 8.0, 32.0)]
    assert values[0] == 0.5
    assert values[1] == 1.0
    assert values == sorted(values)
    assert len(set(values)) == len(values)
    assert values[-1] < 4.0
    with pytest.raises(ValueError):
        planet.tidal_erosion_factor(-1.0)


def test_wobble_complete_period_splitting_and_instantaneous_tilt():
    world = _world(axial_tilt_deg=20.0, obliquity_wobble_deg=5.0,
                   obliquity_wobble_period_years=1000.0, elapsed_years=0.0)
    assert planet.effective_axial_tilt_deg(world, elapsed_years=250.0, last_step_years=0.0) == pytest.approx(25.0)
    # A full period averages to the base tilt (sine averages to zero over a cycle).
    full = planet.effective_axial_tilt_deg(world, elapsed_years=1000.0, last_step_years=1000.0)
    assert full == pytest.approx(20.0, abs=1e-12)
    # 8 vs 8.25 cycles: complete-period splitting keeps the extra quarter cycle.
    eight = planet.effective_axial_tilt_deg(world, elapsed_years=8000.0, last_step_years=8000.0)
    eight_quarter = planet.effective_axial_tilt_deg(world, elapsed_years=8250.0, last_step_years=8250.0)
    assert eight == pytest.approx(20.0, abs=1e-12)
    assert eight_quarter != pytest.approx(eight, abs=1e-6)
    # Tilt clips at 0 and 90 degrees.
    extreme = _world(axial_tilt_deg=88.0, obliquity_wobble_deg=10.0, obliquity_wobble_period_years=1000.0)
    assert planet.effective_axial_tilt_deg(extreme, elapsed_years=250.0, last_step_years=0.0) == 90.0


def test_year_single_pole_factors_saturate_and_default_exact():
    world = _world(year_length_earth_years=4.0)
    land = planet.year_seasonal_factor(world, "land")
    ocean = planet.year_seasonal_factor(world, "ocean")
    assert land == pytest.approx(math.sqrt((1 + 0.05**2) / (1 + (0.05 / 4.0) ** 2)))
    assert ocean == pytest.approx(math.sqrt((1 + 0.5**2) / (1 + (0.5 / 4.0) ** 2)))
    assert ocean > land
    # Saturates toward sqrt(1 + tau^2) as the year gets long.
    long_world = _world(year_length_earth_years=20.0)
    assert planet.year_seasonal_factor(long_world, "ocean") < math.sqrt(1 + 0.5**2)
    assert planet.year_factor_land(long_world) < math.sqrt(1 + 0.05**2)
    assert planet.year_factor_ocean(_world(year_length_earth_years=0.1)) < 1.0


def test_mass_density_and_validity_warnings():
    assert planet.mass_earth(_world()) == pytest.approx(1.0, abs=5e-3)
    assert planet.bulk_density_earth(_world()) == pytest.approx(1.0, abs=5e-3)
    assert planet.validity_warnings(_world()) == []
    hot = _world(solar_multiplier=2.0, greenhouse_optical_depth=2.0, atmosphere_pressure_bar=0.05)
    assert any("boiling point" in warning for warning in planet.validity_warnings(hot))
    dense = _world(planet_radius_km=2548.0, surface_gravity_m_s2=29.4)
    assert any("bulk density" in warning for warning in planet.validity_warnings(dense))
    fast = _world(day_length_hours=4.0, planet_radius_km=15928.0, surface_gravity_m_s2=1.962)
    assert any("breakup" in warning for warning in planet.validity_warnings(fast))


def test_field_bounds_and_validation():
    assert planet.FIELD_BOUNDS["moon_count"] == (0, 4)
    for name in planet.FIELD_BOUNDS:
        planet.validate_field(name, planet.FIELD_BOUNDS[name][0])
        planet.validate_field(name, planet.FIELD_BOUNDS[name][1])
    with pytest.raises(ValueError):
        planet.validate_field("solar_multiplier", 2.5)
    with pytest.raises(ValueError):
        planet.validate_field("moon_count", 1.5)
    with pytest.raises(ValueError):
        planet.validate_field("day_length_hours", float("nan"))
    with pytest.raises(ValueError):
        planet.validate_field("unknown", 1.0)


def test_new_scalars_round_trip_and_legacy_pickle_falls_back_to_defaults():
    world = _world(
        planet_radius_km=8000.0,
        surface_gravity_m_s2=12.0,
        atmosphere_pressure_bar=2.5,
        greenhouse_optical_depth=1.1,
        water_inventory_multiplier=2.0,
        reference_water_volume_m3=3.0e18,
        star_temperature_k=4200.0,
        obliquity_wobble_deg=4.0,
        obliquity_wobble_period_years=12000.0,
        last_step_years=500.0,
        moon_count=3,
        moon_size_earth_moons=1.5,
        day_length_hours=36.0,
        year_length_earth_years=3.0,
    )
    loaded = persistence.load_world_bytes(persistence.save_world_bytes(world))
    for name in (
        "planet_radius_km", "surface_gravity_m_s2", "atmosphere_pressure_bar",
        "greenhouse_optical_depth", "water_inventory_multiplier", "reference_water_volume_m3",
        "star_temperature_k", "obliquity_wobble_deg", "obliquity_wobble_period_years",
        "last_step_years", "moon_count", "moon_size_earth_moons", "day_length_hours",
        "year_length_earth_years",
    ):
        assert getattr(loaded, name) == getattr(world, name)
    legacy = _world()
    for name in list(planet.FIELD_BOUNDS) + ["reference_water_volume_m3", "last_step_years"]:
        legacy.__dict__.pop(name, None)
    restored = pickle.loads(pickle.dumps(legacy))
    assert restored.planet_radius_km == planet.EARTH_RADIUS_KM
    assert restored.greenhouse_optical_depth == planet.GREENHOUSE_OPTICAL_DEPTH_EARTH
    assert restored.day_length_hours == planet.EARTH_DAY_HOURS
    assert restored.year_length_earth_years == 1.0
    assert restored.reference_water_volume_m3 is None
    assert restored.last_step_years == 0.0
