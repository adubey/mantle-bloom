#!/usr/bin/env python3
"""#1208 follow-up (read-only instrumentation): how much of the sediment arriving at a lake stays in it, and how much
settles in the channel just below it?

Erosion routes river sediment down `flow_target`, and wherever the stylized river speed is below a threshold, 15% of the
sediment passing a node settles there. Nothing asks whether the node is a lake. This probe wraps hydrology.route_downstream,
picks out the sediment call made by erosion.apply_erosion, and for each lake body (land nodes with lake_depth above 1 m, connected)
computes:
  inflow     sediment leaving any node outside the body (lake or not) whose flow_target is in the body
  own source erosion sourced at the body's own nodes
  retained   sediment kept at the body's nodes (per-node settling plus dead-end settlement)
  outflow    sediment leaving body nodes whose flow_target is outside the body
trap efficiency = retained / (inflow + own source), checked against retained + outflow.
It also records the share of sediment arriving at each of the first 10 river nodes below an outlet that settles there,
against river nodes that are neither lake nor within 10 hops below one. Control arm only; plates off; generated worlds.

    backend/.venv/bin/python -I analysis/issue1208/lake_trap.py --seed S --out DIR [--density 2]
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

from app import world as world_mod  # noqa: E402
from app.hydroclimate import hydrology  # noqa: E402

REC: dict = {}
HOPS = 10


def measure(f, res, source, retain_fraction) -> dict:
    hydro = f["hydro"]
    ocean = np.asarray(f["is_ocean_node"], dtype=bool)
    n = len(ocean)
    ft = np.asarray(hydro.flow_target, dtype=np.int64)
    area = np.asarray(f["area"], dtype=float)
    leave = np.asarray(res.through_flux, dtype=float)
    retained = np.asarray(res.retained, dtype=float) + np.asarray(res.sink_settlement, dtype=float)
    source = np.asarray(source, dtype=float)
    wet = (np.asarray(hydro.lake_depth) > hydrology.LAKE_MIN_VISIBLE_DEPTH_M) & ~ocean
    comps = hydrology.lake_components(wet, hydro.neighbor_idx)
    body_of = np.full(n, -1, dtype=np.int64)
    for b, c in enumerate(comps):
        body_of[np.asarray(c, dtype=np.int64)] = b
    inflow = np.zeros(len(comps)); outflow = np.zeros(len(comps)); kept = np.zeros(len(comps)); own = np.zeros(len(comps)); size = np.array([len(c) for c in comps])
    land = np.flatnonzero(~ocean)
    for b, c in enumerate(comps):
        c = np.asarray(c, dtype=np.int64)
        kept[b] = retained[c].sum(); own[b] = source[c].sum()
        tgt = ft[c]
        out = (tgt < 0) | (body_of[np.clip(tgt, 0, None)] != b) | ocean[np.clip(tgt, 0, None)]
        outflow[b] = leave[c][out & (tgt >= 0)].sum()
    src_nodes = land[ft[land] >= 0]
    t = ft[src_nodes]; into = (body_of[t] >= 0) & (body_of[t] != body_of[src_nodes])  # includes lake-to-lake transfers
    np.add.at(inflow, body_of[t[into]], leave[src_nodes[into]])
    arriving = inflow + own
    ok = arriving > 0
    resid = np.abs(arriving - kept - outflow)[ok] / arriving[ok] if ok.any() else np.zeros(1)
    overflowing = ok & (outflow > 0)
    def agg(mask):
        a = arriving[mask].sum()
        return {"bodies": int(mask.sum()), "trap_eff_flow_weighted": float(kept[mask].sum() / a) if a > 0 else None,
                "trap_eff_median": float(np.median(kept[mask] / arriving[mask])) if mask.any() else None,
                "share_bodies_below_50pct": float(np.mean(kept[mask] / arriving[mask] < 0.5)) if mask.any() else None}
    out = {"overflowing_all": agg(overflowing), "closed": agg(ok & (outflow <= 0)),
           "overflowing_nodes_1_2": agg(overflowing & (size <= 2)), "overflowing_nodes_3_10": agg(overflowing & (size > 2) & (size <= 10)),
           "overflowing_nodes_gt10": agg(overflowing & (size > 10)), "balance_resid_max": float(resid.max()), "balance_resid_median": float(np.median(resid))}
    # channel below outlets: hop 1..HOPS downstream of each outlet node's target
    arrive_node = leave + retained  # arriving flux at a land node (no evaporative loss in this call)
    near = np.zeros(n, dtype=bool); hop_stats = {h: [] for h in range(1, HOPS + 1)}
    for b, c in enumerate(comps):
        if not overflowing[b]:
            continue
        for i in np.asarray(c, dtype=np.int64):
            j = ft[i]
            if j < 0 or body_of[j] == b:
                continue
            for h in range(1, HOPS + 1):
                if j < 0 or ocean[j] or body_of[j] >= 0:
                    break
                near[j] = True
                if arrive_node[j] > 0:
                    hop_stats[h].append((retained[j] / arrive_node[j], retained[j] / area[j]))
                j = ft[j]
    ref = (~ocean) & (body_of < 0) & ~near & np.asarray(hydro.is_river, dtype=bool) & (arrive_node > 0)
    out["below_outlet_by_hop"] = {str(h): {"nodes": len(v), "mean_retained_share": float(np.mean([x[0] for x in v])) if v else None,
                                            "mean_retained_m": float(np.mean([x[1] for x in v])) if v else None} for h, v in hop_stats.items()}
    out["other_river_nodes"] = {"nodes": int(ref.sum()), "mean_retained_share": float(np.mean(retained[ref] / arrive_node[ref])) if ref.any() else None,
                                "mean_retained_m": float(np.mean(retained[ref] / area[ref])) if ref.any() else None}
    allhop = [x for v in hop_stats.values() for x in v]
    out["below_outlet_hops_1_3_mean_retained_m"] = float(np.mean([x[1] for h in (1, 2, 3) for x in hop_stats[h]])) if any(hop_stats[h] for h in (1, 2, 3)) else None
    out["below_outlet_all_hops_mean_retained_share"] = float(np.mean([x[0] for x in allhop])) if allhop else None
    return out


def install() -> None:
    orig = hydrology.route_downstream

    def wrapped(elevation, is_ocean, flow_target, source_amount, retain_fraction=None, *a, **k):
        res = orig(elevation, is_ocean, flow_target, source_amount, retain_fraction, *a, **k)
        f = sys._getframe(1).f_locals
        if "m" not in REC and retain_fraction is not None and source_amount is f.get("water_routed_vol") and "hydro" in f:
            REC["m"] = measure(f, res, source_amount, retain_fraction)
        return res

    hydrology.route_downstream = wrapped


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--density", type=float, default=2.0)
    ap.add_argument("--steps", type=int, default=20)
    ap.add_argument("--step-years", type=float, default=10_000.0)
    args = ap.parse_args()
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
        rows.append({"step": i + 1, **REC.get("m", {})})
        m = REC.get("m", {})
        print(args.seed, i + 1, m.get("overflowing_all"), flush=True)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / f"seed_{args.seed}.json").write_text(json.dumps({"seed": args.seed, "seconds": round(time.perf_counter() - t0, 1), "rows": rows}, indent=1) + "\n")


if __name__ == "__main__":
    main()
