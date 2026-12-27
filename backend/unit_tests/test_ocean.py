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


_KAPPA = 1.0e-3  # large so a few weeks give a measurable exchange
_H = 60.0


def _exchange_mesh(depth_m=300.0, nside: int = 4):
    grid = healpix_grid.build(nside)
    return ocean.build_ocean_mesh(nside, np.ones(grid.npix, dtype=bool), default_depth_m=depth_m)


def _exchange_params(**overrides) -> ocean.OceanParams:
    """Pure exchange: no radiation, upwelling or lateral diffusion."""
    base = {"diffusivity_sst_m2_s": 0.0, "sst_relax_timescale_s": 0.0, "upwelling_coeff": 0.0,
            "mixed_layer_depth_m": _H, "tidal_diffusivity_m2_s": _KAPPA}
    return ocean.OceanParams(**{**base, **overrides})


def _exchange_solver(mesh, params, *, deep=None, eq=None, sst=None):
    solver = ocean.create_ocean_solver(mesh, params)
    n = mesh.n_wet
    solver.set_sst_eq(np.full(n, 100.0) if eq is None else eq)  # warm: tidal source == deep
    solver.set_deep_temp(np.linspace(-1.0, 6.0, n) if deep is None else deep)
    solver.set_sst(np.linspace(8.0, 28.0, n) if sst is None else sst)
    return solver


def test_tidal_exchange_matches_the_exponential_law_and_closes_its_ledger():
    mesh = _exchange_mesh()
    solver = _exchange_solver(mesh, _exchange_params())
    deep = solver.get_deep_temp()
    start = ocean.read_state(solver).sst_c
    contrast0 = start - deep
    variance = [np.average(contrast0**2, weights=mesh.area_m2)]
    for _ in range(4):
        solver.step(10, 86_400.0)
        sst = ocean.read_state(solver).sst_c
        variance.append(np.average((sst - deep) ** 2, weights=mesh.area_m2))
    elapsed = 40 * 86_400.0
    decay = np.exp(-_KAPPA * elapsed / _H**2)
    np.testing.assert_allclose(sst, deep + contrast0 * decay, rtol=0, atol=1e-10)
    # Variance about the fixed source decays as exp(-2 kappa t / h^2), monotonically.
    assert np.all(np.diff(variance) < 0.0)
    assert variance[-1] / variance[0] == pytest.approx(decay**2, rel=1e-10)
    # Ledger: per column and globally, against an independent analytic value.
    ledger = solver.get_tidal_deep_exchange()
    expected = mesh.area_m2 * _H * contrast0 * (1.0 - decay)
    np.testing.assert_allclose(ledger, expected, rtol=1e-12)
    np.testing.assert_allclose(ledger, mesh.area_m2 * _H * (start - sst), rtol=1e-12)
    assert solver.tidal_deep_exchange_integral() == pytest.approx(expected.sum(), rel=1e-12)


def test_tidal_exchange_is_independent_of_step_subdivision():
    mesh = _exchange_mesh()
    results = []
    for n_steps in (1, 7, 40):
        solver = _exchange_solver(mesh, _exchange_params())
        solver.step(n_steps, 40 * 86_400.0 / n_steps)
        results.append((ocean.read_state(solver).sst_c, solver.get_tidal_deep_exchange()))
    for sst, ledger in results[1:]:
        np.testing.assert_allclose(sst, results[0][0], rtol=1e-12)
        np.testing.assert_allclose(ledger, results[0][1], rtol=1e-12)


def test_tidal_exchange_never_heats_above_equilibrium():
    """A -1.8 C deep floor under a colder equilibrium must not warm the sea (#1288)."""
    mesh = _exchange_mesh()
    n = mesh.n_wet
    eq = np.linspace(-20.0, -5.0, n)
    solver = _exchange_solver(mesh, _exchange_params(), deep=np.full(n, -1.8), eq=eq, sst=eq)
    solver.step(20, 86_400.0)
    np.testing.assert_array_equal(ocean.read_state(solver).sst_c, eq)
    assert solver.tidal_deep_exchange_integral() == 0.0
    # Warm and cold surfaces relax toward the source without overshooting it.
    sst = np.where(np.arange(n) % 2 == 0, 30.0, -25.0)
    solver = _exchange_solver(mesh, _exchange_params(tidal_diffusivity_m2_s=1.0), deep=np.full(n, 4.0),
                              sst=sst)
    solver.step(3, 86_400.0 * 30)
    out = ocean.read_state(solver).sst_c
    assert np.all(out >= np.minimum(sst, 4.0) - 1e-12) and np.all(out <= np.maximum(sst, 4.0) + 1e-12)


def test_tidal_zero_coefficient_and_disabled_sst_leave_no_trace():
    mesh = _exchange_mesh()
    off = _exchange_solver(mesh, _exchange_params(tidal_diffusivity_m2_s=0.0))
    off.step(5, 86_400.0)
    start = np.linspace(8.0, 28.0, mesh.n_wet)
    np.testing.assert_array_equal(ocean.read_state(off).sst_c, start)
    np.testing.assert_array_equal(off.get_tidal_deep_exchange(), np.zeros(mesh.n_wet))
    assert off.tidal_deep_exchange_integral() == 0.0
    frozen = _exchange_solver(mesh, _exchange_params(advect_sst=False))
    frozen.step(5, 86_400.0)
    np.testing.assert_array_equal(ocean.read_state(frozen).sst_c, start)
    assert frozen.tidal_deep_exchange_integral() == 0.0


@pytest.mark.parametrize(("depth", "kwargs", "eligible"), [
    (119.999, {}, False), (120.0, {}, True), (120.001, {}, True),
    (np.nan, {}, False), (np.nan, {"min_depth_m": 150.0}, True),
    (5.0, {"min_depth_m": 120.0}, True),
    (2.0, {"mixed_layer_depth_m": 0.5, "min_depth_m": 1.0}, True),  # layer clamps to 1 m
    (1.9, {"mixed_layer_depth_m": 0.5, "min_depth_m": 1.0}, False),
])
def test_tidal_eligibility_uses_the_normalised_depth_and_layer(depth, kwargs, eligible):
    mesh = _exchange_mesh(depth_m=depth)
    solver = _exchange_solver(mesh, _exchange_params(**kwargs))
    assert np.all(solver.get_tidal_eligible_mask() == eligible)
    solver.step(2, 86_400.0)
    assert (solver.tidal_deep_exchange_integral() > 0.0) is eligible


def test_tidal_and_upwelling_share_the_prescribed_source_without_changing_currents():
    nside = 8
    mask = _hemispheric_basin_mask(nside, -90.0, 30.0, -50.0, 60.0)
    mesh = ocean.build_ocean_mesh(nside, mask, default_depth_m=300.0)
    lat = mesh.lat_rad
    wind_e = -10.0 * np.cos(3.0 * lat)
    wind_n = np.zeros(mesh.n_wet)
    eq = 2.0 + 26.0 * np.cos(lat) ** 2
    deep = eq - 8.0 * np.cos(lat)
    common = {"gravity_m_s2": 0.04, "ekman_surface_coeff": 0.02, "upwelling_coeff": 5.0,
              "sst_relax_timescale_s": 120.0 * 86_400.0}
    solvers = []
    for kappa in (0.0, _KAPPA):
        solver = ocean.create_ocean_solver(mesh, ocean.OceanParams(tidal_diffusivity_m2_s=kappa, **common))
        solver.set_wind_cells(wind_e, wind_n)
        solver.set_sst_eq(eq)
        solver.set_deep_temp(deep)
        solver.set_sst(eq)
        solvers.append(solver)
    off, on = solvers
    dt_s = off.max_stable_dt(0.35)
    assert on.max_stable_dt(0.35) == dt_s
    off.step(1, dt_s)
    on.step(1, dt_s)
    a, b = ocean.read_state(off), ocean.read_state(on)
    assert np.any(a.upwelling_m_s > 0.0)  # upwelling was really exercised
    weight = -np.expm1(-_KAPPA * dt_s / _H**2)
    source = np.minimum(deep, eq)
    np.testing.assert_allclose(b.sst_c, a.sst_c - weight * (a.sst_c - source), rtol=0, atol=1e-12)
    np.testing.assert_allclose(on.get_tidal_deep_exchange(), mesh.area_m2 * _H * (a.sst_c - b.sst_c),
                               rtol=1e-9, atol=1e-3)
    for _ in range(5):
        off.step(1, dt_s)
        on.step(1, dt_s)
    a, b = ocean.read_state(off), ocean.read_state(on)
    for field in ("eta_m", "u_n", "u_east", "u_north", "divergence_s", "upwelling_m_s"):
        np.testing.assert_array_equal(getattr(a, field), getattr(b, field))
    np.testing.assert_array_equal(on.get_deep_temp(), deep)  # tides never write the source


def test_tidal_diffusivity_is_validated_and_accessors_return_copies():
    mesh = _exchange_mesh()
    for bad in (-1.0, float("nan"), float("inf")):
        with pytest.raises(ValueError):
            ocean.create_ocean_solver(mesh, _exchange_params(tidal_diffusivity_m2_s=bad))
    solver = _exchange_solver(mesh, _exchange_params())
    solver.step(1, 86_400.0)
    before = solver.tidal_deep_exchange_integral()
    for getter in (solver.get_tidal_deep_exchange, solver.get_deep_temp):
        array = getter()
        array[:] = -999.0
        assert not np.any(getter() == -999.0)
    assert solver.tidal_deep_exchange_integral() == before


def test_forced_tidal_column_keeps_a_sustained_response_that_grows_with_mixing():
    """#1288 B1: with radiation on, cooling must persist and be monotonic, not fade to zero."""
    mesh = _exchange_mesh(nside=2)
    n = mesh.n_wet
    relax_s, dt_s = 120.0 * 86_400.0, 10.0 * 86_400.0
    by_kappa = []
    for kappa in (4.0e-5, 1.0e-4, 1.7e-4):
        solver = _exchange_solver(mesh, _exchange_params(tidal_diffusivity_m2_s=kappa,
                                                         sst_relax_timescale_s=relax_s),
                                  deep=np.full(n, 16.0), eq=np.full(n, 25.0), sst=np.full(n, 25.0))
        expected, cooling = 25.0, []
        for days in range(10, 721, 10):
            solver.step(1, dt_s)
            relaxed = (expected + dt_s / relax_s * 25.0) / (1.0 + dt_s / relax_s)
            expected = 16.0 + (relaxed - 16.0) * np.exp(-kappa * dt_s / _H**2)
            if days in (180, 360, 720):
                sst = ocean.read_state(solver).sst_c
                np.testing.assert_allclose(sst, expected, rtol=1e-12)
                cooling.append(25.0 - sst[0])
        assert 0.0 < cooling[0] <= cooling[1] <= cooling[2]
        by_kappa.append(cooling)
    assert np.all(np.diff(np.array(by_kappa), axis=0) > 0.0)  # more mixing, more cooling, always


def test_tidal_exchange_uses_the_substep_length_when_transport_subcycles():
    """Strong lateral diffusion forces SST substeps; the weight must use their length (#1288)."""
    mesh = _exchange_mesh()
    n = mesh.n_wet
    dt_s = 10 * 86_400.0
    params = _exchange_params(diffusivity_sst_m2_s=2.0e7)
    cell_area = mesh.area_m2[0]
    assert params.diffusivity_sst_m2_s * 4 * dt_s / cell_area > 0.45  # more than one substep
    solver = _exchange_solver(mesh, params, deep=np.full(n, 4.0), sst=np.full(n, 20.0))
    solver.step(1, dt_s)  # uniform SST: diffusion moves nothing, so only the tide acts
    np.testing.assert_allclose(ocean.read_state(solver).sst_c, 4.0 + 16.0 * np.exp(-_KAPPA * dt_s / _H**2),
                               rtol=1e-12)


def test_tidal_ledger_books_only_heat_that_actually_left_the_surface():
    """A transfer too small to move the SST must not accumulate in the ledger (#1288)."""
    mesh = _exchange_mesh()
    n = mesh.n_wet
    solver = _exchange_solver(mesh, _exchange_params(tidal_diffusivity_m2_s=1.736265452398161e-16),
                              deep=np.full(n, 11.0), sst=np.full(n, 20.0))
    solver.step(500, 3600.0)
    np.testing.assert_array_equal(ocean.read_state(solver).sst_c, np.full(n, 20.0))
    assert solver.tidal_deep_exchange_integral() == 0.0


def test_tidal_min_depth_moves_the_eligibility_threshold():
    mesh = _exchange_mesh(depth_m=100.0)
    for minimum, eligible in ((0.0, False), (90.0, True), (150.0, False)):
        solver = _exchange_solver(mesh, _exchange_params(tidal_min_depth_m=minimum))
        assert np.all(solver.get_tidal_eligible_mask() == eligible)
    with pytest.raises(ValueError):
        _exchange_solver(mesh, _exchange_params(tidal_min_depth_m=-1.0))
