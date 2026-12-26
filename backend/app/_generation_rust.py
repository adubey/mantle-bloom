"""Rust world-generation kernels (#1042)."""

import numpy as np

from ._native import require_rust

_rust = require_rust(
    "label_component_count_rs", "nearest_distance_rs", "nearest_seed_labels_rs", "priority_flood_rs",
    "refine_boundaries_rs",
)


# Brute-force nearest in Rust beats a `cKDTree` build plus query only while the
# source set is small (measured crossover near 500 sources at lattice scale,
# #1042); larger source sets keep the tree. Raising this constant changes
# which call sites take the native path, and the native path resolves exact
# distance ties by lowest source index where `cKDTree` promises nothing --
# so it can change generated output (e.g. `synthetic_relief.leading_edge`'s
# nearest-ocean source), not just speed. Treat changes as model changes.
NEAREST_RUST_MAX_SOURCES = 512


def use_nearest(sources) -> bool:
    """Whether the Rust brute-force nearest should replace a `cKDTree` query."""
    return len(sources) <= NEAREST_RUST_MAX_SOURCES


def _f64(a):
    return np.ascontiguousarray(a, dtype=np.float64)


def _i64(a):
    return np.ascontiguousarray(a, dtype=np.int64)


def _xyz(a):
    return np.ascontiguousarray(a, dtype=np.float64).reshape(-1, 3)


def priority_flood(indptr, indices, rise, seeds_level, elevation):
    """Lowest drainage level per node; `rise` may be None for a level flood."""
    return _rust.priority_flood_rs(
        _i64(indptr), _i64(indices), None if rise is None else _f64(rise), _f64(seeds_level), _f64(elevation)
    )


def nearest_distance(sources, points, planet_radius_km=6371.0):
    """(distance km, source index) of the nearest source per point."""
    dist, index = _rust.nearest_distance_rs(
        _xyz(sources), _xyz(points), float(planet_radius_km),
    )
    return dist, index


def nearest_seed_labels(xyz, seeds, seed_owner):
    """Owner label of the nearest seed per point, from a Rust k-d tree."""
    return _rust.nearest_seed_labels_rs(_xyz(xyz), _xyz(seeds), _i64(seed_owner))


def label_component_count(offsets, neighbours, labels):
    """Connected components of the lattice graph with links cut between labels."""
    return int(_rust.label_component_count_rs(_i64(offsets), _i64(neighbours), _i64(labels)))


def refine_boundaries(labels, frozen, link_cost, area, adj_offsets, adj_neighbours, ring_offsets, ring_neighbours,
                      area_lo, area_hi, node_floor, max_sweeps, j_start):
    """`plate_partition._refine`'s greedy boundary sweeps; updates `labels` (contiguous int64)
    in place and returns J before and after each sweep."""
    return _rust.refine_boundaries_rs(
        labels, np.ascontiguousarray(frozen, dtype=np.bool_), _f64(link_cost), _f64(area),
        _i64(adj_offsets), _i64(adj_neighbours), _i64(ring_offsets), _i64(ring_neighbours),
        _f64(area_lo), _f64(area_hi), int(node_floor), int(max_sweeps), float(j_start),
    )
