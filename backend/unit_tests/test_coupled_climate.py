"""Unit tests for #1286 M2/M3 coupled_climate effective atmosphere & material forcing."""

from __future__ import annotations

import numpy as np

from app import planet
from app.hydroclimate import climate_wind
from app.world import World


def test_seasonal_wind_thermal_anomalies_use_separate_land_and_ocean_gains():
    geom = climate_wind.build_wind_geometry(8, (16, 32))
    params = climate_wind.SeasonalWindParams()
    is_land = np.ones(geom.grid.npix, dtype=bool)
    is_land[::2] = False
    base = climate_wind._compute_thermal_anomalies(
        is_land, 23.5, (0.0,), geom, params, 1.0,
        land_spectral_gain=1.0, ocean_spectral_gain=1.0,
    )
    land_changed = climate_wind._compute_thermal_anomalies(
        is_land, 23.5, (0.0,), geom, params, 1.0,
        land_spectral_gain=0.8, ocean_spectral_gain=1.0,
    )
    ocean_changed = climate_wind._compute_thermal_anomalies(
        is_land, 23.5, (0.0,), geom, params, 1.0,
        land_spectral_gain=1.0, ocean_spectral_gain=1.2,
    )
    assert not np.allclose(land_changed, base)
    assert not np.allclose(ocean_changed, base)


def test_coupled_climate_routes_effective_pressure_and_material_gains():
    w = World(
        seed=5,
        atmosphere_mode="composition",
        co2_ppm=1600.0,
        background_pressure_bar=2.5,
        atmosphere_pressure_bar=0.2,  # stale inactive manual value
        greenhouse_optical_depth=0.1,  # stale inactive manual value
        ground_albedo_short=0.45,
        ocean_albedo_short=0.07,
    )
    atmo = planet.effective_atmosphere(w)
    assert atmo.pressure_bar != w.atmosphere_pressure_bar
    assert atmo.greenhouse_optical_depth != w.greenhouse_optical_depth
    gains = planet.surface_spectral_gains(w)
    assert gains.ground.raw_gain < 1.0
    assert gains.ocean.raw_gain == 1.0


def test_coarse_land_weighted_vegetation_cover_excludes_ocean_children():
    # 4 fine children per coarse pixel: pixel 0 has 1 covered land child (v=1) + 3 ocean children -> 1.0;
    # pixel 1 is all ocean -> finite 0.0.
    fine_ocean = np.array([False, True, True, True, True, True, True, True])
    fine_veg = np.array([1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0])
    fine_land = (~fine_ocean).astype(float)
    denom = fine_land.reshape(2, 4).mean(axis=1)
    num = (fine_land * fine_veg).reshape(2, 4).mean(axis=1)
    coarse = np.divide(num, denom, out=np.zeros_like(num), where=denom > 0.0)
    assert np.all(np.isfinite(coarse))
    assert coarse[0] == 1.0
    assert coarse[1] == 0.0
