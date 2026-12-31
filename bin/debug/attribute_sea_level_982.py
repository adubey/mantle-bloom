"""Recompute exposure at both sea levels, matching the 20 Myr A/B window means.

With PYTHONPATH=backend run once per arm in the corresponding model tree:
backend/.venv/bin/python DRIVER SAVE AB_DIR OUT experiment
Replace experiment with control in the baseline tree. DRIVER is this script's
absolute path. Pass --continuous if the step-1900 restart diverges.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import resource
import subprocess
import time

import numpy as np
from app import stats, world
from app.hydroclimate import climate, eustasy

from rift_balance_982 import DT, MODELS, encode, open_arm, write


def exposed(w, levels):
    """Use the same weights and strict inequality as stats._overlap_once_totals."""
    weights = stats.overlap_area_weights(w)
    spacing = stats.line_spacing_rad(w.node_density)
    result = np.zeros(len(levels))
    for plate in w.plates:
        if plate.plate_id not in weights:
            continue
        _, z = plate.all_points_and_elevation()
        area = plate.accounting_areas_m2(spacing) * weights[plate.plate_id]
        for i, level in enumerate(levels):
            result[i] += area[z > level].sum()
    return result / 1e6


def grid(w, levels):
    f = climate.compute_climate_cached(w)
    weights = stats._spherical_area_weights(f.lat_deg, f.elevation_m.shape[1])
    result = []
    for level in levels:
        ocean, _ = stats._reconcile_land_ocean(f, level)
        result.append(
            100 * stats._weighted_fraction(~stats._is_water(f, ocean), weights)
        )
    return result


def measure(w, ref, other):
    s = w.stats_history[-1]
    levels = [w.sea_level_m, other["sea_level"]]
    area, alt_area = exposed(w, levels)
    land, alt_land = grid(w, levels)
    assert w.elapsed_years == ref["year"] and len(w.plates) == ref["plates"]
    assert w.sea_level_m == ref["sea_level"]
    assert abs(area - ref["area"]) < 0.01 and abs(land - ref["land"]) < 1e-8
    assert abs(area - s["total_land_area_dedup_km2"]) < 0.01
    assert w.ocean_deposition_multiplier == w.coastal_leveling_multiplier == 1
    v = eustasy.water_inventory_readout(w)
    z, a = eustasy.hypsometry(w)
    return dict(
        year=w.elapsed_years,
        level=w.sea_level_m,
        area=area,
        alternate_area=alt_area,
        grid=land,
        alternate_grid=alt_land,
        total=v["ocean_water_volume_m3"] / 1e9,
        liquid=v["liquid_ocean_water_volume_m3"] / 1e9,
        trapped=v["trapped_water_volume_m3"] / 1e9,
        ice=np.dot(a, eustasy.ice_water_column_m(w)) / 1e9,
        residual=v["water_inventory_residual_m3"] / 1e9,
        partial=int(w.partial_ocean_fill is not None),
        alternate_liquid=eustasy.water_volume_for_sea_level(
            w, levels[1], include_partial_fill=False
        )
        / 1e9,
        free_capacity=eustasy.total_water_volume_m3(z, a, levels[0]) / 1e9,
        alternate_free_capacity=eustasy.total_water_volume_m3(z, a, levels[1]) / 1e9,
        discard=w.continental_material_ledger["discarded_marine_sediment_m3"] / 1e9,
    )


def run(args):
    assert Path(world.__file__).resolve() == Path("backend/app/world.py").resolve()
    subprocess.run(
        ["git", "diff", "--exit-code", MODELS[args.arm], "--", "backend"], check=True
    )
    folder = args.ab / args.arm
    first, last = [
        json.loads((folder / f"{step:04}.json").read_text())["rows"]
        for step in (100, 2000)
    ]
    assert len(first) == len(last) == 100
    checkpoint = folder / "1900.bloom"
    assert (
        hashlib.sha256(checkpoint.read_bytes()).hexdigest()
        == json.loads(checkpoint.with_suffix(".json").read_text())["sha256"]
    )
    check = subprocess.run(
        [
            "python3",
            "bin/compute_budget.py",
            "check",
            "--run",
            "sim",
            "--gb",
            "3",
            "--exclude-pid",
            str(os.getpid()),
        ]
    )
    if check.returncode:
        raise SystemExit(check.returncode)
    then = time.monotonic()
    rows = []
    w, _ = open_arm(args, folder, 0)
    for i in range(2000):
        if 100 <= i < 1900 and not args.continuous:
            continue
        if i == 1900 and not args.continuous:
            del w
            w, _ = open_arm(args, folder, i)
        world.step_world(w, years=DT)
        if i < 100 or i >= 1900:
            j = i % 100
            ref, other = (first[j], last[j]) if i < 100 else (last[j], first[j])
            row = measure(w, ref, other)
            rows.append(row)
            write(args.out / f"{args.arm}-progress.json", encode(rows))
        if (i + 1) % 20 == 0 or i in (0, 1900):
            print(
                args.arm,
                i + 1,
                round(time.monotonic() - then, 1),
                w.sea_level_m,
                flush=True,
            )
    write(
        args.out / f"{args.arm}.json",
        encode(
            dict(
                rows=rows,
                continuous=args.continuous,
                seconds=time.monotonic() - then,
                peak_rss=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
            )
        ),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("save", "ab", "out"):
        parser.add_argument(name, type=Path)
    parser.add_argument("arm", choices=MODELS)
    parser.add_argument("--continuous", action="store_true")
    run(parser.parse_args())
