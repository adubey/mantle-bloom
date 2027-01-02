"""Add reconstructed trench seeds to the year-zero ETOPO Earth v2 save (#1317).

Prepare trenches.npy with etopo_trenches.py, then from the repo root:
    PYTHONPATH=backend backend/.venv/bin/python bin/debug/build_etopo_v3.py \
        --source "$(bin/b2_saves.py resolve earth-etopo-v2.bloom)" \
        --trenches "$DATA/trenches.npy" --out "$SAVES/earth-etopo-v3.bloom"
The target must be new. No climate or plate step is taken.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from unittest.mock import patch

import numpy as np
from scipy.spatial import cKDTree

from app import persistence, slab_seeding, slabs, torque
from app.world import _apply_generation_slab_setup
from etopo_trenches import ARCHIVE_SHA256
from lesson_earth_inputs import version_id

V2_SHA256 = "c6d1eef6f54ae704292fc17e823aa1975eee9a51a870d3b21de8884463fb758a"
TRENCHES_SHA256 = "b2dcbebe50ec4d316a1797abae272e3dbc4c530a6214dddeb967537a0e424d8b"
NAME = "ETOPO Earth v3"
MAX_CHORD = 2 * np.sin(200 / (2 * 6371.0))


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def choose_fronts(candidates, trenches):
    """Allow 200 km of mesh mismatch, reject reversed and nearly transverse contacts."""
    if not candidates or not len(trenches):
        raise ValueError("Missing oceanic contacts or trench geometry")
    distances, indices = cKDTree(trenches[:, :3]).query([c.midpoint for c in candidates])
    selected = [c for c, d, i in zip(candidates, distances, indices, strict=True)
                if d <= MAX_CHORD and c.upper_normal @ trenches[i, 3:6] >= 0.5]
    if not selected:
        raise ValueError("No trench matches with compatible polarity")
    return selected


def seed(world, trenches):
    report = {}

    def select(systems, *_args):
        candidates = [c for system in systems for c in system]
        selected = choose_fronts(candidates, trenches)
        report.update(oceanic_candidates=len(candidates), seeded_fronts=len(selected),
                      seeded_km=round(sum(c.front.length_m for c in selected) / 1000, 1),
                      reference_km=round(float(trenches[:, 6].sum()), 1))
        return [(c, slab_seeding.A0_MEDIAN_MYR * 1e6) for c in selected]

    world.slab_memory = True
    # This offline, single-process import replaces only the random trench selection.
    # Zero supplied rotations keep the pre-existing fitted flow out of the selection.
    zero = {plate.plate_id: np.zeros(3) for plate in world.plates}
    with patch.object(slab_seeding, "_select_systems", select):
        _apply_generation_slab_setup(
            world, zero, slab_f_seed=1.0, age_force_column=None, world_knobs=None,
            is_premade_or_painted=True, slab_pull_on=True, slab_couplings_on=True,
            slab_flow_on=True, slab_phase=3)
    return report


def verify(world, expected):
    if not (world.slab_memory and world.slab_pull_enabled and world.slab_flow_enabled
            and world.slab_couplings_enabled and world.slab_phase == 3 and world.mantle_flow_multiplier == 0):
        raise ValueError("Slab forcing did not survive save/load")
    attached = {f.front_id for f in world.contact_fronts if f.initial_slab_a or f.initial_slab_b}
    ribbon, inventory, ledger = world.slab_ribbons, world.slab_inventory, world.slab_ledger
    if len(attached) != expected or set(ribbon.front_id) != attached or not len(inventory):
        raise ValueError("Missing attached or deep slab records")
    if not (np.isfinite(ledger.opening_balance_m3) and ledger.opening_balance_m3 > 0
            and slabs.ledger_closes(ribbon, inventory, ledger)):
        raise ValueError("Slab ledger failed to close")
    velocities = torque.solve_plates_quasistatic(world)
    if set(velocities) != {p.plate_id for p in world.plates} or not np.isfinite(list(velocities.values())).all():
        raise ValueError("Invalid plate velocity solve")
    return dict(ribbon_slices=len(ribbon), deep_parcels=len(inventory),
                opening_m3=ledger.opening_balance_m3, relative_residual=slabs.ledger_residual(ribbon, inventory, ledger),
                plates_solved=len(velocities))


def build(source, geometry, out):
    if out.exists():
        raise FileExistsError(out)
    if sha256(source) != V2_SHA256:
        raise ValueError("Expected the original year-zero ETOPO Earth v2 save")
    if sha256(geometry) != TRENCHES_SHA256:
        raise ValueError("Expected the oriented Merdith v1.2.4 trenches for Earth v3")
    with source.open("rb") as stream:
        world = persistence.load_world_file(stream)
    trenches = np.load(geometry, allow_pickle=False)
    report = seed(world, trenches)
    with NamedTemporaryFile(dir=out.parent, suffix=".bloom") as tmp:
        tmp.write(persistence.save_world_bytes(world, name=NAME))
        tmp.flush()
        del world
        tmp.seek(0)
        saved = persistence.load_world_file(tmp, enforce_size_limits=True)
        if saved.elapsed_years != 0 or saved.steps_taken or len(saved.plates) != 66:
            raise ValueError("Unexpected Earth geometry or clock")
        report.update(verify(saved, report["seeded_fronts"]))
        entry = dict(name=NAME, object=out.name, sha256=sha256(Path(tmp.name)), parent_sha256=V2_SHA256,
                     reconstruction_sha256=ARCHIVE_SHA256, trenches_sha256=TRENCHES_SHA256,
                     seed=saved.seed, node_density=saved.node_density, climate_density=saved.climate_density)
        # Atomic publication without replacing an existing version, even on a concurrent build.
        os.link(tmp.name, out)
    return dict(version=version_id(entry), entry=entry, checks=report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("--source", "--trenches", "--out"):
        parser.add_argument(flag, type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(build(args.source, args.trenches, args.out), indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
