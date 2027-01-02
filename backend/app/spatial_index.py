"""Shared 3D point index with `cKDTree`'s query semantics, backed by Rust (#1042).

`SpatialIndex(points)` answers the `scipy.spatial.cKDTree` queries the simulation and renderer
use -- `query` (k nearest, optionally bounded), `query_ball_point` and `query_pairs` -- with the
same results, and adds `query_ball_point_csr`, which returns one flat CSR `(indptr, indices)` pair
instead of a Python list per query point. Native `KdIndex` batch queries release the GIL and run
across cores. The index provides these guarantees.

* Distances are `cKDTree`'s, bit for bit: the square root of `dx² + dy² + dz²` summed in that
  order with the installed scipy's own rounding, which `_scipy_fuses` reads once at import.
  Every threshold test therefore agrees too: `query` keeps points strictly closer than
  `distance_upper_bound` (misses are `inf` with index `n`), and radius queries keep points at
  most `r` away.
* `query` rows are sorted by distance; `query_ball_point` rows are ascending, single-point
  queries included (scipy leaves those in traversal order); `query_pairs(output_type="ndarray")`
  is in lexicographic order (scipy's is traversal order).
* Exact ties go to the lowest index, so `query` rows are ordered by
  `(squared distance, index)`, and when tied points straddle the `k`-th slot the lowest-index
  ones are kept. Ordering is decided on the squared distance, as `cKDTree` decides it, so two
  points whose distances differ only before the square root are not a tie. A bare `cKDTree` keeps whichever tied point its traversal meets first, which depends on
  its leaf size and build options, so its rows can differ from these exactly where two distinct
  points are equidistant from the query. That is not rare: lattice and grid symmetry makes
  neighbours bit-identically equidistant somewhere in every step (see
  `analysis/issue1042/README.md`).

Only Euclidean (`p=2`), exact (`eps=0`) queries on `(n, 3)` points are supported. `workers` is
accepted for drop-in compatibility; the Rust backend picks its own parallelism from the batch
size, which never changes a result.
"""

from __future__ import annotations

from . import compute_threads

import numpy as np
from scipy.spatial import cKDTree

from ._native import require_rust

_KdIndex = require_rust("KdIndex").KdIndex


def _scipy_fuses() -> bool:
    """Whether the installed scipy fuses its squared-distance sum, read by comparing `cKDTree`
    distances on a fixed random cloud against both roundings. About one query in nine rounds
    differently under the two, so 512 queries always tell them apart."""
    rng = np.random.default_rng(1042)
    points = rng.normal(size=(64, 3))
    queries = rng.normal(size=(512, 3))
    expected, _ = cKDTree(points).query(queries)
    for fused in (True, False):
        distances, _ = _KdIndex(points, fused).query(queries, 1, np.inf)
        if np.array_equal(distances, expected):
            return fused
    raise RuntimeError("Native distances disagree with scipy. Rebuild with backend/.venv/bin/python bin/build_rust.py --locked.")


FUSED = _scipy_fuses()


def _check_supported(p: float, eps: float) -> None:
    if p != 2 or eps != 0:
        raise ValueError("SpatialIndex supports only exact Euclidean queries (p=2, eps=0)")


def _as_queries(x) -> tuple[np.ndarray, tuple[int, ...], bool]:
    """`x` as contiguous `(m, 3)` float64 rows, plus its leading shape and whether it was one point."""
    arr = np.asarray(x, dtype=np.float64)
    if arr.ndim == 0 or arr.shape[-1] != 3:
        raise ValueError(f"query points must have a last dimension of 3, got shape {arr.shape}")
    return np.ascontiguousarray(arr.reshape(-1, 3)), arr.shape[:-1], arr.ndim == 1


def _radii(r, lead: tuple[int, ...]) -> np.ndarray:
    radii = np.asarray(r, dtype=np.float64)
    if radii.size == 1:  # a scalar, or one radius for every query point as cKDTree allows
        return radii.reshape(1)
    return np.ascontiguousarray(np.broadcast_to(radii, lead).reshape(-1))


def _rows_to_lists(indptr: np.ndarray, indices: np.ndarray, lead: tuple[int, ...]):
    flat = indices.tolist()
    bounds = indptr.tolist()
    rows = [flat[a:b] for a, b in zip(bounds[:-1], bounds[1:])]
    out = np.empty(len(rows), dtype=object)
    out[:] = rows
    return out.reshape(lead)


class SpatialIndex:
    """Immutable index over `(n, 3)` points; see the module docstring for its semantics."""

    __slots__ = ("data", "n", "m", "_native")

    def __init__(self, points) -> None:
        # An owned copy: `cKDTree` keeps a view of its caller's array, so a caller editing that
        # array afterwards would change `data` under a tree built from the old coordinates.
        data = np.array(points, dtype=np.float64, order="C", copy=True)
        if data.ndim != 2 or data.shape[1] != 3:
            raise ValueError(f"SpatialIndex needs (n, 3) points, got shape {data.shape}")
        data.flags.writeable = False
        self.data = data
        self.n = int(data.shape[0])
        self.m = 3
        self._native = _KdIndex(data, FUSED)

    @property
    def backend(self) -> str:
        return "rust"

    def __reduce__(self):
        return (SpatialIndex, (np.array(self.data),))

    def __copy__(self) -> "SpatialIndex":
        return self

    def __deepcopy__(self, memo: dict) -> "SpatialIndex":
        # Immutable, so a deep copy may share it -- as copies of a cached world do.
        return self

    def query(self, x, k=1, eps=0, p=2, distance_upper_bound=np.inf, workers=1):
        """`cKDTree.query`: distances and indices of the `k` nearest points (`k` an integer, or a
        sequence of 1-based ranks as in scipy), exact ties to the lowest index."""
        _check_supported(p, eps)
        if np.ndim(k) == 0:
            if float(k) != int(k):
                raise ValueError("k must be a positive integer or a sequence of positive ranks")
            k = int(k)  # cKDTree accepts integral floats too
        ranks = None if isinstance(k, int) else [int(r) for r in k]
        kmax = int(k) if ranks is None else max(ranks, default=0)
        if kmax < 1 or (ranks is not None and min(ranks) < 1):
            raise ValueError("k must be a positive integer or a sequence of positive ranks")
        rows, lead, single = _as_queries(x)
        dist, idx = self._native.query(rows, kmax, float(distance_upper_bound))
        if ranks is not None:
            cols = np.asarray(ranks) - 1
            shape = lead + (len(ranks),)
            return dist.reshape(-1, kmax)[:, cols].reshape(shape), idx.reshape(-1, kmax)[:, cols].reshape(shape)
        if kmax == 1:
            if single:
                return float(dist[0]), int(idx[0])
            return dist.reshape(lead), idx.reshape(lead)
        return dist.reshape(lead + (kmax,)), idx.reshape(lead + (kmax,))

    def query_bounded(self, x, upper_bounds) -> tuple[np.ndarray, np.ndarray]:
        """Nearest point to each row of `x` strictly closer than `upper_bounds[row]`."""
        rows, lead, single = _as_queries(x)
        bounds = np.ascontiguousarray(upper_bounds, dtype=np.float64).reshape(-1)
        if bounds.shape[0] != rows.shape[0]:
            raise ValueError("upper_bounds must have one bound per query point")
        dist, idx = self._native.query_bounded(rows, bounds)
        if single:
            return float(dist[0]), int(idx[0])
        return dist.reshape(lead), idx.reshape(lead)

    def query_ball_point_csr(self, x, r) -> tuple[np.ndarray, np.ndarray]:
        """Every point within `r` (scalar, or one per query point) of each row of `x`, as int64
        CSR arrays: row `i`'s ascending indices are `indices[indptr[i]:indptr[i + 1]]`."""
        rows, lead, _single = _as_queries(x)
        radii = _radii(r, lead)
        return self._native.query_ball_point(rows, radii)

    def query_ball_point(self, x, r, p=2.0, eps=0, workers=1, return_length=False):
        """`cKDTree.query_ball_point` (without `return_sorted`: rows always come back ascending,
        see the module docstring)."""
        _check_supported(p, eps)
        rows, lead, single = _as_queries(x)
        radii = _radii(r, lead)
        if return_length:
            counts = self._native.query_ball_point_count(rows, radii)
            return counts[0] if single else counts.reshape(lead)
        indptr, indices = self._native.query_ball_point(rows, radii)
        if single:
            return indices.tolist()
        return _rows_to_lists(indptr, indices, lead)

    def query_pairs(self, r, p=2.0, eps=0, output_type="set"):
        """`cKDTree.query_pairs`; the `"ndarray"` form is in lexicographic order."""
        _check_supported(p, eps)
        if output_type not in ("set", "ndarray"):
            raise ValueError("output_type must be 'set' or 'ndarray'")
        pairs = self._native.query_pairs(float(r)).reshape(-1, 2)
        if output_type == "set":
            return set(map(tuple, pairs.tolist()))
        return pairs


# Below this many query points, spinning up cKDTree.query's workers=-1 thread pool costs
# more than it saves -- benchmarked against an ~80k-point tree: workers=-1 was ~15x *slower*
# than workers=1 (the default, serial) at 5 query points, still slightly slower at 500, and
# only became a clear win (~2x faster) at 5000+. boundary.py's/hydrology.py's/volcanism.py's
# own per-plate cKDTree queries range from a handful of points (a small or freshly-spawned
# plate) to tens of thousands (an established one at this simulation's default node_density),
# so query_workers below decides per call rather than hardcoding one choice for every plate.
PARALLEL_QUERY_MIN_POINTS = 2000


def query_workers(n: int) -> int:
    """The configured worker count (-1 for automatic) if `n` query points is large enough for that to pay
    for itself, else 1 (serial) -- see PARALLEL_QUERY_MIN_POINTS's own comment for the
    benchmark behind the cutoff."""
    return compute_threads.QUERY_WORKERS if n >= PARALLEL_QUERY_MIN_POINTS else 1
