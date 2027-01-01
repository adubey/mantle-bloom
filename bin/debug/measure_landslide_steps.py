#!/usr/bin/env python3
"""Issue #1471: cumulative landslide transfers over the same span at different step lengths.

Steps a saved world with plate movement off and lake capture on (the #304 convergence
controls) and sums the erosion budget's landslide volumes. Run it from the tree to measure.

    cd backend
    .venv/bin/python ../bin/debug/measure_landslide_steps.py SAVE --kyr 10 --span-kyr 1000
"""

from __future__ import annotations

import argparse
import hashlib
import json
import resource
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

from app import npz_save, persistence  # noqa: E402
from app.hydroclimate import erosion  # noqa: E402
from app.world import step_world  # noqa: E402

KEYS = {
    "gross": "mass_wasting_removed_m3",
    "continental": "continental_mass_wasting_removed_m3",
    "loose_cover": "mass_wasting_cover_m3",  # the rest of gross is substrate
    "continental_oceanic_net": "continental_mass_wasting_oceanic_net_m3",
}


def load(save: Path):
    # Saves older than fault radii (the #304 inputs) get the Earth default, in memory only.
    for name in ("Fault", "FaultSystem"):
        npz_save._BACKFILL_DCLIST_FIELDS["app.faults." + name] = {"planet_radius_km"}
    world = persistence.load_world_bytes(save.read_bytes())
    world.simulate_plate_movement = False
    world.lake_sediment_capture = True
    return world


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("save", type=Path)
    parser.add_argument("--kyr", type=float, required=True, help="step length")
    parser.add_argument("--span-kyr", type=float, default=1000.0)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    world = load(args.save)
    budgets: list[dict[str, float]] = []
    # The world step's own entry point: one merged budget per step, however many solves it took.
    original = erosion.apply_erosion_substepped

    def capture(*a, **kw):
        result = original(*a, **kw)
        budgets.append(result.budget)
        return result

    erosion.apply_erosion_substepped = capture
    steps = round(args.span_kyr / args.kyr)
    start = time.perf_counter()
    for _ in range(steps):
        step_world(world, args.kyr * 1000.0)
    summary = {name: sum(b[key] for b in budgets) / 1e15 for name, key in KEYS.items()}  # million km3
    per_100 = max(1, round(100.0 / args.kyr))
    summary["continental_per_100kyr"] = [
        round(sum(b[KEYS["continental"]] for b in budgets[i:i + per_100]) / 1e15, 3)
        for i in range(0, len(budgets), per_100)
    ]
    summary.update(
        save_sha256=hashlib.sha256(args.save.read_bytes()).hexdigest(), step_kyr=args.kyr, steps=steps,
        seconds=time.perf_counter() - start,
        peak_rss_mb=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1024 * 1024),
    )
    print(json.dumps(summary))
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(summary))


if __name__ == "__main__":
    main()
