"""Routing behavior for nonstandard inputs (#1041)."""

import numpy as np
import pytest

from app.hydroclimate import _routing_rust, hydrology_routing as hydrology


def test_river_reach_sweep_falls_back_for_strided_mutable_inputs(monkeypatch):
    n = 8
    order = np.arange(n, dtype=np.int64)
    target = np.full(n, -1, dtype=np.int64)
    ocean = np.zeros(n, dtype=bool)
    stores = np.zeros(n, dtype=bool)
    zeros = np.zeros(n)
    runoff = np.ones(n * 2)[::2]
    args = order, target, ocean, stores, np.ones(n), 1.0, zeros, runoff, zeros.copy(), zeros.copy(), zeros, zeros
    monkeypatch.setattr(_routing_rust._rust, "sweep_river_reaches_rs", lambda *args: pytest.fail("native path used"))
    result = hydrology._sweep_river_reaches(*args)
    np.testing.assert_array_equal(result[3], runoff)


@pytest.mark.parametrize("elevation", [
    [1.0, 2.0, np.inf, -np.inf, np.nan],
    [-np.inf, np.inf, 0.0, 1.0, np.inf],
])
def test_order_nonfinite_ocean_and_land_infinities_use_native(monkeypatch, elevation):
    elevation = np.array(elevation)
    ocean = np.array([False, False, False, False, True])
    target = np.array([1, -1, 3, -1, -1])
    expected = _routing_rust.routing_order(elevation, ocean, target)
    calls = []
    original = _routing_rust.routing_order
    def native(*args):
        calls.append(True)
        return original(*args)
    monkeypatch.setattr(_routing_rust, "routing_order", native)
    assert hydrology._routing_order(elevation, ocean, target) == expected
    assert calls


def test_order_nan_land_uses_python_and_native_rejects_nan(monkeypatch):
    elevation = np.array([1.0, 2.0, np.nan])
    ocean = np.zeros(3, dtype=bool)
    target = np.array([1, -1, -1])
    with pytest.raises(ValueError, match="NaN"):
        _routing_rust.routing_order(elevation, ocean, target)
    monkeypatch.setattr(_routing_rust, "routing_order", lambda *args: pytest.fail("native path used"))
    result = hydrology._routing_order(elevation, ocean, target)
    assert sorted(result[0]) == [0, 1, 2] and result[0].index(0) < result[0].index(1)


def test_river_reach_aliased_mutable_input_uses_fallback(monkeypatch):
    n = 4
    order = np.arange(n, dtype=np.int64)
    target = np.full(n, -1, dtype=np.int64)
    mask = np.zeros(n, dtype=bool)
    shared = np.ones(n)
    zeros = np.zeros(n)
    monkeypatch.setattr(_routing_rust, "sweep_river_reaches", lambda *args: pytest.fail("native path used"))
    actual = hydrology._sweep_river_reaches(order, target, mask, mask.copy(), np.ones(n), 1.0,
                                           zeros, shared, shared, zeros.copy(), zeros, zeros)
    np.testing.assert_array_equal(actual[3], np.ones(n))
    np.testing.assert_array_equal(actual[4], np.ones(n))


def test_native_avoids_erosion_array_when_not_requested():
    zeros = np.zeros(2)
    arrays = _routing_rust.route_downstream([0, 1], [], [-1, -1], [False, False],
                                           [1.0, 2.0], zeros, zeros, None)
    assert arrays[-1].size == 0
