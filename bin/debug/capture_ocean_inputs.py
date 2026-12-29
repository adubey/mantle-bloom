#!/usr/bin/env python3
"""Issue #1421: record the inputs of every full ocean solve while stepping a saved world.

Candidates that reuse an old ocean solution can then be scored offline against the full solve on
the same inputs (bin/debug/compare_ocean_reuse.py), without stepping the world again.

    backend/.venv/bin/python bin/debug/capture_ocean_inputs.py <save> \\
        --schedule 10x10000,8x1000000 --out <captures>/young.pkl

`--schedule` is a comma-separated list of `<steps>x<years>` runs, taken in order. A run prefixed
`p:` moves the plates with climate off, which is far cheaper and records no solve: it opens a long
gap, with real coastline motion, between two recorded solves.
"""

from __future__ import annotations

import argparse
import pickle
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("save", type=Path)
    ap.add_argument("--schedule", required=True)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()

    from app import persistence
    from app import world as world_mod
    from app.hydroclimate import ocean

    records: list[dict] = []
    current = {"step": 0, "elapsed_years": 0.0}
    solve = ocean.solve_ocean_spinup

    def recording(mesh, wind_east, wind_north, sst_eq_c, **kwargs):
        started = time.perf_counter()
        state = solve(mesh, wind_east, wind_north, sst_eq_c, **kwargs)
        records.append(dict(
            current, mesh=mesh, wind_east=wind_east.copy(), wind_north=wind_north.copy(),
            sst_eq_c=sst_eq_c.copy(), solve_seconds=time.perf_counter() - started,
            # The reference is the full solve from rest, whatever the step itself did.
            kwargs=dict(
                {k: v for k, v in kwargs.items() if not k.startswith("initial_")},
                days=ocean.CLIMATE_OCEAN_SPINUP_DAYS,
            ),
        ))
        return state

    ocean.solve_ocean_spinup = recording
    world = persistence.load_world_bytes(args.save.read_bytes())
    args.out.parent.mkdir(parents=True, exist_ok=True)
    for run in args.schedule.split(","):
        plates_only = run.startswith("p:")
        steps, years = run.removeprefix("p:").split("x")
        world.simulate_climate_biomes = not plates_only
        for _ in range(int(steps)):
            current["step"] += 1
            current["elapsed_years"] += float(years)
            started = time.perf_counter()
            world_mod.step_world(world, float(years))
            if plates_only:
                print(f"step {current['step']} +{float(years):.0f} yr, plates only: "
                      f"{time.perf_counter() - started:.1f} s", flush=True)
                continue
            print(f"step {current['step']} +{float(years):.0f} yr: {time.perf_counter() - started:.1f} s, "
                  f"{records[-1]['mesh'].n_wet} wet, solve {records[-1]['solve_seconds']:.2f} s", flush=True)
            args.out.write_bytes(pickle.dumps(records))


if __name__ == "__main__":
    main()
