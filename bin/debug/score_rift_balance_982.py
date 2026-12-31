"""Score the two sets of checkpoints from rift_balance_982.py.

backend/.venv/bin/python bin/debug/score_rift_balance_982.py OUT SHORT_TRIALS > comparison.json
Use --blocks N to check paired progress. The full comparison requires 20 blocks.
"""

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np


def read(path):
    return json.loads(path.read_text())


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def land_metrics(meta, rows, field):
    scale = 1 if field == "land" else 100 / meta["surface"]
    prior = np.array([r[field] for r in meta["initial"]]) * scale
    series = np.array([r[field] for r in rows]) * scale
    assert np.isfinite(series).all() and np.isfinite(prior).all()
    means = series.reshape(-1, 100).mean(axis=1)
    changes = np.diff(np.r_[prior[-1], series])
    idx = int(np.argmax(abs(changes)))
    excursion = max(abs(means - means[0]))
    drift = means[-1] - means[0]
    return dict(
        prior=prior.mean(),
        means=means.tolist(),
        first=means[0],
        last=means[-1],
        drift=drift,
        from_prior=means[-1] - prior.mean(),
        excursion=excursion,
        slope=np.polyfit(np.arange(len(series)) / 100, series, 1)[0],
        last_5myr_slope=np.polyfit(np.arange(500) / 100, series[-500:], 1)[0]
        if len(series) >= 500
        else None,
        jump=changes[idx],
        jump_year=rows[idx]["year"],
        p95_jump=np.percentile(abs(changes), 95),
        stable=bool(abs(drift) <= 1 and excursion <= 2),
    )


def lifecycle(rows):
    counts = [12]
    log = []
    keys = ("splits", "fragments", "merged", "negligible", "subducted")
    totals = {k: sum(r[k] for r in rows) for k in keys}
    for i, r in enumerate(rows, 1):
        assert r["year"] == 85060000 + 10000 * i
        assert r["recorded"] == r["splits"], r
        born = r["splits"] + r["fragments"]
        died = r["merged"] + r["subducted"] + r["negligible"]
        assert (born, died) == (len(r["gains"]), len(r["losses"])), r
        assert (
            r["plates"] - counts[-1]
            == born - died
            == len(r["gains"]) - len(r["losses"])
        ), r
        if born or died or r["gains"] or r["losses"]:
            log.append(
                {k: r[k] for k in ("year", "plates", "gains", "losses", "events")}
            )
        counts.append(r["plates"])
    births = totals["splits"] + totals["fragments"]
    deaths = sum(totals[k] for k in keys[2:])
    net = births - deaths
    status = "INCONCLUSIVE"
    if abs(net) >= 2 or min(counts) < 10 or max(counts) > 40:
        status = "FAIL"
    elif births >= 2 and deaths >= 2 and totals["splits"]:
        status = "PASS"
    return dict(
        **totals,
        births=births,
        deaths=deaths,
        turnover=births + deaths,
        net=net,
        minimum=min(counts),
        maximum=max(counts),
        end=counts[-1],
        checkpoints=counts[100::100],
        status=status,
        events=log,
    )


def score(folder, trials, n):
    meta = read(folder / "meta.json")
    blocks = [read(folder / f"{i:04}.json") for i in range(100, n * 100 + 1, 100)]
    for i, b in enumerate(blocks, 1):
        assert len(b["rows"]) == 100
        assert digest(folder / f"{i * 100:04}.bloom") == b["sha256"]
    rows = [r for b in blocks for r in b["rows"]]
    assert len(rows) == 100 * n
    if n == 20:
        assert digest(folder.with_suffix(".bloom")) == blocks[-1]["sha256"]
    trial = read(
        trials / ("unity-12.json" if folder.name == "control" else "rift-12.json")
    )
    assert len(trial["rows"]) == 12
    differences = sorted(
        {
            k
            for r, t in zip(rows, trial["rows"])
            for k in t.keys() & r.keys()
            if r[k] != t[k]
        }
    )
    peaks = {
        k: max(abs(r[k]) for r in rows)
        for k in ("continental", "slab", "rift", "discard_km3", "stale")
    }
    closed = (
        peaks["continental"] <= 1e-10
        and peaks["slab"] <= 1e-9
        and peaks["rift"] <= 1e-9
        and peaks["discard_km3"] == 0
        and not peaks["stale"]
    )
    grid = land_metrics(meta, rows, "land")
    area = land_metrics(meta, rows, "area")
    return dict(
        model=meta["model"],
        end_sha256=blocks[-1]["sha256"],
        repeat_differences=differences,
        seconds=sum(b["seconds"] for b in blocks),
        peak_rss=max(b["peak_rss"] for b in blocks),
        restarts=sum(b["restart"] for b in blocks),
        plates=lifecycle(rows),
        sea_level_change_m=np.mean([r["sea_level"] for r in rows[-100:]])
        - np.mean([r["sea_level"] for r in rows[:100]]),
        area_change_km2=area["drift"] * meta["surface"] / 100,
        grid=grid,
        area=area,
        stable=grid["stable"] and area["stable"],
        peaks=peaks,
        checks_pass=closed and not differences,
        large_range=[min(r["large"] for r in rows), max(r["large"] for r in rows)],
        final={
            k: rows[-1][k]
            for k in ("year", "land", "area", "sea_level", "large", "top7", "largest")
        },
        strain_km2=sum(r["strain_km2"] for r in rows),
    )


def compare(args):
    a, b = (read(args.out / arm / "meta.json") for arm in ("control", "experiment"))
    assert all(a[k] == b[k] for k in ("sha256", "initial", "surface", "discard"))
    assert a["config"]["world_knobs"] == b["config"]["world_knobs"]
    assert a["config"]["rift_line_params"] != b["config"]["rift_line_params"]
    results = {
        arm: score(args.out / arm, args.trials, args.blocks)
        for arm in ("control", "experiment")
    }
    return dict(
        input_sha256=a["sha256"],
        steps=args.blocks * 100,
        years_per_step=10000,
        **results,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("trials", type=Path)
    parser.add_argument("--blocks", type=int, default=20, choices=range(1, 21))
    print(
        json.dumps(
            compare(parser.parse_args()), indent=2, allow_nan=False, default=float
        )
    )
