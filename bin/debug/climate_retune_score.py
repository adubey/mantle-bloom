#!/usr/bin/env python3
"""Score an Earth save's climate against Earth rainfall regions and Beck Köppen classes.

Usage:
    backend/.venv/bin/python bin/debug/climate_retune_score.py \
        --save "$HOME/Documents/Mantle-Bloom Saves/earth-etopo2022.bloom" \
        --koppen "$HOME/mantle-bloom-captures/issue1191/koppen_geiger_0p1.tif" \
        --observed "$HOME/mantle-bloom-captures/issue1191/beck_annual.npz" \
        [--candidate input.json] --out result.json [--rain-array rain.npz]

`--candidate` JSON accepts `params` (MoistureParams fields), `layers`
(MoistureLayerStructure fields), `closure`, `climate` constants and optional `ocean`.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import time

from climate_retune_common import (
    add_score_args,
    apply_moisture_overrides,
    koppen_metrics,
    load_candidate,
    rain_metrics,
)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    add_score_args(ap)
    ap.add_argument("--candidate", type=Path, default=None)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--rain-array", type=Path, default=None)
    args = ap.parse_args()

    candidate = load_candidate(args.candidate)
    apply_moisture_overrides(candidate)
    from app import persistence
    from app.hydroclimate import climate

    world = persistence.load_world_bytes(args.save.read_bytes())
    solved = []
    t0 = time.perf_counter()
    fields = climate.compute_climate(
        world, *climate.grid_dimensions(world.climate_density),
        on_moisture_solved=lambda surface, result: solved.append((surface, result)),
    )
    elapsed = time.perf_counter() - t0
    surface, _ = solved[0]
    rain = rain_metrics(fields, surface)
    koppen = koppen_metrics(fields, world, args.koppen, args.observed)
    refs = {"ocean": 1168.0, "near_coast_land": 898.0, "deep_inland": 464.0}
    rain_error = sum(abs(refs[k] - rain[k]) / refs[k] for k in refs) / 3.0
    out = {
        "label": candidate.get("label", "candidate"),
        "params": candidate.get("params", {}),
        "layers": candidate.get("layers", {}),
        "wind_speed_multiplier": candidate.get("wind_speed_multiplier", 1.0),
        "ocean": candidate.get("ocean", {}),
        "climate": candidate.get("climate", {}),
        "closure": candidate.get("closure", {}),
        "rainfall_mm_yr": rain,
        "rain_error_equal_weight_ocean_coast_inland": rain_error,
        "koppen_agreement": koppen,
        "snapshot_seconds": elapsed,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(out, indent=2) + "\n")
    if args.rain_array is not None:
        import numpy as np

        args.rain_array.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(args.rain_array, rain=fields.precipitation_mm)
    print(json.dumps({
        "rain_error": rain_error,
        "near": koppen["modelled_t_modelled_p"]["near"],
        "major": koppen["modelled_t_modelled_p"]["major"],
        "exact": koppen["modelled_t_modelled_p"]["exact"],
        "rain": rain,
        "seconds": elapsed,
    }, indent=1))


if __name__ == "__main__":
    main()
