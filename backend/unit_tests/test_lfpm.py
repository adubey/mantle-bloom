"""RFC 0022 S1 and S3 verification against the SciPy reference (#1088)."""
import numpy as np
import pytest

from app.healpix_faces import build_transport_faces, face_normal_wind
from app.healpix_grid import build
from app.hydroclimate import lfpm
from app.hydroclimate.lfpm_reference import solve_lfpm_reference


@pytest.mark.parametrize("nside,max_krylov,tier,ledger_limit", [(2, 300, "S1", 1e-12),
    (4, 300, "S1", 1e-12), (4, 1, "S3", 1e-8)])
def test_native_matches_scipy_on_sphere(nside, max_krylov, tier, ledger_limit):
    assert lfpm.solve_lfpm_rs is not None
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
                  recycling=np.clip(0.25 * (1 + xyz[:, 1]), 0, 0.35),
                  evap_rate_s=rate, saturation_kg_m2=saturation)
    expected = solve_lfpm_reference(faces, wind, 1.2e5, **inputs)
    result = lfpm.solve_lfpm(faces, wind, 1.2e5, max_krylov=max_krylov, **inputs)
    assert result.solver_tier == tier
    assert result.water.relative_ledger_residual < ledger_limit
    assert result.relative_linear_residual < (1e-12 if tier == "S1" else 1e-8)
    assert (result.krylov_steps > 0) and (result.relaxation_sweeps > 0) == (tier == "S3")
    for actual, target in ((result.water.vapor_kg_m2, expected.vapor_kg_m2),
                           (result.water.cloud_kg_m2, expected.cloud_kg_m2),
                           (result.water.effective_precipitation_kg_m2_s, expected.effective_precipitation_kg_m2_s)):
        assert np.all(actual >= 0)
        np.testing.assert_allclose(actual, target, rtol=1e-8, atol=1e-10)


def test_native_zero_source_and_saturated_cell():
    faces = build_transport_faces(1)
    zero = lfpm.solve_lfpm(faces, 0, 0, 4, 1500, 1500)
    np.testing.assert_array_equal(zero.water.vapor_kg_m2, 0)
    np.testing.assert_array_equal(zero.water.cloud_kg_m2, 0)
    result = lfpm.solve_lfpm(faces, 0, 0, 4, 1500, 1500, 1e-5,
                             evap_rate_s=1e-4, saturation_kg_m2=1e-3)
    assert result.water.iterations == 2
    assert np.all(result.water.vapor_kg_m2 > 1e-3)
    np.testing.assert_allclose(result.water.evaporation_kg_m2_s, 1e-5)
    assert result.water.relative_ledger_residual < 1e-12
