#!/usr/bin/env python3
"""Measure RFC 0022 transport truncation errors and synthetic ledger closure.

Usage: backend/.venv/bin/python bin/debug/rfc0022_transport.py --out analysis/issue1088/transport.json
Uses manufactured fields on the sphere and no saved worlds or held-out seeds.
"""
import argparse
import json
from pathlib import Path
import sys
import time

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
from app.healpix_faces import build_transport_faces, face_normal_wind  # noqa: E402
from app.healpix_grid import PLANET_RADIUS_M, build  # noqa: E402
from app.hydroclimate.lfpm import solve_lfpm  # noqa: E402
from app.hydroclimate.lfpm_reference import transport_matrix  # noqa: E402


def error_metrics(grid, error):
    regions = {
        "global": np.ones(error.size, dtype=bool),
        "polar": abs(grid.lat_rad) >= np.deg2rad(75),
        "exceptional": (~grid.neighbour_valid).any(axis=1),
    }
    return {
        name: {"rms": float(np.sqrt(np.mean(error[mask]**2))), "max": float(abs(error[mask]).max())}
        for name, mask in regions.items()
    }


def diagnostics(nside):
    grid = build(nside)
    faces = build_transport_faces(nside)
    xyz = grid.world_xyz
    axis = np.array([0.2, 0.9, 0.4])
    tilt = np.array([0.3, -0.4, 0.7])
    tracer = xyz @ tilt
    velocity = np.cross(axis, xyz)
    wind = face_normal_wind(faces, xyz, grid.east, grid.north,
                            np.sum(velocity * grid.east, axis=1), np.sum(velocity * grid.north, axis=1))
    two_point = transport_matrix(faces, 0, 1)
    diffusion = (two_point @ tracer) * (PLANET_RADIUS_M**2 / grid.pixel_area_m2)
    advection = (transport_matrix(faces, wind, 0) @ (1 + tracer)) * (PLANET_RADIUS_M / grid.pixel_area_m2)
    start = time.perf_counter()
    # Flat land/ocean bands with evaporation into a prescribed smooth circulation.
    land = xyz[:, 0] > 0.1
    answer = solve_lfpm(faces, 10 * wind, 1.2e5, 12 + 8 * xyz[:, 2], 1500, 1500,
                        recycling=np.where(land, 0.25, 0.0),
                        evap_rate_s=np.where(land, 0.0, 4e-6), saturation_kg_m2=30.0)
    solve_s = time.perf_counter() - start
    result = answer.water
    net_rain = result.effective_precipitation_kg_m2_s
    return {
        "diffusion": error_metrics(grid, diffusion - 2 * tracer),
        "advection": error_metrics(grid, advection - velocity @ tilt),
        "constant_diffusion_max": float(abs(two_point @ np.ones_like(tracer)).max()),
        "solver_tier": answer.solver_tier,
        "active_steps": result.iterations,
        "krylov_steps": answer.krylov_steps,
        "relaxation_sweeps": answer.relaxation_sweeps,
        "relative_linear_residual": answer.relative_linear_residual,
        "ledger_residual": result.relative_ledger_residual,
        "min_vapor_kg_m2": float(result.vapor_kg_m2.min()),
        "min_cloud_kg_m2": float(result.cloud_kg_m2.min()),
        "mean_net_rain_kg_m2_s": float(net_rain.mean()),
        "land_net_rain_share": float(net_rain[land].sum() / net_rain.sum()),
        "single_season_solve_s": solve_s,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    results = {}
    for nside in (32, 64, 128):
        results[nside] = diagnostics(nside)
        print(nside, results[nside], flush=True)
    args.out.write_text(json.dumps(results, indent=2) + "\n")


if __name__ == "__main__":
    main()
