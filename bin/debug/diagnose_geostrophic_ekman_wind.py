#!/usr/bin/env python3
"""Standalone RFC 0022 G1 seasonal Geostrophic-Ekman wind diagnosis.

Run from the repository root:
    backend/.venv/bin/python bin/debug/diagnose_geostrophic_ekman_wind.py \
        --out analysis/issue1074/g1_wind_validation.json

The script does not import or change the active climate wind path. It compares the four
cardinal-season open-ocean winds with the checked-in ERA5 climatology, then measures
land-sea monsoon flow and synthetic Froude blocking. All wind values are 10 m m/s.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import subprocess
from pathlib import Path

import numpy as np
from scipy.ndimage import gaussian_filter1d

ROOT = Path(__file__).resolve().parents[2]
EARTH_RADIUS_M = 6_371_000.0
SOLAR_CONSTANT_W_M2 = 1361.0
SECONDS_PER_DAY = 86_400.0
OMEGA_RAD_S = 7.2921e-5
AIR_DENSITY_KG_M3 = 1.2
VON_KARMAN = 0.4
PBL_DEPTH_M = 1000.0
MIN_PBL_DRAG_PER_S = 2e-5
ROUGHNESS_OCEAN_M = 2e-4
ROUGHNESS_LAND_FLAT_M = 0.03
ROUGHNESS_LAND_RUGGED_M = 0.6
GAMMA_P_PA_K = 70.0
PRESSURE_SMOOTH_KM = 1000.0
ITCZ_SHIFT_GAIN = 0.5
LAND_SEASONAL_INERTIA = 0.70
OCEAN_SEASONAL_INERTIA = 0.15
SEASONAL_TEMP_SCALE_K = 25.0
SEASONAL_REFERENCE_INSOLATION_W_M2 = 342.0
LAPSE_RATE_K_M = 0.0065
BRUNT_VAISALA_PER_S = 0.01
OROGRAPHIC_WAKE_STAGNATION = 0.15

# Smooth fixed-width belts follow the pressure targets in RFC 0022 §1.2. Amplitudes are
# pressure departures from 101325 Pa; the centers and widths are global, not regional fits.
EQUATORIAL_TROUGH_PA = -425.0
EQUATORIAL_TROUGH_WIDTH_DEG = 12.0
SUBTROPICAL_HIGH_PA = 700.0
SUBTROPICAL_HIGH_WIDTH_DEG = 12.0
SUBPOLAR_LOW_PA = -1500.0
SUBPOLAR_LOW_WIDTH_DEG = 13.0
POLAR_HIGH_PA = 200.0
POLAR_HIGH_WIDTH_DEG = 8.0

SEASONS = (("January", -23.44), ("April", 0.0), ("July", 23.44), ("October", 0.0))


def _gaussian(value: np.ndarray, center: float, width: float) -> np.ndarray:
    return np.exp(-0.5 * ((value - center) / width) ** 2)


def pressure_belts(lat_deg: np.ndarray, declination_deg: float) -> np.ndarray:
    """Three-cell sea-level pressure belt profile in Pa, with smoothly shifted centers."""
    lat = np.asarray(lat_deg, dtype=float)
    shift = ITCZ_SHIFT_GAIN * declination_deg
    pressure = np.full(lat.shape, 101_325.0)
    pressure += EQUATORIAL_TROUGH_PA * _gaussian(lat, shift, EQUATORIAL_TROUGH_WIDTH_DEG)
    for sign in (-1.0, 1.0):
        pressure += SUBTROPICAL_HIGH_PA * _gaussian(
            lat, sign * 30.0 + 0.35 * shift, SUBTROPICAL_HIGH_WIDTH_DEG
        )
        pressure += SUBPOLAR_LOW_PA * _gaussian(
            lat, sign * 60.0 + 0.20 * shift, SUBPOLAR_LOW_WIDTH_DEG
        )
        pressure += POLAR_HIGH_PA * _gaussian(lat, sign * 89.0, POLAR_HIGH_WIDTH_DEG)
    return pressure


def daily_mean_insolation(lat_deg: np.ndarray, declination_deg: float) -> np.ndarray:
    """Daily-mean TOA insolation with polar day/night clipping."""
    lat = np.radians(np.asarray(lat_deg, dtype=float))
    declination = math.radians(declination_deg)
    sunset = np.arccos(np.clip(-np.tan(lat) * math.tan(declination), -1.0, 1.0))
    return (SOLAR_CONSTANT_W_M2 / np.pi) * (
        sunset * np.sin(lat) * math.sin(declination)
        + np.cos(lat) * math.cos(declination) * np.sin(sunset)
    )


def _smooth_spherical(
    field: np.ndarray, lat_deg: np.ndarray, lon_deg: np.ndarray, sigma_km: float
) -> np.ndarray:
    """Approximate isotropic spherical Gaussian smoothing, periodic in longitude."""
    lat_step = abs(float(lat_deg[1] - lat_deg[0]))
    lon_step = abs(float(lon_deg[1] - lon_deg[0]))
    sigma_y = sigma_km * 1000.0 / (EARTH_RADIUS_M * math.radians(lat_step))
    meridional = gaussian_filter1d(field, sigma_y, axis=0, mode="reflect")
    result = np.empty_like(meridional)
    for row, latitude in enumerate(lat_deg):
        cos_lat = abs(math.cos(math.radians(float(latitude))))
        if cos_lat < 1e-6:
            result[row] = np.mean(meridional[row])
            continue
        sigma_x = sigma_km * 1000.0 / (
            EARTH_RADIUS_M * cos_lat * math.radians(lon_step)
        )
        result[row] = gaussian_filter1d(meridional[row], sigma_x, mode="wrap")
    return result


def pressure_gradient(
    pressure_pa: np.ndarray, lat_deg: np.ndarray, lon_deg: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    """East/north pressure gradients in Pa/m with periodic longitude and safe poles."""
    dlon = math.radians(float(lon_deg[1] - lon_deg[0]))
    dlat = math.radians(float(lat_deg[1] - lat_deg[0]))
    dp_dlon = (np.roll(pressure_pa, -1, axis=1) - np.roll(pressure_pa, 1, axis=1)) / (2.0 * dlon)
    dp_dlat = np.gradient(pressure_pa, dlat, axis=0, edge_order=2)
    cos_lat = np.cos(np.radians(lat_deg))[:, None]
    dp_dx = np.divide(
        dp_dlon,
        EARTH_RADIUS_M * cos_lat,
        out=np.zeros_like(pressure_pa),
        where=np.abs(cos_lat) > 1e-6,
    )
    dp_dy = dp_dlat / EARTH_RADIUS_M
    return dp_dx, dp_dy


def roughness_length(is_ocean: np.ndarray, elevation_m: np.ndarray) -> np.ndarray:
    """Ocean roughness or a bounded flat-to-rugged land roughness ramp."""
    land_fraction = np.clip(np.asarray(elevation_m, dtype=float) / 3000.0, 0.0, 1.0)
    land_z0 = ROUGHNESS_LAND_FLAT_M + land_fraction * (
        ROUGHNESS_LAND_RUGGED_M - ROUGHNESS_LAND_FLAT_M
    )
    return np.where(is_ocean, ROUGHNESS_OCEAN_M, land_z0)


def geostrophic_ekman_wind(
    pressure_pa: np.ndarray, lat_deg: np.ndarray, lon_deg: np.ndarray, z0_m: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    """Solve the nonlinear linear-drag PBL balance by three vectorized speed iterations."""
    dp_dx, dp_dy = pressure_gradient(pressure_pa, lat_deg, lon_deg)
    coriolis = 2.0 * OMEGA_RAD_S * np.sin(np.radians(lat_deg))[:, None]
    drag_coefficient = (VON_KARMAN / np.log(10.0 / np.maximum(z0_m, 1e-6))) ** 2
    speed = np.full_like(pressure_pa, 7.0)
    u = np.zeros_like(pressure_pa)
    v = np.zeros_like(pressure_pa)
    for _ in range(3):
        friction = drag_coefficient * speed / PBL_DEPTH_M + MIN_PBL_DRAG_PER_S
        denominator = AIR_DENSITY_KG_M3 * (coriolis**2 + friction**2)
        u = -(friction * dp_dx + coriolis * dp_dy) / denominator
        v = -(friction * dp_dy - coriolis * dp_dx) / denominator
        speed = np.hypot(u, v)
    return u, v


def seasonal_winds(
    lat_deg: np.ndarray,
    lon_deg: np.ndarray,
    elevation_m: np.ndarray,
    is_ocean: np.ndarray,
    *,
    gamma_p_pa_k: float = GAMMA_P_PA_K,
    pressure_smooth_km: float = PRESSURE_SMOOTH_KM,
) -> dict[str, dict[str, np.ndarray]]:
    """Return four seasonal winds after belt and land-sea thermal pressure forcing."""
    latitude_grid = lat_deg[:, None]
    insolation = [daily_mean_insolation(lat_deg, dec) for _, dec in SEASONS]
    annual_insolation = np.mean(insolation, axis=0)[:, None]
    baseline_temp = 288.0 - 0.50 * (np.abs(latitude_grid) - 30.0)
    result: dict[str, dict[str, np.ndarray]] = {}
    for (name, declination), seasonal_insolation in zip(SEASONS, insolation, strict=True):
        anomaly_k = SEASONAL_TEMP_SCALE_K * (
            seasonal_insolation[:, None] - annual_insolation
        ) / SEASONAL_REFERENCE_INSOLATION_W_M2
        land_temp = baseline_temp + LAND_SEASONAL_INERTIA * anomaly_k
        ocean_temp = np.maximum(
            baseline_temp + OCEAN_SEASONAL_INERTIA * anomaly_k, 271.15
        )
        sea_level_temp = np.where(
            is_ocean,
            ocean_temp,
            land_temp + LAPSE_RATE_K_M * np.maximum(elevation_m, 0.0),
        )
        smoothed_temp = _smooth_spherical(
            sea_level_temp, lat_deg, lon_deg, pressure_smooth_km
        )
        thermal_anomaly_pa = -gamma_p_pa_k * (
            smoothed_temp - np.mean(smoothed_temp, axis=1, keepdims=True)
        )
        pressure = pressure_belts(lat_deg, declination)[:, None] + thermal_anomaly_pa
        u, v = geostrophic_ekman_wind(
            pressure, lat_deg, lon_deg, roughness_length(is_ocean, elevation_m)
        )
        result[name] = {"u": u, "v": v, "speed": np.hypot(u, v), "pressure": pressure}
    return result


def _era5_band_rows(reference: dict) -> dict[int, dict[str, float | None]]:
    """Average available ERA5 hemisphere values into absolute-latitude 10° bands."""
    bands: dict[int, dict[str, float | None]] = {}
    for row in reference["bands"]:
        lo, hi = int(row["lat_lo"]), int(row["lat_hi"])
        abs_lo, abs_hi = sorted((abs(lo), abs(hi)))
        if abs_hi - abs_lo != 10 or abs_lo % 10:
            continue
        slot = bands.setdefault(abs_lo, {"south": None, "north": None})
        hemisphere = "south" if hi <= 0 else "north"
        slot[hemisphere] = row.get("ocean_speed_m_s")
    return bands


def compare_era5_bands(
    winds: dict[str, dict[str, np.ndarray]],
    lat_deg: np.ndarray,
    reference: dict,
) -> dict:
    season_speed = np.mean([item["speed"] for item in winds.values()], axis=0)
    weight = np.cos(np.radians(lat_deg))[:, None]
    reference_bands = _era5_band_rows(reference)
    rows = []
    eligible = []
    abs_lat = np.abs(lat_deg)
    for lower in range(0, 90, 10):
        mask = (abs_lat >= lower) & (abs_lat < lower + 10)
        modeled = float(np.average(season_speed[mask], weights=np.broadcast_to(weight, season_speed.shape)[mask]))
        refs = reference_bands.get(lower, {"south": None, "north": None})
        errors = {
            hemi: None if value is None else (modeled - float(value)) / float(value)
            for hemi, value in refs.items()
        }
        available = [abs(error) <= 0.25 for error in errors.values() if error is not None]
        if available:
            eligible.append(all(available))
        rows.append({
            "abs_lat_band_deg": [lower, lower + 10],
            "model_seasonal_mean_speed_m_s": round(modeled, 3),
            "era5_ocean_speed_m_s": refs,
            "relative_error": {
                hemi: None if error is None else round(float(error), 4)
                for hemi, error in errors.items()
            },
            "within_25pct": bool(available) and all(available),
        })
    return {"bands": rows, "all_available_bands_within_25pct": bool(eligible) and all(eligible)}


def synthetic_continent_metrics(lat_deg: np.ndarray, lon_deg: np.ndarray) -> dict:
    latitude_grid = lat_deg[:, None]
    longitude_grid = lon_deg[None, :]
    is_land = (
        (latitude_grid >= 5.0)
        & (latitude_grid <= 45.0)
        & (longitude_grid >= -60.0)
        & (longitude_grid <= 60.0)
    )
    elevation = np.zeros((len(lat_deg), len(lon_deg)))
    winds = seasonal_winds(lat_deg, lon_deg, elevation, ~is_land)
    lowland = is_land & (np.abs(latitude_grid) <= 45.0)
    land_speed = np.mean([wind["speed"] for wind in winds.values()], axis=0)
    speed_mean = float(np.mean(land_speed[lowland]))
    east_coast_ocean = (
        (~is_land)
        & (latitude_grid >= 15.0)
        & (latitude_grid <= 35.0)
        # Sample the ocean just east of the synthetic continent's +60° coast.
        & (longitude_grid > 60.0)
        & (longitude_grid <= 65.0)
    )
    winter_u = float(np.mean(winds["January"]["u"][east_coast_ocean]))
    summer_u = float(np.mean(winds["July"]["u"][east_coast_ocean]))
    finite = all(
        np.isfinite(field).all()
        for wind in winds.values()
        for field in (wind["u"], wind["v"], wind["pressure"])
    )
    equator_idx = int(np.argmin(np.abs(lat_deg)))
    south_idx = int(np.argmin(np.abs(lat_deg + 1.0)))
    north_idx = int(np.argmin(np.abs(lat_deg - 1.0)))
    april = winds["April"]
    equatorial_convergence = (
        float(np.mean(april["v"][south_idx])) > 0.0
        and float(np.mean(april["v"][north_idx])) < 0.0
    )
    equator_jump = float(np.max(np.hypot(
        winds["July"]["u"][equator_idx + 1] - winds["July"]["u"][equator_idx - 1],
        winds["July"]["v"][equator_idx + 1] - winds["July"]["v"][equator_idx - 1],
    )))
    return {
        "synthetic_land_area_fraction": float(np.mean(is_land)),
        "lowland_annual_mean_speed_m_s": round(speed_mean, 3),
        "east_coast_january_u_m_s": round(winter_u, 3),
        "east_coast_july_u_m_s": round(summer_u, 3),
        "east_coast_summer_onshore_winter_offshore": summer_u < 0.0 < winter_u,
        "max_two_degree_equatorial_vector_change_m_s": round(equator_jump, 3),
        "april_equatorial_convergence": bool(equatorial_convergence),
        "april_equator_mean_u_m_s": round(float(np.mean(april["u"][equator_idx])), 3),
        "april_equator_mean_v_m_s": round(float(np.mean(april["v"][equator_idx])), 3),
        "all_season_winds_and_pressures_finite": bool(finite),
    }


def _terrain_gradient(elevation_m: np.ndarray, lat_deg: np.ndarray, lon_deg: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    dlon = math.radians(float(lon_deg[1] - lon_deg[0]))
    dlat = math.radians(float(lat_deg[1] - lat_deg[0]))
    dz_dlon = (np.roll(elevation_m, -1, axis=1) - np.roll(elevation_m, 1, axis=1)) / (2.0 * dlon)
    dz_dlat = np.gradient(elevation_m, dlat, axis=0, edge_order=2)
    cos_lat = np.cos(np.radians(lat_deg))[:, None]
    dz_dx = np.divide(
        dz_dlon,
        EARTH_RADIUS_M * cos_lat,
        out=np.zeros_like(elevation_m),
        where=np.abs(cos_lat) > 1e-6,
    )
    return dz_dx, dz_dlat / EARTH_RADIUS_M


def apply_orographic_blocking(
    u: np.ndarray,
    v: np.ndarray,
    elevation_m: np.ndarray,
    lat_deg: np.ndarray,
    lon_deg: np.ndarray,
    *,
    baseline_smoothing_km: float = 500.0,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    smoothed = _smooth_spherical(elevation_m, lat_deg, lon_deg, baseline_smoothing_km)
    barrier_m = np.maximum(elevation_m - smoothed, 0.0)
    dz_dx, dz_dy = _terrain_gradient(smoothed, lat_deg, lon_deg)
    gradient_norm = np.hypot(dz_dx, dz_dy)
    n_east = np.divide(dz_dx, gradient_norm, out=np.zeros_like(dz_dx), where=gradient_norm > 1e-12)
    n_north = np.divide(dz_dy, gradient_norm, out=np.zeros_like(dz_dy), where=gradient_norm > 1e-12)
    tangent_east, tangent_north = -n_north, n_east
    wind_speed = np.hypot(u, v)
    froude = wind_speed / (BRUNT_VAISALA_PER_S * np.maximum(barrier_m, 50.0))
    blocked_fraction = np.clip(1.0 - froude, 0.0, 1.0)
    normal_speed = u * n_east + v * n_north
    tangent_speed = u * tangent_east + v * tangent_north
    blocked_u = tangent_speed * tangent_east + OROGRAPHIC_WAKE_STAGNATION * normal_speed * n_east
    blocked_v = tangent_speed * tangent_north + OROGRAPHIC_WAKE_STAGNATION * normal_speed * n_north
    blocking_inflow = normal_speed > 0.0
    fraction = np.where(blocking_inflow, blocked_fraction, 0.0)
    return (
        (1.0 - fraction) * u + fraction * blocked_u,
        (1.0 - fraction) * v + fraction * blocked_v,
        froude,
        fraction,
    )


def ridge_metrics(lat_deg: np.ndarray, lon_deg: np.ndarray) -> dict:
    latitude_grid = lat_deg[:, None]
    longitude_grid = lon_deg[None, :]
    # A ~450 km wide cordillera leaves a meaningful incoming flank on the 1° grid.
    ridge_shape = np.exp(-0.5 * (longitude_grid / 2.0) ** 2)
    latitude_taper = np.clip(1.0 - (np.abs(latitude_grid) / 75.0) ** 4, 0.0, 1.0)
    high_ridge = 3000.0 * ridge_shape * latitude_taper
    low_ridge = 300.0 * ridge_shape * latitude_taper
    u = np.full_like(high_ridge, 8.0)
    v = np.full_like(high_ridge, 4.0)
    high_u, high_v, high_fr, high_b = apply_orographic_blocking(
        u, v, high_ridge, lat_deg, lon_deg
    )
    _, _, low_fr, low_b = apply_orographic_blocking(
        u, v, low_ridge, lat_deg, lon_deg
    )
    high_incoming_flank = (
        (high_ridge > 1500.0)
        & (np.broadcast_to(longitude_grid, high_ridge.shape) < 0.0)
        & (np.abs(np.broadcast_to(latitude_grid, high_ridge.shape)) >= 20.0)
        & (np.abs(np.broadcast_to(latitude_grid, high_ridge.shape)) <= 40.0)
    )
    low_incoming_flank = (
        (low_ridge > 150.0)
        & (np.broadcast_to(longitude_grid, low_ridge.shape) < 0.0)
        & (np.abs(np.broadcast_to(latitude_grid, low_ridge.shape)) >= 20.0)
        & (np.abs(np.broadcast_to(latitude_grid, low_ridge.shape)) <= 40.0)
    )
    mean_high_fr = float(np.mean(high_fr[high_incoming_flank]))
    mean_high_b = float(np.mean(high_b[high_incoming_flank]))
    high_normal_speed = float(np.mean(high_u[high_incoming_flank]))
    high_tangent_speed = float(np.mean(high_v[high_incoming_flank]))
    low_fr_mean = float(np.mean(low_fr[low_incoming_flank]))
    low_b_mean = float(np.mean(low_b[low_incoming_flank]))
    return {
        "high_ridge_height_m": 3000.0,
        "high_ridge_incoming_mean_froude": round(mean_high_fr, 3),
        "high_ridge_mean_blocked_fraction": round(mean_high_b, 3),
        "high_ridge_eastward_speed_after_m_s": round(high_normal_speed, 3),
        "high_ridge_northward_tangent_speed_after_m_s": round(high_tangent_speed, 3),
        "high_ridge_blocked_and_deflected": mean_high_fr < 1.0 and mean_high_b > 0.0 and high_normal_speed < 8.0,
        "low_ridge_height_m": 300.0,
        "low_ridge_incoming_mean_froude": round(low_fr_mean, 3),
        "low_ridge_mean_blocked_fraction": round(low_b_mean, 3),
        "low_ridge_unblocked": low_fr_mean > 1.0 and low_b_mean == 0.0,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--era5-json",
        type=Path,
        default=ROOT / "analysis/issue526/era5_wind_climatology.json",
        help="checked-in ERA5 1990–2019 band reference JSON",
    )
    parser.add_argument("--out", type=Path, default=ROOT / "analysis/issue1074/g1_wind_validation.json")
    parser.add_argument("--gamma-p", type=float, default=GAMMA_P_PA_K)
    parser.add_argument("--pressure-smoothing-km", type=float, default=PRESSURE_SMOOTH_KM)
    parser.add_argument("--grid-step-deg", type=float, default=1.0)
    args = parser.parse_args()

    lat_deg = np.arange(-90.0, 90.0 + args.grid_step_deg / 2.0, args.grid_step_deg)
    lon_deg = np.arange(-180.0, 180.0, args.grid_step_deg)
    zero_elevation = np.zeros((len(lat_deg), len(lon_deg)))
    ocean_only = np.ones_like(zero_elevation, dtype=bool)
    ocean_winds = seasonal_winds(
        lat_deg,
        lon_deg,
        zero_elevation,
        ocean_only,
        gamma_p_pa_k=args.gamma_p,
        pressure_smooth_km=args.pressure_smoothing_km,
    )
    reference_bytes = args.era5_json.read_bytes()
    reference = json.loads(reference_bytes)
    era5_comparison = compare_era5_bands(ocean_winds, lat_deg, reference)
    synthetic = synthetic_continent_metrics(lat_deg, lon_deg)
    ridge = ridge_metrics(lat_deg, lon_deg)
    commit = subprocess.check_output(["git", "-C", str(ROOT), "rev-parse", "HEAD"], text=True).strip()
    criteria = {
        "ocean_bands_within_25pct_of_era5": era5_comparison["all_available_bands_within_25pct"],
        "synthetic_lowland_speed_2_5_to_5_m_s": 2.5 <= synthetic["lowland_annual_mean_speed_m_s"] <= 5.0,
        "smooth_finite_equatorial_and_polar_fields": (
            synthetic["all_season_winds_and_pressures_finite"]
            and synthetic["april_equatorial_convergence"]
        ),
        "summer_onshore_winter_offshore_reversal": synthetic["east_coast_summer_onshore_winter_offshore"],
        "froude_blocking_high_ridge_and_not_low_ridge": (
            ridge["high_ridge_blocked_and_deflected"] and ridge["low_ridge_unblocked"]
        ),
    }
    result = {
        "commit": commit,
        "era5_reference": str(args.era5_json.relative_to(ROOT)),
        "era5_reference_sha256": hashlib.sha256(reference_bytes).hexdigest(),
        "era5_source": reference["source"],
        "grid_shape": [len(lat_deg), len(lon_deg)],
        "grid_step_deg": args.grid_step_deg,
        "season_declinations_deg": dict(SEASONS),
        "parameters": {
            "pbl_depth_m": PBL_DEPTH_M,
            "gamma_p_pa_k": args.gamma_p,
            "pressure_smoothing_km": args.pressure_smoothing_km,
            "itcz_shift_gain": ITCZ_SHIFT_GAIN,
            "roughness_ocean_m": ROUGHNESS_OCEAN_M,
            "roughness_lowland_m": ROUGHNESS_LAND_FLAT_M,
            "roughness_rugged_m": ROUGHNESS_LAND_RUGGED_M,
            "brunt_vaisala_per_s": BRUNT_VAISALA_PER_S,
            "wake_stagnation": OROGRAPHIC_WAKE_STAGNATION,
        },
        "era5_ocean_band_comparison": era5_comparison,
        "synthetic_continent": synthetic,
        "synthetic_ridges": ridge,
        "criteria": criteria,
        "all_criteria_pass": all(criteria.values()),
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
