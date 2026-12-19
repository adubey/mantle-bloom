#!/usr/bin/env python3
"""#1208 follow-up: does the breach carving budget explain the 10 to 5 kyr step-length threshold?

Scratch diagnostic, not a candidate model. The breach gate (breaching.breach_depressions) allows a cut of
BREACH_REFERENCE_CARVE_M_PER_MYR * dt, so a 5,000-year step allows 1.5 m and a 10,000-year step 3 m. This
probe runs the same 20,000 years on the Earth map (plates on, as in steps 2-4 of #1208) at a given step
length, and optionally tells the breach gate that its step was `--scale` times as long. Everything else
(climate, erosion, lake solve) sees the real step.

    backend/.venv/bin/python -I analysis/issue1208/breach_budget_probe.py --save <earth.bloom> --out <dir> \
        --step-years 5000 --scale 2 [--name NAME]

Per step it also records how many pits the gate saw by cost (climb in metres) and how many it breached.
"""

from __future__ import annotations

import argparse
import hashlib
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

import probe_arms  # noqa: E402

from app import persistence  # noqa: E402
from app import world as world_mod  # noqa: E402
from app.hydroclimate import breaching  # noqa: E402

TOTAL_YEARS = 20_000.0
LOG: list[dict] = []


def install(scale: float) -> None:
    original = breaching.breach_depressions

    def wrapped(elevation, is_ocean, neighbor_idx, channel_depth, carve_rate, years, *args, **kwargs):
        result = original(elevation, is_ocean, neighbor_idx, channel_depth, carve_rate, years * scale, *args, **kwargs)
        cost = np.asarray(result.cost_m)
        finite = lambda idx: np.asarray(cost[np.asarray(idx, dtype=np.int64)])  # noqa: E731
        entry = {"years": float(years), "gate_years": float(years * scale),
                 "breached": int(len(result.breached_pits)), "closed_too_costly_or_blocked": int(len(result.closed_pits)),
                 "endorheic": int(len(result.endorheic_pits)), "budget_m": float(min(breaching.BREACH_REFERENCE_CARVE_M_PER_MYR * years * scale / 1e6, breaching.BREACH_MAX_NOTCH_M))}
        if len(result.closed_pits):
            c = finite(result.closed_pits)
            entry["closed_cost_m_quantiles_10_50_90"] = [float(x) for x in np.percentile(c[np.isfinite(c)], [10, 50, 90])] if np.isfinite(c).any() else None
        if len(result.breached_pits):
            entry["breached_cost_m_median"] = float(np.median(finite(result.breached_pits)))
        LOG.append(entry)
        return result

    breaching.breach_depressions = wrapped


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--save", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--step-years", type=float, required=True)
    ap.add_argument("--scale", type=float, default=1.0)
    ap.add_argument("--name")
    args = ap.parse_args()
    install(args.scale)
    data = args.save.read_bytes()
    world = persistence.load_world_bytes(data)
    steps = int(round(TOTAL_YEARS / args.step_years))
    rows, t0 = [], time.perf_counter()
    for i in range(steps):
        world_mod.step_world(world, args.step_years)
        m = probe_arms.metrics(world)
        m.update(step=i + 1, elapsed_years=world.elapsed_years)
        rows.append(m)
    print(args.name, steps, "steps", round(rows[-1]["land_lake_area_mkm2"], 3), rows[-1]["bodies_land"], round(time.perf_counter() - t0), "s", flush=True)
    name = args.name or f"step{int(args.step_years)}_scale{args.scale:g}"
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / f"{name}.json").write_text(json.dumps({
        "name": name, "step_years": args.step_years, "gate_scale": args.scale, "steps": steps,
        "save_sha256": hashlib.sha256(data).hexdigest(), "seconds": round(time.perf_counter() - t0, 1),
        "final": rows[-1], "breach_log": LOG}, indent=1, default=float) + "\n")


if __name__ == "__main__":
    main()
