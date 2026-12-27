"""RFC 0022 S1 and S3 conservation and solver contracts (#1088)."""
from pathlib import Path

import numpy as np
import pytest
from scipy.sparse import coo_matrix

from app.healpix_faces import build_transport_faces, face_normal_wind
from app.healpix_grid import build
from app import planet
from app.hydroclimate import lfpm


@pytest.mark.parametrize("nside,max_krylov,tier,ledger_limit", [(2, 300, "S1", 1e-12),
    (4, 300, "S1", 1e-12), (4, 1, "S3", 1e-8)])
def test_spherical_solve_closes_water_ledger(nside, max_krylov, tier, ledger_limit):
    grid = build(nside)
    faces = build_transport_faces(nside)
    xyz = grid.world_xyz
    velocity = np.cross([2.0, 6.0, -3.0], xyz)
    wind = face_normal_wind(faces, xyz, grid.east, grid.north,
                            np.sum(velocity * grid.east, axis=1), np.sum(velocity * grid.north, axis=1))
    polar_or_exceptional = (abs(xyz[:, 2]) > 0.9) | (~grid.neighbour_valid).any(axis=1)
    assert np.any(polar_or_exceptional)
    # Include calm edges, a saturated wet cell and heterogeneous positive and zero sources.
    wind[::3] = 0
    rate = np.where(xyz[:, 0] > 0.1, 3e-6, 0.0)
    saturation = np.where(xyz[:, 2] > 0.7, 0.0, 32.0)
    inputs = dict(beta=6 + 4 * xyz[:, 2], tau_c_s=1500, tau_f_s=1900,
                  evaporation_kg_m2_s=np.where(polar_or_exceptional, 3e-5, 0.0),
                  recycling=np.clip(0.25 * (1 + xyz[:, 1]), 0, 0.5),
                  evap_rate_s=rate, saturation_kg_m2=saturation)
    result = lfpm.solve_lfpm(faces, wind, 1.2e5, max_krylov=max_krylov, **inputs)
    assert result.solver_tier == tier
    assert result.water.relative_ledger_residual < ledger_limit
    assert result.relative_linear_residual < (1e-12 if tier == "S1" else 1e-8)
    assert (result.krylov_steps > 0) and (result.relaxation_sweeps > 0) == (tier == "S3")
    for field in (result.water.vapor_kg_m2, result.water.cloud_kg_m2, result.water.effective_precipitation_kg_m2_s):
        assert np.all(field >= 0)


@pytest.mark.parametrize("region", ["longitude_wrap", "north_pole", "south_pole"])
def test_lfpm_transports_across_shared_healpix_faces(region):
    grid = build(4)
    faces = build_transport_faces(grid.nside)
    i, j = faces.cell_i, faces.cell_j
    wraps = np.abs(grid.lon_rad[i] - grid.lon_rad[j]) > np.pi
    pixels_per_face = grid.nside**2
    crosses_base_face = i // pixels_per_face != j // pixels_per_face
    cut = {
        "longitude_wrap": wraps & (np.abs(faces.midpoint_xyz[:, 2]) < 0.5),
        "north_pole": (faces.midpoint_xyz[:, 2] > 0.97) & crosses_base_face,
        "south_pole": (faces.midpoint_xyz[:, 2] < -0.97) & crosses_base_face,
    }[region]
    edge = np.flatnonzero(cut)[0]
    wind = np.zeros(len(i))
    wind[edge] = 15.0
    source = np.zeros(grid.npix)
    source[i[edge]] = 3e-5
    inputs = dict(beta=6.0, tau_c_s=1500.0, tau_f_s=1900.0, evaporation_kg_m2_s=source)

    native = lfpm.solve_lfpm(faces, wind, 0.0, coarse_start=False, **inputs).water
    rain = native.effective_precipitation_kg_m2_s
    assert rain[j[edge]] > 0.0
    assert np.count_nonzero(rain) == 2
    assert rain.sum() == pytest.approx(source.sum(), rel=1e-12, abs=0.0)


def test_native_zero_source_and_saturated_cell():
    faces = build_transport_faces(1)
    zero = lfpm.solve_lfpm(faces, 0, 0, 4, 1500, 1500)
    np.testing.assert_array_equal(zero.water.vapor_kg_m2, 0)
    np.testing.assert_array_equal(zero.water.cloud_kg_m2, 0)
    np.testing.assert_array_equal(zero.water.effective_precipitation_kg_m2_s, 0)
    result = lfpm.solve_lfpm(faces, 0, 0, 4, 1500, 1500, 1e-5,
                             evap_rate_s=1e-4, saturation_kg_m2=1e-3)
    assert result.water.iterations == 2
    assert np.all(result.water.vapor_kg_m2 > 1e-3)
    np.testing.assert_allclose(result.water.evaporation_kg_m2_s, 1e-5)
    assert result.water.relative_ledger_residual < 1e-12


def test_dual_transport_conserves_flux_and_closes_the_water_ledger(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "bin" / "debug"))
    from rfc0022_dual_transport import balance, outward, prepare

    grid = build(4)
    faces = build_transport_faces(4)
    graph = prepare(grid, faces)
    assert graph.two_face_count > 0
    x, _, z = grid.world_xyz.T
    coefficients = graph.rates(4 * z, -2 * x, 1e5 + 3e4 * x)
    i, j = graph.pairs.T
    out, backwards = coefficients.T
    n = int(grid.npix)
    matrix = coo_matrix((np.r_[out, -backwards, -out, backwards],
                         (np.r_[i, i, j, j], np.r_[i, j, i, j])), shape=(n, n)).tocsr()
    transfers = balance(n, graph.pairs, coefficients, 2 + x)
    np.testing.assert_allclose(transfers, matrix @ (2 + x), atol=1e-16)
    assert abs(np.sum(transfers)) < 1e-16
    link_flux = out * (2 + x[i]) - backwards * (2 + x[j])
    physical = outward(n, np.column_stack((faces.cell_i, faces.cell_j)), graph.routes @ link_flux)
    np.testing.assert_allclose(physical, transfers, atol=1e-16)
    fields = dict(beta=8 + 5*x, tau_c_s=1500, tau_f_s=1500, recycling=0.1 + 0.1*x,
                  evap_rate_s=np.where(x < 0, 6e-6, 0.0), saturation_kg_m2=25 + 15*z)
    actual = lfpm.solve_lfpm_rates(n, graph.pairs, coefficients, **fields)
    assert actual.solver_tier == "S1"
    assert actual.water.relative_ledger_residual < 1e-12
    for field in ("vapor_kg_m2", "cloud_kg_m2", "effective_precipitation_kg_m2_s"):
        values = getattr(actual.water, field)
        assert np.all(values >= 0)


def test_unequal_transfers_and_positive_warm_start():
    faces = build_transport_faces(1)
    pairs = np.column_stack((faces.cell_i, faces.cell_j))
    i, j = pairs.T
    n = 12
    rates = 1e-5 * np.stack((1 + i % 3, 1 + j % 2, 1 + j % 5, 1 + i % 3), axis=-1)

    inputs = dict(beta=np.linspace(4, 15, n), tau_c_s=1500, tau_f_s=1200,
                  evaporation_kg_m2_s=np.linspace(0, 1e-4, n), recycling=0.25)
    result = lfpm.solve_lfpm_rates(n, pairs, rates, initial=np.full((n, 2), 1.0), **inputs)
    assert result.solver_tier == "S1"
    assert result.water.relative_ledger_residual < 1e-12


@pytest.mark.parametrize(
    "initial",
    [np.zeros((12, 1)), np.full((12, 2), np.nan), np.full((12, 2), -1.0)],
    ids=("wrong-shape", "nonfinite", "negative"),
)
def test_native_solver_rejects_malformed_warm_start(initial):
    faces = build_transport_faces(1)
    pairs = np.column_stack((faces.cell_i, faces.cell_j))
    rates = np.zeros((len(pairs), 2))
    with pytest.raises(ValueError, match="invalid LFPM warm start"):
        lfpm.solve_lfpm_rates(
            12, pairs, rates, beta=4.0, tau_c_s=1500.0, tau_f_s=1500.0, initial=initial,
        )


def test_coarse_humidity_start_keeps_nside_one_layer_boundary_without_paired_preconditioner():
    n = 24  # two nside-1 layers; coarse restriction must not join them
    solution = lfpm.solve_lfpm_humidity_rates(
        n,
        np.empty((0, 2), dtype=np.int64),
        np.empty((0, 4)),
        beta=np.full(n, 6.0),
        tau_c_s=1500.0,
        tau_f_s=1900.0,
        recycling=np.full(n, 0.1),
        evap_rate_s=np.zeros(n),
        saturation_kg_m2=np.full(n, 30.0),
        cloud_saturation_kg_m2=np.full(n, 24.0),
        evaporation_kg_m2_s=np.full(n, 1e-5),
        coarse_start=True,
        coarse_layer_size=12,
    )
    assert not solution.coarse_start_used
    assert solution.relative_linear_residual <= 1e-8
    assert solution.water.relative_ledger_residual < 1e-8

def test_signed_trial_is_explicit():
    pairs = np.array([[0, 1], [1, 2]], dtype=np.int64)
    rates = np.array([[5e-6, 5e-6], [-1e-6, 0]])
    params = dict(beta=10, tau_c_s=1500, tau_f_s=1500, evaporation_kg_m2_s=np.eye(12)[0] * 1e-5)
    with pytest.raises(ValueError, match="invalid LFPM face"):
        lfpm.solve_lfpm_rates(12, pairs, rates, **params)
    actual = lfpm.solve_lfpm_rates(12, pairs, rates, signed_trial=True, **params)
    assert actual.solver_tier == "signed_trial"
    assert actual.water.vapor_kg_m2[2] < 0


@pytest.mark.parametrize("recycling,accepted", [(0.5, True), (0.51, False)])
def test_native_recycling_bound_admits_every_evapotranspiration_share(recycling, accepted):
    """Recycling e / (1 + e) is at most 0.5 for any evapotranspiration share e up to 1 (#1211)."""
    faces = build_transport_faces(1)
    inputs = dict(beta=4, tau_c_s=1500, tau_f_s=1500, evaporation_kg_m2_s=1e-5, recycling=recycling)
    if accepted:
        result = lfpm.solve_lfpm(faces, 0, 1e5, **inputs)
        assert result.water.relative_ledger_residual < 1e-12
        np.testing.assert_allclose(result.water.effective_precipitation_kg_m2_s, 1e-5, rtol=1e-9)
    else:
        with pytest.raises(ValueError, match="invalid LFPM cell coefficients"):
            lfpm.solve_lfpm(faces, 0, 1e5, **inputs)


def test_saturation_column_guard_is_continuous_monotonic_and_finite():
    temps = np.array([-260.0, -200.0, 15.0, 89.999, 90.0, 150.0, 500.0])
    guarded = lfpm.saturation_column(temps)
    assert np.all(np.isfinite(guarded)) and np.all(guarded >= 0.0)
    assert guarded[0] == 0.0
    assert np.all(np.diff(guarded[1:]) >= 0.0)
    # Earth-default arithmetic is unchanged below the cap.
    t = 15.0
    e_sat = 610.94 * np.exp(17.625 * t / (t + 243.04))
    assert guarded[2] == pytest.approx((1.2 * 2000.0) * 0.622 * e_sat / (101325.0 - 0.378 * e_sat))


@pytest.mark.parametrize("pressure_pa", [101324.0, 101326.0])
def test_hydrostatic_saturation_column_is_continuous_at_earth_pressure(pressure_pa):
    temps = np.array([-40.0, 15.0, 80.0, 150.0])
    near = lfpm.saturation_column(temps, 4059.9, atmosphere=planet.HydrostaticAtmosphere(pressure_pa, 9.81))
    np.testing.assert_allclose(near, lfpm.saturation_column(temps, 4059.9), rtol=3e-5)


@pytest.mark.parametrize("pressure_bar, humidity_g_kg, column", [
    (0.05, 242.992, 58.417), (1.01325, 10.515, 51.226), (2.0, 5.310, 51.065), (10.0, 1.059, 50.934),
])
def test_hydrostatic_saturation_column_matches_the_analytic_anchors(pressure_bar, humidity_g_kg, column):
    # RFC 0025 §2 follow-up table: 15 °C, Earth gravity (#1287).
    atmosphere = planet.hydrostatic_atmosphere(pressure_bar, 9.81)
    saturated = lfpm.saturation_column(15.0, 4059.9, atmosphere=atmosphere)
    assert saturated == pytest.approx(column, abs=5e-4)
    assert 1000.0 * saturated / atmosphere.active_mass_kg_m2(4059.9) == pytest.approx(humidity_g_kg, abs=5e-4)


@pytest.mark.parametrize("pressure_bar", [0.05, 2.0, 10.0])
def test_hydrostatic_saturation_column_is_bounded_at_temperature_extremes(pressure_bar):
    atmosphere = planet.hydrostatic_atmosphere(pressure_bar, 1.962)
    temps = np.array([-260.0, -200.0, 0.0, 80.0, 100.0, 128.4, 150.0, 500.0])
    column = lfpm.saturation_column(temps, 4059.9, atmosphere=atmosphere)
    ceiling = atmosphere.active_mass_kg_m2(4059.9) * 0.622 * 0.9 / (1.0 - 0.378 * 0.9)
    assert np.all(np.isfinite(column)) and column[0] == 0.0
    assert np.all(np.diff(column) >= 0.0)
    assert np.all(column <= ceiling * (1.0 + 1e-12))
    assert column[-1] == pytest.approx(ceiling, rel=1e-12)


def test_earth_atmosphere_saturation_column_is_bit_identical():
    temps = np.array([-260.0, -40.0, 15.0, 97.0, 128.4, 500.0])
    earth = planet.hydrostatic_atmosphere(1.01325, 9.81)
    np.testing.assert_array_equal(
        lfpm.saturation_column(temps, 4059.9, atmosphere=earth), lfpm.saturation_column(temps, 4059.9),
    )


@pytest.mark.parametrize("recycling", [0.0, 0.2, 0.35, 0.5])
def test_uniform_reaction_solution_and_closed_ledger(recycling):
    faces = build_transport_faces(2)
    result = lfpm.solve_lfpm(faces, 0, 1e5, beta=4, tau_c_s=1000,
                                  tau_f_s=1500, evaporation_kg_m2_s=1e-5, recycling=recycling).water
    expected_cloud = 1e-5 * 1500 / (1 - recycling)
    np.testing.assert_allclose(result.cloud_kg_m2, expected_cloud, rtol=1e-12)
    np.testing.assert_allclose(result.vapor_kg_m2, (4 + 1000 / 1500) * expected_cloud, rtol=1e-12)
    np.testing.assert_allclose(result.precipitation_kg_m2_s, 1e-5 / (1 - recycling), rtol=1e-12)
    np.testing.assert_allclose(result.effective_precipitation_kg_m2_s, 1e-5, rtol=1e-12)
    assert result.relative_ledger_residual < 1e-12


def test_nonuniform_sources_transport_and_zero_source():
    faces = build_transport_faces(2)
    n = 12 * 2**2
    source = np.zeros(n)
    source[0] = 2e-5
    wind = np.sin(np.arange(len(faces.cell_i))) * 10
    result = lfpm.solve_lfpm(faces, wind, 1e5, beta=np.linspace(1, 8, n),
                                  tau_c_s=1500, tau_f_s=2000, evaporation_kg_m2_s=source).water
    assert np.min(result.vapor_kg_m2) >= 0 and np.min(result.cloud_kg_m2) >= 0
    assert result.relative_ledger_residual < 1e-12
    zero = lfpm.solve_lfpm(faces, wind, 1e5, beta=2, tau_c_s=1500, tau_f_s=2000).water
    np.testing.assert_array_equal(zero.vapor_kg_m2, 0)
    np.testing.assert_array_equal(zero.cloud_kg_m2, 0)
    np.testing.assert_array_equal(zero.effective_precipitation_kg_m2_s, 0)


def test_bulk_evaporation_active_set_stops_above_saturation():
    faces = build_transport_faces(1)
    n = 12
    prescribed = np.zeros(n)
    prescribed[0] = 1e-4
    saturation = np.full(n, 100.)
    saturation[0] = 0.001
    result = lfpm.solve_lfpm(faces, 0, 1e5, 2, 1500, 1500,
                                  evaporation_kg_m2_s=prescribed, evap_rate_s=1e-5,
                                  saturation_kg_m2=saturation).water
    assert result.vapor_kg_m2[0] > saturation[0]
    assert result.evaporation_kg_m2_s[0] == prescribed[0]
    assert result.iterations > 1
    assert result.relative_ledger_residual < 1e-12


def test_invalid_parameters_rejected():
    faces = build_transport_faces(1)
    with pytest.raises(ValueError):
        lfpm.solve_lfpm(faces, 0, -1, 1, 1500, 1500)
    with pytest.raises(ValueError):
        lfpm.solve_lfpm(faces, 0, 0, 0, 1500, 1500)
    with pytest.raises(ValueError):
        lfpm.solve_lfpm(faces, 0, 0, 1, 1500, 1500, recycling=0.51)


@pytest.mark.parametrize("depth", [0.0, -1.0, float("nan"), float("inf")])
@pytest.mark.parametrize("pressure_bar", [None, 1.01325, 2.0])
def test_saturation_column_rejects_nonpositive_and_nonfinite_depths(depth, pressure_bar):
    atmosphere = None if pressure_bar is None else planet.hydrostatic_atmosphere(pressure_bar, 9.81)
    with pytest.raises(ValueError, match="mixing_depth_m"):
        lfpm.saturation_column(15.0, depth, atmosphere=atmosphere)


@pytest.mark.parametrize("temp", [-273.15, -300.0, float("nan"), float("inf"), float("-inf")])
def test_saturation_rejects_invalid_temperatures(temp):
    for value in (temp, np.array([15.0, temp])):
        with pytest.raises(ValueError, match="temp_c"):
            lfpm.saturation_column(value, 4059.9)
    assert lfpm.saturation_column(-260.0, 4059.9) == 0.0
