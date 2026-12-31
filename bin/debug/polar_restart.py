"""Test recovery from a depleted #1485 control rather than importing fresh ice.

    backend/.venv/bin/python bin/debug/polar_restart.py <captures>

Use the paired 100-year control settlement and the current issue engine.
"""
from collections import Counter
import json
from pathlib import Path
import sys
from unittest.mock import patch

import numpy as np

from probe_polar_ice import (
    Audit, advance, eustasy, geometry, ice_sheet, inventory, land_totals, persistence,
    plates, regions, rr, settle, sha256_file, solve,
)


def depleted(root):
    saved = root / "control/100/settled.bloom"
    world = persistence.load_world_bytes(saved.read_bytes())
    world.glacier_step_years = 100
    cloud = plates.gather_node_positions(world.plates)
    bed, area = eustasy.hypsometry(world)
    masks = regions(*np.degrees(geometry.xyz_to_latlon(cloud[0])))
    regional = {k: Counter() for k in masks}
    rain = rr._saved_lagged_rain(world)
    history = []
    audit = Audit()
    settled = None
    points = {}
    for year in range(0, 31001, 100):
        if settled is None and settle.is_settled(history, 1000):
            settled = year
        if year == 0 or year == settled or (settled is not None and year == settled + 1000):
            np.testing.assert_array_equal(bed, plates.collect_all_elevation(world.plates))
            copy = persistence.load_world_bytes(persistence.save_world_bytes(world))
            h = copy.hydrology_cache
            eustasy._update_hydrology_ocean_mask(copy, h, eustasy.trapped_water_volume_m3(copy))
            unloaded = bed - plates.collect_all_ice_load_deflection(world.plates)
            grounded = ice_sheet.is_grounded(h.glacier_depth, unloaded, world.sea_level_m, h.is_ocean)
            points[year] = dict(**inventory(world), land=land_totals(
                area, grounded * h.glacier_depth, grounded * h.ice.covered, masks,
            ))
            if settled is not None and year > settled:
                return dict(control_sha256=sha256_file(saved), peak_errors=audit.peak, checkpoints=points)
        if year % 1000 == 0:
            fields, rain = solve(world, cloud, rain)
        with patch.object(ice_sheet, "step_ice", audit.observe):
            hydro = advance(world, cloud, fields, 100., area, masks, regional, audit)
        audit.check(world, area)
        history.append(settle._point(world, hydro, area, year + 100, 100))
    raise RuntimeError("depleted restart did not settle by 30 kyr")


if __name__ == "__main__":
    print(json.dumps(depleted(Path(sys.argv[1])), indent=2))
