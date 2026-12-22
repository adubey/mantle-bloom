"""Live shoreline changes conserve lake, river and ocean water on the first step."""

import copy
import sys
from pathlib import Path

import pytest

from app.hydroclimate import eustasy
from app.world import generate_world, step_world

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "bin" / "debug"))
from planet_gate_lib import apply_live_overrides  # noqa: E402
from planet_stepped_gate import REPRESENTATIVE_WORLDS, _ledgers  # noqa: E402


def test_aged_world_live_water_edits_close_on_first_step():
    world = generate_world(seed=11, num_plates=6, node_density=0.3, climate_density=0.3, fluid_density=0.3)
    step_world(world, 1_000_000)
    for overrides in (REPRESENTATIVE_WORLDS["joint_extremes"], {"water_inventory_multiplier": 0.8}):
        candidate = copy.deepcopy(world)
        assert apply_live_overrides(candidate, overrides) == (True, "applied")
        step_world(candidate, 10_000)
        ledgers = _ledgers(candidate)
        assert ledgers["water_balance_relative"] <= 1e-6
        assert ledgers["water_inventory_ok"]
        readout = eustasy.water_inventory_readout(candidate)
        assert readout["ocean_water_volume_m3"] == pytest.approx(
            overrides["water_inventory_multiplier"] * readout["reference_water_volume_m3"]
        )
        assert readout["liquid_ocean_water_volume_m3"] + readout["trapped_water_volume_m3"] == pytest.approx(
            readout["ocean_water_volume_m3"], rel=1e-6
        )
