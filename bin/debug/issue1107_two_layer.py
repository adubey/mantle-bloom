#!/usr/bin/env python3
"""Probe the effect of air mass continuity on two-layer Earth rainfall (#1107).

    backend/.venv/bin/python bin/debug/issue1107_two_layer.py SAVE \
        --winds CAPTURE/era5-winds.npz --out CAPTURE

Prepare wind inputs with issue1107_prepare_layer_winds.py. See the experiment
plan in analysis/issue1107/two-layer-plan.md for the controls and assumptions.
"""
from __future__ import annotations

import argparse
from dataclasses import replace
import hashlib
from pathlib import Path
import subprocess
import time

import numpy as np
from scipy.interpolate import RegularGridInterpolator
from scipy.sparse import coo_matrix, diags
from scipy.sparse.linalg import cg

from issue1107_observed_sst import (
    ROOT, YEAR, annual_interface, capture, climate_moisture, finish_capture,
    lfpm, persistence, regions, summarize_regions,
)
from issue1107_fixed_evaporation import coastal_flux
from app.hydroclimate.lfpm_transport import outward


# A 2 km bulk layer at 1.2 kg/m³ carries 2,400 kg/m² of air in production.
LAYER_PRESSURE_PA = 1200 * 9.80665
ARMS = ("production_baseline", "interactive_no_exchange", "interactive_exchange",
        "fixed_no_exchange", "fixed_exchange")


def at_pressure(field, levels, surface, depth_pa, *, return_clipped=False):
    """Interpolate above-ground levels and optionally flag targets outside sampled levels."""
    if not (np.diff(levels) > 0).all():
        raise ValueError("pressure levels must ascend")
    deepest = np.searchsorted(levels, surface, side="right") - 1
    if deepest.min() < 0:
        raise ValueError("no above-ground ERA5 winds")
    target = surface - depth_pa
    clipped = (target < levels[0]) | (target > levels[deepest])
    upper = np.clip(np.searchsorted(levels, target, side="right") - 1, 0, deepest)
    lower = np.minimum(upper + 1, deepest)
    weight = np.clip((target - levels[upper]) / np.maximum(levels[lower] - levels[upper], 1), 0, 1)
    top, bottom = (np.take_along_axis(field, ix[None], axis=0)[0] for ix in (upper, lower))
    result = (1 - weight) * top + weight * bottom
    return (result, clipped) if return_clipped else result


def project_wind(lon, lat, east, north, grid):
    def frame(longitude, latitude):
        s, c = np.sin(longitude), np.cos(longitude)
        sl, cl = np.sin(latitude), np.cos(latitude)
        return np.stack((-s, c, np.zeros_like(s)), axis=-1), np.stack((-c * sl, -s * sl, cl), axis=-1)

    llon, llat = np.meshgrid(np.radians(lon), np.radians(lat), indexing="ij")
    east_unit, north_unit = frame(llon, llat)
    vector = east[..., None] * east_unit + north[..., None] * north_unit
    order = np.argsort(lat)
    lon_closed = np.r_[lon, lon[0] + 360.]
    vector_closed = np.concatenate((vector, vector[:1]), axis=0)[:, order]
    target_lon = (np.degrees(grid.lon_rad) - lon[0]) % 360 + lon[0]
    target = np.column_stack((target_lon, np.degrees(grid.lat_rad)))
    vector_at_cell = RegularGridInterpolator((lon_closed, lat[order]), vector_closed)(target)
    e, n = frame(grid.lon_rad, grid.lat_rad)
    return np.einsum("ij,ij->i", vector_at_cell, e), np.einsum("ij,ij->i", vector_at_cell, n)


def remove_column_divergence(face_pairs, layer_rates, n, *, lower_share=0.5, mass_scale=1200.0):
    """Project summed face rates onto zero divergence, sharing the correction by layer."""
    i, j = face_pairs.T
    edges = np.arange(len(i))
    incidence = coo_matrix(
        (np.r_[np.ones(len(i)), -np.ones(len(i))], (np.r_[i, j], np.tile(edges, 2))),
        shape=(n, len(i)),
    ).tocsr()
    summed = layer_rates.sum(axis=0)
    divergence = incidence @ summed
    # Fix one potential to zero to remove the graph Laplacian's constant null mode.
    reduced = incidence[:-1]
    laplacian = (reduced @ reduced.T).tocsr()
    potential, info = cg(laplacian, divergence[:-1], M=diags(1 / laplacian.diagonal()),
                         rtol=1e-11, atol=0, maxiter=6000)
    if info:
        raise RuntimeError(f"air mass balance projection failed: {info}")
    correction = reduced.T @ potential
    adjusted = layer_rates - np.stack((lower_share * correction, (1 - lower_share) * correction))
    up = -(incidence @ adjusted[0])
    residual = float(abs(incidence @ adjusted[1] - up).max())
    relative = residual / max(float(abs(divergence).max()), 1e-30)
    if relative >= 1e-8:
        raise RuntimeError(f"air mass balance residual {relative:g}")
    diagnostics = {
        "relative_air_balance_residual": relative,
        "column_face_correction_rms_fraction": float(np.linalg.norm(correction) / np.linalg.norm(summed)),
        "upward_air_flux_kg_m2_s_rms": float(mass_scale * np.sqrt(np.mean(up**2))),
        "upward_area_fraction": float((up > 0).mean()),
    }
    return adjusted, up, diagnostics


def layer_rates(surface, seasons, winds):
    grid, horizontal = surface.geometry.coarse, surface.geometry.transport
    level_pa = 100. * winds["level"].astype(float)
    month_index = {int(month): i for i, month in enumerate(winds["months"])}
    for season in seasons:
        index = month_index[12 if season.declination_rad < 0 else 6]
        pressure = winds["surface_pressure"][index]
        wind_fields = [winds[f"{key}_component_of_wind"][index] for key in ("u", "v")]
        raw_faces, clipped_by_layer = [], []
        for depth in (0.5 * LAYER_PRESSURE_PA, 1.5 * LAYER_PRESSURE_PA):
            samples = [at_pressure(wind, level_pa, pressure, depth, return_clipped=True)
                       for wind in wind_fields]
            uv = [sample[0] for sample in samples]
            if not np.array_equal(samples[0][1], samples[1][1]):
                raise ValueError("wind components used different pressure interpolation bounds")
            clipped_by_layer.append(samples[0][1])
            east, north = project_wind(winds["longitude"], winds["latitude"], *uv, grid)
            raw_faces.append(horizontal.wind.apply(east, north))
        if not np.array_equal(horizontal.pairs, season.pairs):
            raise ValueError("wind projection does not share the captured transport edges")
        adj, up, diag = remove_column_divergence(horizontal.pairs[horizontal.adv_indices],
                                                  np.stack(raw_faces), grid.npix)
        diag["pressure_level_clipped_fraction_by_layer"] = [float(mask.mean()) for mask in clipped_by_layer]
        diag["pressure_level_clipped_cells_by_layer"] = [int(mask.sum()) for mask in clipped_by_layer]
        diag["pressure_level_clipped_fraction_any_layer"] = float(np.logical_or.reduce(clipped_by_layer).mean())
        diffusion = season.rates - season.advection
        if diffusion.min() < 0 or not np.allclose(diffusion[:, 0], diffusion[:, 1], rtol=0, atol=1e-18):
            raise ValueError("captured diffusion must be symmetric and nonnegative")
        result = np.broadcast_to(diffusion, (2, *diffusion.shape)).copy()
        result[:, horizontal.adv_indices, 0] += np.maximum(adj, 0)
        result[:, horizontal.adv_indices, 1] += np.maximum(-adj, 0)
        yield result, up, diag


def solve_season(season, forcing, horizontal, up, *, exchange, fixed):
    vertical = np.column_stack((np.maximum(up, 0), np.maximum(-up, 0)))
    return solve_layer_graph(season, forcing, horizontal,
                             vertical if exchange else np.zeros_like(vertical), fixed=fixed, lower_fraction=.5)


def solve_layer_graph(season, forcing, horizontal, vertical, *, fixed, lower_fraction):
    """Use shared horizontal water rates and optional distinct vertical vapor/cloud rates."""
    n = len(vertical)
    # The Rust graph API accepts HEALPix-sized arrays. Leave the other two
    # slots per column isolated, with no source or transport.
    cells = np.arange(n)
    pairs = np.concatenate((season.pairs, season.pairs + n, np.column_stack((cells, cells + n))))
    horizontal_rates = np.concatenate(horizontal)
    if vertical.shape[1] == 4:
        horizontal_rates = np.tile(horizontal_rates, (1, 2))
    rates = np.concatenate((horizontal_rates, vertical))
    pad = (0, 3 * n)
    beta = np.concatenate((season.beta, season.beta, np.ones(2 * n)))
    answer = lfpm.solve_lfpm_rates(
        4 * n, pairs, rates, beta, season.tau_c_s, season.tau_f_s, coarse_start=False,
        evaporation_kg_m2_s=np.pad(season.evaporation, pad) if fixed else 0.,
        evap_rate_s=0. if fixed else np.pad(forcing["evap_rate_s"] / lower_fraction, pad),
        saturation_kg_m2=0. if fixed else np.pad(lower_fraction * forcing["saturation_kg_m2"], pad),
    )
    water = answer.water
    v, c, e, p = (getattr(water, name) for name in (
        "vapor_kg_m2", "cloud_kg_m2", "evaporation_kg_m2_s", "effective_precipitation_kg_m2_s"))
    if any(not np.isfinite(x).all() or x.min() < 0 or x[2*n:].any() for x in (v, c, e, p)):
        raise RuntimeError("nonfinite, negative or nonzero inactive water")
    if abs(e.sum() - p.sum()) / e.sum() >= 1e-8 or water.relative_ledger_residual >= 1e-8:
        raise RuntimeError("water ledger failed")
    # Independent local water check, including the air-driven flux at the shared interface.
    a, b = pairs.T
    cloud_rates = rates[:, -2:]
    signed_edge = rates[:, 0] * v[a] - rates[:, 1] * v[b] + cloud_rates[:, 0] * c[a] - cloud_rates[:, 1] * c[b]
    water_error = float(abs(e - p - outward(4 * n, pairs, signed_edge)).max() / e[:n].mean())
    if water_error >= 1e-6:
        raise RuntimeError(f"local water ledger failed: {water_error}")
    arrays = {name: x[:2*n].reshape(2, n) for name, x in zip(("vapor", "cloud", "evap", "rain"), (v, c, e, p), strict=True)}
    total = replace(water, vapor_kg_m2=v[:n] + v[n:2*n], cloud_kg_m2=c[:n] + c[n:2*n],
                    evaporation_kg_m2_s=e[:n], precipitation_kg_m2_s=p[:n] + p[n:2*n],
                    effective_precipitation_kg_m2_s=p[:n] + p[n:2*n])
    metrics = {"ledger": float(water.relative_ledger_residual), "local_water_residual": water_error,
               "upper_rain_share": float(p[n:2*n].sum() / p.sum()),
               "tier": answer.solver_tier}
    return total, arrays, metrics


def solve_original_arm(name, season, forcing, horizontal, up):
    return solve_season(season, forcing, horizontal, up,
                        exchange=name in ("interactive_exchange", "fixed_exchange"),
                        fixed=name.startswith("fixed"))


def measure_arm(name, fields, surface, seasons, forcing, winds, out, *, case_solver=solve_original_arm):
    ocean = surface.coarse_ocean
    results, metrics, saved = [], [], {}
    for i, (season, (horizontal, up, _)) in enumerate(zip(seasons, winds, strict=True)):
        if name == ARMS[0]:
            water = season.production.water
            arrays = {"rain": water.effective_precipitation_kg_m2_s[None, :]}
            m = {"ledger": float(water.relative_ledger_residual)}
        else:
            water, arrays, m = case_solver(name, season, forcing[id(season.production)], horizontal, up)
            m["cross_coast_net_water_mm_yr_global"] = float(sum(
                coastal_flux(season.pairs, rates, v + c, ocean)[2]
                for rates, v, c in zip(horizontal, arrays["vapor"], arrays["cloud"], strict=True)
            ) * YEAR)
        results.append(water)
        metrics.append(m)
        saved.update({f"season_{i}_{key}": value for key, value in arrays.items()})
    child = climate_moisture._terrain_beta(surface.terrain, climate_moisture.DEFAULT_MOISTURE_PARAMS)
    rain, remap = annual_interface(results, surface.geometry, child)
    if name == ARMS[0] and np.max(abs(rain - fields.precipitation_mm)) >= .01:
        raise RuntimeError("production baseline reproduction failed")
    native_rain = np.mean([w.effective_precipitation_kg_m2_s for w in results], axis=0) * YEAR
    np.savez_compressed(out / f"{name}.npz", rain=rain, ocean=fields.is_ocean, **saved)
    area = surface.geometry.target_area_fractions.reshape(rain.shape)
    return {
        "rain_mm_yr": summarize_regions(rain, area, regions(fields)), "remap": remap, "seasons": metrics,
        "evap_mm_yr": float(np.mean([w.evaporation_kg_m2_s.mean() for w in results]) * YEAR),
        "native_ocean_below_1_mm_yr_pct": float(100 * (native_rain[ocean] < 1).mean()),
    }


def layer_probe_arguments(description):
    """Prepare shared run arguments and read the snapshot for a layer probe."""
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("save", type=Path)
    parser.add_argument("--winds", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    return args, time.perf_counter(), args.save.read_bytes()


def main():
    args, started, data = layer_probe_arguments(__doc__.splitlines()[0])
    world = persistence.load_world_bytes(data)
    fields, surface, prepared, forcing = capture(world)
    with np.load(args.winds) as winds:
        transport = list(layer_rates(surface, prepared, winds))
    np.savez_compressed(args.out / "layer-rates.npz", **{
        f"season_{i}_{key}": value for i, (rates, up, _) in enumerate(transport)
        for key, value in (("horizontal", rates), ("upward", up))
    })
    summary = {
        "commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
        "source_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "save_sha256": hashlib.sha256(data).hexdigest(),
        "winds_sha256": hashlib.sha256(args.winds.read_bytes()).hexdigest(),
        "air": [m for _, _, m in transport],
        "arms": {},
    }
    for name in ARMS:
        summary["arms"][name] = measure_arm(name, fields, surface, prepared, forcing, transport, args.out)
        print(name, summary["arms"][name]["rain_mm_yr"], flush=True)
        finish_capture(summary, args.out, started)


if __name__ == "__main__":
    main()
