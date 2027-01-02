"""Guide a width-two Pangaea beam in 10 Myr intervals (#1191).

    PYTHONPATH=backend backend/.venv/bin/python bin/debug/pangaea_beam.py \
        "$CONTROL" "$REFERENCES" "$OUT"

Add --through 200 to continue from 50 Myr to the present.
Use pangaea_ages.py and pangaea_boundaries.py first. One process, no concurrent
worlds stepping. Repeating with the same inputs resumes completed intervals.
"""

import argparse
import hashlib
import json
import traceback
from pathlib import Path
from time import monotonic
from unittest.mock import patch

import numpy as np

from app import mantle, merge_split, persistence
from atlantic_flow import CAP, SCALE, scaled
from earth_plate_speed import fibonacci
from earth_trench_motion import ownership, predict
from fit_earth_flow import fit_strengths
from pangaea_motion import advance, check_start, distance
from pangaea_score import measure, read_world

# Gain on the fitted field, rift capacity relative to the original save,
# absolute slab pull fraction, defer otherwise eligible collision mergers.
ACTIONS = {"A": (1.0, 1.0, 0.72, False), "B": (0.8, 2.0, 0.36, False), "C": (1.0, 4.0, 0.18, True)}
CENTERS = [mantle.ConvectionCenter(p, CAP, mantle.FIT_CENTER_FALLOFF_RAD) for p in fibonacci(42)]


def target_velocity(start, goal):
    # A great-circle tangent to the next target includes correction for accumulated drift.
    tangent = goal - (start * goal).sum(axis=1, keepdims=True) * start
    norm = np.linalg.norm(tangent, axis=1, keepdims=True)
    speed = np.minimum(distance(start, goal) / 100, 15)
    return tangent / np.maximum(norm, 1e-12) * speed[:, None]


def fit(world, markers, target):
    """Probe a disposable parent. No solver scratch is shared with the children."""
    ids = ownership(world, markers)
    world.mantle_centers = []
    world.mantle_flow_multiplier = 1.0
    world.slab_pull_fraction = 0.36
    base = predict(world, markers, ids)
    columns = []
    for center in CENTERS:
        world.mantle_centers = [center]
        columns.append((predict(world, markers, ids) - base).ravel())
    return fit_strengths(np.column_stack(columns), target_velocity(markers, target) - base)


def configure(world, action, weights, capacity):
    gain, factor, pull, defer = ACTIONS[action]
    world.mantle_flow_multiplier = 1.0
    world.mantle_centers = scaled(CENTERS, weights * gain)
    world.rift_line_params["k_cap"] = capacity * factor
    world.slab_pull_fraction = pull
    flow = mantle.flow_at(fibonacci(2000), world.mantle_centers)
    return defer, float(np.linalg.norm(flow, axis=1).max() * SCALE)


def evolve(world, markers, defer):
    # Preserve eligibility clocks and the original draw. Only suppress the collision
    # merge, leaving the separate deep-overlap backstop and physical splits intact.
    original = merge_split.update_collision_progress
    withheld = []

    def collision_step(w, years):
        ready = original(w, years)
        if defer and ready:
            withheld.append([int(w.elapsed_years / 1e6), *map(int, ready[0])])
            return []
        return ready

    with patch.object(merge_split, "update_collision_progress", collision_step):
        for _ in range(10):
            markers = advance(world, markers)
    return markers, withheld


def select(rows, width=2):
    valid = [row for row in rows if "failure" not in row]
    if len(valid) < width:
        raise ValueError("Too few scorable candidates to continue the beam")
    return sorted(valid, key=lambda row: (row["total"], row["path"]))[:width]


def write_json(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n")
    tmp.replace(path)


def branch(parent, previous, path, weights, capacity, tracks, root, out, folder=None, allow_mergers=False):
    start = monotonic()
    world = read_world(parent)
    if path[-1] == "F":
        defer, peak = False, 0.0
    else:
        defer, peak = configure(world, path[-1], weights, capacity)
    after, withheld = evolve(world, previous, defer and not allow_mergers)
    metrics = measure(world, previous, after, tracks, len(path), root, out)
    folder = folder or out
    (folder / f"{path}.bloom").write_bytes(persistence.save_world_bytes(world, name=f"Pangaea {path}"))
    np.save(folder / f"{path}.npy", after)
    print(path, round(metrics["mean_km"]), round(metrics["iou"], 3), round(metrics["boundary_f1"], 3),
          "deferred", len(withheld), "time", round(monotonic() - start, 1), flush=True)
    return dict(path=path, peak_cm_yr=peak, withheld=withheld, **metrics)


def try_child(parent, previous, source, action, weights, capacity, tracks, root, out):
    path = source["path"] + action
    try:
        row = branch(parent, previous, path, weights, capacity, tracks, root, out)
    except np.linalg.LinAlgError as error:
        # A late singular solve in one child cannot give it a score (#1191).
        # Keep the failed attempt in the audit trail. Controls and replays still fail fast.
        traceback.print_exc()
        frames = [f for f in traceback.extract_tb(error.__traceback__) if Path(f.filename).parent.name == "app"]
        where = [f"{Path(f.filename).name}:{f.lineno} {f.name}" for f in frames]
        return dict(path=path, age_ma=200 - 10 * len(path), failure=str(error), stack=where)
    row["total"] = source["total"] + row["loss"]
    return row


def checkpoint(out, first, initial, path):
    if not path:
        return first, initial
    return out / f"{path}.bloom", np.load(out / f"{path}.npy")


def replay(report, first, tracks, root, out, capacity, allow_mergers):
    """Replay the recorded path without fitting or reselecting, in a separate folder."""
    plan = json.loads(report.read_text())
    winner = plan["winner"]
    if len(plan["steps"]) != len(winner) or len(winner) != len(tracks) - 1 or not set(winner) <= ACTIONS.keys():
        raise ValueError("Set --through to the replay duration in Myr")
    folder = out / ("normal-mergers" if allow_mergers else "replay")
    records = []
    folder.mkdir(exist_ok=True)
    for i, step in enumerate(plan["steps"], 1):
        name = winner[:i]
        parent, previous = checkpoint(folder, first, tracks[0], name[:-1])
        weights = np.array(step["weights"][name[:-1] or "start"])
        measured = branch(parent, previous, name, weights, capacity, tracks, root, out, folder, allow_mergers)
        if allow_mergers:
            records.append(measured)
            continue
        recorded = next(r for r in step["candidates"] if r["path"] == name)
        if measured["withheld"] != recorded["withheld"]:
            raise ValueError("Different collision draws")
        for key, value in measured.items():
            if key not in ("withheld", "path"):
                np.testing.assert_allclose(value, recorded[key], atol=1e-9, rtol=1e-10)
        print("verified", name, flush=True)
    if allow_mergers:
        write_json(folder / "scores.json", records)


def extend_manifest(manifest, config):
    """Permit extra ages, but never change or drop the inputs to completed rounds."""
    if manifest.exists():
        saved = json.loads(manifest.read_text())
        original = saved.pop("sha256")
        settings = {key: value for key, value in config.items() if key != "sha256"}
        if saved != json.loads(json.dumps(settings)) or not original.items() <= config["sha256"].items():
            raise ValueError("Use a new output directory for different inputs")
    write_json(manifest, config)


def run(control, root, out, replay_file=None, allow_mergers=False, through=50):
    count = through // 10
    first = control / "pangaea-reconstructed-0.bloom"
    initial = read_world(first)
    check_start(initial)
    capacity = initial.rift_line_params["k_cap"]
    with np.load(root / "sites.npz") as sites:
        tracks = sites["tracks"][:count + 1]
    if tracks.shape != (count + 1, 52, 3):
        raise ValueError("Expected 52 sites at each checkpoint")
    with np.load(control / "0.npz") as saved:
        np.testing.assert_array_equal(tracks[0, :15], saved["markers"])
    inputs = [first, root / "sites.npz"] + [base / f"{key}-{age}.npz" for age in range(200 - through, 201, 10)
                                          for base, key in ((out, "owners"), (root, "coasts"))]
    config = dict(actions=ACTIONS, capacity=capacity, centers=len(CENTERS),
                  sha256={p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in inputs})
    extend_manifest(out / "config.json", config)
    if replay_file:
        return replay(replay_file, first, tracks, root, out, capacity, allow_mergers)
    beam = [dict(path="", total=0.0)]
    for step in range(1, count + 1):
        dest = out / f"step-{step}.json"
        if dest.exists():
            beam = select(json.loads(dest.read_text())["candidates"])
            continue
        fits, candidates = {}, []
        for source in beam:
            name = source["path"]
            parent, previous = checkpoint(out, first, tracks[0], name)
            weights = fit(read_world(parent), previous, tracks[step])
            fits[name or "start"] = weights.tolist()
            for action in ACTIONS:
                row = try_child(parent, previous, source, action, weights, capacity, tracks, root, out)
                candidates.append(row)
        parent, previous = checkpoint(out, first, tracks[0], "F" * (step - 1))
        free = branch(parent, previous, "F" * step, None, capacity, tracks, root, out)
        beam = select(candidates)
        write_json(dest, dict(weights=fits, candidates=candidates, free=free, kept=[r["path"] for r in beam]))
        print("kept", [r["path"] for r in beam], flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("control", "root", "out"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--through", type=int, choices=range(10, 201, 10), default=50, help="Elapsed Myr")
    parser.add_argument("--replay", type=Path, help="Verify the winner from beam.json without searching")
    parser.add_argument("--allow-mergers", action="store_true", help="Replay with ordinary merger draws")
    args = parser.parse_args()
    if args.allow_mergers and not args.replay:
        parser.error("--allow-mergers requires --replay")
    run(args.control, args.root, args.out, args.replay, args.allow_mergers, args.through)
