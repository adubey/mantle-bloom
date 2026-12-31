#!/usr/bin/env python3
"""Issues #304 / #1471: how much rock the erosion step moves, per year, against Earth.

Loads a saved world, steps the whole model and sums `apply_erosion`'s budget, then reports
rates in km3/yr (and denudation in m/Myr). Gross terms count a load every time it moves;
`ocean_net_gain` is the land-to-sea flux. Earth: about 7.5 km3/yr reaches the sea (~20 Gt/yr)
and land lowers by roughly 50-60 m/Myr.

    cd backend
    .venv/bin/python ../bin/debug/measure_sediment_rates.py SAVE --years 10000 --steps 100 --out run.json
"""

from __future__ import annotations

import argparse
import json
import resource
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

from app import persistence  # noqa: E402
from app.hydroclimate import erosion  # noqa: E402
from app.world import step_world  # noqa: E402


def run(save: Path, years: float, steps: int, plates_fixed: bool) -> list[dict[str, float]]:
    world = persistence.load_world_bytes(save.read_bytes())
    if plates_fixed:
        world.simulate_plate_movement = False
    captured: dict[str, float] = {}
    # The world step's entry point, whose budget covers the whole step; `apply_erosion` alone
    # would report only one substep. The fallback measures revisions that predate substeps.
    name = "apply_erosion_substepped" if hasattr(erosion, "apply_erosion_substepped") else "apply_erosion"
    original = getattr(erosion, name)

    def capture(*args, **kwargs):
        result = original(*args, **kwargs)
        captured.update(result.budget)
        return result

    setattr(erosion, name, capture)
    rows = []
    for step in range(steps):
        start = time.perf_counter()
        step_world(world, years)
        rows.append({"step": step, "seconds": time.perf_counter() - start, **captured})
        if (step + 1) % 10 == 0:
            print(f"{save.name}: step {step + 1}/{steps}", file=sys.stderr, flush=True)
    return rows


def summarize(rows: list[dict[str, float]], years: float) -> dict[str, float]:
    span = years * len(rows)

    def rate(key: str) -> float:
        return sum(r[key] for r in rows) / span / 1e9  # km3/yr

    keys = [k for k in rows[0] if k.endswith("_m3") and (k.startswith(("source_", "land_", "ocean_", "deep_")))]
    out = {f"{k[:-3]}_km3_per_yr": rate(k) for k in keys if k in rows[0]}
    land_m2 = sum(r["land_area_m2"] for r in rows) / len(rows)
    out["land_denudation_m_per_myr"] = sum(r["land_substrate_removed_m3"] for r in rows) / land_m2 / (span / 1e6)
    out["seconds_per_step"] = sum(r["seconds"] for r in rows) / len(rows)
    out["peak_rss_mb"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1024 * 1024)
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("save", type=Path)
    parser.add_argument("--years", type=float, default=10_000.0)
    parser.add_argument("--steps", type=int, default=100)
    parser.add_argument("--plates-fixed", action="store_true")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    rows = run(args.save, args.years, args.steps, args.plates_fixed)
    summary = summarize(rows, args.years)
    print(json.dumps({k: float(f"{v:.4g}") for k, v in summary.items()}, indent=1))
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps({"summary": summary, "rows": rows}))


if __name__ == "__main__":
    main()
