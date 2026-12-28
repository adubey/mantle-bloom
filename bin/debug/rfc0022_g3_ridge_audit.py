#!/usr/bin/env python3
"""Trace rain and incoming vapor on the registered G3 tuning ridges (#1093).

Usage: backend/.venv/bin/python bin/debug/rfc0022_g3_ridge_audit.py --out audit.json
Reports the official scorecard, and paired transect contrasts with terrain
forcing enabled and with condensation terrain capped at 700 m. Winds, sources
and lagged vegetation are shared by the two runs.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from experiment_threads import EXPERIMENT_WORKERS
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from rfc0022_g3_worlds import (
    KNOWN_TUNING_SEEDS, SECONDS_PER_YEAR, TRANSECT_STEPS_KM, WorldExperiment, _checks,
    _latitude_rings, _run_case, _transect_metrics, _wind_transects, _zonal_mean, build, fluid, world_module,
)
from rfc0022_runtime import prolong


class VaporTrace(WorldExperiment):
    def _solve_season(self, wind, dec, **kwargs):
        answer = super()._solve_season(wind, dec, **kwargs)
        self.vapor_trace.append(answer.water.vapor_kg_m2)
        self.rain_trace[dec] = answer.water.effective_precipitation_kg_m2_s
        return answer

    def run(self, *args, **kwargs):
        self.vapor_trace = []
        self.rain_trace = {}
        return super().run(*args, **kwargs)

    def native_vapor(self):
        vapor = np.mean(self.vapor_trace, axis=0)
        return np.repeat(vapor, 4) if self.coarse is not self.fine else vapor


def quantiles(values):
    return np.quantile(values, [0.25, 0.5, 0.75]).tolist() if len(values) else []


def audit_seasons(exp, dates, winds, ridge_rain, flat_rain):
    east, north = exp.fine_basis
    rows = []
    for dec, wind in zip(dates, winds, strict=True):
        u, v = wind[:2]
        tangent = u[:, None] * east + v[:, None] * north
        ridge, flat = ridge_rain[dec], flat_rain[dec]
        if exp.coarse is not exp.fine:
            ridge, flat = prolong(ridge, exp.child_beta), prolong(flat, exp.flat_child_beta)
        metrics = _transect_metrics(exp.fine, exp.terrain, exp.land, tangent,
                                    ridge * SECONDS_PER_YEAR, anchors=exp.anchors, flat_rain=flat * SECONDS_PER_YEAR)
        rows.append({"declination_rad": float(dec), **metrics})
    return rows


def audit(exp, pool):
    case = _run_case(exp, SimpleNamespace(timing_samples=3, maps_dir=None), pool)
    tilt = np.radians(exp.world.axial_tilt_deg)
    dates = (-tilt, tilt)
    _, _, ridge, winds, _ = exp.run(dates, pool, capture=True)
    ridge_seasons = exp.rain_trace
    _, _, flat, *_ = exp.run(dates, pool, capture=True, flat=True)
    case["season_aligned_transects"] = audit_seasons(exp, dates, winds, ridge_seasons, exp.rain_trace)
    vapor = exp.native_vapor()
    u, v = np.mean([season[:2] for season in winds], axis=0)
    east, north = exp.fine_basis
    eligible, sample = _wind_transects(exp.fine, exp.terrain, exp.land,
                                      u[:, None] * east + v[:, None] * north, exp.anchors)
    pixels_up = np.stack([sample(-km)[eligible] for km in TRANSECT_STEPS_KM])
    pixels_down = np.stack([sample(km)[eligible] for km in TRANSECT_STEPS_KM])
    upstream = vapor[pixels_up].mean(axis=0)
    excess = (ridge - flat) * SECONDS_PER_YEAR
    ridge_signal = excess[pixels_up].mean(axis=0) - excess[pixels_down].mean(axis=0)
    moist = upstream >= 1
    case["ridge_trace"] = {
        "flat_control_upwind_vapor_kg_m2_quartiles": quantiles(upstream),
        "ridge_induced_contrast_mm_yr_quartiles": quantiles(ridge_signal),
        "moist_transects_count": int(moist.sum()),
        "ridge_signal_moist_mm_yr_quartiles": quantiles(ridge_signal[moist]),
        "ridge_signal_dry_mm_yr_quartiles": quantiles(ridge_signal[~moist]),
    }
    return case


def manufactured_gradient():
    metrics = {}
    for nside in (32, 64, 128):
        grid = build(nside)
        temperature = 20 - 40 * grid.world_xyz[:, 2]**2
        anomaly = temperature - _zonal_mean(temperature, _latitude_rings(grid.lat_rad))
        x, y = fluid.gradient(-70 * anomaly, grid)
        metrics[str(nside)] = float(1000 * np.hypot(x, y).max())
    return metrics


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    params = json.loads((Path(__file__).resolve().parents[2] /
                        "analysis/issue1093/eval20-single-layer-params.json").read_text())
    cases = []
    with ThreadPoolExecutor(max_workers=EXPERIMENT_WORKERS) as pool:
        for seed in sorted(KNOWN_TUNING_SEEDS):
            world = world_module.generate_world(seed, node_density=1.0, climate_density=1.0, fluid_density=0.5)
            for density in (1, 4):
                cases.append(audit(VaporTrace(world, density, params=params), pool))
                print(f"{seed} density {density} complete", flush=True)
    output = {"parameters": params, "checks": _checks(cases), "worlds": cases,
              "manufactured_zonal_max_anomaly_gradient_pa_per_km": manufactured_gradient()}
    args.out.write_text(json.dumps(output, indent=2, allow_nan=False) + "\n")


if __name__ == "__main__":
    main()
