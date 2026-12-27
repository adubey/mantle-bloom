"""Sampling and exact-neighborhood contracts on small unit-sphere clouds (#1374)."""

from types import SimpleNamespace

import numpy as np
import pytest

from app import healpix_grid, node_sampling as sampling


def _cache(mode):
    return SimpleNamespace(
        node_cloud_resample_mode=mode, planet_radius_km=3000.0,
        node_position_tree_cache=None, node_kdtree_cache=None, node_kdtree_relief_cache=None,
        node_healpix_grid_cache=None, node_healpix_index_cache=None,
    )


@pytest.mark.parametrize("mode", ["kdtree", "healpix"])
def test_query_contract_and_lazy_builds(mode, monkeypatch):
    points = healpix_grid.build(1).world_xyz
    cache = _cache(mode)
    builds = []
    init = sampling.SpatialIndex.__init__
    scatter = healpix_grid.scatter_node_indices

    def build_tree(tree, xyz):
        builds.append("kdtree")
        init(tree, xyz)

    def scatter_pixels(grid, xyz):
        builds.append("healpix")
        return scatter(grid, xyz)

    monkeypatch.setattr(sampling.SpatialIndex, "__init__", build_tree)
    monkeypatch.setattr(healpix_grid, "scatter_node_indices", scatter_pixels)
    for _ in range(2):
        sampler = sampling.current_sampler(cache, points.copy())
        idx = sampler.indices(points[[5, 3, 5]])
        np.testing.assert_array_equal(idx, [5, 3, 5])
        assert idx.dtype.kind in "iu"
        empty = sampler.indices(points[:0])
        assert empty.shape == (0,) and empty.dtype == np.int64
        with pytest.raises(ValueError, match="query positions"):
            sampler.indices(points.reshape(2, 6, 3))
    assert builds == [mode]
    assert cache.node_kdtree_relief_cache is None
    exact = sampling.neighborhood(cache, points)
    assert sampling.neighborhood(cache, points.copy()) is exact
    assert builds.count("kdtree") == 1
    if mode == "healpix":
        assert cache.node_kdtree_relief_cache is exact
        assert cache.node_healpix_grid_cache[:2] == (1, 3_000_000.0)
    assert sampling.current_index(_cache(mode), points) is not sampling.current_index(cache, points)
    with pytest.raises(ValueError, match="empty"):
        sampling.current_sampler(cache, points[:0])
    with pytest.raises(ValueError, match="empty"):
        sampling.snapshot_sampler(SimpleNamespace(points=points[:0]), mode)


def test_exact_chord_distances_ties_and_inclusive_radius():
    points = np.array([[1., 0., 0.], [0., 1., 0.], [1., 0., 0.], [-1., 0., 0.]])
    exact = sampling.neighborhood(_cache("healpix"), points)
    query = points[:1]
    distance, indices = exact.query(query, k=3, workers=1)
    np.testing.assert_array_equal(indices, [[0, 2, 1]])
    np.testing.assert_array_equal(distance, [[0, 0, np.sqrt(2)]])
    offsets, neighbors = exact.query_ball_point_csr(query, 2.0)
    np.testing.assert_array_equal(offsets, [0, 4])
    np.testing.assert_array_equal(neighbors, [0, 1, 2, 3])


@pytest.mark.parametrize("mode", ["kdtree", "healpix"])
def test_snapshot_query_keys_and_isolation(mode, monkeypatch):
    points = healpix_grid.build(1).world_xyz
    hydro = SimpleNamespace(points=points, planet_radius_m=4_000_000.0)
    other = SimpleNamespace(points=points[::-1], planet_radius_m=5_000_000.0)
    xyz = points.reshape(3, 4, 3)
    calls = []
    indices = sampling.IndexSampler.indices

    def count(sampler, flat):
        calls.append(sampler.index)
        return indices(sampler, flat)

    monkeypatch.setattr(sampling.IndexSampler, "indices", count)
    first = sampling.snapshot_indices(hydro, xyz, mode)
    assert sampling.snapshot_indices(hydro, xyz, mode) is first
    assert len(calls) == 1
    np.testing.assert_array_equal(first, np.arange(12))
    sampling.snapshot_indices(hydro, xyz.copy(), mode)
    assert calls[1] is calls[0]
    np.testing.assert_array_equal(sampling.snapshot_indices(other, xyz, mode), first[::-1])
    assert calls[2] is not calls[0]
    if mode == "healpix":
        assert calls[0].grid.nside == 4
        assert calls[0].grid.planet_radius_m == 4_000_000
        assert calls[2].grid.planet_radius_m == 5_000_000
    sampling.snapshot_indices(other, xyz, "kdtree" if mode == "healpix" else "healpix")
    assert len(calls) == 4
