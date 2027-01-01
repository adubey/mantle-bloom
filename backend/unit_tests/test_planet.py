"""RFC 0025 planet parameter helpers: constants, bounds, and pure physics proxies."""

import importlib.util
import inspect
import math
import pickle
from pathlib import Path
from types import SimpleNamespace
from typing import get_args, get_type_hints

import numpy as np
import pytest
from scipy.integrate import quad

from app import persistence, planet
from app.world import World, _needs_post_bootstrap_water_rebalance


def _world(**overrides) -> World:
    world = World(seed=1)
    for name, value in overrides.items():
        setattr(world, name, value)
    return world


def test_planet_cannot_reach_world():
    # The selector follows type-only imports too (#1372). Parse just the reachable files.
    script = Path(__file__).resolve().parents[2] / "bin" / "list_affected_tests.py"
    spec = importlib.util.spec_from_file_location("planet_selector", script)
    selector = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(selector)
    files = {selector.module_name(p): p for p in selector.APP_DIR.rglob("*.py")}
    known = set(files) - {None}
    graph = {}

    def reaches_world():
        pending = {"planet"}
        visited = set()
        while pending:
            name = pending.pop()
            if name == "world":
                return True
            visited.add(name)
            if name not in graph:
                graph[name] = selector.imported_app_modules(files[name], known)
                assert graph[name] is not None, name
            pending.update(graph[name] - visited)
        return False

    assert not reaches_world()
    assert graph["planet"] == {"_generated_constants", "hydroclimate.insolation"}
    graph["hydroclimate.insolation"].add("world")
    assert reaches_world()
    graph["planet"] = {"world"}
    assert reaches_world()


class _StrictInputs:
    """A missing attribute must escape getattr's legacy-save default (#1372)."""

    def __init__(self, world, contract):
        members = inspect.getmembers(contract, lambda value: isinstance(value, property))
        self.values = {name: getattr(world, name) for name, _ in members}
        self.reads = set()
        for name, prop in members:
            assert prop.fset is None, name
            assert inspect.get_annotations(prop.fget)["return"] == inspect.get_annotations(World)[name]

    def __getattr__(self, name):
        assert name in self.values, f"undeclared planet input: {name}"
        self.reads.add(name)
        return self.values[name]


def _planet_helpers():
    for name, helper in inspect.getmembers(planet, inspect.isfunction):
        # The two dynamic accessors take a field name supplied by the caller.
        if name not in {"_field", "_raw_field"} and "world" in inspect.signature(helper).parameters:
            yield helper


@pytest.mark.parametrize("helper", list(_planet_helpers()), ids=lambda helper: helper.__name__)
def test_planet_helper_reads_only_its_contract(helper):
    types = get_args(get_type_hints(helper)["world"])
    assert type(None) in types
    contract, = (t for t in types if t is not type(None))
    args = {
        planet._resolve_spectral_gain: (None,),
        planet._resolve_eccentricity: (None,),
        planet.radians_to_km: (0.25,),
        planet.interior_depth_m: (660_000.0,),
        planet.radiative_temperature_c: (12.5,),
        planet.radiative_temperature_array_c: (np.array([12.5, 20.0]), None),
    }.get(helper, ())
    overrides = dict(
        planet_radius_km=8000.0, surface_gravity_m_s2=12.0, day_length_hours=48.0,
        atmosphere_pressure_bar=1.5, greenhouse_optical_depth=0.9, co2_ppm=800.0,
        background_pressure_bar=1.1, star_temperature_k=4600.0, solar_multiplier=1.2,
        vegetation_albedo_short=0.2, water_inventory_multiplier=1.25, sea_level_m=15.0,
        obliquity_wobble_deg=3.0, obliquity_wobble_period_years=12_000.0, axial_tilt_deg=20.0,
        elapsed_years=25000.0, last_step_years=4000.0, year_length_earth_years=2.0,
        eccentricity=0.12, perihelion_longitude_deg=90.0, moon_wobble_coupling=0.5,
        moon_count=2, moon_size_earth_moons=1.2, moon_distance_km=300_000.0,
    )
    reads = set()
    for world in (_world(), _world(**overrides), _world(atmosphere_mode="composition", **overrides)):
        inputs = _StrictInputs(world, contract)
        np.testing.assert_array_equal(helper(inputs, *args), helper(world, *args))
        if helper is planet.radiative_temperature_array_c:
            gains = np.array([0.8, 1.2])
            np.testing.assert_array_equal(helper(inputs, args[0], gains), helper(world, args[0], gains))
        if helper is planet.is_earth_default:
            # Check orientation separately because earlier non-Earth fields short-circuit.
            fields = (("perihelion_longitude_deg", planet.EARTH_PERIHELION_LONGITUDE_DEG),)
            assert helper(inputs, fields=fields) == helper(world, fields=fields)
        reads.update(inputs.reads)
    assert reads == set(inputs.values)


def test_standalone_planet_parameters_match_world():
    geometry = SimpleNamespace(planet_radius_km=8000.0, surface_gravity_m_s2=12.0)
    rotation = SimpleNamespace(day_length_hours=48.0)
    atmosphere = SimpleNamespace(
        atmosphere_mode="composition", atmosphere_pressure_bar=1.5, greenhouse_optical_depth=0.9,
        co2_ppm=800.0, background_pressure_bar=1.1,
    )
    world = _world(**vars(geometry), **vars(rotation), **vars(atmosphere))
    assert planet.radius_m(geometry) == planet.radius_m(world) == 8_000_000.0
    assert planet.gravity_m_s2(geometry) == planet.gravity_m_s2(world) == 12.0
    assert planet.mass_earth(geometry) == planet.mass_earth(world)
    assert planet.angular_velocity_rad_s(rotation) == planet.angular_velocity_rad_s(world)
    assert planet.effective_atmosphere(atmosphere) == planet.effective_atmosphere(world)
    assert planet.pressure_factor(atmosphere) == planet.pressure_factor(world)


def test_omitted_and_missing_planet_inputs_keep_earth_defaults():
    assert planet.radius_km() == planet.EARTH_RADIUS_KM
    assert planet.gravity_m_s2() == planet.EARTH_GRAVITY_M_S2
    assert planet.effective_atmosphere() == planet.effective_atmosphere(_world())
    for inputs in (None, SimpleNamespace()):
        assert planet.radius_m(inputs) == planet.EARTH_RADIUS_M
        assert planet.angular_velocity_rad_s(inputs, "wind") == 7.2921e-5
        assert planet.angular_velocity_rad_s(inputs, "fluid") == 7.292e-5
        assert planet.is_earth_default(inputs)
    with pytest.raises(ValueError, match="day_length_hours"):
        planet.angular_velocity_rad_s(SimpleNamespace(day_length_hours=0.0))


def _reference_mean_tilt(base: float, amplitude: float, period: float, start: float, end: float) -> float:
    """Independent numerical quadrature of the clipped tilt over [start, end]."""
    def tilt(t: float) -> float:
        return min(max(base + amplitude * math.sin(2.0 * math.pi * t / period), 0.0), 90.0)

    value, _ = quad(tilt, start, end, epsabs=1e-10, epsrel=1e-12, limit=400)
    return value / (end - start)


def test_earth_defaults_are_exact_and_short_circuited():
    world = _world()
    assert planet.radius_km(world) == planet.EARTH_RADIUS_KM
    assert planet.radius_m(world) == planet.EARTH_RADIUS_M
    assert planet.gravity_m_s2(world) == planet.EARTH_GRAVITY_M_S2
    assert planet.EARTH_YEAR_DAYS == 365.25
    assert planet.EARTH_OCEAN_VOLUME_M3 == 1.3324e18
    assert planet.EARTH_OBLIQUITY_WOBBLE_PRESET_DEG == 1.2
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
    with pytest.raises(ValueError):
        planet.radiative_factor(_world(solar_multiplier=float("nan")))
    with pytest.raises(ValueError):
        planet.radiative_factor(_world(greenhouse_optical_depth=-0.5))
    # An omitted spectral gain uses the world's star colour instead of silently dropping it.
    cool_world = _world(star_temperature_k=2500.0)
    gain = planet.star_spectrum(2500.0).spectral_gain
    assert planet.radiative_factor(cool_world) == pytest.approx(
        planet.radiative_factor(cool_world, spectral_gain=gain)
    )
    assert planet.radiative_temperature_c(cool_world, 15.0) == pytest.approx(
        (15.0 + 273.15) * planet.radiative_factor(cool_world) - 273.15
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
    assert planet.star_rgb(5772.0) == sun.rgb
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
    with pytest.raises(ValueError):
        planet.pressure_factor(_world(atmosphere_pressure_bar=float("nan")))


# --- Issue #1286: per-surface spectral albedo, PAR, CO2 composition, productivity ---


def test_par_fraction_excludes_uv_and_lies_inside_short_band():
    for temp in (2500.0, 3000.0, 5772.0, 10000.0, 15000.0):
        spec = planet.star_spectrum(temp)
        assert spec.short_fraction + spec.long_fraction == pytest.approx(1.0, abs=1e-12)
        assert 0.0 <= spec.par_fraction <= spec.short_fraction
    # Hotter stars emit substantially more UV (< 400 nm) so short - PAR grows.
    sun = planet.star_spectrum(5772.0)
    hot = planet.star_spectrum(15000.0)
    assert (hot.short_fraction - hot.par_fraction) > (sun.short_fraction - sun.par_fraction)


def test_surface_spectral_gains_defaults_and_fixed_reference_normalization():
    gains = planet.surface_spectral_gains()
    assert gains.is_earth_reference is True
    for surface in planet.SURFACE_CLASSES:
        entry = gains.by_surface(surface)
        assert entry.raw_gain == 1.0
        if surface in ("snow", "ice"):
            assert entry.melt_gain == 1.0
        else:
            assert entry.melt_gain is None
    # User edits at 5772 K must still move raw gain (denominator stays fixed Earth ref).
    dark_snow = planet.surface_spectral_gains(albedos={"snow": (0.75, 0.45)})
    assert dark_snow.snow.raw_gain == pytest.approx(1.329431, rel=1e-4)
    assert dark_snow.snow.melt_gain == pytest.approx(dark_snow.snow.raw_gain)
    assert dark_snow.ice.raw_gain == 1.0
    assert dark_snow.ground.raw_gain == 1.0


def test_snow_gains_do_not_saturate_across_star_anchors_or_moderate_edits():
    expected = {
        2500.0: 1.449142,
        3000.0: 1.400356,
        5772.0: 1.0,
        10000.0: 0.683824,
        15000.0: 0.569585,
    }
    observed = {}
    for temp, target in expected.items():
        g = planet.surface_spectral_gains(star_temperature_k=temp).snow
        assert g.raw_gain == pytest.approx(target, abs=1e-4)
        assert g.melt_gain == pytest.approx(g.raw_gain)
        observed[temp] = g.melt_gain
    # All five stars must remain strictly distinguishable (no [0.75, 1.25] clip plateau).
    assert len(set(round(v, 3) for v in observed.values())) == 5
    # Moderate solar-star edits stay unclipped too.
    assert planet.surface_spectral_gains(albedos={"ground": (0.45, 0.45)}).ground.raw_gain < 0.75
    assert planet.surface_spectral_gains(albedos={"ocean": (0.30, 0.30)}).ocean.raw_gain < 0.75


def test_surface_albedo_monotonic_and_land_blend_reference():
    for surface in planet.SURFACE_CLASSES:
        vals = [
            planet.surface_spectral_gains(albedos={surface: (a, a)}).by_surface(surface).absorbed
            for a in (0.0, 0.25, 0.5, 0.75, 1.0)
        ]
        assert vals == sorted(vals, reverse=True)
        assert vals[0] == pytest.approx(1.0)
        assert vals[-1] == pytest.approx(0.0)
    with pytest.raises(ValueError):
        planet.surface_spectral_gains(albedos={"ground": (-0.01, 0.3)})
    with pytest.raises(ValueError):
        planet.surface_spectral_gains(albedos={"ocean": (float("nan"), 0.05)})
    ref = planet.surface_spectral_gains()
    mixed = planet.land_spectral_gain(ref, np.array([0.0, 0.25, 0.5, 1.0]))
    assert np.all(mixed == 1.0)
    # Non-reference blend interpolates between ground and vegetation absorbed ratios.
    non_ref = planet.surface_spectral_gains(
        albedos={"ground": (0.4, 0.4), "vegetation": (0.1, 0.45)}
    )
    blended = planet.land_spectral_gain(non_ref, np.array([0.0, 0.5, 1.0]))
    assert blended[0] == pytest.approx(non_ref.ground.raw_gain)
    assert blended[2] == pytest.approx(non_ref.vegetation.raw_gain)
    assert blended[0] < blended[1] < blended[2]


def test_effective_atmosphere_reference_short_circuit_and_doubling_anchor():
    manual = planet.effective_atmosphere(mode="manual")
    assert manual.is_earth_reference is True
    assert manual.pressure_bar == planet.EARTH_ATMOSPHERE_PRESSURE_BAR
    assert manual.greenhouse_optical_depth == planet.GREENHOUSE_OPTICAL_DEPTH_EARTH
    assert manual.co2_partial_pressure_bar is None
    # Manual mode ignores stored/supplied composition inputs.
    manual_indep = planet.effective_atmosphere(
        mode="manual",
        atmosphere_pressure_bar=1.5,
        greenhouse_optical_depth=0.9,
        co2_ppm=1600.0,
        background_pressure_bar=5.0,
    )
    assert manual_indep.pressure_bar == 1.5
    assert manual_indep.greenhouse_optical_depth == 0.9
    assert manual_indep.co2_partial_pressure_bar is None

    comp_ref = planet.effective_atmosphere(
        mode="composition",
        co2_ppm=planet.EARTH_CO2_PPM,
        background_pressure_bar=planet.EARTH_BACKGROUND_PRESSURE_BAR,
    )
    assert comp_ref.is_earth_reference is True
    assert comp_ref.pressure_bar == planet.EARTH_ATMOSPHERE_PRESSURE_BAR
    assert comp_ref.greenhouse_optical_depth == planet.GREENHOUSE_OPTICAL_DEPTH_EARTH
    assert comp_ref.co2_partial_pressure_bar == planet.EARTH_CO2_PARTIAL_PRESSURE_BAR

    # Exact partial-pressure doubling at 800 ppm (fixed total pressure 1.01325 bar).
    doubled = planet.effective_atmosphere(
        mode="composition",
        co2_ppm=800.0,
        background_pressure_bar=planet.EARTH_ATMOSPHERE_PRESSURE_BAR * (1.0 - 800e-6),
    )
    assert doubled.co2_partial_pressure_bar / planet.EARTH_CO2_PARTIAL_PRESSURE_BAR == pytest.approx(2.0, rel=1e-12)
    ratio = (1.0 + doubled.greenhouse_optical_depth) / (1.0 + planet.GREENHOUSE_OPTICAL_DEPTH_EARTH)
    dt_k = 288.0 * (ratio**0.25 - 1.0)
    assert dt_k == pytest.approx(1.10474, abs=1e-3)


def test_effective_atmosphere_boundaries_and_monotonicity():
    pressures = []
    p_co2s = []
    taus = []
    for co2 in (10.0, 100.0, 400.0, 800.0, 1600.0, 10000.0):
        atmo = planet.effective_atmosphere(
            mode="composition",
            co2_ppm=co2,
            background_pressure_bar=1.0,
        )
        pressures.append(atmo.pressure_bar)
        p_co2s.append(atmo.co2_partial_pressure_bar)
        taus.append(atmo.greenhouse_optical_depth)
    assert all(a < b for a, b in zip(pressures, pressures[1:]))
    assert all(a < b for a, b in zip(p_co2s, p_co2s[1:]))
    assert all(a < b for a, b in zip(taus, taus[1:]))

    # Domain corner optical depths (plan v2 §2.5).
    low_corner = planet.effective_atmosphere(mode="composition", co2_ppm=10.0, background_pressure_bar=0.05)
    high_corner = planet.effective_atmosphere(mode="composition", co2_ppm=10000.0, background_pressure_bar=9.9)
    assert low_corner.greenhouse_optical_depth == pytest.approx(0.37843, abs=1e-4)
    assert high_corner.greenhouse_optical_depth == pytest.approx(0.81867, abs=1e-4)
    assert high_corner.pressure_bar == 10.0
    assert planet.effective_atmosphere(mode="composition", co2_ppm=10000.0, background_pressure_bar=0.05).pressure_bar > 0.05

    # Exact 1-ULP boundary checks at co2_ppm = 10000 (max_bg = 10 * (1 - 0.01)).
    max_bg = 10.0 * (1.0 - 10000.0 * 1e-6)
    just_ok = math.nextafter(max_bg, math.inf)
    two_ulps_over = math.nextafter(just_ok, math.inf)
    assert planet.effective_atmosphere(mode="composition", co2_ppm=10000.0, background_pressure_bar=just_ok).pressure_bar == 10.0
    with pytest.raises(ValueError, match="combined pressure exceeds"):
        planet.effective_atmosphere(mode="composition", co2_ppm=10000.0, background_pressure_bar=two_ulps_over)
    # Interior valid value below 1-ULP window is NOT rounded up to 10.0.
    below = math.nextafter(math.nextafter(max_bg, -math.inf), -math.inf)
    assert planet.effective_atmosphere(mode="composition", co2_ppm=10000.0, background_pressure_bar=below).pressure_bar < 10.0

    with pytest.raises(ValueError, match="combined pressure exceeds"):
        planet.effective_atmosphere(mode="composition", co2_ppm=10000.0, background_pressure_bar=9.95)
    with pytest.raises(ValueError, match="combined pressure exceeds"):
        planet.effective_atmosphere(mode="composition", co2_ppm=10.0, background_pressure_bar=10.0)
    with pytest.raises(ValueError, match="atmosphere_mode"):
        planet.effective_atmosphere(mode="invalid")

    # Raw type & non-finite rejection before float coercion.
    for bad in (True, False, "1.0", float("nan"), float("inf")):
        with pytest.raises(ValueError):
            planet.effective_atmosphere(atmosphere_pressure_bar=bad)
        with pytest.raises(ValueError):
            planet.effective_atmosphere(mode="composition", background_pressure_bar=bad)
        with pytest.raises(ValueError):
            planet.effective_atmosphere(mode="composition", co2_ppm=bad)


def test_vegetation_productivity_factor_identity_and_monotonicity():
    ref = planet.vegetation_productivity_factor()
    assert ref.light_factor == 1.0
    assert ref.co2_factor == 1.0
    assert ref.multiplier == 1.0
    # Light term response: zero light, q < 1, q > 1, star colour, and albedo=1.
    assert planet.vegetation_productivity_factor(solar_multiplier=0.0).light_factor == 0.0
    assert planet.vegetation_productivity_factor(vegetation_albedo_short=1.0).light_factor == 0.0
    low_q = planet.vegetation_productivity_factor(solar_multiplier=0.5)
    high_q = planet.vegetation_productivity_factor(solar_multiplier=2.0)
    assert 0.0 < low_q.light_factor < 1.0
    assert 1.0 < high_q.light_factor < 2.0
    cool_par = planet.vegetation_productivity_factor(star_temperature_k=3000.0)
    hot_par = planet.vegetation_productivity_factor(star_temperature_k=15000.0)
    assert cool_par.light_factor < 1.0
    assert hot_par.light_factor < 1.0  # Much of 15000 K output is UV (<400 nm)
    # Manual mode fixes CO2 factor at 1.0.
    manual_atmo = planet.effective_atmosphere(mode="manual", greenhouse_optical_depth=1.8)
    assert planet.vegetation_productivity_factor(atmosphere=manual_atmo).co2_factor == 1.0
    # Composition mode increases strictly monotonically with CO2 within [0.7, 1.3].
    co2_vals = [
        planet.vegetation_productivity_factor(
            atmosphere=planet.effective_atmosphere(
                mode="composition", co2_ppm=c, background_pressure_bar=1.0
            )
        ).co2_factor
        for c in (10.0, 400.0, 2000.0, 10000.0)
    ]
    assert all(a < b for a, b in zip(co2_vals, co2_vals[1:]))
    assert all(0.7 <= v <= 1.3 for v in co2_vals)
    # Raw type / non-finite validation.
    for bad in (True, "1.0", float("nan"), float("inf")):
        with pytest.raises(ValueError):
            planet.vegetation_productivity_factor(vegetation_albedo_short=bad)
        with pytest.raises(ValueError):
            planet.vegetation_productivity_factor(solar_multiplier=bad)
        with pytest.raises(ValueError):
            planet.vegetation_productivity_factor(star_temperature_k=bad)


def test_is_earth_default_and_normalize_atmosphere_update():
    # Inactive manual values don't spoil reference composition default detection.
    comp_earth = _world(
        atmosphere_mode="composition",
        co2_ppm=planet.EARTH_CO2_PPM,
        background_pressure_bar=planet.EARTH_BACKGROUND_PRESSURE_BAR,
        atmosphere_pressure_bar=2.5,
        greenhouse_optical_depth=1.5,
    )
    assert planet.is_earth_default(comp_earth) is True
    # Editing an albedo breaks Earth default detection.
    assert planet.is_earth_default(_world(snow_albedo_short=0.80)) is False

    # Authority normalization rules.
    base = {"atmosphere_mode": "manual", "atmosphere_pressure_bar": 1.01325, "greenhouse_optical_depth": 0.62}
    with pytest.raises(ValueError, match="same request"):
        planet.normalize_atmosphere_update(base, {"atmosphere_pressure_bar": 1.2, "co2_ppm": 800.0})
    with pytest.raises(ValueError, match="atmosphere_mode='composition'"):
        planet.normalize_atmosphere_update(base, {"co2_ppm": 800.0})
    switched = planet.normalize_atmosphere_update(base, {"atmosphere_mode": "composition", "co2_ppm": 800.0})
    assert switched["atmosphere_mode"] == "composition"
    assert switched["co2_ppm"] == 800.0
    assert switched["atmosphere_pressure_bar"] == 1.01325  # inactive stored value preserved
    with pytest.raises(ValueError, match="atmosphere_mode='manual'"):
        planet.normalize_atmosphere_update(switched, {"greenhouse_optical_depth": 1.0})


def test_surface_spectral_gains_rejects_bool_world_fields_and_unknown_keys():
    with pytest.raises(ValueError, match="numeric"):
        planet.surface_spectral_gains(_world(snow_albedo_short=True))
    with pytest.raises(ValueError, match="unknown surface albedo"):
        planet.surface_spectral_gains(albedos={"veg": (0.1, 0.45)})


def test_climate_forcing_fallback_accessors_preserve_zero():
    from app.hydroclimate import climate

    legacy = climate.ClimateForcing(
        effective_axial_tilt_deg=23.5,
        pressure_factor=1.0,
        year_factor_land=1.0,
        year_factor_ocean=1.0,
        radiative_factor=0.95,
        spectral_gain=0.9,
        ice_contrast=1.2,
    )
    assert legacy.forcing_convention == 1
    assert legacy.resolved_ground_gain == 0.9
    assert legacy.resolved_vegetation_gain == 0.9
    assert legacy.resolved_ocean_gain == 0.9
    assert legacy.resolved_ocean_radiative_factor == 0.95
    assert legacy.resolved_snow_melt_gain == 1.2
    assert legacy.resolved_ice_melt_gain == 1.2

    explicit_zero = climate.ClimateForcing(
        effective_axial_tilt_deg=23.5,
        pressure_factor=1.0,
        year_factor_land=1.0,
        year_factor_ocean=1.0,
        radiative_factor=0.95,
        spectral_gain=0.9,
        ice_contrast=1.2,
        forcing_convention=3,
        ground_spectral_gain=0.0,
        vegetation_spectral_gain=0.0,
        ocean_spectral_gain=0.0,
        ocean_radiative_factor=0.0,
        snow_melt_gain=0.0,
        ice_melt_gain=0.0,
    )
    assert explicit_zero.resolved_ground_gain == 0.0
    assert explicit_zero.resolved_vegetation_gain == 0.0
    assert explicit_zero.resolved_ocean_gain == 0.0
    assert explicit_zero.resolved_ocean_radiative_factor == 0.0
    assert explicit_zero.resolved_snow_melt_gain == 0.0
    assert explicit_zero.resolved_ice_melt_gain == 0.0


def test_radiative_temperature_array_none_and_exact_bypass():
    base = np.array([-10.0, 15.0, 30.0])
    # Omitted spectral_gain resolves default star colour instead of crashing on float(None).
    assert np.allclose(
        planet.radiative_temperature_array_c(_world(star_temperature_k=3000.0), base, None),
        planet.radiative_temperature_c(_world(star_temperature_k=3000.0), base),
    )
    # Exact bypass preserves bit-identity wherever gain == 1.0.
    gains = np.array([1.0, 1.0, 1.2])
    out = planet.radiative_temperature_array_c(_world(), base, gains)
    assert out[0] == base[0]
    assert out[1] == base[1]
    assert out[2] > base[2]
    # Hot bare ground triggers boiling warning; zero-absorption ground triggers clip warning.
    hot_ground = _world(solar_multiplier=2.0, ground_albedo_short=0.0, ground_albedo_long=0.0)
    assert any("boiling point" in w for w in planet.validity_warnings(hot_ground))
    cold_ground = _world(ground_albedo_short=1.0, ground_albedo_long=1.0)
    assert any("clipped at the 0.35 lower bound" in w for w in planet.validity_warnings(cold_ground))


def test_tidal_index_and_erosion_factor_are_monotonic_with_exact_earth_anchor():
    assert planet.tidal_index(_world(moon_count=0)) == 0.0
    assert planet.tidal_index(_world(moon_count=4, moon_size_earth_moons=2.0)) == 32.0
    assert planet.tidal_index(_world(moon_count=2, moon_size_earth_moons=0.5)) == 0.25
    values = [planet.tidal_erosion_factor(t) for t in (0.0, 1.0, 2.0, 4.0, 8.0, 32.0)]
    expected = [0.5, 1.0, 1.292481250360578, 1.660964047443681, 2.084962500721156, 3.0221970596792267]
    np.testing.assert_allclose(values, expected, rtol=1e-12)
    assert values == sorted(values)
    assert len(set(values)) == len(values)
    assert values[-1] < 4.0
    with pytest.raises(ValueError):
        planet.tidal_erosion_factor(-1.0)
    with pytest.raises(ValueError):
        planet.tidal_index(_world(moon_count=1.5))


def test_tidal_mixing_law_is_zero_at_earth_bounded_and_monotonic():
    """#1288: exact zero for T <= 1 (Earth's ocean is the control), saturating above it."""
    kappa0 = 60.0**2 / (720.0 * 86_400.0)  # derived independently of the module constant
    assert planet.TIDAL_MIXING_REFERENCE_DIFFUSIVITY_M2_S == pytest.approx(kappa0, rel=1e-15)
    for t in (0.0, 0.125, 0.999999, 1.0):
        assert planet.tidal_mixing_factor(t) == 0.0
    anchors = {2.0: 0.75, 4.0: 1.5, 8.0: 2.1, 32.0: 3 * 31 / 34, 256.0: 3 * 255 / 258}
    for t, factor in anchors.items():
        assert planet.tidal_mixing_factor(t) == pytest.approx(factor, rel=1e-12)
    values = [planet.tidal_mixing_factor(t) for t in (1.0, 1.001, 2.0, 8.0, 32.0, 127.0, 256.0, 1e6)]
    assert values == sorted(values) and len(set(values)) == len(values)
    assert planet.tidal_mixing_factor(1.0 + 1e-9) == pytest.approx(1e-9, rel=1e-6)  # continuous at Earth
    assert planet.tidal_mixing_factor(1e300) <= planet.TIDAL_MIXING_SATURATION
    assert math.isfinite(planet.tidal_mixing_factor(1.7e308))
    for bad in (-1.0, float("nan"), float("inf")):
        with pytest.raises(ValueError):
            planet.tidal_mixing_factor(bad)


def test_tidal_diffusivity_follows_the_lunar_controls_to_their_legal_extremes():
    assert planet.tidal_diffusivity_m2_s(None) == 0.0
    assert planet.tidal_diffusivity_m2_s(_world()) == 0.0
    assert planet.tidal_diffusivity_m2_s(_world(moon_count=0)) == 0.0
    assert planet.tidal_diffusivity_m2_s(_world(moon_distance_km=768800)) == 0.0
    half_distance = planet.tidal_diffusivity_m2_s(_world(moon_distance_km=192200))  # T = 8
    assert half_distance == pytest.approx(planet.TIDAL_MIXING_REFERENCE_DIFFUSIVITY_M2_S * 2.1)
    extreme = _world(moon_count=4, moon_size_earth_moons=2.0, moon_distance_km=192200)
    assert planet.tidal_index(extreme) == 4 * 8 * 8
    kappa = planet.tidal_diffusivity_m2_s(extreme)
    assert half_distance < kappa < 3 * planet.TIDAL_MIXING_REFERENCE_DIFFUSIVITY_M2_S
    assert math.isfinite(kappa)
    # Exchange timescale at the 60 m production layer stays slower than 120-day relaxation.
    assert 60.0**2 / kappa / 86_400.0 > 120.0


def test_lunar_range_and_forcing_use_shared_orbit_and_planet_geometry():
    earth = planet.tidal_range_m(_world())
    assert earth == pytest.approx(0.536, abs=0.001)
    for world, expected in (
        (_world(moon_count=0), 0.0),
        (_world(moon_size_earth_moons=0.0), 0.0),
        (_world(moon_count=2, moon_size_earth_moons=0.5), 0.25),
        (_world(moon_distance_km=768800), 0.125),
        (_world(moon_distance_km=192200), 8.0),
        (_world(moon_size_earth_moons=2, moon_distance_km=768800), 1.0),
    ):
        assert planet.tidal_index(world) == expected
        assert planet.tidal_range_m(world) == pytest.approx(earth * expected)
    assert planet.tidal_range_m(_world(planet_radius_km=12742)) == pytest.approx(4 * earth)
    assert planet.tidal_range_m(_world(surface_gravity_m_s2=19.62)) == pytest.approx(earth / 2)


def test_close_moons_saturate_only_wave_erosion():
    assert planet.tidal_erosion_factor(126) < planet.tidal_erosion_factor(127) == 4.0
    world = _world(moon_count=1, moon_size_earth_moons=2, moon_distance_km=192200,
                   moon_wobble_coupling=1, obliquity_wobble_deg=10)
    warnings = " ".join(planet.validity_warnings(world))
    assert "extrapolated" in warnings and "capped" not in warnings
    world.moon_count = 2
    lower = planet.tidal_range_m(world)
    amplitude, period = planet.effective_wobble(world)
    world.moon_count = 4
    assert planet.tidal_index(world) == 256
    assert planet.tidal_erosion_factor(256) == 4.0
    assert planet.tidal_range_m(world) == 2 * lower
    assert planet.effective_wobble(world)[0] < amplitude
    assert planet.effective_wobble(world)[1] < period
    assert any("capped" in w for w in planet.validity_warnings(world))


@pytest.mark.parametrize("field,bad", [
    ("moon_distance_km", [192199, 768801, 0, math.nan, math.inf]),
    ("moon_wobble_coupling", [-0.1, 1.1, math.nan, math.inf]),
])
def test_moon_bounds(field, bad):
    for value in bad:
        with pytest.raises(ValueError, match=field):
            planet.validate_field(field, value)


def test_new_moon_controls_leave_water_bootstrap_alone():
    for world in (_world(moon_distance_km=192200), _world(moon_wobble_coupling=1)):
        assert not planet.is_earth_default(world)
        assert not _needs_post_bootstrap_water_rebalance(world)
        assert planet.effective_axial_tilt_deg(world, 2000) == world.axial_tilt_deg
    assert _needs_post_bootstrap_water_rebalance(_world(moon_count=0))


def test_wobble_coupling_scales_both_parameters_before_analytic_averaging():
    world = _world(axial_tilt_deg=20, obliquity_wobble_deg=6, obliquity_wobble_period_years=12000)
    old = planet.effective_axial_tilt_deg(world, 3000, 2100)
    world.moon_wobble_coupling = 1
    assert planet.effective_wobble(world) == (6, 12000)
    assert planet.effective_axial_tilt_deg(world, 3000, 2100) == old
    world.moon_count = 3
    assert planet.effective_wobble(world) == (4.5, 9000)
    assert planet.effective_axial_tilt_deg(world, 2250) == pytest.approx(24.5)
    world.moon_wobble_coupling = 0.5
    assert planet.effective_wobble(world) == (5.25, 10500)
    world.moon_count = 0
    world.moon_wobble_coupling = 1
    world.obliquity_wobble_deg = 30
    world.obliquity_wobble_period_years = 1_000_000
    assert planet.effective_wobble(world) == (45, 1_500_000)
    assert planet.effective_axial_tilt_deg(world, 1_125_000) == 0
    expected = _reference_mean_tilt(20, 45, 1_500_000, 0, 1_500_000)
    assert planet.effective_axial_tilt_deg(world, 1_500_000, 1_500_000) == pytest.approx(expected, abs=1e-6)


def test_wobble_complete_period_splitting_and_instantaneous_tilt():
    world = _world(axial_tilt_deg=20.0, obliquity_wobble_deg=5.0,
                   obliquity_wobble_period_years=1000.0, elapsed_years=0.0)
    assert planet.effective_axial_tilt_deg(world, elapsed_years=250.0, last_step_years=0.0) == pytest.approx(25.0)
    full = planet.effective_axial_tilt_deg(world, elapsed_years=1000.0, last_step_years=1000.0)
    assert full == pytest.approx(20.0, abs=1e-12)
    # 8 vs 8.25 cycles: complete-period splitting keeps the extra quarter cycle.
    eight = planet.effective_axial_tilt_deg(world, elapsed_years=8000.0, last_step_years=8000.0)
    eight_quarter = planet.effective_axial_tilt_deg(world, elapsed_years=8250.0, last_step_years=8250.0)
    assert eight == pytest.approx(20.0, abs=1e-12)
    assert eight_quarter != pytest.approx(eight, abs=1e-6)
    extreme = _world(axial_tilt_deg=88.0, obliquity_wobble_deg=10.0, obliquity_wobble_period_years=1000.0)
    assert planet.effective_axial_tilt_deg(extreme, elapsed_years=250.0, last_step_years=0.0) == 90.0
    # Mature-world tiny step: no phase-span cancellation or division by zero.
    mature = _world(axial_tilt_deg=40.0, obliquity_wobble_deg=30.0,
                    obliquity_wobble_period_years=1000.0, elapsed_years=4e9)
    tiny = planet.effective_axial_tilt_deg(mature, elapsed_years=4e9, last_step_years=1e-7)
    assert math.isfinite(tiny) and 0.0 <= tiny <= 90.0
    assert tiny == pytest.approx(planet.effective_axial_tilt_deg(mature, elapsed_years=4e9, last_step_years=0.0), abs=1e-6)
    with pytest.raises(ValueError):
        planet.effective_axial_tilt_deg(_world(obliquity_wobble_deg=float("nan")))
    with pytest.raises(ValueError):
        planet.effective_axial_tilt_deg(_world(obliquity_wobble_deg=-1.0))
    # Nonzero-phase tiny steps at the longest period stay stable and converge to instantaneous tilt.
    longest = _world(axial_tilt_deg=40.0, obliquity_wobble_deg=30.0,
                     obliquity_wobble_period_years=1_000_000.0)
    t_end = 4_000_900_000.0
    instant = planet.effective_axial_tilt_deg(longest, elapsed_years=t_end, last_step_years=0.0)
    for dt in (1e-7, 1e-9):
        value = planet.effective_axial_tilt_deg(longest, elapsed_years=t_end, last_step_years=dt)
        assert math.isfinite(value)
        assert value == pytest.approx(instant, abs=1e-6)


@pytest.mark.parametrize("cycles", [0.25, 0.5, 1.0, 1.5])
@pytest.mark.parametrize("phase", [0.0, 137.5, 625.0])
def test_wobble_matches_numerical_quadrature(cycles, phase):
    world = _world(axial_tilt_deg=20.0, obliquity_wobble_deg=5.0,
                   obliquity_wobble_period_years=1000.0)
    period = 1000.0
    end = phase + cycles * period
    actual = planet.effective_axial_tilt_deg(world, elapsed_years=end, last_step_years=cycles * period)
    expected = _reference_mean_tilt(20.0, 5.0, period, phase, end)
    assert actual == pytest.approx(expected, abs=1e-6)


def test_wobble_clipping_and_weighted_additivity():
    clipped = _world(axial_tilt_deg=88.0, obliquity_wobble_deg=10.0, obliquity_wobble_period_years=1000.0)
    for start, end in ((0.0, 250.0), (125.0, 625.0), (300.0, 1550.0)):
        actual = planet.effective_axial_tilt_deg(clipped, elapsed_years=end, last_step_years=end - start)
        assert actual == pytest.approx(_reference_mean_tilt(88.0, 10.0, 1000.0, start, end), abs=1e-6)
    world = _world(axial_tilt_deg=20.0, obliquity_wobble_deg=5.0, obliquity_wobble_period_years=1000.0)
    whole = planet.effective_axial_tilt_deg(world, elapsed_years=1000.0, last_step_years=1000.0)
    first = planet.effective_axial_tilt_deg(world, elapsed_years=250.0, last_step_years=250.0)
    second = planet.effective_axial_tilt_deg(world, elapsed_years=1000.0, last_step_years=750.0)
    assert whole == pytest.approx(0.25 * first + 0.75 * second, abs=1e-12)


def test_year_single_pole_factors_saturate_and_default_exact():
    world = _world(year_length_earth_years=4.0)
    land = planet.year_seasonal_factor(world, "land")
    ocean = planet.year_seasonal_factor(world, "ocean")
    assert land == pytest.approx(math.sqrt((1 + 0.05**2) / (1 + (0.05 / 4.0) ** 2)))
    assert ocean == pytest.approx(math.sqrt((1 + 0.5**2) / (1 + (0.5 / 4.0) ** 2)))
    assert ocean > land
    long_world = _world(year_length_earth_years=20.0)
    assert planet.year_seasonal_factor(long_world, "ocean") < math.sqrt(1 + 0.5**2)
    assert planet.year_factor_land(long_world) < math.sqrt(1 + 0.05**2)
    assert planet.year_factor_ocean(_world(year_length_earth_years=0.1)) < 1.0


def test_mass_density_and_validity_warnings():
    assert planet.mass_earth(_world()) == pytest.approx(1.0, abs=5e-3)
    assert planet.bulk_density_earth(_world()) == pytest.approx(1.0, abs=5e-3)
    assert planet.validity_warnings(_world()) == []
    # Solar forcing enters once through the fourth-root helper: s=2 at Earth pressure is ~82 C.
    assert planet.validity_warnings(_world(solar_multiplier=2.0)) == []
    assert planet.validity_warnings(_world(solar_multiplier=1.5, atmosphere_pressure_bar=0.5)) == []
    hot = _world(solar_multiplier=2.0, greenhouse_optical_depth=2.0, atmosphere_pressure_bar=0.05)
    assert any("boiling point" in warning for warning in planet.validity_warnings(hot))
    dense = _world(planet_radius_km=2548.4, surface_gravity_m_s2=29.43)
    assert any("bulk density" in warning for warning in planet.validity_warnings(dense))
    fast = _world(day_length_hours=4.0, planet_radius_km=15927.5, surface_gravity_m_s2=1.962)
    assert any("breakup" in warning for warning in planet.validity_warnings(fast))
    below_triple = _world(atmosphere_pressure_bar=0.001)
    below_warnings = planet.validity_warnings(below_triple)
    assert any("triple point" in warning for warning in below_warnings)
    assert any("near-Earth envelope" in warning for warning in below_warnings)
    high_co2 = _world(atmosphere_mode="composition", co2_ppm=5000.0, background_pressure_bar=1.0)
    assert any("CO₂ mixing ratio" in warning for warning in planet.validity_warnings(high_co2))
    high_p = _world(atmosphere_mode="composition", co2_ppm=400.0, background_pressure_bar=3.0)
    assert any("pressure broadening" in warning for warning in planet.validity_warnings(high_p))
    with pytest.raises(ValueError):
        planet.validity_warnings(_world(day_length_hours=0.0))
    # The warning baseline uses the effective wobble tilt, matching a fixed-tilt world.
    wobble = _world(axial_tilt_deg=10.0, obliquity_wobble_deg=10.0,
                    obliquity_wobble_period_years=1000.0, elapsed_years=250.0)
    fixed = _world(axial_tilt_deg=planet.effective_axial_tilt_deg(wobble))
    assert planet._sea_level_max_temperature_c(wobble) == pytest.approx(
        planet._sea_level_max_temperature_c(fixed)
    )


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
    with pytest.raises(ValueError):
        planet.validate_field("moon_count", 10**400)
    with pytest.raises(ValueError):
        planet.validate_field("day_length_hours", 10**400)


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
        moon_distance_km=300000,
        moon_wobble_coupling=0.8,
        day_length_hours=36.0,
        year_length_earth_years=3.0,
        eccentricity=0.12,
        perihelion_longitude_deg=90.0,
    )
    loaded = persistence.load_world_bytes(persistence.save_world_bytes(world))
    assert loaded.planet_radius_km == 8000.0
    assert loaded.surface_gravity_m_s2 == 12.0
    assert loaded.atmosphere_pressure_bar == 2.5
    assert loaded.greenhouse_optical_depth == 1.1
    assert loaded.water_inventory_multiplier == 2.0
    assert loaded.reference_water_volume_m3 == 3.0e18
    assert loaded.star_temperature_k == 4200.0
    assert loaded.obliquity_wobble_deg == 4.0
    assert loaded.obliquity_wobble_period_years == 12000.0
    assert loaded.last_step_years == 500.0
    assert loaded.moon_count == 3
    assert loaded.moon_size_earth_moons == 1.5
    assert loaded.moon_distance_km == 300000
    assert loaded.moon_wobble_coupling == 0.8
    assert planet.effective_axial_tilt_deg(loaded) == planet.effective_axial_tilt_deg(world)
    assert loaded.day_length_hours == 36.0
    assert loaded.year_length_earth_years == 3.0
    assert loaded.eccentricity == 0.12
    assert loaded.perihelion_longitude_deg == 90.0
    legacy = _world()
    for name in list(planet.FIELD_BOUNDS) + ["reference_water_volume_m3", "last_step_years"]:
        legacy.__dict__.pop(name, None)
    restored = pickle.loads(pickle.dumps(legacy))
    assert restored.planet_radius_km == planet.EARTH_RADIUS_KM
    assert restored.surface_gravity_m_s2 == planet.EARTH_GRAVITY_M_S2
    assert restored.atmosphere_pressure_bar == planet.EARTH_ATMOSPHERE_PRESSURE_BAR
    assert restored.greenhouse_optical_depth == planet.GREENHOUSE_OPTICAL_DEPTH_EARTH
    assert restored.water_inventory_multiplier == 1.0
    assert restored.star_temperature_k == planet.EARTH_SOLAR_TEMP_K
    assert restored.obliquity_wobble_deg == 0.0
    assert restored.obliquity_wobble_period_years == planet.OBLIQUITY_WOBBLE_PERIOD_DEFAULT_YEARS
    assert restored.moon_count == 1
    assert restored.moon_size_earth_moons == 1.0
    assert restored.day_length_hours == planet.EARTH_DAY_HOURS
    assert restored.year_length_earth_years == 1.0
    assert restored.eccentricity == 0.0
    assert restored.perihelion_longitude_deg == planet.EARTH_PERIHELION_LONGITUDE_DEG
    assert restored.reference_water_volume_m3 is None
    assert restored.last_step_years == 0.0


def test_radius_gravity_geometry_and_cap_helpers():
    from app import lithosphere

    earth = _world()
    large = _world(planet_radius_km=2.0 * planet.EARTH_RADIUS_KM)
    dense = _world(surface_gravity_m_s2=2.0 * planet.EARTH_GRAVITY_M_S2)
    light = _world(surface_gravity_m_s2=0.4 * planet.EARTH_GRAVITY_M_S2)
    assert planet.sphere_area_m2(large) / planet.sphere_area_m2(earth) == pytest.approx(4.0, rel=1e-12)
    assert planet.radians_to_km(large, math.radians(10.0)) / planet.radians_to_km(earth, math.radians(10.0)) == pytest.approx(2.0)
    assert planet.interior_depth_m(large, 2_890_000.0) == pytest.approx(5_780_000.0)
    assert planet.relief_ring_rad(large) == planet.relief_ring_rad(earth)
    assert planet.gravity_scale(dense) == pytest.approx(2.0)
    assert planet.crust_cap_gravity_scale(dense) == 0.5
    assert planet.crust_cap_gravity_scale(light) == 2.0
    assert lithosphere.max_crustal_thickness_m(planet.gravity_m_s2(dense)) == pytest.approx(0.5 * lithosphere.MAX_CRUSTAL_THICKNESS_M)
    assert lithosphere.max_mantle_lithosphere_thickness_m(planet.gravity_m_s2(light)) == pytest.approx(2.0 * lithosphere.MAX_MANTLE_LITHOSPHERE_THICKNESS_M)
    assert lithosphere.max_elevation_m(planet.gravity_m_s2(light)) > lithosphere.MAX_ELEVATION_M
    assert lithosphere.MIN_ELEVATION_M == -11_000.0
    # Unit surface area scales R^2 on the shared node-area helper.
    assert lithosphere.node_area_m2(0.01, planet.radius_m(large)) == pytest.approx(
        4.0 * lithosphere.node_area_m2(0.01, planet.radius_m(earth))
    )


def test_orbit_kepler_mean_flux_and_radiative_factor():
    earth = _world()
    assert planet.orbit_mean_flux_factor(earth) == 1.0
    assert planet.annual_mean_solar_multiplier(earth) == 1.0
    assert planet.perihelion_aphelion_flux_ratios(earth) == (1.0, 1.0)
    assert planet.radiative_factor(earth) == 1.0

    ecc_w = _world(eccentricity=0.2, solar_multiplier=1.2)
    expected_factor = 1.0 / math.sqrt(1.0 - 0.2 * 0.2)
    assert planet.orbit_mean_flux_factor(ecc_w) == pytest.approx(expected_factor, rel=1e-12)
    assert planet.annual_mean_solar_multiplier(ecc_w) == pytest.approx(1.2 * expected_factor, rel=1e-12)
    p_ratio, a_ratio = planet.perihelion_aphelion_flux_ratios(ecc_w)
    assert p_ratio == pytest.approx(1.0 / 0.8**2, rel=1e-12)
    assert a_ratio == pytest.approx(1.0 / 1.2**2, rel=1e-12)
    assert planet.radiative_factor(ecc_w) == pytest.approx(
        planet.radiative_factor(earth, solar_multiplier=1.2 * expected_factor), rel=1e-12
    )
    # Upper radiative clip triggers on the Kepler-corrected factor (circular < 1.6, e=0.2 == 1.6).
    circular_near_cap = _world(eccentricity=0.0, solar_multiplier=2.0, greenhouse_optical_depth=2.0)
    ecc_capped = _world(eccentricity=0.2, solar_multiplier=2.0, greenhouse_optical_depth=2.0)
    assert planet.radiative_factor(circular_near_cap, spectral_gain=1.75) < planet.RADIATIVE_FACTOR_MAX
    assert planet.radiative_factor(ecc_capped, spectral_gain=1.75) == planet.RADIATIVE_FACTOR_MAX
    # Eccentricity warning triggers above 0.1 only.
    assert not any("eccentricity" in w.lower() for w in planet.validity_warnings(_world(eccentricity=0.1)))
    assert any("eccentricity" in w.lower() for w in planet.validity_warnings(_world(eccentricity=0.15)))


def test_is_earth_default_ignores_orbit_orientation_when_circular():
    assert planet.is_earth_default(_world(eccentricity=0.0, perihelion_longitude_deg=90.0)) is True
    assert planet.is_earth_default(_world(eccentricity=0.05)) is False
    assert planet.is_earth_default(_world(eccentricity=0.05, perihelion_longitude_deg=90.0)) is False


def test_clamp_field_handles_invalid_and_moon_count_rounding():
    assert planet.clamp_field("eccentricity", -0.5) == 0.0
    assert planet.clamp_field("eccentricity", 0.9) == 0.2
    assert planet.clamp_field("eccentricity", float("nan")) == 0.0
    assert planet.clamp_field("eccentricity", 10**400) == 0.2
    assert planet.clamp_field("eccentricity", -10**400) == 0.0
    assert planet.clamp_field("perihelion_longitude_deg", 400.0) == 360.0
    assert planet.clamp_field("perihelion_longitude_deg", -10.0) == 0.0
    assert planet.clamp_field("perihelion_longitude_deg", 10**400) == 360.0
    assert planet.clamp_field("perihelion_longitude_deg", -10**400) == 0.0
    assert planet.clamp_field("perihelion_longitude_deg", "bad") == 0.0
    assert planet.clamp_field("moon_count", 2.6) == 3
    assert isinstance(planet.clamp_field("moon_count", 2.6), int)
    assert planet.clamp_field("moon_count", 99) == 4


def test_coupled_climate_passes_annual_mean_solar_to_wind_solver(monkeypatch):
    from app.hydroclimate import climate_wind, coupled_climate

    captured: dict[str, float] = {}

    def _fake_winds(*args, **kwargs):
        captured["solar_multiplier"] = kwargs["solar_multiplier"]
        raise RuntimeError("stop after capturing")

    monkeypatch.setattr(climate_wind, "compute_seasonal_winds", _fake_winds)
    monkeypatch.setattr(
        coupled_climate, "_sample_wind_surface",
        lambda _w, grid, _nc: (
            np.zeros(grid.npix),
            np.zeros(grid.npix),
            np.zeros(grid.npix, dtype=bool),
            np.zeros(grid.npix, dtype=np.int32),
            [],
        ),
    )
    world = _world(eccentricity=0.2, solar_multiplier=1.0, simulate_climate_biomes=True)
    target_ocean = np.zeros((18, 36), dtype=bool)
    with pytest.raises(RuntimeError, match="stop after capturing"):
        coupled_climate.SeasonalSurface(world, target_ocean, None)
    assert captured["solar_multiplier"] == pytest.approx(planet.annual_mean_solar_multiplier(world), rel=1e-12)


def test_seasonal_warm_phase_and_quadrant_distinction():
    # Tilt 0: warm season falls exactly at perihelion longitude; 0 and 360 normalize to 0.
    assert float(planet.seasonal_warm_phase_deg(0.0, 0.0, 5.0, 120.0)) == pytest.approx(120.0, abs=1e-9)
    assert float(planet.seasonal_warm_phase_deg(0.0, 0.0, 4.0, 0.0)) == 0.0
    assert float(planet.seasonal_warm_phase_deg(0.0, 0.0, 4.0, 360.0)) == 0.0
    # Zero resultant phasor returns NaN.
    assert math.isnan(float(planet.seasonal_warm_phase_deg(0.0, 0.0, 0.0, 90.0)))
    # e -> 0 tends to 90 deg (north) and 270 deg (south).
    assert float(planet.seasonal_warm_phase_deg(1.0, 10.0, 1e-9, 20.0)) == pytest.approx(90.0, abs=1e-6)
    assert float(planet.seasonal_warm_phase_deg(-1.0, 10.0, 1e-9, 20.0)) == pytest.approx(270.0, abs=1e-6)
    # 0-D scalar inputs work on NumPy 2.x without ArrayType errors.
    a30 = planet.compose_orbital_amplitude(10.0, 4.0, 0.8, math.sin(math.radians(30.0)), 100.0)
    a150 = planet.compose_orbital_amplitude(10.0, 4.0, 0.8, math.sin(math.radians(150.0)), 100.0)
    assert float(a30) == pytest.approx(float(a150), abs=1e-12)
    # Phasor formula matches a numerical harmonic decomposition to 1e-12.
    L = np.linspace(0.0, 2.0 * np.pi, 3600, endpoint=False)
    a_obl, a_ecc, corr, varpi_deg = 12.0, 5.0, 0.75, 117.0
    varpi_r = math.radians(varpi_deg)
    annual = corr * a_obl * np.sin(L) + a_ecc * np.cos(L - varpi_r)
    ortho = math.sqrt(1.0 - corr * corr) * a_obl * np.sin(2.0 * L)
    rms_amp = math.sqrt(2.0 * float(np.mean((annual + ortho) ** 2)))
    assert float(planet.compose_orbital_amplitude(a_obl, a_ecc, corr, math.sin(varpi_r), 100.0)) == pytest.approx(rms_amp, rel=1e-12)
    # 30 deg and 150 deg share sin(varpi) and amplitude, yield distinct warm phases,
    # and round-trip ClimateForcing.eccentricity / perihelion_sin_mean through v5 saves.
    from app.hydroclimate import climate

    w30 = _world(eccentricity=0.1, perihelion_longitude_deg=30.0, simulate_climate_biomes=True)
    w150 = _world(eccentricity=0.1, perihelion_longitude_deg=150.0, simulate_climate_biomes=True)
    climate.publish_climate(w30, climate.compute_climate(w30, 18, 36))
    climate.publish_climate(w150, climate.compute_climate(w150, 18, 36))
    orig_f30, orig_f150 = w30.climate_cache.forcing, w150.climate_cache.forcing
    l30 = persistence.load_world_bytes(persistence.save_world_bytes(w30))
    l150 = persistence.load_world_bytes(persistence.save_world_bytes(w150))
    assert l30.perihelion_longitude_deg == pytest.approx(30.0)
    assert l150.perihelion_longitude_deg == pytest.approx(150.0)
    assert l30.climate_cache is not None and l150.climate_cache is not None
    assert l30.climate_cache.forcing == orig_f30
    assert l150.climate_cache.forcing == orig_f150
    assert l30.climate_cache.forcing.eccentricity == 0.1
    assert l30.climate_cache.forcing.perihelion_sin_mean == pytest.approx(
        l150.climate_cache.forcing.perihelion_sin_mean, abs=1e-12
    )
    p30 = float(planet.seasonal_warm_phase_deg(0.8, 10.0, 4.0, l30.perihelion_longitude_deg))
    p150 = float(planet.seasonal_warm_phase_deg(0.8, 10.0, 4.0, l150.perihelion_longitude_deg))
    assert p30 != pytest.approx(p150)


def test_rotation_belts_scale_and_clip_with_day_length_and_radius():
    assert planet.belt_latitudes(_world()) == (30.0, 60.0)
    assert planet.rotation_scale(_world()) == 1.0
    slow_sub, slow_subp = planet.belt_latitudes(_world(day_length_hours=48.0))
    assert slow_sub == 60.0 and slow_subp == 80.0
    fast_sub, fast_subp = planet.belt_latitudes(_world(day_length_hours=4.0))
    assert fast_sub == 15.0 and fast_subp == 35.0
    bigger_sub, bigger_subp = planet.belt_latitudes(_world(planet_radius_km=2.0 * planet.EARTH_RADIUS_KM))
    assert bigger_sub < 30.0 and bigger_subp < 60.0


def test_star_ice_contrast_and_radiative_overrides():
    assert planet.star_ice_contrast(_world()) == 1.0
    assert planet.star_ice_contrast(_world(star_temperature_k=2500.0)) > 1.0
    assert planet.star_ice_contrast(_world(star_temperature_k=15000.0)) < 1.0
    assert planet.radiative_factor(None, solar_multiplier=2.0) == pytest.approx(2.0**0.25)
    assert planet.radiative_temperature_c(None, 15.0, solar_multiplier=2.0) == pytest.approx(
        (15.0 + 273.15) * 2.0**0.25 - 273.15
    )
    assert planet.scale_radiative_temperature_c(15.0, 1.0) == 15.0
    assert planet.scale_radiative_temperature_c(15.0, 2.0) == pytest.approx(
        (15.0 + 273.15) * 2.0 - 273.15
    )


def test_wobble_small_nonzero_spans_match_analytic_mean():
    base, amp, period = 23.5, 10.0, 41_000.0
    world = _world(axial_tilt_deg=base, obliquity_wobble_deg=amp, obliquity_wobble_period_years=period)
    for t_end, dt in ((20_000.0, 1e-8), (40_999.0, 1e-8), (40_999.0, 1e-6), (20_000.0, 1e-5)):
        span = 2.0 * math.pi * dt / period
        end_phase = 2.0 * math.pi * (t_end % period) / period
        mid_phase = end_phase - 0.5 * span
        expected = base + amp * math.sin(mid_phase) * (math.sin(0.5 * span) / (0.5 * span))
        actual = planet.effective_axial_tilt_deg(world, elapsed_years=t_end, last_step_years=dt)
        assert actual == pytest.approx(expected, abs=1e-6)


# --- Issue #1287: hydrostatic reference atmosphere ---


def test_hydrostatic_atmosphere_keeps_the_earth_literals():
    earth = planet.hydrostatic_atmosphere(planet.EARTH_ATMOSPHERE_PRESSURE_BAR, planet.EARTH_GRAVITY_M_S2)
    assert earth.is_earth
    assert earth.pressure_pa == 101325.0
    assert earth.density_kg_m3 == 1.2
    assert earth.active_mass_kg_m2(4059.9) == 1.2 * 4059.9
    # Earth keeps accepting the deeper diagnostic columns that predate the calibration.
    assert earth.active_mass_kg_m2(12_000.0) == 1.2 * 12_000.0


@pytest.mark.parametrize("pressure_bar", [0.05, 0.5, 2.0, 10.0])
@pytest.mark.parametrize("gravity", [1.962, 9.81, 29.43])
def test_hydrostatic_atmosphere_obeys_the_gas_and_barometric_laws(pressure_bar, gravity):
    atmosphere = planet.hydrostatic_atmosphere(pressure_bar, gravity)
    temperature = planet.REFERENCE_AIR_TEMPERATURE_K
    rd = planet.DRY_AIR_GAS_CONSTANT_J_KG_K
    assert temperature == pytest.approx(294.156, abs=1e-3)
    assert atmosphere.density_kg_m3 == pytest.approx(pressure_bar * 1e5 / (rd * temperature), rel=1e-12)
    assert atmosphere.scale_height_m == pytest.approx(rd * temperature / gravity, rel=1e-12)
    assert atmosphere.pressure_at_pa(0.0) == atmosphere.pressure_pa
    assert atmosphere.pressure_at_pa(atmosphere.scale_height_m) == pytest.approx(
        atmosphere.pressure_pa / np.e, rel=1e-12,
    )
    total = atmosphere.pressure_pa / gravity
    assert 0.0 < atmosphere.active_mass_kg_m2(4059.9) <= total
    # A thin layer holds the surface density times its depth.
    assert atmosphere.active_mass_kg_m2(1e-3) == pytest.approx(
        pressure_bar * 1e5 / 101325.0 * 1.2 * 1e-3, rel=1e-5,
    )


def test_active_air_mass_is_continuous_at_earth_and_falls_with_gravity():
    earth_mass = 1.2 * 4059.9
    near = planet.HydrostaticAtmosphere(101325.0, np.nextafter(9.81, 10.0))
    assert near.active_mass_kg_m2(4059.9) == pytest.approx(earth_mass, rel=1e-12)
    masses = [planet.hydrostatic_atmosphere(1.01325, g).active_mass_kg_m2(4059.9)
              for g in (1.962, 9.81, 29.43)]
    assert masses == sorted(masses, reverse=True)


@pytest.mark.parametrize("pressure_pa, gravity", [(0.0, 9.81), (-1.0, 9.81), (float("nan"), 9.81),
                                                  (101325.0, 0.0), (101325.0, float("inf"))])
def test_hydrostatic_atmosphere_rejects_unphysical_inputs(pressure_pa, gravity):
    with pytest.raises(ValueError):
        planet.HydrostaticAtmosphere(pressure_pa, gravity)


@pytest.mark.parametrize("depth", [0.0, -1.0, float("nan"), 8700.0, 12_000.0])
def test_active_air_mass_rejects_depths_outside_the_calibration(depth):
    with pytest.raises(ValueError, match="mixing_depth_m"):
        planet.hydrostatic_atmosphere(2.0, 9.81).active_mass_kg_m2(depth)


@pytest.mark.parametrize("depth", [0.0, -1.0, float("nan"), float("inf")])
def test_earth_air_column_rejects_nonpositive_and_nonfinite_depths(depth):
    earth = planet.hydrostatic_atmosphere(1.01325, 9.81)
    with pytest.raises(ValueError, match="mixing_depth_m"):
        earth.active_mass_kg_m2(depth)
    assert earth.active_mass_kg_m2(12_000.0) == 1.2 * 12_000.0


@pytest.mark.parametrize("height", [-1.0, float("nan"), float("inf"), float("-inf")])
def test_barometric_pressure_rejects_invalid_heights(height):
    with pytest.raises(ValueError, match="height_m"):
        planet.hydrostatic_atmosphere(2.0, 9.81).pressure_at_pa(height)


def test_erosion_gravity_scale_earth_and_anchors():
    assert planet.erosion_gravity_scale(None) == 1.0
    assert planet.erosion_gravity_scale(_world(surface_gravity_m_s2=planet.EARTH_GRAVITY_M_S2)) == 1.0
    for g_ratio in (0.4, 1.0, 2.0, 3.0):
        w = _world(surface_gravity_m_s2=g_ratio * planet.EARTH_GRAVITY_M_S2)
        assert planet.erosion_gravity_scale(w) == pytest.approx(g_ratio, rel=1e-12)
