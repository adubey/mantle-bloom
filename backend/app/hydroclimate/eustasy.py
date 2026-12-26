"""Eustatic (whole-ocean) sea level: `World.sea_level_m` derived from a conserved ocean
water *volume* against the world's current hypsometry, rather than pinned at a fixed value.

Every `is_ocean` / coastline / bathymetry check in the codebase reads `world.sea_level_m`
directly (see `World.sea_level_m`), so making sea level respond to tectonics is just
recomputing that one number each step: tectonics deepens ocean basins (sea-floor spreading,
subduction) and thins/drowns continental crust, erosion planes highlands into the sea -- all
of which change how much basin volume the same water fills, hence where the shoreline sits.
Without this, a fixed sea level means every bit of continental subsidence or new deep ocean
floor is a permanent, uncompensated loss of dry land (GitHub issue #120, "Land fraction slowly
declines"): on the real Earth, opening an ocean basin drops sea level and hands that land
back as continental freeboard.

Model. The ocean's water volume is `V_ocean = sum_i A_i * max(0, sea_level - z_i)` over every
node *actually part of the connected ocean* -- see `_ocean_connected_mask` below for why
"actually part of," not just "below `sea_level`," matters. `A_i` is each node's accounting
area (`Plate.accounting_areas_m2`): exact cell areas, since cells are not equal-area and
their count changes with topology -- a nominal-area budget drifts whenever water moves
between cells of different sizes, in effect adding or removing ocean water (issue #257).

`World.ocean_water_volume_m3` holds the world's *total* surface-water budget `V_total` (m^3),
snapshot once at generation (from the flat starting sea level, with no ice or lakes yet) and
conserved forever after. Each step `update_sea_level` splits that budget into the part locked
up on land -- `W_trapped`, the water frozen into ice caps / glaciers / mountain-top ice plus
what's standing in lakes and seas (`trapped_water_volume_m3`) -- and the rest, which is the
ocean, then solves the monotonic 1-D equation `ocean_water_volume(h) == V_total - V_trapped`
for the new `h`. Adding deep ocean floor raises `ocean_water_volume(h)` at every `h`, so the
solved `h` drops -- the eustatic fall a spreading basin produces; growing an ice age's ice
sheets, or a landlocked sea filling up, raises `V_trapped`, which drops `h` the same way --
glacio-eustasy, the ~120 m Pleistocene sea-level swing, generalized to any water taken out of
circulation. The user's sea-level slider (`POST /world/controls`) sets `V_total` to whatever
value floats the *current* hypsometry (and its *current* trapped water) at the requested
level, which then persists and is itself conserved going forward.

**Why the ocean's own volume must be connectivity-restricted, not just "below `h`."** A
landlocked lake or sea's floor routinely sits below the world's current `sea_level_m` -- a
rift basin that dropped out from under an old shoreline, or simply an ocean-floor-deep trench
a rising barrier has since sealed off from the world ocean (see hydrology.connected_ocean_mask
/lakes.py's own SEA_MAX_DEPTH_M comment for a real example: a 4.84M km^2, 4,626 m deep closed
basin on a 286 My save). That basin's own water is already counted, for real, via
`trapped_water_volume_m3`'s measured `lake_depth` -- but naively summing `max(0, h - z_i)` over
*every* node below `h`, connected or not, double-books it: the solve then reads that basin's
entire sub-`h` volume as "free" ocean depth requiring no water budget at all, so *less* of the
conserved budget is needed to reach the same `h` -- silently lowering every world's solved sea
level below its true value, worse the deeper and more numerous its closed basins get over a
long run (confirmed directly on a 161 My save, seed 349936951: restricting the sum to the
connected ocean raised the solved level by over 100 m). `_ocean_connected_mask` is what
excludes those nodes; `ocean_water_volume_m3`/`_solve_sea_level_connected` are `total_water_
volume_m3`/`solve_sea_level` narrowed to it, used by every `World`-level entry point below.
`total_water_volume_m3`/`solve_sea_level` themselves stay the bare, connectivity-oblivious
primitives (exercised directly by this module's own unit tests) -- restricting *which* nodes
they sum over is entirely the caller's job.

**Ice counts only above flotation (RFC 0015 D6, #917).** The connected-ocean mask is
elevation-only, so it includes every marine cell that carries ice. Grounded marine ice fills
the capacity under it with ice, and floating ice displaces its own mass of liquid, so
counting that capacity as open ocean *and* debiting the ice's whole water equivalent books
the same water twice. The solve instead balances liquid water: each connected cell holds
`max(0, (h - z) - 0.917 H)` of liquid at the candidate level `h`, against
`V_total - V_trapped`, where `V_trapped` still carries the ice's full water equivalent. That
is the debit `max(0, 0.917 H - D)` per cell with the water depth `D = max(0, h - z)` taken at
the level being solved, not last step's: floating ice, and ice grounded exactly at flotation,
leave sea level unchanged, and land ice (`D` = 0) keeps `0.917 H`.
"""

from __future__ import annotations

import heapq
from typing import TYPE_CHECKING

import numpy as np

from .. import planet, trace
from . import _glacier_rust, hydrology
from ..elevation_lines import line_spacing_rad

if TYPE_CHECKING:
    from ..world import World

# Bisection tolerance for the sea-level solve: this many metres of water over one mean-sized
# node, i.e. `_SOLVE_TOLERANCE_M * mean(A_i)` m^3. The ocean volume is ~1e5-1e7 such units for
# a real world, so this is a very tight relative tolerance and the solve still converges in
# ~40 iterations (each a single vectorized sum).
_SOLVE_TOLERANCE_M = 1.0
_SOLVE_MAX_ITERS = 80

# Ice is ~91.7% the density of liquid water, so a metre of `glacier_depth` (stored as a
# metre-of-ice column, see hydrology.py) holds this much liquid-water column taken from the
# ocean. Lake water is already liquid, so it counts 1:1. Applied in `ice_water_column_m`.
# Sea level debits only the part of it above flotation (RFC 0015 D6, #917): see
# `_liquid_floor`.
_ICE_WATER_EQUIVALENT = 0.917

# Lake water only counts toward the trapped budget where it's a real, visible standing body,
# not the sub-metre coastal-pond dither a low-relief shelf produces (the same threshold
# hydrology.LAKE_MIN_VISIBLE_DEPTH_M draws that line at) -- "large lakes", loosely. The
# per-node depths that clear it are summed directly; no connected-component size test, since
# a genuinely large lake is exactly a wide connected patch of cleared nodes anyway.
_LAKE_MIN_TRAPPED_DEPTH_M = 1.0


def hypsometry(world: "World") -> tuple[np.ndarray, np.ndarray]:
    """`(elevations, areas_m2)`: every node's current live elevation and own area across every
    plate, concatenated in the same order -- the hypsometry the water volume is filled
    against."""
    from ..plates import collect_all_accounting_areas_m2, collect_all_elevation

    spacing_rad = line_spacing_rad(world.node_density)
    return collect_all_elevation(world.plates), collect_all_accounting_areas_m2(world.plates, spacing_rad)


def total_water_volume_m3(elevations: np.ndarray, areas_m2: np.ndarray, sea_level_m: float) -> float:
    """`sum_i A_i * max(0, sea_level - z_i)` -- the volume of water standing over the whole
    surface at `sea_level_m`. Strictly increasing in `sea_level_m`."""
    if len(elevations) == 0:
        return 0.0
    return float(np.dot(areas_m2, np.clip(sea_level_m - elevations, 0.0, None)))


def _liquid_floor(elevations: np.ndarray, ice_water_m: np.ndarray | None) -> np.ndarray:
    """The level liquid water stands on at each node: the bed `z`, raised by the ice's
    water-equivalent column `w` (RFC 0015 D6, #917). Summed below a candidate `h`,
    `max(0, h - (z + w))` is `max(0, D - w)` with `D = max(0, h - z)`: grounded marine ice
    (`w >= D`) leaves no liquid over its cell, and floating ice displaces `w` of liquid
    from it. With the ice's full `w` debited in `trapped_water_volume_m3`, this is the debit
    `max(0, w - D)`, `D` at the level being solved. Only the liquid's floor moves: which
    cells are connected ocean is still decided on bare `z` (`_ocean_connected_mask`), and
    excluding ice cells from that mask instead would change the debit. `elevations` is the
    loaded bed (`hypsometry`), since liquid sits on the deflected bed (whereas
    `ice_sheet.is_grounded` uses the unloaded bed)."""
    if ice_water_m is None:
        return elevations
    return elevations + np.clip(np.asarray(ice_water_m, dtype=float), 0.0, None)


def _uf_find(parent: np.ndarray, x: int) -> int:
    """Iterative union-find `find` with path halving -- amortized near-O(1) once `parent`
    settles, and (unlike plain recursion) has no call-stack depth to blow on a long chain."""
    while parent[x] != x:
        parent[x] = parent[parent[x]]
        x = parent[x]
    return x


def _seeded_connected_mask_kernel(neighbor_idx: np.ndarray, below: np.ndarray, seed_below: np.ndarray) -> np.ndarray:
    """Union-find core of `_seeded_connected_mask`: unions every below-`h` node with its
    below-`h` neighbors, then marks a node `True` iff it's below `h` *and* its component's root
    is reachable from some `seed_below` node. A `neighbor_idx` entry of -1 (no such neighbor --
    the padding a fixed-width neighbor table uses when a node has fewer than `k` real ones)
    is simply skipped, never treated as a real edge.

    Pure-Python fallback for `_glacier_rust.seeded_connected_mask` -- see `_seeded_connected_mask`'s
    own docstring for why union-find replaced a per-iteration `scipy.sparse` rebuild."""
    n = below.shape[0]
    k = neighbor_idx.shape[1]
    parent = np.arange(n)
    for i in range(n):
        if not below[i]:
            continue
        for j in range(k):
            nb = neighbor_idx[i, j]
            if nb < 0 or not below[nb]:
                continue
            ri = _uf_find(parent, i)
            rj = _uf_find(parent, nb)
            if ri != rj:
                parent[ri] = rj
    seed_roots = np.zeros(n, dtype=np.bool_)
    for i in range(n):
        if seed_below[i]:
            seed_roots[_uf_find(parent, i)] = True
    result = np.zeros(n, dtype=np.bool_)
    for i in range(n):
        if below[i] and seed_roots[_uf_find(parent, i)]:
            result[i] = True
    return result


def _seeded_connected_mask(
    elevations: np.ndarray, sea_level_m: float, neighbor_idx: np.ndarray, seed: np.ndarray
) -> np.ndarray:
    """Below-`sea_level_m` connectivity mask anchored to whichever below-`sea_level_m`
    component(s) currently contain a `seed` node -- last step's own real `is_ocean` -- rather
    than `hydrology.connected_ocean_mask`'s own "largest component wins" rule.

    Why not just call `connected_ocean_mask` directly at every candidate `h`: a bisection
    candidate can land well below the *real* ocean's typical floor while still being at or
    above some small closed pit's own (deeper) floor -- at that candidate, the pit is the
    *only* below-`h` component, or briefly the largest one, and "largest wins" would label the
    pit itself "ocean" for that one candidate. Since raising `h` further eventually submerges
    the real ocean and flips the largest-component label back, the naive largest-wins volume
    is not monotonic in `h` across the *whole* bisection bracket -- breaking the bisection this
    is used from (confirmed directly: a synthetic fixture with a pit deeper than the "ocean"
    converges to a wrong root under the naive rule). Anchoring to a fixed seed set instead is
    genuinely monotonic: raising `h` can only ever merge more nodes into the seed's own
    component (never remove one, see `connected_ocean_mask`'s own docstring for the same
    argument), so "how much water sits in the seed's component" only ever grows with `h`. This
    also transitively keeps an enclosed ocean basin recognized (`hydro.is_ocean` already
    includes one, from `connected_ocean_mask`'s own enclosed-basin rule, #758, so the seed set
    already covers it and the solve fills it to sea level from the ocean's budget) and
    correctly grows to include a landlocked lake/sea the instant `h` actually rises enough to
    reconnect it -- both sides of that same boundary edge then share one label, same as any
    other merge.

    Returns all-`False` when no seed node is below `h` at all (the seed's own component hasn't
    reached down this far at this candidate) -- correctly zero ocean volume for a candidate
    this deep, not a mislabeled non-ocean pit standing in for it.

    Implementation (issue #147 suggestion #1, #1043): Rust union-find
    (`_glacier_rust.seeded_connected_mask`, with pure-Python fallback
    `_seeded_connected_mask_kernel`), not a fresh `scipy.sparse.coo_matrix`/`connected_components`
    graph built from scratch on every call. Profiling `_solve_sea_level_connected`'s bisection
    (called once per world step, ~40-80 iterations to converge) found that per-call rebuild --
    re-deriving the same invariant `neighbor_idx` edge list as new Python/NumPy objects, then
    a fresh `connected_components` pass over the *entire* n-node graph -- was the single
    largest newly identified stepping hotspot, with no cache or amortization. The union-find
    kernel does the whole below-`h` union, root lookup, and seed-membership test as one pass
    over plain arrays, with no intermediate sparse-matrix object at all."""
    below = elevations <= sea_level_m
    n = len(elevations)
    if n == 0 or not below.any():
        return below
    seed_below = seed & below
    if not seed_below.any():
        return np.zeros(n, dtype=bool)
    if _glacier_rust.RUST_AVAILABLE and _glacier_rust.has_kernel("seeded_connected_mask"):
        return _glacier_rust.seeded_connected_mask(neighbor_idx, below, seed_below)
    return _seeded_connected_mask_kernel(neighbor_idx, below, seed_below)


def _flood_adjacency_kernel(neighbor_idx: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The undirected edges of a `neighbor_idx` table as CSR `(indptr, adjacency)`: every
    row's neighbors plus the reverse edges (`neighbor_idx` rows are not symmetric). A -1
    entry is padding, not an edge."""
    n, k = neighbor_idx.shape
    degree = np.zeros(n + 1, dtype=np.int64)
    for i in range(n):
        for j in range(k):
            nb = neighbor_idx[i, j]
            if nb >= 0:
                degree[i + 1] += 1
                degree[nb + 1] += 1
    indptr = np.cumsum(degree)
    fill = indptr[:-1].copy()
    adjacency = np.empty(indptr[n], dtype=np.int64)
    for i in range(n):
        for j in range(k):
            nb = neighbor_idx[i, j]
            if nb >= 0:
                adjacency[fill[i]] = nb
                fill[i] += 1
                adjacency[fill[nb]] = i
                fill[nb] += 1
    return indptr, adjacency


def flood_adjacency(neighbor_idx: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The undirected edge lists `_seeded_flood_levels` floods over. They depend on the
    node graph alone, so a caller that re-solves sea level many times on one graph (the
    glacier march) builds them once and passes them to each solve (#147)."""
    if _glacier_rust.RUST_AVAILABLE and _glacier_rust.has_kernel("flood_adjacency"):
        return _glacier_rust.flood_adjacency(neighbor_idx)
    return _flood_adjacency_kernel(np.ascontiguousarray(neighbor_idx, dtype=np.int64))


def _seeded_flood_level_kernel(
    indptr: np.ndarray, adjacency: np.ndarray, elevations: np.ndarray, seed: np.ndarray
) -> np.ndarray:
    """Per node, the lowest level `h` at which `_seeded_connected_mask_kernel` would mark it:
    the minimum over seed nodes and paths from one of the highest elevation on the path, ends
    included (inf where no seed reaches). A priority flood from every seed at its own
    elevation, over the same undirected edges the union-find joins (`flood_adjacency`). NaN
    elevations are never below any level, so they are never entered."""
    n = elevations.shape[0]
    level = np.full(n, np.inf)
    heap = [(0.0, np.int64(0))]
    heap.pop()
    for i in range(n):
        if seed[i] and elevations[i] == elevations[i]:
            level[i] = elevations[i]
            heap.append((level[i], np.int64(i)))
    heapq.heapify(heap)
    while len(heap) > 0:
        reached, i = heapq.heappop(heap)
        if reached > level[i]:
            continue
        for e in range(indptr[i], indptr[i + 1]):
            nb = adjacency[e]
            z = elevations[nb]
            if z != z:
                continue
            candidate = reached if reached > z else z
            if candidate < level[nb]:
                level[nb] = candidate
                heapq.heappush(heap, (candidate, nb))
    return level


def _seeded_flood_levels(
    elevations: np.ndarray, neighbor_idx: np.ndarray, seed: np.ndarray,
    adjacency: tuple[np.ndarray, np.ndarray] | None = None,
    rust_graph=None,
) -> np.ndarray:
    """Every candidate level's `_seeded_connected_mask` at once: the mask at `h` is exactly
    `levels <= h`. Raising `h` only ever merges nodes into the seed's component, so each node
    has one level at which it joins, and a bisection can find it once instead of re-running
    the union-find at every candidate (#147: the glacier march re-solves sea level some 24
    times a step, about 20 candidates each). `adjacency` is `flood_adjacency(neighbor_idx)`
    when the caller already holds it, else it is built here."""
    if _glacier_rust.RUST_AVAILABLE:
        return _glacier_rust.seeded_flood_levels(
            elevations, neighbor_idx, seed, adjacency=adjacency, rust_graph=rust_graph
        )
    indptr, edges = flood_adjacency(neighbor_idx) if adjacency is None else adjacency
    return _seeded_flood_level_kernel(
        indptr, edges,
        np.ascontiguousarray(elevations, dtype=np.float64),
        np.ascontiguousarray(seed, dtype=np.bool_),
    )


_DEFAULT_SEEDED_FLOOD_LEVELS = _seeded_flood_levels


def _seeded_flood_levels_is_custom() -> bool:
    return (
        _seeded_flood_levels is not _DEFAULT_SEEDED_FLOOD_LEVELS
        and getattr(_seeded_flood_levels, "__wrapped__", None) is not _DEFAULT_SEEDED_FLOOD_LEVELS
    )


def _empty_seed_anchor(elevations: np.ndarray) -> np.ndarray | None:
    """Deterministic single-node anchor for a world with no prior ocean mask.

    Rewetting a dry world has no previous `is_ocean` seed. The fresh largest-component
    classifier is not monotonic across bisection candidates (a shallow basin can briefly win
    before the deep basin floods), so anchor instead at the lowest node: raising sea level
    can only grow that basin's connected component, and shallower basins join only when the
    rising water spills over their saddles (RFC 0025 dry/wet conservation).
    """
    finite = np.isfinite(elevations)
    if not finite.any():
        return None
    index = int(np.argmin(np.where(finite, elevations, np.inf)))
    seed = np.zeros(len(elevations), dtype=bool)
    seed[index] = True
    return seed


def _seed_anchor(
    world: "World", elevations: np.ndarray,
    seed_is_ocean: np.ndarray | None, seed_neighbor_idx: np.ndarray | None,
) -> tuple[np.ndarray, np.ndarray] | None:
    """The `(neighbor_idx, seed)` pair the connected-ocean mask anchors to, or None when
    there is none and `_ocean_connected_mask` takes one of its fallbacks: an explicit,
    aligned pair first, else the hydrology cache's graph and `is_ocean`."""
    explicit_neighbor = None
    explicit_seed = None
    if (
        seed_is_ocean is not None and seed_neighbor_idx is not None
        and len(seed_is_ocean) == len(elevations) and len(seed_neighbor_idx) == len(elevations)
    ):
        explicit_neighbor = np.asarray(seed_neighbor_idx)
        explicit_seed = np.asarray(seed_is_ocean, dtype=bool)
        if explicit_seed.any():
            return explicit_neighbor, explicit_seed
    hydro = getattr(world, "hydrology_cache", None)
    points = getattr(hydro, "points", None) if hydro is not None else None
    if explicit_neighbor is not None:
        anchor = _empty_seed_anchor(elevations)
        return None if anchor is None else (explicit_neighbor, anchor)
    if points is None or len(points) != len(elevations):
        return None
    seed = getattr(hydro, "is_ocean", None)
    if seed is None or len(seed) != len(elevations):
        return None
    seed = np.asarray(seed, dtype=bool)
    if seed.any():
        return hydro.neighbor_idx, seed
    anchor = _empty_seed_anchor(elevations)
    return None if anchor is None else (hydro.neighbor_idx, anchor)


def _ocean_connected_mask(
    world: "World", elevations: np.ndarray, sea_level_m: float, areas_m2: np.ndarray | None = None,
    *,
    seed_is_ocean: np.ndarray | None = None,
    seed_neighbor_idx: np.ndarray | None = None,
) -> np.ndarray:
    """Per-node bool: is this node actually part of the connected world ocean at
    `sea_level_m` -- not merely sitting below it (see this module's own docstring for why
    that distinction is what keeps a landlocked lake/sea's volume from being double-counted).

    Anchored (`_seeded_connected_mask`) to `world.hydrology_cache.is_ocean` -- last step's own
    real ocean classification -- rather than recomputing `hydrology.connected_ocean_mask`'s
    "largest wins" rule fresh at every candidate `h` (see `_seeded_connected_mask`'s own
    docstring for why that matters for the bisection this feeds). Reuses whatever k-NN graph
    the cache already built this step (`hydro.neighbor_idx`, guaranteed the same node order as
    `elevations` -- both ultimately walk `world.plates` in the same plate-major order, see
    plates.gather_node_positions) rather than paying to rebuild one from scratch.

    Falls back to `hydrology.connected_ocean_mask` itself (no seed available yet) when the
    cache has no usable `is_ocean` of its own -- e.g. a world with no ocean at all -- and to
    the bare below-`sea_level_m` mask, the old connectivity-oblivious behaviour, whenever
    there's no usable cache at all: world generation (no step has run), or a save from before
    `hydrology_cache` existed. An explicit `(seed_is_ocean, seed_neighbor_idx)` pair -- the
    march's own current-step ocean mask and graph -- bypasses the cache entirely, so a
    mid-step re-solve never reads last step's ocean or degrades to the blind mask on a
    changed node cloud (#806 review).

    The mask is elevation-only, so ice-covered marine cells stay in it. Sea level's ice debit
    (`_liquid_floor`, RFC 0015 D6) relies on that: it removes the capacity the ice fills from
    those cells, so excluding ice cells here would change the debit too."""
    anchor = _seed_anchor(world, elevations, seed_is_ocean, seed_neighbor_idx)
    if anchor is not None:
        return _seeded_connected_mask(elevations, sea_level_m, *anchor)
    hydro = getattr(world, "hydrology_cache", None)
    points = getattr(hydro, "points", None) if hydro is not None else None
    if points is None or len(points) != len(elevations):
        return elevations <= sea_level_m
    # No seed to anchor to: classify fresh, with the caller's real cell areas when it
    # has them, so the enclosed-ocean area rule (#758) measures the same bodies as
    # hydrology's own classification. Without areas it falls back to equal-area cells,
    # and without a prior ocean there is no hysteresis, so a body within resampling
    # noise of the threshold can classify differently here than in hydrology -- only
    # reachable before the first hydrology step, when no budget depends on it yet.
    from .. import planet

    return hydrology.connected_ocean_mask(
        hydro.points, elevations, sea_level_m, hydro.neighbor_idx, areas_m2=areas_m2,
        planet_radius_km=planet.radius_km(world),
    )


def ocean_water_volume_m3(
    world: "World", elevations: np.ndarray, areas_m2: np.ndarray, sea_level_m: float,
    *, seed_is_ocean: np.ndarray | None = None, seed_neighbor_idx: np.ndarray | None = None,
    ice_water_m: np.ndarray | None = None,
) -> float:
    """`total_water_volume_m3`, restricted to nodes that are actually the connected ocean at
    `sea_level_m` (see `_ocean_connected_mask`) -- the quantity the eustasy solve actually
    means by "the ocean's own volume." A closed basin's own below-`sea_level_m` footprint
    contributes nothing here even when its floor plunges far deeper than `sea_level_m` itself:
    it either holds no water at all (a dry catchment, however deep), or holds real, measured
    water already accounted for by `trapped_water_volume_m3`. With `ice_water_m` (each node's
    ice as a water-equivalent column, `ice_water_column_m`) it is the *liquid* ocean, without
    the capacity the ice occupies (`_liquid_floor`); without it, the geometric capacity."""
    mask = _ocean_connected_mask(
        world, elevations, sea_level_m, areas_m2=areas_m2,
        seed_is_ocean=seed_is_ocean, seed_neighbor_idx=seed_neighbor_idx,
    )
    floor = _liquid_floor(elevations, ice_water_m)
    return total_water_volume_m3(floor[mask], areas_m2[mask], sea_level_m)


def _bisect_sea_level(
    elevations: np.ndarray, areas_m2: np.ndarray, water_volume_m3: float, volume_at,
    bracket: tuple[float, float] | None = None,
    *, floor_max: float | None = None,
) -> float:
    """The `h` with `volume_at(h) == water_volume_m3`, for a `volume_at` that is 0 at `min z`
    and strictly increasing above it. Bisection on `[min z, max z + headroom]`, or on
    `bracket` when given *and* it actually brackets the root (checked, not trusted: a
    stale bracket silently solving the wrong level would be worse than the slow path).
    A missed bracket falls back to the full range, so the answer is the same converged
    value either way -- the warm path only saves iterations (glacier-march substeps,
    #806 review)."""
    if len(elevations) == 0:
        return 0.0
    lo = float(np.min(elevations))
    if water_volume_m3 <= 0.0:
        return lo
    total_area = float(np.sum(areas_m2))
    if total_area <= 0.0:
        return lo
    hi: float | None = None
    if bracket is not None:
        blo, bhi = float(bracket[0]), float(bracket[1])
        if blo < bhi and volume_at(blo) <= water_volume_m3 <= volume_at(bhi):
            lo, hi = blo, bhi
    if hi is None:
        # Upper bracket: enough headroom that every node is submerged and then some. Keep the
        # historical bracket when it still covers the budget (Earth parity); an ice column
        # can raise the liquid floor above the highest bed, so raise it only when needed.
        hi = float(np.max(elevations)) + water_volume_m3 / total_area + 1.0
        if volume_at(hi) < water_volume_m3:
            top = hi - water_volume_m3 / total_area - 1.0
            if floor_max is not None:
                top = max(top, float(floor_max))
            hi = top + water_volume_m3 / total_area + 1.0
    tolerance_m3 = _SOLVE_TOLERANCE_M * total_area / len(elevations)
    for _ in range(_SOLVE_MAX_ITERS):
        mid = 0.5 * (lo + hi)
        v = volume_at(mid)
        if abs(v - water_volume_m3) < tolerance_m3:
            return mid
        if v < water_volume_m3:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def _solve_sea_level_connected(
    world: "World", elevations: np.ndarray, areas_m2: np.ndarray, water_volume_m3: float,
    *, seed_is_ocean: np.ndarray | None = None, seed_neighbor_idx: np.ndarray | None = None,
    bracket: tuple[float, float] | None = None,
    seed_adjacency: tuple[np.ndarray, np.ndarray] | None = None,
    ice_water_m: np.ndarray | None = None,
    rust_graph=None,
    strict_gap: bool = True,
) -> float:
    """`solve_sea_level`, but bisecting against `ocean_water_volume_m3` (connectivity-restricted)
    rather than the bare `total_water_volume_m3` -- see this module's own docstring for why a
    candidate level can't be allowed to "flood" a disconnected closed basin for free. Recomputes
    the connected-ocean mask at every candidate `h` (connectivity is itself a function of `h`:
    raising it can only ever merge components, never split one -- see `connected_ocean_mask`'s
    own docstring -- so `ocean_water_volume_m3(h)` stays strictly increasing and bisection stays
    valid), which is why this isn't simply `total_water_volume_m3` over one fixed mask.
    `seed_adjacency` is `flood_adjacency(seed_neighbor_idx)` from a caller that solves
    repeatedly on one graph; it is only read alongside an explicit seed pair.

    `ice_water_m` is each node's ice as a water-equivalent column (`ice_water_column_m`), and
    `water_volume_m3` then has the ice's full water equivalent already taken off. Each
    candidate `h` counts only the liquid ice leaves room for (`_liquid_floor`), so the ice's
    net debit is its water above flotation at that same `h` (RFC 0015 D6, #917). Taking `D`
    at the candidate level, not last step's, is what makes the debit exact (G4, #912); it
    stays monotonic in `h`, since every term `max(0, h - z - w)` is."""
    anchor = _seed_anchor(world, elevations, seed_is_ocean, seed_neighbor_idx)
    explicit_seed = anchor is not None and anchor[0] is seed_neighbor_idx
    adjacency = seed_adjacency if explicit_seed else None
    floor = _liquid_floor(elevations, ice_water_m)
    tolerance_m3 = _SOLVE_TOLERANCE_M * float(np.sum(areas_m2)) / max(len(elevations), 1)
    if anchor is not None and _glacier_rust.RUST_AVAILABLE and not _seeded_flood_levels_is_custom():
        level = _glacier_rust.solve_sea_level_connected(
            elevations,
            areas_m2,
            water_volume_m3,
            anchor[1],
            anchor[0],
            bracket=bracket,
            seed_adjacency=adjacency,
            ice_water_m=ice_water_m,
            rust_graph=rust_graph if explicit_seed else None,
        )
        if strict_gap:
            levels = _seeded_flood_levels(elevations, *anchor, adjacency=adjacency)
            mask = levels <= level
            actual = total_water_volume_m3(floor[mask], areas_m2[mask], level)
            if abs(actual - water_volume_m3) > tolerance_m3:
                raise ValueError(
                    f"requested water volume {water_volume_m3:.6g} m^3 falls in a basin-spill gap "
                    f"(nearest connected-ocean capacity {actual:.6g} m^3); no single sea level represents it"
                )
        return level
    if anchor is None:
        def unseeded_volume_at(h: float) -> float:
            mask = _ocean_connected_mask(world, elevations, h, areas_m2=areas_m2)
            return total_water_volume_m3(floor[mask], areas_m2[mask], h)

        level = _bisect_sea_level(
            elevations, areas_m2, water_volume_m3, unseeded_volume_at, bracket=bracket,
            floor_max=float(np.max(floor)),
        )
        if strict_gap:
            actual = unseeded_volume_at(level)
            if abs(actual - water_volume_m3) > tolerance_m3:
                raise ValueError(
                    f"requested water volume {water_volume_m3:.6g} m^3 falls in a basin-spill gap "
                    f"(nearest connected-ocean capacity {actual:.6g} m^3); no single sea level represents it"
                )
        return level
    # Anchored to a seed, every candidate's mask is `levels <= h` for one flood from the
    # seed (#147), found on the first candidate: a dry budget returns before asking for any.
    # The flood runs on bare elevations: ice doesn't decide which cells are ocean.
    levels: list[np.ndarray] = []

    def volume_at(h: float) -> float:
        if not levels:
            levels.append(_seeded_flood_levels(elevations, *anchor, adjacency=adjacency))
        mask = levels[0] <= h
        return total_water_volume_m3(floor[mask], areas_m2[mask], h)

    level = _bisect_sea_level(
        elevations, areas_m2, water_volume_m3, volume_at, bracket=bracket,
        floor_max=float(np.max(floor)),
    )
    if strict_gap:
        actual = volume_at(level)
        if abs(actual - water_volume_m3) > tolerance_m3:
            raise ValueError(
                f"requested water volume {water_volume_m3:.6g} m^3 falls in a basin-spill gap "
                f"(nearest connected-ocean capacity {actual:.6g} m^3); no single sea level represents it"
            )
    return level


def ice_water_column_m(world: "World") -> np.ndarray:
    """Every node's `glacier_depth` as a liquid-water-equivalent column (m), in hypsometry
    order: `_ICE_WATER_EQUIVALENT * H`. Its area integral is the ice part of
    `trapped_water_volume_m3`; per node, it is what `_liquid_floor` lifts the liquid by."""
    from ..plates import collect_all_glacier_depth

    if not world.plates:
        return np.zeros(0)
    return _ICE_WATER_EQUIVALENT * np.clip(collect_all_glacier_depth(world.plates), 0.0, None)


def _occupied_liquid_floor(
    world: "World", elevations: np.ndarray, ice_water_m: np.ndarray | None,
) -> np.ndarray:
    """Per-node floor including booked inland water (glacier w.e., visible lake liquid
    >= `_LAKE_MIN_TRAPPED_DEPTH_M`, lake ice, and river water) for Branch B partial fill (#1321)."""
    from ..plates import collect_all_lake_depth, collect_all_lake_ice, collect_all_river_water

    floor = _liquid_floor(elevations, ice_water_m)
    if not world.plates or len(elevations) == 0:
        return floor
    lake_d = np.clip(collect_all_lake_depth(world.plates), 0.0, None)
    booked_lake = np.where(lake_d >= _LAKE_MIN_TRAPPED_DEPTH_M, lake_d, 0.0)
    lake_i = np.clip(collect_all_lake_ice(world.plates), 0.0, None)
    river_d = np.clip(collect_all_river_water(world.plates), 0.0, None)
    return floor + booked_lake + lake_i + river_d


def _partial_fill_volume_m3(
    world: "World",
    elevations: np.ndarray,
    areas_m2: np.ndarray,
    sea_level_m: float,
    ice_water_m: np.ndarray | None,
) -> float:
    """Geometric volume of a valid `world.partial_ocean_fill` (#1321). Never reads
    `ocean_water_volume_m3`, so budget perturbations remain observable."""
    fill = getattr(world, "partial_ocean_fill", None)
    if not isinstance(fill, dict) or len(elevations) == 0:
        return 0.0
    if int(fill.get("node_count", -1)) != len(elevations):
        return 0.0
    # Without a hydrology anchor, `_ocean_connected_mask` falls back to the blind mask
    # `elevations <= sea_level_m` (e.g. after a compact save load), which already floods
    # the receiving basin. Adding partial fill on top would double-count it (#1321).
    if _seed_anchor(world, elevations, None, None) is None:
        return 0.0
    spill_m = float(fill["spill_level_m"])
    if float(sea_level_m) != float(np.nextafter(spill_m, -np.inf)):
        return 0.0
    raw_idx = fill.get("node_indices")
    if not raw_idx:
        return 0.0
    idx = np.asarray(raw_idx, dtype=np.int64)
    if idx.ndim != 1 or idx.size == 0 or int(idx.min()) < 0 or int(idx.max()) >= len(elevations):
        return 0.0
    expected_sum = fill.get("elevations_sum")
    if expected_sum is not None and not np.isclose(
        float(np.sum(elevations[idx])), float(expected_sum), rtol=1e-9, atol=1e-6,
    ):
        return 0.0
    if not fill.get("use_occupied_floor", False):
        return 0.0
    # Always integrate above the occupied liquid floor; non-occupied descriptors are refused
    # under the owner's no-double-count decision (#1321).
    base = _occupied_liquid_floor(world, elevations, ice_water_m)
    return total_water_volume_m3(base[idx], areas_m2[idx], float(fill["fill_level_m"]))


def _find_spill_bracket(
    areas_m2: np.ndarray,
    floor: np.ndarray,
    levels: np.ndarray,
    target: float,
) -> tuple[float, float, float, np.ndarray] | None:
    """Find the flood-level threshold `s` whose capacity jump brackets `target`."""
    finite_levels = levels[np.isfinite(levels)]
    if finite_levels.size == 0:
        return None
    unique_levels = np.unique(finite_levels)
    lo_idx = 0
    hi_idx = len(unique_levels) - 1
    while lo_idx < hi_idx:
        mid = (lo_idx + hi_idx) // 2
        s = float(unique_levels[mid])
        m = levels <= s
        if total_water_volume_m3(floor[m], areas_m2[m], s) < target:
            lo_idx = mid + 1
        else:
            hi_idx = mid
    s = float(unique_levels[lo_idx])
    m_below = levels < s
    m_at = levels <= s
    c_below = total_water_volume_m3(floor[m_below], areas_m2[m_below], s)
    c_at = total_water_volume_m3(floor[m_at], areas_m2[m_at], s)
    return s, c_below, c_at, m_at & ~m_below


def _bisect_fill_level(
    base_floor: np.ndarray, areas_m2: np.ndarray, target_excess: float, hi: float,
) -> float:
    lo = float(np.min(base_floor))
    hi = float(hi)
    for _ in range(_SOLVE_MAX_ITERS):
        mid = 0.5 * (lo + hi)
        if total_water_volume_m3(base_floor, areas_m2, mid) < target_excess:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def _solve_partial_ocean_fill(
    world: "World",
    elevations: np.ndarray,
    areas_m2: np.ndarray,
    ice_water_m: np.ndarray | None,
    target: float,
    tolerance_m3: float,
) -> tuple[float, dict | None] | None:
    """Resolve a discrete connected-ocean basin-spill gap via Branch B partial fill (#1321).

    Holds the main ocean at `nextafter(spill_level, -inf)` so `levels <= sea_level_m`
    excludes the receiving basin from open ocean, and solves a single common fill level
    `b <= spill_level` on the deep receiving cells above the occupied liquid floor
    (glacier w.e. + booked lake + lake ice + river). If multiple sub-basins share the
    same sill threshold `s`, they receive one deterministic common level `b` (the fill is
    an end-of-step accounting descriptor, not rendered or transferred to lakes). If the
    excess exceeds the free capacity above existing trapped water (a perched inland lake),
    returns `None` and leaves the residual visible rather than double-counting (#1283).
    """
    anchor = _seed_anchor(world, elevations, None, None)
    if anchor is None:
        return None
    floor = _liquid_floor(elevations, ice_water_m)
    levels = _seeded_flood_levels(elevations, *anchor)
    bracket = _find_spill_bracket(areas_m2, floor, levels, target)
    if bracket is None:
        return None
    s, c_below, c_at, newly_admitted = bracket
    main_level = float(np.nextafter(s, -np.inf))
    main_mask = levels <= main_level
    c_main = total_water_volume_m3(floor[main_mask], areas_m2[main_mask], main_level)
    # If the lower endpoint already closes within tolerance, choose it with no partial fill.
    if abs(c_main - target) <= tolerance_m3:
        return main_level, None
    deep = newly_admitted & (floor < s)
    occ = _occupied_liquid_floor(world, elevations, ice_water_m)
    deep_areas = areas_m2[deep]
    occ_deep = occ[deep]
    free_cap = total_water_volume_m3(occ_deep, deep_areas, s)
    excess = target - c_main
    if excess > free_cap:
        # Owner decision (#1321): never accept an upper endpoint or bare-floor fill when the
        # excess exceeds free room above booked trapped water (lake liquid/ice or river water,
        # including perched lakes). Leaving the residual visible avoids double-counting until
        # lake-over-sill spilling is handled separately under #1283.
        return None
    if abs(c_at - target) <= tolerance_m3:
        return s, None
    if not (c_below + tolerance_m3 < target < c_at - tolerance_m3):
        return None
    if excess <= 0.0 or not np.any(deep):
        return None
    fill_level = _bisect_fill_level(occ_deep, deep_areas, excess, hi=s)
    fill_vol = total_water_volume_m3(occ_deep, deep_areas, fill_level)
    if abs(c_main + fill_vol - target) > tolerance_m3:
        return None
    idx = np.nonzero(deep)[0]
    descriptor = {
        "spill_level_m": s,
        "fill_level_m": fill_level,
        "node_indices": idx.astype(int).tolist(),
        "node_count": int(len(elevations)),
        "elevations_sum": float(np.sum(elevations[idx])),
        "use_occupied_floor": True,
    }
    return main_level, descriptor


def water_volume_for_sea_level(
    world: "World", sea_level_m: float, *, include_partial_fill: bool = True,
) -> float:
    """The liquid ocean the world's current hypsometry and ice hold at `sea_level_m`:
    `ocean_water_volume_m3` without the capacity the ice occupies, so that adding
    `trapped_water_volume_m3` gives the total budget that `update_sea_level` solves back to
    `sea_level_m` (the slider and the budget backfill rely on this).

    When `include_partial_fill` is True (the default, used by readouts and the gate observer),
    a valid `world.partial_ocean_fill` (#1321) at `sea_level_m` is integrated geometrically and
    added to the main ocean volume. Hypothetical-level callers (slider, backfill, bootstrap)
    pass `include_partial_fill=False`."""
    elevations, areas_m2 = hypsometry(world)
    ice_water_m = ice_water_column_m(world)
    vol = ocean_water_volume_m3(world, elevations, areas_m2, sea_level_m, ice_water_m=ice_water_m)
    if include_partial_fill:
        vol += _partial_fill_volume_m3(world, elevations, areas_m2, sea_level_m, ice_water_m)
    return vol


def other_trapped_water_volume_m3(world: "World", areas_m2: np.ndarray | None = None) -> float:
    """`trapped_water_volume_m3` without the ice: visible lakes, lake ice and persistent river
    water, in m^3. The glacier march holds this part fixed while it re-solves sea level from
    its own ice between substeps."""
    from ..plates import (
        collect_all_accounting_areas_m2, collect_all_lake_depth, collect_all_lake_ice, collect_all_river_water,
    )

    if not world.plates:
        return 0.0
    lake_depth = collect_all_lake_depth(world.plates)
    lake_ice_m = collect_all_lake_ice(world.plates)
    river_water_m = collect_all_river_water(world.plates)
    if areas_m2 is None:
        areas_m2 = collect_all_accounting_areas_m2(world.plates, line_spacing_rad(world.node_density))
    lake_liquid = float(np.dot(areas_m2, np.where(lake_depth >= _LAKE_MIN_TRAPPED_DEPTH_M, lake_depth, 0.0)))
    lake_ice = float(np.dot(areas_m2, np.clip(lake_ice_m, 0.0, None)))
    river_water = float(np.dot(areas_m2, np.clip(river_water_m, 0.0, None)))
    return lake_liquid + lake_ice + river_water


def trapped_water_volume_m3(world: "World") -> float:
    """Surface water currently held out of the liquid ocean, in m^3 like
    `total_water_volume_m3` -- so it can be subtracted straight from the conserved total
    budget. Contributions are read off the
    persisted per-node fields hydrology.py maintains: every node's `glacier_depth` (ice caps,
    valley glaciers, mountain-top ice and grounded marine ice,
    converted from a column of ice to its liquid-water equivalent, `ice_water_column_m`), and
    the `lake_depth` of every node holding a real visible lake (`_LAKE_MIN_TRAPPED_DEPTH_M`).
    Both are water that fell as precipitation and would otherwise have run back to the sea;
    persistent river water (`river_water_m`, RFC 0016 / #725) is also temporarily stored on
    land. Debiting these inventories is what makes sea level fall as they grow. 0.0 for a
    world with none.

    The ice counts in full here; the solve then credits back the capacity marine ice fills
    (`_liquid_floor`), so sea level falls only by the ice above flotation (RFC 0015 D6)."""
    from ..plates import collect_all_accounting_areas_m2

    if not world.plates:
        return 0.0
    areas_m2 = collect_all_accounting_areas_m2(world.plates, line_spacing_rad(world.node_density))
    glacier_ice = float(np.dot(areas_m2, ice_water_column_m(world)))
    return glacier_ice + other_trapped_water_volume_m3(world)


def solve_sea_level(elevations: np.ndarray, areas_m2: np.ndarray, water_volume_m3: float) -> float:
    """The `h` with `total_water_volume_m3(elevations, areas_m2, h) == water_volume_m3`.
    `total_water_volume_m3` is 0 at `min z` and unbounded above, so a bracket always exists
    for any non-negative target."""
    return _bisect_sea_level(
        elevations, areas_m2, water_volume_m3, lambda h: total_water_volume_m3(elevations, areas_m2, h)
    )


def initialize_water_budget(world: "World") -> None:
    """Snapshot the ocean water volume from the current hypsometry + current `sea_level_m` --
    called once at generation, and as the backfill for a save written before this field
    existed. Idempotent-safe: recomputing from an already-eustatic world reproduces the same
    budget (the solve is the exact inverse). Includes any water already trapped in ice/lakes
    (0 at generation, non-zero when this is the backfill for a mid-run save), so the stored
    number is always the world's *total* surface water."""
    world.ocean_water_volume_m3 = (
        water_volume_for_sea_level(world, world.sea_level_m, include_partial_fill=False)
        + trapped_water_volume_m3(world)
    )
    _invalidate_water_inventory_readout(world)
    # Snapshot the generation-time reference budget once (RFC 0025 §3). Legacy saves without
    # the field get it from persistence's backfill instead, preserving their load-time budget.
    if getattr(world, "reference_water_volume_m3", None) is None:
        world.reference_water_volume_m3 = world.ocean_water_volume_m3


def invalidate_water_budget_caches(world: "World") -> None:
    """Drop view caches after the conserved water budget changes.

    The hydrology cache is updated in place with the solved shoreline's connected mask by
    the caller rather than discarded, so budget queries keep the same connectivity seed.
    """
    from . import climate

    climate.discard_climate(world)
    world.node_hillshade_cache = None
    world.land_kdtree_cache = None


def _update_hydrology_ocean_mask(world: "World", old_hydro, trapped: float) -> None:
    """Refresh the cached hydrology ocean/sea masks at the solved shoreline."""
    elevations, areas_m2 = hypsometry(world)
    if (
        old_hydro is None
        or getattr(old_hydro, "points", None) is None
        or len(old_hydro.points) != len(elevations)
        or len(elevations) == 0
    ):
        return
    if world.ocean_water_volume_m3 <= 0.0 or world.ocean_water_volume_m3 <= trapped:
        new_mask = np.zeros(len(elevations), dtype=bool)
    else:
        new_mask = _ocean_connected_mask(
            world, elevations, world.sea_level_m, areas_m2=areas_m2,
            seed_is_ocean=getattr(old_hydro, "is_ocean", None),
            seed_neighbor_idx=getattr(old_hydro, "neighbor_idx", None),
        )
    old_hydro.is_ocean = new_mask
    # `is_sea` marks inland standing water in the sea tier, not open ocean: preserve it on
    # cells the shoreline did not flood (and tolerate a shape-0/mismatched legacy cache).
    sea = getattr(old_hydro, "is_sea", None)
    if sea is not None:
        sea_array = np.asarray(sea, dtype=bool)
        if sea_array.shape == new_mask.shape:
            old_hydro.is_sea = sea_array & ~new_mask


def reference_budget_m3(world: "World") -> float:
    """The world's water-inventory reference volume (0 when unset or nonpositive)."""
    reference = getattr(world, "reference_water_volume_m3", None)
    if reference is None:
        reference = getattr(world, "ocean_water_volume_m3", None)
    return max(float(reference or 0.0), 0.0)


def _invalidate_water_inventory_readout(world: "World") -> None:
    """Drop the cached measured liquid/trapped/residual after a budget or shoreline change."""
    setattr(world, "water_inventory_readout_cache", None)


def water_inventory_readout(world: "World") -> dict[str, float]:
    """Liquid/trapped/total water volumes plus the Earth-ocean diagnostic (RFC 0025 §3).

    `liquid_ocean_water_volume_m3` is the measured connected-ocean capacity at the current
    shoreline (not the arithmetic remainder `total - trapped`), and
    `water_inventory_residual_m3` exposes any budget that a basin-spill discontinuity left
    unrepresented by that single shoreline (normally zero within solver tolerance). The
    measured pair is cached on the world and invalidated by every budget/sea-level solve,
    so per-frame controls snapshots do not re-run the connected-ocean flood each frame.
    """
    total = max(float(getattr(world, "ocean_water_volume_m3", None) or 0.0), 0.0)
    sea_level = float(getattr(world, "sea_level_m", 0.0))
    cache = getattr(world, "water_inventory_readout_cache", None)
    if getattr(world, "plates", None):
        if cache is not None and cache[0] == total and cache[1] == sea_level:
            liquid, trapped, residual = cache[2], cache[3], cache[4]
        else:
            trapped = trapped_water_volume_m3(world)
            liquid = water_volume_for_sea_level(world, sea_level)
            residual = total - liquid - trapped
            setattr(world, "water_inventory_readout_cache", (total, sea_level, liquid, trapped, residual))
    else:
        trapped = trapped_water_volume_m3(world)
        liquid = max(total - trapped, 0.0)
        residual = total - liquid - trapped
    return {
        "ocean_water_volume_m3": total,
        "liquid_ocean_water_volume_m3": liquid,
        "trapped_water_volume_m3": trapped,
        "water_inventory_residual_m3": residual,
        "reference_water_volume_m3": reference_budget_m3(world),
        "water_inventory_multiplier": float(getattr(world, "water_inventory_multiplier", 1.0)),
        "earth_ocean_equivalent": total / planet.EARTH_OCEAN_VOLUME_M3,
    }


def solver_tolerance_m3(world: "World") -> float:
    """The sea-level solver's volume tolerance at the world's current hypsometry."""
    if not getattr(world, "plates", None):
        return 0.0
    elevations, areas_m2 = hypsometry(world)
    if len(areas_m2) == 0:
        return 0.0
    return _SOLVE_TOLERANCE_M * float(np.sum(areas_m2)) / max(len(elevations), 1)


def snap_generation_water_budget(world: "World") -> dict[str, float] | None:
    """Snap a non-default generation budget to the nearest representable shoreline capacity.

    Generation uses the bounded spill-gap fallback instead of failing late, but a generated
    world must still satisfy the single-owner invariant `measured liquid + trapped ==
    multiplier × reference`. When the requested budget lands in a basin-spill gap, snap the
    conserved total to the measured capacity at the solved shoreline, update the multiplier
    to the resulting ratio, record the event, and return the snap details (None when no snap
    was needed).
    """
    readout = water_inventory_readout(world)
    total = readout["ocean_water_volume_m3"]
    actual = max(readout["liquid_ocean_water_volume_m3"] + readout["trapped_water_volume_m3"], 0.0)
    tolerance = max(solver_tolerance_m3(world), 1e-9 * max(abs(total), 1.0))
    if abs(total - actual) <= tolerance:
        return None
    requested_multiplier = float(getattr(world, "water_inventory_multiplier", 1.0))
    reference = reference_budget_m3(world)
    world.ocean_water_volume_m3 = actual
    if reference > 0.0:
        world.water_inventory_multiplier = actual / reference
    _invalidate_water_inventory_readout(world)
    log_event = getattr(world, "log_event", None)
    if callable(log_event):
        log_event(
            f"Water inventory snapped to nearest representable budget: requested multiplier "
            f"{requested_multiplier:.6g} ({total:.6g} m^3), applied "
            f"{float(getattr(world, 'water_inventory_multiplier', 1.0)):.6g} ({actual:.6g} m^3)."
        )
    return {
        "requested_budget_m3": total,
        "applied_budget_m3": actual,
        "snapped_m3": total - actual,
        "requested_multiplier": requested_multiplier,
        "applied_multiplier": float(getattr(world, "water_inventory_multiplier", 1.0)),
    }


def validate_water_budget_representable(world: "World", budget_m3: float, *, trapped_m3: float | None = None) -> None:
    """Reject a budget whose liquid ocean volume falls in a basin-spill gap."""
    if budget_m3 <= 0.0:
        return
    trapped = trapped_water_volume_m3(world) if trapped_m3 is None and world.plates else (trapped_m3 or 0.0)
    ocean_budget = max(0.0, budget_m3 - trapped)
    if ocean_budget <= 0.0:
        return
    elevations, areas_m2 = hypsometry(world)
    if len(elevations) == 0:
        return
    _solve_sea_level_connected(
        world, elevations, areas_m2, ocean_budget, ice_water_m=ice_water_column_m(world),
    )


def set_water_inventory_multiplier(
    world: "World", multiplier: float, *, reject_below_trapped: bool = True,
    rebuild_climate: bool = True, strict_gap: bool = True,
) -> None:
    """Set `ocean_water_volume_m3 = multiplier × reference` and re-solve sea level.

    A live reduction below the currently trapped ice/lake/river volume is rejected; dry
    generation (`multiplier = 0`, trapped stores empty) is allowed. The sea-level solve runs
    while the existing hydrology cache still supplies its connectivity seed, then all
    wet-mask/climate/hillshade caches are invalidated and the climate snapshot is rebuilt
    deterministically from the retained rainfall history.
    """
    planet.validate_field("water_inventory_multiplier", multiplier)
    multiplier = float(multiplier)
    if getattr(world, "ocean_water_volume_m3", None) is None and getattr(world, "reference_water_volume_m3", None) is None:
        initialize_water_budget(world)
    reference = getattr(world, "reference_water_volume_m3", None)
    if reference is None:
        reference = max(float(getattr(world, "ocean_water_volume_m3", None) or 0.0), 0.0)
        world.reference_water_volume_m3 = reference
    requested = multiplier * max(float(reference), 0.0)
    trapped = trapped_water_volume_m3(world) if world.plates else 0.0
    if reject_below_trapped and requested < trapped:
        raise ValueError(
            f"requested water budget {requested:.6g} m^3 is below the current trapped water "
            f"{trapped:.6g} m^3"
        )
    if strict_gap:
        validate_water_budget_representable(world, requested, trapped_m3=trapped)
    from . import climate

    # Only a climate that is current is rebuilt: one left behind (climate off, or not yet solved
    # for this geometry) must not be republished as current by a water edit (#1295).
    old_cache = getattr(world, "climate_cache", None) if climate.climate_availability(world) == "available" else None
    old_hydro = getattr(world, "hydrology_cache", None)
    had_cache = old_cache is not None and rebuild_climate
    world.water_inventory_multiplier = multiplier
    world.ocean_water_volume_m3 = requested
    _invalidate_water_inventory_readout(world)
    update_sea_level(world)
    _update_hydrology_ocean_mask(world, old_hydro, trapped)
    if rebuild_climate:
        invalidate_water_budget_caches(world)
        if had_cache:
            climate.publish_climate(world, climate.rebuild_climate_cache(world, old_cache))
    else:
        # The controls caller recomputes climate immediately; keep its old history for the
        # same-time lagged-rain convention instead of dropping it here.
        world.node_hillshade_cache = None
        world.land_kdtree_cache = None


@trace.traced("Balancing sea level", trace.SURFACE, user=True)
def update_sea_level(world: "World", *, partial_fill: bool = False) -> None:
    """Re-solve `world.sea_level_m` against this step's hypsometry, holding the *total*
    surface-water budget (`world.ocean_water_volume_m3`) fixed and subtracting the part
    currently locked up in ice caps / glaciers / lakes and seas (`trapped_water_volume_m3`) so
    only the ocean's own share floats the shoreline -- solved against `ocean_water_volume_m3`
    (connectivity-restricted, see this module's own docstring), not the bare `total_water_
    volume_m3`, so a landlocked basin's own below-sea-level footprint isn't also counted as
    free ocean depth on top of being debited as trapped. Ice is debited only above flotation,
    with the water depth under it taken at the level being solved (`_liquid_floor`, RFC 0015
    D6). Cheap enough to call unconditionally
    every step. Initializes the budget on first use (older saves / a freshly constructed
    World).

    `partial_fill=True` (passed only by ordinary step evolution in `world.py`) resolves a
    discrete connected-ocean basin-spill jump via `world.partial_ocean_fill` (#1321).
    Generation snapping, settlement, and live edits leave it `False`."""
    _invalidate_water_inventory_readout(world)
    world.partial_ocean_fill = None
    if getattr(world, "ocean_water_volume_m3", None) is None:
        initialize_water_budget(world)
        return
    elevations, areas_m2 = hypsometry(world)
    if len(elevations) == 0:
        world.sea_level_m = 0.0
        return
    if world.ocean_water_volume_m3 <= 0.0:
        world.sea_level_m = float(np.min(elevations)) - 1.0
        return
    ice_water_m = ice_water_column_m(world)
    trapped = float(np.dot(areas_m2, ice_water_m)) + other_trapped_water_volume_m3(world, areas_m2=areas_m2) if world.plates else 0.0
    ocean_budget = max(0.0, world.ocean_water_volume_m3 - trapped)
    if ocean_budget <= 0.0:
        world.sea_level_m = float(np.min(elevations)) - 1.0
        return
    level = _solve_sea_level_connected(
        world, elevations, areas_m2, ocean_budget, ice_water_m=ice_water_m, strict_gap=False,
    )
    if partial_fill:
        tolerance_m3 = _SOLVE_TOLERANCE_M * float(np.sum(areas_m2)) / max(len(elevations), 1)
        actual = ocean_water_volume_m3(world, elevations, areas_m2, level, ice_water_m=ice_water_m)
        if abs(actual - ocean_budget) > tolerance_m3:
            partial = _solve_partial_ocean_fill(
                world, elevations, areas_m2, ice_water_m, ocean_budget, tolerance_m3,
            )
            if partial is not None:
                world.sea_level_m, world.partial_ocean_fill = partial
                return
    world.sea_level_m = level


def set_sea_level_via_water_budget(world: "World", sea_level_m: float) -> None:
    """The `POST /world/controls` sea-level slider: interpret "put sea level at X" as "add or
    remove ocean water until the *current* hypsometry floats at X", then let that new *total*
    water volume (ocean at X, plus whatever's currently trapped in ice/lakes) be conserved
    going forward."""
    old_hydro = getattr(world, "hydrology_cache", None)
    trapped = trapped_water_volume_m3(world)
    new_level = float(sea_level_m)
    new_budget = water_volume_for_sea_level(world, new_level, include_partial_fill=False) + trapped
    reference = reference_budget_m3(world)
    ratio = new_budget / reference if reference > 0.0 else None
    if ratio is not None and ratio > 5.0:
        raise ValueError(
            f"requested sea level needs {ratio:.3g}× the reference water budget; "
            "the supported water multiplier range is 0–5"
        )
    world.sea_level_m = new_level
    world.ocean_water_volume_m3 = new_budget
    world.partial_ocean_fill = None
    _invalidate_water_inventory_readout(world)
    if ratio is not None:
        world.water_inventory_multiplier = max(ratio, 0.0)
    elif new_budget > 0.0:
        # A legacy dry save's zero baseline cannot scale; adopt the new budget as the baseline.
        world.reference_water_volume_m3 = new_budget
        world.water_inventory_multiplier = 1.0
    _update_hydrology_ocean_mask(world, old_hydro, trapped)
