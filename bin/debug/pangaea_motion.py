"""Advance the built-in Pangaea map and score land against modern Earth (#1191).

    PYTHONPATH=backend backend/.venv/bin/python bin/debug/pangaea_motion.py preset --out "$DATA"
    # Repeat sequentially for stored and fitted. Use one new directory for all three.
    # The fitted arm uses the destination only for the initial mantle-flow calibration.
"""

import argparse
import base64
import json
import re
import time
from dataclasses import replace
from pathlib import Path

import numpy as np
from scipy.spatial import cKDTree

from app import geometry, mantle, persistence, real_plates, worldsketch
from app.world import generate_world, step_world
from earth_plate_speed import fibonacci
from earth_trench_motion import ownership, predict
from fit_earth_flow import fit_strengths

ROOT = Path(__file__).resolve().parents[2]
# Inland locations in modern longitude, latitude. The first two pairs span the Atlantic.
SITES = [
    ("North America", -80, 37), ("Eurasia", -4, 40),
    ("South America", -43, -10), ("Africa", 15, -10),
    ("North America", -104, 45), ("North America", -95, 55),
    ("South America", -60, -11), ("South America", -66, -33),
    ("Africa", 15, 18), ("Africa", 28, 0),
    ("Eurasia", 45, 55), ("Eurasia", 103, 50),
    ("Australia", 120, -24), ("Australia", 145, -25),
    ("India", 78, 20),
]


def sites():
    start, end = [], []
    for name, lon, lat in SITES:
        transform = real_plates.PANGAEA_TRANSFORMS[real_plates.PANGAEA_PLATE_GROUPS[name]]
        x, y = real_plates._rotate_lonlat(lon, lat, transform)
        start.append(geometry.latlon_to_xyz(*np.radians([y, x])))
        end.append(geometry.latlon_to_xyz(*np.radians([lat, lon])))
    return np.array(start), np.array(end)


def distance(a, b):
    return 6371 * np.arctan2(np.linalg.norm(np.cross(a, b), axis=-1), (a * b).sum(axis=-1))


def desired_velocity(start, end):
    tangent = end - (start * end).sum(axis=1, keepdims=True) * start
    scale = np.maximum(np.linalg.norm(tangent, axis=1), 1e-12)
    return tangent * (distance(start, end) * 1e5 / 200e6 / scale)[:, None]


def configure(world, arm, start, end):
    world.mantle_flow_multiplier = 0.0
    if arm == "preset":
        return
    world.mantle_flow_multiplier = 1.0
    if arm == "stored":
        return
    ids = ownership(world, start)
    centers = world.mantle_centers
    world.mantle_centers = []
    base = predict(world, start, ids)
    cap = 4 * mantle.MANTLE_FLOW_REFERENCE_RATE
    columns = []
    for center in centers:
        world.mantle_centers = [replace(center, strength=cap)]
        columns.append((predict(world, start, ids) - base).ravel())
    weights = fit_strengths(np.column_stack(columns), desired_velocity(start, end) - base)
    world.mantle_centers = [replace(c, strength=float(w * cap)) for c, w in zip(centers, weights, strict=True)]


def preset_sketch():
    source = (ROOT / "frontend/src/premadeWorlds.ts").read_text()
    image = re.search(r'const PANGAEA_PNG_B64\s*=\s*"([^"]+)"', source).group(1)
    return worldsketch.parse_sketch_image(base64.b64decode(image))


def create():
    sketch = preset_sketch()
    world = generate_world(6, sketch=sketch, premade_world_id="pangaea", cratons_first=False,
                           land_fraction=0.29, continental_fraction=0.70, voronoi_points=2000,
                           node_density=1, climate_density=1, axial_tilt_deg=23.44)
    world.simulate_climate_biomes = False
    world.split_method = "rift_lines"
    world.contact_drag_multiplier = 0.5
    return world


def score_land(land, target):
    hits = int(np.count_nonzero(land & target))
    return dict(iou=hits / int(np.count_nonzero(land | target)),
                recall=hits / int(target.sum()), land_share=float(land.mean()))


def sample(world, points, target, markers, end, folder):
    chunks = [p.all_points_and_elevation() for p in world.plates]
    xyz = np.vstack([c[0] for c in chunks])
    land = np.concatenate([c[1] for c in chunks]) > world.sea_level_m
    tree = cKDTree(xyz)
    myr = round(world.elapsed_years / 1e6)
    lat = np.radians(90 - (np.arange(360) + 0.5) / 2)
    lon = np.radians((np.arange(720) + 0.5) / 2 - 180)
    grid = geometry.latlon_to_xyz(*np.meshgrid(lat, lon, indexing="ij"))
    np.savez_compressed(folder / f"{myr}.npz", land=land[tree.query(grid)[1]], markers=markers)
    return dict(myr=myr, plates=len(world.plates), sea_m=round(float(world.sea_level_m), 1),
                north_km=round(float(distance(*markers[:2]))), south_km=round(float(distance(*markers[2:4]))),
                marker_error_km=round(float(distance(markers, end).mean())),
                markers_on_land=int(land[tree.query(markers)[1]].sum()),
                **score_land(land[tree.query(points)[1]], target))


def advance(world, markers):
    # Retain the pre-step plate objects through the rotation, even when the
    # subsequent topology pass retires an ID. Reassign spatially next step.
    plates = {p.plate_id: p for p in world.plates}
    carriers = [plates[i] for i in ownership(world, markers)]
    local = [geometry.to_local(p.frame, x) for p, x in zip(carriers, markers, strict=True)]
    step_world(world, 1e6)
    return np.array([geometry.to_world(p.frame, x) for p, x in zip(carriers, local, strict=True)])


def save(world, folder):
    name = f"pangaea-{folder.name}-{round(world.elapsed_years / 1e6)}"
    with (folder / (name + ".bloom")).open("xb") as stream:
        stream.write(persistence.save_world_bytes(world, name=name))


def run(arm, folder):
    folder.mkdir(parents=True)
    start = time.monotonic()
    world = create()
    markers, end = sites()
    configure(world, arm, markers, end)
    points = fibonacci(100000)
    earth = real_plates.load_real_land_mask()
    target = earth[worldsketch.grid_rowcol(points, *earth.shape)]
    rows = []
    output = dict(arm=arm, seed=world.seed, centers=len(world.mantle_centers),
                  slab_slices=len(world.slab_ribbons), target_share=float(target.mean()),
                  north_target_km=round(float(distance(*end[:2]))), south_target_km=round(float(distance(*end[2:4]))),
                  rows=rows)
    for step in range(201):
        if step:
            markers = advance(world, markers)
        if step % 10 == 0:
            row = sample(world, points, target, markers, end, folder)
            rows.append(row)
            # Also retain the closest sampled map in the #1191 comparison.
            if step % 50 == 0 or (arm == "stored" and step == 40):
                save(world, folder)
            output["seconds"] = round(time.monotonic() - start, 1)
            (folder / "scores.json").write_text(json.dumps(output, indent=2, allow_nan=False) + "\n")
            print(arm, output["seconds"], row, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("arm", choices=("preset", "stored", "fitted"))
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    run(args.arm, args.out / args.arm)
