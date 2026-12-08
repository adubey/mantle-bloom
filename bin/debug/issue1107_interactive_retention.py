#!/usr/bin/env python3
"""Measure slower marine rainout with interactive evaporation (#1107).

    backend/.venv/bin/python bin/debug/issue1107_interactive_retention.py SAVE --out CAPTURE

By default doubles final marine beta, holding other production forcing fixed.
Pass --factors 4 8 for stronger exploratory arms. No observed SST is used.
See analysis/issue1107/interactive-retention-plan.md and strong-retention-plan.md.
Raw NPZ files belong in the private capture directory, outside Git.
"""
import argparse
import hashlib
from pathlib import Path
import subprocess
import time

import numpy as np

from issue1107_observed_sst import ROOT, capture, finish_capture, persistence, solve_arm


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('save', type=Path)
    parser.add_argument('--out', required=True, type=Path)
    parser.add_argument('--factors', type=float, nargs='+', default=[2.0])
    parser.add_argument('--preregistration-url', default='https://github.com/adubey/mantle-bloom/issues/1107#issuecomment-7508163256')
    args = parser.parse_args()
    if any(not np.isfinite(f) or f <= 1 for f in args.factors) or len(set(args.factors)) != len(args.factors):
        parser.error('retention factors must be finite, unique and greater than one')
    args.out.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    data = args.save.read_bytes()
    world = persistence.load_world_bytes(data)
    fields, surface, prepared, forcing = capture(world)
    inputs = {'native_ocean': surface.coarse_ocean,
              'latitude': np.degrees(surface.geometry.coarse.lat_rad),
              'longitude': np.degrees(surface.geometry.coarse.lon_rad)}
    for k, season in enumerate(prepared):
        for key, value in forcing[id(season.production)].items():
            inputs[f'season_{k}_{key}'] = value
        for key in ('pairs', 'rates', 'beta'):
            inputs[f'season_{k}_{key}'] = getattr(season, key)
    np.savez_compressed(args.out / 'forcings.npz', **inputs)
    summary = {
        'commit': subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip(),
        'model_base_commit': '504fac86fa4eca146dc4ecfdb4fbe990ac595bd1',
        'save_sha256': hashlib.sha256(data).hexdigest(),
        'script_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        'shared_solver_script_sha256': hashlib.sha256((ROOT / 'bin/debug/issue1107_observed_sst.py').read_bytes()).hexdigest(),
        'seed': int(world.seed), 'elapsed_years': float(world.elapsed_years),
        'climate_density': float(world.climate_density), 'arms': {},
        'preregistration_url': args.preregistration_url, 'requested_factors': args.factors,
    }
    # solve_arm uses observation arrays only in the named observed_sst treatment.
    unused = [None] * len(prepared)
    arms = [('baseline', 1.0)] + [
        ('marine_retention' if f == 2 else f'marine_retention_{f:g}x', f) for f in args.factors
    ]
    for name, factor in arms:
        try:
            summary['arms'][name] = solve_arm(
                name, unused, fields, surface, prepared, forcing, args.out, marine_beta_factor=factor,
            )
        except RuntimeError as exc:
            summary['arms'][name] = {'invalid': str(exc), 'marine_beta_factor': factor}
            finish_capture(summary, args.out, started)
            if name == 'baseline':
                raise
            print(name, summary['arms'][name], flush=True)
            continue
        summary['arms'][name]['marine_beta_factor'] = factor
        print(name, summary['arms'][name]['rain_mm_yr'], flush=True)
        finish_capture(summary, args.out, started)
    finish_capture(summary, args.out, started)


if __name__ == '__main__':
    main()
