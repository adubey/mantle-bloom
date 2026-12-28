#!/usr/bin/env python3
"""Explain the RFC 0022 G3 warm-western/cold-eastern coastal rain contrast by latitude band.

Usage:
  backend/.venv/bin/python bin/debug/rfc0022_g3_current_bands.py \
    --params analysis/issue1093/eval20-single-layer-params.json \
    --out analysis/issue1093/current-bands.json

Runs only the registered tuning seeds (#1093 keeps held-out seeds out of tuning). For each
5-degree band that the G3 scorecard matches, it reports the warm and cold coastal rain next
to the annual-mean onshore wind and SST departure over the same cells. The onshore value
reuses the scorecard's band matcher with the wind field in place of rainfall, so the
masks are identical to the scored ones. Static generated worlds; no tectonic steps.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from experiment_threads import EXPERIMENT_WORKERS

import numpy as np
from scipy.spatial import cKDTree

from rfc0022_g3_worlds import (  # noqa: E402
    KNOWN_TUNING_SEEDS, WorldExperiment, _base_params, world_module,
)

from rfc0022_climate_metrics import boundary_currents, distance_to_mask  # noqa: E402


def _onshore_wind(exp, wind_u, wind_v):
    """Annual-mean wind component toward the nearest land cell (m/s; positive is onshore)."""
    xyz = exp.xyz.reshape(-1, 3)
    _, nearest = cKDTree(exp.xyz[~exp.ocean]).query(xyz, workers=1)
    toward = exp.xyz[~exp.ocean][nearest] - xyz
    east = np.einsum("ij,ij->i", toward, exp.target_basis[0])
    north = np.einsum("ij,ij->i", toward, exp.target_basis[1])
    norm = np.hypot(east, north)
    norm[norm == 0] = 1.0
    return ((east * wind_u.ravel() + north * wind_v.ravel()) / norm).reshape(exp.shape)


def _case(world, density, params, pool):
    exp = WorldExperiment(world, density, params=params)
    tilt = np.radians(world.axial_tilt_deg)
    solstices = (-tilt, tilt)
    if params["vegetation"]:
        exp.set_lagged_recycling(exp.run(solstices, pool, capture=True)[2])
    _, maps, _, winds, (_, departure, current_v) = exp.run(solstices, pool, capture=True)
    _, _, _, (wind_u, wind_v) = exp._currents_and_sst(winds)
    land_distance = distance_to_mask(exp.xyz, ~exp.ocean)
    fields = {"rain_mm_yr": maps[0], "onshore_wind_m_s": _onshore_wind(exp, wind_u, wind_v),
              "sst_departure_c": departure, "zonal_wind_m_s": wind_u}
    grid = exp.region_grid()
    per_field = {name: boundary_currents(grid, field, departure, current_v, land_distance)
                 for name, field in fields.items()}
    bands = []
    for i, match in enumerate(per_field["rain_mm_yr"]):
        row = {"hemisphere": match["hemisphere"], "lower_latitude_deg": match["lower_latitude_deg"],
               "weight": min(match["area_fraction"])}
        for name, rows in per_field.items():
            row[name] = rows[i]["rain_mm_yr"]  # [warm western, cold eastern]
        bands.append(row)
    return {"seed": world.seed, "density": density, "bands": bands}


def _summary(cases):
    out = {}
    for low in range(20, 60, 5):
        rows = [b for c in cases for b in c["bands"] if b["lower_latitude_deg"] == low]
        if not rows:
            continue
        w = np.array([r["weight"] for r in rows])
        diff = lambda key: np.array([r[key][0] - r[key][1] for r in rows])  # noqa: E731
        out[f"{low}-{low + 5}"] = {
            "bands": len(rows), "positive_rain_contrast": int((diff("rain_mm_yr") > 0).sum()),
            "weighted_rain_contrast_mm_yr": float(np.average(diff("rain_mm_yr"), weights=w)),
            "weighted_onshore_warm_m_s": float(np.average([r["onshore_wind_m_s"][0] for r in rows], weights=w)),
            "weighted_onshore_cold_m_s": float(np.average([r["onshore_wind_m_s"][1] for r in rows], weights=w)),
            "weighted_zonal_wind_m_s": float(np.average(
                [0.5 * sum(r["zonal_wind_m_s"]) for r in rows], weights=w)),
            "weighted_sst_departure_contrast_c": float(np.average(diff("sst_departure_c"), weights=w)),
        }
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--params", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--seeds", default=",".join(map(str, sorted(KNOWN_TUNING_SEEDS))))
    args = parser.parse_args()
    seeds = [int(s) for s in args.seeds.split(",") if s]
    if set(seeds) - KNOWN_TUNING_SEEDS:
        parser.error("this diagnostic runs on registered tuning seeds only")
    params = {**_base_params(), **json.loads(args.params.read_text())}
    cases = []
    with ThreadPoolExecutor(max_workers=EXPERIMENT_WORKERS) as pool:
        for seed in seeds:
            world = world_module.generate_world(seed, node_density=1.0, climate_density=1.0, fluid_density=0.5)
            cases.extend(_case(world, density, params, pool) for density in (1, 4))
    output = {"parameters": params, "seeds": seeds, "summary_by_band": _summary(cases), "cases": cases}
    args.out.write_text(json.dumps(output, indent=2, allow_nan=False) + "\n")
    print(json.dumps(output["summary_by_band"], indent=2))


if __name__ == "__main__":
    main()
