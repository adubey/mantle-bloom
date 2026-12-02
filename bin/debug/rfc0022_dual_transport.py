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

import numpy as np
from scipy.sparse import coo_matrix, csr_matrix

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
from app.healpix_faces import build_transport_faces  # noqa: E402
from app.healpix_grid import build, PLANET_RADIUS_M  # noqa: E402
from app.hydroclimate.lfpm_transport import (DualTransport, balance as balance, dot,
                                            outward, prepare_dual_transport)  # noqa: E402
from rfc0022_transport import error_metrics  # noqa: E402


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
class RoutedDualTransport(DualTransport):
    two_face_count: int
    routes: csr_matrix


def prepare(grid, faces, east=None, north=None):
    graph = prepare_dual_transport(grid, faces, east, north)
    adjacent = np.column_stack((faces.cell_i, faces.cell_j))
    routes, count = face_routes(grid.npix, adjacent, graph.pairs)
    return RoutedDualTransport(graph.pairs, graph.diffusion, graph.adv_indices, graph.wind, count, routes)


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
