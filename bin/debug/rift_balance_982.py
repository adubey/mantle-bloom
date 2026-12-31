"""Replay one 20 Myr arm from seed 982386171. Run sequentially in the two trees.

From each model root, with DRIVER pointing to this script on the candidate branch:
PYTHONPATH=backend backend/.venv/bin/python "$DRIVER" SAVE OUT control
PYTHONPATH=backend backend/.venv/bin/python "$DRIVER" SAVE OUT experiment
Use an empty OUT for a new comparison. Resume at the last complete checkpoint
by repeating the same command. A restart is recorded in the next block.
"""

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import resource
import subprocess
import time
from unittest.mock import patch

import numpy as np

from app import continental_ledger, merge_split, npz_save, persistence, slabs, world
from slab_scorer import PlateLifecycleTracker

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / "analysis/issue797/seed982386171-10k/candidates.json"
SHA = "2826283850b1be9288c13eb7aaba49ab22454fd75c71e12410c1f24ed4114409"
START = 85_060_000
DT = 10_000
MODELS = {"control": "804939c8", "experiment": "fe44d63d"}


def write(path, data):
    tmp = path.with_suffix(path.suffix + ".part")
    tmp.write_bytes(data)
    tmp.replace(path)


def encode(obj):
    return json.dumps(obj, default=float, allow_nan=False).encode()


def row_for(w, previous, discard, events, n_splits):
    s = w.stats_history[-1]
    rt = w.rift_runtime
    ids = {p.plate_id for p in w.plates}
    ledger = w.continental_material_ledger
    tracker = PlateLifecycleTracker(w)
    tracker.observe_topology(w, events, w.elapsed_years / 1e6)
    radius = w.planet_radius_km * 1000
    areas = sorted(float(p.node_areas_m2().sum()) / radius**2 for p in w.plates)
    return dict(
        year=w.elapsed_years,
        plates=len(ids),
        gains=sorted(ids - previous),
        losses=sorted(previous - ids),
        splits=tracker.births_rift_split,
        recorded=len(rt.events) - n_splits,
        fragments=tracker.births_defrag_spawn,
        merged=tracker.deaths_merged,
        subducted=tracker.deaths_subducted,
        negligible=tracker.deaths_negligible,
        events=events,
        large=sum(a >= 0.25 for a in areas),
        top7=sum(areas[-7:]) / sum(areas),
        largest=areas[-1] / sum(areas),
        growing=sum(bool(p.d_eps.any()) for p in rt.steps.values()),
        strain_km2=sum(np.dot(p.areas, p.d_eps) for p in rt.steps.values()) / 1e6,
        max_broken=max((p.broken_share for p in rt.steps.values()), default=0),
        land=100 * s["land_fraction"],
        stale=bool(s["land_fraction_stale"]),
        area=s["total_land_area_dedup_km2"],
        craton_destroyed=s["craton_destroyed_km3"],
        sea_level=w.sea_level_m,
        discard_km3=(ledger["discarded_marine_sediment_m3"] - discard) / 1e9,
        continental=abs(continental_ledger.balance_error_m3(w))
        / ledger["initial_continental_m3"],
        slab=abs(
            slabs.ledger_residual(w.slab_ribbons, w.slab_inventory, w.slab_ledger)
        ),
        rift=max(rt.ledger_gap.values(), default=0),
    )


def take_step(w, discard):
    previous = {p.plate_id for p in w.plates}
    n_splits = len(w.rift_runtime.events) if w.rift_runtime is not None else 0
    events = []
    apply = merge_split.apply_topology_changes

    def capture(*args, **kwargs):
        messages = apply(*args, **kwargs)
        events.extend(messages)
        return messages

    with patch.object(merge_split, "apply_topology_changes", capture):
        world.step_world(w, years=DT)
    return row_for(w, previous, discard, events, n_splits)


def open_arm(args, folder, start):
    data = args.save.read_bytes()
    assert hashlib.sha256(data).hexdigest() == SHA
    w = persistence.load_world_bytes(data)
    assert w.seed == 982386171 and w.elapsed_years == START and len(w.plates) == 12
    discard = w.continental_material_ledger["discarded_marine_sediment_m3"]
    params = json.loads(CONFIG.read_text())[
        "control" if args.arm == "control" else "candidate"
    ]
    initial = [
        dict(land=100 * s["land_fraction"], area=s["total_land_area_dedup_km2"])
        for s in w.stats_history[-100:]
    ]
    meta = dict(
        initial=initial,
        discard=discard,
        config=params,
        sha256=SHA,
        surface=4 * math.pi * w.planet_radius_km**2,
        model=MODELS[args.arm],
    )
    if start:
        assert json.loads((folder / "meta.json").read_text()) == meta
        del w
        w = persistence.load_world_bytes((folder / f"{start:04}.bloom").read_bytes())
    else:
        w.rift_line_params = params["rift_line_params"].copy()
        for k, v in params["world_knobs"].items():
            setattr(w, k, v)
        write(folder / "meta.json", encode(meta))
    assert w.elapsed_years == START + DT * start and w.steps_taken == 8506 + start
    assert w.rift_line_params == params["rift_line_params"]
    assert all(getattr(w, k) == v for k, v in params["world_knobs"].items())
    assert w.ocean_erosion_multiplier == w.glacier_erosion_multiplier == 2
    return w, discard


def run(args):
    assert Path(world.__file__).resolve() == Path("backend/app/world.py").resolve()
    subprocess.run(
        ["git", "diff", "--exit-code", MODELS[args.arm], "--", "backend"], check=True
    )
    folder = args.out / args.arm
    folder.mkdir(parents=True, exist_ok=True)
    start = max((int(p.stem) for p in folder.glob("[0-9]*.json")), default=0)
    if start == 2000:
        return
    check = subprocess.run(
        [
            "python3",
            "bin/compute_budget.py",
            "check",
            "--run",
            "sim",
            "--gb",
            "3" if args.arm == "experiment" else "6",
            "--exclude-pid",
            str(os.getpid()),
        ]
    )
    if check.returncode:
        raise SystemExit(check.returncode)
    then = time.monotonic()
    w, discard = open_arm(args, folder, start)
    print(args.arm, "starting at step", start, w.rift_line_params, flush=True)
    rows = []
    for i in range(start + 1, 2001):
        row = take_step(w, discard)
        assert row["year"] == START + i * DT
        rows.append(row)
        write(folder / "live.json", encode(rows))
        if i % 10 == 0 or row["events"] or i in (1, 12):
            print(
                args.arm,
                i,
                round(time.monotonic() - then, 1),
                row["plates"],
                round(row["land"], 4),
                row["events"],
                flush=True,
            )
        if i % 100:
            continue
        payload = npz_save.save_world_v5(
            w, profile="exact", name=f"982386171 {args.arm} {i}", compress=True
        )
        write(folder / f"{i:04}.bloom", payload)
        if i == 2000:
            write(args.out / f"{args.arm}.bloom", payload)
        block = dict(
            rows=rows,
            sha256=hashlib.sha256(payload).hexdigest(),
            restart=bool(start and i == start + 100),
            seconds=time.monotonic() - then,
            peak_rss=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        )
        write(folder / f"{i:04}.json", encode(block))
        print("checkpoint", args.arm, i, block["sha256"], flush=True)
        del payload
        rows = []
        then = time.monotonic()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("save", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("arm", choices=MODELS)
    run(parser.parse_args())
