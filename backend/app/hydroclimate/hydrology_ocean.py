"""Ocean connectivity over supplied node arrays, without world or plate imports (#1193)."""

from __future__ import annotations

import numpy as np

from ..elevation_lines import PLANET_RADIUS_KM
from ..spatial_index import SpatialIndex, query_workers
from . import _glacier_rust

# Same 8-neighbor D8 structure as a regular grid's adjacency -- the graph every algorithm
# below runs on.
FLOW_NEIGHBOR_COUNT = 8


# `connected_ocean_mask`'s rule for a below-sea-level body that isn't joined to the largest
# one: it is ocean too when it is ocean-sized, at least `ENCLOSED_OCEAN_MIN_AREA_KM2`, not by
# its share of the largest body (#758). The old rule (5% of the largest component's nodes) left
# a 15.1 million km^2 basin of young, still-spreading oceanic crust a lake at 4.7%: no currents,
# ocean temperature or ocean-strength humidity, and the share moved whenever the main ocean
# did. A body cut off from the main ocean is still an ocean at this size, for climate: the lake
# model has no circulation or heat capacity to give a body the size of the Arctic Ocean. The
# cost is that its surface is held at sea level, as a strait too narrow for the node graph
# would hold it, whatever its real sill (that basin's sits about 1.4 km above sea level at node
# centres).
#
# Area alone, not crust: a drowned continental shelf tens of millions of km^2 across splits
# from and rejoins the main ocean across a one-cell land bridge, and a crust test made it a dry
# lake each time it split, moving sea level by 170 m in one step
# (test_sea_level_and_land_carry_over_and_the_world_keeps_stepping's 41-47 million km^2 shelf).
# 8 million km^2 is about half the Arctic Ocean and larger than any of Earth's marginal seas
# (the Philippine and Coral Seas, about 5 million km^2). It sits in a wide gap on nine mature
# saves: no other enclosed body exceeded 2.4 million km^2 except a 5.0 million km^2 one on a
# world whose sea level stands at +4,856 m, and the basin above is 15.1 million
# (`bin/debug/survey_enclosed_basins.py`, `analysis/issue758/`).
# In km^2 rather than nodes, so the rule doesn't move with node density (design principle 4).
ENCLOSED_OCEAN_MIN_AREA_KM2 = 8.0e6


# Hysteresis: a body that held last step's ocean stays ocean down to this area. Without it a
# body near the threshold flips class whenever sea level or a strait moves its area a few
# percent, and every flip moves its whole volume between the lake and ocean budgets -- the
# flicker the old share rule was itself introduced to stop (an 11,151-node basin oscillating
# in and out of the lake list as the strait to the main ocean opened and closed). The same
# test keeps a piece that splits off the main ocean as ocean. Half the entry area, still above
# every enclosed lake the survey found.
ENCLOSED_OCEAN_KEEP_AREA_KM2 = 4.0e6


# "Held last step's ocean" means most of the body was ocean, not any one cell (#758 review):
# `prior_ocean` is a nearest-neighbour resample, so a cell or two can alias across a
# one-cell ridge, and a single aliased cell must not drop a 4-8 million km^2 lake to the
# keep-area threshold -- latched, its own cells become next step's prior and it would hold
# itself ocean until it shrank under the keep area. A body that splits off the main ocean
# overlaps almost completely, so a majority (by area) keeps it ocean.
ENCLOSED_OCEAN_KEEP_OVERLAP_FRACTION = 0.5


def _build_neighbor_graph(points: np.ndarray, *, tree: SpatialIndex | None = None) -> np.ndarray:
    """Contiguous D8 k-nearest neighbours; the caller may supply its cached index (#1193)."""
    n = len(points)
    k = min(FLOW_NEIGHBOR_COUNT, n - 1)
    tree = SpatialIndex(points) if tree is None else tree
    _, neighbor_idx = tree.query(points, k=k + 1, workers=query_workers(n))
    # Drop self and copy the strided view once for all native consumers (#1043).
    return np.ascontiguousarray(neighbor_idx[:, 1:], dtype=np.int64)


def _below_sea_components_kernel(below: np.ndarray, neighbor_idx: np.ndarray) -> np.ndarray:
    """Union-find over the `neighbor_idx` edges joining two `below` nodes, labelled in
    order of each component's lowest node index."""
    n, k = neighbor_idx.shape
    parent = np.arange(n)
    for i in range(n):
        if not below[i]:
            continue
        for j in range(k):
            nb = neighbor_idx[i, j]
            if not below[nb]:
                continue
            ri = i
            while parent[ri] != ri:
                parent[ri] = parent[parent[ri]]
                ri = parent[ri]
            rj = nb
            while parent[rj] != rj:
                parent[rj] = parent[parent[rj]]
                rj = parent[rj]
            if ri != rj:
                parent[ri] = rj
    labels = np.empty(n, dtype=np.int32)
    root_label = np.full(n, -1, dtype=np.int32)
    count = 0
    for i in range(n):
        r = i
        while parent[r] != r:
            parent[r] = parent[parent[r]]
            r = parent[r]
        if root_label[r] < 0:
            root_label[r] = count
            count += 1
        labels[i] = root_label[r]
    return labels


def _below_sea_components(below: np.ndarray, neighbor_idx: np.ndarray, *, rust_graph=None) -> np.ndarray:
    """Connected-component label per node over the `neighbor_idx` edges joining two
    below-sea-level nodes. Shared by `connected_ocean_mask` and
    `force_earth_strait_connections`, which must agree on the components.

    A union-find over the neighbor table (#147: the glacier march asks once per substep,
    and building a sparse graph for `scipy.sparse.csgraph.connected_components` each time
    cost more than the labelling). Labels are numbered by each component's lowest node,
    as scipy numbers them, so callers that pick a component by label see no change."""
    if _glacier_rust.RUST_AVAILABLE:
        return _glacier_rust.below_sea_components(below, neighbor_idx, rust_graph=rust_graph)
    return _below_sea_components_kernel(
        np.ascontiguousarray(below, dtype=np.bool_), np.ascontiguousarray(neighbor_idx, dtype=np.int64)
    )


def connected_ocean_mask(
    points: np.ndarray,
    elevation: np.ndarray,
    sea_level_m: float,
    neighbor_idx: np.ndarray | None = None,
    *,
    areas_m2: np.ndarray | None = None,
    prior_ocean: np.ndarray | None = None,
    rust_graph=None,
    enclosed_min_area_km2: float = ENCLOSED_OCEAN_MIN_AREA_KM2,
    enclosed_keep_area_km2: float = ENCLOSED_OCEAN_KEEP_AREA_KM2,
    enclosed_keep_overlap_fraction: float = ENCLOSED_OCEAN_KEEP_OVERLAP_FRACTION,
    planet_radius_km: float = PLANET_RADIUS_KM,
) -> np.ndarray:
    """Per-node bool, True only where a node is both below sea level *and* part of the world
    ocean -- the single largest connected below-sea-level body, plus any other body that is an
    enclosed ocean (`_enclosed_ocean_components`: at least `ENCLOSED_OCEAN_MIN_AREA_KM2`, or
    `ENCLOSED_OCEAN_KEEP_AREA_KM2` for a body that was ocean last step; see those constants for
    why). Found by a connected-components pass
    (`scipy.sparse.csgraph`, same tool `plates.node_components` uses) over the k-NN graph
    restricted to below-sea-level nodes. Every *other* below-sea-level region -- an enclosed
    interior depression that erosion or plate deformation dropped beneath sea level without
    ever connecting it to open water -- comes back False, so hydrology treats it as an ordinary
    endorheic basin (rivers pool there and silt it in, see lakes.py) and biome/climate code
    stops painting it as shallow ocean.

    `areas_m2` is each node's area (equal cells over the sphere when omitted), and
    `prior_ocean` last step's ocean resampled onto these nodes (no hysteresis when omitted). `neighbor_idx` (this module's own FLOW_NEIGHBOR_COUNT graph) is reused when
    passed, else a fresh graph is built from `points`. Returns the bare `elevation <=
    sea_level_m` mask unchanged when there are too few nodes to build a graph, or when every
    below-sea-level node is already one connected body -- the ordinary single-ocean world, the
    common case."""
    below = elevation <= sea_level_m
    n = len(elevation)
    if areas_m2 is not None and len(areas_m2) != n:
        raise ValueError(f"areas_m2 has {len(areas_m2)} entries for {n} nodes")
    if prior_ocean is not None and len(prior_ocean) != n:
        raise ValueError(f"prior_ocean has {len(prior_ocean)} entries for {n} nodes")
    if n == 0 or not below.any() or below.all():
        return below
    if neighbor_idx is None:
        if n <= FLOW_NEIGHBOR_COUNT:
            return below
        neighbor_idx = _build_neighbor_graph(points)

    if _glacier_rust.RUST_AVAILABLE and enclosed_keep_overlap_fraction == 0.5:
        return _glacier_rust.connected_ocean_mask(
            elevation,
            sea_level_m,
            neighbor_idx,
            areas_m2=areas_m2,
            prior_ocean=prior_ocean,
            enclosed_min_area_km2=enclosed_min_area_km2,
            enclosed_keep_area_km2=enclosed_keep_area_km2,
            planet_radius_km=planet_radius_km,
            rust_graph=rust_graph,
        )

    labels = _below_sea_components(below, neighbor_idx)

    below_idx = np.nonzero(below)[0]
    below_labels = labels[below_idx]
    if np.unique(below_labels).size <= 1:
        return below  # every below-sea-level node is one connected ocean already
    counts = np.bincount(below_labels)
    # The largest component (by area, matching the enclosed-basin rule below; on a
    # variable-density node cloud the largest by node count need not be the largest body)
    # is always ocean, whatever its floor -- the enclosed-basin rule only gates whether some
    # *other* component also counts, and must not demote the whole ocean to "no ocean at
    # all" on a small world, toy test fixtures included.
    qualifies, component_area_m2 = _enclosed_ocean_components(
        below_idx, below_labels, len(counts), n,
        areas_m2=areas_m2, prior_ocean=prior_ocean,
        enclosed_min_area_km2=enclosed_min_area_km2,
        enclosed_keep_area_km2=enclosed_keep_area_km2,
        enclosed_keep_overlap_fraction=enclosed_keep_overlap_fraction,
        planet_radius_km=planet_radius_km,
    )
    qualifies[component_area_m2.argmax()] = True
    ocean_labels = np.nonzero(qualifies)[0]
    return below & np.isin(labels, ocean_labels)


def _enclosed_ocean_components(
    below_idx: np.ndarray,
    below_labels: np.ndarray,
    n_labels: int,
    n: int,
    *,
    areas_m2: np.ndarray | None,
    prior_ocean: np.ndarray | None,
    enclosed_min_area_km2: float = ENCLOSED_OCEAN_MIN_AREA_KM2,
    enclosed_keep_area_km2: float = ENCLOSED_OCEAN_KEEP_AREA_KM2,
    enclosed_keep_overlap_fraction: float = ENCLOSED_OCEAN_KEEP_OVERLAP_FRACTION,
    planet_radius_km: float = PLANET_RADIUS_KM,
) -> np.ndarray:
    """Per component label, whether it is an enclosed ocean: at least
    `ENCLOSED_OCEAN_MIN_AREA_KM2`, or `ENCLOSED_OCEAN_KEEP_AREA_KM2` when most of its area
    was ocean last step (`prior_ocean`; see `ENCLOSED_OCEAN_KEEP_OVERLAP_FRACTION`).
    Also returns each component's area in m^2, so the caller can pick the largest body by
    area rather than by node count."""
    node_area = (
        np.asarray(areas_m2, dtype=float)[below_idx] if areas_m2 is not None
        else np.full(len(below_idx), 4.0 * np.pi * (planet_radius_km * 1000.0) ** 2 / n)
    )
    area_m2 = np.bincount(below_labels, weights=node_area, minlength=n_labels)
    prior_ocean_area_m2 = (
        np.bincount(
            below_labels,
            weights=np.where(np.asarray(prior_ocean, dtype=bool)[below_idx], node_area, 0.0),
            minlength=n_labels,
        )
        if prior_ocean is not None else np.zeros(n_labels)
    )
    was_ocean = prior_ocean_area_m2 >= enclosed_keep_overlap_fraction * area_m2
    threshold_m2 = np.where(was_ocean, enclosed_keep_area_km2, enclosed_min_area_km2) * 1e6
    return area_m2 >= threshold_m2, area_m2
