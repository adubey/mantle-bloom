#!/usr/bin/env python3
"""Isolated ocean spin-up timing and state hash, against any checkout's backend (#1288).

The mesh, wind and temperatures are deterministic, so two checkouts can be compared directly.
Without `--tidal-indices` the benchmark never touches a tidal API, so it runs on a backend that
predates it.

    python bin/debug/tidal_ocean_benchmark.py --backend-root <tree>/backend --out base.json
    python bin/debug/tidal_ocean_benchmark.py --backend-root backend --tidal-indices 1 256 --out cur.json
    python bin/debug/tidal_ocean_benchmark.py --compare base.json cur.json
"""
from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import statistics
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

from backend_origin import select_backend  # noqa: E402

NSIDE = 16
DAYS = 180.0
CFL = 0.35


def _fixture():
    """A banded, ocean-dominated nside-16 world with shelves, basins and zonal winds."""
    from app import healpix_grid
    from app.hydroclimate import ocean

    grid = healpix_grid.build(NSIDE)
    lat, lon = grid.lat_rad, grid.lon_rad
    wet = ~((np.cos(2.0 * lon) > 0.55) & (np.abs(lat) < np.radians(60.0)))
    depth = np.where(wet, 40.0 + 260.0 * (0.5 + 0.5 * np.sin(3.0 * lon) * np.cos(2.0 * lat)), 0.0)
    mesh = ocean.build_ocean_mesh(NSIDE, wet, depth_m=depth, omega_rad_s=7.2921e-5,
                                  planet_radius_m=6_371_000.0)
    la = mesh.lat_rad
    wind_e = -7.0 * np.cos(3.0 * la)
    wind_n = 1.5 * np.sin(2.0 * mesh.lon_rad) * np.cos(la)
    sst_eq = -1.0 + 29.0 * np.cos(la) ** 2
    deep = np.maximum(-1.8, sst_eq - 9.0 * np.cos(la) ** 2)
    return mesh, wind_e, wind_n, sst_eq, deep


def _params(tidal_index: float | None):
    from app.hydroclimate import ocean

    if tidal_index is None:
        return ocean.CLIMATE_OCEAN_PARAMS
    from app import planet

    kappa = planet.TIDAL_MIXING_REFERENCE_DIFFUSIVITY_M2_S * planet.tidal_mixing_factor(tidal_index)
    return dataclasses.replace(ocean.CLIMATE_OCEAN_PARAMS, tidal_diffusivity_m2_s=kappa)


def _state_hash(state) -> str:
    digest = hashlib.sha256()
    for field in ("eta_m", "u_n", "u_east", "u_north", "sst_c", "upwelling_m_s", "divergence_s"):
        digest.update(np.ascontiguousarray(getattr(state, field)).tobytes())
    return digest.hexdigest()


def _time_path(tidal_index: float | None, warmups: int, repetitions: int) -> dict:
    from app.hydroclimate import ocean

    mesh, wind_e, wind_n, sst_eq, deep = _fixture()
    params = _params(tidal_index)
    samples, hashes = [], set()
    for i in range(warmups + repetitions):
        start = time.perf_counter()
        state = ocean.solve_ocean_spinup(mesh, wind_e, wind_n, sst_eq, days=DAYS, cfl_safety=CFL,
                                         params=params, deep_temp_c=deep, include_surface_velocity=True)
        elapsed = time.perf_counter() - start
        hashes.add(_state_hash(state))
        if i >= warmups:
            samples.append(elapsed)
    quartiles = statistics.quantiles(samples, n=4)
    median = statistics.median(samples)
    return {
        "tidal_index": tidal_index, "n_wet": mesh.n_wet, "n_faces": mesh.n_faces,
        "samples_s": samples, "median_s": median, "relative_iqr": (quartiles[2] - quartiles[0]) / median,
        "state_sha256": sorted(hashes), "mean_sst_c": float(np.average(state.sst_c, weights=mesh.area_m2)),
    }


ACTIVE_OVER_CONTROL_LIMIT = 1.15


def compare(baseline: dict, current: dict) -> dict:
    """Zero-mixing paths (Earth): identical state and |time / baseline - 1| <= max(1%, 3 IQR).
    Active paths: time <= 1.15x the current tree's own zero-mixing path (T=1)."""
    base = baseline["paths"][0]
    control = next(p for p in current["paths"] if p["tidal_index"] in (None, 1.0))
    checks, rows = {}, []
    for path in current["paths"]:
        label = f"T={path['tidal_index']}"
        if path["tidal_index"] in (None, 1.0):
            noise = max(0.01, 3 * max(base["relative_iqr"], path["relative_iqr"]))
            ratio = path["median_s"] / base["median_s"]
            checks[f"{label}_time"] = abs(ratio - 1.0) <= noise
            checks[f"{label}_state_identical"] = path["state_sha256"] == base["state_sha256"]
        else:
            noise, ratio = ACTIVE_OVER_CONTROL_LIMIT, path["median_s"] / control["median_s"]
            checks[f"{label}_time"] = ratio <= ACTIVE_OVER_CONTROL_LIMIT
        rows.append({"path": label, "ratio": ratio, "limit": noise})
    return {"checks": checks, "rows": rows, "pass": all(checks.values())}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--backend-root", type=Path)
    parser.add_argument("--tidal-indices", type=float, nargs="+", default=None)
    parser.add_argument("--warmups", type=int, default=1)
    parser.add_argument("--repetitions", type=int, default=5)
    parser.add_argument("--compare", type=Path, nargs=2, metavar=("BASELINE", "CURRENT"))
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()
    if args.compare:
        report = compare(*(json.loads(p.read_text(encoding="utf-8")) for p in args.compare))
    else:
        if args.backend_root is None:
            parser.error("--backend-root is required unless --compare is given")
        identity = select_backend(args.backend_root)
        report = {
            "issue": 1288, "nside": NSIDE, "days": DAYS, "cfl_safety": CFL, "backend": identity,
            "paths": [_time_path(t, args.warmups, args.repetitions)
                      for t in (args.tidal_indices or [None])],
        }
    text = json.dumps(report, indent=2)
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0 if report.get("pass", True) else 1


if __name__ == "__main__":
    raise SystemExit(main())
