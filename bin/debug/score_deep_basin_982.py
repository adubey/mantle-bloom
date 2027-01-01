"""Close both deep_basin_982.py budgets against the independent saved profiles.

backend/.venv/bin/python bin/debug/score_deep_basin_982.py OUT SEA_DIR > budget.json
Positive km³ means the basin lost capacity. Subtotals must not be added twice.
"""

import json
import math
from pathlib import Path
import sys

PLATE = (
    "motion_partition",
    "columns",
    "retreat",
    "advance",
    "orogeny",
    "faults",
    "gap_fill",
    "topology",
    "unloading",
)
IGNEOUS = ("plumes", "magma", "volcanism")
OTHER = ("tail", "resources", "caps", "pre_erosion")
SEDIMENT = ("removal", "deposition")
GROUPS = (PLATE, IGNEOUS, OTHER, SEDIMENT, ("ice_load",))


def read(path):
    return json.loads(path.read_text())


def totals(rows, field, col):
    names = sorted(set().union(*(r[field] for r in rows)))
    return {
        key: math.fsum(r[field].get(key, (0, 0))[col] for r in rows) for key in names
    }


def summarize(rows, start, col, full=False):
    p = totals(rows, "loss", col)
    detail = totals(rows, "detail", col)
    first = detail.pop("deposit_first")
    net = start[col] - rows[-1]["capacity"][col]
    assert set(p) <= set().union(*GROUPS)
    assert abs(net - math.fsum(p.values())) < 0.01
    assert abs(math.fsum(detail.values()) - p["deposition"]) < 0.01
    plate, igneous, other, sediment, ice = [
        math.fsum(p.get(k, 0) for k in group) for group in GROUPS
    ]
    result = dict(
        loss=net,
        sediment=sediment,
        plate=plate,
        igneous=igneous,
        volcanism=p["volcanism"],
        ice=ice,
        other=other,
    )
    if full:
        result.update(
            phases=p,
            deposit_pathways=detail,
            deposit_first=first,
            sediment_pct=100 * sediment / net,
            tectonic_including_igneous_pct=100 * (plate + igneous) / net,
            closure_error=math.fsum(p.values()) - net,
        )
    return {
        k: (
            {name: round(x, 5) for name, x in v.items()}
            if isinstance(v, dict)
            else round(v, 7)
        )
        for k, v in result.items()
    }


def pair(profile):
    return [profile["geometric_km3"], profile["deep_layer_km3"]]


def score(folder, profiles):
    arm = folder.name
    ref = profiles[arm]
    start = pair(profiles["fork"])
    rows = []
    blocks = []
    rss = []
    for i in range(20):
        block = read(folder / f"{(i + 1) * 100:04}.json")
        chunk = block["rows"]
        assert len(chunk) == 100
        assert chunk[-1]["year"] == ref[i]["year"]
        assert (
            max(
                abs(x - y)
                for x, y in zip(pair(ref[i]), chunk[-1]["capacity"], strict=True)
            )
            < 0.01
        )
        blocks.append(summarize(chunk, rows[-1]["capacity"] if rows else start, 1))
        rows.extend(chunk)
        rss.append(block["peak_rss"])
    assert all(r["year"] == 85060000 + 10000 * i for i, r in enumerate(rows, 1))
    return dict(
        elapsed_s=block["elapsed"],
        peak_rss_bytes=max(rss),
        deep=summarize(rows, start, 1, True),
        all_depths=summarize(rows, start, 0, True),
        deep_after_first_myr=summarize(rows[100:], pair(ref[0]), 1),
        deep_first_half=summarize(rows[:1000], start, 1),
        deep_last_half=summarize(rows[1000:], pair(ref[9]), 1),
        deep_blocks=blocks,
    )


if __name__ == "__main__":
    profiles = read(Path(sys.argv[2]) / "profiles.json")
    print(
        json.dumps(
            {
                a: score(Path(sys.argv[1]) / a, profiles)
                for a in ("experiment", "control")
            },
            allow_nan=False,
            indent=2,
        )
    )
