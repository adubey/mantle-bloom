"""Test whether reconstructed trench seeds recover Earth's initial velocity field (#1191).

    PYTHONPATH=backend backend/.venv/bin/python bin/debug/earth_trench_motion.py \
        --save "$(bin/b2_saves.py resolve earth-etopo-v2.bloom)" \
        --present "$DATA/merdith.npz" --out analysis/issue1191/earth-motion.json

Create the local NPZ with plate_reconstruction.py. All solves reload the same unstepped
save. No changes to production seeding, saved worlds or fitted mantle centers on disk.
"""

import argparse
import hashlib
import json
import time
from pathlib import Path
from unittest.mock import patch

import numpy as np
from scipy.spatial import cKDTree

from plate_reconstruction import RADIUS_KM, compare, motion

MAX_CHORD = 2 * np.sin(200 / RADIUS_KM / 2)


def match_trenches(candidates, trenches):
    """Map to the nearest oriented trench and reject disagreeing upper sides."""
    if not candidates or not len(trenches):
        raise ValueError("Need both oceanic candidates and trenches with polarity")
    distances, indices = cKDTree(trenches[:, :3]).query([c.midpoint for c in candidates])
    selected = [c for c, d, i in zip(candidates, distances, indices, strict=True)
                if d <= MAX_CHORD and c.upper_normal @ trenches[i, 3:6] >= 0.5]
    if not selected:
        raise ValueError("No oriented trench matches")
    nearest, _ = cKDTree([c.midpoint for c in selected]).query(trenches[:, :3])
    return selected, float(trenches[nearest <= MAX_CHORD, 6].sum() / trenches[:, 6].sum())


def configure(world, trenches, report):
    from app import slab_seeding, slabs
    from app.world import _apply_generation_slab_setup

    def select(systems, *_args):
        candidates = [c for system in systems for c in system]
        selected, covered = match_trenches(candidates, trenches)
        report.update(candidates=len(candidates), seeded=len(selected), oriented_coverage=covered,
                      seeded_km=sum(c.front.length_m for c in selected) / 1000)
        return [(c, slab_seeding.A0_MEDIAN_MYR * 1e6) for c in selected]

    world.slab_memory = True
    world.mantle_flow_multiplier = 0.0
    world.warmup_centres = []
    world.slab_flow_allow_null_control = trenches is None
    zero = {p.plate_id: np.zeros(3) for p in world.plates}
    # Replace only the ranking and duration draw. Keep front eligibility, backfill,
    # the opening balance and all forces identical to the generation implementation.
    with patch.object(slab_seeding, "_select_systems", select):
        _apply_generation_slab_setup(
            world, zero, slab_f_seed=0.0 if trenches is None else 1.0,
            age_force_column=None, world_knobs=None, is_premade_or_painted=True,
            slab_pull_on=True, slab_couplings_on=True, slab_flow_on=True, slab_phase=3)
    stores = world.slab_ribbons, world.slab_inventory, world.slab_ledger
    if not slabs.ledger_closes(*stores) or (trenches is not None and not len(world.slab_ribbons)):
        raise ValueError("Invalid initial slab inventory")
    report.update(ledger_residual=slabs.ledger_residual(*stores), opening_m3=world.slab_ledger.opening_balance_m3)


def solve(data, arm, points, reference, trenches):
    from app import persistence, torque

    start = time.monotonic()
    world = persistence.load_world_bytes(data)
    if world.elapsed_years or len(world.slab_ribbons) or len(world.slab_inventory):
        raise ValueError("Expected an unstepped save without slabs")
    result = dict(seed=world.seed, density=world.node_density, plates_in_save=len(world.plates))
    if arm != "saved":
        configure(world, trenches if arm == "seeded" else None, result)
    omegas = torque.solve_plates_quasistatic(world)
    nodes = [p.all_points_and_elevation()[0] for p in world.plates]
    owner = np.repeat([p.plate_id for p in world.plates], [len(chunk) for chunk in nodes])
    _, nearest = cKDTree(np.vstack(nodes)).query(points)
    ids = owner[nearest]
    predicted = np.cross([omegas[i] for i in ids], points) * RADIUS_KM * 1e5
    if not np.isfinite(predicted).all():
        raise ValueError("Nonfinite solved velocity")
    result.update(motion(points, predicted, ids, grid_size=len(points)))
    result["vs_merdith"] = compare(points, predicted, reference)
    result["seconds"] = round(time.monotonic() - start, 2)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--save", type=Path, required=True)
    parser.add_argument("--present", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    data = args.save.read_bytes()
    output = {"save_sha256": hashlib.sha256(data).hexdigest()}
    with np.load(args.present) as source:
        points, reference, trenches = (source[k] for k in ("points", "velocities", "trenches"))
    for arm in ("saved", "empty", "seeded"):
        output[arm] = solve(data, arm, points, reference, trenches)
        print(arm, output[arm], flush=True)
    args.out.write_text(json.dumps(output, indent=2, allow_nan=False) + "\n")


if __name__ == "__main__":
    main()
