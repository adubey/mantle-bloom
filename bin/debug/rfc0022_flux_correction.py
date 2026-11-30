#!/usr/bin/env python3
"""Probe positivity and residuals of a conservative curved-edge LFPM correction.

Usage: backend/.venv/bin/python bin/debug/rfc0022_flux_correction.py --out analysis/issue1088/flux-correction.json
The base operator is upwind plus two-point diffusion. Freeze the multipoint
correction as a nonnegative transfer rate in the direction of the correction.
Record residuals of the original signed operator to distinguish convergence
from activation of the donor floor and rate bound.
"""
import argparse
import json
from pathlib import Path
import sys

from astropy_healpix import HEALPix
import numpy as np
from scipy.sparse import coo_matrix

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
from app.healpix_faces import build_transport_faces, prepare_face_wind  # noqa: E402
from app.healpix_grid import PLANET_RADIUS_M, build  # noqa: E402
from app.hydroclimate.lfpm_reference import solve_lfpm_matrix  # noqa: E402
from rfc0022_multipoint import diffusive_flux, dot, edge_arcs, quadrature, tangent_stencil  # noqa: E402


def face_matrices(grid, faces, wind, diffusivity):
    hp = HEALPix(nside=grid.nside, order="nested")
    batches = []
    for sl, arc in edge_arcs(hp, faces, 16):
        ids, inverse, normal, tangent = tangent_stencil(grid, faces, sl)
        x, y, conormal = quadrature(arc, normal, tangent, grid.nside)
        diffusion = diffusive_flux(x, y, conormal, normal, tangent, inverse, grid.nside)
        basis = np.stack((np.ones_like(x), x, y, x*x, x*y, y*y), axis=-1)
        adv_weight = np.einsum("fsk,fsd->fkd", basis, conormal)
        advection = dot(np.swapaxes(inverse, 1, 2) @ adv_weight, wind[ids])
        coeff = (advection * PLANET_RADIUS_M + diffusivity * diffusion) / grid.pixel_area_m2
        batches.append((np.broadcast_to(np.arange(sl.start, sl.start + len(ids))[:, None], ids.shape), ids, coeff))
    rows, columns, data = (np.concatenate([b[k].ravel() for b in batches]) for k in range(3))
    shape = len(faces.cell_i), grid.npix
    high = coo_matrix((data, (rows, columns)), shape=shape).tocsr()
    projection = prepare_face_wind(faces, grid.world_xyz, grid.east, grid.north)
    speed = projection.apply(dot(wind, grid.east), dot(wind, grid.north))
    adv = faces.length_m * speed / grid.pixel_area_m2
    conductance = faces.length_m * diffusivity / (faces.distance_m * grid.pixel_area_m2)
    forward = np.maximum(adv, 0) + conductance
    reverse = np.maximum(-adv, 0) + conductance
    return high, forward, reverse


def incidence(grid, pairs):
    i, j = pairs.T
    e = np.arange(len(i))
    return coo_matrix((np.r_[np.ones(len(e)), -np.ones(len(e))], (np.r_[i, j], np.r_[e, e])),
                      shape=(grid.npix, len(i))).tocsr()


def difference(pairs, forward, reverse, n):
    e = np.arange(len(forward))
    return coo_matrix((np.r_[forward, -reverse], (np.r_[e, e], np.r_[pairs[:, 0], pairs[:, 1]])),
                      shape=(len(e), n)).tocsr()


def reaction_solve(trans_v, trans_c, beta, recycling, evap, saturation):
    result = solve_lfpm_matrix(trans_v, beta, 1500, 1500, recycling=recycling,
                                  evap_rate_s=evap, saturation_kg_m2=saturation, cloud_transport=trans_c)
    return np.column_stack((result.vapor_kg_m2, result.cloud_kg_m2))


def residual(transport, water, beta, recycling, evap, saturation):
    vapor, cloud = water.T
    condensation = (vapor - beta * cloud) / 1500
    fallout = cloud / 1500
    source = evap * np.maximum(saturation - vapor, 0)
    r = transport @ water + np.column_stack((condensation - recycling * fallout - source,
                                               fallout - condensation))
    return float(np.linalg.norm(r) / np.linalg.norm(source))


def freeze(faces, rates, water, correction, cap):
    i, j = faces.cell_i, faces.cell_j
    forward, reverse = rates
    # A donor with little water can still receive flux in the linear solve.
    # Bound its extra rate to prevent division by zero and runaway stiffness.
    floor = 1e-12 * max(water.max(), 1.0)
    add_forward = np.maximum(correction, 0) / np.maximum(water[i], floor)
    add_reverse = np.maximum(-correction, 0) / np.maximum(water[j], floor)
    limit = cap * (forward + reverse)
    f = forward + np.minimum(limit, add_forward)
    r = reverse + np.minimum(limit, add_reverse)
    return difference(np.column_stack((i, j)), f, r, len(water))


def run(nside, mode):
    grid = build(nside)
    faces = build_transport_faces(nside)
    xyz = grid.world_xyz
    wind = np.cross([2, 9, 4], xyz)
    high, forward, reverse = face_matrices(grid, faces, wind, 2e5)
    pairs = np.column_stack((faces.cell_i, faces.cell_j))
    shared = incidence(grid, pairs)
    low = difference(pairs, forward, reverse, grid.npix)
    trans_high, trans_low = shared @ high, shared @ low
    correction = high - low
    land = xyz[:, 0] > (0.85 if mode == "small_dry_cap" else -0.85)
    beta = 30 - 16 * xyz[:, 2]**2
    recycling = 0.25 * land
    evap = np.where(land, 0.0, 5e-6)
    sat = 40 - 30 * xyz[:, 2]**2
    inputs = beta, recycling, evap, sat
    direct = reaction_solve(trans_high, trans_high, *inputs)
    direct_min = float(direct.min())
    water = reaction_solve(trans_low, trans_low, *inputs)
    history = []
    positivity_min = float(water.min())
    for step in range(1, 81):
        corrections = correction @ water
        operators = [shared @ freeze(faces, (forward, reverse), val, flux, 10.0)
                     for val, flux in zip(water.T, corrections.T, strict=True)]
        solved = reaction_solve(*operators, *inputs)
        delta = np.linalg.norm(solved - water) / np.linalg.norm(solved)
        water = 0.5 * water + 0.5 * solved
        positivity_min = min(positivity_min, float(water.min()))
        if step in (1, 4, 10, 20, 40, 80) or delta < 1e-8:
            history.append({"step": step, "update": float(delta),
                            "signed_residual": residual(trans_high, water, *inputs)})
        if delta < 1e-8:
            break
    source = float(np.sum(evap * np.maximum(sat - water[:, 0], 0)))
    sink = float(np.sum((1 - recycling) * water[:, 1] / 1500))
    return {"direct_min": direct_min, "corrected_min": positivity_min,
            "ledger": abs(source - sink) / source, "history": history}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    data = {}
    for nside in (4, 8, 16, 32):
        data[nside] = {mode: run(nside, mode) for mode in ("small_dry_cap", "small_wet_cap")}
        print(nside, data[nside], flush=True)
    args.out.write_text(json.dumps(data, indent=2) + "\n")


if __name__ == "__main__":
    main()
