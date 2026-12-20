#!/usr/bin/env python3
"""#1208 follow-up (scratch perturbation stack, no model change): the proposed changes together.

Arm parts joined by `+`, each a scratch hook from an earlier probe:
  ero10     erosion.RIVER_EROSION_COEFFICIENT x10                        (stacked_outlet_erosion.py)
  cap       the owner's bed-to-bed erosion cap                           (cap_probe.install(True))
  gw        groundwater as a slow river: a 40% share of dry-area runoff bypasses closed pits (no reach limit) and
            lakes seep with T = 0.1 m^2/s                                (slow_river_probe.py `bypass:0.4:inf` + `seep:0.1`)
  edge      rivers as directed channels on edges, not on nodes             (edge_channel.py, mode target)
  edgedown  a node's channel opens to every lower neighbour                 (edge_channel.py, mode downhill)
  edgebed   a node's channel opens to every neighbour below its channel floor (edge_channel.py, mode bed)
  mfd       river water split among all lower-bed neighbours             (mfd_routing.py; mfd1 = same machinery, one edge: must reproduce control)
  capture   lakes keep 100% of the sediment reaching them                (lake_capture_all.py)
The mesh is NOT a dynamic arm: no mesh hypsometry exists in the lake solve. At steps 10 and 20 the lake state is dumped so
mesh_wet_area.py can read the same lakes as a mesh afterwards.

    backend/.venv/bin/python -I analysis/issue1208/stack5.py --seed S --arm control|ero10+cap+gw+capture --out DIR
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
sys.path.insert(0, str(ROOT / "analysis" / "issue1274"))

import cap_probe  # noqa: E402
import edge_channel  # noqa: E402
import mfd_routing  # noqa: E402
import lake_capture_all as lca  # noqa: E402
import outlet_depth_probe as odp  # noqa: E402
import probe_arms  # noqa: E402
import slow_river_probe as srp  # noqa: E402

from app import world as world_mod  # noqa: E402
from app.hydroclimate import erosion  # noqa: E402
from app.plates import collect_all_channel_depth  # noqa: E402

DUMP_STEPS = (10, 20)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, required=True)
    ap.add_argument("--arm", required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--density", type=float, default=2.0)
    ap.add_argument("--steps", type=int, default=20)
    ap.add_argument("--step-years", type=float, default=10_000.0)
    args = ap.parse_args()
    parts = set(args.arm.split("+")) - {"control"}
    if parts & {"mfd", "mfd1"}:  # first, so the sediment-capture wrapper installed next sits above it
        mfd_routing.install(single="mfd1" in parts)
    odp.install(0.0)
    lca.ARM["capture"] = "capture" in parts
    lca.install()
    cap_probe.install("cap" in parts)
    if "ero10" in parts:
        erosion.RIVER_EROSION_COEFFICIENT *= 10.0
    if "gw" in parts:
        srp.parse_arm("bypass:0.4:inf+seep:0.1")
        srp.install()
    edge_mode = {"edge": "target", "edgedown": "downhill", "edgebed": "bed"}
    edge_part = next((p for p in parts if p in edge_mode), None)
    if edge_part:
        edge_channel.install(edge_mode[edge_part])
    t0 = time.perf_counter()
    world = world_mod.generate_world(args.seed, cratons_first=True, synthetic_relief=True, node_density=args.density)
    world.simulate_plate_movement = False
    odp.STATE["world"] = world
    edge_channel.STATE["world"] = world
    args.out.mkdir(parents=True, exist_ok=True)
    name = args.arm.replace("+", "_")
    rows = []
    for i in range(args.steps):
        lca.REC.clear()
        world_mod.step_world(world, args.step_years)
        h = world.hydrology_cache
        d = np.asarray(collect_all_channel_depth(h.plates_in_order), dtype=float)
        river = np.asarray(h.is_river, dtype=bool) & ~np.asarray(h.is_ocean, dtype=bool)
        met = probe_arms.metrics(world)
        row = {"step": i + 1, **lca.REC, "metrics": {k: met[k] for k in met if isinstance(met[k], (int, float))},
               "ledgers": {k: float(v) for k, v in met["ledgers"].items() if isinstance(v, (int, float))},
               "persisted_depth_p50_p90_river": [float(x) for x in np.percentile(d[river], [50, 90])] if river.any() else []}
        if "gw" in parts:
            row["gw"] = {"calls": len(srp.CTX["calls"]), "max_abs_runoff_conservation": max((abs(c["runoff_conservation"]) for c in srp.CTX["calls"]), default=0.0)}
        if parts & {"mfd", "mfd1"}:
            lg = mfd_routing.STATE["log"]
            row["mfd"] = {"graphs": len(lg), "nodes_multi_max": max((g["nodes_multi"] for g in lg), default=0), "land": lg[0]["land"] if lg else 0,
                          "mean_edges_multi": float(np.mean([g["mean_edges_multi"] for g in lg])) if lg else 0.0, "stuck_final_max": max((g["stuck_final"] for g in lg), default=0),
                          "stuck_initial_max": max((g["stuck_initial"] for g in lg), default=0), "route_residual_rel_max": max((abs(g.get("route_residual_rel", 0.0)) for g in lg), default=0.0),
                          "lake_outflow_nodes_max": max((g["lake_outflow_nodes"] for g in lg), default=0)}
            lg.clear()
        if edge_part:
            row["edge"] = edge_channel.LOG[-1] if edge_channel.LOG else None
            edge_channel.LOG.clear()
        rows.append(row)
        if i + 1 in DUMP_STEPS:
            srp.dump(world, args.out / f"{name}_{args.seed}_step{i + 1}.npz")
        print(args.arm, args.seed, i + 1, round(met["land_lake_area_mkm2"], 3), round(time.perf_counter() - t0), "s", flush=True)
    (args.out / f"{name}_{args.seed}.json").write_text(json.dumps({"arm": args.arm, "seed": args.seed, "seconds": round(time.perf_counter() - t0, 1), "rows": rows}, indent=1, default=float) + "\n")


if __name__ == "__main__":
    main()
