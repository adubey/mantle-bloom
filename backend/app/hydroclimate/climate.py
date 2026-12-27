"""Annual climate on a latitude–longitude interface over the plate surface.

The seasonal HEALPix winds drive ocean currents and sea-surface temperature before
LFPM solves atmospheric moisture. The same connectivity-aware ocean mask feeds
both grids. Hydrology reads annual effective precipitation; the climate cache
carries the previous moisture solve's rainfall for vegetation recycling (RFC 0022).
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from functools import lru_cache
from typing import TYPE_CHECKING, Literal

import numpy as np

from .. import climate_status, node_sampling, planet, plates, trace
from ..saved_fields import OMIT_WHEN_DEFAULT
from ..spatial_index import SpatialIndex
from . import _climate_rust, biomes, hydrology
from .climate_grid import (
    CLIMATE_DENSITY_CHOICES as CLIMATE_DENSITY_CHOICES,
    DEFAULT_CLIMATE_DENSITY as DEFAULT_CLIMATE_DENSITY,
    GRID_HEIGHT,
    GRID_WIDTH,
    build_grid as _build_grid,
    grid_cell_indices as grid_cell_indices,
    grid_dimensions,
)
from .insolation import (
    ANNUAL_INSOLATION_SAMPLES as ANNUAL_INSOLATION_SAMPLES,
    AXIAL_TILT_DECLINATION_SAMPLES as AXIAL_TILT_DECLINATION_SAMPLES,
    INSOLATION_FLOOR as INSOLATION_FLOOR,
    LAND_TEMP_MIN_C,
    LAND_TEMP_RANGE_C,
    SOLAR_CONSTANT_W_M2 as SOLAR_CONSTANT_W_M2,
    SUNLIGHT as SUNLIGHT,
    WATER_TEMP_MIN_C,
    WATER_TEMP_RANGE_C,
    compute_heating_index,
    compute_insolation_w_m2,
)

if TYPE_CHECKING:
    from ..world import World
    from .coupled_climate import MoistureObserver
    from .climate_moisture import MoistureLayerStructure

# ---------------------------------------------------------------------------------------
# Grid
# ---------------------------------------------------------------------------------------

# The grid's layout (GRID_HEIGHT/GRID_WIDTH, the density choices, grid_dimensions,
# _build_grid, grid_cell_indices) is in climate_grid.py, and the heating index and its
# baseline temperatures are in insolation.py, so the wind kernel can use them without
# importing this module (#1184). Both are re-exported here.

# A fixed reference width so the offset distances for coastal wakes stay
# physically meaningful if GRID_WIDTH is retuned later -- including at runtime now, via
# World.climate_density, not just by hand-editing GRID_WIDTH itself.
_REFERENCE_WIDTH = 180
_REFERENCE_CELL_DEG = 360.0 / _REFERENCE_WIDTH


# Accepted by legacy generation clients (#1109).
FLUID_DENSITY_CHOICES = (0.5, 1.0, 2.0)
DEFAULT_FLUID_DENSITY = 2.0


_EPS = 1e-9


@dataclass(frozen=True, eq=False)
class ClimateMoistureHistory:
    """Rainfall plus the prior seasonal humidity state used to compute it."""

    elapsed_years: float
    rain_mm: np.ndarray
    lagged_rain_mm: np.ndarray | None
    atmospheric_residual: float
    interface_residual: float
    seasonal_humidity: tuple[np.ndarray, ...] | None = None
    moisture_nside: int | None = None
    moisture_layer_count: int = 1


@dataclass(frozen=True)
class ClimateForcing:
    """Forcing scalars captured with a climate snapshot (RFC 0025 §5).

    Persisted inside `ClimateFields` in v5 saves: future fields need defaults, or an
    `npz_save._RETIRED_FIELDS`/migration entry, so old manifests keep loading.
    """

    effective_axial_tilt_deg: float
    pressure_factor: float
    year_factor_land: float
    year_factor_ocean: float
    radiative_factor: float
    spectral_gain: float
    ice_contrast: float
    # Additive #1286 schema (plan v2 M2.1). Defaults keep older v5 snapshots loadable.
    # M2 writes convention 1; M3 activates 2 (material thermal); M4 activates 3 (split melt).
    # #1287 writes 4, which adds the pressure and gravity the wind and moisture saw.
    forcing_convention: int = 1
    ground_spectral_gain: float | None = None
    vegetation_spectral_gain: float | None = None
    ocean_spectral_gain: float | None = None
    ocean_radiative_factor: float | None = None
    snow_melt_gain: float | None = None
    ice_melt_gain: float | None = None
    # `None` sentinel distinguishes a pre-#1290 v5 snapshot from an explicit 1.0 Earth-year save;
    # `persistence._backfill_climate_forcing` resolves it from the validated world period on load.
    year_length_earth_years: float | None = None
    # Eccentricity and step-averaged sin(perihelion longitude) (#1290). Defaults match every
    # pre-#1290 circular-orbit save.
    eccentricity: float = 0.0
    perihelion_sin_mean: float = 0.0
    # The atmosphere the wind and moisture were solved in (#1287, convention 4). `None` is a
    # snapshot that predates it, left out of saves and replay fingerprints.
    effective_pressure_bar: float | None = field(default=None, metadata={OMIT_WHEN_DEFAULT: True})
    surface_gravity_m_s2: float | None = field(default=None, metadata={OMIT_WHEN_DEFAULT: True})
    # Extra deep exchange from tides this snapshot's ocean was solved with (#1288). Zero (every
    # Earth and pre-#1288 save) is left out of saves and replay fingerprints.
    tidal_diffusivity_m2_s: float = field(default=0.0, metadata={OMIT_WHEN_DEFAULT: True})

    @property
    def resolved_ground_gain(self) -> float:
        return self.spectral_gain if self.ground_spectral_gain is None else self.ground_spectral_gain

    @property
    def resolved_vegetation_gain(self) -> float:
        return self.spectral_gain if self.vegetation_spectral_gain is None else self.vegetation_spectral_gain

    @property
    def resolved_ocean_gain(self) -> float:
        return self.spectral_gain if self.ocean_spectral_gain is None else self.ocean_spectral_gain

    @property
    def resolved_ocean_radiative_factor(self) -> float:
        return self.radiative_factor if self.ocean_radiative_factor is None else self.ocean_radiative_factor

    @property
    def resolved_snow_melt_gain(self) -> float:
        return self.ice_contrast if self.snow_melt_gain is None else self.snow_melt_gain

    @property
    def resolved_ice_melt_gain(self) -> float:
        return self.ice_contrast if self.ice_melt_gain is None else self.ice_melt_gain

    def orbit_season(self) -> planet.OrbitSeason | None:
        if self.eccentricity == 0.0:
            return None
        return planet.OrbitSeason(
            eccentricity=float(self.eccentricity),
            perihelion_sin_mean=float(self.perihelion_sin_mean),
        )

    def seasonal_kwargs(self, surface: str = "land") -> dict[str, object]:
        if surface not in ("land", "ocean"):
            raise ValueError(f"surface must be 'land' or 'ocean', got {surface!r}")
        year_factor = self.year_factor_land if surface == "land" else self.year_factor_ocean
        kwargs: dict[str, object] = {
            "pressure_factor": self.pressure_factor,
            "year_factor": year_factor,
        }
        orbit = self.orbit_season()
        if orbit is not None:
            kwargs["orbit"] = orbit
        return kwargs

    @classmethod
    def from_world(cls, world: "World") -> "ClimateForcing":
        star_temperature = getattr(world, "star_temperature_k", planet.EARTH_SOLAR_TEMP_K)
        atmo = planet.effective_atmosphere(world)
        gains = planet.surface_spectral_gains(world)
        ocean_rf = planet.radiative_factor(
            world,
            spectral_gain=gains.ocean.raw_gain,
            greenhouse_optical_depth=atmo.greenhouse_optical_depth,
        )
        return cls(
            effective_axial_tilt_deg=planet.effective_axial_tilt_deg(world),
            pressure_factor=planet.pressure_factor(world),
            year_factor_land=planet.year_factor_land(world),
            year_factor_ocean=planet.year_factor_ocean(world),
            radiative_factor=planet.radiative_factor(world),
            spectral_gain=planet.star_spectrum(star_temperature).spectral_gain,
            ice_contrast=planet.star_ice_contrast(world),
            forcing_convention=4,
            ground_spectral_gain=gains.ground.raw_gain,
            vegetation_spectral_gain=gains.vegetation.raw_gain,
            ocean_spectral_gain=gains.ocean.raw_gain,
            ocean_radiative_factor=ocean_rf,
            snow_melt_gain=gains.snow.melt_gain,
            ice_melt_gain=gains.ice.melt_gain,
            year_length_earth_years=float(getattr(world, "year_length_earth_years", 1.0)),
            eccentricity=float(getattr(world, "eccentricity", 0.0)),
            perihelion_sin_mean=planet.perihelion_sin_mean(world),
            effective_pressure_bar=atmo.pressure_bar,
            surface_gravity_m_s2=planet.gravity_m_s2(world),
            tidal_diffusivity_m2_s=planet.tidal_diffusivity_m2_s(world),
        )


def forcing_for_fields(world: "World", fields: "ClimateFields") -> ClimateForcing:
    forcing = getattr(fields, "forcing", None)
    return forcing if forcing is not None else ClimateForcing.from_world(world)


@dataclass
class ClimateFields:
    lat_deg: np.ndarray  # (H,)
    lon_deg: np.ndarray  # (W,)
    world_xyz: np.ndarray  # (H, W, 3) unit vectors, for projecting cells onto the map
    elevation_m: np.ndarray  # (H, W)
    is_ocean: np.ndarray  # (H, W) bool
    lake_depth_m: np.ndarray  # (H, W) -- 0 where no lake/sea reaches; see _sample_elevation_and_crust
    land_temperature_c: np.ndarray  # (H, W) -- solar heating (+ lapse rate), unmoderated
    ocean_temperature_c: np.ndarray  # (H, W) -- final, current-advected
    air_temperature_c: np.ndarray  # (H, W) -- final, moderated toward nearby ocean
    # (H, W) annual-mean surface wind vector in eastward/northward m/s.
    wind_u: np.ndarray
    wind_v: np.ndarray
    current_u: np.ndarray  # (H, W) eastward, zero over land
    current_v: np.ndarray  # (H, W) northward, zero over land
    humidity_g_kg: np.ndarray  # (H, W), annual-mean specific humidity of the active column
    precipitation_mm: np.ndarray  # (H, W)
    biome_ids: np.ndarray  # (H, W) int, index into biomes.BIOME_NAMES/BIOME_COLORS
    swell_rows: np.ndarray  # (K,) int, sampled convergence points
    swell_cols: np.ndarray  # (K,) int
    # (H,) annual-mean top-of-atmosphere insolation, W/m² (#522) -- diagnostic, not read by
    # temperature. A class-level default so a climate_cache pickled before it existed loads.
    insolation_w_m2: np.ndarray | None = None
    moisture_history: ClimateMoistureHistory | None = None
    # Forcing snapshot used to solve this climate (RFC 0025). None on pre-RFC caches.
    forcing: ClimateForcing | None = None


# ---------------------------------------------------------------------------------------
# Elevation/crust sampling
# ---------------------------------------------------------------------------------------


def _sample_elevation_and_crust_with_indices(
    world: World,
    world_xyz: np.ndarray,
    node_cloud: tuple[np.ndarray, list[plates.Plate]] | None = None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray | None, list[plates.Plate]]:
    """Same as `_sample_elevation_and_crust`, also returning nearest-node indices and plates."""
    height, width, _ = world_xyz.shape
    all_points, plates_in_order = node_cloud if node_cloud is not None else plates.gather_node_positions(world.plates)
    flat_xyz = world_xyz.reshape(-1, 3)
    if not plates_in_order:
        node_sampling.invalidate_geometry(world)
        empty = np.zeros((height, width))
        return (
            empty, np.ones((height, width), dtype=bool), empty.copy(), empty.copy(),
            np.zeros((height, width), dtype=bool), None, [],
        )

    all_elev = plates.collect_all_elevation(plates_in_order)
    all_lake = plates.collect_all_lake_depth(plates_in_order)
    all_channel = plates.collect_all_channel_depth(plates_in_order)
    idx = node_sampling.current_sampler(world, all_points).indices(flat_xyz)
    elevation = all_elev[idx].reshape(height, width)
    is_ocean = hydrology.sample_is_ocean(world, world_xyz, elevation <= world.sea_level_m, solver=True)
    lake_depth = all_lake[idx].reshape(height, width)
    channel_depth = all_channel[idx].reshape(height, width)
    is_sea = hydrology.sample_is_sea(world, world_xyz, np.zeros((height, width), dtype=bool), solver=True)
    return elevation, is_ocean, lake_depth, channel_depth, is_sea, idx, plates_in_order


def _sample_elevation_and_crust(
    world: World,
    world_xyz: np.ndarray,
    node_cloud: tuple[np.ndarray, list[plates.Plate]] | None = None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Nearest-elevation-node resample of the *current* plate state onto the climate grid --
    same node sampler as the maps. Returns
    (elevation_m, is_ocean, lake_depth_m, channel_depth_m, is_sea), all (H, W). `is_ocean` is
    elevation-derived (below world.sea_level_m, live-adjustable via POST /world/controls -- see
    World.sea_level_m) *and* connectivity-filtered to the world ocean
    (hydrology.connected_ocean_mask, resampled from last step's hydrology cache): an enclosed
    interior depression below sea level is a lake/endorheic basin, not ocean."""
    elevation, is_ocean, lake_depth, channel_depth, is_sea, _, _ = _sample_elevation_and_crust_with_indices(
        world, world_xyz, node_cloud=node_cloud,
    )
    return elevation, is_ocean, lake_depth, channel_depth, is_sea


def sample_vegetation_cover(
    plates_in_order: list[plates.Plate],
    idx: np.ndarray | None,
    is_ocean: np.ndarray,
    lake_depth_m: np.ndarray,
    shape: tuple[int, ...],
) -> np.ndarray:
    """Masked opening-state vegetation cover proxy in [0, 1] using shared node indices (#1286)."""
    if idx is None or not plates_in_order:
        return np.zeros(shape, dtype=float)
    organic = plates.collect_all_soil_organic_content(plates_in_order)[idx].reshape(shape)
    soil_depth = plates.collect_all_soil_depth(plates_in_order)[idx].reshape(shape)
    glacier = plates.collect_all_glacier_depth(plates_in_order)[idx].reshape(shape)
    return np.where(
        is_ocean | (lake_depth_m > 0.0) | (glacier >= hydrology.GLACIER_VISIBLE_DEPTH_M) | (soil_depth <= 0.0),
        0.0,
        np.clip(organic, 0.0, 1.0),
    )


# ---------------------------------------------------------------------------------------
# Small shared array helpers (np.roll wraparound/gradients, closed-form offset sampling)
# ---------------------------------------------------------------------------------------


def _sample_at_offset(field: np.ndarray, dir_u: np.ndarray, dir_v: np.ndarray, dist_deg: float, lat_deg: np.ndarray) -> np.ndarray:
    """Samples `field` at each cell's own position offset by `dist_deg` along (dir_u, dir_v)
    (already unit-length), nearest-cell. Same closed-form lat/lon -> row/col technique used
    throughout this module for offset-position sampling (mountain tangent picking, wake
    lookback, current advection)."""
    height, width = field.shape
    if _climate_rust.can_sample_offset(field, dir_u, dir_v, dist_deg, lat_deg):
        sampled = _climate_rust.sample_at_offset(field, dir_u, dir_v, dist_deg, lat_deg)
        if sampled is not None:
            return sampled
    lat_grid = np.repeat(lat_deg[:, None], width, axis=1)
    lon_deg = -180.0 + (np.arange(width) + 0.5) * (360.0 / width)
    cos_lat = np.clip(np.cos(np.radians(lat_grid)), 0.15, 1.0)

    dst_lat = lat_grid + dir_v * dist_deg
    dst_lon = lon_deg[None, :] + dir_u * dist_deg / cos_lat

    dst_row = np.clip(np.round((90.0 - dst_lat) / (180.0 / height) - 0.5).astype(np.int64), 0, height - 1)
    dst_col = np.round((dst_lon + 180.0) / (360.0 / width) - 0.5).astype(np.int64) % width
    return field[dst_row, dst_col]


def _rotate_90(x: np.ndarray, y: np.ndarray, sign) -> tuple[np.ndarray, np.ndarray]:
    """Rotate (x, y) by 90 degrees (positive `sign` = counterclockwise in (east, north))."""
    return -sign * y, sign * x


def _cancel_and_redirect(
    u: np.ndarray, v: np.ndarray, nx: np.ndarray, ny: np.ndarray,
    tangent_x: np.ndarray, tangent_y: np.ndarray, has_obstacle: np.ndarray, speedup_factor: float,
) -> tuple[np.ndarray, np.ndarray]:
    """The mechanism shared by both wind-around-mountains and current-around-coast: cancel
    whatever velocity component points *into* the obstacle (along the outward normal
    `(nx, ny)`) and redirect that same magnitude into the tangential direction
    `(tangent_x, tangent_y)`, scaled up by `speedup_factor` (a real funneling/nozzle effect
    -- the same water/air squeezed along a narrower effective path has to move faster).
    Callers differ only in how `(nx, ny)` and `(tangent_x, tangent_y)` are derived -- a fixed
    hemisphere sense for ocean coastal deflection (real boundary currents have a
    Coriolis-preferred circulation direction), local topology for mountain deflection
    (mesoscale flow-splitting doesn't)."""
    normal_component = u * nx + v * ny
    into_obstacle = np.clip(-normal_component, 0.0, None)
    redirected = into_obstacle * speedup_factor
    u2 = np.where(has_obstacle, u + into_obstacle * nx + redirected * tangent_x, u)
    v2 = np.where(has_obstacle, v + into_obstacle * ny + redirected * tangent_y, v)
    return u2, v2


def weighted_sample_without_replacement(rng: np.random.Generator, weights: np.ndarray, k: int) -> np.ndarray:
    """Indices of up to `k` points sampled without replacement, probability proportional to
    `weights` (zero-weight points never selected). Used by `compute_ocean_swells` below for
    weighted swell placement, and (public, not module-private, for exactly this reason) by
    render_image.py's HEALPix-native swell placement for V2 worlds."""
    positive = weights > 0
    n_positive = int(np.sum(positive))
    if n_positive == 0:
        return np.array([], dtype=int)
    k = min(k, n_positive)
    idx = np.flatnonzero(positive)
    p = weights[idx].astype(float)
    p /= p.sum()
    return rng.choice(idx, size=k, replace=False, p=p)


# ---------------------------------------------------------------------------------------
# Insolation (the heating index and insolation flux are in insolation.py)
# ---------------------------------------------------------------------------------------

# --- Ice ages --------------------------------------------------------------------------
# `World.ice_age_period_years` (the Controls "Ice Age Frequency" slider, 0 = disabled) sets
# the full period of a slow glacial<->interglacial swing driven purely by `elapsed_years`.
# `ice_age_glacial_intensity` is a raised cosine in [0, 1] -- 0 at t=0 (a fresh world starts
# interglacial) and at every whole multiple of the period, 1 at the half-period glacial
# maximum. `ice_age_cooling_c` turns that into a single uniform temperature depression added
# to *both* the land and ocean baselines in `compute_climate`, so every downstream consumer
# (air temperature, biomes, hydrology's freeze / glacier-growth terms, erosion) feels the ice
# age through the one temperature field it already reads -- no separate causal channel. The
# cooling has no spatial structure of its own: the poles cross into permanent-ice territory
# first simply because they start coldest. ICE_AGE_MAX_COOLING_C is picked to roughly match a
# real Pleistocene glacial-maximum global mean cooling (~4-7 C) with headroom, not calibrated
# against a specific target.
ICE_AGE_MAX_COOLING_C = 8.0


def ice_age_glacial_intensity(world: "World") -> float:
    """Raised-cosine glacial intensity in [0, 1] for the world's current `elapsed_years` --
    0 outside an ice-age cycle (period 0) and at every whole multiple of the period, 1 at the
    half-period glacial maximum. Deterministic in `elapsed_years` alone, so a render and the
    step that produced it agree, and a replayed session reproduces the same cycle."""
    period = getattr(world, "ice_age_period_years", 0.0) or 0.0
    if period <= 0.0:
        return 0.0
    phase = 2.0 * np.pi * (world.elapsed_years / period)
    return float(0.5 * (1.0 - np.cos(phase)))


def ice_age_cooling_c(world: "World") -> float:
    """Uniform temperature depression (C, >= 0) for the world's current point in its ice-age
    cycle -- `ICE_AGE_MAX_COOLING_C` scaled by `ice_age_glacial_intensity`. 0 when ice ages
    are disabled."""
    return ICE_AGE_MAX_COOLING_C * ice_age_glacial_intensity(world)


# ---------------------------------------------------------------------------------------
# Temperature: land (solar heating + lapse rate), ocean baseline, air (moderated)
# ---------------------------------------------------------------------------------------

# The heating-index -> temperature calibration (LAND_TEMP_*/WATER_TEMP_*) is in
# insolation.py; the lapse rate is applied only here.
LAPSE_RATE_C_PER_KM = 7.5


def compute_land_sea_level_temperature(
    insolation_row: np.ndarray, world: "World | None" = None, spectral_gain: float | None = None
) -> np.ndarray:
    """Calibrated sea-level land temperature through the shared radiative helper (RFC 0025 §2)."""
    base = LAND_TEMP_MIN_C + LAND_TEMP_RANGE_C * insolation_row
    return planet.radiative_temperature_c(world, base, spectral_gain)


def compute_ocean_sea_level_temperature(
    insolation_row: np.ndarray, world: "World | None" = None, spectral_gain: float | None = None
) -> np.ndarray:
    """Calibrated sea-level ocean temperature through the shared radiative helper."""
    base = WATER_TEMP_MIN_C + WATER_TEMP_RANGE_C * insolation_row
    return planet.radiative_temperature_c(world, base, spectral_gain)


def compute_land_temperature(
    insolation_row: np.ndarray,
    elevation_m: np.ndarray,
    world: "World | None" = None,
    spectral_gain: float | None = None,
) -> np.ndarray:
    """Solar heating only (the user's own description), plus elevation-based lapse-rate
    cooling -- kept as part of the *same* base-heating formula rather than a separate causal
    channel (mountains being cold is a consequence of solar heating at altitude, not an
    extra input). Radiative scaling happens in Kelvin before the lapse subtraction (RFC 0025 §2)."""
    base = compute_land_sea_level_temperature(insolation_row, world, spectral_gain)[:, None]
    altitude_cooling = LAPSE_RATE_C_PER_KM * np.clip(elevation_m, 0.0, None) / 1000.0
    return base - altitude_cooling


def air_temperature_at_elevation(
    air_temperature_c: np.ndarray, base_elevation_m: np.ndarray, target_elevation_m: np.ndarray
) -> np.ndarray:
    """Adjust near-surface air temperature from the terrain elevation to a nearby surface
    elevation with the model's standard lapse rate. Lake water surfaces and glacier surfaces
    use the same adjustment from the bed (RFC 0014 D3 and RFC 0015 D7)."""
    return np.asarray(air_temperature_c, dtype=float) - LAPSE_RATE_C_PER_KM * (
        np.asarray(target_elevation_m, dtype=float) - np.asarray(base_elevation_m, dtype=float)
    ) / 1000.0


def compute_ocean_temperature_baseline(
    insolation_row: np.ndarray,
    height: int,
    width: int,
    world: "World | None" = None,
    spectral_gain: float | None = None,
) -> np.ndarray:
    """Pre-advection zonal baseline -- narrower range and a freezing floor relative to land,
    since water has far more thermal inertia."""
    base = compute_ocean_sea_level_temperature(insolation_row, world, spectral_gain)[:, None]
    return np.repeat(base, width, axis=1) if base.shape[1] == 1 else base


# Diffusion applied to the radiative-equilibrium surface temperature by
# `compute_air_temperature_diagnostic` below -- weighted Jacobi passes (each cell moved a
# fraction of the way toward its 4-neighbour mean), longitude-wrapping. Tuned (6 passes at
# weight 0.5, benchmarked against a 15-step CFD run across three seeds -- see GitHub issue #118) to a
# gentle smear: it lifts land-biome agreement with the CFD from ~90% (raw equilibrium) to
# ~91%, and heavier smoothing doesn't help. Deliberately *not* the aggressive full-strength
# `_smooth_field` (no self term) the mountain-gradient pipeline uses.
AIR_TEMP_DIFFUSION_ITERATIONS = 1
AIR_TEMP_DIFFUSION_WEIGHT = 0.5


def compute_air_temperature_diagnostic(
    land_temperature_c: np.ndarray, ocean_temperature_c: np.ndarray, is_ocean: np.ndarray,
) -> np.ndarray:
    """Mix land air temperature horizontally and keep ocean air at the advected SST.

    This annual field supplies surface processes and statistics (#1109).
    LFPM evaluates land temperature separately on its seasonal grid.
    """
    equilibrium = np.where(is_ocean, ocean_temperature_c, land_temperature_c).astype(float)
    smoothed = equilibrium
    for _ in range(AIR_TEMP_DIFFUSION_ITERATIONS):
        neighbour_mean = 0.25 * (
            np.roll(smoothed, -1, axis=1) + np.roll(smoothed, 1, axis=1)
            + np.roll(smoothed, -1, axis=0) + np.roll(smoothed, 1, axis=0)
        )
        smoothed = smoothed + AIR_TEMP_DIFFUSION_WEIGHT * (neighbour_mean - smoothed)
    # Ocean cells stay exactly on their own baseline -- `compute_climate` shows
    # ocean_temperature_c (the current-advected diagnostic) over water anyway, but keeping the
    # returned field self-consistent avoids a diffused seam bleeding across coastlines into
    # the land values that *are* displayed.
    return np.where(is_ocean, equilibrium, smoothed)


# ---------------------------------------------------------------------------------------
# Ocean currents (+ swells)
# ---------------------------------------------------------------------------------------

CORIOLIS_DEFLECTION_DEG = 35.0
DEFLECTION_SPEEDUP_FACTOR = 1.35
COASTAL_SMOOTHING_ITERATIONS = 8
COASTAL_SMOOTHING_WEIGHT = 0.35
COASTAL_RESTORE_FRACTION = 0.12
SWIRL_PEAK_DIST_DEG = 22.0
SWIRL_DECAY_DIST_DEG = 18.0
SWIRL_MAX_SEARCH_DIST_DEG = SWIRL_PEAK_DIST_DEG + 4.0 * SWIRL_DECAY_DIST_DEG
SWIRL_SPEED_FRACTION = 0.7
CIRCUMGLOBAL_SPEEDUP_FACTOR = 1.6
WAKE_LOOKBACK_STEPS = 4
WAKE_MIN_SPEED_FACTOR = 0.45
WAKE_MIXING_ANGLE_MAX_DEG = 50.0
MAX_OCEAN_SWELLS = 25
OCEAN_SWELL_CONVERGENCE_REFERENCE = 2.5


def _ekman_current(wind_u: np.ndarray, wind_v: np.ndarray, lat_deg: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    hemisphere = np.where(lat_deg >= 0, 1.0, -1.0)[:, None]
    theta = np.radians(-CORIOLIS_DEFLECTION_DEG * hemisphere)
    cos_t, sin_t = np.cos(theta), np.sin(theta)
    u = wind_u * cos_t - wind_v * sin_t
    v = wind_u * sin_t + wind_v * cos_t
    return u, v


def _coastal_normal(is_ocean: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    is_land = ~is_ocean
    north_is_land = np.roll(is_land, 1, axis=0)
    south_is_land = np.roll(is_land, -1, axis=0)
    east_is_land = np.roll(is_land, -1, axis=1)
    west_is_land = np.roll(is_land, 1, axis=1)

    push_x = west_is_land.astype(float) - east_is_land.astype(float)
    push_y = south_is_land.astype(float) - north_is_land.astype(float)
    mag = np.hypot(push_x, push_y)
    has_coast = is_ocean & (mag > _EPS)
    safe_mag = np.where(mag > _EPS, mag, 1.0)
    return push_x / safe_mag, push_y / safe_mag, has_coast


def _deflect_into_coast(u: np.ndarray, v: np.ndarray, is_ocean: np.ndarray, lat_deg: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    nx, ny, has_coast = _coastal_normal(is_ocean)
    hemisphere = np.where(lat_deg >= 0, 1.0, -1.0)[:, None]
    tangent_x, tangent_y = _rotate_90(nx, ny, hemisphere)
    return _cancel_and_redirect(u, v, nx, ny, tangent_x, tangent_y, has_coast, DEFLECTION_SPEEDUP_FACTOR)


def _smooth_along_coast(u: np.ndarray, v: np.ndarray, is_ocean: np.ndarray, lat_deg: np.ndarray, ambient_u: np.ndarray, ambient_v: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Jacobi neighbor-average (ocean-only), re-deflected each pass, leaking a small
    fraction back toward the ambient (pre-deflection) value each pass so the deflection's
    reach along a coast is real but bounded, not an unbounded diffusion of the whole basin."""
    if (_climate_rust.supports_grid(is_ocean, u, v, ambient_u, ambient_v)
        and _climate_rust.supports_lat(lat_deg, is_ocean.shape[0])):
        return _climate_rust.smooth_along_coast(
            u, v, is_ocean, lat_deg, ambient_u, ambient_v,
            COASTAL_SMOOTHING_ITERATIONS, COASTAL_SMOOTHING_WEIGHT,
            COASTAL_RESTORE_FRACTION, DEFLECTION_SPEEDUP_FACTOR, _EPS,
        )
    ocean_f = is_ocean.astype(float)

    def neighbor_average(field: np.ndarray) -> np.ndarray:
        masked = field * ocean_f
        total = (
            np.roll(masked, -1, axis=1) + np.roll(masked, 1, axis=1)
            + np.roll(masked, -1, axis=0) + np.roll(masked, 1, axis=0)
        )
        count = (
            np.roll(ocean_f, -1, axis=1) + np.roll(ocean_f, 1, axis=1)
            + np.roll(ocean_f, -1, axis=0) + np.roll(ocean_f, 1, axis=0)
        )
        return np.divide(total, count, out=np.zeros_like(total), where=count > 0)

    for _ in range(COASTAL_SMOOTHING_ITERATIONS):
        avg_u, avg_v = neighbor_average(u), neighbor_average(v)
        u = u + COASTAL_SMOOTHING_WEIGHT * (avg_u - u)
        v = v + COASTAL_SMOOTHING_WEIGHT * (avg_v - v)
        u = u + COASTAL_RESTORE_FRACTION * (ambient_u - u)
        v = v + COASTAL_RESTORE_FRACTION * (ambient_v - v)
        u, v = _deflect_into_coast(u, v, is_ocean, lat_deg)
    return u, v


def _land_swirl_current(wind_u: np.ndarray, wind_v: np.ndarray, is_ocean: np.ndarray, lat_deg: np.ndarray, world_xyz: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Rotational swirl around every landmass -- keyed off nearest *land cell* (a cKDTree
    chord-distance query, nearest-cell rather than a connected-landmass grouping), ramping
    up from 0 at the coast to full strength at SWIRL_PEAK_DIST_DEG, decaying exponentially
    beyond that. Real
    ocean gyres are wind-driven *and* basin-shaped; Ekman + coastal deflection alone gives
    flat latitude-banded flow with no closed loops (see module docstring) -- this is what
    actually produces current-like circulation."""
    height, width = is_ocean.shape
    is_land = ~is_ocean
    if not np.any(is_land):
        return np.zeros((height, width)), np.zeros((height, width))

    land_xyz = world_xyz.reshape(-1, 3)[is_land.reshape(-1)]
    query_points = world_xyz.reshape(-1, 3)
    tree = SpatialIndex(land_xyz)
    chord_dist, nearest_idx = tree.query(query_points, workers=plates.query_workers(len(query_points)))
    dist_rad = 2.0 * np.arcsin(np.clip(chord_dist / 2.0, 0.0, 1.0)).reshape(height, width)
    dist_deg = np.degrees(dist_rad)

    # Outward-from-land direction: this cell's own position minus the nearest land cell's --
    # a genuine 3D tangent-plane-ish direction rather than a lat/lon offset (a simplification
    # that fits a purely equirectangular grid; a real vector difference works directly here
    # since 3D unit-vector positions are already on hand).
    nearest_land_xyz = land_xyz[nearest_idx].reshape(height, width, 3)
    to_here = world_xyz - nearest_land_xyz
    # Project out the radial (through-the-sphere) component, keep only the tangent-plane
    # part, matching this module's other 2D (east, north) vector fields. `north = p x east`
    # is the standard sphere tangent-frame identity (verified: at (lat, lon) it equals
    # d/dlat of the position exactly).
    east = np.stack([-np.sin(np.radians(_lon_grid(width, height))), np.cos(np.radians(_lon_grid(width, height))), np.zeros((height, width))], axis=-1)
    north = np.cross(world_xyz, east)
    radial_east = np.sum(to_here * east, axis=-1)
    radial_north = np.sum(to_here * north, axis=-1)
    radial_mag = np.hypot(radial_east, radial_north) + _EPS
    r_east, r_north = radial_east / radial_mag, radial_north / radial_mag

    hemisphere = np.where(lat_deg >= 0, 1.0, -1.0)[:, None]
    t_east, t_north = _rotate_90(r_east, r_north, hemisphere)

    ramp_up = np.clip(dist_deg / SWIRL_PEAK_DIST_DEG, 0.0, 1.0)
    ramp_down = np.exp(-np.maximum(dist_deg - SWIRL_PEAK_DIST_DEG, 0.0) / SWIRL_DECAY_DIST_DEG)
    profile = np.where(dist_deg <= SWIRL_PEAK_DIST_DEG, ramp_up, ramp_down)
    profile = np.where(dist_deg <= SWIRL_MAX_SEARCH_DIST_DEG, profile, 0.0)
    wind_speed = np.hypot(wind_u, wind_v)
    magnitude = SWIRL_SPEED_FRACTION * wind_speed * profile
    return t_east * magnitude, t_north * magnitude


def _lon_grid(width: int, height: int) -> np.ndarray:
    lon_deg = -180.0 + (np.arange(width) + 0.5) * (360.0 / width)
    return np.repeat(lon_deg[None, :], height, axis=0)


def _circumglobal_row_boost(is_ocean: np.ndarray) -> np.ndarray:
    is_open_row = ~np.any(~is_ocean, axis=1)
    return np.where(is_open_row[:, None], CIRCUMGLOBAL_SPEEDUP_FACTOR, 1.0)


def _upstream_obstacle_step_distance(is_obstacle: np.ndarray, dir_u: np.ndarray, dir_v: np.ndarray, lat_deg: np.ndarray, steps: int) -> np.ndarray:
    height, width = is_obstacle.shape
    nearest_step = np.full((height, width), steps + 1, dtype=np.int32)
    found = np.zeros((height, width), dtype=bool)
    for step in range(1, steps + 1):
        upstream_here = _sample_at_offset(is_obstacle, -dir_u, -dir_v, step * _REFERENCE_CELL_DEG, lat_deg)
        newly_found = upstream_here & ~found
        nearest_step[newly_found] = step
        found |= upstream_here
    return nearest_step


def _apply_current_wake(u: np.ndarray, v: np.ndarray, is_ocean: np.ndarray, lat_deg: np.ndarray, mixing_noise: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    speed = np.hypot(u, v)
    has_current = speed > 1e-6
    dir_u = np.divide(u, speed, out=np.zeros_like(speed), where=has_current)
    dir_v = np.divide(v, speed, out=np.zeros_like(speed), where=has_current)

    nearest_step = _upstream_obstacle_step_distance(~is_ocean, dir_u, dir_v, lat_deg, WAKE_LOOKBACK_STEPS)
    in_wake = has_current & (nearest_step <= WAKE_LOOKBACK_STEPS)
    wake_strength = np.where(in_wake, 1.0 - (nearest_step - 1) / WAKE_LOOKBACK_STEPS, 0.0)
    speed_factor = 1.0 - wake_strength * (1.0 - WAKE_MIN_SPEED_FACTOR)

    mix_angle = np.radians((mixing_noise - 0.5) * 2.0 * WAKE_MIXING_ANGLE_MAX_DEG) * wake_strength
    cos_m, sin_m = np.cos(mix_angle), np.sin(mix_angle)
    u_mixed = u * cos_m - v * sin_m
    v_mixed = u * sin_m + v * cos_m
    return u_mixed * speed_factor, v_mixed * speed_factor


def compute_ocean_currents(
    wind_u: np.ndarray, wind_v: np.ndarray, is_ocean: np.ndarray, lat_deg: np.ndarray, world_xyz: np.ndarray, mixing_noise: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """Ekman base + land swirl + circumglobal boost, then coastal deflection/smoothing/wake.
    Zero over land throughout."""
    u, v = _ekman_current(wind_u, wind_v, lat_deg)
    swirl_u, swirl_v = _land_swirl_current(wind_u, wind_v, is_ocean, lat_deg, world_xyz)
    u, v = u + swirl_u, v + swirl_v
    boost = _circumglobal_row_boost(is_ocean)
    u, v = u * boost, v * boost

    ambient_u, ambient_v = u.copy(), v.copy()
    u, v = _deflect_into_coast(u, v, is_ocean, lat_deg)
    u, v = _smooth_along_coast(u, v, is_ocean, lat_deg, ambient_u, ambient_v)
    u, v = _apply_current_wake(u, v, is_ocean, lat_deg, mixing_noise)

    u = np.where(is_ocean, u, 0.0)
    v = np.where(is_ocean, v, 0.0)
    return u, v


def compute_ocean_swells(current_u: np.ndarray, current_v: np.ndarray, is_ocean: np.ndarray, rng: np.random.Generator) -> tuple[np.ndarray, np.ndarray]:
    """Convergence (negative divergence) of the current field, weighted-sampled at up to
    MAX_OCEAN_SWELLS points -- visible where two currents collide and pile water up."""
    east = np.roll(current_u, -1, axis=1)
    west = np.roll(current_u, 1, axis=1)
    north = np.roll(current_v, 1, axis=0)
    south = np.roll(current_v, -1, axis=0)
    divergence = (east - west) / 2.0 + (north - south) / 2.0
    convergence = np.clip(-divergence, 0.0, None)
    convergence = np.where(is_ocean, convergence, 0.0)
    convergence = np.clip(convergence / OCEAN_SWELL_CONVERGENCE_REFERENCE, 0.0, 1.0)

    flat = convergence.reshape(-1)
    picked = weighted_sample_without_replacement(rng, flat, MAX_OCEAN_SWELLS)
    rows, cols = np.unravel_index(picked, convergence.shape)
    return rows, cols


# ---------------------------------------------------------------------------------------
# Ocean temperature advection
# ---------------------------------------------------------------------------------------

ADVECTION_DISTANCE_DEG = 6.0


@lru_cache(maxsize=8)
def _ocean_remap_ops(nside: int, shape: tuple[int, int], planet_radius_m: float):
    """Conservative HEALPix-to-lat/lon overlap matrix for the ocean solve grid."""
    from .. import healpix_grid
    from .lfpm_remap import area_remap

    grid = healpix_grid.build(nside, planet_radius_m)
    return area_remap(grid, shape)


@lru_cache(maxsize=8)
def _ocean_interp_ops(nside: int, shape: tuple[int, int], planet_radius_m: float):
    """Cached inverse-distance HEALPix->lat/lon weights for smooth ocean remapping (#1383).

    Returns `(indices, weights)` of shape `(4, height * width)` in row-major climate-grid
    order, matching `_build_grid`: the four nearest solver cell centers to each climate cell
    center, weighted by inverse squared distance. Normalizing over wet neighbours at run time
    keeps land cells from dragging coastal values toward zero. (Astropy's bilinear HEALPix
    weights are not used: its kernel produces negative/missing weights at many cell
    boundaries, which showed up as NaNs over the ocean.)
    """
    from scipy.spatial import cKDTree

    from .. import healpix_grid

    grid = healpix_grid.build(nside, planet_radius_m)
    _, _, world_xyz = _build_grid(*shape)
    distances, indices = cKDTree(grid.world_xyz).query(
        world_xyz.reshape(-1, 3), k=4, workers=plates.query_workers(world_xyz.shape[0] * world_xyz.shape[1]),
    )
    inverse = 1.0 / np.maximum(distances, 1e-6) ** 2
    weights = inverse / inverse.sum(axis=1, keepdims=True)
    indices = np.ascontiguousarray(indices.T, dtype=np.intp)
    weights = np.ascontiguousarray(weights.T, dtype=np.float64)
    indices.flags.writeable = False
    weights.flags.writeable = False
    return indices, weights


def _remap_ocean_wet(
    full: np.ndarray,
    overlaps,
    wet_fraction: np.ndarray,
    interp_indices: np.ndarray,
    interp_weights: np.ndarray,
    wet_weight: np.ndarray,
    smoothable: np.ndarray,
) -> np.ndarray:
    """Remap one already-wet-masked global ocean field to the flat climate grid (#1383)."""
    mass = np.asarray(overlaps @ full).ravel()
    conservative = np.zeros_like(mass)
    np.divide(mass, wet_fraction, out=conservative, where=wet_fraction > 0.0)
    # Smooth interpolation over wet cells only; cells with no wet neighbour keep the
    # conservative overlap value so tiny coasts still get the solver's value.
    smooth = np.sum(interp_weights * full[interp_indices], axis=0)
    mapped = conservative.copy()
    np.divide(smooth, wet_weight, out=smooth, where=smoothable)
    mapped[smoothable] = smooth[smoothable]
    return mapped


def solve_ocean_climate(
    world: "World",
    seasonal,
    *,
    effective_tilt_deg: float,
    cooling_c: float,
    spectral_gain: float,
    height: int,
    width: int,
    tidal_diffusivity_m2_s: float = 0.0,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray] | None:
    """Drive the Rust ocean solver from the annual wind and return gridded fields.

    Returns `(current_u, current_v, ocean_temperature_c, ocean_baseline_c)` on the
    `(height, width)` climate grid. The solver runs on the world's selected ocean HEALPix
    mesh (`World.ocean_nside`, default `CLIMATE_OCEAN_NSIDE`, downsampled from the moisture
    grid when coarser). Wet-cell values are smoothly interpolated onto the climate grid
    from the nearest solver cell centers, normalized over wet neighbours so land cells
    don't bleed into coasts; cells with no wet interpolation neighbour fall back to
    conservative area remapping (#1383). Returns None when the ocean has no wet-wet faces
    (all land or a single-cell basin), so the caller can use the diagnostic coastal-current
    fallback.
    """
    from .. import healpix_grid
    from . import ocean
    from .climate_wind import restrict_wind_to_parent

    lat_deg, _, _ = _build_grid(height, width)
    insolation_row = compute_heating_index(lat_deg, effective_tilt_deg, 1.0)
    ocean_baseline_c = compute_ocean_temperature_baseline(
        insolation_row, height, width, world=world, spectral_gain=spectral_gain,
    ) - cooling_c

    coarse = seasonal.geometry.coarse
    coarse_wet = np.asarray(seasonal.coarse_ocean, dtype=bool)
    if not coarse_wet.any():
        return None

    radius_m = planet.radius_m(world)
    coarse_terrain = seasonal.geometry.restrict(seasonal.terrain)
    requested_nside = int(getattr(world, "ocean_nside", ocean.CLIMATE_OCEAN_NSIDE))
    target_nside = min(coarse.nside, requested_nside)
    grid = coarse
    wet_mask = coarse_wet
    mesh_terrain = coarse_terrain
    if target_nside < coarse.nside:
        candidate_grid = healpix_grid.build(target_nside, radius_m)
        ratio = (coarse.nside // target_nside) ** 2
        candidate_mask = coarse_wet.reshape(-1, ratio).mean(axis=1) >= 0.5
        if candidate_mask.sum() >= 4:
            grid = candidate_grid
            wet_mask = candidate_mask
            mesh_terrain = coarse_terrain.reshape(-1, ratio).mean(axis=1)
    if not wet_mask.any():
        return None

    # Annual-mean wind components on the ocean HEALPix mesh.
    seasons = seasonal.wind.seasons
    wind_e = np.zeros(grid.npix)
    wind_n = np.zeros(grid.npix)
    for season in seasons:
        u, v, _ = restrict_wind_to_parent(season, seasonal.wind_geometry, grid)
        wind_e += u
        wind_n += v
    wind_e /= len(seasons)
    wind_n /= len(seasons)

    # Bathymetry from the same node-sampled terrain the wind sees.
    def build_mesh(nside, mask, terrain_m):
        depth = np.where(mask, np.maximum(world.sea_level_m - terrain_m, 0.0), 0.0)
        depth = np.minimum(depth, ocean.CLIMATE_OCEAN_MAX_DEPTH_M)
        depth = np.where(mask, np.maximum(depth, ocean.CLIMATE_OCEAN_PARAMS.min_depth_m), 0.0)
        return ocean.build_ocean_mesh(
            nside, mask, depth_m=depth,
            omega_rad_s=planet.angular_velocity_rad_s(world, "wind"),
            planet_radius_m=radius_m,
        )

    mesh = build_mesh(grid.nside, wet_mask, mesh_terrain)
    if mesh.n_faces == 0 and grid.nside != coarse.nside:
        grid = coarse
        wet_mask = coarse_wet
        mesh_terrain = coarse_terrain
        if not wet_mask.any():
            return None
        mesh = build_mesh(grid.nside, wet_mask, mesh_terrain)
    if mesh.n_faces == 0:
        return None

    cell_insolation = compute_heating_index(np.degrees(mesh.lat_rad), effective_tilt_deg, 1.0)
    sst_eq = compute_ocean_sea_level_temperature(
        cell_insolation, world=world, spectral_gain=spectral_gain,
    ) - cooling_c
    deep_temp = np.maximum(-1.8, sst_eq - 9.0 * np.cos(mesh.lat_rad) ** 2)
    params = ocean.CLIMATE_OCEAN_PARAMS
    if tidal_diffusivity_m2_s > 0.0:  # Earth passes the unchanged production object
        params = replace(params, tidal_diffusivity_m2_s=tidal_diffusivity_m2_s)
    state = ocean.solve_ocean_spinup(
        mesh,
        wind_e[mesh.wet_indices],
        wind_n[mesh.wet_indices],
        sst_eq,
        days=ocean.CLIMATE_OCEAN_SPINUP_DAYS,
        cfl_safety=ocean.CLIMATE_OCEAN_CFL_SAFETY,
        params=params,
        deep_temp_c=deep_temp,
        include_surface_velocity=True,
    )

    overlaps, target_fraction = _ocean_remap_ops(mesh.nside, (height, width), float(mesh.planet_radius_m))
    wet_fraction = np.asarray(overlaps @ wet_mask.astype(float)).ravel()
    has_ocean = (wet_fraction > 0.0).reshape(height, width)
    interp_indices, interp_weights = _ocean_interp_ops(
        mesh.nside, (height, width), float(mesh.planet_radius_m),
    )
    wet_weight = np.sum(interp_weights * wet_mask[interp_indices], axis=0)
    smoothable = wet_weight > _EPS

    def remap_wet(values: np.ndarray) -> np.ndarray:
        full = state.expand_global(mesh, values, fill=0.0) * wet_mask
        mapped = _remap_ocean_wet(
            full, overlaps, wet_fraction, interp_indices, interp_weights, wet_weight, smoothable,
        )
        return mapped.reshape(height, width)

    surface_e = state.u_surf_east if state.u_surf_east is not None else state.u_east
    surface_n = state.u_surf_north if state.u_surf_north is not None else state.u_north
    current_u = np.where(has_ocean, remap_wet(surface_e), 0.0)
    current_v = np.where(has_ocean, remap_wet(surface_n), 0.0)
    ocean_temperature_c = np.where(has_ocean, remap_wet(state.sst_c), ocean_baseline_c)
    return current_u, current_v, ocean_temperature_c, ocean_baseline_c


def advect_ocean_temperature(baseline_c: np.ndarray, current_u: np.ndarray, current_v: np.ndarray, is_ocean: np.ndarray, lat_deg: np.ndarray) -> np.ndarray:
    """Semi-Lagrangian: each ocean cell samples the baseline zonal temperature at a fixed
    distance *upstream* along its own current -- the surface expression of real
    thermohaline heat transport (warm equatorial water carried poleward along boundary
    currents)."""
    height, width = baseline_c.shape
    speed = np.hypot(current_u, current_v)
    has_current = speed > 1e-6
    dir_u = np.divide(current_u, speed, out=np.zeros_like(speed), where=has_current)
    dir_v = np.divide(current_v, speed, out=np.zeros_like(speed), where=has_current)

    lat_grid = np.repeat(lat_deg[:, None], width, axis=1)
    lon_deg = -180.0 + (np.arange(width) + 0.5) * (360.0 / width)
    cos_lat = np.clip(np.cos(np.radians(lat_grid)), 0.15, 1.0)

    src_lat = lat_grid - dir_v * ADVECTION_DISTANCE_DEG
    src_lon = lon_deg[None, :] - dir_u * ADVECTION_DISTANCE_DEG / cos_lat
    src_row = np.clip(np.round((90.0 - src_lat) / (180.0 / height) - 0.5).astype(np.int64), 0, height - 1)
    src_col = np.round((src_lon + 180.0) / (360.0 / width) - 0.5).astype(np.int64) % width

    sampled = baseline_c[src_row, src_col]
    valid = is_ocean & has_current & is_ocean[src_row, src_col]
    return np.where(valid, sampled, baseline_c)


# Converts the unitless humidity index in old pickles to g/kg (#522). Weathering
# uses the same historical reference to scale its specific-humidity input.
HUMIDITY_INDEX_G_KG = 12.3

# Depths that saturate the lake and channel contributions to inland-water coverage.
# Shared by production climate and the RFC 0022 replay reference.
LAKE_EVAPORATION_REFERENCE_DEPTH_M = 20.0
RIVER_EVAPORATION_REFERENCE_DEPTH_M = 50.0


# ---------------------------------------------------------------------------------------
# Top-level pipeline
# ---------------------------------------------------------------------------------------


def _compute_land_temperature_grid(
    world: World,
    insolation_row: np.ndarray,
    elevation_m: np.ndarray,
    is_ocean: np.ndarray,
    lake_depth_m: np.ndarray,
    idx: np.ndarray | None,
    plates_in_order: list[plates.Plate],
) -> np.ndarray:
    """Land temperature using per-surface ground/vegetation spectral absorption (#1286)."""
    gains = planet.surface_spectral_gains(world)
    if gains.ground.raw_gain == 1.0 and gains.vegetation.raw_gain == 1.0:
        return compute_land_temperature(insolation_row, elevation_m, world=world, spectral_gain=1.0)
    if gains.ground.raw_gain == gains.vegetation.raw_gain or idx is None or not plates_in_order:
        return compute_land_temperature(
            insolation_row, elevation_m, world=world, spectral_gain=gains.ground.raw_gain,
        )
    cover = sample_vegetation_cover(plates_in_order, idx, is_ocean, lake_depth_m, elevation_m.shape)
    land_gain = planet.land_spectral_gain(gains, cover)
    base_land = (LAND_TEMP_MIN_C + LAND_TEMP_RANGE_C * insolation_row)[:, None]
    land_sea_level = planet.radiative_temperature_array_c(world, base_land, land_gain)
    return land_sea_level - LAPSE_RATE_C_PER_KM * np.clip(elevation_m, 0.0, None) / 1000.0


@trace.traced("Resolving climate", trace.HYDRO, user=True)
def compute_climate(
    world: World,
    height: int = GRID_HEIGHT,
    width: int = GRID_WIDTH,
    node_cloud: tuple[np.ndarray, list[plates.Plate]] | None = None,
    skip_moisture: bool = False,
    *,
    on_moisture_solved: MoistureObserver | None = None,
    moisture_layers: MoistureLayerStructure | None = None,
    moisture_warm_start: bool = True,
    moisture_paired_preconditioner: bool = False,
    moisture_coarse_start: bool = False,
    lagged_rain_mm: np.ndarray | None = None,
) -> ClimateFields:
    """Resolve annual fields from the current plate surface.

    Reuse the caller's node cloud when supplied. Offline diagnostics can skip
    moisture while inspecting seasonal winds, currents and temperature. An optional
    observer can inspect the solved HEALPix fields and should treat them as read-only.
    """
    from .coupled_climate import SeasonalSurface

    lat_deg, lon_deg, world_xyz = _build_grid(height, width)
    if node_cloud is None:
        node_cloud = plates.gather_node_positions(world.plates)
    elevation_m, is_ocean, lake_depth_m, _, _, idx, plates_in_order = _sample_elevation_and_crust_with_indices(
        world, world_xyz, node_cloud=node_cloud,
    )

    forcing = ClimateForcing.from_world(world)
    effective_tilt = forcing.effective_axial_tilt_deg
    insolation_row = compute_heating_index(lat_deg, effective_tilt, 1.0)
    land_temperature_c = _compute_land_temperature_grid(
        world, insolation_row, elevation_m, is_ocean, lake_depth_m, idx, plates_in_order,
    )
    ocean_baseline_c = compute_ocean_temperature_baseline(
        insolation_row, height, width, world=world, spectral_gain=forcing.resolved_ocean_gain,
    )

    cooling = ice_age_cooling_c(world)
    land_temperature_c -= cooling
    ocean_baseline_c -= cooling

    seasonal = SeasonalSurface(world, is_ocean, node_cloud)
    wind_u, wind_v = seasonal.wind.annual_wind_u, seasonal.wind.annual_wind_v

    ocean_solution = solve_ocean_climate(
        world, seasonal,
        effective_tilt_deg=effective_tilt, cooling_c=cooling,
        spectral_gain=forcing.spectral_gain, height=height, width=width,
        tidal_diffusivity_m2_s=forcing.tidal_diffusivity_m2_s,
    )
    if ocean_solution is None:
        mixing = np.full((height, width), 0.5)
        current_u, current_v = compute_ocean_currents(
            wind_u, wind_v, is_ocean, lat_deg, world_xyz, mixing)
        ocean_temperature_c = advect_ocean_temperature(
            ocean_baseline_c, current_u, current_v, is_ocean, lat_deg)
    else:
        current_u, current_v, ocean_temperature_c, ocean_baseline_c = ocean_solution
        current_u = np.where(is_ocean, current_u, 0.0)
        current_v = np.where(is_ocean, current_v, 0.0)
        ocean_temperature_c = np.where(is_ocean, ocean_temperature_c, ocean_baseline_c)
    swell_rng = np.random.default_rng((world.seed, round(world.elapsed_years)))
    swell_rows, swell_cols = compute_ocean_swells(current_u, current_v, is_ocean, swell_rng)

    if skip_moisture:
        humidity = np.zeros((height, width))
        precipitation_mm = np.zeros((height, width))
        moisture_history = None
    else:
        humidity, precipitation_mm, moisture_history = seasonal.solve_moisture(
            world, world_xyz, is_ocean, ocean_temperature_c, cooling,
            observer=on_moisture_solved, moisture_layers=moisture_layers,
            warm_start=moisture_warm_start,
            paired_preconditioner=moisture_paired_preconditioner,
            coarse_start=moisture_coarse_start,
            lagged_rain_override=lagged_rain_mm,
        )

    air_temperature_c = compute_air_temperature_diagnostic(land_temperature_c, ocean_temperature_c, is_ocean)

    return ClimateFields(
        lat_deg=lat_deg,
        lon_deg=lon_deg,
        world_xyz=world_xyz,
        elevation_m=elevation_m,
        is_ocean=is_ocean,
        lake_depth_m=lake_depth_m,
        land_temperature_c=land_temperature_c,
        ocean_temperature_c=ocean_temperature_c,
        air_temperature_c=air_temperature_c,
        wind_u=wind_u,
        wind_v=wind_v,
        current_u=current_u,
        current_v=current_v,
        humidity_g_kg=humidity,
        precipitation_mm=precipitation_mm,
        biome_ids=classify_surface_biomes(
            world, lat_deg, elevation_m, is_ocean, air_temperature_c, ocean_temperature_c, precipitation_mm,
            forcing=forcing,
        ),
        swell_rows=swell_rows,
        swell_cols=swell_cols,
        insolation_w_m2=compute_insolation_w_m2(
            lat_deg, effective_tilt, planet.annual_mean_solar_multiplier(world)
        ),
        moisture_history=moisture_history,
        forcing=forcing,
    )


def classify_surface_biomes(
    world: World, lat_deg: np.ndarray, elevation_m: np.ndarray, is_ocean: np.ndarray,
    air_temperature_c: np.ndarray, ocean_temperature_c: np.ndarray, precipitation_mm: np.ndarray,
    *, forcing: ClimateForcing | None = None,
) -> np.ndarray:
    """Classify finished climate for display and reporting, including D6 sea ice (#1014)."""
    from . import sea_ice

    forcing = forcing if forcing is not None else ClimateForcing.from_world(world)
    display_temp = np.where(is_ocean, ocean_temperature_c, air_temperature_c)
    slope = biomes.grid_slope(elevation_m, lat_deg, planet.radius_km(world))
    ice = sea_ice.climate_grid_balance(world, lat_deg, ocean_temperature_c, is_ocean, forcing=forcing)
    return biomes.smooth_biome_field(
        display_temp, precipitation_mm, elevation_m, slope, is_ocean, world.sea_level_m,
        lat_deg=lat_deg, axial_tilt_deg=forcing.effective_axial_tilt_deg,
        **forcing.seasonal_kwargs("land"),
        has_sea_ice=ice.fraction >= sea_ice.POLAR_SEA_ICE_FRACTION,
        planet_radius_km=planet.radius_km(world),
    )


def compute_climate_cached(world: World) -> ClimateFields:
    """The world's current climate (GitHub #1295): `World.climate_cache`, which erosion.py populates
    every step (see the module docstring for why reusing a value one step stale is a safe
    simplification, not a staleness bug). Refuses with `ClimateUnavailable` unless the world's
    climate is `available`, so a cache left behind by steps that skipped the solve is never
    returned and nothing is solved to replace it.

    The one world that holds no cache and is still `available` has not stepped (a hand-built world,
    or one generated without the river bootstrap). Its climate is solved from its geometry for this
    call and not kept: stashing it would hand the first step a moisture history that a world with
    no read in between would not have, so the step's result would depend on whether something
    looked first."""
    availability = climate_availability(world)
    if availability != "available":
        raise ClimateUnavailable(availability)
    if world.climate_cache is not None:
        return world.climate_cache
    return compute_climate(world, *grid_dimensions(world.climate_density))


def publish_climate(world: World, fields: ClimateFields) -> None:
    """Make `fields`, just solved from the world's current plate geometry, its climate cache and
    record the step they describe (GitHub #1295). The only place the cache is set."""
    world.climate_cache = fields
    world.climate_cache_step = world.steps_taken


def discard_climate(world: World) -> None:
    """Drop the climate cache and its revision, so no reader can present it."""
    world.climate_cache = None
    world.climate_cache_step = None


ClimateAvailability = Literal["available", "pending", "off"]


class ClimateUnavailable(Exception):
    """A reader that needs the world's climate was asked while it has none that describes the
    current plate geometry (GitHub #1295). `availability` is `"off"` or `"pending"`; the HTTP layer
    turns this into a `409` carrying that reason and `message`, and never solves a climate to
    satisfy the read."""

    def __init__(self, availability: str) -> None:
        self.availability = availability
        self.message = climate_status.unavailable_detail(availability)["message"]
        super().__init__(self.message)


def climate_availability(world: World) -> ClimateAvailability:
    """Whether `world` has a climate describing its current plate geometry (GitHub #1295):

    - `"off"`: it does not simulate climate.
    - `"pending"`: it does, but its climate was solved for an earlier geometry (`climate_cache_step`
      is behind `steps_taken`), or a world that has stepped has none. One enabled step solves it.
    - `"available"`: the cache was solved at `steps_taken`, or this world has not stepped and has no
      cache, so a reader may solve one from its (current) geometry. A cache with no recorded step
      (a hand-built world) is taken as current, as `hydrology.display_cache` does.

    A direct assignment of the toggle takes effect at once; the controls route and the stepper
    drop the cache around it, so re-enabling never presents the old one."""
    # (`getattr`: a stand-in world in a test need not define the flag; a real `World` always does.)
    if not getattr(world, "simulate_climate_biomes", True):
        return "off"
    steps = getattr(world, "steps_taken", 0)
    cache = getattr(world, "climate_cache", None)
    if cache is None:
        return "pending" if steps > 0 else "available"
    step = getattr(world, "climate_cache_step", None)
    return "available" if step is None or step == steps else "pending"


def optional_climate(world: World) -> ClimateFields | None:
    """The world's current climate, or `None` when it has none. For readers that can show
    terrain without it."""
    return compute_climate_cached(world) if climate_availability(world) == "available" else None


def require_climate_available(world: World) -> None:
    """Raise `ClimateUnavailable` unless the world's climate is `available`, solving nothing. For
    a preflight whose reader goes on to read the climate itself: `require_climate` would solve and
    discard one on a world that has not stepped and holds no cache."""
    availability = climate_availability(world)
    if availability != "available":
        raise ClimateUnavailable(availability)


def require_climate(world: World) -> ClimateFields:
    """The world's current climate; raises `ClimateUnavailable` when it has none. For readers
    that have nothing to show without it (biome and climate views, climate layers)."""
    fields = optional_climate(world)
    if fields is None:
        raise ClimateUnavailable(climate_availability(world))
    return fields


def rebuild_climate_cache(
    world: "World", previous_cache: "ClimateFields | None" = None,
    *, prefer_current_rain: bool = False,
) -> ClimateFields:
    """Deterministically rebuild a cached climate after a forcing/budget edit.

    Uses the same-time convention (the cached solve's lagged input when the clock has not
    advanced, otherwise its current rain) and starts cold, so the first post-edit step does
    not depend on whether a display request ran first. `prefer_current_rain` is for legacy
    load-time migrations that want the old solve's rain as the lagged input.
    """
    history = getattr(previous_cache, "moisture_history", None) if previous_cache is not None else None
    lagged = None
    if history is not None:
        if prefer_current_rain:
            lagged = (
                history.rain_mm
                if getattr(history, "rain_mm", None) is not None
                else history.lagged_rain_mm
            )
        elif getattr(history, "elapsed_years", None) == getattr(world, "elapsed_years", None):
            lagged = history.lagged_rain_mm
        else:
            lagged = history.rain_mm
    return compute_climate(
        world,
        *grid_dimensions(world.climate_density),
        moisture_warm_start=False,
        lagged_rain_mm=lagged,
    )
