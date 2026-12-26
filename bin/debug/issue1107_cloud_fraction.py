#!/usr/bin/env python3
"""Isolate subcell humidity-distribution averaging in the 1 km cloud diagnostic (#1107).

    backend/.venv/bin/python bin/debug/issue1107_cloud_fraction.py SAVE --out CAPTURE
    backend/.venv/bin/python bin/debug/issue1107_cloud_fraction.py --columns-only --out SCRATCH

See analysis/issue1107/cloud-fraction-plan.md. A uniform nonnegative vapor PDF
preserves grid mean vapor. Widths .05/.10/.15 are prespecified sensitivities, not
observationally calibrated cloud parameters. No production model is changed.
"""
from __future__ import annotations

from functools import partial
import hashlib
from pathlib import Path
import subprocess
import time

import numpy as np
from scipy.optimize import brentq

import issue1107_humidity_exchange as hard


class HumidityDistribution:
    def __init__(self, width):
        if not 0 <= width < .5:
            raise ValueError('diagnostic width must lie in [0,.5)')
        self.width = width
        self.max_newton_steps = 0

    def moments(self, vapor, saturation):
        """Expected positive/negative saturation excess and derivative/condensing fraction."""
        if self.width == 0:
            return np.maximum(vapor - saturation, 0), np.maximum(saturation - vapor, 0), (vapor > saturation).astype(float)
        w = np.minimum(self.width * saturation, vapor)
        lower, upper = vapor - w, vapor + w
        wet = lower >= saturation
        mixed = (upper > saturation) & ~wet
        excess = np.where(wet, vapor - saturation, 0.)
        deficit = np.where(upper <= saturation, saturation - vapor, 0.)
        fraction = wet.astype(float)
        excess[mixed] = (upper[mixed] - saturation[mixed])**2 / (4 * w[mixed])
        deficit[mixed] = (saturation[mixed] - lower[mixed])**2 / (4 * w[mixed])
        fraction[mixed] = (upper[mixed] - saturation[mixed]) / (2 * w[mixed])
        return excess, deficit, fraction

    def fluxes(self, vapor, cloud, k, ss, sc, beta):
        excess, deficit, _ = self.moments(vapor, sc)
        reaction = (excess - beta * cloud * deficit / sc) / hard.TAU_C
        return reaction, k * np.maximum(ss - vapor, 0), cloud / hard.TAU_F

    def residual(self, vapor, old_v, old_c, k, ss, sc, beta, dt):
        excess, deficit, fraction = self.moments(vapor, sc)
        fall = 1 + dt / hard.TAU_F
        denominator = fall + dt * beta * deficit / (sc * hard.TAU_C)
        numerator = old_c + dt * excess / hard.TAU_C
        cloud = numerator / denominator
        # Width is constant in every mixed cell for width<.5; capped-width
        # cells are wholly dry. Thus derivatives are fraction and fraction-1.
        cloud_derivative = (dt * fraction / hard.TAU_C - cloud * dt * beta * (fraction - 1) / (sc * hard.TAU_C)) / denominator
        residual = vapor + fall * cloud - old_v - old_c - dt * k * np.maximum(ss - vapor, 0)
        derivative = 1 + fall * cloud_derivative + dt * k * (vapor < ss)
        return residual, derivative, cloud

    def step(self, vapor, cloud, k, ss, sc, beta, dt):
        if self.width == 0:
            return hard.reaction_step(vapor, cloud, k, ss, sc, beta, dt)
        lo = np.zeros_like(vapor)
        hi = vapor + cloud + dt * k * ss
        trial = vapor.copy()
        tolerance = 1e-13 * max(1., float((vapor + cloud).max()))
        for iteration in range(1, 41):
            residual, derivative, new_c = self.residual(trial, vapor, cloud, k, ss, sc, beta, dt)
            if abs(residual).max() < tolerance:
                self.max_newton_steps = max(self.max_newton_steps, iteration)
                return trial, new_c
            lo = np.where(residual < 0, trial, lo)
            hi = np.where(residual > 0, trial, hi)
            candidate = trial - residual / derivative
            unsafe = (candidate < lo) | (candidate > hi) | ~np.isfinite(candidate)
            trial = np.where(unsafe, .5 * (lo + hi), candidate)
        raise RuntimeError('local humidity-PDF implicit root failed to converge')


def column_checks():
    sat = np.ones(9)
    vapor = np.array([0., .2, .85, .9, .95, 1., 1.05, 1.1, 1.3])
    cloud = np.linspace(0, .3, 9)
    beta = np.full(9, 45.); k = np.full(9, 2.5e-6); ss = np.full(9, 1.3)
    checks = {}
    for width in (0., .05, .10, .15):
        pdf = HumidityDistribution(width)
        excess, deficit, fraction = pdf.moments(vapor, sat)
        assert np.allclose(excess - deficit, vapor - sat, atol=1e-14)
        assert excess[0] == 0 and fraction[0] == 0 and min(excess.min(), deficit.min()) >= 0
        quadrature_error = 0.
        for i, value in enumerate(vapor):
            w = min(width, value)
            samples = value + w * np.linspace(-1, 1, 20001)
            assert samples.min() >= 0 and np.isclose(samples.mean(), value)
            numeric = np.trapezoid(np.maximum(samples - 1, 0), dx=2/20000)/2
            quadrature_error = max(quadrature_error, abs(float(numeric - excess[i])))
        assert quadrature_error < 1e-8
        new_v, new_c = pdf.step(vapor, cloud, k, ss, sat, beta, 2500.)
        _, e, p = pdf.fluxes(new_v, new_c, k, ss, sat, beta)
        water_error = float(abs(new_v + new_c - vapor - cloud - 2500 * (e-p)).max())
        assert water_error < 1e-12 and min(new_v.min(), new_c.min()) >= 0
        independent_error = 0.
        for i in range(len(vapor)):
            args = tuple(x[i:i+1] for x in (vapor, cloud, k, ss, sat, beta))
            upper = float(vapor[i] + cloud[i] + 2500 * k[i] * ss[i])
            root = brentq(lambda x: float(pdf.residual(np.array([x]), *args, 2500.)[0][0]), 0, upper, xtol=1e-14)
            independent_error = max(independent_error, abs(root - new_v[i]))
        assert independent_error < 1e-11
        if width == 0:
            original = hard.reaction_step(vapor, cloud, k, ss, sat, beta, 2500.)
            assert np.array_equal(new_v, original[0]) and np.array_equal(new_c, original[1])
        checks[str(width)] = {'moment_quadrature_max_error': quadrature_error,
                              'water_step_error': water_error,
                              'independent_bisection_max_error': independent_error,
                              'max_newton_steps': pdf.max_newton_steps}
    return checks


def add_spatial_diagnostics(arm, path, forcing, pdf):
    with np.load(path) as saved:
        ocean = forcing['native_ocean']; lat = abs(forcing['latitude'])
        rain = np.mean([saved[f'season_{k}_effective_precipitation_kg_m2_s'] for k in range(2)], axis=0) * hard.YEAR
        for k, season in enumerate(arm['seasons']):
            v = saved[f'season_{k}_vapor_kg_m2']; sc = saved[f'season_{k}_cloud_saturation']
            _, _, fraction = pdf.moments(v, sc)
            season['ocean_condensing_fraction_mean'] = float(fraction[ocean].mean())
    arm['spatial'] = {
        'ocean_area_below_1_mm_yr_pct': float(100*(rain[ocean]<1).mean()),
        'ocean_area_below_100_mm_yr_pct': float(100*(rain[ocean]<100).mean()),
        'ocean_area_above_6000_mm_yr_pct': float(100*(rain[ocean]>6000).mean()),
        'ocean_bands_mm_yr': {f'{lo}-{lo+15}': float(rain[ocean&(lat>=lo)&(lat<lo+15)].mean()) for lo in range(0,90,15)},
    }


def run_case(width, fields, surface, prepared, forcing, out):
    name = 'hard_control' if width == 0 else f'pdf_{width:g}'
    pdf = HumidityDistribution(width)
    integrator = partial(hard.integrate, step_fn=pdf.step, flux_fn=pdf.fluxes)
    result = hard.run_arm(1., fields, surface, prepared, forcing, out, integrator=integrator, arm_name=name)
    result.update(pdf_half_width_fraction=width, max_local_newton_steps=pdf.max_newton_steps)
    inputs = hard.native_forcings(surface, prepared, forcing)
    add_spatial_diagnostics(result, out / f'{name}.npz', inputs, pdf)
    return name, result


def main():
    parser, args, checks = hard.prepare_column_probe(__doc__, column_checks, prior_control=True)
    if args.columns_only:
        return
    if args.save is None or args.prior_control is None:
        parser.error('save and --prior-control required for Earth run')
    started = time.perf_counter(); data = args.save.read_bytes()
    world = hard.persistence.load_world_bytes(data)
    fields, surface, prepared, forcing = hard.capture(world)
    inputs = hard.native_forcings(surface, prepared, forcing)
    np.savez_compressed(args.out/'forcings.npz', **inputs)
    summary = {'column_checks': checks, 'arms': {},
               'commit': subprocess.check_output(['git','rev-parse','HEAD'],cwd=hard.ROOT,text=True).strip(),
               'save_sha256': hashlib.sha256(data).hexdigest(),
               'script_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
               'shared_integrator_sha256': hashlib.sha256(Path(hard.__file__).read_bytes()).hexdigest(),
               'prior_control_sha256': hashlib.sha256(args.prior_control.read_bytes()).hexdigest(),
               'seed': int(world.seed), 'elapsed_years': float(world.elapsed_years), 'climate_density': float(world.climate_density)}
    summary['arms']['production_baseline'] = hard.run_arm(None, fields, surface, prepared, forcing, args.out, arm_name='production_baseline')
    for width in (0., .05, .10, .15):
        name = 'hard_control' if width == 0 else f'pdf_{width:g}'
        try:
            name, summary['arms'][name] = run_case(width, fields, surface, prepared, forcing, args.out)
            if width == 0:
                with np.load(args.out/f'{name}.npz') as actual, np.load(args.prior_control) as prior:
                    error = float(abs(actual['rain']-prior['rain']).max())
                summary['arms'][name]['prior_control_max_rain_error_mm_yr'] = error
                if error >= .01:
                    raise RuntimeError('hard-control reproduction failed')
            print(name, summary['arms'][name]['rain_mm_yr'], summary['arms'][name]['spatial'], flush=True)
        except RuntimeError as exc:
            summary['arms'][name] = {'invalid': str(exc)}
            print(name, 'INVALID', str(exc), flush=True)
            if width == 0:
                hard.finish_capture(summary,args.out,started)
                raise
        hard.finish_capture(summary,args.out,started)


if __name__ == '__main__':
    main()
