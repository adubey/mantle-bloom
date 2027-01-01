"""Per-world planetary parameters and their pure physical helper functions (RFC 0025).

All Earth defaults live here as canonical constants; existing module constants stay as
compatibility re-exports for callers that have no `World`. Every helper short-circuits at
the exact Earth default so an old save or a default world remains bit-identical.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import math
from typing import Protocol

import numpy as np

from ._generated_constants import (
    EARTH_GRAVITY_M_S2 as EARTH_GRAVITY_M_S2,
    EARTH_MASS_KG as EARTH_MASS_KG,
    EARTH_OMEGA_FLUID_RAD_S as _EARTH_OMEGA_FLUID_RAD_S,
    EARTH_OMEGA_WIND_RAD_S as _EARTH_OMEGA_WIND_RAD_S,
    EARTH_RADIUS_KM as EARTH_RADIUS_KM,
    EARTH_YEAR_DAYS as EARTH_YEAR_DAYS,
    GRAVITATIONAL_CONSTANT_M3_KG_S2 as GRAVITATIONAL_CONSTANT_M3_KG_S2,
)

# Canonical Earth reference values (RFC 0025 §0/§10).
EARTH_RADIUS_M = EARTH_RADIUS_KM * 1000.0
EARTH_DAY_HOURS = 23.9345  # sidereal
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
WATER_TRIPLE_POINT_BAR = 0.006113

# Hydrostatic reference atmosphere (#1287, RFC 0025 §2 follow-up). The wind and moisture
# solvers were calibrated with 1.2 kg/m³ at 1 atm, so the uniform reference temperature is
# the one at which dry air has that density.
EARTH_ATMOSPHERE_PRESSURE_PA = 101325.0
EARTH_AIR_DENSITY_KG_M3 = 1.2
DRY_AIR_GAS_CONSTANT_J_KG_K = 287.05
REFERENCE_AIR_TEMPERATURE_K = EARTH_ATMOSPHERE_PRESSURE_PA / (
    DRY_AIR_GAS_CONSTANT_J_KG_K * EARTH_AIR_DENSITY_KG_M3
)

# Radiative/greenhouse/star design choices (RFC 0025 §2/§4/§10).
RADIATIVE_FACTOR_MIN = 0.35
RADIATIVE_FACTOR_MAX = 1.6
STAR_SPLIT_WAVELENGTH_M = 700e-9
PAR_MIN_WAVELENGTH_M = 400e-9
STAR_SHORT_ABSORB = 0.70
STAR_LONG_ABSORB = 0.55
ICE_SHORT_ABSORB = 0.15
ICE_LONG_ABSORB = 0.45
SPECTRAL_GAIN_RANGE = (0.75, 1.25)
ICE_CONTRAST_RANGE = (0.75, 1.25)
# Defensive guard for the new per-surface melt gains (#1286): snow raw gain reaches ~3.29
# and exposed-ice ~1.73 at zero albedo, so [0, 3.5] preserves the full [0, 1] slider domain
# without the RFC 0025 [0.75, 1.25] clip saturating every non-Sun probe star.
MELT_GAIN_RANGE = (0.0, 3.5)
PLANCK_H_J_S = 6.62607015e-34
SPEED_OF_LIGHT_M_S = 299792458.0
BOLTZMANN_K_J_K = 1.380649e-23

# Per-surface spectral albedos (dimensionless reflectance in [0, 1], issue #1286).
# Snow inherits RFC 0025's absorption coefficients as reflectance; the others are
# initial effective model coefficients pending probe sensitivity checks.
SURFACE_CLASSES: tuple[str, ...] = ("ground", "vegetation", "ocean", "snow", "ice")
EARTH_SURFACE_ALBEDOS: dict[str, tuple[float, float]] = {
    "ground": (0.20, 0.30),
    "vegetation": (0.10, 0.45),
    "ocean": (0.07, 0.05),
    "snow": (0.85, 0.55),
    "ice": (0.55, 0.30),
}

ALBEDO_DEFAULT_FIELDS: tuple[tuple[str, float], ...] = tuple(
    (f"{surface}_albedo_{band}", EARTH_SURFACE_ALBEDOS[surface][idx])
    for surface in SURFACE_CLASSES
    for idx, band in enumerate(("short", "long"))
)
ALBEDO_FIELD_BOUNDS: dict[str, tuple[float, float]] = {
    name: (0.0, 1.0) for name, _ in ALBEDO_DEFAULT_FIELDS
}

# Atmospheric composition constants (issue #1286).
ATMOSPHERE_MODES: tuple[str, ...] = ("manual", "composition")
MANUAL_ATMOSPHERE_FIELDS: tuple[str, ...] = ("atmosphere_pressure_bar", "greenhouse_optical_depth")
COMPOSITION_ATMOSPHERE_FIELDS: tuple[str, ...] = ("co2_ppm", "background_pressure_bar")
ALL_ATMOSPHERE_FIELDS: tuple[str, ...] = ("atmosphere_mode", *MANUAL_ATMOSPHERE_FIELDS, *COMPOSITION_ATMOSPHERE_FIELDS)
EARTH_ATMOSPHERE_MODE = "manual"
EARTH_CO2_PPM = 400.0
EARTH_BACKGROUND_PRESSURE_BAR = 1.0128447
EARTH_CO2_PARTIAL_PRESSURE_BAR = 0.0004053
EARTH_ATMOSPHERE_RESET: dict[str, object] = {
    "atmosphere_mode": EARTH_ATMOSPHERE_MODE,
    "atmosphere_pressure_bar": EARTH_ATMOSPHERE_PRESSURE_BAR,
    "greenhouse_optical_depth": GREENHOUSE_OPTICAL_DEPTH_EARTH,
    "co2_ppm": EARTH_CO2_PPM,
    "background_pressure_bar": EARTH_BACKGROUND_PRESSURE_BAR,
}
# Planck-only response anchor (~1.10474 K per doubling at 288 K with no water-vapor feedback).
CO2_OPTICAL_DEPTH_PER_DOUBLING = 0.025
CO2_FERTILIZATION_AMPLITUDE = 0.3
CO2_WARNING_RANGE_PPM = (100.0, 2000.0)
PRESSURE_WARNING_RANGE_BAR = (0.5, 2.0)
COMBINED_PRESSURE_BOUNDS_BAR = (0.05, 10.0)
COMPOSITION_FIELD_BOUNDS: dict[str, tuple[float, float]] = {
    "co2_ppm": (10.0, 10000.0),
    "background_pressure_bar": (0.05, 10.0),
}

# Pressure seasonal-damping proxy (RFC 0025 §2/§10).
PRESSURE_SEASONAL_DAMPING_EXPONENT = 0.15
PRESSURE_FACTOR_RANGE = (0.5, 2.0)

# Moons/tides (RFC 0025 §6/§10).
TIDAL_EROSION_GAIN = 0.5
TIDAL_EROSION_FACTOR_RANGE = (0.25, 4.0)
# Tidal diapycnal mixing (#1288). A tuned proxy, not a resolved dissipation budget: the model has
# no stratification or deep circulation that could say how much tidal power reaches the mixed
# layer. Earth (T = 1) keeps the existing calibrated ocean; only excess forcing adds exchange.
TIDAL_MIXING_REFERENCE_THICKNESS_M = 60.0   # equals ocean.CLIMATE_OCEAN_PARAMS.mixed_layer_depth_m
TIDAL_MIXING_REFERENCE_TIMESCALE_DAYS = 720.0   # design choice: six radiative relaxation times
TIDAL_MIXING_SATURATION = 3.0   # additional exchange saturates at 3x the reference
TIDAL_MIXING_REFERENCE_DIFFUSIVITY_M2_S = (
    TIDAL_MIXING_REFERENCE_THICKNESS_M**2 / (TIDAL_MIXING_REFERENCE_TIMESCALE_DAYS * 86_400.0)
)

# Year-length single-pole response (RFC 0025 §8/§10).
YEAR_TAU_LAND_YEARS = 0.05
YEAR_TAU_OCEAN_YEARS = 0.5

# Legacy per-solver Earth rotation constants kept for exact default parity (RFC 0025 §7).
LEGACY_OMEGA_RAD_S = {
    "wind": _EARTH_OMEGA_WIND_RAD_S,
    "fluid": _EARTH_OMEGA_FLUID_RAD_S,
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
    **ALBEDO_FIELD_BOUNDS,
    **COMPOSITION_FIELD_BOUNDS,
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
    par_fraction: float = 0.0


@dataclass(frozen=True)
class SurfaceSpectralGain:
    """Absorption and Earth-relative gain for one surface material class (#1286)."""

    surface: str
    short_albedo: float
    long_albedo: float
    absorbed: float
    reference_absorbed: float
    raw_gain: float
    melt_gain: float | None = None


@dataclass(frozen=True)
class SurfaceSpectralGains:
    """Per-surface spectral gains for a world's star and albedos (#1286)."""

    star_temperature_k: float
    short_fraction: float
    long_fraction: float
    par_fraction: float
    ground: SurfaceSpectralGain
    vegetation: SurfaceSpectralGain
    ocean: SurfaceSpectralGain
    snow: SurfaceSpectralGain
    ice: SurfaceSpectralGain

    def by_surface(self, surface: str) -> SurfaceSpectralGain:
        if surface not in SURFACE_CLASSES:
            raise ValueError(f"unknown surface {surface!r}; choices are {SURFACE_CLASSES}")
        return getattr(self, surface)

    @property
    def is_earth_reference(self) -> bool:
        """True when every surface has an exact unit normalized gain (M3 bypass key)."""
        return all(
            self.by_surface(s).raw_gain == 1.0 for s in SURFACE_CLASSES
        )


@dataclass(frozen=True)
class AtmosphereForcing:
    """Resolved atmospheric pressure and grey greenhouse optical depth (#1286)."""

    mode: str
    pressure_bar: float
    greenhouse_optical_depth: float
    co2_ppm: float
    background_pressure_bar: float
    co2_partial_pressure_bar: float | None
    is_earth_reference: bool


@dataclass(frozen=True)
class VegetationProductivity:
    """Dimensionless annual-mean PAR and CO2 productivity modifier (#1286)."""

    light_ratio: float
    light_factor: float
    co2_ratio: float
    co2_factor: float
    multiplier: float


# Declare the scalar inputs here so even type-only imports stay out of the world
# generation and stepping cycle (#1372). Properties describe complete inputs.
# The getattr defaults below still support partial inputs and older saves.
class PlanetRadius(Protocol):
    @property
    def planet_radius_km(self) -> float: ...


class PlanetGravity(Protocol):
    @property
    def surface_gravity_m_s2(self) -> float: ...


class PlanetGeometry(PlanetRadius, PlanetGravity, Protocol): ...


class PlanetRotation(Protocol):
    """Sidereal day length in hours."""

    @property
    def day_length_hours(self) -> float: ...


class RotatingSphere(PlanetRadius, PlanetRotation, Protocol): ...


class WaterInventory(PlanetGeometry, Protocol):
    @property
    def water_inventory_multiplier(self) -> float: ...


class Shoreline(WaterInventory, Protocol):
    @property
    def sea_level_m(self) -> float: ...


class PlanetMoons(Protocol):
    """Moon size is a radius ratio to Earth’s Moon. Orbital distance is in km."""

    @property
    def moon_count(self) -> int: ...

    @property
    def moon_size_earth_moons(self) -> float: ...

    @property
    def moon_distance_km(self) -> float: ...


class TidalGeometry(PlanetGeometry, PlanetMoons, Protocol): ...


class Wobble(PlanetMoons, Protocol):
    @property
    def obliquity_wobble_deg(self) -> float: ...

    @property
    def obliquity_wobble_period_years(self) -> float: ...

    @property
    def moon_wobble_coupling(self) -> float: ...


class TimedTilt(Wobble, Protocol):
    """Base tilt in degrees before wobble. In Earth years, elapsed_years gives
    the end of the step and last_step_years gives its duration.
    """

    @property
    def axial_tilt_deg(self) -> float: ...

    @property
    def elapsed_years(self) -> float: ...

    @property
    def last_step_years(self) -> float: ...


class PlanetYear(Protocol):
    @property
    def year_length_earth_years(self) -> float: ...


class Eccentricity(Protocol):
    @property
    def eccentricity(self) -> float: ...


class OrbitOrientation(Eccentricity, Protocol):
    @property
    def perihelion_longitude_deg(self) -> float: ...


class Sunlight(Protocol):
    @property
    def solar_multiplier(self) -> float: ...


class OrbitalFlux(Sunlight, Eccentricity, Protocol): ...


class PlanetAtmosphere(Protocol):
    @property
    def atmosphere_mode(self) -> str: ...

    @property
    def atmosphere_pressure_bar(self) -> float: ...

    @property
    def greenhouse_optical_depth(self) -> float: ...

    @property
    def co2_ppm(self) -> float: ...

    @property
    def background_pressure_bar(self) -> float: ...


class AtmosphereColumn(PlanetAtmosphere, PlanetGravity, Protocol): ...


class StarTemperature(Protocol):
    @property
    def star_temperature_k(self) -> float: ...


class RadiativeInputs(OrbitalFlux, StarTemperature, PlanetAtmosphere, Protocol): ...


class VegetationAlbedo(Protocol):
    @property
    def vegetation_albedo_short(self) -> float: ...


class ProductivityInputs(Sunlight, StarTemperature, PlanetAtmosphere, VegetationAlbedo, Protocol): ...


class SurfaceSpectrum(StarTemperature, VegetationAlbedo, Protocol):
    """Stellar temperature in kelvin and dimensionless short- and long-band albedos."""

    @property
    def ground_albedo_short(self) -> float: ...

    @property
    def ground_albedo_long(self) -> float: ...

    @property
    def vegetation_albedo_long(self) -> float: ...

    @property
    def ocean_albedo_short(self) -> float: ...

    @property
    def ocean_albedo_long(self) -> float: ...

    @property
    def snow_albedo_short(self) -> float: ...

    @property
    def snow_albedo_long(self) -> float: ...

    @property
    def ice_albedo_short(self) -> float: ...

    @property
    def ice_albedo_long(self) -> float: ...


class TemperatureInputs(TimedTilt, RadiativeInputs, SurfaceSpectrum, Protocol): ...


class WarningInputs(TemperatureInputs, PlanetGeometry, PlanetRotation, Protocol): ...


class EarthDefaultInputs(
    WaterInventory, PlanetRotation, PlanetYear, OrbitOrientation, Wobble, RadiativeInputs, SurfaceSpectrum,
    Protocol,
): ...


def _field(world: object | None, name: str, default: float) -> float:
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


def is_earth_default(world: EarthDefaultInputs | None, *, fields=EARTH_DEFAULT_FIELDS) -> bool:
    """True when every active RFC 0025 / #1286 / #1289 / #1290 planet parameter matches its Earth default.

    When checking the full default set, atmosphere authority is judged through
    `effective_atmosphere(world).is_earth_reference` so inactive stored values and the exact
    400 ppm reference composition both count as Earth defaults and never trigger spurious
    post-bootstrap water rebalancing (#1286). Ignores `perihelion_longitude_deg` and
    `precession_period_years` on circular orbits (`eccentricity == 0`, #1290).
    """
    if world is None:
        return True
    skip = {"atmosphere_pressure_bar", "greenhouse_optical_depth"}
    circular = float(getattr(world, "eccentricity", 0.0)) == 0.0
    for name, default in fields:
        if name in skip:
            continue
        if circular and name in _ORBIT_ORIENTATION_FIELDS:
            continue
        if float(getattr(world, name, default)) != float(default):
            return False
    if fields is EARTH_DEFAULT_FIELDS:
        if not all(
            float(getattr(world, name, default)) == float(default)
            for name, default in ALBEDO_DEFAULT_FIELDS
        ):
            return False
    try:
        return effective_atmosphere(world).is_earth_reference
    except ValueError:
        return False


def uses_legacy_shoreline_datum(world: WaterInventory | None) -> bool:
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


def shoreline_datum_m(world: Shoreline | None) -> float:
    """Elevation datum for coastal/marine depth processes (0 m legacy Earth, else sea level)."""
    if uses_legacy_shoreline_datum(world):
        return 0.0
    return float(getattr(world, "sea_level_m", 0.0))


def radius_km(world: PlanetRadius | None = None) -> float:
    """The world's mean radius in km (Earth default when no world is supplied)."""
    return _field(world, "planet_radius_km", EARTH_RADIUS_KM)


def radius_m(world: PlanetRadius | None = None) -> float:
    """The world's mean radius in metres."""
    return radius_km(world) * 1000.0


def gravity_m_s2(world: PlanetGravity | None = None) -> float:
    """The world's surface gravity in m/s²."""
    return _field(world, "surface_gravity_m_s2", EARTH_GRAVITY_M_S2)


def radius_m_from_km(radius_km_value: float) -> float:
    """Convert a radius in km to metres (used while a world is still being built)."""
    return float(radius_km_value) * 1000.0


def sphere_area_m2(world: PlanetRadius | None = None) -> float:
    """Surface area of the world's sphere in m²."""
    return 4.0 * math.pi * radius_m(world) ** 2


def radians_to_km(world: PlanetRadius | None, radians: float) -> float:
    """Physical distance in km of an angular span on this world."""
    return float(radians) * radius_km(world)


# Fixed angular footprint of the 500 km Earth reference ring (RFC 0025 §1): the sampling
# ring keeps the same angular fraction of the circumference on every planet radius.
RELIEF_RING_REFERENCE_KM = 500.0
RELIEF_RING_RAD = RELIEF_RING_REFERENCE_KM * 1000.0 / EARTH_RADIUS_M


def relief_ring_rad(world: object | None = None) -> float:
    """Angular radius of the wind solver's terrain-relief sampling ring."""
    return RELIEF_RING_RAD


def interior_depth_m(world: PlanetRadius | None, earth_depth_m: float) -> float:
    """Scale an Earth reference interior depth by the world's radius ratio."""
    return float(earth_depth_m) * (radius_km(world) / EARTH_RADIUS_KM)


def gravity_scale(world: PlanetGravity | None = None) -> float:
    """Surface gravity relative to Earth's."""
    return gravity_m_s2(world) / EARTH_GRAVITY_M_S2


def erosion_gravity_scale(world: PlanetGravity | None = None) -> float:
    """Gravity multiplier for gravity-driven erosion sources, exact 1.0 at Earth (#1291)."""
    g = gravity_m_s2(world)
    if g == EARTH_GRAVITY_M_S2:
        return 1.0
    return g / EARTH_GRAVITY_M_S2


def crust_cap_gravity_scale(world: PlanetGravity | None = None) -> float:
    """Multiplier on crustal/mantle thickness caps: clip(g_earth / g, 0.5, 2.0)."""
    return float(min(max(EARTH_GRAVITY_M_S2 / gravity_m_s2(world), 0.5), 2.0))


def angular_velocity_rad_s(world: PlanetRotation | None, solver: str = "wind") -> float:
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


def _resolve_spectral_gain(world: StarTemperature | None, spectral_gain: float | None) -> float:
    if spectral_gain is not None:
        return spectral_gain
    star_temperature = _field(world, "star_temperature_k", EARTH_SOLAR_TEMP_K)
    return star_spectrum(star_temperature).spectral_gain


def _resolve_eccentricity(world: Eccentricity | None, eccentricity: float | None) -> float:
    ecc = _field(world, "eccentricity", 0.0) if eccentricity is None else float(eccentricity)
    if ecc == 0.0:
        return 0.0
    if not math.isfinite(ecc) or ecc < 0.0 or ecc >= 1.0:
        raise ValueError(f"eccentricity must be finite and in [0, 1), got {ecc}")
    return ecc


def orbit_mean_flux_factor(
    world: Eccentricity | None = None,
    *,
    eccentricity: float | None = None,
) -> float:
    """Keplerian annual-mean flux factor 1 / sqrt(1 - e²) relative to semi-major axis (#1290)."""
    ecc = _resolve_eccentricity(world, eccentricity)
    if ecc == 0.0:
        return 1.0
    return 1.0 / math.sqrt(1.0 - ecc * ecc)


def annual_mean_solar_multiplier(world: OrbitalFlux | None) -> float:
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


def perihelion_sin_mean(world: OrbitOrientation | None) -> float:
    """Step-averaged sin(perihelion longitude); fixed at instantaneous angle until M4."""
    ecc = _field(world, "eccentricity", 0.0)
    if ecc == 0.0:
        return 0.0
    lon = _field(world, "perihelion_longitude_deg", EARTH_PERIHELION_LONGITUDE_DEG)
    return math.sin(math.radians(lon))


def orbit_season(world: OrbitOrientation | None) -> OrbitSeason | None:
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
    world: Eccentricity | None = None,
    *,
    eccentricity: float | None = None,
) -> tuple[float, float]:
    """(perihelion, aphelion) flux relative to semi-major-axis flux: 1 / (1 ∓ e)² (#1290)."""
    ecc = _resolve_eccentricity(world, eccentricity)
    if ecc == 0.0:
        return 1.0, 1.0
    return 1.0 / (1.0 - ecc) ** 2, 1.0 / (1.0 + ecc) ** 2


def radiative_factor(
    world: RadiativeInputs | None,
    spectral_gain: float | None = None,
    *,
    solar_multiplier: float | None = None,
    greenhouse_optical_depth: float | None = None,
) -> float:
    """Bounded fourth-root radiative/greenhouse/star factor (RFC 0025 §2)."""
    solar = annual_mean_solar_multiplier(world) if solar_multiplier is None else float(solar_multiplier)
    if greenhouse_optical_depth is None:
        tau = effective_atmosphere(world).greenhouse_optical_depth
    else:
        tau = float(greenhouse_optical_depth)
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


def radiative_temperature_array_c(
    world: RadiativeInputs | None,
    calibrated_c,
    spectral_gain,
    *,
    solar_multiplier: float | None = None,
    greenhouse_optical_depth: float | None = None,
):
    """Apply fourth-root radiative scaling for scalar, None, or array `spectral_gain` (#1286)."""
    if spectral_gain is None or np.ndim(spectral_gain) == 0:
        gain_scalar = None if spectral_gain is None else float(spectral_gain)
        return radiative_temperature_c(
            world, calibrated_c, gain_scalar,
            solar_multiplier=solar_multiplier,
            greenhouse_optical_depth=greenhouse_optical_depth,
        )
    solar = _field(world, "solar_multiplier", 1.0) if solar_multiplier is None else float(solar_multiplier)
    tau = (
        effective_atmosphere(world).greenhouse_optical_depth
        if greenhouse_optical_depth is None
        else float(greenhouse_optical_depth)
    )
    gain = np.asarray(spectral_gain, dtype=float)
    if not (math.isfinite(solar) and solar >= 0.0 and math.isfinite(tau) and tau >= 0.0):
        raise ValueError("radiative forcing inputs must be finite and nonnegative")
    if np.any(~np.isfinite(gain)) or np.any(gain < 0.0):
        raise ValueError("radiative forcing inputs must be finite and nonnegative")
    gh = (1.0 + tau) / (1.0 + GREENHOUSE_OPTICAL_DEPTH_EARTH)
    factor = np.clip((solar * gain) ** 0.25 * (gh**0.25), RADIATIVE_FACTOR_MIN, RADIATIVE_FACTOR_MAX)
    base = np.asarray(calibrated_c, dtype=float)
    # Exact bypass where factor == 1.0 avoids 1e-14 K round-trip drift on bare/reference cells.
    return np.where(factor == 1.0, base, (base + 273.15) * factor - 273.15)


def radiative_temperature_c(
    world: RadiativeInputs | None,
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


@lru_cache(maxsize=128)
def _blackbody_fraction_below(star_temperature_k: float, cutoff_m: float) -> float:
    """Fraction of total blackbody power emitted below `cutoff_m` metres."""
    if not math.isfinite(star_temperature_k) or star_temperature_k <= 0.0:
        raise ValueError(f"star_temperature_k must be finite and positive, got {star_temperature_k}")
    if not math.isfinite(cutoff_m) or cutoff_m <= 0.0:
        raise ValueError(f"cutoff_m must be finite and positive, got {cutoff_m}")
    x_split = PLANCK_H_J_S * SPEED_OF_LIGHT_M_S / (
        cutoff_m * BOLTZMANN_K_J_K * star_temperature_k
    )
    # ∫_x0^∞ x^3/(e^x - 1) dx / (π^4/15). SciPy is already a backend dependency.
    from scipy.integrate import quad

    def integrand(x: float) -> float:
        # Beyond x ~ 700 the Planck tail is below double-precision underflow.
        return 0.0 if x > 700.0 else x**3 / math.expm1(x)

    integral, _ = quad(integrand, x_split, np.inf, epsabs=1e-13, epsrel=1e-12, limit=200)
    total = math.pi**4 / 15.0
    return float(min(max(integral / total, 0.0), 1.0))


@lru_cache(maxsize=64)
def _blackbody_short_fraction(star_temperature_k: float) -> float:
    """Fraction of total blackbody power emitted below `STAR_SPLIT_WAVELENGTH_M`."""
    return _blackbody_fraction_below(star_temperature_k, STAR_SPLIT_WAVELENGTH_M)


@lru_cache(maxsize=64)
def _blackbody_par_fraction(star_temperature_k: float) -> float:
    """Fraction of total blackbody power in the PAR interval [400 nm, 700 nm]."""
    below_700 = _blackbody_fraction_below(star_temperature_k, STAR_SPLIT_WAVELENGTH_M)
    below_400 = _blackbody_fraction_below(star_temperature_k, PAR_MIN_WAVELENGTH_M)
    return float(min(max(below_700 - below_400, 0.0), below_700))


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
        par_fraction=_blackbody_par_fraction(star_temperature_k),
    )


def _check_unit_albedo(name: str, value: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float, np.integer, np.floating)):
        raise ValueError(f"{name} must be numeric, got {value!r}")
    numeric = float(value)
    if not math.isfinite(numeric) or numeric < 0.0 or numeric > 1.0:
        raise ValueError(f"{name} must be in [0, 1], got {value!r}")
    return numeric


def _material_gain(
    surface: str,
    star_temperature_k: float,
    short_frac: float,
    long_frac: float,
    short_albedo: float,
    long_albedo: float,
) -> SurfaceSpectralGain:
    ref_short, ref_long = EARTH_SURFACE_ALBEDOS[surface]
    ref_short_frac = _blackbody_short_fraction(EARTH_SOLAR_TEMP_K)
    ref_long_frac = 1.0 - ref_short_frac
    ref_absorbed = ref_short_frac * (1.0 - ref_short) + ref_long_frac * (1.0 - ref_long)
    if (
        star_temperature_k == EARTH_SOLAR_TEMP_K
        and short_albedo == ref_short
        and long_albedo == ref_long
    ):
        absorbed = ref_absorbed
        raw_gain = 1.0
    else:
        absorbed = short_frac * (1.0 - short_albedo) + long_frac * (1.0 - long_albedo)
        absorbed = float(min(max(absorbed, 0.0), 1.0))
        raw_gain = absorbed / ref_absorbed
    melt_gain = (
        _clipped_ratio(raw_gain, MELT_GAIN_RANGE)
        if surface in ("snow", "ice")
        else None
    )
    return SurfaceSpectralGain(
        surface=surface,
        short_albedo=short_albedo,
        long_albedo=long_albedo,
        absorbed=absorbed,
        reference_absorbed=ref_absorbed,
        raw_gain=raw_gain,
        melt_gain=melt_gain,
    )


def surface_spectral_gains(
    world: SurfaceSpectrum | None = None,
    *,
    star_temperature_k: float | None = None,
    albedos: dict[str, tuple[float, float]] | None = None,
) -> SurfaceSpectralGains:
    """Compute per-surface absorption and fixed-reference Earth-relative gains (#1286)."""
    raw_temp = (
        _raw_field(world, "star_temperature_k", EARTH_SOLAR_TEMP_K)
        if star_temperature_k is None
        else star_temperature_k
    )
    if isinstance(raw_temp, bool) or not isinstance(raw_temp, (int, float, np.integer, np.floating)):
        raise ValueError(f"star_temperature_k must be numeric, got {raw_temp!r}")
    temp = float(raw_temp)
    if not math.isfinite(temp) or temp <= 0.0:
        raise ValueError(f"star_temperature_k must be finite and positive, got {temp}")
    if albedos is not None:
        unknown = [key for key in albedos if key not in SURFACE_CLASSES]
        if unknown:
            raise ValueError(f"unknown surface albedo keys {unknown!r}; choices are {SURFACE_CLASSES}")
    short_frac = _blackbody_short_fraction(temp)
    long_frac = 1.0 - short_frac
    par_frac = _blackbody_par_fraction(temp)
    results: dict[str, SurfaceSpectralGain] = {}
    for surface in SURFACE_CLASSES:
        ref_short, ref_long = EARTH_SURFACE_ALBEDOS[surface]
        if albedos is not None and surface in albedos:
            s_alb, l_alb = albedos[surface]
        else:
            s_alb = _raw_field(world, f"{surface}_albedo_short", ref_short)
            l_alb = _raw_field(world, f"{surface}_albedo_long", ref_long)
        s_alb = _check_unit_albedo(f"{surface}_albedo_short", s_alb)
        l_alb = _check_unit_albedo(f"{surface}_albedo_long", l_alb)
        results[surface] = _material_gain(surface, temp, short_frac, long_frac, s_alb, l_alb)
    return SurfaceSpectralGains(
        star_temperature_k=temp,
        short_fraction=short_frac,
        long_fraction=long_frac,
        par_fraction=par_frac,
        ground=results["ground"],
        vegetation=results["vegetation"],
        ocean=results["ocean"],
        snow=results["snow"],
        ice=results["ice"],
    )


def land_spectral_gain(gains: SurfaceSpectralGains, vegetation_fraction):
    """Blend ground and vegetation absorption normalized by fixed Earth references (#1286)."""
    v = np.clip(vegetation_fraction, 0.0, 1.0)
    num = (1.0 - v) * gains.ground.absorbed + v * gains.vegetation.absorbed
    den = (1.0 - v) * gains.ground.reference_absorbed + v * gains.vegetation.reference_absorbed
    return num / den


def _check_finite_bounded(name: str, value: float, bounds: tuple[float, float]) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float, np.integer, np.floating)):
        raise ValueError(f"{name} must be numeric, got {value!r}")
    numeric = float(value)
    lo, hi = bounds
    if not math.isfinite(numeric) or numeric < lo or numeric > hi:
        raise ValueError(f"{name} must be in [{lo:g}, {hi:g}], got {value!r}")
    return numeric


def _raw_field(world: object | None, name: str, default: float):
    """Return a world attribute without coercing booleans or strings to float (#1286)."""
    return default if world is None else getattr(world, name, default)


def validate_atmosphere(
    mode: str,
    *,
    atmosphere_pressure_bar: float = EARTH_ATMOSPHERE_PRESSURE_BAR,
    greenhouse_optical_depth: float = GREENHOUSE_OPTICAL_DEPTH_EARTH,
    co2_ppm: float = EARTH_CO2_PPM,
    background_pressure_bar: float = EARTH_BACKGROUND_PRESSURE_BAR,
) -> None:
    """Validate an atmosphere mode and its active/stored parameters (#1286)."""
    if mode not in ATMOSPHERE_MODES:
        raise ValueError(f"atmosphere_mode must be one of {ATMOSPHERE_MODES}, got {mode!r}")
    _check_finite_bounded("atmosphere_pressure_bar", atmosphere_pressure_bar, FIELD_BOUNDS["atmosphere_pressure_bar"])
    _check_finite_bounded(
        "greenhouse_optical_depth", greenhouse_optical_depth, FIELD_BOUNDS["greenhouse_optical_depth"]
    )
    co2 = _check_finite_bounded("co2_ppm", co2_ppm, COMPOSITION_FIELD_BOUNDS["co2_ppm"])
    bg = _check_finite_bounded(
        "background_pressure_bar", background_pressure_bar, COMPOSITION_FIELD_BOUNDS["background_pressure_bar"]
    )
    if mode == "composition":
        x = co2 * 1e-6
        lo_p, hi_p = COMBINED_PRESSURE_BOUNDS_BAR
        max_bg = hi_p * (1.0 - x)
        # Allow one representable ULP at equality (e.g. 9.9 / 0.99 == 10.0) without letting
        # genuine out-of-range values through.
        if bg > max_bg + math.ulp(max_bg):
            raise ValueError(
                f"combined pressure exceeds {hi_p:g} bar at co2_ppm={co2:g} "
                f"(background_pressure_bar must be <= {max_bg:.6g} bar, got {bg:g})"
            )
        # Defensive lower check: the field bound already enforces bg >= 0.05 >= 0.05 * (1 - x).
        min_bg = lo_p * (1.0 - x)
        if bg + math.ulp(min_bg) < min_bg:
            raise ValueError(
                f"combined pressure below {lo_p:g} bar at co2_ppm={co2:g} "
                f"(got background_pressure_bar={bg:g})"
            )


def effective_atmosphere(
    world: PlanetAtmosphere | None = None,
    *,
    mode: str | None = None,
    atmosphere_pressure_bar: float | None = None,
    greenhouse_optical_depth: float | None = None,
    co2_ppm: float | None = None,
    background_pressure_bar: float | None = None,
) -> AtmosphereForcing:
    """Resolve effective pressure and grey optical depth for manual or composition mode (#1286)."""
    resolved_mode = (
        EARTH_ATMOSPHERE_MODE
        if world is None
        else getattr(world, "atmosphere_mode", EARTH_ATMOSPHERE_MODE)
    ) if mode is None else mode
    raw_manual_p = (
        _raw_field(world, "atmosphere_pressure_bar", EARTH_ATMOSPHERE_PRESSURE_BAR)
        if atmosphere_pressure_bar is None
        else atmosphere_pressure_bar
    )
    raw_manual_tau = (
        _raw_field(world, "greenhouse_optical_depth", GREENHOUSE_OPTICAL_DEPTH_EARTH)
        if greenhouse_optical_depth is None
        else greenhouse_optical_depth
    )
    raw_co2 = _raw_field(world, "co2_ppm", EARTH_CO2_PPM) if co2_ppm is None else co2_ppm
    raw_bg = (
        _raw_field(world, "background_pressure_bar", EARTH_BACKGROUND_PRESSURE_BAR)
        if background_pressure_bar is None
        else background_pressure_bar
    )
    validate_atmosphere(
        resolved_mode,
        atmosphere_pressure_bar=raw_manual_p,
        greenhouse_optical_depth=raw_manual_tau,
        co2_ppm=raw_co2,
        background_pressure_bar=raw_bg,
    )
    manual_p = float(raw_manual_p)
    manual_tau = float(raw_manual_tau)
    co2 = float(raw_co2)
    bg = float(raw_bg)
    if resolved_mode == "manual":
        is_ref = (
            manual_p == EARTH_ATMOSPHERE_PRESSURE_BAR
            and manual_tau == GREENHOUSE_OPTICAL_DEPTH_EARTH
        )
        return AtmosphereForcing(
            mode="manual",
            pressure_bar=manual_p,
            greenhouse_optical_depth=manual_tau,
            co2_ppm=co2,
            background_pressure_bar=bg,
            co2_partial_pressure_bar=None,
            is_earth_reference=is_ref,
        )
    # Exact input comparison so floating-point division never misses the Earth reference.
    if co2 == EARTH_CO2_PPM and bg == EARTH_BACKGROUND_PRESSURE_BAR:
        return AtmosphereForcing(
            mode="composition",
            pressure_bar=EARTH_ATMOSPHERE_PRESSURE_BAR,
            greenhouse_optical_depth=GREENHOUSE_OPTICAL_DEPTH_EARTH,
            co2_ppm=co2,
            background_pressure_bar=bg,
            co2_partial_pressure_bar=EARTH_CO2_PARTIAL_PRESSURE_BAR,
            is_earth_reference=True,
        )
    x = co2 * 1e-6
    lo_p, hi_p = COMBINED_PRESSURE_BOUNDS_BAR
    raw_p = bg / (1.0 - x)
    # Canonicalize only when bg itself is within 1 ULP of max_bg = hi_p * (1 - x).
    max_bg = hi_p * (1.0 - x)
    eff_p = float(hi_p if abs(bg - max_bg) <= math.ulp(max_bg) else max(min(raw_p, hi_p), lo_p))
    p_co2 = x * eff_p
    raw_tau = GREENHOUSE_OPTICAL_DEPTH_EARTH + CO2_OPTICAL_DEPTH_PER_DOUBLING * math.log2(
        p_co2 / EARTH_CO2_PARTIAL_PRESSURE_BAR
    )
    lo_tau, hi_tau = FIELD_BOUNDS["greenhouse_optical_depth"]
    eff_tau = float(min(max(raw_tau, lo_tau), hi_tau))
    return AtmosphereForcing(
        mode="composition",
        pressure_bar=eff_p,
        greenhouse_optical_depth=eff_tau,
        co2_ppm=co2,
        background_pressure_bar=bg,
        co2_partial_pressure_bar=p_co2,
        is_earth_reference=False,
    )


def vegetation_productivity_factor(
    world: ProductivityInputs | None = None,
    *,
    solar_multiplier: float | None = None,
    star_temperature_k: float | None = None,
    vegetation_albedo_short: float | None = None,
    atmosphere: AtmosphereForcing | None = None,
) -> VegetationProductivity:
    """Bounded annual-mean PAR and CO2 productivity multiplier (#1286)."""
    raw_solar = _raw_field(world, "solar_multiplier", 1.0) if solar_multiplier is None else solar_multiplier
    raw_temp = (
        _raw_field(world, "star_temperature_k", EARTH_SOLAR_TEMP_K)
        if star_temperature_k is None
        else star_temperature_k
    )
    ref_veg_short = EARTH_SURFACE_ALBEDOS["vegetation"][0]
    raw_veg_short = (
        _raw_field(world, "vegetation_albedo_short", ref_veg_short)
        if vegetation_albedo_short is None
        else vegetation_albedo_short
    )
    if isinstance(raw_solar, bool) or not isinstance(raw_solar, (int, float, np.integer, np.floating)):
        raise ValueError(f"solar_multiplier must be numeric, got {raw_solar!r}")
    if isinstance(raw_temp, bool) or not isinstance(raw_temp, (int, float, np.integer, np.floating)):
        raise ValueError(f"star_temperature_k must be numeric, got {raw_temp!r}")
    solar = float(raw_solar)
    temp = float(raw_temp)
    veg_short = _check_unit_albedo("vegetation_albedo_short", raw_veg_short)
    if not math.isfinite(solar) or solar < 0.0:
        raise ValueError(f"solar_multiplier must be finite and nonnegative, got {solar}")
    if not math.isfinite(temp) or temp <= 0.0:
        raise ValueError(f"star_temperature_k must be finite and positive, got {temp}")
    if solar == 1.0 and temp == EARTH_SOLAR_TEMP_K and veg_short == ref_veg_short:
        light_ratio = 1.0
        light_factor = 1.0
    else:
        par_star = _blackbody_par_fraction(temp)
        par_sun = _blackbody_par_fraction(EARTH_SOLAR_TEMP_K)
        light_ratio = solar * (par_star / par_sun) * ((1.0 - veg_short) / (1.0 - ref_veg_short))
        light_factor = 2.0 * light_ratio / (1.0 + light_ratio)
    atmo = effective_atmosphere(world) if atmosphere is None else atmosphere
    if atmo.mode == "manual" or atmo.co2_partial_pressure_bar is None:
        co2_ratio = 1.0
        co2_factor = 1.0
    elif atmo.is_earth_reference:
        co2_ratio = 1.0
        co2_factor = 1.0
    else:
        co2_ratio = atmo.co2_partial_pressure_bar / EARTH_CO2_PARTIAL_PRESSURE_BAR
        co2_factor = 1.0 + CO2_FERTILIZATION_AMPLITUDE * (co2_ratio - 1.0) / (co2_ratio + 1.0)
    multiplier = 1.0 if (light_factor == 1.0 and co2_factor == 1.0) else light_factor * co2_factor
    return VegetationProductivity(
        light_ratio=float(light_ratio),
        light_factor=float(light_factor),
        co2_ratio=float(co2_ratio),
        co2_factor=float(co2_factor),
        multiplier=float(multiplier),
    )


def spectral_gains(star_temperature_k: float) -> tuple[float, float]:
    """(global spectral_gain, ice_contrast) for a star temperature."""
    spectrum = star_spectrum(star_temperature_k)
    return spectrum.spectral_gain, spectrum.ice_contrast


def star_rgb(star_temperature_k: float) -> tuple[int, int, int]:
    """The UI swatch RGB for a star temperature."""
    return star_spectrum(star_temperature_k).rgb


def normalize_atmosphere_update(current: dict[str, object], incoming: dict[str, object]) -> dict[str, object]:
    """Validate an incoming atmosphere edit against the current logical state (#1286).

    Rejects mixed manual+composition keys in a single request and keys belonging to the
    inactive authority. Returns the merged atmosphere mapping on success.
    """
    has_manual = any(k in incoming for k in MANUAL_ATMOSPHERE_FIELDS)
    has_comp = any(k in incoming for k in COMPOSITION_ATMOSPHERE_FIELDS)
    if has_manual and has_comp:
        raise ValueError("cannot supply manual and composition atmosphere controls in the same request")
    if "atmosphere_mode" in incoming:
        target_mode = incoming["atmosphere_mode"]
        if target_mode not in ATMOSPHERE_MODES:
            raise ValueError(f"atmosphere_mode must be one of {ATMOSPHERE_MODES}, got {target_mode!r}")
    else:
        target_mode = current.get("atmosphere_mode", EARTH_ATMOSPHERE_MODE)
    if target_mode == "manual" and has_comp:
        raise ValueError("composition fields require atmosphere_mode='composition'")
    if target_mode == "composition" and has_manual:
        raise ValueError("manual pressure/greenhouse fields require atmosphere_mode='manual'")
    merged = {
        "atmosphere_mode": target_mode,
        "atmosphere_pressure_bar": current.get("atmosphere_pressure_bar", EARTH_ATMOSPHERE_PRESSURE_BAR),
        "greenhouse_optical_depth": current.get("greenhouse_optical_depth", GREENHOUSE_OPTICAL_DEPTH_EARTH),
        "co2_ppm": current.get("co2_ppm", EARTH_CO2_PPM),
        "background_pressure_bar": current.get("background_pressure_bar", EARTH_BACKGROUND_PRESSURE_BAR),
    }
    for key in ALL_ATMOSPHERE_FIELDS:
        if key in incoming:
            merged[key] = incoming[key]
    validate_atmosphere(
        str(merged["atmosphere_mode"]),
        atmosphere_pressure_bar=merged["atmosphere_pressure_bar"],
        greenhouse_optical_depth=merged["greenhouse_optical_depth"],
        co2_ppm=merged["co2_ppm"],
        background_pressure_bar=merged["background_pressure_bar"],
    )
    return merged


def pressure_factor(world: PlanetAtmosphere | None) -> float:
    """Bounded atmospheric heat-capacity damping of seasonal temperature amplitude."""
    mode = EARTH_ATMOSPHERE_MODE if world is None else getattr(world, "atmosphere_mode", EARTH_ATMOSPHERE_MODE)
    if mode == "composition":
        pressure = effective_atmosphere(world).pressure_bar
    else:
        pressure = _field(world, "atmosphere_pressure_bar", EARTH_ATMOSPHERE_PRESSURE_BAR)
        if not math.isfinite(pressure) or pressure <= 0.0:
            raise ValueError(f"atmosphere_pressure_bar must be finite and positive, got {pressure}")
    if pressure == EARTH_ATMOSPHERE_PRESSURE_BAR:
        return 1.0
    factor = (pressure / EARTH_ATMOSPHERE_PRESSURE_BAR) ** (-PRESSURE_SEASONAL_DAMPING_EXPONENT)
    return float(min(max(factor, PRESSURE_FACTOR_RANGE[0]), PRESSURE_FACTOR_RANGE[1]))


@dataclass(frozen=True)
class HydrostaticAtmosphere:
    """A dry, isothermal ideal-gas atmosphere in hydrostatic balance (#1287).

    Derived from a world's pressure and gravity, never persisted. At exactly Earth's values
    the density and column mass are the solvers' original literals, so default worlds keep
    their arithmetic bit for bit.
    """

    pressure_pa: float
    gravity_m_s2: float

    def __post_init__(self) -> None:
        for name in ("pressure_pa", "gravity_m_s2"):
            value = getattr(self, name)
            if not math.isfinite(value) or value <= 0.0:
                raise ValueError(f"{name} must be finite and positive, got {value!r}")

    @property
    def is_earth(self) -> bool:
        return (
            self.pressure_pa == EARTH_ATMOSPHERE_PRESSURE_PA
            and self.gravity_m_s2 == EARTH_GRAVITY_M_S2
        )

    @property
    def density_kg_m3(self) -> float:
        """Ideal-gas density at the reference temperature."""
        if self.pressure_pa == EARTH_ATMOSPHERE_PRESSURE_PA:
            return EARTH_AIR_DENSITY_KG_M3
        return self.pressure_pa / (DRY_AIR_GAS_CONSTANT_J_KG_K * REFERENCE_AIR_TEMPERATURE_K)

    @property
    def scale_height_m(self) -> float:
        return DRY_AIR_GAS_CONSTANT_J_KG_K * REFERENCE_AIR_TEMPERATURE_K / self.gravity_m_s2

    def pressure_at_pa(self, height_m: float) -> float:
        """Barometric pressure `height_m` above the surface."""
        if not math.isfinite(height_m) or height_m < 0.0:
            raise ValueError(f"height_m must be finite and non-negative, got {height_m!r}")
        return self.pressure_pa * math.exp(-height_m / self.scale_height_m)

    def active_mass_kg_m2(self, mixing_depth_m: float) -> float:
        """Air mass of the moisture column, bounded by the whole atmosphere `p / g`.

        `mixing_depth_m` is the Earth calibration `M⊕ = 1.2 × mixing_depth_m`. It fixes a
        geometric depth on Earth, which is then integrated through this atmosphere. So off
        Earth the depth must be below the Earth scale height; Earth keeps any positive depth
        for diagnostics.
        """
        require_positive_mixing_depth(mixing_depth_m)
        if self.is_earth:
            return EARTH_AIR_DENSITY_KG_M3 * mixing_depth_m
        earth = HydrostaticAtmosphere(EARTH_ATMOSPHERE_PRESSURE_PA, EARTH_GRAVITY_M_S2)
        if not 0.0 < mixing_depth_m < earth.scale_height_m:
            raise ValueError(
                f"mixing_depth_m must be in (0, {earth.scale_height_m:.1f}), got {mixing_depth_m!r}"
            )
        depth_m = -earth.scale_height_m * math.log1p(-mixing_depth_m / earth.scale_height_m)
        return self.pressure_pa / self.gravity_m_s2 * -math.expm1(-depth_m / self.scale_height_m)


def require_positive_mixing_depth(mixing_depth_m: float) -> None:
    if not math.isfinite(mixing_depth_m) or mixing_depth_m <= 0.0:
        raise ValueError(f"mixing_depth_m must be finite and positive, got {mixing_depth_m!r}")


def hydrostatic_atmosphere(pressure_bar: float, gravity: float) -> HydrostaticAtmosphere:
    """Build the reference atmosphere from a surface pressure in bar and gravity in m/s²."""
    pressure_pa = (
        EARTH_ATMOSPHERE_PRESSURE_PA
        if pressure_bar == EARTH_ATMOSPHERE_PRESSURE_BAR
        else pressure_bar * 1e5
    )
    return HydrostaticAtmosphere(float(pressure_pa), float(gravity))


def world_atmosphere(world: AtmosphereColumn | None) -> HydrostaticAtmosphere:
    """The world's reference atmosphere, from its effective pressure and gravity (#1287)."""
    return hydrostatic_atmosphere(effective_atmosphere(world).pressure_bar, gravity_m_s2(world))


def tidal_index(world: PlanetMoons | None) -> float:
    """Aligned equal-density moons, normalised to Earth's lunar tidal potential (#1289)."""
    count = _field(world, "moon_count", 1.0)
    size = _field(world, "moon_size_earth_moons", EARTH_MOON_RADIUS_RATIO)
    distance = _field(world, "moon_distance_km", EARTH_MOON_DISTANCE_KM)
    validate_field("moon_count", count)
    validate_field("moon_size_earth_moons", size)
    validate_field("moon_distance_km", distance)
    return count * size**3 * (EARTH_MOON_DISTANCE_KM / distance)**3


def tidal_range_m(world: TidalGeometry | None) -> float:
    """Ideal lunar high minus low water. The degree-two potential spans 1 to -1/2."""
    distance_m = EARTH_MOON_DISTANCE_KM * 1000.0
    return 1.5 * MOON_GM_M3_S2 * radius_m(world)**2 * tidal_index(world) / (
        gravity_m_s2(world) * distance_m**3
    )


def tidal_mixing_factor(tidal_index_value: float) -> float:
    """Dimensionless extra vertical-exchange strength above Earth's tidal forcing (#1288).

    f(T) = 3 x / (3 + x) with x = max(T - 1, 0): exactly 0 at and below Earth (the existing
    ocean calibration is the control), about x just above it, bounded by 3 for any T.
    """
    t = float(tidal_index_value)
    if not math.isfinite(t) or t < 0.0:
        raise ValueError(f"tidal index must be finite and nonnegative, got {tidal_index_value}")
    x = max(t - 1.0, 0.0)
    return float(TIDAL_MIXING_SATURATION * (x / (TIDAL_MIXING_SATURATION + x)))


def tidal_diffusivity_m2_s(world: PlanetMoons | None) -> float:
    """Additional diapycnal diffusivity from lunar tides, in m^2/s (#1288). Zero at Earth."""
    return float(TIDAL_MIXING_REFERENCE_DIFFUSIVITY_M2_S * tidal_mixing_factor(tidal_index(world)))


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


def effective_wobble(world: Wobble | None) -> tuple[float, float]:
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
    world: TimedTilt | None,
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


def year_seasonal_factor(world: PlanetYear | None, surface: str = "land") -> float:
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


def year_factor_land(world: PlanetYear | None) -> float:
    return year_seasonal_factor(world, "land")


def year_factor_ocean(world: PlanetYear | None) -> float:
    return year_seasonal_factor(world, "ocean")


def star_ice_contrast(world: StarTemperature | None) -> float:
    """The world's star-colour snow/ice contrast gain (exactly 1.0 at 5772 K)."""
    temperature = _field(world, "star_temperature_k", EARTH_SOLAR_TEMP_K)
    return star_spectrum(temperature).ice_contrast


def rotation_scale(world: RotatingSphere | None = None, omega_rad_s: float | None = None) -> float:
    """Ω·R relative to Earth's physical rotation rate and radius."""
    earth_radius = _field(world, "planet_radius_km", EARTH_RADIUS_KM) == EARTH_RADIUS_KM
    if omega_rad_s is None and earth_radius and _field(world, "day_length_hours", EARTH_DAY_HOURS) == EARTH_DAY_HOURS:
        return 1.0
    omega = angular_velocity_rad_s(world, "wind") if omega_rad_s is None else float(omega_rad_s)
    earth_omega = _TWO_PI / (EARTH_DAY_HOURS * 3600.0)
    return (omega * radius_m(world)) / (earth_omega * EARTH_RADIUS_M)


def belt_latitudes(
    world: RotatingSphere | None = None, omega_rad_s: float | None = None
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


def mass_earth(world: PlanetGeometry | None = None) -> float:
    """Planet mass in Earth masses implied by g and R."""
    g = gravity_m_s2(world)
    r = radius_m(world)
    return g * r * r / (GRAVITATIONAL_CONSTANT_M3_KG_S2 * EARTH_MASS_KG)


def bulk_density_earth(world: PlanetGeometry | None = None) -> float:
    """Implied mean bulk density relative to Earth's, from g and R."""
    return mass_earth(world) / (radius_km(world) / EARTH_RADIUS_KM) ** 3


def _sea_level_max_temperature_c(world: TemperatureInputs | None) -> float:
    from .hydroclimate import insolation

    axial_tilt = effective_axial_tilt_deg(world)
    heating = float(insolation.compute_heating_index(np.array([0.0]), axial_tilt, 1.0)[0])
    land_c = insolation.LAND_TEMP_MIN_C + insolation.LAND_TEMP_RANGE_C * heating
    ocean_c = insolation.WATER_TEMP_MIN_C + insolation.WATER_TEMP_RANGE_C * heating
    gains = surface_spectral_gains(world)
    scaled_ground = radiative_temperature_c(world, land_c, gains.ground.raw_gain)
    scaled_veg = radiative_temperature_c(world, land_c, gains.vegetation.raw_gain)
    scaled_ocean = radiative_temperature_c(world, ocean_c, gains.ocean.raw_gain)
    return float(max(scaled_ground, scaled_veg, scaled_ocean))


def validity_warnings(world: WarningInputs | None) -> list[str]:
    """Human-readable warnings for unphysical but accepted parameter combinations."""
    warnings: list[str] = []
    mode = EARTH_ATMOSPHERE_MODE if world is None else getattr(world, "atmosphere_mode", EARTH_ATMOSPHERE_MODE)
    if mode == "composition":
        atmo = effective_atmosphere(world)
        pressure = atmo.pressure_bar
        lo_co2, hi_co2 = CO2_WARNING_RANGE_PPM
        if atmo.co2_ppm < lo_co2 or atmo.co2_ppm > hi_co2:
            warnings.append(
                f"CO₂ mixing ratio {atmo.co2_ppm:g} ppm is outside the calibrated "
                f"{lo_co2:g}–{hi_co2:g} ppm envelope; greenhouse and productivity responses are extrapolated."
            )
    else:
        pressure = _field(world, "atmosphere_pressure_bar", EARTH_ATMOSPHERE_PRESSURE_BAR)
    lo_p, hi_p = PRESSURE_WARNING_RANGE_BAR
    if pressure < lo_p or pressure > hi_p:
        suffix = (
            " (composition proxy ignores pressure broadening and other atmospheric effects)"
            if mode == "composition"
            else ""
        )
        warnings.append(
            f"Effective surface pressure {pressure:g} bar is outside the {lo_p:g}–{hi_p:g} bar "
            f"near-Earth envelope{suffix}."
        )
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
    # Report actual thermal-factor clipping across ground, vegetation, and ocean (#1286).
    solar = _field(world, "solar_multiplier", 1.0)
    tau = effective_atmosphere(world).greenhouse_optical_depth if mode == "composition" else _field(
        world, "greenhouse_optical_depth", GREENHOUSE_OPTICAL_DEPTH_EARTH,
    )
    gh = (1.0 + tau) / (1.0 + GREENHOUSE_OPTICAL_DEPTH_EARTH)
    gains = surface_spectral_gains(world)
    for surface in ("ground", "vegetation", "ocean"):
        raw_rf = ((solar * gains.by_surface(surface).raw_gain) ** 0.25) * (gh**0.25)
        if raw_rf < RADIATIVE_FACTOR_MIN:
            warnings.append(
                f"{surface.capitalize()} radiative factor ({raw_rf:.3f}) is clipped at the "
                f"{RADIATIVE_FACTOR_MIN:g} lower bound."
            )
        elif raw_rf > RADIATIVE_FACTOR_MAX:
            warnings.append(
                f"{surface.capitalize()} radiative factor ({raw_rf:.3f}) is clipped at the "
                f"{RADIATIVE_FACTOR_MAX:g} upper bound."
            )
    tidal = tidal_index(world)
    if tidal > 32.0:
        warnings.append("Tidal forcing exceeds the original 0–32 range. Wave erosion and ocean mixing are extrapolated.")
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
