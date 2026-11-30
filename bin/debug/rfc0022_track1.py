#!/usr/bin/env python3
"""Evaluate a specified temperature-potential wind candidate against ERA5 (#1078).

Run: backend/.venv/bin/python bin/debug/rfc0022_track1.py --out analysis/issue1078/track1.json
Static 1.5-degree Earth-mask diagnostic; no production code or simulation steps are used.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import math
from pathlib import Path
import zlib

import numpy as np

import diagnose_geostrophic_ekman_wind as old
import rfc0022_drag_residual as drag
from rfc0022_reference_common import band_weights

ROOT = Path(__file__).resolve().parents[2]
REFERENCE = ROOT / "analysis/issue1078/era5_seasonal_wind_reference.json"
TOPOGRAPHY = ROOT / "analysis/issue1078/era5_surface_geopotential.json"
R_D = 287.0
G = 9.80665
REFERENCE_HEIGHT_M = 1000.0
REFERENCE_TEMPERATURE_K = 288.0
REFERENCE_PRESSURE_PA = 101325.0


def unpack(item: dict, shape: tuple[int, int]) -> np.ndarray:
    raw = zlib.decompress(base64.b64decode(item["data"]))
    if hashlib.sha256(raw).hexdigest() != item["sha256"]:
        raise ValueError("Reference grid checksum mismatch")
    return np.frombuffer(raw, dtype="<f4").reshape(shape).astype(float).T


def candidate_pressure(lat: np.ndarray, lon: np.ndarray, ocean: np.ndarray, declination: float) -> np.ndarray:
    """Hydrostatic pressure at sea level from common pressure at a fixed height.

    Column temperature follows the earlier G1 insolation proxy, with ocean/land inertia.
    A spatially uniform upper reference is a diagnostic closure, not an observed boundary.
    """
    insolation = [old.daily_mean_insolation(lat, dec) for _, dec in old.SEASONS]
    annual = np.mean(insolation, axis=0)[:, None]
    anomaly = old.SEASONAL_TEMP_SCALE_K * (
        old.daily_mean_insolation(lat, declination)[:, None] - annual
    ) / old.SEASONAL_REFERENCE_INSOLATION_W_M2
    base = 288.0 - 0.50 * (np.abs(lat[:, None]) - 30.0)
    column = np.where(ocean, np.maximum(base + old.OCEAN_SEASONAL_INERTIA * anomaly, 271.15),
                      base + old.LAND_SEASONAL_INERTIA * anomaly)
    column = old._smooth_spherical(column, lat, lon, old.PRESSURE_SMOOTH_KM)
    pressure = REFERENCE_PRESSURE_PA * np.exp(
        G * REFERENCE_HEIGHT_M / R_D * (1.0 / column - 1.0 / REFERENCE_TEMPERATURE_K)
    )
    return pressure


def weighted(field: np.ndarray, select: np.ndarray, weights: np.ndarray) -> float:
    return float(np.sum(field[select] * weights[select]) / np.sum(weights[select]))


def compare(u, v, ref_u, ref_v, pressure, ref_pressure, lat, lon, ocean):
    px, py = old.pressure_gradient(pressure, lat, lon)
    ref_px, ref_py = old.pressure_gradient(ref_pressure, lat, lon)
    rows = []
    for lo in range(-90, 90, 10):
        hi = lo + 10
        weights = np.broadcast_to(band_weights(lat, lo, hi)[:, None], u.shape)
        selected = ocean & (weights > 0)
        if weights[selected].sum() < 1e-12:
            continue
        mu, mv, ru, rv = (weighted(field, selected, weights) for field in (u, v, ref_u, ref_v))
        magnitude, reference_magnitude = math.hypot(mu, mv), math.hypot(ru, rv)
        rows.append({
            "latitude_deg": [lo, hi], "model_u_m_s": mu, "model_v_m_s": mv,
            "era5_u_m_s": ru, "era5_v_m_s": rv,
            "model_vector_magnitude_m_s": magnitude, "era5_vector_magnitude_m_s": reference_magnitude,
            "model_direction_deg_east_ccw": math.degrees(math.atan2(mv, mu)) if magnitude > 1e-6 else None,
            "era5_direction_deg_east_ccw": math.degrees(math.atan2(rv, ru)) if reference_magnitude > 1e-6 else None,
            "relative_magnitude_error": (magnitude / reference_magnitude - 1) if reference_magnitude > 1e-6 else None,
            "direction_error_deg": (abs(math.degrees(math.atan2(mu * rv - mv * ru, mu * ru + mv * rv)))
                                    if magnitude > 1e-6 and reference_magnitude > 1e-6 else None),
            "relative_vector_error": (math.hypot(mu - ru, mv - rv) / reference_magnitude
                                      if reference_magnitude > 1e-6 else None),
            "model_mean_local_magnitude_m_s": weighted(np.hypot(u, v), selected, weights),
            "era5_mean_local_magnitude_m_s": weighted(np.hypot(ref_u, ref_v), selected, weights),
            "model_east_pressure_gradient_pa_per_1000km": weighted(px, selected, weights) * 1e6,
            "model_north_pressure_gradient_pa_per_1000km": weighted(py, selected, weights) * 1e6,
            "era5_east_pressure_gradient_pa_per_1000km": weighted(ref_px, selected, weights) * 1e6,
            "era5_north_pressure_gradient_pa_per_1000km": weighted(ref_py, selected, weights) * 1e6,
        })
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--pressure-source", choices=("temperature", "era5"), default="temperature")
    args = parser.parse_args()
    reference_bytes = REFERENCE.read_bytes()
    reference = json.loads(reference_bytes)
    terrain_bytes = TOPOGRAPHY.read_bytes()
    terrain = json.loads(terrain_bytes)
    shape = tuple(reference["grid"]["shape_lon_lat"])
    lat = np.asarray(reference["grid"]["latitude_deg"])
    lon = np.asarray(reference["grid"]["longitude_deg"])
    packed_mask = base64.b64decode(reference["grid"]["ocean_mask_packbits_base64"])
    if hashlib.sha256(packed_mask).hexdigest() != reference["provenance"]["packed_ocean_mask_sha256"]:
        raise ValueError("Reference mask checksum mismatch")
    ocean = np.unpackbits(np.frombuffer(packed_mask, dtype=np.uint8), bitorder="little")[:np.prod(shape)].reshape(shape).T.astype(bool)
    elevation = np.maximum(unpack(terrain, shape) / G, 0.0)
    z0 = old.roughness_length(ocean, elevation)
    seasons = {}
    for name, declination in old.SEASONS:
        fields = reference["seasons"][name]["gridded_fields"]
        ref_u = unpack(fields["u_mean_m_s"], shape)
        ref_v = unpack(fields["v_mean_m_s"], shape)
        ref_pressure = unpack(fields["mean_sea_level_pressure_pa"], shape)
        pressure = (candidate_pressure(lat, lon, ocean, declination)
                    if args.pressure_source == "temperature" else ref_pressure)
        u, v = drag.converged(pressure, lat, lon, z0)
        res, forcing = drag.residual(pressure, lat, lon, u, v, z0)
        selected = forcing > 1e-12
        rows = compare(u, v, ref_u, ref_v, pressure, ref_pressure, lat, lon, ocean)
        errors = [abs(row["relative_magnitude_error"]) for row in rows if row["relative_magnitude_error"] is not None]
        direction_90 = sum(abs(row["relative_magnitude_error"]) <= .25 and row["direction_error_deg"] <= 90
                           for row in rows if row["relative_magnitude_error"] is not None
                           and row["direction_error_deg"] is not None)
        weights = np.broadcast_to(band_weights(lat, -90, 90)[:, None], pressure.shape)
        pdiff = pressure - ref_pressure
        seasons[name] = {
            "bands": rows, "bands_within_25pct": sum(error <= .25 for error in errors),
            "bands_within_25pct_and_direction_within_90deg_diagnostic": direction_90,
            "bands_evaluated": len(errors),
            "ocean_pressure_rmse_pa": math.sqrt(weighted(pdiff * pdiff, ocean, weights)),
            "max_drag_relative_residual": float(np.max(res[selected] / forcing[selected])),
        }
    result = {
        "reference_sha256": hashlib.sha256(reference_bytes).hexdigest(),
        "terrain_sha256": hashlib.sha256(terrain_bytes).hexdigest(),
        "candidate": ("fixed 1000 m common upper pressure, earlier G1 temperature proxy, 1000 km smoothing"
                      if args.pressure_source == "temperature" else "observed ERA5 MSLP forcing; diagnostic control"),
        "warning": "ERA5 six-hourly smoothed climatology; not an all-hour seasonal reference",
        "seasons": seasons,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    print(json.dumps({k: {"bands_within_25pct": v["bands_within_25pct"], "bands_evaluated": v["bands_evaluated"], "ocean_pressure_rmse_pa": v["ocean_pressure_rmse_pa"]} for k, v in seasons.items()}, indent=2))


if __name__ == "__main__":
    main()
