"""Contract checks for native world-generation kernels (#1042)."""

import numpy as np
import pytest

from app import _generation_rust, synthetic_relief


def _unit(rng, n):
    xyz = rng.normal(size=(n, 3))
    return xyz / np.linalg.norm(xyz, axis=1, keepdims=True)


def test_nearest_seed_labels_matches_kdtree():
    from scipy.spatial import cKDTree

    rng = np.random.default_rng(1042)
    for n_seeds, n_points in ((1, 50), (37, 800), (900, 5000)):
        xyz, seeds = _unit(rng, n_points), _unit(rng, n_seeds)
        owners = rng.integers(0, 9, n_seeds)
        _, nearest = cKDTree(seeds).query(xyz, workers=-1)
        np.testing.assert_array_equal(_generation_rust.nearest_seed_labels(xyz, seeds, owners), owners[nearest])


def test_nearest_seed_labels_ties_take_lowest_seed():
    # Duplicated seeds are exact ties: the native tree resolves them to the
    # lowest seed index (`cKDTree` promises no tie order).
    seeds = np.array([[1.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]])
    owners = np.array([5, 7, 9])
    labels = _generation_rust.nearest_seed_labels(np.eye(3), seeds, owners)
    np.testing.assert_array_equal(labels, [5, 9, 5])


def test_nearest_distance_empty_single_and_ties():
    points = np.eye(3)
    dist, index = _generation_rust.nearest_distance(np.zeros((0, 3)), points)
    assert np.all(np.isinf(dist)) and not index.any()
    dist, index = _generation_rust.nearest_distance(np.array([[0.0, 1.0, 0.0]]), points)
    np.testing.assert_array_equal(index, [0, 0, 0])
    assert dist[1] == 0.0
    # Exact ties (duplicated sources) resolve to the lowest source index;
    # `cKDTree` promises no tie order, so this pins the native contract.
    sources = np.array([[1.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]])
    _, index = _generation_rust.nearest_distance(sources, points)
    np.testing.assert_array_equal(index, [0, 2, 0])


def test_nearest_gate_handover(monkeypatch):
    sources = _unit(np.random.default_rng(1042), 40)
    assert _generation_rust.use_nearest(sources)
    monkeypatch.setattr(_generation_rust, "NEAREST_RUST_MAX_SOURCES", 8)
    assert not _generation_rust.use_nearest(sources)
    monkeypatch.setattr(_generation_rust, "NEAREST_RUST_MAX_SOURCES", 512)
    points = _unit(np.random.default_rng(7), 300)
    gated = synthetic_relief._distance_km(sources, points)  # gate open: native path
    monkeypatch.setattr(_generation_rust, "NEAREST_RUST_MAX_SOURCES", 8)
    tree = synthetic_relief._distance_km(sources, points)  # gate closed: cKDTree
    monkeypatch.setattr(_generation_rust, "NEAREST_RUST_MAX_SOURCES", 512)
    np.testing.assert_allclose(gated[0], tree[0], rtol=0.0, atol=1e-11)
    np.testing.assert_array_equal(gated[1], tree[1])


def test_priority_flood_rejects_nan():
    with pytest.raises(ValueError, match="NaN"):
        _generation_rust.priority_flood([0, 0], [], None, [np.nan], [0.0])


def test_kernels_reject_malformed_csr_and_nan():
    with pytest.raises(ValueError, match="CSR"):
        _generation_rust.priority_flood([0, 2, 1], [0], None, [0.0, 0.0], [0.0, 0.0])
    with pytest.raises(ValueError, match="CSR"):
        _generation_rust.label_component_count([1, 1], [0], [0])
    with pytest.raises(ValueError, match="NaN"):
        _generation_rust.nearest_distance([[np.nan, 0.0, 0.0]], [[1.0, 0.0, 0.0]])
    with pytest.raises(ValueError, match="NaN"):
        _generation_rust.nearest_seed_labels([[1.0, 0.0, 0.0]], [[np.nan, 0.0, 0.0]], [0])
