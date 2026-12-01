#!/usr/bin/env python3
"""Test a posteriori local fallback from linear face reconstruction (#1088).

Usage: backend/.venv/bin/python bin/debug/rfc0022_local_fallback.py --out analysis/issue1088/local-fallback.json
The same flux enters each cell on a face with opposite signs. Re-solve using
donor-cell fluxes on faces around undershoots. This is a SciPy experiment for
convergence and positivity; its direct factorization is not a runtime candidate.
"""
import argparse
import json
from pathlib import Path
import sys
import time

import numpy as np
from scipy.sparse import coo_matrix

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
from app.healpix_faces import build_transport_faces  # noqa: E402
from app.healpix_grid import PLANET_RADIUS_M, build  # noqa: E402
from app.hydroclimate.lfpm import solve_lfpm_rates  # noqa: E402
from app.hydroclimate.lfpm_reference import solve_lfpm_matrix  # noqa: E402
from rfc0022_dual_transport import prepare  # noqa: E402
from rfc0022_flux_correction import difference, incidence  # noqa: E402


def linear_correction(grid, faces, volumes):
    donor = np.where(volumes >= 0, faces.cell_i, faces.cell_j)
    displacement = (faces.midpoint_xyz - grid.world_xyz[donor]) * PLANET_RADIUS_M
    offsets = np.stack((np.sum(displacement * grid.east[donor], axis=1),
                        np.sum(displacement * grid.north[donor], axis=1)), axis=1)
    weights = np.einsum("fi,fij->fj", offsets, grid.gradient_inv[donor])
    slopes = weights[:, :1] * grid.neighbour_dx_m[donor] + weights[:, 1:] * grid.neighbour_dy_m[donor]
    valid = grid.neighbour_valid[donor]
    slopes *= valid * volumes[:, None]
    ids = np.where(valid, grid.neighbours[donor], donor[:, None])
    indices = np.column_stack((ids, donor))
    data = np.column_stack((slopes, -slopes.sum(axis=1)))
    rows = np.broadcast_to(np.arange(len(donor))[:, None], indices.shape)
    return coo_matrix((data.ravel(), (rows.ravel(), indices.ravel())),
                      shape=(len(donor), grid.npix)).tocsr()


def prepare_local(grid, faces, graph, east, north, diffusivity):
    rates = graph.rates(east, north, diffusivity)
    low = incidence(grid, graph.pairs) @ difference(graph.pairs, *rates.T, grid.npix)
    signed = graph.wind.apply(east, north)
    advection_incidence = incidence(grid, np.column_stack((faces.cell_i, faces.cell_j)))
    correction = linear_correction(grid, faces, signed)
    return low, advection_incidence, correction, rates


def directed_rates(matrix):
    n = matrix.shape[0]
    rows, cols = matrix.nonzero()
    off = rows != cols
    rows, cols = rows[off], cols[off]
    smaller = np.minimum(rows, cols).astype(np.int64)
    keys = np.unique(smaller * n + np.maximum(rows, cols))
    i, j = keys // n, keys % n
    return np.column_stack((i, j)), np.column_stack((-matrix[j, i].A1, -matrix[i, j].A1))


def solve_local(grid, faces, graph, prepared, fields, *, native):
    low, incid, correction, rates = prepared
    enabled = np.ones(len(faces.cell_i), dtype=bool)
    samples = []
    neighbor = np.where(grid.neighbour_valid, grid.neighbours, np.arange(grid.npix)[:, None])
    for step in range(12):
        start = time.perf_counter()
        matrix = low + incid @ correction.multiply(enabled[:, None])
        if native:
            pairs, directed = directed_rates(matrix)
            try:
                solved = solve_lfpm_rates(grid.npix, pairs, directed, **fields, signed_trial=True)
                result = solved.water
            except RuntimeError:
                samples.append({"iteration": step + 1, "failure": "signed linear solve"})
                break
        else:
            result = solve_lfpm_matrix(matrix, **fields)
            solved = None
        negative = (result.vapor_kg_m2 < 0) | (result.cloud_kg_m2 < 0)
        samples.append({"iteration": step + 1, "seconds": time.perf_counter() - start,
                        "first_order_fraction": float((~enabled).mean()),
                        "minimum": float(min(result.vapor_kg_m2.min(), result.cloud_kg_m2.min())),
                        "negative_cells": int(negative.sum()), "ledger": float(result.relative_ledger_residual)})
        if not negative.any():
            return solved, samples
        adjacent = negative | negative[neighbor].any(axis=1)
        enabled &= ~(adjacent[faces.cell_i] | adjacent[faces.cell_j])
    if native:
        return solve_lfpm_rates(grid.npix, graph.pairs, rates, **fields), samples
    return None, samples


def trial(grid, faces, graph, case, native):
    x, _, z = grid.world_xyz.T
    velocity = np.cross([2, 9, 4], grid.world_xyz)
    east, north = (np.sum(velocity * basis, axis=1) for basis in (grid.east, grid.north))
    prepared = prepare_local(grid, faces, graph, east, north, np.full(grid.npix, 2.5e5))
    land = x > (0.85 if case == "small_dry_cap" else -0.85)
    fields = dict(beta=30 - 16 * z*z, recycling=0.25 * land,
                  evap_rate_s=np.where(land, 0.0, 5e-6), saturation_kg_m2=40 - 30 * z*z,
                  tau_c_s=1500, tau_f_s=1500)
    _, samples = solve_local(grid, faces, graph, prepared, fields, native=native)
    return samples


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--native", action="store_true")
    args = parser.parse_args()
    results = {}
    for nside in (16, 32, 64):
        grid = build(nside)
        faces = build_transport_faces(nside)
        graph = prepare(grid, faces)
        results[nside] = {case: trial(grid, faces, graph, case, args.native) for case in ("small_dry_cap", "small_wet_cap")}
        print(nside, results[nside], flush=True)
    args.out.write_text(json.dumps(results, indent=2) + "\n")


if __name__ == "__main__":
    main()
