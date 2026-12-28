#!/usr/bin/env python3
"""Fit one RFC 0022 parameter set to the rain-shadow floors on known tuning worlds.

Usage: backend/.venv/bin/python bin/debug/rfc0022_inverse_rain_shadow.py --out analysis/issue1093/inverse-rain-shadow.json
Score a bounded, reproducible search at both densities. Recheck the finalists with
the complete diagnostic, including the interior, current and seasonal controls.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from experiment_threads import EXPERIMENT_WORKERS
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
from scipy.stats import qmc

from rfc0022_g3_worlds import (
    KNOWN_TUNING_SEEDS, SECONDS_PER_YEAR, WorldExperiment, _checks, _run_case,
    _transect_metrics, world_module,
)

TARGET_FRACTION = 0.65
TARGET_CONTRAST = 100.0
BOUNDS = {
    "beta0": (20.0, 65.0),
    "h0_m": (700.0, 3000.0),
    "beta_min": (0.5, 1.0),
    "tau_c_s": (1000.0, 2500.0),
    "tau_f_s": (1000.0, 2500.0),
    "ld_m": (5000.0, 25000.0),
    "hmix_m": (1500.0, 3000.0),
    "c_adv": (0.7, 1.3),
    "ce": (0.001, 0.0018),
}


def rain_shadow_case(exp, params, pool):
    exp.configure(params)
    tilt = np.radians(exp.world.axial_tilt_deg)
    solstices = (-tilt, tilt)
    if params["vegetation"]:
        exp.set_lagged_recycling(exp.run(solstices, pool, capture=True)[2])
    budgets, _, rain, winds, _ = exp.run(solstices, pool, capture=True)
    u, v = np.mean([snapshot[:2] for snapshot in winds], axis=0)
    east, north = exp.fine_basis
    score = _transect_metrics(exp.fine, exp.terrain, exp.land, u[:, None] * east + v[:, None] * north,
                              rain * SECONDS_PER_YEAR, anchors=exp.anchors)
    fraction = score["windward_wetter_fraction"]
    contrast = score["median_windward_minus_lee_mm_yr"]
    seasons = budgets["seasonal"]
    ledger = max(max(s["ledger"], s["independent_ledger"]) for s in seasons)
    valid = all(
        max(s["ledger"], s["independent_ledger"]) < (1e-8 if s["tier"] == "S3" else 1e-10)
        and min(s["min_vapor_kg_m2"], s["min_cloud_kg_m2"]) >= 0 for s in seasons
    )
    if not valid:
        raise RuntimeError("water budget or positivity check failed")
    return [exp.world.seed, 1 if exp.fine.nside == 32 else 4, fraction, contrast, ledger]


def score_candidate(cases):
    gaps = []
    passed = 0
    for _, _, fraction, contrast, _ in cases:
        if fraction is None or contrast is None:
            return None, 0
        f_gap = max(0, (TARGET_FRACTION - fraction) / TARGET_FRACTION)
        c_gap = min(2, max(0, (TARGET_CONTRAST - contrast) / TARGET_CONTRAST))
        gaps.append(f_gap + c_gap)
        passed += fraction >= TARGET_FRACTION and contrast > TARGET_CONTRAST
    return float(max(gaps) + np.mean(gaps)), int(passed)


def coordinates(params):
    return np.array([(params[name] - low) / (high - low) for name, (low, high) in BOUNDS.items()])


def param_set(base, vector):
    return base | {name: float(low + x * (high - low)) for x, (name, (low, high)) in zip(vector, BOUNDS.items(), strict=True)}


def run_candidate(experiments, params, vector, pool, stage):
    try:
        cases = [rain_shadow_case(exp, params, pool) for exp in experiments]
    except (ValueError, RuntimeError) as exc:
        return {"stage": stage, "vector": vector.tolist(), "loss": None, "passing_cases": 0, "error": str(exc)}
    loss, passed = score_candidate(cases)
    return {"stage": stage, "vector": vector.tolist(), "loss": loss, "passing_cases": passed, "cases": cases}


def search(experiments, base, pool):
    source = qmc.Sobol(d=len(BOUNDS), scramble=True, seed=1093)
    first = coordinates(base)
    records = [run_candidate(experiments, base, first, pool, "baseline")]

    def assess(vectors, name):
        for vector in vectors:
            record = run_candidate(experiments, param_set(base, vector), vector, pool, name)
            records.append(record)
        best = min((r for r in records if r["loss"] is not None), key=lambda r: r["loss"])
        print(f"{name}: {len(records)} candidates, best loss {best['loss']:.3f}, "
              f"passes {best['passing_cases']}/6", flush=True)
        return np.array(best["vector"])

    center = assess(source.random_base2(5), "global")
    for round_no, radius in enumerate((0.3, 0.12), 1):
        samples = source.random(16)
        vectors = np.clip(center + radius * (2 * samples - 1), 0, 1)
        center = assess(vectors, f"refine-{round_no}")
    return records


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    base_file = root / "analysis/issue1093/eval20-single-layer-params.json"
    base = json.loads(base_file.read_text())
    experiments = []
    with ThreadPoolExecutor(max_workers=EXPERIMENT_WORKERS) as pool:
        for seed in sorted(KNOWN_TUNING_SEEDS):
            world = world_module.generate_world(seed, node_density=1.0, climate_density=1.0, fluid_density=0.5)
            experiments.extend(WorldExperiment(world, density, params=base) for density in (1, 4))
        records = search(experiments, base, pool)
        valid = [r for r in records if r["loss"] is not None]
        by_loss = min(valid, key=lambda r: r["loss"])
        by_passes = min(valid, key=lambda r: (-r["passing_cases"], r["loss"]))
        checks = {}
        evaluated = {}
        for label, record in (("minimum_shortfall", by_loss), ("most_threshold_passes", by_passes)):
            index = records.index(record)
            if index in evaluated:
                checks[label] = evaluated[index]
                continue
            params = param_set(base, record["vector"])
            cases = []
            for exp in experiments:
                exp.configure(params)
                cases.append(_run_case(exp, SimpleNamespace(timing_samples=3, maps_dir=None), pool))
            checks[label] = {"params": params, "record": index, "checks": _checks(cases),
                             "scores": [{"seed": c["seed"], "density": c["density"],
                                         "fidelity": c["fidelity_checks"]} for c in cases]}
            evaluated[index] = checks[label]
            print(f"{label}: full scorecard complete", flush=True)
    output = {"base_params": base, "bounds": BOUNDS,
              "case_columns": ["seed", "density", "windward_wetter_fraction", "median_contrast_mm_yr", "worst_ledger"],
              "vector_parameter_order": list(BOUNDS), "records": records, "finalists": checks}
    args.out.write_text(json.dumps(output, indent=2, allow_nan=False) + "\n")


if __name__ == "__main__":
    main()
