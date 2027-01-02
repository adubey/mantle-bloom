"""Fit static convection strengths to the v3 plate-velocity residual (#1191).

    PYTHONPATH=backend backend/.venv/bin/python bin/debug/fit_earth_flow.py \
        --v3 "$(bin/b2_saves.py resolve earth-etopo-v3.bloom)" --fields "$DATA/velocity-fields.npz" \
        --save "$SAVES/earth-etopo-v3-flow.bloom" --out analysis/issue1191/earth-flow.json

Use the local --fields export from earth_trench_motion.py. Never overwrites a save.
"""

import argparse
import hashlib
import json
import os
import time
from dataclasses import replace
from pathlib import Path
from tempfile import NamedTemporaryFile

import numpy as np
from scipy.optimize import lsq_linear

from earth_trench_motion import INPUTS, modern, ownership, predict, score
from lesson_earth_inputs import version_id
from plate_reconstruction import remove_spin, vector_errors

NAME = "ETOPO Earth v3 (calibrated flow)"


def fit_strengths(response, residual):
    """Unit columns correspond to the builder's cap. Penalize mean squared cap fraction."""
    n, k = len(residual), response.shape[1]
    system = np.vstack((response, np.eye(k) * np.sqrt(n / k)))
    target = np.r_[residual.ravel(), np.zeros(k)]
    fit = lsq_linear(system, target, bounds=(-1, 1), method="bvls")
    if not fit.success:
        raise ValueError(fit.message)
    return fit.x


def calibrate(world, points, ids, base, target):
    from app import mantle

    centers = world.mantle_centers
    cap = 4 * mantle.MANTLE_FLOW_REFERENCE_RATE
    response = np.empty((points.size, len(centers)))
    for j, center in enumerate(centers):
        # A single active centre keeps all the slab-driven flow and contact forces.
        world.mantle_centers = [replace(center, strength=cap)]
        delta = predict(world, points, ids) - base
        response[:, j] = remove_spin(points, delta).ravel()
        if (j + 1) % 10 == 0:
            print(j + 1, "of", len(centers), flush=True)
    residual = remove_spin(points, target - base)
    weights = fit_strengths(response, residual)
    return [replace(c, strength=float(w * cap)) for c, w in zip(centers, weights, strict=True)]


def improves(original, new):
    return (new["vector_rmse_cm_yr"] < original["vector_rmse_cm_yr"]
            and new["speed_mae_cm_yr"] < original["speed_mae_cm_yr"]
            and new["within_30_deg"] > original["within_30_deg"])


def load_v3(path):
    from app import persistence

    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != INPUTS["v3"]:
            raise ValueError("Expected original v3")
        stream.seek(0)
        return persistence.load_world_file(stream)


def publish(args, centers, points, ids, expected):
    from app import persistence, slabs

    # Reload a pristine world to keep transient caches from the fit out of the file.
    world = load_v3(args.v3)
    world.mantle_flow_multiplier = 1.0
    world.mantle_centers = centers
    with NamedTemporaryFile(dir=args.save.parent, suffix=".bloom") as tmp:
        tmp.write(persistence.save_world_bytes(world, name=NAME))
        tmp.flush()
        del world
        tmp.seek(0)
        saved = persistence.load_world_file(tmp, enforce_size_limits=True)
        if (saved.elapsed_years or saved.steps_taken or saved.pinned_omegas or saved.mantle_flow_multiplier != 1
                or not slabs.ledger_closes(saved.slab_ribbons, saved.slab_inventory, saved.slab_ledger)):
            raise ValueError("Invalid saved world")
        np.testing.assert_array_equal(ownership(saved, points), ids)
        actual = predict(saved, points, ids)
        np.testing.assert_allclose(actual, expected, atol=1e-8, rtol=0)
        tmp.seek(0)
        entry = dict(name=NAME, object=args.save.name, sha256=hashlib.file_digest(tmp, "sha256").hexdigest(),
                     parent_sha256=INPUTS["v3"], seed=saved.seed, node_density=saved.node_density,
                     climate_density=saved.climate_density, strengths_rad_yr=[c.strength for c in saved.mantle_centers])
        os.link(tmp.name, args.save)
    return dict(version=version_id(entry), entry=entry, reload_max_abs_cm_yr=float(np.max(np.abs(expected - actual))))


def run(args, fields):
    if args.save.exists():
        raise FileExistsError(args.save)
    world = load_v3(args.v3)
    points, ids, base = fields["points"], fields["owner"], fields["seeded"]
    np.testing.assert_array_equal(ownership(world, points), ids)
    np.testing.assert_allclose(predict(world, points, ids), base, rtol=0, atol=1e-8)
    morvel, regions = modern(points)
    refs = dict(merdith=fields["merdith"], muller=fields["muller"], morvel=morvel)
    target = refs["merdith"]
    original = vector_errors(remove_spin(points, base), remove_spin(points, target))
    world.mantle_flow_multiplier = 1.0
    restored = score(points, predict(world, points, ids), refs, regions)
    print("v2 flow on v3", restored["vs_merdith"], flush=True)
    centers = calibrate(world, points, ids, base, target)
    world.mantle_centers = centers
    predicted = predict(world, points, ids)
    del world
    fitted = score(points, predicted, refs, regions)
    print("refitted", fitted["vs_merdith"], flush=True)
    output = dict(restored=restored, fitted=fitted)
    if improves(original, fitted["vs_merdith"]):
        output.update(publish(args, centers, points, ids, predicted))
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("v3", "fields", "save", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    start = time.monotonic()
    with np.load(args.fields) as fields:
        output = run(args, fields)
    output["seconds"] = round(time.monotonic() - start, 2)
    args.out.write_text(json.dumps(output, indent=2, allow_nan=False) + "\n")


if __name__ == "__main__":
    main()
