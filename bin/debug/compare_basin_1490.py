"""Measure both rock flux and basin loss at the merge boundary of #1490.

From the appropriate model root with PYTHONPATH=backend and DRIVER pointing here:
backend/.venv/bin/python DRIVER SAVE OUT before experiment
Use 'after' for the merged model and 'control' for original rifts. Run serially,
checking the compute budget before each arm. Use an empty OUT for new evidence.
"""

import argparse
from contextlib import ExitStack
import hashlib
import json
from pathlib import Path
import resource
import subprocess
import sys
import time
from unittest.mock import patch

import numpy as np
from app import continental_ledger, npz_save, world
from app.hydroclimate import erosion
from deep_basin_982 import Budget
from rift_balance_982 import DT, MODELS, START, encode, open_arm, take_step, write

REVISIONS = {"before": "bfce3cc6", "after": "f631d80a"}


class CoupledBudget(Budget):
    """Calculate #1490's zone keys from the same fields on both models."""

    def observe_sediment(self, f):
        assert self.flux is None, "expected one solve at 10 kyr"
        super().observe_sediment(f)
        area = f["area"]
        ocean = f["is_ocean_node"]
        deep = ocean & (f["elevation"] < f["shoreline_m"] - 1000)
        net = (
            f["settled"][:, :-1][:, erosion.OVERFLOW_SEDIMENT].sum(axis=1)
            - f["removed_m"] * area
        )
        self.flux = dict(
            ocean_net_gain_m3=float(net[ocean].sum()),
            deep_ocean_net_gain_m3=float(net[deep].sum()),
            source_sea_side_m3=float((f["sea_side_erosion"] * area).sum()),
            source_glacier_m3=float(
                ((f["applied_glacier"] + f["carry"].scour_m) * area).sum()
            ),
        )

    def observe_step(self, discard, after):
        self.loss.clear()
        self.detail = {}
        self.flux = None
        start = self.current
        row = take_step(self.w, discard)
        self.mark("tail")
        assert self.flux is not None
        if after:
            for k, v in self.flux.items():
                assert np.isclose(
                    v, self.w.erosion_cache.budget[k], rtol=1e-11, atol=1e-2
                )
        assert np.max(abs(start - self.current - sum(self.loss.values()))) < 0.001
        assert not row["stale"]
        return dict(
            **row,
            capacity=self.current.tolist(),
            flux=self.flux,
            loss={k: v.tolist() for k, v in self.loss.items()},
            detail={k: v.tolist() for k, v in self.detail.items()},
        )


class HostBudget(CoupledBudget):
    """Separate the tracer on oceanic hosts from all rock in ocean water (#304)."""

    def install(self, stack):
        super().install(stack)
        apply = erosion.apply_erosion
        record = continental_ledger.record

        def sea_inventory():
            return continental_ledger.inventories(self.w)[
                "continental_sediment_on_oceanic_hosts_m3"
            ]

        def transfer(*args, **kwargs):
            opening = sea_inventory()
            result = apply(*args, **kwargs)
            self.host["net_export_m3"] = sea_inventory() - opening
            return result

        def trench(world, account, volume_m3):
            if account == "deeply_subducted_m3":
                frame = sys._getframe(1)
                if frame.f_code.co_name == "_retreat":
                    f = frame.f_locals
                    mask = f["subducted"] & ~f["continental"]
                    sediment = float(
                        f["plate"].collect("continental_material_m")[mask]
                        @ f["areas"][mask]
                    )
                    self.host["oceanic_trench_m3"] += sediment
                    self.host["continental_trench_m3"] += volume_m3 - sediment
                else:
                    assert frame.f_code.co_name == "attrite"
                    self.host["attrition_m3"] += volume_m3
            return record(world, account, volume_m3)

        stack.enter_context(patch.object(erosion, "apply_erosion", transfer))
        stack.enter_context(patch.object(continental_ledger, "record", trench))

    def observe_step(self, discard, after):
        self.host = dict(
            oceanic_trench_m3=0.0, continental_trench_m3=0.0, attrition_m3=0.0
        )
        opening = self.w.continental_material_ledger["deeply_subducted_m3"]
        row = super().observe_step(discard, after)
        delta = self.w.continental_material_ledger["deeply_subducted_m3"] - opening
        assert "net_export_m3" in self.host
        assert (
            abs(delta - sum(v for k, v in self.host.items() if k != "net_export_m3"))
            < 1e6
        )
        row["hosts"] = self.host
        return row


def check_model(args):
    revision = REVISIONS[args.revision]
    assert Path(world.__file__).resolve() == Path("backend/app/world.py").resolve()
    subprocess.run(
        ["git", "diff", "--exit-code", revision, "--", "backend/app", "backend/rust"],
        check=True,
    )
    assert hasattr(erosion, "apply_erosion_substepped") == (args.revision == "after")
    return revision


def replay(args):
    model = check_model(args)
    folder = args.out / args.revision / args.arm
    folder.mkdir(parents=True, exist_ok=True)
    start = max((int(p.stem) for p in folder.glob("[0-9]*.json")), default=0)
    if start == 2000:
        return
    if start:
        assert (
            hashlib.sha256((folder / f"{start:04}.bloom").read_bytes()).hexdigest()
            == json.loads((folder / f"{start:04}.json").read_text())["sha256"]
        )
    t0 = time.monotonic()
    with patch.dict(MODELS, {args.arm: model}):
        w, discard = open_arm(args, folder, start)
    level = (
        w.sea_level_m
        if not start
        else json.loads((folder / "fork.json").read_text())["level"]
    )
    observer = HostBudget if args.arm == "control" else CoupledBudget
    b = observer(w, level)
    if not start:
        write(
            folder / "fork.json", encode(dict(level=level, capacity=b.current.tolist()))
        )
    print(
        args.revision, args.arm, model, w.rift_line_params, level, b.current, flush=True
    )
    with ExitStack() as stack:
        b.install(stack)
        for last in range(start + 100, 2001, 100):
            rows = []
            for step in range(last - 99, last + 1):
                row = b.observe_step(discard, args.revision == "after")
                assert row["year"] == START + step * DT
                rows.append(row)
                if step % 20 == 0 or step in (1, 50):
                    print(
                        args.revision,
                        args.arm,
                        step,
                        round(time.monotonic() - t0, 1),
                        round(row["capacity"][1], 2),
                        round(row["land"], 4),
                        row["plates"],
                        flush=True,
                    )
            payload = npz_save.save_world_v5(
                w,
                profile="exact",
                name=f"982386171 {args.revision} {args.arm} {last}",
                compress=True,
            )
            write(folder / f"{last:04}.bloom", payload)
            block = dict(
                rows=rows,
                seconds=time.monotonic() - t0,
                peak_rss=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                restart=bool(start and last == start + 100),
                sha256=hashlib.sha256(payload).hexdigest(),
            )
            write(folder / f"{last:04}.json", encode(block))
            del payload
            t0 = time.monotonic()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("save", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("revision", choices=REVISIONS)
    parser.add_argument("arm", choices=MODELS)
    replay(parser.parse_args())
