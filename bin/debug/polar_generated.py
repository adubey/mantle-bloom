"""Exercise #1485 through live evolution and save reload, outside the fixed-bed probe.

    PYTHONPATH=backend backend/.venv/bin/python bin/debug/polar_generated.py 42
"""
import json
import sys
from unittest.mock import patch

import numpy as np

from probe_polar_ice import Audit, inventory
from app import persistence, plates
from app.hydroclimate import eustasy, ice_sheet
from app.world import generate_world, step_world


def generated(seed):
    world = generate_world(seed)
    world.simulate_glacier_march = True
    audit = Audit()
    with patch.object(ice_sheet, "step_ice", audit.observe):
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
                peak_errors=audit.peak, ledger_km3=ledger, rejections=audit.losses,
                lake_nodes=int((hydro.lake_depth > 0).sum()), river_nodes=int(hydro.is_river.sum()),
                peak_deflection_m=float(np.abs(deflection).max()))


if __name__ == "__main__":
    print(json.dumps(generated(int(sys.argv[1])), indent=2))

