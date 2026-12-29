"""Recheck RFC 0012 G2 rates against motion on the simulated plates (#494).

Usage from the repo root, once per seed (748935664, 326494039, 580014012, 111065103):
    PYTHONPATH=backend backend/.venv/bin/python bin/debug/probe_plate_rate_outliers.py \
        --plates-only --seed 748935664 --out "$HOME/mantle-bloom-captures/issue-494/plates-748935664.jsonl"

One JSON line per 1 Myr solve, before rotation and deformation. Speeds in cm/yr.
"""

import argparse
import json
import resource
import sys
import time
from pathlib import Path
from unittest.mock import patch

import numpy as np

from app import planet, torque
from app.world import generate_world, step_world


def sample(row, inputs, reach, omegas, scale):
    """Compare the rigid rotation at occupied nodes and across the near-boundary band."""
    omega = omegas[row["plate_id"]]
    xyz = inputs.own_points
    assert len(xyz) == row["node_count"]
    speeds = np.linalg.norm(np.cross(omega, xyz), axis=1) * scale
    row["node_max"] = float(speeds.max())
    row["node_median"] = float(np.median(speeds))
    band = (inputs.dist_to_neighbor <= reach) & (inputs.neighbor_plate_id >= 0)
    row["relative_max"] = 0.0
    if not band.any():
        return
    ids, inverse = np.unique(inputs.neighbor_plate_id[band], return_inverse=True)
    other = np.array([omegas[q] for q in ids])[inverse]
    relative = np.cross(omega - other, xyz[band]) * scale
    norms = np.linalg.norm(relative, axis=1)
    idx = int(norms.argmax())
    row["relative_max"] = float(norms[idx])
    row["partner"] = int(ids[inverse[idx]])


def measure_solve(world, *, diagnostics, **kwargs):
    # Tap the solver's own geometry while it is still in the pre-rotation frame.
    geometry = {}

    def observe(plate, neighbours, inputs, reach_rad, *args, **kw):
        geometry[plate.plate_id] = inputs, reach_rad
        return classify(plate, neighbours, inputs, reach_rad, *args, **kw)

    with patch.object(torque, "classify_boundary_nodes", observe):
        omegas = solve(world, diagnostics=diagnostics, **kwargs)
    if diagnostics is not None:
        scale = planet.radius_km(world) * 100_000
        for row in diagnostics["plate_rates_cm_per_yr"]:
            sample(row, *geometry[row["plate_id"]], omegas, scale)
    return omegas


solve = torque.solve_plates_quasistatic
classify = torque.classify_boundary_nodes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument(
        "--plates-only",
        action="store_true",
        help="Skip climate and erosion while stepping",
    )
    args = parser.parse_args()
    start = time.monotonic()
    world = generate_world(seed=args.seed, node_density=1.0)
    if args.plates_only:
        world.simulate_climate_biomes = False
    peak = 0.0
    with (
        args.out.open("x") as stream,
        patch.object(torque, "solve_plates_quasistatic", measure_solve),
    ):
        for step in range(1, 501):
            rows = []
            step_world(world, 1_000_000.0, motion_diagnostics=rows)
            (diag,) = rows
            assert diag["step"] == step and world.elapsed_years == step * 1_000_000
            diag["seed"] = args.seed
            diag["plates_only"] = args.plates_only
            diag["wall_s"] = round(time.monotonic() - start, 2)
            diag["peak_rss_mib"] = round(
                resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
                / (2**20 if sys.platform == "darwin" else 1024)
            )
            print(
                json.dumps(diag, default=lambda v: v.item(), allow_nan=False),
                file=stream,
                flush=True,
            )
            peak = max(peak, diag["max_plate_rate_cm_per_yr"])
            if step == 1 or step % 50 == 0:
                print(
                    args.seed,
                    step,
                    diag["wall_s"],
                    diag["peak_rss_mib"],
                    peak,
                    flush=True,
                )


if __name__ == "__main__":
    main()
