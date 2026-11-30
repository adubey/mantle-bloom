#!/usr/bin/env python3
"""Measure positive diffusion and upwind advection on HEALPix (#1088).

Usage: backend/.venv/bin/python bin/debug/rfc0022_dual_transport.py --out analysis/issue1088/dual-transport.json
Diffusion uses cotangents on the Delaunay dual of the same cell centers.
Advection uses pointwise upwinding of a shared wind integral on the physical
curved faces. All cell budgets still use HEALPix equal areas.
"""
import argparse
from dataclasses import dataclass
import json
from pathlib import Path
import sys
import time

from astropy_healpix import HEALPix
import numpy as np
from scipy.sparse import coo_matrix, triu
from scipy.spatial import ConvexHull

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
from app.healpix_faces import build_transport_faces, FaceWindProjection  # noqa: E402
from app.healpix_grid import build, PLANET_RADIUS_M  # noqa: E402
from rfc0022_multipoint import dot, edge_arcs, quadrature, tangent_stencil  # noqa: E402
from rfc0022_transport import error_metrics  # noqa: E402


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


def face_routes(n, adjacent, links):
    """Each added link has two physical edges and an internal cancelling balance."""
    key = adjacent[:, 0] * n + adjacent[:, 1]
    order = np.argsort(key)
    direct = np.isin(links[:, 0] * n + links[:, 1], key)
    a, b = links[~direct].T
    source = np.r_[adjacent[:, 0], adjacent[:, 1]]
    target = np.r_[adjacent[:, 1], adjacent[:, 0]]
    neighbors = target[np.argsort(source, kind="stable")].reshape(n, 4)
    shared = neighbors[a, :, None] == neighbors[b, None, :]
    if not np.all(shared.any(axis=(1, 2))):
        raise ValueError("Diffusion link does not have a two-face path")
    middle = neighbors[a, shared.any(axis=2).argmax(axis=1)]
    start = np.r_[links[direct, 0], a, middle]
    end = np.r_[links[direct, 1], middle, b]
    oriented_key = np.minimum(start, end) * n + np.maximum(start, end)
    rows = order[np.searchsorted(key[order], oriented_key)]
    cols = np.r_[np.flatnonzero(direct), np.flatnonzero(~direct), np.flatnonzero(~direct)]
    direction = np.where(start < end, 1, -1)
    routes = coo_matrix((direction, (rows, cols)), shape=(len(adjacent), len(links))).tocsr()
    return routes, len(a)


@dataclass(frozen=True)
class DualTransport:
    pairs: np.ndarray
    diffusion: np.ndarray
    adv_indices: np.ndarray
    wind: FaceWindProjection
    two_face_count: int
    routes: object

    def rates(self, east, north, diffusivity):
        rates = self.diffusion * (0.5 * (diffusivity[self.pairs[:, 0]] + diffusivity[self.pairs[:, 1]]))
        velocity = self.wind.apply(east, north)
        forward = rates.copy()
        reverse = rates.copy()
        forward[self.adv_indices] += np.maximum(velocity, 0)
        reverse[self.adv_indices] += np.maximum(-velocity, 0)
        return np.column_stack((forward, reverse))


def prepare(grid, faces, east=None, north=None):
    if east is None:
        east, north = grid.east, grid.north
    d_pairs, weights = cotangent_edges(grid.world_xyz)
    a_pairs = np.column_stack((faces.cell_i, faces.cell_j))
    indices = np.concatenate((a_pairs, d_pairs))
    pairs, inverse = np.unique(indices, axis=0, return_inverse=True)
    split = len(a_pairs)
    diffusion = np.zeros(len(pairs))
    diffusion[inverse[split:]] = weights / grid.pixel_area_m2
    routes, count = face_routes(grid.npix, a_pairs, pairs)
    return DualTransport(pairs, diffusion, inverse[:split], curved_wind(grid, faces, east, north), count, routes)


def outward(n, pairs, flux):
    i, j = pairs.T
    return np.bincount(i, flux, minlength=n) - np.bincount(j, flux, minlength=n)


def balance(n, pairs, rates, field):
    i, j = pairs.T
    flux = rates[:, 0] * field[i] - rates[:, 1] * field[j]
    return outward(n, pairs, flux)


def diagnose(nside):
    start = time.perf_counter()
    grid = build(nside)
    faces = build_transport_faces(nside)
    transport = prepare(grid, faces)
    setup_s = time.perf_counter() - start
    xyz = grid.world_xyz
    tilt = np.array([0.3, -0.4, 0.7])
    first, second = xyz @ tilt, xyz[:, 0] * xyz[:, 2]
    wind = np.cross([0.2, 0.9, 0.4], xyz)
    zero = np.zeros(grid.npix)
    diffusion = transport.rates(zero, zero, np.ones(grid.npix))
    advection = transport.rates(dot(wind, grid.east), dot(wind, grid.north), zero)
    result = {"static_setup_s": setup_s, "two_face_links": transport.two_face_count,
              "total_links": len(transport.pairs)}
    for field, value, expected, scale in (
        ("diffusion_1", first, 2 * first, PLANET_RADIUS_M**2),
        ("diffusion_2", second, 6 * second, PLANET_RADIUS_M**2),
        ("advection", 1 + first, wind @ tilt, PLANET_RADIUS_M),
        ("constant_diffusion", 1 + zero, zero, PLANET_RADIUS_M**2),
        ("constant_advection", 1 + zero, zero, PLANET_RADIUS_M),
    ):
        rates = advection if "advection" in field else diffusion
        i, j = transport.pairs.T
        flux = (rates[:, 0] * value[i] - rates[:, 1] * value[j]) * scale
        actual = outward(grid.npix, transport.pairs, flux)
        physical = outward(grid.npix, np.column_stack((faces.cell_i, faces.cell_j)), transport.routes @ flux)
        result[field] = error_metrics(grid, actual - expected)
        result[field]["transport_sum"] = float(np.sum(actual))
        result[field]["routed_max_difference"] = float(np.max(abs(physical - actual)))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    data = {}
    for nside in (32, 64, 128):
        data[nside] = diagnose(nside)
        print(nside, data[nside], flush=True)
    args.out.write_text(json.dumps(data, indent=2) + "\n")


if __name__ == "__main__":
    main()
