#!/usr/bin/env python3
"""Attribute ocean rainout and inland transport with prescribed evaporation (#1107).

Capture the production Earth snapshot, then run a 2x2 experiment with doubled
marine beta and doubled advection. Diffusion and convergence forcing stay at the
captured values. Solve ocean and land sources independently to verify attribution.

    backend/.venv/bin/python bin/debug/issue1107_fixed_evaporation.py \
        "<earth-save>" --out "<private-capture-directory>"

Controls and decision rules are in analysis/issue1107/experiment1-plan.md.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import resource
import subprocess
import sys
import time

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from app import persistence  # noqa: E402
from app.hydroclimate import climate, climate_moisture, lfpm  # noqa: E402
from app.hydroclimate.climate_wind import restrict_wind_to_parent  # noqa: E402
from app.hydroclimate.lfpm_remap import parent_transfer_residual, prolong  # noqa: E402
from rfc0022_climate_metrics import distance_to_mask  # noqa: E402

YEAR = climate_moisture.SECONDS_PER_YEAR
ARMS = (
    ("control", 1.0, 1.0),
    ("marine_retention", 2.0, 1.0),
    ("advection", 1.0, 2.0),
    ("combined", 2.0, 2.0),
)


@dataclass
class PreparedSeason:
    pairs: np.ndarray
    rates: np.ndarray
    advection: np.ndarray
    beta: np.ndarray
    evaporation: np.ndarray
    tau_c_s: float
    tau_f_s: float
    production: lfpm.LFPMSolution
    declination_rad: float


def capture_production(world):
    """Capture exact native solver inputs using the production climate entry point."""
    original = lfpm.solve_lfpm_rates
    captured = {}

    def observe(n, pairs, rates, beta, tau_c_s, tau_f_s, *args, **kwargs):
        answer = original(n, pairs, rates, beta, tau_c_s, tau_f_s, *args, **kwargs)
        if np.any(np.asarray(kwargs.get("recycling", 0.0)) != 0.0):
            raise ValueError("this preregistered snapshot requires zero recycling")
        captured[id(answer)] = (pairs.copy(), rates.copy(), beta.copy(), tau_c_s, tau_f_s)
        return answer

    observations = []
    lfpm.solve_lfpm_rates = observe
    try:
        fields = climate.compute_climate(
            world, *climate.grid_dimensions(world.climate_density),
            on_moisture_solved=lambda surface, result: observations.append((surface, result)),
        )
    finally:
        lfpm.solve_lfpm_rates = original

    surface, result = observations[0]
    prepared = []
    for wind, answer in zip(surface.wind.seasons, result.seasons, strict=True):
        pairs, rates, beta, tau_c, tau_f = captured[id(answer)]
        u, v, _ = restrict_wind_to_parent(wind, surface.wind_geometry, surface.geometry.coarse)
        factor = climate_moisture.DEFAULT_MOISTURE_PARAMS.c_adv
        advection = surface.geometry.transport.rates(u * factor, v * factor, np.zeros_like(u))
        prepared.append(PreparedSeason(
            pairs, rates, advection, beta, answer.water.evaporation_kg_m2_s.copy(),
            tau_c, tau_f, answer, float(wind.declination_rad),
        ))
    return fields, surface, prepared


def solve(prepared, rates, beta, source):
    answer = lfpm.solve_lfpm_rates(
        len(beta), prepared.pairs, rates, beta, prepared.tau_c_s, prepared.tau_f_s,
        evaporation_kg_m2_s=source, coarse_start=False,
    )
    water = answer.water
    limit = 1e-8 if answer.solver_tier == "S3" else 1e-10
    if water.relative_ledger_residual > limit:
        raise RuntimeError("atmospheric ledger failed")
    if min(water.vapor_kg_m2.min(), water.cloud_kg_m2.min()) < 0.0:
        raise RuntimeError("negative water column")
    if not np.isfinite(water.vapor_kg_m2 + water.cloud_kg_m2).all():
        raise RuntimeError("nonfinite water column")
    return answer


def coastal_flux(pairs, rates, columns, ocean):
    """Report directed exchange and its signed net, globally area normalized."""
    i, j = pairs.T
    ocean_to_land = ocean[i] & ~ocean[j]
    land_to_ocean = ~ocean[i] & ocean[j]
    forward = rates[:, 0] * columns[i]
    reverse = rates[:, 1] * columns[j]
    inward = forward[ocean_to_land].sum() + reverse[land_to_ocean].sum()
    outward = reverse[ocean_to_land].sum() + forward[land_to_ocean].sum()
    return np.array([inward, outward, inward - outward]) / len(ocean)


def annual_interface(seasons, geometry, child_beta):
    fine = [prolong(water.effective_precipitation_kg_m2_s, child_beta) for water in seasons]
    parent_error = max(
        parent_transfer_residual(water.effective_precipitation_kg_m2_s, child)
        for water, child in zip(seasons, fine, strict=True)
    )
    rain = np.mean(fine, axis=0)
    mass = geometry.mass_map @ rain
    residual = abs(float(mass.sum() - rain.mean())) / float(rain.mean())
    if max(parent_error, residual) > 1e-12:
        raise RuntimeError("rainfall transfer failed")
    interface = (mass / geometry.target_area_fractions).reshape(geometry.target_shape) * YEAR
    return interface, {"parent": float(parent_error), "interface": float(residual)}


def regions(fields):
    land = ~fields.is_ocean
    distance = distance_to_mask(fields.world_xyz, fields.is_ocean)
    masks = {
        "global": np.ones_like(land), "ocean": ~land, "land": land,
        "near_coast": land & (distance < 500.0),
        "deep_interior": land & (distance > 1500.0),
        "polar_land": land & (np.abs(fields.lat_deg[:, None]) >= 60.0),
    }
    for low, high in ((0, 500), (500, 1000), (1000, 1500), (1500, 2000), (2000, np.inf)):
        masks[f"distance_{low}_{high}_km"] = land & (distance >= low) & (distance < high)
    return masks


def summarize_regions(rain, area, masks):
    return {
        name: float(np.average(rain[mask], weights=area[mask])) if mask.any() else None
        for name, mask in masks.items()
    }


def solve_season(prepared, ocean, marine_factor, advection_factor):
    rates = prepared.rates + (advection_factor - 1.0) * prepared.advection
    beta = prepared.beta * np.where(ocean, marine_factor, 1.0)
    total = solve(prepared, rates, beta, prepared.evaporation)
    tagged_ocean = solve(prepared, rates, beta, np.where(ocean, prepared.evaporation, 0.0))
    tagged_land = solve(prepared, rates, beta, np.where(ocean, 0.0, prepared.evaporation))
    water = total.water
    tag_errors = []
    for field in ("vapor_kg_m2", "cloud_kg_m2"):
        expected = getattr(water, field)
        reconstruction = getattr(tagged_ocean.water, field) + getattr(tagged_land.water, field)
        tag_errors.append(float(np.max(abs(reconstruction - expected)) / expected.max()))
    tag_error = max(tag_errors)
    if tag_error > 1e-8:
        raise RuntimeError("tagged sources failed superposition")
    columns = water.vapor_kg_m2 + water.cloud_kg_m2
    flux = coastal_flux(prepared.pairs, rates, columns, ocean)
    land_balance = float((water.effective_precipitation_kg_m2_s - prepared.evaporation)[~ocean].sum() / len(ocean))
    transport_error = float(abs(flux[2] - land_balance) / prepared.evaporation.mean())
    if transport_error > 1e-8:
        raise RuntimeError("native cross-coast transport failed the land budget")
    metrics = {
        "declination_rad": prepared.declination_rad,
        "ledger": float(water.relative_ledger_residual),
        "solver_tier": total.solver_tier,
        "tag_superposition_residual": tag_error,
        "coastal_budget_residual": transport_error,
        "coastal_transfer_global_mm_yr": (flux * YEAR).tolist(),
        "column_kg_m2": float(columns.mean()),
        "turnover_days": float(columns.sum() / water.effective_precipitation_kg_m2_s.sum() / 86400),
    }
    return (total, tagged_ocean, tagged_land), metrics


def run_arm(arm, fields, surface, prepared, masks, out):
    name, marine_factor, advection_factor = arm
    started = time.perf_counter()
    solutions = []
    metrics = []
    for season in prepared:
        answers, diagnostic = solve_season(season, surface.coarse_ocean, marine_factor, advection_factor)
        solutions.append(answers)
        metrics.append(diagnostic)

    geometry = surface.geometry
    child_beta = climate_moisture._terrain_beta(surface.terrain, climate_moisture.DEFAULT_MOISTURE_PARAMS)
    rain, transfers = annual_interface([s[0].water for s in solutions], geometry, child_beta)
    tagged_rain, _ = annual_interface([s[1].water for s in solutions], geometry, child_beta)
    area = geometry.target_area_fractions.reshape(geometry.target_shape)
    native_rain = np.mean([s[0].water.effective_precipitation_kg_m2_s for s in solutions], axis=0)
    native_tag = np.mean([s[1].water.effective_precipitation_kg_m2_s for s in solutions], axis=0)
    evaporation = np.mean([s.evaporation for s in prepared], axis=0)
    ocean = surface.coarse_ocean
    region_means = summarize_regions(rain, area, masks)
    source_means = summarize_regions(tagged_rain, area, masks)
    source_global_input = float(evaporation[ocean].sum() / len(ocean) * YEAR)
    global_residual = abs(region_means["global"] - float(evaporation.mean() * YEAR)) / float(evaporation.mean() * YEAR)
    if global_residual > 1e-8:
        raise RuntimeError("fixed global evaporation budget failed")
    baseline_error = None
    if name == "control":
        baseline_error = float(np.max(abs(rain - fields.precipitation_mm)))
        if baseline_error > 0.01:
            raise RuntimeError("fixed-source baseline failed production reproduction")
    land_volume = float(np.sum(rain[masks["land"]] * area[masks["land"]]))
    tagged_land_volume = float(np.sum(tagged_rain[masks["land"]] * area[masks["land"]]))
    summary = {
        "marine_beta_factor": marine_factor, "advection_factor": advection_factor,
        "rain_mm_yr": region_means,
        "ocean_source_rain_mm_yr": source_means,
        "interface_land_rain_share_pct": 100.0 * land_volume / region_means["global"],
        "native_land_rain_share_pct": 100.0 * float(native_rain[~ocean].sum() / native_rain.sum()),
        "ocean_source_fraction_raining_on_native_land_pct": 100.0 * float(native_tag[~ocean].sum() / evaporation[ocean].sum()),
        "ocean_source_fraction_raining_on_interface_land_pct": 100.0 * tagged_land_volume / source_global_input,
        "seasons": metrics, "transfer_residuals": transfers,
        "global_input_residual": global_residual,
        "production_max_cell_error_mm_yr": baseline_error,
        "wall_seconds": time.perf_counter() - started,
    }
    np.savez_compressed(out / f"{name}-rain.npz", rain=rain, ocean_source_rain=tagged_rain, ocean=fields.is_ocean)
    (out / f"{name}.json").write_text(json.dumps(summary, indent=2, allow_nan=False) + "\n")
    print(f"{name}: land={region_means['land']:.2f}, interior={region_means['deep_interior']:.2f}, global={region_means['global']:.2f} mm/yr", flush=True)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("save", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    data = args.save.read_bytes()
    world = persistence.load_world_bytes(data)
    fields, surface, prepared = capture_production(world)
    masks = regions(fields)
    inputs = {}
    for index, season in enumerate(prepared):
        for name in ("pairs", "rates", "advection", "beta", "evaporation"):
            inputs[f"season_{index}_{name}"] = getattr(season, name)
    inputs["native_ocean"] = surface.coarse_ocean
    np.savez_compressed(args.out / "prepared-forcings.npz", **inputs)
    summary = {
        "issue": 1107,
        "commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
        "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "save_sha256": hashlib.sha256(data).hexdigest(),
        "seed": int(world.seed), "elapsed_years": float(world.elapsed_years),
        "climate_density": float(world.climate_density),
        "interface_land_area_fraction": float(surface.geometry.target_area_fractions.reshape(fields.is_ocean.shape)[~fields.is_ocean].sum()),
        "native_land_area_fraction": float((~surface.coarse_ocean).mean()),
        "arms": {},
    }
    for arm in ARMS:
        summary["arms"][arm[0]] = run_arm(arm, fields, surface, prepared, masks, args.out)
        (args.out / "summary.json").write_text(json.dumps(summary, indent=2, allow_nan=False) + "\n")
    summary["wall_seconds"] = time.perf_counter() - started
    summary["peak_rss_gb"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1e9
    (args.out / "summary.json").write_text(json.dumps(summary, indent=2, allow_nan=False) + "\n")
    files = sorted(args.out.glob("*.json")) + sorted(args.out.glob("*.npz"))
    (args.out / "SHA256SUMS").write_text("".join(
        f"{hashlib.sha256(file.read_bytes()).hexdigest()}  {file.name}\n" for file in files
    ))


if __name__ == "__main__":
    main()
