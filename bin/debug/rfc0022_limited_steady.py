#!/usr/bin/env python3
"""Exercise a positivity-preserving steady advection reconstruction (#1088).

Usage: backend/.venv/bin/python bin/debug/rfc0022_limited_steady.py --out analysis/issue1088/limited-steady.json
For each water column, freeze the bounded reconstructed donor value as a
nonnegative multiplier of its outgoing advective rate. Recompute it after
the native steady solve. Diagnostic only. Uses synthetic wet and dry cells.
"""
import argparse
import json
from pathlib import Path
import sys
import time

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
from app.healpix_faces import build_transport_faces  # noqa: E402
from app.healpix_grid import PLANET_RADIUS_M, build  # noqa: E402
from app.hydroclimate.fluid_dynamics_healpix import gradient  # noqa: E402
from app.hydroclimate.lfpm import solve_lfpm_rates  # noqa: E402
from rfc0022_dual_transport import balance, prepare  # noqa: E402


class Limiter:
    def __init__(self, grid, faces, graph, east, north, diffusivity):
        self.grid = grid
        self.graph = graph
        self.wind = graph.wind.apply(east, north)
        self.donor = np.where(self.wind >= 0, faces.cell_i, faces.cell_j)
        offset = (faces.midpoint_xyz - grid.world_xyz[self.donor]) * PLANET_RADIUS_M
        self.dx = np.sum(offset * grid.east[self.donor], axis=1)
        self.dy = np.sum(offset * grid.north[self.donor], axis=1)
        self.neighbors = np.where(grid.neighbour_valid, grid.neighbours, np.arange(grid.npix)[:, None])
        i, j = graph.pairs.T
        self.diffusion = graph.diffusion * 0.5 * (diffusivity[i] + diffusivity[j])
        self.base = graph.rates(east, north, diffusivity)

    def rates(self, water):
        coeff = []
        for field in water.T:
            gx, gy = gradient(np.ascontiguousarray(field), self.grid)
            cell = field[self.donor]
            neighbors = field[self.neighbors]
            lo = np.minimum(cell, neighbors.min(axis=1)[self.donor])
            hi = np.maximum(cell, neighbors.max(axis=1)[self.donor])
            face = np.clip(cell + gx[self.donor] * self.dx + gy[self.donor] * self.dy, lo, hi)
            ratio = np.divide(face, cell, out=np.ones_like(cell), where=cell > 1e-14)
            rate = self.wind * np.minimum(ratio, 2.0)
            forward, backwards = self.diffusion.copy(), self.diffusion.copy()
            forward[self.graph.adv_indices] += np.maximum(rate, 0)
            backwards[self.graph.adv_indices] += np.maximum(-rate, 0)
            coeff.extend((forward, backwards))
        return np.column_stack(coeff)


def trial(nside, max_outer, relaxation):
    grid = build(nside)
    faces = build_transport_faces(nside)
    graph = prepare(grid, faces)
    x, _, z = grid.world_xyz.T
    velocity = np.cross([0., 0., 10.], grid.world_xyz)
    u, v = (np.sum(velocity * basis, axis=1) for basis in (grid.east, grid.north))
    limiter = Limiter(grid, faces, graph, u, v, np.full(grid.npix, 2.5e5))
    land = x > 0.3
    beta = 30 - 8*z*z
    recycling = np.where(land, 0.25, 0.0)
    evap_rate, saturation = np.where(land, 0., 6e-6), 35 - 15*z*z
    wet = {"beta": beta, "tau_c_s": 1500., "tau_f_s": 1500., "recycling": recycling,
           "evap_rate_s": evap_rate, "saturation_kg_m2": saturation}

    result, water, history, base_s = solve_limited(limiter, max_outer, wet, relaxation)
    rates = limiter.rates(water)
    vapor, cloud = water.T
    evap = evap_rate * np.maximum(saturation - vapor, 0)
    precip = cloud / 1500
    condense = (vapor - beta * cloud) / 1500
    res_v = balance(grid.npix, graph.pairs, rates[:, :2], vapor) + condense - recycling * precip - evap
    res_c = balance(grid.npix, graph.pairs, rates[:, 2:], cloud) - condense + precip
    return {"base_s": base_s, "history": history, "last_inner_tier": result.solver_tier,
            "limited_relative_residual": float(np.linalg.norm(np.column_stack((res_v, res_c))) / np.linalg.norm(evap)),
            "limited_ledger_residual": float(abs(evap.sum() - ((1 - recycling) * precip).sum()) / evap.sum())}


def solve_limited(limiter, max_outer, inputs, relaxation=0.5):
    grid, graph = limiter.grid, limiter.graph

    def solve(rates, initial=None):
        result = solve_lfpm_rates(grid.npix, graph.pairs, rates, initial=initial, **inputs)
        water = np.column_stack((result.water.vapor_kg_m2, result.water.cloud_kg_m2))
        return result, water

    history = []
    start = time.perf_counter()
    result, water = solve(limiter.base)
    base_s = time.perf_counter() - start
    for step in range(1, max_outer + 1):
        rates = limiter.rates(water)
        result, solved = solve(rates, initial=water)
        change = np.linalg.norm(solved - water) / np.linalg.norm(solved)
        water = (1 - relaxation) * water + relaxation * solved
        if step in (1, 2, 4, 8, 16, max_outer) or change < 1e-7:
            history.append({"outer": step, "relative_update": float(change),
                            "seconds_since_start": time.perf_counter() - start,
                            "minimum_water": float(water.min())})
        if change < 1e-7:
            break
    return result, water, history, base_s


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--max-outer", type=int, default=32)
    parser.add_argument("--relaxation", type=float, choices=(0.5, 1.0), default=0.5)
    args = parser.parse_args()
    result = {}
    for nside in (32, 64):
        result[nside] = trial(nside, args.max_outer, args.relaxation)
        print(nside, result[nside], flush=True)
    args.out.write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
