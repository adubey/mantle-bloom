"""A/B physical-parity and marker-density check for #1316 (`volcano_marker`).

Usage:
  backend/.venv/bin/python bin/debug/volcano_marker_parity.py run \\
    --load <save.mbworld> --split-method great_circle|rift_lines \\
    --steps 20 --step-years 100000 --checkpoint-every 10 \\
    --arm baseline|branch --out <dir>

  backend/.venv/bin/python bin/debug/volcano_marker_parity.py compare <base_dir> <branch_dir>

Set ``MANTLE_BLOOM_BACKEND=<worktree>/backend`` when running the detached baseline arm
so each arm imports its own ``app`` package and compiled Rust extension.
"""

from __future__ import annotations

import argparse
import json
import os
import resource
import sys
import time
from pathlib import Path

import numpy as np


def _bootstrap_backend() -> None:
    backend = os.environ.get("MANTLE_BLOOM_BACKEND")
    if not backend:
        backend = str(Path(__file__).resolve().parents[2] / "backend")
    if backend not in sys.path:
        sys.path.insert(0, backend)


def _ledger_snapshot(world) -> dict[str, dict[str, float]]:
    from app import continental_ledger, cratons, terranes

    out: dict[str, dict[str, float]] = {}
    for label, mod in (
        ("continental", continental_ledger),
        ("craton", cratons),
    ):
        raw = getattr(world, f"{label}_material_ledger", None)
        if isinstance(raw, dict):
            out[label] = {k: float(v) for k, v in raw.items() if isinstance(v, (int, float))}
    _ = mod
    terr = getattr(world, "terrane_ledger", None)
    if isinstance(terr, dict):
        for src in terranes.SOURCES:
            if src in terr:
                out[f"terrane_{src}"] = {
                    k: float(v) for k, v in terr[src].items() if isinstance(v, (int, float))
                }
    return out


def _marker_metrics(world) -> dict[str, float | int]:
    from app.elevation_lines import effective_is_continental_from_codes, line_spacing_rad
    from app.surface_fields import SURFACE_FIELDS

    if "volcano_marker" not in SURFACE_FIELDS:
        return {"has_field": 0, "marked_cells": 0, "physical_volcanoes": 0, "marked_cont_area_frac": 0.0}

    spacing = line_spacing_rad(world.node_density)
    marked_cells = 0
    physical_volcanoes = 0
    total_cont_area = 0.0
    marked_cont_area = 0.0
    for plate in world.plates:
        if plate.node_count() == 0:
            continue
        marker = plate.collect("volcano_marker").astype(bool)
        physical = plate.collect("is_volcano").astype(bool)
        codes = plate.collect("crust_type_code")
        cont = effective_is_continental_from_codes(codes, plate.crust_type == "continental")
        areas = np.asarray(plate.accounting_areas_m2(spacing), dtype=float)
        marked_cells += int(marker.sum())
        physical_volcanoes += int(physical.sum())
        total_cont_area += float(areas[cont].sum())
        marked_cont_area += float(areas[cont & marker].sum())
    frac = (marked_cont_area / total_cont_area) if total_cont_area > 0.0 else 0.0
    return {
        "has_field": 1,
        "marked_cells": marked_cells,
        "physical_volcanoes": physical_volcanoes,
        "marked_cont_area_frac": frac,
    }


def _step_record(world, step: int, arm: str, wall_s: float, topo_bumps: int) -> dict:
    from app import surface_parity as sp
    from app.surface_fields import SURFACE_FIELDS

    exclude = ("volcano_marker",) if (arm == "branch" and "volcano_marker" in SURFACE_FIELDS) else ()
    plate_summary = [
        [int(p.plate_id), int(p.node_count()), int(getattr(p, "topology_revision", 0))]
        for p in sorted(world.plates, key=lambda pl: pl.plate_id)
    ]
    rec = {
        "step": step,
        "elapsed_years": float(world.elapsed_years),
        "state_hash": sp.state_hash(world, exclude=exclude) if exclude else sp.state_hash(world),
        "plates": plate_summary,
        "plume_count": len(world.mantle_plumes),
        "plume_heads_emplaced": int(getattr(world, "plume_heads_emplaced", 0)),
        "pending_magma": len(getattr(world, "pending_magma_parcels", ()) or ()),
        "topo_bumps": topo_bumps,
        "ledgers": _ledger_snapshot(world),
        "markers": _marker_metrics(world),
        "wall_s": wall_s,
    }
    return rec


def cmd_run(args: argparse.Namespace) -> int:
    _bootstrap_backend()
    from app import persistence
    from app import world as world_mod

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    world = persistence.load_world_bytes(Path(args.load).read_bytes())
    world.split_method = args.split_method
    world.simulate_climate_biomes = False

    prev_revs = {p.plate_id: int(getattr(p, "topology_revision", 0)) for p in world.plates}
    records = [_step_record(world, 0, args.arm, 0.0, 0)]
    total_wall = 0.0
    total_topo_bumps = 0
    for step in range(1, args.steps + 1):
        t0 = time.perf_counter()
        world_mod.step_world(world, args.step_years)
        dt = time.perf_counter() - t0
        total_wall += dt
        cur_revs = {p.plate_id: int(getattr(p, "topology_revision", 0)) for p in world.plates}
        bumps = sum(
            1 for pid, rev in cur_revs.items() if pid not in prev_revs or rev != prev_revs[pid]
        ) + sum(1 for pid in prev_revs if pid not in cur_revs)
        total_topo_bumps += bumps
        prev_revs = cur_revs
        records.append(_step_record(world, step, args.arm, dt, bumps))

    peak_rss_mb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1024 * 1024)
    summary = {
        "arm": args.arm,
        "split_method": args.split_method,
        "steps": args.steps,
        "step_years": args.step_years,
        "total_wall_s": total_wall,
        "total_topo_bumps": total_topo_bumps,
        "peak_rss_mb": peak_rss_mb,
        "records": records,
    }
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(
        f"{args.arm} ({args.split_method}): {args.steps} steps, "
        f"wall={total_wall:.2f}s, topo_bumps={total_topo_bumps}, "
        f"final_markers={records[-1]['markers']['marked_cells']}, "
        f"cont_frac={records[-1]['markers']['marked_cont_area_frac']:.5f}, "
        f"peak_rss={peak_rss_mb:.1f} MB"
    )
    return 0


def cmd_compare(args: argparse.Namespace) -> int:
    base = json.loads((Path(args.base_dir) / "summary.json").read_text(encoding="utf-8"))
    branch = json.loads((Path(args.branch_dir) / "summary.json").read_text(encoding="utf-8"))
    failures: list[str] = []

    if len(base["records"]) != len(branch["records"]):
        failures.append("Step count mismatch between baseline and branch.")
    for b, n in zip(base["records"], branch["records"]):
        step = b["step"]
        if b["state_hash"] != n["state_hash"]:
            failures.append(f"Step {step}: physical state_hash diverged ({b['state_hash']} vs {n['state_hash']})")
        if b["plates"] != n["plates"]:
            failures.append(f"Step {step}: plate/node/topology list diverged")
        if b["ledgers"] != n["ledgers"]:
            failures.append(f"Step {step}: ledger snapshot diverged")
        if b["plume_count"] != n["plume_count"] or b["plume_heads_emplaced"] != n["plume_heads_emplaced"]:
            failures.append(f"Step {step}: plume state diverged")

    if branch["records"][0]["markers"]["marked_cells"] != 0:
        failures.append("Step 0: expected 0 additional markers on pre-marker save")
    final_markers = branch["records"][-1]["markers"]
    if final_markers["marked_cont_area_frac"] > 0.03:
        failures.append(
            f"Density gate failed: marked continental area {final_markers['marked_cont_area_frac']:.4f} > 0.03"
        )

    wall_diff_pct = (
        100.0 * (branch["total_wall_s"] - base["total_wall_s"]) / max(base["total_wall_s"], 1e-9)
    )
    report = {
        "split_method": branch["split_method"],
        "steps": branch["steps"],
        "base_wall_s": round(base["total_wall_s"], 3),
        "branch_wall_s": round(branch["total_wall_s"], 3),
        "wall_diff_pct": round(wall_diff_pct, 2),
        "topo_bumps": branch["total_topo_bumps"],
        "final_markers": final_markers,
        "passed": not failures,
        "failures": failures,
    }
    print(json.dumps(report, indent=2))
    return 0 if not failures else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    run_p = sub.add_parser("run")
    run_p.add_argument("--load", required=True)
    run_p.add_argument("--split-method", choices=("great_circle", "rift_lines"), required=True)
    run_p.add_argument("--steps", type=int, default=200)
    run_p.add_argument("--step-years", type=float, default=100_000.0)
    run_p.add_argument("--checkpoint-every", type=int, default=100)
    run_p.add_argument("--arm", choices=("baseline", "branch"), required=True)
    run_p.add_argument("--out", required=True)
    run_p.set_defaults(func=cmd_run)

    cmp_p = sub.add_parser("compare")
    cmp_p.add_argument("base_dir")
    cmp_p.add_argument("branch_dir")
    cmp_p.set_defaults(func=cmd_compare)

    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
