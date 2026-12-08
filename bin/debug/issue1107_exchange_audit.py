#!/usr/bin/env python3
"""Audit saved #1107 layer interchange using independent ERA5 pressure velocity.

    backend/.venv/bin/python bin/debug/issue1107_exchange_audit.py \
        --capture CAPTURE/two-layer --native-forcing CAPTURE/cloud-fraction/forcings.npz \
        --omega ERA5_OMEGA_NPZ --out REPORT.json

The omega NPZ has omega_pa_s[month, level, lon, lat], aligned with era5-winds.npz.
Use month_mean('vertical_velocity', month)[3:] for December and June in the
companion ERA5 downloader. This reads captured arrays and rebuilds face geometry.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
from scipy.interpolate import RegularGridInterpolator

from issue1107_two_layer import LAYER_PRESSURE_PA, YEAR, at_pressure, project_wind
from app.healpix_faces import build_transport_faces
from app.healpix_grid import build
from app.hydroclimate.climate_wind import geographic_frame
from app.hydroclimate.lfpm_transport import outward, prepare_dual_transport

GRAVITY = 9.80665
RADIUS_M = 6_371_000.
AIR_MASS = LAYER_PRESSURE_PA / GRAVITY


def rms(a):
    return float(np.sqrt(np.mean(a**2)))


def scalar_on_grid(data, winds, grid):
    lon, lat = winds["longitude"], winds["latitude"]
    order = np.argsort(lat)
    interpolator = RegularGridInterpolator(
        (np.r_[lon, lon[0] + 360], lat[order]), np.concatenate((data, data[:1]), axis=0)[:, order],
    )
    x = (np.degrees(grid.lon_rad) - lon[0]) % 360 + lon[0]
    return interpolator(np.column_stack((x, np.degrees(grid.lat_rad))))


def reanalysis_upward(winds, omega, grid, levels, pressure, uv):
    depth = LAYER_PRESSURE_PA
    omega_at_interface = at_pressure(omega, levels, pressure, depth)
    angles = np.radians(winds["latitude"])
    lon_step = np.radians(winds["longitude"][1] - winds["longitude"][0])
    # We compare only ocean cells within 60 degrees. Guard the unused polar derivative.
    dx = RADIUS_M * np.maximum(np.cos(angles), .01) * lon_step
    dp_e = (np.roll(pressure, -1, axis=0) - np.roll(pressure, 1, axis=0)) / (2 * dx)
    dp_n = np.gradient(pressure, angles, axis=1) / RADIUS_M
    interface_uv = [at_pressure(field, levels, pressure, depth) for field in uv]
    pressure_advection = interface_uv[0] * dp_e + interface_uv[1] * dp_n
    # p_interface = p_surface - constant, so omega minus Dp_surface/Dt is
    # the crossing rate. Use the monthly mean wind-pressure gradient product.
    return tuple(scalar_on_grid(x / GRAVITY, winds, grid) for x in (
        -omega_at_interface, pressure_advection - omega_at_interface,
    ))


def compare(a, b):
    return {"rms_model": rms(a), "rms_reference": rms(b),
            "correlation": float(np.corrcoef(a, b)[0, 1]),
            "sign_agreement_pct": float(100 * ((a > 0) == (b > 0)).mean())}


def reconcile(winds, grid, transport, i, previous):
    pressure = winds["surface_pressure"][i]
    uv = [winds[f"{key}_component_of_wind"][i] for key in ("u", "v")]
    levels = 100. * winds["level"]
    pairs = transport.pairs[transport.adv_indices]
    ds = []
    for depth in (0.5 * LAYER_PRESSURE_PA, 1.5 * LAYER_PRESSURE_PA):
        sampled = [at_pressure(field, levels, pressure, depth) for field in uv]
        components = project_wind(winds["longitude"], winds["latitude"], *sampled, grid)
        ds.append(outward(grid.npix, pairs, transport.wind.apply(*components)))
    uncorr_low, uncorr_high = ds
    up = .5 * (uncorr_high - uncorr_low)
    if not np.allclose(up, previous, rtol=0., atol=1e-13):
        raise ValueError("independent audit did not reconstruct the saved interchange")
    return uncorr_low, up, pressure, uv, levels


def water_exchange(saved, previous, i, ocean):
    vapor, cloud, evap, rain = (saved[f"season_{i}_{name}"] for name in ("vapor", "cloud", "evap", "rain"))
    stock = vapor + cloud
    uplift = np.maximum(previous, 0) * stock[0]
    subsidence = np.maximum(-previous, 0) * stock[1]
    return {
        "gross_up_water_mm_yr": float(uplift.mean() * YEAR),
        "gross_down_water_mm_yr": float(subsidence.mean() * YEAR),
        "ocean_share_gross_up_pct": float(100 * uplift[ocean].sum() / uplift.sum()),
        "lower_water_stock_per_source_days": float(stock[0].sum() / evap.sum() / 86400.),
        "upper_rain_share_pct": float(100 * rain[1].sum() / rain.sum()),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    for field in ("capture", "native-forcing", "omega", "out"):
        parser.add_argument(f"--{field}", type=Path, required=True)
    args = parser.parse_args()
    grid = build(64)
    e, n = geographic_frame(grid.world_xyz, grid.lon_rad)
    transport = prepare_dual_transport(grid, build_transport_faces(grid.nside), e, n)
    seasons = []
    with (np.load(args.native_forcing) as forcings, np.load(args.omega) as omega,
          np.load(args.capture / "era5-winds.npz") as winds,
          np.load(args.capture / "layer-rates.npz") as rates,
          np.load(args.capture / "interactive_exchange.npz") as saved):
        ocean = forcings["native_ocean"]
        if not np.allclose(np.degrees(grid.lat_rad), forcings["latitude"]):
            raise ValueError("capture and rebuilt grid differ")
        for i, month in enumerate(winds["months"]):
            previous = rates[f"season_{i}_upward"]
            raw, up, pressure, uv, levels = reconcile(winds, grid, transport, i, previous)
            raw_omega, corrected_omega = reanalysis_upward(winds, omega["omega_pa_s"][i], grid, levels, pressure, uv)
            ref_mask = ocean & (abs(grid.lat_rad) < np.radians(60))
            seasons.append({
                "month": int(month), "air_rms_kg_m2_s": rms(AIR_MASS * up),
                "original_vs_projected_lift": compare(AIR_MASS * up, -AIR_MASS * raw),
                "ocean_within_60deg_vs_era5_omega": compare(AIR_MASS * up[ref_mask], raw_omega[ref_mask]),
                "ocean_within_60deg_vs_era5_relative_to_interface": compare(
                    AIR_MASS * up[ref_mask], corrected_omega[ref_mask]),
                "water": water_exchange(saved, previous, i, ocean),
            })
    result = {key: hashlib.sha256(path.read_bytes()).hexdigest() for key, path in (
        ("omega_sha256", args.omega), ("winds_sha256", args.capture / "era5-winds.npz"),
        ("rates_sha256", args.capture / "layer-rates.npz"),
        ("interactive_exchange_sha256", args.capture / "interactive_exchange.npz"),
        ("native_forcing_sha256", args.native_forcing),
    )}
    result["seasons"] = seasons
    args.out.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
