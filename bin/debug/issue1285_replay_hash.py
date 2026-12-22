#!/usr/bin/env python3
"""Issue #1285: bit-identity of a loaded save across two checkouts.

Loads a save, steps it N times and prints a state hash (`surface_parity.state_hash`) plus a hash of
the hydrology fields after every step. Run it in a detached origin/main worktree and on the branch
with the same arguments; the lines must be identical, because loaded saves keep every #1285 option
off (class defaults).

    backend/.venv/bin/python bin/debug/issue1285_replay_hash.py SAVE.bloom --steps 2 --years 10000 --out OUT.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

from app import persistence, surface_parity  # noqa: E402
from app import world as world_mod  # noqa: E402


def field_hash(fields) -> str:
    digest = hashlib.sha256()
    for name in ("elevation", "lake_depth", "discharge_m3_s", "flow_target", "river_water_m"):
        digest.update(np.ascontiguousarray(getattr(fields, name)).tobytes())
    return digest.hexdigest()[:16]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("save", type=Path)
    ap.add_argument("--steps", type=int, default=2)
    ap.add_argument("--years", type=float, default=10_000.0)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    data = args.save.read_bytes()
    world = persistence.load_world_bytes(data)
    rows = []
    for step in range(1, args.steps + 1):
        t = time.perf_counter()
        world_mod.step_world(world, args.years)
        ledger = world.hydrology_cache.land_water_ledger
        rows.append({"step": step, "state_hash": surface_parity.state_hash(world), "hydrology_hash": field_hash(world.hydrology_cache),
                     "land_water_residual_m3": float(ledger.residual_m3) if ledger else None, "seconds": round(time.perf_counter() - t, 1)})
        print(json.dumps(rows[-1]), flush=True)
    args.out.write_text(json.dumps({"save_sha256": hashlib.sha256(data).hexdigest(), "rows": rows}, indent=1) + "\n")


if __name__ == "__main__":
    main()
