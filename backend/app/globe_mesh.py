"""The 3D Globe view's data: a triangle mesh over the raw plate nodes plus per-vertex values.

The browser draws the mesh with WebGL and colours it in shaders (frontend/src/Globe3D.tsx), so
rotating or zooming the globe needs no server call. The server sends values, not colours: the
colour constants travel in the payload's header (`palette`) so the browser carries no second
hand-synced copy of them. See docs/api-reference.md for the binary layout and
docs/simulation-model/rendering-and-inspectors.md#3d-globe for the rendering model.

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
from scipy.spatial import ConvexHull, QhullError, cKDTree

from . import geometry, plates, render_image
from .hydroclimate import biomes, climate, hydrology

if TYPE_CHECKING:
    from .world import World

logger = logging.getLogger(__name__)

FIELDS = ("elevation", "biome")
FORMAT_VERSION = 1
MAGIC = b"MBGL"

# Per field, the attribute sections in payload order, after `positions` and `triangles`.
ATTRIBUTE_SECTIONS: dict[str, tuple[tuple[str, str], ...]] = {
    "elevation": (("elevation_m", "float32"), ("hillshade", "float32"), ("flags", "uint8"), ("sea_ice_cover", "uint8")),
    "biome": (("biome_id", "uint8"), ("runner_up_id", "uint8"), ("winner_share", "uint8")),
}

# Bits of the elevation field's `flags` attribute.
FLAG_OCEAN = 1 << 0
FLAG_LAKE = 1 << 1
FLAG_INLAND_SEA = 1 << 2
FLAG_GLACIER = 1 << 3
FLAG_FROZEN_LAKE = 1 << 4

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


def elevation_attributes(
    world: World, mesh: GlobeMesh, *, smooth_sea_ice: bool = True, soft_sea_ice_edge: bool = True,
) -> dict[str, np.ndarray]:
    """Per-vertex inputs of the 2D Elevation view's colouring (`render_image._render_map_png`),
    evaluated at the nodes rather than at grid cells. See `FLAG_*` for the `flags` bits."""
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
    lake = lake_depth > hydrology.LAKE_MIN_VISIBLE_DEPTH_M
    glacier_mask = ice.glacier
    frozen_lake = ice.lake & ~glacier_mask
    flags = (
        ocean.astype(np.uint8) * FLAG_OCEAN
        | lake.astype(np.uint8) * FLAG_LAKE
        | (lake & is_sea).astype(np.uint8) * FLAG_INLAND_SEA
        | glacier_mask.astype(np.uint8) * FLAG_GLACIER
        | frozen_lake.astype(np.uint8) * FLAG_FROZEN_LAKE
    )
    sea_weight = ice.sea.perennial_cover if soft_sea_ice_edge else ice.sea.perennial.astype(float)
    # As in _surface_ice_colors: grounded glacier and frozen lake win over sea ice.
    sea_weight = np.where(glacier_mask | frozen_lake, 0.0, sea_weight)
    idx = mesh.source_index
    return {
        "elevation_m": (all_elev + glacier)[idx].astype(np.float32),
        "hillshade": np.asarray(hillshade)[idx].astype(np.float32),
        "flags": flags[idx].astype(np.uint8),
        "sea_ice_cover": _unit_byte(sea_weight[idx]),
    }


def biome_attributes(
    world: World, mesh: GlobeMesh, *, smooth_sea_ice: bool = True, soft_sea_ice_edge: bool = True,
) -> dict[str, np.ndarray]:
    """Per-vertex biome blend, sampled from the 2D Biome view's own classified grid.

    Not reclassified per node: biomes.smooth_biome_field_blend needs a lat/lon grid (slopes and
    neighbour smoothing). So biome boundaries step at biome-grid cells even where the node mesh
    is finer."""
    assert len(biomes.BIOME_NAMES) <= 255
    _fields, ids, share, runner = render_image._classify_biome_grid(
        world, smooth_sea_ice=smooth_sea_ice, soft_sea_ice_edge=soft_sea_ice_edge,
    )
    grid_h, grid_w = render_image.biome_grid_dimensions(world.climate_density)
    lat, lon = geometry.xyz_to_latlon(mesh.positions.astype(float))
    row, col = climate.grid_cell_indices(np.degrees(lat), np.degrees(lon), (grid_h, grid_w))
    cell = row * grid_w + col
    return {
        "biome_id": np.asarray(ids)[cell].astype(np.uint8),
        "runner_up_id": np.asarray(runner)[cell].astype(np.uint8),
        "winner_share": _unit_byte(np.asarray(share, dtype=float)[cell]),
    }


def field_attributes(
    world: World, mesh: GlobeMesh | None, field: str, *, smooth_sea_ice: bool = True, soft_sea_ice_edge: bool = True,
) -> dict[str, np.ndarray]:
    """`field`'s attributes for `mesh`; empty for an empty world (encode fills them in)."""
    if mesh is None:
        return {}
    compute = elevation_attributes if field == "elevation" else biome_attributes
    return compute(world, mesh, smooth_sea_ice=smooth_sea_ice, soft_sea_ice_edge=soft_sea_ice_edge)


def palette(field: str) -> dict:
    """The colour constants the browser's shaders need for `field`, JSON-serialisable."""
    if field == "elevation":
        return {
            "stops_m": render_image._ELEVATION_STOP_E.tolist(),
            "stops_rgb": render_image._ELEVATION_STOP_RGB.tolist(),
            "lake_rgb": list(render_image.LAKE_COLOR_RGB),
            "sea_rgb": list(render_image.SEA_COLOR_RGB),
            "glacier_rgb": list(render_image.GLACIER_COLOR_RGB),
            "glacier_tone_base": render_image.GLACIER_TONE_BASE,
            "glacier_tone_range": render_image.GLACIER_TONE_RANGE,
            "glacier_tone_full_elevation_m": render_image.GLACIER_TONE_FULL_ELEVATION_M,
        }
    if field == "biome":
        return {"rgb": biomes.BIOME_COLORS.tolist(), "names": list(biomes.BIOME_NAMES)}
    raise ValueError(f"unknown globe field {field!r}")


def _pad4(n: int) -> int:
    return (n + 3) & ~3


def _sections(field: str, mesh: GlobeMesh | None, attributes: dict[str, np.ndarray]) -> list[tuple[str, str, int, bytes]]:
    """(name, dtype, components, bytes) per section, in payload order."""
    if mesh is None:
        positions = np.zeros((0, 3), dtype=np.float32)
        triangles = np.zeros((0, 3), dtype=np.uint32)
    else:
        positions, triangles = mesh.positions, mesh.triangles
    vertex_count = len(positions)
    out = [
        ("positions", "float32", 3, np.ascontiguousarray(positions, dtype=_DTYPES["float32"]).tobytes()),
        ("triangles", "uint32", 3, np.ascontiguousarray(triangles, dtype=_DTYPES["uint32"]).tobytes()),
    ]
    for name, dtype in ATTRIBUTE_SECTIONS[field]:
        values = attributes.get(name)
        if values is None:
            if vertex_count:
                raise ValueError(f"missing globe attribute {name!r}")
            values = np.zeros(0)
        values = np.asarray(values)
        if values.shape != (vertex_count,):
            raise ValueError(f"globe attribute {name!r} has shape {values.shape}, expected ({vertex_count},)")
        out.append((name, dtype, 1, np.ascontiguousarray(values, dtype=_DTYPES[dtype]).tobytes()))
    return out


def _header_bytes(header: dict, sections: list[tuple[str, str, int, bytes]]) -> bytes:
    """The padded header JSON with absolute section offsets. Offsets depend on the header's own
    length, so lay out until that length stops changing (two or three passes)."""
    data_start = 12
    while True:
        offset = data_start
        layout = []
        for name, dtype, components, payload in sections:
            layout.append({"name": name, "dtype": dtype, "components": components, "offset": offset, "byte_length": len(payload)})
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
    offset the header's `sections` list gives. An empty world (`mesh` None) gives zero counts
    and zero-length sections."""
    if field not in FIELDS:
        raise ValueError(f"unknown globe field {field!r}")
    sections = _sections(field, mesh, attributes)
    header = {
        "world_id": world_id,
        "elapsed_years": float(world.elapsed_years),
        "steps_taken": int(world.steps_taken),
        "field": field,
        "vertex_count": 0 if mesh is None else len(mesh.positions),
        "triangle_count": 0 if mesh is None else len(mesh.triangles),
        "sea_level_m": float(world.sea_level_m),
        "palette": palette(field),
    }
    header_raw = _header_bytes(header, sections)
    parts = [MAGIC, struct.pack("<II", FORMAT_VERSION, len(header_raw)), header_raw]
    for _name, _dtype, _components, payload in sections:
        parts.append(payload)
        parts.append(b"\0" * (_pad4(len(payload)) - len(payload)))
    return b"".join(parts)
