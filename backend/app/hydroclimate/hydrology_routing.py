"""Array-only flow routing, river transport and reservoir budgets (#1193).

World orchestration and lake/ice coupling stay in hydrology; these kernels consume
supplied arrays and retain the same Rust dispatch and Python references.
"""

from __future__ import annotations

import heapq
from dataclasses import dataclass

import numpy as np

from .. import geometry
from ..elevation_lines import DEFAULT_NODE_DENSITY, PLANET_RADIUS_KM, line_spacing_rad
from . import _routing_rust

# How established a downhill neighbor's own channel needs to be before flow direction
# prefers it over the literal steepest candidate -- see _compute_flow_direction. Deliberately
# far below erosion.CHANNEL_BOOST_REFERENCE_M (200m, where channel_boost saturates): this
# only needs to detect "a real channel exists here at all," not "a mature one," so routing
# starts favoring it as soon as there's genuine, non-noise incision.
CHANNEL_PREFERENCE_THRESHOLD_M = 5.0


# River speed -- a stylized, unitless quantity (faster where slope is steeper and discharge is
# larger); discharge is first mapped to the default-density reference scale below. Lives here
# rather than erosion.py so the River Inspector's per-river mouth speed can share it without a
# hydrology.py -> erosion.py reverse import.
RIVER_SPEED_COEFFICIENT = 4.0


RIVER_SPEED_DISCHARGE_EXPONENT = 0.2


# Residence-time ceiling for a reach with almost no flow: an engineering regularization so
# stored water drains from a dry reach, not a measured hydraulic value (RFC 0016 G0, #725).
RIVER_MAX_RESIDENCE_SECONDS = 365.25 * 24.0 * 60.0 * 60.0


# River evaporation: a fraction of a river's own downstream flux evaporates at every node it
# passes through this step -- warmer nodes lose a bigger fraction, up to
# RIVER_EVAPORATION_MAX_FRACTION (capped well short of 1.0 so a single very large step can't
# evaporate a river's entire flow in one hop). This is the "evaporation decreases the amount of
# water in rivers" half of the moisture-recycling ask; the *other* half -- that lost water
# actually reappearing as atmospheric humidity -- lives in climate.py's own land-surface
# moisture source, not here: climate.py runs strictly *before* this module each step (it
# produces the precipitation/temperature this module consumes), so this step's real
# evaporation loss can't feed back into this same step's climate. climate.py's own term is a
# same-step stand-in sized from the *persisted* channel_depth instead (see that module's own
# docstring for why that isn't circular). The per-Myr loss rate scales linearly with step length.
RIVER_EVAPORATION_REFERENCE_TEMP_C = 25.0


RIVER_EVAPORATION_RATE_PER_MYR = 0.2


RIVER_EVAPORATION_MAX_FRACTION = 0.6


# In-transit river evaporation on real-unit (m^3/yr) fluxes -- the breach gate and the lake
# inflow -- is a property of the river, not of the step. Those paths take the per-node loss
# at this reference step length (`river_transit_loss_fraction`). The model-unit routing of
# `water_source` keeps `river_evaporation_fraction`'s step-scaled rule.
RIVER_TRANSIT_LOSS_REFERENCE_YEARS = 100_000.0


# Water units (issue #355). Three kinds of water move along `flow_target`:
# - Physical water, in m^3/yr: precipitation on the lagged wet fraction goes directly to lake
#   storage; dry-area Budyko runoff (`breaching.runoff_mm`) and glacier meltwater
#   (`meltwater_m3_per_yr`) are routed. Dry runoff uses dry-area-scaled transit loss; meltwater
#   keeps the existing per-node transit loss. The source split is exposed on `HydrologyFields` for the
#   D1 lake resolver. Routed through-flow is river discharge, reported in m^3/s
#   (`HydrologyFields.discharge_m3_s`).
# - Glacier meltwater comes from the step's ice ledger. Surface melt, basal melt, overflow,
#   guard shedding and bare-ground snowmelt convert from ice volume to water with the
#   density ratio. Calving goes to the ocean and accumulation stays in the glacier.
# - Liquid water reaching a cold sink enters the lake balance (#539, #991).
# - The breach surge (`HydrologyFields.breach_surge`) is a spilling lake's erosive forcing.
#   It's sized by node count (LAKE_BREACH_EROSION_COEFFICIENT) and is in model units. It is
#   never physical discharge.
# `flow_accum`/`water_deposited` are the legacy routing: stacked mm/yr of liquid
# precipitation, melt and breach surge, with step-scaled evaporation. Step 3 moved erosion,
# width, speed, Inspector flow values and the geology river-mouth boost to physical discharge
# (erosion also gets separately-routed `breach_surge_accum`), and lake silt reads the physical
# lake inflow (#363). No live consumer reads the legacy fields now: they remain only as the
# fallback for hand-built fixtures and caches without `discharge_m3_s`.
SECONDS_PER_YEAR = 3.15576e7


# A reference cell area maps physical catchment discharge back to the old stacked-rainfall
# scale at the default node density. Keeping the old scalar calibration on this fixed area
# preserves its default-density meaning while making a fixed catchment independent of the
# actual node density. The square-spacing estimate is intentionally a reference, not a claim
# about each irregular node's true accounting area.
RIVER_REFERENCE_CELL_AREA_M2 = (PLANET_RADIUS_KM * 1000.0 * line_spacing_rad(DEFAULT_NODE_DENSITY)) ** 2


@dataclass
class RiverWaterLedger:
    """Per-step whole-network river inventory budget, all volumes in m^3. Evaporation is the
    in-transit loss the routing has always charged; it now comes out of the reach outflow.
    `land_settlement_m3` reached a land sink or lake sink. Reach transfers are internal.
    `unlocated_ocean_export_m3` is the subset of ocean export without a resolved river mouth."""

    input_m3: float
    lake_overflow_m3: float
    initial_storage_m3: float
    final_storage_m3: float
    gross_outflow_m3: float
    evaporation_m3: float
    land_settlement_m3: float
    ocean_export_m3: float
    residual_m3: float
    max_reach_residual_m3: float
    unlocated_ocean_export_m3: float = 0.0


@dataclass
class MeltwaterSourceLedger:
    """Destinations of one step's new meltwater input, in m³ (#1019).

    River storage is the share of this step's input retained in reaches. Water already
    in a reach at the start is accounted for by the river ledger, independently of these
    source budgets.
    """

    input_m3: float
    lake_supply_m3: float
    land_settlement_m3: float
    ocean_export_m3: float
    transit_loss_m3: float
    river_storage_m3: float

    @property
    def residual_m3(self) -> float:
        return (
            self.input_m3 - self.lake_supply_m3 - self.land_settlement_m3
            - self.ocean_export_m3 - self.transit_loss_m3 - self.river_storage_m3
        )


@dataclass
class RiverRoutingResult:
    """Reservoir update and routed interval volumes aligned to HydrologyFields nodes."""

    initial_storage_m3: np.ndarray
    storage_m3: np.ndarray
    outflow_m3: np.ndarray
    routed_m3: np.ndarray
    settled_runoff_m3: np.ndarray
    settled_meltwater_m3: np.ndarray
    settled_prior_storage_m3: np.ndarray
    cycle_settlement_m3: np.ndarray
    ocean_export_m3: np.ndarray
    evaporation_m3: np.ndarray
    inflow_m3: np.ndarray
    reach_residual_m3: np.ndarray
    ledger: RiverWaterLedger

    @property
    def settled_m3(self) -> np.ndarray:
        return self.settled_runoff_m3 + self.settled_meltwater_m3 + self.settled_prior_storage_m3


@dataclass(frozen=True)
class DownstreamRoutingResult:
    """Named outcomes from one downstream routing pass.

    Iteration preserves the historical two- or three-array unpacking interface, while the
    named destination arrays make cycle settlement visible to callers that audit a budget.
    `deposited` remains the compatibility sum of retained material and terminal settlements.
    """

    through_flux: np.ndarray
    deposited: np.ndarray
    retained: np.ndarray
    sink_settlement: np.ndarray
    ocean_export: np.ndarray
    cycle_settlement: np.ndarray
    evaporated: np.ndarray
    erosion_only_flux: np.ndarray | None = None
    residual: float = 0.0

    def __iter__(self):
        yield self.through_flux
        yield self.deposited
        if self.erosion_only_flux is not None:
            yield self.erosion_only_flux

    def __len__(self) -> int:
        return 3 if self.erosion_only_flux is not None else 2

    def __getitem__(self, index: int) -> np.ndarray:
        return tuple(iter(self))[index]


def partition_precipitation_m3(
    precipitation_mm: np.ndarray, is_frozen: np.ndarray, area_m2: np.ndarray, years: float
) -> tuple[np.ndarray, np.ndarray]:
    """(liquid, frozen) physical volume per node over `years`, RFC 0016 G0's partition of the
    diagnostic precipitation on the existing mask, before any scaled glacier conversion (#732)."""
    volume_m3 = np.clip(precipitation_mm, 0.0, None) / 1000.0 * area_m2 * years
    return np.where(is_frozen, 0.0, volume_m3), np.where(is_frozen, volume_m3, 0.0)


def river_evaporation_fraction(temperature_c: np.ndarray, years: float, excluded: np.ndarray) -> np.ndarray:
    """Share of the water passing through each node lost to in-transit river evaporation this
    step (see RIVER_EVAPORATION_*), zero where `excluded`."""
    years_myr = years / 1_000_000.0
    fraction = np.clip(temperature_c / RIVER_EVAPORATION_REFERENCE_TEMP_C, 0.0, 1.0) * RIVER_EVAPORATION_RATE_PER_MYR * years_myr
    return np.where(excluded, 0.0, np.clip(fraction, 0.0, RIVER_EVAPORATION_MAX_FRACTION))


def river_transit_loss_fraction(temperature_c: np.ndarray, excluded: np.ndarray) -> np.ndarray:
    """Per-node in-transit evaporation for real-unit fluxes, independent of step length (see
    RIVER_TRANSIT_LOSS_REFERENCE_YEARS)."""
    return river_evaporation_fraction(temperature_c, RIVER_TRANSIT_LOSS_REFERENCE_YEARS, excluded)


def discharge_m3_s_to_flow_accum_mm_yr(discharge_m3_s: np.ndarray) -> np.ndarray:
    """Map physical discharge to the legacy mm/yr-equivalent scale at default node density."""
    return np.clip(np.asarray(discharge_m3_s, dtype=float), 0.0, None) * SECONDS_PER_YEAR * 1000.0 / RIVER_REFERENCE_CELL_AREA_M2


def flow_accum_mm_yr_to_discharge_m3_s(flow_accum_mm_yr: np.ndarray | float) -> np.ndarray:
    """Convert the legacy accumulated mm/yr scalar to discharge at the reference cell area."""
    return np.clip(np.asarray(flow_accum_mm_yr, dtype=float), 0.0, None) * RIVER_REFERENCE_CELL_AREA_M2 / (SECONDS_PER_YEAR * 1000.0)


def _extend_river_mask_downstream(
    is_river: np.ndarray,
    flow_target: np.ndarray,
    discharge_m3_s: np.ndarray,
    is_ocean: np.ndarray,
    is_lake: np.ndarray,
) -> np.ndarray:
    """Keep a qualifying river connected to its mouth across positive-flow transit losses.

    Physical discharge can decrease downstream through evaporation, so applying the percentile
    independently at every node can punch gaps in an otherwise-real channel. Once a node is
    selected, include its positive-discharge downstream path up to the first ocean, lake, or dry
    node. The shared visited set keeps this linear in the routed graph even when many selected
    headwaters feed the same mainstem.
    """
    selected = np.array(is_river, dtype=bool, copy=True)
    visited: set[int] = set()
    for source in np.flatnonzero(selected):
        node = int(source)
        while True:
            target = int(flow_target[node])
            if (
                target < 0
                or target >= len(selected)
                or is_ocean[target]
                or is_lake[target]
                or discharge_m3_s[target] <= 0.0
                or target in visited
            ):
                break
            visited.add(target)
            selected[target] = True
            node = target
    return selected


def _downhill_flow_target(
    elevation: np.ndarray,
    is_ocean: np.ndarray,
    neighbor_idx: np.ndarray,
    prev_channel_depth: np.ndarray,
) -> np.ndarray:
    """Strictly downhill neighbor per land node, preferring channels above
    `CHANNEL_PREFERENCE_THRESHOLD_M` and returning -1 at pits and ocean (#1265).

    Shared by `_compute_flow_direction` and `lakes.build_lake_hierarchy` so the lake
    catchment partition matches the river routing graph and a pit's spill edge never
    points back into its own channel-preferred catchment."""
    n = len(elevation)
    if n == 0:
        return np.zeros(0, dtype=np.int64)
    if _routing_rust.RUST_AVAILABLE:
        targets, _ = _routing_rust.flow_direction(
            elevation,
            is_ocean,
            neighbor_idx,
            np.zeros(n),
            np.full(n, np.inf),
            np.full(n, -1, dtype=np.int64),
            prev_channel_depth,
            CHANNEL_PREFERENCE_THRESHOLD_M,
        )
        return targets
    neighbor_elev = elevation[neighbor_idx]  # (n, k)
    own_elev = elevation[:, None]
    lower_mask = neighbor_elev < own_elev

    steepest_masked = np.where(lower_mask, neighbor_elev, np.inf)
    steepest_col = np.argmin(steepest_masked, axis=1)
    rows = np.arange(n)
    has_lower = np.isfinite(steepest_masked[rows, steepest_col])

    neighbor_channel = prev_channel_depth[neighbor_idx]  # (n, k)
    channelized_mask = lower_mask & (neighbor_channel > CHANNEL_PREFERENCE_THRESHOLD_M)
    has_channelized = np.any(channelized_mask, axis=1)
    channel_masked = np.where(channelized_mask, neighbor_channel, -np.inf)
    channel_col = np.argmax(channel_masked, axis=1)

    best_col = np.where(has_channelized, channel_col, steepest_col)
    flow_target = np.where(has_lower & ~is_ocean, neighbor_idx[rows, best_col], -1).astype(np.int64)
    return flow_target


def _compute_flow_direction(
    elevation: np.ndarray,
    is_ocean: np.ndarray,
    neighbor_idx: np.ndarray,
    water_surface_offset: np.ndarray,
    filled_elevation: np.ndarray,
    spill_target: np.ndarray,
    prev_channel_depth: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """Flow target per node, among its k nearest neighbors strictly below its own elevation
    (a downhill candidate) -- preferring whichever candidate already has the deepest
    established channel (`prev_channel_depth > CHANNEL_PREFERENCE_THRESHOLD_M`), falling back
    to plain steepest descent only when *no* downhill candidate has a real channel yet. Real
    rivers meander within, and stay inside, their own existing valley rather than
    recalculating the mathematically steepest path every step -- this is that preference
    applied to routing itself, distinct from (and upstream of) erosion.py's own
    channel_boost, which only affects how *fast* a node erodes once water is already flowing
    there. -1 if there's no downhill candidate at all (a sink) -- unless the sink's current
    water surface (elevation + `water_surface_offset`, the previous step's water surface above
    the cell's centre, a one-step-lagged "memory" of the water surface; compute_hydrology
    recovers it from lake_depth through lakes.CellHypsometry) has already reached its
    basin's true spill point, in which case it redirects to spill_target instead of staying
    a dead-end sink forever. Ocean nodes are never routed (they're a destination, not a
    source).

    Also returns `should_spill`, the exact per-node mask of which sinks got redirected this
    way -- `compute_hydrology` needs this specific mask (not something recomputed after the
    fact from `flow_target == spill_target`, which could false-positive on an ordinary
    steepest-descent node that happens to coincide with a neighboring basin's spill_target) to
    know which lakes just found a real outlet, for the breach-erosion term (see its own
    docstring in `compute_hydrology`).

    The target routes liquid on the ground even at sub-zero annual mean. At an ice margin
    it also receives material routed off the glacier surface (#539, #991)."""
    if _routing_rust.RUST_AVAILABLE:
        return _routing_rust.flow_direction(
            elevation, is_ocean, neighbor_idx, water_surface_offset, filled_elevation,
            spill_target, prev_channel_depth, CHANNEL_PREFERENCE_THRESHOLD_M,
        )
    flow_target = _downhill_flow_target(elevation, is_ocean, neighbor_idx, prev_channel_depth)

    is_sink = (flow_target < 0) & ~is_ocean
    water_surface = elevation + water_surface_offset
    # A rim at or below the sink's own centre (a breach notch cut to the floor, issue #297)
    # spills whatever water the sink holds. The water surface of a partly wet cell sits below
    # its centre (CellHypsometry), so testing it against a centre-height rim held a breached
    # pit's first shallow water forever -- and with it rivers of up to 13,000 m^3/s (#503).
    should_spill = is_sink & ((water_surface >= filled_elevation) | (filled_elevation <= elevation))
    flow_target = np.where(should_spill, spill_target, flow_target).astype(np.int64)
    flow_target = np.where(is_ocean, -1, flow_target).astype(np.int64)
    return flow_target, should_spill


def _flow_edge_length_m(
    points: np.ndarray, flow_target: np.ndarray,
    planet_radius_m: float = PLANET_RADIUS_KM * 1000.0,
) -> np.ndarray:
    """Geodesic length of each node's flow edge, floored at 1 m (1 m for a node with no target)."""
    safe_target = np.where(flow_target >= 0, flow_target, 0)
    run_m = (
        geometry.angular_distance(points, points[safe_target])
        * (float(planet_radius_m) / 1000.0) * 1000.0
    )
    return np.where(flow_target >= 0, np.maximum(run_m, 1.0), 1.0)


def _slope_to_flow_target(
    points: np.ndarray, elevation: np.ndarray, flow_target: np.ndarray,
    *, planet_radius_m: float = PLANET_RADIUS_KM * 1000.0,
) -> np.ndarray:
    """Dimensionless rise/run from each node to its own flow_target (0 for a node with no
    target) -- the slope a river's mouth speed uses (see group_rivers), distinct from
    erosion.py's own SLOPE_NEIGHBOR_COUNT=4 "lowest of k neighbors" slope: it follows
    `flow_target` (this module's own k=FLOW_NEIGHBOR_COUNT graph), not erosion's separate,
    smaller neighborhood."""
    has_target = flow_target >= 0
    safe_target = np.where(has_target, flow_target, 0)
    drop = np.where(has_target, elevation - elevation[safe_target], 0.0)
    return np.where(
        has_target,
        np.clip(drop, 0.0, None) / _flow_edge_length_m(points, flow_target, planet_radius_m),
        0.0,
    )


def compute_river_speed(slope: np.ndarray, discharge_m3_s: np.ndarray | float) -> np.ndarray:
    """Stylized, unitless speed using physical discharge on the default-density reference scale."""
    flow_scale = discharge_m3_s_to_flow_accum_mm_yr(np.asarray(discharge_m3_s, dtype=float))
    return RIVER_SPEED_COEFFICIENT * np.sqrt(np.clip(slope, 0.0, None)) * np.power(flow_scale, RIVER_SPEED_DISCHARGE_EXPONENT)


def _routing_order(elevation: np.ndarray, is_ocean: np.ndarray, flow_target: np.ndarray) -> tuple[list[int], list[int]]:
    """Land nodes in an order where every node comes before its own flow_target, plus any
    nodes on a flow cycle. Each node has one outgoing edge, so a cycle cannot drain to a sink.

    Elevation-descending is such an order whenever every land->land edge runs strictly
    downhill, which is the common case. But spill routing (a filled lake's outlet) and ice
    routing (`ice_flow_target`, judged against elevation + lake + ice) can point a node at a
    higher neighbour, and an elevation sweep then adds that node's flux to a target it already
    visited -- flux that is never passed on or deposited (issue #275: ~0.1% of routed
    sediment and ~9% of glacier-carried sediment silently vanished per step). In that case
    this falls back to Kahn's algorithm, highest available node first, so the order still
    matches the elevation sweep wherever the graph allows."""
    land_indices = np.nonzero(~is_ocean)[0]
    targets = flow_target[land_indices]
    land_edge = targets >= 0
    land_edge[land_edge] = ~is_ocean[targets[land_edge]]
    if not np.any(elevation[targets[land_edge]] >= elevation[land_indices[land_edge]]):
        return land_indices[np.argsort(-elevation[land_indices])].tolist(), []

    # NumPy's downhill sort preserves its tie order; NaNs keep Python's heap
    # behavior, while off-ice infinities do not prevent native routing (#1046).
    if (
        _routing_rust.has_kernel("routing_order_rs")
        and not np.any(np.isnan(elevation[land_indices]))
    ):
        return _routing_rust.routing_order(elevation, is_ocean, flow_target)

    n = len(elevation)
    indegree = np.bincount(targets[land_edge], minlength=n)
    heap = [(-float(elevation[i]), int(i)) for i in land_indices[indegree[land_indices] == 0]]
    heapq.heapify(heap)
    flow_target_list = flow_target.tolist()
    is_ocean_list = is_ocean.tolist()
    indegree_list = indegree.tolist()
    elevation_list = elevation.tolist()
    order = []
    while heap:
        _, i = heapq.heappop(heap)
        order.append(i)
        target = flow_target_list[i]
        if target >= 0 and not is_ocean_list[target]:
            indegree_list[target] -= 1
            if indegree_list[target] == 0:
                heapq.heappush(heap, (-elevation_list[target], target))
    if len(order) == len(land_indices):
        return order, []
    placed = np.zeros(n, dtype=bool)
    placed[order] = True
    return order, land_indices[~placed[land_indices]].tolist()


def flow_cycles(flow_target: np.ndarray) -> list[np.ndarray]:
    """Every cycle in the `flow_target` graph, as an array of its nodes. Pointer doubling
    finds one node on each cycle (whatever doesn't end at -1 after `n` hops sits on one); a
    short walk from it lists the rest."""
    n = len(flow_target)
    if n == 0:
        return []
    jump = np.append(np.where(flow_target >= 0, flow_target, n), n)
    hops = 1
    while hops < n:
        jump = jump[jump]
        hops *= 2
    ends = jump[:n]
    cycles: list[np.ndarray] = []
    seen: set[int] = set()
    for start in np.unique(ends[ends < n]).tolist():
        if start in seen:
            continue
        cycle = [start]
        node = int(flow_target[start])
        while node != start:
            cycle.append(node)
            node = int(flow_target[node])
        seen.update(cycle)
        cycles.append(np.asarray(cycle, dtype=np.int64))
    return cycles


def _apply_downstream_node_losses(
    node: int,
    through_flux: list[float],
    erosion_only_flux: list[float] | None,
    loss: list[float],
    retain: list[float],
    deposited: list[float],
    retained: list[float],
    evaporated: list[float],
) -> None:
    evaporated_here = through_flux[node] * loss[node]
    through_flux[node] -= evaporated_here
    evaporated[node] += evaporated_here
    if erosion_only_flux is not None:
        erosion_only_flux[node] -= erosion_only_flux[node] * loss[node]
    retained_here = through_flux[node] * retain[node]
    through_flux[node] -= retained_here
    deposited[node] += retained_here
    retained[node] += retained_here


def route_downstream(
    elevation: np.ndarray,
    is_ocean: np.ndarray,
    flow_target: np.ndarray,
    source_amount: np.ndarray,
    retain_fraction: np.ndarray | None = None,
    loss_fraction: np.ndarray | None = None,
    erosion_only_source_amount: np.ndarray | None = None,
) -> DownstreamRoutingResult:
    """Single forward sweep over land nodes in elevation-descending order, accumulating
    `source_amount` downstream along `flow_target` edges. Correct in one pass because every
    node's target is visited *later* in this same order -- see `_routing_order` for the
    spill/ice edges that point uphill and the topological order used when they exist. `loss_fraction` is an in-transit evaporative loss (see
    hydrology.RIVER_EVAPORATION_* constants): unlike `retain_fraction`, which *deposits* the
    retained share locally (sediment settling out of the flow), a lost share simply vanishes
    -- it isn't added to `deposited` at all, since it left as atmospheric moisture, not as
    material staying in the channel. Applied first, at every node's own turn, before
    retention -- so, like flow_accum itself, the lost fraction compounds along a long flow
    path rather than being taken once at the very end. The result's `through_flux` and
    `deposited` arrays preserve the old return values. It also names retained volume, dead-end
    settlement, ocean export, cycle settlement, evaporation and the residual; callers auditing
    a budget must inspect these destinations instead of inferring them from `deposited`. When
    `erosion_only_source_amount` is supplied, it is propagated beside the primary source with
    the same losses but without retention/deposition, and remains the third item when unpacked."""
    n = len(elevation)
    if _routing_rust.has_kernel("route_downstream_rs"):
        order, stuck = _routing_order(elevation, is_ocean, flow_target)
        arrays = _routing_rust.route_downstream(
            order, stuck, flow_target, is_ocean, source_amount,
            retain_fraction if retain_fraction is not None else np.zeros(n),
            loss_fraction if loss_fraction is not None else np.zeros(n), erosion_only_source_amount,
        )
        through, deposited, retained, sink, export, cycle, evaporated, erosion = arrays
        source_total = float(np.where(~is_ocean, source_amount, 0.0).sum())
        residual = source_total - (
            sum(retained.tolist()) + sum(sink.tolist()) + sum(export.tolist())
            + sum(cycle.tolist()) + sum(evaporated.tolist())
        )
        return DownstreamRoutingResult(
            through, deposited, retained, sink, export, cycle, evaporated,
            erosion if erosion_only_source_amount is not None else None, residual,
        )
    through_flux = np.where(~is_ocean, source_amount, 0.0).astype(np.float64).tolist()
    erosion_only_flux = (
        np.where(~is_ocean, erosion_only_source_amount, 0.0).astype(np.float64).tolist()
        if erosion_only_source_amount is not None
        else None
    )
    deposited = [0.0] * n
    retained = [0.0] * n
    sink_settlement = [0.0] * n
    ocean_export = [0.0] * n
    cycle_settlement = [0.0] * n
    evaporated = [0.0] * n
    retain = (retain_fraction if retain_fraction is not None else np.zeros(n)).tolist()
    loss = (loss_fraction if loss_fraction is not None else np.zeros(n)).tolist()
    is_ocean_list = is_ocean.tolist()
    flow_target_list = flow_target.tolist()

    order, stuck = _routing_order(elevation, is_ocean, flow_target)
    for i in order:
        _apply_downstream_node_losses(
            i, through_flux, erosion_only_flux, loss, retain, deposited, retained, evaporated
        )

        target = flow_target_list[i]
        if target < 0:
            deposited[i] += through_flux[i]
            sink_settlement[i] += through_flux[i]
            continue
        if is_ocean_list[target]:
            deposited[target] += through_flux[i]
            ocean_export[target] += through_flux[i]
        else:
            through_flux[target] += through_flux[i]
            if erosion_only_flux is not None:
                erosion_only_flux[target] += erosion_only_flux[i]
    # A node on a flow cycle has no valid place in the sweep. Apply its losses and retention,
    # then name the remainder as cycle settlement instead of making it indistinguishable from
    # ordinary sink settlement (#731).
    for i in stuck:
        _apply_downstream_node_losses(
            i, through_flux, erosion_only_flux, loss, retain, deposited, retained, evaporated
        )
        deposited[i] += through_flux[i]
        cycle_settlement[i] += through_flux[i]
        if erosion_only_flux is not None:
            erosion_only_flux[i] = 0.0

    source_total = float(np.where(~is_ocean, source_amount, 0.0).sum())
    residual = source_total - (
        sum(retained) + sum(sink_settlement) + sum(ocean_export) + sum(cycle_settlement) + sum(evaporated)
    )
    if erosion_only_flux is not None:
        erosion_only_result = np.array(erosion_only_flux)
    else:
        erosion_only_result = None
    return DownstreamRoutingResult(
        np.array(through_flux), np.array(deposited), np.array(retained), np.array(sink_settlement),
        np.array(ocean_export), np.array(cycle_settlement), np.array(evaporated), erosion_only_result,
        residual,
    )


def _deliver_unowned_river_overflow_to_ocean(route: RiverRoutingResult, is_ocean: np.ndarray):
    """Give exported lake water that stops on land a named ocean destination (#731).

    Lake-to-lake transfers are resolved in `lakes.solve_lakes_prognostic`. Any remainder
    settled by the river pass at a land sink or cycle has no lake body to receive it, so credit
    it to the ocean. Return any remainder and its node for the no-ocean warning.
    """
    land_settlement = route.settled_m3.copy()
    land_settlement[is_ocean] = 0.0
    nodes = np.flatnonzero(land_settlement > 0.0)
    if not len(nodes):
        return 0.0, -1
    ocean_nodes = np.flatnonzero(is_ocean)
    total = float(land_settlement.sum())
    if not len(ocean_nodes):
        return total, int(nodes[np.argmax(land_settlement[nodes])])

    # Global ocean credit has no resolved river mouth (#731). Keep it out of spatial
    # settlement arrays so geology and saved-discharge initialization see only real outlets.
    for settled_source in (
        route.settled_runoff_m3, route.settled_meltwater_m3, route.settled_prior_storage_m3,
    ):
        settled_source[~is_ocean] = 0.0
    route.ledger.unlocated_ocean_export_m3 += total
    route.cycle_settlement_m3[~is_ocean] = 0.0
    route.routed_m3[nodes] = 0.0
    route.ledger.land_settlement_m3 = 0.0
    route.ledger.ocean_export_m3 += total
    route.ledger.residual_m3 = (
        route.ledger.input_m3 + route.ledger.initial_storage_m3 - route.ledger.final_storage_m3
        - route.ledger.evaporation_m3 - route.ledger.ocean_export_m3
    )
    return 0.0, -1


def _route_external_water_sources(
    elevation: np.ndarray,
    is_ocean: np.ndarray,
    targets: np.ndarray,
    dry_runoff_m3: np.ndarray,
    wet_precip_m3: np.ndarray,
    meltwater_m3: np.ndarray,
    dry_transit_loss: np.ndarray,
    transit_loss: np.ndarray,
) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    """Route physical sources with their own transit-loss rules (#587)."""
    return {
        "dry_runoff": route_downstream(
            elevation, is_ocean, targets, dry_runoff_m3, loss_fraction=dry_transit_loss
        ),
        "meltwater": route_downstream(
            elevation, is_ocean, targets, meltwater_m3, loss_fraction=transit_loss
        ),
        "wet_precip": route_downstream(
            elevation, is_ocean, targets, wet_precip_m3, loss_fraction=np.zeros(len(elevation))
        ),
    }


def river_residence_time_s(length_m: np.ndarray, discharge_m3_s: np.ndarray) -> np.ndarray:
    """Reach travel time `L/U` from Raymond et al.'s (2012) mean velocity `U = 0.19 Q^0.29`,
    bounded by RIVER_MAX_RESIDENCE_SECONDS for vanishing discharge (RFC 0016 G0, #725)."""
    length = np.maximum(np.asarray(length_m, dtype=float), 1.0)
    velocity = 0.19 * np.power(np.clip(np.asarray(discharge_m3_s, dtype=float), 0.0, None), 0.29)
    residence = np.full(np.broadcast_shapes(length.shape, velocity.shape), RIVER_MAX_RESIDENCE_SECONDS)
    np.divide(length, velocity, out=residence, where=velocity > 0.0)
    return np.clip(residence, 1.0, RIVER_MAX_RESIDENCE_SECONDS)


def _sweep_river_reaches_python(
    order, target, is_ocean, stores, tau_s, dt_s, storage_0, runoff, melt, prior, runoff_loss, melt_loss,
):
    """The reservoir form of `route_downstream`: each node in `order` applies the exact
    constant-inflow update, then loses and passes on its outflow as that sweep would. A node
    that doesn't store water passes on all it receives (`storage_0` included). Mutates the
    source arrays, which accumulate inflow as the sweep moves down."""
    n = len(target)
    storage_1 = np.zeros(n)
    gross_out = np.zeros(n)
    routed = np.zeros(n)
    settled_runoff = np.zeros(n)
    settled_melt = np.zeros(n)
    settled_prior = np.zeros(n)
    ocean_export = np.zeros(n)
    evaporation = np.zeros(n)
    inflow = np.zeros(n)
    residual = np.zeros(n)
    for i in order:
        total_in = runoff[i] + melt[i] + prior[i]
        inflow[i] = total_in
        pass_fraction = 1.0
        released = storage_0[i]
        if stores[i] and dt_s > 0.0:
            ratio = dt_s / tau_s[i]
            drained = -np.expm1(-ratio)
            released = storage_0[i] * drained
            held = total_in * drained / ratio
            storage_1[i] = storage_0[i] - released + held
            pass_fraction = 1.0 - drained / ratio
        elif stores[i]:
            released = 0.0
            pass_fraction = 0.0
            storage_1[i] = storage_0[i]
        out_runoff = runoff[i] * pass_fraction
        out_melt = melt[i] * pass_fraction
        out_prior = prior[i] * pass_fraction + released
        gross_out[i] = out_runoff + out_melt + out_prior
        residual[i] = storage_0[i] + total_in - storage_1[i] - gross_out[i]
        # Water released from storage is mostly channel runoff, so it takes the runoff loss.
        kept_runoff = out_runoff * (1.0 - runoff_loss[i])
        kept_melt = out_melt * (1.0 - melt_loss[i])
        kept_prior = out_prior * (1.0 - runoff_loss[i])
        routed[i] = kept_runoff + kept_melt + kept_prior
        evaporation[i] = gross_out[i] - routed[i]
        downstream = target[i]
        if downstream < 0:
            settled_runoff[i] += kept_runoff
            settled_melt[i] += kept_melt
            settled_prior[i] += kept_prior
        elif is_ocean[downstream]:
            settled_runoff[downstream] += kept_runoff
            settled_melt[downstream] += kept_melt
            settled_prior[downstream] += kept_prior
            ocean_export[downstream] += routed[i]
        else:
            runoff[downstream] += kept_runoff
            melt[downstream] += kept_melt
            prior[downstream] += kept_prior
    return (
        storage_1, gross_out, routed, settled_runoff, settled_melt, settled_prior, ocean_export,
        evaporation, inflow, residual,
    )


def _sweep_river_reaches(
    order, target, is_ocean, stores, tau_s, dt_s, storage_0, runoff, melt, prior, runoff_loss, melt_loss,
):
    arrays = (order, target, is_ocean, stores, tau_s, storage_0, runoff, melt, prior, runoff_loss, melt_loss)
    dtypes = (np.int64, np.int64, bool, bool, np.float64, np.float64, np.float64, np.float64,
              np.float64, np.float64, np.float64)
    if (
        _routing_rust.has_kernel("sweep_river_reaches_rs")
        and all(isinstance(a, np.ndarray) and a.dtype == dtype and a.flags.c_contiguous
                for a, dtype in zip(arrays, dtypes, strict=True))
        and all(a.flags.writeable for a in (runoff, melt, prior))
        and not any(np.shares_memory(arrays[i], b) for i in (6, 7, 8)
                    for j, b in enumerate(arrays) if i != j)
    ):
        return _routing_rust.sweep_river_reaches(
            order, target, is_ocean, stores, tau_s, dt_s, storage_0, runoff, melt, prior, runoff_loss, melt_loss,
        )
    return _sweep_river_reaches_python(
        order, target, is_ocean, stores, tau_s, dt_s, storage_0, runoff, melt, prior, runoff_loss, melt_loss,
    )


def route_river_reservoirs(
    points: np.ndarray,
    elevation: np.ndarray,
    is_ocean: np.ndarray,
    flow_target: np.ndarray,
    stores_water: np.ndarray,
    runoff_m3_per_yr: np.ndarray,
    meltwater_m3_per_yr: np.ndarray,
    prior_storage_m3: np.ndarray,
    discharge_m3_s: np.ndarray,
    years: float,
    runoff_loss: np.ndarray,
    meltwater_loss: np.ndarray,
    *,
    initial_discharge_m3_s: np.ndarray | None = None,
    planet_radius_m: float = PLANET_RADIUS_KM * 1000.0,
) -> RiverRoutingResult:
    """Integrate RFC 0016's conservative linear reservoir over each routed reach (#725).

    `V1 = V0 e^(-dt/tau) + I tau (1 - e^(-dt/tau))`, and the outflow `V0 + I dt - V1` goes to the
    reach's own target. A steady reach therefore delivers exactly what `route_downstream` does.
    `discharge_m3_s` sets each reach's travel time, so the update stays linear in its inflow.
    Only `stores_water` reaches hold water: lake-covered nodes, sinks and flow cycles pass it on
    unchanged, so lake and river reservoirs stay disjoint and destinations match the control.
    Water left on a node that stopped being a reach moves on, into a lake or the ocean.
    `initial_discharge_m3_s` starts storage at `Q tau(Q)`, booked as initial state, not as input.
    """
    n = len(flow_target)
    interval_years = max(float(years), 0.0)
    target = np.asarray(flow_target, dtype=np.int64).copy()
    is_ocean = np.asarray(is_ocean, dtype=bool)
    order, stuck = _routing_order(elevation, is_ocean, target)
    target[stuck] = -1
    sweep_order = np.asarray(order + stuck, dtype=np.int64)
    stores = np.asarray(stores_water, dtype=bool) & (target >= 0) & ~is_ocean
    tau_s = river_residence_time_s(
        _flow_edge_length_m(points, target, planet_radius_m), discharge_m3_s,
    )

    storage_0 = np.maximum(np.asarray(prior_storage_m3, dtype=float), 0.0).copy()
    if initial_discharge_m3_s is not None:
        initial_q = np.maximum(initial_discharge_m3_s, 0.0)
        initial_tau_s = river_residence_time_s(
            _flow_edge_length_m(points, target, planet_radius_m), initial_q,
        )
        storage_0 = np.where(stores, initial_q * initial_tau_s, 0.0)
    initial_storage = storage_0.copy()
    initial_total = float(storage_0.sum())
    # Land that drowned this step hands its river water straight to the ocean.
    drowned_m3 = np.where(is_ocean, storage_0, 0.0)
    storage_0[is_ocean] = 0.0

    runoff = np.where(is_ocean, 0.0, np.maximum(runoff_m3_per_yr, 0.0)) * interval_years
    melt = np.where(is_ocean, 0.0, np.maximum(meltwater_m3_per_yr, 0.0)) * interval_years
    input_total = float(runoff.sum() + melt.sum())
    (
        storage_1, outflow, routed, settled_runoff, settled_melt, settled_prior, ocean_export,
        evaporation, inflow, reach_residual,
    ) = _sweep_river_reaches(
        sweep_order, target, is_ocean, stores, tau_s, interval_years * SECONDS_PER_YEAR, storage_0,
        runoff, melt, np.zeros(n),
        np.clip(np.asarray(runoff_loss, dtype=float), 0.0, 1.0),
        np.clip(np.asarray(meltwater_loss, dtype=float), 0.0, 1.0),
    )
    settled_prior += drowned_m3
    ocean_export += drowned_m3
    outflow += drowned_m3

    final_total = float(storage_1.sum())
    evaporation_total = float(evaporation.sum())
    ocean_total = float(ocean_export.sum())
    settled = settled_runoff + settled_melt + settled_prior
    cycle_settlement = np.zeros(n)
    cycle_settlement[stuck] = settled[stuck]
    land_settlement = float(settled[~is_ocean].sum())
    ledger = RiverWaterLedger(
        input_m3=input_total,
        lake_overflow_m3=0.0,
        initial_storage_m3=initial_total,
        final_storage_m3=final_total,
        gross_outflow_m3=float(outflow.sum()),
        evaporation_m3=evaporation_total,
        land_settlement_m3=land_settlement,
        ocean_export_m3=ocean_total,
        residual_m3=(
            input_total + initial_total - final_total - evaporation_total - ocean_total
            - land_settlement
        ),
        max_reach_residual_m3=float(np.abs(reach_residual).max()) if n else 0.0,
    )
    return RiverRoutingResult(
        initial_storage, storage_1, outflow, routed, settled_runoff, settled_melt, settled_prior,
        cycle_settlement, ocean_export, evaporation, inflow, reach_residual, ledger,
    )


def _meltwater_source_ledger(
    source_m3_per_yr: np.ndarray,
    source_loss: np.ndarray,
    points: np.ndarray,
    elevation: np.ndarray,
    is_ocean: np.ndarray,
    targets: np.ndarray,
    river_reach: np.ndarray,
    discharge_m3_s: np.ndarray,
    years: float,
    lake_owned: np.ndarray,
    *,
    ocean_source_m3_per_yr: float = 0.0,
    input_m3_per_yr: float | None = None,
) -> MeltwaterSourceLedger:
    """Attribute this interval's source through the linear river reservoirs (#1019).

    `input_m3_per_yr` may retain the pre-routing input so the glacier ledger also checks
    the mass transferred from the ice drainage graph to ground routing.
    """
    zeros = np.zeros(len(source_m3_per_yr))
    routed = route_river_reservoirs(
        points, elevation, is_ocean, targets, river_reach, zeros, source_m3_per_yr,
        zeros, discharge_m3_s, years, source_loss, source_loss,
    )
    settled = routed.settled_meltwater_m3
    return MeltwaterSourceLedger(
        input_m3=(
            routed.ledger.input_m3 + ocean_source_m3_per_yr * years
            if input_m3_per_yr is None else input_m3_per_yr * years
        ),
        lake_supply_m3=float(settled[~is_ocean & lake_owned].sum()),
        land_settlement_m3=float(settled[~is_ocean & ~lake_owned].sum()),
        ocean_export_m3=routed.ledger.ocean_export_m3 + ocean_source_m3_per_yr * years,
        transit_loss_m3=routed.ledger.evaporation_m3,
        river_storage_m3=routed.ledger.final_storage_m3,
    )


def _merge_river_passes(runoff: RiverRoutingResult, overflow: RiverRoutingResult) -> RiverWaterLedger:
    """One network budget for the runoff pass and the exported-overflow pass that follows it.
    The overflow pass's input is water the lake ledger already debited as it left."""
    first, second = runoff.ledger, overflow.ledger
    return RiverWaterLedger(
        input_m3=first.input_m3,
        lake_overflow_m3=second.input_m3,
        initial_storage_m3=first.initial_storage_m3 + second.initial_storage_m3,
        final_storage_m3=first.final_storage_m3 + second.final_storage_m3,
        gross_outflow_m3=first.gross_outflow_m3 + second.gross_outflow_m3,
        evaporation_m3=first.evaporation_m3 + second.evaporation_m3,
        land_settlement_m3=first.land_settlement_m3 + second.land_settlement_m3,
        ocean_export_m3=first.ocean_export_m3 + second.ocean_export_m3,
        residual_m3=first.residual_m3 + second.residual_m3,
        max_reach_residual_m3=max(first.max_reach_residual_m3, second.max_reach_residual_m3),
        unlocated_ocean_export_m3=first.unlocated_ocean_export_m3 + second.unlocated_ocean_export_m3,
    )
