"""Summarize `probe_mantle_warmup.py` outputs into per-condition 20 Myr medians (#1135).

    python3 bin/debug/summarize_mantle_warmup.py <probe-output.json> ... --out summary.json

Each condition is one (early flow, late flow, brake) branch. A probe output that branches to
several late flows contributes one condition per late flow.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from statistics import mean, median


def endpoint(sample):
    full, no_pull = sample["with_pull"], sample["without_pull"]
    return {
        "relative_boundary_cm_per_yr_20myr": full["relative_boundary_median_cm_per_yr"],
        "global_rms_cm_per_yr_20myr": full["global_rms_cm_per_yr"],
        "paired_slab_pull_gain_cm_per_yr_20myr": full["relative_boundary_median_cm_per_yr"] - no_pull["relative_boundary_median_cm_per_yr"],
        "positive_pull_boundary_share_20myr": sample["positive_pull_share_of_band"],
        "plates_under_5pct_pull_fraction_20myr": sample["plates_under_five_pct_positive_pull"] / sample["plates"],
        "plates_20myr": sample["plates"],
    }


def solves(samples):
    for s in samples:
        for key in ("with_pull", "without_pull"):
            yield s[key]


def conditions(path):
    report = json.loads(path.read_text())
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    by_flow = {}
    all_solves = []
    for world in report["worlds"]:
        before = world["warmup_samples"][-1]["with_pull"]["relative_boundary_median_cm_per_yr"]
        all_solves.extend(solves(world["warmup_samples"]))
        for branch in world["branches"]:
            if branch["samples"][-1]["age_myr"] != 20.0:
                raise ValueError(f"{path}: seed {world['seed']} branch {branch['late_flow']} stopped before 20 Myr")
            all_solves.extend(solves(branch["samples"]))
            row = {
                "seed": world["seed"],
                "initial_fingerprint": world["initial_fingerprint"],
                "relative_boundary_cm_per_yr_before_switch_5myr": before,
                "relative_boundary_cm_per_yr_after_switch_5myr": branch["samples"][0]["with_pull"]["relative_boundary_median_cm_per_yr"],
                **endpoint(branch["samples"][-1]),
            }
            late_brake = branch.get("late_brake", report["late_contact_drag_multiplier"])
            by_flow.setdefault((branch["late_flow"], late_brake), []).append(row)
    for (late_flow, late_brake), seeds in by_flow.items():
        out = {
            "early_flow": report["early_flow"],
            "late_flow": late_flow,
            "contact_drag_multiplier": report["early_contact_drag_multiplier"],
            "late_contact_drag_multiplier": late_brake,
            "craton_drag_multiplier": report.get("craton_drag_multiplier", 1.0),
            "craton_only_brake": report.get("craton_only_brake", False),
        }
        for key in seeds[0]:
            if key not in ("seed", "initial_fingerprint"):
                out[f"median_{key}"] = median(s[key] for s in seeds)
                out[f"mean_{key}"] = mean(s[key] for s in seeds)
        out["seeds"] = seeds
        out["raw_output_filename"] = path.name
        out["raw_output_sha256"] = digest
        yield out, all_solves


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", nargs="+", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    rows, residuals, converged, fingerprints = [], [], True, {}
    for path in args.inputs:
        for row, all_solves in conditions(path):
            rows.append(row)
            converged &= all(s["solver_converged"] for s in all_solves)
            residuals.extend(s["relative_torque_residual"] for s in all_solves)
            for s in row["seeds"]:
                fingerprints.setdefault(s["seed"], set()).add(s["initial_fingerprint"])
    rows.sort(key=lambda r: (-r["early_flow"], -r["late_flow"]))
    summary = {
        "condition_count": len(rows),
        "all_solves_converged": converged,
        "max_relative_torque_residual": max(residuals),
        "initial_fingerprints_match_by_seed": all(len(v) == 1 for v in fingerprints.values()),
        "conditions": rows,
    }
    args.out.write_text(json.dumps(summary, indent=1, allow_nan=False) + "\n")
    print("early late  rel20  rms20  slab  pull%  low%  before→after")
    for r in rows:
        print(
            f"{r['early_flow']:>4g}× {r['late_flow']:>3g}×  {r['median_relative_boundary_cm_per_yr_20myr']:5.2f}  "
            f"{r['median_global_rms_cm_per_yr_20myr']:5.2f}  {r['median_paired_slab_pull_gain_cm_per_yr_20myr']:+.2f}  "
            f"{100 * r['median_positive_pull_boundary_share_20myr']:4.0f}  {100 * r['median_plates_under_5pct_pull_fraction_20myr']:4.0f}  "
            f"{r['median_relative_boundary_cm_per_yr_before_switch_5myr']:.2f}→{r['median_relative_boundary_cm_per_yr_after_switch_5myr']:.2f}"
        )


if __name__ == "__main__":
    main()
