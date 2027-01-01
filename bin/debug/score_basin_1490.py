"""Validate fresh replay checkpoints with --verify and compare matched budgets.

PYTHONPATH=backend backend/.venv/bin/python bin/debug/score_basin_1490.py OUT --verify SAVE > result.json
Omit --verify and use --blocks N for lightweight progress. Use --tuned for
the first pair only. Inputs are the four folders from compare_basin_1490.py.
"""

import argparse
import json
from pathlib import Path

import numpy as np
from score_deep_basin_982 import read, summarize
from score_rift_balance_982 import digest, land_metrics, lifecycle


def rates(rows):
    return {
        key.removesuffix("_m3"): np.mean([r["flux"][key] for r in rows]) / 1e13
        for key in rows[0]["flux"]
    }


def verify(path, block, level):
    from app import continental_ledger, persistence
    from profile_basins_982 import profile

    assert digest(path) == block["sha256"]
    w = persistence.load_world_bytes(path.read_bytes())
    p = profile(w, level)
    r = block["rows"][-1]
    assert w.elapsed_years == r["year"]
    assert abs(p["exposed_at_live_level_km2"] - r["area"]) < 0.01
    np.testing.assert_allclose(
        [p["geometric_km3"], p["deep_layer_km3"]], r["capacity"], rtol=0, atol=0.01
    )

    continental_ledger.assert_closed(w)
    return continental_ledger.inventories(w)


def provenance(opening, closing, rows):
    stock = "continental_sediment_on_oceanic_hosts_m3"
    total = "deeply_subducted_m3"
    elapsed = len(rows) * 10000
    initial = opening["initial_continental_m3"] / 1e9
    flux = {"deeply_subducted": (closing[total] - opening[total]) / 1e9 / elapsed}
    if "hosts" in rows[0]:
        flux.update(
            {
                k.removesuffix("_m3"): sum(r["hosts"][k] for r in rows) / 1e9 / elapsed
                for k in rows[0]["hosts"]
            }
        )
        tagged = sum(
            flux[k] for k in ("oceanic_trench", "continental_trench", "attrition")
        )
        assert abs(tagged - flux["deeply_subducted"]) < 1e-6
    return dict(
        initial_continental_km3=initial,
        opening_surface_km3=opening["surface_continental_derived_m3"] / 1e9,
        opening_oceanic_hosts_km3=opening[stock] / 1e9,
        change_oceanic_hosts_km3=(closing[stock] - opening[stock]) / 1e9,
        end_balance_error_km3=closing["balance_error_m3"] / 1e9,
        rates_km3_yr=flux,
        percent_initial_per_myr={k: v * 1e8 / initial for k, v in flux.items()},
    )


def score(folder, n, check):
    meta = read(folder / "meta.json")
    fork = read(folder / "fork.json")
    start = fork["capacity"]
    rows = []
    blocks = []
    closing = check
    for last in range(100, n * 100 + 1, 100):
        path = folder / f"{last:04}.json"
        block = read(path)
        assert len(block["rows"]) == 100
        if check:
            preceding = closing
            closing = verify(path.with_suffix(".bloom"), block, fork["level"])
            provenance(preceding, closing, block["rows"])
        blocks.append(block)
        rows.extend(block["rows"])
    assert not any(r["stale"] for r in rows)
    peaks = {
        k: max(abs(r[k]) for r in rows)
        for k in ("continental", "rift", "slab", "discard_km3")
    }

    assert peaks["continental"] < 1e-8 and peaks["discard_km3"] == 0

    def drift(k):
        return np.mean([r[k] for r in rows[-100:]]) - np.mean(
            [r[k] for r in rows[:100]]
        )

    land = {k: land_metrics(meta, rows, k)["drift"] for k in ("area", "land")}
    turns = lifecycle(rows)
    turns.pop("events")
    return dict(
        continental=provenance(check, closing, rows) if check else None,
        model=meta["model"],
        config=meta["config"],
        input=meta["sha256"],
        fork=fork,
        deep=summarize(rows, start, 1, True),
        full=summarize(rows, start, 0),
        blocks=[
            summarize(
                b["rows"], start if j == 0 else blocks[j - 1]["rows"][-1]["capacity"], 1
            )
            for j, b in enumerate(blocks)
        ],
        halves=[
            summarize(rows[:1000], start, 1),
            summarize(rows[1000:], rows[999]["capacity"], 1),
        ]
        if n == 20
        else [],
        rates_km3_yr=rates(rows),
        first_50=rates(rows[:50]),
        land_drift_pp=land,
        area_change_km2=drift("area"),
        sea_change_m=drift("sea_level"),
        peaks=peaks,
        turnover=turns,
        seconds=sum(b["seconds"] for b in blocks),
        peak_rss=max(b["peak_rss"] for b in blocks),
        restarts=sum(b["restart"] for b in blocks),
        end_sha256=blocks[-1]["sha256"],
    )


def comparison(args, arm):
    a, b = (
        score(args.out / rev / arm, args.blocks, args.opening)
        for rev in ("before", "after")
    )
    assert all(a[k] == b[k] for k in ("input", "fork", "config"))
    assert a["model"] == "bfce3cc6" and b["model"] == "f631d80a"
    changes = {
        k: b["deep"][k] - a["deep"][k]
        for k in ("loss", "sediment", "plate", "igneous", "ice", "volcanism", "other")
    }
    return dict(
        before=a,
        after=b,
        change_km3=changes,
        change_pct=100 * changes["loss"] / a["deep"]["loss"],
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--blocks", type=int, default=20, choices=range(1, 21))
    parser.add_argument("--tuned", action="store_true")
    parser.add_argument("--verify", type=Path, metavar="SAVE")
    args = parser.parse_args()
    args.opening = None
    if args.verify:
        from app import continental_ledger, persistence
        from rift_balance_982 import SHA

        assert digest(args.verify) == SHA
        args.opening = continental_ledger.inventories(
            persistence.load_world_bytes(args.verify.read_bytes())
        )
    labels = ["experiment"] if args.tuned else ["experiment", "control"]
    result = {arm: comparison(args, arm) for arm in labels}
    if len(labels) == 2:
        a, b = [result[x]["before"] for x in labels]
        assert a["fork"] == b["fork"] and a["input"] == b["input"]
        assert a["config"]["world_knobs"] == b["config"]["world_knobs"]
        assert a["config"]["rift_line_params"] != b["config"]["rift_line_params"]
    print(json.dumps(result, indent=2, allow_nan=False))
