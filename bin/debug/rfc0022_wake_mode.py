#!/usr/bin/env python3
"""Check a prescribed spherical wake mode against its parabolic healing length.

Usage: backend/.venv/bin/python bin/debug/rfc0022_wake_mode.py --out analysis/issue1088/wake-mode.json
Solid rotation leaves any zonal tracer unchanged analytically. Under uniform
diffusion, a zonal Legendre mode P_l(z) decays at D*l*(l+1)/R^2. At the equator
this corresponds to L_heal = Ly^2/(pi^2 Ld) with Ly = pi*R/sqrt(l*(l+1)).
The test separates lateral smoothing from the LFPM reactions and ridge shape.
"""
import argparse
import json
from pathlib import Path
import sys

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.linalg import expm_multiply
from scipy.special import eval_legendre

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
from app.healpix_faces import build_transport_faces  # noqa: E402
from app.healpix_grid import PLANET_RADIUS_M, build  # noqa: E402
from app.hydroclimate.fluid_dynamics_healpix import gradient  # noqa: E402
from rfc0022_dual_transport import outward, prepare  # noqa: E402


def limited_transport(grid, faces, graph, local_u, local_v, diffusivity, horizon, wave):
    speed = graph.wind.apply(local_u, local_v)
    i, j = faces.cell_i, faces.cell_j
    donor = np.where(speed >= 0, i, j)
    delta = (faces.midpoint_xyz - grid.world_xyz[donor]) * PLANET_RADIUS_M
    east = np.sum(delta * grid.east[donor], axis=1)
    north = np.sum(delta * grid.north[donor], axis=1)
    a, b = graph.pairs.T
    diffusion = graph.diffusion * diffusivity
    n = grid.npix
    neighbor = np.where(grid.neighbour_valid, grid.neighbours, np.arange(n)[:, None])
    a_pairs = np.column_stack((i, j))
    outgoing = (np.bincount(i, np.maximum(speed, 0), minlength=n)
                + np.bincount(j, np.maximum(-speed, 0), minlength=n)
                + np.bincount(a, diffusion, minlength=n)
                + np.bincount(b, diffusion, minlength=n))
    steps = int(np.ceil(horizon * outgoing.max() / 0.3))
    dt = horizon / steps

    def tendency(water):
        gx, gy = gradient(water, grid)
        cell = water[donor]
        adjacent = water[neighbor]
        lo = np.minimum(cell, adjacent.min(axis=1)[donor])
        hi = np.maximum(cell, adjacent.max(axis=1)[donor])
        reconstructed = np.clip(cell + gx[donor] * east + gy[donor] * north, lo, hi)
        return (-outward(n, graph.pairs, diffusion * (water[a] - water[b]))
                - outward(n, a_pairs, speed * reconstructed))

    water, flat = 1 + 0.5 * wave, np.ones_like(wave)
    initial_mass = water.mean()
    for _ in range(steps):
        for value in (water, flat):
            mid = value + dt * tendency(value)
            value[:] = 0.5 * (value + mid + dt * tendency(mid))
    amplitude = float(2 * np.dot(water - flat, wave) / np.dot(wave, wave))
    return {"amplitude_at_healing_length": amplitude, "fitted_length_m": float(-10 * horizon / np.log(amplitude)),
            "positive": bool(water.min() >= 0), "relative_mass_change": float(abs(water.mean()/initial_mass - 1)),
            "substeps": steps}


def measure(nside, degree):
    grid = build(nside)
    faces = build_transport_faces(nside)
    graph = prepare(grid, faces)
    radius = PLANET_RADIUS_M
    wind, dispersion = 10., 25000.
    diffusivity = dispersion * wind
    decay_s = radius**2 / (diffusivity * degree * (degree + 1))
    wave = eval_legendre(degree, grid.world_xyz[:, 2])
    wave -= wave.mean()
    warm = 1 + 0.5 * wave
    u_xyz = np.cross([0., 0., wind], grid.world_xyz)
    local_u = np.sum(u_xyz * grid.east, axis=1)
    local_v = np.sum(u_xyz * grid.north, axis=1)
    results = {}
    for label, u, v in (("diffusion", 0 * local_u, 0 * local_v), ("advection_and_diffusion", local_u, local_v)):
        rate = graph.rates(u, v, np.full(grid.npix, diffusivity))
        i, j = graph.pairs.T
        a, b = rate.T
        generator = coo_matrix((np.r_[-a, b, a, -b], (np.r_[i,i,j,j], np.r_[i,j,i,j])),
                               shape=(grid.npix,)*2).tocsr()
        end = expm_multiply(generator * decay_s, warm)
        flat = expm_multiply(generator * decay_s, np.ones_like(warm))
        amp = float(2 * np.dot(end - flat, wave) / np.dot(wave, wave))
        length_m = float(-wind * decay_s / np.log(amp))
        results[label] = {"amplitude_at_healing_length": amp, "fitted_length_m": length_m,
                          "positive": bool(end.min() >= 0), "relative_mass_change": float(abs(end.mean()/warm.mean()-1))}
    results["limited_advection_and_diffusion"] = limited_transport(
        grid, faces, graph, local_u, local_v, diffusivity, decay_s, wave,
    )
    return {"analytic_length_m": wind * decay_s, "results": results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    data = {nside: measure(nside, 36) for nside in (32, 64, 128)}
    args.out.write_text(json.dumps(data, indent=2) + "\n")


if __name__ == "__main__":
    main()
