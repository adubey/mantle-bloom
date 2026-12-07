"""The tessellated views' data: a triangle mesh over the raw plate nodes plus per-vertex values.

The browser draws the mesh with WebGL and colours it in shaders
(frontend/src/TessellatedMap.tsx), so rotating or zooming the map needs no server call. The
server sends values, not colours: the colour constants travel in the payload's header
(`palette`) so the browser carries no second hand-synced copy of them. See
docs/api-reference.md for the binary layout and
docs/simulation-model/rendering-and-inspectors.md#tessellated-views for the rendering model.

The mesh is the spherical Delaunay triangulation of the node cloud, which on the unit sphere is
the convex hull of the nodes' unit vectors. Each node is one vertex, so per-vertex values are
plain gathers from the `plates.collect_all_*` arrays: they all share one node order (see
`render_image._node_cloud_and_tree`).
"""

from __future__ import annotations

import json
import logging
import struct
import threading
from collections import OrderedDict
from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np
from scipy import ndimage
from scipy.spatial import ConvexHull, QhullError, cKDTree

from . import geometry, plates, render_image
from .hydroclimate import biomes, climate, hydrology

if TYPE_CHECKING:
    from .world import World

logger = logging.getLogger(__name__)

FIELDS = ("elevation", "biome", "combined")
FORMAT_VERSION = 1
MAGIC = b"MBGL"

_ELEVATION_ATTRIBUTES: tuple[tuple[str, str], ...] = (
    ("elevation_m", "float32"), ("hillshade", "float32"), ("lake_shore_m", "float32"),
    ("flags", "uint8"), ("sea_ice_cover", "uint8"),
)
_BIOME_GRIDS: tuple[tuple[str, str, int], ...] = (
    ("biome_land_rgb", "uint8", 3), ("biome_ocean_rgb", "uint8", 3),
    ("biome_land_id", "uint8", 1), ("biome_ocean_id", "uint8", 1),
)

# Per field, the per-vertex attribute sections in payload order, after `positions` and
# `triangles`.
ATTRIBUTE_SECTIONS: dict[str, tuple[tuple[str, str], ...]] = {
    "elevation": _ELEVATION_ATTRIBUTES,
    "biome": (("elevation_m", "float32"), ("flags", "uint8")),
    "combined": _ELEVATION_ATTRIBUTES + (("biome_shade", "float32"),),
}
# Per field, the lat/lon grid sections (name, dtype, components) after the per-vertex ones.
# The header's `grids` gives each one's height and width; row 0 is the northernmost row and
# column 0 starts at longitude -180, as in climate.grid_cell_indices.
GRID_SECTIONS: dict[str, tuple[tuple[str, str, int], ...]] = {
    "elevation": (),
    "biome": _BIOME_GRIDS,
    "combined": _BIOME_GRIDS,
}

# Bits of the `flags` attribute (the biome field sets only FLAG_OCEAN).
FLAG_OCEAN = 1 << 0
FLAG_INLAND_SEA = 1 << 1
FLAG_GLACIER = 1 << 2
FLAG_FROZEN_LAKE = 1 << 3
# The Elevation view's "Mountains" / "Plains & Plateaus" legend toggles, set only when asked for
# (`terrain_relief`): the relief search costs too much to run for every mesh.
FLAG_MOUNTAIN = 1 << 4
FLAG_PLAINS_PLATEAU = 1 << 5

# `lake_shore_m` on a vertex with no lake vertex beside it: far below any visibility threshold.
FAR_FROM_LAKE_M = -1000.0

_DTYPES = {"float32": np.dtype("<f4"), "uint32": np.dtype("<u4"), "uint8": np.dtype("u1")}

# Points closer than this (radians on the unit sphere, about 6 m on Earth; nodes sit ~125 km
# apart) are one vertex. Qhull keeps such near-duplicates as separate vertices joined by sliver
# triangles, or can fail on them outright.
_MERGE_TOLERANCE_RAD = 1e-6

# A few worlds at most are open at once (checkpoint.max_worlds()).
_CACHE_LIMIT = 8


@dataclass(frozen=True)
class GlobeMesh:
    positions: np.ndarray  # (V, 3) float32, unit vectors, true (unrotated) frame
    triangles: np.ndarray  # (T, 3) uint32 into positions, counter-clockwise seen from outside
    source_index: np.ndarray  # (V,) intp: index into the plates.collect_all_* node order


def _empty_triangulation() -> tuple[np.ndarray, np.ndarray]:
    return np.zeros((0, 3), dtype=np.uint32), np.zeros(0, dtype=np.intp)


def triangulate_sphere(points: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(triangles over compacted vertices, kept original indices).

    The convex hull of points on a sphere is their spherical Delaunay triangulation: every hull
    facet is a surface triangle. Qhull doesn't promise a winding, so each triangle is flipped
    where needed to run counter-clockwise seen from outside. Duplicate and near-duplicate points
    come back as coplanar points no facet uses; they're dropped and the indices compacted, so
    `kept` lists the input index behind each output vertex."""
    pts = np.asarray(points, dtype=float).reshape(-1, 3)
    if len(pts) < 4:
        return _empty_triangulation()
    norms = np.linalg.norm(pts, axis=1, keepdims=True)
    unit = pts / np.where(norms > 0.0, norms, 1.0)
    candidates = _distinct_points(unit)
    if len(candidates) < 4:
        return _empty_triangulation()
    try:
        hull = ConvexHull(unit[candidates])
    except QhullError as exc:
        logger.warning("globe mesh: no triangulation for %d points (%s)", len(candidates), exc)
        return _empty_triangulation()
    simplices = candidates[np.asarray(hull.simplices, dtype=np.intp)]
    a, b, c = unit[simplices[:, 0]], unit[simplices[:, 1]], unit[simplices[:, 2]]
    inward = np.einsum("ij,ij->i", np.cross(b - a, c - a), a + b + c) < 0.0
    simplices[inward] = simplices[inward][:, [0, 2, 1]]
    kept, compact = np.unique(simplices, return_inverse=True)
    return compact.reshape(simplices.shape).astype(np.uint32), kept.astype(np.intp)


def _distinct_points(unit: np.ndarray) -> np.ndarray:
    """Indices of `unit` with no lower-indexed point within _MERGE_TOLERANCE_RAD: one
    representative (the first) per cluster of coincident points."""
    pairs = cKDTree(unit).query_pairs(_MERGE_TOLERANCE_RAD, output_type="ndarray")
    duplicate = np.zeros(len(unit), dtype=bool)
    duplicate[pairs.max(axis=1)] = True
    return np.flatnonzero(~duplicate)


# id(world) -> (the node_kdtree_cache tuple the mesh was built from, mesh). A step or a load
# replaces world.node_kdtree_cache, so an entry is used only while its tuple is still the very
# object the world holds. That identity check also makes id() reuse safe: a new world at a dead
# world's address holds a different tuple, so the stale entry never matches.
_mesh_cache: OrderedDict[int, tuple[tuple, GlobeMesh]] = OrderedDict()
_mesh_cache_lock = threading.Lock()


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


def max_edge_length_rad(mesh: GlobeMesh) -> float:
    """The longest triangle edge's angle, radians; 0 for an empty mesh. Hull triangles span
    any region with no nodes, so this is how far the mesh interpolates across a gap."""
    if len(mesh.triangles) == 0:
        return 0.0
    p = mesh.positions.astype(float)
    t = mesh.triangles.astype(np.intp)
    longest = 1.0
    for i, j in ((0, 1), (1, 2), (2, 0)):
        longest = min(longest, float(np.min(np.einsum("ij,ij->i", p[t[:, i]], p[t[:, j]]))))
    return float(np.arccos(np.clip(longest, -1.0, 1.0)))


def _unit_byte(weight: np.ndarray) -> np.ndarray:
    return np.rint(255.0 * np.clip(weight, 0.0, 1.0)).astype(np.uint8)


def mesh_edges(triangles: np.ndarray) -> np.ndarray:
    """(E, 2) unique undirected edges of a triangle mesh, smaller index first."""
    t = np.asarray(triangles, dtype=np.intp).reshape(-1, 3)
    edges = np.sort(np.concatenate((t[:, [0, 1]], t[:, [1, 2]], t[:, [2, 0]])), axis=1)
    return np.unique(edges, axis=0)


def dilate(mask: np.ndarray, edges: np.ndarray) -> np.ndarray:
    """`mask` grown by one ring of mesh neighbours."""
    out = mask.copy()
    a, b = edges[:, 0], edges[:, 1]
    out[a[mask[b]]] = True
    out[b[mask[a]]] = True
    return out


def lake_shore_field(
    edges: np.ndarray, wet: np.ndarray, column_m: np.ndarray, elevation_m: np.ndarray,
) -> np.ndarray:
    """A signed per-vertex field whose level `LAKE_MIN_VISIBLE_DEPTH_M` traces lake shores.

    On a lake vertex it is the water column (depth plus any ice cap). On a dry vertex beside one
    it is minus the vertex's height above the highest neighbouring lake surface (capped at 0), so
    along a lake-to-dry edge the field falls through the threshold about where linear terrain
    meets the water. Dry vertices with no lake neighbour get FAR_FROM_LAKE_M. Interpolating a 0/1
    lake flag instead would put every shore at an edge midpoint, which on the quad-grid node
    layout draws as stair-steps."""
    surface = elevation_m + column_m
    best = np.full(len(wet), -np.inf)
    for src, dst in ((edges[:, 0], edges[:, 1]), (edges[:, 1], edges[:, 0])):
        step = wet[src] & ~wet[dst]
        np.maximum.at(best, dst[step], surface[src[step]] - elevation_m[dst[step]])
    dry = np.where(np.isfinite(best), np.minimum(best, 0.0), FAR_FROM_LAKE_M)
    return np.where(wet, np.maximum(column_m, 2.0 * hydrology.LAKE_MIN_VISIBLE_DEPTH_M), dry)


def elevation_attributes(
    world: World, mesh: GlobeMesh, *, smooth_sea_ice: bool = True, soft_sea_ice_edge: bool = True,
    terrain_relief: bool = False,
) -> dict[str, np.ndarray]:
    """Per-vertex inputs of the 2D Elevation view's colouring (`render_image._render_map_png`),
    evaluated at the nodes rather than at grid cells. See `FLAG_*` for the `flags` bits and
    `lake_shore_field` for `lake_shore_m`."""
    all_points, all_elev, _owner, _tree = render_image._node_cloud_and_tree(world)
    n = len(all_points)
    lake_depth = plates.collect_all_lake_depth(world.plates)
    lake_cap = plates.collect_all_lake_ice(world.plates)
    glacier = render_image._grounded_glacier_depth(world, all_points, all_elev)
    hillshade = render_image._hillshade_for_world(world, glacier)
    if hillshade is None:
        hillshade = np.ones(n)
    ocean = hydrology.sample_is_ocean(world, all_points, all_elev <= world.sea_level_m)
    is_sea = hydrology.sample_is_sea(world, all_points, np.zeros(n, dtype=bool))
    # No lat_deg/ocean_temperature_c: those select _surface_ice's grid-balance path, and these
    # are flat (N, 3) node positions.
    ice = render_image._surface_ice(
        world, climate.compute_climate_cached(world), all_points, all_elev, glacier, lake_depth, lake_cap, ocean,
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
        "sea_ice_cover": _unit_byte(sea_weight[idx]),
    }


def _terrain_flags(world: World) -> np.ndarray:
    """Per-node FLAG_MOUNTAIN / FLAG_PLAINS_PLATEAU bits, classified as the 2D Elevation view
    does (`render_image._classify_terrain_relief`)."""
    all_points, all_elev, _owner, tree = render_image._node_cloud_and_tree(world)
    if world.node_cloud_resample_mode == "healpix":
        tree = render_image._relief_kdtree(world, all_points)
    codes = render_image._classify_terrain_relief(all_points, all_elev, tree, world.sea_level_m)
    return (
        (codes == render_image._TERRAIN_MOUNTAIN).astype(np.uint8) * FLAG_MOUNTAIN
        | (codes == render_image._TERRAIN_PLAINS_PLATEAU).astype(np.uint8) * FLAG_PLAINS_PLATEAU
    )


# Columns copied from each edge of a biome grid onto the other before the nearest-cell fill,
# so a coast near the +-180 seam fills from both sides.
_SEAM_PAD_COLUMNS = 16


def _fill_from_nearest(rgb: np.ndarray, keep: np.ndarray) -> np.ndarray:
    """`rgb` (H, W, 3) with every cell outside `keep` (H, W) replaced by the nearest kept cell's
    colour, wrapping in longitude. Unchanged if nothing is kept."""
    if not keep.any() or keep.all():
        return rgb
    pad = min(_SEAM_PAD_COLUMNS, keep.shape[1])
    wrapped = np.concatenate((keep[:, -pad:], keep, keep[:, :pad]), axis=1)
    rows, cols = ndimage.distance_transform_edt(~wrapped, return_distances=False, return_indices=True)
    rows, cols = rows[:, pad:-pad], (cols[:, pad:-pad] - pad) % keep.shape[1]
    return rgb[rows, cols]


def _biome_grids(
    world: World, *, smooth_sea_ice: bool = True, soft_sea_ice_edge: bool = True,
) -> tuple[dict[str, np.ndarray], tuple, np.ndarray, np.ndarray, tuple[int, int]]:
    """The 2D Biome/Combined views' unshaded blended colour grids (`_biome_blend_rgb` over
    `_classify_biome_grid`), each filled across the coast from its own side
    (`_fill_from_nearest`), plus the grid classification outputs for callers that need them."""
    fields, ids, share, runner = render_image._classify_biome_grid(
        world, smooth_sea_ice=smooth_sea_ice, soft_sea_ice_edge=soft_sea_ice_edge,
    )
    grid_h, grid_w = render_image.biome_grid_dimensions(world.climate_density)
    ids = np.asarray(ids)
    rgb = render_image._biome_blend_rgb(ids, np.asarray(share, dtype=float), np.asarray(runner))
    rgb = np.clip(np.rint(rgb), 0, 255).astype(np.uint8).reshape(grid_h, grid_w, 3)
    ocean_cells = np.isin(ids, list(biomes.OCEAN_IDS)).reshape(grid_h, grid_w)
    # The dominant class as `biome_id + 1`, the code the 2D maps carry in alpha, for the
    # legend's click-to-highlight.
    codes = (ids.reshape(grid_h, grid_w, 1) + 1).astype(np.uint8)
    grids = {
        "biome_land_rgb": _fill_from_nearest(rgb, ~ocean_cells),
        "biome_ocean_rgb": _fill_from_nearest(rgb, ocean_cells),
        "biome_land_id": _fill_from_nearest(codes, ~ocean_cells),
        "biome_ocean_id": _fill_from_nearest(codes, ocean_cells),
    }
    return grids, fields, ids, ocean_cells, (grid_h, grid_w)


def biome_attributes(
    world: World, mesh: GlobeMesh, *, smooth_sea_ice: bool = True, soft_sea_ice_edge: bool = True,
) -> dict[str, np.ndarray]:
    """The 2D Biome view's blended colours per biome-grid cell (`_biome_blend_rgb` over
    `_classify_biome_grid`) as two (H, W, 3) grids, plus each vertex's elevation and ocean flag.

    The grid's own coast steps at the node spacing (each cell takes the nearest node's land or
    ocean), so the browser draws the coast from the subdivided mesh instead and colours each
    pixel from the land grid or the ocean grid. Each grid carries its own side's colours across
    the coast (`_fill_from_nearest`), so a pixel the mesh puts on land never picks up an ocean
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
    land_shade = _fill_from_nearest(grid_shade, ~ocean_cells)[:, :, 0]
    lat_rad, lon_rad = geometry.xyz_to_latlon(mesh.positions)
    row, col = climate.grid_cell_indices(np.degrees(lat_rad), np.degrees(lon_rad), grid_shape)
    out["biome_shade"] = land_shade[row, col].astype(np.float32)
    return out


_FIELD_COMPUTERS = {
    "elevation": elevation_attributes,
    "biome": biome_attributes,
    "combined": combined_attributes,
}


def field_attributes(
    world: World, mesh: GlobeMesh | None, field: str, *, smooth_sea_ice: bool = True, soft_sea_ice_edge: bool = True,
    terrain_relief: bool = False,
) -> dict[str, np.ndarray]:
    """`field`'s attributes for `mesh`; empty for an empty world (encode fills them in)."""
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
        "stops_m": render_image._ELEVATION_STOP_E.tolist(),
        "stops_rgb": render_image._ELEVATION_STOP_RGB.tolist(),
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


def _pad4(n: int) -> int:
    return (n + 3) & ~3


def _section_bytes(name: str, dtype: str, values: np.ndarray, shape: tuple[int, ...]) -> bytes:
    values = np.asarray(values)
    if values.shape != shape:
        raise ValueError(f"globe attribute {name!r} has shape {values.shape}, expected {shape}")
    return np.ascontiguousarray(values, dtype=_DTYPES[dtype]).tobytes()


def _sections(
    field: str, mesh: GlobeMesh | None, attributes: dict[str, np.ndarray],
) -> tuple[list[tuple[str, str, int, int, bytes]], dict[str, dict[str, int]]]:
    """(name, dtype, components, count, bytes) per section in payload order, and the header's
    `grids` entry (height and width per grid section)."""
    if mesh is None:
        positions = np.zeros((0, 3), dtype=np.float32)
        triangles = np.zeros((0, 3), dtype=np.uint32)
    else:
        positions, triangles = mesh.positions, mesh.triangles
    vertex_count = len(positions)
    out = [
        ("positions", "float32", 3, vertex_count, _section_bytes("positions", "float32", positions, (vertex_count, 3))),
        ("triangles", "uint32", 3, len(triangles), _section_bytes("triangles", "uint32", triangles, (len(triangles), 3))),
    ]
    for name, dtype in ATTRIBUTE_SECTIONS[field]:
        values = attributes.get(name)
        if values is None:
            if vertex_count:
                raise ValueError(f"missing globe attribute {name!r}")
            values = np.zeros(0)
        out.append((name, dtype, 1, vertex_count, _section_bytes(name, dtype, values, (vertex_count,))))
    grids = {}
    for name, dtype, components in GRID_SECTIONS[field]:
        values = attributes.get(name)
        if values is None:
            if vertex_count:
                raise ValueError(f"missing globe grid {name!r}")
            values = np.zeros((0, 0, components))
        values = np.asarray(values)
        if values.ndim != 3 or values.shape[2] != components:
            raise ValueError(f"globe grid {name!r} has shape {values.shape}, expected (H, W, {components})")
        height, width = values.shape[:2]
        grids[name] = {"height": int(height), "width": int(width)}
        out.append((name, dtype, components, height * width, _section_bytes(name, dtype, values, values.shape)))
    return out, grids


def _header_bytes(header: dict, sections: list[tuple[str, str, int, int, bytes]]) -> bytes:
    """The padded header JSON with absolute section offsets. Offsets depend on the header's own
    length, so lay out until that length stops changing (two or three passes)."""
    data_start = 12
    while True:
        offset = data_start
        layout = []
        for name, dtype, components, count, payload in sections:
            layout.append({
                "name": name, "dtype": dtype, "components": components, "count": count,
                "offset": offset, "byte_length": len(payload),
            })
            offset = _pad4(offset + len(payload))
        raw = json.dumps({**header, "sections": layout}, separators=(",", ":")).encode("utf-8")
        padded_len = _pad4(12 + len(raw)) - 12
        if 12 + padded_len == data_start:
            return raw + b" " * (padded_len - len(raw))
        data_start = 12 + padded_len


def encode(
    world: World, field: str, mesh: GlobeMesh | None, attributes: dict[str, np.ndarray], *, world_id: str = "",
) -> bytes:
    """The binary globe payload (format version 1, little-endian):

    magic "MBGL", uint32 format version, uint32 header length H, H bytes of space-padded UTF-8
    JSON (so 12 + H is a multiple of 4), then each section at the 4-byte-aligned absolute
    offset the header's `sections` list gives. Each section holds `count` items of `components`
    values: per-vertex and per-triangle sections count vertices or triangles, grid sections
    count height * width cells (see `GRID_SECTIONS`). An empty world (`mesh` None) gives zero counts
    and zero-length sections."""
    if field not in FIELDS:
        raise ValueError(f"unknown globe field {field!r}")
    sections, grids = _sections(field, mesh, attributes)
    header = {
        "world_id": world_id,
        "elapsed_years": float(world.elapsed_years),
        "steps_taken": int(world.steps_taken),
        "field": field,
        "vertex_count": 0 if mesh is None else len(mesh.positions),
        "triangle_count": 0 if mesh is None else len(mesh.triangles),
        "sea_level_m": float(world.sea_level_m),
        "palette": palette(field),
        "grids": grids,
    }
    header_raw = _header_bytes(header, sections)
    parts = [MAGIC, struct.pack("<II", FORMAT_VERSION, len(header_raw)), header_raw]
    for *_layout, payload in sections:
        parts.append(payload)
        parts.append(b"\0" * (_pad4(len(payload)) - len(payload)))
    return b"".join(parts)
