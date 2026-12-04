"""Evolve one early setting and branch to late mantle-flow/brake settings at 5 Myr (#1135).

From the repo root, after checking the compute budget:
    backend/.venv/bin/python bin/debug/probe_mantle_warmup.py --warmup-flow 4 --out /tmp/warmup-4.json
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

import numpy as np

from probe_contact_brake import SEEDS, STEP_YEARS, initialize_world, sample
from probe_earthlike_generation import boundary_measures, motion_geometry, no_net_rotation, summarize_speeds
from app import plates as plates_mod
from app import torque
from app.persistence import load_world_bytes, save_exact_bytes
from app.world import step_world

WARMUP_YEARS = 5_000_000
LATE_FLOWS = (1.0, 1.5, 2.0)


def craton_only_brake():
    """Keep only the contact brake's craton term: no relief term and no jam term (#1135).

    Relief is zeroed by an infinite relief scale and the jam by dropping its factor, so the
    per-node brake is `contact_gain * craton_gain * strength(craton_m)` at contested nodes."""
    original = torque.contact_drag_pa_s_per_m

    def drag(plate, inputs, collision_mask, spacing_rad, craton_m=None, jam=None, **gains):
        return original(plate, inputs, collision_mask, spacing_rad, craton_m, None, **gains)

    stack = ExitStack()
    stack.enter_context(patch.object(torque, "contact_drag_pa_s_per_m", drag))
    stack.enter_context(patch.object(torque, "COLLISION_RELIEF_FRICTION_SCALE_M", np.inf))
    return stack


def plate_detail(world):
    """Per plate at the motion the world is carrying: size, speed, crust and slab pull (#1135)."""
    plates, areas, tensors = motion_geometry(world)
    omegas = {p.plate_id: p.omega for p in plates}
    speeds, _ = summarize_speeds(no_net_rotation(np.asarray([omegas[p.plate_id] for p in plates]), tensors), areas, tensors)
    measured = boundary_measures(world, plates, omegas)
    shares, bands = measured["positive_pull_share_by_plate"], measured["band_length_km_by_plate"]
    rows = []
    for plate, area, speed in zip(plates, areas, speeds):
        weights = plate.node_areas_m2()
        band = bands.get(plate.plate_id, 0.0)
        share = shares.get(plate.plate_id, 0.0)
        rows.append({
            "plate_id": plate.plate_id,
            "area_km2": float(area / 1e6),
            "rms_speed_cm_per_yr": float(speed),
            "continental_area_fraction": float(weights[plates_mod.node_is_continental(plate)].sum() / weights.sum()),
            "boundary_band_km": band,
            "positive_pull_share": share,
            "positive_pull_km": band * share,
        })
    return rows


def sample_detail(world, detail):
    out = sample(world)
    if detail:
        out["plate_detail"] = plate_detail(world)
    return out


def run_world(seed, early_flow, early_brake, late_flows, late_brakes, craton_brake=1.0, deepcopy_branches=False, detail=False,
              split_method="great_circle"):
    world, fingerprint = initialize_world(seed, early_brake, early_flow)
    world.split_method = split_method  # the backend default; the app's default is "rift_lines" (RFC 0018)
    world.craton_drag_multiplier = craton_brake
    result = {"seed": seed, "initial_fingerprint": fingerprint, "warmup_samples": [sample_detail(world, detail)], "branches": []}
    for years in STEP_YEARS:
        step_world(world, years)
        result["warmup_samples"].append(sample_detail(world, detail))
        if world.elapsed_years == WARMUP_YEARS:
            break
    else:
        raise ValueError("The step schedule must reach the flow switch at exactly 5 Myr")

    snapshot = save_exact_bytes(world)
    result["branch_snapshot_sha256"] = hashlib.sha256(snapshot).hexdigest()
    # A plates-only world can keep a hydrology cache naming dead plates, which its save cannot
    # load; an in-memory copy branches from the same state without the save round trip.
    origin = world if deepcopy_branches else None
    del world
    yield result
    post_switch_steps = STEP_YEARS[len(result["warmup_samples"]) - 1:]
    for late_brake, late_flow in ((b, f) for b in late_brakes for f in late_flows):
        world = copy.deepcopy(origin) if deepcopy_branches else load_world_bytes(snapshot)
        world.mantle_flow_multiplier = late_flow
        world.contact_drag_multiplier = late_brake
        world.craton_drag_multiplier = craton_brake
        start = sample_detail(world, detail)
        # The force solve still sees the pre-switch motion, so the first active trenches must match.
        if start["positive_pull_by_plate"] != result["warmup_samples"][-1]["positive_pull_by_plate"]:
            raise ValueError("The loaded branch changed the active slab geometry at the switch")
        branch = {"late_flow": late_flow, "late_brake": late_brake, "samples": [start]}
        result["branches"].append(branch)
        for years in post_switch_steps:
            step_world(world, years)
            branch["samples"].append(sample_detail(world, detail))
        del world
        yield result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--warmup-flow", type=float, required=True)
    parser.add_argument("--early-brake", type=float, default=0.25)
    parser.add_argument("--late-brake", type=float, nargs="+", default=[0.25], help="one branch per value")
    parser.add_argument("--late-flows", nargs="+", type=float, default=LATE_FLOWS)
    parser.add_argument("--craton-brake", type=float, default=1.0, help="craton_drag_multiplier in both phases")
    parser.add_argument("--craton-only", action="store_true", help="drop the brake's relief and jam terms")
    parser.add_argument("--deepcopy-branches", action="store_true", help="branch from an in-memory copy, not a save")
    parser.add_argument("--plate-detail", action="store_true", help="record per-plate size, speed and slab pull")
    parser.add_argument("--split-method", choices=("great_circle", "rift_lines"), default="great_circle")
    parser.add_argument("--seeds", nargs="+", type=int, default=SEEDS)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    checkpoint = args.out.with_suffix(".partial.json")
    report = {
        "early_contact_drag_multiplier": args.early_brake,
        "late_contact_drag_multiplier": args.late_brake,
        "early_flow": args.warmup_flow,
        "late_flows": args.late_flows,
        "craton_drag_multiplier": args.craton_brake,
        "craton_only_brake": args.craton_only,
        "deepcopy_branches": args.deepcopy_branches,
        "split_method": args.split_method,
        "worlds": [],
    }
    stack = craton_only_brake() if args.craton_only else ExitStack()
    with stack:
        run_seeds(args, report, checkpoint)


def run_seeds(args, report, checkpoint):
    for seed in args.seeds:
        report["worlds"].append(None)
        for result in run_world(seed, args.warmup_flow, args.early_brake, args.late_flows, args.late_brake, args.craton_brake, args.deepcopy_branches, args.plate_detail,
            args.split_method,
        ):
            report["worlds"][-1] = result
            checkpoint.write_text(json.dumps(report, allow_nan=False) + "\n")
            checkpoint.replace(args.out)
            if result["branches"]:
                last = result["branches"][-1]
                print(f"Seed {seed}: {args.warmup_flow:g}× → {last['late_flow']:g}× brake {last['late_brake']:g} reached 20 Myr", flush=True)
            else:
                print(f"Seed {seed}: {args.warmup_flow:g}× reached the 5 Myr branch point", flush=True)


if __name__ == "__main__":
    main()
