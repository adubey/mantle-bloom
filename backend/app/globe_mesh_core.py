"""The tessellated views' mesh and binary payload over supplied arrays (#1184).

Triangulation of a point cloud on the sphere, mesh-edge helpers and the payload encoder.
Everything here takes arrays and scalars, so this module imports no world, renderer or
simulation code; `globe_mesh` samples a world into these inputs. See docs/api-reference.md
for the binary layout.
"""

from __future__ import annotations

import json
import logging
import struct
from dataclasses import dataclass

import numpy as np
from scipy import ndimage
from scipy.spatial import ConvexHull, QhullError, cKDTree

from ._generated_constants import GLOBE_MESH_MAGIC

logger = logging.getLogger(__name__)

FIELDS = ("elevation", "biome", "combined")
FORMAT_VERSION = 1
MAGIC = GLOBE_MESH_MAGIC.encode("ascii")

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


def unit_byte(weight: np.ndarray) -> np.ndarray:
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
    edges: np.ndarray, wet: np.ndarray, column_m: np.ndarray, elevation_m: np.ndarray, visible_depth_m: float,
) -> np.ndarray:
    """A signed per-vertex field whose level `visible_depth_m` (the renderer's
    `hydrology.LAKE_MIN_VISIBLE_DEPTH_M`) traces lake shores.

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
    return np.where(wet, np.maximum(column_m, 2.0 * visible_depth_m), dry)


# Columns copied from each edge of a biome grid onto the other before the nearest-cell fill,
# so a coast near the +-180 seam fills from both sides.
_SEAM_PAD_COLUMNS = 16


def fill_from_nearest(rgb: np.ndarray, keep: np.ndarray) -> np.ndarray:
    """`rgb` (H, W, 3) with every cell outside `keep` (H, W) replaced by the nearest kept cell's
    colour, wrapping in longitude. Unchanged if nothing is kept."""
    if not keep.any() or keep.all():
        return rgb
    pad = min(_SEAM_PAD_COLUMNS, keep.shape[1])
    wrapped = np.concatenate((keep[:, -pad:], keep, keep[:, :pad]), axis=1)
    rows, cols = ndimage.distance_transform_edt(~wrapped, return_distances=False, return_indices=True)
    rows, cols = rows[:, pad:-pad], (cols[:, pad:-pad] - pad) % keep.shape[1]
    return rgb[rows, cols]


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


def encode_payload(
    field: str, mesh: GlobeMesh | None, attributes: dict[str, np.ndarray], *,
    world_id: str, elapsed_years: float, steps_taken: int, sea_level_m: float, palette: dict,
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
        "elapsed_years": float(elapsed_years),
        "steps_taken": int(steps_taken),
        "field": field,
        "vertex_count": 0 if mesh is None else len(mesh.positions),
        "triangle_count": 0 if mesh is None else len(mesh.triangles),
        "sea_level_m": float(sea_level_m),
        "palette": palette,
        "grids": grids,
    }
    header_raw = _header_bytes(header, sections)
    parts = [MAGIC, struct.pack("<II", FORMAT_VERSION, len(header_raw)), header_raw]
    for *_layout, payload in sections:
        parts.append(payload)
        parts.append(b"\0" * (_pad4(len(payload)) - len(payload)))
    return b"".join(parts)
