#!/usr/bin/env python3
"""Issue #1421: how far is a 180-day full solve from a settled ocean?

Solves one captured step (capture_ocean_inputs.py) from rest for several lengths and compares each
with a 20-year spin-up and with the 180-day one. With fixed inputs, a chain of k reused steps is a
spin-up of 180 + 10 k days.

    backend/.venv/bin/python bin/debug/ocean_spinup_length.py <capture>.pkl --record 5
"""

from __future__ import annotations

import argparse
import pickle
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

DAYS = (180, 280, 480, 1180, 3600, 7200)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("capture", type=Path)
    ap.add_argument("--record", type=int, default=5)
    args = ap.parse_args()

    from compare_ocean_reuse import score, solve_from

    record = pickle.loads(args.capture.read_bytes())[args.record]
    mesh = record["mesh"]
    states = {d: solve_from(record, None, d) for d in DAYS}
    every = np.ones(mesh.n_wet, bool)
    for days in DAYS[:-1]:
        long = score(mesh, states[days], states[DAYS[-1]], every)
        full = score(mesh, states[days], states[DAYS[0]], every)
        print(f"{days:5} d: vs {DAYS[-1]} d current {long['current_rmse_over_rms']:6.1%} sst {long['sst_rmse']:.2f} | "
              f"vs {DAYS[0]} d current {full['current_rmse_over_rms']:6.1%} sst {full['sst_rmse']:.2f}")


if __name__ == "__main__":
    main()
