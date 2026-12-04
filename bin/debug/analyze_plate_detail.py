"""Per-plate size, speed and slab-pull structure from `probe_mantle_warmup.py --plate-detail` (#1135).

    python3 bin/debug/analyze_plate_detail.py A.json B.json --out plate-detail.json

Each input is one schedule with one late branch. Reports, at 20 Myr, how plates of each size
class carry slab pull, whether plates born after generation differ, how concentrated pull is
on a few plates, and whether fast plates are the pulled ones; then the per-seed difference
between the first two inputs.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

SIZE_CLASSES = (("micro <1M km²", 0, 1e6), ("small 1–10M", 1e6, 1e7), ("medium 10–40M", 1e7, 4e7), ("large ≥40M", 4e7, np.inf))
LOW_PULL = 0.05


def spearman(a, b):
    ra, rb = np.argsort(np.argsort(a)), np.argsort(np.argsort(b))
    return float(np.corrcoef(ra, rb)[0, 1])


def seed_measures(world):
    initial = {p["plate_id"] for p in world["warmup_samples"][0]["plate_detail"]}
    end = world["branches"][0]["samples"][-1]["plate_detail"]
    area = np.array([p["area_km2"] for p in end])
    pull = np.array([p["positive_pull_km"] for p in end])
    share = np.array([p["positive_pull_share"] for p in end])
    speed = np.array([p["rms_speed_cm_per_yr"] for p in end])
    cont = np.array([p["continental_area_fraction"] for p in end])
    new = np.array([p["plate_id"] not in initial for p in end])
    low = share < LOW_PULL
    out = {"seed": world["seed"], "plates": len(end), "low_pull_plates": int(low.sum()),
           "new_plates": int(new.sum()), "new_low_pull": int((new & low).sum()),
           "initial_plates": len(initial)}
    for name, lo, hi in SIZE_CLASSES:
        m = (area >= lo) & (area < hi)
        out[f"{name}: plates"] = int(m.sum())
        out[f"{name}: low-pull"] = int((m & low).sum())
        out[f"{name}: share of pull length"] = float(pull[m].sum() / pull.sum()) if pull.sum() else 0.0
    ordered = np.sort(pull)[::-1]
    out["top3_share_of_pull_length"] = float(ordered[:3].sum() / ordered.sum()) if ordered.sum() else 0.0
    out["spearman_speed_vs_pull_share"] = spearman(speed, share)
    out["spearman_speed_vs_continental"] = spearman(speed, cont)
    out["area_weighted_speed_low_pull"] = float(np.average(speed[low], weights=area[low])) if low.any() else None
    out["area_weighted_speed_pulled"] = float(np.average(speed[~low], weights=area[~low])) if (~low).any() else None
    out["new_plate_median_area_km2"] = float(np.median(area[new])) if new.any() else None
    return out


def summarize(path):
    report = json.loads(path.read_text())
    seeds = [seed_measures(w) for w in report["worlds"]]
    keys = [k for k in seeds[0] if k != "seed"]
    means = {}
    for k in keys:
        vals = [s[k] for s in seeds if s[k] is not None]
        means[k] = float(np.mean(vals)) if vals else None
    label = f"{report['early_flow']:g}×/{report['early_contact_drag_multiplier']:g} → {report['late_flows'][0]:g}×/{report['late_contact_drag_multiplier'][0]:g}"
    return {"label": label, "file": path.name, "seeds": seeds, "means": means}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", nargs="+", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    arms = [summarize(p) for p in args.inputs]
    keys = list(arms[0]["means"])
    print(f"{'measure (mean per seed, 20 Myr)':44s}" + "".join(f"{a['label']:>20s}" for a in arms))
    for k in keys:
        print(f"{k:44s}" + "".join(f"{a['means'][k]:20.3f}" if a["means"][k] is not None else f"{'—':>20s}" for a in arms))
    result = {"arms": arms}
    if len(arms) >= 2:
        a, b = ({s["seed"]: s for s in arm["seeds"]} for arm in arms[:2])
        shared = sorted(set(a) & set(b))
        diffs = {}
        print(f"\nPaired difference, {arms[0]['label']} minus {arms[1]['label']} ({len(shared)} seeds): mean ± se")
        for k in keys:
            d = np.array([a[s][k] - b[s][k] for s in shared if a[s][k] is not None and b[s][k] is not None], dtype=float)
            if len(d) > 1:
                diffs[k] = {"mean": float(d.mean()), "se": float(d.std(ddof=1) / np.sqrt(len(d)))}
                print(f"  {k:42s} {d.mean():+8.3f} ± {diffs[k]['se']:.3f}")
        result["paired_difference"] = diffs
    args.out.write_text(json.dumps(result, indent=1) + "\n")


if __name__ == "__main__":
    main()
