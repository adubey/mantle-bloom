#!/usr/bin/env python3
"""Issue #1107: measure LFPM rainfall after scaling the evaporation transfer coefficient.

This is a one-snapshot sensitivity probe. It changes only MoistureParams.ce, leaving
terrain, winds, SST, condensation, fallout, transport and saved-world state fixed.

Example:
    backend/.venv/bin/python bin/debug/issue1107_evaporation_sensitivity.py \
        "$HOME/Documents/Mantle-Bloom Saves/earth-etopo2022.bloom" \
        --factor 2.7 --out "$HOME/mantle-bloom-captures/issue-1107/earth-ce-2p7.json"
"""

from __future__ import annotations

import argparse
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import numpy as np


ROOT = Path(__file__).resolve().parents[2]


def _weighted_mean(values: np.ndarray, weights: np.ndarray) -> float:
    return float(np.sum(values * weights) / np.sum(weights))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("save", type=Path)
    parser.add_argument("--backend", type=Path, default=ROOT / "backend")
    parser.add_argument("--factor", type=float, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if not np.isfinite(args.factor) or args.factor <= 0:
        parser.error("--factor must be finite and positive")

    backend = args.backend.resolve()
    sys.path.insert(0, str(backend))
    from app import persistence
    from app.hydroclimate import climate, climate_moisture

    data = args.save.read_bytes()
    world = persistence.load_world_bytes(data)
    original_solve = climate_moisture.compute_seasonal_moisture
    base_params = climate_moisture.DEFAULT_MOISTURE_PARAMS
    adjusted_params = replace(base_params, ce=base_params.ce * args.factor)

    def solve_with_scaled_evaporation(winds, wind_geometry, surface, *, params=base_params):
        return original_solve(
            winds, wind_geometry, surface,
            params=replace(params, ce=params.ce * args.factor),
        )

    # Patch only this process's solve entry point so the existing climate path and
    # downstream rainfall remaps remain identical to the saved-baseline diagnostic.
    climate_moisture.compute_seasonal_moisture = solve_with_scaled_evaporation
    solved = []
    fields = climate.compute_climate(
        world, *climate.grid_dimensions(world.climate_density),
        on_moisture_solved=lambda surface, result: solved.append((surface, result)),
    )
    if len(solved) != 1:
        raise RuntimeError(f"expected one moisture observation, got {len(solved)}")

    height, width = fields.precipitation_mm.shape
    weights = np.repeat(np.cos(np.radians(fields.lat_deg))[:, None], width, axis=1)
    land = ~fields.is_ocean
    ocean = fields.is_ocean
    precip = fields.precipitation_mm
    land_total = float(np.sum(precip[land] * weights[land]))
    global_total = float(np.sum(precip * weights))
    surface, result = solved[0]
    seasons = []
    for wind, solution in zip(surface.wind.seasons, result.seasons, strict=True):
        water = solution.water
        evaporation = water.evaporation_kg_m2_s
        effective_rain = water.effective_precipitation_kg_m2_s
        ocean_mask = surface.coarse_ocean
        seasons.append({
            "declination_rad": float(wind.declination_rad),
            "ocean_evaporation_share_pct": 100.0 * float(evaporation[ocean_mask].sum()) / float(evaporation.sum()),
            "ocean_rain_share_pct": 100.0 * float(effective_rain[ocean_mask].sum()) / float(effective_rain.sum()),
            "evaporation_mean_kg_m2_s": float(evaporation.mean()),
            "effective_rain_mean_kg_m2_s": float(effective_rain.mean()),
            "ledger_residual": float(water.relative_ledger_residual),
        })

    commit = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, check=True, capture_output=True, text=True,
    ).stdout.strip()
    output = {
        "issue": 1107,
        "commit": commit,
        "save_sha256": hashlib.sha256(data).hexdigest(),
        "seed": int(world.seed),
        "elapsed_years": float(world.elapsed_years),
        "factor": float(args.factor),
        "ce_base": float(base_params.ce),
        "ce_test": float(adjusted_params.ce),
        "land_fraction_pct": 100.0 * float(np.sum(weights[land])) / float(np.sum(weights)),
        "precip_global_mm_yr": _weighted_mean(precip, weights),
        "precip_land_mm_yr": _weighted_mean(precip[land], weights[land]),
        "precip_ocean_mm_yr": _weighted_mean(precip[ocean], weights[ocean]),
        "ocean_land_precip_ratio": _weighted_mean(precip[ocean], weights[ocean]) / _weighted_mean(precip[land], weights[land]),
        "land_precip_share_pct": 100.0 * land_total / global_total,
        "atmospheric_residual": float(max(abs(s.water.relative_ledger_residual) for s in result.seasons)),
        "parent_transfer_residual": float(result.max_parent_transfer_residual),
        "interface_residual": float(result.interface_residual),
        "seasons": seasons,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(output, indent=2) + "\n")
    print(json.dumps(output, indent=2))
    print(f"wrote {args.out}")


if __name__ == "__main__":
    main()
