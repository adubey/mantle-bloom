"""`bin/debug/fault_buoyant_replay.py` measures the fault phase only (issue #838)."""

import importlib.util
from pathlib import Path

import numpy as np
import pytest

from app import faults, terranes
from app.world import World

from .quad_fixtures import quad_plate

SCRIPT = Path(__file__).resolve().parents[2] / "bin" / "debug" / "fault_buoyant_replay.py"


@pytest.mark.parametrize("has_fault_audit", [True, False])
def test_replay_brackets_exclude_what_happens_after_the_fault_phase(monkeypatch, has_fault_audit):
    spec = importlib.util.spec_from_file_location("fault_buoyant_replay", SCRIPT)
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    plate = quad_plate(0, "oceanic", crustal_thickness_m=20_000.0, plateau_crust_m=np.array([1_000.0, 1_000.0, 0.0, 0.0]),
                       buoyant_crust_time_m_yr=np.array([1_000.0 * 10e6, 1_000.0 * 90e6, 0.0, 0.0]))
    world = World(seed=0, plates=[plate])

    def swap_dates(target, years):
        plate.set_fields_on_plate(buoyant_crust_time_m_yr=plate.collect("buoyant_crust_time_m_yr")[[1, 0, 2, 3]])

    # Registered first so the script's own replacements are undone after the test.
    monkeypatch.setattr(faults, "update_faults", swap_dates)
    monkeypatch.setattr(terranes, "audit_world", terranes.audit_world)
    monkeypatch.setattr(terranes, "world_live_volumes_m3", terranes.world_live_volumes_m3)
    phase = script.FaultPhase()

    faults.update_faults(world, 1e6)
    if has_fault_audit:
        terranes.audit_world(world, "fault_relief")
    terranes.world_live_volumes_m3(world)
    plate.set_fields_on_plate(plateau_crust_m=np.zeros(4))  # a later topology removal
    phase.close(world)

    [(before, after, booked, changed)] = phase.rows
    assert after[0] == pytest.approx(before[0])
    assert booked == {}
    assert changed == 2
