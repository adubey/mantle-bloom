#!/usr/bin/env python3
"""Issue #1321 diagnostic: trace fine-step shoreline water-inventory transitions.

Runs only the fine schedule (default 50 x 1 Myr) for a single RFC 0025 G7 row without
running the coarse schedule or renders. Records provenance, per-step inventory metrics,
and frozen-state counterfactual diagnostics at the first failing transition.

Usage:
    PYTHONPATH=backend:bin/debug:<issue>/bin/debug backend/.venv/bin/python \
        -m probe_1321_shoreline \
        --expected-root "$PWD" \
        --cohort heldout \
        --row large_low_g:1:14229705 \
        --stop-after-recovery \
        --out "$captures/baseline/large_low_g-14229705.json"

    # Earth-default parity check (G0 seed 11 config):
    PYTHONPATH=backend:bin/debug:<issue>/bin/debug backend/.venv/bin/python \
        -m probe_1321_shoreline \
        --expected-root "$PWD" \
        --earth-parity \
        --out "$captures/baseline/earth-parity.json"
"""

from __future__ import annotations

import argparse
import hashlib
import subprocess
import sys
import time
import types
from pathlib import Path
from typing import Any

import numpy as np

# NOTE: Intentionally do NOT insert this file's parent repo into sys.path.
# The caller supplies PYTHONPATH with the target checkout's backend and bin/debug first
# so baseline runs always import the baseline tree (plan v2 N2).
import app  # noqa: E402
from app import world as world_mod  # noqa: E402
from app.hydroclimate import _glacier_rust, eustasy, hydrology_ocean  # noqa: E402
from app import planet  # noqa: E402
from app.plates import (  # noqa: E402
    collect_all_accounting_areas_m2,
    collect_all_glacier_depth,
    collect_all_lake_depth,
    collect_all_lake_ice,
    collect_all_river_water,
)
from app.elevation_lines import line_spacing_rad  # noqa: E402
import planet_gate_lib  # noqa: E402
import planet_stepped_gate as gate  # noqa: E402


def _parse_row_spec(spec: str) -> tuple[str, int, int]:
    """Parse '<label>:<cohort_index>:<seed>' strictly."""
    parts = spec.split(":")
    if len(parts) != 3:
        raise ValueError(f"Expected row spec '<label>:<index>:<seed>', got {spec!r}")
    label, idx_s, seed_s = parts
    return label, int(idx_s), int(seed_s)


def _select_entry(cohort: str, row_spec: str) -> tuple[str, int, dict, dict]:
    """Select the exact cohort entry and validate its label and seed."""
    label, index, expected_seed = _parse_row_spec(row_spec)
    worlds = gate._g7_worlds()
    if label not in worlds:
        raise ValueError(f"Unknown G7 label {label!r}; expected one of {sorted(worlds)}")
    entries = planet_gate_lib.cohort_entries(cohort)
    if index < 0 or index >= len(entries):
        raise IndexError(f"Cohort {cohort!r} index {index} out of range (len={len(entries)})")
    entry = entries[index]
    actual_seed = int(entry["seed"])
    if actual_seed != expected_seed:
        raise ValueError(
            f"Cohort {cohort!r}[{index}] has seed {actual_seed}, expected {expected_seed}"
        )
    return label, index, entry, worlds[label]


def _git_sha(root: Path, ref: str) -> str | None:
    try:
        out = subprocess.check_output(
            ["git", "-C", str(root), "rev-parse", ref],
            stderr=subprocess.DEVNULL,
            text=True,
        )
        return out.strip()
    except (subprocess.SubprocessError, FileNotFoundError):
        return None


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _assert_inside_root(label: str, mod_file: str | None, root: Path) -> str:
    if not mod_file:
        raise RuntimeError(f"Module {label} has no __file__")
    resolved = Path(mod_file).resolve()
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise RuntimeError(
            f"Import provenance violation: {label} resolved to {resolved}, outside {root}"
        ) from exc
    return str(resolved)


def _collect_provenance(expected_root: Path) -> dict[str, Any]:
    root = expected_root.resolve()
    imports = {
        "app": _assert_inside_root("app", getattr(app, "__file__", None), root),
        "world": _assert_inside_root("app.world", getattr(world_mod, "__file__", None), root),
        "eustasy": _assert_inside_root("app.hydroclimate.eustasy", getattr(eustasy, "__file__", None), root),
        "planet_stepped_gate": _assert_inside_root(
            "planet_stepped_gate", getattr(gate, "__file__", None), root
        ),
        "planet_gate_lib": _assert_inside_root(
            "planet_gate_lib", getattr(planet_gate_lib, "__file__", None), root
        ),
    }
    return {
        "expected_root_name": root.name,
        "head_sha": _git_sha(root, "HEAD"),
        "origin_main_sha": _git_sha(root, "origin/main"),
        "code_fingerprint": planet_gate_lib.code_fingerprint(),
        "probe_sha256": _file_sha256(Path(__file__).resolve()),
        "python_version": sys.version.split()[0],
        "rust_available": bool(_glacier_rust.RUST_AVAILABLE),
        "imports_verified": sorted(imports.keys()),
    }


def _array_hash(arr: Any) -> str:
    data = np.ascontiguousarray(np.asarray(arr))
    return hashlib.sha256(data.tobytes()).hexdigest()[:16]


def _world_state_hash(world: world_mod.World) -> dict[str, Any]:
    """Compact deterministic hashes for Earth-control reconstruction and parity checks."""
    hydro = getattr(world, "hydrology_cache", None)
    clim = getattr(world, "climate_cache", None)
    out: dict[str, Any] = {
        "elapsed_years": float(world.elapsed_years),
        "steps_taken": int(world.steps_taken),
        "sea_level_m": float(world.sea_level_m),
        "ocean_water_volume_m3": float(getattr(world, "ocean_water_volume_m3", 0.0) or 0.0),
        "plate_count": len(world.plates),
    }
    if world.plates:
        elev = np.concatenate([p.collect("elevation") for p in world.plates if p.node_count()])
        out["elevation_hash"] = _array_hash(elev)
        out["lake_depth_hash"] = _array_hash(collect_all_lake_depth(world.plates))
        out["glacier_depth_hash"] = _array_hash(collect_all_glacier_depth(world.plates))
    if hydro is not None and getattr(hydro, "is_ocean", None) is not None:
        out["is_ocean_hash"] = _array_hash(hydro.is_ocean)
    if clim is not None:
        for name in ("air_temperature_c", "ocean_temperature_c", "precipitation_mm", "biome_ids"):
            val = getattr(clim, name, None)
            if val is not None:
                out[f"{name}_hash"] = _array_hash(val)
    return out


def _trapped_breakdown(world: world_mod.World, areas_m2: np.ndarray) -> dict[str, float]:
    """Decompose trapped water into ice, visible lake liquid, lake ice, and river water."""
    if not world.plates:
        return {"glacier_m3": 0.0, "lake_liquid_m3": 0.0, "lake_ice_m3": 0.0, "river_m3": 0.0}
    ice_col = eustasy.ice_water_column_m(world)
    lake_d = np.clip(collect_all_lake_depth(world.plates), 0.0, None)
    lake_i = np.clip(collect_all_lake_ice(world.plates), 0.0, None)
    river_d = np.clip(collect_all_river_water(world.plates), 0.0, None)
    vis = lake_d >= eustasy._LAKE_MIN_TRAPPED_DEPTH_M
    return {
        "glacier_m3": float(np.dot(areas_m2, ice_col)),
        "lake_liquid_m3": float(np.dot(areas_m2[vis], lake_d[vis])),
        "lake_ice_m3": float(np.dot(areas_m2, lake_i)),
        "river_m3": float(np.dot(areas_m2, river_d)),
    }


def _step_summary(world: world_mod.World, step_index: int, start_age: float, inv: dict) -> dict:
    tol = float(inv["solver_tolerance_m3"])
    res = float(inv["shoreline_residual_m3"])
    ratio = res / tol if tol > 0.0 else float("inf")
    areas = (
        collect_all_accounting_areas_m2(world.plates, line_spacing_rad(world.node_density))
        if world.plates else np.zeros(0)
    )
    splits, merges = gate._event_counts(world, start_age)
    hydro = getattr(world, "hydrology_cache", None)
    is_ocean = getattr(hydro, "is_ocean", None) if hydro is not None else None
    return {
        "step_index": step_index,
        "elapsed_years": float(world.elapsed_years),
        "steps_taken": int(world.steps_taken),
        "plate_count": len(world.plates),
        "split_events_total": splits,
        "merge_events_total": merges,
        "sea_level_m": float(world.sea_level_m),
        "ocean_water_volume_m3": float(inv["ocean_water_volume_m3"]),
        "liquid_ocean_water_volume_m3": float(inv["liquid_ocean_water_volume_m3"]),
        "trapped_water_volume_m3": float(inv["trapped_water_volume_m3"]),
        "shoreline_residual_m3": res,
        "solver_tolerance_m3": tol,
        "residual_over_tolerance": ratio,
        "shoreline_residual_relative": float(inv["shoreline_residual_relative"]),
        "shoreline_matches_budget": bool(inv["checks"]["shoreline_matches_budget"]),
        "checks": dict(inv["checks"]),
        "signed_residual_m3": float(
            inv["liquid_ocean_water_volume_m3"]
            + inv["trapped_water_volume_m3"]
            - inv["ocean_water_volume_m3"]
        ),
        "trapped_breakdown": _trapped_breakdown(world, areas) if len(areas) else {},
        "ocean_node_count": int(np.sum(is_ocean)) if is_ocean is not None else None,
        "total_node_count": int(len(areas)),
    }


def _analyze_frozen_failure(world: world_mod.World) -> dict[str, Any]:
    """Run read-only counterfactual checks on a failing step's frozen state."""
    elevations, areas_m2 = eustasy.hypsometry(world)
    ice_water_m = eustasy.ice_water_column_m(world)
    trapped = eustasy.trapped_water_volume_m3(world)
    total = float(world.ocean_water_volume_m3)
    target = max(0.0, total - trapped)
    sea_level = float(world.sea_level_m)
    tol = eustasy._SOLVE_TOLERANCE_M * float(np.sum(areas_m2)) / max(len(elevations), 1)
    anchor = eustasy._seed_anchor(world, elevations, None, None)
    info: dict[str, Any] = {
        "has_anchor": anchor is not None,
        "sea_level_m": sea_level,
        "target_liquid_m3": target,
        "tolerance_m3": tol,
    }
    if anchor is None:
        return info

    neighbor_idx, seed_is_ocean = anchor
    floor = eustasy._liquid_floor(elevations, ice_water_m)
    levels = eustasy._seeded_flood_levels(elevations, neighbor_idx, seed_is_ocean)

    # Compare solver's flood-level mask with independent observer mask (H2 check).
    flood_mask = levels <= sea_level
    obs_mask = eustasy._ocean_connected_mask(
        world, elevations, sea_level, areas_m2=areas_m2,
        seed_is_ocean=seed_is_ocean, seed_neighbor_idx=neighbor_idx,
    )
    info["flood_vs_observer_diff_nodes"] = int(np.sum(flood_mask != obs_mask))
    info["flood_vol_at_level_m3"] = float(
        eustasy.total_water_volume_m3(floor[flood_mask], areas_m2[flood_mask], sea_level)
    )
    info["obs_vol_at_level_m3"] = float(
        eustasy.total_water_volume_m3(floor[obs_mask], areas_m2[obs_mask], sea_level)
    )

    # Find the exact capacity jump bracketing target.
    info["strict_resolve_error"] = _strict_resolve_check(
        world, elevations, areas_m2, target, ice_water_m
    )
    info["spill_bracket"] = _measure_spill_bracket(
        world, elevations, areas_m2, floor, levels, neighbor_idx, seed_is_ocean, target, tol
    )
    return info


def _strict_resolve_check(
    world: world_mod.World,
    elevations: np.ndarray,
    areas_m2: np.ndarray,
    target: float,
    ice_water_m: np.ndarray,
) -> str | None:
    try:
        eustasy._solve_sea_level_connected(
            world, elevations, areas_m2, target, ice_water_m=ice_water_m, strict_gap=True,
        )
        return None
    except ValueError as exc:
        return str(exc)


def _measure_spill_bracket(
    world: world_mod.World,
    elevations: np.ndarray,
    areas_m2: np.ndarray,
    floor: np.ndarray,
    levels: np.ndarray,
    neighbor_idx: np.ndarray,
    seed_is_ocean: np.ndarray,
    target: float,
    tol: float,
) -> dict[str, Any]:
    """Identify the flood-level threshold s where capacity jumps across target."""
    unique_levels = np.unique(levels[np.isfinite(levels)])
    below_s = None
    at_s = None
    lo_idx = 0
    hi_idx = len(unique_levels) - 1
    while lo_idx < hi_idx:
        mid = (lo_idx + hi_idx) // 2
        s = float(unique_levels[mid])
        m = levels <= s
        v = eustasy.total_water_volume_m3(floor[m], areas_m2[m], s)
        if v < target:
            lo_idx = mid + 1
        else:
            hi_idx = mid
    s = float(unique_levels[lo_idx])
    m_below = levels < s
    m_at = levels <= s
    below_s = float(eustasy.total_water_volume_m3(floor[m_below], areas_m2[m_below], s))
    at_s = float(eustasy.total_water_volume_m3(floor[m_at], areas_m2[m_at], s))
    newly_admitted = m_at & ~m_below
    # Cells in newly_admitted that actually gain water below s (basin interior vs sill rim).
    deep_new = newly_admitted & (floor < s)
    deep_idx = np.nonzero(deep_new)[0]
    lake_d = np.clip(collect_all_lake_depth(world.plates), 0.0, None)
    lake_i = np.clip(collect_all_lake_ice(world.plates), 0.0, None)
    river_d = np.clip(collect_all_river_water(world.plates), 0.0, None)
    glac_col = eustasy.ice_water_column_m(world)

    result: dict[str, Any] = {
        "sill_elevation_m": s,
        "capacity_below_sill_m3": below_s,
        "capacity_at_sill_m3": at_s,
        "jump_m3": at_s - below_s,
        "target_in_gap": bool(below_s + tol < target < at_s - tol),
        "newly_admitted_nodes": int(np.sum(newly_admitted)),
        "newly_admitted_deep_nodes": int(len(deep_idx)),
        "newly_admitted_area_km2": float(np.sum(areas_m2[newly_admitted]) / 1e6),
        "deep_area_km2": float(np.sum(areas_m2[deep_new]) / 1e6),
        "deep_prior_ocean_nodes": int(np.sum(seed_is_ocean[deep_new])),
        "deep_min_elevation_m": float(np.min(elevations[deep_new])) if len(deep_idx) else None,
        "deep_max_elevation_m": float(np.max(elevations[deep_new])) if len(deep_idx) else None,
        "deep_lake_liquid_m3": float(np.dot(areas_m2[deep_new], lake_d[deep_new])),
        "deep_lake_ice_m3": float(np.dot(areas_m2[deep_new], lake_i[deep_new])),
        "deep_river_m3": float(np.dot(areas_m2[deep_new], river_d[deep_new])),
        "deep_glacier_m3": float(np.dot(areas_m2[deep_new], glac_col[deep_new])),
    }
    # Test Branch A counterfactual: add newly_admitted to seed and re-solve once.
    seed_plus = seed_is_ocean | newly_admitted
    try:
        alt_level = eustasy._solve_sea_level_connected(
            world, elevations, areas_m2, target,
            seed_is_ocean=seed_plus, seed_neighbor_idx=neighbor_idx,
            ice_water_m=glac_col, strict_gap=True,
        )
        alt_mask = hydrology_ocean.connected_ocean_mask(
            world.hydrology_cache.points, elevations, alt_level, neighbor_idx,
            areas_m2=areas_m2, prior_ocean=seed_is_ocean,
            planet_radius_km=planet.radius_km(world),
        )
        deep_reclassified = int(np.sum(alt_mask[deep_new])) if len(deep_idx) else 0
        result["seed_retry"] = {
            "closed": True,
            "alt_sea_level_m": float(alt_level),
            "below_sill": bool(alt_level < s),
            "deep_nodes_in_reclassified_ocean": deep_reclassified,
            "deep_fraction_reclassified": (
                deep_reclassified / len(deep_idx) if len(deep_idx) else 1.0
            ),
            "deep_area_vs_enclosed_min_km2": (
                float(np.sum(areas_m2[deep_new]) / 1e6) / hydrology_ocean.ENCLOSED_OCEAN_MIN_AREA_KM2
            ),
        }
    except ValueError as exc:
        result["seed_retry"] = {"closed": False, "error": str(exc)}
    return result


def _run_earth_parity(args: argparse.Namespace) -> dict[str, Any]:
    """Run the G0 seed-11 Earth parity config (generation + 1 x 1 Myr step)."""
    started = time.perf_counter()
    world = world_mod.generate_world(
        seed=11, num_plates=6, node_density=0.5, climate_density=0.5,
        fluid_density=0.5, cratons_first=False,
    )
    gen_hash = _world_state_hash(world)
    gen_inv = gate._inventory_metrics(world)
    world_mod.step_world(world, 1_000_000.0)
    step_hash = _world_state_hash(world)
    step_inv = gate._inventory_metrics(world)
    return {
        "mode": "earth-parity",
        "provenance": _collect_provenance(Path(args.expected_root)),
        "runtime_seconds": time.perf_counter() - started,
        "generation": gen_hash,
        "generation_inventory": gen_inv,
        "step_1myr": step_hash,
        "step_1myr_inventory": step_inv,
    }


def _run_row(args: argparse.Namespace) -> dict[str, Any]:
    label, index, entry, overrides = _select_entry(args.cohort, args.row)
    provenance = _collect_provenance(Path(args.expected_root))

    gate_args = types.SimpleNamespace(
        node_density=None, climate_density=None, fluid_density=None,
        max_age_myr=None, age_step_years=float(args.dt_years),
        g7_total_years=float(args.steps) * float(args.dt_years),
        g7_fine_steps=int(args.steps), g7_coarse_steps=10,
        render_width=96, render_height=48, start_cache=None,
        max_worlds=None, seed=None,
    )
    expected_node_density = float(entry.get("node_density", 1.0))

    # Observe aging steps without mutating behavior (plan v2 N3).
    aging_records: list[dict[str, Any]] = []
    real_step_world = world_mod.step_world

    def _aging_spy(w: world_mod.World, dt: float, *a: Any, **kw: Any) -> Any:
        res = real_step_world(w, dt, *a, **kw)
        inv = gate._inventory_metrics(w)
        aging_records.append(_step_summary(w, len(aging_records) + 1, 0.0, inv))
        return res

    world_mod.step_world = _aging_spy  # type: ignore[assignment]
    try:
        prepared, start_meta = planet_gate_lib.prepare_starting_world(
            entry,
            generate_fn=lambda opts, seed=int(entry["seed"]): gate._generate(
                seed, gate_args, entry=entry, **opts,
            ),
            overrides=overrides,
            max_age_myr=None,
            age_step_years=float(args.dt_years),
            allow_save=False,
            expected_node_density=expected_node_density,
            expected_climate_density=1.0,
            expected_fluid_density=1.0,
            cache_dir=None,
            cache_tag="stepped",
        )
    finally:
        world_mod.step_world = real_step_world  # type: ignore[assignment]

    start_hash = _world_state_hash(prepared)
    start_age = float(prepared.elapsed_years)
    fine = gate._fork_world(prepared)
    trace = gate._new_trace(fine)

    # Wrap eustasy.update_sea_level to measure residual right after final solve (H3 check).
    post_solve_inv: list[dict[str, Any]] = []
    real_update = eustasy.update_sea_level

    def _update_spy(w: world_mod.World) -> None:
        real_update(w)
        if w is fine:
            post_solve_inv.append(gate._inventory_metrics(w))

    step_records: list[dict[str, Any]] = []
    failure_details: list[dict[str, Any]] = []
    saw_failure = False
    stopped_after_recovery = False
    worst_ratio = -1.0
    worst_step_index: int | None = None

    started = time.perf_counter()
    eustasy.update_sea_level = _update_spy  # type: ignore[assignment]
    try:
        for i in range(int(args.steps)):
            post_solve_inv.clear()
            real_step_world(fine, float(args.dt_years))
            gate._observe_trace(fine, trace)
            inv = gate._inventory_metrics(fine)
            rec = _step_summary(fine, i + 1, start_age, inv)
            if post_solve_inv:
                ps = post_solve_inv[-1]
                rec["post_solve_residual_m3"] = float(ps["shoreline_residual_m3"])
                rec["post_solve_matches"] = bool(ps["checks"]["shoreline_matches_budget"])
                rec["mutated_after_solve"] = abs(
                    float(ps["shoreline_residual_m3"]) - float(inv["shoreline_residual_m3"])
                ) > 0.0
            if rec["residual_over_tolerance"] > worst_ratio:
                worst_ratio = rec["residual_over_tolerance"]
                worst_step_index = i + 1
            step_records.append(rec)
            if not rec["shoreline_matches_budget"]:
                saw_failure = True
                if len(failure_details) < 3:
                    detail = _analyze_frozen_failure(fine)
                    detail["step_index"] = i + 1
                    detail["elapsed_years"] = float(fine.elapsed_years)
                    failure_details.append(detail)
            elif saw_failure and args.stop_after_recovery:
                stopped_after_recovery = True
                break
    finally:
        eustasy.update_sea_level = real_update  # type: ignore[assignment]
    runtime_seconds = time.perf_counter() - started

    ledgers = gate._ledgers(fine)
    return {
        "mode": "row",
        "cohort": args.cohort,
        "row": args.row,
        "label": label,
        "cohort_index": index,
        "seed": int(entry["seed"]),
        "node_density": expected_node_density,
        "planned_age_myr": start_meta.get("planned_age_myr"),
        "start_age_years": start_age,
        "start_hash": start_hash,
        "provenance": provenance,
        "runtime_seconds": runtime_seconds,
        "steps_requested": int(args.steps),
        "steps_executed": len(step_records),
        "stopped_after_recovery": stopped_after_recovery,
        "saw_failure": saw_failure,
        "worst_residual_over_tolerance": worst_ratio,
        "worst_step_index": worst_step_index,
        "trace_passed": gate._trace_passed(trace),
        "trace": {k: v for k, v in trace.items() if not k.startswith("_")},
        "final_ledgers": ledgers,
        "aging_steps_observed": len(aging_records),
        "aging_failures": [r for r in aging_records if not r["shoreline_matches_budget"]],
        "failure_details": failure_details,
        "steps": step_records,
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--expected-root", required=True, help="Expected checkout root path")
    parser.add_argument("--cohort", choices=("heldout", "eval20"), help="Cohort name")
    parser.add_argument("--row", help="Row spec '<label>:<index>:<seed>'")
    parser.add_argument("--steps", type=int, default=50, help="Number of fine steps")
    parser.add_argument("--dt-years", type=float, default=1_000_000.0, help="Timestep in years")
    parser.add_argument("--stop-after-recovery", action="store_true")
    parser.add_argument("--earth-parity", action="store_true")
    parser.add_argument("--out", required=True, help="Output JSON path")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    if args.earth_parity:
        report = _run_earth_parity(args)
    else:
        if not args.cohort or not args.row:
            raise SystemExit("--cohort and --row are required unless --earth-parity is set")
        report = _run_row(args)
    planet_gate_lib.write_report(Path(args.out), report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
