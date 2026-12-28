"""The tessellated views' data: a triangle mesh over the raw plate nodes plus per-vertex values.

The browser draws the mesh with WebGL and colours it in shaders
(frontend/src/TessellatedMap.tsx), so rotating or zooming the map needs no server call. The
server sends values, not colours: the colour constants travel in the payload's header
(`palette`) so the browser carries no second hand-synced copy of them. See
docs/api-reference.md for the binary layout and
docs/simulation-model/maps-and-inspectors.md for the rendering model.

The mesh is the spherical Delaunay triangulation of the node cloud, which on the unit sphere is
the convex hull of the nodes' unit vectors. Each node is one vertex, so per-vertex values are
plain gathers from the `plates.collect_all_*` arrays: they all share one node order (see
`render_image._node_cloud_and_tree`).

The triangulation, mesh-edge helpers and binary encoder take only arrays and are in
`globe_mesh_core`; this module samples a world into their inputs and owns the palette.
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from typing import TYPE_CHECKING

import numpy as np
from scipy.ndimage import gaussian_filter1d

from . import elevation_palette, geometry, globe_mesh_core, node_sampling, render_image
from .globe_mesh_core import (
    ATTRIBUTE_SECTIONS as ATTRIBUTE_SECTIONS,
    FAR_FROM_LAKE_M as FAR_FROM_LAKE_M,
    FIELDS,
    FLAG_FROZEN_LAKE,
    FLAG_GLACIER,
    FLAG_INLAND_SEA,
    FLAG_MOUNTAIN,
    FLAG_OCEAN,
    FLAG_PLAINS_PLATEAU,
    FORMAT_VERSION as FORMAT_VERSION,
    GRID_SECTIONS as GRID_SECTIONS,
    MAGIC as MAGIC,
    GlobeMesh,
    dilate,
    encode_payload,
    fill_from_nearest,
    max_edge_length_rad as max_edge_length_rad,
    mesh_edges,
    triangulate_sphere,
    unit_byte,
)
from .hydroclimate import biomes, climate, hydrology

if TYPE_CHECKING:
    from .world import World


# A few worlds at most are open at once (checkpoint.max_worlds()).
_CACHE_LIMIT = 8


# id(world) -> (the node_kdtree_cache tuple the mesh was built from, mesh). A step or a load
# replaces world.node_kdtree_cache, so an entry is used only while its tuple is still the very
# object the world holds. That identity check also makes id() reuse safe: a new world at a dead
# world's address holds a different tuple, so the stale entry never matches.
_mesh_cache: OrderedDict[int, tuple[tuple, GlobeMesh]] = OrderedDict()
_mesh_cache_lock = threading.Lock()


def discard_mesh(world: World) -> None:
    """Release the cached node cloud when the registry evicts a world (#1024)."""
    with _mesh_cache_lock:
        _mesh_cache.pop(id(world), None)


def globe_mesh(world: World) -> GlobeMesh | None:
    """The world's node mesh, cached until the node cloud changes. None for an empty world."""
    cloud = render_image._node_cloud_and_tree(world)
    if cloud is None:
        return None
    key = id(world)
    with _mesh_cache_lock:
        entry = _mesh_cache.get(key)
        if entry is not None and entry[0] is cloud:
            _mesh_cache.move_to_end(key)
            return entry[1]
    all_points = cloud[0]
    triangles, kept = triangulate_sphere(all_points)
    positions = geometry.normalize(all_points[kept]).astype(np.float32)
    mesh = GlobeMesh(positions=positions, triangles=triangles, source_index=kept)
    with _mesh_cache_lock:
        _mesh_cache[key] = (cloud, mesh)
        _mesh_cache.move_to_end(key)
        while len(_mesh_cache) > _CACHE_LIMIT:
            _mesh_cache.popitem(last=False)
    return mesh


def lake_shore_field(edges: np.ndarray, wet: np.ndarray, column_m: np.ndarray, elevation_m: np.ndarray) -> np.ndarray:
    """`globe_mesh_core.lake_shore_field` at the renderer's visible lake depth,
    `hydrology.LAKE_MIN_VISIBLE_DEPTH_M`."""
    return globe_mesh_core.lake_shore_field(edges, wet, column_m, elevation_m, hydrology.LAKE_MIN_VISIBLE_DEPTH_M)


def elevation_attributes(
    world: World, mesh: GlobeMesh, *, smooth_sea_ice: bool = True, soft_sea_ice_edge: bool = True,
    terrain_relief: bool = False,
) -> dict[str, np.ndarray]:
    """Per-vertex inputs of the 2D Elevation view's colouring (`render_image._render_map_png`),
    evaluated at the nodes rather than at grid cells. See `FLAG_*` for the `flags` bits and
    `lake_shore_field` for `lake_shore_m`."""
    all_points, all_elev, _owner, _tree = render_image._node_cloud_and_tree(world)
    n = len(all_points)
    lake_depth = render_image._display_lake_depth(world)
    lake_cap = render_image._display_lake_ice(world)
    glacier = render_image._grounded_glacier_depth(world, all_points, all_elev)
    hillshade = render_image._hillshade_for_world(world, glacier)
    if hillshade is None:
        hillshade = np.ones(n)
    ocean = hydrology.sample_is_ocean(world, all_points, all_elev <= world.sea_level_m)
    is_sea = hydrology.sample_is_sea(world, all_points, np.zeros(n, dtype=bool))
    # No lat_deg/ocean_temperature_c: those select _surface_ice's grid-balance path, and these
    # are flat (N, 3) node positions.
    ice = render_image._surface_ice(
        world, climate.optional_climate(world), all_points, all_elev, glacier, lake_depth, lake_cap, ocean,
        smooth_sea_ice=smooth_sea_ice,
    )
    glacier_mask = ice.glacier
    frozen_lake = ice.lake & ~glacier_mask
    sea_weight = ice.sea.perennial_cover if soft_sea_ice_edge else ice.sea.perennial.astype(float)
    # As in _surface_ice_colors: grounded glacier and frozen lake win over sea ice.
    sea_weight = np.where(glacier_mask | frozen_lake, 0.0, sea_weight)

    idx = mesh.source_index
    edges = mesh_edges(mesh.triangles)
    lake = (lake_depth > hydrology.LAKE_MIN_VISIBLE_DEPTH_M)[idx]
    frozen = frozen_lake[idx]
    wet = lake | frozen
    # Inland-sea and frozen-lake colours must reach the shore, which now lies past the last
    # lake vertex: grow both flags one ring outward. The shore field decides where water ends.
    sea_flag = dilate(lake & is_sea[idx], edges)
    frozen_flag = dilate(frozen, edges) & ~dilate(wet & ~frozen, edges) | frozen
    flags = (
        ocean[idx].astype(np.uint8) * FLAG_OCEAN
        | sea_flag.astype(np.uint8) * FLAG_INLAND_SEA
        | glacier_mask[idx].astype(np.uint8) * FLAG_GLACIER
        | frozen_flag.astype(np.uint8) * FLAG_FROZEN_LAKE
    )
    shore = lake_shore_field(edges, wet, (lake_depth + lake_cap)[idx], all_elev[idx])
    if terrain_relief:
        flags = flags | _terrain_flags(world)[idx]
    return {
        "elevation_m": (all_elev + glacier)[idx].astype(np.float32),
        "hillshade": np.asarray(hillshade)[idx].astype(np.float32),
        "lake_shore_m": shore.astype(np.float32),
        "flags": flags.astype(np.uint8),
        "sea_ice_cover": unit_byte(sea_weight[idx]),
    }


def _terrain_flags(world: World) -> np.ndarray:
    """Per-node FLAG_MOUNTAIN / FLAG_PLAINS_PLATEAU bits, classified as the 2D Elevation view
    does (`render_image._classify_terrain_relief`)."""
    all_points, all_elev, _owner = render_image._render_nodes(world)
    tree = node_sampling.neighborhood(world, all_points)
    codes = render_image._classify_terrain_relief(
        all_points, all_elev, tree, world.sea_level_m,
        planet_radius_m=float(getattr(world, "planet_radius_km", render_image.PLANET_RADIUS_KM)) * 1000.0,
    )
    return (
        (codes == render_image._TERRAIN_MOUNTAIN).astype(np.uint8) * FLAG_MOUNTAIN
        | (codes == render_image._TERRAIN_PLAINS_PLATEAU).astype(np.uint8) * FLAG_PLAINS_PLATEAU
    )


# Bound the 41 membership planes and intermediate arrays even at the highest map detail.
_LAND_COLOUR_BATCH = 32_768


def _display_rain(current: climate.ClimateFields) -> np.ndarray:
    """Reconstruct a display field across the moisture solver's cell edges (#1392).

    The model keeps its conservative rain transfer. Filter rainfall and land support
    together, including offshore, so bilinear sampling cannot pull in ocean rain.
    """
    history = getattr(current, "moisture_history", None)
    nside = getattr(history, "moisture_nside", None)
    if isinstance(nside, bool) or not isinstance(nside, (int, np.integer)) or nside <= 0:
        nside = 32  # Both production moisture grids use 32. Older saves omit it.
    # Half a typical HEALPix cell width in radians, independent of texture resolution.
    sigma = 0.5 * np.sqrt(4 * np.pi / (12 * nside**2))
    rain = current.precipitation_mm
    cosine = np.cos(np.deg2rad(current.lat_deg))
    area = cosine[:, None] * ~current.is_ocean
    pair = np.stack((area * np.where(current.is_ocean, 0.0, rain), area))
    gaussian_filter1d(pair, sigma * rain.shape[0] / np.pi, axis=1, mode="constant", output=pair)
    # Bound the longitudinal footprint near the poles. Latitude never wraps.
    widths = sigma * rain.shape[1] / (2 * np.pi * np.maximum(cosine, 0.1))
    for row, width in enumerate(widths):
        band = pair[:, row]
        gaussian_filter1d(band, width, axis=1, mode="wrap", output=band)
    total, support = pair
    valid = support > 0
    np.divide(total, support, out=total, where=valid)
    # A fine-grid island may have no nearby climate land sample.
    return fill_from_nearest(total, valid)


def _colour_land(world: World, current: climate.ClimateFields, fields: tuple, rgb: np.ndarray) -> None:
    """Paint continuous land colours while leaving the hard classification intact (#1392).

    The neighbour vote still cleans up isolated class IDs for selection. For colour,
    use each cell's own memberships so those votes cannot introduce sharp steps.
    """
    if current.is_ocean.all():
        return  # No land rainfall to reconstruct. Keep the original blend.
    lat, lon, _xyz, _bed, ocean, air, sst, _rain, _lake, ice, _sea, _hill = fields
    climate_ocean = ocean & (ice.glacier_depth_m == 0)
    land = np.flatnonzero(~(climate_ocean | ice.glacier | ice.lake))
    if not land.size:
        return
    rain = render_image._bilinear_resample(
        _display_rain(current), current.lat_deg, current.lon_deg, lat, lon,
    )
    temperature = ice.temperature(air, sst, ocean)
    inland = biomes.grid_continentality(climate_ocean)
    forcing = climate.forcing_for_fields(world, current)
    for start in range(0, land.size, _LAND_COLOUR_BATCH):
        cells = land[start:start + _LAND_COLOUR_BATCH]
        weights = biomes.classify_koppen_soft(
            temperature.flat[cells], rain.flat[cells], lat[cells // len(lon)], inland.flat[cells],
            axial_tilt_deg=forcing.effective_axial_tilt_deg, **forcing.seasonal_kwargs("land"),
        )
        # A minimum share for the winning class would restore the sharp latitude stripes.
        rgb[cells] = weights.T @ biomes.BIOME_COLORS


def _biome_grids(
    world: World, *, smooth_sea_ice: bool = True, soft_sea_ice_edge: bool = True,
) -> tuple[dict[str, np.ndarray], tuple, np.ndarray, np.ndarray, tuple[int, int]]:
    """Shared unshaded textures and discrete classes, each filled across the coast."""
    current = climate.require_climate(world)
    fields, ids, share, runner = render_image._classify_biome_grid(
        world, smooth_sea_ice=smooth_sea_ice, soft_sea_ice_edge=soft_sea_ice_edge, current=current,
    )
    grid_h, grid_w = render_image.biome_grid_dimensions(world.climate_density)
    ids = np.asarray(ids)
    rgb = render_image._biome_blend_rgb(ids, np.asarray(share, dtype=float), np.asarray(runner))
    ocean_cells = np.isin(ids, list(biomes.OCEAN_IDS)).reshape(grid_h, grid_w)
    # Preserve the ocean texture even when there are no ocean seeds to fill from.
    ocean_rgb = None if ocean_cells.any() else np.rint(rgb).astype(np.uint8).reshape(grid_h, grid_w, 3)
    _colour_land(world, current, fields, rgb)
    rgb = np.clip(np.rint(rgb), 0, 255).astype(np.uint8).reshape(grid_h, grid_w, 3)
    if ocean_rgb is None:
        ocean_rgb = fill_from_nearest(rgb, ocean_cells)
    # The dominant class as `biome_id + 1`, the code the 2D maps carry in alpha, for the
    # legend's click-to-highlight.
    codes = (ids.reshape(grid_h, grid_w, 1) + 1).astype(np.uint8)
    grids = {
        "biome_land_rgb": fill_from_nearest(rgb, ~ocean_cells),
        "biome_ocean_rgb": ocean_rgb,
        "biome_land_id": fill_from_nearest(codes, ~ocean_cells),
        "biome_ocean_id": fill_from_nearest(codes, ocean_cells),
    }
    return grids, fields, ids, ocean_cells, (grid_h, grid_w)


def biome_attributes(
    world: World, mesh: GlobeMesh, *, smooth_sea_ice: bool = True, soft_sea_ice_edge: bool = True,
) -> dict[str, np.ndarray]:
    """Land and ocean textures, class codes and each vertex's elevation and ocean flag.

    The grid's own coast steps at the node spacing (each cell takes the nearest node's land or
    ocean), so the browser draws the coast from the subdivided mesh instead and colours each
    pixel from the land grid or the ocean grid. Each grid carries its own side's colours across
    the coast (`fill_from_nearest`), so a pixel the mesh puts on land never picks up an ocean
    cell's colour, or the reverse. The browser samples the grids bilinearly at each pixel's
    latitude and longitude, so inland biome boundaries blend across cells instead of stepping.
    Not reclassified per node: biomes.smooth_biome_field_blend needs a lat/lon grid."""
    out, *_ = _biome_grids(world, smooth_sea_ice=smooth_sea_ice, soft_sea_ice_edge=soft_sea_ice_edge)
    if mesh is not None:
        all_points, all_elev, _owner, _tree = render_image._node_cloud_and_tree(world)
        glacier = render_image._grounded_glacier_depth(world, all_points, all_elev)
        # As the grid: grounded glacier is land (an ice cap), whatever the bed's elevation.
        ocean = hydrology.sample_is_ocean(world, all_points, all_elev <= world.sea_level_m) & (glacier <= 0.0)
        idx = mesh.source_index
        out["elevation_m"] = (all_elev + glacier)[idx].astype(np.float32)
        out["flags"] = ocean[idx].astype(np.uint8) * FLAG_OCEAN
    return out


def combined_attributes(
    world: World, mesh: GlobeMesh, *, smooth_sea_ice: bool = True, soft_sea_ice_edge: bool = True,
) -> dict[str, np.ndarray]:
    """Per-vertex elevation/ice/flag/biome_shade attributes plus the unshaded land and ocean
    biome colour grids for the Elevation & Biome (`combined`) view.

    `biome_relative_shade_factor` is sent per vertex rather than baked into `biome_land_rgb`:
    `_biome_fields` assigns nearest-node elevations to the climate grid, so baking rank shade
    into the grid would show rectangular plate-node Voronoi blocks in flat regions, whereas the
    Loop-subdivided per-vertex channel interpolates smoothly across triangles."""
    out = elevation_attributes(world, mesh, smooth_sea_ice=smooth_sea_ice, soft_sea_ice_edge=soft_sea_ice_edge)
    grids, fields, ids, ocean_cells, grid_shape = _biome_grids(
        world, smooth_sea_ice=smooth_sea_ice, soft_sea_ice_edge=soft_sea_ice_edge,
    )
    out.update(grids)
    _lat, _lon, _xyz, bed, _ocean, _air, _sst, _precip, _lake, ice, _sea, _hill = fields
    elevation_m = (bed + ice.glacier_depth_m).reshape(-1)
    grid_shade = biomes.biome_relative_shade_factor(ids, elevation_m).reshape(*grid_shape, 1)
    land_shade = fill_from_nearest(grid_shade, ~ocean_cells)[:, :, 0]
    lat_rad, lon_rad = geometry.xyz_to_latlon(mesh.positions)
    row, col = climate.grid_cell_indices(np.degrees(lat_rad), np.degrees(lon_rad), grid_shape)
    out["biome_shade"] = land_shade[row, col].astype(np.float32)
    return out


# The fields drawn from the climate (the biome classification); elevation is terrain alone.
CLIMATE_FIELDS = ("biome", "combined")

_FIELD_COMPUTERS = {
    "elevation": elevation_attributes,
    "biome": biome_attributes,
    "combined": combined_attributes,
}


def field_attributes(
    world: World, mesh: GlobeMesh | None, field: str, *, smooth_sea_ice: bool = True, soft_sea_ice_edge: bool = True,
    terrain_relief: bool = False,
) -> dict[str, np.ndarray]:
    """`field`'s attributes for `mesh`; empty for an empty world (encode fills them in). The biome
    fields need the world's climate and raise `ClimateUnavailable` without it, even for an empty
    world, so a refusal never depends on whether there happen to be nodes (#1295)."""
    if field in CLIMATE_FIELDS:
        climate.require_climate_available(world)
    compute = _FIELD_COMPUTERS.get(field)
    if compute is None:
        raise ValueError(f"unknown globe field {field!r}")
    if mesh is None:
        return {}
    options = {"smooth_sea_ice": smooth_sea_ice, "soft_sea_ice_edge": soft_sea_ice_edge}
    # The terrain toggles are the Elevation legend's own; the other fields never carry them.
    if field == "elevation" and terrain_relief:
        options["terrain_relief"] = True
    return compute(world, mesh, **options)


def _base_palette() -> dict:
    return {
        "stops_m": elevation_palette._ELEVATION_STOP_E.tolist(),
        "stops_rgb": elevation_palette._ELEVATION_STOP_RGB.tolist(),
        "lake_rgb": list(render_image.LAKE_COLOR_RGB),
        "sea_rgb": list(render_image.SEA_COLOR_RGB),
        "glacier_rgb": list(render_image.GLACIER_COLOR_RGB),
    }


def palette(field: str) -> dict:
    """The colour constants the browser's shaders need for `field`, JSON-serialisable."""
    if field == "elevation":
        return {
            **_base_palette(),
            "glacier_tone_base": render_image.GLACIER_TONE_BASE,
            "glacier_tone_range": render_image.GLACIER_TONE_RANGE,
            "glacier_tone_full_elevation_m": render_image.GLACIER_TONE_FULL_ELEVATION_M,
            "lake_visible_depth_m": hydrology.LAKE_MIN_VISIBLE_DEPTH_M,
            "mountain_rgb": list(render_image.MOUNTAIN_OVERLAY_RGB),
            "plains_plateau_rgb": list(render_image.PLAINS_PLATEAU_OVERLAY_RGB),
            "terrain_overlay_alpha": render_image.TERRAIN_OVERLAY_ALPHA,
        }
    if field == "biome":
        # The colours travel in the biome grids themselves.
        return {}
    if field == "combined":
        return {
            **_base_palette(),
            "lake_visible_depth_m": hydrology.LAKE_MIN_VISIBLE_DEPTH_M,
            "relief_blend_max": render_image.RELIEF_BLEND_MAX,
            "relief_elevation_range_m": render_image.RELIEF_ELEVATION_RANGE_M,
            "ocean_pelagic_relief_blend": render_image.OCEAN_PELAGIC_RELIEF_BLEND,
            "lake_id_code": render_image.COMBINED_LAKE_ID_CODE,
            "sea_id_code": render_image.COMBINED_SEA_ID_CODE,
        }
    raise ValueError(f"unknown globe field {field!r}")


def encode(
    world: World, field: str, mesh: GlobeMesh | None, attributes: dict[str, np.ndarray], *, world_id: str = "",
) -> bytes:
    """The binary globe payload for `world` (see `globe_mesh_core.encode_payload`)."""
    if field not in FIELDS:
        raise ValueError(f"unknown globe field {field!r}")
    return encode_payload(
        field, mesh, attributes, world_id=world_id, elapsed_years=world.elapsed_years,
        steps_taken=world.steps_taken, sea_level_m=world.sea_level_m, palette=palette(field),
    )
