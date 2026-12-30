"""Compare lake solves on the profiling workload or a mature save (#1422).

From the issue checkout, after checking the compute budget for TREE, run
PYTHONHASHSEED=0 PYTHONPATH="$TREE/backend" "$TREE/backend/.venv/bin/python" \
    bin/debug/benchmark_lake_slices.py [--load SAVE] [--audit] [--numpy] --out result.json
Use separate fresh processes for wall times and instrumented parity checks.
"""
import argparse
import hashlib
import json
import resource
import sys
from collections import Counter
from contextlib import ExitStack
from dataclasses import fields
from functools import partial
from pathlib import Path
from time import perf_counter
from unittest.mock import patch

import numpy as np
from profile_functions import MAP, YEARS, fresh_world

from app import npz_save, persistence, render_image, world
from app.hydroclimate import lakes


def size(n):
    return "single" if n == 1 else "small" if n < 100 else "large"


def checkpoint(forest, result):
    digest = hashlib.sha256()
    for record in (result, result.trace):
        for field in fields(record):
            value = getattr(record, field.name)
            if isinstance(value, np.ndarray):
                digest.update(str((value.dtype, value.shape)).encode())
                digest.update(value.tobytes())
            elif field.name != "trace":
                digest.update(repr(value).encode())
    for body in lakes.iter_all_lakes(forest):
        digest.update(repr((body.lake_id, body.current_water_elevation, body.is_spilling)).encode())
    ledger = result.ledger
    scale = max(1., ledger.external_supply_m3, abs(ledger.storage_change_m3))
    return dict(sha256=digest.hexdigest(), relative_residual=abs(ledger.residual_m3) / scale,
                wet=int(np.count_nonzero(result.lake_depth)), transfers=len(result.trace.transfers),
                events=Counter(event.kind for event in result.events))


class Audit:
    def __init__(self):
        self.counts = Counter()
        self.seen = set()
        self.step_seen = set()
        self.checkpoints = []

    def measure(self, name, original):
        def wrapped(hyps, level, idx):
            # All geometry is fixed throughout one temperature iteration loop.
            if np.ndim(level) == 0:
                key = (name, idx.tobytes(), float(level))
                label = name + "_" + size(len(idx))
                self.counts[label] += 1
                if key in self.seen:
                    self.counts[label + "_repeat"] += 1
                elif key in self.step_seen:
                    self.counts[label + "_earlier_solve"] += 1
                self.seen.add(key)
                self.step_seen.add(key)
            return original(hyps, level, idx)
        return wrapped

    def install(self, stack):
        advance = lakes._advance_prognostic_body
        settle = lakes._settle_prognostic_slice

        # Every topology check with no deferred water hashes the columns.
        # Before the Rust port the digest was inline in _first_visit (#1474).
        hook = "_column_digest" if hasattr(lakes, "_column_digest") else "_first_visit"
        visit = getattr(lakes, hook)

        def topology_check(*args, **kwargs):
            self.counts["topology_checks"] += 1
            return visit(*args, **kwargs)

        stack.enter_context(patch.object(lakes, hook, topology_check))

        def body_update(body, *args, **kwargs):
            self.counts["body_" + size(len(body.members))] += 1
            return advance(body, *args, **kwargs)

        def slice_update(*args, **kwargs):
            self.counts["slices"] += 1
            counts = settle(*args, **kwargs)
            # Native slices cross the Python boundary once per slice (#1474).
            if counts is not None:
                self.counts["native_slices"] += 1
                for label, count in zip(("single", "small", "large"), counts, strict=True):
                    self.counts["body_" + label] += count
            return counts

        stack.enter_context(patch.object(lakes, "_advance_prognostic_body", body_update))
        stack.enter_context(patch.object(lakes, "_settle_prognostic_slice", slice_update))
        for name in ("mean_depth", "wet_fraction"):
            cls = lakes.CellHypsometry
            stack.enter_context(patch.object(cls, name, self.measure(name, getattr(cls, name))))


def measure(planet, render, audit):
    solve = lakes.solve_lakes_prognostic
    durations = []
    geometry = None

    def wrapper(forest, elevation, opening, years, climate, hypsometry, **kwargs):
        nonlocal geometry
        if audit:
            if geometry is not hypsometry:
                geometry = hypsometry
                audit.step_seen.clear()
            audit.seen.clear()
            kwargs["diagnostic_trace"] = True
        start = perf_counter()
        result = solve(forest, elevation, opening, years, climate, hypsometry, **kwargs)
        durations.append(perf_counter() - start)
        if audit:
            audit.checkpoints.append(checkpoint(forest, result))
        return result

    with ExitStack() as stack:
        stack.enter_context(patch.object(lakes, "solve_lakes_prognostic", wrapper))
        if audit:
            audit.install(stack)
        start = perf_counter()
        world.step_world(planet, YEARS)
        elapsed = perf_counter() - start
    if render:
        for _ in range(2):
            render_image.render_png(planet, *MAP)
    row = dict(year=planet.elapsed_years, solves=len(durations))
    if audit:
        row.update(counts=audit.counts, checkpoints=audit.checkpoints)
    else:
        row.update(step_s=elapsed, lake_s=sum(durations))
    return row


def numpy_projection(members, level, dt, boost, hypsometry, evaporation, sublimation):
    """Keep reuse enabled but price the two separate array passes on the same solves."""
    wet = hypsometry.wet_fraction(level, members)
    wet_area = hypsometry.area_m2[members] * wet
    evaporated = wet_area * evaporation[members] * (1.0 + boost * (1.0 - wet)) * dt
    sublimated = np.zeros_like(wet) if sublimation is None else wet_area * sublimation[members] * dt
    return hypsometry.mean_depth(level, members), evaporated, sublimated


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--load", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--audit", action="store_true")
    parser.add_argument("--numpy", action="store_true", help="candidate only, disable native projection")
    args = parser.parse_args()
    with ExitStack() as stack:
        if args.numpy:
            if hasattr(lakes._lakes_rust, "LakeForest"):
                reference = partial(lakes.solve_lakes_prognostic, _reference=True)
                stack.enter_context(patch.object(lakes, "solve_lakes_prognostic", reference))
            stack.enter_context(patch.object(lakes._lakes_rust, "project_lake_body", numpy_projection))
        run(args)


def run(args):
    if args.load:
        # The Earth-radius control save predates these two columns. Allow the
        # dataclass defaults only during this offline load on both arms (#1422).
        defaults = {f"app.faults.{name}": {"planet_radius_km"} for name in ("Fault", "FaultSystem")}
        with patch.dict(npz_save._BACKFILL_DCLIST_FIELDS, defaults), args.load.open("rb") as handle:
            planet = persistence.load_world_file(handle)
        planet.lake_step_years = 50
    else:
        planet = fresh_world(world.generate_world)
        world.step_world(planet, YEARS)
    rows = []
    for _ in range(2 if args.load else 5):
        row = measure(planet, not args.load, Audit() if args.audit else None)
        rows.append(row)
        print(row, flush=True)
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        args.out.write_text(json.dumps(dict(steps=rows, peak_mib=rss / (2**20 if sys.platform == "darwin" else 1024))))


if __name__ == "__main__":
    main()
