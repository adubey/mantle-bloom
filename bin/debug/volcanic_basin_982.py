"""Decompose direct volcanic uplift on the archived #1488 tuned trajectories.

Run once per matching model root with this script's absolute path:
PYTHONPATH=backend backend/.venv/bin/python DRIVER SAVE ARCHIVE OUT after
Repeat with before. ARCHIVE is the comparison output from compare_basin_1490.py.
Use an empty OUT and run serially. Each step must reproduce the archived world.
"""

import argparse
from collections import defaultdict
from contextlib import ExitStack
from pathlib import Path
import resource
import time
from unittest.mock import patch

import numpy as np
from scipy.spatial import cKDTree

from app import continental_ledger, lithosphere, plates, volcano_sources
from app.hydroclimate import eustasy, volcanism
from compare_basin_1490 import check_model
from deep_basin_982 import capacity
from rift_balance_982 import MODELS, encode, open_arm, take_step, write
from score_deep_basin_982 import read


def keys(p):
    ids = p.surface_nodes().node_ids
    assert np.all(ids[:, 1] == 0)
    idx = ids[:, 0].view(np.int64)
    assert np.all(idx[:-1] < idx[1:])
    return idx


def identity(p):
    return keys(p), p.collect("node_created_years")


class Survival:
    """Follow the same plate, quad address and creation time. Never infer a new owner."""

    def __init__(self):
        self.waiting = defaultdict(list)

    def save(self, step, p, z, final, ceiling):
        gain = np.minimum(final, ceiling) - np.minimum(z, ceiling)
        ix = gain > 0
        if not ix.any():
            return
        key, birth = identity(p)
        entry = (
            p.plate_id,
            key[ix],
            birth[ix],
            z[ix],
            gain[ix],
            p.node_areas_m2()[ix] / 1e9,
        )
        for lag in (1, 10, 100):
            if step + lag <= 2000:
                self.waiting[step + lag].append((lag, entry))

    def follow(self, step, w, totals):
        live = {p.plate_id: p for p in w.plates if p.node_count()}
        cache = {}
        for lag, (owner, k, birth, z, gain, a) in self.waiting.pop(step, []):
            label = f"lag_{lag}_"
            totals[label + "eligible"] += gain @ a
            if owner not in live:
                continue
            p = live[owner]
            if owner not in cache:
                cache[owner] = (*identity(p), p.collect("elevation"))
            ids, times, surface = cache[owner]
            pos = np.minimum(np.searchsorted(ids, k), len(ids) - 1)
            ok = (ids[pos] == k) & (times[pos] == birth)
            retained = np.clip(surface[pos] - z, 0, gain)
            totals[label + "matched"] += gain[ok] @ a[ok]
            totals[label + "retained"] += retained[ok] @ a[ok]


def sources(p, erupts):
    bits = p.collect("volcano_sources")[erupts] & 120
    return np.where(bits, bits, volcano_sources.UNKNOWN_VENT)


def classify(bits):
    names = volcano_sources.describe(int(bits))["vent"]
    return names[0] if len(names) == 1 else "mixed"


class Observer:
    def __init__(self, w, level):
        self.w = w
        self.level = level
        self.ceiling = level - 1000
        self.totals = defaultdict(float)
        self.follow = Survival()
        self.vent = volcanism._apply_volcanic_activity_to_surface
        self.apron = volcanism._spread_volcanic_plains
        self.back = lithosphere.back_elevation_gain_fields
        self.apply = volcanism.apply_volcanic_activity

    def install(self, stack):
        for fn, replacement in (
            (self.vent, self.record_vent),
            (self.apron, self.record_apron),
            (self.apply, self.record_phase),
        ):
            stack.enter_context(patch.object(volcanism, fn.__name__, replacement))

    def record_phase(self, w, years):
        self.follow.follow(self.step, w, self.totals)
        self.apply(w, years)

    def capture_mask(self, *args, **kwargs):
        self.erupts = args[6]
        return self.back(*args, **kwargs)

    def record_vent(self, plate, w, years):
        self.z = plate.collect("elevation")
        self.hc = plate.collect("crustal_thickness_m")
        self.erupts = None
        mask = plate.collect("is_volcano")
        active = np.minimum(
            plate.collect("volcano_active_years_remaining")[mask], years
        )
        self.totals["active_myr"] += np.maximum(active, 0).sum() / 1e6
        self.totals["expected_events"] += (
            -np.expm1(
                -volcanism.ERUPTION_RATE_PER_MYR
                * w.volcanism_multiplier
                * np.maximum(active, 0)
                / 1e6
            )
        ).sum()
        with patch.object(lithosphere, "back_elevation_gain_fields", self.capture_mask):
            vents = self.vent(plate, w, years)
        if not vents:
            return vents
        self.mid = plate.collect("elevation")
        self.mid_hc = plate.collect("crustal_thickness_m")
        assert int(self.erupts.sum()) == len(vents[0])
        self.bits = sources(plate, self.erupts)
        self.totals["events"] += len(self.bits)
        self.totals["deep_events"] += int((self.z[self.erupts] < self.ceiling).sum())
        for code, n in zip(*np.unique(self.bits, return_counts=True), strict=True):
            self.totals[classify(code) + "_events"] += int(n)
        self.measure("vent", plate, self.z, self.mid, self.mid_hc - self.hc, vents)
        return vents

    def record_apron(self, plate, w, years, vents):
        self.apron(plate, w, years, vents)
        final = plate.collect("elevation")
        self.measure(
            "apron",
            plate,
            self.mid,
            final,
            plate.collect("crustal_thickness_m") - self.mid_hc,
            vents,
        )
        self.follow.save(self.step, plate, self.z, final, self.ceiling)

    def measure(self, kind, p, z, end, dh, vents):
        changed = (z != end) | (dh != 0)
        a = p.node_areas_m2()[changed] / 1e9
        dz = (end - z)[changed]
        d = self.ceiling - z[changed]
        loss = a * (np.maximum(d, 0) - np.maximum(d - dz, 0))
        ocean = ~plates.node_is_continental(p)[changed]
        t = self.totals
        t[kind + "_deep"] += loss.sum()
        t[kind + "_global"] += dz @ a
        t[kind + "_cells"] += int((dz > 0).sum())
        t[kind + "_crust"] += dh[changed] @ a
        t["deep_crust"] += dh[changed][d > 0] @ a[d > 0]
        t["deep_oceanic"] += loss[ocean].sum()
        t["below_3km"] += loss[d > 2000].sum()
        t["below_5km"] += loss[d > 4000].sum()
        t["crossed"] += loss[dz >= d].sum()
        t["on_erupting_cell"] += loss[self.erupts[changed]].sum()
        t["oceanic_deep_crust"] += dh[changed][ocean & (d > 0)] @ a[ocean & (d > 0)]
        if len(a):
            pts = p.all_points_and_elevation()[0][changed]
            _, ix = cKDTree(vents[0]).query(pts)
            labels = self.bits[ix]
            for code in np.unique(labels):
                t[classify(code) + "_deep"] += loss[labels == code].sum()


def replay(args):
    model = check_model(args)
    args.arm = "experiment"
    folder = args.out / args.revision
    folder.mkdir(parents=True, exist_ok=True)
    ref = args.archive / args.revision / args.arm
    with patch.dict(MODELS, {args.arm: model}):
        w, discard = open_arm(args, folder, 0)
    assert read(folder / "meta.json") == read(ref / "meta.json")
    obs = Observer(w, w.sea_level_m)
    print(
        model, "multiplier", w.volcanism_multiplier, "ceiling", obs.ceiling, flush=True
    )
    start = time.monotonic()
    with ExitStack() as stack:
        obs.install(stack)
        for last in range(100, 2001, 100):
            obs.totals.clear()
            expected = read(ref / f"{last:04}.json")["rows"]
            for step, r in enumerate(expected, last - 99):
                obs.step = step
                verify_step(obs, discard, r)
                if step == 1 or step % 50 == 0:
                    print(
                        "trace",
                        step,
                        round(time.monotonic() - start, 1),
                        dict(
                            (k, round(float(obs.totals[k]), 3))
                            for k in ("events", "vent_deep", "apron_deep", "reference")
                        ),
                        flush=True,
                    )
            data = dict(
                model=model,
                step=last,
                multiplier=w.volcanism_multiplier,
                seconds=time.monotonic() - start,
                peak_rss=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                totals=obs.totals,
            )
            write(folder / f"{last:04}.json", encode(data))
    assert not obs.follow.waiting


def verify_step(obs, discard, r):
    t = obs.totals
    initial = t["vent_deep"] + t["apron_deep"]
    row = take_step(obs.w, discard)
    assert (row["year"], row["plates"]) == (r["year"], r["plates"])
    assert abs(row["sea_level"] - r["sea_level"]) < 1e-7
    assert abs(row["area"] - r["area"]) < 0.01
    assert row["continental"] < 1e-10 and not row["stale"]
    expected = r["loss"]["volcanism"][1]
    err = t["vent_deep"] + t["apron_deep"] - initial - expected
    assert abs(err) < 0.001, (obs.step, err)
    t["reference"] += expected
    t["abs_error"] += abs(err)
    if obs.step % 100 == 0:
        continental_ledger.assert_closed(obs.w)
        np.testing.assert_allclose(
            capacity(obs.level, *eustasy.hypsometry(obs.w)),
            r["capacity"],
            rtol=0,
            atol=0.01,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("save", "archive", "out"):
        parser.add_argument(name, type=Path)
    parser.add_argument("revision", choices=("before", "after"))
    replay(parser.parse_args())
