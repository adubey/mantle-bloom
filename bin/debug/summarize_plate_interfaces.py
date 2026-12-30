"""Match the #494 interface replays against the original four runs.

From the issue worktree (uses standard Python only):
    python3 bin/debug/summarize_plate_interfaces.py "$HOME/mantle-bloom-captures/issue-494" \
        > analysis/issue494/interfaces.json

Reads original plates-*.jsonl files, either plain or compressed with gzip, and
interfaces-*.jsonl. Cross-checks observable motion, not all simulation state.
"""

import argparse
import gzip
import hashlib
import json
import math
from collections import Counter
from pathlib import Path


def read_rows(path):
    source = path.open("rb") if path.exists() else gzip.open(str(path) + ".gz", "rb")
    with source:
        raw = source.read()
    return hashlib.sha256(raw).hexdigest(), [
        json.loads(row) for row in raw.splitlines()
    ]


def check_window_row(row, original):
    plate = next(
        (
            p
            for p in original["plate_rates_cm_per_yr"]
            if p["plate_id"] == row["plate_id"]
        ),
        None,
    )
    assert (plate is not None) == row["present"]
    if plate is None:
        return
    assert plate["node_count"] == row["nodes"]
    assert math.isclose(plate["node_max"], row["speed_cm_yr"], rel_tol=1e-8)
    assert row["basal_dissipation_w"] >= 0
    assert math.isclose(
        row["mean_basal_flux_w_m2"] * plate["accounted_area_km2"] * 1e6,
        row["basal_dissipation_w"],
        rel_tol=1e-8,
    )
    samples = row["boundary"]
    assert len(samples) == plate["in_reach_nodes"]
    assert math.isclose(
        max(p["relative_cm_yr"] for p in samples), plate["relative_max"], rel_tol=1e-8
    )
    for sample in samples:
        assert math.isclose(
            math.hypot(sample["closing_cm_yr"], sample["sliding_cm_yr"]),
            sample["relative_cm_yr"],
            rel_tol=1e-8,
            abs_tol=1e-10,
        )


def summarize(folder, run):
    seed = run["seed"]
    digest, original = read_rows(folder / f"plates-{seed}.jsonl")
    assert digest == run["sha256"]
    trace_digest, window = read_rows(folder / f"interfaces-{seed}.jsonl")
    step = run["node_max"]["step"]
    assert [r["step"] for r in window] == [step - 1, step, step + 1]
    for r in window:
        assert r["plate_id"] == run["node_max"]["plate_id"]
        check_window_row(r, original[r["step"] - 1])
    peak = window[1]
    samples = peak["boundary"]
    groups = Counter((p["neighbor"], p["own"], p["other"]) for p in samples)
    return {
        "seed": seed,
        "interfaces_sha256": trace_digest,
        "window": [{k: v for k, v in r.items() if k != "boundary"} for r in window],
        "peak_samples": len(samples),
        "peak_opening": sum(p["closing_cm_yr"] < 0 for p in samples),
        "peak_front_normals": sum(p["front"] for p in samples),
        "peak_materials": [
            {"neighbor": q, "own": a, "other": b, "samples": count}
            for (q, a, b), count in sorted(groups.items())
        ],
        "at_fastest_node": next(
            (p for p in samples if p["node"] == peak["fastest_node"]), None
        ),
        "at_maximum_sliding": max(samples, key=lambda p: p["sliding_cm_yr"]),
        "normal_solver_rows": [
            c
            for c in original[step - 1]["blocked_contact_responses"]
            if peak["plate_id"] in (c["lower_plate_id"], c["upper_plate_id"])
        ],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    runs = json.loads(Path("analysis/issue494/rates.json").read_text())
    print(
        json.dumps([summarize(args.folder, r) for r in runs], indent=2, allow_nan=False)
    )
