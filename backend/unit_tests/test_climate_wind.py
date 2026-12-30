"""Unit tests for the production HEALPix seasonal wind engine (#1112)."""

from __future__ import annotations

from dataclasses import replace
import json
import math
from pathlib import Path

from astropy_healpix import HEALPix
import numpy as np
import pytest

from app.healpix_grid import build as build_healpix_grid
from app import planet
from app.hydroclimate import climate_grid, climate_wind


def _ring_spread(values: np.ndarray, ring_groups: np.ndarray, n_rings: int) -> float:
    ring_means = np.bincount(ring_groups, weights=values, minlength=n_rings) / np.bincount(
        ring_groups, minlength=n_rings
    )
    return float(np.max(np.abs(values - ring_means[ring_groups])))


def test_density_grid_mapping_and_solstice_declinations():
    expected_nside = {0.5: 32, 1.0: 32, 2.0: 128, 4.0: 128, 8.0: 128}
    assert set(expected_nside) == set(climate_grid.CLIMATE_DENSITY_CHOICES)
    for density, nside in expected_nside.items():
        assert climate_wind.wind_nside_for_density(density) == nside
    geom = climate_wind.wind_geometry_for_density(1.0)
    assert geom.wind_nside == 32
    assert geom.target_shape == climate_grid.grid_dimensions(1.0)

    with pytest.raises(ValueError, match="climate_density"):
        climate_wind.wind_nside_for_density(0.0)

    assert climate_wind.solstice_declinations(0.0) == (0.0,)
    decs = climate_wind.solstice_declinations(23.5)
    assert len(decs) == 2
    assert math.isclose(decs[0], -math.radians(23.5))
    assert math.isclose(decs[1], math.radians(23.5))


def test_aquaplanet_zonal_symmetry_and_wind_belts():
    geom = climate_wind.wind_geometry_for_density(1.0)
    npix = geom.grid.npix
    terrain = np.zeros(npix, dtype=np.float64)
    land = np.zeros(npix, dtype=bool)

    zero_tilt = climate_wind.compute_seasonal_winds(
        terrain, land, 0.0, climate_density=1.0, geometry=geom
    )
    assert zero_tilt.model == climate_wind.WindModel.HYBRID_BELT_THERMAL
    assert zero_tilt.wind_nside == 32
    assert zero_tilt.target_shape == (90, 180)
    assert len(zero_tilt.seasons) == 1
    s0 = zero_tilt.seasons[0]
    assert s0.declination_rad == 0.0
    assert s0.max_force_residual < 1e-12

    n_rings = len(geom.ring_counts)
    # HEALPix base-pixel seams introduce small (~0.3 m/s at nside=32) ring variance from the
    # chord-offset gradient stencil, while exact 90-degree octahedral and N-S symmetries hold.
    assert _ring_spread(s0.u, geom.ring_groups, n_rings) < 0.4
    assert _ring_spread(s0.v, geom.ring_groups, n_rings) < 0.4
    assert _ring_spread(s0.u_eff, geom.ring_groups, n_rings) < 0.4
    rot90 = geom.grid.ang2pix(geom.grid.lon_rad + np.pi / 2.0, geom.grid.lat_rad)
    flip_ns = geom.grid.ang2pix(geom.grid.lon_rad, -geom.grid.lat_rad)
    np.testing.assert_allclose(s0.u[rot90], s0.u, atol=1e-9)
    np.testing.assert_allclose(s0.v[rot90], s0.v, atol=1e-9)
    np.testing.assert_allclose(s0.u[flip_ns], s0.u, atol=1e-12)
    np.testing.assert_allclose(s0.v[flip_ns], -s0.v, atol=1e-12)

    lat_deg = np.degrees(geom.grid.lat_rad)
    abs_lat = np.abs(lat_deg)
    trades = s0.u[(abs_lat > 2.0) & (abs_lat < 25.0)]
    westerlies = s0.u[(abs_lat > 35.0) & (abs_lat < 60.0)]
    assert float(np.mean(trades)) < -1.0
    assert float(np.mean(westerlies)) > 1.0
    assert zero_tilt.annual_wind_u.shape == (90, 180)
    assert zero_tilt.annual_wind_v.shape == (90, 180)
    np.testing.assert_allclose(zero_tilt.annual_wind_u[::-1], zero_tilt.annual_wind_u, atol=1e-12)
    np.testing.assert_allclose(zero_tilt.annual_wind_v[::-1], -zero_tilt.annual_wind_v, atol=1e-12)

    tilted = climate_wind.compute_seasonal_winds(
        terrain, land, 23.5, climate_density=1.0, geometry=geom
    )
    assert len(tilted.seasons) == 2
    for snap in tilted.seasons:
        assert snap.max_force_residual < 1e-12
        assert _ring_spread(snap.u, geom.ring_groups, n_rings) < 0.4
        assert _ring_spread(snap.v, geom.ring_groups, n_rings) < 0.4
        np.testing.assert_allclose(snap.u[rot90], snap.u, atol=1e-9)
        np.testing.assert_allclose(snap.v[rot90], snap.v, atol=1e-9)
    np.testing.assert_allclose(tilted.seasons[0].u[flip_ns], tilted.seasons[1].u, atol=1e-12)
    np.testing.assert_allclose(tilted.seasons[0].v[flip_ns], -tilted.seasons[1].v, atol=1e-12)


def test_land_roughness_slows_wind_relative_to_ocean():
    geom = climate_wind.wind_geometry_for_density(1.0)
    npix = geom.grid.npix
    terrain = np.zeros(npix, dtype=np.float64)

    ocean_res = climate_wind.compute_seasonal_winds(
        terrain, np.zeros(npix, dtype=bool), 0.0, climate_density=1.0, geometry=geom
    )
    land_res = climate_wind.compute_seasonal_winds(
        terrain, np.ones(npix, dtype=bool), 0.0, climate_density=1.0, geometry=geom
    )

    ocean_speed = np.hypot(ocean_res.seasons[0].u, ocean_res.seasons[0].v)
    land_speed = np.hypot(land_res.seasons[0].u, land_res.seasons[0].v)
    midlat = (np.abs(np.degrees(geom.grid.lat_rad)) > 15.0) & (
        np.abs(np.degrees(geom.grid.lat_rad)) < 65.0
    )
    assert float(np.mean(land_speed[midlat])) < float(np.mean(ocean_speed[midlat]))


def test_orographic_blocking_reduces_speed_at_ridge_and_stays_finite():
    geom = climate_wind.wind_geometry_for_density(1.0)
    xyz = geom.grid.world_xyz
    land = xyz[:, 0] > 0.2
    ridge_band = np.exp(-0.5 * ((xyz[:, 0] - 0.6) / 0.08) ** 2) * (np.abs(xyz[:, 2]) < 0.7)
    terrain = np.where(land, 4000.0 * ridge_band, 0.0)
    flat_terrain = np.zeros_like(terrain)

    unblocked = climate_wind.compute_seasonal_winds(
        flat_terrain, land, 23.5, climate_density=1.0, geometry=geom,
        params=climate_wind.DEFAULT_WIND_PARAMS,
    )
    blocked = climate_wind.compute_seasonal_winds(
        terrain, land, 23.5, climate_density=1.0, geometry=geom,
        params=climate_wind.DEFAULT_WIND_PARAMS,
    )

    ridge_h = climate_wind.compute_ridge_height(terrain, geom)
    assert float(np.max(ridge_h)) > 500.0

    for s_unb, s_blk in zip(unblocked.seasons, blocked.seasons, strict=True):
        assert s_blk.max_force_residual < 1e-12
        assert np.isfinite(s_blk.u).all() and np.isfinite(s_blk.v).all() and np.isfinite(s_blk.u_eff).all()
        spd_unb = np.hypot(s_unb.u, s_unb.v)
        spd_blk = np.hypot(s_blk.u, s_blk.v)
        assert np.all(spd_blk <= spd_unb + 1e-12)
        assert float(np.max(spd_unb - spd_blk)) > 0.1


@pytest.mark.parametrize("has_land", [False, True])
def test_seasonal_winds_ignore_ocean_bathymetry(has_land):
    geom = climate_wind.wind_geometry_for_density(1.0)
    x, y, z = geom.grid.world_xyz.T
    land = (x > 0.2) & has_land
    ridge = 3000.0 * np.exp(-0.5 * ((x - 0.5) / 0.12) ** 2)
    flat_ocean = np.where(land, ridge, 0.0)
    bathymetry = -5000.0 * np.sin(10.0 * (x + y + z)) ** 2
    rough_ocean = np.where(land, flat_ocean, bathymetry)

    flat = climate_wind.compute_seasonal_winds(
        flat_ocean, land, 23.5, geometry=geom,
    )
    rough = climate_wind.compute_seasonal_winds(
        rough_ocean, land, 23.5, geometry=geom,
    )

    for expected, actual in zip(flat.seasons, rough.seasons, strict=True):
        np.testing.assert_array_equal(actual.u, expected.u)
        np.testing.assert_array_equal(actual.v, expected.v)
        np.testing.assert_array_equal(actual.u_eff, expected.u_eff)


def test_wind_model_seam_and_input_validation():
    geom = climate_wind.build_wind_geometry(16, (45, 90))
    terrain = np.zeros(geom.grid.npix, dtype=np.float64)
    land = np.zeros(geom.grid.npix, dtype=bool)

    for tier in (
        climate_wind.WindModel.KINEMATIC_BELT_THERMAL,
        climate_wind.WindModel.DIAGNOSTIC_WRAPPED,
    ):
        with pytest.raises(NotImplementedError):
            climate_wind.compute_seasonal_winds(
                terrain,
                land,
                23.5,
                geometry=geom,
                params=climate_wind.SeasonalWindParams(model=tier),
            )

    with pytest.raises(ValueError, match="shape"):
        climate_wind.compute_seasonal_winds(terrain[:-1], land, 23.5, geometry=geom)

    with pytest.raises(ValueError, match="geometry settings"):
        climate_wind.compute_seasonal_winds(
            terrain,
            land,
            23.5,
            geometry=geom,
            params=climate_wind.SeasonalWindParams(broad_thermal_nside=4),
        )
    with pytest.raises(ValueError, match="geometry settings"):
        climate_wind.compute_seasonal_winds(
            terrain,
            land,
            23.5,
            geometry=geom,
            params=climate_wind.SeasonalWindParams(relief_ring_km=1000.0),
        )

    import mantle_bloom_rust as rust

    with pytest.raises(NotImplementedError):
        rust.solve_seasonal_winds_rs(
            1,
            np.zeros((1, geom.grid.npix)),
            terrain,
            terrain,
            terrain,
            terrain,
            terrain,
            terrain,
            terrain,
            geom.grid.neighbours,
            geom.grid.neighbour_valid,
            geom.grid.neighbour_dx_m,
            geom.grid.neighbour_dy_m,
            geom.grid.gradient_inv,
            7.2921e-5,
            1.2,
            False,
        )
    with pytest.raises(ValueError, match="WindModel"):
        rust.solve_seasonal_winds_rs(
            9,
            np.zeros((1, geom.grid.npix)),
            terrain,
            terrain,
            terrain,
            terrain,
            terrain,
            terrain,
            terrain,
            geom.grid.neighbours,
            geom.grid.neighbour_valid,
            geom.grid.neighbour_dx_m,
            geom.grid.neighbour_dy_m,
            geom.grid.gradient_inv,
            7.2921e-5,
            1.2,
            False,
        )


def test_restrict_wind_to_parent_and_passthrough():
    fine_geom = climate_wind.build_wind_geometry(16, (45, 90))
    coarse_grid = build_healpix_grid(8)
    assert fine_geom.grid.order_scheme == "nested"
    assert coarse_grid.order_scheme == "nested"

    # Analytic solid-body rotation tangent field v(r) = omega x r has exact closed-form values.
    omega = np.array([2.0, -3.5, 5.0])
    fine_vec = np.cross(omega, fine_geom.grid.world_xyz)
    fine_u = np.sum(fine_vec * fine_geom.geo_east, axis=1)
    fine_v = np.sum(fine_vec * fine_geom.geo_north, axis=1)
    fine_eff = np.hypot(np.hypot(fine_u, fine_v), fine_geom.eddy_speed_m_s)
    snap = climate_wind.SeasonalWindSnapshot(
        declination_rad=0.0,
        u=fine_u,
        v=fine_v,
        u_eff=fine_eff,
        max_force_residual=0.0,
    )

    same_u, same_v, same_eff = climate_wind.restrict_wind_to_parent(snap, fine_geom, fine_geom.grid)
    assert same_u is snap.u and same_v is snap.v and same_eff is snap.u_eff

    cu, cv, ceff = climate_wind.restrict_wind_to_parent(snap, fine_geom, coarse_grid)
    coarse_vec = fine_vec.reshape(-1, 4, 3).mean(axis=1)
    coarse_east = np.stack(
        (-np.sin(coarse_grid.lon_rad), np.cos(coarse_grid.lon_rad), np.zeros(coarse_grid.npix)),
        axis=-1,
    )
    coarse_north = np.cross(coarse_grid.world_xyz, coarse_east)
    np.testing.assert_allclose(cu, np.sum(coarse_vec * coarse_east, axis=1), atol=1e-13)
    np.testing.assert_allclose(cv, np.sum(coarse_vec * coarse_north, axis=1), atol=1e-13)
    np.testing.assert_allclose(ceff, fine_eff.reshape(-1, 4).mean(axis=1), atol=1e-13)

    ring_coarse = replace(coarse_grid, _healpix=HEALPix(nside=8, order="ring"))
    with pytest.raises(ValueError, match="nested"):
        climate_wind.restrict_wind_to_parent(snap, fine_geom, ring_coarse)


def test_g3b_wind_defaults():
    repo_root = Path(__file__).resolve().parents[2]
    g3b_params = json.loads((repo_root / "analysis/issue1093/g3b-params.json").read_text())
    assert climate_wind.DEFAULT_WIND_PARAMS.blocking_scale == g3b_params["blocking_scale"]
    assert g3b_params["thermal_mode"] == "broad"


def test_solar_multiplier_changes_seasonal_winds():
    geom = climate_wind.wind_geometry_for_density(1.0)
    grid = geom.grid
    xyz = grid.world_xyz
    land = xyz[:, 0] > 0.15
    terrain = np.where(
        land,
        2800.0 * np.exp(-0.5 * ((xyz[:, 0] - 0.5) / 0.12) ** 2) + 200.0,
        -3500.0 * (1.0 - np.exp(-((xyz[:, 0] - 0.15) ** 2) / 0.04)),
    )
    tilt_deg = 23.5
    sea_level_m = 120.0
    prod = climate_wind.compute_seasonal_winds(
        terrain, land, tilt_deg, geometry=geom, sea_level_m=sea_level_m,
    )
    bright_sun = climate_wind.compute_seasonal_winds(
        terrain, land, tilt_deg, geometry=geom, solar_multiplier=1.2, sea_level_m=sea_level_m,
    )
    assert np.isfinite(bright_sun.annual_wind_u).all() and np.isfinite(bright_sun.annual_wind_v).all()
    assert float(np.max(np.abs(bright_sun.annual_wind_u - prod.annual_wind_u))) > 0.05


def test_zonal_pressure_belts_shift_with_rotation():
    z = np.array([math.sin(math.radians(30.0))])
    earth = climate_wind._zonal_surface_pressure(z, 0.0, np.zeros(1), 70.0, 30.0, 60.0)
    slow = climate_wind._zonal_surface_pressure(z, 0.0, np.zeros(1), 70.0, 60.0, 80.0)
    assert slow[0] < earth[0]


def test_day_length_and_pressure_damping_change_seasonal_winds():
    geom = climate_wind.wind_geometry_for_density(1.0)
    terrain = np.zeros(geom.grid.npix, dtype=np.float64)
    land = geom.grid.world_xyz[:, 0] > 0.2
    base = climate_wind.compute_seasonal_winds(terrain, land, 23.5, geometry=geom)
    slow = climate_wind.compute_seasonal_winds(
        terrain, land, 23.5, geometry=geom,
        omega_rad_s=climate_wind._CORIOLIS_OMEGA_RAD_S * 0.5,
    )
    damped = climate_wind.compute_seasonal_winds(
        terrain, land, 23.5, geometry=geom, pressure_factor=2.0,
    )
    assert np.max(np.abs(slow.annual_wind_u - base.annual_wind_u)) > 1e-3
    assert np.max(np.abs(damped.annual_wind_u - base.annual_wind_u)) > 1e-4


def test_thermal_anomalies_fallback_matches_uniform_gains():
    geom = climate_wind.build_wind_geometry(8, (16, 32))
    params = climate_wind.SeasonalWindParams()
    is_land = np.ones(geom.grid.npix, dtype=bool)
    is_land[::2] = False
    fallback = climate_wind._compute_thermal_anomalies(
        is_land, 23.5, (0.0,), geom, params, 1.0,
        spectral_gain=0.85, land_spectral_gain=None, ocean_spectral_gain=None,
    )
    explicit = climate_wind._compute_thermal_anomalies(
        is_land, 23.5, (0.0,), geom, params, 1.0,
        spectral_gain=0.85, land_spectral_gain=0.85, ocean_spectral_gain=0.85,
    )
    np.testing.assert_array_equal(fallback, explicit)


# --- Issue #1287: surface pressure in the pressure-gradient balance ---


def test_zonal_pressure_scales_perturbations_with_pressure_and_thermal_term_with_gravity():
    z = np.linspace(-1.0, 1.0, 9)
    anomaly = np.linspace(-5.0, 5.0, 9)
    earth = climate_wind._zonal_surface_pressure(z, 0.3, anomaly, 70.0)
    reference = planet.hydrostatic_atmosphere(1.01325, 9.81)
    np.testing.assert_array_equal(
        climate_wind._zonal_surface_pressure(z, 0.3, anomaly, 70.0, atmosphere=reference), earth,
    )
    thick = planet.hydrostatic_atmosphere(5.0, 9.81)
    np.testing.assert_allclose(
        climate_wind._zonal_surface_pressure(z, 0.3, anomaly, 70.0, atmosphere=thick),
        earth * (5e5 / 101325.0), rtol=1e-12,
    )
    heavy = planet.hydrostatic_atmosphere(1.01325, 19.62)
    np.testing.assert_allclose(
        climate_wind._zonal_surface_pressure(z, 0.3, anomaly, 70.0, atmosphere=heavy),
        earth - 70.0 * anomaly, rtol=1e-12,
    )


def test_compute_seasonal_winds_passes_pressure_and_density_to_the_balance():
    geom = climate_wind.build_wind_geometry(8, (18, 36), broad_nside=4)
    terrain = np.zeros(geom.grid.npix)
    # A continent, so there is a zonal thermal anomaly for gravity to act on.
    land = geom.grid.world_xyz[:, 0] > 0.3
    params = climate_wind.SeasonalWindParams(broad_thermal_nside=4)

    def solve(atmosphere):
        return climate_wind.compute_seasonal_winds(
            terrain, land, 23.5, geometry=geom, params=params, atmosphere=atmosphere,
        )

    earth = solve(None)
    thick = solve(planet.hydrostatic_atmosphere(5.0, 9.81))
    heavy = solve(planet.hydrostatic_atmosphere(1.01325, 19.62))
    for base, scaled, gravity in zip(earth.seasons, thick.seasons, heavy.seasons, strict=True):
        # At fixed gravity and temperature pattern pressure and density cancel.
        np.testing.assert_allclose(scaled.u, base.u, rtol=1e-9, atol=1e-9)
        np.testing.assert_allclose(scaled.v, base.v, rtol=1e-9, atol=1e-9)
        assert scaled.max_force_residual < 1e-12
        assert gravity.max_force_residual <= 1e-12
        assert not np.allclose(gravity.u, base.u)
    explicit = solve(planet.hydrostatic_atmosphere(1.01325, 9.81))
    for base, same in zip(earth.seasons, explicit.seasons, strict=True):
        np.testing.assert_array_equal(same.u, base.u)
        np.testing.assert_array_equal(same.v, base.v)


def test_strong_gravity_forcing_still_closes_the_drag_balance():
    geom = climate_wind.build_wind_geometry(32, (18, 36))
    result = climate_wind.compute_seasonal_winds(
        np.zeros(geom.grid.npix),
        geom.grid.world_xyz[:, 0] > 0,
        0.0,
        geometry=geom,
        atmosphere=planet.hydrostatic_atmosphere(1.01325, 29.43),
    )
    assert result.seasons[0].max_force_residual <= 1e-12


@pytest.mark.parametrize("residual, warns", [(1e-15, False), (1e-3, True)])
def test_an_unconverged_drag_balance_is_logged(monkeypatch, caplog, residual, warns):
    geom = climate_wind.build_wind_geometry(8, (18, 36), broad_nside=4)

    def solve(*_args):
        zeros = np.zeros((2, geom.grid.npix))
        return zeros, zeros, zeros, np.full(2, residual)

    monkeypatch.setattr(climate_wind._climate_rust, "solve_seasonal_winds", solve)
    climate_wind.compute_seasonal_winds(
        np.zeros(geom.grid.npix), geom.grid.world_xyz[:, 0] > 0, 23.5, geometry=geom,
        params=climate_wind.SeasonalWindParams(broad_thermal_nside=4),
    )
    assert ("did not converge" in caplog.text) is warns


@pytest.mark.parametrize("density", [0.0, -1.2, float("nan"), float("inf")])
def test_native_wind_solver_rejects_invalid_air_density(density):
    import mantle_bloom_rust as rust

    geom = climate_wind.build_wind_geometry(8, (18, 36))
    field = np.zeros(geom.grid.npix)
    with pytest.raises(ValueError, match="air_density_kg_m3"):
        rust.solve_seasonal_winds_rs(
            0,
            np.zeros((1, geom.grid.npix)),
            *([field] * 7),
            geom.grid.neighbours,
            geom.grid.neighbour_valid,
            geom.grid.neighbour_dx_m,
            geom.grid.neighbour_dy_m,
            geom.grid.gradient_inv,
            7.2921e-5,
            density,
            False,
        )


@pytest.mark.parametrize("density", [0.06, 1.2, 12.0])
def test_flat_pressure_over_mountains_leaves_only_the_eddy_floor(density):
    import mantle_bloom_rust as rust

    geom = climate_wind.build_wind_geometry(8, (18, 36))
    n = geom.grid.npix
    terrain = 4000.0 * np.abs(geom.grid.world_xyz[:, 0])
    u, v, u_eff, _ = rust.solve_seasonal_winds_rs(
        0,
        np.full((1, n), 101300.0),
        geom.grid.world_xyz[:, 2].copy(),
        np.full(n, 0.0014),
        np.ones(n),
        np.zeros(n),
        np.full(n, 1.8),
        terrain,
        terrain.copy(),
        geom.grid.neighbours,
        geom.grid.neighbour_valid,
        geom.grid.neighbour_dx_m,
        geom.grid.neighbour_dy_m,
        geom.grid.gradient_inv,
        7.2921e-5,
        density,
        False,
    )
    np.testing.assert_array_equal(u, 0.0)
    np.testing.assert_array_equal(v, 0.0)
    np.testing.assert_allclose(u_eff, 1.8)


def test_earth_path_keeps_the_seven_step_drag_solve():
    # With no ocean spectral gain the legacy solve ends above 1e-12; Earth keeps it (#1287).
    geom = climate_wind.build_wind_geometry(32, (18, 36))

    def residual(atmosphere):
        return climate_wind.compute_seasonal_winds(
            np.zeros(geom.grid.npix), geom.grid.world_xyz[:, 0] > 0, 0.0,
            geometry=geom, ocean_spectral_gain=0.0, atmosphere=atmosphere,
        ).seasons[0].max_force_residual

    legacy = residual(None)
    assert legacy > 1e-11
    assert residual(planet.hydrostatic_atmosphere(1.01325, 9.81)) == legacy
    assert residual(planet.hydrostatic_atmosphere(2.0, 9.81)) <= 1e-12
