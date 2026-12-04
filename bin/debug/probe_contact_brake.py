"""Run one arm of the #1135 contact-brake or mantle-flow sweep.

From the repo root, after checking the compute budget:
    backend/.venv/bin/python bin/debug/probe_contact_brake.py --brake 0.5 --out /tmp/brake-05.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from unittest.mock import patch

import numpy as np

from probe_earthlike_generation import boundary_measures, layout_trial, motion_geometry, no_net_rotation, summarize_speeds
from app import torque
from app.world import generate_world, step_world

SEEDS = (7, 11, 2024)
STEP_YEARS = (500_000,) * 10 + (2_500_000,) * 6


def start_fingerprint(world, layout):
    digest = hashlib.sha256()
    for values in (layout.plate, layout.continent, layout.core, layout.sites, layout.land):
        digest.update(values.tobytes())
    for plate in world.plates:
        digest.update(plate.cell_keys.tobytes())
        for field in ("node_created_years", "crustal_thickness_m", "mantle_lithosphere_thickness_m"):
            digest.update(plate.collect(field).tobytes())
    for center in world.mantle_centers:
        digest.update(np.r_[center.position, center.strength, center.falloff].tobytes())
    return digest.hexdigest()


def evaluate_motion(world, plates, areas, tensors):
    diagnostics = {}
    omegas = torque.solve_plates_quasistatic(world, diagnostics=diagnostics)
    angular = np.asarray([omegas[p.plate_id] for p in plates])
    speeds, rms = summarize_speeds(no_net_rotation(angular, tensors), areas, tensors)
    measured = boundary_measures(world, plates, omegas)
    force_scale = max(diagnostics["driving_torque_norm_nm"], 1.0)
    return {
        "global_rms_cm_per_yr": rms,
        "plate_rms_quantiles_cm_per_yr": np.quantile(speeds, [0.1, 0.5, 0.9]).tolist(),
        "relative_boundary_median_cm_per_yr": measured["length_weighted_median_relative_boundary_cm_per_yr"],
        "low_normal_motion_share": measured["length_share_abs_normal_under_1_cm_per_yr"],
        "solver_converged": diagnostics["solver_converged"],
        "relative_torque_residual": diagnostics["residual_torque_norm_nm"] / force_scale,
    }


def sample(world):
    plates, areas, tensors = motion_geometry(world)
    full = evaluate_motion(world, plates, areas, tensors)
    # Default isotropic drag reads the subduction mask independently of the pull fraction.
    with patch.object(world, "slab_pull_fraction", 0.0):
        no_pull = evaluate_motion(world, plates, areas, tensors)
    # Stored rates describe the active loads the paired solves used, before either solution updates motion.
    previous = {p.plate_id: p.omega for p in plates}
    active = boundary_measures(world, plates, previous)
    shares = active["positive_pull_share_by_plate"]
    return {
        "age_myr": world.elapsed_years / 1e6,
        "plates": len(plates),
        "positive_pull_by_plate": shares,
        "positive_pull_share_of_band": active["length_share_with_positive_pull"],
        "plates_under_five_pct_positive_pull": sum(share < 0.05 for share in shares.values()),
        "with_pull": full,
        "without_pull": no_pull,
    }


def initialize_world(seed, brake, mantle_flow):
    with layout_trial("margins", seed, craton_share=None) as layouts:
        world = generate_world(seed, node_density=1.0, continental_fraction=0.50, land_fraction=0.29)
    layout, = layouts
    if world.slab_drag_form != "isotropic" or world.subduction_test != "gate":
        raise ValueError("The paired solves need the default gate and isotropic slab drag")
    world.simulate_climate_biomes = False
    world.contact_drag_multiplier = brake
    world.mantle_flow_multiplier = mantle_flow
    return world, start_fingerprint(world, layout)


def run_world(seed, brake, mantle_flow):
    world, fingerprint = initialize_world(seed, brake, mantle_flow)
    result = {"seed": seed, "initial_fingerprint": fingerprint, "samples": [sample(world)]}
    yield result
    for years in STEP_YEARS:
        step_world(world, years)
        result["samples"].append(sample(world))
        yield result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--brake", type=float, choices=(1.0, 0.5, 0.25), required=True)
    parser.add_argument("--mantle-flow", type=float, default=1.0, help="scale the generated mantle-flow field")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if not np.isfinite(args.mantle_flow) or args.mantle_flow <= 0:
        parser.error("--mantle-flow must be positive and finite")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    checkpoint = args.out.with_suffix(".partial.json")
    report = {"contact_drag_multiplier": args.brake, "mantle_flow_multiplier": args.mantle_flow, "worlds": []}
    for seed in SEEDS:
        report["worlds"].append(None)
        for result in run_world(seed, args.brake, args.mantle_flow):
            report["worlds"][-1] = result
            checkpoint.write_text(json.dumps(report, allow_nan=False) + "\n")
            checkpoint.replace(args.out)
        print(f"Brake {args.brake:g}, mantle flow {args.mantle_flow:g}, seed {seed} reached 20 Myr", flush=True)


if __name__ == "__main__":
    main()
