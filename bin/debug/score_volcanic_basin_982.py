"""Reconcile both volcanic traces with the recorded 20 Myr eruption budgets.

python3 bin/debug/score_volcanic_basin_982.py OUT > summary.json
"""

import argparse
from collections import Counter
import json
from pathlib import Path

from score_deep_basin_982 import read

BASE = Path(__file__).resolve().parents[2] / "analysis/issue1488/erosion-1490"
HISTORIES = (
    "magmatic_opening",
    "decompression_melting",
    "mixed",
    "early_rift",
    "unknown",
)


def combine(rows):
    t = Counter()
    for row in rows:
        t.update(row["totals"])
    return t


def summarize(rows):
    t = combine(rows)
    deep = t["reference"]
    assert abs(deep - t["vent_deep"] - t["apron_deep"]) < 0.01
    assert abs(deep - sum(t[h + "_deep"] for h in HISTORIES)) < 0.01
    assert sum(t[h + "_events"] for h in HISTORIES) == t["events"]
    return dict(
        events=t["events"],
        km3_per_event=deep / t["events"],
        deep_loss_km3=deep,
        vent_pct=100 * t["vent_deep"] / deep,
        oceanic_pct=100 * t["deep_oceanic"] / deep,
        depth_1_to_3_pct=100 * (1 - t["below_3km"] / deep),
        relief_km3=t["vent_global"] + t["apron_global"],
        supporting_crust_km3=t["vent_crust"] + t["apron_crust"],
    )


def score(folder, reference):
    rows = [read(folder / f"{step:04}.json") for step in range(100, 2001, 100)]
    for j, (r, b) in enumerate(zip(rows, reference["blocks"], strict=True), 1):
        assert r["model"] == reference["model"] and r["step"] == 100 * j
        assert r["multiplier"] == 1
        assert abs(r["totals"]["reference"] - b["volcanism"]) < 0.01
    t = combine(rows)
    assert t["abs_error"] < 0.01
    follow = {}
    for lag in (1, 10, 100):
        eligible, matched, retained = (
            t[f"lag_{lag}_{k}"] for k in ("eligible", "matched", "retained")
        )
        assert 0 <= retained <= matched <= eligible
        follow[lag] = dict(
            matched_pct=100 * matched / eligible,
            retained_pct=100 * retained / eligible,
            retained_among_matched_pct=100 * retained / matched,
        )
    return dict(
        model=reference["model"],
        seconds=rows[-1]["seconds"],
        peak_rss=rows[-1]["peak_rss"],
        totals=t,
        summary=summarize(rows),
        follow=follow,
        halves=[summarize(rows[:10]), summarize(rows[10:])],
        blocks=[summarize([r]) for r in rows],
    )


def compare(root):
    ref = read(BASE / "comparison.json")["experiment"]
    data = {k: score(root / k, ref[k]) for k in ("before", "after")}
    a, b = (data[k]["summary"] for k in ("before", "after"))
    count = (b["events"] - a["events"]) * (a["km3_per_event"] + b["km3_per_event"]) / 2
    size = (b["km3_per_event"] - a["km3_per_event"]) * (a["events"] + b["events"]) / 2
    diff = b["deep_loss_km3"] - a["deep_loss_km3"]
    assert abs(diff - count - size) < 0.01
    data["difference_km3"] = dict(total=diff, event_count=count, loss_per_event=size)
    return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    print(json.dumps(compare(parser.parse_args().out), indent=2, allow_nan=False))
