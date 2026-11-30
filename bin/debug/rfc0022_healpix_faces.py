#!/usr/bin/env python3
"""Report RFC 0022 HEALPix shared-edge topology at each climate density.

Usage: backend/.venv/bin/python bin/debug/rfc0022_healpix_faces.py
Uses synthetic grid geometry only; no saved worlds or G3 seeds.
"""
from pathlib import Path
import sys
import time

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend'))
from app.healpix_faces import build_transport_faces  # noqa: E402


def main():
    for nside in (32, 64, 128):
        start = time.perf_counter()
        faces = build_transport_faces(nside)
        degrees = np.bincount(np.r_[faces.cell_i, faces.cell_j], minlength=12 * nside**2)
        assert np.all(degrees == 4)
        assert np.all(faces.length_m > 0) and np.all(faces.distance_m > 0)
        print(f'nside={nside} cells={len(degrees)} edges={len(faces.cell_i)} '
              f'length_m=[{faces.length_m.min():.3f},{faces.length_m.max():.3f}] '
              f'build_s={time.perf_counter()-start:.3f}', flush=True)


if __name__ == '__main__':
    main()
