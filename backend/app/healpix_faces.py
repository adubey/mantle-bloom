"""Finite-volume edge geometry for nested HEALPix cells (#1088).

Lengths approximate curved boundaries by spherical segments. Normals are tangent at
edge midpoints and point from cell_i to cell_j; distances join cell centers.
"""
from dataclasses import dataclass
import os

import astropy.units as u
from astropy_healpix import HEALPix
import numpy as np

from .healpix_grid import PLANET_RADIUS_M

try:
    if os.environ.get("MANTLE_BLOOM_DISABLE_RUST") == "1":
        raise ImportError
    from mantle_bloom_rust import project_face_wind_rs
except ImportError:
    project_face_wind_rs = None


@dataclass(frozen=True)
class HealpixFaces:
    nside: int
    cell_i: np.ndarray
    cell_j: np.ndarray
    length_m: np.ndarray
    midpoint_xyz: np.ndarray
    normal_xyz: np.ndarray
    distance_m: np.ndarray
    segments_per_edge: int
    planet_radius_m: float = PLANET_RADIUS_M


def _xyz(lon, lat):
    c = np.cos(lat)
    return np.stack((c * np.cos(lon), c * np.sin(lon), np.sin(lat)), axis=-1)


def _unit(x):
    return x / np.linalg.norm(x, axis=-1, keepdims=True)


def _edge_pairs(corners):
    # A quantized pair of 3D endpoints matches seams and poles without longitude ambiguity.
    endpoints = np.rint(corners * 1e10).astype(np.int64)
    first = endpoints.reshape(-1, 3)
    second = np.roll(endpoints, -1, axis=1).reshape(-1, 3)
    swap = (first[:, 0] > second[:, 0]) | ((first[:, 0] == second[:, 0]) & (first[:, 1] > second[:, 1])) | ((first[:, 0] == second[:, 0]) & (first[:, 1] == second[:, 1]) & (first[:, 2] > second[:, 2]))
    key = np.column_stack((np.where(swap[:, None], second, first), np.where(swap[:, None], first, second)))
    order = np.lexsort(tuple(key[:, k] for k in range(5, -1, -1)))
    ordered = key[order]
    if len(order) % 2 or not np.all(ordered[::2] == ordered[1::2]):
        raise ValueError('HEALPix boundaries did not form reciprocal edge pairs')
    if np.any(np.all(ordered[1:-1:2] == ordered[2::2], axis=1)):
        raise ValueError('HEALPix edge has more than two incident cells')
    pairs = order.reshape(-1, 2)
    if np.any(pairs[:, 0] // 4 == pairs[:, 1] // 4):
        raise ValueError('HEALPix edge paired with its own cell')
    swap = pairs[:, 0] // 4 > pairs[:, 1] // 4
    pairs[swap] = pairs[swap, ::-1]
    return pairs


def build_transport_faces(
    nside: int, segments_per_edge: int = 8, planet_radius_m: float = PLANET_RADIUS_M,
) -> HealpixFaces:
    """Build unique edges; use an even number of boundary segments for midpoint normals."""
    if nside < 1 or nside & (nside - 1):
        raise ValueError('nside must be a positive power of two')
    if segments_per_edge < 2 or segments_per_edge % 2:
        raise ValueError('segments_per_edge must be a positive even number')
    hp = HEALPix(nside=nside, order='nested')
    indices = np.arange(hp.npix)
    lon, lat = hp.boundaries_lonlat(indices, segments_per_edge)
    points = _xyz(lon.to_value(u.rad), lat.to_value(u.rad))
    pairs = _edge_pairs(points[:, ::segments_per_edge])
    i, j = pairs[:, 0] // 4, pairs[:, 1] // 4
    edge = pairs[:, 0] % 4
    offsets = edge[:, None] * segments_per_edge + np.arange(segments_per_edge + 1)
    arc = points[i[:, None], offsets % (4 * segments_per_edge)]
    cross = np.linalg.norm(np.cross(arc[:, :-1], arc[:, 1:]), axis=-1)
    dot = np.sum(arc[:, :-1] * arc[:, 1:], axis=-1)
    length = planet_radius_m * np.sum(np.arctan2(cross, dot), axis=1)
    middle = segments_per_edge // 2
    midpoint = arc[:, middle]
    tangent = arc[:, middle + 1] - arc[:, middle - 1]
    tangent -= np.sum(tangent * midpoint, axis=1)[:, None] * midpoint
    normal = _unit(np.cross(midpoint, tangent))
    lon_c, lat_c = hp.healpix_to_lonlat(indices)
    centers = _xyz(lon_c.to_value(u.rad), lat_c.to_value(u.rad))
    direction = centers[j] - centers[i]
    normal *= np.where(np.sum(normal * direction, axis=1) >= 0, 1, -1)[:, None]
    distance = planet_radius_m * np.arctan2(
        np.linalg.norm(np.cross(centers[i], centers[j]), axis=1),
        np.sum(centers[i] * centers[j], axis=1),
    )
    return HealpixFaces(
        nside, i, j, length, midpoint, normal, distance, segments_per_edge,
        planet_radius_m=float(planet_radius_m),
    )


def face_normal_wind(faces: HealpixFaces, center_xyz: np.ndarray, east: np.ndarray,
                     north: np.ndarray, wind_east: np.ndarray, wind_north: np.ndarray) -> np.ndarray:
    """Parallel-transport cell winds to edge midpoint and average; return oriented m/s.

    Components use the input grid's local tangent basis. The unique value belongs to
    cell_i -> cell_j, so callers use the same value with opposite signs in two cells.
    """
    n = 12 * faces.nside**2
    if any(np.shape(a) != (n, 3) for a in (center_xyz, east, north)):
        raise ValueError('invalid grid vector shape')
    if np.shape(wind_east) != (n,) or np.shape(wind_north) != (n,):
        raise ValueError('invalid wind shape')
    if not all(np.isfinite(a).all() for a in (center_xyz, east, north, wind_east, wind_north)):
        raise ValueError('nonfinite wind or basis')
    velocity = wind_east[:, None] * east + wind_north[:, None] * north
    midpoint = faces.midpoint_xyz
    transported = []
    for cell in (faces.cell_i, faces.cell_j):
        origin, vector = center_xyz[cell], velocity[cell]
        # Parallel transport along the unique short great-circle arc to the midpoint.
        scale = np.sum(vector * midpoint, axis=1) / (1 + np.sum(origin * midpoint, axis=1))
        transported.append(vector - scale[:, None] * (origin + midpoint))
    return np.sum(0.5 * (transported[0] + transported[1]) * faces.normal_xyz, axis=1)


@dataclass(frozen=True)
class FaceWindProjection:
    """Cached coefficients for projecting local cell winds to common edge midpoints."""

    pairs: np.ndarray
    coefficients: np.ndarray
    npix: int

    def apply(self, east_m_s: np.ndarray, north_m_s: np.ndarray) -> np.ndarray:
        east = np.ascontiguousarray(east_m_s, dtype=np.float64)
        north = np.ascontiguousarray(north_m_s, dtype=np.float64)
        if east.shape != (self.npix,) or north.shape != (self.npix,):
            raise ValueError("invalid wind shape")
        if project_face_wind_rs is not None:
            return project_face_wind_rs(self.pairs, self.coefficients, east, north)
        if not np.isfinite(east).all() or not np.isfinite(north).all():
            raise ValueError("nonfinite wind")
        # Curved LFPM faces integrate a wider stencil than the two-cell midpoint fit.
        if np.any(self.pairs < 0) or np.any(self.pairs >= self.npix):
            raise ValueError("HEALPix face index outside wind field")
        velocity = np.zeros(len(self.pairs))
        for slot, cells in enumerate(self.pairs.T):
            velocity += (self.coefficients[:, 2 * slot] * east[cells]
                         + self.coefficients[:, 2 * slot + 1] * north[cells])
        if not np.isfinite(velocity).all():
            raise ValueError("nonfinite HEALPix face velocity")
        return velocity


def prepare_face_wind(faces: HealpixFaces, center_xyz: np.ndarray,
                      east: np.ndarray, north: np.ndarray) -> FaceWindProjection:
    """Precompute the linear projection for static geometry and tangent bases."""
    n = 12 * faces.nside**2
    if any(a.shape != (n, 3) or not np.isfinite(a).all() for a in (center_xyz, east, north)):
        raise ValueError("invalid grid basis")
    midpoint, normal = faces.midpoint_xyz, faces.normal_xyz
    weights = []
    for cell in (faces.cell_i, faces.cell_j):
        # Move the parallel transport into the dot-product weights. Each season
        # then needs only two components from each of the two incident cells.
        origin = center_xyz[cell]
        scale = np.sum((origin + midpoint) * normal, axis=1) / (1 + np.sum(origin * midpoint, axis=1))
        direction = 0.5 * (normal - scale[:, None] * midpoint)
        weights.extend(np.sum(basis[cell] * direction, axis=1) for basis in (east, north))
    return FaceWindProjection(np.column_stack((faces.cell_i, faces.cell_j)).astype(np.int64, copy=False),
                              np.column_stack(weights), n)
