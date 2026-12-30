#!/usr/bin/env python3
"""Settle a saved world's lakes and ice for the "Where the water is" lesson (#1220, milestone 8).

Runs the world's hydrology on, with the geography held fixed, until the lake stock and the ice stock
each change by under 0.5% over 1,000 model years (`backend/app/hydroclimate/settle.py`), and writes the
settled world as a save plus the trajectory.

  python3 bin/compute_budget.py check --run sim --gb 3
  backend/.venv/bin/python bin/debug/settle_water_world.py \\
      --save "$HOME/Documents/Mantle-Bloom Saves/earth-etopo2022.bloom" \\
      --out "$HOME/Documents/Mantle-Bloom Saves/earth-etopo2022-settled.bloom" \\
      --history analysis/issue1220/settle.json

Then keep the save in B2 (`python3 bin/b2_saves.py push --note "..." <out>`) and build the dataset from it
(`bin/debug/build_water_lesson.py --save <out> --build ...`), which records the save's SHA-256.
"""

from __future__ import annotations

import argparse
from dataclasses import asdict
import hashlib
import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from app.hydroclimate import settle  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--save", type=Path, required=True, help="saved world (.bloom) to settle")
    ap.add_argument("--out", type=Path, required=True, help="where to write the settled save")
    ap.add_argument("--history", type=Path, help="where to write the trajectory (JSON)")
    ap.add_argument("--chunk-years", type=float, default=settle.DEFAULT_CHUNK_YEARS)
    ap.add_argument("--refresh-years", type=float, default=settle.DEFAULT_REFRESH_YEARS)
    ap.add_argument("--window-years", type=float, default=settle.DEFAULT_WINDOW_YEARS)
    ap.add_argument("--max-years", type=float, default=settle.DEFAULT_MAX_YEARS)
    args = ap.parse_args()

    data = args.save.read_bytes()
    started = time.time()
    result = settle.settle_hydrology(
        data, chunk_years=args.chunk_years, refresh_years=args.refresh_years, window_years=args.window_years,
        max_years=args.max_years, log=lambda line: print(line, flush=True),
    )
    args.out.write_bytes(result.save_bytes)
    first, last = result.history[0], result.history[-1]
    summary = {
        "source_save": args.save.name,
        "source_sha256": hashlib.sha256(data).hexdigest(),
        "settled_save": args.out.name,
        "settled_sha256": hashlib.sha256(result.save_bytes).hexdigest(),
        "settled": result.settled,
        "years": result.years,
        "rule": {
            "tolerance": settle.SETTLE_TOLERANCE, "window_years": args.window_years, "chunk_years": args.chunk_years,
            "refresh_years": args.refresh_years, "max_years": args.max_years,
        },
        "lake_change_over_last_window": result.lake_change,
        "ice_change_over_last_window": result.ice_change,
        "first": asdict(first),
        "last": asdict(last),
        "seconds": round(time.time() - started, 1),
    }
    print(json.dumps(summary, indent=1))
    if args.history:
        args.history.write_text(json.dumps({**summary, "history": [asdict(p) for p in result.history]}, indent=1) + "\n")
    return 0 if result.settled else 1


if __name__ == "__main__":
    raise SystemExit(main())
