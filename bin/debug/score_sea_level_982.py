"""Score matched rows from attribute_sea_level_982.py.

backend/.venv/bin/python bin/debug/score_sea_level_982.py OUT > attribution.json
"""

import json
from pathlib import Path
import sys

import numpy as np


def decompose(first, last, key):
    # Average the two orders of changing level and surface (symmetric allocation).
    a, b = first[key], first["alternate_" + key]
    c, d = last["alternate_" + key], last[key]
    net = d - a
    sea = ((b - a) + (d - c)) / 2
    surface = ((c - a) + (d - b)) / 2
    assert np.max(abs(net - sea - surface)) < 1e-6
    return dict(
        first=a.mean(),
        last=d.mean(),
        change=net.mean(),
        level_on_first=(b - a).mean(),
        level_on_last=(d - c).mean(),
        level=sea.mean(),
        fixed_level=surface.mean(),
        percent_of_net=100 * sea.mean() / net.mean() if net.mean() else None,
        level_p10_p90=np.percentile(sea, [10, 90]).tolist(),
    )


def water(first, last):
    # At the old level the late ocean falls short by the lost capacity plus
    # the change in liquid inventory. Account explicitly for solver residuals.
    lost = first["liquid"] - last["alternate_liquid"]
    fill = last["liquid"] - last["alternate_liquid"]
    released = first["trapped"] - last["trapped"]
    melt = first["ice"] - last["ice"]
    residual = last["residual"] - first["residual"]
    assert np.max(abs(fill - (lost + released - residual))) < 1e-4
    return dict(
        budget=first["total"].mean(),
        lost_capacity=lost.mean(),
        lost_geometric_capacity_all_nodes=(
            first["free_capacity"] - last["alternate_free_capacity"]
        ).mean(),
        lost_capacity_at_later_level=(
            first["alternate_liquid"] - last["liquid"]
        ).mean(),
        added_capacity_from_rise=fill.mean(),
        released=released.mean(),
        glacier_release=melt.mean(),
        other_release=(released - melt).mean(),
        residual_change=residual.mean(),
        peak_absolute_residual=max(
            abs(first["residual"]).max(), abs(last["residual"]).max()
        ),
        partial_fills=int(first["partial"].sum() + last["partial"].sum()),
    )


def score(path):
    data = json.loads(path.read_text())
    rows = data.pop("rows")
    assert len(rows) == 200
    for k in ("total", "discard"):
        assert len({row[k] for row in rows}) == 1
    first, last = (
        {k: np.array([r[k] for r in window]) for k in rows[0]}
        for window in (rows[:100], rows[100:])
    )
    assert np.all(last["year"] - first["year"] == 19_000_000)
    return dict(
        **data,
        sea_rise_m=(last["level"] - first["level"]).mean(),
        corrected_km2=decompose(first, last, "area"),
        frozen_grid_pp=decompose(first, last, "grid"),
        water_km3=water(first, last),
    )


if __name__ == "__main__":
    out = Path(sys.argv[1])
    print(
        json.dumps(
            {arm: score(out / f"{arm}.json") for arm in ("control", "experiment")},
            indent=2,
            allow_nan=False,
        )
    )
