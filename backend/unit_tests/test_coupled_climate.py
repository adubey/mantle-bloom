"""Unit tests for #1286 M2/M3 coupled_climate effective atmosphere & material forcing."""

from __future__ import annotations

import numpy as np
import pytest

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


# --- Issue #1287: the atmosphere reaches the solvers and guards the humidity warm start ---


def _forcing(pressure_bar, gravity):
    from types import SimpleNamespace

    return SimpleNamespace(effective_pressure_bar=pressure_bar, surface_gravity_m_s2=gravity)


@pytest.mark.parametrize("cached, world_kwargs, compatible", [
    ((None, None), {}, True),
    (None, {}, True),
    ((None, None), {"atmosphere_pressure_bar": 10.0}, False),
    ((1.01325, 9.81), {}, True),
    ((1.01325, 9.81), {"atmosphere_pressure_bar": 10.0}, False),
    ((10.0, 9.81), {}, False),
    ((10.0, 9.81), {"atmosphere_pressure_bar": 10.0}, True),
    ((10.0, 9.81), {"atmosphere_pressure_bar": 10.0, "surface_gravity_m_s2": 3.0}, False),
])
def test_humidity_warm_start_needs_the_same_atmosphere(cached, world_kwargs, compatible):
    from app.hydroclimate import coupled_climate

    forcing = None if cached is None else _forcing(*cached)
    assert coupled_climate._same_atmosphere(forcing, World(seed=5, **world_kwargs)) is compatible


def test_composition_earth_reference_is_the_exact_earth_atmosphere():
    w = World(
        seed=5, atmosphere_mode="composition", co2_ppm=planet.EARTH_CO2_PPM,
        background_pressure_bar=planet.EARTH_BACKGROUND_PRESSURE_BAR, greenhouse_optical_depth=1.5,
    )
    assert planet.world_atmosphere(w).is_earth


def test_world_atmosphere_uses_effective_pressure_and_gravity():
    w = World(
        seed=5, atmosphere_mode="composition", co2_ppm=5000.0, background_pressure_bar=1.99,
        atmosphere_pressure_bar=0.2, surface_gravity_m_s2=3.0,
    )
    atmosphere = planet.world_atmosphere(w)
    assert atmosphere.pressure_pa == pytest.approx(1.99 / (1 - 0.005) * 1e5, rel=1e-12)
    assert atmosphere.gravity_m_s2 == 3.0


@pytest.mark.parametrize("mode_kwargs", [
    {"atmosphere_pressure_bar": 10.0, "co2_ppm": 5000.0, "background_pressure_bar": 1.99},
    {"atmosphere_mode": "composition", "co2_ppm": 5000.0, "background_pressure_bar": 1.99,
     "atmosphere_pressure_bar": 0.2},
])
def test_seasonal_surface_passes_the_atmosphere_to_both_solvers(monkeypatch, mode_kwargs):
    from types import SimpleNamespace

    from app.hydroclimate import climate, climate_moisture, coupled_climate

    seen = {}
    season = climate_wind.SeasonalWindSnapshot(0.0, None, None, None, 0.0)

    def fake_winds(*_args, **kwargs):
        seen["wind"] = kwargs["atmosphere"]
        return SimpleNamespace(seasons=(season,))

    def fake_moisture(_winds, geometry, surface, **kwargs):
        seen["moisture"] = kwargs.get("atmosphere")
        seen["initial"] = kwargs.get("initial_states")
        n = len(surface.sst_c)
        water = SimpleNamespace(
            vapor_kg_m2=np.full(n, 10.0), cloud_kg_m2=np.zeros(n), relative_ledger_residual=0.0,
        )
        return SimpleNamespace(
            seasons=(SimpleNamespace(water=water, layer_states=None),),
            fine_rain_kg_m2_s=np.zeros(geometry.grid.npix), interface_residual=0.0,
            precipitation_mm=np.zeros(geometry.target_shape),
        )

    monkeypatch.setattr(climate_wind, "compute_seasonal_winds", fake_winds)
    monkeypatch.setattr(climate_moisture, "compute_seasonal_moisture", fake_moisture)
    monkeypatch.setattr(
        coupled_climate, "_sample_wind_surface",
        lambda _w, grid, _nc: (
            np.zeros(grid.npix), np.zeros(grid.npix), np.zeros(grid.npix, dtype=bool),
            np.zeros(grid.npix, dtype=np.int32), [],
        ),
    )
    shape = (18, 36)
    lat = np.radians(np.linspace(85, -85, shape[0]))[:, None]
    lon = np.radians(np.linspace(-175, 175, shape[1]))[None, :]
    xyz = np.stack(np.broadcast_arrays(np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat)), -1)
    ocean = np.zeros(shape, dtype=bool)

    def solve(world):
        surface = coupled_climate.SeasonalSurface(world, ocean, None)
        return surface.solve_moisture(
            world, xyz, ocean, np.zeros(shape), 0.0,
            moisture_layers=climate_moisture.SINGLE_LAYER_MOISTURE,
        )

    world = World(seed=5, **mode_kwargs)
    humidity, _rain, history = solve(world)
    expected = planet.world_atmosphere(world)
    assert seen["wind"] == expected and seen["moisture"] == expected
    forcing = climate.ClimateForcing.from_world(world)
    assert forcing.forcing_convention == 4
    assert forcing.effective_pressure_bar == planet.effective_atmosphere(world).pressure_bar
    assert forcing.surface_gravity_m_s2 == planet.gravity_m_s2(world)

    # A history solved here seeds this atmosphere again, and no other.
    world.climate_cache = SimpleNamespace(forcing=forcing, moisture_history=history)
    world.climate_cache_step = world.steps_taken
    solve(world)
    assert seen["initial"] is not None
    earth = World(seed=5)
    earth.climate_cache, earth.climate_cache_step = world.climate_cache, earth.steps_taken
    solve(earth)
    assert seen["initial"] is None and seen["moisture"] is None and seen["wind"].is_earth

    # The same vapour column reads as specific humidity over each atmosphere's own air mass.
    earth.climate_cache = None
    earth_humidity = solve(earth)[0]
    hmix = climate_moisture.DEFAULT_MOISTURE_PARAMS.hmix_m
    np.testing.assert_allclose(
        humidity * expected.active_mass_kg_m2(hmix), earth_humidity * 1.2 * hmix, rtol=1e-12,
    )
