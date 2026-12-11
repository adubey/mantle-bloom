"""Small-grid LFPM reference conservation and limiting cases (#1088)."""
import numpy as np
import pytest

from app.healpix_faces import build_transport_faces
from app.hydroclimate.lfpm_reference import solve_lfpm_reference, transport_matrix


@pytest.mark.parametrize("recycling", [0.0, 0.2, 0.35, 0.5])
def test_uniform_reaction_solution_and_closed_ledger(recycling):
    faces = build_transport_faces(2)
    result = solve_lfpm_reference(faces, 0, 1e5, beta=4, tau_c_s=1000,
                                  tau_f_s=1500, evaporation_kg_m2_s=1e-5, recycling=recycling)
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
    matrix = transport_matrix(faces, wind, 1e5)
    np.testing.assert_allclose(np.asarray(matrix.sum(axis=0)), 0, atol=1e-7)
    result = solve_lfpm_reference(faces, wind, 1e5, beta=np.linspace(1, 8, n),
                                  tau_c_s=1500, tau_f_s=2000, evaporation_kg_m2_s=source)
    assert np.min(result.vapor_kg_m2) >= 0 and np.min(result.cloud_kg_m2) >= 0
    assert result.relative_ledger_residual < 1e-12
    zero = solve_lfpm_reference(faces, wind, 1e5, beta=2, tau_c_s=1500, tau_f_s=2000)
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
    result = solve_lfpm_reference(faces, 0, 1e5, 2, 1500, 1500,
                                  evaporation_kg_m2_s=prescribed, evap_rate_s=1e-5,
                                  saturation_kg_m2=saturation)
    assert result.vapor_kg_m2[0] > saturation[0]
    assert result.evaporation_kg_m2_s[0] == prescribed[0]
    assert result.iterations > 1
    assert result.relative_ledger_residual < 1e-12


def test_invalid_parameters_rejected():
    faces = build_transport_faces(1)
    with pytest.raises(ValueError):
        solve_lfpm_reference(faces, 0, -1, 1, 1500, 1500)
    with pytest.raises(ValueError):
        solve_lfpm_reference(faces, 0, 0, 0, 1500, 1500)
    with pytest.raises(ValueError):
        solve_lfpm_reference(faces, 0, 0, 1, 1500, 1500, recycling=0.51)
