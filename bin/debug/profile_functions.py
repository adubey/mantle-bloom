"""Reproduce docs/profiling.md from the repo root after setup and a compute budget check.

    PYTHONHASHSEED=0 PYTHONPATH=backend backend/.venv/bin/python bin/debug/profile_functions.py wall
    PYTHONHASHSEED=0 PYTHONPATH=backend backend/.venv/bin/python bin/debug/profile_functions.py functions
    PYTHONHASHSEED=0 PYTHONPATH=backend backend/.venv/bin/python bin/debug/profile_functions.py animation

Run each mode in a fresh process. For the same operations as wall, functions
prints self and cumulative times and phases uses the existing span tracer on
the five steps. Animation times a separate MP4 stream.
"""
import argparse
import cProfile
import pstats
from collections import defaultdict
from contextlib import nullcontext
from statistics import mean, median
from time import perf_counter
from unittest.mock import patch

import numpy as np

from app import animation_render, render_image, world

MAP = ("eckert4", "combined", 2200, 1222)
YEARS = 10_000
GENERATION = dict(seed=0, node_density=4.0, climate_density=4.0, fluid_density=2.0)


def fresh_world(generate):
    planet = generate(**GENERATION, keep_land_off_poles=True)
    # Match the time and split controls applied after Generate in uiDefaults.ts.
    planet.lake_step_years = 50
    planet.split_method = "rift_lines"
    planet.mantle_flow_multiplier = 0.0
    return planet


def report(name, profile, count):
    stats = pstats.Stats(profile)
    print(f"\n{name}: {count} operations, {stats.total_tt:.4f} s profiled")
    print("* self exceeds inclusive time, check for overlapping threads")
    print("calls   self_s   self_%   self_ms/op   self_ms/call   inclusive_s   function")
    for key, (_, calls, own, total, _) in sorted(stats.stats.items(), key=lambda item: -item[1][2]):
        if max(own, total) < stats.total_tt * 0.005:
            continue
        flag = "* " if own > total else ""
        print(f"{calls:6} {own:8.4f} {100*own/stats.total_tt:8.3f} {1000*own/count:12.3f} "
              f"{1000*own/calls:14.5f} {total:13.4f}   {flag}{pstats.func_std_string(key)}")


def profile_call(profile, intervals, fn, *args, **kwargs):
    # The two seasonal workers overlap. A shared cProfile stack cannot
    # reliably assign their time, so also measure the native calls directly.
    from app.hydroclimate import lfpm

    solve = lfpm.solve_lfpm_rs

    def timed_solve(*args, **kwargs):
        start = perf_counter()
        result = solve(*args, **kwargs)
        intervals.append((start, perf_counter()))
        return result

    with patch.object(lfpm, "solve_lfpm_rs", timed_solve):
        return profile.runcall(fn, *args, **kwargs)


def report_workers(intervals):
    # Merge overlapping intervals to count each second on the clock once.
    covered = end = 0.0
    for start, stop in sorted(intervals):
        covered += max(0, stop - max(start, end))
        end = max(end, stop)
    summed = sum(stop - start for start, stop in intervals)
    print(f"solve_lfpm_rs timers: {len(intervals)} calls, {summed:.4f} worker s, {covered:.4f} elapsed s")


def benchmark(mode, long_steps):
    profiles = defaultdict(cProfile.Profile)
    samples = defaultdict(list)
    workers = defaultdict(list)

    def measure(name, fn, *args, **kwargs):
        start = perf_counter()
        if mode == "functions":
            result = profile_call(profiles[name], workers[name], fn, *args, **kwargs)
        else:
            result = fn(*args, **kwargs)
        elapsed = perf_counter() - start
        samples[name].append(elapsed)
        print(f"{name} {len(samples[name])}: {elapsed:.4f} s", flush=True)
        return result

    if long_steps:
        planet = measure("generate", world.generate_world, **GENERATION)
        for index in (1, 2):
            measure(f"long{index}", world.step_world, planet, 100_000)
    else:
        planet = fresh_world(lambda **kw: measure("generate", world.generate_world, **kw))
        print(len(planet.plates), "plates,", sum(p.node_count() for p in planet.plates), "nodes")
        measure("warmup", world.step_world, planet, YEARS)
        if mode == "phases":
            import profile_phases
            from app import trace

            print("Unresolved hooks:", profile_phases.install())
            recorder = trace.Recorder()
        for _ in range(5):
            with trace.recording(recorder) if mode == "phases" else nullcontext():
                measure("step", world.step_world, planet, YEARS)
            measure("render", render_image.render_png, planet, *MAP)
            measure("repeat", render_image.render_png, planet, *MAP)

        if mode == "phases":
            rows = profile_phases.render_tree(
                "Steps", sum(samples["step"]), recorder.snapshot(), len(samples["step"]), 0.5
            )
            print(*rows, sep="\n")

    for name, values in samples.items():
        print(f"{name} ({len(values)}): mean {mean(values):.4f} median {median(values):.4f} "
              f"range {min(values):.4f}-{max(values):.4f} total {sum(values):.4f} s")
        if mode == "functions" and name != "warmup":
            report(name, profiles[name], len(values))
            if workers[name]:
                report_workers(workers[name])


def animation(steps_per_frame):
    frames = 4 if steps_per_frame == 1 else 2
    planet = fresh_world(world.generate_world)
    durations = []

    def timed_step(planet, years):
        before = perf_counter()
        world.step_world(planet, years)
        durations.append(perf_counter() - before)

    start = perf_counter()
    for event in animation_render.stream_animation_mp4(
        planet, *MAP, np.eye(3), YEARS, steps_per_frame, frames, step_fn=timed_step
    ):
        if event[0] == "progress":
            print(f"frame {event[1]} delivered after {perf_counter() - start:.4f} s", flush=True)
        elif event[0] == "done":
            _, video, stopped, error = event
            if stopped or error or len(durations) != (frames - 1) * steps_per_frame:
                raise RuntimeError((stopped, error, len(durations)))
            print(f"MP4: {perf_counter() - start:.4f} s, {len(video)} bytes, "
                  f"{len(durations)} steps in {sum(durations):.4f} s")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["wall", "functions", "phases", "animation"])
    parser.add_argument("--long-steps", action="store_true", help="two 100 kyr backend steps instead")
    parser.add_argument("--steps-per-frame", type=int, choices=(1, 10))
    args = parser.parse_args()
    if args.long_steps and args.mode not in ("wall", "functions"):
        parser.error("--long-steps requires wall or functions")
    if args.mode == "animation":
        animation(args.steps_per_frame or 1)
    else:
        if args.steps_per_frame:
            parser.error("--steps-per-frame requires animation")
        benchmark(args.mode, args.long_steps)
