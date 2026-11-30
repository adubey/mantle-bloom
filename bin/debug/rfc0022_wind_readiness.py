#!/usr/bin/env python3
"""Run RFC 0022 G1's static Rust seasonal-wind diagnostic on a synthetic Earth grid.

Usage from the repository root after `./bin/setup.sh`:
    backend/.venv/bin/python bin/debug/rfc0022_wind_readiness.py --out analysis/issue1083/wind-readiness.json
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import statistics
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from app.hydroclimate import _climate_rust  # noqa: E402


def run(repetitions: int) -> dict:
    height, width = 360, 720
    lat = 90.0 - (np.arange(height) + 0.5) * 180.0 / height
    lon = -180.0 + (np.arange(width) + 0.5) * 360.0 / width
    lat_grid = np.broadcast_to(lat[:, None], (height, width))
    lon_grid = np.broadcast_to(lon[None, :], (height, width))
    # Two broad continents make the seasonal thermal-low signal and zonal mean subtraction
    # reproducible without consulting any held-out world or external reference data.
    ocean = ~(((np.abs(lon_grid) < 65.0) & (np.abs(lat_grid) < 55.0))
              | ((lon_grid > 100.0) & (lon_grid < 155.0) & (np.abs(lat_grid) < 35.0)))
    elevation = np.zeros((height, width), dtype=np.float64)
    elevation += np.where((np.abs(lon_grid + 20.0) < 5.0) & (np.abs(lat_grid) < 50.0), 2800.0, 0.0)
    base_temp = 25.0 - 0.55 * np.abs(lat_grid)
    declinations = (-0.409, 0.0, 0.409, 0.0)
    durations = []
    last = None
    with ThreadPoolExecutor(max_workers=4) as pool:
        for _ in range(repetitions):
            inputs = []
            for declination in declinations:
                seasonal_response = np.sin(np.radians(lat_grid)) * np.sin(declination)
                land_temp = base_temp + np.where(ocean, 0.0, 30.0 * seasonal_response)
                ocean_temp = base_temp + 4.5 * seasonal_response
                surface_temp = np.where(ocean, ocean_temp, land_temp)
                inputs.append((lat, elevation, surface_temp, ocean, declination))
            start = time.perf_counter()
            last = list(pool.map(lambda fields: _climate_rust.compute_seasonal_winds(*fields), inputs))
            durations.append(time.perf_counter() - start)
    assert last is not None

    def mean_speed(tier, mask):
        return float(np.mean(np.hypot(tier[0][mask], tier[1][mask])))

    trade = (lat[:, None] > 10.0) & (lat[:, None] < 25.0) & ocean
    westerlies = (lat[:, None] > 35.0) & (lat[:, None] < 55.0) & ocean
    lowland = (lat[:, None] > 35.0) & (lat[:, None] < 55.0) & ~ocean & (elevation < 500.0)
    all_ocean_u_eff = np.concatenate([s[2][ocean] for s in last])
    lowland_speeds = np.hypot(last[1][0][lowland], last[1][1][lowland])
    tropical_min_lats = []
    for s in last:
        tropical_rows = np.abs(lat) < 25.0
        tropical_min_lats.append(float(lat[tropical_rows][np.argmin(np.mean(s[3][tropical_rows], axis=1))]))
    return {
        "grid": [height, width],
        "repetitions": repetitions,
        "runtime_s_median_four_seasons": statistics.median(durations),
        "runtime_s_samples": durations,
        "north_tropical_easterly_u_m_s": mean_speed(last[1], trade),
        "north_midlatitude_westerly_u_m_s": mean_speed(last[1], westerlies),
        "lowland_midlatitude_speed_m_s": {
            "mean": float(np.mean(lowland_speeds)),
            "median": float(np.median(lowland_speeds)),
            "p10_p90": [float(x) for x in np.percentile(lowland_speeds, [10, 90])],
        },
        "ocean_u_eff_m_s": {
            "range": [float(np.min(all_ocean_u_eff)), float(np.max(all_ocean_u_eff))],
            "mean": float(np.mean(all_ocean_u_eff)),
            "p10_p50_p90": [float(x) for x in np.percentile(all_ocean_u_eff, [10, 50, 90])],
        },
        "itcz_pressure_min_lat_deg": tropical_min_lats,
        "max_drag_residual": max(s[4] for s in last),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repetitions", type=int, default=3)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    result = run(args.repetitions)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
