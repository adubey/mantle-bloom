"""Count why the simulation's own attached slabs end (RFC 0023, #1172).

Takes the same arguments as trench_age_diagnostic.py, runs it, and prints one `ENDS {...}` line.
"""
import collections
import json
import math
import os
import runpy
import sys

import numpy as np

sys.path.insert(0, "backend")
from app import contact_fronts as cf  # noqa: E402

COUNT, LENGTH, AGES = collections.Counter(), collections.Counter(), collections.defaultdict(list)
INITIAL = collections.Counter()
NOW = {"t": 0.0}
CONSUMED = collections.defaultdict(list)


def record(reason, front):
    if front.attached_side < 0:
        return
    side = "a" if front.attached_side == front.plate_ids[0] else "b"
    onset = getattr(front, f"onset_{side}_years")
    COUNT[reason] += 1
    INITIAL[reason] += bool(getattr(front, f"initial_slab_{side}"))
    LENGTH[reason] += front.length_m
    if math.isfinite(onset):
        AGES[reason].append((NOW["t"] - onset) / 1e6)
    CONSUMED[reason].append(front.side_c(front.attached_side) / 1e3)


clear = cf._clear_attached_state


def logged_clear(front):
    caller = sys._getframe(1)
    name = caller.f_code.co_name
    if name == "_advance_jam_and_detach":
        name = "jam_break" if caller.f_locals["is_jammed"] else "silent_for_T_dead"
    record(name, front)
    clear(front)


def state(f):
    side = "a" if f.attached_side == f.plate_ids[0] else "b"
    return f.attached_side, getattr(f, f"onset_{side}_years")


update = cf.update_fronts


def logged_update(world, *a, **k):
    NOW["t"] = world.elapsed_years
    before = {f.front_id: f for f in world.contact_fronts if f.attached_side >= 0}
    out = update(world, *a, **k)
    kept = {f.front_id for f in world.contact_fronts}
    alive = {state(f) for f in world.contact_fronts if f.attached_side >= 0}
    for fid, front in before.items():
        if fid not in kept:
            record("front_id_changed_slab_carried" if state(front) in alive else "front_removed", front)
    return out


cf._clear_attached_state = logged_clear
cf.update_fronts = logged_update
try:
    runpy.run_path(os.path.join(os.path.dirname(__file__), "trench_age_diagnostic.py"), run_name="__main__")
finally:
    total = sum(LENGTH.values()) or 1.0
    print("ENDS", json.dumps({r: {"n": COUNT[r], "length_share": round(LENGTH[r] / total, 3),
                                  "median_age_myr": sorted(AGES[r])[len(AGES[r]) // 2] if AGES[r] else None,
                                  "consumed_km_q25_q50_q75": [round(q) for q in np.quantile(CONSUMED[r], [0.25, 0.5, 0.75])],
                                  "share_under_150km": round(float(np.mean(np.array(CONSUMED[r]) < 150)), 2),
                                  "share_initial": round(INITIAL[r] / COUNT[r], 2)}
                              for r in COUNT}))
