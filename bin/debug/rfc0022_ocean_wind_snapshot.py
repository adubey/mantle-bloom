#!/usr/bin/env python3
"""Record a production climate snapshot for the RFC 0022 ocean-wind comparison.

Run once in each worktree from the same generated save, with its own backend on
PYTHONPATH. The destination directory receives the JSON summary, interface wind
arrays and renderable exact snapshot. See analysis/issue1119/README.md.

    PYTHONPATH=backend backend/.venv/bin/python bin/debug/rfc0022_ocean_wind_snapshot.py \
        <input-save> <output-directory>
"""

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np

from app import persistence
from app.hydroclimate import climate
from app.hydroclimate.climate_moisture import SECONDS_PER_YEAR
from rfc0022_climate_metrics import distance_to_mask


def snapshot(world):
    solved = []
    shape = climate.grid_dimensions(world.climate_density)
    fields = climate.compute_climate(
        world, *shape, on_moisture_solved=lambda surface, result: solved.append((surface, result)),
    )
    surface, result = solved[0]
    area = surface.geometry.target_area_fractions.reshape(shape)
    ocean = fields.is_ocean
    coast = ~ocean & (distance_to_mask(fields.world_xyz, ocean) < 500.0)
    interior = ~ocean & (distance_to_mask(fields.world_xyz, ocean) > 1500.0)
    regions = {"global": np.ones_like(ocean), "ocean": ocean, "land": ~ocean, "coastal_land": coast,
               "deep_interior": interior, "polar_land": ~ocean & (abs(fields.lat_deg[:, None]) >= 60.0)}
    rain = fields.precipitation_mm
    rain_means = {
        region: float(np.average(rain[mask], weights=area[mask])) if mask.any() else None
        for region, mask in regions.items()
    }
    native_land = ~surface.coarse_ocean
    # Steady-state net import equals effective rain minus local evaporation.
    # Effective rain already excludes the water immediately recycled into vapor.
    imports = [
        (season.water.effective_precipitation_kg_m2_s - season.water.evaporation_kg_m2_s)[native_land].mean()
        for season in result.seasons
    ]
    summary = {
        "seed": world.seed,
        "elapsed_myr": world.elapsed_years / 1e6,
        "climate_density": world.climate_density,
        "sea_level_m": world.sea_level_m,
        "land_area_fraction": float(area[~ocean].sum()),
        "rain_mm_yr": rain_means,
        "land_water_import_mm_yr": float(np.mean(imports) * SECONDS_PER_YEAR),
        "mean_ocean_wind_speed_m_s": float(np.average(
            np.hypot(fields.wind_u[ocean], fields.wind_v[ocean]), weights=area[ocean],
        )),
        "max_atmospheric_residual": max(season.water.relative_ledger_residual for season in result.seasons),
        "parent_residual": result.max_parent_transfer_residual,
        "interface_residual": result.interface_residual,
    }
    return fields, coast, summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("save", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()

    data = args.save.read_bytes()
    world = persistence.load_world_bytes(data)
    world.climate_cache = None
    fields, coast, summary = snapshot(world)
    summary["input_sha256"] = hashlib.sha256(data).hexdigest()
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "snapshot.json").write_text(json.dumps(summary, indent=2, allow_nan=False) + "\n")
    np.savez_compressed(
        args.out / "fields.npz", u=fields.wind_u, v=fields.wind_v, rain=fields.precipitation_mm,
        ocean=fields.is_ocean, coastal_land=coast,
    )
    world.climate_cache = fields
    (args.out / "snapshot.bloom").write_bytes(persistence.save_exact_bytes(world))


if __name__ == "__main__":
    main()
