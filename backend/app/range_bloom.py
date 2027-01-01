"""Seed a `/range` mountain range from a 1,000 x 1,000 km patch of a v5 `.bloom` save.

Loads the save safely (rejecting legacy pickled `.mbworld` uploads), detects actively
converging (colliding) plate boundaries via `boundary.closing_rate`, renders a flat
equirectangular preview map, and projects any selected 1,000 km square into a
`range_model.MountainRange`.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
import struct
import zlib

import numpy as np
from scipy.spatial import cKDTree

from . import boundary, compute_threads, npz_save, persistence, range_model
from .world import World

# Approximate planetary radius (m) when converting plate angular rates to mm/yr and tangent distances.
PLANET_RADIUS_M = 6_371_000.0
# Minimum closing rate (mm/yr) to highlight a plate boundary as actively colliding.
MIN_COLLISION_MM_PER_YR = 5.0
# Maximum number of convergent boundary markers returned to the picker UI.
MAX_UI_MARKERS = 900
# Patch size matches range_model.SIZE_M (1,000 km x 1,000 km).
HALF_PATCH_M = range_model.SIZE_M * 0.5


@dataclass(frozen=True)
class CollisionCloud:
    """Convergent plate-boundary samples extracted from a `World`."""

    xyz: np.ndarray  # (m, 3) unit-sphere positions
    lat_deg: np.ndarray  # (m,)
    lon_deg: np.ndarray  # (m,)
    closing_mm_per_yr: np.ndarray  # (m,)
    continental: np.ndarray  # (m,) bool
    plate_a: np.ndarray  # (m,) int
    plate_b: np.ndarray  # (m,) int

    def ui_markers(self, max_count: int = MAX_UI_MARKERS) -> list[dict]:
        """Subsampled JSON-ready markers, prioritizing continental collisions."""
        n = len(self.lat_deg)
        if n == 0:
            return []
        order = np.argsort(-self.continental.astype(np.int8) * 1000.0 - self.closing_mm_per_yr)
        if n > max_count:
            idx = order[:max_count]
        else:
            idx = order
        return [
            {
                "lat_deg": round(float(self.lat_deg[i]), 2),
                "lon_deg": round(float(self.lon_deg[i]), 2),
                "closing_mm_per_yr": round(float(self.closing_mm_per_yr[i]), 1),
                "continental": bool(self.continental[i]),
                "plate_a": int(self.plate_a[i]),
                "plate_b": int(self.plate_b[i]),
            }
            for i in idx
        ]


@dataclass
class BloomPreview:
    """In-memory `.bloom` world and its precomputed spatial indices for `/range` patch selection."""

    world: World
    xyz: np.ndarray  # (N, 3)
    elevation_m: np.ndarray  # (N,)
    plate_ids: np.ndarray  # (N,)
    tree: cKDTree
    collisions: CollisionCloud
    map_png: bytes


def _unit_vectors_to_latlon_deg(xyz: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    z = np.clip(xyz[:, 2], -1.0, 1.0)
    lat = np.degrees(np.arcsin(z))
    lon = np.degrees(np.arctan2(xyz[:, 1], xyz[:, 0]))
    return lat, lon


def _latlon_to_enu(lat_deg: float, lon_deg: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Orthonormal (east, north, up) unit vectors on the unit sphere at (lat_deg, lon_deg)."""
    lat = math.radians(lat_deg)
    lon = math.radians(lon_deg)
    clat, slat = math.cos(lat), math.sin(lat)
    clon, slon = math.cos(lon), math.sin(lon)
    up = np.array([clat * clon, clat * slon, slat], dtype=np.float64)
    east = np.array([-slon, clon, 0.0], dtype=np.float64)
    north = np.array([-slat * clon, -slat * slon, clat], dtype=np.float64)
    return east, north, up


def _collect_plate_nodes(world: World) -> tuple[np.ndarray, np.ndarray, np.ndarray, dict[int, np.ndarray]]:
    pts_list: list[np.ndarray] = []
    elev_list: list[np.ndarray] = []
    pid_list: list[np.ndarray] = []
    omegas: dict[int, np.ndarray] = {}
    for plate in world.plates:
        pts, elev = plate.all_points_and_elevation()
        if len(pts) == 0:
            continue
        arr = np.asarray(pts, dtype=np.float64)
        norms = np.linalg.norm(arr, axis=1, keepdims=True)
        arr = arr / np.where(norms < 1e-12, 1.0, norms)
        pts_list.append(arr)
        elev_list.append(np.asarray(elev, dtype=np.float64))
        pid_list.append(np.full(len(arr), int(plate.plate_id), dtype=np.int32))
        omegas[int(plate.plate_id)] = np.asarray(plate.omega, dtype=np.float64)
    if not pts_list:
        raise ValueError("bloom save contains no plate surface nodes")
    return np.vstack(pts_list), np.concatenate(elev_list), np.concatenate(pid_list), omegas


def detect_collisions(
    xyz: np.ndarray,
    elevation_m: np.ndarray,
    plate_ids: np.ndarray,
    omegas: dict[int, np.ndarray],
    tree: cKDTree,
    min_mm_per_yr: float = MIN_COLLISION_MM_PER_YR,
) -> CollisionCloud:
    """Find surface points adjacent to another plate whose relative motion is convergent."""
    k = min(6, len(xyz))
    if k < 2:
        empty_f = np.empty(0, dtype=np.float64)
        empty_i = np.empty(0, dtype=np.int32)
        return CollisionCloud(np.empty((0, 3)), empty_f, empty_f, empty_f, np.empty(0, dtype=bool), empty_i, empty_i)
    _, nn_idx = tree.query(xyz, k=k)
    # Pick the closest neighbor belonging to a different plate.
    diff_mask = plate_ids[nn_idx] != plate_ids[:, None]
    has_cross = diff_mask.any(axis=1)
    rows = np.nonzero(has_cross)[0]
    if len(rows) == 0:
        empty_f = np.empty(0, dtype=np.float64)
        empty_i = np.empty(0, dtype=np.int32)
        return CollisionCloud(np.empty((0, 3)), empty_f, empty_f, empty_f, np.empty(0, dtype=bool), empty_i, empty_i)

    first_col = np.argmax(diff_mask[rows], axis=1)
    other = nn_idx[rows, first_col]
    omega_a = np.array([omegas[int(pid)] for pid in plate_ids[rows]], dtype=np.float64)
    omega_b = np.array([omegas[int(pid)] for pid in plate_ids[other]], dtype=np.float64)
    rate_rad_yr = boundary.closing_rate(xyz[rows], omega_a, omega_b, xyz[other])
    closing_mm_yr = rate_rad_yr * PLANET_RADIUS_M * 1000.0
    keep = closing_mm_yr >= min_mm_per_yr
    sel = rows[keep]
    sel_other = other[keep]
    if len(sel) == 0:
        empty_f = np.empty(0, dtype=np.float64)
        empty_i = np.empty(0, dtype=np.int32)
        return CollisionCloud(np.empty((0, 3)), empty_f, empty_f, empty_f, np.empty(0, dtype=bool), empty_i, empty_i)
    pts = xyz[sel]
    lat, lon = _unit_vectors_to_latlon_deg(pts)
    continental = (elevation_m[sel] > 0.0) & (elevation_m[sel_other] > 0.0)
    return CollisionCloud(
        xyz=pts,
        lat_deg=lat,
        lon_deg=lon,
        closing_mm_per_yr=closing_mm_yr[keep],
        continental=continental,
        plate_a=plate_ids[sel],
        plate_b=plate_ids[sel_other],
    )


def _render_elevation_png(tree: cKDTree, elevation_m: np.ndarray, width: int = 960, height: int = 480) -> bytes:
    """Render a lightweight equirectangular elevation PNG without importing `render_image`."""
    lons = np.linspace(-math.pi, math.pi, width, endpoint=False) + math.pi / width
    lats = np.linspace(math.pi / 2, -math.pi / 2, height, endpoint=False) - math.pi / (2 * height)
    ll, oo = np.meshgrid(lats, lons, indexing="ij")
    xyz = np.stack([np.cos(ll) * np.cos(oo), np.cos(ll) * np.sin(oo), np.sin(ll)], axis=-1).reshape(-1, 3)
    _, idx = tree.query(xyz, k=1)
    elev = elevation_m[idx].reshape((height, width))

    # Simple ocean/land hypsometric ramp so colliding boundaries stand out clearly.
    rgb = np.empty((height, width, 3), dtype=np.uint8)
    ocean = elev < 0.0
    ocean_t = np.clip(-elev / 6000.0, 0.0, 1.0)
    rgb[ocean, 0] = (30 - 20 * ocean_t[ocean]).astype(np.uint8)
    rgb[ocean, 1] = (72 - 44 * ocean_t[ocean]).astype(np.uint8)
    rgb[ocean, 2] = (128 - 58 * ocean_t[ocean]).astype(np.uint8)

    land = ~ocean
    land_t = np.clip(elev / 5000.0, 0.0, 1.0)
    rgb[land, 0] = (54 + 148 * land_t[land]).astype(np.uint8)
    rgb[land, 1] = (108 + 78 * land_t[land]).astype(np.uint8)
    rgb[land, 2] = (62 + 90 * land_t[land]).astype(np.uint8)

    raw = b"".join(b"\x00" + rgb[r].tobytes() for r in range(height))

    def chunk(kind: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(kind + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw, level=6)) + chunk(b"IEND", b"")


@compute_threads.bounded
def load_bloom_preview(data: bytes) -> BloomPreview:
    """Validate and load a v5 `.bloom` file, detecting colliding plates and rendering a map."""
    if not data:
        raise ValueError("empty .bloom file")
    if not npz_save.is_v5(data):
        raise ValueError("not a v5 .bloom save (legacy pickled .mbworld saves are not accepted)")
    try:
        world = persistence.load_world_bytes(data, enforce_size_limits=True)
    except Exception as exc:
        raise ValueError(f"could not load .bloom save: {exc}") from exc

    xyz, elevation_m, plate_ids, omegas = _collect_plate_nodes(world)
    tree = cKDTree(xyz)
    collisions = detect_collisions(xyz, elevation_m, plate_ids, omegas, tree)
    map_png = _render_elevation_png(tree, elevation_m)
    return BloomPreview(
        world=world,
        xyz=xyz,
        elevation_m=elevation_m,
        plate_ids=plate_ids,
        tree=tree,
        collisions=collisions,
        map_png=map_png,
    )


def describe_preview(preview: BloomPreview) -> dict:
    """Summary metadata and convergent boundary markers for the `/range` picker modal."""
    w = preview.world
    return {
        "seed": int(w.seed),
        "elapsed_years": float(w.elapsed_years),
        "plate_count": len(w.plates),
        "surface_gravity_m_s2": float(getattr(w, "surface_gravity_m_s2", 9.81)),
        "collision_count": int(len(preview.collisions.lat_deg)),
        "continental_collision_count": int(preview.collisions.continental.sum()),
        "collisions": preview.collisions.ui_markers(),
    }


def _suture_for_patch(
    collisions: CollisionCloud,
    east: np.ndarray,
    north: np.ndarray,
    up: np.ndarray,
    coarse_n: int,
) -> tuple[np.ndarray, float]:
    """Project colliding points inside the patch into a coarse suture curve (m) and median convergence."""
    size_m = range_model.SIZE_M
    default_suture = np.full(coarse_n, size_m * 0.5, dtype=np.float64)
    if len(collisions.xyz) == 0:
        return default_suture, 20.0
    dx = (collisions.xyz @ east) * PLANET_RADIUS_M
    dy = (collisions.xyz @ north) * PLANET_RADIUS_M
    dz = collisions.xyz @ up
    inside = (dz > 0.0) & (np.abs(dx) <= HALF_PATCH_M * 1.1) & (np.abs(dy) <= HALF_PATCH_M * 1.1)
    if not inside.any():
        return default_suture, 20.0

    px = dx[inside] + HALF_PATCH_M
    py = np.clip(dy[inside] + HALF_PATCH_M, 50_000.0, size_m - 50_000.0)
    rates = collisions.closing_mm_per_yr[inside]
    convergence = float(np.clip(np.median(rates), 0.0, 80.0))

    col_x = (np.arange(coarse_n) + 0.5) * (size_m / coarse_n)
    order = np.argsort(px)
    xs, ys = px[order], py[order]
    # Bin samples into columns that contain data, then linearly interpolate across the full width.
    col_idx = np.clip((xs / size_m * coarse_n).astype(int), 0, coarse_n - 1)
    hit_cols = np.unique(col_idx)
    if len(hit_cols) == 1:
        return np.full(coarse_n, float(np.median(ys)), dtype=np.float64), convergence
    hit_x = col_x[hit_cols]
    hit_y = np.array([float(np.median(ys[col_idx == c])) for c in hit_cols], dtype=np.float64)
    return np.interp(col_x, hit_x, hit_y), convergence


@compute_threads.bounded
def seed_range_from_patch(
    preview: BloomPreview,
    lat_deg: float,
    lon_deg: float,
    resolution_m: int,
) -> range_model.MountainRange:
    """Extract a 1,000 x 1,000 km patch centered at `(lat_deg, lon_deg)` into a `MountainRange`."""
    n = int(range_model.SIZE_M // resolution_m)
    east, north, up = _latlon_to_enu(lat_deg, lon_deg)
    axis = (np.arange(n, dtype=np.float64) + 0.5) * (range_model.SIZE_M / n) - HALF_PATCH_M
    ee, nn = np.meshgrid(axis, axis)  # rows run south->north, cols west->east
    vec = (
        up[None, None, :]
        + (ee / PLANET_RADIUS_M)[:, :, None] * east[None, None, :]
        + (nn / PLANET_RADIUS_M)[:, :, None] * north[None, None, :]
    )
    vec = vec.reshape(-1, 3)
    norms = np.linalg.norm(vec, axis=1, keepdims=True)
    vec /= np.where(norms < 1e-12, 1.0, norms)

    k = min(4, len(preview.xyz))
    dists, idx = preview.tree.query(vec, k=k)
    if k == 1:
        elev = preview.elevation_m[idx]
    else:
        weights = 1.0 / np.maximum(dists, 1e-6) ** 2
        elev = np.sum(preview.elevation_m[idx] * weights, axis=1) / np.sum(weights, axis=1)
    z_grid = elev.reshape((n, n))

    coarse_n = min(range_model.COARSE_N, n)
    suture_y, convergence = _suture_for_patch(preview.collisions, east, north, up, coarse_n)
    w = preview.world
    controls = range_model.RangeControls(
        convergence_mm_per_yr=convergence,
        wind_from_deg=200.0,
        rainfall_m_per_yr=1.0,
        temperature_offset_c=float(np.clip(getattr(w, "temperature_offset_c", 0.0), -15.0, 10.0)),
        latitude_deg=float(np.clip(abs(lat_deg), 0.0, 70.0)),
        surface_gravity_m_s2=float(np.clip(getattr(w, "surface_gravity_m_s2", 9.81), 1.962, 29.43)),
    )
    model = range_model.MountainRange.from_elevation(z_grid, controls=controls, seed=int(w.seed) & 0x7FFFFFFF)
    model.collision.suture_y = suture_y
    return model
