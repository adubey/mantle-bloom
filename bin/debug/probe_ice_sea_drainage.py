"""Locate unresolved glacier drainage in the first 100 model years of #1436.

    python3 bin/compute_budget.py check --run sim --gb 1.1
    backend/.venv/bin/python bin/debug/probe_ice_sea_drainage.py SETTLED.bloom --ppm 400

Read one settled ETOPO save. Observe the diagnostic's own inputs during the solve so a
subsequent change of sea level or redirection of a lake outlet cannot alter the diagnosis.
"""

import argparse
import hashlib
import json
from pathlib import Path
import sys
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

from app import geometry, persistence, planet, plates
from app.hydroclimate import climate, eustasy, hydrology, reservoir_run


def probe(saved, ppm):
    world = persistence.load_world_bytes(saved)
    world.simulate_glacier_march = True
    world.glacier_step_years = 100
    world.ice_age_period_years = 0.0
    world.atmosphere_mode = "composition"
    world.co2_ppm = ppm
    world.background_pressure_bar = planet.EARTH_BACKGROUND_PRESSURE_BAR
    cloud = plates.gather_node_positions(world.plates)

    eustasy.update_sea_level(world, partial_fill=True)
    fields = climate.compute_climate(
        world, *climate.grid_dimensions(world.climate_density), node_cloud=cloud, moisture_warm_start=False,
    )
    diagnostic = hydrology._glacier_drainage_diagnostics
    with patch.object(hydrology, "_glacier_drainage_diagnostics", wraps=diagnostic) as observer:
        hydro = reservoir_run._solve_hydrology(world, cloud, fields, 100)
    observer.assert_called_once()
    source, on_ice, warm, bed, thickness, neighbors, targets, levels, years = observer.call_args.args
    nodes = np.flatnonzero(on_ice & ~np.isfinite(levels) & (source > 0))
    lat, lon = np.degrees(geometry.xyz_to_latlon(cloud[0][nodes]))
    ledger = hydro.glacier_meltwater_ledger
    volume = float(source[nodes].sum() * years)
    if not np.isclose(volume, hydro.glacier_drainage.unresolved_m3, rtol=1e-12, atol=0):
        raise ValueError("source volumes do not reproduce the diagnostic")
    return {
        "sha256": hashlib.sha256(saved).hexdigest(), "ppm": ppm, "years": years,
        "input_km3": ledger.input_m3 / 1e9, "unresolved_km3": volume / 1e9,
        "relative_residual": ledger.residual_m3 / ledger.input_m3,
        "nodes": [
            {"index": int(node), "latitude": float(y), "longitude": float(x), "warm_bed": bool(warm[node]),
             "bed_m": float(bed[node]), "ice_m": float(thickness[node]), "km3": float(source[node] * years / 1e9),
             "off_ice_neighbors": int((~on_ice[neighbors[node]]).sum()), "target": int(targets[node])}
            for node, y, x in zip(nodes, lat, lon)
        ],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("save", type=Path)
    parser.add_argument("--ppm", type=int, choices=[400, 800], required=True)
    args = parser.parse_args()
    print(json.dumps(probe(args.save.read_bytes(), args.ppm), allow_nan=False, indent=2))
