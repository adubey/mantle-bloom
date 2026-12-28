#!/usr/bin/env python3
"""Group corrected RFC 0022 crest transects by land, rain, and elevation (#1093).

Usage: backend/.venv/bin/python bin/debug/rfc0022_g3_mountain_categories.py --out analysis/issue1093/mountain-categories.json
Reuse the registered 20 worlds and frozen single-layer parameters. This is a
diagnostic regrouping with the same single-layer solver and existing eligibility.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from experiment_threads import EXPERIMENT_WORKERS
import json
from pathlib import Path

import numpy as np

from rfc0022_g3_worlds import (
    SECONDS_PER_YEAR, TRANSECT_STEPS_KM, WorldExperiment, _wind_transects, world_module,
)

CATEGORY_NAMES = ("land_wet_windward", "land_dry_windward", "other")
ELEVATION_BANDS = ("above_2000_m", "at_or_below_2000_m")


def transect_rows(exp, pool):
    tilt = np.radians(exp.world.axial_tilt_deg)
    dates = (-tilt, tilt)
    if exp.params["vegetation"]:
        exp.set_lagged_recycling(exp.run(dates, pool, capture=True)[2])
    ridge_budget, _, ridge, winds, _ = exp.run(dates, pool, capture=True)
    cap_budget, _, cap, *_ = exp.run(dates, pool, capture=True, flat=True)
    seasons = [s for budget in (ridge_budget, cap_budget) for s in budget["seasonal"]]
    for season in seasons:
        limit = 1e-8 if season["tier"] == "S3" else 1e-10
        if max(season["ledger"], season["independent_ledger"]) >= limit:
            raise ValueError("rainfall diagnostic failed the water ledger")
        if min(season["min_vapor_kg_m2"], season["min_cloud_kg_m2"]) < 0:
            raise ValueError("rainfall diagnostic returned a negative water column")
    u, v = np.mean([s[:2] for s in winds], axis=0)
    east, north = exp.fine_basis
    tangent = u[:, None] * east + v[:, None] * north
    eligible, sample = _wind_transects(exp.fine, exp.terrain, exp.land, tangent, exp.anchors)
    up = np.stack([sample(-d)[eligible] for d in TRANSECT_STEPS_KM])
    down = np.stack([sample(d)[eligible] for d in TRANSECT_STEPS_KM])
    slope_pixels = np.concatenate((up, down))
    elevations = np.concatenate((slope_pixels, sample(0)[eligible][None]))
    on_land = exp.land[elevations]
    height = np.where(on_land, exp.terrain[elevations], 0).sum(axis=0) / on_land.sum(axis=0)
    windward, lee = (rain_mm_year(ridge, pixels) for pixels in (up, down))
    cap_windward, cap_lee = (rain_mm_year(cap, pixels) for pixels in (up, down))
    return np.column_stack((
        np.full(len(windward), exp.world.seed, dtype=float), exp.land[slope_pixels].all(axis=0),
        height, windward, lee, cap_windward, cap_lee,
    ))


def rain_mm_year(rain, pixels):
    return np.mean(rain[pixels], axis=0) * SECONDS_PER_YEAR


def summary(rows):
    seeds, _, elevation, windward, lee, cap_windward, cap_lee = rows.T
    contrast = windward - lee
    if not len(contrast):
        return {"transects": 0, "worlds": 0}
    return {
        "transects": len(contrast), "worlds": len(np.unique(seeds)),
        "elevation_median_m": float(np.median(elevation)),
        "windward_median_mm_yr": float(np.median(windward)),
        "lee_median_mm_yr": float(np.median(lee)),
        "contrast_median_mm_yr": float(np.median(contrast)),
        "windward_wetter_fraction": float(np.mean(contrast > 0)),
        "terrain_added_contrast_median_mm_yr": float(np.median(contrast - (cap_windward - cap_lee))),
    }


def categories(rows, wet_mm):
    land = rows[:, 1].astype(bool)
    wet = rows[:, 3] >= wet_mm
    high = rows[:, 2] > 2000
    category = (land & wet, land & ~wet, ~land)
    groups = {
        name: {band: summary(rows[member & heights])
               for band, heights in zip(ELEVATION_BANDS, (high, ~high), strict=True)}
        for name, member in zip(CATEGORY_NAMES, category, strict=True)
    }
    if sum(s["transects"] for bands in groups.values() for s in bands.values()) != len(rows):
        raise ValueError("categories did not partition the eligible transects")
    return groups


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--wet-mm", type=float, default=1000.0)
    args = parser.parse_args()
    evidence = Path(__file__).resolve().parents[2] / "analysis/issue1093"
    manifest = json.loads((evidence / "eval20-manifest.json").read_text())
    params = json.loads((evidence / "eval20-single-layer-params.json").read_text())
    collected = {1: [], 4: []}
    with ThreadPoolExecutor(max_workers=EXPERIMENT_WORKERS) as pool:
        for position, seed in enumerate(manifest["seeds"], start=1):
            world = world_module.generate_world(seed, node_density=1.0, climate_density=1.0, fluid_density=0.5)
            for density in collected:
                exp = WorldExperiment(world, density, params=params)
                collected[density].append(transect_rows(exp, pool))
            print(f"{position}/{len(manifest['seeds'])} worlds", flush=True)
    by_density = {
        d: {"pooled": categories(np.concatenate(items), args.wet_mm),
            "worlds": {seed: categories(rows, args.wet_mm)
                       for seed, rows in zip(manifest["seeds"], items, strict=True)}}
        for d, items in collected.items()
    }
    output = {"wet_threshold_mm_yr": args.wet_mm, "elevation_threshold_m": 2000.0,
              "seeds": manifest["seeds"], "parameters": params, "by_density": by_density}
    args.out.write_text(json.dumps(output, indent=2, allow_nan=False) + "\n")


if __name__ == "__main__":
    main()
