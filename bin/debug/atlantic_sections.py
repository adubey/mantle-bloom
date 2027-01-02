"""Check whether the two Atlantic transects cross submerged oceanic crust (#1191).

    PYTHONPATH=backend backend/.venv/bin/python bin/debug/atlantic_sections.py \
        "$CONTROL" "$OUT/atlantic" --out analysis/issue1191/atlantic-sections.json

Read saved worlds sequentially. The great-circle transects follow the moving
endpoints. They do not assign the origin or age of intervening ocean floor.
"""

import argparse
import json
from pathlib import Path

import numpy as np
from scipy.spatial import cKDTree

from app import geometry, persistence, real_plates, slabs, worldsketch
from app.elevation_lines import effective_is_continental_from_codes
from atlantic_flow import PAIRS, basis, scaled
from earth_plate_speed import fibonacci
from pangaea_motion import distance, score_land


def transect(a, b):
    """Midpoints of equal-length intervals of at most 25 km on the shorter arc."""
    theta = float(distance(a, b)) / 6371
    if np.isclose(theta, np.pi):
        raise ValueError("Antipodal sites do not define a unique transect")
    n = max(1, int(np.ceil(theta * 6371 / 25)))
    t = (np.arange(n) + 0.5)[:, None] / n
    if theta == 0:
        return a[None, :], 0.0
    return ((np.sin((1 - t) * theta) * a + np.sin(t * theta) * b) / np.sin(theta),
            theta * 6371 / n)


def section(mask, km):
    edges = np.flatnonzero(np.diff(np.r_[False, mask, False]))
    lengths = edges[1::2] - edges[::2]
    return dict(ocean_km=round(float(mask.sum() * km)), longest_km=round(float(lengths.max(initial=0) * km)))


def snapshot(folder, row, grid, target, centers):
    time = row["myr"]
    with (folder / f"pangaea-{folder.name}-{time}.bloom").open("rb") as f:
        world = persistence.load_world_file(f, enforce_size_limits=True)
    with np.load(folder / f"{time}.npz") as f:
        markers = f["markers"]
    if world.elapsed_years != time * 1e6 or world.pinned_omegas:
        raise ValueError("Wrong elapsed time or forced motion")
    if not slabs.ledger_closes(world.slab_ribbons, world.slab_inventory, world.slab_ledger):
        raise ValueError(f"Slab ledger mismatch at {time} Myr")
    if centers and world.mantle_flow_multiplier != 1:
        raise ValueError("Background flow multiplier changed")
    for c, saved in zip(centers, world.mantle_centers, strict=True):
        np.testing.assert_array_equal(c.position, saved.position)
        if (c.strength, c.falloff) != (saved.strength, saved.falloff):
            raise ValueError("Background flow changed")
    return inspect_markers(world, markers, (grid, target, row["iou"]))


def inspect_markers(world, markers, land_check=None):
    """Inspect the two moving transects for either a fixed or a refitted flow."""
    time = round(world.elapsed_years / 1e6)
    nodes = [p.all_points_and_elevation() for p in world.plates]
    tree = cKDTree(np.vstack([p for p, _ in nodes]))
    dry = np.concatenate([e for _, e in nodes]) > world.sea_level_m
    if land_check is not None:
        grid, target, expected = land_check
        if score_land(dry[tree.query(grid)[1]], target)["iou"] != expected:
            raise ValueError(f"Land mismatch at {time} Myr")
    continental = np.concatenate([effective_is_continental_from_codes(
        p.collect("crust_type_code"), p.crust_type == "continental") for p in world.plates])
    ocean = ~dry & ~continental
    wet = np.flatnonzero(~dry[tree.query(markers)[1]])
    ll = np.degrees(geometry.xyz_to_latlon(markers[:4])).T.round(2)
    result = dict(myr=time, submerged_sites=wet.tolist(), pair_lat_lon=ll.tolist())
    for label, (i, j) in zip(("north", "south"), PAIRS, strict=True):
        points, km = transect(markers[i], markers[j])
        result[label] = section(ocean[tree.query(points)[1]], km)
    return result


def inspect(control, tuned, with_half):
    grid = fibonacci(100000)
    earth = real_plates.load_real_land_mask()
    target = earth[worldsketch.grid_rowcol(grid, *earth.shape)]
    output = {}
    folders = [control, tuned]
    if with_half:
        folders.append(tuned.parent / "half")
    for folder in folders:
        run = json.loads((folder / "scores.json").read_text())
        centers = []
        if folder != control:
            weights = np.array(run["fit"]["weights"]) * run.get("amplitude", 1.0)
            centers = scaled(basis(), weights)
        if [row["myr"] for row in run["rows"]] != list(range(0, 201, 10)):
            raise ValueError("Expect a complete 200 Myr run")
        output[folder.name] = [snapshot(folder, row, grid, target, centers) for row in run["rows"]]
        print(folder.name, output[folder.name][-1], flush=True)
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("control", type=Path)
    parser.add_argument("tuned", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--with-half", action="store_true")
    args = parser.parse_args()
    args.out.write_text(json.dumps(inspect(args.control, args.tuned, args.with_half), indent=2) + "\n")
