#!/usr/bin/env python3
"""Calibration evidence for the tidal-mixing law (#1288, RFC 0025 follow-up).

Two parts, both read-only with respect to the model:

1. Closed-form response of one controlled column: a mixed layer relaxing to its equilibrium SST
   (120 d) while exchanging with the prescribed deep source at rate kappa/h^2. The exchange
   source is min(deep, equilibrium) so cold seas are never heated.
2. Production geometry: the ocean mesh the climate solve really builds (captured with a spy on
   `ocean.build_ocean_mesh`) gives the eligible wet-area fraction and the area-weighted
   predicted cooling, and their sensitivity to the shelf threshold and mixed-layer thickness.

Run: python bin/debug/tidal_calibration_probe.py --seeds 11 23 47 --out report.json
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from planet_gate_lib import commit, write_report  # noqa: E402
from app import planet  # noqa: E402
from app.hydroclimate import climate, ocean  # noqa: E402
from app.hydroclimate.climate_grid import grid_dimensions  # noqa: E402
from planet_parameters_probe import _make_world  # noqa: E402

DAY_S = 86_400.0
RELAX_S = ocean.CLIMATE_OCEAN_PARAMS.sst_relax_timescale_s
CONTRAST_K = 9.0   # the prescribed surface-to-deep contrast at the equator (deep = eq - 9 cos^2)


def column_cooling_k(kappa_m2_s: float, thickness_m: float, days: float, contrast_k: float = CONTRAST_K) -> float:
    """SST change (negative = cooling) of a column started at equilibrium, no transport."""
    lam = kappa_m2_s / thickness_m**2
    rate = 1.0 / RELAX_S + lam
    steady = -contrast_k * lam / rate
    return float(steady * (1.0 - np.exp(-rate * days * DAY_S)))


def _tidal_kappa(multiplier: float, tidal_index: float) -> float:
    return multiplier * planet.TIDAL_MIXING_REFERENCE_DIFFUSIVITY_M2_S * planet.tidal_mixing_factor(tidal_index)


def analytic_sweeps() -> dict:
    h = ocean.CLIMATE_OCEAN_PARAMS.mixed_layer_depth_m
    scale = {
        f"{m}x": {
            f"T={t:g}": {f"{d:g}d": column_cooling_k(_tidal_kappa(m, t), h, d) for d in (180, 360, 720)}
            for t in (1, 2, 8, 32, 256)
        }
        for m in (0.5, 1.0, 2.0)
    }
    # Holding kappa fixed while the layer thins/thickens changes the rate as h^-2.
    thickness = {
        f"h={thk:g}m": column_cooling_k(_tidal_kappa(1.0, 256.0), thk, 180) for thk in (30.0, 60.0, 120.0)
    }
    steady = {
        f"T={t:g}": column_cooling_k(_tidal_kappa(1.0, t), h, 1e9) for t in (2, 8, 32, 256)
    }
    return {"cooling_k_by_scale_index_duration": scale, "cooling_k_by_thickness_T256_180d": thickness,
            "steady_cooling_k": steady}


def production_geometry(seed: int, climate_density: float) -> dict:
    meshes = []
    original = ocean.build_ocean_mesh

    def spy(*args, **kwargs):
        mesh = original(*args, **kwargs)
        meshes.append(mesh)
        return mesh

    world = _make_world(seed, climate_density)
    ocean.build_ocean_mesh = spy
    try:
        climate.compute_climate(world, *grid_dimensions(climate_density), skip_moisture=True)
    finally:
        ocean.build_ocean_mesh = original
    if not meshes:
        return {"seed": seed, "error": "no ocean mesh was built"}
    mesh = meshes[-1]
    area, depth, lat = mesh.area_m2, mesh.depth_m, mesh.lat_rad
    h = ocean.CLIMATE_OCEAN_PARAMS.mixed_layer_depth_m
    total = float(area.sum())
    contrast = CONTRAST_K * np.cos(lat) ** 2
    kappa = _tidal_kappa(1.0, 256.0)
    lam = kappa / h**2
    rate = 1.0 / RELAX_S + lam

    def response(threshold_m: float, days: float) -> float:
        eligible = depth >= threshold_m
        steady = -contrast * lam / rate
        cooling = steady * (1.0 - np.exp(-rate * days * DAY_S))
        return float((area * eligible * cooling).sum() / total)   # mean over ALL wet area

    out = {
        "seed": seed,
        "nside": int(mesh.nside),
        "n_wet": int(mesh.n_wet),
        "wet_area_m2": total,
        "eligible_area_fraction_2h": float(area[depth >= 2 * h].sum() / total),
        "area_fraction_between_90_and_150m": float(area[(depth >= 90.0) & (depth < 150.0)].sum() / total),
        "wet_mean_cooling_k_T256_180d": {f"threshold={t:g}m": response(t, 180) for t in (90.0, 120.0, 150.0)},
        "wet_mean_cooling_k_T256_by_duration_threshold120": {f"{d:g}d": response(120.0, d) for d in (180, 360, 720)},
    }
    bands = [(0, 15), (15, 30), (30, 45), (45, 60), (60, 90)]
    deg = np.degrees(np.abs(lat))
    out["eligible_fraction_by_abs_latitude"] = {
        f"{lo}-{hi}": (float(area[(deg >= lo) & (deg < hi) & (depth >= 2 * h)].sum()
                              / max(area[(deg >= lo) & (deg < hi)].sum(), 1.0)))
        for lo, hi in bands
    }
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--seeds", type=int, nargs="+", default=[11, 23, 47])
    parser.add_argument("--climate-density", type=float, default=0.5)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()
    report = {
        "issue": 1288,
        "script": "bin/debug/tidal_calibration_probe.py",
        "commit": commit(),
        "analytic": analytic_sweeps(),
        "production_geometry": [production_geometry(seed, args.climate_density) for seed in args.seeds],
    }
    text = json.dumps(report, indent=2, sort_keys=True)
    if args.out is not None:
        write_report(args.out, report)
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
