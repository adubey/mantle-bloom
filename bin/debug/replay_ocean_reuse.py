#!/usr/bin/env python3
"""Issue #1421: step a saved world on one backend, recording each step's ocean and rain fields,
then compare two such runs.

    python bin/debug/replay_ocean_reuse.py run <save> --backend <tree>/backend --steps 30 \
        --out <scratch>/control.npz
    python bin/debug/replay_ocean_reuse.py compare <scratch>/control.npz <scratch>/branch.npz

Every step is `--step-years` long. `run` also records each step's wall time and how long its
ocean solve integrated (simulated days), from which the full solves can be counted.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np


def run(args) -> None:
    sys.path.insert(0, str(args.backend.resolve()))
    from app import persistence
    from app import world as world_mod
    from app.hydroclimate import ocean

    days: list[float] = []
    solve = ocean.solve_ocean_spinup

    def recording(*a, **kwargs):
        days.append(kwargs["days"])
        return solve(*a, **kwargs)

    ocean.solve_ocean_spinup = recording
    world = persistence.load_world_bytes(args.save.read_bytes())
    fields: dict[str, list] = {k: [] for k in ("sst", "u", "v", "rain", "air", "ocean_mask", "seconds", "days")}
    for step in range(args.steps):
        solves = len(days)
        started = time.perf_counter()
        world_mod.step_world(world, args.step_years)
        fields["seconds"].append(time.perf_counter() - started)
        fields["days"].append(days[-1] if len(days) > solves else 0.0)
        c = world.climate_cache
        for key, value in (("sst", c.ocean_temperature_c), ("u", c.current_u), ("v", c.current_v),
                           ("rain", c.precipitation_mm), ("air", c.air_temperature_c), ("ocean_mask", c.is_ocean)):
            fields[key].append(np.asarray(value, dtype=np.float32))
        print(f"step {step + 1}: {fields['seconds'][-1]:.1f} s, ocean {fields['days'][-1]:.0f} d", flush=True)
        if (step + 1) % 10 and step + 1 < args.steps:
            continue
        args.out.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(args.out, lat=c.lat_deg, **{k: np.array(v) for k, v in fields.items()})


def compare(args) -> None:
    a, b = np.load(args.control), np.load(args.branch)
    weight = np.cos(np.radians(a["lat"]))[:, None]

    def mean(x, mask):
        w = weight * mask
        return float((x * w).sum() / w.sum())

    rows = []
    for i in range(len(a["seconds"])):
        both = (a["ocean_mask"][i] > 0) & (b["ocean_mask"][i] > 0)
        land = (a["ocean_mask"][i] == 0) & (b["ocean_mask"][i] == 0)
        speed2 = mean(a["u"][i] ** 2 + a["v"][i] ** 2, both)
        rows.append({
            "step": i + 1, "days": float(b["days"][i]),
            "sst_rmse_c": mean((a["sst"][i] - b["sst"][i]) ** 2, both) ** 0.5,
            "current_rmse_share": (mean((a["u"][i] - b["u"][i]) ** 2 + (a["v"][i] - b["v"][i]) ** 2, both) / speed2) ** 0.5,
            "land_air_rmse_c": mean((a["air"][i] - b["air"][i]) ** 2, land) ** 0.5,
            "land_rain_rmse_mm": mean((a["rain"][i] - b["rain"][i]) ** 2, land) ** 0.5,
            "land_rain_mm": [mean(a["rain"][i], land), mean(b["rain"][i], land)],
            "mask_differs": int(((a["ocean_mask"][i] > 0) != (b["ocean_mask"][i] > 0)).sum()),
        })
    summary = {
        "seconds_per_step": [float(np.median(a["seconds"])), float(np.median(b["seconds"]))],
        "full_solves": int((b["days"] > 100).sum()), "steps": len(rows),
        **{k: float(np.mean([r[k] for r in rows]))
           for k in ("sst_rmse_c", "current_rmse_share", "land_air_rmse_c", "land_rain_rmse_mm")},
    }
    print(json.dumps(summary, indent=1))
    if args.out:
        args.out.write_text(json.dumps({"summary": summary, "steps": rows}, indent=1))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(required=True)
    r = sub.add_parser("run")
    r.add_argument("save", type=Path)
    r.add_argument("--backend", type=Path, required=True)
    r.add_argument("--steps", type=int, default=30)
    r.add_argument("--step-years", type=float, default=10_000.0)
    r.add_argument("--out", type=Path, required=True)
    r.set_defaults(func=run)
    c = sub.add_parser("compare")
    c.add_argument("control", type=Path)
    c.add_argument("branch", type=Path)
    c.add_argument("--out", type=Path)
    c.set_defaults(func=compare)
    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
