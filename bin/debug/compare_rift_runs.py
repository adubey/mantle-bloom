"""Step one save and record the rift state and timing of every step, to compare two trees or settings (#1419).

Usage (follow the compute-budget skill first; use the venv of the tree given as BACKEND):
    python bin/debug/compare_rift_runs.py run BACKEND SAVE OUT.json [--steps 100] [--years 1e5] [--screen LIMIT]
    python bin/debug/compare_rift_runs.py diff CONTROL.json OTHER.json

The climate and biomes are off and the split method is `rift_lines`. A step's digest covers each plate's rift
damage, columns, elevation and rotation, so equal digests mean the two runs agree to the bit.
"""

import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

import numpy as np

FIELDS = ("rift_strain", "rift_warm_strain", "rift_broken", "crustal_thickness_m", "mantle_lithosphere_thickness_m", "elevation")


def run(args) -> None:
    sys.path.insert(0, str(Path(args.backend).resolve()))
    from app import persistence, rift_damage
    from app import world as world_mod

    world = persistence.load_world_bytes(Path(args.save).read_bytes(), enforce_size_limits=False)
    world.simulate_climate_biomes = False
    world.split_method = "rift_lines"
    if args.screen is not None:
        world.rift_line_params = {**world.rift_line_params, "screen_limit": args.screen}
    spent = {"pass": 0.0, "screen": 0.0}

    def timed(module, name, key):
        inner = getattr(module, name, None)
        if inner is None:  # the baseline tree has no screen
            return

        def wrapper(*a, **k):
            start = time.perf_counter()
            try:
                return inner(*a, **k)
            finally:
                spent[key] += time.perf_counter() - start

        setattr(module, name, wrapper)

    timed(rift_damage, "damage_pass", "pass")
    timed(rift_damage, "record_screen_pull", "screen")
    rows = []
    for _ in range(args.steps):
        spent.update({"pass": 0.0, "screen": 0.0})
        start = time.perf_counter()
        world_mod.step_world(world, args.years)
        digest = hashlib.sha256()
        strained = broken = 0
        for plate in sorted(world.plates, key=lambda p: p.plate_id):
            digest.update(f"{plate.plate_id}:{plate.node_count()}".encode())
            digest.update(np.asarray(plate.omega, float).tobytes())
            for name in FIELDS:
                digest.update(np.ascontiguousarray(plate.collect(name)).tobytes())
            strained += int((plate.collect("rift_strain") > 0).sum())
            broken += int(plate.collect("rift_broken").astype(bool).sum())
        state = world.rift_runtime
        rows.append(dict(seconds=time.perf_counter() - start, pass_s=spent["pass"], screen_s=spent["screen"], digest=digest.hexdigest(),
                         plates=len(world.plates), strained=strained, broken=broken, splits=len(state.events),
                         skipped=state.counters.get("screen_skipped", 0), line_steps=state.counters["line_steps"] + state.counters["line_none"]))
        Path(args.out).write_text(json.dumps(rows))
    print(f"steps {len(rows)} pass {np.median([r['pass_s'] for r in rows]):.3f} s screen {np.median([r['screen_s'] for r in rows]):.3f} s "
          f"step {np.median([r['seconds'] for r in rows]):.3f} s (medians); skipped {rows[-1]['skipped']} of "
          f"{rows[-1]['skipped'] + rows[-1]['line_steps']} plate-passes; strained {rows[-1]['strained']} splits {rows[-1]['splits']}")


def diff(args) -> None:
    a, b = (json.loads(Path(p).read_text()) for p in (args.control, args.other))
    differing = [i + 1 for i, (x, y) in enumerate(zip(a, b)) if x["digest"] != y["digest"]]
    total = lambda rows, key: sum(r[key] for r in rows)  # noqa: E731
    print(f"{min(len(a), len(b))} steps compared, {len(differing)} differ" + (f", first at step {differing[0]}" if differing else ""))
    for key in ("strained", "broken", "splits", "plates"):
        print(f"  final {key}: {a[-1][key]} vs {b[-1][key]}")
    saved = (total(a, "pass_s") - total(b, "pass_s") - total(b, "screen_s") + total(a, "screen_s")) / min(len(a), len(b))
    print(f"  pass {total(a, 'pass_s'):.1f} s vs {total(b, 'pass_s'):.1f} s, screen {total(b, 'screen_s'):.1f} s, "
          f"step {total(a, 'seconds'):.1f} s vs {total(b, 'seconds'):.1f} s; net saving {saved:.3f} s per step")


parser = argparse.ArgumentParser(description=__doc__)
sub = parser.add_subparsers(required=True)
one = sub.add_parser("run")
one.add_argument("backend")
one.add_argument("save")
one.add_argument("out")
one.add_argument("--steps", type=int, default=100)
one.add_argument("--years", type=float, default=1e5)
one.add_argument("--screen", type=float)
one.set_defaults(func=run)
two = sub.add_parser("diff")
two.add_argument("control")
two.add_argument("other")
two.set_defaults(func=diff)
arguments = parser.parse_args()
arguments.func(arguments)
