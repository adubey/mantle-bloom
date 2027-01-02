"""Compare year-zero ETOPO v3 velocities with reconstructions and NNR-MORVEL56 (#1191).

    PYTHONPATH=backend backend/.venv/bin/python bin/debug/earth_trench_motion.py \
        --v2 "$(bin/b2_saves.py resolve earth-etopo-v2.bloom)" \
        --v3 "$(bin/b2_saves.py resolve earth-etopo-v3.bloom)" --trenches "$DATA/trenches.npy" \
        --merdith "$DATA/merdith.npz" --muller "$DATA/muller.npz" --out analysis/issue1191/earth-motion.json

See analysis/issue1191/plates.md for the reference exports. Keep optional --fields outside Git.
"""

import argparse
import hashlib
import json
import time
from pathlib import Path

import numpy as np
from scipy.spatial import cKDTree

from plate_reconstruction import RADIUS_KM, compare, motion, remove_spin, vector_errors

# Pin the exact v3 build and parent before loading the local saves (#1317).
INPUTS = {
    "v2": "c6d1eef6f54ae704292fc17e823aa1975eee9a51a870d3b21de8884463fb758a",
    "v3": "90cc9eef5db534e7f8b6a25892b5cb6df4a67c96b2d011932f226c82233fb3c3",
    "trenches": "b2dcbebe50ec4d316a1797abae272e3dbc4c530a6214dddeb967537a0e424d8b",
}


def coverage(midpoints, trenches):
    distances, _ = cKDTree(midpoints).query(trenches[:, :3])
    close = distances <= 2 * np.sin(200 / RADIUS_KM / 2)
    return float(trenches[close, 6].sum() / trenches[:, 6].sum())


def configure_empty(world):
    from app.world import _apply_generation_slab_setup

    world.slab_memory = True
    world.mantle_flow_multiplier = 0.0
    world.warmup_centres = []
    world.slab_flow_allow_null_control = True
    zero = {p.plate_id: np.zeros(3) for p in world.plates}
    _apply_generation_slab_setup(
        world, zero, slab_f_seed=0.0, age_force_column=None, world_knobs=None,
        is_premade_or_painted=True, slab_pull_on=True, slab_couplings_on=True,
        slab_flow_on=True, slab_phase=3)


def inspect_slabs(world, trenches, seeded):
    from app import contact_fronts, slabs

    stores = world.slab_ribbons, world.slab_inventory, world.slab_ledger
    if not slabs.ledger_closes(*stores) or world.mantle_flow_multiplier != 0:
        raise ValueError("Expected closed slab inventory and disabled fitted flow")
    fronts = [f for f in world.contact_fronts if f.initial_slab_a or f.initial_slab_b]
    if any(bool(n) != seeded for n in (len(fronts), len(world.slab_ribbons), len(world.slab_inventory))):
        raise ValueError("Unexpected slab initialization")
    plates = {p.plate_id: p for p in world.plates}
    midpoints = [contact_fronts.front_world_midpoint_and_upper_normal(f, plates)[0] for f in fronts]
    return dict(seeded=len(fronts), seeded_km=sum(f.length_m for f in fronts) / 1000,
                oriented_coverage=coverage(midpoints, trenches) if seeded else 0,
                ledger_residual=slabs.ledger_residual(*stores), opening_m3=world.slab_ledger.opening_balance_m3)


def modern(points):
    from app import real_plates

    grid, codes = real_plates.load_plate_owner_grid()
    owner = grid[real_plates._exact_grid_rowcol(points)]
    regions = {}
    velocities = np.full_like(points, np.nan)
    for plate in real_plates.load_major_plates():
        mask = owner == codes.index(plate.code)
        regions[plate.name] = mask
        velocities[mask] = np.cross(plate.omega, points[mask]) * RADIUS_KM * 1e5
    return velocities, regions


def ownership(world, points):
    nodes = [p.all_points_and_elevation()[0] for p in world.plates]
    owner = np.repeat([p.plate_id for p in world.plates], [len(chunk) for chunk in nodes])
    _, nearest = cKDTree(np.vstack(nodes)).query(points)
    return owner[nearest]


def predict(world, points, ids):
    from app import torque

    omegas = torque.solve_plates_quasistatic(world)
    predicted = np.cross([omegas[i] for i in ids], points) * RADIUS_KM * 1e5
    if not np.isfinite(predicted).all():
        raise ValueError("Nonfinite solved velocity")
    return predicted


def score(points, predicted, references, regions):
    result = {f"vs_{name}": compare(points, predicted, target) for name, target in references.items()}
    # Fitting a spin within each plate would erase the rigid motion under test.
    a = remove_spin(points, predicted)
    b = remove_spin(points, references["merdith"])
    result["regions_vs_merdith"] = {name: vector_errors(a[m], b[m]) for name, m in regions.items()}
    return result


def solve(path, arm, points, trenches):
    from app import persistence

    start = time.monotonic()
    with path.open("rb") as stream:
        world = persistence.load_world_file(stream)
    if world.elapsed_years or world.steps_taken:
        raise ValueError("Expected an unstepped Earth save")
    result = dict(seed=world.seed, density=world.node_density, plates_in_save=len(world.plates))
    if arm == "empty":
        configure_empty(world)
    if arm != "saved":
        result.update(inspect_slabs(world, trenches, arm == "seeded"))
    ids = ownership(world, points)
    predicted = predict(world, points, ids)
    result.update(motion(points, predicted, ids, grid_size=len(points)))
    result["seconds"] = round(time.monotonic() - start, 2)
    return result, predicted, ids


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in (*INPUTS, "merdith", "muller", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--fields", type=Path)
    args = parser.parse_args()
    for name, expected in INPUTS.items():
        with getattr(args, name).open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
                raise ValueError(f"Unexpected {name} input")
    trenches = np.load(args.trenches)
    with np.load(args.merdith) as first, np.load(args.muller) as second:
        points = first["points"]
        np.testing.assert_array_equal(points, second["points"])
        refs = dict(merdith=first["velocities"], muller=second["velocities"])
    if len(points) != 20000 or not np.isfinite(list(refs.values())).all():
        raise ValueError("Expected two complete present-day fields")
    refs["morvel"], regions = modern(points)
    output = {"sha256": INPUTS, "muller_vs_merdith": compare(points, refs["muller"], refs["merdith"])}
    fields = dict(points=points, **refs)
    for arm in ("saved", "empty", "seeded"):
        path = args.v3 if arm == "seeded" else args.v2
        result, fields[arm], ids = solve(path, arm, points, trenches)
        np.testing.assert_array_equal(fields.setdefault("owner", ids), ids)
        result.update(score(points, fields[arm], refs, regions))
        output[arm] = result
        print(arm, result["vs_merdith"], flush=True)
    args.out.write_text(json.dumps(output, indent=2, allow_nan=False) + "\n")
    if args.fields:
        np.savez(args.fields, **fields)


if __name__ == "__main__":
    main()
