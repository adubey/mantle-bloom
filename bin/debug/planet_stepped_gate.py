#!/usr/bin/env python3
"""RFC 0025 G3/G7: stepped non-Earth worlds, step-size robustness, and held-out scoring.

Modes:
  step-size  compare 20 x 10 kyr against 4 x 50 kyr (200 kyr) on a cohort, plus the wobble
             fine-phase/render consistency check.
  multimyr   compare 50 x 1 Myr against 10 x 5 Myr (50 Myr) and check ledger residuals.
  worlds     generate/step the three representative worlds, the joint-extremes world and
             the cold/dry counterpart; validate bounds, render map views and Stats.
  heldout    score the heldout cohort once with the step-size gate (acceptance only).
  g7         coupled multi-Myr radius/gravity worlds, node-density sensitivity, heldout.

The default cohort comes from the checked-in eval-corpus manifest when present, else the
deterministic plan from build_save_corpus.py. Saves are generated fresh when no corpus save
is present; pass --max-worlds for smoke runs and --node-density/--climate-density to bound
runtime on smaller machines.

Usage:
    PYTHONPATH=backend backend/.venv/bin/python bin/debug/planet_stepped_gate.py \
        --mode step-size --cohort eval20 --max-worlds 2 --node-density 0.5 \
        --climate-density 0.5 --out <scratch>/planet-g3-step.json
"""

from __future__ import annotations

import argparse
import json
import math
import os
import pickle
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from app import compute_threads

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

from planet_gate_lib import (  # noqa: E402
    checkpoint_config, cohort_entries, commit, load_checkpoint, prepare_starting_world,
    save_checkpoint, write_report,
)
from app import continental_ledger, cratons, persistence, planet, stats, world as world_mod  # noqa: E402
from app.hydroclimate import biomes, climate, eustasy, hydrology  # noqa: E402

REPRESENTATIVE_WORLDS = {
    "high_pressure_weak_greenhouse_dry": {
        "atmosphere_pressure_bar": 2.0,
        "greenhouse_optical_depth": 0.1,
        "water_inventory_multiplier": 0.0,
    },
    "low_pressure_ocean_rich_red_dwarf_wobble": {
        "atmosphere_pressure_bar": 0.2,
        "water_inventory_multiplier": 3.0,
        "star_temperature_k": 3000.0,
        "obliquity_wobble_deg": 10.0,
        "obliquity_wobble_period_years": 20_000.0,
    },
    "slow_day_large_moon_long_year": {
        "day_length_hours": 48.0,
        "moon_count": 2,
        "moon_size_earth_moons": 1.5,
        "year_length_earth_years": 4.0,
        "greenhouse_optical_depth": 0.8,
    },
    "joint_extremes": {
        "solar_multiplier": 2.0,
        "greenhouse_optical_depth": 2.0,
        "star_temperature_k": 2500.0,
        "atmosphere_pressure_bar": 0.05,
        "water_inventory_multiplier": 5.0,
        "obliquity_wobble_deg": 30.0,
        "moon_count": 4,
        "moon_size_earth_moons": 2.0,
        "day_length_hours": 4.0,
        "year_length_earth_years": 20.0,
    },
    "cold_dry_counterpart": {
        "solar_multiplier": 0.5,
        "greenhouse_optical_depth": 0.0,
        "star_temperature_k": 5772.0,
        "atmosphere_pressure_bar": 0.5,
        "water_inventory_multiplier": 0.0,
    },
}


FORCING_VECTORS = [
    ("high_pressure_weak_greenhouse_dry", REPRESENTATIVE_WORLDS["high_pressure_weak_greenhouse_dry"]),
    ("low_pressure_ocean_rich_red_dwarf_wobble", REPRESENTATIVE_WORLDS["low_pressure_ocean_rich_red_dwarf_wobble"]),
    ("slow_day_large_moon_long_year", REPRESENTATIVE_WORLDS["slow_day_large_moon_long_year"]),
    ("joint_extremes", REPRESENTATIVE_WORLDS["joint_extremes"]),
    ("cold_dry_counterpart", REPRESENTATIVE_WORLDS["cold_dry_counterpart"]),
]


def _cohort_case(index: int) -> tuple[str, dict]:
    """Deterministic declared forcing vector for a cohort entry."""
    return FORCING_VECTORS[index % len(FORCING_VECTORS)]


def _generate(
    seed: int, args: argparse.Namespace, entry: dict | None = None, **overrides,
) -> world_mod.World:
    if args.node_density is not None:
        node_density = float(args.node_density)
    elif entry is not None:
        node_density = float(entry.get("node_density", 1.0))
    else:
        node_density = 1.0
    climate_density = 1.0 if args.climate_density is None else float(args.climate_density)
    fluid_density = 1.0 if args.fluid_density is None else float(args.fluid_density)
    options = dict(
        seed=seed,
        node_density=node_density,
        climate_density=climate_density,
        fluid_density=fluid_density,
    )
    options.update(overrides)
    return world_mod.generate_world(**options)


def _prepare_case(
    entry: dict, index: int, args: argparse.Namespace, *, forcing: bool = True,
) -> tuple[world_mod.World, dict]:
    """Load or reconstruct a cohort starting state at its planned age and forcing."""
    seed = int(entry["seed"])
    if forcing:
        case_name, forcing_options = _cohort_case(index)
    else:
        case_name, forcing_options = "earth_default", {}
    expected_node_density = (
        float(args.node_density) if args.node_density is not None
        else float(entry.get("node_density", 1.0))
    )
    expected_climate_density = 1.0 if args.climate_density is None else float(args.climate_density)
    expected_fluid_density = 1.0 if args.fluid_density is None else float(args.fluid_density)
    world, meta = prepare_starting_world(
        entry,
        generate_fn=lambda overrides: _generate(seed, args, entry=entry, **overrides),
        overrides=forcing_options,
        max_age_myr=args.max_age_myr,
        age_step_years=float(args.age_step_years),
        expected_node_density=expected_node_density,
        expected_climate_density=expected_climate_density,
        expected_fluid_density=expected_fluid_density,
        cache_dir=getattr(args, "start_cache", None),
        cache_tag="stepped",
    )
    meta.update({
        "seed": seed,
        "case": case_name,
        "forcing": dict(forcing_options),
    })
    return world, meta


def _fork_world(world: world_mod.World) -> world_mod.World:
    """Deterministic in-memory fork for matched starting states (no save-format limits)."""
    return pickle.loads(pickle.dumps(world, protocol=pickle.HIGHEST_PROTOCOL))


def _event_counts(world: world_mod.World, since_elapsed_years: float | None = None) -> tuple[int, int]:
    events = getattr(world, "events", ())
    if since_elapsed_years is not None:
        events = [(t, m) for t, m in events if float(t) > float(since_elapsed_years)]
    splits = sum("split into plates" in str(message) for _, message in events)
    merges = sum("collided and merged into plate" in str(message) for _, message in events)
    return splits, merges


def _global_mean_surface_temperature(fields) -> float | None:
    """Area-weighted global mean surface temperature over ocean SST and land air.

    `stats.air_temperature_mean_c` is land-only (and None on an all-ocean world).
    """
    values = np.asarray(fields.air_temperature_c, dtype=float)
    if values.size == 0:
        return None
    lat_deg = np.asarray(fields.lat_deg, dtype=float)
    boundaries_deg = np.empty(lat_deg.size + 1, dtype=float)
    boundaries_deg[0] = 90.0
    boundaries_deg[-1] = -90.0
    boundaries_deg[1:-1] = 0.5 * (lat_deg[:-1] + lat_deg[1:])
    row_weights = (
        np.sin(np.radians(boundaries_deg[:-1]))
        - np.sin(np.radians(boundaries_deg[1:]))
    )
    weights = np.broadcast_to(row_weights[:, None], values.shape)
    return float(np.sum(values * weights) / np.sum(weights))


def _metrics(world: world_mod.World, since_elapsed_years: float | None = None) -> dict:
    result = stats.compute_stats(world)
    fields = world.climate_cache or climate.compute_climate_cached(world)
    land_fraction = float(result.get("land_fraction") or 0.0)
    ocean_fraction = float(result.get("ocean_fraction") or 0.0)
    ice_fraction = (
        land_fraction * float(result.get("biome_land_fraction", {}).get("Ice Cap", 0.0))
        + ocean_fraction * float(result.get("biome_ocean_fraction", {}).get("Polar Sea Ice", 0.0))
    )
    temperatures = np.concatenate((
        fields.air_temperature_c.ravel(), fields.ocean_temperature_c.ravel(),
    )) + 273.15
    elevations = (
        np.concatenate([p.collect("elevation") for p in world.plates if p.node_count()])
        if world.plates else np.empty(0)
    )
    relief = elevations - float(world.sea_level_m)
    if relief.size:
        relief_p95, relief_p99, relief_max = (float(v) for v in np.quantile(relief, [0.95, 0.99, 1.0]))
    else:
        relief_p95 = relief_p99 = relief_max = 0.0
    split_events, merge_events = _event_counts(world, since_elapsed_years)
    global_mean_air_temperature_c = _global_mean_surface_temperature(fields)
    return {
        "elapsed_years": float(world.elapsed_years),
        "global_mean_air_temperature_c": global_mean_air_temperature_c,
        "precipitation_mean_mm": result.get("precipitation_mean_mm"),
        "land_fraction": land_fraction,
        "ocean_fraction": ocean_fraction,
        "ice_fraction": ice_fraction,
        "sea_level_m": float(world.sea_level_m),
        "plate_count": int(result.get("plate_count", 0)),
        "plate_speed_mean_cm_per_yr": result.get("plate_speed_mean_cm_per_yr"),
        "split_events": split_events,
        "merge_events": merge_events,
        "craton_continental_fraction": result.get("craton_continental_fraction"),
        "relief_p95_m": relief_p95,
        "relief_p99_m": relief_p99,
        "relief_max_m": relief_max,
        "temperature_min_k": float(temperatures.min()),
        "temperature_max_k": float(temperatures.max()),
        "finite": bool(
            np.isfinite(fields.precipitation_mm).all()
            and np.isfinite(fields.air_temperature_c).all()
            and np.isfinite(fields.ocean_temperature_c).all()
        ),
        "precipitation_finite_nonnegative": bool(
            np.isfinite(fields.precipitation_mm).all() and fields.precipitation_mm.min() >= 0.0
        ),
        "humidity_finite_nonnegative": bool(
            np.isfinite(fields.humidity_g_kg).all() and fields.humidity_g_kg.min() >= 0.0
        ),
        "temperatures_in_0_800k": bool(temperatures.min() > 0.0 and temperatures.max() <= 800.0),
        "valid_biome_ids": bool(
            fields.biome_ids.min() >= 0 and fields.biome_ids.max() < len(biomes.BIOME_NAMES)
        ),
        "ice_fraction_in_0_1": bool(0.0 <= ice_fraction <= 1.0),
    }


def _inventory_metrics(world: world_mod.World) -> dict:
    """Water-inventory invariant: shoreline volume + trapped == total budget (RFC 0025 §3)."""
    raw_total = float(getattr(world, "ocean_water_volume_m3", None) or 0.0)
    trapped = eustasy.trapped_water_volume_m3(world) if world.plates else 0.0
    liquid = eustasy.water_volume_for_sea_level(world, float(world.sea_level_m)) if world.plates else 0.0
    reference = eustasy.reference_budget_m3(world)
    multiplier = float(getattr(world, "water_inventory_multiplier", 1.0))
    elevations, areas = eustasy.hypsometry(world) if world.plates else (np.empty(0), np.empty(0))
    solver_tol = (
        eustasy._SOLVE_TOLERANCE_M * float(np.sum(areas)) / max(len(areas), 1)
        if len(areas) else 0.0
    )
    inv_tol = max(solver_tol, 1e-9 * max(abs(raw_total), 1.0))
    residual = abs(liquid + trapped - raw_total)
    budget_residual = abs(multiplier * reference - raw_total)
    budget_tol = max(1e-9 * max(abs(raw_total), abs(multiplier * reference), 1.0), 1.0)
    return {
        "ocean_water_volume_m3": raw_total,
        "liquid_ocean_water_volume_m3": float(liquid),
        "trapped_water_volume_m3": float(trapped),
        "reference_water_volume_m3": float(reference),
        "water_inventory_multiplier": multiplier,
        "solver_tolerance_m3": float(inv_tol),
        "shoreline_residual_m3": float(residual),
        "shoreline_residual_relative": float(residual / max(abs(raw_total), 1.0)),
        "budget_residual_m3": float(budget_residual),
        "budget_residual_relative": float(budget_residual / max(abs(raw_total), 1.0)),
        "checks": {
            "total_nonnegative": raw_total >= 0.0,
            "liquid_nonnegative": liquid >= -inv_tol,
            "trapped_nonnegative": trapped >= -inv_tol,
            "trapped_within_total": trapped <= raw_total + inv_tol,
            "shoreline_matches_budget": residual <= inv_tol,
            "multiplier_matches_budget": budget_residual <= budget_tol,
        },
    }


def _lake_ledger_scale(lake) -> float:
    # A shoreline change can export a large opening lake store with no new
    # supply. Scale cancellation error by the water actually transferred (#1297).
    return max(
        abs(float(getattr(lake, "external_supply_m3", 0.0))),
        abs(float(getattr(lake, "overflow_out_m3", 0.0))),
        abs(float(getattr(lake, "storage_change_m3", 0.0)))
        + abs(float(getattr(lake, "ice_storage_change_m3", 0.0))),
        1.0,
    )


def _ledgers(world: world_mod.World) -> dict:
    cm = continental_ledger.inventories(world)
    cm_initial = max(abs(float(cm.get("initial_continental_m3", 0.0))), 1.0)
    cm_rel = abs(float(cm.get("balance_error_m3", 0.0))) / cm_initial
    cr = cratons.diagnostics(world)
    cr_initial = max(abs(float(world.craton_ledger.get("initial_m3", 0.0))), 1.0)
    cr_rel = abs(float(cr.get("craton_balance_error_m3", 0.0))) / cr_initial
    hydro = world.hydrology_cache
    land = getattr(hydro, "land_water_ledger", None) if hydro is not None else None
    glacier = getattr(hydro, "glacier_water_ledger", None) if hydro is not None else None
    lake = getattr(hydro, "lake_water_ledger", None) if hydro is not None else None
    require_water = bool(getattr(world, "simulate_climate_biomes", True))
    missing = []
    water_rel = 0.0
    if hydro is None:
        if require_water:
            missing.append("hydrology_cache")
    else:
        if require_water:
            if land is None:
                missing.append("land_water_ledger")
            if glacier is None:
                missing.append("glacier_water_ledger")
            if lake is None:
                missing.append("lake_water_ledger")
            if getattr(hydro, "river_water_residual_m3", None) is None:
                missing.append("river_water_residual_m3")
        if land is not None and glacier is not None:
            residual = abs(hydrology.full_land_water_residual_m3(land, glacier))
            scale = max(abs(land.rain_m3) + abs(land.meltwater_m3), 1.0)
            water_rel = max(water_rel, residual / scale)
        if lake is not None:
            residual = abs(float(getattr(lake, "residual_m3", 0.0)))
            scale = _lake_ledger_scale(lake)
            water_rel = max(water_rel, residual / scale)
        if glacier is not None:
            residual = abs(float(getattr(glacier, "residual_m3", 0.0)))
            scale = max(
                abs(float(getattr(glacier, "external_input_m3", 0.0)))
                + abs(float(getattr(glacier, "opening_m3", 0.0)))
                + abs(float(getattr(glacier, "closing_m3", 0.0))),
                1.0,
            )
            water_rel = max(water_rel, residual / scale)
        river = getattr(hydro, "river_water_residual_m3", None)
        if river is not None:
            river_residual = float(np.max(np.abs(np.asarray(river, dtype=float)), initial=0.0))
            river_scale = max(abs(float(getattr(land, "rain_m3", 0.0)) if land is not None else 1.0), 1.0)
            water_rel = max(water_rel, abs(river_residual) / river_scale)
    if missing:
        water_rel = max(water_rel, 1.0)
    inventory = _inventory_metrics(world)
    return {
        "continental_balance_relative": cm_rel,
        "craton_balance_relative": cr_rel,
        "water_balance_relative": water_rel,
        "water_ledgers_missing": missing,
        "water_inventory": inventory,
        "water_inventory_ok": all(inventory["checks"].values()),
        "all_within_1e-6": (
            max(cm_rel, cr_rel, water_rel) <= 1e-6
            and not missing
            and all(inventory["checks"].values())
        ),
    }


def _new_trace(world: world_mod.World | None = None) -> dict:
    start_continental = start_craton = start_water = 0.0
    if world is not None and getattr(world, "plates", None):
        start = _ledgers(world)
        start_continental = start["continental_balance_relative"]
        start_craton = start["craton_balance_relative"]
        # A fresh t=0 world has no hydrology cache yet, so _ledgers reports the water
        # ledger as missing/1.0; its first stepped residual is measured against zero.
        start_water = (
            0.0 if start["water_ledgers_missing"] else start["water_balance_relative"]
        )
    return {
        "start_elapsed_years": float(getattr(world, "elapsed_years", 0.0)),
        "steps_observed": 0,
        # Absolute ledger residuals (starting state + any growth during the schedule).
        "max_continental_balance_relative": 0.0,
        "max_craton_balance_relative": 0.0,
        "max_water_balance_relative": 0.0,
        # Residual growth relative to the starting state: the schedule-conservation gate.
        # Corpus reconstructions can inherit a pre-existing residual from the baseline model,
        # which is reported above but must not be charged to the RFC 0025 gate.
        "start_continental_balance_relative": start_continental,
        "start_craton_balance_relative": start_craton,
        "start_water_balance_relative": start_water,
        "max_continental_balance_change": 0.0,
        "max_craton_balance_change": 0.0,
        "max_water_balance_change": 0.0,
        "max_shoreline_residual_relative": 0.0,
        "max_budget_residual_relative": 0.0,
        "inventory_tolerance_m3": 0.0,
        "inventory_checks": {},
        "missing_ledgers": [],
        "first_nonfinite_step": None,
        "plate_count_min": None,
        "plate_count_max": None,
        "plate_count_changes": 0,
        "split_events": 0,
        "merge_events": 0,
        "_last_plate_count": None,
    }


def _observe_trace(world: world_mod.World, trace: dict) -> None:
    led = _ledgers(world)
    inv = led["water_inventory"]
    trace["steps_observed"] += 1
    trace["max_continental_balance_relative"] = max(
        trace["max_continental_balance_relative"], led["continental_balance_relative"],
    )
    trace["max_craton_balance_relative"] = max(
        trace["max_craton_balance_relative"], led["craton_balance_relative"],
    )
    trace["max_water_balance_relative"] = max(
        trace["max_water_balance_relative"], led["water_balance_relative"],
    )
    trace["max_continental_balance_change"] = max(
        trace["max_continental_balance_change"],
        abs(led["continental_balance_relative"] - trace["start_continental_balance_relative"]),
    )
    trace["max_craton_balance_change"] = max(
        trace["max_craton_balance_change"],
        abs(led["craton_balance_relative"] - trace["start_craton_balance_relative"]),
    )
    trace["max_water_balance_change"] = max(
        trace["max_water_balance_change"],
        abs(led["water_balance_relative"] - trace["start_water_balance_relative"]),
    )
    trace["max_shoreline_residual_relative"] = max(
        trace["max_shoreline_residual_relative"], inv["shoreline_residual_relative"],
    )
    trace["max_budget_residual_relative"] = max(
        trace["max_budget_residual_relative"], inv["budget_residual_relative"],
    )
    trace["inventory_tolerance_m3"] = max(trace["inventory_tolerance_m3"], inv["solver_tolerance_m3"])
    for key, value in inv["checks"].items():
        trace["inventory_checks"][key] = bool(trace["inventory_checks"].get(key, True) and value)
    trace["missing_ledgers"] = sorted(set(trace["missing_ledgers"]) | set(led["water_ledgers_missing"]))
    fields = world.climate_cache
    if fields is not None:
        finite = all(
            np.isfinite(np.asarray(getattr(fields, name))).all()
            for name in ("air_temperature_c", "ocean_temperature_c", "precipitation_mm")
            if hasattr(fields, name)
        )
        if not finite and trace["first_nonfinite_step"] is None:
            trace["first_nonfinite_step"] = int(world.steps_taken)
    count = len(world.plates)
    if trace["plate_count_min"] is None or count < trace["plate_count_min"]:
        trace["plate_count_min"] = count
    if trace["plate_count_max"] is None or count > trace["plate_count_max"]:
        trace["plate_count_max"] = count
    if trace["_last_plate_count"] is not None and count != trace["_last_plate_count"]:
        trace["plate_count_changes"] += 1
    trace["_last_plate_count"] = count
    splits, merges = _event_counts(world, trace["start_elapsed_years"])
    trace["split_events"] = max(trace["split_events"], splits)
    trace["merge_events"] = max(trace["merge_events"], merges)


def _step_schedule(
    world: world_mod.World, total_years: float, steps: int, trace: dict | None = None,
) -> None:
    dt = total_years / steps
    for _ in range(steps):
        world_mod.step_world(world, dt)
        if trace is not None:
            _observe_trace(world, trace)


def _trace_passed(trace: dict) -> bool:
    return bool(
        trace["steps_observed"] > 0
        and trace["max_continental_balance_change"] <= 1e-6
        and trace["max_craton_balance_change"] <= 1e-6
        and trace["max_water_balance_change"] <= 1e-6
        # Absolute sanity bound: inherited baseline residuals must stay known-small rather
        # than letting an already-broken starting state pass unnoticed.
        and trace["max_continental_balance_relative"] <= 1e-3
        and trace["max_craton_balance_relative"] <= 1e-3
        and trace["max_water_balance_relative"] <= 1e-3
        and all(trace["inventory_checks"].values())
        and not trace["missing_ledgers"]
        and trace["first_nonfinite_step"] is None
    )


def _relative_difference(a: float | None, b: float | None) -> float | None:
    if a is None or b is None:
        return None
    scale = max(abs(float(a)), abs(float(b)), 1e-12)
    return abs(float(a) - float(b)) / scale


STEP_SIZE_RELATIVE_LIMIT = 0.10
# Owner-approved absolute floor for near-all-ocean worlds (#1283, 2026-12-25): the failing
# land_fraction step-size rows differ by at most 0.000455 of the surface, so 0.002 is >3x
# measured spread while leaving ordinary-land rows on the relative-only rule.
LAND_FRACTION_ABSOLUTE_LIMIT = 0.002


def _step_size_metric_agrees(
    key: str, first: float | None, second: float | None, relative: float | None,
) -> bool:
    if relative is None:
        return False
    if relative <= STEP_SIZE_RELATIVE_LIMIT:
        return True
    return (
        key == "land_fraction"
        and first is not None and second is not None
        and abs(float(first) - float(second)) <= LAND_FRACTION_ABSOLUTE_LIMIT
    )


def _compare_schedules(
    first: world_mod.World, second: world_mod.World, keys: tuple[str, ...],
    *, since_elapsed_years: float | None = None,
) -> tuple[dict, dict, bool, dict]:
    first_metrics = _metrics(first, since_elapsed_years)
    second_metrics = _metrics(second, since_elapsed_years)
    differences = {
        key: _relative_difference(first_metrics[key], second_metrics[key])
        for key in keys
    }
    passed = all(
        _step_size_metric_agrees(
            key, first_metrics.get(key), second_metrics.get(key), differences[key],
        )
        for key in keys
    )
    return first_metrics, second_metrics, passed, differences


def _wobble_check(seed: int, args: argparse.Namespace) -> dict:
    period = 41_000.0
    base_tilt = 23.5
    amplitude = 5.0
    world = type("W", (), {})()
    world.axial_tilt_deg = base_tilt
    world.obliquity_wobble_deg = amplitude
    world.obliquity_wobble_period_years = period

    def proxy(cycles: float, steps_per_cycle: int) -> float:
        steps = max(1, int(round(cycles * steps_per_cycle)))
        dt = cycles * period / steps
        total = 0.0
        for index in range(steps):
            end = (index + 1) * dt
            tilt = planet.effective_axial_tilt_deg(world, end, dt)
            amp = biomes.seasonal_temp_amplitude(np.array([45.0]), np.array([0.5]), tilt)[0]
            total += float(amp) * dt / period
        return total

    proxy_rows = []
    for cycles in (8.0, 8.25):
        coarse = proxy(cycles, 2)
        fine = proxy(cycles, 128)
        proxy_rows.append({
            "cycles": cycles,
            "coarse_proxy": coarse,
            "fine_proxy": fine,
            "relative_error": abs(coarse - fine) / max(abs(fine), 1e-12),
        })

    small = _generate(
        seed + 1, args, cratons_first=True, obliquity_wobble_deg=amplitude,
        obliquity_wobble_period_years=period, node_density=0.2, climate_density=0.3,
    )
    payload = persistence.save_world_bytes(small)
    plain = persistence.load_world_bytes(payload)
    rendered = persistence.load_world_bytes(payload)
    world_mod.step_world(plain, 5000.0)
    render_bytes = 0
    render_error = None
    try:
        from app import render_image

        encoded = render_image.render_png_base64(rendered, "behrmann", "combined", 64, 32)
        render_bytes = len(encoded)
    except Exception as exc:  # noqa: BLE001 -- recorded, and the render check fails
        render_error = f"{type(exc).__name__}: {exc}"
    world_mod.step_world(rendered, 5000.0)
    climate_agree = bool(
        plain.climate_cache is not None and rendered.climate_cache is not None
        and np.array_equal(plain.climate_cache.air_temperature_c, rendered.climate_cache.air_temperature_c)
        and np.array_equal(plain.climate_cache.precipitation_mm, rendered.climate_cache.precipitation_mm)
    )
    render_ok = render_error is None and render_bytes > 0
    return {
        "proxy": proxy_rows,
        "render_step_climate_agree": climate_agree,
        "render_bytes": render_bytes,
        "render_error": render_error,
        "pass": all(row["relative_error"] <= 0.10 for row in proxy_rows) and climate_agree and render_ok,
    }


def _checkpoint_rows(args: argparse.Namespace, mode: str, cohort: str) -> tuple[dict, list]:
    ckpt_path = getattr(args, "checkpoint", None)
    data = load_checkpoint(ckpt_path)
    config = checkpoint_config(args, mode=mode, cohort=cohort)
    if data.get("config") != config:
        data = {}
    rows = data.get("rows", []) if isinstance(data.get("rows", []), list) else []
    return data, rows


def _resume_matching_row(
    rows: list, index: int, entry: dict, args: argparse.Namespace, *, label: str, total: int,
) -> bool:
    seed = int(entry["seed"])
    expected_density = (
        float(args.node_density) if args.node_density is not None
        else float(entry.get("node_density", 1.0))
    )
    if (
        index < len(rows)
        and rows[index].get("case", {}).get("seed") == seed
        and rows[index].get("case", {}).get("node_density") == expected_density
    ):
        rows[index] = dict(rows[index], resumed=True)
        print(f"{label} world {index + 1}/{total} seed={seed} resumed", file=sys.stderr)
        return True
    return False


def _run_step_size(args: argparse.Namespace, cohort: str) -> dict:
    entries = cohort_entries(cohort, args.max_worlds)
    ckpt_path = getattr(args, "checkpoint", None)
    data, rows = _checkpoint_rows(args, "step-size", cohort)
    rows = list(rows)
    for index, entry in enumerate(entries):
        if _resume_matching_row(
            rows, index, entry, args, label="step-size", total=len(entries),
        ):
            continue
        base, meta = _prepare_case(entry, index, args, forcing=True)
        fine = _fork_world(base)
        coarse = _fork_world(base)
        start_age = float(base.elapsed_years)
        fine_trace = _new_trace(fine)
        coarse_trace = _new_trace(coarse)
        _step_schedule(fine, 200_000.0, 20, trace=fine_trace)
        _step_schedule(coarse, 200_000.0, 4, trace=coarse_trace)
        fine_metrics, coarse_metrics, within, differences = _compare_schedules(
            fine, coarse,
            ("global_mean_air_temperature_c", "ice_fraction", "precipitation_mean_mm", "land_fraction"),
            since_elapsed_years=start_age,
        )
        fine_ledgers = _ledgers(fine)
        coarse_ledgers = _ledgers(coarse)
        passed = bool(
            within
            and _trace_passed(fine_trace) and _trace_passed(coarse_trace)
            and fine_metrics["finite"] and coarse_metrics["finite"]
            and fine_metrics["temperatures_in_0_800k"] and coarse_metrics["temperatures_in_0_800k"]
        )
        rows.append({
            "case": meta,
            "fine_20x10kyr": fine_metrics,
            "coarse_4x50kyr": coarse_metrics,
            "relative_differences": differences,
            "fine_trace": fine_trace,
            "coarse_trace": coarse_trace,
            "fine_ledgers": fine_ledgers,
            "coarse_ledgers": coarse_ledgers,
            "pass": passed,
            "resumed": False,
        })
        if ckpt_path is not None:
            save_checkpoint(ckpt_path, {
                "config": checkpoint_config(args, mode="step-size", cohort=cohort),
                "rows": rows,
            })
        print(
            f"step-size world {index + 1}/{len(entries)} seed={meta['seed']} "
            f"case={meta['case']} pass={passed}",
            file=sys.stderr,
        )
    wobble = _wobble_check(int(entries[0]["seed"]) if entries else args.seed or 11, args)
    checks = {
        "step_size_within_10pct": all(row["pass"] for row in rows),
        "wobble_fine_phase_and_render": bool(wobble["pass"]),
    }
    return {
        "cohort": cohort,
        "seeds": [int(entry["seed"]) for entry in entries],
        "cases": [row["case"] for row in rows],
        "step_size": {"fine": "20x10kyr", "coarse": "4x50kyr", "total_years": 200_000.0},
        "rows": rows,
        "wobble": wobble,
        "checks": checks,
        "pass": all(checks.values()),
    }


def _run_multimyr(args: argparse.Namespace, cohort: str) -> dict:
    entries = cohort_entries(cohort, args.max_worlds)
    ckpt_path = getattr(args, "checkpoint", None)
    data, rows = _checkpoint_rows(args, "multimyr", cohort)
    rows = list(rows)
    for index, entry in enumerate(entries):
        if _resume_matching_row(
            rows, index, entry, args, label="multimyr", total=len(entries),
        ):
            continue
        base, meta = _prepare_case(entry, index, args, forcing=True)
        one_myr = _fork_world(base)
        five_myr = _fork_world(base)
        start_age = float(base.elapsed_years)
        one_trace = _new_trace(one_myr)
        five_trace = _new_trace(five_myr)
        _step_schedule(one_myr, 50_000_000.0, 50, trace=one_trace)
        _step_schedule(five_myr, 50_000_000.0, 10, trace=five_trace)
        one_metrics, five_metrics, _, differences = _compare_schedules(
            one_myr, five_myr,
            ("global_mean_air_temperature_c", "ice_fraction", "precipitation_mean_mm", "land_fraction"),
            since_elapsed_years=start_age,
        )
        one_ledgers = _ledgers(one_myr)
        five_ledgers = _ledgers(five_myr)
        passed = bool(
            one_metrics["finite"] and five_metrics["finite"]
            and _trace_passed(one_trace) and _trace_passed(five_trace)
            and one_metrics["temperatures_in_0_800k"] and five_metrics["temperatures_in_0_800k"]
        )
        rows.append({
            "case": meta,
            "fine_50x1myr": one_metrics,
            "coarse_10x5myr": five_metrics,
            "relative_differences": differences,
            "fine_trace": one_trace,
            "coarse_trace": five_trace,
            "fine_ledgers": one_ledgers,
            "coarse_ledgers": five_ledgers,
            "pass": passed,
            "resumed": False,
        })
        if ckpt_path is not None:
            save_checkpoint(ckpt_path, {
                "config": checkpoint_config(args, mode="multimyr", cohort=cohort),
                "rows": rows,
            })
        print(
            f"multimyr world {index + 1}/{len(entries)} seed={meta['seed']} "
            f"case={meta['case']} pass={passed}",
            file=sys.stderr,
        )
    checks = {"multimyr_conservation": all(row["pass"] for row in rows)}
    return {
        "cohort": cohort,
        "seeds": [int(entry["seed"]) for entry in entries],
        "cases": [row["case"] for row in rows],
        "step_size": {"fine": "50x1Myr", "coarse": "10x5Myr", "total_years": 50_000_000.0},
        "rows": rows,
        "checks": checks,
        "pass": all(checks.values()),
    }


def _render_all_views(world: world_mod.World, width: int, height: int) -> dict:
    from app import render_image

    rendered = {}
    for view in render_image.VIEWS:
        try:
            data = render_image.render_png_base64(world, "behrmann", view, width, height)
            rendered[view] = {"ok": True, "bytes": len(data)}
        except Exception as exc:  # noqa: BLE001
            rendered[view] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    try:
        stats_snapshot = stats.compute_stats(world)
        rendered["stats"] = {"ok": True, "keys": len(stats_snapshot)}
    except Exception as exc:  # noqa: BLE001
        rendered["stats"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    return rendered


def _run_worlds(args: argparse.Namespace) -> dict:
    rows = []
    for name, options in REPRESENTATIVE_WORLDS.items():
        seed = int(args.seed if args.seed is not None else 11)
        world = _generate(seed, args, **options)
        step_years = float(args.world_step_years)
        steps = int(args.world_steps)
        crashed = None
        trace = _new_trace()
        try:
            _step_schedule(world, step_years * steps, steps, trace=trace)
            metrics = _metrics(world)
            ledgers = _ledgers(world)
        except Exception as exc:  # noqa: BLE001
            crashed = f"{type(exc).__name__}: {exc}"
            metrics = {}
            ledgers = {}
        rendered = _render_all_views(world, int(args.render_width), int(args.render_height)) if crashed is None else {}
        checks = {
            "no_crash": crashed is None,
            "finite": bool(metrics.get("finite")),
            "precipitation_finite_nonnegative": bool(metrics.get("precipitation_finite_nonnegative")),
            "humidity_finite_nonnegative": bool(metrics.get("humidity_finite_nonnegative")),
            "temperatures_in_0_800k": bool(metrics.get("temperatures_in_0_800k")),
            "valid_biome_ids": bool(metrics.get("valid_biome_ids")),
            "ice_fraction_in_0_1": bool(metrics.get("ice_fraction_in_0_1")),
            "ledgers_within_tolerance": bool(crashed is None and _trace_passed(trace)),
            "all_views_and_stats_rendered": bool(rendered) and all(
                item.get("ok") for item in rendered.values()
            ),
        }
        rows.append({
            "name": name,
            "options": options,
            "seed": seed,
            "step_years": step_years,
            "steps": steps,
            "error": crashed,
            "metrics": metrics,
            "trace": trace,
            "ledgers": ledgers,
            "rendered": rendered,
            "checks": checks,
            "pass": all(checks.values()),
        })
        print(f"representative world {name} pass={all(checks.values())}", file=sys.stderr)
    dry = next(row for row in rows if row["name"] == "high_pressure_weak_greenhouse_dry")
    qualitative = {
        "dry_world_has_no_ocean": bool(
            dry["metrics"].get("ocean_fraction", 1.0) <= 1e-9
        ),
        "joint_extremes_finite_and_bounded": bool(
            next(row for row in rows if row["name"] == "joint_extremes")["pass"]
        ),
        "cold_dry_counterpart_finite_and_bounded": bool(
            next(row for row in rows if row["name"] == "cold_dry_counterpart")["pass"]
        ),
    }
    checks = {
        "representative_worlds_valid": all(row["pass"] for row in rows),
        "qualitative_checks": all(qualitative.values()),
    }
    return {
        "seeds": [int(row["seed"]) for row in rows],
        "worlds": rows,
        "qualitative": qualitative,
        "checks": checks,
        "pass": all(checks.values()),
    }


def _mean_metric(rows: list[dict], key: str, metric_key: str = "metrics") -> float | None:
    values = [
        float(row[metric_key][key])
        for row in rows
        if row.get(metric_key, {}).get(key) is not None and math.isfinite(float(row[metric_key][key]))
    ]
    return statistics.mean(values) if values else None


def _g7_worlds() -> dict:
    return {
        "small_high_g": {
            "planet_radius_km": 0.5 * planet.EARTH_RADIUS_KM,
            "surface_gravity_m_s2": 2.0 * planet.EARTH_GRAVITY_M_S2,
        },
        "large_low_g": {
            "planet_radius_km": 2.0 * planet.EARTH_RADIUS_KM,
            "surface_gravity_m_s2": 0.4 * planet.EARTH_GRAVITY_M_S2,
        },
        "earth_control": {},
    }


def _g7_entries(args: argparse.Namespace, cohort: str) -> list[dict]:
    entries = cohort_entries(cohort, args.max_worlds)
    if not entries:
        entries = [{"seed": int(args.seed if args.seed is not None else 11), "node_density": 1}]
    return entries


def _g7_checkpoint_context(args: argparse.Namespace, cohort: str):
    ckpt_path = getattr(args, "checkpoint", None)
    ckpt = load_checkpoint(ckpt_path)
    g7_config = checkpoint_config(args, mode="g7", cohort=cohort)
    if ckpt.get("config") != g7_config:
        ckpt = {}
    saved_worlds = dict(ckpt.get("worlds", {})) if isinstance(ckpt.get("worlds"), dict) else {}
    saved_density = dict(ckpt.get("density", {})) if isinstance(ckpt.get("density"), dict) else {}

    def write_checkpoint():
        if ckpt_path is not None:
            save_checkpoint(ckpt_path, {
                "config": g7_config, "worlds": saved_worlds, "density": saved_density,
            })

    return saved_worlds, saved_density, write_checkpoint


def _g7_world_row(
    args: argparse.Namespace, label: str, overrides: dict, entry: dict, index: int,
) -> dict:
    seed = int(entry["seed"])
    expected_node_density = (
        float(args.node_density) if args.node_density is not None
        else float(entry.get("node_density", 1.0))
    )
    world, start_meta = prepare_starting_world(
        entry,
        generate_fn=lambda opts, seed=seed: _generate(seed, args, entry=entry, **opts),
        overrides=overrides,
        max_age_myr=args.max_age_myr,
        age_step_years=float(args.age_step_years),
        allow_save=False,
        expected_node_density=expected_node_density,
        expected_climate_density=1.0 if args.climate_density is None else float(args.climate_density),
        expected_fluid_density=1.0 if args.fluid_density is None else float(args.fluid_density),
        cache_dir=getattr(args, "start_cache", None),
        cache_tag="stepped",
    )
    start_age = float(world.elapsed_years)
    one_myr = _fork_world(world)
    five_myr = _fork_world(world)
    one_trace = _new_trace(one_myr)
    five_trace = _new_trace(five_myr)
    started = time.perf_counter()
    _step_schedule(one_myr, float(args.g7_total_years), int(args.g7_fine_steps), trace=one_trace)
    runtime_one = time.perf_counter() - started
    started = time.perf_counter()
    _step_schedule(five_myr, float(args.g7_total_years), int(args.g7_coarse_steps), trace=five_trace)
    runtime_five = time.perf_counter() - started
    metrics = _metrics(one_myr, since_elapsed_years=start_age)
    coarse_metrics = _metrics(five_myr, since_elapsed_years=start_age)
    # Event logs are capped at MAX_EVENT_LOG_LENGTH; the per-step trace counts are the
    # authoritative schedule-level split/merge totals.
    metrics["split_events"] = one_trace["split_events"]
    metrics["merge_events"] = one_trace["merge_events"]
    coarse_metrics["split_events"] = five_trace["split_events"]
    coarse_metrics["merge_events"] = five_trace["merge_events"]
    relative_differences = {
        key: _relative_difference(metrics[key], coarse_metrics[key])
        for key in (
            "global_mean_air_temperature_c", "ice_fraction", "precipitation_mean_mm",
            "land_fraction", "plate_speed_mean_cm_per_yr", "relief_p95_m",
        )
    }
    ledgers = _ledgers(one_myr)
    coarse_ledgers = _ledgers(five_myr)
    rendered = _render_all_views(one_myr, int(args.render_width), int(args.render_height))
    passed = bool(
        metrics["finite"] and metrics["temperatures_in_0_800k"]
        and coarse_metrics["finite"] and coarse_metrics["temperatures_in_0_800k"]
        and _trace_passed(one_trace) and _trace_passed(five_trace)
        and bool(rendered) and all(item.get("ok") for item in rendered.values())
    )
    return {
        "label": label,
        "overrides": overrides,
        "entry_index": index,
        "seed": seed,
        "node_density": float(world.node_density),
        "start": start_meta,
        "metrics": metrics,
        "coarse_metrics": coarse_metrics,
        "relative_differences": relative_differences,
        "fine_trace": one_trace,
        "coarse_trace": five_trace,
        "ledgers": ledgers,
        "coarse_ledgers": coarse_ledgers,
        "runtime_seconds": runtime_one,
        "coarse_runtime_seconds": runtime_five,
        "rendered": rendered,
        "pass": passed,
        "resumed": False,
    }


def _g7_density_row(
    args: argparse.Namespace, label: str, overrides: dict, entry: dict, density: float,
) -> dict:
    seed = int(entry["seed"])
    world, start_meta = prepare_starting_world(
        entry,
        generate_fn=lambda opts, seed=seed, density=density: _generate(
            seed, args, entry=entry, node_density=density, **opts,
        ),
        overrides=overrides,
        max_age_myr=args.max_age_myr,
        age_step_years=float(args.age_step_years),
        allow_save=False,
        expected_node_density=density,
        expected_climate_density=1.0 if args.climate_density is None else float(args.climate_density),
        expected_fluid_density=1.0 if args.fluid_density is None else float(args.fluid_density),
        cache_dir=getattr(args, "start_cache", None),
        cache_tag="stepped",
    )
    start_age = float(world.elapsed_years)
    trace = _new_trace(world)
    started = time.perf_counter()
    _step_schedule(
        world, float(args.world_step_years) * int(args.world_steps), int(args.world_steps),
        trace=trace,
    )
    runtime = time.perf_counter() - started
    metrics = _metrics(world, since_elapsed_years=start_age)
    metrics["split_events"] = trace["split_events"]
    metrics["merge_events"] = trace["merge_events"]
    ledgers = _ledgers(world)
    rendered = _render_all_views(world, int(args.render_width), int(args.render_height))
    actual_density = float(world.node_density)
    passed = bool(
        metrics["finite"] and _trace_passed(trace)
        and bool(rendered) and all(item.get("ok") for item in rendered.values())
        and abs(actual_density - density) <= 1e-9
    )
    return {
        "label": label,
        "overrides": overrides,
        "seed": seed,
        "node_density": actual_density,
        "requested_node_density": density,
        "start": start_meta,
        "elapsed_years": float(world.elapsed_years),
        "metrics": metrics,
        "trace": trace,
        "ledgers": ledgers,
        "runtime_seconds": runtime,
        "rendered": rendered,
        "pass": passed,
        "resumed": False,
    }


def _g7_density_summary(
    worlds: dict, density_rows: list[dict], skip_node_density: bool,
) -> dict:
    if skip_node_density:
        return {}
    summary = {}
    for label, overrides in worlds.items():
        by_density = {
            float(row["requested_node_density"]): row
            for row in density_rows if row["label"] == label
        }
        low, high = by_density.get(1.0), by_density.get(4.0)
        if low is None or high is None:
            continue
        summary[label] = {
            "label": label,
            "overrides": overrides,
            "seed": int(low["seed"]),
            "actual_densities": [low["node_density"], high["node_density"]],
            "pair_valid": (
                abs(low["node_density"] - 1.0) <= 1e-9
                and abs(high["node_density"] - 4.0) <= 1e-9
            ),
            "relief_p95_delta_m": high["metrics"]["relief_p95_m"] - low["metrics"]["relief_p95_m"],
            "land_fraction_delta": high["metrics"]["land_fraction"] - low["metrics"]["land_fraction"],
            "ledger_max_relative_delta": max(
                abs(high["ledgers"][key] - low["ledgers"][key])
                for key in (
                    "continental_balance_relative", "craton_balance_relative",
                    "water_balance_relative",
                )
            ),
            "runtime_ratio_4_over_1": (
                high["runtime_seconds"] / low["runtime_seconds"]
                if low["runtime_seconds"] > 0.0 else None
            ),
        }
    return summary


def _summarize_g7(
    args: argparse.Namespace, cohort: str, entries: list[dict], worlds: dict,
    rows: list[dict], density_rows: list[dict],
) -> dict:
    by_label = {label: [row for row in rows if row["label"] == label] for label in worlds}
    earth = by_label["earth_control"]

    def relief_for(metric_key: str) -> dict:
        earth_p95 = _mean_metric(earth, "relief_p95_m", metric_key)
        high_p95 = _mean_metric(by_label["small_high_g"], "relief_p95_m", metric_key)
        low_p95 = _mean_metric(by_label["large_low_g"], "relief_p95_m", metric_key)
        earth_values = [float(row[metric_key]["relief_p95_m"]) for row in earth]
        noise_floor = (
            3.0 * statistics.pstdev(earth_values) if len(earth_values) > 1 else 0.0
        )
        direction = bool(
            earth_p95 is not None and high_p95 is not None and low_p95 is not None
            and high_p95 < earth_p95 - noise_floor
            and low_p95 > earth_p95 + noise_floor
        )
        return {
            "earth_control_p95_m": earth_p95,
            "small_high_g_p95_m": high_p95,
            "large_low_g_p95_m": low_p95,
            "noise_floor_m": noise_floor,
            "direction_ok": direction,
        }

    relief_fine = relief_for("metrics")
    relief_coarse = relief_for("coarse_metrics")
    relief_direction = relief_fine["direction_ok"] and relief_coarse["direction_ok"]

    def dynamics_for(metric_key: str) -> dict:
        dynamics = {}
        for label in ("small_high_g", "large_low_g"):
            dynamics[label] = {}
            for key in (
                "plate_count", "plate_speed_mean_cm_per_yr", "craton_continental_fraction",
                "land_fraction", "split_events", "merge_events",
            ):
                base_value = _mean_metric(earth, key, metric_key)
                value = _mean_metric(by_label[label], key, metric_key)
                ratio = None
                zero_event_policy = False
                if base_value is not None and value is not None:
                    if key in ("split_events", "merge_events") and base_value == 0.0:
                        # Zero-event policy: when Earth records no events, any nonnegative
                        # event count is reported without a ratio bound (ratio None if nonzero).
                        zero_event_policy = True
                        ratio = 1.0 if value == 0.0 else None
                        within = value >= 0.0
                    else:
                        ratio = value / base_value if base_value != 0.0 else (1.0 if value == 0.0 else None)
                        within = ratio is not None and 0.25 <= ratio <= 4.0
                else:
                    within = False
                dynamics[label][key] = {
                    "earth_control": base_value,
                    "value": value,
                    "ratio": ratio,
                    "within_0_25_to_4x": within,
                    "zero_event_policy": zero_event_policy,
                }
        return dynamics

    dynamics = dynamics_for("metrics")
    dynamics_coarse = dynamics_for("coarse_metrics")

    def runtime_for(runtime_key: str) -> dict:
        earth_runtime = statistics.median(row[runtime_key] for row in earth)
        runtime_rows = {}
        for label in ("small_high_g", "large_low_g"):
            runtime = statistics.median(row[runtime_key] for row in by_label[label])
            ratio = runtime / earth_runtime if earth_runtime > 0.0 else None
            runtime_rows[label] = {
                "earth_control_seconds": earth_runtime,
                "value_seconds": runtime,
                "ratio": ratio,
                "within_1_15x": ratio is not None and ratio <= 1.15,
            }
        return runtime_rows

    runtime_rows = runtime_for("runtime_seconds")
    runtime_coarse = runtime_for("coarse_runtime_seconds")
    density_summary = _g7_density_summary(
        worlds, density_rows, bool(getattr(args, "skip_node_density", False)),
    )
    parallel = int(getattr(args, "g7_workers", 1)) > 1
    runtime_within = all(
        item["within_1_15x"]
        for rows_for_schedule in (runtime_rows, runtime_coarse)
        for item in rows_for_schedule.values()
    )
    checks = {
        "g7_worlds_valid": all(row["pass"] for row in rows),
        "upper_tail_relief_direction": relief_direction,
        "plate_dynamics_within_0_25_to_4x": all(
            item["within_0_25_to_4x"]
            for schedule in (dynamics, dynamics_coarse)
            for label in schedule.values() for item in label.values()
        ),
        "node_density_sensitivity_valid": (
            (not args.skip_node_density)
            and bool(density_rows)
            and all(row["pass"] for row in density_rows)
            and len(density_summary) == len(worlds)
            and all(summary["pair_valid"] for summary in density_summary.values())
        ),
    }
    if parallel:
        # Parallel shard timings are contended and use a bounded per-worker thread budget;
        # only a serial (--g7-workers 1) run supplies the authoritative runtime verdict.
        checks["runtime_check_deferred_to_serial"] = True
    else:
        checks["runtime_within_1_15x_earth"] = runtime_within
    result = {
        "cohort": cohort,
        "seeds": sorted({int(entry["seed"]) for entry in entries}),
        "worlds": rows,
        "relief": relief_fine,
        "relief_coarse": relief_coarse,
        "dynamics": dynamics,
        "dynamics_coarse": dynamics_coarse,
        "runtime": runtime_rows,
        "runtime_coarse": runtime_coarse,
        "zero_event_policy": (
            "When Earth records zero split/merge events, any nonnegative label count passes; "
            "otherwise the count ratio must stay within 0.25-4x."
        ),
        "node_density_sensitivity": density_rows,
        "node_density_sensitivity_summary": density_summary,
        "node_density_sensitivity_skipped": bool(args.skip_node_density),
        "checks": checks,
        "pass": all(checks.values()),
    }
    if parallel:
        result["runtime_advisory"] = {
            "runtime_within_1_15x_earth": runtime_within,
            "note": "Contended parallel timings; run --g7-workers 1 for the authoritative runtime gate.",
        }
    return result


def _g7_label_order(worlds: dict, index: int) -> list[str]:
    labels = list(worlds)
    offset = index % len(labels) if labels else 0
    return labels[offset:] + labels[:offset]


def _collect_g7_rows(
    args: argparse.Namespace, cohort: str, entries: list[dict], worlds: dict, *,
    shard_index: int = 0, shard_count: int = 1, parallel_order: bool = False,
) -> tuple[list[dict], list[dict]]:
    saved_worlds, saved_density, write_checkpoint = _g7_checkpoint_context(args, cohort)
    prefix = f"g7 shard {shard_index}/{shard_count}" if shard_count > 1 else "g7"
    rows = []
    density_rows = []

    def world_row(label: str, index: int) -> dict:
        entry = entries[index]
        seed = int(entry["seed"])
        world_key = f"{label}:{index}:{seed}"
        if world_key in saved_worlds:
            row = dict(saved_worlds[world_key], resumed=True)
            print(f"{prefix} world {label} seed={seed} resumed", file=sys.stderr)
            return row
        row = _g7_world_row(args, label, worlds[label], entry, index)
        saved_worlds[world_key] = row
        write_checkpoint()
        print(
            f"{prefix} world {label} seed={seed} density={row['node_density']} "
            f"pass={row['pass']}",
            file=sys.stderr,
        )
        return row

    if parallel_order:
        for index in _g7_shard_indices(entries, shard_index, shard_count):
            for label in _g7_label_order(worlds, index):
                rows.append(world_row(label, index))
    else:
        for label in worlds:
            for index in _g7_shard_indices(entries, shard_index, shard_count):
                rows.append(world_row(label, index))

    if not args.skip_node_density:
        entry = entries[0]
        if shard_count > 1:
            density_tasks = _g7_shard_density_tasks(worlds, shard_index, shard_count)
        else:
            density_tasks = [
                (label, overrides, density)
                for label, overrides in worlds.items() for density in (1.0, 4.0)
            ]
        for label, overrides, density in density_tasks:
            density_key = f"{label}:{density:g}"
            if density_key in saved_density:
                row = dict(saved_density[density_key], resumed=True)
                print(
                    f"{prefix} node-density label={label} density={density} resumed",
                    file=sys.stderr,
                )
            else:
                row = _g7_density_row(args, label, overrides, entry, density)
                saved_density[density_key] = row
                write_checkpoint()
                print(
                    f"{prefix} node-density label={label} density={density} pass={row['pass']}",
                    file=sys.stderr,
                )
            density_rows.append(row)
    return rows, density_rows


def _run_g7(args: argparse.Namespace, cohort: str) -> dict:
    entries = _g7_entries(args, cohort)
    worlds = _g7_worlds()
    rows, density_rows = _collect_g7_rows(args, cohort, entries, worlds)
    result = _summarize_g7(args, cohort, entries, worlds, rows, density_rows)
    result["workers"] = 1
    return result


def _g7_entry_cost(entry: dict) -> float:
    target_myr = max(float(entry.get("target_myr", 0.0)), 0.0)
    density = max(float(entry.get("node_density", 1.0)), 1.0)
    return (target_myr + 60.0) * density


def _g7_shard_indices(entries: list[dict], shard_index: int, shard_count: int) -> list[int]:
    load = [0.0] * shard_count
    shards: list[list[int]] = [[] for _ in range(shard_count)]
    for index in sorted(range(len(entries)), key=lambda i: (-_g7_entry_cost(entries[i]), i)):
        target = min(range(shard_count), key=lambda shard: (load[shard], shard))
        shards[target].append(index)
        load[target] += _g7_entry_cost(entries[index])
    return sorted(shards[shard_index])


def _g7_shard_density_tasks(
    worlds: dict, shard_index: int, shard_count: int,
) -> list[tuple[str, dict, float]]:
    flat = [
        (order_index, label, overrides, density)
        for order_index, (label, overrides) in enumerate(worlds.items())
        for density in (1.0, 4.0)
    ]
    load = [0.0] * shard_count
    assigned: list[list[tuple[int, str, dict, float]]] = [[] for _ in range(shard_count)]
    for order_index, label, overrides, density in sorted(
        flat, key=lambda item: (-item[3], item[0]),
    ):
        target = min(range(shard_count), key=lambda shard: (load[shard], shard))
        assigned[target].append((order_index, label, overrides, density))
        load[target] += density
    selected = sorted(assigned[shard_index], key=lambda item: item[0])
    return [(label, overrides, density) for _, label, overrides, density in selected]


def _run_g7_shard(args: argparse.Namespace, cohort: str) -> dict:
    entries = _g7_entries(args, cohort)
    worlds = _g7_worlds()
    shard_index = int(args.g7_shard_index)
    shard_count = int(args.g7_shard_count)
    if not 0 <= shard_index < shard_count:
        raise ValueError(f"invalid G7 shard {shard_index}/{shard_count}")
    rows, density_rows = _collect_g7_rows(
        args, cohort, entries, worlds, shard_index=shard_index,
        shard_count=shard_count, parallel_order=True,
    )
    return {"worlds": rows, "density_rows": density_rows}

def _g7_child_argv(
    args: argparse.Namespace, cohort: str, shard_index: int, shard_count: int,
    out_path: Path, checkpoint_path: Path | None, worker_threads: int | None = None,
) -> list[str]:
    argv = [sys.executable, str(Path(__file__).resolve()), "--mode", "g7", "--cohort", cohort]
    for flag, attr in (
        ("--max-worlds", "max_worlds"), ("--seed", "seed"),
        ("--node-density", "node_density"), ("--climate-density", "climate_density"),
        ("--fluid-density", "fluid_density"), ("--max-age-myr", "max_age_myr"),
        ("--age-step-years", "age_step_years"), ("--world-step-years", "world_step_years"),
        ("--world-steps", "world_steps"), ("--g7-total-years", "g7_total_years"),
        ("--g7-fine-steps", "g7_fine_steps"), ("--g7-coarse-steps", "g7_coarse_steps"),
        ("--render-width", "render_width"), ("--render-height", "render_height"),
    ):
        value = getattr(args, attr, None)
        if value is not None:
            argv.extend([flag, str(value)])
    if getattr(args, "skip_node_density", False):
        argv.append("--skip-node-density")
    if getattr(args, "start_cache", None) is not None:
        argv.extend(["--start-cache", str(args.start_cache)])
    if checkpoint_path is not None:
        argv.extend(["--checkpoint", str(checkpoint_path)])
    argv.extend([
        "--g7-workers", "1", "--g7-shard-index", str(shard_index),
        "--g7-shard-count", str(shard_count), "--out", str(out_path),
    ])
    if worker_threads is not None:
        argv.extend(["--g7-worker-threads", str(worker_threads)])
    return argv


def _merge_g7_shards(
    entries: list[dict], worlds: dict, payloads: list[dict], skip_node_density: bool,
) -> tuple[list[dict], list[dict]]:
    world_lookup = {}
    for payload in payloads:
        for row in payload.get("worlds", []):
            world_lookup[(row["label"], int(row["entry_index"]), int(row["seed"]))] = row
    rows = []
    for label in worlds:
        for index, entry in enumerate(entries):
            key = (label, index, int(entry["seed"]))
            if key not in world_lookup:
                raise RuntimeError(f"G7 shard merge missing world row {key}")
            rows.append(world_lookup[key])
    density_lookup = {
        (row["label"], float(row["requested_node_density"])): row
        for payload in payloads for row in payload.get("density_rows", [])
    }
    density_rows = []
    if not skip_node_density:
        for label in worlds:
            for density in (1.0, 4.0):
                key = (label, density)
                if key not in density_lookup:
                    raise RuntimeError(f"G7 shard merge missing density row {key}")
                density_rows.append(density_lookup[key])
    return rows, density_rows


def _terminate_processes(processes: list[subprocess.Popen]) -> None:
    for process in processes:
        if process.poll() is None:
            process.terminate()
    for process in processes:
        if process.poll() is None:
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def _run_g7_parallel(args: argparse.Namespace, cohort: str) -> dict:
    entries = _g7_entries(args, cohort)
    worlds = _g7_worlds()
    workers = int(args.g7_workers)
    if workers < 1:
        raise ValueError("--g7-workers must be >= 1")
    worker_threads = compute_threads.LIMIT or max(1, (os.cpu_count() or 1) // workers)
    child_env = os.environ.copy()
    # Explicit launches already pin inner numerical libraries to one thread.
    # Preserve those limits when launching each shard (#1409).
    if compute_threads.LIMIT is None:
        for variable in (
            "RAYON_NUM_THREADS", "OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS",
            "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS", "NUMEXPR_NUM_THREADS",
        ):
            child_env[variable] = str(worker_threads)
    checkpoint = getattr(args, "checkpoint", None)
    processes: list[subprocess.Popen] = []
    with tempfile.TemporaryDirectory(prefix="planet-g7-shards-") as tmpdir:
        try:
            shard_paths = []
            for shard_index in range(workers):
                out_path = Path(tmpdir) / f"shard-{shard_index}.json"
                checkpoint_path = (
                    Path(f"{checkpoint}.shard{shard_index}") if checkpoint is not None else None
                )
                argv = _g7_child_argv(
                    args, cohort, shard_index, workers, out_path, checkpoint_path,
                    worker_threads=worker_threads,
                )
                processes.append(subprocess.Popen(
                    argv, stdout=subprocess.DEVNULL, env=child_env,
                ))
                shard_paths.append(out_path)
            pending = list(enumerate(processes))
            failed = None
            while pending:
                for pair in list(pending):
                    index, process = pair
                    code = process.poll()
                    if code is not None:
                        pending.remove(pair)
                        if code != 0:
                            failed = (index, code)
                            break
                if failed is not None:
                    break
                if pending:
                    time.sleep(0.5)
            if failed is not None:
                raise RuntimeError(f"G7 shard worker failed: {failed}")
            payloads = [
                json.loads(path.read_text(encoding="utf-8"))["g7_shard"]
                for path in shard_paths
            ]
        finally:
            _terminate_processes(processes)
    rows, density_rows = _merge_g7_shards(
        entries, worlds, payloads, bool(getattr(args, "skip_node_density", False)),
    )
    result = _summarize_g7(args, cohort, entries, worlds, rows, density_rows)
    result["workers"] = workers
    result["runtime_threads_per_worker"] = worker_threads
    result["runtime_timing_note"] = (
        "Parallel shard rows are timed with bounded per-worker threads; serial/reference "
        "wall-clock timing may differ."
    )
    return result

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mode", choices=("step-size", "multimyr", "worlds", "heldout", "g7", "all"), default="all")
    parser.add_argument("--cohort", choices=("smoke", "eval20", "heldout"), default="eval20")
    parser.add_argument("--max-worlds", type=int, default=None)
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--node-density", type=float, default=None)
    parser.add_argument("--climate-density", type=float, default=None)
    parser.add_argument("--fluid-density", type=float, default=None)
    parser.add_argument("--max-age-myr", type=float, default=None)
    parser.add_argument("--age-step-years", type=float, default=1_000_000.0)
    parser.add_argument("--world-step-years", type=float, default=20_000.0)
    parser.add_argument("--world-steps", type=int, default=10)
    parser.add_argument("--g7-total-years", type=float, default=50_000_000.0)
    parser.add_argument("--g7-fine-steps", type=int, default=50)
    parser.add_argument("--g7-coarse-steps", type=int, default=10)
    parser.add_argument("--skip-node-density", action="store_true")
    parser.add_argument("--render-width", type=int, default=96)
    parser.add_argument("--render-height", type=int, default=48)
    parser.add_argument(
        "--start-cache", type=Path, default=None,
        help="Scratch directory for cached reconstructed starting worlds (keyed by commit/entry).",
    )
    parser.add_argument(
        "--checkpoint", type=Path, default=None,
        help="Per-world checkpoint JSON; resumes matching completed worlds. Parallel G7 uses "
             "<checkpoint>.shard{i} files and does not share a serial checkpoint.",
    )
    parser.add_argument(
        "--g7-workers", type=int, default=1,
        help="Run G7 rows in N parallel shard processes (default 1 = in-process). Clear N "
             "compute-budget slots first; parallel mode reports the runtime gate as advisory.",
    )
    parser.add_argument("--g7-shard-index", type=int, default=-1, help=argparse.SUPPRESS)
    parser.add_argument("--g7-shard-count", type=int, default=1, help=argparse.SUPPRESS)
    parser.add_argument("--g7-worker-threads", type=int, default=None, help=argparse.SUPPRESS)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.g7_workers < 1:
        parser.error("--g7-workers must be >= 1")
    if args.g7_shard_count < 1:
        parser.error("--g7-shard-count must be >= 1")
    if args.g7_shard_index < -1 or args.g7_shard_index >= args.g7_shard_count:
        parser.error("--g7-shard-index must be -1 or in [0, --g7-shard-count)")
    started = time.perf_counter()
    report = {
        "rfc": "0025",
        "gate": "G3/G7",
        "script": "bin/debug/planet_stepped_gate.py",
        "commit": commit(),
        "mode": args.mode,
        "cohort": args.cohort,
        "node_density": args.node_density,
        "climate_density": args.climate_density,
        "fluid_density": args.fluid_density,
        "max_age_myr": args.max_age_myr,
        "max_worlds": args.max_worlds,
        "start_cache_enabled": args.start_cache is not None,
        "checkpoint_enabled": args.checkpoint is not None,
        "g7_workers": args.g7_workers,
        "seeds": [],
        "sections": {},
    }
    if args.mode in ("step-size", "all", "heldout"):
        cohort = "heldout" if args.mode == "heldout" else args.cohort
        report["step_size"] = _run_step_size(args, cohort)
        report["sections"]["step_size"] = report["step_size"]["pass"]
        report["seeds"].extend(report["step_size"]["seeds"])
    if args.mode in ("multimyr", "all"):
        report["multimyr"] = _run_multimyr(args, args.cohort)
        report["sections"]["multimyr"] = report["multimyr"]["pass"]
        report["seeds"].extend(report["multimyr"]["seeds"])
    if args.mode in ("worlds", "all"):
        report["worlds"] = _run_worlds(args)
        report["sections"]["worlds"] = report["worlds"]["pass"]
        report["seeds"].extend(report["worlds"]["seeds"])
    if args.mode == "g7":
        if args.g7_shard_index >= 0:
            report["g7_shard"] = _run_g7_shard(args, args.cohort)
            report["sections"]["g7_shard"] = True
            report["seeds"].extend(int(row["seed"]) for row in report["g7_shard"]["worlds"])
        else:
            if args.g7_workers > 1:
                report["g7"] = _run_g7_parallel(args, args.cohort)
            else:
                report["g7"] = _run_g7(args, args.cohort)
            report["sections"]["g7"] = report["g7"]["pass"]
            report["seeds"].extend(report["g7"]["seeds"])
    report["seeds"] = sorted(set(report["seeds"]))
    report["pass"] = all(report["sections"].values()) if report["sections"] else True
    report["elapsed_seconds"] = time.perf_counter() - started
    write_report(args.out, report)
    print(json.dumps({"pass": report["pass"], "sections": report["sections"]}, indent=2))
    return 0 if report["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
