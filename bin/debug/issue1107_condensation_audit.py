#!/usr/bin/env python3
"""Audit LFPM vapor/cloud reactions from saved #1107 captures; no new climate solve.

    backend/.venv/bin/python bin/debug/issue1107_condensation_audit.py \
        --captures CAPTURE_ROOT --out analysis/issue1107/condensation-audit.json

Requires interactive-retention and strong-retention capture directories. Reports
component budget residuals and saturation/condensation associations, not observed
surface RH. Equation-level isolated-box values illustrate the existing law only.
"""
import argparse
import hashlib
import json
from pathlib import Path

import numpy as np

YEAR = 365.25 * 86400
TAU_C = 2200.0
TAU_F = 2500.0
CASES = (
    ('baseline', 'interactive-retention', 'baseline'),
    ('2x', 'interactive-retention', 'marine_retention'),
    ('4x', 'strong-retention', 'marine_retention_4x'),
    ('8x', 'strong-retention', 'marine_retention_8x'),
)


def transport_in(pairs, rates, column):
    i, j = pairs.T
    flux = rates[:, 0] * column[i] - rates[:, 1] * column[j]
    return np.bincount(j, weights=flux, minlength=len(column)) - np.bincount(i, weights=flux, minlength=len(column))


def season_audit(forcing, saved, k):
    ocean = forcing['native_ocean']
    vapor = saved[f'season_{k}_vapor_kg_m2']
    cloud = saved[f'season_{k}_cloud_kg_m2']
    saturation = saved[f'season_{k}_saturation']
    beta = saved[f'season_{k}_beta']
    evap = saved[f'season_{k}_evaporation_kg_m2_s']
    rain = saved[f'season_{k}_effective_precipitation_kg_m2_s']
    forward, backward = vapor / TAU_C, beta * cloud / TAU_C
    reaction = forward - backward
    pairs, rates = forcing[f'season_{k}_pairs'], forcing[f'season_{k}_rates']
    vapor_in = transport_in(pairs, rates, vapor)
    cloud_in = transport_in(pairs, rates, cloud)
    scale = max(forward.max(), backward.max(), evap.max(), rain.max())
    component_error = float(max(abs(vapor_in - reaction + evap).max(), abs(cloud_in + reaction - rain).max()) / scale)
    if component_error > 1e-8:
        raise RuntimeError(f'component budgets fail: {component_error}')
    supersaturated = vapor > saturation
    worst = np.argmax(np.where(ocean, vapor / saturation, -1))
    return {
        'ocean_rain_from_cells_below_half_saturation_fraction': float(rain[ocean & (vapor < .5 * saturation)].sum() / rain[ocean].sum()),
        'ocean_rain_from_supersaturated_cells_fraction': float(rain[ocean & supersaturated].sum() / rain[ocean].sum()),
        'ocean_fraction_above_evaporation_saturation': float(supersaturated[ocean].mean()),
        'land_fraction_above_evaporation_saturation': float(supersaturated[~ocean].mean()),
        'ocean_supersaturated_and_net_cloud_evaporating_fraction': float((supersaturated[ocean] & (reaction[ocean] < 0)).mean()),
        'gross_condensation_global_mm_yr': float(forward.mean() * YEAR),
        'cloud_return_global_mm_yr': float(backward.mean() * YEAR),
        'net_condensation_global_mm_yr': float(reaction.mean() * YEAR),
        'rain_global_native_mm_yr': float(rain.mean() * YEAR),
        'gross_condensation_to_rain_ratio': float(forward.sum() / rain.sum()),
        'component_budget_error_over_max_process': component_error,
        'worst_ocean_cell': {
            'latitude': float(forcing['latitude'][worst]), 'longitude': float(forcing['longitude'][worst]),
            'vapor_kg_m2': float(vapor[worst]), 'saturation_kg_m2': float(saturation[worst]),
            'net_cloud_production_kg_m2_s': float(reaction[worst]),
            'horizontal_vapor_import_kg_m2_s': float(vapor_in[worst]),
            'evaporation_kg_m2_s': float(evap[worst]),
        },
    }


def isolated_box():
    # Exact steady isothermal ocean box: E=P, V=(tau_c+beta*tau_f)*P.
    temperature, wind, beta = 20.0, 5.0, 45.0
    es = 610.94 * np.exp(17.625 * temperature / (temperature + 243.04))
    saturation = 2400 * .622 * es / (101325 - .378 * es)
    coefficient = .001 * wind / 2000
    lifetime = TAU_C + beta * TAU_F
    rain = coefficient * saturation / (1 + coefficient * lifetime)
    vapor, cloud = lifetime * rain, TAU_F * rain
    assert np.isclose((vapor - beta * cloud) / TAU_C, rain, rtol=1e-12)
    assert np.isclose(coefficient * (saturation - vapor), rain, rtol=1e-12)
    return {'temperature_c': temperature, 'wind_m_s': wind, 'beta': beta,
            'evaporation_and_rain_mm_yr': float(rain * YEAR),
            'vapor_fraction_of_surface_saturation': float(vapor / saturation),
            'same_threshold_excess_only_condensation': {
                'steady_evaporation_and_rain_mm_yr': 0.0,
                'derivation': 'Without transport or another source, E=P. Positive E requires V<S; positive net condensation from max(V-S,0), even with nonnegative cloud return, requires V>S. Thus positive steady P is impossible. V=S, cloud=0 gives E=P=0.',
            },
            'interpretation': 'Exact algebra of existing rule; no transport, no Earth observational comparator, not a global climate prediction.'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--captures', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    result = {'method': 'Post-hoc reaction and transport accounting on archived solves; no perturbations or new climate solve.',
              'tau_c_s': TAU_C, 'tau_f_s': TAU_F,
              'script_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
              'cases': {}, 'isolated_box': isolated_box()}
    for label, directory, arm in CASES:
        folder = args.captures / directory
        files = [folder / 'forcings.npz', folder / f'{arm}.npz']
        with np.load(files[0]) as forcing, np.load(files[1]) as saved:
            seasons = [season_audit(forcing, saved, k) for k in range(2)]
        result['cases'][label] = {
            'source_sha256': {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in files},
            'seasons': seasons,
        }
    args.out.write_text(json.dumps(result, indent=2, allow_nan=False) + '\n')
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
