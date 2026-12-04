"""Evolve one early setting and branch to late mantle-flow/brake settings at 5 Myr (#1135).

From the repo root, after checking the compute budget:
    backend/.venv/bin/python bin/debug/probe_mantle_warmup.py --warmup-flow 4 --out /tmp/warmup-4.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from probe_contact_brake import SEEDS, STEP_YEARS, initialize_world, sample
from app.persistence import load_world_bytes, save_exact_bytes
from app.world import step_world

WARMUP_YEARS = 5_000_000
LATE_FLOWS = (1.0, 1.5, 2.0)


def run_world(seed, early_flow, early_brake, late_flows, late_brake):
    world, fingerprint = initialize_world(seed, early_brake, early_flow)
    result = {"seed": seed, "initial_fingerprint": fingerprint, "warmup_samples": [sample(world)], "branches": []}
    for years in STEP_YEARS:
        step_world(world, years)
        result["warmup_samples"].append(sample(world))
        if world.elapsed_years == WARMUP_YEARS:
            break
    else:
        raise ValueError("The step schedule must reach the flow switch at exactly 5 Myr")

    snapshot = save_exact_bytes(world)
    result["branch_snapshot_sha256"] = hashlib.sha256(snapshot).hexdigest()
    del world
    yield result
    post_switch_steps = STEP_YEARS[len(result["warmup_samples"]) - 1:]
    for late_flow in late_flows:
        world = load_world_bytes(snapshot)
        world.mantle_flow_multiplier = late_flow
        world.contact_drag_multiplier = late_brake
        start = sample(world)
        # The force solve still sees the pre-switch motion, so the first active trenches must match.
        if start["positive_pull_by_plate"] != result["warmup_samples"][-1]["positive_pull_by_plate"]:
            raise ValueError("The loaded branch changed the active slab geometry at the switch")
        branch = {"late_flow": late_flow, "samples": [start]}
        result["branches"].append(branch)
        for years in post_switch_steps:
            step_world(world, years)
            branch["samples"].append(sample(world))
        del world
        yield result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--warmup-flow", type=float, choices=(1.0, 2.0, 3.0, 4.0, 8.0), required=True)
    parser.add_argument("--early-brake", type=float, default=0.25)
    parser.add_argument("--late-brake", type=float, default=0.25)
    parser.add_argument("--late-flows", nargs="+", type=float, default=LATE_FLOWS)
    parser.add_argument("--seeds", nargs="+", type=int, choices=SEEDS, default=SEEDS)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    checkpoint = args.out.with_suffix(".partial.json")
    report = {
        "early_contact_drag_multiplier": args.early_brake,
        "late_contact_drag_multiplier": args.late_brake,
        "early_flow": args.warmup_flow,
        "late_flows": args.late_flows,
        "worlds": [],
    }
    for seed in args.seeds:
        report["worlds"].append(None)
        for result in run_world(seed, args.warmup_flow, args.early_brake, args.late_flows, args.late_brake):
            report["worlds"][-1] = result
            checkpoint.write_text(json.dumps(report, allow_nan=False) + "\n")
            checkpoint.replace(args.out)
            if result["branches"]:
                print(f"Seed {seed}: {args.warmup_flow:g}× → {result['branches'][-1]['late_flow']:g}× reached 20 Myr", flush=True)
            else:
                print(f"Seed {seed}: {args.warmup_flow:g}× reached the 5 Myr branch point", flush=True)


if __name__ == "__main__":
    main()
