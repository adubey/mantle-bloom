#!/usr/bin/env python3
"""Score RFC 0022 G4 (#1098) from rfc0022_g4_coupled.py outputs, per the preregistration in
analysis/issue1098/README.md.

Usage:
  backend/.venv/bin/python bin/debug/rfc0022_g4_score.py <run dir> --seeds A,B --out analysis/issue1098/g4-score.json

<run dir> holds seed-<S>-<legacy|candidate>-<0.5|2.0>.json for each seed and the
compat-<label>-<legacy|candidate>.json save-compatibility pairs (a .failed marker for a run
that crashed). Volumes booked per step are divided by the step length,
so rates compare across step sizes.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

ARMS = ("legacy", "candidate")
STEPS_MYR = ("0.5", "2.0")
TREND_WINDOWS = ((0.0, 10.0), (40.0, 50.0))
LATE_WINDOW = (30.0, 50.0)
CONSISTENCY_QUANTITIES = ("precip_land_mm", "lake_km3", "glacier_km3", "erosion_km3_per_myr", "koppen_effective")
CONSISTENCY_SLACK = 0.10
RATIO_FLOOR = 0.25
MIN_STOCK_KM3 = 1_000.0
EROSION_BAND = (1 / 3, 3.0)
KOPPEN_CLASS_SLACK = 3
KOPPEN_EFFECTIVE_FLOOR = 0.6
ARID_TREND_SLACK = 0.10
PRECIP_TREND_FLOOR = 0.5
ALTERNATION_LIMIT = -0.5
CLOSURE_FLOOR = 1e-9
M3_PER_KM3 = 1e9


def quantity(record, name, dt_myr):
    """One per-step value; None when the step did not book it."""
    if name == "erosion_km3_per_myr":
        value = record.get("erosion_removed_km3")
        return value / dt_myr if value is not None else None
    if name == "ice_accumulation_km3_per_myr":
        value = record.get("ice_accumulation_km3")
        return value / dt_myr if value is not None else None
    if name in ("koppen_effective", "koppen_classes"):
        koppen = record.get("koppen") or {}
        return koppen.get("effective_classes" if name == "koppen_effective" else "classes_over_1pct")
    return record.get(name)


def window_mean(run, name, window):
    dt = run["step_years"] / 1e6
    lo, hi = window
    values = [quantity(r, name, dt) for r in run["steps"] if lo < r["elapsed_years"] / 1e6 <= hi + 1e-9]
    values = [v for v in values if v is not None]
    return float(np.mean(values)) if values else None


def lag1_change_autocorrelation(run, name):
    values = np.asarray([quantity(r, name, 1.0) for r in run["steps"]], dtype=float)
    change = np.diff(values[np.isfinite(values)])
    if len(change) < 4 or change[:-1].std() == 0 or change[1:].std() == 0:
        return None
    return float(np.corrcoef(change[:-1], change[1:])[0, 1])


def consistency(runs):
    """Step-size discrepancy of each arm on a common per-seed scale."""
    rows = {}
    for name in CONSISTENCY_QUANTITIES:
        means = {(arm, step): window_mean(runs[arm, step], name, LATE_WINDOW) for arm in ARMS for step in STEPS_MYR}
        if any(v is None for v in means.values()):
            rows[name] = {"window_means": _keyed(means), "pass": False, "note": "missing data"}
            continue
        scale = float(np.mean(list(means.values())))
        discrepancy = {arm: abs(means[arm, "0.5"] - means[arm, "2.0"]) / scale if scale else 0.0 for arm in ARMS}
        rows[name] = {"window_means": _keyed(means), "scale": scale, "discrepancy": discrepancy,
                      "pass": discrepancy["candidate"] <= discrepancy["legacy"] + CONSISTENCY_SLACK}
    alternation = {}
    for step in STEPS_MYR:
        cand = lag1_change_autocorrelation(runs["candidate", step], "precip_land_mm")
        ctrl = lag1_change_autocorrelation(runs["legacy", step], "precip_land_mm")
        failed = cand is not None and cand < ALTERNATION_LIMIT and (ctrl is None or cand < ctrl - 0.1)
        alternation[step] = {"candidate": cand, "legacy": ctrl, "pass": not failed}
    rows["land_precip_step_alternation"] = alternation
    return rows


def _keyed(means):
    return {f"{arm}-{step}": value for (arm, step), value in means.items()}


def _ratio_check(cand, ctrl, floor=RATIO_FLOOR, minimum=MIN_STOCK_KM3):
    if ctrl is None or cand is None:
        return {"candidate": cand, "legacy": ctrl, "pass": None}
    if ctrl < minimum:
        return {"candidate": cand, "legacy": ctrl, "pass": None, "note": "control below the evaluable floor"}
    return {"candidate": cand, "legacy": ctrl, "ratio": cand / ctrl, "pass": cand >= floor * ctrl}


def _trend(run, name):
    first, last = (window_mean(run, name, w) for w in TREND_WINDOWS)
    return first, last


def plausibility(cand, ctrl):
    """Falsification checks for one seed and step size: candidate against its control."""
    late = {name: (window_mean(cand, name, LATE_WINDOW), window_mean(ctrl, name, LATE_WINDOW)) for name in (
        "lake_km3", "lake_count", "glacier_km3", "ice_accumulation_km3_per_myr", "erosion_km3_per_myr",
        "koppen_classes", "koppen_effective")}
    arid_c, arid_l = _trend(cand, "arid_land_fraction"), _trend(ctrl, "arid_land_fraction")
    rain_first, rain_last = _trend(cand, "precip_land_mm")
    erosion_c, erosion_l = late["erosion_km3_per_myr"]
    erosion_ratio = erosion_c / erosion_l if erosion_l else None
    koppen_n, koppen_eff = late["koppen_classes"], late["koppen_effective"]
    return {
        "desert_runaway": {
            "candidate_arid_change": arid_c[1] - arid_c[0], "legacy_arid_change": arid_l[1] - arid_l[0],
            "candidate_land_precip_first_last_mm": [rain_first, rain_last],
            "pass": (arid_c[1] - arid_c[0] <= arid_l[1] - arid_l[0] + ARID_TREND_SLACK
                     and rain_last >= PRECIP_TREND_FLOOR * rain_first)},
        "glacier_stock": _ratio_check(*late["glacier_km3"]),
        "glacier_accumulation": _ratio_check(*late["ice_accumulation_km3_per_myr"], minimum=0.0),
        "lake_volume": _ratio_check(*late["lake_km3"]),
        "lake_count": _ratio_check(*late["lake_count"], minimum=1.0),
        "erosion_rate": {"candidate": erosion_c, "legacy": erosion_l, "ratio": erosion_ratio,
                         "pass": erosion_ratio is not None and EROSION_BAND[0] <= erosion_ratio <= EROSION_BAND[1]},
        "koppen_diversity": {
            "candidate_classes": koppen_n[0], "legacy_classes": koppen_n[1],
            "candidate_effective": koppen_eff[0], "legacy_effective": koppen_eff[1],
            "pass": (koppen_n[0] >= koppen_n[1] - KOPPEN_CLASS_SLACK
                     and koppen_eff[0] >= KOPPEN_EFFECTIVE_FLOOR * koppen_eff[1])},
        "closure": closure(cand, ctrl),
    }


def _max_abs(run, key):
    values = [abs(r[key]) for r in run["steps"] if r.get(key) is not None]
    return max(values) if values else None


def _ice_throughput_closure(run):
    """Amendment 2 (analysis/issue1098/README.md): the driver divides the ice residual by the
    closing volume floored at 1 m^3, which reads round-off as a large ratio when every glacier
    melts in a step. Divide the same residual by the step's gross throughput instead."""
    values = []
    for r in run["steps"]:
        if r.get("ice_closure") is None:
            continue
        closing_m3 = r["ice_closing_km3"] * M3_PER_KM3
        residual_m3 = r["ice_closure"] * max(closing_m3, 1.0)
        throughput_m3 = max(closing_m3, r["ice_accumulation_km3"] * M3_PER_KM3, r["ice_surface_melt_km3"] * M3_PER_KM3, 1.0)
        values.append(abs(residual_m3) / throughput_m3)
    return max(values) if values else None


def closure(cand, ctrl=None):
    record = {"atmosphere_ledger_closed": all(r["candidate"]["ledger_closed"] for r in cand["steps"]),
              "max_atmosphere_ledger": max(r["candidate"]["max_ledger"] for r in cand["steps"]),
              "every_step_candidate": all(r["candidate"]["calls"]["other_grid"] == 0 for r in cand["steps"]),
              "nonnegative_water": min(r["candidate"]["min_water_kg_m2"] for r in cand["steps"]) >= 0}
    ok = all(record.values())
    measures = {"land_water_residual": lambda run: _max_abs(run, "land_water_residual"),
                "ice_closure_throughput": _ice_throughput_closure}
    for key, measure in measures.items():
        value = measure(cand)
        limit = max(CLOSURE_FLOOR, 10 * (measure(ctrl) or 0.0)) if ctrl else CLOSURE_FLOOR
        record[key] = {"candidate_max": value, "limit": limit}
        ok = ok and value is not None and value <= limit
    # The preregistered ratio, reported but no longer gated (amendment 2).
    record["ice_closure_as_preregistered"] = {"candidate_max": _max_abs(cand, "ice_closure"),
                                              "control_max": _max_abs(ctrl, "ice_closure") if ctrl else None}
    record["pass"] = ok
    return record


def compatibility(directory, label):
    """A save loads with the candidate installed and steps; closure is judged against the
    same save stepped by the legacy climate. A missing or failed run fails the save."""
    paths = {arm: directory / f"compat-{label}-{arm}.json" for arm in ARMS}
    missing = [arm for arm, path in paths.items() if not path.exists()]
    if missing:
        return {"label": label, "failed_arms": missing, "pass": False}
    run, legacy = (json.loads(paths[arm].read_text()) for arm in ("candidate", "legacy"))
    steps = run["steps"]
    finite = all(np.isfinite(r.get("precip_global_mm", np.nan)) and r["precip_global_mm"] > 0 for r in steps)
    record = {"label": label, "save": Path(run["save"]).name, "save_sha256": run["save_sha256"], "world": run["world"],
              "steps": len(steps), "legacy_steps": len(legacy["steps"]), "finite_precipitation": finite,
              "closure": closure(run, legacy)}
    record["pass"] = (len(steps) == len(legacy["steps"]) > 0 and legacy["save_sha256"] == run["save_sha256"]
                      and finite and record["closure"]["pass"])
    return record


def _all_pass(node):
    if isinstance(node, dict):
        if "pass" in node and node["pass"] is False:
            return False
        return all(_all_pass(v) for k, v in node.items() if k != "pass")
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("runs", type=Path)
    parser.add_argument("--seeds", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    seeds = [int(s) for s in args.seeds.split(",") if s]
    report = {"seeds": {}, "compatibility": []}
    for seed in seeds:
        runs = {(arm, step): json.loads((args.runs / f"seed-{seed}-{arm}-{step}.json").read_text())
                for arm in ARMS for step in STEPS_MYR}
        starts = sorted({run["save_sha256"] for run in runs.values()})
        report["seeds"][str(seed)] = {
            "commits": sorted({run["commit"] for run in runs.values()}),
            "shared_start": {"sha256": starts, "pass": len(starts) == 1},
            "timestep_consistency": consistency(runs),
            "plausibility": {step: plausibility(runs["candidate", step], runs["legacy", step]) for step in STEPS_MYR},
        }
    labels = sorted({p.name[len("compat-"):].rsplit("-", 1)[0] for p in args.runs.glob("compat-*-*.*")
                     if p.suffix in (".json", ".failed")})
    report["compatibility"] = [compatibility(args.runs, label) for label in labels]
    report["g4_pass"] = _all_pass(report) and bool(report["compatibility"])
    args.out.write_text(json.dumps(report, indent=1, allow_nan=False) + "\n")
    print(json.dumps({"g4_pass": report["g4_pass"]}))


if __name__ == "__main__":
    main()
