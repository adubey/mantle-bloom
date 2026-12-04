"""Fit regressions of 20 Myr plate motion on the #1135 flow and brake schedule.

Pools every `probe_mantle_warmup.py` output under a capture directory, one row per seed and
late branch, and predicts relative boundary speed, global RMS speed and the share of
low-pull plates from six schedule features. Needs scikit-learn (not a project dependency):

    python -m venv /tmp/ml && /tmp/ml/bin/pip install scikit-learn
    /tmp/ml/bin/python bin/debug/fit_issue1135_regressions.py ~/mantle-bloom-captures/issue1135 --out fit.json
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
from sklearn.ensemble import GradientBoostingRegressor, RandomForestRegressor
from sklearn.inspection import permutation_importance
from sklearn.linear_model import RidgeCV
from sklearn.metrics import mean_absolute_error, r2_score
from sklearn.model_selection import LeaveOneGroupOut, cross_val_predict
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import PolynomialFeatures, StandardScaler

FEATURES = ("log2_early_flow", "early_relief_jam_brake", "early_craton_brake",
            "log2_late_flow", "late_relief_jam_brake", "late_craton_brake")
TARGETS = {
    "relative_speed_cm_per_yr": lambda s: s["with_pull"]["relative_boundary_median_cm_per_yr"],
    "global_rms_cm_per_yr": lambda s: s["with_pull"]["global_rms_cm_per_yr"],
    "low_pull_plate_fraction": lambda s: s["plates_under_five_pct_positive_pull"] / s["plates"],
}
EARTH = {"relative_speed_cm_per_yr": 2.99, "global_rms_cm_per_yr": 4.39, "low_pull_plate_fraction": 35 / 52}


def brakes(contact, craton_gain, craton_only):
    """Split the contact brake into its relief/jam part and its craton part (torque.py)."""
    return (0.0 if craton_only else contact), contact * craton_gain


def load_rows(root: Path):
    rows = {}
    for path in sorted(root.rglob("*.json")):
        if "crashed" in path.name or path.name.endswith(".partial.json"):
            continue
        report = json.loads(path.read_text())
        if "worlds" not in report or not report["worlds"] or "branches" not in (report["worlds"][0] or {}):
            continue
        early_contact = report.get("early_contact_drag_multiplier", report.get("contact_drag_multiplier"))
        craton_gain = report.get("craton_drag_multiplier", 1.0)
        craton_only = report.get("craton_only_brake", False)
        for world in report["worlds"]:
            for branch in world["branches"]:
                end = branch["samples"][-1]
                if end["age_myr"] != 20.0:
                    raise ValueError(f"{path}: branch stopped at {end['age_myr']} Myr")
                late_contact = branch.get("late_brake", report.get("late_contact_drag_multiplier", early_contact))
                x = (np.log2(report["early_flow"]), *brakes(early_contact, craton_gain, craton_only),
                     np.log2(branch["late_flow"]), *brakes(late_contact, craton_gain, craton_only))
                y = tuple(f(end) for f in TARGETS.values())
                key = (tuple(round(v, 9) for v in x), world["seed"])
                if key in rows:
                    # The same setting and seed run twice is a determinism check, not new data.
                    if not np.allclose(rows[key][1], y, rtol=1e-9, atol=1e-12):
                        raise ValueError(f"{path}: seed {world['seed']} differs from an earlier run of the same setting")
                    continue
                rows[key] = (x, y, path.parent.name)
    return rows


def models():
    return {
        "quadratic ridge": make_pipeline(PolynomialFeatures(2, include_bias=False), StandardScaler(),
                                         RidgeCV(alphas=np.logspace(-3, 3, 25))),
        "random forest": RandomForestRegressor(n_estimators=500, min_samples_leaf=2, random_state=0),
        "gradient boosting": GradientBoostingRegressor(n_estimators=400, max_depth=3, learning_rate=0.05,
                                                       subsample=0.8, random_state=0),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    rows = load_rows(args.root)
    keys = list(rows)
    X = np.array([rows[k][0] for k in keys])
    Y = np.array([rows[k][1] for k in keys])
    seeds = np.array([k[1] for k in keys])
    conditions = np.unique(X, axis=0, return_inverse=True)[1].ravel()
    print(f"{len(X)} rows, {conditions.max() + 1} conditions, {len(set(seeds))} seeds")

    report = {"features": FEATURES, "rows": len(X), "conditions": int(conditions.max() + 1),
              "seeds": sorted(set(map(int, seeds))), "targets": {}}
    for t, name in enumerate(TARGETS):
        y = Y[:, t]
        # Ceiling: predicting each row by its own condition's seed mean (seed noise only).
        cond_mean = np.array([y[conditions == c].mean() for c in conditions])
        entry = {"seed_noise_ceiling_r2": r2_score(y, cond_mean), "models": {}}
        print(f"\n{name}  (seed-noise ceiling R² {entry['seed_noise_ceiling_r2']:.3f}, sd {y.std():.3f})")
        for label, model in models().items():
            scores = {}
            for split, groups in (("leave_one_condition_out", conditions), ("leave_one_seed_out", seeds)):
                pred = cross_val_predict(model, X, y, groups=groups, cv=LeaveOneGroupOut())
                scores[split] = {"r2": r2_score(y, pred), "mae": mean_absolute_error(y, pred)}
            model.fit(X, y)
            imp = permutation_importance(model, X, y, n_repeats=20, random_state=0)
            scores["permutation_importance"] = dict(zip(FEATURES, imp.importances_mean.tolist()))
            entry["models"][label] = scores
            c, s = scores["leave_one_condition_out"], scores["leave_one_seed_out"]
            top = sorted(scores["permutation_importance"].items(), key=lambda kv: -kv[1])[:3]
            print(f"  {label:18s} new-condition R² {c['r2']:.3f} MAE {c['mae']:.3f} | new-seed R² {s['r2']:.3f} MAE {s['mae']:.3f}"
                  f" | top: {', '.join(f'{k} {v:.2f}' for k, v in top)}")
        report["targets"][name] = entry

    # Where does each fitted model put Earth? Search a dense grid of normal-brake schedules.
    flows = np.log2([0.5, 0.75, 1, 1.5, 2, 3, 4, 6, 8])
    brakes_grid = np.linspace(0, 0.5, 11)
    grid = np.array([(ef, eb, eb, lf, lb, lb) for ef in flows for eb in brakes_grid for lf in flows for lb in brakes_grid])
    best = {}
    for label in models():
        preds = []
        for t, name in enumerate(TARGETS):
            m = models()[label].fit(X, Y[:, t])
            preds.append(m.predict(grid))
        P = np.array(preds).T
        miss = np.sqrt(sum(((P[:, t] - EARTH[n]) / EARTH[n]) ** 2 for t, n in enumerate(TARGETS)))
        i = int(np.argmin(miss))
        best[label] = {"early_flow": 2 ** grid[i, 0], "early_brake": grid[i, 1], "late_flow": 2 ** grid[i, 3],
                       "late_brake": grid[i, 4], "predicted": dict(zip(TARGETS, P[i].tolist())),
                       "relative_miss": float(miss[i])}
    report["closest_to_earth_normal_brake"] = best
    print("\nClosest predicted schedule to Earth (normal brake, grid search):")
    for label, b in best.items():
        p = b["predicted"]
        print(f"  {label:18s} {b['early_flow']:g}x/{b['early_brake']:.2f} -> {b['late_flow']:g}x/{b['late_brake']:.2f}:"
              f" rel {p['relative_speed_cm_per_yr']:.2f}, rms {p['global_rms_cm_per_yr']:.2f},"
              f" low-pull {100 * p['low_pull_plate_fraction']:.0f}%")
    args.out.write_text(json.dumps(report, indent=1) + "\n")


if __name__ == "__main__":
    main()
