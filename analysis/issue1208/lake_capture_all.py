#!/usr/bin/env python3
"""#1208 follow-up (scratch perturbation, no model change committed): what if lakes captured ALL the sediment that reaches them?

Arm `capture`: in erosion.apply_erosion's two river-sediment route_downstream calls (identified by `retain_fraction is the
caller's own retain_fraction`), every land node with lake_depth above hydrology.LAKE_MIN_VISIBLE_DEPTH_M gets a retain
fraction of 1.0, so nothing passes a lake's outlet. The existing _spread_lake_sediment then spreads the settled amount over
the lake. Arm `control` is unmodified. Erosion has no sediment-load term, so "more erosive power below an outlet" can only
arrive through deeper channels (the depth boost in _river_erosion_amount, and lower spill passages).

Per step it records lake area and volume, route residual, and, over river nodes within 1-3 hops below an outlet versus other
river nodes, the carved depth, fill, applied river erosion and persisted depth.

    backend/.venv/bin/python -I analysis/issue1208/lake_capture_all.py --seed S --arm control|capture --out DIR [--density 2]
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

import outlet_depth_probe as odp  # noqa: E402
import probe_arms  # noqa: E402

from app import world as world_mod  # noqa: E402
from app.hydroclimate import erosion, hydrology  # noqa: E402
from app.plates import collect_all_channel_depth  # noqa: E402

REC: dict = {}
ARM = {"capture": False}


def lake_masks(hydro, ocean):
    n = len(ocean)
    ft = np.asarray(hydro.flow_target, dtype=np.int64)
    wet = (np.asarray(hydro.lake_depth) > hydrology.LAKE_MIN_VISIBLE_DEPTH_M) & ~ocean
    comps = hydrology.lake_components(wet, hydro.neighbor_idx)
    body_of = np.full(n, -1, dtype=np.int64)
    for b, c in enumerate(comps):
        body_of[np.asarray(c, dtype=np.int64)] = b
    near = np.zeros(n, dtype=bool)
    for b, c in enumerate(comps):
        for i in np.asarray(c, dtype=np.int64):
            j = ft[i]
            if j < 0 or body_of[j] == b or ocean[j]:
                continue  # j is outside the body: this node is an outlet
            for _ in range(3):
                if j < 0 or ocean[j] or body_of[j] >= 0:
                    break
                near[j] = True
                j = ft[j]
    return wet, near


def install() -> None:
    orig_route = hydrology.route_downstream

    def route(elevation, is_ocean, flow_target, source_amount, retain_fraction=None, *a, **k):
        f = sys._getframe(1).f_locals
        is_sediment = retain_fraction is not None and retain_fraction is f.get("retain_fraction") and "hydro" in f
        if is_sediment and ARM["capture"]:
            hydro = f["hydro"]
            wet = (np.asarray(hydro.lake_depth) > hydrology.LAKE_MIN_VISIBLE_DEPTH_M) & ~np.asarray(is_ocean, dtype=bool)
            retain_fraction = np.where(wet, 1.0, retain_fraction)
        res = orig_route(elevation, is_ocean, flow_target, source_amount, retain_fraction, *a, **k)
        if is_sediment and "res" not in REC:
            tot = float(np.where(~np.asarray(is_ocean, dtype=bool), source_amount, 0.0).sum())
            REC["res"] = {"source_total_m3": tot, "residual_rel": float(res.residual / tot) if tot > 0 else 0.0,
                          "through_to_ocean_m3": float(np.sum(res.ocean_export)), "retained_m3": float(np.sum(res.retained)),
                          "sink_settlement_m3": float(np.sum(res.sink_settlement))}
        return res

    hydrology.route_downstream = route

    orig_growth = erosion._channel_width_growth

    def growth(discharge, dt_myr):
        f = sys._getframe(1).f_locals
        if "carved_m" in f and "channel_fill_m" in f:
            hydro, ocean = f["hydro"], np.asarray(f["is_ocean_node"], dtype=bool)
            river = np.asarray(hydro.is_river, dtype=bool) & ~ocean
            wet, near = lake_masks(hydro, ocean)
            area = np.asarray(f["area"], dtype=float)
            prior, new = np.asarray(f["prior_channel_depth"], dtype=float), np.asarray(f["new_channel_depth"], dtype=float)
            dep = np.clip(np.asarray(f["total_deposited"], dtype=float), 0.0, None)
            applied = np.asarray(f["applied_river"], dtype=float)
            out = {}
            for name, mask in (("below_outlet_1_3", river & near & ~wet), ("other_river", river & ~near & ~wet)):
                if not mask.any():
                    out[name] = None
                    continue
                out[name] = {"nodes": int(mask.sum()), "prior_depth_p50_mean": [float(np.median(prior[mask])), float(prior[mask].mean())],
                             "carved_mean": float(np.asarray(f["carved_m"], dtype=float)[mask].mean()),
                             "applied_river_mean": float(applied[mask].mean()),
                             "fill_mean": float(np.asarray(f["channel_fill_m"], dtype=float)[mask].mean()),
                             "deposited_mean": float(dep[mask].mean()), "new_depth_p50_mean": [float(np.median(new[mask])), float(new[mask].mean())],
                             "share_depth_zero": float(np.mean(new[mask] <= 0.0))}
            land = ~ocean
            out["lake_nodes"] = int(wet.sum())
            out["lake_deposition_km3"] = float(np.sum(dep[wet] * area[wet]) / 1e9)
            out["land_deposition_km3"] = float(np.sum(dep[land] * area[land]) / 1e9)
            out["land_erosion_km3"] = float(np.sum(np.asarray(f["erosion_amount"], dtype=float)[land] * area[land]) / 1e9)
            out["river_nodes"] = int(river.sum())
            out["river_depth_p50_mean_all"] = [float(np.median(new[river])), float(new[river].mean())] if river.any() else [0.0, 0.0]
            REC["depth"] = out
        return orig_growth(discharge, dt_myr)

    erosion._channel_width_growth = growth


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, required=True)
    ap.add_argument("--arm", choices=("control", "capture"), required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--density", type=float, default=2.0)
    ap.add_argument("--steps", type=int, default=20)
    ap.add_argument("--step-years", type=float, default=10_000.0)
    args = ap.parse_args()
    ARM["capture"] = args.arm == "capture"
    odp.install(0.0)
    install()
    t0 = time.perf_counter()
    world = world_mod.generate_world(args.seed, cratons_first=True, synthetic_relief=True, node_density=args.density)
    world.simulate_plate_movement = False
    odp.STATE["world"] = world
    rows = []
    for i in range(args.steps):
        REC.clear()
        world_mod.step_world(world, args.step_years)
        h = world.hydrology_cache
        d = np.asarray(collect_all_channel_depth(h.plates_in_order), dtype=float)
        river = np.asarray(h.is_river, dtype=bool) & ~np.asarray(h.is_ocean, dtype=bool)
        met = probe_arms.metrics(world)
        rows.append({"step": i + 1, **REC, "metrics": {k: met[k] for k in met if isinstance(met[k], (int, float))},
                     "persisted_depth_p50_p90_river": [float(x) for x in np.percentile(d[river], [50, 90])] if river.any() else []})
        print(args.arm, args.seed, i + 1, met["land_lake_area_mkm2"], REC.get("res", {}).get("residual_rel"), flush=True)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / f"{args.arm}_{args.seed}.json").write_text(json.dumps({"arm": args.arm, "seed": args.seed, "seconds": round(time.perf_counter() - t0, 1), "rows": rows}, indent=1) + "\n")


if __name__ == "__main__":
    main()
