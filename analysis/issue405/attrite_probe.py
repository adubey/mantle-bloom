"""Craton sinks every 50 Myr, with a read-only tap on cratons.attrite (issue #405)."""
import json
import sys

from app import cratons
from app import world as world_mod

original = cratons.attrite
tally = {}


def attrite(world, plate, margin, years, max_m3=None):
    lost = original(world, plate, margin, years, max_m3)
    tally[plate.crust_type] = tally.get(plate.crust_type, 0.0) + lost
    return lost


cratons.attrite = attrite
STEP = 5e6
for seed in (7, 11, 2024):
    tally.clear()
    world = world_mod.generate_world(seed)
    for step in range(41):
        if step:
            world_mod.step_world(world, STEP)
        if step % 10 == 0:
            print("ROW " + json.dumps({
                "seed": seed,
                "myr": world.elapsed_years / 1e6,
                "live_km3": cratons.live_volume_m3(world) / 1e9,
                "attrited_km3_by_host": {k: v / 1e9 for k, v in tally.items()},
                "ledger_km3": {k: v / 1e9 for k, v in world.craton_ledger.items() if k.endswith("_m3")},
            }), flush=True)
