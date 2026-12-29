#!/usr/bin/env python3
"""What fault processing does to plateau crust over a few steps of a saved world (issue #838).

For each step it brackets `faults.update_faults`: plateau volume before and after, what the
buoyant ledger booked as clipped inside the bracket (the difference is unbooked), and the
volume-weighted emplacement date of the surviving plateau on either side. Run it from the
tree under test (it imports that tree's `backend/app`):

    backend/.venv/bin/python bin/debug/fault_buoyant_replay.py <save> [--steps 5] [--myr 1]
"""

import argparse
import pathlib
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "backend"))

import numpy as np  # noqa: E402

from app import faults, persistence, terranes  # noqa: E402
from app.elevation_lines import line_spacing_rad  # noqa: E402
from app.world import step_world  # noqa: E402


def totals(world) -> tuple[float, float]:
    """(plateau volume m3, emplacement moment m3·yr) over every plate."""
    spacing = line_spacing_rad(world.node_density)
    volume = moment = 0.0
    for plate in world.plates:
        areas = plate.accounting_areas_m2(spacing)
        volume += float(plate.collect("plateau_crust_m") @ areas)
        moment += float(plate.collect("buoyant_crust_time_m_yr") @ areas)
    return volume, moment


def clipped(world) -> float:
    return terranes.ensure_ledger(world)["plume_head"]["clipped_m3"]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("save", type=pathlib.Path)
    parser.add_argument("--steps", type=int, default=5)
    parser.add_argument("--myr", type=float, default=1.0)
    args = parser.parse_args()
    world = persistence.load_world_bytes(args.save.read_bytes())
    real = faults.update_faults
    brackets = []

    def measured(target, years):
        before, booked = totals(target), clipped(target)
        real(target, years)
        brackets.append((before, totals(target), clipped(target) - booked))

    faults.update_faults = measured
    start = totals(world)
    seconds = []
    for _ in range(args.steps):
        tick = time.perf_counter()
        step_world(world, args.myr * 1e6)
        seconds.append(time.perf_counter() - tick)

    ledger = terranes.ensure_ledger(world)["plume_head"]
    print(f"start plateau {start[0]:.6e} m3, date {start[1] / start[0] / 1e6:.3f} Myr")
    for step, ((v0, m0), (v1, m1), booked) in enumerate(brackets, 1):
        print(
            f"step {step} faults: {v0:.6e} -> {v1:.6e} m3, booked {booked:.3e}, unbooked {v0 - v1 - booked:.3e}, "
            f"date {m0 / v0 / 1e6:.4f} -> {m1 / v1 / 1e6:.4f} Myr"
        )
    end = totals(world)
    print(f"end plateau {end[0]:.6e} m3, date {end[1] / end[0] / 1e6:.3f} Myr")
    print(f"clipped {ledger['clipped_m3']:.3e} by phase {ledger['clipped_by_phase']}")
    print(f"docked {ledger['docked_m3']:.3e}  median step {np.median(seconds):.2f} s")


if __name__ == "__main__":
    main()
