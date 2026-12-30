#!/usr/bin/env python3
"""Issue #1208, G2b: a linear lag between dry-area runoff and lake supply (scratch probe, no model change).

    backend/.venv/bin/python -I analysis/issue1208/lag_probe.py <earth-etopo2022.bloom> \
        --tau 0|10|100|1000 --schedule 2x10k|20x1k --out <dir>

Historical probe. Run at 0287772e, the G2b result commit. The solver now caches
source rates for an entire solve (#1422, #1474), so changing the rates at the
slice hook below no longer reproduces this experiment.

The lake solve runs in 100-year slices without early stop. Each slice's dry-runoff supply is replaced by
the outflow of a per-node linear store of time constant tau (exact update for constant inflow), starting
empty at step 1 and carried across steps. Wet-cell rain and meltwater are not lagged. tau = 0 is the control.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "bin" / "debug"))
sys.path.insert(0, str(HERE))

import lake_timescales as lt  # noqa: E402
import probe_arms  # noqa: E402

from app import persistence  # noqa: E402
from app import world as world_mod  # noqa: E402
from app.hydroclimate import lakes  # noqa: E402

STORE = {"V": None, "pts": None, "input": 0.0, "delivered": 0.0, "remaps": 0, "last_points": []}


def install_point_capture() -> None:
    from app import plates as plates_mod

    original = plates_mod.gather_node_positions

    def capture(plate_list):
        out = original(plate_list)
        STORE["last_points"] = (STORE["last_points"] + [np.asarray(out[0])])[-4:]
        return out

    # Every module that imported the name by value gets the wrapper, so the step's own call is seen.
    for name, module in list(sys.modules.items()):
        if name.startswith("app") and getattr(module, "gather_node_positions", None) is original:
            module.gather_node_positions = capture


def install_lag(tau_years: float) -> None:
    recorded_settle = lakes._settle_prognostic_slice

    def lagged(forest, depth, prev, dt, rates, climate, evap, subl, hyps, *rest, **kw):
        dry = np.maximum(np.asarray(climate.dry_runoff_m3_per_yr, dtype=float), 0.0)
        if STORE["V"] is None or len(STORE["V"]) != len(dry):
            pts = next((p for p in reversed(STORE["last_points"]) if len(p) == len(dry)), None)
            if pts is None:
                raise SystemExit("no node positions with the solve's node count; probe invalid")
            if STORE["V"] is None:
                STORE["V"] = np.zeros(len(dry))
            else:
                # Water in the store is extensive: move each old node's volume to the nearest new node.
                from scipy.spatial import cKDTree
                moved = np.zeros(len(dry))
                np.add.at(moved, cKDTree(pts).query(STORE["pts"])[1], STORE["V"])
                assert abs(moved.sum() - STORE["V"].sum()) <= 1e-9 * max(STORE["V"].sum(), 1.0)
                STORE["V"] = moved
                STORE["remaps"] += 1
            STORE["pts"] = pts
        decay = np.exp(-dt / tau_years)
        v0 = STORE["V"]
        v1 = v0 * decay + dry * tau_years * (1.0 - decay)
        delivered = v0 + dry * dt - v1
        STORE["V"] = v1
        STORE["input"] += float((dry * dt).sum())
        STORE["delivered"] += float(delivered.sum())
        eff = np.asarray(rates, dtype=float) - dry + delivered / dt
        return recorded_settle(forest, depth, prev, dt, eff, climate, evap, subl, hyps, *rest, **kw)

    lakes._settle_prognostic_slice = lagged


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("save", type=Path)
    ap.add_argument("--tau", type=float, required=True)
    ap.add_argument("--schedule", choices=("2x10k", "20x1k"), required=True)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    data = args.save.read_bytes()
    lt.install_recorder()
    if args.tau > 0:
        install_point_capture()
        install_lag(args.tau)
    world = persistence.load_world_bytes(data)
    world.lake_step_years = 100.0
    world.lake_stop_mode = "exhaust"
    steps, years = (2, 10000.0) if args.schedule == "2x10k" else (20, 1000.0)
    t0 = time.perf_counter()
    per_step = []
    for i in range(steps):
        world_mod.step_world(world, years)
        per_step.append({"step": i + 1, "store_km3": float(STORE["V"].sum() / 1e9) if STORE["V"] is not None else 0.0,
                         "lake_volume_km3": float(np.dot(world.hydrology_cache.lake_depth, world.hydrology_cache.hypsometry.area_m2) / 1e9)})
    final = probe_arms.metrics(world)
    final["land_water_residual_frac"] = final["ledgers"]["land_water_residual_frac"]
    args.out.mkdir(parents=True, exist_ok=True)
    record = lt.RECORD
    out = {"tau": args.tau, "schedule": args.schedule, "seconds": round(time.perf_counter() - t0, 1), "per_step": per_step,
           "store_remaps": STORE["remaps"], "store_identity": {"input_m3": STORE["input"], "delivered_m3": STORE["delivered"], "store_end_m3": float(STORE["V"].sum()) if STORE["V"] is not None else 0.0},
           "final": final, "first_step_slices": record[0]["slices"], "last_step_slices": record[-1]["slices"]}
    (args.out / f"tau{int(args.tau)}-{args.schedule}.json").write_text(json.dumps(out, indent=1))
    print(json.dumps({k: final[k] for k in ("lake_bodies", "land_lake_area_mkm2")}), per_step[-1])


if __name__ == "__main__":
    main()
