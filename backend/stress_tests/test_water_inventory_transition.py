"""Live shoreline changes conserve lake, river and ocean water on the first step."""

import copy
import sys
from pathlib import Path

import pytest

from app.hydroclimate import eustasy
from app.world import generate_world, step_world

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "bin" / "debug"))
from planet_gate_lib import apply_live_overrides  # noqa: E402
from planet_stepped_gate import REPRESENTATIVE_WORLDS, _ledgers, _new_trace, _observe_trace, _trace_passed  # noqa: E402


def test_aged_world_live_water_edits_close_on_first_step():
    world = generate_world(seed=11, num_plates=6, node_density=0.3, climate_density=0.3, fluid_density=0.3)
    step_world(world, 1_000_000)
    cases = (
        ("joint_extremes", REPRESENTATIVE_WORLDS["joint_extremes"]),
        ("low_pressure_ocean_rich_red_dwarf_wobble", REPRESENTATIVE_WORLDS["low_pressure_ocean_rich_red_dwarf_wobble"]),
        ("decrease", {"water_inventory_multiplier": 0.8}),
    )
    for name, overrides in cases:
        candidate = copy.deepcopy(world)
        assert overrides["water_inventory_multiplier"] * candidate.reference_water_volume_m3 > (
            eustasy.trapped_water_volume_m3(candidate)
        )
        assert apply_live_overrides(candidate, overrides) == (True, "applied")
        trace = _new_trace(candidate)
        step_world(candidate, 10_000)
        _observe_trace(candidate, trace)
        assert _trace_passed(trace)
        assert trace["max_water_balance_change"] <= 1e-6
        lake = candidate.hydrology_cache.lake_water_ledger
        if name == "joint_extremes":
            # The reproducer must exercise an opening-store export with no supply (#1297).
            assert lake.external_supply_m3 == 0.0
            assert lake.overflow_out_m3 > 1e15
            assert abs(lake.residual_m3) < 10.0
            print(f"lake export={lake.overflow_out_m3:.17g} m³ residual={lake.residual_m3:.17g} m³")
        ledgers = _ledgers(candidate)
        old_lake_relative = abs(lake.residual_m3) / max(abs(lake.external_supply_m3), 1.0)
        print(f"{name}: old lake residual={old_lake_relative:.6g} "
              f"water residual={ledgers['water_balance_relative']:.6g} "
              f"growth={trace['max_water_balance_change']:.6g}")
        assert ledgers["water_balance_relative"] <= 1e-6
        assert ledgers["water_inventory_ok"]
        readout = eustasy.water_inventory_readout(candidate)
        assert readout["ocean_water_volume_m3"] == pytest.approx(
            overrides["water_inventory_multiplier"] * readout["reference_water_volume_m3"]
        )
        assert readout["liquid_ocean_water_volume_m3"] + readout["trapped_water_volume_m3"] == pytest.approx(
            readout["ocean_water_volume_m3"], rel=1e-6
        )


def test_issue_reproducer_closes_water_ledger_on_first_and_second_steps():
    world = generate_world(seed=50511259, node_density=0.2, climate_density=0.2, fluid_density=0.2)
    step_world(world, 1_000_000)
    assert apply_live_overrides(world, REPRESENTATIVE_WORLDS["joint_extremes"]) == (True, "applied")
    step_world(world, 10_000)
    first = _ledgers(world)
    assert first["water_balance_relative"] <= 1e-6
    assert first["water_inventory_ok"]
    step_world(world, 10_000)
    assert _ledgers(world)["water_balance_relative"] == 0.0
