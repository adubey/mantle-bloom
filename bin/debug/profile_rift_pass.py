"""Time and profile the rift damage pass on a frozen save (#1419).

Usage (follow the compute-budget skill first): python bin/debug/profile_rift_pass.py SAVE
A pass commits its strain, so each measurement runs on its own copy of the loaded world. The slab-flow snapshot
is built first, as a world step does; without it every plate rebuilds it.
"""

import copy
import cProfile
import pstats
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

from app import persistence, rift_damage, slabs  # noqa: E402

STEP_YEARS = 10_000.0

world = persistence.load_world_bytes(Path(sys.argv[1]).read_bytes(), enforce_size_limits=False)
world.split_method = "rift_lines"
slabs.begin_slab_step_caches(world)
rift_damage.damage_pass(copy.deepcopy(world), STEP_YEARS)  # warm module caches
times = []
for _ in range(5):
    fresh = copy.deepcopy(world)
    start = time.perf_counter()
    rift_damage.damage_pass(fresh, STEP_YEARS)
    times.append(time.perf_counter() - start)
print("plates", len(world.plates), "cells", sum(p.node_count() for p in world.plates), "pass seconds", [round(t, 3) for t in times])

profile = cProfile.Profile()
for fresh in [copy.deepcopy(world) for _ in range(3)]:
    profile.runcall(rift_damage.damage_pass, fresh, STEP_YEARS)
pstats.Stats(profile).sort_stats("tottime").print_stats(22).sort_stats("cumulative").print_stats(35)
