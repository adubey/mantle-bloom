#!/usr/bin/env python3
"""Compare shared multipoint diffusion and advection fluxes with analytic spherical fields.

Usage: backend/.venv/bin/python bin/debug/rfc0022_multipoint.py --out analysis/issue1088/multipoint.json
Reconstructs a quadratic polynomial on the tangent plane at each shared edge.
No world inputs are used. The fit has signed coefficients, so this diagnostic
does not establish positivity or propose replacing the positive Rust operator.
"""
import argparse
import json
from pathlib import Path
import sys

import astropy.units as units
from astropy_healpix import HEALPix
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
from app.healpix_faces import _edge_pairs, _xyz, build_transport_faces  # noqa: E402
from app.healpix_grid import build  # noqa: E402
from rfc0022_transport import error_metrics  # noqa: E402


def dot(left, right):
    return np.einsum("...i,...i->...", left, right)


def edge_arcs(hp, faces, segments):
    lon, lat = hp.boundaries_lonlat(np.arange(hp.npix), 1)
    pairs = _edge_pairs(_xyz(lon.to_value(units.rad), lat.to_value(units.rad)))
    np.testing.assert_array_equal(pairs[:, 0] // 4, faces.cell_i)
    np.testing.assert_array_equal(pairs[:, 1] // 4, faces.cell_j)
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


def diffusive_flux(x, y, conormal, normal, tangent, coefficients, scale):
    _, gx, gy, xx, xy, yy = coefficients.transpose((1, 0, 2))
    # The discrete conormal is tangent at the quadrature point, so dotting it
    # with the ambient polynomial gradient also projects that gradient.
    grad_x = scale * (gx[:, None] + 2 * xx[:, None] * x[..., None] + xy[:, None] * y[..., None])
    grad_y = scale * (gy[:, None] + xy[:, None] * x[..., None] + 2 * yy[:, None] * y[..., None])
    flux = grad_x * dot(conormal, normal[:, None])[..., None] + grad_y * dot(conormal, tangent[:, None])[..., None]
    return -flux.sum(axis=1)


def advective_flux(x, y, conormal, coefficients):
    basis = np.stack((np.ones_like(x), x, y, x*x, x*y, y*y), axis=-1)
    return dot(basis @ coefficients, conormal).sum(axis=1)


def diagnose(nside):
    hp = HEALPix(nside=nside, order="nested")
    grid = build(nside)
    faces = build_transport_faces(nside)
    xyz = grid.world_xyz
    first = xyz @ np.array([0.3, -0.4, 0.7])
    second = xyz[:, 0] * xyz[:, 2]
    wind = np.cross([0.2, 0.9, 0.4], xyz)
    flux_xyz = wind * (1 + first[:, None])
    values = np.column_stack((first, second, flux_xyz))
    expected_adv = wind @ np.array([0.3, -0.4, 0.7])
    results = {}
    for segments in (4, 16):
        balance = np.zeros((grid.npix, 3))
        for sl, arc in edge_arcs(hp, faces, segments):
            ids, inverse, normal, tangent = tangent_stencil(grid, faces, sl)
            coefficients = inverse @ values[ids]
            x, y, conormal = quadrature(arc, normal, tangent, nside)
            diff = diffusive_flux(x, y, conormal, normal, tangent, coefficients[:, :, :2], nside)
            adv = advective_flux(x, y, conormal, coefficients[:, :, 2:])
            flux = np.column_stack((diff, adv))
            np.add.at(balance, faces.cell_i[sl], flux)
            np.add.at(balance, faces.cell_j[sl], -flux)
        numeric = balance * grid.npix / (4 * np.pi)
        results[segments] = {f"degree_{k}": error_metrics(grid, numeric[:, k-1] - term)
                             for k, term in enumerate((2 * first, 6 * second), 1)}
        results[segments]["advection"] = error_metrics(grid, numeric[:, 2] - expected_adv)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    results = {}
    for nside in (32, 64, 128):
        results[nside] = diagnose(nside)
        print(nside, results[nside], flush=True)
    args.out.write_text(json.dumps(results, indent=2) + "\n")


if __name__ == "__main__":
    main()
