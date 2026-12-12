#!/usr/bin/env python3
"""Explore humidity-aware vapor/cloud exchange with separate cloud temperature (#1107).

    backend/.venv/bin/python bin/debug/issue1107_humidity_exchange.py SAVE --out CAPTURE

Use --columns-only --out CAPTURE for equation-level limiting checks. The Earth
probe brackets effective cloud height at 0.5/1/2 km, without changing production
code. See analysis/issue1107/humidity-exchange-plan.md. This positive numpy IMEX
integrator is a diagnostic, not a production solver. Large captures stay outside Git.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import time

import numpy as np

from issue1107_observed_sst import (
    ROOT, YEAR, annual_interface, capture, climate_moisture, finish_capture,
    lfpm, native_forcings, persistence, regions, summarize_regions,
)
from app.hydroclimate.lfpm_reference import LFPMReferenceResult

TAU_C = 2200.0
TAU_F = 2500.0


def reaction_with_active_evap(vapor, cloud, k, surface_sat, cloud_sat, beta, dt):
    """Exact positive local backward-Euler step for a specified evaporation branch."""
    a = 1 + dt / TAU_F
    b = dt * beta / TAU_C
    g = 1 + dt * k
    h = vapor + cloud + dt * k * surface_sat
    condensing = vapor + dt * k * surface_sat >= g * cloud_sat
    new_v, new_c = np.empty_like(vapor), np.empty_like(cloud)
    m = condensing
    excess = (vapor[m] + dt * k[m] * surface_sat[m] - g[m] * cloud_sat[m]) / (g[m] + dt / TAU_C)
    new_v[m] = cloud_sat[m] + excess
    new_c[m] = (cloud[m] + dt * excess / TAU_C) / a
    m = ~condensing
    # Stable smaller root of the below-threshold quadratic; discriminant is
    # expanded as a sum of squares to avoid cancellation or a numerical clamp.
    q = g[m] * (a + b[m]) + h[m] * b[m] / cloud_sat[m]
    determinant = (g[m] * (a + b[m]) - h[m] * b[m] / cloud_sat[m])**2 + 4 * g[m] * b[m] / cloud_sat[m] * a * cloud[m]
    constant = (a + b[m]) * (vapor[m] + dt * k[m] * surface_sat[m]) + b[m] * cloud[m]
    new_v[m] = 2 * constant / (q + np.sqrt(determinant))
    new_c[m] = cloud[m] / (a + b[m] * (1 - new_v[m] / cloud_sat[m]))
    return new_v, new_c


def reaction_step(vapor, cloud, k, surface_sat, cloud_sat, beta, dt):
    new_v, new_c = reaction_with_active_evap(vapor, cloud, k, surface_sat, cloud_sat, beta, dt)
    inactive = new_v > surface_sat
    if inactive.any():
        new_v[inactive], new_c[inactive] = reaction_with_active_evap(
            vapor[inactive], cloud[inactive], np.zeros(inactive.sum()),
            surface_sat[inactive], cloud_sat[inactive], beta[inactive], dt,
        )
    return new_v, new_c


def fluxes(vapor, cloud, k, surface_sat, cloud_sat, beta):
    reaction = (np.maximum(vapor - cloud_sat, 0) - beta * cloud * np.maximum(1 - vapor / cloud_sat, 0)) / TAU_C
    evaporation = k * np.maximum(surface_sat - vapor, 0)
    return reaction, evaporation, cloud / TAU_F


def column_checks():
    surface = np.full(4, float(lfpm.saturation_column(20.0)))
    threshold = np.full(4, float(lfpm.saturation_column(13.5)))
    beta = np.full(4, 45.0)
    vapor = threshold * [.2, .2, 1.2, .5]
    cloud = np.array([0., .5, 0., .1])
    k = np.array([0., 0., 0., 2.5e-6])
    dt = 3600.
    new_v, new_c = reaction_step(vapor, cloud, k, surface, threshold, beta, dt)
    _, evaporation, rain = fluxes(new_v, new_c, k, surface, threshold, beta)
    error = float(abs(new_v + new_c - vapor - cloud - dt * (evaporation - rain)).max() / surface.max())
    assert error < 1e-12 and min(new_v.min(), new_c.min()) >= 0
    assert new_v[0] == vapor[0] and new_c[0] == 0
    assert new_v[1] > vapor[1] and new_c[1] < cloud[1]
    assert new_v[2] < vapor[2] and new_c[2] > 0
    expected = k[3] * (surface[3] - threshold[3]) / (1 + k[3] * TAU_C)
    v = np.array([0., 0.]); c = np.array([0., 0.])
    sat = surface[:2]; sc = np.array([threshold[3], surface[3]])
    coeff = np.full(2, k[3]); bet = beta[:2]
    for _ in range(4000):
        v, c = reaction_step(v, c, coeff, sat, sc, bet, dt)
    _, e, p = fluxes(v, c, coeff, sat, sc, bet)
    assert np.isclose(p[0], expected, rtol=1e-10) and np.isclose(e[0], expected, rtol=1e-10)
    assert max(e[1], p[1]) < 1e-15
    return {'local_water_residual_over_surface_stock': error, 'dry_no_cloud_unchanged': True,
            'dry_cloud_evaporates': True, 'excess_vapor_condenses': True,
            'cooler_cloud_ocean_rain_mm_yr': float(p[0] * YEAR),
            'cooler_cloud_exact_rain_mm_yr': float(expected * YEAR),
            'same_threshold_rain_mm_yr': float(p[1] * YEAR),
            'same_threshold_evaporation_mm_yr': float(e[1] * YEAR)}


class Transport:
    def __init__(self, pairs, rates, n):
        self.source = np.concatenate((pairs[:, 0], pairs[:, 1]))
        self.target = np.concatenate((pairs[:, 1], pairs[:, 0]))
        self.rates = np.concatenate((rates[:, 0], rates[:, 1]))
        self.out = np.bincount(self.source, weights=self.rates, minlength=n)
        self.dt = .85 / self.out.max()

    def incoming(self, values):
        return np.bincount(self.target, weights=self.rates * values[self.source], minlength=len(values))

    def advance(self, values):
        return (1 - self.dt * self.out) * values + self.dt * self.incoming(values)

    def net(self, values):
        return self.incoming(values) - self.out * values


def convergence(transport, vapor, cloud, k, ss, sc, beta, flux_fn=fluxes):
    r, e, p = flux_fn(vapor, cloud, k, ss, sc, beta)
    v_res = transport.net(vapor) - r + e
    c_res = transport.net(cloud) + r - p
    scale = max(float(e.mean()), float(p.mean()), 1e-30)
    return {'global_ledger': float(abs(e.sum() - p.sum()) / max(e.sum(), p.sum(), 1e-30)),
            'component_max_over_mean_source': float(max(abs(v_res).max(), abs(c_res).max()) / scale)}


def temperature_from_saturation(saturation):
    q = saturation / 2400
    es = q * 101325 / (.622 + .378 * q)
    x = np.log(es / 610.94)
    return 243.04 * x / (17.625 - x)


def integrate(season, forcing, height, out, label, *, step_fn=reaction_step, flux_fn=fluxes):
    ss = forcing['saturation_kg_m2']
    temperature = temperature_from_saturation(ss)
    sc = lfpm.saturation_column(temperature - 6.5 * height)
    k = forcing['evap_rate_s']
    beta = season.beta
    if np.any(forcing['recycling'] != 0):
        raise ValueError('requires the initial zero-recycling Earth state')
    transport = Transport(season.pairs, season.rates, len(beta))
    v = season.production.water.vapor_kg_m2.copy()
    c = season.production.water.cloud_kg_m2.copy()
    worst_step = 0.
    started = time.perf_counter()
    for step in range(1, 200001):
        adv_v, adv_c = transport.advance(v), transport.advance(c)
        v, c = step_fn(adv_v, adv_c, k, ss, sc, beta, transport.dt)
        if step % 250 == 0:
            if not np.isfinite(v + c).all() or min(v.min(), c.min()) < 0:
                raise RuntimeError('nonfinite or negative water')
            r, e, p = flux_fn(v, c, k, ss, sc, beta)
            error = float(abs(v + c - adv_v - adv_c - transport.dt * (e - p)).max() / max(float((adv_v + adv_c).max()), 1e-30))
            worst_step = max(worst_step, error)
            if worst_step >= 1e-12:
                raise RuntimeError(f'local reaction water ledger failed: {worst_step}')
            check = convergence(transport, v, c, k, ss, sc, beta, flux_fn)
            if step % 1000 == 0:
                print(label, step, check, flush=True)
                np.savez_compressed(out / f'{label}-checkpoint.npz', vapor=v, cloud=c, cloud_sat=sc)
            if check['global_ledger'] < 1e-8 and check['component_max_over_mean_source'] < 1e-7:
                result = LFPMReferenceResult(v, c, e, p, p, check['global_ledger'], step)
                return result, {**check, 'steps': step, 'dt_s': float(transport.dt),
                                'reaction_water_error': worst_step, 'wall_seconds': time.perf_counter() - started}, sc
    raise RuntimeError(f'{label} did not converge after {step} iterations: {check}')


def summarize_season(water, ss, sc, ocean, check):
    ratio = water.vapor_kg_m2 / ss
    return {**check, 'evaporation_global_mm_yr': float(water.evaporation_kg_m2_s.mean() * YEAR),
            'evaporation_ocean_mm_yr': float(water.evaporation_kg_m2_s[ocean].mean() * YEAR),
            'evaporation_land_mm_yr': float(water.evaporation_kg_m2_s[~ocean].mean() * YEAR),
            'vapor_kg_m2': float(water.vapor_kg_m2.mean()), 'cloud_kg_m2': float(water.cloud_kg_m2.mean()),
            'ocean_mean_surface_saturation_fraction': float(ratio[ocean].mean()),
            'ocean_fraction_above_surface_saturation': float((ratio[ocean] > 1).mean()),
            'ocean_surface_saturation_ratio_max': float(ratio[ocean].max()),
            'ocean_mean_cloud_saturation_fraction': float((water.vapor_kg_m2[ocean] / sc[ocean]).mean()),
            'turnover_days': float((water.vapor_kg_m2 + water.cloud_kg_m2).sum() / water.effective_precipitation_kg_m2_s.sum() / 86400)}


def run_arm(height, fields, surface, prepared, forcing, out, *, integrator=integrate, arm_name=None):
    name = arm_name or ('baseline' if height is None else f'cloud_{height:g}km')
    seasons, waters, arrays = [], [], {}
    for k, season in enumerate(prepared):
        f = forcing[id(season.production)]
        if height is None:
            w, check, sc = season.production.water, {'global_ledger': float(season.production.water.relative_ledger_residual)}, f['saturation_kg_m2']
        else:
            w, check, sc = integrator(season, f, height, out, f'{name}-season{k}')
        waters.append(w)
        seasons.append(summarize_season(w, f['saturation_kg_m2'], sc, surface.coarse_ocean, check))
        for key in ('vapor_kg_m2', 'cloud_kg_m2', 'evaporation_kg_m2_s', 'effective_precipitation_kg_m2_s'):
            arrays[f'season_{k}_{key}'] = getattr(w, key)
        arrays[f'season_{k}_cloud_saturation'] = sc
        np.savez_compressed(out / f'{name}-partial.npz', **arrays)
        (out / f'{name}-seasons.json').write_text(json.dumps(seasons, indent=2) + '\n')
    child = climate_moisture._terrain_beta(surface.terrain, climate_moisture.DEFAULT_MOISTURE_PARAMS)
    rain, transfer = annual_interface(waters, surface.geometry, child)
    area = surface.geometry.target_area_fractions.reshape(fields.is_ocean.shape)
    metrics = summarize_regions(rain, area, regions(fields))
    global_error = abs(metrics['global'] - np.mean([s['evaporation_global_mm_yr'] for s in seasons])) / metrics['global']
    if global_error >= 1e-8:
        raise RuntimeError('annual input/output ledger failed')
    if height is None and abs(rain - fields.precipitation_mm).max() >= .01:
        raise RuntimeError('baseline reproduction failed')
    arrays.update(rain=rain, ocean=fields.is_ocean)
    np.savez_compressed(out / f'{name}.npz', **arrays)
    return {'cloud_height_km': height, 'rain_mm_yr': metrics, 'seasons': seasons,
            'transfer': transfer, 'global_input_relative_error': float(global_error)}


def prepare_column_probe(description, checker, *, prior_control=False):
    """Parse shared probe options and persist equation-level checks before any solve."""
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument('save', type=Path, nargs='?')
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--columns-only', action='store_true')
    if prior_control:
        parser.add_argument('--prior-control', type=Path)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    checks = checker()
    (args.out / 'column-checks.json').write_text(json.dumps(checks, indent=2) + '\n')
    print('column checks', checks, flush=True)
    return parser, args, checks


def main():
    parser, args, checks = prepare_column_probe(__doc__, column_checks)
    if args.columns_only:
        return
    if args.save is None:
        parser.error('save required unless --columns-only')
    started = time.perf_counter()
    data = args.save.read_bytes()
    world = persistence.load_world_bytes(data)
    fields, surface, prepared, forcing = capture(world)
    if any(s.tau_c_s != TAU_C or s.tau_f_s != TAU_F for s in prepared):
        raise ValueError('captured production timescales differ from the preregistered probe')
    np.savez_compressed(args.out / 'forcings.npz', **native_forcings(surface, prepared, forcing))
    summary = {'column_checks': checks, 'arms': {}, 'save_sha256': hashlib.sha256(data).hexdigest(),
               'commit': subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip(),
               'model_base_commit': '504fac86fa4eca146dc4ecfdb4fbe990ac595bd1',
               'preregistration_url': 'https://github.com/adubey/mantle-bloom/issues/1107#issuecomment-7509855593',
               'script_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
               'seed': int(world.seed), 'elapsed_years': float(world.elapsed_years),
               'climate_density': float(world.climate_density)}
    for height in (None, .5, 1., 2.):
        name = 'baseline' if height is None else f'cloud_{height:g}km'
        try:
            summary['arms'][name] = run_arm(height, fields, surface, prepared, forcing, args.out)
            print(name, summary['arms'][name]['rain_mm_yr'], flush=True)
        except RuntimeError as exc:
            summary['arms'][name] = {'invalid': str(exc)}
            print(name, 'INVALID', str(exc), flush=True)
        finish_capture(summary, args.out, started)


if __name__ == '__main__':
    main()
