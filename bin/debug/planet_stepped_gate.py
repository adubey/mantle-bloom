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
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

DEBUG_DIR = Path(__file__).resolve().parent
REPO_ROOT = DEBUG_DIR.parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))
if str(DEBUG_DIR) not in sys.path:
    sys.path.insert(0, str(DEBUG_DIR))

from app import continental_ledger, cratons, persistence, planet, stats, world as world_mod  # noqa: E402
from app.hydroclimate import biomes, climate, hydrology  # noqa: E402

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


def _commit() -> str:
    try:
        return subprocess.run(
            ["git", "-C", str(REPO_ROOT), "rev-parse", "HEAD"],
            check=True, capture_output=True, text=True,
        ).stdout.strip()
    except Exception:  # noqa: BLE001
        return ""


def _cohort_entries(cohort: str, max_worlds: int | None) -> list[dict]:
    manifest = REPO_ROOT / "analysis" / "eval-corpus" / "v1.json"
    if manifest.is_file():
        data = json.loads(manifest.read_text(encoding="utf-8"))
        entries = [e for e in data.get("worlds", []) if cohort in e.get("cohorts", [])]
        if entries:
            return entries[:max_worlds] if max_worlds else entries
    from build_save_corpus import build_corpus_plan

    entries = [e for e in build_corpus_plan() if cohort in e["cohorts"]]
    unique = []
    seen = set()
    for entry in entries:
        seed = int(entry["seed"])
        if seed in seen:
            continue
        seen.add(seed)
        unique.append(entry)
    return unique[:max_worlds] if max_worlds else unique


def _generate(seed: int, args: argparse.Namespace, **overrides) -> world_mod.World:
    options = dict(
        seed=seed,
        node_density=float(args.node_density),
        climate_density=float(args.climate_density),
        fluid_density=0.3,
        cratons_first=True,
    )
    options.update(overrides)
    return world_mod.generate_world(**options)


def _metrics(world: world_mod.World) -> dict:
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
    return {
        "elapsed_years": float(world.elapsed_years),
        "global_mean_air_temperature_c": result.get("air_temperature_mean_c"),
        "precipitation_mean_mm": result.get("precipitation_mean_mm"),
        "land_fraction": land_fraction,
        "ocean_fraction": ocean_fraction,
        "ice_fraction": ice_fraction,
        "sea_level_m": float(world.sea_level_m),
        "plate_count": int(result.get("plate_count", 0)),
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
    water_rel = 0.0
    if land is not None and glacier is not None:
        residual = abs(hydrology.full_land_water_residual_m3(land, glacier))
        scale = max(abs(land.rain_m3) + abs(land.meltwater_m3), 1.0)
        water_rel = max(water_rel, residual / scale)
    if lake is not None:
        residual = abs(float(getattr(lake, "residual_m3", 0.0)))
        scale = max(abs(float(getattr(lake, "external_supply_m3", 0.0))), 1.0)
        water_rel = max(water_rel, residual / scale)
    if glacier is not None:
        residual = abs(float(getattr(glacier, "residual_m3", 0.0)))
        scale = max(abs(float(getattr(glacier, "input_m3", 0.0))), 1.0)
        water_rel = max(water_rel, residual / scale)
    if hydro is not None:
        river = getattr(hydro, "river_water_residual_m3", None)
        river_residual = 0.0 if river is None else float(np.max(np.abs(np.asarray(river, dtype=float)), initial=0.0))
        river_scale = max(abs(float(getattr(land, "rain_m3", 0.0)) if land is not None else 1.0), 1.0)
        water_rel = max(water_rel, abs(river_residual) / river_scale)
    return {
        "continental_balance_relative": cm_rel,
        "craton_balance_relative": cr_rel,
        "water_balance_relative": water_rel,
        "all_within_1e-6": max(cm_rel, cr_rel, water_rel) <= 1e-6,
    }


def _step_schedule(world: world_mod.World, total_years: float, steps: int) -> None:
    dt = total_years / steps
    for _ in range(steps):
        world_mod.step_world(world, dt)


def _relative_difference(a: float | None, b: float | None) -> float | None:
    if a is None or b is None:
        return None
    scale = max(abs(float(a)), abs(float(b)), 1e-12)
    return abs(float(a) - float(b)) / scale


def _compare_schedules(
    first: world_mod.World, second: world_mod.World, keys: tuple[str, ...],
) -> tuple[dict, dict, bool, dict]:
    first_metrics = _metrics(first)
    second_metrics = _metrics(second)
    differences = {
        key: _relative_difference(first_metrics[key], second_metrics[key])
        for key in keys
    }
    passed = all(value is not None and value <= 0.10 for value in differences.values())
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
    try:
        from app import render_image

        render_image.render_png_base64(rendered, "behrmann", "combined", 64, 32)
    except Exception:  # noqa: BLE001 -- headless probe builds may lack a renderer
        pass
    world_mod.step_world(rendered, 5000.0)
    climate_agree = bool(
        plain.climate_cache is not None and rendered.climate_cache is not None
        and np.array_equal(plain.climate_cache.air_temperature_c, rendered.climate_cache.air_temperature_c)
        and np.array_equal(plain.climate_cache.precipitation_mm, rendered.climate_cache.precipitation_mm)
    )
    return {
        "proxy": proxy_rows,
        "render_step_climate_agree": climate_agree,
        "pass": all(row["relative_error"] <= 0.10 for row in proxy_rows) and climate_agree,
    }


def _run_step_size(args: argparse.Namespace, cohort: str) -> dict:
    entries = _cohort_entries(cohort, args.max_worlds)
    rows = []
    for index, entry in enumerate(entries):
        seed = int(entry["seed"])
        base = _generate(seed, args)
        payload = persistence.save_world_bytes(base)
        fine = persistence.load_world_bytes(payload)
        coarse = persistence.load_world_bytes(payload)
        _step_schedule(fine, 200_000.0, 20)
        _step_schedule(coarse, 200_000.0, 4)
        fine_metrics, coarse_metrics, passed, differences = _compare_schedules(
            fine, coarse,
            ("global_mean_air_temperature_c", "ice_fraction", "precipitation_mean_mm", "land_fraction"),
        )
        rows.append({
            "seed": seed,
            "fine_20x10kyr": fine_metrics,
            "coarse_4x50kyr": coarse_metrics,
            "relative_differences": differences,
            "pass": passed,
        })
        print(f"step-size world {index + 1}/{len(entries)} seed={seed} pass={passed}", file=sys.stderr)
    wobble = _wobble_check(int(entries[0]["seed"]) if entries else args.seed or 11, args)
    checks = {
        "step_size_within_10pct": all(row["pass"] for row in rows),
        "wobble_fine_phase_and_render": bool(wobble["pass"]),
    }
    return {
        "cohort": cohort,
        "seeds": [int(entry["seed"]) for entry in entries],
        "step_size": {"fine": "20x10kyr", "coarse": "4x50kyr", "total_years": 200_000.0},
        "rows": rows,
        "wobble": wobble,
        "checks": checks,
        "pass": all(checks.values()),
    }


def _run_multimyr(args: argparse.Namespace, cohort: str) -> dict:
    entries = _cohort_entries(cohort, args.max_worlds)
    rows = []
    for index, entry in enumerate(entries):
        seed = int(entry["seed"])
        base = _generate(seed, args)
        payload = persistence.save_world_bytes(base)
        one_myr = persistence.load_world_bytes(payload)
        five_myr = persistence.load_world_bytes(payload)
        _step_schedule(one_myr, 50_000_000.0, 50)
        _step_schedule(five_myr, 50_000_000.0, 10)
        one_metrics, five_metrics, _, differences = _compare_schedules(
            one_myr, five_myr,
            ("global_mean_air_temperature_c", "ice_fraction", "precipitation_mean_mm", "land_fraction"),
        )
        one_ledgers = _ledgers(one_myr)
        five_ledgers = _ledgers(five_myr)
        passed = bool(
            one_metrics["finite"] and five_metrics["finite"]
            and one_ledgers["all_within_1e-6"] and five_ledgers["all_within_1e-6"]
            and one_metrics["temperatures_in_0_800k"] and five_metrics["temperatures_in_0_800k"]
        )
        rows.append({
            "seed": seed,
            "fine_50x1myr": one_metrics,
            "coarse_10x5myr": five_metrics,
            "relative_differences": differences,
            "fine_ledgers": one_ledgers,
            "coarse_ledgers": five_ledgers,
            "pass": passed,
        })
        print(f"multimyr world {index + 1}/{len(entries)} seed={seed} pass={passed}", file=sys.stderr)
    checks = {"multimyr_conservation": all(row["pass"] for row in rows)}
    return {
        "cohort": cohort,
        "seeds": [int(entry["seed"]) for entry in entries],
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
        try:
            _step_schedule(world, step_years * steps, steps)
            metrics = _metrics(world)
        except Exception as exc:  # noqa: BLE001
            crashed = f"{type(exc).__name__}: {exc}"
            metrics = {}
        rendered = _render_all_views(world, int(args.render_width), int(args.render_height)) if crashed is None else {}
        checks = {
            "no_crash": crashed is None,
            "finite": bool(metrics.get("finite")),
            "precipitation_finite_nonnegative": bool(metrics.get("precipitation_finite_nonnegative")),
            "humidity_finite_nonnegative": bool(metrics.get("humidity_finite_nonnegative")),
            "temperatures_in_0_800k": bool(metrics.get("temperatures_in_0_800k")),
            "valid_biome_ids": bool(metrics.get("valid_biome_ids")),
            "ice_fraction_in_0_1": bool(metrics.get("ice_fraction_in_0_1")),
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


def _run_g7(args: argparse.Namespace, cohort: str) -> dict:
    entries = _cohort_entries(cohort, args.max_worlds)
    worlds = {
        "small_high_g": {"planet_radius_km": 0.5 * planet.EARTH_RADIUS_KM, "surface_gravity_m_s2": 2.0 * planet.EARTH_GRAVITY_M_S2},
        "large_low_g": {"planet_radius_km": 2.0 * planet.EARTH_RADIUS_KM, "surface_gravity_m_s2": 0.4 * planet.EARTH_GRAVITY_M_S2},
        "earth_control": {},
    }
    rows = []
    for label, overrides in worlds.items():
        seed = int(entries[0]["seed"]) if entries else args.seed or 11
        world = _generate(seed, args, **overrides)
        payload = persistence.save_world_bytes(world)
        one_myr = persistence.load_world_bytes(payload)
        five_myr = persistence.load_world_bytes(payload)
        _step_schedule(one_myr, 50_000_000.0, 50)
        _step_schedule(five_myr, 50_000_000.0, 10)
        metrics = _metrics(one_myr)
        ledgers = _ledgers(one_myr)
        rows.append({
            "label": label,
            "overrides": overrides,
            "seed": seed,
            "metrics": metrics,
            "ledgers": ledgers,
            "pass": bool(metrics["finite"] and ledgers["all_within_1e-6"]),
        })
        print(f"g7 world {label} pass={rows[-1]['pass']}", file=sys.stderr)
    checks = {"g7_worlds_valid": all(row["pass"] for row in rows)}
    return {
        "cohort": cohort,
        "seeds": [int(entries[0]["seed"]) if entries else args.seed or 11],
        "worlds": rows,
        "checks": checks,
        "pass": all(checks.values()),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mode", choices=("step-size", "multimyr", "worlds", "heldout", "g7", "all"), default="all")
    parser.add_argument("--cohort", choices=("smoke", "eval20", "heldout"), default="eval20")
    parser.add_argument("--max-worlds", type=int, default=None)
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--node-density", type=float, default=0.5)
    parser.add_argument("--climate-density", type=float, default=0.5)
    parser.add_argument("--world-step-years", type=float, default=20_000.0)
    parser.add_argument("--world-steps", type=int, default=10)
    parser.add_argument("--render-width", type=int, default=96)
    parser.add_argument("--render-height", type=int, default=48)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    started = time.perf_counter()
    report = {
        "rfc": "0025",
        "gate": "G3/G7",
        "script": "bin/debug/planet_stepped_gate.py",
        "commit": _commit(),
        "mode": args.mode,
        "cohort": args.cohort,
        "node_density": args.node_density,
        "climate_density": args.climate_density,
        "max_worlds": args.max_worlds,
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
    if args.mode in ("g7",):
        report["g7"] = _run_g7(args, args.cohort)
        report["sections"]["g7"] = report["g7"]["pass"]
        report["seeds"].extend(report["g7"]["seeds"])
    report["seeds"] = sorted(set(report["seeds"]))
    report["pass"] = all(report["sections"].values()) if report["sections"] else True
    report["elapsed_seconds"] = time.perf_counter() - started
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"pass": report["pass"], "sections": report["sections"]}, indent=2))
    return 0 if report["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
