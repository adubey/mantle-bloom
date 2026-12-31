"""Exercise #1485 through live evolution and save reload, outside the fixed-bed probe.

    backend/.venv/bin/python <issue-tree>/bin/debug/polar_generated.py 42
"""
import json
from pathlib import Path
import sys
from unittest.mock import patch

import numpy as np

# Bind the engine to the chosen checkout before importing shared probe code.
sys.path.insert(0, str(Path.cwd() / "backend"))
from app import persistence, plates  # noqa: E402
from app.hydroclimate import eustasy, hydrology, ice_sheet  # noqa: E402
from app.world import generate_world, step_world  # noqa: E402
from probe_polar_ice import Audit, inventory, _verify_backend_origin  # noqa: E402


def generated(seed):
    _verify_backend_origin(Path.cwd())
    route = hydrology._route_glacier_water_to_margin

    def check_route(source, *args):
        delivered = route(source, *args)
        np.testing.assert_allclose(delivered.sum(), source.sum(), rtol=1e-10, atol=1e-6)
        return delivered

    world = generate_world(seed)
    world.simulate_glacier_march = True
    audit = Audit()
    with (patch.object(ice_sheet, "step_ice", audit.observe),
          patch.object(hydrology, "_route_glacier_water_to_margin", check_route)):
        step_world(world, 10000.)
    if audit.first is None:
        raise RuntimeError("no glacier solve")
    hydro = world.hydrology_cache
    area = eustasy.hypsometry(world)[1]
    ledger = audit.check(world, area)
    deflection = plates.collect_all_ice_load_deflection(world.plates)
    if not np.isfinite(deflection).all():
        raise ValueError("nonfinite deflection")
    loaded = persistence.load_world_bytes(persistence.save_world_bytes(world))
    np.testing.assert_array_equal(plates.collect_all_glacier_depth(loaded.plates), hydro.glacier_depth)
    return dict(seed=seed, years=world.elapsed_years, **inventory(world),
                unresolved_m3=hydro.glacier_drainage.unresolved_m3,
                peak_errors=audit.peak, ledger_km3=ledger, rejections=audit.losses,
                lake_nodes=int((hydro.lake_depth > 0).sum()), river_nodes=int(hydro.is_river.sum()),
                peak_deflection_m=float(np.abs(deflection).max()))


if __name__ == "__main__":
    print(json.dumps(generated(int(sys.argv[1])), indent=2))
