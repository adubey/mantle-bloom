#!/usr/bin/env python3
"""Standalone RFC 0022 HEALPix G1 wind diagnostic.

Usage: backend/.venv/bin/python bin/debug/rfc0022_healpix_g1.py --out analysis/issue1085/healpix-g1.json
Static synthetic geography; no world seeds or tectonic timesteps. Python orchestration and
existing native HEALPix gradients are measured together, not a fused Rust wind solver.
"""
import argparse
import json
from pathlib import Path
import statistics
import sys
import time

import numpy as np
from scipy.special import i0

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend'))
from app import healpix_grid  # noqa: E402
from app.hydroclimate import fluid_dynamics_healpix as fdh  # noqa: E402


def gaussian(x, center, width):
    return np.exp(-0.5 * ((x - center) / width) ** 2)


def pressure_field(x, sinlat, declination, gamma=100.0):
    continent = np.exp((x - 1.0) / 0.35)
    zonal_continent = np.exp(-1.0 / 0.35) * i0(np.sqrt(np.maximum(1.0 - sinlat**2, 0.0)) / 0.35)
    thermal = 200.0 * np.sin(declination) * sinlat * (continent - zonal_continent)
    pair = lambda center, width: gaussian(sinlat, np.sin(center), width) + gaussian(sinlat, -np.sin(center), width)
    return (101300.0 - 468.75 * gaussian(sinlat, np.sin(0.25 * declination), 0.24)
            + 975.0 * pair(np.radians(30), 0.18) - 656.25 * pair(np.radians(60), 0.12)
            + 187.5 * pair(np.radians(88), 0.04) - gamma * thermal)


def gradient_diagnostic(grid, declination, gamma=100.0):
    xyz = grid.world_xyz
    x, z = xyz[:, 0], xyz[:, 2]
    epsilon = 1e-5
    dx = (pressure_field(x + epsilon, z, declination, gamma) - pressure_field(x - epsilon, z, declination, gamma)) / (2 * epsilon)
    dz = (pressure_field(x, z + epsilon, declination, gamma) - pressure_field(x, z - epsilon, declination, gamma)) / (2 * epsilon)
    analytic = np.column_stack((dx, np.zeros_like(dx), dz)) / healpix_grid.PLANET_RADIUS_M
    analytic -= np.sum(analytic * xyz, axis=1)[:, None] * xyz
    ge, gn = fdh.gradient(np.ascontiguousarray(pressure_field(x, z, declination, gamma)), grid)
    native = ge[:, None] * grid.east + gn[:, None] * grid.north
    error = np.linalg.norm(native - analytic, axis=1)
    norm = float(np.sqrt(np.mean(np.sum(analytic * analytic, axis=1))))
    polar = np.abs(grid.lat_rad) >= np.radians(75.0)
    return {'global_rms_normalized': float(np.sqrt(np.mean(error**2)) / norm),
            'polar_rms_normalized': float(np.sqrt(np.mean(error[polar]**2)) / norm),
            'polar_max_abs_pa_per_m': float(np.max(error[polar]))}


def season(grid, declination, gamma=100.0):
    lat = grid.lat_rad
    lon = (grid.lon_rad + np.pi) % (2 * np.pi) - np.pi
    sinlat = np.sin(lat)
    continent = np.exp((grid.world_xyz[:, 0] - 1.0) / 0.35)
    is_land = continent > 0.35
    pressure = pressure_field(grid.world_xyz[:, 0], sinlat, declination, gamma)
    px, py = fdh.gradient(np.ascontiguousarray(pressure), grid)
    f = 2 * 7.2921e-5 * sinlat
    z0 = np.where(is_land, 0.03, 0.0002)
    cd = (0.4 / np.log(10.0 / z0)) ** 2
    force = np.hypot(px, py) / 1.2
    speed = force / np.hypot(f, 2e-5)
    for _ in range(12):
        drag = 2e-5 + cd * speed / 1000.0
        norm = np.hypot(f, drag)
        speed = np.maximum(speed - (speed * norm - force) / (norm + speed * drag * cd / 1000.0 / norm), 0.0)
    drag = 2e-5 + cd * speed / 1000.0
    residual = np.max(np.abs(speed * np.hypot(f, drag) - force) / np.maximum(force, 1e-12))
    den = 1.2 * (f*f + drag*drag)
    u = -(drag*px + f*py) / den
    v = -(drag*py - f*px) / den
    # Geographic components are reconstructed from the grid's tangent basis, which changes
    # orientation near the poles, so band and coast metrics have a consistent meaning.
    vel = u[:, None] * grid.east + v[:, None] * grid.north
    east = np.column_stack((-np.sin(lon), np.cos(lon), np.zeros_like(lon)))
    north = np.cross(grid.world_xyz, east)
    ug = np.sum(vel * east, axis=1)
    vg = np.sum(vel * north, axis=1)
    eddy = 1.5 + 3.5 * gaussian(np.abs(np.degrees(lat)), 52.0, 14.0) + 4.0 * gaussian(np.abs(np.degrees(lat)), 85.0, 13.0)
    eff = np.hypot(np.hypot(u, v), eddy)
    return ug, vg, eff, is_land, float(residual), pressure


def ridge_diagnostic(grid):
    lat = grid.lat_rad
    lon = (grid.lon_rad + np.pi) % (2 * np.pi) - np.pi
    east = np.column_stack((-np.sin(lon), np.cos(lon), np.zeros_like(lon)))
    base = 8.0 * east
    du = np.sum(base * grid.east, axis=1)
    dv = np.sum(base * grid.north, axis=1)
    results = {}
    for peak in (300.0, 3000.0):
        terrain = peak * np.exp((np.cos(lat) * np.cos(lon) - 1.0) / 0.01)
        gx, gy = fdh.gradient(np.ascontiguousarray(terrain), grid)
        slope = np.hypot(gx, gy)
        nx = np.divide(gx, slope, out=np.zeros_like(gx), where=slope > 1e-12)
        ny = np.divide(gy, slope, out=np.zeros_like(gy), where=slope > 1e-12)
        into = du * nx + dv * ny
        frac = np.clip(1.0 - 8.0 / (0.01 * np.maximum(terrain, 50.0)), 0.0, 1.0)
        change = np.where(into > 0.0, 0.85 * frac * into, 0.0)
        blocked_u, blocked_v = du - change * nx, dv - change * ny
        upstream = (np.degrees(lat) > -10) & (np.degrees(lat) < 10) & (np.degrees(lon) > -6) & (np.degrees(lon) < -1)
        results[str(int(peak))] = {'count': int(np.sum(upstream)),
            'mean_froude': float(np.mean(8.0 / (0.01 * np.maximum(terrain[upstream], 50.0)))),
            'mean_inflow_before_m_s': float(np.mean(into[upstream])),
            'mean_inflow_after_m_s': float(np.mean((blocked_u * nx + blocked_v * ny)[upstream])),
            'max_blocked_fraction': float(np.max(frac[upstream]))}
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--gamma', type=float, default=100.0)
    args = parser.parse_args()
    grids = {}
    for nside in (32, 64, 128):
        start = time.perf_counter()
        grid = healpix_grid.build(nside)
        setup = time.perf_counter() - start
        decs = (-0.409, 0.0, 0.409, 0.0)
        for dec in decs:
            season(grid, dec, args.gamma)
        durations = []
        for _ in range(3):
            start = time.perf_counter()
            winds = [season(grid, dec, args.gamma) for dec in decs]
            durations.append(time.perf_counter() - start)
        lat = np.degrees(grid.lat_rad)
        bands = {}
        for name, wind in zip(('jan', 'apr', 'jul', 'oct'), winds, strict=True):
            u, v, eff, land, residual, pressure = wind
            results = {}
            for sign, hemisphere in ((1, 'north'), (-1, 'south')):
                for lo in range(0, 90, 10):
                    mask = (sign * lat >= lo) & (sign * lat < lo + 10) & ~land
                    if np.any(mask):
                        results[f'{hemisphere}_{lo}_{lo+10}'] = float(np.mean(eff[mask]))
                for label, lo, hi in (('trade', 0, 25), ('westerly', 35, 60)):
                    mask = (sign * lat >= lo) & (sign * lat < hi) & ~land
                    results[f'{hemisphere}_{label}_u'] = float(np.mean(u[mask]))
            lowland = land & (np.abs(lat) >= 35) & (np.abs(lat) < 55)
            coast = (lat >= 20) & (lat < 40) & (np.degrees((grid.lon_rad + np.pi) % (2*np.pi) - np.pi) >= -60) & (np.degrees((grid.lon_rad + np.pi) % (2*np.pi) - np.pi) < -40)
            results['west_coast_u_m_s'] = float(np.mean(u[coast]))
            for side, sign in (('north', 1), ('south', -1)):
                equator = (sign * lat > 0) & (sign * lat <= 3) & ~land
                results[f'equator_{side}_v_m_s'] = float(np.mean(v[equator]))
            results['lowland_mean_m_s'] = float(np.mean(np.hypot(u[lowland], v[lowland])))
            results['max_drag_residual'] = residual
            results['finite'] = bool(all(np.isfinite(a).all() for a in (u, v, eff, pressure)))
            bands[name] = results
        grids[str(nside)] = {'cells': int(grid.npix), 'setup_s': setup, 'four_season_s': durations,
                             'median_four_season_s': statistics.median(durations), 'ridge': ridge_diagnostic(grid),
                             'gradient': {str(d): gradient_diagnostic(grid, d, args.gamma) for d in (-0.409, 0.0, 0.409)},
                             'seasons': bands}
        print(f'nside {nside}: {grid.npix} cells, median {statistics.median(durations):.3f}s', flush=True)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps({'description': __doc__, 'gamma_pa_per_k': args.gamma, 'grids': grids}, indent=2) + '\n')


if __name__ == '__main__':
    main()
