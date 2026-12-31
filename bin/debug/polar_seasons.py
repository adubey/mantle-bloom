"""Compare #1485 seasonal assumptions on an Earth snapshot without stepping.

    PYTHONPATH=backend backend/.venv/bin/python bin/debug/polar_seasons.py <settled-sea.npz>

Use the matching fresh settled.bloom in the same directory.
"""
from pathlib import Path
import sys
from unittest.mock import patch

import numpy as np
from probe_polar_ice import sea_totals

from app import persistence, planet
from app.hydroclimate import biomes, climate, hydrology, ice_sheet, sea_ice


def candidates(world, lat, sst, wet):
    forcing = world.climate_cache.forcing
    tilt = forcing.effective_axial_tilt_deg
    heating = climate.compute_heating_index(lat, tilt, 1.)
    rf = forcing.resolved_ocean_radiative_factor
    air = planet.scale_radiative_temperature_c(climate.LAND_TEMP_MIN_C + climate.LAND_TEMP_RANGE_C * heating, rf)
    water = planet.scale_radiative_temperature_c(climate.WATER_TEMP_MIN_C + climate.WATER_TEMP_RANGE_C * heating, rf)
    air -= forcing.cooling_c(world)
    water -= forcing.cooling_c(world)
    amp = biomes.seasonal_temp_amplitude(lat, np.zeros_like(lat), tilt, **forcing.seasonal_kwargs("ocean"))
    response = 1 / np.hypot(1, 2 * np.pi * sea_ice.COOLING_DAYS / 365.25)
    freeze = sea_ice.SEAWATER_FREEZING_C
    cold = hydrology.seasonal_freezing_degrees(air, amp, freeze) * 365.25
    for weight in (0, response**2, 2 * response / np.pi, response, .5):
        def offset(swing, gap, period, gain=weight):
            assert period == 1
            return np.minimum(swing, gain * np.maximum(gap, 0)) / 2

        with patch.object(sea_ice, "summer_offset", offset):
            state = sea_ice.climate_grid_balance(world, lat, sst, wet, forcing=forcing)
        print(round(weight, 4), sea_totals(lat, wet, state))
        shift = offset(amp, water - air, 1)
        warm = 365.25 * hydrology.seasonal_fraction_above(air + shift, amp + shift, freeze)
        days = sea_ice.growth_degree_days(cold[:, None], sst, warm[:, None])
        growth = np.sqrt(2 * ice_sheet.ICE_THERMAL_CONDUCTIVITY_W_M_K * 86400 * days /
                         (ice_sheet.RHO_ICE * ice_sheet.ICE_LATENT_HEAT_J_KG))
        thaw = 365.25 * hydrology.seasonal_positive_degrees(air + shift, amp + shift, 0)
        loss = (thaw * forcing.resolved_ice_melt_gain * ice_sheet.DDF_ICE_MM_WATER_PER_DAY_K / ice_sheet.RHO_ICE
                + sea_ice.OCEAN_HEAT_FLUX_W_M2 * ice_sheet.W_M2_TO_M_ICE_PER_YR)
        for deg in (70, 72, 76):
            i = np.argmin(abs(lat - deg))
            print(deg, *(round(float(v), 3) for v in (lat[i], air[i], amp[i], water[i],
                  np.median(growth[i, wet[i]]), thaw[i], loss[i])))


if __name__ == "__main__":
    path = Path(sys.argv[1])
    with np.load(path) as grid:
        candidates(persistence.load_world_bytes(path.with_name("settled.bloom").read_bytes()),
                   grid["lat"], grid["sst"], grid["ocean"] & ~grid["blocked"])
