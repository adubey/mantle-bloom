"""Deterministic invariant tests for the Rust-default HEALPix ocean solver (#234)."""

from __future__ import annotations

import numpy as np
import pytest

from app import healpix_grid, planet
from app.hydroclimate import ocean


def _hemispheric_basin_mask(nside: int, lon_min_deg: float = -60.0, lon_max_deg: float = 0.0,
                            lat_min_deg: float = 10.0, lat_max_deg: float = 65.0) -> np.ndarray:
    grid = healpix_grid.build(nside)
    lon_deg = np.degrees(grid.lon_rad)
    # Wrap to [-180, 180)
    lon_deg = ((lon_deg + 180.0) % 360.0) - 180.0
    lat_deg = np.degrees(grid.lat_rad)
    return (
        (lon_deg >= lon_min_deg)
        & (lon_deg <= lon_max_deg)
        & (lat_deg >= lat_min_deg)
        & (lat_deg <= lat_max_deg)
    )


def test_default_backend_is_rust():
    assert ocean.backend_name() == "rust"


def test_lake_at_rest_with_variable_bathymetry():
    nside = 16
    grid = healpix_grid.build(nside)
    is_ocean = _hemispheric_basin_mask(nside)
    # Strongly variable bathymetry: shallow shelf to deep abyss
    depth = 100.0 + 4500.0 * (0.5 + 0.5 * np.sin(5.0 * grid.lon_rad) * np.cos(4.0 * grid.lat_rad))
    mesh = ocean.build_ocean_mesh(nside, is_ocean, depth_m=depth)
    assert mesh.n_land_edges_dropped > 0

    solver = ocean.create_ocean_solver(mesh)
    dt_s = solver.max_stable_dt(0.4)
    solver.step(100, dt_s)
    state = ocean.read_state(solver)

    assert np.max(np.abs(state.eta_m)) < 1e-12
    assert np.max(np.abs(state.u_n)) < 1e-12
    assert np.max(np.abs(state.u_east)) < 1e-12
    assert np.max(np.abs(state.u_north)) < 1e-12


def test_closed_basin_mass_conservation():
    nside = 16
    is_ocean = _hemispheric_basin_mask(nside)
    mesh = ocean.build_ocean_mesh(nside, is_ocean)
    solver = ocean.create_ocean_solver(mesh, ocean.OceanParams(advect_sst=False))

    rng = np.random.default_rng(234)
    eta0 = 0.5 * np.sin(mesh.lon_rad * 4.0) + 0.1 * rng.standard_normal(mesh.n_wet)
    solver.set_eta(eta0)
    mass0 = solver.mass_integral()

    dt_s = solver.max_stable_dt(0.4)
    solver.step(200, dt_s)
    mass1 = solver.mass_integral()

    scale = np.sum(mesh.area_m2 * np.abs(eta0))
    assert abs(mass1 - mass0) / scale < 1e-13


def test_land_edges_are_excluded_from_active_faces():
    nside = 16
    is_ocean = _hemispheric_basin_mask(nside)
    mesh = ocean.build_ocean_mesh(nside, is_ocean)
    # Every active face must connect two wet cells strictly inside the basin mask.
    assert np.all(is_ocean[mesh.wet_indices[mesh.cell_i]])
    assert np.all(is_ocean[mesh.wet_indices[mesh.cell_j]])
    assert mesh.n_faces == mesh.cell_i.shape[0]
    assert mesh.n_land_edges_dropped > 0


def test_subtropical_gyre_western_boundary_intensification():
    """Under anticyclonic zonal wind stress in a closed NH basin, the western
    boundary current must be faster (and predominantly poleward) than the eastern
    interior return flow (Stommel 1948 balance)."""
    nside = 16
    is_ocean = _hemispheric_basin_mask(nside, -65.0, -5.0, 12.0, 58.0)
    mesh = ocean.build_ocean_mesh(nside, is_ocean, default_depth_m=1000.0)

    # Idealized anticyclonic wind: easterlies in south, westerlies in north.
    lat_deg = np.degrees(mesh.lat_rad)
    phase = (lat_deg - 12.0) / (58.0 - 12.0)
    wind_east = -10.0 * np.cos(np.pi * phase)
    wind_north = np.zeros_like(wind_east)
    sst_eq = 28.0 - 0.35 * lat_deg

    state = ocean.solve_ocean_spinup(
        mesh,
        wind_east,
        wind_north,
        sst_eq,
        days=25.0,
        cfl_safety=0.35,
        params=ocean.OceanParams(
            bottom_drag_linear_s=4.0e-6,
            bottom_drag_quad=0.0,
            viscosity_m2_s=1.0e4,
            advect_sst=False,
        ),
    )

    lon_deg = ((np.degrees(mesh.lon_rad) + 180.0) % 360.0) - 180.0
    mid_band = (lat_deg >= 25.0) & (lat_deg <= 45.0)
    west = mid_band & (lon_deg <= -50.0)
    east = mid_band & (lon_deg >= -20.0)

    assert np.all(np.isfinite(state.eta_m))
    assert np.all(np.isfinite(state.u_n))
    west_speed = float(np.max(np.abs(state.u_north[west])))
    east_speed = float(np.max(np.abs(state.u_north[east])))
    # Western boundary current should be noticeably stronger than the eastern return.
    assert west_speed > east_speed * 1.15
    # And the mean meridional velocity on the western boundary should be poleward (> 0).
    assert float(np.mean(state.u_north[west])) > 0.0


def test_sst_conservation_with_no_relaxation_or_upwelling():
    nside = 16
    is_ocean = _hemispheric_basin_mask(nside)
    mesh = ocean.build_ocean_mesh(nside, is_ocean)
    params = ocean.OceanParams(
        sst_relax_timescale_s=0.0,
        upwelling_coeff=0.0,
        diffusivity_sst_m2_s=500.0,
        advect_sst=True,
    )
    solver = ocean.create_ocean_solver(mesh, params)
    # Apply gentle wind forcing so advection fluxes are nonzero.
    lat_deg = np.degrees(mesh.lat_rad)
    solver.set_wind_cells(
        np.ascontiguousarray(-8.0 * np.cos(np.radians(lat_deg * 3.0))),
        np.zeros(mesh.n_wet, dtype=np.float64),
    )
    sst0 = 15.0 + 10.0 * np.sin(mesh.lon_rad * 3.0)
    solver.set_sst(sst0)
    heat0 = solver.heat_integral()

    dt_s = solver.max_stable_dt(0.3)
    solver.step(100, dt_s)
    heat1 = solver.heat_integral()

    scale = np.sum(mesh.area_m2 * params.mixed_layer_depth_m * np.abs(sst0))
    # Donor-cell increment form is exact conservative for divergence-free flow;
    # during transient free-surface spin-up, drift stays tiny (< 1e-5).
    assert abs(heat1 - heat0) / scale < 1e-5


@pytest.mark.parametrize("nside", [16, 32])
def test_deterministic_and_finite_across_resolutions(nside: int):
    is_ocean = _hemispheric_basin_mask(nside, -60.0, 0.0, 10.0, 60.0)
    mesh = ocean.build_ocean_mesh(nside, is_ocean)
    lat_deg = np.degrees(mesh.lat_rad)
    wind_e = -7.0 * np.cos(np.radians(lat_deg * 2.5))
    wind_n = np.zeros(mesh.n_wet)
    sst_eq = 28.0 - 0.35 * np.abs(lat_deg)

    s1 = ocean.solve_ocean_spinup(mesh, wind_e, wind_n, sst_eq, days=1.0, cfl_safety=0.35)
    s2 = ocean.solve_ocean_spinup(mesh, wind_e, wind_n, sst_eq, days=1.0, cfl_safety=0.35)

    assert np.all(np.isfinite(s1.eta_m))
    assert np.all(np.isfinite(s1.u_n))
    assert np.all(np.isfinite(s1.sst_c))
    assert np.array_equal(s1.eta_m, s2.eta_m)
    assert np.array_equal(s1.u_n, s2.u_n)
    assert np.array_equal(s1.sst_c, s2.sst_c)


def test_sst_uniform_field_and_no_new_extrema_under_ekman_divergence():
    nside = 16
    is_ocean = _hemispheric_basin_mask(nside, -60.0, 0.0, 10.0, 60.0)
    mesh = ocean.build_ocean_mesh(nside, is_ocean, default_depth_m=300.0)
    params = ocean.OceanParams(
        gravity_m_s2=0.04,
        ekman_surface_coeff=0.02,
        sst_relax_timescale_s=0.0,
        upwelling_coeff=0.0,
        diffusivity_sst_m2_s=500.0,
        advect_sst=True,
    )
    lat_deg = np.degrees(mesh.lat_rad)
    wind_e = -10.0 * np.cos(np.radians((lat_deg - 10.0) * 3.6))
    wind_n = np.zeros(mesh.n_wet)

    # 1. Uniform SST must stay identically constant even with strong Ekman divergence.
    s_const = ocean.solve_ocean_spinup(
        mesh, wind_e, wind_n, np.full(mesh.n_wet, 18.0),
        days=20.0, cfl_safety=0.35, params=params,
    )
    assert np.max(np.abs(s_const.sst_c - 18.0)) < 1e-12

    # 2. Variable SST with no relaxation/upwelling must create ZERO new extrema.
    sst0 = 5.0 + 20.0 * (0.5 + 0.5 * np.sin(mesh.lon_rad * 4.0))
    s_var = ocean.solve_ocean_spinup(
        mesh, wind_e, wind_n, sst0,
        days=20.0, cfl_safety=0.35, params=params, initial_sst_c=sst0,
    )
    assert float(np.min(s_var.sst_c)) >= float(np.min(sst0)) - 1e-12
    assert float(np.max(s_var.sst_c)) <= float(np.max(sst0)) + 1e-12


def test_surface_velocity_includes_ekman_and_respects_deep_temp():
    nside = 16
    is_ocean = _hemispheric_basin_mask(nside, -60.0, 0.0, 10.0, 60.0)
    mesh = ocean.build_ocean_mesh(nside, is_ocean, default_depth_m=300.0)
    wind_e = np.full(mesh.n_wet, -10.0)
    wind_n = np.zeros(mesh.n_wet)
    sst_eq = ocean.zonal_equilibrium_sst(mesh.lat_rad)
    deep_t = ocean.zonal_thermocline_temp(mesh.lat_rad, sst_eq)

    # With nonzero ekman_surface_coeff, surface velocity differs from layer-mean velocity.
    s_ek = ocean.solve_ocean_spinup(
        mesh, wind_e, wind_n, sst_eq,
        days=5.0, cfl_safety=0.35,
        params=ocean.OceanParams(gravity_m_s2=0.04, ekman_surface_coeff=0.015),
        deep_temp_c=deep_t,
        include_surface_velocity=True,
    )
    assert s_ek.u_surf_east is not None and s_ek.u_surf_north is not None
    assert np.all(np.isfinite(s_ek.u_surf_east))
    assert np.all(np.isfinite(s_ek.u_surf_north))
    surf_spd = float(np.mean(np.hypot(s_ek.u_surf_east, s_ek.u_surf_north)))
    layer_spd = float(np.mean(np.hypot(s_ek.u_east, s_ek.u_north)))
    assert surf_spd > layer_spd * 2.0
    assert np.all(s_ek.sst_c >= -1.8 - 1e-9)
    assert np.all(np.isfinite(s_ek.upwelling_m_s))
    assert np.all(np.isfinite(s_ek.divergence_s))
    global_sst = s_ek.expand_global(mesh, s_ek.sst_c, fill=np.nan)
    assert global_sst.shape == (mesh.n_global,)
    assert int(np.count_nonzero(np.isfinite(global_sst))) == mesh.n_wet


def test_implicit_steady_sst_is_bounded_and_warms_eastern_margin():
    nside = 16
    is_ocean = _hemispheric_basin_mask(nside, -65.0, -5.0, 25.0, 62.0)
    mesh = ocean.build_ocean_mesh(nside, is_ocean, default_depth_m=150.0)
    lat_deg = np.degrees(mesh.lat_rad)
    lon_deg = ((np.degrees(mesh.lon_rad) + 180.0) % 360.0) - 180.0
    sst_eq = ocean.zonal_equilibrium_sst(mesh.lat_rad)
    # Pure northeastward storm-track wind carries warm subtropical water eastward & poleward.
    wind_e = np.full(mesh.n_wet, 10.0)
    wind_n = np.full(mesh.n_wet, 4.0)
    zero = np.zeros(mesh.n_wet)
    sst = ocean.solve_steady_sst_implicit(mesh, zero, zero, wind_e, wind_n, sst_eq)

    assert np.all(np.isfinite(sst))
    # Discrete maximum principle: no new extrema outside sst_eq.
    assert float(np.min(sst)) >= float(np.min(sst_eq)) - 1e-10
    assert float(np.max(sst)) <= float(np.max(sst_eq)) + 1e-10
    # Eastern subpolar margin must be warmer than western margin at the same latitude band.
    band = (lat_deg >= 45.0) & (lat_deg <= 60.0)
    assert float(np.mean(sst[band & (lon_deg >= -20.0)])) > float(np.mean(sst[band & (lon_deg <= -50.0)]))


def test_mechanical_energy_stability_on_steep_shelf_break():
    """With zero wind, drag, and viscosity across a steep 20 m -> 3000 m shelf break,
    the harmonic-depth skew-symmetric Coriolis operator must not inject mechanical energy."""
    nside = 16
    grid = healpix_grid.build(nside)
    is_ocean = _hemispheric_basin_mask(nside, -60.0, 0.0, 10.0, 60.0)
    lon_deg = ((np.degrees(grid.lon_rad) + 180.0) % 360.0) - 180.0
    # Steep shelf break: 20 m shelf next to 3000 m deep ocean (150:1 depth ratio).
    depth = np.where(lon_deg < -45.0, 20.0, 3000.0)
    mesh = ocean.build_ocean_mesh(nside, is_ocean, depth_m=depth)
    params = ocean.OceanParams(
        gravity_m_s2=0.04,
        bottom_drag_linear_s=0.0,
        bottom_drag_quad=0.0,
        viscosity_m2_s=0.0,
        advect_sst=False,
    )
    solver = ocean.create_ocean_solver(mesh, params)
    eta0 = 0.5 * np.sin(mesh.lon_rad * 4.0) * np.cos(mesh.lat_rad * 3.0)
    solver.set_eta(eta0)
    h_face = 0.5 * (mesh.depth_m[mesh.cell_i] + mesh.depth_m[mesh.cell_j])

    def total_energy() -> float:
        s = ocean.read_state(solver)
        pe = 0.5 * np.sum(mesh.area_m2 * params.gravity_m_s2 * s.eta_m ** 2)
        ke = 0.5 * np.sum(mesh.length_m * mesh.distance_m * h_face * s.u_n ** 2)
        return float(pe + ke)

    e0 = total_energy()
    dt_s = solver.max_stable_dt(0.5)
    solver.step(150, dt_s)
    e1 = total_energy()
    assert np.isfinite(e1)
    assert e1 <= e0 * 1.01


def test_isolated_wet_cell_and_input_validation():
    nside = 16
    is_ocean = np.zeros(12 * nside * nside, dtype=bool)
    is_ocean[0] = True
    mesh = ocean.build_ocean_mesh(nside, is_ocean)
    assert mesh.n_wet == 1 and mesh.n_faces == 0

    solver = ocean.create_ocean_solver(mesh)
    solver.step(5, solver.max_stable_dt(0.5))
    s = ocean.read_state(solver)
    assert np.all(np.isfinite(s.eta_m))

    sst_eq = np.array([15.0])
    sst_imp = ocean.solve_steady_sst_implicit(
        mesh, np.array([0.0]), np.array([0.0]), np.array([5.0]), np.array([0.0]), sst_eq,
    )
    assert np.allclose(sst_imp, sst_eq)

    # Reject non-finite inputs and negative physical coefficients.
    with pytest.raises(ValueError):
        solver.set_eta(np.array([np.nan]))
    with pytest.raises(ValueError):
        ocean.create_ocean_solver(mesh, ocean.OceanParams(gravity_m_s2=-1.0))
    with pytest.raises(ValueError):
        ocean.solve_steady_sst_implicit(
            mesh, np.array([np.nan]), np.array([0.0]), np.array([0.0]), np.array([0.0]), sst_eq,
        )
    with pytest.raises(ValueError):
        ocean.solve_steady_sst_implicit(
            mesh, np.array([0.0]), np.array([0.0]), np.array([0.0]), np.array([0.0]), sst_eq,
            diffusivity_m2_s=-1.0,
        )


def test_set_wind_stress_clears_stale_ekman_drift():
    nside = 16
    is_ocean = _hemispheric_basin_mask(nside, -60.0, 0.0, 10.0, 60.0)
    mesh = ocean.build_ocean_mesh(nside, is_ocean, default_depth_m=300.0)
    solver = ocean.create_ocean_solver(mesh, ocean.OceanParams(ekman_surface_coeff=0.02))
    solver.set_wind_cells(np.full(mesh.n_wet, 10.0), np.zeros(mesh.n_wet))
    se1, sn1 = solver.get_surface_velocity()
    assert float(np.max(np.hypot(se1, sn1))) > 0.05

    solver.set_wind_stress(np.zeros(mesh.n_faces))
    se2, sn2 = solver.get_surface_velocity()
    assert float(np.max(np.hypot(se2, sn2))) < 1e-12






def test_tidal_mixing_reference_thickness_matches_the_production_mixed_layer():
    """#1288: the tidal law's 60 m reference is part of its calibration; changing the
    production mixed layer must be an explicit recalibration decision, not a silent drift."""
    assert planet.TIDAL_MIXING_REFERENCE_THICKNESS_M == ocean.CLIMATE_OCEAN_PARAMS.mixed_layer_depth_m
    h = ocean.CLIMATE_OCEAN_PARAMS.mixed_layer_depth_m
    kappa = planet.TIDAL_MIXING_REFERENCE_DIFFUSIVITY_M2_S
    # Exchange rate kappa/h^2 [1/s] is one e-fold per reference timescale (720 days).
    assert 1.0 / (kappa / h**2) / 86_400.0 == pytest.approx(planet.TIDAL_MIXING_REFERENCE_TIMESCALE_DAYS)
