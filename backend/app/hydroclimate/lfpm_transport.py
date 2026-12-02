"""Shared HEALPix LFPM transport from the G2 positive dual stencil (#1088)."""
from dataclasses import dataclass

import astropy.units as units
from astropy_healpix import HEALPix
import numpy as np
from scipy.sparse import coo_matrix, triu
from scipy.spatial import ConvexHull

from ..healpix_faces import FaceWindProjection, _edge_pairs, _xyz
from ..healpix_grid import PLANET_RADIUS_M


def dot(left, right):
    return np.einsum("...i,...i->...", left, right)


def edge_arcs(hp, faces, segments):
    lon, lat = hp.boundaries_lonlat(np.arange(hp.npix), 1)
    pairs = _edge_pairs(_xyz(lon.to_value(units.rad), lat.to_value(units.rad)))
    if not (np.array_equal(pairs[:, 0] // 4, faces.cell_i)
            and np.array_equal(pairs[:, 1] // 4, faces.cell_j)):
        raise ValueError("HEALPix boundary arcs do not match the transport faces")
    for start in range(0, len(pairs), 4096):
        sl = slice(start, start + 4096)
        lon, lat = hp.boundaries_lonlat(faces.cell_i[sl], segments)
        xyz = _xyz(lon.to_value(units.rad), lat.to_value(units.rad))
        offsets = (pairs[sl, :1] % 4) * segments + np.arange(segments + 1)
        yield sl, xyz[np.arange(xyz.shape[0])[:, None], offsets % (4 * segments)]


def tangent_stencil(grid, faces, sl):
    i, j = faces.cell_i[sl], faces.cell_j[sl]
    ids = np.column_stack((i, j, grid.neighbours[i], grid.neighbours[j]))
    ids = np.where(ids >= 0, ids, i[:, None])
    normal, mid = faces.normal_xyz[sl], faces.midpoint_xyz[sl]
    tangent = np.cross(mid, normal)
    # Work at the resolution scale to condition the quadratic fit.
    scale = grid.nside
    local = grid.world_xyz[ids]
    x, y = scale * dot(local, normal[:, None]), scale * dot(local, tangent[:, None])
    design = np.stack((np.ones_like(x), x, y, x*x, x*y, y*y), axis=-1)
    return ids, np.linalg.pinv(design), normal, tangent


def quadrature(arc, normal, tangent, scale):
    left, right = arc[:, :-1], arc[:, 1:]
    cross = np.cross(left, right)
    norm = np.linalg.norm(cross, axis=-1)
    angle = np.arctan2(norm, dot(left, right))
    conormal = cross * (angle / norm)[..., None]
    conormal *= np.where(dot(conormal.sum(axis=1), normal) >= 0, 1, -1)[:, None, None]
    midpoint = left + right
    midpoint /= np.linalg.norm(midpoint, axis=-1)[..., None]
    x, y = scale * dot(midpoint, normal[:, None]), scale * dot(midpoint, tangent[:, None])
    return x, y, conormal


def cotangent_edges(xyz):
    a, b, c = ConvexHull(xyz).simplices.T
    i = np.r_[a, b, c]
    j = np.r_[b, c, a]
    opposite = np.r_[c, a, b]
    v = xyz[i] - xyz[opposite]
    w = xyz[j] - xyz[opposite]
    data = 0.5 * dot(v, w) / np.linalg.norm(np.cross(v, w), axis=1)
    size = (len(xyz),) * 2
    symmetric = coo_matrix((np.r_[data, data], (np.r_[i, j], np.r_[j, i])), shape=size).tocsr()
    edges = triu(symmetric, 1).tocoo()
    if edges.data.min() < -1e-11:
        raise ValueError("Delaunay dual has a negative conductance above roundoff")
    keep = edges.data > 0.0
    return np.column_stack((edges.row[keep], edges.col[keep])), edges.data[keep]


def curved_wind(grid, faces, east, north):
    hp = HEALPix(nside=grid.nside, order="nested")
    all_ids, all_weights = [], []
    for sl, arc in edge_arcs(hp, faces, 4):
        ids, inverse, normal, tangent = tangent_stencil(grid, faces, sl)
        x, y, conormal = quadrature(arc, normal, tangent, grid.nside)
        basis = np.stack((np.ones_like(x), x, y, x*x, x*y, y*y), axis=-1)
        integrals = np.einsum("fsk,fsd->fkd", basis, conormal)
        xyz_weight = np.swapaxes(inverse, 1, 2) @ integrals
        # The segment integral times radius is volumetric transport per unit
        # column. Divide by pixel area here so rates can go straight to Rust.
        xyz_weight *= PLANET_RADIUS_M / grid.pixel_area_m2
        all_ids.append(ids)
        local = np.stack((dot(xyz_weight, east[ids]), dot(xyz_weight, north[ids])), axis=-1)
        all_weights.append(local.reshape(len(ids), -1))
    return FaceWindProjection(np.concatenate(all_ids).astype(np.int64, copy=False),
                              np.concatenate(all_weights), grid.npix)


@dataclass(frozen=True)
class DualTransport:
    pairs: np.ndarray
    diffusion: np.ndarray
    adv_indices: np.ndarray
    wind: FaceWindProjection

    def rates(self, east, north, diffusivity):
        rates = self.diffusion * (0.5 * (diffusivity[self.pairs[:, 0]] + diffusivity[self.pairs[:, 1]]))
        velocity = self.wind.apply(east, north)
        forward = rates.copy()
        reverse = rates.copy()
        forward[self.adv_indices] += np.maximum(velocity, 0)
        reverse[self.adv_indices] += np.maximum(-velocity, 0)
        return np.column_stack((forward, reverse))


def prepare_dual_transport(grid, faces, east=None, north=None):
    if east is None:
        east, north = grid.east, grid.north
    d_pairs, weights = cotangent_edges(grid.world_xyz)
    a_pairs = np.column_stack((faces.cell_i, faces.cell_j))
    indices = np.concatenate((a_pairs, d_pairs))
    pairs, inverse = np.unique(indices, axis=0, return_inverse=True)
    split = len(a_pairs)
    diffusion = np.zeros(len(pairs))
    diffusion[inverse[split:]] = weights / grid.pixel_area_m2
    wind = curved_wind(grid, faces, east, north)
    for array in (pairs, diffusion, inverse, wind.pairs, wind.coefficients):
        array.flags.writeable = False
    return DualTransport(pairs, diffusion, inverse[:split], wind)


def outward(n, pairs, flux):
    i, j = pairs.T
    return np.bincount(i, flux, minlength=n) - np.bincount(j, flux, minlength=n)


def balance(n, pairs, rates, field):
    i, j = pairs.T
    flux = rates[:, 0] * field[i] - rates[:, 1] * field[j]
    return outward(n, pairs, flux)
