"""Gate S1a evaluation script for RFC 0023 Stage 1a passive 3-D slabs (#1271).

Runs development-seed checks only (never touches held-out seeds or seed 1208867245):
  1. `parity`: t=0 + 20 x 1 Myr plates-only state hash, live ledger residual, hm_ledger
     cross-check, and unfronted share (from `SlabLedger.routed_*`).
  2. `reload`: 10 x 1 Myr uninterrupted vs. 5 + v5 save/reload + 5 bit-identity check.
  3. `bench`: density-4 timing probe (mean/median seconds per step over 3 plates-only steps).

Usage:
  PYTHONPATH=backend backend/.venv/bin/python bin/debug/s1a_slab_eval.py parity --f-seed 0.20 --debug
  PYTHONPATH=backend backend/.venv/bin/python bin/debug/s1a_slab_eval.py reload
  PYTHONPATH=backend backend/.venv/bin/python bin/debug/s1a_slab_eval.py bench --steps 3
"""

from __future__ import annotations

import argparse
import hashlib
import json
import time

import numpy as np

from app import persistence, slabs, surface_parity, world as world_mod

DEV_SEED = 591453549


def _hash_fronts(world, *, include_slab_state: bool = False) -> str:
    h = hashlib.sha256()
    for f in world.contact_fronts:
        h.update(f"{f.front_id}|{f.plate_ids}|{f.boundary_class}".encode())
        if include_slab_state:
            h.update(
                (
                    f"|{f.attached_side}|{f.c_a_m!r}|{f.c_b_m!r}|{f.onset_a_years!r}|{f.onset_b_years!r}|"
                    f"{f.last_consumption_a_years!r}|{f.last_consumption_b_years!r}|"
                    f"{f.jam_clock_years!r}|{f.jam_break_age_years!r}|{f.last_jam_years!r}|"
                    f"{f.initial_slab_a}|{f.initial_slab_b}"
                ).encode()
            )
        h.update(np.ascontiguousarray(f.side_a_points, dtype=np.float64).tobytes())
        h.update(np.ascontiguousarray(f.side_b_points, dtype=np.float64).tobytes())
        h.update(np.ascontiguousarray(f.normal, dtype=np.float64).tobytes())
        pol = f.polarity
        if pol is not None:
            h.update(f"{pol.lower_plate_id}|{pol.source}|{pol.ambiguous}|{pol.fallback_basis}".encode())
    return h.hexdigest()


def _hash_slabs(world) -> str:
    h = hashlib.sha256()
    for col in slabs._RIBBON_FIELDS:
        h.update(np.ascontiguousarray(getattr(world.slab_ribbons, col)).tobytes())
    for col in slabs._INVENTORY_FIELDS:
        h.update(np.ascontiguousarray(getattr(world.slab_inventory, col)).tobytes())
    led = world.slab_ledger
    h.update(
        (
            f"{led.opening_balance_m3:.17g}|{led.assimilated_m3:.17g}|"
            f"{led.routed_subduction_m3:.17g}|{led.routed_ribbon_m3:.17g}|"
            f"{led.routed_other_side_m3:.17g}|{led.routed_unfronted_m3:.17g}|"
            f"{led.routed_continental_m3:.17g}"
        ).encode()
    )
    return h.hexdigest()


def _make_plates_only_world(seed: int, node_density: float, f_seed: float | None, debug: bool):
    kwargs = {
        "seed": seed,
        "node_density": node_density,
        "climate_density": 0.5,
        "fluid_density": 0.5,
    }
    if f_seed is not None:
        kwargs["slab_f_seed"] = f_seed
    w = world_mod.generate_world(**kwargs)
    w.simulate_climate_biomes = False
    if debug:
        w.debug_diagnostics = True
    return w


def cmd_parity(args: argparse.Namespace) -> None:
    w = _make_plates_only_world(args.seed, args.density, args.f_seed, args.debug)
    out = {
        "t0_state": surface_parity.state_hash(w),
        "t0_fronts": _hash_fronts(w),
        "steps": [],
    }
    has_slabs = hasattr(w, "slab_ledger") and hasattr(w, "slab_ribbons")
    max_res = 0.0
    for step_idx in range(1, args.steps + 1):
        world_mod.step_world(w, 1_000_000.0)
        out["steps"].append([step_idx, surface_parity.state_hash(w), _hash_fronts(w)])
        if has_slabs:
            max_res = max(max_res, abs(slabs.ledger_residual(w.slab_ribbons, w.slab_inventory, w.slab_ledger)))
    if has_slabs:
        led = w.slab_ledger
        out["opening_balance_m3"] = led.opening_balance_m3
        out["ribbon_m3"] = slabs.ribbon_volume(w.slab_ribbons)
        out["inventory_m3"] = slabs.inventory_volume(w.slab_inventory)
        out["assimilated_m3"] = led.assimilated_m3
        out["max_ledger_res"] = max_res
        out["routed_subduction_m3"] = led.routed_subduction_m3
        out["routed_unfronted_m3"] = led.routed_unfronted_m3
        out["routed_ribbon_m3"] = led.routed_ribbon_m3
        out["routed_other_side_m3"] = led.routed_other_side_m3
        out["routed_continental_m3"] = led.routed_continental_m3
        if args.debug and w.hm_source_sink_ledger:
            hm_sink = float(w.hm_source_sink_ledger["oceanic_and_deep_subduction"]["scopes"]["all"]["sink_m3"])
            out["hm_sink_m3"] = hm_sink
            if hm_sink > 0.0:
                out["hm_crosscheck_rel"] = abs(led.routed_subduction_m3 - hm_sink) / hm_sink
    print(json.dumps(out))


def cmd_reload(args: argparse.Namespace) -> None:
    w_full = _make_plates_only_world(args.seed, args.density, args.f_seed, False)
    w_split = _make_plates_only_world(args.seed, args.density, args.f_seed, False)
    for _ in range(5):
        world_mod.step_world(w_full, 1_000_000.0)
        world_mod.step_world(w_split, 1_000_000.0)
    w_split = persistence.load_world_bytes(persistence.save_world_bytes(w_split))
    for _ in range(5):
        world_mod.step_world(w_full, 1_000_000.0)
        world_mod.step_world(w_split, 1_000_000.0)
    out = {
        "state_exact": surface_parity.state_hash(w_full) == surface_parity.state_hash(w_split),
        "fronts_exact": _hash_fronts(w_full, include_slab_state=True) == _hash_fronts(w_split, include_slab_state=True),
        "slabs_exact": _hash_slabs(w_full) == _hash_slabs(w_split),
        "ledger_res": abs(slabs.ledger_residual(w_split.slab_ribbons, w_split.slab_inventory, w_split.slab_ledger)),
    }
    print(json.dumps(out))


def cmd_bench(args: argparse.Namespace) -> None:
    w = _make_plates_only_world(args.seed, args.density, args.f_seed, False)
    world_mod.step_world(w, 1_000_000.0)  # warm-up
    times = []
    for _ in range(args.steps):
        t0 = time.perf_counter()
        world_mod.step_world(w, 1_000_000.0)
        times.append(time.perf_counter() - t0)
    out = {
        "step_times_s": times,
        "mean_s": float(np.mean(times)),
        "median_s": float(np.median(times)),
        "n_ribbons": len(w.slab_ribbons) if hasattr(w, "slab_ribbons") else 0,
        "n_inventory": len(w.slab_inventory) if hasattr(w, "slab_inventory") else 0,
    }
    print(json.dumps(out))


def main() -> None:
    parser = argparse.ArgumentParser(description="Gate S1a passive 3-D slab evaluator")
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name in ("parity", "reload", "bench"):
        p = sub.add_parser(name)
        p.add_argument("--seed", type=int, default=DEV_SEED)
        p.add_argument("--density", type=float, default=1.0 if name != "bench" else 4.0)
        p.add_argument("--f-seed", type=float, default=None)
        p.add_argument("--debug", action="store_true")
        p.add_argument("--steps", type=int, default=20 if name == "parity" else 3)
    args = parser.parse_args()
    {"parity": cmd_parity, "reload": cmd_reload, "bench": cmd_bench}[args.cmd](args)


if __name__ == "__main__":
    main()
