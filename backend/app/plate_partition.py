"""Plates laid over a cratons-first world's continents (RFC 0009, #462).

The second stage of a cratons-first layout, after `continent_layout` has placed the
continents, cores and belts on the whole-sphere `layout_lattice.Lattice`:

1. **Seeds and the starting partition.** 200 point sites are sampled without replacement
   from non-craton lattice cells, weighted by cell area, so they are random and uniform over
   the available surface. The first `num_plates` sites are plate roots; each remaining point
   and each craton polygon seed inherits the label of its nearest root. Every craton core is
   represented by all of its lattice cells in the Voronoi distance transform. Each lattice
   cell belongs to the plate of its nearest point or polygon seed. Placements are redrawn if
   a plate is disconnected or under the node floor; of `PARTITION_CANDIDATES` valid draws,
   the one with the lowest J is kept.
2. **Boundary refinement.** Boundary points move between adjacent plates while that lowers
   `J`, the length of plate-crossing links weighted by the mean `PLATE_COST_*` of their
   endpoints (ocean and belt cheap, margin and core dear), plus `PLATE_COST_LAND_LINK` where
   both ends are land. Each plate stays within
   `PLATE_AREA_BAND` of its starting area and above the node floor, cores never move, and a
   local simple-point check keeps every plate connected. Sweeps run in node order until one
   lowers nothing, or `REFINE_MAX_SWEEPS`.

The RFC's J doesn't see land, so on its own it lets boundaries split continents' interiors:
boundary length with land on both sides was 21-35% over 40 seeds, against the RFC's 25%
(analysis/issue462). Two changes address it (#462 review). `PLATE_COST_LAND_LINK` adds a cost
to every link with land at both ends, from the land mask the generator passes in, and
`PARTITION_CANDIDATES` valid starting partitions are drawn and the one with the lowest J kept.
The land cost does nothing through refinement alone, which only reaches a local minimum:
choosing between whole partitions is what lets it move a boundary off a continent.
"""

from __future__ import annotations

import heapq
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from dataclasses import replace

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree

from . import _generation_rust, trace
from .elevation_lines import PLANET_RADIUS_KM
from .layout_lattice import Lattice

# Six sub-million-km² oceanic plates reproduce the microplate tail selected for #1135.
MICROPLATE_TARGETS_KM2 = (900_000.0, 850_000.0, 800_000.0, 750_000.0, 700_000.0, 650_000.0)
MICROPLATE_MIN_CELLS = 24
MICROPLATE_MIN_SEPARATION_KM = 1_200.0

# Boundary-link costs: an ocean link is free; a belt link costs 1; a continental margin or
# craton-core link costs PLATE_COST_MARGIN. The margin cost is tuned to the land-edge measure
# (RFC 0009, Knobs).
PLATE_COST_OCEAN = 0.0
PLATE_COST_BELT = 1.0
PLATE_COST_MARGIN = 3.0
PLATE_COST_CORE = PLATE_COST_MARGIN
# Extra cost, per unit link length, of a boundary link with land at both ends. 10 against 5,
# both with 8 candidates, met the land, land-edge and mixed-plate targets together on 33 and
# 30 of 40 seeds (10 of 40 without either change); a cheaper Dijkstra path over continents,
# tried with it, made 29 (#462).
PLATE_COST_LAND_LINK = 10.0
# Valid starting partitions drawn; the lowest-J one is kept. 16 did no better than 8.
PARTITION_CANDIDATES = 8
# Refinement keeps each plate within this share of its starting Voronoi area.
PLATE_AREA_BAND = (0.75, 1.25)
REFINE_MAX_SWEEPS = 20
MAX_PARTITION_ATTEMPTS = 50
MIN_FALLBACK_PLATES = 9
POINT_SEED_COUNT = 200


class PartitionAttemptsExhausted(RuntimeError):
    """No valid starting plate partition was found at this plate count."""


@dataclass
class PlatePartition:
    """`plate` labels each lattice point (0..num_plates-1); `initial_plate` is the starting
    partition before refinement; `sites` are the plate sites. `refine_costs` is J after each
    refinement sweep, first entry the starting partition; `attempts` counts the site draws."""

    plate: np.ndarray
    initial_plate: np.ndarray
    sites: np.ndarray
    refine_costs: list[float]
    attempts: int
    microplate_hosts: dict[int, int] = dataclass_field(default_factory=dict)


def node_floor(node_density: float) -> int:
    from .merge_split import SPLIT_MIN_NODES

    return int(np.ceil(SPLIT_MIN_NODES * node_density))


def _grow_ocean_patch(lat: Lattice, seed: int, eligible: np.ndarray, target_km2: float) -> tuple[np.ndarray, float]:
    """Grow a connected patch of a host's oceanic margin from a plate-boundary seed."""
    pending = [(0.0, seed)]
    seen = {seed}
    cells = []
    area = 0.0
    while pending and area < target_km2:
        _, cell = heapq.heappop(pending)
        cells.append(cell)
        area += lat.area_km2[cell]
        start, end = lat.adj_offsets[cell : cell + 2]
        for neighbour in lat.adj_neighbours[start:end]:
            if eligible[neighbour] and neighbour not in seen:
                seen.add(int(neighbour))
                heapq.heappush(pending, (1.0 - float(lat.xyz[seed] @ lat.xyz[neighbour]), int(neighbour)))
    return np.asarray(cells, dtype=np.int64), float(area)


def add_margin_microplates(
    partition: PlatePartition,
    lat: Lattice,
    continent: np.ndarray,
    node_density: float,
    rng: np.random.Generator,
) -> PlatePartition:
    """Carve the tested six-plate microplate tail from oceanic margins (#1135).

    Each patch remains a connected plate and leaves its host above the normal node floor.
    The host's original frame seed is preserved even if refinement moved it near the edge.
    """
    labels = partition.plate.copy()
    sites = list(partition.sites)
    original_count = len(sites)
    floor = node_floor(node_density)
    min_cells = int(np.ceil(MICROPLATE_MIN_CELLS * node_density))
    ocean = continent < 0
    rows, cols = lat.adj_rows, lat.adj_neighbours
    edge = labels[rows] != labels[cols]
    seeds = np.unique(rows[edge & ocean[rows]])
    spacing_cosine = np.cos(MICROPLATE_MIN_SEPARATION_KM / PLANET_RADIUS_KM)
    hosts: dict[int, int] = {}

    for target in MICROPLATE_TARGETS_KM2:
        for seed in rng.permutation(seeds)[:100]:
            host = int(labels[seed])
            if host >= original_count or any(lat.xyz[seed] @ site > spacing_cosine for site in sites[original_count:]):
                continue
            host_mask = labels == host
            eligible = host_mask & ocean
            host_site = int(lat.tree.query(sites[host])[1])
            eligible[host_site] = False
            if not eligible[seed]:
                continue
            cells, area = _grow_ocean_patch(lat, int(seed), eligible, target)
            if area < target or len(cells) < min_cells or np.count_nonzero(host_mask) - len(cells) < floor:
                continue
            centre = lat.xyz[cells].mean(axis=0)
            centre_norm = np.linalg.norm(centre)
            if centre_norm < 1e-12:
                continue
            centre_cell = cells[int(np.argmax(lat.xyz[cells] @ (centre / centre_norm)))]
            site = lat.xyz[centre_cell]
            if any(site @ existing_site > spacing_cosine for existing_site in sites[original_count:]):
                continue
            plate_id = len(sites)
            labels[cells] = plate_id
            if label_components(lat, labels) == plate_id + 1:
                sites.append(site)
                hosts[plate_id] = host
                break
            labels[cells] = host

    return replace(partition, plate=labels, sites=np.asarray(sites), microplate_hosts=hosts)


def point_costs(continent: np.ndarray, core: np.ndarray, belt: np.ndarray) -> np.ndarray:
    """`PLATE_COST_*` per lattice point."""
    cost = np.full(len(continent), PLATE_COST_OCEAN)
    cost[continent >= 0] = PLATE_COST_MARGIN
    cost[belt] = PLATE_COST_BELT
    cost[core >= 0] = PLATE_COST_CORE
    return cost


def _link_costs(lat: Lattice, cost: np.ndarray, land: np.ndarray) -> np.ndarray:
    """Per 4-connected link, its length times the mean endpoint cost, plus
    `PLATE_COST_LAND_LINK` per unit length when both ends are land."""
    rows, cols = lat.adj_rows, lat.adj_neighbours
    return lat.adj_length_km * (0.5 * (cost[rows] + cost[cols]) + PLATE_COST_LAND_LINK * (land[rows] & land[cols]))


def boundary_cost(lat: Lattice, labels: np.ndarray, cost: np.ndarray, land: np.ndarray | None = None) -> float:
    """J: the summed cost of every plate-crossing link (see `_link_costs`)."""
    land = np.zeros(lat.size, dtype=bool) if land is None else land
    crossing = labels[lat.adj_rows] != labels[lat.adj_neighbours]
    # Each link appears once from each end.
    return 0.5 * float(_link_costs(lat, cost, land)[crossing].sum())


def label_components(lat: Lattice, labels: np.ndarray) -> int:
    """Connected components of the 4-connected lattice with links cut between labels."""
    if _generation_rust.has_kernel("label_component_count_rs"):
        return _generation_rust.label_component_count(lat.adj_offsets, lat.adj_neighbours, labels)
    rows = lat.adj_rows
    same = labels[rows] == labels[lat.adj_neighbours]
    graph = coo_matrix((np.ones(int(same.sum())), (rows[same], lat.adj_neighbours[same])), shape=(lat.size, lat.size))
    return int(connected_components(graph, directed=False)[0])


def _polygon_seed_partition(
    rng: np.random.Generator, lat: Lattice, num_plates: int, core: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    """Assign lattice cells to area-uniform point and craton-polygon Voronoi seeds.

    Each core cell participates as a seed point in the distance transform, so a craton's
    territory is measured from its whole polygon rather than its centroid. Point sites are
    sampled from non-core cells in proportion to cell area. The first `num_plates` sites root
    plate groups; every other point and each polygon seed inherits its nearest root's label.
    """
    open_indices = np.flatnonzero(core < 0)
    probabilities = lat.area_km2[open_indices].astype(float)
    probabilities /= probabilities.sum()
    point_indices = rng.choice(open_indices, size=POINT_SEED_COUNT, replace=False, p=probabilities)
    point_xyz = lat.xyz[point_indices]
    primary_xyz = point_xyz[:num_plates]
    point_owner = np.argmax(point_xyz @ primary_xyz.T, axis=1).astype(np.int64)
    point_owner[:num_plates] = np.arange(num_plates)

    craton_ids = np.unique(core[core >= 0])
    polygon_xyz = np.empty((len(craton_ids), 3), dtype=float)
    polygon_sources = []
    for i, craton_id in enumerate(craton_ids):
        members = np.flatnonzero(core == craton_id)
        polygon_xyz[i] = lat.xyz[members].mean(axis=0)
        polygon_xyz[i] /= np.linalg.norm(polygon_xyz[i])
        polygon_sources.append(lat.xyz[members])

    polygon_owner = (
        np.argmax(polygon_xyz @ primary_xyz.T, axis=1).astype(np.int64)
        if len(polygon_xyz)
        else np.zeros(0, dtype=np.int64)
    )
    if polygon_sources:
        core_xyz = np.concatenate(polygon_sources)
        core_owner = np.concatenate(
            [polygon_owner[i] * np.ones(len(points), dtype=np.int64) for i, points in enumerate(polygon_sources)]
        )
    else:
        core_xyz = np.zeros((0, 3), dtype=float)
        core_owner = np.zeros(0, dtype=np.int64)

    seed_xyz = np.concatenate([point_xyz, core_xyz])
    seed_owner = np.concatenate([point_owner, core_owner])
    if _generation_rust.has_kernel("nearest_seed_labels_rs"):
        return _generation_rust.nearest_seed_labels(lat.xyz, seed_xyz, seed_owner), primary_xyz
    return _seed_labels_python(lat.xyz, seed_xyz, seed_owner), primary_xyz


def _seed_labels_python(xyz: np.ndarray, seed_xyz: np.ndarray, seed_owner: np.ndarray) -> np.ndarray:
    """Nearest-seed labels via `cKDTree`, with the native path's tie contract.

    Both paths resolve a cell exactly equidistant from several seeds to the
    lowest seed index (#1042 review); `cKDTree` alone promises no tie order,
    which would make a seeded world depend on whether the extension is
    installed. Non-tied cells keep the tree's answer untouched; only the rare
    tied cells are re-resolved against every seed.
    """
    if len(seed_xyz) == 1:
        return seed_owner[np.zeros(len(xyz), dtype=np.int64)]
    dist, nearest = cKDTree(seed_xyz).query(xyz, k=2, workers=-1)
    labels = seed_owner[nearest[:, 0]]
    tied = np.flatnonzero(dist[:, 0] == dist[:, 1])
    # Small chunks: the (cells, seeds, 3) distance broadcast stays bounded
    # however many cells tie (26 measured at density 4, but a symmetric seed
    # set could tie thousands).
    for start in range(0, len(tied), 128):
        cells = tied[start : start + 1024]
        d2 = ((xyz[cells, None, :] - seed_xyz[None, :, :]) ** 2).sum(axis=2)
        lowest_tied = np.where(d2 == d2.min(axis=1, keepdims=True), np.arange(len(seed_xyz)), len(seed_xyz)).min(axis=1)
        labels[cells] = seed_owner[lowest_tied]
    return labels


def _is_simple(p, label, labels, adj_offsets, adj_neighbours, ring_offsets, ring_neighbours):
    """Whether `p`'s `label` edge neighbours stay connected through its 1-ring once `p`
    leaves, moving only along edge links between same-label ring points."""
    ring = ring_neighbours[ring_offsets[p] : ring_offsets[p + 1]]
    members = np.empty(len(ring), dtype=np.int64)
    m = 0
    for q in ring:
        if labels[q] == label:
            members[m] = q
            m += 1
    if m == 0:
        return True
    seen = np.zeros(m, dtype=np.bool_)
    stack = np.empty(m, dtype=np.int64)
    # Start the search from an edge neighbour of p with the label.
    start = -1
    for idx in range(m):
        q = members[idx]
        for e in range(adj_offsets[p], adj_offsets[p + 1]):
            if adj_neighbours[e] == q:
                start = idx
                break
        if start >= 0:
            break
    if start < 0:
        return True
    seen[start] = True
    stack[0] = start
    top = 1
    while top > 0:
        top -= 1
        q = members[stack[top]]
        for e in range(adj_offsets[q], adj_offsets[q + 1]):
            r = adj_neighbours[e]
            for idx in range(m):
                if not seen[idx] and members[idx] == r:
                    seen[idx] = True
                    stack[top] = idx
                    top += 1
    for e in range(adj_offsets[p], adj_offsets[p + 1]):
        q = adj_neighbours[e]
        if labels[q] != label:
            continue
        for idx in range(m):
            if members[idx] == q and not seen[idx]:
                return False
    return True


def _refine(
    labels, frozen, link_cost, area, adj_offsets, adj_neighbours, ring_offsets, ring_neighbours, area_lo, area_hi, node_floor, max_sweeps, j_start
):
    """Greedy boundary sweeps lowering J; returns J after each sweep (see the module docstring).
    The fallback for `refine_boundaries_rs`, which matches it bit for bit (#1043)."""
    n_plates = len(area_lo)
    plate_area = np.zeros(n_plates)
    plate_nodes = np.zeros(n_plates, dtype=np.int64)
    for p in range(len(labels)):
        plate_area[labels[p]] += area[p]
        plate_nodes[labels[p]] += 1
    history = [j_start]
    j = j_start
    candidates = np.empty(8, dtype=np.int64)
    released = np.empty(8)
    for _ in range(max_sweeps):
        moved = False
        for p in range(len(labels)):
            if frozen[p]:
                continue
            a = labels[p]
            # Moving p from `a` to a neighbouring plate `b` makes p's links to `a` start
            # crossing (`exposed`) and its links to `b` stop crossing (`released[b]`).
            n_cand = 0
            exposed = 0.0
            for e in range(adj_offsets[p], adj_offsets[p + 1]):
                q = adj_neighbours[e]
                if labels[q] == a:
                    exposed += link_cost[e]
                    continue
                found = -1
                for k in range(n_cand):
                    if candidates[k] == labels[q]:
                        found = k
                if found < 0:
                    candidates[n_cand] = labels[q]
                    released[n_cand] = 0.0
                    found = n_cand
                    n_cand += 1
                released[found] += link_cost[e]
            if n_cand == 0:
                continue
            if plate_area[a] - area[p] < area_lo[a] or plate_nodes[a] - 1 < node_floor:
                continue
            # The move that lowers J most (negative change), lowest plate id on a tie.
            best = -1
            best_cost_change = -1e-9
            for k in range(n_cand):
                b = candidates[k]
                cost_change = exposed - released[k]
                if plate_area[b] + area[p] > area_hi[b]:
                    continue
                if cost_change < best_cost_change or (best >= 0 and cost_change == best_cost_change and b < candidates[best]):
                    best = k
                    best_cost_change = cost_change
            if best < 0:
                continue
            if not _is_simple(p, a, labels, adj_offsets, adj_neighbours, ring_offsets, ring_neighbours):
                continue
            b = candidates[best]
            labels[p] = b
            plate_area[a] -= area[p]
            plate_area[b] += area[p]
            plate_nodes[a] -= 1
            plate_nodes[b] += 1
            j += best_cost_change
            moved = True
        history.append(j)
        if not moved:
            break
    return history


def refine_boundaries(
    lat: Lattice, labels: np.ndarray, cost: np.ndarray, frozen: np.ndarray, floor: int, land: np.ndarray | None = None
) -> tuple[np.ndarray, list[float]]:
    """Step 2: `labels` after the boundary sweeps, and J before and after each sweep."""
    land = np.zeros(lat.size, dtype=bool) if land is None else land
    labels = labels.astype(np.int64).copy()
    n_plates = int(labels.max()) + 1
    start_area = np.bincount(labels, weights=lat.area_km2, minlength=n_plates)
    args = (
        labels,
        frozen.astype(np.bool_),
        _link_costs(lat, cost.astype(np.float64), land),
        lat.area_km2.astype(np.float64),
        lat.adj_offsets,
        lat.adj_neighbours,
        lat.ring_offsets,
        lat.ring_neighbours,
        PLATE_AREA_BAND[0] * start_area,
        PLATE_AREA_BAND[1] * start_area,
        floor,
        REFINE_MAX_SWEEPS,
        boundary_cost(lat, labels, cost, land),
    )
    if _generation_rust.has_kernel("refine_boundaries_rs"):
        history = _generation_rust.refine_boundaries(*args)
    else:
        history = _refine(*args)
    return labels, list(history)


def partition_plates(
    rng: np.random.Generator,
    lat: Lattice,
    num_plates: int,
    continent: np.ndarray,
    core: np.ndarray,
    belt: np.ndarray,
    node_density: float = 1.0,
    land: np.ndarray | None = None,
) -> PlatePartition:
    """Plates over the continents `continent`/`core`/`belt` (per lattice point, as
    `continent_layout` builds them), deterministic in `rng`. `land` is the generator's land
    mask, which `PLATE_COST_LAND_LINK` reads; without it no link counts as land."""
    land = np.zeros(lat.size, dtype=bool) if land is None else land
    floor = node_floor(node_density)
    cost = point_costs(continent, core, belt)
    candidates: list[tuple[float, int, np.ndarray, np.ndarray]] = []
    for attempt in range(1, MAX_PARTITION_ATTEMPTS + 1):
        labels, sites = _polygon_seed_partition(rng, lat, num_plates, core)
        if np.bincount(labels, minlength=num_plates).min() >= floor and label_components(lat, labels) == num_plates:
            candidates.append((boundary_cost(lat, labels, cost, land), attempt, labels, sites))
            if len(candidates) == PARTITION_CANDIDATES:
                break
    if not candidates:
        raise PartitionAttemptsExhausted(f"no valid {num_plates}-plate polygon-seed partition in {MAX_PARTITION_ATTEMPTS} attempts")
    _, attempts, initial, sites = min(candidates, key=lambda c: (c[0], c[1]))
    labels, history = refine_boundaries(lat, initial, cost, core >= 0, floor, land)
    return PlatePartition(plate=labels, initial_plate=initial, sites=sites, refine_costs=history, attempts=attempts)


@trace.traced("Dividing the sphere into plates", trace.LAYOUT, user=True)
def partition_plates_with_fallback(
    rng: np.random.Generator,
    lat: Lattice,
    num_plates: int,
    continent: np.ndarray,
    core: np.ndarray,
    belt: np.ndarray,
    node_density: float = 1.0,
    land: np.ndarray | None = None,
) -> PlatePartition:
    """Retry an exhausted partition with fewer plates, keeping the geography fixed (#774)."""
    minimum = min(num_plates, MIN_FALLBACK_PLATES)
    for count in range(num_plates, minimum - 1, -1):
        try:
            return partition_plates(rng, lat, count, continent, core, belt, node_density, land)
        except PartitionAttemptsExhausted:
            if count == minimum:
                raise
    raise AssertionError("plate count must be positive")  # unreachable for valid inputs
