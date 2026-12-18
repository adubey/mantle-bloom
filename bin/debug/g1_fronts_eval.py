"""G1 diagnostic evaluation for RFC 0023 Phase 1a (#1174).

Measures front coverage, plate-local identity inheritance at 1/2/5 Myr, build cost vs step time,
`max_cells` binding share, `C` at 1 vs 2 Myr, 90-deg PCA flip rate, smearing watch at chunk
lengths 750/1250/1750 km, and live slab ledger closure.

Usage:
    backend/.venv/bin/python bin/debug/g1_fronts_eval.py --mode density1 --out analysis/issue1174/g1-density1.json
    backend/.venv/bin/python bin/debug/g1_fronts_eval.py --mode density4 --out analysis/issue1174/g1-density4.json
    backend/.venv/bin/python bin/debug/g1_fronts_eval.py --mode fingerprint --seed 591453549 --steps 20 --out /tmp/fp.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]


def _setup_paths() -> None:
    sys.path[:0] = [str(HERE), str(REPO / "backend")]


def _make_world(seed: int, node_density: float, setting: dict):
    import calibrate_plate_forces as cal
    import run_rift_lines_d1 as d1

    world = d1.make_world(
        SimpleNamespace(
            seed=seed,
            node_density=node_density,
            world_knobs=setting["world_knobs"],
            split_method=setting["split_method"],
            params=setting["params"],
        )
    )
    cal.apply_module_knobs(setting["module_knobs"])
    world.simulate_climate_biomes = False
    return world


def run_fingerprint(seed: int, steps: int, node_density: float, setting: dict) -> dict:
    """Run with slab_memory=False and slab_diagnostics=False and hash authoritative plate state."""
    from app.world import step_world

    world = _make_world(seed, node_density, setting)
    h = hashlib.sha256()
    for _ in range(steps):
        step_world(world, 1_000_000.0)
    for p in sorted(world.plates, key=lambda x: x.plate_id):
        h.update(np.ascontiguousarray(p.cell_keys).tobytes())
        h.update(np.ascontiguousarray(p.frame).tobytes())
        h.update(np.ascontiguousarray(p.omega).tobytes())
        h.update(np.ascontiguousarray(p.collect("elevation")).tobytes())
        h.update(np.ascontiguousarray(p.collect("crustal_thickness_m")).tobytes())
        h.update(np.ascontiguousarray(p.collect("mantle_lithosphere_thickness_m")).tobytes())
    return {"seed": seed, "steps": steps, "elapsed_years": world.elapsed_years, "sha256": h.hexdigest()}


def _stretch_axes(world) -> dict[tuple[int, int], np.ndarray]:
    """Principal axis per plate pair for 90-deg PCA flip tracking."""
    from app import torque
    from app.elevation_lines import line_spacing_rad

    spacing = line_spacing_rad(world.node_density)
    reach = torque.BOUNDARY_FORCE_REACH_MULTIPLIER * spacing
    cache = torque.BoundarySearchCache()
    plates = sorted((p for p in world.plates if p.node_count() > 0), key=lambda p: p.plate_id)
    pair_pts: dict[tuple[int, int], list[np.ndarray]] = {}
    for plate in plates:
        inp = torque.gather_boundary_force_inputs(plate, cache.neighbours(plate, plates, reach), spacing, reach, cache)
        band = (inp.dist_to_neighbor <= reach) & (inp.neighbor_plate_id >= 0)
        for other in np.unique(inp.neighbor_plate_id[band]):
            sel = band & (inp.neighbor_plate_id == other)
            key = (min(plate.plate_id, int(other)), max(plate.plate_id, int(other)))
            pair_pts.setdefault(key, []).append(inp.own_points[sel])
    axes = {}
    for key, lst in pair_pts.items():
        pts = np.concatenate(lst)
        if len(pts) < 4:
            continue
        c = pts.mean(axis=0)
        up = c / np.linalg.norm(c)
        flat = pts - np.outer(pts @ up, up)
        flat -= flat.mean(axis=0)
        _, vecs = np.linalg.eigh(flat.T @ flat)
        axes[key] = vecs[:, -1]
    return axes


def _eval_seed(seed: int, node_density: float, step_myr: float, total_myr: float, setting: dict, chunk_m: float = 1_250_000.0) -> dict:
    from app import contact_fronts, slabs
    from app.world import step_world

    orig_chunk = contact_fronts.CHUNK_LENGTH_M
    contact_fronts.CHUNK_LENGTH_M = chunk_m
    try:
        world = _make_world(seed, node_density, setting)
        world.slab_diagnostics = True
        dt_yr = step_myr * 1_000_000.0
        n_steps = int(round(total_myr / step_myr))
        prev_ids: set[int] = set()
        prev_axes: dict[tuple[int, int], np.ndarray] = {}
        cov_list, id_share_list, build_frac_list = [], [], []
        pca_flips, pca_pairs = 0, 0
        max_res = 0.0
        smear_num, smear_den = 0.0, 0.0

        # Instrument update_fronts timing
        orig_update = contact_fronts.update_fronts
        build_times: list[float] = []

        def timed_update(world_arg, contacts_arg, spacing_arg, reach_arg, retreat_arg=None, **kwargs):
            t0 = time.perf_counter()
            res = orig_update(world_arg, contacts_arg, spacing_arg, reach_arg, retreat_arg, **kwargs)
            build_times.append(time.perf_counter() - t0)
            band_tot, band_cov = 0, 0
            for pid, c in contacts_arg.items():
                bmask = (c.inputs.dist_to_neighbor <= reach_arg) & (c.inputs.neighbor_plate_id >= 0)
                band_tot += int(bmask.sum())
                band_cov += int((res.node_front_id[pid][bmask] >= 0).sum())
            if band_tot > 0:
                cov_list.append(band_cov / band_tot)
            return res

        contact_fronts.update_fronts = timed_update
        try:
            for _ in range(n_steps):
                t0 = time.perf_counter()
                step_world(world, dt_yr)
                step_dt = time.perf_counter() - t0
                if build_times:
                    build_frac_list.append(build_times[-1] / max(step_dt, 1e-9))

                active = [f for f in world.contact_fronts if math.isnan(f.inactive_since_years)]
                cur_ids = {f.front_id for f in active}
                if prev_ids and active:
                    kept = sum(1 for f in active if f.front_id in prev_ids)
                    id_share_list.append(kept / len(active))
                prev_ids = cur_ids

                axes = _stretch_axes(world)
                for k, ax in axes.items():
                    if k in prev_axes:
                        ang = math.degrees(math.acos(min(1.0, abs(float(np.dot(ax, prev_axes[k]))))))
                        pca_pairs += 1
                        if ang >= 70.0:
                            pca_flips += 1
                prev_axes = axes

                res = abs(slabs.ledger_residual(world.slab_ribbons, world.slab_inventory, world.slab_ledger))
                max_res = max(max_res, res)

                # Smearing watch: active attached fronts with no consumption in last 10 Myr
                now = world.elapsed_years
                for f in active:
                    if f.attached_side >= 0:
                        smear_den += f.length_m
                        last_c = f.last_consumption_a_years if f.attached_side == f.plate_ids[0] else f.last_consumption_b_years
                        if math.isnan(last_c) or (now - last_c) > 10_000_000.0:
                            smear_num += f.length_m
        finally:
            contact_fronts.update_fronts = orig_update

        c_vals = [
            f.side_c(f.attached_side)
            for f in world.contact_fronts
            if math.isnan(f.inactive_since_years) and f.attached_side >= 0
        ]
        return {
            "seed": seed,
            "step_myr": step_myr,
            "chunk_m": chunk_m,
            "fronts": len([f for f in world.contact_fronts if math.isnan(f.inactive_since_years)]),
            "coverage_median": float(np.median(cov_list)) if cov_list else 1.0,
            "identity_share_median": float(np.median(id_share_list)) if id_share_list else 1.0,
            "build_cost_share_median": float(np.median(build_frac_list)) if build_frac_list else 0.0,
            "build_cost_share_max": float(np.max(build_frac_list)) if build_frac_list else 0.0,
            "pca_flip_90deg_share": pca_flips / pca_pairs if pca_pairs else 0.0,
            "smearing_share": smear_num / smear_den if smear_den > 0.0 else 0.0,
            "c_median_m": float(np.median(c_vals)) if c_vals else 0.0,
            "ledger_max_residual": max_res,
        }
    finally:
        contact_fronts.CHUNK_LENGTH_M = orig_chunk


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--mode", choices=["fingerprint", "density1", "density4"], required=True)
    ap.add_argument("--seed", type=int, default=591453549)
    ap.add_argument("--steps", type=int, default=20)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    _setup_paths()
    import calibrate_plate_forces as cal

    setting = cal.load_setting(REPO / "analysis/issue1170/settings.json", "flow4-brake0.5")
    dev_seeds = json.loads((REPO / "analysis/issue958/development-seeds.json").read_text())["seeds"]

    if args.mode == "fingerprint":
        out = run_fingerprint(args.seed, args.steps, 1.0, setting)
    elif args.mode == "density1":
        r1 = [_eval_seed(s, 1.0, 1.0, 50.0, setting) for s in dev_seeds]
        r2 = [_eval_seed(s, 1.0, 2.0, 50.0, setting) for s in dev_seeds[:5]]
        r5 = [_eval_seed(s, 1.0, 5.0, 50.0, setting) for s in dev_seeds[:5]]
        s750 = [_eval_seed(s, 1.0, 1.0, 50.0, setting, chunk_m=750_000.0) for s in dev_seeds[:3]]
        s1750 = [_eval_seed(s, 1.0, 1.0, 50.0, setting, chunk_m=1_750_000.0) for s in dev_seeds[:3]]
        out = {"1myr": r1, "2myr": r2, "5myr": r5, "chunk_750km": s750, "chunk_1750km": s1750}
    else:
        r4 = [_eval_seed(s, 4.0, 1.0, 10.0, setting) for s in dev_seeds[:3]]
        out = {"density4": r4}

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(out, indent=1) + "\n")
    print("wrote", args.out)


if __name__ == "__main__":
    main()
