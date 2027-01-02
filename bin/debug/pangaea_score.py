"""Measure one beam-search checkpoint against GPlates (#1191).

Used by pangaea_beam.py. Sample land on the existing half-degree grid and
plate transitions on a separate one-degree grid. Both wrap in longitude.
"""

from pathlib import Path

import numpy as np
from scipy.spatial import cKDTree

from app import geometry, persistence, slabs
from pangaea_history import overlap
from pangaea_motion import distance


def grid(degrees):
    lat = np.radians(90 - degrees * (np.arange(int(180 / degrees)) + 0.5))
    lon = np.radians(degrees * (np.arange(int(360 / degrees)) + 0.5) - 180)
    return geometry.latlon_to_xyz(*np.meshgrid(lat, lon, indexing="ij"))


LAND_GRID = grid(0.5)
PLATE_GRID = grid(1)


def transitions(labels, xyz):
    """Boundary midpoints, excluding unassigned cells and the pole-to-pole wrap."""
    points, lengths = [], []
    for axis in (0, 1):
        other = np.roll(labels, -1, axis)
        edge = (labels != other) & (labels >= 0) & (other >= 0)
        if axis == 0:
            edge[-1] = False
        mid = xyz[edge] + np.roll(xyz, -1, axis)[edge]
        mid /= np.linalg.norm(mid, axis=1, keepdims=True)
        points.append(mid)
        # A north/south change crosses an east/west edge on a parallel.
        lengths.append(np.linalg.norm(mid[:, :2], axis=1) if axis == 0 else np.ones(len(mid)))
    return np.vstack(points), np.concatenate(lengths)


def boundary_f1(model, target):
    def covered(source, weights, other):
        near = cKDTree(other).query(source)[0] <= 2 * np.sin(np.radians(3) / 2)
        return float(np.average(near, weights=weights))

    a, wa = transitions(np.where(target < 0, -1, model), PLATE_GRID)
    b, wb = transitions(target, PLATE_GRID)
    if not len(a) or not len(b):
        return float(len(a) == len(b))
    precision, recall = covered(a, wa, b), covered(b, wb, a)
    return 2 * precision * recall / (precision + recall) if precision + recall else 0.0


def read_world(path: Path):
    with path.open("rb") as stream:
        world = persistence.load_world_file(stream, enforce_size_limits=True)
    if world.pinned_omegas or world.seed != 6 or world.simulate_climate_biomes or world.split_method != "rift_lines":
        raise ValueError("Expected the unpinned seed 6 Pangaea experiment")
    return world


def sample_maps(world):
    nodes = [p.all_points_and_elevation() for p in world.plates]
    tree = cKDTree(np.vstack([pos for pos, _ in nodes]))
    land = np.concatenate([e for _, e in nodes]) > world.sea_level_m
    ids = np.repeat([p.plate_id for p in world.plates], [len(pos) for pos, _ in nodes])
    return land[tree.query(LAND_GRID)[1]], ids[tree.query(PLATE_GRID)[1]]


def measure(world, before, after, references, step, root, out):
    if world.elapsed_years != step * 1e7 or world.pinned_omegas:
        raise ValueError("Wrong checkpoint or prescribed rotation")
    if not slabs.ledger_closes(world.slab_ribbons, world.slab_inventory, world.slab_ledger):
        raise ValueError("Slab ledger failed")
    age = 200 - 10 * step
    land, ids = sample_maps(world)
    with np.load(root / f"coasts-{age}.npz") as coast, np.load(out / f"owners-{age}.npz") as ref:
        iou = overlap(land, coast["land"])
        f1 = boundary_f1(ids, ref["ids"])
    position = distance(after, references[step])
    delta = (after - before) - (references[step] - references[step - 1])
    vector = 6371 * np.linalg.norm(delta, axis=1)
    loss = float((position.mean()/1000 + vector.mean()/500 + 1 - iou + 1 - f1) / 4)
    if not np.isfinite(loss):
        raise ValueError("Invalid checkpoint")
    return dict(loss=loss, age_ma=age, iou=iou, boundary_f1=f1, plates=len(world.plates),
                mean_km=float(position.mean()), vector_cm_yr=float(vector.mean()/100),
                north_km=float(distance(after[0], after[1])), south_km=float(distance(after[2], after[3])))
