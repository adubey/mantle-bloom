"""Measure phase-by-phase capacity loss (km³, all and below 1 km) on seed 982386171.

From each matching model root, after the compute check, run sequentially:
PYTHONPATH=backend backend/.venv/bin/python DRIVER SAVE AB_DIR SEA_DIR OUT experiment
Use this absolute script path as DRIVER, then repeat with control in its tree.
Checkpoints in AB_DIR and SEA_DIR come from rift_balance_982 and profile_basins_982.
"""

import argparse
from collections import defaultdict
from contextlib import ExitStack
import json
from pathlib import Path
import resource
import subprocess
import sys
import time
from unittest.mock import patch

import numpy as np
from app import lithosphere, quad_tectonics, world
from app.hydroclimate import erosion, eustasy
from rift_balance_982 import DT, MODELS, encode, open_arm, write


def capacity(level, z, a):
    depth = level - z
    return np.array([np.dot(np.maximum(depth - h, 0), a) / 1e9 for h in (0, 1000)])


def bed_after_change(f, delta):
    """Repeat the model's Airy response with one part of the erosion update."""
    hc = f["prior_hc"]

    def airy(column):
        return lithosphere.isostatic_elevation(
            column,
            f["prior_hm"],
            f["rho_c_per_node"],
            max_elevation_m=f["max_elevation_m"],
        )

    new = np.clip(hc + delta, lithosphere.MIN_CRUSTAL_THICKNESS_M, f["max_hc_m"])
    shift = np.where(f["has_column"], airy(new) - airy(hc), delta)
    return np.clip(
        f["elevation"] + shift, erosion.MIN_ELEVATION_M, f["max_elevation_m"]
    )


class Budget:
    def __init__(self, w, level):
        self.w = w
        self.level = level
        self.current = self.read()
        self.loss = defaultdict(lambda: np.zeros(2))
        self.detail = {}

    def read(self):
        return capacity(self.level, *eustasy.hypsometry(self.w))

    def mark(self, name, value=None):
        if value is None:
            value = self.read()
        self.loss[name] += self.current - value
        self.current = value

    def observe_sediment(self, f):
        # Read the actual post-overflow pathway volumes at the last point before
        # ice loading. The final tracer column duplicates some of the mass.
        area = f["area"]
        deposits = f["settled"][:, :-1]
        added = deposits.sum(axis=1) / area
        removed = f["removed_m"]
        initial = f["elevation"]
        final = f["eroded_elevation"]
        np.testing.assert_allclose(
            bed_after_change(f, added - removed), final, rtol=0, atol=1e-7
        )
        bare = bed_after_change(f, -removed)
        only = bed_after_change(f, added)
        level = self.level
        self.mark("pre_erosion", capacity(level, initial, area))
        self.detail["deposit_first"] = self.current - capacity(level, only, area)
        self.mark("removal", capacity(level, bare, area))
        self.mark("deposition", capacity(level, final, area))
        # Allocate each receiver's actual post-isostasy change among the
        # arriving pathways in proportion to their placed sediment volumes.
        for i, h in enumerate((level, level - 1000)):
            shift = np.maximum(h - bare, 0) - np.maximum(h - final, 0)
            per_m = np.divide(shift, added, out=np.zeros_like(added), where=added > 0)
            parts = per_m @ deposits / 1e9
            assert abs(parts.sum() - self.loss["deposition"][i]) < 0.001
            for name, v in zip(erosion.OVERFLOW_PATHWAYS, parts, strict=True):
                self.detail.setdefault(name, np.zeros(2))[i] = v

    def install(self, stack):
        original = erosion._apply_ice_load

        def ice(*args, **kwargs):
            self.observe_sediment(sys._getframe(1).f_locals)
            return original(*args, **kwargs)

        stack.enter_context(patch.object(erosion, "_apply_ice_load", ice))
        for module, fn, phase in (
            (world.crust_transfer, "partition", "motion_partition"),
            (quad_tectonics, "_place_ceiling_overflow", "columns"),
            (quad_tectonics, "_retreat", "retreat"),
            (quad_tectonics, "_advance", "advance"),
            (quad_tectonics.orogeny, "evolve_standing_orogens", "orogeny"),
            (world.faults, "update_faults", "faults"),
            (world.merge_split, "apply_topology_changes", "topology"),
            (world.gaps, "fill_gaps_by_growing_neighbours", "gap_fill"),
            (world.magma_transport, "run_magma_transport", "magma"),
            (world.plumes, "apply", "plumes"),
            (erosion, "apply_erosion", "ice_load"),
            (world.faults, "trigger_unloading_earthquakes", "unloading"),
            (world.volcanism, "apply_volcanic_activity", "volcanism"),
            (world.geology, "apply_resource_formation", "resources"),
            (world, "_clamp_column_caps", "caps"),
        ):
            self.after(stack, module, fn, phase)

    def after(self, stack, module, fn, phase):
        original = getattr(module, fn)

        def tapped(*args, **kwargs):
            result = original(*args, **kwargs)
            self.mark(phase)
            return result

        stack.enter_context(patch.object(module, fn, tapped))

    def step(self, ref):
        start = self.current
        self.loss.clear()
        self.detail = {}
        w = self.w
        world.step_world(w, years=DT)
        self.mark("tail")
        assert "deposit_first" in self.detail
        assert w.elapsed_years == ref["year"] and len(w.plates) == ref["plates"]
        assert abs(w.sea_level_m - ref["sea_level"]) < 1e-7
        s = w.stats_history[-1]
        assert abs(s["total_land_area_dedup_km2"] - ref["area"]) < 0.01
        assert abs(100 * s["land_fraction"] - ref["land"]) < 1e-8
        assert np.max(abs(start - self.current - sum(self.loss.values()))) < 0.001
        return dict(
            year=w.elapsed_years,
            capacity=self.current.tolist(),
            loss={k: v.tolist() for k, v in self.loss.items()},
            detail={k: v.tolist() for k, v in self.detail.items()},
        )


def verify(value, ref):
    target = [ref["geometric_km3"], ref["deep_layer_km3"]]
    np.testing.assert_allclose(value, target, atol=0.01, rtol=0)


def run(args):
    assert Path(world.__file__).resolve() == Path("backend/app/world.py").resolve()
    subprocess.run(
        ["git", "diff", "--exit-code", MODELS[args.arm], "--", "backend"], check=True
    )
    folder = args.ab / args.arm
    profiles = json.loads((args.sea / "profiles.json").read_text())
    before = time.monotonic()
    w, _ = open_arm(args, folder, 0)
    b = Budget(w, w.sea_level_m)
    verify(b.current, profiles["fork"])
    dest = args.out / args.arm
    dest.mkdir(parents=True, exist_ok=True)
    with ExitStack() as stack:
        b.install(stack)
        for n in range(1, 21):
            source = folder / f"{100 * n:04}.json"
            rows = []
            for i, ref in enumerate(json.loads(source.read_text())["rows"], 1):
                rows.append(b.step(ref))
                if i % 20 == 0 or i == 1:
                    print(
                        args.arm,
                        100 * (n - 1) + i,
                        round(time.monotonic() - before, 1),
                        b.current,
                        flush=True,
                    )
            assert len(rows) == 100
            verify(b.current, profiles[args.arm][n - 1])
            write(
                dest / source.name,
                encode(
                    dict(
                        rows=rows,
                        elapsed=time.monotonic() - before,
                        peak_rss=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                    )
                ),
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("save", "ab", "sea", "out"):
        parser.add_argument(name, type=Path)
    parser.add_argument("arm", choices=MODELS)
    run(parser.parse_args())
