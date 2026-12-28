"""Time a single world's staged steps and check #1403's exact references.

PYTHONHASHSEED=0 PYTHONPATH=backend backend/.venv/bin/python bin/debug/profile_step_scaling.py \
    generated "$(bin/b2_saves.py resolve made-up-seed2095303944-d4-settled.bloom)" \
    --threads 4 --out "$CAP/generated-4.json"

Omit --threads for the application's defaults. Use --components in a separate
process to trace the lake solver. --record runs profile_combined.py instead,
with --out naming a fresh directory (see that script for bundle setup). Check
the compute budget before each run. Compare recordings with compare_animation_exact.py.
"""
import argparse
import hashlib
import json
import os
import resource
import runpy
import sys
import threading
import time
from collections import defaultdict
from functools import partial
from pathlib import Path


def configure_workers(count):
    # Native pools can initialize on import. This script runs once per process.
    if count is None:
        return
    if count < 1:
        raise SystemExit("--threads must be positive")
    for key in ("RAYON_NUM_THREADS", "OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS",
                "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS", "NUMEXPR_NUM_THREADS"):
        os.environ[key] = str(count)
    from app import plates
    from app.hydroclimate import climate_moisture

    # The SciPy lookups in climate use plates.query_workers. SpatialIndex
    # lookups ignore workers and use the global Rayon pool instead.
    original = plates.query_workers
    plates.query_workers = lambda n: count if original(n) == -1 else 1
    if count == 1:
        executor = climate_moisture.ThreadPoolExecutor
        climate_moisture.ThreadPoolExecutor = lambda max_workers: executor(max_workers=min(count, max_workers))


def instrument(stats):
    from app import torque
    from app.hydroclimate import climate, climate_moisture, climate_wind, ice_sheet, lakes

    def wrap(module, name):
        original = getattr(module, name)

        def timed(*args, **kwargs):
            wall, cpu, caller = time.perf_counter(), time.process_time(), time.thread_time()
            result = original(*args, **kwargs)
            row = stats[name]
            row["wall"] += time.perf_counter() - wall
            row["cpu"] += time.process_time() - cpu
            row["caller"] += time.thread_time() - caller
            row["calls"] += 1
            return result

        setattr(module, name, timed)

    wrap(climate, "compute_climate")
    wrap(climate_wind, "compute_seasonal_winds")
    wrap(climate_moisture, "compute_seasonal_moisture")
    wrap(ice_sheet, "step_ice")
    wrap(torque, "solve_plates_quasistatic")
    wrap(lakes, "solve_lakes_prognostic")
    wrap(lakes, "_ordered_spill_bodies")


def replay(args):
    import animation_exact
    from app import main, persistence, render_image

    reference = Path(__file__).resolve().parents[2] / "analysis/exploration-lake-mapping-cache"
    shared = json.loads((reference / f"{args.world}.json").read_text())["shared"]
    config = shared["config"]
    raw = args.save.read_bytes()
    if hashlib.sha256(raw).hexdigest() != config["sha256"]:
        raise ValueError("Unexpected save checksum")
    session = main._wire_session(main._registry.create())
    world = session.world = persistence.load_world_bytes(raw)
    del raw
    world.lake_step_years = 50
    if any(getattr(world, k) != v for k, v in config["controls"].items()):
        raise ValueError("Unexpected simulation controls")
    stats = defaultdict(lambda: dict(calls=0, wall=0., cpu=0., caller=0.))
    instrument(stats)
    if args.components:
        from lake_components import LakeComponents
        trace = LakeComponents()
        trace.install()
    results = dict(world=args.world, threads=args.threads, steps=[], phases=stats)
    checkpoints = shared["checkpoints"]
    if args.reference:
        base = json.loads(args.reference.read_text())
        if base["world"] != args.world or base["threads"] is not None or len(base["steps"]) != len(checkpoints):
            raise ValueError("Reference must be a complete default run of this world")
        checkpoints = [row["state"] for row in base["steps"]]
    elif not args.historical:
        current = reference.parent / "issue1403/checkpoints.json"
        checkpoints = json.loads(current.read_text())[args.world]
    for i, expected in enumerate(checkpoints, 1):
        stop = threading.Event()
        step = partial(main._animate_step, session)
        wall, cpu, caller = time.perf_counter(), time.process_time(), time.thread_time()
        done = render_image._run_cancellable_step(world, step, 10_000, stop)
        elapsed = dict(wall=time.perf_counter() - wall, cpu=time.process_time() - cpu,
                       caller=time.thread_time() - caller)
        if not done or world.elapsed_years != i * 10_000:
            raise ValueError("Missing step")
        state = animation_exact.fingerprint(world)
        elapsed["different"] = [k for k in expected if state[k] != expected[k]]
        elapsed["state"] = {k: state[k] for k in ("manifest", "arrays", "count")}
        results["steps"].append(elapsed)
        print(args.world, args.threads, i, elapsed["wall"], elapsed["different"], flush=True)
    if args.components:
        results["components"] = trace.report()
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    results["peak_gib"] = peak / (2**30 if sys.platform == "darwin" else 2**20)
    with args.out.open("x") as file:
        json.dump(results, file, indent=2)
    if any(r["different"] for r in results["steps"]):
        raise SystemExit("Checkpoint mismatch")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("world", choices=("generated", "earth"))
    parser.add_argument("save", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--threads", type=int)
    comparison = parser.add_mutually_exclusive_group()
    comparison.add_argument("--reference", type=Path, help="Override the recorded 2439bad0 reference")
    comparison.add_argument("--historical", action="store_true", help="Check the older mapping-cache hashes")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--components", action="store_true")
    mode.add_argument("--record", action="store_true")
    args = parser.parse_args()
    if os.getenv("PYTHONHASHSEED") != "0" or not __debug__:
        parser.error("Use PYTHONHASHSEED=0 and enable assertions")
    if args.out.exists():
        parser.error("--out must be a fresh path")
    configure_workers(args.threads)
    if args.record:
        if args.reference or args.historical:
            parser.error("Compare recordings separately with compare_animation_exact.py")
        os.environ["PROFILE_EXACT"] = "1"
        recorder = Path(__file__).with_name("profile_combined.py")
        reference = recorder.resolve().parents[2] / "analysis/exploration-lake-mapping-cache"
        config = json.loads((reference / f"{args.world}.json").read_text())["shared"]["config"]
        if hashlib.sha256(args.save.read_bytes()).hexdigest() != config["sha256"]:
            parser.error("Unexpected save checksum")
        frames = str(config["frames"])
        sys.argv = [str(recorder), str(args.save), str(args.out), frames, "1", "0"]
        runpy.run_path(str(recorder), run_name="__main__")
    else:
        replay(args)


if __name__ == "__main__":
    main()
