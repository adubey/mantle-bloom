"""Production HEALPix seasonal moisture, surface sources and interface transfers (#1111)."""

from dataclasses import fields, replace

import numpy as np
import pytest

from app import healpix_faces
from app.hydroclimate import lfpm
from app.hydroclimate.climate_moisture import (
    AIR_DENSITY_KG_M3,
    DEFAULT_MOISTURE_PARAMS,
    DEFAULT_MOISTURE_LAYERS,
    MoistureSurface,
    SINGLE_LAYER_MOISTURE,
    _project_column_winds,
    _vertical_exchange_rates,
    build_moisture_geometry,
    compute_seasonal_moisture,
)
from app.hydroclimate.climate_wind import SeasonalWindSnapshot, build_wind_geometry
from app.hydroclimate.lfpm_remap import parent_transfer_residual, prolong
from app.hydroclimate.lfpm_transport import outward


@pytest.fixture
def forcing():
    geometry = build_wind_geometry(4, (12, 24), broad_nside=2)
    x, y, z = geometry.grid.world_xyz.T
    ocean = x < 0.0
    surface = MoistureSurface(
        1000 * x, ocean, 24 - 15 * z**2 + 2 * y, 15 - 40 * z**2,
        np.full_like(x, 0.1), np.where(ocean, 0, 0.2),
    )
    winds = tuple(
        SeasonalWindSnapshot(dec, -5 * x, 4 * z, 2 + y, 0.0)
        for dec in (-0.4, 0.4)
    )
    return winds, geometry, surface


def test_moisture_params_match_constrained_earth_calibration():
    expected = {
        "beta0": 3.5,
        "beta_min": 0.35,
        "h0_m": 23822.1,
        "c_adv": 0.8,
        "d_bg": 6679581.0,
        "ld_m": 5109.1,
        "gamma_conv": 2.4565,
        "gamma_sst": 1.9642,
        "ce": 0.00017605,
        "hmix_m": 4059.9,
        "tau_c_s": 649.5,
        "tau_f_s": 885.8,
        "wind_speed_multiplier": 2.4,
    }
    assert {field.name: getattr(DEFAULT_MOISTURE_PARAMS, field.name) for field in fields(
        DEFAULT_MOISTURE_PARAMS
    )} == expected


def test_wind_speed_multiplier_matches_scaled_input_winds(forcing):
    winds, geometry, surface = forcing
    scale = DEFAULT_MOISTURE_PARAMS.wind_speed_multiplier
    scaled_winds = tuple(
        replace(snapshot, u=snapshot.u * scale, v=snapshot.v * scale, u_eff=snapshot.u_eff * scale)
        for snapshot in winds
    )
    production = compute_seasonal_moisture(winds, geometry, surface)
    scaled_input = compute_seasonal_moisture(
        scaled_winds, geometry, surface,
        params=replace(DEFAULT_MOISTURE_PARAMS, wind_speed_multiplier=1.0),
    )
    np.testing.assert_array_equal(production.precipitation_mm, scaled_input.precipitation_mm)


def test_two_seasons_close_water_ledger_and_remap(forcing):
    winds, geometry, surface = forcing
    result = compute_seasonal_moisture(winds, geometry, surface)
    assert result.precipitation_mm.shape == geometry.target_shape
    assert result.interface_residual < 1e-12
    assert result.max_parent_transfer_residual == 0.0
    assert np.all(result.precipitation_mm >= 0)
    assert result.precipitation_mm.max() > 0
    for solution in result.seasons:
        expected_tier = "scipy" if lfpm.solve_lfpm_rs is None else (
            "S3" if solution.relaxation_sweeps else "S1"
        )
        assert solution.solver_tier == expected_tier
        assert solution.closure_iterations > 0
        assert solution.seed_failures == 0
        assert not solution.strict_retry
        water = solution.water
        assert water.relative_ledger_residual < 1e-12
        assert np.all(water.vapor_kg_m2 >= 0)
        assert np.all(water.cloud_kg_m2 >= 0)
        assert solution.layer_states is not None
        for vapor, cloud in solution.layer_states:
            assert np.all(vapor >= 0)
            assert np.all(cloud >= 0)
            assert np.all(cloud / DEFAULT_MOISTURE_PARAMS.tau_f_s >= 0)
        frozen_land = (~surface.is_ocean) & (surface.land_temperature_c < -4)
        assert frozen_land.any()
        assert np.all(water.evaporation_kg_m2_s[frozen_land] == 0.0)
        np.testing.assert_allclose(
            water.effective_precipitation_kg_m2_s,
            (1 - surface.recycling) * water.precipitation_kg_m2_s,
        )
        np.testing.assert_allclose(
            water.vapor_kg_m2, sum(layer[0] for layer in solution.layer_states), rtol=1e-14,
        )
        np.testing.assert_allclose(
            water.cloud_kg_m2, sum(layer[1] for layer in solution.layer_states), rtol=1e-14,
        )
    assert not np.allclose(result.seasons[0].water.cloud_kg_m2, result.seasons[1].water.cloud_kg_m2)
    np.testing.assert_allclose(result.fine_rain_kg_m2_s, np.mean(
        [season.water.effective_precipitation_kg_m2_s for season in result.seasons], axis=0,
    ))
    remap = build_moisture_geometry(geometry.wind_nside, geometry.target_shape)
    np.testing.assert_allclose(
        remap.target_area_fractions @ result.precipitation_mm.ravel(),
        result.fine_rain_kg_m2_s.mean() * (365.25 * 86400), rtol=1e-12,
    )


def test_single_layer_comparison_path_remains_conservative(forcing):
    winds, geometry, surface = forcing
    result = compute_seasonal_moisture(*forcing, layers=SINGLE_LAYER_MOISTURE)
    assert result.precipitation_mm.shape == geometry.target_shape
    assert result.interface_residual < 1e-12
    assert len(result.seasons) == len(winds)
    for solution in result.seasons:
        assert solution.water.relative_ledger_residual < 1e-12
        assert solution.water.vapor_kg_m2.shape == surface.is_ocean.shape


def test_column_wind_projection_and_interlayer_transfer_are_conservative(forcing):
    _winds, wind_geometry, _surface = forcing
    geometry = build_moisture_geometry(wind_geometry.wind_nside, wind_geometry.target_shape)
    n = geometry.coarse.npix
    u = -5 * geometry.coarse.world_xyz[:, 0]
    v = 4 * geometry.coarse.world_xyz[:, 2]
    lower_mass = DEFAULT_MOISTURE_LAYERS.lower_air_mass_fraction * AIR_DENSITY_KG_M3 * DEFAULT_MOISTURE_PARAMS.hmix_m
    upper_mass = (1 - DEFAULT_MOISTURE_LAYERS.lower_air_mass_fraction) * AIR_DENSITY_KG_M3 * DEFAULT_MOISTURE_PARAMS.hmix_m
    lower_rates = geometry.transport.rates(
        u * DEFAULT_MOISTURE_LAYERS.lower_wind_scale,
        v * DEFAULT_MOISTURE_LAYERS.lower_wind_scale, np.full(n, 100_000.0),
    )
    upper_rates = geometry.transport.rates(
        u * DEFAULT_MOISTURE_LAYERS.upper_wind_scale,
        v * DEFAULT_MOISTURE_LAYERS.upper_wind_scale, np.full(n, 100_000.0),
    )
    lower_rates, upper_rates, upward = _project_column_winds(
        lower_rates, upper_rates, geometry, lower_mass, upper_mass,
    )
    faces = geometry.transport.adv_indices
    lower_flux = lower_mass * (lower_rates[faces, 0] - lower_rates[faces, 1])
    upper_flux = upper_mass * (upper_rates[faces, 0] - upper_rates[faces, 1])
    column_residual = outward(n, geometry.transport.pairs[faces], lower_flux + upper_flux)
    column_scale = max(float(np.max(np.abs(outward(
        n, geometry.transport.pairs[faces], lower_flux,
    )))), 1e-30)
    assert np.max(np.abs(column_residual)) / column_scale < 1e-8
    np.testing.assert_allclose(
        outward(n, geometry.transport.pairs[faces], lower_flux), -upward, atol=1e-12,
    )

    vertical = _vertical_exchange_rates(
        upward, lower_mass, upper_mass, DEFAULT_MOISTURE_LAYERS.shallow_mixing_time_s,
    )
    assert np.all(vertical >= 0)
    np.testing.assert_allclose(vertical[:, 2], np.maximum(upward, 0.0) / lower_mass)
    np.testing.assert_allclose(vertical[:, 3], np.maximum(-upward, 0.0) / upper_mass)
    low_water = np.linspace(0.0, 3.0, n)
    high_water = np.linspace(3.0, 0.0, n)
    flux_low_to_high = vertical[:, 0] * low_water
    flux_high_to_low = vertical[:, 1] * high_water
    lower_tendency = flux_high_to_low - flux_low_to_high
    upper_tendency = flux_low_to_high - flux_high_to_low
    np.testing.assert_allclose(lower_tendency + upper_tendency, 0.0, atol=1e-14)


def test_all_dry_zero_tilt_has_zero_rain(forcing):
    winds, geometry, surface = forcing
    dry_surface = replace(surface, is_ocean=np.zeros_like(surface.is_ocean),
                          land_water_fraction=np.zeros_like(surface.land_water_fraction))
    result = compute_seasonal_moisture((replace(winds[0], declination_rad=0.0),), geometry, dry_surface)
    assert len(result.seasons) == 1
    assert result.interface_residual == 0.0
    np.testing.assert_array_equal(result.precipitation_mm, 0.0)


@pytest.mark.parametrize(("parent_nside", "child_count"), [(64, 4), (32, 16)])
def test_inverse_beta_prolongation_conserves_each_parent(parent_nside, child_count):
    parent_count = 12 * parent_nside**2
    rain = np.linspace(0.0, 3e-4, parent_count)
    beta = np.tile(np.arange(1.0, child_count + 1.0), parent_count)
    fine = prolong(rain, beta)
    child_nside = parent_nside * int(np.sqrt(child_count))
    assert fine.size == 12 * child_nside**2
    children = fine.reshape(parent_count, child_count)
    assert np.all(np.diff(children[1:], axis=1) < 0.0)
    np.testing.assert_array_equal(children[0], 0.0)
    np.testing.assert_allclose(children.mean(axis=1), rain, rtol=1e-15, atol=0.0)
    assert parent_transfer_residual(rain, fine) < 1e-15


def test_high_resolution_wind_uses_conservative_nside_32_moisture_parents():
    # The target grid must resolve the fine wind pixels for the overlap sampler.
    geometry = build_moisture_geometry(128, (128, 256))
    assert geometry.fine.nside == 128
    assert geometry.coarse.nside == 32
    fine = np.arange(geometry.fine.npix, dtype=float)
    restricted = geometry.restrict(fine)
    np.testing.assert_allclose(restricted, fine.reshape(geometry.coarse.npix, 16).mean(axis=1))


@pytest.mark.skipif(lfpm.solve_lfpm_rs is None, reason="native/SciPy comparison needs Rust")
def test_no_rust_fallback_solves_the_same_graph(forcing, monkeypatch):
    native = compute_seasonal_moisture(*forcing)
    monkeypatch.setattr(lfpm, "solve_lfpm_rs", None)
    monkeypatch.setattr(healpix_faces, "project_face_wind_rs", None)
    reference = compute_seasonal_moisture(*forcing)
    assert all(season.solver_tier == "scipy" for season in reference.seasons)
    for actual, expected in zip(reference.seasons, native.seasons, strict=True):
        assert actual.water.relative_ledger_residual < 1e-12
        np.testing.assert_allclose(actual.water.vapor_kg_m2, expected.water.vapor_kg_m2, rtol=1e-10)
        np.testing.assert_allclose(actual.water.cloud_kg_m2, expected.water.cloud_kg_m2, rtol=1e-10)
    np.testing.assert_allclose(reference.precipitation_mm, native.precipitation_mm, rtol=1e-10)
