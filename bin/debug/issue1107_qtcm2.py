#!/usr/bin/env python3
"""Run the QTCM2-inspired boundary layer/free troposphere Earth experiment.

    backend/.venv/bin/python bin/debug/issue1107_qtcm2.py SAVE \
        --winds CAPTURE/era5-winds.npz --out CAPTURE

Prepare winds with issue1107_prepare_layer_winds.py --full-column.
See analysis/issue1107/qtcm2-inspired-plan.md.
"""
from __future__ import annotations

import hashlib
from pathlib import Path
import subprocess

import numpy as np

from issue1107_exchange_audit import GRAVITY, rms, scalar_on_grid
from issue1107_two_layer import (
    ROOT, YEAR, at_pressure, capture, finish_capture, layer_probe_arguments, measure_arm, persistence,
    project_wind, remove_column_divergence, solve_layer_graph,
)

BOUNDARY_DEPTH_PA = 10000.
TROPOPAUSE_PA = 15000.
FT_VAPOR_EDGE_RATIO = .5634 / .1789
SHALLOW_TIME_S = 100000.
ARMS = (
    "production_baseline", "qtcm_no_exchange", "qtcm_resolved", "qtcm_shallow",
    "qtcm_fixed_resolved", "qtcm_fixed_shallow",
)


def pressure_integral(field, levels, surface, top, bottom):
    """Integrate piecewise linear winds over above-ground pressure intervals."""
    p = top
    value = at_pressure(field, levels, surface, surface - p)
    out = np.zeros_like(surface)
    for edge in (*levels, np.inf):
        next_p = np.maximum(top, np.minimum(bottom, edge))
        next_value = at_pressure(field, levels, surface, surface - next_p)
        out += (next_p - p) * (value + next_value) / 2
        p, value = next_p, next_value
    return out / GRAVITY


def integrated_rates(surface, season, winds):
    geom = surface.geometry
    grid, ctx = geom.coarse, geom.transport
    i = 0 if season.declination_rad < 0 else 1
    if not np.array_equal(winds["months"], [12, 6]):
        raise ValueError("winds must be December and June")
    levels = winds["level"] * 100.
    if TROPOPAUSE_PA not in levels:
        raise ValueError("ERA5 input must include the tropopause pressure level")
    ps = winds["surface_pressure"][i]
    interface = ps - BOUNDARY_DEPTH_PA
    if np.any(interface <= TROPOPAUSE_PA):
        raise ValueError("ERA5 column has no free troposphere")
    uv = [winds[f"{key}_component_of_wind"][i] for key in ("u", "v")]
    layer_masses, raw = [], []
    for top, bottom in ((interface, ps), (np.full_like(ps, TROPOPAUSE_PA), interface)):
        integrals = [pressure_integral(field, levels, ps, top, bottom) for field in uv]
        layer_masses.append(scalar_on_grid((bottom - top) / GRAVITY, winds, grid))
        projected = project_wind(winds["longitude"], winds["latitude"], *integrals, grid)
        raw.append(ctx.wind.apply(*projected))
    a, b = ctx.pairs.T
    mass = np.stack(layer_masses)
    face_mass = .5 * (mass[:, a] + mass[:, b])
    idx = ctx.adv_indices
    share = face_mass[0, idx] / face_mass[:, idx].sum(axis=0)
    signed, upward, diagnostics = remove_column_divergence(ctx.pairs[idx], np.stack(raw), grid.npix,
                                                            lower_share=share, mass_scale=1.)
    diffusion = season.rates[:, 0] - season.advection[:, 0]
    if diffusion.min() < 0 or not np.array_equal(ctx.pairs, season.pairs):
        raise RuntimeError("transport graph differs from production")
    conductance = np.stack((face_mass * diffusion, face_mass * diffusion), axis=-1)
    conductance[:, idx, 0] += np.maximum(signed, 0)
    conductance[:, idx, 1] += np.maximum(-signed, 0)
    rates = conductance / np.stack((mass[:, a], mass[:, b]), axis=-1)
    diagnostics["free_troposphere_mean_air_mass_kg_m2"] = float(mass[1].mean())
    diagnostics["open_ocean_rms_kg_m2_s"] = rms(upward[surface.coarse_ocean & (abs(grid.lat_rad) < np.radians(60))])
    return rates, (upward, mass), diagnostics


def vertical_rates(upward, mass, *, shallow):
    air_up = np.maximum(upward, 0)
    air_down = np.maximum(-upward, 0)
    mixing = mass[0] / SHALLOW_TIME_S if shallow else 0.
    return np.column_stack(((air_up + mixing) / mass[0],
                            FT_VAPOR_EDGE_RATIO * (air_down + mixing) / mass[1],
                            air_up / mass[0], air_down / mass[1]))


def solve_arm(name, season, forcing, horizontal, air):
    upward, mass = air
    shallow = name.endswith("_shallow")
    rates = vertical_rates(upward, mass, shallow=shallow)
    if name == "qtcm_no_exchange":
        rates.fill(0.)
    water, arrays, metrics = solve_layer_graph(
        season, forcing, horizontal, rates, fixed="_fixed_" in name, lower_fraction=mass[0] / 2400.,
    )
    vapor, cloud = arrays["vapor"], arrays["cloud"]
    crossing = rates * np.column_stack((vapor.T, cloud.T))
    metrics["gross_upward_water_mm_yr_global"] = float(crossing[:, ::2].sum(axis=1).mean() * YEAR)
    metrics["gross_downward_water_mm_yr_global"] = float(crossing[:, 1::2].sum(axis=1).mean() * YEAR)
    return water, arrays, metrics


def main():
    args, started, data = layer_probe_arguments(__doc__.splitlines()[0])
    fields, surface, prepared, forcing = capture(persistence.load_world_bytes(data))
    with np.load(args.winds) as winds:
        transport = [integrated_rates(surface, season, winds) for season in prepared]
    np.savez_compressed(args.out / "qtcm-layer-rates.npz", **{
        f"season_{i}_{key}": value for i, (rates, (up, mass), _) in enumerate(transport)
        for key, value in (("horizontal", rates), ("upward_kg_m2_s", up), ("air_mass_kg_m2", mass))
    })
    summary = {
        "commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
        "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "save_sha256": hashlib.sha256(data).hexdigest(),
        "wind_sha256": hashlib.sha256(args.winds.read_bytes()).hexdigest(),
        "air": [m for _, _, m in transport], "arms": {},
    }
    for name in ARMS:
        summary["arms"][name] = measure_arm(name, fields, surface, prepared, forcing, transport,
                                            args.out, case_solver=solve_arm)
        print(name, summary["arms"][name]["rain_mm_yr"], flush=True)
        finish_capture(summary, args.out, started)


if __name__ == "__main__":
    main()
