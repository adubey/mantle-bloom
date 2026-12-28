#!/usr/bin/env python3
"""Audit the terms in RFC 0022's mountain rainfall on the original tuning worlds.

Usage: backend/.venv/bin/python bin/debug/rfc0022_g3_mountain_terms.py --out analysis/issue1093/mountain-terms.json
Use the corrected single-layer wind and the frozen steeper terrain parameters.
Compare the normal reaction coefficients with a matched 700 m capped terrain.
The reduction in terrain changes beta and rain prolongation while the wind,
evaporation inputs and vegetation field remain fixed.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from experiment_threads import EXPERIMENT_WORKERS
import json
from pathlib import Path

import numpy as np

from rfc0022_dual_transport import balance
from rfc0022_g3_worlds import (
    KNOWN_TUNING_SEEDS, SECONDS_PER_YEAR, TRANSECT_STEPS_KM, WorldExperiment,
    _wind_transects, solve_lfpm_rates, world_module,
)
from rfc0022_runtime import prolong

PROFILE_DISTANCES = tuple(range(-900, 901, 225))
TERM_NAMES = ("conversion", "vapor", "cloud_transport", "child_redistribution")


class MountainTerms(WorldExperiment):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.inputs = {}
        self.water = {}

    def _moisture_inputs(self, wind, dec, **forcing):
        result = super()._moisture_inputs(wind, dec, **forcing)
        self.inputs[dec] = result[:2]
        return result

    def _solve_season(self, wind, dec, **forcing):
        solution = super()._solve_season(wind, dec, **forcing)
        self.water[dec] = solution.water
        return solution

    def moisture_state(self, dates):
        return [(self.inputs[dec], self.water[dec]) for dec in dates]

    def finest_rain(self, parent, *, flat=False):
        if self.fine is self.coarse:
            return parent
        return prolong(parent, self.flat_child_beta if flat else self.child_beta)


def precip_terms(exp, ridge, flat):
    """Split exact terrain-minus-control effective rain into centered product terms."""
    tc, tf = (exp.params[k] for k in ("tau_c_s", "tau_f_s"))
    (rates, beta_r), water_r = ridge
    (rates_flat, beta_f), water_f = flat
    np.testing.assert_array_equal(rates, rates_flat)
    g_r, g_f = (1 - exp.recycling) / (tc + tf * np.array([beta_r, beta_f]))
    vapor_r, vapor_f = water_r.vapor_kg_m2, water_f.vapor_kg_m2
    cloud_r, cloud_f = (balance(exp.coarse.npix, exp.transport.pairs, rates, w.cloud_kg_m2)
                        for w in (water_r, water_f))
    gas_r, gas_f = vapor_r - tc * cloud_r, vapor_f - tc * cloud_f
    g_mean = 0.5 * (g_r + g_f)
    parent_terms = (0.5 * (gas_r + gas_f) * (g_r - g_f), g_mean * (vapor_r - vapor_f),
                    -tc * g_mean * (cloud_r - cloud_f))
    child_terms = [exp.finest_rain(t) for t in parent_terms]
    rain_r = exp.finest_rain(water_r.effective_precipitation_kg_m2_s)
    rain_f = exp.finest_rain(water_f.effective_precipitation_kg_m2_s, flat=True)
    child_terms.append(exp.finest_rain(water_f.effective_precipitation_kg_m2_s) - rain_f)
    terms = np.asarray(child_terms) * SECONDS_PER_YEAR
    residual = np.max(abs((rain_r - rain_f) * SECONDS_PER_YEAR - terms.sum(axis=0)))
    if residual > 1e-3:
        raise ValueError(f"rainfall decomposition residual {residual:g} mm/yr")
    return {
        "terms_mm_yr": terms,
        "rain_mm_yr": rain_r * SECONDS_PER_YEAR,
        "capped_rain_mm_yr": rain_f * SECONDS_PER_YEAR,
        "beta": beta_r,
        "capped_beta": beta_f,
        "vapor": vapor_r,
        "capped_vapor": vapor_f,
        "residual": float(residual),
    }


def report_group(metrics, indices, mask, lift):
    count = int(mask.sum())
    if count == 0:
        return {"count": count}
    columns = indices[:, mask]
    table = {name: values[columns].mean(axis=1).tolist() for name, values in metrics.items()}
    sums = lift[:, columns].mean(axis=2)
    return {"count": count, "profiles": table,
            "term_profiles_mm_yr": {key: array.tolist() for key, array in zip(TERM_NAMES, sums, strict=True)}}


def lee_ocean_response(exp, ridge, up, down, moist):
    """Attribute rain to local lee ocean using the solved evaporation as a source."""
    children = exp.fine.npix // exp.coarse.npix
    candidates = np.unique(down[:, moist] // children)
    upwind = np.unique(up[:, moist] // children)
    lee_cells = candidates[exp.coarse_ocean[candidates] & ~np.isin(candidates, upwind)]
    mask = np.zeros(exp.coarse.npix, dtype=bool)
    mask[lee_cells] = True
    responses = []
    original_rain = []
    ledgers = []
    for (rates, beta), w in ridge:
        # With evaporation fixed at its realized value, the LFPM equations
        # are linear in the given source. Solve for just the lee ocean source.
        tc, tf = exp.params["tau_c_s"], exp.params["tau_f_s"]
        isolated = solve_lfpm_rates(
            exp.coarse.npix, exp.transport.pairs, rates, beta, tc, tf,
            evaporation_kg_m2_s=np.where(mask, w.evaporation_kg_m2_s, 0),
            recycling=exp.recycling, coarse_start=False)
        water = isolated.water
        limit = 1e-8 if isolated.solver_tier == "S3" else 1e-10
        if water.relative_ledger_residual >= limit:
            raise ValueError(f"isolated lee evaporation solve residual {water.relative_ledger_residual:g}")
        ledgers.append(water.relative_ledger_residual)
        responses.append(exp.finest_rain(water.effective_precipitation_kg_m2_s) * SECONDS_PER_YEAR)
        original_rain.append(exp.finest_rain(w.effective_precipitation_kg_m2_s) * SECONDS_PER_YEAR)
    contribution = np.mean(responses, axis=0)
    observed = np.mean(original_rain, axis=0)
    original_contrast = observed[up].mean(axis=0) - observed[down].mean(axis=0)
    source_contrast = contribution[up].mean(axis=0) - contribution[down].mean(axis=0)
    contacts = (~exp.land[down]).any(axis=0) & moist
    return {
        "lee_ocean_cells": len(lee_cells),
        "worst_source_ledger": max(ledgers),
        "moist_transects_with_lee_ocean": int(contacts.sum()),
        "moist_transects": int(moist.sum()),
        "lee_rain_from_sampled_ocean_mean_mm_yr": float(contribution[down[:, contacts]].mean()) if contacts.any() else None,
        "observed_contrast_median_mm_yr": float(np.median(original_contrast[contacts])) if contacts.any() else None,
        "contrast_excluding_lee_ocean_contribution_median_mm_yr":
            float(np.median((original_contrast - source_contrast)[contacts])) if contacts.any() else None,
    }


def case(exp, pool):
    tilt = np.radians(exp.world.axial_tilt_deg)
    dates = (-tilt, tilt)
    if exp.params["vegetation"]:
        exp.set_lagged_recycling(exp.run(dates, pool, capture=True)[2])
    mvp, _, _, winds, _ = exp.run(dates, pool, capture=True)
    ridge = exp.moisture_state(dates)
    flat, *_ = exp.run(dates, pool, capture=True, flat=True)
    seasons = [precip_terms(exp, r, f) for r, f in zip(ridge, exp.moisture_state(dates), strict=True)]
    terms = np.mean([s["terms_mm_yr"] for s in seasons], axis=0)
    east, north = exp.fine_basis
    u, v = np.mean([w[:2] for w in winds], axis=0)
    eligible, sample = _wind_transects(exp.fine, exp.terrain, exp.land, u[:, None] * east + v[:, None] * north, exp.anchors)
    indices = np.stack([sample(km)[eligible] for km in PROFILE_DISTANCES])
    up_rows = [PROFILE_DISTANCES.index(-km) for km in TRANSECT_STEPS_KM]
    down_rows = [PROFILE_DISTANCES.index(km) for km in TRANSECT_STEPS_KM]
    fields = {"terrain_m": exp.terrain}
    for key in ("rain_mm_yr", "capped_rain_mm_yr", "beta", "capped_beta", "vapor", "capped_vapor"):
        mean = np.mean([s[key] for s in seasons], axis=0)
        fields[key] = np.repeat(mean, 4) if len(mean) != exp.fine.npix else mean
    wet = fields["capped_vapor"][indices[up_rows]].mean(axis=0) >= 1
    groups = {"all": np.ones(len(wet), dtype=bool), "vapor_at_least_1": wet, "vapor_below_1": ~wet}
    rows = {key: report_group(fields, indices, mask, terms) for key, mask in groups.items()}
    contrast = terms[:, indices[up_rows]].mean(axis=1) - terms[:, indices[down_rows]].mean(axis=1)
    for key, mask in groups.items():
        if mask.any():
            rows[key]["mean_ridge_shadow_terms_mm_yr"] = dict(zip(
                TERM_NAMES, contrast[:, mask].mean(axis=1).tolist(), strict=True))
            rows[key]["median_ridge_shadow_mm_yr"] = float(np.median(contrast[:, mask].sum(axis=0)))
    source_response = lee_ocean_response(exp, ridge, indices[up_rows], indices[down_rows], wet)
    observed = fields["rain_mm_yr"][indices[up_rows]].mean(axis=0) - fields["rain_mm_yr"][indices[down_rows]].mean(axis=0)
    verified_land = exp.land[indices[up_rows + down_rows]].all(axis=0)
    return {"seed": exp.world.seed, "density": 1 if exp.fine.nside == 32 else 4,
            "moisture_nside": exp.coarse.nside, "windward_wetter_fraction": float(np.mean(observed > 0)),
            "median_windward_minus_lee_mm_yr": float(np.median(observed)),
            "land_only_transects": {"count": int(verified_land.sum()),
                "windward_wetter_fraction": float(np.mean(observed[verified_land] > 0)) if verified_land.any() else None,
                "contrast_median_mm_yr": float(np.median(observed[verified_land])) if verified_land.any() else None},
            "lee_ocean_source_response": source_response, "groups": rows, "worst_identity_residual_mm_yr": max(s["residual"] for s in seasons),
            "worst_ledger": max(s["ledger"] for run in (mvp, flat) for s in run["seasonal"])}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--fine-moisture-seed", type=int, choices=sorted(KNOWN_TUNING_SEEDS))
    args = parser.parse_args()
    params_file = Path(__file__).resolve().parents[2] / "analysis/issue1093/eval20-single-layer-params.json"
    params = json.loads(params_file.read_text())
    cases = []
    with ThreadPoolExecutor(max_workers=EXPERIMENT_WORKERS) as pool:
        seeds = [args.fine_moisture_seed] if args.fine_moisture_seed else sorted(KNOWN_TUNING_SEEDS)
        for seed in seeds:
            world = world_module.generate_world(seed, node_density=1.0, climate_density=1.0, fluid_density=0.5)
            for density in ((4,) if args.fine_moisture_seed else (1, 4)):
                cases.append(case(MountainTerms(world, density, params=params,
                                                full_moisture_grid=args.fine_moisture_seed is not None), pool))
                print(f"{seed} density {density} complete", flush=True)
    output = {"profile_distances_km": PROFILE_DISTANCES, "parameters": params, "cases": cases}
    args.out.write_text(json.dumps(output, indent=2, allow_nan=False) + "\n")


if __name__ == "__main__":
    main()
