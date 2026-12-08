#!/usr/bin/env python3
"""Substitute observed SST only in interactive ocean evaporation (#1107).

    backend/.venv/bin/python bin/debug/issue1107_observed_sst.py SAVE \
        --observations seasons.npz --out CAPTURE

The observation NPZ has latitude, longitude and December/June sst_c arrays
(shape 2, latitude, longitude), with NaN over land. Use the companion
issue1107_prepare_sst.py in an isolated netCDF4 environment to build it.
See analysis/issue1107/observed-sst-plan.md for preregistered controls.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import resource
import subprocess
import time

import numpy as np
from scipy.spatial import cKDTree

from issue1107_fixed_evaporation import (
    ROOT, YEAR, annual_interface, capture_production, climate_moisture,
    lfpm, persistence, regions, summarize_regions,
)


def xyz(lat, lon):
    lat, lon = np.radians(lat), np.radians(lon)
    return np.column_stack((np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat)))


def project_observations(path, grid, ocean):
    with np.load(path) as data:
        lon, lat = np.meshgrid(data['longitude'], data['latitude'])
        points = xyz(lat.ravel(), lon.ravel())
        temperatures = data['sst_c']
    projected, diagnostics = [], []
    for temp in temperatures:
        valid = np.isfinite(temp.ravel())
        distance, index = cKDTree(points[valid]).query(grid.world_xyz[ocean])
        result = np.zeros(grid.npix)
        result[ocean] = temp.ravel()[valid][index]
        km = 2 * 6371 * np.arcsin(np.clip(distance / 2, 0, 1))
        # Diagnose coastal filling separately from nearest valid sampling.
        _, nearest = cKDTree(points).query(grid.world_xyz[ocean])
        diagnostics.append({'nearest_cell_missing_fraction': float((~valid[nearest]).mean()),
                            'distance_km_mean': float(km.mean()), 'distance_km_max': float(km.max()),
                            'distance_km_p99': float(np.quantile(km, .99))})
        projected.append(result)
    return projected, diagnostics


def capture(world):
    original = lfpm.solve_lfpm_rates
    forcing = {}

    def observe(*args, **kwargs):
        answer = original(*args, **kwargs)
        forcing[id(answer)] = {key: np.asarray(kwargs[key]).copy()
                               for key in ('recycling', 'evap_rate_s', 'saturation_kg_m2')}
        return answer

    lfpm.solve_lfpm_rates = observe
    try:
        fields, surface, prepared = capture_production(world)
    finally:
        lfpm.solve_lfpm_rates = original
    return fields, surface, prepared, forcing


def band_metrics(water, saturation, temp, lat, ocean):
    rows = []
    for low in range(0, 90, 15):
        mask = ocean & (abs(lat) >= low) & (abs(lat) < low + 15)
        rows.append({
            'band': f'{low}-{low+15}', 'ocean_cell_count': int(mask.sum()),
            'sst_c': float(temp[mask].mean()),
            'evaporation_mm_yr': float(water.evaporation_kg_m2_s[mask].mean() * YEAR),
            'rain_mm_yr': float(water.effective_precipitation_kg_m2_s[mask].mean() * YEAR),
            'saturation_deficit_kg_m2': float(np.maximum(saturation - water.vapor_kg_m2, 0)[mask].mean()),
            'column_saturation_fraction': float((water.vapor_kg_m2[mask] / saturation[mask]).mean()),
        })
    return rows


def solve_arm(name, observed, fields, surface, prepared, forcings, out, *, marine_beta_factor=1.0):
    ocean = surface.coarse_ocean
    solutions, seasons, arrays = [], [], {}
    for k, (season, obs) in enumerate(zip(prepared, observed, strict=True)):
        forcing = forcings[id(season.production)]
        saturation = forcing['saturation_kg_m2'].copy()
        if name == 'observed_sst':
            saturation[ocean] = lfpm.saturation_column(obs[ocean])
        beta = season.beta * np.where(ocean, marine_beta_factor, 1.0)
        answer = lfpm.solve_lfpm_rates(
            len(ocean), season.pairs, season.rates, beta, season.tau_c_s, season.tau_f_s,
            recycling=forcing['recycling'], evap_rate_s=forcing['evap_rate_s'],
            saturation_kg_m2=saturation, coarse_start=False,
        )
        w = answer.water
        limit = 1e-8 if answer.solver_tier == 'S3' else 1e-10
        if w.relative_ledger_residual > limit or min(w.vapor_kg_m2.min(), w.cloud_kg_m2.min()) < 0:
            raise RuntimeError('invalid atmospheric budget or negative column')
        if not np.isfinite(w.vapor_kg_m2 + w.cloud_kg_m2).all():
            raise RuntimeError('nonfinite column')
        # Invert the same saturation relation to report the captured baseline temperature.
        q = saturation / 2400
        es = q * 101325 / (0.622 + .378 * q)
        log_es = np.log(es / 610.94)
        temp = 243.04 * log_es / (17.625 - log_es)
        seasons.append({
            'solver_tier': answer.solver_tier, 'ledger': float(w.relative_ledger_residual),
            'evaporation_global_mm_yr': float(w.evaporation_kg_m2_s.mean() * YEAR),
            'evaporation_ocean_mm_yr': float(w.evaporation_kg_m2_s[ocean].mean() * YEAR),
            'evaporation_land_mm_yr': float(w.evaporation_kg_m2_s[~ocean].mean() * YEAR),
            'vapor_kg_m2': float(w.vapor_kg_m2.mean()), 'cloud_kg_m2': float(w.cloud_kg_m2.mean()),
            'ocean_vapor_kg_m2': float(w.vapor_kg_m2[ocean].mean()),
            'ocean_saturation_deficit_kg_m2': float(np.maximum(saturation - w.vapor_kg_m2, 0)[ocean].mean()),
            'ocean_column_saturation_fraction': float((w.vapor_kg_m2[ocean] / saturation[ocean]).mean()),
            'turnover_days': float((w.vapor_kg_m2 + w.cloud_kg_m2).sum() / w.effective_precipitation_kg_m2_s.sum() / 86400),
            'ocean_bands': band_metrics(w, saturation, temp, np.degrees(surface.geometry.coarse.lat_rad), ocean),
        })
        for field in ('vapor_kg_m2', 'cloud_kg_m2', 'evaporation_kg_m2_s', 'effective_precipitation_kg_m2_s'):
            arrays[f'season_{k}_{field}'] = getattr(w, field)
        arrays[f'season_{k}_saturation'] = saturation
        arrays[f'season_{k}_beta'] = beta
        solutions.append(w)
    child_beta = climate_moisture._terrain_beta(surface.terrain, climate_moisture.DEFAULT_MOISTURE_PARAMS)
    rain, transfer = annual_interface(solutions, surface.geometry, child_beta)
    area = surface.geometry.target_area_fractions.reshape(fields.is_ocean.shape)
    metrics = summarize_regions(rain, area, regions(fields))
    error = abs(metrics['global'] - np.mean([s['evaporation_global_mm_yr'] for s in seasons])) / metrics['global']
    if error > 1e-8:
        raise RuntimeError('global evaporation/rain mismatch')
    reproduction = float(abs(rain - fields.precipitation_mm).max()) if name == 'baseline' else None
    if reproduction is not None and reproduction > .01:
        raise RuntimeError('baseline failed reproduction')
    arrays.update(rain=rain, ocean=fields.is_ocean)
    np.savez_compressed(out / f'{name}.npz', **arrays)
    return {'rain_mm_yr': metrics, 'seasons': seasons, 'transfers': transfer,
            'global_input_relative_error': float(error), 'baseline_max_error_mm_yr': reproduction}


def native_forcings(surface, prepared, forcing):
    """Collect the unchanged native inputs shared by controlled Earth probes."""
    inputs = {'native_ocean': surface.coarse_ocean,
              'latitude': np.degrees(surface.geometry.coarse.lat_rad),
              'longitude': np.degrees(surface.geometry.coarse.lon_rad)}
    for k, season in enumerate(prepared):
        for key, value in forcing[id(season.production)].items():
            inputs[f'season_{k}_{key}'] = value
        for key in ('pairs', 'rates', 'beta'):
            inputs[f'season_{k}_{key}'] = getattr(season, key)
    return inputs


def finish_capture(summary, out, started):
    """Write shared provenance and checksums after a serial climate probe."""
    summary['wall_seconds'] = time.perf_counter() - started
    summary['peak_rss_gb'] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1e9
    (out / 'summary.json').write_text(json.dumps(summary, indent=2) + '\n')
    (out / 'SHA256SUMS').write_text(''.join(
        f'{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n'
        for p in sorted(out.iterdir()) if p.is_file() and p.name != 'SHA256SUMS'))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('save', type=Path)
    parser.add_argument('--observations', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    data = args.save.read_bytes()
    world = persistence.load_world_bytes(data)
    fields, surface, prepared, forcing = capture(world)
    observed, diagnostics = project_observations(args.observations, surface.geometry.coarse, surface.coarse_ocean)
    inputs = native_forcings(surface, prepared, forcing)
    for k, season in enumerate(prepared):
        inputs[f'season_{k}_observed_sst_c'] = observed[k]
    np.savez_compressed(args.out / 'forcings.npz', **inputs)
    summary = {
        'commit': subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip(),
        'save_sha256': hashlib.sha256(data).hexdigest(),
        'script_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        'observations_sha256': hashlib.sha256(args.observations.read_bytes()).hexdigest(),
        'seed': int(world.seed), 'elapsed_years': float(world.elapsed_years),
        'climate_density': float(world.climate_density), 'observation_projection': diagnostics,
        'arms': {},
    }
    for name in ('baseline', 'observed_sst'):
        summary['arms'][name] = solve_arm(name, observed, fields, surface, prepared, forcing, args.out)
        print(name, summary['arms'][name]['rain_mm_yr'], flush=True)
    finish_capture(summary, args.out, started)


if __name__ == '__main__':
    main()
