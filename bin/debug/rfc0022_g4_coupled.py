#!/usr/bin/env python3
"""RFC 0022 G4 (#1098): step worlds with the frozen G3b climate candidate coupled in.

This is a diagnostic coupling prototype, not the Phase 1-3 implementation. `backend/` is
untouched: `--climate candidate` replaces `climate.compute_climate` in this process only.
The replacement keeps the legacy grid sampling, connectivity-aware ocean mask, lake depth and
land temperature, and overrides wind, currents, current-advected SST, humidity, precipitation,
air temperature, swells and display biomes with the candidate's two-solstice solve. The
candidate solves on that same ocean mask, so sub-sea-level land stays land (an inland water
source only where it holds lakes or rivers). Vegetation
recycling uses the preceding step's candidate rain (H2's one-step lag); the first call is a
cold start with no recycling. `--climate legacy` runs the unmodified `origin/main` pipeline as
the control. On the Phase 3 tree, --climate production records both production ledgers.
--climate paired-fields also measures G4 on the same state before each production step.

Usage:
  # Fresh start save, shared by both arms (generated with the legacy climate).
  backend/.venv/bin/python bin/debug/rfc0022_g4_coupled.py generate --seed N --out <captures>/seed-N-0y.bloom
  # One arm. Checkpoints every --checkpoint-myr; every step is recorded.
  backend/.venv/bin/python bin/debug/rfc0022_g4_coupled.py run <save> --climate candidate \\
      --params analysis/issue1093/g3b-params.json --myr 50 --step-years 500000 --checkpoint-myr 10 \\
      --out <captures>/seed-N-candidate-0.5.json
  # Save compatibility: an old .mbworld or v5 .bloom loads with the candidate installed and steps.
  backend/.venv/bin/python bin/debug/rfc0022_g4_coupled.py run <old save> --climate candidate \\
      --params analysis/issue1093/g3b-params.json --myr 1 --step-years 500000 --checkpoint-myr 0.5 --out <json>
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import dataclasses
import hashlib
import json
import os
from pathlib import Path
import platform
import sys
import time

sys.path.insert(0, str(Path(__file__).parent))
from experiment_threads import EXPERIMENT_WORKERS

import numpy as np

ROOT = Path(__file__).resolve().parents[2]

from replay_lib import load_replay, run_replay  # noqa: E402

M3_PER_KM3 = 1e9
ARID_MM_YR = 250.0
KOPPEN_PRESENT_SHARE = 0.01
LEDGER_LIMIT = {"S3": 1e-8}  # every other tier: 1e-10, as in G2/G3


def _area_weights(fields):
    return np.broadcast_to(np.cos(np.radians(fields.lat_deg))[:, None], fields.precipitation_mm.shape)


class CandidateClimate:
    """Callable with compute_climate's signature, backed by the G3 WorldExperiment."""

    def __init__(self, original, params, pool):
        from rfc0022_g3_worlds import WorldExperiment  # imports app from this tree's backend

        self.original, self.params, self.pool = original, params, pool
        self.experiment_type = WorldExperiment
        self.experiments = {}
        self.rain = None  # (elapsed_years, native mean rain) of the latest full solve
        self.lag_source = None  # rain from strictly earlier world time, feeding recycling
        self.calls = {"candidate": 0, "skip_moisture": 0, "other_grid": 0}
        self.last = {}

    def _experiment(self, world, density):
        exp = self.experiments.get(density)
        if exp is None or exp.world is not world:
            exp = self.experiment_type(world, density, params=self.params)
            self.experiments[density] = exp
        return exp

    def _advance_lag(self, years):
        # Repeated calls on one world state (load rebuild, stats) must not advance the lag.
        if self.rain is not None and self.rain[0] != years:
            self.lag_source = self.rain[1]

    def __call__(self, world, height=None, width=None, node_cloud=None, skip_moisture=False):
        from app.hydroclimate import climate

        if height is None:
            height, width = climate.GRID_HEIGHT, climate.GRID_WIDTH
        densities = {climate.grid_dimensions(1.0): 1, climate.grid_dimensions(4.0): 4}
        density = densities.get((height, width))
        if skip_moisture or density is None:
            self.calls["skip_moisture" if skip_moisture else "other_grid"] += 1
            return self.original(world, height, width, node_cloud=node_cloud, skip_moisture=skip_moisture)
        legacy = self.original(world, height, width, node_cloud=node_cloud, skip_moisture=True)
        started = time.perf_counter()
        exp = self._experiment(world, density)
        exp.refresh_surface(climate.ice_age_cooling_c(world), ocean_mask=legacy.is_ocean)
        exp.configure(self.params)
        self._advance_lag(world.elapsed_years)
        lagged = bool(self.params["vegetation"]) and self.lag_source is not None
        if lagged:
            exp.set_lagged_recycling(self.lag_source)
        tilt = np.radians(world.axial_tilt_deg)
        candidate = exp.run((-tilt, tilt), self.pool, full_fields=True)
        self.rain = (world.elapsed_years, exp.last_mean_rain)
        fields = self._merge(world, legacy, candidate)
        self.calls["candidate"] += 1
        budgets = [_ledger(answer) for answer in exp.last_answers]
        area = _area_weights(legacy)
        self.last = {
            "seconds": time.perf_counter() - started,
            "lagged_recycling": lagged,
            "max_ledger": max(b["ledger"] for b in budgets),
            "ledger_closed": all(b["ledger"] < LEDGER_LIMIT.get(b["tier"], 1e-10) for b in budgets),
            "min_water_kg_m2": min(b["min_water"] for b in budgets),
            "tiers": [b["tier"] for b in budgets],
            # Land at or below sea level that the connectivity-aware mask keeps dry (#1098 amendment).
            "sub_sea_level_land_fraction": float(np.average(
                ~legacy.is_ocean & (legacy.elevation_m <= world.sea_level_m), weights=area)),
        }
        return fields

    def _merge(self, world, legacy, candidate):
        from app.hydroclimate import climate

        sst = candidate.ocean_temperature_c
        bootstrap = getattr(climate, "compute_air_temperature", None)
        if bootstrap is not None and world.atmosphere_cfd_state is None:
            air = bootstrap(legacy.land_temperature_c, sst, legacy.is_ocean, legacy.world_xyz)
        elif bootstrap is None or world.wind_model != "cfd":
            air = climate.compute_air_temperature_diagnostic(legacy.land_temperature_c, sst, legacy.is_ocean)
        else:
            air = legacy.air_temperature_c
        rain = candidate.precipitation_mm
        return dataclasses.replace(
            legacy, ocean_temperature_c=sst, air_temperature_c=air,
            wind_u=candidate.wind_u, wind_v=candidate.wind_v,
            current_u=candidate.current_u, current_v=candidate.current_v,
            humidity_g_kg=candidate.humidity_g_kg, precipitation_mm=rain,
            swell_rows=candidate.swell_rows, swell_cols=candidate.swell_cols,
            biome_ids=climate.classify_surface_biomes(
                world, legacy.lat_deg, legacy.elevation_m, legacy.is_ocean, air, sst, rain),
        )


def _ledger(answer):
    water = answer.water
    return {"tier": answer.solver_tier, "ledger": float(water.relative_ledger_residual),
            "min_water": float(min(water.vapor_kg_m2.min(), water.cloud_kg_m2.min()))}


def install_candidate(params, pool):
    from app.hydroclimate import climate

    candidate = CandidateClimate(climate.compute_climate, params, pool)
    climate.compute_climate = candidate  # every caller uses climate.compute_climate(...)
    return candidate


def compare_production_fields(params, pool):
    """Shadow the production call with the G4 candidate on the identical surface."""
    from app.hydroclimate import climate, climate_moisture

    original = climate.compute_climate
    candidate = CandidateClimate(original, params, pool)
    comparison = {}

    def compute(world, height=None, width=None, node_cloud=None, skip_moisture=False):
        shape = (climate.GRID_HEIGHT, climate.GRID_WIDTH) if height is None else (height, width)
        fields = original(world, *shape, node_cloud=node_cloud, skip_moisture=skip_moisture)
        if skip_moisture:
            return fields
        reference = candidate(world, *shape, node_cloud=node_cloud)
        history = fields.moisture_history
        reference_lag = candidate.lag_source
        lag_error = None
        if history.lagged_rain_mm is not None and reference_lag is not None:
            experiment = candidate.experiments[world.climate_density]
            lag_mm = experiment._restrict(reference_lag) * climate_moisture.SECONDS_PER_YEAR
            lag_error = float(np.max(abs(history.lagged_rain_mm - lag_mm)))
        comparison.update(
            lag_error_mm=lag_error,
            max_abs={name: float(np.max(abs(getattr(fields, name) - getattr(reference, name))))
                     for name in ("elevation_m", "lake_depth_m", "ocean_temperature_c", "air_temperature_c",
                                  "wind_u", "wind_v", "humidity_g_kg", "precipitation_mm")},
            ocean_mask_difference=int(np.count_nonzero(fields.is_ocean != reference.is_ocean)),
        )
        return fields

    climate.compute_climate = compute
    return comparison


def _koppen(fields, tilt_deg):
    from app.hydroclimate import biomes

    land = ~fields.is_ocean
    if not land.any():
        return {}
    latitude = np.broadcast_to(fields.lat_deg[:, None], fields.precipitation_mm.shape)
    ids = biomes.classify_koppen(fields.land_temperature_c, fields.precipitation_mm, latitude,
                                 biomes.grid_continentality(fields.is_ocean),
                                 axial_tilt_deg=tilt_deg)
    weights = _area_weights(fields)[land]
    shares = np.bincount(ids[land], weights=weights, minlength=len(biomes.KOPPEN_CODES)) / weights.sum()
    present = shares[shares > 0]
    return {"classes_over_1pct": int(np.sum(shares >= KOPPEN_PRESENT_SHARE)),
            "effective_classes": float(np.exp(-np.sum(present * np.log(present)))),
            "shares": {code: round(float(s), 5) for code, s in zip(biomes.KOPPEN_CODES, shares, strict=True) if s > 0}}


def climate_metrics(fields, tilt_deg):
    area = _area_weights(fields)
    land = ~fields.is_ocean
    polar = land & (np.abs(fields.lat_deg)[:, None] >= 60.0)
    rain = fields.precipitation_mm

    def mean(mask):
        return float(np.average(rain[mask], weights=area[mask])) if mask.any() else None

    return {
        "precip_global_mm": float(np.average(rain, weights=area)),
        "precip_land_mm": mean(land),
        "precip_ocean_mm": mean(~land),
        "precip_polar_land_mm": mean(polar),
        "arid_land_fraction": float(np.average(rain[land] < ARID_MM_YR, weights=area[land])) if land.any() else None,
        "air_temperature_land_c": float(np.average(fields.air_temperature_c[land], weights=area[land])) if land.any() else None,
        "koppen": _koppen(fields, tilt_deg),
    }


def step_metrics(world, seconds, lake_components):
    from app import plates as plates_mod
    from app.elevation_lines import line_spacing_rad

    hydro = world.hydrology_cache
    areas = plates_mod.collect_all_accounting_areas_m2(hydro.plates_in_order, line_spacing_rad(world.node_density))
    ocean = np.asarray(hydro.is_ocean)
    elevation = np.asarray(hydro.elevation)
    land_area = float(areas[~ocean].sum())
    record = {
        "elapsed_years": world.elapsed_years, "runtime_s": seconds, "sea_level_m": world.sea_level_m,
        "land_area_fraction": land_area / float(areas.sum()),
        "mean_land_elevation_m": float(np.average(elevation[~ocean], weights=areas[~ocean])) if land_area else None,
        "lake_km3": float(np.dot(hydro.lake_depth, areas)) / M3_PER_KM3,
        "lake_ice_km3": float(np.dot(hydro.lake_ice_m, areas)) / M3_PER_KM3,
        "lake_count": len(lake_components(hydro)),
        "glacier_km3": float(np.dot(np.clip(np.asarray(hydro.glacier_depth), 0, None), areas)) / M3_PER_KM3,
    }
    erosion = world.erosion_cache
    if erosion is not None and erosion.budget:
        record["erosion_removed_km3"] = erosion.budget["removed_m3"] / M3_PER_KM3
        record["glacial_erosion_km3"] = erosion.budget["glacial_erosion_m3"] / M3_PER_KM3
    ice = getattr(getattr(hydro, "ice", None), "ledger", None)
    if ice is not None:
        record.update({f"ice_{name}_km3": getattr(ice, f"{name}_m3") / M3_PER_KM3
                       for name in ("accumulation", "surface_melt", "basal_melt", "calved", "closing")})
        record["ice_closure"] = float(ice.residual_m3) / max(float(ice.closing_m3), 1.0)
    land = hydro.land_water_ledger
    if land is not None:
        supply = land.rain_m3 + land.meltwater_m3
        record.update({f"land_water_{name}_km3": getattr(land, f"{name}_m3") / M3_PER_KM3 for name in (
            "rain", "meltwater", "dry_et", "river_evaporation", "lake_evaporation", "ocean_export")})
        record["land_water_residual"] = abs(land.residual_m3) / supply if supply > 0 else None
    if world.climate_cache is not None:
        record.update(climate_metrics(world.climate_cache, world.axial_tilt_deg))
    return record


def generate(args):
    sys.path.insert(0, str(ROOT / "backend"))
    from app import persistence, world as world_module

    started = time.perf_counter()
    world = world_module.generate_world(args.seed)
    data = persistence.save_world_bytes(world)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_bytes(data)
    print(json.dumps({"seed": args.seed, "out": args.out.name, "sha256": hashlib.sha256(data).hexdigest(),
                      "seconds": time.perf_counter() - started, "climate_density": world.climate_density,
                      "wind_model": world.wind_model, "plates": len(world.plates)}))


def run(args):
    pool = ThreadPoolExecutor(max_workers=EXPERIMENT_WORKERS)
    candidate = comparison = params = None
    if args.climate in ("candidate", "paired-fields"):
        sys.path.insert(0, str(args.backend.resolve()))
        from rfc0022_g3_worlds import _base_params

        params = _base_params()
        overrides = json.loads(args.params.read_text())
        if set(overrides) != set(params):
            raise SystemExit("the parameter file must set every candidate parameter")
        params.update(overrides)
        if args.climate == "candidate":
            candidate = install_candidate(params, pool)
        else:
            comparison = compare_production_fields(params, pool)
    load_started = time.perf_counter()
    world, result = load_replay(args, issue=1098)
    from lake_body_tracking import components  # noqa: E402  (needs app on sys.path)

    result.update(
        climate=args.climate, load_seconds=time.perf_counter() - load_started,
        parameters=params,
        params_sha256=hashlib.sha256(args.params.read_bytes()).hexdigest() if params is not None else None,
        world={"seed": world.seed, "elapsed_years": world.elapsed_years, "climate_density": world.climate_density,
               "wind_model": world.wind_model, "ice_age_period_years": world.ice_age_period_years,
               "plates": len(world.plates)},
        host={"platform": platform.platform(), "logical_cpus": os.cpu_count(), "load_before": os.getloadavg()},
        steps=[],
    )

    def snapshot():
        return {"elapsed_years": world.elapsed_years}

    def after_step(seconds):
        record = step_metrics(world, seconds, components)
        if candidate is not None:
            record["candidate"] = dict(candidate.last, calls=dict(candidate.calls))
        elif args.climate in ("production", "paired-fields"):
            history = world.climate_cache.moisture_history
            record["production"] = {
                "max_ledger": history.atmospheric_residual,
                "interface_residual": history.interface_residual,
                "lagged_recycling": history.lagged_rain_mm is not None,
            }
        if comparison is not None:
            record["same_state"] = dict(comparison)
        result["steps"].append(record)

    def close_window(steps):
        return {"completed_steps": len(result["steps"])}

    run_replay(world, args, result, snapshot, after_step, close_window)
    pool.shutdown()


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    gen = commands.add_parser("generate")
    gen.add_argument("--seed", type=int, required=True)
    gen.add_argument("--out", type=Path, required=True)
    replay = commands.add_parser("run")
    replay.add_argument("save", type=Path)
    replay.add_argument("--climate", choices=("legacy", "candidate", "production", "paired-fields"), required=True)
    replay.add_argument("--params", type=Path, default=ROOT / "analysis/issue1093/g3b-params.json")
    replay.add_argument("--backend", type=Path, default=ROOT / "backend")
    replay.add_argument("--myr", type=float, required=True)
    replay.add_argument("--step-years", type=float, required=True)
    replay.add_argument("--checkpoint-myr", type=float, default=10.0)
    replay.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    generate(args) if args.command == "generate" else run(args)


if __name__ == "__main__":
    main()
