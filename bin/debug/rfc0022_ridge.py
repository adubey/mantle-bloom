#!/usr/bin/env python3
"""Probe the provisional Rust LFPM with synthetic ridges and polar land (#1088).

Usage: backend/.venv/bin/python bin/debug/rfc0022_ridge.py --out analysis/issue1088/ridge.json
A zonal circulation crosses a coastal mountain with a plateau. The 2D case has
a finite meridional width. No world seed, replay or held-out data is used.
"""
import argparse
import json
from pathlib import Path
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
from app.healpix_faces import build_transport_faces, prepare_face_wind  # noqa: E402
from app.healpix_grid import PLANET_RADIUS_M, build  # noqa: E402
from app.hydroclimate.lfpm import solve_lfpm  # noqa: E402

SECONDS_PER_YEAR = 365.25 * 86400


def ridge_run(grid, faces, wind, longitude_only):
    lon = np.degrees(grid.lon_rad + np.pi) % 360 - 180
    lat = np.degrees(grid.lat_rad)
    land = (lon > -18) & (lon < 36) & (abs(lat) < 55)
    shoulder = np.maximum(0.0, np.minimum(1.0, (lon + 12) / 8))
    trailing = np.maximum(0.0, np.minimum(1.0, (12 - lon) / 8))
    crosswind = 1.0 if longitude_only else np.clip((14 - abs(lat)) / 4, 0, 1)
    elevation = 3500 * shoulder * trailing * crosswind * land
    beta = np.maximum(1.0, 30 * np.exp(-elevation / 2200))
    solved = solve_lfpm(faces, wind, 2.5e5, beta, 1500, 1500,
                        evap_rate_s=np.where(land, 0.0, 6e-6), saturation_kg_m2=40)
    rain = solved.water.precipitation_kg_m2_s * SECONDS_PER_YEAR
    mid = abs(lat) < 5
    bands = {"coast": (-18, -12), "windward_slope": (-12, -4), "plateau_upstream": (-4, 0),
             "plateau_downstream": (0, 4), "lee_slope": (4, 12), "interior_lee": (12, 30)}
    by_band = {name: float(rain[mid & (lon >= lo) & (lon < hi)].mean())
               for name, (lo, hi) in bands.items()}
    # Coast-to-inland drying also exists with no ridge, so compare against the
    # identical flat control before attributing a lee deficit to the mountain.
    flat = solve_lfpm(faces, wind, 2.5e5, 30, 1500, 1500,
                      evap_rate_s=np.where(land, 0.0, 6e-6), saturation_kg_m2=40)
    flat_rain = flat.water.precipitation_kg_m2_s * SECONDS_PER_YEAR
    band_ratio = {name: float(rain[mask].mean() / flat_rain[mask].mean())
                  for name, (lo, hi) in bands.items()
                  if (mask := mid & (lon >= lo) & (lon < hi)).any()}
    width_m = PLANET_RADIUS_M * np.deg2rad(20)
    wake_windows = [(12, 16), (16, 20), (20, 24), (24, 28), (28, 32)]
    wake_deficit = []
    for lo, hi in wake_windows:
        mask = mid & (lon >= lo) & (lon < hi)
        wake_deficit.append([float(0.5 * (lo + hi)), float(1 - rain[mask].mean() / flat_rain[mask].mean())])
    return {"mean_rain_mm_yr": float(rain.mean()), "land_rain_share": float(rain[land].sum() / rain.sum()),
            "rain_by_band_mm_yr": by_band, "ratio_to_flat_by_band": band_ratio,
            "wake_deficit_by_longitude_deg": wake_deficit,
            "analytic_wake_healing_m": width_m**2 / (np.pi**2 * 15e3) if not longitude_only else None,
            "ledger": solved.water.relative_ledger_residual, "tier": solved.solver_tier}


def cold_run(grid, faces, wind):
    latitude = np.degrees(grid.lat_rad)
    x, _, z = grid.world_xyz.T
    land = (abs(latitude) > 60) & (x > -0.35)
    # A meridional tangent circulation adds moisture import to the dry polar land.
    temp_c = 28 - 60 * abs(z)**3
    e_sat = 610.94 * np.exp(17.625 * temp_c / (temp_c + 243.04))
    saturation = 2400 * 0.622 * e_sat / (101325 - 0.378 * e_sat)
    evap = np.where(land, 0.0, 6e-6)
    altitude = np.where(land, 1500.0, 0.0)
    base_beta = 30 * np.exp(-altitude / 2200)
    results = {}
    for name, beta in (("elevation", base_beta),
                       ("temperature", np.maximum(1.0, base_beta * np.exp(-0.03 * np.maximum(-temp_c, 0))))):
        solved = solve_lfpm(faces, wind, 2.5e5, beta, 1500, 1500,
                            evap_rate_s=evap, saturation_kg_m2=saturation)
        rain = solved.water.precipitation_kg_m2_s * SECONDS_PER_YEAR
        results[name] = {"cold_land_mm_yr": float(rain[land].mean()),
                         "mean_rain_mm_yr": float(rain.mean()), "land_rain_share": float(rain[land].sum() / rain.sum()),
                         "ledger": solved.water.relative_ledger_residual, "tier": solved.solver_tier}
    return results


def diagnostics(nside):
    grid = build(nside)
    faces = build_transport_faces(nside)
    xyz = grid.world_xyz
    projection = prepare_face_wind(faces, xyz, grid.east, grid.north)
    zonal = np.cross([0, 0, 10], xyz)
    tilted = np.cross([0, 8, 6], xyz)

    def project(velocity):
        return projection.apply(np.sum(grid.east * velocity, axis=1), np.sum(grid.north * velocity, axis=1))

    wind = project(zonal)
    return {"zonal_ridge": ridge_run(grid, faces, wind, True),
            "finite_ridge": ridge_run(grid, faces, wind, False),
            "cold_land": cold_run(grid, faces, project(tilted))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    result = {nside: diagnostics(nside) for nside in (32, 128)}
    args.out.write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
