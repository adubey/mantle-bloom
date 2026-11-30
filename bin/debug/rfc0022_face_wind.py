#!/usr/bin/env python3
"""Measure HEALPix edge-wind interpolation on analytic and G1 winds (#1088).

Usage: backend/.venv/bin/python bin/debug/rfc0022_face_wind.py --out analysis/issue1088/face-wind.json
No world, seed, or held-out evaluation input is used. Geometry and wind inputs are
prepared outside the timed projection. Run without other heavy workloads.
"""
import argparse
import json
from pathlib import Path
import statistics
import sys
import time

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend'))
from app.healpix_faces import build_transport_faces, face_normal_wind, prepare_face_wind, project_face_wind_rs  # noqa: E402
from app.healpix_grid import build  # noqa: E402
from rfc0022_healpix_g1 import season  # noqa: E402


def components(grid, vector):
    return np.sum(vector * grid.east, axis=1), np.sum(vector * grid.north, axis=1)


def analytic_vectors(position, axis):
    return (np.cross(axis, position), axis - np.sum(position * axis, axis=1)[:, None] * position)


def measure_projection(projection, inputs, expected):
    error = max(float(abs(projection.apply(*pair) - reference).max())
                for pair, reference in zip(inputs, expected, strict=True))
    durations = []
    for _ in range(10):
        start = time.perf_counter()
        [projection.apply(*pair) for pair in inputs]
        durations.append(time.perf_counter() - start)
    return {"samples_s": durations, "median_s": statistics.median(durations), "max_parity_error_m_s": error}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', required=True, type=Path)
    args = parser.parse_args()
    if project_face_wind_rs is None:
        raise RuntimeError("build the native face projection with ./bin/setup.sh --backend-only")
    axis = np.array([0.3, -0.4, 0.7])
    results = {}
    for nside in (32, 64, 128):
        grid = build(nside)
        faces = build_transport_faces(nside)
        exceptional = (~grid.neighbour_valid).any(axis=1)
        masks = {'all': np.ones(len(faces.cell_i), dtype=bool),
                 'polar': np.abs(faces.midpoint_xyz[:, 2]) >= np.sin(np.radians(75)),
                 'exceptional': exceptional[faces.cell_i] | exceptional[faces.cell_j]}
        metrics = {}
        for name, center, edge in zip(('rotation', 'gradient'), analytic_vectors(grid.world_xyz, axis),
                                       analytic_vectors(faces.midpoint_xyz, axis), strict=True):
            east, north = components(grid, center)
            actual = face_normal_wind(faces, grid.world_xyz, grid.east, grid.north, east, north)
            error = actual - np.sum(edge * faces.normal_xyz, axis=1)
            metrics[name] = {label: {'count': int(mask.sum()), 'rms_m_s': float(np.sqrt(np.mean(error[mask]**2))),
                                     'max_abs_m_s': float(np.max(np.abs(error[mask])))}
                             for label, mask in masks.items()}
        lon = grid.lon_rad
        geo_east = np.column_stack((-np.sin(lon), np.cos(lon), np.zeros_like(lon)))
        geo_north = np.cross(grid.world_xyz, geo_east)
        inputs = []
        for declination in (-0.409, 0.0, 0.409, 0.0):
            u, v, *_ = season(grid, declination)
            inputs.append(components(grid, u[:, None] * geo_east + v[:, None] * geo_north))
        def project_all():
            return [face_normal_wind(faces, grid.world_xyz, grid.east, grid.north, u, v) for u, v in inputs]
        project_all()
        samples = []
        for _ in range(10):
            start = time.perf_counter()
            output = project_all()
            samples.append(time.perf_counter() - start)
        assert all(np.isfinite(field).all() for field in output)
        results[str(nside)] = {'cells': int(grid.npix), 'edges': len(faces.cell_i), 'analytic': metrics,
                               'g1_four_season_projection_s': samples, 'median_s': statistics.median(samples)}
        start = time.perf_counter()
        projection = prepare_face_wind(faces, grid.world_xyz, grid.east, grid.north)
        setup_s = time.perf_counter() - start
        native = measure_projection(projection, inputs, output)
        results[str(nside)]["native_projection"] = {"weight_setup_s": setup_s, **native}
        print(f'nside={nside} NumPy median={statistics.median(samples):.6f}s '
              f'native median={native["median_s"]:.6f}s', flush=True)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps({'axis_m_s': axis.tolist(), 'warmups': 1, 'results': results}, indent=2) + '\n')


if __name__ == '__main__':
    main()
