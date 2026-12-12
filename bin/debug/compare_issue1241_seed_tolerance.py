#!/usr/bin/env python3
"""Compare strict and inexact Newton LFPM on one unstepped world for issue #1241.

Run from a backend with the temporary ``MANTLE_BLOOM_STRICT_NEWTON`` comparison switch:

    PYTHONPATH=backend backend/.venv/bin/python \
        bin/debug/compare_issue1241_seed_tolerance.py <save> --out <capture.json>

The script compares strict and inexact Newton using the same fast seed and loaded world.
It compares final rainfall regions and native-grid Koppen classes after closure.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

import numpy as np

from app import persistence
from app.hydroclimate import climate
from measure_climate_fields import _compute_snapshot


def _run(world, strict_newton: bool) -> tuple[dict, np.ndarray, np.ndarray, np.ndarray]:
    if strict_newton:
        os.environ["MANTLE_BLOOM_STRICT_NEWTON"] = "1"
    else:
        os.environ.pop("MANTLE_BLOOM_STRICT_NEWTON", None)
    fields, diagnostics = _compute_snapshot(climate, world)
    if diagnostics is None:
        raise RuntimeError("backend did not return LFPM diagnostics")
    weights = np.repeat(np.cos(np.radians(fields.lat_deg))[:, None], len(fields.lon_deg), axis=1)
    return diagnostics, fields.biome_ids.copy(), fields.is_ocean.copy(), weights


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("save", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    world = persistence.load_world_bytes(args.save.read_bytes())
    candidate, candidate_biome, ocean, weights = _run(world, False)
    control, control_biome, control_ocean, control_weights = _run(world, True)
    if not np.array_equal(ocean, control_ocean):
        raise RuntimeError("ocean mask changed between same-world comparisons")
    if not np.array_equal(weights, control_weights):
        raise RuntimeError("climate grid changed between same-world comparisons")
    land = ~ocean
    changed = land & (control_biome != candidate_biome)
    result = {
        "save_sha256": __import__("hashlib").sha256(args.save.read_bytes()).hexdigest(),
        "seed_tolerance": "1e-8 in both arms",
        "control_newton": "strict 1e-11 linear target",
        "candidate_newton": "1e-3 * sqrt(scaled nonlinear residual), clamped to [1e-11, 1e-3]",
        "control_regions": control["g3b_regions"],
        "candidate_regions": candidate["g3b_regions"],
        "native_grid_koppen": {
            "land_cells": int(land.sum()),
            "changed_land_cells": int(changed.sum()),
            "changed_land_area_fraction": float(weights[changed].sum() / weights[land].sum()),
            "control_land_biome_ids": np.unique(control_biome[land], return_counts=True),
            "candidate_land_biome_ids": np.unique(candidate_biome[land], return_counts=True),
        },
        "seasons": {
            "control": control["seasons"],
            "candidate": candidate["seasons"],
        },
    }
    counts = result["native_grid_koppen"]
    counts["control_land_biome_ids"] = {
        str(k): int(v) for k, v in zip(*counts["control_land_biome_ids"], strict=True)
    }
    counts["candidate_land_biome_ids"] = {
        str(k): int(v) for k, v in zip(*counts["candidate_land_biome_ids"], strict=True)
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps({
        "out": str(args.out),
        "changed_land_area_fraction": counts["changed_land_area_fraction"],
        "control_seasons": control["seasons"],
        "candidate_seasons": candidate["seasons"],
    }, indent=2))


if __name__ == "__main__":
    main()
