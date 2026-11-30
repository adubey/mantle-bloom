"""HEALPix native G1 probe: parity and force balance on bounded inputs (#1085)."""
import numpy as np
import pytest

rust = pytest.importorskip('mantle_bloom_rust')


def test_bounded_forcing_closes_drag_and_rejects_bad_shape():
    rng = np.random.default_rng(1085)
    n = 10_000
    px = rng.uniform(-0.005, 0.005, n)
    py = rng.uniform(-0.005, 0.005, n)
    z = rng.uniform(-1.0, 1.0, n)
    cd = np.full(n, 0.001367)
    one = np.ones(n)
    zero = np.zeros(n)
    eddy = np.full(n, 2.0)
    u, v, eff, residual = rust.healpix_probe_balance(px, py, z, cd, one, zero, eddy, zero, zero, zero)
    assert residual < 1e-12
    assert np.isfinite(u).all() and np.isfinite(v).all() and np.isfinite(eff).all()
    np.testing.assert_allclose(eff, np.hypot(np.hypot(u, v), eddy))
    with pytest.raises(ValueError, match='shape mismatch'):
        rust.healpix_probe_balance(px[:-1], py, z, cd, one, zero, eddy, zero, zero, zero)


def test_zero_pressure_gradient_returns_finite_zero_wind():
    z = np.array([-1.0, 0.0, 1.0])
    zero = np.zeros(3)
    one = np.ones(3)
    u, v, eff, residual = rust.healpix_probe_balance(zero, zero, z, one*0.001, one, zero, one, zero, zero, zero)
    np.testing.assert_array_equal(u, zero)
    np.testing.assert_array_equal(v, zero)
    np.testing.assert_array_equal(eff, one)
    assert residual == 0.0
