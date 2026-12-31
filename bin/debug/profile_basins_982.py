"""Check geometric basin capacity in the 40 paired saves at the fork's level.

PYTHONPATH=backend backend/.venv/bin/python bin/debug/profile_basins_982.py SAVE AB_DIR > profiles.json
"""

import hashlib
import json
from pathlib import Path
import sys

import numpy as np
from app import persistence, plates, stats
from app.hydroclimate import eustasy
from rift_balance_982 import SHA


def profile(w, level):
    z, a = eustasy.hypsometry(w)
    below = z < level
    depth = np.maximum(level - z, 0)
    weights = stats.overlap_area_weights(w)
    once = a * np.concatenate([weights[p.plate_id] for p in w.plates if p.node_count()])
    continental = np.concatenate(
        [plates.node_is_continental(p) for p in w.plates if p.node_count()]
    )
    oceanic = below & ~continental
    hc = plates.collect_all_crustal_thickness(w.plates)
    hm = plates.collect_all_mantle_lithosphere_thickness(w.plates)
    column = np.dot(depth, a)
    return dict(
        year=w.elapsed_years,
        level_m=w.sea_level_m,
        geometric_km3=column / 1e9,
        deep_layer_km3=np.dot(np.maximum(depth - 1000, 0), a) / 1e9,
        once_km3=np.dot(depth, once) / 1e9,
        wet_km2=a[below].sum() / 1e6,
        mean_depth_m=column / a[below].sum(),
        oceanic_km3=np.dot(depth[oceanic], a[oceanic]) / 1e9,
        oceanic_wet_km2=a[oceanic].sum() / 1e6,
        oceanic_hc_m=np.average(hc[oceanic], weights=a[oceanic]),
        oceanic_hm_m=np.average(hm[oceanic], weights=a[oceanic]),
        exposed_at_fork_level_km2=once[z > level].sum() / 1e6,
        exposed_at_live_level_km2=once[z > w.sea_level_m].sum() / 1e6,
    )


def load_profile(path, sha, level):
    data = path.read_bytes()
    assert hashlib.sha256(data).hexdigest() == sha
    w = persistence.load_world_bytes(data)
    return profile(w, w.sea_level_m if level is None else level)


def profiles(save, ab):
    fork = load_profile(save, SHA, None)
    result = {"fork": fork}
    for arm in ("control", "experiment"):
        rows = []
        for step in range(100, 2001, 100):
            path = ab / arm / f"{step:04}.bloom"
            ref = json.loads(path.with_suffix(".json").read_text())
            row = load_profile(path, ref["sha256"], fork["level_m"])
            assert (
                abs(row["exposed_at_live_level_km2"] - ref["rows"][-1]["area"]) < 0.01
            )
            assert row["year"] == ref["rows"][-1]["year"]
            rows.append(row)
        result[arm] = rows
    return result


if __name__ == "__main__":
    print(
        json.dumps(
            profiles(Path(sys.argv[1]), Path(sys.argv[2])), indent=2, allow_nan=False
        )
    )
