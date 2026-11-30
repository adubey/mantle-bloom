"""Finite-volume edge geometry for nested HEALPix cells (#1088).

Lengths approximate curved boundaries by spherical segments. Normals are tangent at
edge midpoints and point from cell_i to cell_j; distances join cell centers.
"""
from dataclasses import dataclass

import astropy.units as u
from astropy_healpix import HEALPix
import numpy as np

from .healpix_grid import PLANET_RADIUS_M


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


def build_transport_faces(nside: int, segments_per_edge: int = 8) -> HealpixFaces:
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
    length = PLANET_RADIUS_M * np.sum(np.arctan2(cross, dot), axis=1)
    middle = segments_per_edge // 2
    midpoint = arc[:, middle]
    tangent = arc[:, middle + 1] - arc[:, middle - 1]
    tangent -= np.sum(tangent * midpoint, axis=1)[:, None] * midpoint
    normal = _unit(np.cross(midpoint, tangent))
    lon_c, lat_c = hp.healpix_to_lonlat(indices)
    centers = _xyz(lon_c.to_value(u.rad), lat_c.to_value(u.rad))
    direction = centers[j] - centers[i]
    normal *= np.where(np.sum(normal * direction, axis=1) >= 0, 1, -1)[:, None]
    distance = PLANET_RADIUS_M * np.arctan2(np.linalg.norm(np.cross(centers[i], centers[j]), axis=1), np.sum(centers[i] * centers[j], axis=1))
    return HealpixFaces(nside, i, j, length, midpoint, normal, distance, segments_per_edge)
