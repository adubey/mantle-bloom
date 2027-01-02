"""Node lookups on unit-sphere XYZ coordinates (#1374).

Current positions settle once per step. The previous hydrology solve may have a
different topology, even when it has the same number of nodes. Keep its caches
outside the saved object graph and separate from the current world's caches.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import numpy as np

from . import healpix_grid
from .elevation_lines import PLANET_RADIUS_KM
from .healpix_grid import HealpixGrid, NodePixelIndex
from .spatial_index import SpatialIndex, query_workers


class NodeSampler(Protocol):
    """One source index per (Q, 3) query row, in order, including duplicates.

    The result has integer shape (Q,), including (0,) for an empty batch.
    The source must be nonempty. Pixel sampling is approximate (#133).
    """

    def indices(self, xyz: np.ndarray) -> np.ndarray: ...


class NeighborhoodIndex(Protocol):
    """Exact searches in dimensionless Euclidean chord units on the unit sphere."""

    def query(self, x: np.ndarray, k: int, *, workers: int) -> tuple[np.ndarray, np.ndarray]:
        """Distances and indices ordered by squared distance, then source index.

        Each array has shape (Q, k), squeezed to (Q,) for k=1. Missing
        neighbors have distance inf and index N (outside the N source rows).
        """
        ...

    def query_ball_point_csr(self, x: np.ndarray, r: float) -> tuple[np.ndarray, np.ndarray]:
        """CSR offsets and ascending source indices within radius r (inclusive)."""
        ...


GridCache = tuple[int, float, HealpixGrid]
HillshadeCache = tuple[str, float, np.ndarray]
BiomeGridIdxCache = tuple[int, int, int, np.ndarray]
NodeFields = tuple[np.ndarray, np.ndarray, np.ndarray]
RenderCloud = tuple[np.ndarray, np.ndarray, np.ndarray, SpatialIndex | NodePixelIndex]


class PositionCache(Protocol):
    node_position_tree_cache: tuple[np.ndarray, SpatialIndex] | None


class PixelCache(Protocol):
    node_healpix_grid_cache: GridCache | None
    node_healpix_index_cache: NodePixelIndex | None


class CurrentCache(PositionCache, PixelCache, Protocol):
    node_cloud_resample_mode: str
    node_kdtree_cache: RenderCloud | None
    node_kdtree_relief_cache: SpatialIndex | None
    node_hillshade_cache: HillshadeCache | None
    node_biome_grid_idx_cache: BiomeGridIdxCache | None


class Snapshot(Protocol):
    points: np.ndarray


@dataclass(frozen=True, slots=True)
class IndexSampler:
    """Adapt either raw index without changing render cache identity or query policy."""

    index: SpatialIndex | NodePixelIndex

    def indices(self, xyz: np.ndarray) -> np.ndarray:
        if xyz.ndim != 2 or xyz.shape[1] != 3:
            raise ValueError("expected (Q, 3) query positions")
        if not len(xyz):
            return np.empty(0, dtype=np.int64)
        return self.index.query(xyz, workers=query_workers(len(xyz)))[1]


def retain_node_count(cache: PositionCache | PixelCache, count: int) -> None:
    """Discard incompatible geometry, including indexes for an inactive mode.

    A lookup can observe a resize outside a normal step (#1374). Otherwise a
    later return to the old count could revive a tree from before that resize.
    Keep the grid and any already rebuilt indexes. Exact-only callers can
    supply just the position cache.
    """
    if hasattr(cache, "node_position_tree_cache"):
        position = cache.node_position_tree_cache
        if position is not None and position[1].n != count:
            cache.node_position_tree_cache = None
    if hasattr(cache, "node_healpix_index_cache"):
        pixels = cache.node_healpix_index_cache
        if pixels is not None and pixels.source_count != count:
            cache.node_healpix_index_cache = None
    if hasattr(cache, "node_kdtree_cache"):
        render = cache.node_kdtree_cache
        if render is not None and len(render[0]) != count:
            cache.node_kdtree_cache = None
    if hasattr(cache, "node_kdtree_relief_cache"):
        relief = cache.node_kdtree_relief_cache
        if relief is not None and relief.n != count:
            cache.node_kdtree_relief_cache = None
    if hasattr(cache, "node_hillshade_cache"):
        shade = cache.node_hillshade_cache
        if shade is not None and len(shade[2]) != count:
            cache.node_hillshade_cache = None
    if hasattr(cache, "node_biome_grid_idx_cache"):
        grid_idx = cache.node_biome_grid_idx_cache
        if grid_idx is not None and grid_idx[2] != count:
            cache.node_biome_grid_idx_cache = None


def cached_node_position_tree(cache: PositionCache | None, points: np.ndarray) -> SpatialIndex:
    """Share a settled cloud through step/load invalidation, even across fresh gathers."""
    if cache is None:
        return SpatialIndex(points)
    retain_node_count(cache, len(points))
    cached = getattr(cache, "node_position_tree_cache", None)
    if cached is not None:
        return cached[1]
    tree = SpatialIndex(points)
    cache.node_position_tree_cache = (points, tree)
    return tree


def _grid(cached: GridCache | None, nside: int, radius_m: float) -> GridCache:
    if cached is not None and cached[:2] == (nside, radius_m):
        return cached
    return nside, radius_m, healpix_grid.build(nside, planet_radius_m=radius_m)


def _radius_m(cache: PixelCache | None) -> float:
    return float(getattr(cache, "planet_radius_km", PLANET_RADIUS_KM)) * 1000.0


def cached_node_healpix_index(cache: PixelCache | None, points: np.ndarray) -> NodePixelIndex:
    """Keep the grid across steps. Refill it after the plates move."""
    if cache is not None:
        retain_node_count(cache, len(points))
    radius_m = _radius_m(cache)
    cached = cache.node_healpix_index_cache if cache is not None else None
    if cached is not None and cached.grid.planet_radius_m == radius_m:
        return cached
    nside = healpix_grid.nside_for_node_count(len(points))
    grid = _grid(cache.node_healpix_grid_cache if cache is not None else None, nside, radius_m)
    index = healpix_grid.build_node_pixel_index(grid[2], points)
    if cache is not None:
        cache.node_healpix_grid_cache = grid
        cache.node_healpix_index_cache = index
    return index


def _check_source(points: np.ndarray) -> None:
    if points.ndim != 2 or points.shape[1] != 3:
        raise ValueError("expected (N, 3) source positions")
    if not len(points):
        raise ValueError("cannot index an empty node cloud")


def resample_mode(cache: object) -> str:
    return getattr(cache, "node_cloud_resample_mode", "kdtree")


def current_index(cache: CurrentCache | None, points: np.ndarray) -> SpatialIndex | NodePixelIndex:
    _check_source(points)
    if resample_mode(cache) == "healpix":
        return cached_node_healpix_index(cache, points)
    return cached_node_position_tree(cache, points)


def current_sampler(cache: CurrentCache | None, points: np.ndarray) -> NodeSampler:
    return IndexSampler(current_index(cache, points))


def invalidate_geometry(cache: CurrentCache) -> None:
    """Drop position-dependent data before movement or after load. Grids can survive."""
    cache.node_kdtree_cache = None
    cache.node_position_tree_cache = None
    cache.node_healpix_index_cache = None
    cache.node_kdtree_relief_cache = None
    cache.node_hillshade_cache = None
    if hasattr(cache, "node_biome_grid_idx_cache"):
        cache.node_biome_grid_idx_cache = None


def render_cloud(cache: CurrentCache, fields: NodeFields) -> RenderCloud:
    """Keep the raw four-tuple as the globe mesh key, replacing it on a mode flip."""
    points, elevation, owner = fields
    cached = cache.node_kdtree_cache
    if cached is not None and cached[0] is points:
        index = cached[3]
        if resample_mode(cache) == "healpix":
            if (
                isinstance(index, NodePixelIndex)
                and index.source_count == len(points)
                and index.grid.planet_radius_m == _radius_m(cache)
            ):
                return cached
        elif isinstance(index, SpatialIndex) and index.n == len(points):
            return cached
    result = (points, elevation, owner, current_index(cache, points))
    cache.node_kdtree_cache = result
    return result


def render_sampler(cache: CurrentCache, fields: NodeFields) -> NodeSampler:
    return IndexSampler(render_cloud(cache, fields)[3])


def neighborhood(cache: CurrentCache | None, points: np.ndarray) -> NeighborhoodIndex:
    """Reuse exact work from rendering or the step before building a relief tree."""
    _check_source(points)
    if cache is not None:
        retain_node_count(cache, len(points))
    cloud = getattr(cache, "node_kdtree_cache", None)
    render = cloud[3] if cloud is not None else None
    position = getattr(cache, "node_position_tree_cache", None)
    for tree in (render, position[1] if position else None, getattr(cache, "node_kdtree_relief_cache", None)):
        if isinstance(tree, SpatialIndex) and tree.n == len(points):
            break
    else:
        tree = cached_node_position_tree(cache, points)
    if cache is not None and resample_mode(cache) == "healpix":
        cache.node_kdtree_relief_cache = tree
    return tree


# Each entry holds a strong reference to its key. Publishing whole tuples lets
# interleaved worlds evict each other without pairing one world's key with another's data.
_last_tree: tuple[Snapshot, SpatialIndex] | None = None
_last_pixels: tuple[Snapshot, NodePixelIndex] | None = None
_last_grid: GridCache | None = None
_last_query: tuple[Snapshot, np.ndarray, np.ndarray, str] | None = None


def snapshot_tree(hydro: Snapshot) -> SpatialIndex:
    global _last_tree
    cached = _last_tree
    if cached is not None and cached[0] is hydro:
        return cached[1]
    tree = SpatialIndex(hydro.points)
    _last_tree = (hydro, tree)
    return tree


def _snapshot_pixels(hydro: Snapshot) -> NodePixelIndex:
    global _last_pixels, _last_grid
    cached = _last_pixels
    if cached is not None and cached[0] is hydro:
        return cached[1]
    # Four times the linear resolution reduces coastal mask errors (#133, docs/profiling.md phase 4).
    nside = healpix_grid.nside_for_node_count(len(hydro.points), oversample=4)
    radius_m = float(getattr(hydro, "planet_radius_m", healpix_grid.PLANET_RADIUS_M))
    grid = _grid(_last_grid, nside, radius_m)
    index = healpix_grid.build_node_pixel_index(grid[2], hydro.points)
    _last_grid = grid
    _last_pixels = (hydro, index)
    return index


def snapshot_sampler(hydro: Snapshot, mode: str) -> NodeSampler:
    _check_source(hydro.points)
    return IndexSampler(_snapshot_pixels(hydro) if mode == "healpix" else snapshot_tree(hydro))


def snapshot_indices(hydro: Snapshot, xyz: np.ndarray, mode: str) -> np.ndarray:
    """Share one query across ocean, sea and ice. Reshaping first would lose identity."""
    global _last_query
    cached = _last_query
    if cached is not None and cached[0] is hydro and cached[1] is xyz and cached[3] == mode:
        return cached[2]
    rows = np.asarray(xyz)
    if rows.ndim == 0 or rows.shape[-1] != 3:
        raise ValueError("expected a final dimension of 3 for snapshot query positions")
    indices = snapshot_sampler(hydro, mode).indices(rows.reshape(-1, 3))
    _last_query = (hydro, xyz, indices, mode)
    return indices
