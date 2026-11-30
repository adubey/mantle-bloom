#!/usr/bin/env python3
"""Compare two W1 thermal-low sensitivities on one synthetic HEALPix continent.

Usage: backend/.venv/bin/python bin/debug/rfc0022_healpix_monsoon.py --out analysis/issue1085/monsoon-sensitivity.json
No saves, tectonic steps or held-out world seeds are used.
"""
import argparse
import json
from pathlib import Path
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend'))
from app import healpix_grid  # noqa: E402
from rfc0022_healpix_g1 import pressure_field, season  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    grid = healpix_grid.build(128)
    lat = np.degrees(grid.lat_rad)
    lon = (np.degrees(grid.lon_rad) + 180) % 360 - 180
    coast = (lat >= 20) & (lat < 40) & (lon >= -60) & (lon < -40)
    result = {}
    for gamma in (70.0, 100.0):
        winds = [season(grid, dec, gamma) for dec in (-0.409, 0.0, 0.409, 0.0)]
        winter, summer = winds[0], winds[2]
        band_means = []
        for _, _, eff, land, _, _ in winds:
            for sign in (1, -1):
                for lo in range(0, 90, 10):
                    mask = (sign*lat >= lo) & (sign*lat < lo+10) & ~land
                    if mask.any():
                        band_means.append(float(np.mean(eff[mask])))
        lowland = winter[3] & (np.abs(lat) >= 35) & (np.abs(lat) < 55)
        result[str(int(gamma))] = {
            'winter_u': float(np.mean(winter[0][coast])), 'summer_u': float(np.mean(summer[0][coast])),
            'fraction_both': float(np.mean((winter[0][coast] < 0) & (summer[0][coast] > 0))),
            'ocean_band_min': min(band_means), 'ocean_band_max': max(band_means),
            'ocean_bands_outside': sum(not 4 <= value <= 12 for value in band_means),
            'land_mean': float(np.mean(np.hypot(winter[0][lowland], winter[1][lowland]))),
            'thermal_max_pa': float(np.max(np.abs(pressure_field(grid.world_xyz[:, 0], grid.world_xyz[:, 2], 0.409, gamma)
                                                   - pressure_field(grid.world_xyz[:, 0], grid.world_xyz[:, 2], 0.409, 0.0)))),
        }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
