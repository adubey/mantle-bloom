#!/usr/bin/env python3
"""What fault processing does to plateau crust over a few steps of a saved world (issue #838).

For each step it brackets the whole fault phase (`faults.update_faults` and the
`fault_relief` audit after it): plateau volume before and after, what the buoyant ledger
booked as clipped by phase (the difference is unbooked), the volume-weighted emplacement
date either side, and how many plateau cells the faults changed. A step with no changed
cells measured only runtime. Run it from the tree under test (it imports that tree's
`backend/app`; copy it into a baseline tree that lacks it):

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


def account(world, name: str) -> float:
    return terranes.ensure_ledger(world)["plume_head"][name]


def by_phase(world) -> dict[str, float]:
    return dict(account(world, terranes.CLIPPED_BY_PHASE))


def tracer_cells(world) -> dict[int, np.ndarray]:
    """Each plate's (plateau, moment) per cell; a swap of dates alone counts as a change."""
    return {
        plate.plate_id: np.stack([plate.collect("plateau_crust_m"), plate.collect("buoyant_crust_time_m_yr")])
        for plate in world.plates
    }


def date_myr(volume: float, moment: float) -> float:
    return moment / volume / 1e6 if volume > 0.0 else float("nan")


class FaultPhase:
    """Measures across `update_faults` and the fault audit that follows it. A tree without
    that audit closes at the next thing the step does, the pre-topology volume snapshot,
    so topology, erosion and caps are never counted as fault losses."""

    def __init__(self):
        self.rows = []
        self.real_faults, self.real_audit = faults.update_faults, terranes.audit_world
        self.real_snapshot = terranes.world_live_volumes_m3
        faults.update_faults, terranes.audit_world = self.faults, self.audit
        terranes.world_live_volumes_m3 = self.snapshot
        self.opened = None

    def faults(self, world, years):
        self.close(world)
        self.opened = (totals(world), by_phase(world), tracer_cells(world))
        self.real_faults(world, years)
        cells = self.opened[2]
        changed = sum(
            int(np.count_nonzero(np.any(now != cells[plate_id], axis=0))) for plate_id, now in tracer_cells(world).items()
        )
        self.opened = (*self.opened[:2], changed)

    def audit(self, world, phase, *args):
        booked = self.real_audit(world, phase, *args)
        if phase == "fault_relief":
            self.close(world)
        return booked

    def snapshot(self, world):
        self.close(world)
        return self.real_snapshot(world)

    def close(self, world):
        if self.opened is None:
            return
        before, phases, changed = self.opened
        booked = {name: value - phases.get(name, 0.0) for name, value in by_phase(world).items()}
        booked = {name: value for name, value in booked.items() if value}
        self.rows.append((before, totals(world), booked, changed))
        self.opened = None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("save", type=pathlib.Path)
    parser.add_argument("--steps", type=int, default=5)
    parser.add_argument("--myr", type=float, default=1.0)
    args = parser.parse_args()
    world = persistence.load_world_bytes(args.save.read_bytes())
    phase = FaultPhase()
    start, docked, phases = totals(world), account(world, "docked_m3"), by_phase(world)
    seconds = []
    for _ in range(args.steps):
        tick = time.perf_counter()
        step_world(world, args.myr * 1e6)
        seconds.append(time.perf_counter() - tick)
        phase.close(world)  # no topology snapshot: plate movement is switched off

    print(f"start plateau {start[0]:.6e} m3, moment {start[1]:.6e}, date {date_myr(*start):.3f} Myr")
    for step, ((v0, m0), (v1, m1), booked, changed) in enumerate(phase.rows, 1):
        print(
            f"step {step} faults: {changed} cells changed, {v0:.6e} -> {v1:.6e} m3, booked "
            f"{ {name: f'{value:.3e}' for name, value in booked.items()} }, "
            f"unbooked {v0 - v1 - sum(booked.values()):.3e}, date {date_myr(v0, m0):.4f} -> {date_myr(v1, m1):.4f} Myr"
        )
    end = totals(world)
    print(f"end plateau {end[0]:.6e} m3, moment {end[1]:.6e}, date {date_myr(*end):.3f} Myr")
    run = {name: f"{value - phases.get(name, 0.0):.3e}" for name, value in by_phase(world).items()}
    print(f"clipped over the whole run, by phase {run}")
    print(f"docked delta {account(world, 'docked_m3') - docked:.3e}  median step {np.median(seconds):.2f} s")


if __name__ == "__main__":
    main()
