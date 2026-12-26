#!/usr/bin/env python3
"""Issue #1321 diagnostic: trace fine-step shoreline water-inventory transitions.

Runs only the fine schedule (default 50 x 1 Myr) for a single RFC 0025 G7 row without
running the coarse schedule or renders. Records provenance, per-step inventory metrics,
signed post-solve mutation checks, and frozen-state counterfactual diagnostics (including
occupied-basin lake surface / free capacity accounting) at failing transitions.

Usage:
    PYTHONPATH=backend:bin/debug:<issue>/bin/debug backend/.venv/bin/python \
        -m probe_1321_shoreline \
        --expected-root "$PWD" \
        --expected-sha 80ddd1cd9a79f576eeb07afb1f8b13caea1994be \
        --cohort heldout \
        --row large_low_g:1:14229705 \
        --march-preset trend-1k \
        --stop-after-recovery \
        --out "$captures/baseline/large_low_g-14229705-trend1k.json"

    # Earth-default parity check (G0 seed 11 config):
    PYTHONPATH=backend:bin/debug:<issue>/bin/debug backend/.venv/bin/python \
        -m probe_1321_shoreline \
        --expected-root "$PWD" \
        --expected-sha 80ddd1cd9a79f576eeb07afb1f8b13caea1994be \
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
from dataclasses import asdict
from pathlib import Path
from typing import Any

import numpy as np

# NOTE: Intentionally do NOT insert this file's parent repo into sys.path.
# The caller supplies PYTHONPATH with the target checkout's backend and bin/debug first
# so baseline runs always import the baseline tree (plan v2 N2).
import app  # noqa: E402
from app import planet, world as world_mod  # noqa: E402
from app.elevation_lines import line_spacing_rad  # noqa: E402
from app.hydroclimate import _glacier_rust, climate, eustasy, hydrology, hydrology_ocean, ice_sheet  # noqa: E402
from app.plates import (  # noqa: E402
    collect_all_accounting_areas_m2,
    collect_all_glacier_depth,
    collect_all_lake_depth,
    collect_all_lake_ice,
    collect_all_river_water,
)
import planet_gate_lib  # noqa: E402
import planet_stepped_gate as gate  # noqa: E402

_PARITY_CLIMATE_FIELDS = (
    "air_temperature_c", "land_temperature_c", "ocean_temperature_c",
    "precipitation_mm", "humidity_g_kg", "wind_u", "wind_v",
    "current_u", "current_v", "biome_ids",
)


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


def _active_march_info(preset_name: str | None) -> dict[str, Any]:
    resolved_name = preset_name
    if resolved_name is None:
        for name, cfg in ice_sheet.MARCH_COST_PRESETS.items():
            if ice_sheet.MARCH_COST == cfg:
                resolved_name = name
                break
    return {
        "march_preset": resolved_name or "custom",
        "march_cost": asdict(ice_sheet.MARCH_COST),
    }


def _collect_provenance(
    expected_root: Path,
    expected_sha: str | None = None,
    march_preset: str | None = None,
) -> dict[str, Any]:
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
    head_sha = _git_sha(root, "HEAD")
    if expected_sha is not None:
        if len(expected_sha) < 7 or not all(c in "0123456789abcdefABCDEF" for c in expected_sha):
            raise RuntimeError(f"Invalid --expected-sha {expected_sha!r}; require >= 7 hex chars")
        if not head_sha:
            raise RuntimeError(f"Revision provenance violation: could not read HEAD in {root}")
        if not head_sha.lower().startswith(expected_sha.lower()):
            raise RuntimeError(
                f"Revision provenance violation: HEAD is {head_sha}, expected prefix {expected_sha}"
            )
    try:
        dirty = bool(subprocess.check_output(
            ["git", "-C", str(root), "status", "--porcelain"],
            stderr=subprocess.DEVNULL, text=True,
        ).strip())
    except (subprocess.SubprocessError, FileNotFoundError):
        dirty = None
    rust_mod = getattr(_glacier_rust, "_rust", None)
    rust_file = getattr(rust_mod, "__file__", None) if rust_mod is not None else None
    return {
        "expected_root_name": root.name,
        "head_sha": head_sha,
        "origin_main_sha": _git_sha(root, "origin/main"),
        "expected_sha": expected_sha,
        "worktree_dirty": dirty,
        "code_fingerprint": planet_gate_lib.code_fingerprint(),
        "probe_sha256": _file_sha256(Path(__file__).resolve()),
        "python_version": sys.version.split()[0],
        "python_executable_name": Path(sys.executable).name,
        "rust_available": bool(_glacier_rust.RUST_AVAILABLE),
        "rust_extension_sha256": _file_sha256(Path(rust_file)) if rust_file and Path(rust_file).is_file() else None,
        "imports_verified": sorted(imports.keys()),
        **_active_march_info(march_preset),
    }


def _array_hash(arr: Any) -> str:
    data = np.ascontiguousarray(np.asarray(arr))
    return hashlib.sha256(data.tobytes()).hexdigest()[:16]


def _world_state_hash(world: world_mod.World, *, compute_climate: bool = False) -> dict[str, Any]:
    """Compact deterministic hashes for Earth-control reconstruction and parity checks."""
    hydro = getattr(world, "hydrology_cache", None)
    clim = getattr(world, "climate_cache", None)
    if clim is None and compute_climate and world.plates:
        clim = climate.compute_climate_cached(world)
    out: dict[str, Any] = {
        "elapsed_years": float(world.elapsed_years),
        "steps_taken": int(world.steps_taken),
        "sea_level_m": float(world.sea_level_m),
        "ocean_water_volume_m3": float(getattr(world, "ocean_water_volume_m3", 0.0) or 0.0),
        "reference_water_volume_m3": float(getattr(world, "reference_water_volume_m3", 0.0) or 0.0),
        "water_inventory_multiplier": float(getattr(world, "water_inventory_multiplier", 1.0)),
        "plate_count": len(world.plates),
    }
    if world.plates:
        elev = np.concatenate([p.collect("elevation") for p in world.plates if p.node_count()])
        out["elevation_hash"] = _array_hash(elev)
        out["lake_depth_hash"] = _array_hash(collect_all_lake_depth(world.plates))
        out["lake_ice_hash"] = _array_hash(collect_all_lake_ice(world.plates))
        out["river_water_hash"] = _array_hash(collect_all_river_water(world.plates))
        out["glacier_depth_hash"] = _array_hash(collect_all_glacier_depth(world.plates))
    if hydro is not None and getattr(hydro, "is_ocean", None) is not None:
        out["is_ocean_hash"] = _array_hash(hydro.is_ocean)
    if clim is not None:
        for name in _PARITY_CLIMATE_FIELDS:
            val = getattr(clim, name, None)
            if val is not None:
                out[f"{name}_hash"] = _array_hash(val)
    return out


def _trapped_breakdown(world: world_mod.World, areas_m2: np.ndarray) -> dict[str, float]:
    """Decompose trapped water into ice, visible lake liquid (>= 1 m), lake ice, and river."""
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


def _inventory_snapshot(world: world_mod.World, inv: dict) -> dict[str, Any]:
    """Snapshot signed inventory and all conserved owners for post-solve mutation checks."""
    liquid = float(inv["liquid_ocean_water_volume_m3"])
    trapped = float(inv["trapped_water_volume_m3"])
    total = float(inv["ocean_water_volume_m3"])
    return {
        "sea_level_m": float(world.sea_level_m),
        "ocean_water_volume_m3": total,
        "reference_water_volume_m3": float(getattr(world, "reference_water_volume_m3", 0.0) or 0.0),
        "water_inventory_multiplier": float(getattr(world, "water_inventory_multiplier", 1.0)),
        "liquid_ocean_water_volume_m3": liquid,
        "trapped_water_volume_m3": trapped,
        "signed_residual_m3": liquid + trapped - total,
        "shoreline_residual_m3": float(inv["shoreline_residual_m3"]),
        "shoreline_matches_budget": bool(inv["checks"]["shoreline_matches_budget"]),
    }


def _snapshots_differ(before: dict[str, Any], after: dict[str, Any]) -> bool:
    for key in (
        "sea_level_m", "ocean_water_volume_m3", "reference_water_volume_m3",
        "water_inventory_multiplier", "liquid_ocean_water_volume_m3",
        "trapped_water_volume_m3", "signed_residual_m3",
    ):
        if before[key] != after[key]:
            return True
    return False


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
    snap = _inventory_snapshot(world, inv)
    return {
        "step_index": step_index,
        "elapsed_years": float(world.elapsed_years),
        "steps_taken": int(world.steps_taken),
        "plate_count": len(world.plates),
        "split_events_total": splits,
        "merge_events_total": merges,
        **snap,
        "solver_tolerance_m3": tol,
        "residual_over_tolerance": ratio,
        "shoreline_residual_relative": float(inv["shoreline_residual_relative"]),
        "checks": dict(inv["checks"]),
        "trapped_breakdown": _trapped_breakdown(world, areas) if len(areas) else {},
        "ocean_node_count": int(np.sum(is_ocean)) if is_ocean is not None else None,
        "total_node_count": int(len(areas)),
    }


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


def _receiver_storage_metrics(
    world: world_mod.World,
    elevations: np.ndarray,
    areas_m2: np.ndarray,
    floor: np.ndarray,
    deep_new: np.ndarray,
    sill_m: float,
    jump_m3: float,
) -> dict[str, Any]:
    """Separate booked (>= 1 m) vs sub-1 m lake storage and free capacity above lake surface."""
    deep_idx = np.nonzero(deep_new)[0]
    lake_d = np.clip(collect_all_lake_depth(world.plates), 0.0, None)
    lake_i = np.clip(collect_all_lake_ice(world.plates), 0.0, None)
    river_d = np.clip(collect_all_river_water(world.plates), 0.0, None)
    glac_col = eustasy.ice_water_column_m(world)
    vis = lake_d >= eustasy._LAKE_MIN_TRAPPED_DEPTH_M

    booked_lake_m3 = float(np.dot(areas_m2[deep_new & vis], lake_d[deep_new & vis]))
    sub1m_lake_m3 = float(np.dot(areas_m2[deep_new & ~vis], lake_d[deep_new & ~vis]))
    lake_ice_m3 = float(np.dot(areas_m2[deep_new], lake_i[deep_new]))
    river_m3 = float(np.dot(areas_m2[deep_new], river_d[deep_new]))
    glacier_m3 = float(np.dot(areas_m2[deep_new], glac_col[deep_new]))

    # Unified occupied liquid floor matching Milestone 2 Branch B:
    # bed + glacier w.e. + booked lake (>= _LAKE_MIN_TRAPPED_DEPTH_M) + lake ice + river.
    booked_lake_d = np.where(vis, lake_d, 0.0)
    occupied_floor = floor + booked_lake_d + lake_i + river_d
    lake_surface = elevations + booked_lake_d + lake_i + river_d
    free_above_lake_m3 = float(np.dot(areas_m2[deep_new], np.clip(sill_m - occupied_floor[deep_new], 0.0, None)))
    under_sill_lake_m3 = float(np.dot(
        areas_m2[deep_new],
        np.clip(np.minimum(sill_m, occupied_floor[deep_new]) - floor[deep_new], 0.0, None),
    ))
    return {
        "deep_min_elevation_m": float(np.min(elevations[deep_new])) if len(deep_idx) else None,
        "deep_max_elevation_m": float(np.max(elevations[deep_new])) if len(deep_idx) else None,
        "deep_max_lake_surface_m": float(np.max(lake_surface[deep_new])) if len(deep_idx) else None,
        "deep_booked_lake_liquid_m3": booked_lake_m3,
        "deep_sub1m_lake_liquid_m3": sub1m_lake_m3,
        "deep_lake_ice_m3": lake_ice_m3,
        "deep_river_m3": river_m3,
        "deep_glacier_m3": glacier_m3,
        "deep_under_sill_lake_m3": under_sill_lake_m3,
        "deep_free_capacity_above_lake_m3": free_above_lake_m3,
        "deep_occupied_fraction_of_jump": (
            (booked_lake_m3 + lake_ice_m3 + river_m3) / jump_m3 if jump_m3 > 0.0 else 0.0
        ),
        "occupied_floor": occupied_floor,
    }


def _solve_branch_b_fill(
    occupied_floor: np.ndarray,
    areas_m2: np.ndarray,
    deep_new: np.ndarray,
    sill_m: float,
    excess_m3: float,
    capacity_below_sill_m3: float,
    target_m3: float,
) -> dict[str, Any]:
    """Evaluate frozen Branch B partial-fill level b <= sill_m above occupied_floor."""
    if not np.any(deep_new) or excess_m3 <= 0.0:
        return {"feasible": False}
    occ = occupied_floor[deep_new]
    ar = areas_m2[deep_new]
    free_cap = float(np.dot(ar, np.clip(sill_m - occ, 0.0, None)))
    if excess_m3 > free_cap:
        return {"feasible": False, "excess_m3": excess_m3, "free_capacity_m3": free_cap}
    lo = float(np.min(occ))
    hi = float(sill_m)
    for _ in range(80):
        mid = 0.5 * (lo + hi)
        vol = float(np.dot(ar, np.clip(mid - occ, 0.0, None)))
        if vol < excess_m3:
            lo = mid
        else:
            hi = mid
    fill_level_m = 0.5 * (lo + hi)
    fill_vol_m3 = float(np.dot(ar, np.clip(fill_level_m - occ, 0.0, None)))
    return {
        "feasible": True,
        "fill_level_m": fill_level_m,
        "fill_volume_m3": fill_vol_m3,
        "closure_residual_m3": (capacity_below_sill_m3 + fill_vol_m3) - target_m3,
        "free_capacity_m3": free_cap,
    }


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
    jump_m3 = at_s - below_s
    newly_admitted = m_at & ~m_below
    deep_new = newly_admitted & (floor < s)
    deep_idx = np.nonzero(deep_new)[0]
    glac_col = eustasy.ice_water_column_m(world)

    storage = _receiver_storage_metrics(world, elevations, areas_m2, floor, deep_new, s, jump_m3)
    occupied_floor = storage.pop("occupied_floor")
    branch_b = _solve_branch_b_fill(
        occupied_floor, areas_m2, deep_new, s, target - below_s, below_s, target
    )
    result: dict[str, Any] = {
        "sill_elevation_m": s,
        "capacity_below_sill_m3": below_s,
        "capacity_at_sill_m3": at_s,
        "jump_m3": jump_m3,
        "excess_above_below_sill_m3": target - below_s,
        "target_in_gap": bool(below_s + tol < target < at_s - tol),
        "newly_admitted_nodes": int(np.sum(newly_admitted)),
        "newly_admitted_deep_nodes": int(len(deep_idx)),
        "newly_admitted_area_km2": float(np.sum(areas_m2[newly_admitted]) / 1e6),
        "deep_area_km2": float(np.sum(areas_m2[deep_new]) / 1e6),
        "deep_prior_ocean_nodes": int(np.sum(seed_is_ocean[deep_new])),
        **storage,
        "branch_b_eval": branch_b,
    }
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
    info["strict_resolve_error"] = _strict_resolve_check(
        world, elevations, areas_m2, target, ice_water_m
    )
    info["spill_bracket"] = _measure_spill_bracket(
        world, elevations, areas_m2, floor, levels, neighbor_idx, seed_is_ocean, target, tol
    )
    return info


def _apply_march_preset(preset: str | None) -> None:
    if preset is None:
        return
    if preset not in ice_sheet.MARCH_COST_PRESETS:
        raise ValueError(
            f"Unknown --march-preset {preset!r}; expected one of {sorted(ice_sheet.MARCH_COST_PRESETS)}"
        )
    ice_sheet.MARCH_COST = ice_sheet.MARCH_COST_PRESETS[preset]


def _run_earth_parity(args: argparse.Namespace) -> dict[str, Any]:
    """Run the G0 seed-11 Earth parity config (generation + 1 x 1 Myr step)."""
    _apply_march_preset(args.march_preset)
    provenance = _collect_provenance(Path(args.expected_root), args.expected_sha, args.march_preset)
    started = time.perf_counter()
    world = world_mod.generate_world(
        seed=11, num_plates=6, node_density=0.5, climate_density=0.5,
        fluid_density=0.5, cratons_first=False,
    )
    gen_hash = _world_state_hash(world, compute_climate=True)
    gen_inv = gate._inventory_metrics(world)
    world_mod.step_world(world, 1_000_000.0)
    step_hash = _world_state_hash(world, compute_climate=True)
    step_inv = gate._inventory_metrics(world)
    return {
        "mode": "earth-parity",
        "provenance": provenance,
        "runtime_seconds": time.perf_counter() - started,
        "generation": gen_hash,
        "generation_inventory": gen_inv,
        "step_1myr": step_hash,
        "step_1myr_inventory": step_inv,
    }


def _run_row(args: argparse.Namespace) -> dict[str, Any]:
    _apply_march_preset(args.march_preset)
    label, index, entry, overrides = _select_entry(args.cohort, args.row)
    provenance = _collect_provenance(Path(args.expected_root), args.expected_sha, args.march_preset)

    gate_args = types.SimpleNamespace(
        node_density=None, climate_density=None, fluid_density=None,
        max_age_myr=None, age_step_years=float(args.dt_years),
        g7_total_years=float(args.steps) * float(args.dt_years),
        g7_fine_steps=int(args.steps), g7_coarse_steps=10,
        render_width=96, render_height=48, start_cache=None,
        max_worlds=None, seed=None,
    )
    expected_node_density = float(entry.get("node_density", 1.0))

    aging_records: list[dict[str, Any]] = []
    aging_hashes: list[dict[str, Any]] = []
    real_step_world = world_mod.step_world

    def _aging_spy(w: world_mod.World, dt: float, *a: Any, **kw: Any) -> Any:
        res = real_step_world(w, dt, *a, **kw)
        inv = gate._inventory_metrics(w)
        aging_records.append(_step_summary(w, len(aging_records) + 1, 0.0, inv))
        aging_hashes.append(_world_state_hash(w))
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
    start_conserved = (
        float(getattr(prepared, "ocean_water_volume_m3", 0.0) or 0.0),
        float(getattr(prepared, "reference_water_volume_m3", 0.0) or 0.0),
        float(getattr(prepared, "water_inventory_multiplier", 1.0)),
    )
    fine = gate._fork_world(prepared)
    trace = gate._new_trace(fine)

    post_solve_snaps: list[dict[str, Any]] = []
    march_step_events: list[dict[str, Any]] = []
    real_update = eustasy.update_sea_level
    real_march_solve = hydrology._march_sea_level

    def _update_spy(w: world_mod.World, *a: Any, **kw: Any) -> None:
        real_update(w, *a, **kw)
        if w is fine:
            post_solve_snaps.append(_inventory_snapshot(w, gate._inventory_metrics(w)))

    def _march_spy(
        w: world_mod.World, elevations, hyps_areas, total_water, lakes_trapped,
        to_water, areas, depth, sea_level, ocean_mask, neighbor_idx,
        points, elevation, warm_half_width_m, flood_adjacency=None, rust_graph=None,
    ):
        sl, out_mask = real_march_solve(
            w, elevations, hyps_areas, total_water, lakes_trapped,
            to_water, areas, depth, sea_level, ocean_mask, neighbor_idx,
            points, elevation, warm_half_width_m,
            flood_adjacency=flood_adjacency, rust_graph=rust_graph,
        )
        if w is fine and len(elevations):
            ice_w = to_water * depth
            debit = float(np.dot(areas, ice_w))
            target = max(0.0, total_water - lakes_trapped - debit)
            tol = eustasy._SOLVE_TOLERANCE_M * float(np.sum(hyps_areas)) / max(len(elevations), 1)
            fl = eustasy._liquid_floor(elevations, ice_w)
            levels = eustasy._seeded_flood_levels(elevations, neighbor_idx, ocean_mask, adjacency=flood_adjacency)
            m = levels <= sl
            actual = float(eustasy.total_water_volume_m3(fl[m], hyps_areas[m], sl))
            res = actual - target
            if abs(res) > tol:
                march_step_events.append({
                    "sea_level_m": float(sl),
                    "target_m3": float(target),
                    "actual_m3": actual,
                    "signed_residual_m3": float(res),
                    "tolerance_m3": float(tol),
                    "ratio": float(abs(res) / tol) if tol > 0.0 else float("inf"),
                    "mask_added_nodes": int(np.sum(out_mask & ~ocean_mask)),
                })
        return sl, out_mask

    step_records: list[dict[str, Any]] = []
    failure_details: list[dict[str, Any]] = []
    saw_failure = False
    stopped_after_recovery = False
    worst_ratio = -1.0
    worst_step_index: int | None = None

    started = time.perf_counter()
    eustasy.update_sea_level = _update_spy  # type: ignore[assignment]
    hydrology._march_sea_level = _march_spy  # type: ignore[assignment]
    try:
        for i in range(int(args.steps)):
            post_solve_snaps.clear()
            march_step_events.clear()
            real_step_world(fine, float(args.dt_years))
            gate._observe_trace(fine, trace)
            inv = gate._inventory_metrics(fine)
            rec = _step_summary(fine, i + 1, start_age, inv)
            rec["march_gap_count"] = len(march_step_events)
            rec["march_max_ratio"] = max((e["ratio"] for e in march_step_events), default=0.0)
            if march_step_events:
                rec["march_gap_sample"] = march_step_events[:3]
            step_conserved = (
                rec["ocean_water_volume_m3"],
                rec["reference_water_volume_m3"],
                rec["water_inventory_multiplier"],
            )
            rec["conserved_changed_from_start"] = step_conserved != start_conserved
            if post_solve_snaps:
                ps = post_solve_snaps[-1]
                rec["post_solve"] = ps
                rec["mutated_after_solve"] = _snapshots_differ(ps, _inventory_snapshot(fine, inv))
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
        hydrology._march_sea_level = real_march_solve  # type: ignore[assignment]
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
        "dt_years": float(args.dt_years),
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
        "aging_hashes": aging_hashes,
        "failure_details": failure_details,
        "steps": step_records,
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--expected-root", required=True, help="Expected checkout root path")
    parser.add_argument("--expected-sha", help="Expected HEAD commit SHA prefix")
    parser.add_argument("--march-preset", help="Optional ice_sheet.MARCH_COST_PRESETS key")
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
