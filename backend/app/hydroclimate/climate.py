"""Annual climate on a latitude–longitude interface over the plate surface.

The seasonal HEALPix winds drive ocean currents and sea-surface temperature before
LFPM solves atmospheric moisture. The same connectivity-aware ocean mask feeds
both grids. Hydrology reads annual effective precipitation; the climate cache
carries the previous moisture solve's rainfall for vegetation recycling (RFC 0022).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np

from .. import geometry, plates, trace
from ..spatial_index import SpatialIndex
from . import _climate_rust, biomes, hydrology

if TYPE_CHECKING:
    from ..world import World
    from .coupled_climate import MoistureObserver

# ---------------------------------------------------------------------------------------
# Grid
# ---------------------------------------------------------------------------------------

# Starting resolution -- tunable/benchmarked the same way GRID_SPACING_KM was tuned for the
# render grid. 2 degrees per cell in each direction. Reference value for the default
# World.climate_density == 1.0 -- see grid_dimensions below for how a world's own chosen
# density (set once at generation, like plates.py's own node_density) scales it at runtime.
GRID_HEIGHT = 90
GRID_WIDTH = 180

# A fixed reference width so the offset distances for coastal wakes stay
# physically meaningful if GRID_WIDTH is retuned later -- including at runtime now, via
# World.climate_density, not just by hand-editing GRID_WIDTH itself.
_REFERENCE_WIDTH = 180
_REFERENCE_CELL_DEG = 360.0 / _REFERENCE_WIDTH

# UI-facing choices for World.climate_density (the "climate & biome resolution" generation
# choice) -- a discrete set, not a free-form slider, same reasoning plates.py's own
# NODE_DENSITY_CHOICES gives for node_density: there's no natural continuous unit for "how
# many grid cells," only "how many times as many per dimension." 0.5 (half the default
# multiplier) is a lower-resolution option -- a coarser grid, so climate-and-biomes-only
# stepping (or any step where climate.py's own grid computation dominates the cost) runs
# faster. 4.0 (the default, the UI's "Standard") is the finest option most worlds pay for --
# quadruple the reference resolution in each dimension (16x the reference cell count), for
# sharp Temperature/Wind/Currents/Humidity/Precipitation/Biome/Combined/Resources/
# Soil-Quality maps at a real per-step cost. 8.0 (the UI's "High," paired there with
# node_density=6.0 -- see frontend App.tsx's DETAIL_CHOICES) doubles that again: 8x the
# reference resolution per dimension, 64x the reference cell count, for the rare case where
# even 4.0's maps read as blocky.
CLIMATE_DENSITY_CHOICES = (0.5, 1.0, 2.0, 4.0, 8.0)
DEFAULT_CLIMATE_DENSITY = 4.0

# Accepted by legacy generation clients (#1109).
FLUID_DENSITY_CHOICES = (0.5, 1.0, 2.0)
DEFAULT_FLUID_DENSITY = 2.0


def grid_dimensions(climate_density: float) -> tuple[int, int]:
    """(height, width) for a world generated at `climate_density` -- GRID_HEIGHT/GRID_WIDTH
    each scaled directly by the density multiplier (not sqrt, unlike plates.py's own
    node_density -> line_spacing_rad relationship): the UI's own framing is "double the
    density in each dimension," so density=2.0 means literally double the rows *and* double
    the columns (4x the total cells), not double the total cell count. Every caller that
    computes climate against a specific World should pass this rather than the bare
    GRID_HEIGHT/GRID_WIDTH constants, so a world generated at a non-default density stays
    self-consistent for its entire life (every step, not just the moment it's generated) --
    the same "thread the world's own chosen density through, don't read the bare module
    constant" precedent elevation_lines.line_spacing_rad already sets."""
    return round(GRID_HEIGHT * climate_density), round(GRID_WIDTH * climate_density)

_EPS = 1e-9


@dataclass(frozen=True, eq=False)
class ClimateMoistureHistory:
    """Rainfall on the moisture grid and the older input used to compute it."""

    elapsed_years: float
    rain_mm: np.ndarray
    lagged_rain_mm: np.ndarray | None
    atmospheric_residual: float
    interface_residual: float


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
    humidity_g_kg: np.ndarray  # (H, W), annual-mean near-surface specific humidity
    precipitation_mm: np.ndarray  # (H, W)
    biome_ids: np.ndarray  # (H, W) int, index into biomes.BIOME_NAMES/BIOME_COLORS
    swell_rows: np.ndarray  # (K,) int, sampled convergence points
    swell_cols: np.ndarray  # (K,) int
    # (H,) annual-mean top-of-atmosphere insolation, W/m² (#522) -- diagnostic, not read by
    # temperature. A class-level default so a climate_cache pickled before it existed loads.
    insolation_w_m2: np.ndarray | None = None
    moisture_history: ClimateMoistureHistory | None = None


# ---------------------------------------------------------------------------------------
# Grid construction + elevation/crust sampling
# ---------------------------------------------------------------------------------------


def _build_grid(height: int, width: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Row 0 = north pole, row increases southward; column increases eastward, wraps.
    Returns (lat_deg (H,), lon_deg (W,), world_xyz (H,W,3))."""
    lat_deg = 90.0 - (np.arange(height) + 0.5) * (180.0 / height)
    lon_deg = -180.0 + (np.arange(width) + 0.5) * (360.0 / width)
    lat_grid = np.repeat(lat_deg[:, None], width, axis=1)
    lon_grid = np.repeat(lon_deg[None, :], height, axis=0)
    world_xyz = geometry.latlon_to_xyz(np.radians(lat_grid), np.radians(lon_grid))
    return lat_deg, lon_deg, world_xyz


def _sample_elevation_and_crust(
    world: World,
    world_xyz: np.ndarray,
    node_cloud: tuple[np.ndarray, list[plates.Plate]] | None = None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Nearest-elevation-node resample of the *current* plate state onto the climate grid --
    same cKDTree technique render_image.py's _render_grid_arrays already uses. Returns
    (elevation_m, is_ocean, lake_depth_m, channel_depth_m, is_sea), all (H, W). `is_ocean` is
    elevation-derived (below world.sea_level_m, live-adjustable via POST /world/controls -- see
    World.sea_level_m) *and* connectivity-filtered to the world ocean
    (hydrology.connected_ocean_mask, resampled from last step's hydrology cache): an enclosed
    interior depression below sea level is a lake/endorheic basin, not ocean. Not crust_type --
    a submerged part of a continental plate (anything past its shelf) is physically ocean, same
    as the render_image.py elevation view's own hypsometric coloring already treats it, and
    needs the same ocean-side climate treatment (evaporation source, current flow, coastal
    deflection) as any other ocean cell. `lake_depth_m`/`channel_depth_m` are the same persisted per-node
    fields hydrology.py/erosion.py already carry on every plate
    (`plates.collect_all_lake_depth`/`collect_all_channel_depth`, index-aligned with
    `plates.gather_node_positions`'s own per-plate node order -- see those functions' own
    docstrings), resampled with this same nearest-neighbor `idx` rather than a second query --
    available to climate and offline surface diagnostics. `is_sea` is
    *not* a persisted per-node field like the two above -- it's `lakes._classify_tier`'s own
    per-step read of `HydrologyFields.is_sea`, resampled from the hydrology cache exactly like
    `is_ocean` (`hydrology.sample_is_sea`, same up-to-one-step-stale tolerance and same
    all-False fallback before the first step). `node_cloud`, when passed (see compute_climate),
    reuses an already-gathered (points, plates_in_order) pair instead of re-deriving every
    node's world position from scratch -- see plates.gather_node_positions's own docstring for
    why."""
    height, width, _ = world_xyz.shape
    all_points, plates_in_order = node_cloud if node_cloud is not None else plates.gather_node_positions(world.plates)
    flat_xyz = world_xyz.reshape(-1, 3)
    if not plates_in_order:
        empty = np.zeros((height, width))
        return empty, np.ones((height, width), dtype=bool), empty.copy(), empty.copy(), np.zeros((height, width), dtype=bool)

    all_elev = plates.collect_all_elevation(plates_in_order)
    all_lake = plates.collect_all_lake_depth(plates_in_order)
    all_channel = plates.collect_all_channel_depth(plates_in_order)
    # Positions-only tree, shared with the render path and with erosion.py/hydrology.py's own
    # per-step full-node-cloud queries (World.node_position_tree_cache via
    # plates.cached_node_position_tree -- see its own docstring and
    # render_image._node_cloud_and_tree): same points, same plate-major order, same tree,
    # whichever caller builds it first this step. Deliberately *not* World.node_kdtree_cache
    # itself -- that one also carries elevation, which erosion.py is about to mutate later in
    # this same step, so baking this call's (pre-erosion) elevation into a cache a later render
    # would trust as final would resurface stale terrain. Under "healpix"
    # World.node_cloud_resample_mode (issue #133 phase 2), the equivalent shared structure is
    # plates.cached_node_healpix_index (World.node_healpix_grid_cache/node_healpix_index_cache),
    # reused with render_image._node_cloud_and_tree the same "first caller this step builds it"
    # way -- see that function's own comment on its "healpix" branch.
    if world.node_cloud_resample_mode == "healpix":
        tree = plates.cached_node_healpix_index(world, all_points)
    else:
        tree = plates.cached_node_position_tree(world, all_points)
    _, idx = tree.query(flat_xyz, workers=plates.query_workers(len(flat_xyz)))
    elevation = all_elev[idx].reshape(height, width)
    # Connectivity-aware: an enclosed interior depression below sea level is *not* ocean (see
    # hydrology.connected_ocean_mask). Resampled from last step's hydrology cache -- the same
    # up-to-one-step-stale tolerance climate already accepts for every other resampled field;
    # falls back to the bare elevation test before the world's first step.
    is_ocean = hydrology.sample_is_ocean(world, world_xyz, elevation <= world.sea_level_m)
    lake_depth = all_lake[idx].reshape(height, width)
    channel_depth = all_channel[idx].reshape(height, width)
    is_sea = hydrology.sample_is_sea(world, world_xyz, np.zeros((height, width), dtype=bool))
    return elevation, is_ocean, lake_depth, channel_depth, is_sea


# ---------------------------------------------------------------------------------------
# Small shared array helpers (np.roll wraparound/gradients, closed-form offset sampling)
# ---------------------------------------------------------------------------------------


def grid_cell_indices(
    lat_deg: np.ndarray, lon_deg: np.ndarray, shape: tuple[int, int],
) -> tuple[np.ndarray, np.ndarray]:
    """Nearest cell centers in the unrotated climate grid. Longitude wraps at the seam."""
    height, width = shape
    row = np.clip(np.floor((90.0 - lat_deg) / (180.0 / height)).astype(np.intp), 0, height - 1)
    col = np.floor((lon_deg + 180.0) / (360.0 / width)).astype(np.intp) % width
    return row, col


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
# Insolation
# ---------------------------------------------------------------------------------------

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
SUNLIGHT = 1.0
INSOLATION_FLOOR = 0.03
AXIAL_TILT_DECLINATION_SAMPLES = 24
# Earth's total solar irradiance (Kopp & Lean 2011), W/m², scaled by `solar_multiplier`.
SOLAR_CONSTANT_W_M2 = 1361.0
# Solar-longitude samples over one (circular) orbit for the annual-mean flux. 48 is within
# 0.2 W/m² of a 360-sample mean at every latitude for Earth's tilt.
ANNUAL_INSOLATION_SAMPLES = 48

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
    sunset_hour_angle = np.arccos(np.clip(-np.tan(lat_r) * np.tan(declination), -1.0, 1.0))
    daily = (
        sunset_hour_angle * np.sin(lat_r) * np.sin(declination)
        + np.cos(lat_r) * np.cos(declination) * np.sin(sunset_hour_angle)
    )
    return np.clip(daily.mean(axis=-1), 0.0, None) * (SOLAR_CONSTANT_W_M2 * solar_multiplier / np.pi)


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


# ---------------------------------------------------------------------------------------
# Temperature: land (solar heating + lapse rate), ocean baseline, air (moderated)
# ---------------------------------------------------------------------------------------

# insolation -> temperature. Calibrated at full sun (SUNLIGHT = 1.0) against a realistic
# annual-mean latitudinal profile: with axial tilt 23.5 the tilt-averaged insolation runs
# ~0.97 at the equator down to ~0.11 at the poles, so `MIN + RANGE * insol` gives land
# ~25C / ~10C / ~-1C / ~-22C at lat 0 / 45 / 60 / 90 and ocean ~27C / ~19C / ~1C over the
# same span (narrower range + a freezing floor for water's far greater thermal inertia). The
# old -60/95 land mapping put the equator at ~18C and everything poleward of ~40 degrees
# below freezing -- see SUNLIGHT's comment.
LAND_TEMP_MIN_C = -28.0
LAND_TEMP_RANGE_C = 55.0
LAPSE_RATE_C_PER_KM = 6.5
WATER_TEMP_MIN_C = -2.0
WATER_TEMP_RANGE_C = 30.0


def compute_land_temperature(insolation_row: np.ndarray, elevation_m: np.ndarray) -> np.ndarray:
    """Solar heating only (the user's own description), plus elevation-based lapse-rate
    cooling -- kept as part of the *same* base-heating formula rather than a separate causal
    channel (mountains being cold is a consequence of solar heating at altitude, not an
    extra input)."""
    base = LAND_TEMP_MIN_C + LAND_TEMP_RANGE_C * insolation_row[:, None]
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


def compute_ocean_temperature_baseline(insolation_row: np.ndarray, height: int, width: int) -> np.ndarray:
    """Pre-advection zonal baseline -- narrower range and a freezing floor relative to land,
    since water has far more thermal inertia."""
    base = WATER_TEMP_MIN_C + WATER_TEMP_RANGE_C * insolation_row[:, None]
    return np.repeat(base, width, axis=1) if base.shape[1] == 1 else base


# Diffusion applied to the radiative-equilibrium surface temperature by
# `compute_air_temperature_diagnostic` below -- weighted Jacobi passes (each cell moved a
# fraction of the way toward its 4-neighbour mean), longitude-wrapping. Tuned (6 passes at
# weight 0.5, benchmarked against a 15-step CFD run across three seeds -- see GitHub issue #118) to a
# gentle smear: it lifts land-biome agreement with the CFD from ~90% (raw equilibrium) to
# ~91%, and heavier smoothing doesn't help. Deliberately *not* the aggressive full-strength
# `_smooth_field` (no self term) the mountain-gradient pipeline uses.
AIR_TEMP_DIFFUSION_ITERATIONS = 6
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
    if (_climate_rust.has_kernel("smooth_along_coast_rs")
        and _climate_rust.supports_grid(is_ocean, u, v, ambient_u, ambient_v)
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


@trace.traced("Resolving climate", trace.HYDRO, user=True)
def compute_climate(
    world: World,
    height: int = GRID_HEIGHT,
    width: int = GRID_WIDTH,
    node_cloud: tuple[np.ndarray, list[plates.Plate]] | None = None,
    skip_moisture: bool = False,
    *,
    on_moisture_solved: MoistureObserver | None = None,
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
    elevation_m, is_ocean, lake_depth_m, _, _ = _sample_elevation_and_crust(world, world_xyz, node_cloud=node_cloud)

    insolation_row = compute_heating_index(lat_deg, world.axial_tilt_deg, world.solar_multiplier)
    land_temperature_c = compute_land_temperature(insolation_row, elevation_m)
    ocean_baseline_c = compute_ocean_temperature_baseline(insolation_row, height, width)

    cooling = ice_age_cooling_c(world)
    land_temperature_c -= cooling
    ocean_baseline_c -= cooling

    seasonal = SeasonalSurface(world, is_ocean, node_cloud)
    wind_u, wind_v = seasonal.wind.annual_wind_u, seasonal.wind.annual_wind_v
    # The accepted G4 path uses fixed ocean-current mixing.
    mixing = np.full((height, width), 0.5)

    current_u, current_v = compute_ocean_currents(wind_u, wind_v, is_ocean, lat_deg, world_xyz, mixing)
    swell_rng = np.random.default_rng((world.seed, round(world.elapsed_years)))
    swell_rows, swell_cols = compute_ocean_swells(current_u, current_v, is_ocean, swell_rng)
    ocean_temperature_c = advect_ocean_temperature(ocean_baseline_c, current_u, current_v, is_ocean, lat_deg)

    if skip_moisture:
        humidity = np.zeros((height, width))
        precipitation_mm = np.zeros((height, width))
        moisture_history = None
    else:
        humidity, precipitation_mm, moisture_history = seasonal.solve_moisture(
            world, world_xyz, is_ocean, ocean_temperature_c, cooling, observer=on_moisture_solved,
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
        ),
        swell_rows=swell_rows,
        swell_cols=swell_cols,
        insolation_w_m2=compute_insolation_w_m2(lat_deg, world.axial_tilt_deg, world.solar_multiplier),
        moisture_history=moisture_history,
    )


def classify_surface_biomes(
    world: World, lat_deg: np.ndarray, elevation_m: np.ndarray, is_ocean: np.ndarray,
    air_temperature_c: np.ndarray, ocean_temperature_c: np.ndarray, precipitation_mm: np.ndarray,
) -> np.ndarray:
    """Classify finished climate for display and reporting, including D6 sea ice (#1014)."""
    from . import sea_ice

    display_temp = np.where(is_ocean, ocean_temperature_c, air_temperature_c)
    slope = biomes.grid_slope(elevation_m, lat_deg)
    ice = sea_ice.climate_grid_balance(world, lat_deg, ocean_temperature_c, is_ocean)
    return biomes.smooth_biome_field(
        display_temp, precipitation_mm, elevation_m, slope, is_ocean, world.sea_level_m,
        lat_deg=lat_deg, axial_tilt_deg=world.axial_tilt_deg,
        has_sea_ice=ice.fraction >= sea_ice.POLAR_SEA_ICE_FRACTION,
    )


def compute_climate_cached(world: World) -> ClimateFields:
    """Same result as `compute_climate(world, *grid_dimensions(world.climate_density))` (the
    world's own resolution -- see World.climate_density), but reuses `World.climate_cache`
    when erosion.py has already populated it this step, instead of recomputing (see module
    docstring for why that's a safe simplification, not a staleness bug). Populates the cache
    itself when it's empty (e.g. a `/world/stats` call before the world has ever been
    stepped), so a second same-turn caller still benefits."""
    if world.climate_cache is not None:
        return world.climate_cache
    height, width = grid_dimensions(world.climate_density)
    fields = compute_climate(world, height, width)
    world.climate_cache = fields
    return fields
