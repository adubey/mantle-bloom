#!/usr/bin/env python3
"""Issue #1421: score ways of reusing an old ocean solution against the full solve.

Reads a capture from capture_ocean_inputs.py. For each `old:new` pair of record indices, every
method starts the new step's solve from the old record's full solution and integrates it for
`--days`, and is compared with the 180-day solve from rest on the new inputs.

    backend/.venv/bin/python bin/debug/compare_ocean_reuse.py <capture>.pkl --pairs 0:4,9:10 \\
        --out <scratch>/scores.json

Methods: `rest` (no reuse: a short solve from rest), `id` (keep cells by global ID), `band<N>`
(ocean_splice with N-degree bands; `band0` squishes ring by ring).
"""

from __future__ import annotations

import argparse
import json
import pickle
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
sys.path.insert(0, str(Path(__file__).resolve().parent))


def full_solve(record):
    from app.hydroclimate import ocean

    return ocean.solve_ocean_spinup(
        record["mesh"], record["wind_east"], record["wind_north"], record["sst_eq_c"], **record["kwargs"],
    )


def solve_from(record, start: dict | None, days: float):
    """The production solve on `record`'s inputs for `days`, from `start` or from rest."""
    from app.hydroclimate import ocean

    kwargs = record["kwargs"]
    solver = ocean.create_ocean_solver(record["mesh"], kwargs["params"])
    solver.set_wind_cells(np.ascontiguousarray(record["wind_east"]), np.ascontiguousarray(record["wind_north"]))
    eq = np.ascontiguousarray(record["sst_eq_c"])
    solver.set_sst_eq(eq)
    solver.set_deep_temp(np.ascontiguousarray(kwargs["deep_temp_c"]))
    solver.set_sst(eq if start is None else np.ascontiguousarray(start["sst"]))
    if start is not None:
        solver.set_eta(np.ascontiguousarray(start["eta"]))
        solver.set_u_n(np.ascontiguousarray(start["u_n"]))
    if days > 0:
        total = days * ocean.SECONDS_PER_DAY
        steps = max(1, int(np.ceil(total / solver.max_stable_dt(kwargs["cfl_safety"]))))
        solver.step(steps, total / steps)
    return ocean.read_state(solver, include_surface_velocity=True)


def score(mesh, state, truth, coastal: np.ndarray) -> dict[str, float]:
    du = np.hypot(state.u_surf_east - truth.u_surf_east, state.u_surf_north - truth.u_surf_north)
    dt = state.sst_c - truth.sst_c
    weight = mesh.area_m2

    def rms(x, where):
        return float(np.sqrt(np.average(x[where] ** 2, weights=weight[where])))

    every = np.ones(mesh.n_wet, bool)
    speed = np.hypot(truth.u_surf_east, truth.u_surf_north)
    return {
        "current_rmse": rms(du, every), "coast_current_rmse": rms(du, coastal),
        "current_rmse_over_rms": rms(du, every) / rms(speed, every),
        "sst_rmse": rms(dt, every), "coast_sst_rmse": rms(dt, coastal), "sst_max": float(np.abs(dt).max()),
    }


def compare(old, new, methods: list[str], days: list[float], continent_cells: int) -> list[dict]:
    import ocean_splice

    old_state, truth = full_solve(old), full_solve(new)
    mesh = new["mesh"]
    ci, cj = ocean_splice.adjacency(mesh.nside, mesh.planet_radius_m)
    wet = np.zeros(mesh.n_global, bool)
    wet[mesh.wet_indices] = True
    shore = np.zeros(mesh.n_global, bool)
    shore[ci[wet[ci] & ~wet[cj]]] = True
    shore[cj[wet[cj] & ~wet[ci]]] = True
    coastal = shore[mesh.wet_indices]
    was_wet = np.zeros(mesh.n_global, bool)
    was_wet[old["mesh"].wet_indices] = True
    base = {
        "old_step": old["step"], "new_step": new["step"],
        "gap_years": new["elapsed_years"] - old["elapsed_years"],
        "flooded": int((wet & ~was_wet).sum()), "dried": int((was_wet & ~wet).sum()), "wet": int(wet.sum()),
    }
    rows = []
    for method in methods:
        started = time.perf_counter()
        start = None
        if method != "rest":
            band = 20.0 if method == "id" else float(method.removeprefix("band"))
            before, after = ocean_splice.paired_coasts(old["mesh"], mesh, band, continent_cells)
            picker = ocean_splice.identity_sources if method == "id" else ocean_splice.sources
            start = ocean_splice.transfer(old["mesh"], old_state, mesh, picker(before, after),
                                          old["sst_eq_c"], new["sst_eq_c"])
        transfer_s = time.perf_counter() - started
        for d in days:
            started = time.perf_counter()
            state = solve_from(new, start, d)
            rows.append(dict(
                base, method=method, days=d, transfer_s=transfer_s,
                solve_s=time.perf_counter() - started, **score(mesh, state, truth, coastal),
            ))
    return rows


def chain(records, method: str, days: float, continent_cells: int) -> list[dict]:
    """One full solve on `records[0]`, then each later record reuses the previous *reused* state,
    as a refresh schedule would."""
    import ocean_splice

    state, previous, rows = full_solve(records[0]), records[0], []
    for age, record in enumerate(records[1:], start=1):
        mesh = record["mesh"]
        band = 20.0 if method == "id" else float(method.removeprefix("band"))
        before, after = ocean_splice.paired_coasts(previous["mesh"], mesh, band, continent_cells)
        picker = ocean_splice.identity_sources if method == "id" else ocean_splice.sources
        start = ocean_splice.transfer(previous["mesh"], state, mesh, picker(before, after),
                                      previous["sst_eq_c"], record["sst_eq_c"])
        state, previous = solve_from(record, start, days), record
        scores = score(mesh, state, full_solve(record), np.ones(mesh.n_wet, bool))
        rows.append(dict(
            method=method, days=days, age=age, step=record["step"],
            **{k: v for k, v in scores.items() if not k.startswith("coast")},
        ))
    return rows


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("capture", type=Path)
    ap.add_argument("--pairs")
    ap.add_argument("--chain", help="first:last record indices, one full solve then reuse")
    ap.add_argument("--methods", default="rest,id,band0,band20,band40")
    ap.add_argument("--days", default="0,10,30,60")
    ap.add_argument("--continent-cells", type=int, default=12)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()

    records = pickle.loads(args.capture.read_bytes())
    rows = []
    if args.chain:
        first, last = (int(i) for i in args.chain.split(":"))
        for method in args.methods.split(","):
            for d in args.days.split(","):
                rows += chain(records[first:last + 1], method, float(d), args.continent_cells)
                args.out.write_text(json.dumps(rows, indent=1))
                print(f"{method} {d}d by age: " + "  ".join(
                    f"{r['age']}: cur {r['current_rmse_over_rms']:.3f} sst {r['sst_rmse']:.3f}/{r['sst_max']:.1f}"
                    for r in rows[-(last - first):]), flush=True)
        return
    for pair in args.pairs.split(","):
        old, new = (int(i) for i in pair.split(":"))
        rows += compare(records[old], records[new], args.methods.split(","),
                        [float(d) for d in args.days.split(",")], args.continent_cells)
        args.out.write_text(json.dumps(rows, indent=1))
        for r in rows:
            if r["old_step"] == records[old]["step"] and r["new_step"] == records[new]["step"]:
                print(f"{r['old_step']:>3}->{r['new_step']:<3} +{r['flooded']}/-{r['dried']} {r['method']:>7} "
                      f"{r['days']:>4.0f}d cur {r['current_rmse']:.4f} ({r['current_rmse_over_rms']:.2f}) "
                      f"coast {r['coast_current_rmse']:.4f} sst {r['sst_rmse']:.3f} coast {r['coast_sst_rmse']:.3f} "
                      f"max {r['sst_max']:.1f} | {r['transfer_s']:.2f}+{r['solve_s']:.2f}s", flush=True)


if __name__ == "__main__":
    main()
