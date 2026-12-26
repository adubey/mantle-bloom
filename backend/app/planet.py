"""Per-world planetary parameters and their pure physical helper functions (RFC 0025).

All Earth defaults live here as canonical constants; existing module constants stay as
compatibility re-exports for callers that have no `World`. Every helper short-circuits at
the exact Earth default so an old save or a default world remains bit-identical.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import math
from typing import TYPE_CHECKING

import numpy as np

if TYPE_CHECKING:
    from .world import World

# Canonical Earth reference values (RFC 0025 §0/§10).
EARTH_RADIUS_KM = 6371.0
EARTH_RADIUS_M = EARTH_RADIUS_KM * 1000.0
EARTH_GRAVITY_M_S2 = 9.81
EARTH_DAY_HOURS = 23.9345  # sidereal
EARTH_YEAR_DAYS = 365.25
EARTH_PERIHELION_LONGITUDE_DEG = 282.9
ORBIT_ECCENTRICITY_WARNING_THRESHOLD = 0.1
EARTH_SOLAR_TEMP_K = 5772.0
GREENHOUSE_OPTICAL_DEPTH_EARTH = 0.62
EARTH_OCEAN_VOLUME_M3 = 1.3324e18
EARTH_ATMOSPHERE_PRESSURE_BAR = 1.01325
EARTH_MOON_RADIUS_RATIO = 1.0
EARTH_MOON_DISTANCE_KM = 384_400.0
MOON_GM_M3_S2 = 4.9028e12  # JPL DE440, Earth's Moon (#1289).
OBLIQUITY_WOBBLE_PERIOD_DEFAULT_YEARS = 41_000.0
EARTH_OBLIQUITY_WOBBLE_PRESET_DEG = 1.2

# Physical constants used by the derived diagnostics.
GRAVITATIONAL_CONSTANT_M3_KG_S2 = 6.67430e-11
EARTH_MASS_KG = 5.9722e24
WATER_TRIPLE_POINT_BAR = 0.006113

# Radiative/greenhouse/star design choices (RFC 0025 §2/§4/§10).
RADIATIVE_FACTOR_MIN = 0.35
RADIATIVE_FACTOR_MAX = 1.6
STAR_SPLIT_WAVELENGTH_M = 700e-9
STAR_SHORT_ABSORB = 0.70
STAR_LONG_ABSORB = 0.55
ICE_SHORT_ABSORB = 0.15
ICE_LONG_ABSORB = 0.45
SPECTRAL_GAIN_RANGE = (0.75, 1.25)
ICE_CONTRAST_RANGE = (0.75, 1.25)
PLANCK_H_J_S = 6.62607015e-34
SPEED_OF_LIGHT_M_S = 299792458.0
BOLTZMANN_K_J_K = 1.380649e-23

# Pressure seasonal-damping proxy (RFC 0025 §2/§10).
PRESSURE_SEASONAL_DAMPING_EXPONENT = 0.15
PRESSURE_FACTOR_RANGE = (0.5, 2.0)

# Moons/tides (RFC 0025 §6/§10).
TIDAL_EROSION_GAIN = 0.5
TIDAL_EROSION_FACTOR_RANGE = (0.25, 4.0)

# Year-length single-pole response (RFC 0025 §8/§10).
YEAR_TAU_LAND_YEARS = 0.05
YEAR_TAU_OCEAN_YEARS = 0.5

# Legacy per-solver Earth rotation constants kept for exact default parity (RFC 0025 §7).
LEGACY_OMEGA_RAD_S = {
    "wind": 7.2921e-5,
    "fluid": 7.292e-5,
}

# Implied bulk-density validity window, in Earth mean densities (RFC 0025 §0).
DENSITY_WARNING_RANGE = (0.3, 3.0)

# Inclusive supported ranges for the scalar controls (RFC 0025 §0).
FIELD_BOUNDS: dict[str, tuple[float, float]] = {
    "planet_radius_km": (0.4 * EARTH_RADIUS_KM, 2.5 * EARTH_RADIUS_KM),
    "surface_gravity_m_s2": (0.2 * EARTH_GRAVITY_M_S2, 3.0 * EARTH_GRAVITY_M_S2),
    "atmosphere_pressure_bar": (0.05, 10.0),
    "greenhouse_optical_depth": (0.0, 2.0),
    "water_inventory_multiplier": (0.0, 5.0),
    "star_temperature_k": (2500.0, 15000.0),
    "solar_multiplier": (0.25, 2.0),
    "obliquity_wobble_deg": (0.0, 30.0),
    "obliquity_wobble_period_years": (1000.0, 1_000_000.0),
    "moon_count": (0, 4),
    "moon_size_earth_moons": (0.0, 2.0),
    "moon_distance_km": (0.5 * EARTH_MOON_DISTANCE_KM, 2.0 * EARTH_MOON_DISTANCE_KM),
    "moon_wobble_coupling": (0.0, 1.0),
    "day_length_hours": (4.0, 240.0),
    "year_length_earth_years": (0.1, 20.0),
    "eccentricity": (0.0, 0.2),
    "perihelion_longitude_deg": (0.0, 360.0),
}


@dataclass(frozen=True)
class StarSpectrum:
    """Full-spectrum two-band blackbody proxy for a star of the given effective temperature."""

    short_fraction: float
    long_fraction: float
    rgb: tuple[int, int, int]
    spectral_gain: float
    ice_contrast: float


def _field(world: "World | None", name: str, default: float) -> float:
    return default if world is None else float(getattr(world, name, default))


# Keep the original water bootstrap switch independent of later forcing controls (#1289).
BOOTSTRAP_DEFAULT_FIELDS: tuple[tuple[str, float], ...] = (
    ("planet_radius_km", EARTH_RADIUS_KM),
    ("surface_gravity_m_s2", EARTH_GRAVITY_M_S2),
    ("atmosphere_pressure_bar", EARTH_ATMOSPHERE_PRESSURE_BAR),
    ("greenhouse_optical_depth", GREENHOUSE_OPTICAL_DEPTH_EARTH),
    ("water_inventory_multiplier", 1.0),
    ("solar_multiplier", 1.0),
    ("star_temperature_k", EARTH_SOLAR_TEMP_K),
    ("obliquity_wobble_deg", 0.0),
    ("obliquity_wobble_period_years", OBLIQUITY_WOBBLE_PERIOD_DEFAULT_YEARS),
    ("moon_count", 1),
    ("moon_size_earth_moons", 1.0),
    ("day_length_hours", EARTH_DAY_HOURS),
    ("year_length_earth_years", 1.0),
    ("eccentricity", 0.0),
    ("perihelion_longitude_deg", EARTH_PERIHELION_LONGITUDE_DEG),
)


EARTH_DEFAULT_FIELDS = BOOTSTRAP_DEFAULT_FIELDS + (
    ("moon_distance_km", EARTH_MOON_DISTANCE_KM),
    ("moon_wobble_coupling", 0.0),
)

# Fields that only affect a planet when eccentricity > 0. Ignoring them on circular orbits
# avoids sending `e == 0` worlds down non-default bootstrap paths (#1290).
_ORBIT_ORIENTATION_FIELDS = frozenset(("perihelion_longitude_deg", "precession_period_years"))


def is_earth_default(world: "World | None", *, fields=EARTH_DEFAULT_FIELDS) -> bool:
    """True when the selected planet parameters equal their exact Earth defaults.

    Ignores `perihelion_longitude_deg` and `precession_period_years` on circular orbits
    (`eccentricity == 0`), where orientation has no physical effect (#1290).
    """
    if world is None:
        return True
    circular = float(getattr(world, "eccentricity", 0.0)) == 0.0
    for name, default in fields:
        if circular and name in _ORBIT_ORIENTATION_FIELDS:
            continue
        if float(getattr(world, name, default)) != float(default):
            return False
    return True


def uses_legacy_shoreline_datum(world: "World | None") -> bool:
    """True only when geometry and water inventory are exact Earth defaults.

    Pre-RFC erosion measured marine depth and the coastal band from 0 m; keeping that datum
    only for Earth geometry/water preserves G0 parity without letting unrelated forcing
    controls (moon count, day length, star, etc.) move the coastal/marine band. Making the
    actual shoreline datum unconditional is a follow-up with an accepted parity break.
    """
    if world is None:
        return True
    return (
        float(getattr(world, "planet_radius_km", EARTH_RADIUS_KM)) == EARTH_RADIUS_KM
        and float(getattr(world, "surface_gravity_m_s2", EARTH_GRAVITY_M_S2)) == EARTH_GRAVITY_M_S2
        and float(getattr(world, "water_inventory_multiplier", 1.0)) == 1.0
    )


def shoreline_datum_m(world: "World | None") -> float:
    """Elevation datum for coastal/marine depth processes (0 m legacy Earth, else sea level)."""
    if uses_legacy_shoreline_datum(world):
        return 0.0
    return float(getattr(world, "sea_level_m", 0.0))


def radius_km(world: "World | None" = None) -> float:
    """The world's mean radius in km (Earth default when no world is supplied)."""
    return _field(world, "planet_radius_km", EARTH_RADIUS_KM)


def radius_m(world: "World | None" = None) -> float:
    """The world's mean radius in metres."""
    return radius_km(world) * 1000.0


def gravity_m_s2(world: "World | None" = None) -> float:
    """The world's surface gravity in m/s²."""
    return _field(world, "surface_gravity_m_s2", EARTH_GRAVITY_M_S2)


def radius_m_from_km(radius_km_value: float) -> float:
    """Convert a radius in km to metres (used while a world is still being built)."""
    return float(radius_km_value) * 1000.0


def sphere_area_m2(world: "World | None" = None) -> float:
    """Surface area of the world's sphere in m²."""
    return 4.0 * math.pi * radius_m(world) ** 2


def radians_to_km(world: "World | None", radians: float) -> float:
    """Physical distance in km of an angular span on this world."""
    return float(radians) * radius_km(world)


# Fixed angular footprint of the 500 km Earth reference ring (RFC 0025 §1): the sampling
# ring keeps the same angular fraction of the circumference on every planet radius.
RELIEF_RING_REFERENCE_KM = 500.0
RELIEF_RING_RAD = RELIEF_RING_REFERENCE_KM * 1000.0 / EARTH_RADIUS_M


def relief_ring_rad(world: "World | None" = None) -> float:
    """Angular radius of the wind solver's terrain-relief sampling ring."""
    return RELIEF_RING_RAD


def interior_depth_m(world: "World | None", earth_depth_m: float) -> float:
    """Scale an Earth reference interior depth by the world's radius ratio."""
    return float(earth_depth_m) * (radius_km(world) / EARTH_RADIUS_KM)


def gravity_scale(world: "World | None" = None) -> float:
    """Surface gravity relative to Earth's."""
    return gravity_m_s2(world) / EARTH_GRAVITY_M_S2


def crust_cap_gravity_scale(world: "World | None" = None) -> float:
    """Multiplier on crustal/mantle thickness caps: clip(g_earth / g, 0.5, 2.0)."""
    return float(min(max(EARTH_GRAVITY_M_S2 / gravity_m_s2(world), 0.5), 2.0))


def angular_velocity_rad_s(world: "World | None", solver: str = "wind") -> float:
    """Rotation rate Ω in rad/s for a named solver.

    The exact Earth sidereal day short-circuits to that site's legacy constant so Earth
    defaults stay bit-identical (the wind and fluid solvers historically used slightly
    different literals).
    """
    if solver not in LEGACY_OMEGA_RAD_S:
        raise ValueError(f"unknown solver {solver!r}; choices are {tuple(LEGACY_OMEGA_RAD_S)}")
    hours = _field(world, "day_length_hours", EARTH_DAY_HOURS)
    if hours == EARTH_DAY_HOURS:
        return LEGACY_OMEGA_RAD_S[solver]
    if not math.isfinite(hours) or hours <= 0.0:
        raise ValueError(f"day_length_hours must be finite and positive, got {hours}")
    return 2.0 * math.pi / (hours * 3600.0)


def _resolve_spectral_gain(world: "World | None", spectral_gain: float | None) -> float:
    if spectral_gain is not None:
        return spectral_gain
    star_temperature = _field(world, "star_temperature_k", EARTH_SOLAR_TEMP_K)
    return star_spectrum(star_temperature).spectral_gain


def _resolve_eccentricity(world: "World | None", eccentricity: float | None) -> float:
    ecc = _field(world, "eccentricity", 0.0) if eccentricity is None else float(eccentricity)
    if ecc == 0.0:
        return 0.0
    if not math.isfinite(ecc) or ecc < 0.0 or ecc >= 1.0:
        raise ValueError(f"eccentricity must be finite and in [0, 1), got {ecc}")
    return ecc


def orbit_mean_flux_factor(
    world: "World | None" = None,
    *,
    eccentricity: float | None = None,
) -> float:
    """Keplerian annual-mean flux factor 1 / sqrt(1 - e²) relative to semi-major axis (#1290)."""
    ecc = _resolve_eccentricity(world, eccentricity)
    if ecc == 0.0:
        return 1.0
    return 1.0 / math.sqrt(1.0 - ecc * ecc)


def annual_mean_solar_multiplier(world: "World | None") -> float:
    """Annual-mean bolometric flux ratio including Kepler's 1 / sqrt(1 - e²) factor (#1290)."""
    solar = _field(world, "solar_multiplier", 1.0)
    ecc = _field(world, "eccentricity", 0.0)
    if ecc == 0.0:
        return solar
    return solar * orbit_mean_flux_factor(eccentricity=ecc)


@dataclass(frozen=True)
class OrbitSeason:
    """Minimal orbit-season forcing consumed by seasonal amplitude calculations (#1290)."""

    eccentricity: float
    perihelion_sin_mean: float


def perihelion_sin_mean(world: "World | None") -> float:
    """Step-averaged sin(perihelion longitude); fixed at instantaneous angle until M4."""
    ecc = _field(world, "eccentricity", 0.0)
    if ecc == 0.0:
        return 0.0
    lon = _field(world, "perihelion_longitude_deg", EARTH_PERIHELION_LONGITUDE_DEG)
    return math.sin(math.radians(lon))


def orbit_season(world: "World | None") -> OrbitSeason | None:
    """Return `OrbitSeason` for eccentric worlds, or `None` on exact circular orbits."""
    ecc = _field(world, "eccentricity", 0.0)
    if ecc == 0.0:
        return None
    return OrbitSeason(eccentricity=ecc, perihelion_sin_mean=perihelion_sin_mean(world))


def compose_orbital_amplitude(
    a_obl: np.ndarray,
    a_ecc: np.ndarray,
    corr: np.ndarray,
    perihelion_sin: float,
    max_amplitude_c: float | np.ndarray,
) -> np.ndarray:
    """Combine obliquity and eccentric seasonal amplitudes via one annual-phasor rule (#1290).

    `A_raw = sqrt(A_obl² + A_ecc² + 2 * corr * A_obl * A_ecc * sin(ϖ))`, clipped to
    `max_amplitude_c` so the eccentric term never pushes the global cold extreme below the
    tilt-only envelope. At the equator (`corr == 0`) the two components are orthogonal and add
    in quadrature; across the equator the result is continuous because `corr` is continuous.
    """
    a_obl_arr = np.asarray(a_obl, dtype=float)
    a_ecc_arr = np.asarray(a_ecc, dtype=float)
    corr_arr = np.asarray(corr, dtype=float)
    cap_arr = np.asarray(max_amplitude_c, dtype=float)
    shape = np.broadcast_shapes(a_obl_arr.shape, a_ecc_arr.shape, corr_arr.shape, cap_arr.shape)
    if shape == ():
        obl_s = float(a_obl_arr)
        ecc_s = float(a_ecc_arr)
        corr_s = float(corr_arr)
        sq_s = max(obl_s * obl_s + ecc_s * ecc_s + 2.0 * perihelion_sin * corr_s * obl_s * ecc_s, 0.0)
        return np.asarray(min(math.sqrt(sq_s), float(cap_arr)), dtype=float)
    sq = np.empty(shape, dtype=float)
    tmp = np.empty(shape, dtype=float)
    np.square(a_obl_arr, out=sq)
    np.square(a_ecc_arr, out=tmp)
    sq += tmp
    np.multiply(a_obl_arr, a_ecc_arr, out=tmp)
    tmp *= corr_arr
    tmp *= 2.0 * perihelion_sin
    sq += tmp
    del tmp
    np.maximum(sq, 0.0, out=sq)
    np.sqrt(sq, out=sq)
    return np.minimum(sq, cap_arr, out=sq)


def seasonal_warm_phase_deg(
    corr: float | np.ndarray,
    a_obl: float | np.ndarray,
    a_ecc: float | np.ndarray,
    perihelion_longitude_deg: float,
) -> np.ndarray:
    """Diagnostic instantaneous solar longitude (deg in [0, 360)) of the peak warm season (#1290).

    Takes the instantaneous perihelion longitude (never a step-averaged sine). Returns NaN
    where the annual phasor vanishes (for example, the equator on a circular orbit).
    """
    lon_r = math.radians(float(perihelion_longitude_deg))
    c_arr = np.asarray(corr, dtype=float)
    obl_arr = np.asarray(a_obl, dtype=float)
    ecc_arr = np.asarray(a_ecc, dtype=float)
    sin_term = c_arr * obl_arr + ecc_arr * math.sin(lon_r)
    cos_term = ecc_arr * math.cos(lon_r)
    mag = np.hypot(sin_term, cos_term)
    angle = np.degrees(np.arctan2(sin_term, cos_term)) % 360.0
    angle = np.where(angle >= 360.0, 0.0, angle)
    return np.where(mag > 1e-12, angle, np.nan)


def perihelion_aphelion_flux_ratios(
    world: "World | None" = None,
    *,
    eccentricity: float | None = None,
) -> tuple[float, float]:
    """(perihelion, aphelion) flux relative to semi-major-axis flux: 1 / (1 ∓ e)² (#1290)."""
    ecc = _resolve_eccentricity(world, eccentricity)
    if ecc == 0.0:
        return 1.0, 1.0
    return 1.0 / (1.0 - ecc) ** 2, 1.0 / (1.0 + ecc) ** 2


def radiative_factor(
    world: "World | None",
    spectral_gain: float | None = None,
    *,
    solar_multiplier: float | None = None,
    greenhouse_optical_depth: float | None = None,
) -> float:
    """Bounded fourth-root radiative/greenhouse/star factor (RFC 0025 §2)."""
    solar = annual_mean_solar_multiplier(world) if solar_multiplier is None else float(solar_multiplier)
    tau = (
        _field(world, "greenhouse_optical_depth", GREENHOUSE_OPTICAL_DEPTH_EARTH)
        if greenhouse_optical_depth is None
        else float(greenhouse_optical_depth)
    )
    gain = _resolve_spectral_gain(world, spectral_gain)
    if not all(math.isfinite(v) for v in (solar, tau, gain)):
        raise ValueError("radiative forcing inputs must be finite")
    if solar < 0.0 or tau < 0.0 or gain < 0.0:
        raise ValueError("radiative forcing inputs must be nonnegative")
    if solar == 1.0 and tau == GREENHOUSE_OPTICAL_DEPTH_EARTH and gain == 1.0:
        return 1.0
    flux_ratio = solar * gain
    greenhouse_ratio = (1.0 + tau) / (1.0 + GREENHOUSE_OPTICAL_DEPTH_EARTH)
    factor = (flux_ratio**0.25) * (greenhouse_ratio**0.25)
    return float(min(max(factor, RADIATIVE_FACTOR_MIN), RADIATIVE_FACTOR_MAX))


def scale_radiative_temperature_c(calibrated_c, factor: float):
    """Apply a precomputed radiative factor in Kelvin, short-circuiting at exactly 1.0."""
    if factor == 1.0:
        return calibrated_c
    return (calibrated_c + 273.15) * factor - 273.15


def radiative_temperature_c(
    world: "World | None",
    calibrated_c,
    spectral_gain: float | None = None,
    *,
    solar_multiplier: float | None = None,
    greenhouse_optical_depth: float | None = None,
):
    """Scale a calibrated sea-level temperature in Celsius through the shared helper.

    The Kelvin conversion happens before scaling and lapse-rate cooling is applied by the
    caller afterwards, so the lapse rate is not spuriously scaled. At the exact Earth
    default the input is returned unchanged. An omitted `spectral_gain` uses the world's
    star colour gain, so callers cannot silently drop `star_temperature_k`.
    """
    factor = radiative_factor(
        world,
        spectral_gain=spectral_gain,
        solar_multiplier=solar_multiplier,
        greenhouse_optical_depth=greenhouse_optical_depth,
    )
    return scale_radiative_temperature_c(calibrated_c, factor)


@lru_cache(maxsize=64)
def _blackbody_short_fraction(star_temperature_k: float) -> float:
    """Fraction of total blackbody power emitted below `STAR_SPLIT_WAVELENGTH_M`."""
    if not math.isfinite(star_temperature_k) or star_temperature_k <= 0.0:
        raise ValueError(f"star_temperature_k must be finite and positive, got {star_temperature_k}")
    x_split = PLANCK_H_J_S * SPEED_OF_LIGHT_M_S / (
        STAR_SPLIT_WAVELENGTH_M * BOLTZMANN_K_J_K * star_temperature_k
    )
    # ∫_x0^∞ x^3/(e^x - 1) dx / (π^4/15). SciPy is already a backend dependency.
    from scipy.integrate import quad

    def integrand(x: float) -> float:
        # Beyond x ~ 700 the Planck tail is below double-precision underflow.
        return 0.0 if x > 700.0 else x**3 / math.expm1(x)

    integral, _ = quad(integrand, x_split, np.inf, epsabs=1e-13, epsrel=1e-12, limit=200)
    total = math.pi**4 / 15.0
    return float(min(max(integral / total, 0.0), 1.0))


def _blackbody_rgb(star_temperature_k: float) -> tuple[int, int, int]:
    """Approximate sRGB swatch for a blackbody temperature (Tanner Helland fit)."""
    t = min(max(star_temperature_k / 100.0, 10.0), 400.0)
    if t <= 66.0:
        r = 255.0
        g = 99.4708025861 * math.log(t) - 161.1195681661
    else:
        r = 329.698727446 * (t - 60.0) ** -0.1332047592
        g = 288.1221695283 * (t - 60.0) ** -0.0755148492
    if t >= 66.0:
        b = 255.0
    elif t <= 19.0:
        b = 0.0
    else:
        b = 138.5177312231 * math.log(t - 10.0) - 305.0447927307
    return tuple(int(round(min(max(v, 0.0), 255.0))) for v in (r, g, b))


def _clipped_ratio(value: float, bounds: tuple[float, float]) -> float:
    return float(min(max(value, bounds[0]), bounds[1]))


@lru_cache(maxsize=64)
def star_spectrum(star_temperature_k: float) -> StarSpectrum:
    """Full-spectrum Planck split at 700 nm, RGB swatch, global gain and ice contrast."""
    if not math.isfinite(star_temperature_k) or star_temperature_k <= 0.0:
        raise ValueError(f"star_temperature_k must be finite and positive, got {star_temperature_k}")
    short = _blackbody_short_fraction(star_temperature_k)
    long = 1.0 - short
    if star_temperature_k == EARTH_SOLAR_TEMP_K:
        spectral_gain = 1.0
        ice_contrast = 1.0
    else:
        short_sun = _blackbody_short_fraction(EARTH_SOLAR_TEMP_K)
        long_sun = 1.0 - short_sun
        absorbed = STAR_SHORT_ABSORB * short + STAR_LONG_ABSORB * long
        absorbed_sun = STAR_SHORT_ABSORB * short_sun + STAR_LONG_ABSORB * long_sun
        ice_absorbed = ICE_SHORT_ABSORB * short + ICE_LONG_ABSORB * long
        ice_absorbed_sun = ICE_SHORT_ABSORB * short_sun + ICE_LONG_ABSORB * long_sun
        spectral_gain = _clipped_ratio(absorbed / absorbed_sun, SPECTRAL_GAIN_RANGE)
        ice_contrast = _clipped_ratio(ice_absorbed / ice_absorbed_sun, ICE_CONTRAST_RANGE)
    return StarSpectrum(
        short_fraction=short,
        long_fraction=long,
        rgb=_blackbody_rgb(star_temperature_k),
        spectral_gain=spectral_gain,
        ice_contrast=ice_contrast,
    )


def spectral_gains(star_temperature_k: float) -> tuple[float, float]:
    """(global spectral_gain, ice_contrast) for a star temperature."""
    spectrum = star_spectrum(star_temperature_k)
    return spectrum.spectral_gain, spectrum.ice_contrast


def star_rgb(star_temperature_k: float) -> tuple[int, int, int]:
    """The UI swatch RGB for a star temperature."""
    return star_spectrum(star_temperature_k).rgb


def pressure_factor(world: "World | None") -> float:
    """Bounded atmospheric heat-capacity damping of seasonal temperature amplitude."""
    pressure = _field(world, "atmosphere_pressure_bar", EARTH_ATMOSPHERE_PRESSURE_BAR)
    if not math.isfinite(pressure) or pressure <= 0.0:
        raise ValueError(f"atmosphere_pressure_bar must be finite and positive, got {pressure}")
    if pressure == EARTH_ATMOSPHERE_PRESSURE_BAR:
        return 1.0
    factor = (pressure / EARTH_ATMOSPHERE_PRESSURE_BAR) ** (-PRESSURE_SEASONAL_DAMPING_EXPONENT)
    return float(min(max(factor, PRESSURE_FACTOR_RANGE[0]), PRESSURE_FACTOR_RANGE[1]))


def tidal_index(world: "World | None") -> float:
    """Aligned equal-density moons, normalised to Earth's lunar tidal potential (#1289)."""
    count = _field(world, "moon_count", 1.0)
    size = _field(world, "moon_size_earth_moons", EARTH_MOON_RADIUS_RATIO)
    distance = _field(world, "moon_distance_km", EARTH_MOON_DISTANCE_KM)
    validate_field("moon_count", count)
    validate_field("moon_size_earth_moons", size)
    validate_field("moon_distance_km", distance)
    return count * size**3 * (EARTH_MOON_DISTANCE_KM / distance)**3


def tidal_range_m(world: "World | None") -> float:
    """Ideal lunar high minus low water. The degree-two potential spans 1 to -1/2."""
    distance_m = EARTH_MOON_DISTANCE_KM * 1000.0
    return 1.5 * MOON_GM_M3_S2 * radius_m(world)**2 * tidal_index(world) / (
        gravity_m_s2(world) * distance_m**3
    )


def tidal_erosion_factor(tidal_index_value: float) -> float:
    """Coastal wave-erosion multiplier from the tidal index (RFC 0025 §6).

    The 0.25 floor is a safety bound; over the supported range the reachable minimum is
    0.5 on a moonless world (residual swell). Close moons reach the 4× cap at T = 127.
    """
    t = float(tidal_index_value)
    if not math.isfinite(t) or t < 0.0:
        raise ValueError(f"tidal index must be finite and nonnegative, got {tidal_index_value}")
    if t == 1.0:
        return 1.0
    raw = 1.0 + TIDAL_EROSION_GAIN * (math.log1p(t) / math.log1p(1.0) - 1.0)
    return float(min(max(raw, TIDAL_EROSION_FACTOR_RANGE[0]), TIDAL_EROSION_FACTOR_RANGE[1]))


_TWO_PI = 2.0 * math.pi


def _tilt_at(base_deg: float, amplitude_deg: float, period_years: float, time_years: float) -> float:
    raw = base_deg + amplitude_deg * math.sin(_TWO_PI * time_years / period_years)
    return min(max(raw, 0.0), 90.0)


def _threshold_phases(base: float, amplitude: float, threshold: float) -> list[float]:
    ratio = (threshold - base) / amplitude
    if ratio < -1.0 or ratio > 1.0:
        return []
    first = math.asin(ratio)
    return [first % _TWO_PI, (math.pi - first) % _TWO_PI]


def _clipped_sine_integral_short(base: float, amplitude: float, theta_a: float, length: float) -> float:
    """Exact ∫ clip(base + amplitude·sin θ, 0, 90) dθ over a length up to one period."""
    if length <= 0.0:
        return 0.0
    end = theta_a + length
    offsets = [0.0, length]
    for threshold in (0.0, 90.0):
        for phase in _threshold_phases(base, amplitude, threshold):
            k0 = math.floor(theta_a / _TWO_PI)
            k1 = math.ceil(end / _TWO_PI)
            for k in range(k0, k1 + 1):
                offset = phase + k * _TWO_PI - theta_a
                if 0.0 < offset < length:
                    offsets.append(offset)
    offsets.sort()
    total = 0.0
    for lo, hi in zip(offsets, offsets[1:]):
        delta = hi - lo
        if delta <= 0.0:
            continue
        mid = theta_a + 0.5 * (lo + hi)
        value = base + amplitude * math.sin(mid)
        if value <= 0.0:
            continue
        if value >= 90.0:
            total += 90.0 * delta
        else:
            # Stable identity for cos(lo) - cos(hi): avoids cancellation for tiny spans.
            total += base * delta + amplitude * 2.0 * math.sin(mid) * math.sin(0.5 * delta)
    return total


def _clipped_sine_integral(base: float, amplitude: float, theta_a: float, theta_b: float) -> float:
    """Integral over arbitrary phases, splitting into complete periods plus a residual."""
    if theta_b <= theta_a:
        return 0.0
    span = theta_b - theta_a
    cycles = int(span // _TWO_PI)
    residual = span - cycles * _TWO_PI
    total = cycles * _clipped_sine_integral_short(base, amplitude, 0.0, _TWO_PI)
    if residual > 0.0:
        start = theta_a % _TWO_PI
        if start > math.pi:
            start -= _TWO_PI
        total += _clipped_sine_integral_short(base, amplitude, start, residual)
    return total


def effective_wobble(world: "World | None") -> tuple[float, float]:
    """Return amplitude in degrees and period in Earth years, leaving the controls intact."""
    amplitude = _field(world, "obliquity_wobble_deg", 0.0)
    period = _field(world, "obliquity_wobble_period_years", OBLIQUITY_WOBBLE_PERIOD_DEFAULT_YEARS)
    coupling = _field(world, "moon_wobble_coupling", 0.0)
    if coupling == 0.0:
        return amplitude, period
    validate_field("moon_wobble_coupling", coupling)
    # Exploratory response, not a resonance model (#1289). Centre on Earth and limit
    # both shifts to 50% even for very strong tides. Use raw forcing, never capped erosion.
    tidal = tidal_index(world)
    scale = 1.0 + 0.5 * coupling * (1.0 - tidal) / (1.0 + tidal)
    return amplitude * scale, period * scale


def effective_axial_tilt_deg(
    world: "World | None",
    elapsed_years: float | None = None,
    last_step_years: float | None = None,
) -> float:
    """Obliquity at `elapsed_years`, averaged over the last step with complete-period splitting.

    The clipped sinusoid is integrated analytically (complete periods plus a residual) rather
    than by fixed midpoint samples: RFC 0025 §5's midpoint prescription biases a half cycle by
    ~0.0167 × amplitude (about 0.08° at 5° amplitude), which cannot meet G2's 1e-6 quadrature
    tolerance (PR #1284 review).
    """
    base = _field(world, "axial_tilt_deg", 23.5)
    amplitude, period = effective_wobble(world)
    t = _field(world, "elapsed_years", 0.0) if elapsed_years is None else float(elapsed_years)
    dt = _field(world, "last_step_years", 0.0) if last_step_years is None else float(last_step_years)
    if not all(math.isfinite(v) for v in (base, amplitude, period, t, dt)):
        raise ValueError("obliquity parameters must be finite")
    if amplitude < 0.0 or period <= 0.0 or dt < 0.0:
        raise ValueError("wobble amplitude and dt must be nonnegative, period positive")
    if amplitude == 0.0:
        return base
    if dt == 0.0:
        return _tilt_at(base, amplitude, period, t)
    span = _TWO_PI * dt / period
    # Tiny spans change the tilt by at most amplitude * span; below this bound the
    # midpoint tilt is exact to well under G2's 1e-6 deg tolerance even at clipping corners.
    if span <= 1e-8:
        return _tilt_at(base, amplitude, period, t - 0.5 * dt)
    end_phase = _TWO_PI * (t % period) / period
    start_phase = end_phase - span
    integral = _clipped_sine_integral(base, amplitude, start_phase, start_phase + span)
    return float(integral / span)


def year_seasonal_factor(world: "World | None", surface: str = "land") -> float:
    """Saturating single-pole seasonal response R(P, tau) for land or ocean (RFC 0025 §8)."""
    if surface not in ("land", "ocean"):
        raise ValueError(f"surface must be 'land' or 'ocean', got {surface!r}")
    period = _field(world, "year_length_earth_years", 1.0)
    if period == 1.0:
        return 1.0
    if not math.isfinite(period) or period <= 0.0:
        raise ValueError(f"year_length_earth_years must be finite and positive, got {period}")
    tau = YEAR_TAU_LAND_YEARS if surface == "land" else YEAR_TAU_OCEAN_YEARS
    return math.sqrt((1.0 + tau * tau) / (1.0 + (tau / period) ** 2))


def year_factor_land(world: "World | None") -> float:
    return year_seasonal_factor(world, "land")


def year_factor_ocean(world: "World | None") -> float:
    return year_seasonal_factor(world, "ocean")


def star_ice_contrast(world: "World | None") -> float:
    """The world's star-colour snow/ice contrast gain (exactly 1.0 at 5772 K)."""
    temperature = _field(world, "star_temperature_k", EARTH_SOLAR_TEMP_K)
    return star_spectrum(temperature).ice_contrast


def rotation_scale(world: "World | None" = None, omega_rad_s: float | None = None) -> float:
    """Ω·R relative to Earth's physical rotation rate and radius."""
    earth_radius = _field(world, "planet_radius_km", EARTH_RADIUS_KM) == EARTH_RADIUS_KM
    if omega_rad_s is None and earth_radius and _field(world, "day_length_hours", EARTH_DAY_HOURS) == EARTH_DAY_HOURS:
        return 1.0
    omega = angular_velocity_rad_s(world, "wind") if omega_rad_s is None else float(omega_rad_s)
    earth_omega = _TWO_PI / (EARTH_DAY_HOURS * 3600.0)
    return (omega * radius_m(world)) / (earth_omega * EARTH_RADIUS_M)


def belt_latitudes(
    world: "World | None" = None, omega_rad_s: float | None = None
) -> tuple[float, float]:
    """Bounded subtropical/subpolar pressure-belt latitudes (RFC 0025 §7)."""
    earth_radius = _field(world, "planet_radius_km", EARTH_RADIUS_KM) == EARTH_RADIUS_KM
    if earth_radius:
        if omega_rad_s is None and _field(world, "day_length_hours", EARTH_DAY_HOURS) == EARTH_DAY_HOURS:
            return 30.0, 60.0
        if omega_rad_s == LEGACY_OMEGA_RAD_S["wind"]:
            return 30.0, 60.0
    scale = rotation_scale(world, omega_rad_s=omega_rad_s)
    if not math.isfinite(scale) or scale <= 0.0:
        raise ValueError(f"rotation scale must be finite and positive, got {scale}")
    subtropical = min(max(30.0 / scale, 15.0), 60.0)
    subpolar = min(max(60.0 / scale, 35.0), 80.0)
    return subtropical, subpolar


def boiling_point_c(pressure_bar: float) -> float:
    """Water's boiling point in °C at a surface pressure in bar (Antoine fit)."""
    pressure = float(pressure_bar)
    if not math.isfinite(pressure) or pressure <= 0.0:
        raise ValueError(f"pressure_bar must be finite and positive, got {pressure_bar}")
    pressure_mmhg = pressure * 750.061683
    denominator = 8.07131 - math.log10(pressure_mmhg)
    if denominator <= 0.0:
        return float("inf")
    return 1730.63 / denominator - 233.426


def mass_earth(world: "World | None" = None) -> float:
    """Planet mass in Earth masses implied by g and R."""
    g = gravity_m_s2(world)
    r = radius_m(world)
    return g * r * r / (GRAVITATIONAL_CONSTANT_M3_KG_S2 * EARTH_MASS_KG)


def bulk_density_earth(world: "World | None" = None) -> float:
    """Implied mean bulk density relative to Earth's, from g and R."""
    return mass_earth(world) / (radius_km(world) / EARTH_RADIUS_KM) ** 3


def _sea_level_max_temperature_c(world: "World | None") -> float:
    from .hydroclimate import insolation

    axial_tilt = effective_axial_tilt_deg(world)
    # The calibrated heating index is the Earth-normalised baseline; solar and star forcing
    # enter once through radiative_temperature_c (RFC 0025 §2, PR #1284 review).
    heating = float(insolation.compute_heating_index(np.array([0.0]), axial_tilt, 1.0)[0])
    land_c = insolation.LAND_TEMP_MIN_C + insolation.LAND_TEMP_RANGE_C * heating
    ocean_c = insolation.WATER_TEMP_MIN_C + insolation.WATER_TEMP_RANGE_C * heating
    star_temperature = _field(world, "star_temperature_k", EARTH_SOLAR_TEMP_K)
    spectral_gain = star_spectrum(star_temperature).spectral_gain
    scaled_land = radiative_temperature_c(world, land_c, spectral_gain)
    scaled_ocean = radiative_temperature_c(world, ocean_c, spectral_gain)
    return float(max(scaled_land, scaled_ocean))


def validity_warnings(world: "World | None") -> list[str]:
    """Human-readable warnings for unphysical but accepted parameter combinations."""
    warnings: list[str] = []
    pressure = _field(world, "atmosphere_pressure_bar", EARTH_ATMOSPHERE_PRESSURE_BAR)
    if pressure < WATER_TRIPLE_POINT_BAR:
        warnings.append(
            f"Surface pressure {pressure:g} bar is below water's triple point; liquid water is not stable."
        )
    else:
        boiling = boiling_point_c(pressure)
        max_temp = _sea_level_max_temperature_c(world)
        if max_temp > boiling:
            warnings.append(
                f"Sea-level temperature {max_temp:.1f} °C exceeds water's boiling point {boiling:.1f} °C "
                f"at {pressure:g} bar."
            )
    omega = angular_velocity_rad_s(world, "wind")
    if omega * omega * radius_m(world) > gravity_m_s2(world):
        warnings.append("Rotation is fast enough for centrifugal force to exceed surface gravity (rotational breakup).")
    density = bulk_density_earth(world)
    if density < DENSITY_WARNING_RANGE[0] or density > DENSITY_WARNING_RANGE[1]:
        warnings.append(
            f"Implied bulk density is {density:.2f}× Earth's, outside the plausible "
            f"{DENSITY_WARNING_RANGE[0]:g}–{DENSITY_WARNING_RANGE[1]:g}× range."
        )
    tidal = tidal_index(world)
    if tidal > 32.0:
        warnings.append("Tidal forcing exceeds the original 0–32 range. Wave erosion is extrapolated.")
    if tidal_erosion_factor(tidal) == TIDAL_EROSION_FACTOR_RANGE[1]:
        warnings.append("Wave erosion is capped at 4×. Lunar tidal range can still increase.")
    if _field(world, "moon_wobble_coupling", 0.0) > 0.0:
        warnings.append("Moon-driven wobble is an exploratory proxy. Changing the period can shift the phase.")
    ecc = _field(world, "eccentricity", 0.0)
    if ecc > ORBIT_ECCENTRICITY_WARNING_THRESHOLD:
        warnings.append(
            f"Orbital eccentricity {ecc:g} exceeds {ORBIT_ECCENTRICITY_WARNING_THRESHOLD:g}; "
            "omitted Keplerian timing and second-order seasonal terms become significant."
        )
    return warnings


def validate_field(name: str, value: float | int) -> None:
    """Validate one scalar control against its inclusive supported range."""
    if name not in FIELD_BOUNDS:
        raise ValueError(f"unknown planet parameter {name!r}")
    lo, hi = FIELD_BOUNDS[name]
    if isinstance(value, bool) or not isinstance(value, (int, float, np.integer, np.floating)):
        raise ValueError(f"{name} must be numeric, got {value!r}")
    if isinstance(value, (int, np.integer)):
        if not lo <= int(value) <= hi:
            raise ValueError(f"{name} must be in [{lo:g}, {hi:g}], got {value!r}")
        return
    numeric = float(value)
    if not math.isfinite(numeric) or numeric < lo or numeric > hi:
        raise ValueError(f"{name} must be in [{lo:g}, {hi:g}], got {value!r}")
    if name == "moon_count" and not numeric.is_integer():
        raise ValueError(f"moon_count must be an integer, got {value!r}")


def clamp_field(name: str, value: object) -> float | int:
    """Clamp a legacy or out-of-range planet scalar to its nearest valid value (#1290)."""
    lo, hi = FIELD_BOUNDS[name]
    if isinstance(value, bool):
        numeric = lo
    elif isinstance(value, (int, np.integer)):
        # Compare huge integers before float() so e.g. 10**400 clamps instead of overflowing.
        iv = int(value)
        if name == "moon_count":
            return int(min(max(iv, lo), hi))
        if iv < lo:
            return float(lo)
        if iv > hi:
            return float(hi)
        return float(iv)
    else:
        try:
            numeric = float(value)
        except (TypeError, ValueError, OverflowError):
            numeric = lo
    if not math.isfinite(numeric):
        numeric = lo
    if name == "moon_count":
        return int(min(max(round(numeric), lo), hi))
    return float(min(max(numeric, lo), hi))
