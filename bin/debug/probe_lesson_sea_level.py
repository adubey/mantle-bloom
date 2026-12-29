"""Compare climate inputs on fixed terrain for #1227. One fresh process per scenario.

    backend/.venv/bin/python bin/debug/probe_lesson_sea_level.py earth-etopo2022.bloom \
        --ppm 800 --years 250 > warm.json

Use --offset -6 instead for the signed ice-age input experiment. No world is saved.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import resource
import sys
import time
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

from app import geometry, persistence, planet, plates
from app.hydroclimate import climate, eustasy, ice_sheet, reservoir_run

OCEAN_AREA_M2 = 3.6e14  # Fixed scale for reporting closure error only.


def snapshot(world, areas, regions, budget):
    level = float(world.sea_level_m)
    water = eustasy.ice_water_column_m(world) * areas
    other = eustasy.other_trapped_water_volume_m3(world, areas)
    ocean = eustasy.water_volume_for_sea_level(world, level)
    error = (water.sum() + other + ocean - budget) / OCEAN_AREA_M2
    if world.ocean_water_volume_m3 != budget or not abs(error) <= 0.01:
        raise ValueError(f"Water inventory failed at {level} m: {error} m equivalent")
    return {
        "level_m": round(level, 5),
        "ice_we_km3": round(float(water.sum()) / 1e9, 2),
        "other_km3": round(other / 1e9, 2),
        "ocean_km3": round(ocean / 1e9, 2),
        "error_m": float(error),
        **{key: round(float(water[mask].sum()) / 1e9, 2) for key, mask in regions.items()},
    }


def advance(world, cloud, fields, years):
    hydro = reservoir_run._solve_hydrology(world, cloud, fields, years)
    reservoir_run.commit_hydrology_state(world, cloud[1], hydro)
    world.hydrology_cache = hydro
    eustasy.update_sea_level(world, partial_fill=True)
    ledger = hydro.ice.ledger
    residual = abs(ledger.residual_m3) / max(ledger.opening_m3 + ledger.accumulation_m3, 1.0)
    march = ice_sheet.MARCH_LOG[-1]
    if not residual <= 1e-6 or march["marched_years"] != years:
        raise ValueError(f"Check glacier budget and march: {residual}, {march}")
    return {
        "ice_error_fraction": float(residual),
        "guard_nodes": int(ledger.capped_nodes),
        "substeps": march["substeps"],
        "unresolved_drainage_km3": round(float(hydro.glacier_drainage.unresolved_m3) / 1e9, 3),
        **{key + "_ice_km3": round(float(getattr(ledger, key + "_m3")) / 1e9, 2)
           for key in ("accumulation", "surface_melt", "basal_melt", "calved", "overflow", "capped")},
    }


def run(args):
    start = time.perf_counter()
    data = args.save.read_bytes()
    world = persistence.load_world_bytes(data)
    world.simulate_glacier_march = True
    world.glacier_step_years = args.years
    world.ice_age_period_years = 0.0
    if args.ppm is not None:
        world.atmosphere_mode = "composition"
        world.co2_ppm = args.ppm
        world.background_pressure_bar = planet.EARTH_BACKGROUND_PRESSURE_BAR
    cloud = plates.gather_node_positions(world.plates)
    lat, lon = np.degrees(geometry.xyz_to_latlon(cloud[0]))
    regions = {
        "greenland_box_we_km3": (lat >= 59) & (lat <= 84) & (lon >= -74) & (lon <= -11),
        "antarctic_we_km3": lat < -60,
    }
    _, areas = eustasy.hypsometry(world)
    budget = world.ocean_water_volume_m3
    # A legacy save's stored level need not close under today's connected ocean (#1227).
    stored_level = float(world.sea_level_m)
    eustasy.update_sea_level(world, partial_fill=True)
    opening = snapshot(world, areas, regions, budget)
    print(world.seed, world.node_density, world.climate_density, opening, file=sys.stderr, flush=True)
    # #1227 tests a signed shift at the existing land and ocean input, before transport.
    with patch.object(climate, "ice_age_cooling_c", return_value=-(args.offset or 0.0)):
        fields = climate.compute_climate(
            world, *climate.grid_dimensions(world.climate_density), node_cloud=cloud, moisture_warm_start=False,
        )
    mean = np.average(fields.air_temperature_c.mean(axis=1), weights=np.cos(np.radians(fields.lat_deg)))
    rows = []
    for year in range(args.years, 1001, args.years):
        step = advance(world, cloud, fields, args.years)
        row = snapshot(world, areas, regions, budget)
        rows.append({"year": year, **step, **row})
        print(year, row["level_m"], file=sys.stderr, flush=True)
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return {
        "sha256": hashlib.sha256(data).hexdigest(), "seed": world.seed,
        "node_density": world.node_density, "climate_density": world.climate_density,
        "offset_c": args.offset, "ppm": args.ppm, "interval_years": args.years,
        "mean_air_c": round(float(mean), 5), "tau": planet.effective_atmosphere(world).greenhouse_optical_depth,
        "stored_level_m": stored_level, "opening": opening, "steps": rows, "seconds": round(time.perf_counter() - start, 2),
        "peak_mib": round(rss / (1024**2 if sys.platform == "darwin" else 1024)),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("save", type=Path)
    parser.add_argument("--years", type=int, choices=(100, 250), default=250)
    choice = parser.add_mutually_exclusive_group(required=True)
    choice.add_argument("--ppm", type=float)
    choice.add_argument("--offset", type=float)
    print(json.dumps(run(parser.parse_args()), allow_nan=False))
