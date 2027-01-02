"""The 200 Ma premade world (#1191). The simulator needs no GPlates installation.

Merdith et al. (2021), v1.2.4, https://zenodo.org/records/13635864, CC BY 4.0.
bin/debug/pangaea_extract.py samples reconstructed coasts and resolved topologies
and tessellates shared trenches and continental rifts. No future rotations are stored.
"""

from functools import lru_cache
from pathlib import Path

import numpy as np
from scipy.spatial import cKDTree

from . import painted_world, worldsketch
from .elevation_lines import effective_is_continental_from_codes
from .rift_strength import RiftLineParams


@lru_cache(maxsize=1)
def _data():
    with np.load(Path(__file__).with_name("data") / "pangaea200.npz") as f:
        return {name: f[name] for name in f.files}


def masks():
    """Bypass outline flood fill and ocean-site sampling. Plates can carry both crust types."""
    data = _data()
    land = data["land"].copy()
    ids, labels = np.unique(data["owners"], return_inverse=True)
    regions = painted_world.PaintedPlates(labels.reshape(land.shape), [painted_world.PaintedPlate() for _ in ids])
    return worldsketch.SketchMasks(land, np.zeros_like(land), np.zeros_like(land)), regions


def reconstruction_ids(plates):
    """A coarse lattice can drop small pieces. Recover IDs from the actual plate footprints."""
    owners = _data()["owners"]
    ids = {}
    for plate in plates:
        points, _ = plate.all_points_and_elevation()
        if len(points):
            assigned = owners[worldsketch.grid_rowcol(points, *owners.shape)]
            ids[plate.plate_id] = int(np.bincount(assigned).argmax())
    return ids


def seed_rifts(plates):
    """Inherit weakness without opening a gap or prescribing later splits."""
    tree = cKDTree(_data()["rifts"][:, :3])
    params = RiftLineParams()
    for plate in plates:
        points, _ = plate.all_points_and_elevation()
        continental = effective_is_continental_from_codes(
            plate.collect("crust_type_code"), plate.crust_type == "continental")
        chord = tree.query(points)[0]
        metres = 2 * 6371000 * np.arcsin(np.clip(chord / 2, 0, 1))
        # The source locates rifts but supplies no strain. Half the softening
        # scale on-axis, tapering to zero one model band width away (#1191).
        strain = 0.5 * params.eps_soft * np.maximum(0, 1 - metres / params.w0_m)
        plate.set_fields_on_plate(rift_strain=np.where(continental, strain, 0.0))


def trench_lower_plate(front, midpoint, ids, trenches):
    """Match both neighbours and overriding direction, including ocean-ocean contacts."""
    a, b = front.plate_ids
    if a not in ids or b not in ids:
        return None
    pair = sorted((ids[a], ids[b]))
    matches = trenches[(trenches[:, 6:8] == pair).all(axis=1)]
    if not len(matches):
        return None
    distance = np.linalg.norm(matches[:, :3] - midpoint, axis=1)
    nearest = distance.argmin()
    dot = float(matches[nearest, 3:6] @ front.normal)
    # Use the same 200 km and 60 degree mesh tolerances as ETOPO v3.
    if distance[nearest] > 2 * np.sin(100 / 6371) or abs(dot) < 0.5:
        return None
    return a if dot > 0 else b


def trench_sides(plates, fronts):
    from . import contact_fronts

    by_id = {plate.plate_id: plate for plate in plates}
    ids = reconstruction_ids(plates)
    trenches = _data()["trenches"]
    selected = {}
    for front in fronts:
        midpoint, _ = contact_fronts.front_world_midpoint_and_upper_normal(front, by_id)
        lower = trench_lower_plate(front, midpoint, ids, trenches)
        if lower is not None:
            selected[front.front_id] = lower
    return selected
