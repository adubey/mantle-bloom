#!/usr/bin/env python3
"""#1208 follow-up (scratch perturbation, not a candidate model): what if river beds sat one wetted depth
below their cell mean at lake outlets?

Today `channel_depth` is carved rock and is 0 m at the median river node, so a lake's spill passage is the
cell mean. A real river's bed lies below the cell mean by about the depth of water it carries. This probe
lowers the passage elevation the lake hierarchy uses (breaching.BreachResult.passage_m and channel_passage_m)
at every river node by `scale * 0.27 * Q**0.39` metres, where Q is that node's discharge from the previous
step (hydraulic-geometry form d = c Q^f; c and f are recalled from Leopold and Maddock, not sourced here).
Nothing is persisted or carved, so no rock is removed: it is a knockout of "the spill sits at the cell mean".
Plates off, so node order is fixed. Step 1 has no previous discharge and is unperturbed.

    backend/.venv/bin/python -I analysis/issue1208/outlet_depth_probe.py --save <earth.bloom> --out <dir> --scale 1 [--name N]
"""
from __future__ import annotations

import argparse
import dataclasses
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

COEFF, EXPONENT = 0.27, 0.39
STATE: dict = {"world": None}
LOG: list[dict] = []


def install(scale: float) -> None:
    original = breaching.breach_depressions

    def wrapped(elevation, is_ocean, neighbor_idx, channel_depth, *args, **kwargs):
        result = original(elevation, is_ocean, neighbor_idx, channel_depth, *args, **kwargs)
        h = getattr(STATE["world"], "hydrology_cache", None)
        if scale == 0 or h is None or len(h.discharge_m3_s) != len(elevation):
            LOG.append({"applied": False})
            return result
        q = np.asarray(h.discharge_m3_s, dtype=float)
        river = np.asarray(h.is_river, dtype=bool) & ~np.asarray(is_ocean, dtype=bool) & (q > 0)
        extra = np.where(river, scale * COEFF * np.power(np.where(q > 0, q, 1.0), EXPONENT), 0.0)
        LOG.append({"applied": True, "river_nodes": int(river.sum()),
                    "extra_m_quantiles_10_50_90": [float(x) for x in np.percentile(extra[river], [10, 50, 90])] if river.any() else []})
        return dataclasses.replace(result, passage_m=result.passage_m - extra, channel_passage_m=result.channel_passage_m - extra)

    breaching.breach_depressions = wrapped


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--save", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--scale", type=float, required=True)
    ap.add_argument("--steps", type=int, default=10)
    ap.add_argument("--step-years", type=float, default=10_000.0)
    ap.add_argument("--name")
    args = ap.parse_args()
    install(args.scale)
    data = args.save.read_bytes()
    world = persistence.load_world_bytes(data)
    world.simulate_plate_movement = False
    STATE["world"] = world
    rows, t0 = [], time.perf_counter()
    for i in range(args.steps):
        world_mod.step_world(world, args.step_years)
        m = probe_arms.metrics(world)
        m.update(step=i + 1, elapsed_years=world.elapsed_years)
        rows.append(m)
        print(i + 1, round(m["land_lake_area_mkm2"], 3), round(m["volume_km3_total"]), m["bodies_land"], flush=True)
    name = args.name or f"scale{args.scale:g}"
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / f"{name}.json").write_text(json.dumps({
        "name": name, "scale": args.scale, "coeff": COEFF, "exponent": EXPONENT, "steps": args.steps, "step_years": args.step_years,
        "save_sha256": hashlib.sha256(data).hexdigest(), "seconds": round(time.perf_counter() - t0, 1),
        "rows": rows, "log": LOG}, indent=1, default=float) + "\n")


if __name__ == "__main__":
    main()
