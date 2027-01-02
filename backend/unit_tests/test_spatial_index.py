"""`SpatialIndex` matches `cKDTree` bit for bit (#1042)."""

import copy
import pickle

import numpy as np
import pytest
from scipy.spatial import cKDTree

from app import spatial_index
from app.spatial_index import SpatialIndex

def _sphere(rng, n):
    points = rng.normal(size=(n, 3))
    return points / np.linalg.norm(points, axis=1)[:, None]


@pytest.fixture
def cloud():
    rng = np.random.default_rng(1042)
    # Enough points for several tree levels, and enough queries (>= 1024) to take the parallel path.
    return _sphere(rng, 3000), _sphere(rng, 2500)


@pytest.mark.parametrize("k", [1, 2, 9])
@pytest.mark.parametrize("bound", [np.inf, 0.03])
def test_query_matches_ckdtree(cloud, k, bound):
    points, queries = cloud
    expected = cKDTree(points).query(queries, k=k, distance_upper_bound=bound)
    actual = SpatialIndex(points).query(queries, k=k, distance_upper_bound=bound)
    for got, want in zip(actual, expected, strict=True):
        assert got.dtype == want.dtype and got.shape == want.shape
        np.testing.assert_array_equal(got, want)


def test_clustered_cloud_queried_from_the_whole_sphere():
    """A plate- or land-shaped cluster queried from everywhere, the shape whose far queries a
    split-plane-only bound could not prune: answers still match `cKDTree` exactly."""
    rng = np.random.default_rng(5)
    sphere = _sphere(rng, 6000)
    cluster = sphere[sphere @ np.array([0.0, 0.0, 1.0]) > 0.9]
    queries = _sphere(rng, 3000)
    for k in (1, 4):
        for got, want in zip(SpatialIndex(cluster).query(queries, k=k), cKDTree(cluster).query(queries, k=k), strict=True):
            np.testing.assert_array_equal(got, want)


def test_query_shapes_and_scalars(cloud):
    points, queries = cloud
    tree, index = cKDTree(points), SpatialIndex(points)
    d, i = index.query(queries[0])
    assert (type(d), type(i)) == (float, int)
    assert (d, i) == tree.query(queries[0])
    for x, k in ((queries[0], 3), (queries[:12].reshape(3, 4, 3), 1), (queries[:12].reshape(3, 4, 3), 2), (queries[:5], len(points) + 4)):
        for got, want in zip(index.query(x, k=k), tree.query(x, k=k), strict=True):
            np.testing.assert_array_equal(got, want)


def test_query_rank_lists_match_ckdtree(cloud):
    points, queries = cloud
    tree, index = cKDTree(points), SpatialIndex(points)
    for ranks in ([1], [1, 2, 3], [2, 5], [3, 1]):
        for x in (queries, queries[0]):
            for got, want in zip(index.query(x, k=ranks), tree.query(x, k=ranks), strict=True):
                assert got.shape == want.shape
                np.testing.assert_array_equal(got, want)


def test_query_misses_are_inf_and_n(cloud):
    points, queries = cloud
    d, i = SpatialIndex(points).query(queries, distance_upper_bound=1e-9)
    assert np.all(np.isinf(d)) and np.all(i == len(points))


def test_ball_point_matches_ckdtree(cloud):
    points, queries = cloud
    tree, index = cKDTree(points), SpatialIndex(points)
    radii = np.random.default_rng(7).uniform(0.0, 0.08, len(queries))
    for r in (0.05, radii):
        expected = tree.query_ball_point(queries, r)
        actual = index.query_ball_point(queries, r)
        assert actual.dtype == object and actual.shape == expected.shape
        assert [list(row) for row in actual] == [sorted(row) for row in expected]
        indptr, indices = index.query_ball_point_csr(queries, r)
        assert indptr.dtype == indices.dtype == np.int64
        np.testing.assert_array_equal(np.diff(indptr), [len(row) for row in expected])
        np.testing.assert_array_equal(indices, np.concatenate([sorted(row) for row in expected]))
        np.testing.assert_array_equal(index.query_ball_point(queries, r, return_length=True), tree.query_ball_point(queries, r, return_length=True))


def test_ball_point_single_point_is_sorted_list(cloud):
    points, queries = cloud
    expected = cKDTree(points).query_ball_point(queries[0], 0.1)
    actual = SpatialIndex(points).query_ball_point(queries[0], 0.1)
    assert isinstance(actual, list) and actual == sorted(expected)
    assert SpatialIndex(points).query_ball_point(queries[0], 0.1, return_length=True) == len(expected)


def test_ball_point_boundary_is_inclusive():
    points = np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]])
    r = float(np.linalg.norm(points[0] - points[1]))
    assert SpatialIndex(points).query_ball_point(points[0], r) == cKDTree(points).query_ball_point(points[0], r) == [0, 1, 2]


def test_query_pairs_matches_ckdtree(cloud):
    points, _ = cloud
    tree, index = cKDTree(points), SpatialIndex(points)
    assert index.query_pairs(0.04) == tree.query_pairs(0.04)
    pairs = tree.query_pairs(0.04, output_type="ndarray")
    np.testing.assert_array_equal(index.query_pairs(0.04, output_type="ndarray"), pairs[np.lexsort((pairs[:, 1], pairs[:, 0]))])
    assert index.query_pairs(1e-9, output_type="ndarray").shape == (0, 2)


def test_empty_index():
    index = SpatialIndex(np.zeros((0, 3)))
    d, i = index.query(np.eye(3))
    np.testing.assert_array_equal(d, np.full(3, np.inf))
    np.testing.assert_array_equal(i, np.zeros(3, dtype=np.int64))
    assert index.query_pairs(1.0) == set()


def _brute_knn(points, queries, k):
    """Reference answer: `cKDTree`'s own distances, rows ordered by `(distance, index)`."""
    d = np.stack([cKDTree(points[j : j + 1]).query(queries)[0] for j in range(len(points))], axis=1)
    order = np.lexsort((np.broadcast_to(np.arange(len(points)), d.shape), d), axis=1)[:, :k]
    return np.take_along_axis(d, order, axis=1), order


def test_symmetric_ties_take_the_lowest_index():
    """Distinct points bit-identically equidistant from the query, the ties lattice symmetry
    makes: both backends keep the lowest-index ones, including where a tie straddles the k-th
    slot."""
    ring = np.array([[1.0, 0.0, 0.0], [-1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, -1.0, 0.0], [0.0, 0.0, 1.0], [0.0, 0.0, -1.0]])
    points = np.concatenate([ring * 0.5, ring * 0.25, ring[:3] * 0.75])
    order = np.random.default_rng(9).permutation(len(points))
    points = points[order]
    queries = np.array([[0.0, 0.0, 0.0], [0.0, 0.0, 0.0001], [0.3, 0.0, 0.0]])
    index = SpatialIndex(points)
    for k in (1, 2, 3, 5, 7, 13, len(points) + 2):
        want_d, want_i = _brute_knn(points, queries, min(k, len(points)))
        got_d, got_i = index.query(queries, k=k)
        got_d, got_i = got_d.reshape(len(queries), -1), got_i.reshape(len(queries), -1)
        np.testing.assert_array_equal(got_d[:, : want_d.shape[1]], want_d)
        np.testing.assert_array_equal(got_i[:, : want_i.shape[1]], want_i)
        assert np.all(np.isinf(got_d[:, want_d.shape[1] :])) and np.all(got_i[:, want_i.shape[1] :] == len(points))
    bounded_d, bounded_i = index.query(queries, k=4, distance_upper_bound=0.5)
    assert np.all(bounded_d[0] == 0.25) and list(bounded_i[0]) == sorted(np.flatnonzero(np.isclose(np.linalg.norm(points, axis=1), 0.25)))[:4]


def test_distances_that_collide_only_after_the_root_are_not_ties():
    """Squared distances 1 + 2**-52 and 1 both have root 1.0: the nearer point still wins, as
    in `cKDTree` (review of #1058)."""
    points = np.array([[1.0, 2.0**-26, 0.0], [1.0, 0.0, 0.0]])
    d, i = SpatialIndex(points).query(np.zeros(3))
    assert (d, i) == cKDTree(points).query(np.zeros(3)) == (1.0, 1)
    d2, i2 = SpatialIndex(points).query(np.zeros((1, 3)), k=2)
    np.testing.assert_array_equal(i2, [[1, 0]])


def test_api_edges_match_ckdtree(cloud):
    """Review of #1058: one radius as a length-1 array for a single point, and integral float k."""
    points, queries = cloud
    tree, index = cKDTree(points), SpatialIndex(points)
    assert index.query_ball_point(queries[0], np.array([0.1])) == sorted(tree.query_ball_point(queries[0], np.array([0.1])))
    indptr, indices = index.query_ball_point_csr(queries[0], np.array([0.1]))
    assert indices.tolist() == sorted(tree.query_ball_point(queries[0], 0.1))
    for got, want in zip(index.query(queries[:5], k=2.0), tree.query(queries[:5], k=2.0), strict=True):
        np.testing.assert_array_equal(got, want)
    with pytest.raises(ValueError):
        index.query(queries[:5], k=1.5)


def test_index_owns_its_points():
    points = np.array([[0.0, 0.0, 0.0], [2.0, 0.0, 0.0]])
    index = SpatialIndex(points)
    points[0] = [9.0, 0.0, 0.0]
    np.testing.assert_array_equal(index.data, [[0.0, 0.0, 0.0], [2.0, 0.0, 0.0]])
    assert index.query([0.5, 0.0, 0.0]) == (0.5, 0)


def test_exact_ties_take_the_lowest_index():
    rng = np.random.default_rng(3)
    base = _sphere(rng, 400)
    order = rng.permutation(800)
    points = np.empty((800, 3))
    points[order[:400]] = base
    points[order[400:]] = base
    lowest = np.minimum(order[:400], order[400:])
    d, i = SpatialIndex(points).query(base)
    np.testing.assert_array_equal(i, lowest)
    np.testing.assert_array_equal(d, np.zeros(400))
    _, pair = SpatialIndex(points).query(base, k=2)
    np.testing.assert_array_equal(pair, np.sort(np.stack([order[:400], order[400:]], axis=1), axis=1))


def test_probe_reproduces_scipy_rounding():
    """The probed rounding reproduces scipy exactly on queries where the two roundings differ."""
    rng = np.random.default_rng(11)
    points, queries = _sphere(rng, 2000), _sphere(rng, 20000)
    fused, plain = (spatial_index._KdIndex(points, flag).query(queries, 1, np.inf)[0] for flag in (True, False))
    assert np.count_nonzero(fused != plain) > 0
    expected, _ = cKDTree(points).query(queries)
    np.testing.assert_array_equal(fused if spatial_index.FUSED else plain, expected)


def test_unsupported_queries_raise(cloud):
    index = SpatialIndex(cloud[0])
    with pytest.raises(ValueError):
        index.query(cloud[1], p=1)
    with pytest.raises(ValueError):
        index.query(cloud[1], eps=0.1)
    with pytest.raises(ValueError):
        index.query(cloud[1], k=0)
    with pytest.raises(ValueError):
        SpatialIndex(np.zeros((4, 2)))


def test_data_is_read_only_and_copies_share(cloud):
    index = SpatialIndex(cloud[0])
    assert not index.data.flags.writeable and index.n == len(cloud[0])
    assert copy.copy(index) is index and copy.deepcopy(index) is index
    restored = pickle.loads(pickle.dumps(index))
    np.testing.assert_array_equal(restored.data, index.data)
    for got, want in zip(restored.query(cloud[1]), index.query(cloud[1]), strict=True):
        np.testing.assert_array_equal(got, want)


def test_parallel_build_large_cloud_matches_ckdtree():
    """Clouds at or above `PARALLEL_BUILD_MIN` (8192) take the parallel Rust build path and
    must still match `cKDTree` bit-for-bit across k=1, k=7, bounded, and ball queries."""
    rng = np.random.default_rng(1543)
    pts = _sphere(rng, 9000)
    queries = _sphere(rng, 2000)
    tree, index = cKDTree(pts), SpatialIndex(pts)
    for k in (1, 7):
        for got, want in zip(index.query(queries, k=k), tree.query(queries, k=k), strict=True):
            np.testing.assert_array_equal(got, want)
    bounds = rng.uniform(0.01, 0.08, len(queries))
    got_d, got_i = index.query_bounded(queries, bounds)
    want_d, want_i = tree.query(queries, k=1)
    miss = ~(want_d < bounds)
    want_d = np.where(miss, np.inf, want_d)
    want_i = np.where(miss, len(pts), want_i)
    np.testing.assert_array_equal(got_d, want_d)
    np.testing.assert_array_equal(got_i, want_i)
    np.testing.assert_array_equal(
        index.query_ball_point(queries[:500], 0.04, return_length=True),
        tree.query_ball_point(queries[:500], 0.04, return_length=True),
    )


def test_query_bounded_matches_per_row_upper_bounds(cloud):
    points, queries = cloud
    index = SpatialIndex(points)
    full_dist, full_idx = index.query(queries)
    bounds = np.where(np.arange(len(queries)) % 2 == 0, full_dist * 1.05 + 1e-9, full_dist * 0.5)
    bounds[0] = 0.0
    bounds[1] = np.inf
    dist, idx = index.query_bounded(queries, bounds)

    for row, bound in enumerate(bounds):
        want_d, want_i = index.query(queries[row], distance_upper_bound=float(bound))
        assert dist[row] == want_d and idx[row] == want_i

    single_d, single_i = index.query_bounded(queries[1], np.array([np.inf]))
    assert single_d == full_dist[1] and single_i == full_idx[1]

    empty_d, empty_i = index.query_bounded(np.zeros((0, 3)), np.zeros(0))
    assert empty_d.shape == (0,) and empty_i.shape == (0,)

    with pytest.raises(ValueError, match="upper_bounds"):
        index.query_bounded(queries, bounds[:-1])
