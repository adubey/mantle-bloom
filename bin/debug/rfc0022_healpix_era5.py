#!/usr/bin/env python3
"""Matched Earth-ocean-mask ERA5 scorecard for the HEALPix G1 diagnostic (#1085).

Usage: backend/.venv/bin/python bin/debug/rfc0022_healpix_era5.py --reference ERA5.json --out analysis/issue1085/healpix-era5.json
Uses #1078's gridded six-hourly smoothed ERA5 reference, nearest-sampled to equal-area
HEALPix nside 128. Terrain is flat; seasonal temperature is an idealized land/ocean proxy.
Both model and reference use the same sampled ocean mask and equal-area band weighting.
"""
import argparse
import base64
import hashlib
import json
from pathlib import Path
import sys
import zlib

import numpy as np
import mantle_bloom_rust as rust

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend'))
from app import healpix_grid  # noqa: E402
from app.hydroclimate import fluid_dynamics_healpix as fdh  # noqa: E402

SHA = '6133559d93f868dd0e17c499fddf82f03d9c29493bab3f661bcce8309eeb76c8'


def unpack(item, shape):
    raw = zlib.decompress(base64.b64decode(item['data']))
    if hashlib.sha256(raw).hexdigest() != item['sha256']:
        raise ValueError('gridded reference checksum mismatch')
    return np.frombuffer(raw, dtype='<f4').reshape(shape)


def sample(field, grid):
    lon_index = np.rint(np.degrees(grid.lon_rad) / 1.5).astype(int) % 240
    lat_index = np.clip(np.rint((np.degrees(grid.lat_rad) + 90) / 1.5).astype(int), 0, 120)
    return field[lon_index, lat_index]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--reference', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    raw = args.reference.read_bytes()
    if hashlib.sha256(raw).hexdigest() != SHA:
        raise ValueError('unexpected reference checksum')
    ref = json.loads(raw)
    shape = tuple(ref['grid']['shape_lon_lat'])
    packed = base64.b64decode(ref['grid']['ocean_mask_packbits_base64'])
    if hashlib.sha256(packed).hexdigest() != ref['provenance']['packed_ocean_mask_sha256']:
        raise ValueError('mask checksum mismatch')
    ocean_nodes = np.unpackbits(np.frombuffer(packed, dtype=np.uint8), bitorder='little')[:np.prod(shape)].reshape(shape).astype(bool)
    grid = healpix_grid.build(128)
    coarse = healpix_grid.build(32)
    ocean = sample(ocean_nodes, grid)
    coarse_land = np.ascontiguousarray((~sample(ocean_nodes, coarse)).astype(float))
    for _ in range(100):
        coarse_land = fdh.grid_noise_filter(coarse_land, coarse, 0.5)
    smooth_land = coarse_land[coarse.ang2pix(grid.lon_rad, grid.lat_rad)]
    z = np.ascontiguousarray(grid.world_xyz[:, 2])
    _, inverse = np.unique(np.round(z, 12), return_inverse=True)
    counts = np.bincount(inverse)
    zonal = np.bincount(inverse, weights=smooth_land) / counts
    basis = np.ascontiguousarray(z * (smooth_land - zonal[inverse]))
    cd = np.ascontiguousarray((0.4 / np.log(10.0 / np.where(ocean, 0.0002, 0.03))) ** 2)
    lon = grid.lon_rad
    east = np.column_stack((-np.sin(lon), np.cos(lon), np.zeros_like(lon)))
    rc = np.ascontiguousarray(np.sum(grid.east * east, axis=1))
    rs = np.ascontiguousarray(np.sum(grid.north * east, axis=1))
    alat = np.abs(np.degrees(grid.lat_rad))
    eddy = np.ascontiguousarray(1.5 + 3.5*np.exp(-0.5*((alat-52)/14)**2) + 4*np.exp(-0.5*((alat-85)/13)**2))
    zeros = np.zeros_like(z)
    results = {}
    for name, dec in (('January', -0.409), ('April', 0.0), ('July', 0.409), ('October', 0.0)):
        pressure = rust.healpix_probe_pressure(basis, z, dec)
        px, py = fdh.gradient(pressure, grid)
        u, v, scalar, residual = rust.healpix_probe_balance(px, py, z, cd, rc, rs, eddy, zeros, zeros, zeros)
        fields = ref['seasons'][name]['gridded_fields']
        ru, rv, re = (sample(unpack(fields[key], shape), grid) for key in ('u_mean_m_s','v_mean_m_s','scalar_speed_mean_m_s'))
        bands = []
        lat = np.degrees(grid.lat_rad)
        for lo in range(-90, 90, 10):
            mask = ocean & (lat >= lo) & (lat < lo + 10)
            if not mask.any(): continue
            mu, mv, eu, ev, ms, es = (float(np.mean(a[mask])) for a in (u,v,ru,rv,scalar,re))
            bands.append({'latitude_deg':[lo,lo+10], 'cells':int(mask.sum()), 'model_u_m_s':mu, 'model_v_m_s':mv,
                          'era5_u_m_s':eu, 'era5_v_m_s':ev, 'model_vector_m_s':float(np.hypot(mu,mv)),
                          'era5_vector_m_s':float(np.hypot(eu,ev)), 'model_scalar_m_s':ms, 'era5_scalar_m_s':es})
        results[name] = {'drag_residual':residual,'bands':bands}
    result={'reference_sha256':SHA,'nside':128,'source':__doc__,
            'thermal_forcing':'200 K scale times sin(declination) times sin(latitude) times smoothed land anomaly; HEALPix nside32 100 neighbor passes; flat terrain.',
            'seasons':results}
    args.out.parent.mkdir(parents=True,exist_ok=True)
    args.out.write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')


if __name__ == '__main__':
    main()
