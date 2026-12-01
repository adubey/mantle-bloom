#!/usr/bin/env python3
"""Compare single and two-layer moisture over the RFC 0022 synthetic ridges.

Usage: backend/.venv/bin/python bin/debug/rfc0022_stratified_ridge.py --out analysis/issue1093/stratified-ridge.json
The flat reference fixes the ocean water source. All variants use that same
source and terrain, with separate ridge and flat solves. No world seed is used.
"""
import argparse
import json
from pathlib import Path

import numpy as np

from rfc0022_g3_worlds import _transect_metrics, build, build_transport_faces, fluid, prepare_dual, solve_lfpm_rates
from rfc0022_ridge import SECONDS_PER_YEAR, ridge_geometry
from rfc0022_runtime import prolong

TAU_S = 1500.0
DIFFUSIVITY_M2_S = 250_000.0
BASE_BETA = 30.0
TRANSFER_DEPTH_M = 2000.0
EXCHANGE_PERIOD_S = 24.0 * 3600


def zonal_wind(grid, speed):
    tangent = np.cross([0, 0, speed], grid.world_xyz)
    east = np.einsum("ij,ij->i", tangent, grid.east)
    north = np.einsum("ij,ij->i", tangent, grid.north)
    return tangent, east, north


class Experiment:
    def __init__(self, wind_nside, moisture_nside):
        self.fine = build(wind_nside)
        self.grid = self.fine if wind_nside == moisture_nside else build(moisture_nside)
        self.anchors = self.fine if wind_nside == 32 else build(32)
        self.n = self.grid.npix
        self.fine_wind = zonal_wind(self.fine, 10)[0]
        self.transport = prepare_dual(self.grid, build_transport_faces(moisture_nside))
        self.horizontal = {speed: self._horizontal(speed) for speed in (7, 10, 16)}
        self.vertical_pairs = np.column_stack((np.arange(self.n), np.arange(self.n) + self.n))
        self.layer_pairs = np.concatenate((self.transport.pairs, self.transport.pairs + self.n, self.vertical_pairs))

    def _horizontal(self, speed):
        _, u, v = zonal_wind(self.grid, speed)
        return self.transport.rates(u, v, np.full(self.n, DIFFUSIVITY_M2_S))

    def restrict(self, values):
        return values.reshape(self.n, -1).mean(axis=1)

    def single(self, beta, prescribed, **kwargs):
        return solve_lfpm_rates(
            self.n, self.transport.pairs, self.horizontal[10], beta, TAU_S, TAU_S,
            evaporation_kg_m2_s=prescribed, coarse_start=False, **kwargs,
        )

    def two(self, beta, prescribed, terrain, *, equal=False, lift=0.0, upper_beta_scale=0.5, shear=True):
        if equal:
            # Identical velocities and reactions, with the exchange and source
            # in the same 2:1 equilibrium split, reproduce the single layer.
            return self._solve_layers(
                self.horizontal[10], self.horizontal[10], beta, beta, prescribed * (2 / 3),
                prescribed * (1 / 3), np.zeros_like(terrain))
        lower_speed, upper_speed = (7, 16) if shear else (10, 10)
        slope_rate = np.zeros_like(terrain)
        if lift:
            _, u, v = zonal_wind(self.grid, lower_speed)
            grad_east, grad_north = fluid.gradient(terrain, self.grid)
            slope_rate = lift * (u * grad_east + v * grad_north) / TRANSFER_DEPTH_M
        return self._solve_layers(
            self.horizontal[lower_speed], self.horizontal[upper_speed],
            beta, np.maximum(0.5, beta * upper_beta_scale), prescribed, np.zeros_like(prescribed), slope_rate)

    def _solve_layers(self, lower, upper, beta_low, beta_high, source_low, source_high, slope_rate):
        background = 1 / EXCHANGE_PERIOD_S
        vertical = np.column_stack((background + np.maximum(slope_rate, 0),
                                    2 * background + np.maximum(-slope_rate, 0)))
        rates = np.concatenate((lower, upper, vertical))
        # The native API accepts HEALPix-sized allocations. The two unused
        # slots per column are disconnected and have no sources or initial water.
        beta = np.concatenate((beta_low, beta_high, np.ones(2 * self.n)))
        source = np.concatenate((source_low, source_high, np.zeros(2 * self.n)))
        return solve_lfpm_rates(self.n * 4, self.layer_pairs, rates, beta, TAU_S, TAU_S,
                                evaporation_kg_m2_s=source, coarse_start=False)

    def rainfall(self, answer, child_beta):
        water = answer.water
        layers = water.effective_precipitation_kg_m2_s.reshape(-1, self.n)
        rain = layers.sum(axis=0)
        if self.fine is not self.grid:
            rain = prolong(rain, child_beta)
        total_source = float(water.evaporation_kg_m2_s.sum())
        residual = abs(float(rain.mean() * self.n) - total_source) / total_source
        if max(residual, water.relative_ledger_residual) >= 1e-10 or min(
                water.vapor_kg_m2.min(), water.cloud_kg_m2.min()) < 0.0:
            raise RuntimeError("layered solve or rain transfer failed its water budget")
        if np.any(layers[2:] != 0.0):
            raise RuntimeError("inactive padding produced precipitation")
        return rain * SECONDS_PER_YEAR, {
            "ledger": water.relative_ledger_residual, "rain_after_transfer_residual": residual,
            "tier": answer.solver_tier,
            "upper_rain_share": float(layers[1].sum() / layers.sum()) if len(layers) > 1 else None,
        }


def comparisons(exp, terrain, beta, source):
    return {
        "single": exp.single(beta, source),
        "identical_layers_check": exp.two(beta, source, terrain, equal=True),
        "surface_source_only": exp.two(beta, source, terrain, upper_beta_scale=1, shear=False),
        "wind_shear_only": exp.two(beta, source, terrain, upper_beta_scale=1),
        "cooler_upper_only": exp.two(beta, source, terrain, shear=False),
        "stratified_no_lift": exp.two(beta, source, terrain),
        "stratified_lift": exp.two(beta, source, terrain, lift=1.0),
        "stratified_double_lift": exp.two(beta, source, terrain, lift=2.0),
        "stratified_lift_colder_upper": exp.two(beta, source, terrain, lift=1.0, upper_beta_scale=0.25),
    }


def evaluate(exp, zonal):
    lon, lat, land, terrain, _, _ = ridge_geometry(exp.fine, zonal, False)
    child_beta = np.maximum(1.0, BASE_BETA * np.exp(-terrain / 2200))
    flat_beta = np.full(exp.n, BASE_BETA)
    evap_rate = exp.restrict(np.where(land, 0.0, 6e-6))
    source = exp.single(flat_beta, 0.0, evap_rate_s=evap_rate, saturation_kg_m2=40.0).water.evaporation_kg_m2_s
    ridge = comparisons(exp, exp.restrict(terrain), exp.restrict(child_beta), source)
    flat = comparisons(exp, np.zeros(exp.n), flat_beta, source)
    results = {}
    coarse_lon, coarse_lat, *_ = ridge_geometry(exp.grid, zonal, False)
    offshore = (abs(coarse_lat) < 5) & (-24 <= coarse_lon) & (coarse_lon < -18)
    single_rain, _ = exp.rainfall(ridge["single"], child_beta)
    windward = (abs(lat) < 5) & (-12 <= lon) & (lon < -4)
    lee = (abs(lat) < 5) & (4 <= lon) & (lon < 12)
    for name, answer in ridge.items():
        rain, budget = exp.rainfall(answer, child_beta)
        control, flat_budget = exp.rainfall(flat[name], np.ones(exp.fine.npix))
        if name == "identical_layers_check" and not np.allclose(rain, single_rain, atol=1e-5, rtol=1e-8):
            raise RuntimeError("identical layers did not reproduce the one-layer solve")
        metrics = _transect_metrics(exp.fine, terrain, land, exp.fine_wind, rain, anchors=exp.anchors, flat_rain=control)
        matched = _transect_metrics(exp.fine, terrain, land, exp.fine_wind, control, anchors=exp.anchors)
        vapor = answer.water.vapor_kg_m2.reshape(-1, exp.n).sum(axis=0)
        results[name] = {
            **metrics, "upwind_offshore_vapor_kg_m2": float(vapor[offshore].mean()), "matched_flat_contrast_mm_yr": matched["median_windward_minus_lee_mm_yr"],
            "windward_rain_mm_yr": float(rain[windward].mean()), "lee_rain_mm_yr": float(rain[lee].mean()),
            "windward_ridge_minus_flat_mm_yr": float((rain - control)[windward].mean()),
            "lee_ridge_minus_flat_mm_yr": float((rain - control)[lee].mean()),
            "ridge_budget": budget, "flat_budget": flat_budget,
        }
    return {"global_prescribed_evaporation_mm_yr": float(source.mean() * SECONDS_PER_YEAR),
            "comparisons": results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    results = {}
    for density, wind, moisture in ((1, 32, 32), (4, 128, 64)):
        experiment = Experiment(wind, moisture)
        results[str(density)] = {name: evaluate(experiment, zonal) for name, zonal in (("zonal", True), ("finite", False))}
        print(f"density {density} complete", flush=True)
    args.out.write_text(json.dumps(results, indent=2, allow_nan=False) + "\n")


if __name__ == "__main__":
    main()
