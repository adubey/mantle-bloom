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
from app.hydroclimate.lfpm import solve_lfpm, solve_lfpm_rates  # noqa: E402

from rfc0022_dual_transport import prepare as prepare_dual  # noqa: E402
from rfc0022_runtime import SOLSTICES, parent_transfer_residual, prolong, saturation_column, water_budget  # noqa: E402

SECONDS_PER_YEAR = 365.25 * 86400


def solve_fixture(solve, declinations, prepare):
    rain, budgets = zip(*(solve(*prepare(dec)) for dec in declinations), strict=True)
    worst = max(budgets, key=lambda budget: budget["ledger"])
    summary = {"ledger": worst["ledger"], "tier": worst["tier"]}
    if len(declinations) > 1:
        summary["solstices"] = [
            {"declination_rad": dec, **budget} for dec, budget in zip(declinations, budgets, strict=True)
        ]
    return np.mean(rain, axis=0) * SECONDS_PER_YEAR, summary


def ridge_geometry(grid, longitude_only, narrow):
    lon = np.degrees(grid.lon_rad + np.pi) % 360 - 180
    lat = np.degrees(grid.lat_rad)
    land = (lon > -18) & (lon < 36) & (abs(lat) < 55)
    shoulder = np.maximum(0.0, np.minimum(1.0, (lon + 12) / 8))
    trailing = np.maximum(0.0, np.minimum(1.0, (12 - lon) / 8))
    taper, half_width = (1, 3) if narrow else (4, 14)
    crosswind = 1.0 if longitude_only else np.clip((half_width - abs(lat)) / taper, 0, 1)
    elevation = 3500 * shoulder * trailing * crosswind * land
    return lon, lat, land, elevation, taper, half_width


def ridge_run(grid, solve, longitude_only, narrow, declinations, *, scorecard=None):
    lon, lat, land, elevation, taper, half_width = ridge_geometry(grid, longitude_only, narrow)
    beta = np.maximum(1.0, 30 * np.exp(-elevation / 2200))
    evap = np.where(land, 0.0, 6e-6)
    def saturation(dec):
        # Preserve the historical constant background for the single-season run.
        if len(declinations) == 1:
            return 40
        return saturation_column(26 - 25 * np.sin(grid.lat_rad)**2 + 8 * np.sin(dec) * np.sin(grid.lat_rad))

    rain, solved = solve_fixture(solve, declinations, lambda dec: (beta, evap, saturation(dec)))
    mid = abs(lat) < (1.5 if narrow else 5)
    bands = {"coast": (-18, -12), "windward_slope": (-12, -4), "plateau_upstream": (-4, 0),
             "plateau_downstream": (0, 4), "lee_slope": (4, 12), "interior_lee": (12, 30)}
    by_band = {name: float(rain[mid & (lon >= lo) & (lon < hi)].mean())
               for name, (lo, hi) in bands.items()}
    # Coast-to-inland drying also exists with no ridge, so compare against the
    # identical flat control before attributing a lee deficit to the mountain.
    flat_beta = np.full(grid.npix, 30.0)
    flat_rain, flat = solve_fixture(solve, declinations, lambda dec: (flat_beta, evap, saturation(dec)))
    band_ratio = {name: float(rain[mask].mean() / flat_rain[mask].mean())
                  for name, (lo, hi) in bands.items()
                  if (mask := mid & (lon >= lo) & (lon < hi)).any()}
    width_m = PLANET_RADIUS_M * np.deg2rad(2 * (half_width - taper / 2))
    wake_windows = [(12, 16), (16, 20), (20, 24), (24, 28), (28, 32)]
    wake_deficit = []
    for lo, hi in wake_windows:
        mask = mid & (lon >= lo) & (lon < hi)
        wake_deficit.append([float(0.5 * (lo + hi)), float(1 - rain[mask].mean() / flat_rain[mask].mean())])
    wake_x, wake_fraction = np.asarray(wake_deficit[:-1]).T
    inverse_healing = 0.0
    if (wake_fraction > 0).all():
        inverse_healing = -np.polyfit(wake_x * np.pi / 180 * PLANET_RADIUS_M, np.log(wake_fraction), 1)[0]
    score = {"g3_transects": scorecard(grid, elevation, land, rain, flat_rain)} if scorecard else {}
    return {**score, "mean_rain_mm_yr": float(rain.mean()), "land_rain_share": float(rain[land].sum() / rain.sum()),
            "rain_by_band_mm_yr": by_band, "ratio_to_flat_by_band": band_ratio,
            "wake_deficit_by_longitude_deg": wake_deficit,
            "analytic_wake_healing_m": width_m**2 / (np.pi**2 * 25e3) if narrow and not longitude_only else None,
            "fitted_wake_healing_m": float(1 / inverse_healing) if inverse_healing > 0 else None,
            "flat_budget": flat, **solved}


def cold_run(grid, solve, declinations):
    latitude = np.degrees(grid.lat_rad)
    x, _, z = grid.world_xyz.T
    land = (abs(latitude) > 60) & (x > -0.35)
    # A meridional tangent circulation adds moisture import to the dry polar land.
    baseline = 28 - 60 * abs(z)**3
    evap = np.where(land, 0.0, 6e-6)
    altitude = np.where(land, 1500.0, 0.0)
    base_beta = 30 * np.exp(-altitude / 2200)
    results = {}
    for name in ("elevation", "temperature"):
        def prepare(dec):
            temp_c = baseline + 8 * np.sin(dec) * z
            beta = base_beta
            if name == "temperature":
                beta = np.maximum(1.0, base_beta * np.exp(-0.03 * np.maximum(-temp_c, 0)))
            return beta, evap, saturation_column(temp_c)

        rain, solved = solve_fixture(solve, declinations, prepare)
        results[name] = {"cold_land_mm_yr": float(rain[land].mean()),
                         "mean_rain_mm_yr": float(rain.mean()), "land_rain_share": float(rain[land].sum() / rain.sum()),
                         **solved}
    return results


def solver_for(grid, faces, transport, velocity, fine_nside, *, mvp):
    east = np.sum(grid.east * velocity, axis=1)
    north = np.sum(grid.north * velocity, axis=1)
    if transport is None:
        projection = prepare_face_wind(faces, grid.world_xyz, grid.east, grid.north)
        wind = projection.apply(east, north)

        def solve(beta, evap, saturation):
            return solve_lfpm(faces, wind, 2.5e5, beta, 1500, 1500,
                              evap_rate_s=evap, saturation_kg_m2=saturation)
    else:
        rates = transport.rates(east, north, np.full(grid.npix, 2.5e5))

        def solve(beta, evap, saturation):
            return solve_lfpm_rates(grid.npix, transport.pairs, rates, beta, 1500, 1500,
                                    evap_rate_s=evap, saturation_kg_m2=saturation, coarse_start=not mvp)

    def solve_and_prolong(beta, evap, saturation):
        if fine_nside == grid.nside:
            result = solve(beta, evap, saturation)
            return result.water.precipitation_kg_m2_s, water_budget(result)
        coarse = lambda values: np.asarray(values).reshape(-1, 4).mean(axis=1)
        coarse_saturation = saturation if np.ndim(saturation) == 0 else coarse(saturation)
        result = solve(coarse(beta), coarse(evap), coarse_saturation)
        parent_rain = result.water.precipitation_kg_m2_s
        fine_rain = prolong(parent_rain, beta)
        return fine_rain, {**water_budget(result), "max_parent_residual": parent_transfer_residual(parent_rain, fine_rain)}

    return solve_and_prolong


def diagnostics(nside, dual, coarse=False, *, mvp=False):
    fine = build(nside)
    grid = build(nside // 2) if coarse else fine
    faces = build_transport_faces(grid.nside)
    transport = prepare_dual(grid, faces) if dual else None
    zonal = solver_for(grid, faces, transport, np.cross([0, 0, 10], grid.world_xyz), nside, mvp=mvp)
    tilted = solver_for(grid, faces, transport, np.cross([0, 8, 6], grid.world_xyz), nside, mvp=mvp)
    declinations = SOLSTICES if mvp else (0.0,)
    return {"zonal_ridge": ridge_run(fine, zonal, True, dual, declinations),
            "finite_ridge": ridge_run(fine, zonal, False, dual, declinations),
            "cold_land": cold_run(fine, tilted, declinations)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--dual", action="store_true")
    args = parser.parse_args()
    result = {str(nside): diagnostics(nside, args.dual) for nside in (32, 128)}
    if args.dual:
        result["128_S2a"] = diagnostics(128, True, coarse=True)
    args.out.write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
