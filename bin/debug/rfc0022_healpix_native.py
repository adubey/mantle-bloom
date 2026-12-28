#!/usr/bin/env python3
"""Compare native HEALPix G1 pressure and drag kernels with the NumPy oracle.

Run: backend/.venv/bin/python bin/debug/rfc0022_healpix_native.py --out analysis/issue1085/healpix-native.json
Grid construction and static geometry setup are excluded; all four seasonal pressure,
existing native HEALPix gradients, drag, blocking and output allocations are included in timings.
Terrain gradients and local relief are precomputed as static geometry, outside timing.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from experiment_threads import EXPERIMENT_WORKERS
import json
from pathlib import Path
import statistics
import sys
import time

import numpy as np
from scipy.special import i0
import mantle_bloom_rust as rust

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend'))
from app import healpix_grid  # noqa: E402
from app.hydroclimate import fluid_dynamics_healpix as fdh  # noqa: E402
from rfc0022_healpix_g1 import season  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    grid = healpix_grid.build(128)
    x = np.ascontiguousarray(grid.world_xyz[:, 0])
    z = np.ascontiguousarray(grid.world_xyz[:, 2])
    lon = grid.lon_rad
    zonal = np.exp(-1.0 / 0.35) * i0(np.sqrt(np.maximum(1.0 - z*z, 0.0)) / 0.35)
    thermal_basis = np.ascontiguousarray(z * (np.exp((x - 1.0) / 0.35) - zonal))
    land = np.exp((x - 1.0) / 0.35) > 0.35
    cd = np.ascontiguousarray((0.4 / np.log(10.0 / np.where(land, 0.03, 0.0002))) ** 2)
    geo_e = np.column_stack((-np.sin(lon), np.cos(lon), np.zeros_like(lon)))
    rot_c = np.ascontiguousarray(np.sum(grid.east * geo_e, axis=1))
    rot_s = np.ascontiguousarray(np.sum(grid.north * geo_e, axis=1))
    alat = np.abs(np.degrees(grid.lat_rad))
    eddy = np.ascontiguousarray(1.5 + 3.5*np.exp(-0.5*((alat-52.0)/14.0)**2) + 4*np.exp(-0.5*((alat-85.0)/13.0)**2))
    zeros = np.zeros_like(x)
    terrain = np.ascontiguousarray(3000.0 * np.exp((x - 1.0) / 0.01))
    tx, ty = fdh.gradient(terrain, grid)
    tx, ty = np.ascontiguousarray(tx), np.ascontiguousarray(ty)
    decs = (-0.409, 0.0, 0.409, 0.0)
    def native(dec, with_terrain=False):
        p = rust.healpix_probe_pressure(thermal_basis, z, dec)
        px, py = fdh.gradient(p, grid)
        u, v, eff, residual = rust.healpix_probe_balance(px, py, z, cd, rot_c, rot_s, eddy,
                                                         terrain if with_terrain else zeros,
                                                         tx if with_terrain else zeros,
                                                         ty if with_terrain else zeros)
        return u, v, eff, residual, p
    errors = []
    for dec in decs:
        nu, nv, ne, nr, npres = native(dec)
        pu, pv, pe, _, pr, pp = season(grid, dec)
        tu, tv, te, _, _ = native(dec, True)
        local_u = pu * rot_c - pv * rot_s
        local_v = pu * rot_s + pv * rot_c
        speed = np.hypot(local_u, local_v)
        slope = np.hypot(tx, ty)
        nx = np.divide(tx, slope, out=np.zeros_like(tx), where=slope > 1e-12)
        ny = np.divide(ty, slope, out=np.zeros_like(ty), where=slope > 1e-12)
        into = local_u * nx + local_v * ny
        blocked = np.clip(1 - speed / (0.01 * np.maximum(terrain, 50)), 0, 1)
        removal = np.where(into > 0, 0.85 * blocked * into, 0)
        local_u -= removal * nx
        local_v -= removal * ny
        expected_u = local_u * rot_c + local_v * rot_s
        expected_v = -local_u * rot_s + local_v * rot_c
        errors.append({'blocked_u_max_abs_m_s': float(np.max(np.abs(tu-expected_u))),
                       'blocked_v_max_abs_m_s': float(np.max(np.abs(tv-expected_v))),
                       'blocked_eff_max_abs_m_s': float(np.max(np.abs(te-np.hypot(np.hypot(local_u, local_v), eddy)))),'pressure_max_abs_pa': float(np.max(np.abs(npres-pp))),
                       'u_max_abs_m_s': float(np.max(np.abs(nu-pu))),
                       'v_max_abs_m_s': float(np.max(np.abs(nv-pv))),
                       'effective_max_abs_m_s': float(np.max(np.abs(ne-pe))),
                       'native_residual': nr, 'oracle_residual': pr})
    samples = []
    with ThreadPoolExecutor(max_workers=EXPERIMENT_WORKERS) as pool:
        for _ in range(2): list(pool.map(lambda d: native(d, True), decs))
        for _ in range(20):
            start = time.perf_counter()
            list(pool.map(lambda d: native(d, True), decs))
            samples.append(time.perf_counter()-start)
    result={'nside':128, 'cells':int(grid.npix), 'warmups':2, 'times_s':samples,
            'median_s':statistics.median(samples), 'min_s':min(samples), 'max_s':max(samples),
            'parity':errors, 'description':__doc__}
    args.out.parent.mkdir(parents=True,exist_ok=True)
    args.out.write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps(result,indent=2))


if __name__ == '__main__':
    main()
