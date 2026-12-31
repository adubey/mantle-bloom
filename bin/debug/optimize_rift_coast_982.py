"""Optimize eligible rift growth and shoreline controls for seed 982386171.

From the root with the worktree environment and PYTHONPATH=backend, run
backend/.venv/bin/python bin/debug/optimize_rift_coast_982.py SAVE OUT
Use a new OUT per model revision. Completed arms can be resumed.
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

import numpy as np

from app import (
    continental_ledger,
    merge_split,
    npz_save,
    persistence,
    rift_lines,
    slabs,
)
from app.optimize import AskTellOptimizer, Parameter, ParameterSpace
from app.world import step_world

SEED = 982386171
SHA = "2826283850b1be9288c13eb7aaba49ab22454fd75c71e12410c1f24ed4114409"
SPACE = ParameterSpace(
    [
        Parameter("k_cap", 0.15, 1, True),
        Parameter("lam_grow", 0.1, 0.3, True),
        Parameter("ocean", 0.5, 1),
        Parameter("coast", 0.2, 1),
        Parameter("eps_dot0", 8e-8, 1.6e-7, True),
    ]
)
CONTROL = {
    "saved": [1, 0.3, 0.2, 0.2],
    "unity": [1, 0.3, 1, 1],
    "ocean": [1, 0.3, 1, 0.2],
    "coast": [1, 0.3, 0.2, 1],
}


def breakdown(rt):
    """Distinguish growth at the rate ceiling from a successful cut (#969)."""
    capped = []
    for plate in rt.steps.values():
        line = plate.line
        if (
            line is not None
            and rift_lines.growth_ratio(line.lam, line.is_open, rt.params)
            >= rt.params.r_max
        ):
            capped.append(plate)
    return dict(
        tests=rt.counters["break_tests"],
        rejected=dict(rt.counters["rejected_because"]),
        capped_km2=sum(np.dot(p.areas, p.d_eps) for p in capped) / 1e6,
        growing_ids=sorted(int(p.plate_id) for p in rt.steps.values() if p.d_eps.any()),
        broken_ids=sorted(
            int(p.plate_id)
            for p in rt.steps.values()
            if p.broken_share >= rt.params.f_break
        ),
    )


def eligibility(w):
    """Measure strain where the size and age gates allow a split (#797).

    These short trials have no turnover. The damage pass supplies the pre-cut
    cell counts and all plates already clear the age limit at the fork.
    """
    limit = max(1, round(merge_split.SPLIT_MIN_NODES * w.node_density))
    assert not w.rift_runtime.events
    assert all(p.age_years >= merge_split.SPLIT_MIN_AGE_YEARS for p in w.plates)
    return {
        str(int(p.plate_id)): dict(
            cells=len(p.keys),
            eligible=len(p.keys) >= limit,
            strain_km2=float(np.dot(p.areas, p.d_eps) / 1e6),
            broken=float(p.broken_share),
        )
        for p in w.rift_runtime.steps.values()
        if p.d_eps.any() or p.broken_share > 0
    }


def rift_observations(w, start):
    """Read the same strain, exposed area and residuals at either horizon."""
    s = w.stats_history[-1]
    rt = w.rift_runtime
    ledger = w.continental_material_ledger
    return dict(
        growing=sum(bool(p.d_eps.any()) for p in rt.steps.values()),
        strain_km2=sum(np.dot(p.areas, p.d_eps) for p in rt.steps.values()) / 1e6,
        max_broken=max((p.broken_share for p in rt.steps.values()), default=0),
        land=100 * s["land_fraction"],
        area=s["total_land_area_dedup_km2"],
        craton_destroyed=s["craton_destroyed_km3"],
        sea_level=w.sea_level_m,
        discard_km3=(ledger["discarded_marine_sediment_m3"] - start) / 1e9,
        continental=abs(continental_ledger.balance_error_m3(w))
        / ledger["initial_continental_m3"],
        slab=abs(
            slabs.ledger_residual(w.slab_ribbons, w.slab_inventory, w.slab_ledger)
        ),
        rift=max(rt.ledger_gap.values(), default=0),
    )


def measure(w, previous, start):
    s = w.stats_history[-1]
    assert not s["land_fraction_stale"]
    rt = w.rift_runtime
    ids = {p.plate_id for p in w.plates}
    continental_ledger.assert_closed(w)
    observations = rift_observations(w, start)
    assert observations["slab"] <= 1e-9 and observations["rift"] <= 1e-9
    return dict(
        year=w.elapsed_years,
        plates=len(ids),
        gains=sorted(ids - previous),
        losses=sorted(previous - ids),
        splits=len(rt.events),
        **observations,
        by_plate=eligibility(w) if not rt.events and ids == previous else {},
        **breakdown(rt),
    )


def configured_world(data, vals):
    w = persistence.load_world_bytes(data)
    k, lam, w.ocean_deposition_multiplier, w.coastal_leveling_multiplier = vals[:4]
    w.rift_line_params = {"k_cap": k, "lam_grow": lam}
    if len(vals) == 5:
        w.rift_line_params["eps_dot0"] = vals[4]
    return w


def export(data, out):
    """Only the experimental controls differ between these opening saves."""
    for key in ("unity", "best", "rift"):
        if (out / f"seed{SEED}-10k-{key}.bloom").exists():
            continue
        vals = json.loads((out / f"{key}-12.json").read_text())["params"]
        w = configured_world(data, vals)
        name = f"Seed {SEED} - 10 kyr trial - {key}"
        payload = npz_save.save_world_v5(w, profile="exact", name=name, compress=True)
        check = persistence.load_world_bytes(payload)
        assert (check.seed, check.elapsed_years, check.steps_taken) == (
            SEED,
            85060000,
            8506,
        )
        assert check.rift_line_params == w.rift_line_params
        assert (
            check.ocean_deposition_multiplier == vals[2]
            and check.coastal_leveling_multiplier == vals[3]
        )
        assert len(check.plates) == 12 and len(check.stats_history) == 8507
        with (out / f"seed{SEED}-10k-{key}.bloom").open("xb") as file:
            file.write(payload)
        del check, payload, w


def evaluate(data, vals, n, path):
    if path.exists():
        result = json.loads(path.read_text())
        assert result["params"] == vals and len(result["rows"]) == n
        return result
    subprocess.run(
        [
            "python3",
            "bin/compute_budget.py",
            "check",
            "--run",
            "sim",
            "--gb",
            "6",
            "--exclude-pid",
            str(os.getpid()),
        ],
        check=True,
    )
    before = time.monotonic()
    w = configured_world(data, vals)
    start = w.continental_material_ledger["discarded_marine_sediment_m3"]
    ref = np.mean([s["land_fraction"] * 100 for s in w.stats_history[-31:]])
    initial = w.stats_history[-1]["land_fraction"] * 100
    rows = []
    for i in range(n):
        previous = {p.plate_id for p in w.plates}
        step_world(w, years=10_000)
        row = measure(w, previous, start)
        assert row["year"] == 85060000 + (i + 1) * 10000
        rows.append(row)
        print(path.stem, i + 1, round(time.monotonic() - before, 2), row, flush=True)
    land = np.array([r["land"] for r in rows])
    result = dict(
        params=vals,
        rows=rows,
        reference=ref,
        rms=np.sqrt(np.mean((land - ref) ** 2)),
        jump=max(abs(np.diff([initial, *land]))),
        strain=sum(r["strain_km2"] for r in rows),
        eligible=sum(
            p["strain_km2"]
            for r in rows
            for p in r["by_plate"].values()
            if p["eligible"]
        ),
        seconds=time.monotonic() - before,
        peak_rss=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
    )
    path.write_text(json.dumps(result, default=float, allow_nan=False))
    return result


def score(result, base):
    target = 2 * (base["eligible"] or len(base["rows"]))
    return (
        abs(math.log(max(result["eligible"], 1e-12) / target))
        + result["rms"] / 0.2
        + result["jump"] / 0.25
        + result["rows"][-1]["discard_km3"] / max(1, base["rows"][-1]["discard_km3"])
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("save", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    data = args.save.read_bytes()
    assert hashlib.sha256(data).hexdigest() == SHA
    args.out.mkdir(parents=True, exist_ok=True)
    arms = {k: evaluate(data, v, 4, args.out / f"{k}.json") for k, v in CONTROL.items()}
    opt = AskTellOptimizer(SPACE, seed=SEED, n_init=3)
    for i in range(5):
        x = opt.ask()[0]
        vals = SPACE.from_unit_matrix(x)[0].tolist()
        arm = evaluate(data, vals, 4, args.out / f"ask{i}.json")
        opt.tell(x, score(arm, arms["saved"]))
    best = SPACE.from_unit_matrix(opt.best[0])[0].tolist()
    print("Best", best, flush=True)
    finalists = {
        "saved": CONTROL["saved"],
        "unity": CONTROL["unity"],
        "best": best,
        "rift": [*best[:2], 1, 1, best[4]],
    }
    for name, vals in finalists.items():
        evaluate(data, vals, 12, args.out / f"{name}-12.json")
    export(data, args.out)


if __name__ == "__main__":
    main()
