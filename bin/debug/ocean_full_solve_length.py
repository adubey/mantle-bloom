#!/usr/bin/env python3
"""Issue #1421: does a longer full solve shrink the jump at each scheduled refresh?

Replays the production reuse chain (`ocean_reuse.solve`) over consecutive captured steps
(capture_ocean_inputs.py --schedule 110x10000) for several full-solve lengths. It reports each
chain's distance from a long spin-up on the same inputs, the step-to-step change in the ocean at
the scheduled refresh against an ordinary step, and what a full solve costs.

A variant `<D>` is the model with full solves of D days: the scheduled one continues from the
previous step. `rest<D>` instead restarts the scheduled one from rest, as #1429 did.

    backend/.venv/bin/python bin/debug/ocean_full_solve_length.py <capture>.pkl --out <out>.json
"""

from __future__ import annotations

import argparse
import json
import pickle
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
sys.path.insert(0, str(Path(__file__).resolve().parent))


def chain(records: list, variant: str) -> tuple[list, list[int]]:
    """Every step's state under one variant, and the indices of its scheduled refreshes."""
    from app.hydroclimate import ocean, ocean_reuse

    from_rest = variant.startswith("rest")
    ocean.CLIMATE_OCEAN_SPINUP_DAYS = float(variant.removeprefix("rest"))
    memory, states, scheduled = None, [], []
    # The memory only compares it between steps, and no captured run changes the rotation.
    omega = ocean.DEFAULT_OCEAN_OMEGA_RAD_S
    for i, record in enumerate(records):
        mesh, kwargs = record["mesh"], record["kwargs"]
        reuse = ocean_reuse.OceanReuse(memory, record["elapsed_years"])
        args = (mesh, record["wind_east"], record["wind_north"], record["sst_eq_c"])
        due = memory is not None and reuse.elapsed_years - memory.full_elapsed_years >= ocean_reuse.REFRESH_YEARS
        if due:
            scheduled.append(i)
        if from_rest and due:
            reuse.previous = None
        state = ocean_reuse.solve(
            *args, reuse, omega_rad_s=omega, params=kwargs["params"], deep_temp_c=kwargs["deep_temp_c"],
        )
        memory = reuse.memory
        states.append(state)
        assert i == 0 or reuse.refresh != "solver setup changed"
    return states, scheduled


def step_change(records: list, states: list, i: int) -> tuple[float, float]:
    """RMS change in current (share of RMS current) and SST from step i-1 to i, on shared cells."""
    a, b = records[i - 1]["mesh"], records[i]["mesh"]
    _, ia, ib = np.intersect1d(a.wet_indices, b.wet_indices, return_indices=True)
    old, new, w = states[i - 1], states[i], b.area_m2[ib]
    du = (new.u_surf_east[ib] - old.u_surf_east[ia]) ** 2 + (new.u_surf_north[ib] - old.u_surf_north[ia]) ** 2
    speed = new.u_surf_east[ib] ** 2 + new.u_surf_north[ib] ** 2
    dt = new.sst_c[ib] - old.sst_c[ia]
    return float(np.sqrt((w * du).sum() / (w * speed).sum())), float(np.sqrt(np.average(dt**2, weights=w)))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("capture", type=Path)
    ap.add_argument("--variants", default="rest180,rest720,rest1440,rest3600,180,720")
    ap.add_argument("--reference-days", type=float, default=7200.0)
    ap.add_argument("--sample", default="1,10,30,50,70,90,100,101,102,110", help="steps scored against the reference")
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()

    from compare_ocean_reuse import score, solve_from

    records = pickle.loads(args.capture.read_bytes())
    samples = [int(s) - 1 for s in args.sample.split(",") if int(s) <= len(records)]
    reference = {i: solve_from(records[i], None, args.reference_days) for i in samples}

    def against_reference(i, state):
        mesh = records[i]["mesh"]
        return score(mesh, state, reference[i], np.ones(mesh.n_wet, bool))

    result = {}
    for variant in args.variants.split(","):
        states, scheduled = chain(records, variant)
        rows = {i + 1: against_reference(i, states[i]) for i in samples}
        ordinary = [step_change(records, states, i) for i in range(2, len(records)) if i not in scheduled]
        jumps = [step_change(records, states, i) for i in scheduled]
        started = time.perf_counter()
        solve_from(records[samples[0]], None, float(variant.removeprefix("rest")))
        result[variant] = {
            "full_solve_s": time.perf_counter() - started, "scheduled_steps": [i + 1 for i in scheduled],
            "current_vs_reference": {s: r["current_rmse_over_rms"] for s, r in rows.items()},
            "sst_vs_reference_c": {s: r["sst_rmse"] for s, r in rows.items()},
            "ordinary_step_change": np.median(ordinary, axis=0).tolist(),
            "refresh_step_change": jumps,
        }
        args.out.write_text(json.dumps(result, indent=1))
        current = [r["current_rmse_over_rms"] for r in rows.values()]
        print(f"{variant:>8}: full solve {result[variant]['full_solve_s']:.1f} s | vs reference current "
              f"mean {np.mean(current):.1%} (" + " ".join(f"{s}:{r['current_rmse_over_rms']:.0%}" for s, r in rows.items())
              + f") sst mean {np.mean([r['sst_rmse'] for r in rows.values()]):.2f} | step change current "
              f"{result[variant]['ordinary_step_change'][0]:.1%} ordinary, "
              + ", ".join(f"{c:.1%}" for c, _ in jumps) + " at refresh", flush=True)


if __name__ == "__main__":
    main()
