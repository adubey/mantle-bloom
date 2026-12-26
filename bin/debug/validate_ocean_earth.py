#!/usr/bin/env python3
"""Validate the Rust HEALPix ocean solver against ETOPO 2022 Earth and NOAA WOA23 SST (#234).

Loads `earth-etopo2022.bloom` (real ETOPO 2022 bathymetry & coastlines), computes
annual-mean 10 m winds using the production RFC 0022 `climate_wind` solver, runs the
Rust-default HEALPix finite-volume ocean solver (`app.hydroclimate.ocean`), and
compares the modeled Sea Surface Temperature (SST) against NOAA World Ocean Atlas 2023
(WOA23) 1-degree annual mean surface temperature.

Usage:
    PYTHONPATH=backend backend/.venv/bin/python bin/debug/validate_ocean_earth.py \
        --save "$HOME/Documents/Mantle-Bloom Saves/earth-etopo2022.bloom" \
        --woa23 "$HOME/mantle-bloom-captures/issue234/data/woa23_decav_t00mn01.csv.gz" \
        --nside 32 --days 60
"""

from __future__ import annotations

import argparse
import csv
import gzip
import json
from pathlib import Path
import time

import numpy as np
from scipy.spatial import cKDTree

from app import healpix_grid, persistence, plates
from app.hydroclimate import climate, climate_wind, ocean


def load_woa23_surface_sst(path: Path) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Read (lat_deg, lon_deg, sst_0m_c) from a WOA23 annual mean CSV(.gz)."""
    lats: list[float] = []
    lons: list[float] = []
    ssts: list[float] = []
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8") as fh:
        reader = csv.reader(fh)
        for row in reader:
            if not row or row[0].startswith("#"):
                continue
            if len(row) < 3 or row[2].strip() == "":
                continue
            try:
                lat = float(row[0])
                lon = float(row[1])
                t0 = float(row[2])
            except ValueError:
                continue
            if np.isfinite(t0) and -5.0 <= t0 <= 40.0:
                lats.append(lat)
                lons.append(lon)
                ssts.append(t0)
    return (
        np.asarray(lats, dtype=np.float64),
        np.asarray(lons, dtype=np.float64),
        np.asarray(ssts, dtype=np.float64),
    )


def load_oscar_surface_currents(path: Path) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Read (lat_deg, lon_deg, u_m_s, v_m_s) from an ERDDAP jplOscar CSV."""
    lats: list[float] = []
    lons: list[float] = []
    us: list[float] = []
    vs: list[float] = []
    with open(path, "rt", encoding="utf-8") as fh:
        reader = csv.reader(fh)
        for row in reader:
            if len(row) < 6:
                continue
            try:
                lat = float(row[2])
                lon = float(row[3])
                u = float(row[4])
                v = float(row[5])
            except ValueError:
                continue
            if np.isfinite(u) and np.isfinite(v):
                if lon > 180.0:
                    lon -= 360.0
                lats.append(lat)
                lons.append(lon)
                us.append(u)
                vs.append(v)
    return (
        np.asarray(lats, dtype=np.float64),
        np.asarray(lons, dtype=np.float64),
        np.asarray(us, dtype=np.float64),
        np.asarray(vs, dtype=np.float64),
    )


def _latlon_to_xyz(lat_deg: np.ndarray, lon_deg: np.ndarray) -> np.ndarray:
    lat = np.radians(lat_deg)
    lon = np.radians(lon_deg)
    c = np.cos(lat)
    return np.stack((c * np.cos(lon), c * np.sin(lon), np.sin(lat)), axis=-1)


def sample_earth_bathymetry(world, grid: healpix_grid.HealpixGrid) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Sample ETOPO-derived elevation from `world` onto HEALPix pixel centers.

    Returns `(is_ocean, depth_m, raw_elev_m)` so wind forcing sees real continental
    orography and the exact `world.sea_level_m` datum.
    """
    collected = plates.collect_all_points(world.plates)
    if collected is None:
        raise ValueError("world has no plate nodes")
    points, all_elev, _plate_ids = collected
    tree = plates.cached_node_position_tree(world, points)
    _, idx = tree.query(grid.world_xyz, workers=plates.query_workers(grid.npix))
    elev = all_elev[idx]
    is_ocean = elev < world.sea_level_m
    depth_m = np.where(is_ocean, np.maximum(world.sea_level_m - elev, 20.0), 0.0)
    return is_ocean, depth_m, elev


def _boundary_temp_diff(lon_deg: np.ndarray, lat_deg: np.ndarray, sst: np.ndarray,
                        lat_min: float, lat_max: float,
                        west_lon: tuple[float, float], east_lon: tuple[float, float]) -> float | None:
    band = (lat_deg >= lat_min) & (lat_deg <= lat_max)
    w_mask = band & (lon_deg >= west_lon[0]) & (lon_deg <= west_lon[1])
    e_mask = band & (lon_deg >= east_lon[0]) & (lon_deg <= east_lon[1])
    if not w_mask.any() or not e_mask.any():
        return None
    return float(np.mean(sst[w_mask]) - np.mean(sst[e_mask]))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--save", type=Path, required=True)
    parser.add_argument("--woa23", type=Path, required=True)
    parser.add_argument("--oscar", type=Path, default=None,
                        help="Optional ERDDAP jplOscar CSV for secondary surface-current validation.")
    parser.add_argument("--nside", type=int, default=32)
    parser.add_argument("--days", type=float, default=60.0)
    parser.add_argument("--cfl", type=float, default=0.35)
    parser.add_argument("--ekman-coeff", type=float, default=0.015)
    parser.add_argument("--gravity", type=float, default=0.04,
                        help="Effective gravity [m/s^2]; ~0.04 for fast 1.5-layer reduced-gravity upper ocean, 9.81 for full barotropic.")
    parser.add_argument("--upper-depth", type=float, default=300.0,
                        help="Max active upper-layer depth [m] (0 keeps full ETOPO bathymetry).")
    parser.add_argument("--relax-days", type=float, default=90.0)
    parser.add_argument("--upwelling-coeff", type=float, default=0.05)
    parser.add_argument("--drag-linear", type=float, default=2.0e-6)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()

    t0 = time.perf_counter()
    world = persistence.load_world_bytes(args.save.read_bytes())
    grid = healpix_grid.build(args.nside)
    is_ocean, depth_m, elev = sample_earth_bathymetry(world, grid)

    # Compute RFC 0022 surface wind directly at ocean HEALPix resolution with real orography
    # and the matching world sea-level datum (no equirect round trip).
    shape = climate.grid_dimensions(world.climate_density)
    geom = climate_wind.build_wind_geometry(args.nside, shape)
    is_land = ~is_ocean
    wind_res = climate_wind.compute_seasonal_winds(
        elev, is_land, float(getattr(world, "axial_tilt_deg", 23.44)),
        geometry=geom,
        sea_level_m=float(world.sea_level_m),
    )
    wind_e = np.mean([s.u for s in wind_res.seasons], axis=0)
    wind_n = np.mean([s.v for s in wind_res.seasons], axis=0)

    # Build compact wet-wet HEALPix ocean mesh.
    active_depth = (
        np.minimum(depth_m, args.upper_depth) if args.upper_depth > 0.0 else depth_m
    )
    mesh = ocean.build_ocean_mesh(args.nside, is_ocean, depth_m=active_depth)
    lat_deg = np.degrees(mesh.lat_rad)
    lon_deg = ((np.degrees(mesh.lon_rad) + 180.0) % 360.0) - 180.0

    # Generalized planetary equilibrium SST & subsurface thermocline temperature (no Earth longitude tuning).
    sst_eq = ocean.zonal_equilibrium_sst(mesh.lat_rad)
    deep_temp = ocean.zonal_thermocline_temp(mesh.lat_rad, sst_eq)

    params = ocean.OceanParams(
        gravity_m_s2=args.gravity,
        bottom_drag_linear_s=args.drag_linear,
        ekman_surface_coeff=args.ekman_coeff,
        sst_relax_timescale_s=args.relax_days * ocean.SECONDS_PER_DAY,
        upwelling_coeff=args.upwelling_coeff,
        deep_temp_c=4.0,
        viscosity_m2_s=2.0e4,
        diffusivity_sst_m2_s=2.0e3,
    )

    t_spin0 = time.perf_counter()
    state = ocean.solve_ocean_spinup(
        mesh,
        wind_e[mesh.wet_indices],
        wind_n[mesh.wet_indices],
        sst_eq,
        days=args.days,
        cfl_safety=args.cfl,
        params=params,
        deep_temp_c=deep_temp,
        include_surface_velocity=True,
    )
    spin_s = time.perf_counter() - t_spin0

    # Load WOA23 1-deg annual SST and match nearest observation to each wet HEALPix cell.
    w_lat, w_lon, w_sst = load_woa23_surface_sst(args.woa23)
    w_tree = cKDTree(_latlon_to_xyz(w_lat, w_lon))
    wet_xyz = _latlon_to_xyz(lat_deg, lon_deg)
    dists, idx = w_tree.query(wet_xyz)
    valid = dists < 0.05  # within ~320 km of a WOA23 ocean point

    obs_sst = w_sst[idx[valid]]
    mod_sst = state.sst_c[valid]
    eq_sst = sst_eq[valid]

    diff_mod = mod_sst - obs_sst
    diff_eq = eq_sst - obs_sst
    # Zonal-anomaly metrics isolate 2D ocean transport skill from the 1D latitude curve.
    obs_anom = obs_sst - eq_sst
    mod_anom = mod_sst - eq_sst
    anom_rmse = float(np.sqrt(np.mean((mod_anom - obs_anom) ** 2)))
    anom_corr = float(np.corrcoef(mod_anom, obs_anom)[0, 1]) if np.std(mod_anom) > 1e-9 else 0.0
    speed = np.hypot(state.u_east, state.u_north)

    # Secondary: coastline match (ocean-mask IoU between ETOPO HEALPix mask and WOA23 1-deg ocean mask).
    all_lat = np.degrees(grid.lat_rad)
    all_lon = ((np.degrees(grid.lon_rad) + 180.0) % 360.0) - 180.0
    all_d, _ = w_tree.query(_latlon_to_xyz(all_lat, all_lon))
    woa_ocean = all_d < 0.02  # ~127 km
    inter = int(np.count_nonzero(is_ocean & woa_ocean))
    union = int(np.count_nonzero(is_ocean | woa_ocean))
    coastline_iou = float(inter / union) if union > 0 else 0.0

    # Secondary: OSCAR surface-current comparison (uses reconstructed surface velocity = layer mean + Ekman).
    surf_e = state.u_surf_east if state.u_surf_east is not None else state.u_east
    surf_n = state.u_surf_north if state.u_surf_north is not None else state.u_north
    oscar_metrics = None
    if args.oscar is not None and args.oscar.exists():
        o_lat, o_lon, o_u, o_v = load_oscar_surface_currents(args.oscar)
        o_tree = cKDTree(_latlon_to_xyz(o_lat, o_lon))
        od, oidx = o_tree.query(wet_xyz)
        oval = od < 0.05
        if oval.any():
            mu, mv = surf_e[oval], surf_n[oval]
            ou, ov = o_u[oidx[oval]], o_v[oidx[oval]]
            vec_rmse = float(np.sqrt(np.mean((mu - ou) ** 2 + (mv - ov) ** 2)))
            spd_corr = float(np.corrcoef(np.hypot(mu, mv), np.hypot(ou, ov))[0, 1])
            u_corr = float(np.corrcoef(mu, ou)[0, 1])
            v_corr = float(np.corrcoef(mv, ov)[0, 1])
            oscar_metrics = {
                "matched_cells": int(np.count_nonzero(oval)),
                "vector_rmse_m_s": vec_rmse,
                "speed_corr": spd_corr,
                "u_corr": u_corr,
                "v_corr": v_corr,
                "obs_speed_mean_m_s": float(np.mean(np.hypot(ou, ov))),
                "mod_speed_mean_m_s": float(np.mean(np.hypot(mu, mv))),
            }

    summary = {
        "backend": ocean.backend_name(),
        "nside": args.nside,
        "days": args.days,
        "gravity_m_s2": args.gravity,
        "upper_depth_m": args.upper_depth,
        "n_wet": mesh.n_wet,
        "n_faces": mesh.n_faces,
        "n_land_edges_dropped": mesh.n_land_edges_dropped,
        "coastline_ocean_iou": coastline_iou,
        "spinup_wall_s": round(spin_s, 3),
        "total_wall_s": round(time.perf_counter() - t0, 3),
        "eta_min_m": float(np.min(state.eta_m)),
        "eta_max_m": float(np.max(state.eta_m)),
        "eta_std_m": float(np.std(state.eta_m)),
        "speed_mean_m_s": float(np.mean(speed)),
        "speed_p95_m_s": float(np.percentile(speed, 95)),
        "speed_max_m_s": float(np.max(speed)),
        "matched_cells": int(np.count_nonzero(valid)),
        "sst_rmse_model_c": float(np.sqrt(np.mean(diff_mod ** 2))),
        "sst_rmse_zonal_eq_c": float(np.sqrt(np.mean(diff_eq ** 2))),
        "sst_bias_model_c": float(np.mean(diff_mod)),
        "sst_corr_model": float(np.corrcoef(mod_sst, obs_sst)[0, 1]),
        "sst_zonal_anomaly_rmse_c": anom_rmse,
        "sst_zonal_anomaly_corr": anom_corr,
        "oscar_currents": oscar_metrics,
        "north_atlantic_west_minus_east_c": {
            "model": _boundary_temp_diff(lon_deg[valid], lat_deg[valid], mod_sst, 30.0, 45.0, (-80.0, -55.0), (-25.0, -5.0)),
            "woa23": _boundary_temp_diff(lon_deg[valid], lat_deg[valid], obs_sst, 30.0, 45.0, (-80.0, -55.0), (-25.0, -5.0)),
        },
        "south_pacific_west_minus_east_c": {
            "model": _boundary_temp_diff(lon_deg[valid], lat_deg[valid], mod_sst, -35.0, -15.0, (150.0, 175.0), (-90.0, -70.0)),
            "woa23": _boundary_temp_diff(lon_deg[valid], lat_deg[valid], obs_sst, -35.0, -15.0, (150.0, 175.0), (-90.0, -70.0)),
        },
    }
    text = json.dumps(summary, indent=2)
    print(text)
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text + "\n")


if __name__ == "__main__":
    main()
