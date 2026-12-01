#!/usr/bin/env python3
"""Validate the G3 transect sampler against G2's ridge and flat controls.

Usage: backend/.venv/bin/python bin/debug/rfc0022_g3_scorecard.py --out analysis/issue1093/scorecard.json
"""
import argparse
import json
from pathlib import Path

import numpy as np

from rfc0022_g3_worlds import _transect_metrics, build, build_transport_faces, prepare_dual
from rfc0022_ridge import ridge_run, solver_for
from rfc0022_runtime import SOLSTICES


def scorecard(grid, terrain, land, rain, flat):
    wind = np.cross([0, 0, 10], grid.world_xyz)
    anchors = build(32)
    return {
        "ridge": _transect_metrics(grid, terrain, land, wind, rain, anchors=anchors, flat_rain=flat),
        "flat_at_ridge_transects": _transect_metrics(grid, terrain, land, wind, flat, anchors=anchors, flat_rain=flat),
        "flat_eligibility": _transect_metrics(grid, np.zeros_like(terrain), land, wind, flat, anchors=anchors),
    }


def fixture(wind_nside, moisture_nside):
    wind_grid, grid = build(wind_nside), build(moisture_nside)
    faces = build_transport_faces(moisture_nside)
    solve = solver_for(grid, faces, prepare_dual(grid, faces), np.cross([0, 0, 10], grid.world_xyz),
                       wind_nside, mvp=True)
    return {name: ridge_run(wind_grid, solve, zonal, False, SOLSTICES, scorecard=scorecard)
            for name, zonal in (("zonal", True), ("finite", False))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    evidence = {str(density): fixture(wind, moisture)
                for density, wind, moisture in ((1, 32, 32), (4, 128, 64))}
    args.out.write_text(json.dumps(evidence, indent=2, allow_nan=False) + "\n")


if __name__ == "__main__":
    main()
