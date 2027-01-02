"""Thin Python bridge and immutable flat-array snapshot for Rust map rendering (#1039).

Rendering side only: snapshot assembly, image rendering and render availability. The array
kernels simulation code also calls (biome classification and shading, lake spill paths) live
in `hydroclimate._biomes_rust` and `hydroclimate._spill_path_rust`, so simulation modules
never import this one (#1184)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from . import compute_threads

import numpy as np

from . import geometry, node_sampling, planet, plates, projections
from .elevation_lines import line_spacing_rad
from .hydroclimate import hydrology, ice_sheet

from ._native import require_rust

if TYPE_CHECKING:
    from .world import World

_rust = require_rust(
    "compute_biome_grid_node_indices_rs", "compute_hillshade_rs",
    "fill_rects_rs", "render_biome_or_combined", "render_elevation", "render_pool_threads",
)


RUST_RENDER_VIEWS = frozenset({"combined", "biome", "elevation"})
RUST_RENDER_PROJECTIONS = frozenset({"behrmann", "eckert4", "globe"})

# Capture original helper identities at import time so tests that monkeypatch any of
# these functions transparently fall back to the pure-Python path.
_ORIG_SAMPLE_IS_OCEAN = hydrology.sample_is_ocean
_ORIG_SAMPLE_IS_SEA = hydrology.sample_is_sea
_ORIG_SAMPLE_PERENNIAL_LAKE_ICE = hydrology.sample_perennial_lake_ice


def _i64(arr) -> np.ndarray:
    return np.ascontiguousarray(arr, dtype=np.int64)


def _u8(arr) -> np.ndarray:
    return np.ascontiguousarray(arr, dtype=np.uint8)


def render_pool_threads() -> int:
    """Number of worker threads available for Rust rendering (shared with simulation when explicitly limited)."""
    return int(_rust.render_pool_threads())


def fill_rects(
    pixels: np.ndarray,
    x0: np.ndarray,
    x1: np.ndarray,
    y0: np.ndarray,
    y1: np.ndarray,
    colors: np.ndarray,
) -> None:
    """Fill axis-aligned rectangles into an existing contiguous uint8 (H, W, C) array."""
    _rust.fill_rects_rs(
        pixels,
        _i64(x0),
        _i64(x1),
        _i64(y0),
        _i64(y1),
        _u8(colors),
    )


def snapshot_eligible(world: "World") -> bool:
    """Whether the world's current state may be copied into a native snapshot. A snapshot copies the
    climate and the hydrology routing straight out of the world, so a world with no current climate,
    or whose routing describes an earlier plate geometry, is drawn by the Python renderer instead,
    which knows to leave them out (GitHub #1295). Checked again at every snapshot, since a recording
    can lose its climate between frames."""
    from .hydroclimate import climate

    if climate.climate_availability(world) != "available":
        return False
    cache = getattr(world, "climate_cache", None)
    if cache is not None:
        forcing = climate.forcing_for_fields(world, cache)
    else:
        forcing = climate.ClimateForcing.from_world(world)
    if forcing.eccentricity > 0.0:
        # Rust biome/render kernels do not yet implement the orbital seasonal asymmetry term (#1290).
        return False
    return getattr(world, "hydrology_cache", None) is None or hydrology.display_cache(world) is not None


def can_render_rust(
    world: "World",
    projection: str,
    view: str,
    *,
    orig_render_map_png=None,
    current_render_map_png=None,
) -> bool:
    """Return True when the Rust render pipeline can serve this render safely."""
    if view not in RUST_RENDER_VIEWS or projection not in RUST_RENDER_PROJECTIONS:
        return False
    if not getattr(world, "plates", None):
        return False
    if getattr(world, "node_cloud_resample_mode", "kdtree") != "kdtree":
        return False
    if not snapshot_eligible(world):
        return False
    if (
        hydrology.sample_is_ocean is not _ORIG_SAMPLE_IS_OCEAN
        or hydrology.sample_is_sea is not _ORIG_SAMPLE_IS_SEA
        or hydrology.sample_perennial_lake_ice is not _ORIG_SAMPLE_PERENNIAL_LAKE_ICE
    ):
        return False
    if (
        orig_render_map_png is not None
        and current_render_map_png is not None
        and current_render_map_png is not orig_render_map_png
    ):
        return False
    return True


@dataclass(frozen=True)
class RenderSnapshot:
    """Immutable flat-array snapshot owned by a background Rust render worker."""

    view: str
    projection: str
    width: int
    height: int
    view_rotation: np.ndarray
    stroke_scale_override: float
    grid_h: int
    grid_w: int
    grid_spacing_rad: float
    sea_level_m: float
    planet_radius_km: float
    axial_tilt_deg: float
    solar_multiplier: float
    radiative_factor: float
    pressure_factor: float
    year_factor_land: float
    year_factor_ocean: float
    ice_contrast: float
    year_length_earth_years: float
    ice_age_depression_c: float
    smooth_sea_ice: bool
    soft_sea_ice_edge: bool
    show_mountains: bool
    show_plains_plateaus: bool
    tectonics_bbox: tuple[float, float, float, float] | None
    points: np.ndarray
    elevation: np.ndarray
    lake_depth: np.ndarray
    lake_ice: np.ndarray
    glacier_depth: np.ndarray
    hillshade: np.ndarray | None
    channel_depth: np.ndarray | None
    channel_width: np.ndarray | None
    terrain_relief: np.ndarray | None
    hydro_points_same: bool
    hydro_points: np.ndarray | None
    hydro_is_ocean: np.ndarray | None
    hydro_is_sea: np.ndarray | None
    hydro_perennial_lake_ice: np.ndarray | None
    clim_air_temp: np.ndarray
    clim_ocean_temp: np.ndarray
    clim_precip: np.ndarray
    clim_lat_deg: np.ndarray
    clim_elev_m: np.ndarray | None
    clim_is_ocean: np.ndarray | None
    clim_h: int
    clim_w: int
    river_from_xyz: np.ndarray
    river_to_xyz: np.ndarray
    river_width_frac: np.ndarray
    river_color_alpha: np.ndarray
    river_canyon_fill: np.ndarray
    points_tree: object | None = None
    hydro_tree: object | None = None
    biome_grid_node_indices: np.ndarray | None = None


def _collect_tectonics_bbox(
    world: "World",
    projection: str,
    view_rotation: np.ndarray,
) -> tuple[float, float, float, float] | None:
    """Compute the projected (min_x, min_y, max_x, max_y) of plate outlines and poles."""
    target_proj = "behrmann" if projection == projections.GLOBE else projection
    chunks: list[np.ndarray] = []
    for plate in world.plates:
        outline = plate.get_bounding_polygon()
        if len(outline) > 0:
            rot_pts = outline @ view_rotation.T
            lat, lon = geometry.xyz_to_latlon(rot_pts)
            x, y = projections.project(target_proj, lat, lon)
            chunks.append(np.stack([x, y], axis=-1))
        speed = float(np.linalg.norm(plate.omega))
        if speed > 1e-15:
            pole_xyz = (plate.omega / speed)[None, :] @ view_rotation.T
            lat, lon = geometry.xyz_to_latlon(pole_xyz)
            x, y = projections.project(target_proj, lat, lon)
            chunks.append(np.stack([x, y], axis=-1))
    if not chunks:
        return None
    all_xy = np.concatenate(chunks, axis=0)
    return (
        float(all_xy[:, 0].min()),
        float(all_xy[:, 1].min()),
        float(all_xy[:, 0].max()),
        float(all_xy[:, 1].max()),
    )


def _empty_river_arrays() -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    empty_pts = np.empty((0, 3), dtype=np.float64)
    empty_f = np.empty(0, dtype=np.float64)
    empty_i = np.empty(0, dtype=np.int32)
    return empty_pts, empty_pts, empty_f, empty_f, empty_i


def _extract_river_arrays(world: "World") -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Extract compact flat river segment arrays without running Pillow or Numba.

    Cached on `hydro.__dict__` per hydrology revision and rendering key so repeated
    snapshots on the same step (panning, zooming, view switches) skip river grouping and
    course meandering. Stripped by `HydrologyFields.__getstate__` so saves never carry it."""
    from . import render_image

    hydro = hydrology.display_cache(world)
    if hydro is None:
        return _empty_river_arrays()

    cache_key = (
        float(planet.radius_m(world)),
        float(world.node_density),
        render_image.RIVER_STYLE,
        render_image.drawn_river_segments,
    )
    cached = hydro.__dict__.get("_render_river_arrays_cache")
    if cached is not None and cached[0] == cache_key:
        return cached[1]

    course_from, course_to, water_alpha, canyon_alpha, width_frac = render_image.drawn_river_segments(
        world, hide_short_networks=True, style=render_image.RIVER_STYLE,
    )
    if len(course_from) == 0:
        result = _empty_river_arrays()
    else:
        color_alpha_seg = np.ascontiguousarray(water_alpha, dtype=np.float64)
        width_frac_seg = np.ascontiguousarray(width_frac, dtype=np.float64)
        canyon_fill_seg = np.ascontiguousarray(np.round(255.0 * canyon_alpha), dtype=np.int32)
        from_xyz = np.array(course_from, dtype=np.float64, copy=True)
        to_xyz = np.array(course_to, dtype=np.float64, copy=True)
        result = (from_xyz, to_xyz, width_frac_seg, color_alpha_seg, canyon_fill_seg)
    for arr in result:
        arr.flags.writeable = False
    hydro.__dict__["_render_river_arrays_cache"] = (cache_key, result)
    return result


def _hydro_snapshot_arrays(
    world: "World",
    all_points: np.ndarray,
) -> tuple[bool, np.ndarray | None, np.ndarray | None, np.ndarray | None, np.ndarray | None, object | None]:
    """Copy hydrology overlay arrays aligned to `all_points` and resolve a cached `KdIndex` if needed."""
    hydro = getattr(world, "hydrology_cache", None)
    if hydro is None or len(hydro.points) == 0:
        return False, None, None, None, None, None

    if len(hydro.points) == len(all_points) and np.array_equal(hydro.points, all_points):
        hydro_points_same = True
        hydro_points = None
        hydro_tree = None
    else:
        hydro_points_same = False
        hydro_points = np.array(hydro.points, dtype=np.float64, copy=True)
        hydro_tree = node_sampling.snapshot_tree(hydro)._native

    hydro_is_ocean = (
        np.array(hydro.is_ocean, dtype=np.bool_, copy=True)
        if len(hydro.is_ocean) == len(hydro.points)
        else None
    )
    h_sea = getattr(hydro, "is_sea", None)
    hydro_is_sea = (
        np.array(h_sea, dtype=np.bool_, copy=True)
        if h_sea is not None and len(h_sea) == len(hydro.points)
        else None
    )
    h_lake_ice = getattr(hydro, "perennial_lake_ice", None)
    hydro_perennial_lake_ice = (
        np.array(h_lake_ice, dtype=np.bool_, copy=True)
        if h_lake_ice is not None and h_lake_ice.shape == (len(hydro.points),)
        else None
    )
    return hydro_points_same, hydro_points, hydro_is_ocean, hydro_is_sea, hydro_perennial_lake_ice, hydro_tree


def _snapshot_glacier_depth(
    world: "World",
    all_points: np.ndarray,
    all_elevation: np.ndarray,
    hydro_points_same: bool,
    hydro_is_ocean: np.ndarray | None,
) -> np.ndarray:
    """Grounded glacier thickness for rendering, reusing aligned `hydro_is_ocean` when possible."""
    raw_glacier = plates.collect_all_glacier_depth(world.plates)
    if not np.any(raw_glacier > 0.0):
        return np.ascontiguousarray(raw_glacier, dtype=np.float64)

    ocean_vol = getattr(world, "ocean_water_volume_m3", None)
    if ocean_vol is not None and ocean_vol <= 0.0:
        ocean = np.zeros(len(all_points), dtype=np.bool_)
    elif (
        hydro_points_same
        and hydro_is_ocean is not None
        and hydrology.sample_is_ocean is _ORIG_SAMPLE_IS_OCEAN
        and node_sampling.resample_mode(world) == "kdtree"
    ):
        ocean = hydro_is_ocean
    else:
        ocean = hydrology.sample_is_ocean(world, all_points, all_elevation <= world.sea_level_m)
    unloaded_bed = all_elevation - plates.collect_all_ice_load_deflection(world.plates)
    grounded = ice_sheet.is_grounded(raw_glacier, unloaded_bed, world.sea_level_m, ocean)
    return np.ascontiguousarray(np.where(grounded, raw_glacier, 0.0), dtype=np.float64)


@compute_threads.bounded
def build_render_snapshot(
    world: "World",
    projection: str,
    view: str,
    width: int,
    height: int,
    view_rotation: np.ndarray | None,
    *,
    show_mountains: bool = False,
    show_plains_plateaus: bool = False,
    smooth_sea_ice: bool = True,
    soft_sea_ice_edge: bool = True,
    stroke_scale_override: float = 1.0,
) -> RenderSnapshot | None:
    """Copy only the flat arrays needed by `view` into an immutable `RenderSnapshot`."""
    from . import render_image
    from .hydroclimate import climate

    if not snapshot_eligible(world):
        return None
    rot = np.eye(3, dtype=np.float64) if view_rotation is None else np.array(view_rotation, dtype=np.float64, copy=True)
    collected = plates.collect_all_points(world.plates)
    if collected is None:
        node_sampling.invalidate_geometry(world)
        return None
    node_sampling.retain_node_count(world, len(collected[0]))
    all_points, all_elevation, _owner = collected
    all_points = np.ascontiguousarray(all_points, dtype=np.float64)
    all_elevation = np.ascontiguousarray(all_elevation, dtype=np.float64)

    lake_depth = np.ascontiguousarray(plates.collect_all_lake_depth(world.plates), dtype=np.float64)
    lake_ice = np.ascontiguousarray(plates.collect_all_lake_ice(world.plates), dtype=np.float64)

    (
        hydro_points_same,
        hydro_points,
        hydro_is_ocean,
        hydro_is_sea,
        hydro_perennial_lake_ice,
        hydro_tree,
    ) = _hydro_snapshot_arrays(world, all_points)
    points_tree = node_sampling.cached_node_position_tree(world, all_points)._native
    glacier_depth = _snapshot_glacier_depth(
        world, all_points, all_elevation, hydro_points_same, hydro_is_ocean,
    )

    hillshade = None
    channel_depth = None
    channel_width = None
    if view in ("combined", "elevation"):
        cached_hs = render_image._cached_hillshade(world, len(all_points))
        if cached_hs is not None:
            hillshade = np.array(cached_hs, dtype=np.float64, copy=True)
        elif abs(planet.radius_km(world) - planet.EARTH_RADIUS_KM) > 1e-9:
            # Rust's hillshade kernel uses the Earth radius; compute the non-Earth
            # gradient here so relief shading uses the world's true tangent-plane metres.
            hillshade = np.ascontiguousarray(
                render_image._hillshade_for_world(world, glacier_depth), dtype=np.float64,
            )
        else:
            channel_depth = np.ascontiguousarray(plates.collect_all_channel_depth(world.plates), dtype=np.float64)
            channel_width = np.ascontiguousarray(plates.collect_all_channel_width(world.plates), dtype=np.float64)
            computed = _rust.compute_hillshade_rs(
                all_points, all_elevation, glacier_depth, channel_depth, channel_width, points_tree,
            )
            computed.setflags(write=False)
            world.node_hillshade_cache = (node_sampling.resample_mode(world), planet.radius_m(world), computed)
            hillshade = computed
            channel_depth = None
            channel_width = None

    terrain_relief = None
    if view == "elevation" and (show_mountains or show_plains_plateaus):
        tree = node_sampling.neighborhood(world, all_points)
        terrain_relief = np.ascontiguousarray(
            render_image._classify_terrain_relief(
                all_points, all_elevation, tree, world.sea_level_m,
                planet_radius_m=planet.radius_m(world),
            ),
            dtype=np.uint8,
        )

    tectonics_bbox = _collect_tectonics_bbox(world, projection, rot) if view == "elevation" else None

    fields = climate.compute_climate_cached(world)
    clim_h, clim_w = fields.ocean_temperature_c.shape
    clim_air_temp = np.ascontiguousarray(fields.air_temperature_c, dtype=np.float64).ravel().copy()
    clim_ocean_temp = np.ascontiguousarray(fields.ocean_temperature_c, dtype=np.float64).ravel().copy()
    clim_precip = np.ascontiguousarray(fields.precipitation_mm, dtype=np.float64).ravel().copy()
    clim_lat_deg = np.array(fields.lat_deg, dtype=np.float64, copy=True)
    need_lake_fallback = hydro_perennial_lake_ice is None and bool(np.any(lake_ice > 0.0))
    clim_elev_m = (
        np.ascontiguousarray(fields.elevation_m, dtype=np.float64).ravel().copy()
        if need_lake_fallback
        else None
    )
    clim_is_ocean = (
        np.ascontiguousarray(fields.is_ocean, dtype=np.bool_).ravel().copy()
        if need_lake_fallback
        else None
    )

    river_from, river_to, river_wf, river_ca, river_cf = _extract_river_arrays(world)
    grid_h, grid_w = render_image.biome_grid_dimensions(world.climate_density)
    biome_grid_node_indices = None
    if view in ("combined", "biome"):
        cached_grid = getattr(world, "node_biome_grid_idx_cache", None)
        n_pts = len(all_points)
        if cached_grid is not None and cached_grid[:3] == (int(grid_h), int(grid_w), n_pts):
            biome_grid_node_indices = cached_grid[3]
        else:
            computed_grid = _rust.compute_biome_grid_node_indices_rs(
                int(grid_h), int(grid_w), all_points, points_tree,
            )
            computed_grid.setflags(write=False)
            world.node_biome_grid_idx_cache = (int(grid_h), int(grid_w), n_pts, computed_grid)
            biome_grid_node_indices = computed_grid
    grid_spacing = min(render_image.GRID_SPACING_RAD, line_spacing_rad(world.node_density))
    forcing = climate.forcing_for_fields(world, fields)

    return RenderSnapshot(
        view=view,
        projection=projection,
        width=int(width),
        height=int(height),
        view_rotation=rot,
        stroke_scale_override=float(stroke_scale_override),
        grid_h=int(grid_h),
        grid_w=int(grid_w),
        grid_spacing_rad=float(grid_spacing),
        sea_level_m=float(world.sea_level_m),
        planet_radius_km=float(planet.radius_km(world)),
        axial_tilt_deg=float(forcing.effective_axial_tilt_deg),
        solar_multiplier=float(world.solar_multiplier),
        radiative_factor=float(forcing.resolved_ocean_radiative_factor),
        pressure_factor=float(forcing.pressure_factor),
        year_factor_land=float(forcing.year_factor_land),
        year_factor_ocean=float(forcing.year_factor_ocean),
        ice_contrast=float(forcing.resolved_ice_melt_gain),
        year_length_earth_years=float(forcing.year_length_earth_years),
        ice_age_depression_c=float(forcing.cooling_c(world)),
        smooth_sea_ice=bool(smooth_sea_ice),
        soft_sea_ice_edge=bool(soft_sea_ice_edge),
        show_mountains=bool(show_mountains),
        show_plains_plateaus=bool(show_plains_plateaus),
        tectonics_bbox=tectonics_bbox,
        points=all_points,
        elevation=all_elevation,
        lake_depth=lake_depth,
        lake_ice=lake_ice,
        glacier_depth=glacier_depth,
        hillshade=hillshade,
        channel_depth=channel_depth,
        channel_width=channel_width,
        terrain_relief=terrain_relief,
        hydro_points_same=hydro_points_same,
        hydro_points=hydro_points,
        hydro_is_ocean=hydro_is_ocean,
        hydro_is_sea=hydro_is_sea,
        hydro_perennial_lake_ice=hydro_perennial_lake_ice,
        clim_air_temp=clim_air_temp,
        clim_ocean_temp=clim_ocean_temp,
        clim_precip=clim_precip,
        clim_lat_deg=clim_lat_deg,
        clim_elev_m=clim_elev_m,
        clim_is_ocean=clim_is_ocean,
        clim_h=int(clim_h),
        clim_w=int(clim_w),
        river_from_xyz=river_from,
        river_to_xyz=river_to,
        river_width_frac=river_wf,
        river_color_alpha=river_ca,
        river_canyon_fill=river_cf,
        points_tree=points_tree,
        hydro_tree=hydro_tree,
        biome_grid_node_indices=biome_grid_node_indices,
    )


@compute_threads.bounded
def render_snapshot(
    snap: RenderSnapshot,
    *,
    want_png: bool = True,
    want_rgb: bool = False,
) -> tuple[bytes | None, np.ndarray | None]:
    """Execute a `RenderSnapshot` in Rust using the configured render workers (GIL released)."""
    middle = [
        snap.points, snap.elevation, snap.lake_depth, snap.lake_ice, snap.glacier_depth,
        snap.hillshade, snap.channel_depth, snap.channel_width,
    ]
    if snap.view == "elevation":
        middle.append(snap.terrain_relief)
    tail = [
        snap.hydro_points_same, snap.hydro_points, snap.hydro_is_ocean, snap.hydro_is_sea,
        snap.hydro_perennial_lake_ice, snap.clim_air_temp, snap.clim_ocean_temp,
    ]
    if snap.view in ("combined", "biome"):
        tail.append(snap.clim_precip)
    tail.extend([
        snap.clim_lat_deg, snap.clim_elev_m, snap.clim_is_ocean, snap.clim_h, snap.clim_w,
        snap.river_from_xyz, snap.river_to_xyz, snap.river_width_frac, snap.river_color_alpha,
        snap.river_canyon_fill, want_png, want_rgb, snap.stroke_scale_override,
        snap.radiative_factor, snap.pressure_factor, snap.year_factor_land,
        snap.year_factor_ocean, snap.ice_contrast, snap.year_length_earth_years, snap.ice_age_depression_c,
    ])
    if snap.view in ("combined", "biome"):
        return _rust.render_biome_or_combined(
            snap.view, snap.projection, snap.width, snap.height, snap.view_rotation,
            snap.grid_h, snap.grid_w, snap.sea_level_m, snap.planet_radius_km, snap.axial_tilt_deg,
            snap.solar_multiplier, snap.smooth_sea_ice, snap.soft_sea_ice_edge,
            *middle, *tail,
            points_tree=snap.points_tree,
            hydro_tree=snap.hydro_tree,
            biome_grid_node_indices=snap.biome_grid_node_indices,
        )
    if snap.view == "elevation":
        return _rust.render_elevation(
            snap.projection, snap.width, snap.height, snap.view_rotation,
            snap.grid_spacing_rad, snap.sea_level_m, snap.axial_tilt_deg,
            snap.solar_multiplier, snap.smooth_sea_ice, snap.soft_sea_ice_edge,
            snap.show_mountains, snap.show_plains_plateaus, snap.tectonics_bbox,
            *middle, *tail,
            points_tree=snap.points_tree,
            hydro_tree=snap.hydro_tree,
        )
    raise ValueError(f"Unsupported Rust render view {snap.view!r}")
