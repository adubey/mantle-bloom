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


def test_seasonal_surface_coarse_land_weighted_vegetation_cover(monkeypatch):
    from types import SimpleNamespace
    from app.hydroclimate import climate, coupled_climate

    w = World(
        seed=5,
        star_temperature_k=3000.0,
        ground_albedo_short=0.25,
        vegetation_albedo_long=0.35,
    )
    # 2 coarse pixels, 4 fine children each (8 fine pixels total).
    fine_n = 8
    target_ocean = np.array([[False, True, True, True], [True, True, True, True]])

    class _FakeGrid:
        def __init__(self, n):
            self.npix = n
            self.lat_rad = np.zeros(n)

    class _FakeGeom:
        fine = _FakeGrid(fine_n)
        coarse = _FakeGrid(2)

        @staticmethod
        def restrict(arr):
            return np.asarray(arr, dtype=float).reshape(2, 4).mean(axis=1)

    monkeypatch.setattr(
        coupled_climate.climate_wind,
        "wind_geometry_for_density",
        lambda *_a, **_kw: SimpleNamespace(wind_nside=2),
    )
    monkeypatch.setattr(
        coupled_climate.climate_moisture,
        "build_moisture_geometry",
        lambda *_a, **_kw: _FakeGeom(),
    )
    monkeypatch.setattr(
        coupled_climate,
        "_surface_overlap",
        lambda *_a, **_kw: (np.eye(fine_n), np.ones(fine_n)),
    )
    monkeypatch.setattr(
        coupled_climate,
        "_sample_wind_surface",
        lambda *_a, **_kw: (np.zeros(fine_n), np.zeros(fine_n), np.zeros(fine_n), np.arange(fine_n), [object()]),
    )
    # Inject cover where child 0 (land) is 0.8 and ocean children are 0.99 (must be ignored).
    monkeypatch.setattr(
        climate,
        "sample_vegetation_cover",
        lambda *_a, **_kw: np.array([0.8, 0.99, 0.99, 0.99, 0.99, 0.99, 0.99, 0.99]),
    )
    monkeypatch.setattr(
        coupled_climate.climate_wind,
        "compute_seasonal_winds",
        lambda *_a, **_kw: object(),
    )

    real_surf = coupled_climate.SeasonalSurface(w, target_ocean, None)
    assert real_surf.coarse_veg_cover is not None
    assert np.all(np.isfinite(real_surf.coarse_veg_cover))
    # Coarse pixel 0 has 1 land child (v=0.8) + 3 ocean children -> weighted mean is 0.8 (not 0.9425).
    assert real_surf.coarse_veg_cover[0] == np.float64(0.8)
    # Coarse pixel 1 is all ocean -> finite 0.0.
    assert real_surf.coarse_veg_cover[1] == np.float64(0.0)
