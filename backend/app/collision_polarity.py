"""Which side of each continental collision front is the lower plate (issue #318, part of #315).

A continental collision inherits its polarity from the ocean that closed: the plate whose
ocean floor was subducting at that margin keeps its slab and goes under; the plate with the
arc stays on top. This module records that history where it happens and freezes a decision
for every active front before any plate deforms in a step. It decides; it doesn't act on the
decision. Retreat and Hm placement still treat both sides alike (#315 is the follow-up).

**Evidence.** Each step, three kinds of observations are binned onto the plates where they
happen, in each plate's own local frame, so they ride with the plate:

- `consumption`: oceanic-coded cells a plate actually lost to retreat under a neighbour
  (`record_consumption`, called from `quad_tectonics._retreat`). The plate that lost them
  gets `lower`, the neighbour that overrode them gets `upper` at the same place.
- `slab`: a plate's `torque.subducting_boundary_mask` nodes (its down-going side), which feel
  slab pull toward a converging neighbour. `lower` on that plate, `upper` on the neighbour's
  nearest nodes.
- `arc`: a plate's arc band, continental nodes facing converging ocean floor
  (`lithosphere_plate.continental_arc_band`). `upper` on the arc's plate, `lower` on the
  oceanic neighbour. This is a model cue, not an observation: the arc band follows
  continental crust, an oceanic neighbour and positive closing, with no test of which way a
  slab dips.

Each bin keeps its source, role, the neighbour at observation, when it was first and last
seen, and a count of node observations. Bins not seen for `EVIDENCE_LOOKBACK_YEARS` expire.
Because evidence sits on both sides of the contact, a third, oceanic plate that closed
between two continents can vanish and its history still survives on the continent it went
under.

**Fronts.** A front is an edge-connected stretch of contact between two plates where both
sides are continental-coded and the boundary is converging or overlapping. Fronts are matched
to the previous step's records by how much their plate-local extents overlap, one to one. A
record that matches several fronts has split (each extra front starts a child record with
the parent's polarity). Several records matching one front have grown together: those that
agree merge into the oldest, and those that disagree stay separate records, each keeping the
stretch of the front nearer its own nodes. A record keeps its polarity for life, so no
stretch of contact changes polarity while it lasts. A record expires after
`FRONT_EXPIRY_YEARS` without contact, which covers both separation and divergence, since a
diverging stretch is no longer a front; expired records are dropped before matching.

**Decision.** A new front looks up the evidence near it on both plates. The physical sources
(`consumption`, `slab`) decide when they agree; the `arc` cue decides only when no physical
evidence is present, and never overrules it. Evidence pointing both ways, or arcs on both
sides, is ambiguous. With nothing near the front, an adjacent front of the same pair lends
its polarity, then the pair's own evidence from elsewhere along their boundary decides, then
any front of the pair; only then a labelled heuristic (`_fallback`). See `_decide`.

**Freezing.** `observe_contacts` runs after every plate has shifted and before the first
`deform()`. It visits plates in id order, so its records and its per-plate lower/upper masks
(`World.collision_polarity_frame`) don't depend on `world.plates` order or deform order.

**Cost.** The prepass's boundary searches are the ones `deform()` needs, so they go through
`torque.BoundarySearchCache` and a plate that hasn't deformed yet is answered from the cache.
"""

from __future__ import annotations

import math
import time
from collections import defaultdict
from dataclasses import dataclass, field
from collections.abc import Sequence
from typing import Any, Protocol

import numpy as np
from scipy.spatial import cKDTree

from . import contact_fronts, geometry, lithosphere, spatial_index, torque, trace
from .contact_fronts import CollisionPolarity, ContactFront
from .elevation_lines import effective_is_continental_from_codes, line_spacing_rad
from .lithosphere_plate import CONTINENTAL_CONTESTED_RETREAT_MIN_RUN, continental_arc_band

from ._native import require_rust


class CollisionPolarityHost(Protocol):
    """Minimum host surface used by collision_polarity."""

    _topology_state: Any
    boundary_search_cache: Any
    collision_evidence: Any
    collision_polarity_frame: Any
    collision_polarity_stats: Any
    contact_fronts: Any
    elapsed_years: float
    node_density: float
    plates: Sequence[Any]
    topology_lineage: Any

_rust = require_rust("collision_front_labels_rs")



SOURCE_CONSUMPTION = 0
SOURCE_SLAB = 1
SOURCE_ARC = 2
SOURCE_NAMES = ("consumption", "slab", "arc")
_PHYSICAL_SOURCES = (SOURCE_CONSUMPTION, SOURCE_SLAB)
ROLE_UPPER = 1
ROLE_LOWER = -1

# Evidence bins are this many line spacings across, in the plate's own local frame. Two
# spacings keeps a long subduction zone to a few hundred bins while staying well inside the
# lookup radius below.
EVIDENCE_BIN_SPACINGS = 2.0
# A bin not observed for this long is forgotten. Long enough to bridge the last stage of an
# ocean's closure, when the arc and slab shut down before continents touch; short enough that
# a margin's polarity comes from its recent history, not from an ocean that closed long ago.
EVIDENCE_LOOKBACK_YEARS = 10_000_000.0
# Evidence counts toward a front when it lies within this many spacings of the front's nodes
# on the same plate. The arc band reaches `BOUNDARY_FORCE_REACH_MULTIPLIER` (3) spacings
# inboard of the contact, so 4 spacings covers it plus a bin's half-width.
EVIDENCE_LOOKUP_SPACINGS = 4.0
# Upper bound on evidence bins kept per plate, oldest dropped first. Ordinary worlds stay far
# below it; it only bounds a pathological case.
MAX_EVIDENCE_BINS_PER_PLATE = 20_000

# Contact nodes this close are one front: the boundary-force reach, so a stretch where the
# contact briefly stops converging for a node or two doesn't cut one front in two.
FRONT_LINK_SPACINGS = 3.0
# A front's nodes match a prior record's nodes within this distance on the same plate. A
# boundary moves at most a cell or two per step, so this follows a migrating front while
# keeping two fronts a few hundred km apart distinct.
FRONT_MATCH_SPACINGS = 3.0
# Smaller contacts are envelope fuzz, the same threshold continental retreat uses.
FRONT_MIN_NODES = CONTINENTAL_CONTESTED_RETREAT_MIN_RUN
# A new front with no evidence of its own copies a same-pair front this close (see `_decide`):
# twice the evidence lookup, comfortably past the matching tolerance.
FRONT_INHERIT_SPACINGS = 8.0
# A record with no matching front for this long expires: contact was lost, or the boundary
# stopped converging. Single source of truth in contact_fronts.
FRONT_EXPIRY_YEARS = contact_fronts.FRONT_EXPIRY_YEARS
# Minimum bidirectional overlap score required before reusing an unmatched front for a
# small continental fallback patch, keeping 1-node touches from hijacking unrelated fronts.
MIN_FALLBACK_REUSE_SCORE = 0.25

# Evidence one way is ambiguous when the opposing share exceeds this.
AMBIGUOUS_MINORITY_SHARE = 0.25
# The fallback's motion test calls two speeds tied within this, m/s (0.1 cm/yr).
FALLBACK_SPEED_TIE_M_PER_S = 0.001 / torque.SECONDS_PER_YEAR
# Topology reconciliation: a stored point stays with a descendant plate whose nearest node is
# within this many spacings of it.
REHOME_SPACINGS = 2.0
# A contact's closing rate is averaged over nodes this close to the other plate: its leading
# edge, not the whole boundary-force band (RFC 0008's gate probe, #395).
CONTACT_EDGE_SPACINGS = 1.5


@dataclass
class EvidenceStore:
    """One plate's binned evidence, one row per (bin, source, role, neighbour)."""

    bin_rad: float
    keys: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int64))
    source: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int8))
    role: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int8))
    neighbour: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int64))
    first_seen: np.ndarray = field(default_factory=lambda: np.zeros(0))
    last_seen: np.ndarray = field(default_factory=lambda: np.zeros(0))
    count: np.ndarray = field(default_factory=lambda: np.zeros(0))

    def __len__(self) -> int:
        return len(self.keys)

    def local_points(self) -> np.ndarray:
        return _bin_centres(self.keys, self.bin_rad)


@dataclass
class CollisionFront:
    """Legacy persistent continental contact record (pre-#1261 saves only).

    New worlds and migrated saves store polarity on `contact_fronts.ContactFront.polarity`
    (`CollisionPolarity`). Kept here so v1-v4 pickles and pre-#1261 v5 saves thaw cleanly.
    """

    front_id: int
    plate_ids: tuple[int, int]  # ascending
    lower_plate_id: int
    source: str
    ambiguous: bool
    fallback_basis: str | None
    votes: dict[str, float]
    established_years: float
    last_contact_years: float
    contact_steps: int = 1
    parent_id: int | None = None
    scope: str = "front"
    side_points: dict[int, np.ndarray] = field(default_factory=dict)

    @property
    def upper_plate_id(self) -> int:
        a, b = self.plate_ids
        return b if self.lower_plate_id == a else a


@dataclass
class PlateCollisionMasks:
    """One plate's frozen front membership for this step, over its node order at the prepass
    (which is its node order at the start of its `deform()`)."""

    lower: np.ndarray  # front nodes where this plate is the lower plate
    upper: np.ndarray  # front nodes where this plate is the upper plate
    front_id: np.ndarray  # record id per front node, -1 elsewhere
    node_keys: np.ndarray  # exact sparse-cell identity/order captured by the prepass
    continental: np.ndarray  # effective node type frozen with the contact snapshot
    retreat_eligible: np.ndarray  # lower & contested: what may be consumed
    # Eligibility after the run-size gate, before the no-craton gate: the lower-plate retreat
    # candidates, cratonic ones included, so a probe can count where a craton jams a front
    # (RFC 0008's gate, #395).
    run_eligible: np.ndarray
    retreatable: np.ndarray  # frozen eligibility after the run-size gate and the no-craton gate (#340)
    override: np.ndarray  # upper & contested: what overrides rather than retreats


@dataclass
class PolarityFrame:
    """The prepass's frozen decisions for one step."""

    elapsed_years: float
    masks: dict[int, PlateCollisionMasks]
    # front id -> (lower plate id, upper plate id), for fronts in contact this step.
    polarity: dict[int, tuple[int, int]]
    # Sorted plate pair -> its contact this step, for RFC 0008's jam test (`PairContact`).
    contacts: dict[tuple[int, int], "PairContact"] = field(default_factory=dict)


@dataclass
class PairContact:
    """One plate pair's contact at the prepass, summed over both sides (RFC 0008, #401).
    `merge_split.find_jammed_pairs` judges it."""

    sides: int = 0  # plates that reach the other within the boundary-force band: 1 is a sliver
    nodes: int = 0  # band or contested nodes facing the other plate
    jammed: int = 0  # of those, nodes a craton jams (see `_pair_contacts`)
    edge: int = 0  # nodes within CONTACT_EDGE_SPACINGS of the other plate
    edge_closing_rad_per_yr: float = 0.0  # summed over the edge nodes; positive = converging


@dataclass
class _Contact:
    plate: object
    points: np.ndarray
    continental: np.ndarray
    inputs: torque.BoundaryForceInputs
    convergent: np.ndarray
    contested: np.ndarray


# --- Evidence bins ---------------------------------------------------------------------------


def _bin_half_range(bin_rad: float) -> int:
    return int(np.ceil(1.0 / bin_rad)) + 1


def _bin_keys(local_xyz: np.ndarray, bin_rad: float) -> np.ndarray:
    half = _bin_half_range(bin_rad)
    side = 2 * half + 1
    cells = np.floor(np.asarray(local_xyz, dtype=float) / bin_rad).astype(np.int64) + half
    return (cells[:, 0] * side + cells[:, 1]) * side + cells[:, 2]


def _bin_centres(keys: np.ndarray, bin_rad: float) -> np.ndarray:
    half = _bin_half_range(bin_rad)
    side = 2 * half + 1
    keys = np.asarray(keys, dtype=np.int64)
    cells = np.stack([keys // (side * side), (keys // side) % side, keys % side], axis=-1)
    return geometry.normalize((cells - half + 0.5) * bin_rad)


def _merge_rows(store: EvidenceStore, rows: dict[str, np.ndarray]) -> None:
    """Fold `rows` into `store`: one row per (bin, source, role, neighbour), keeping the
    earliest first sighting, the latest last sighting and the summed count. Sorted, so the
    result doesn't depend on the order observations arrived in."""
    keys = np.concatenate([store.keys, rows["keys"]])
    if not len(keys):
        return
    source = np.concatenate([store.source, rows["source"]])
    role = np.concatenate([store.role, rows["role"]])
    neighbour = np.concatenate([store.neighbour, rows["neighbour"]])
    first = np.concatenate([store.first_seen, rows["first_seen"]])
    last = np.concatenate([store.last_seen, rows["last_seen"]])
    count = np.concatenate([store.count, rows["count"]])
    order = np.lexsort((neighbour, role, source, keys))
    keys, source, role, neighbour = keys[order], source[order], role[order], neighbour[order]
    first, last, count = first[order], last[order], count[order]
    starts = np.flatnonzero(
        np.concatenate(
            [[True], (keys[1:] != keys[:-1]) | (source[1:] != source[:-1]) | (role[1:] != role[:-1]) | (neighbour[1:] != neighbour[:-1])]
        )
    )
    store.keys = keys[starts]
    store.source = source[starts]
    store.role = role[starts]
    store.neighbour = neighbour[starts]
    store.first_seen = np.minimum.reduceat(first, starts)
    store.last_seen = np.maximum.reduceat(last, starts)
    store.count = np.add.reduceat(count, starts)


def _keep_rows(store: EvidenceStore, keep: np.ndarray) -> None:
    store.keys = store.keys[keep]
    store.source = store.source[keep]
    store.role = store.role[keep]
    store.neighbour = store.neighbour[keep]
    store.first_seen = store.first_seen[keep]
    store.last_seen = store.last_seen[keep]
    store.count = store.count[keep]


def _store_for(world: CollisionPolarityHost, plate_id: int) -> EvidenceStore:
    store = world.collision_evidence.get(plate_id)
    if store is None:
        store = EvidenceStore(EVIDENCE_BIN_SPACINGS * line_spacing_rad(world.node_density))
        world.collision_evidence[plate_id] = store
    return store


def add_evidence(
    world: CollisionPolarityHost, plate, world_xyz: np.ndarray, source: int, role: int, neighbour_ids: np.ndarray, years: float | None = None
) -> None:
    """Bin observations at `world_xyz` (on `plate`) into its evidence store, with the
    neighbour responsible for each one."""
    world_xyz = np.asarray(world_xyz, dtype=float).reshape(-1, 3)
    if not len(world_xyz):
        return
    now = world.elapsed_years if years is None else years
    store = _store_for(world, plate.plate_id)
    n = len(world_xyz)
    _merge_rows(
        store,
        {
            "keys": _bin_keys(geometry.to_local(plate.frame, world_xyz), store.bin_rad),
            "source": np.full(n, source, dtype=np.int8),
            "role": np.full(n, role, dtype=np.int8),
            "neighbour": np.broadcast_to(np.asarray(neighbour_ids, dtype=np.int64), (n,)).copy(),
            "first_seen": np.full(n, now),
            "last_seen": np.full(n, now),
            "count": np.ones(n),
        },
    )
    _stats(world)[f"evidence_obs_{SOURCE_NAMES[source]}"] += n


def record_consumption(world: CollisionPolarityHost, plate, world_xyz: np.ndarray, is_oceanic: np.ndarray, neighbour_ids: np.ndarray, neighbours: list) -> None:
    """Oceanic-coded cells `plate` lost to retreat this step: `lower` evidence on `plate`,
    and `upper` on the neighbour that overrode each one, at the same place in its frame.
    `neighbour_ids` is each removed cell's nearest other plate, from the step's
    `BoundaryForceInputs`; `neighbours` are the plate objects those ids refer to."""
    mask = np.asarray(is_oceanic, dtype=bool) & (np.asarray(neighbour_ids) >= 0)
    if not np.any(mask):
        return
    points = np.asarray(world_xyz, dtype=float)[mask]
    ids = np.asarray(neighbour_ids, dtype=np.int64)[mask]
    add_evidence(world, plate, points, SOURCE_CONSUMPTION, ROLE_LOWER, ids)
    by_id = {p.plate_id: p for p in neighbours}
    for neighbour_id in np.unique(ids):
        neighbour = by_id.get(int(neighbour_id))
        if neighbour is not None:
            add_evidence(world, neighbour, points[ids == neighbour_id], SOURCE_CONSUMPTION, ROLE_UPPER, plate.plate_id)


def _expire_evidence(world: CollisionPolarityHost, now: float) -> None:
    for plate_id in list(world.collision_evidence):
        store = world.collision_evidence[plate_id]
        keep = store.last_seen >= now - EVIDENCE_LOOKBACK_YEARS
        if len(store) and np.count_nonzero(keep) > MAX_EVIDENCE_BINS_PER_PLATE:
            # Most recent first; ties by position so the cut is deterministic.
            order = np.lexsort((store.neighbour, store.role, store.source, store.keys, -store.last_seen))
            keep = np.zeros(len(store), dtype=bool)
            keep[order[:MAX_EVIDENCE_BINS_PER_PLATE]] = True
        _keep_rows(store, keep)
        if not len(store):
            del world.collision_evidence[plate_id]


# --- The prepass -----------------------------------------------------------------------------


_STAT_KEYS = (
    "prepass_calls",
    "prepass_seconds",
    "prepass_searches",
    "deform_searches",
    "deform_searches_reused",
    "front_steps",
    "fronts_created",
    "fronts_split",
    "fronts_merged",
    "conflicts_kept_apart",
    "fronts_expired",
    "fronts_dropped_topology",
    "fronts_split_topology",
    "fronts_fused",
    "decided_consumption",
    "decided_slab",
    "decided_arc",
    "decided_inherited",
    "decided_fallback",
    "scope_front",
    "scope_pair",
    "scope_record",
    "fallback_no_evidence",
    "fallback_ambiguous",
    "ambiguous_physical",
    "ambiguous_opposing_arcs",
    "arc_overruled",
    "fallback_motion",
    "fallback_size",
    "fallback_plate_id",
    "evidence_obs_consumption",
    "evidence_obs_slab",
    "evidence_obs_arc",
)


def _stats(world: CollisionPolarityHost) -> dict:
    stats = world.collision_polarity_stats
    for key in _STAT_KEYS:
        stats.setdefault(key, 0)
    return stats


@trace.traced("Detecting collisions", trace.PLATES, user=True)
def observe_contacts(
    world: CollisionPolarityHost, years: float, *, retreat_distances: dict[int, float] | None = None
) -> PolarityFrame:
    """The prepass: Pass A updates persistent `ContactFront`s from post-rotation raw pairing;
    Pass B classifies boundaries, records evidence, decides continental polarity onto
    `ContactFront.polarity`, and freezes `world.collision_polarity_frame`."""
    start = time.perf_counter()
    stats = _stats(world)
    spacing_rad = line_spacing_rad(world.node_density)
    reach_rad = torque.BOUNDARY_FORCE_REACH_MULTIPLIER * spacing_rad
    cache = world.boundary_search_cache
    if cache is None:
        cache = torque.BoundarySearchCache()
    # Motion ran against the pre-rotation trees. These counters intentionally measure the
    # post-rotation prepass and deform passes only; the cache itself spans all three phases.
    searches_before = cache.searches
    now = world.elapsed_years

    plates = sorted((p for p in world.plates if p.node_count() > 0), key=lambda p: p.plate_id)
    by_id = {p.plate_id: p for p in plates}
    contacts: dict[int, _Contact] = {}
    for plate in plates:
        neighbours = cache.neighbours(plate, plates, reach_rad)
        inputs = torque.gather_boundary_force_inputs(plate, neighbours, spacing_rad, reach_rad, cache)
        contested = torque.contested_boundary_mask(plate, neighbours, inputs, reach_rad, cache)
        contacts[plate.plate_id] = _Contact(
            plate=plate,
            points=inputs.own_points,
            continental=effective_is_continental_from_codes(inputs.own_crust_type_codes, plate.crust_type == "continental"),
            inputs=inputs,
            convergent=np.zeros(len(inputs.own_points), dtype=bool),
            contested=contested,
        )

    step = contact_fronts.update_fronts(world, contacts, spacing_rad, reach_rad, retreat_distances, stats=stats)

    for plate in plates:
        c = contacts[plate.plate_id]
        contact_fronts.attach_fronts_to_inputs(world, plate, c.inputs, reach_rad=reach_rad)
        neighbours = cache.neighbours(plate, plates, reach_rad)
        convergent, _, _, _ = torque.classify_boundary_nodes(plate, neighbours, c.inputs, reach_rad, cache, contested=c.contested)
        c.convergent = convergent
        closing = torque.boundary_closing_rate_m_per_s(plate, c.inputs)
        _observe(world, by_id, c, continental_arc_band(plate, c.inputs, closing), SOURCE_ARC, ROLE_UPPER)
        slab_mask = (
            torque.attached_to_own_front_mask(plate, c.inputs) & torque._jam_contact(plate, c.inputs, reach_rad)
            if getattr(world, "slab_couplings_enabled", False)
            else torque.subducting_boundary_mask(plate, c.inputs, reach_rad)
        )
        _observe(world, by_id, c, slab_mask, SOURCE_SLAB, ROLE_LOWER)
    _expire_evidence(world, now)

    masks = {
        pid: PlateCollisionMasks(
            lower=np.zeros(len(c.points), dtype=bool),
            upper=np.zeros(len(c.points), dtype=bool),
            front_id=np.full(len(c.points), -1, dtype=np.int64),
            node_keys=c.plate.cell_keys.copy(),
            continental=c.continental.copy(),
            retreat_eligible=np.zeros(len(c.points), dtype=bool),
            run_eligible=np.zeros(len(c.points), dtype=bool),
            retreatable=np.zeros(len(c.points), dtype=bool),
            override=np.zeros(len(c.points), dtype=bool),
        )
        for pid, c in contacts.items()
    }

    pair_fronts = _collect_pair_collision_fronts(world, contacts, step, spacing_rad)
    polarity: dict[int, tuple[int, int]] = {}
    for pair, front_segments in pair_fronts.items():
        _update_pair_polarities(world, pair, front_segments, contacts, spacing_rad, now, stats)
        for front, segment in front_segments:
            pol = front.polarity
            assert pol is not None
            polarity[front.front_id] = (pol.lower_plate_id, front.upper_plate_id)
            for side, idx in segment.items():
                if not len(idx):
                    continue
                m = masks[side]
                if side == pol.lower_plate_id:
                    m.lower[idx] = True
                else:
                    m.upper[idx] = True
                m.front_id[idx] = front.front_id
        stats["front_steps"] += len(front_segments)

    for pid, m in masks.items():
        contested = contacts[pid].contested
        m.retreat_eligible = m.lower & contested
        plate = by_id[pid]
        from . import cratons

        eligible = _retreat_runs(plate, m.retreat_eligible, m.continental)

        m.run_eligible = eligible
        m.retreatable = eligible & cratons.retreat_allowed(plate)
        m.override = m.upper & contested
    frame = PolarityFrame(elapsed_years=now, masks=masks, polarity=polarity)
    frame.contacts = _pair_contacts(frame, contacts, by_id, spacing_rad, reach_rad)
    world.collision_polarity_frame = frame
    stats["prepass_calls"] += 1
    stats["prepass_searches"] += cache.searches - searches_before
    stats["prepass_seconds"] += time.perf_counter() - start
    cache.prepass_mark = (cache.searches, cache.reused)
    return frame


def retreat_candidates(frame: PolarityFrame, plate, contested: np.ndarray) -> np.ndarray:
    """`plate`'s nodes that `boundary_context` would let retreat this step, before `_retreat`'s
    no-craton filter (`cratons.retreat_allowed`): its `shrinkable`, with an active polarized
    front's craton-free `retreatable` replaced by `run_eligible`. On such a front
    `shrinkable` is already craton-filtered, so a cratonic lower cell facing ordinary crust
    would otherwise never count as jammed (RFC 0008, #395)."""
    masks = frame.masks[plate.plate_id]
    shrinkable = _retreat_runs(plate, contested, masks.continental)
    active = [
        front_id
        for front_id, (lower_id, upper_id) in frame.polarity.items()
        if plate.plate_id in (lower_id, upper_id) and _front_retreats(frame, front_id, lower_id, upper_id)
    ]
    if not active:
        return shrinkable
    nodes = np.isin(masks.front_id, active)
    return (shrinkable & ~nodes) | (masks.run_eligible & masks.lower & nodes & masks.continental)


def _retreat_runs(plate, contested: np.ndarray, continental: np.ndarray) -> np.ndarray:
    """`boundary_context`'s retreat rule, node by node (RFC 0009, #447): any contested oceanic
    node, and contested continental nodes in runs of `CONTINENTAL_CONTESTED_RETREAT_MIN_RUN`."""
    from .quad_tectonics import components_of_at_least

    return (contested & ~continental) | components_of_at_least(plate, contested & continental, CONTINENTAL_CONTESTED_RETREAT_MIN_RUN)


def _front_retreats(frame: PolarityFrame, front_id: int, lower_id: int, upper_id: int) -> bool:
    """Whether `boundary_context` treats the front as polarized: continental on the upper side,
    with some continental lower cell free to retreat. Otherwise it falls back to bilateral
    retreat."""
    lower, upper = frame.masks.get(lower_id), frame.masks.get(upper_id)
    if lower is None or upper is None:
        return False
    on_lower, on_upper = lower.front_id == front_id, upper.front_id == front_id
    return bool(np.any(on_upper & upper.continental) and np.any(lower.retreatable & on_lower & lower.continental))


def _pair_contacts(
    frame: PolarityFrame, contacts: dict[int, _Contact], by_id: dict, spacing_rad: float, reach_rad: float
) -> dict[tuple[int, int], PairContact]:
    """Every plate pair's contact this step, with RFC 0008's jammed nodes (#395, #401). A
    contact node (in the boundary-force band, or contested) is jammed when it holds craton
    and either retreat would consume it, which `cratons.retreat_allowed` forbids, or the
    neighbour's nearest node holds craton too. Read here because this is where the step's
    retreat is decided: after the shift, before any plate deforms."""
    out: dict[tuple[int, int], PairContact] = defaultdict(PairContact)
    for pid, c in contacts.items():
        inputs = c.inputs
        owner = inputs.neighbor_plate_id
        contact = ((inputs.dist_to_neighbor <= reach_rad) | c.contested) & (owner >= 0)
        if not np.any(contact):
            continue
        other_ids = np.unique(owner[contact])
        other_craton = np.zeros(len(owner), dtype=bool)
        for other_id in other_ids:
            mine = owner == other_id
            other_craton[mine] = by_id[int(other_id)].collect("craton_crust_m")[inputs.neighbor_node_index[mine]] > 0.0
        candidate = retreat_candidates(frame, c.plate, c.contested)
        jammed = contact & (inputs.own_craton_m > 0.0) & (candidate | other_craton)
        edge = contact & (inputs.dist_to_neighbor <= CONTACT_EDGE_SPACINGS * spacing_rad)
        closing = torque.closing_rad_per_yr(c.plate, inputs)
        for other_id in other_ids:
            mine = contact & (owner == other_id)
            pair = (pid, int(other_id)) if pid < other_id else (int(other_id), pid)
            record = out[pair]
            record.sides += 1
            record.nodes += int(np.count_nonzero(mine))
            record.jammed += int(np.count_nonzero(mine & jammed))
            record.edge += int(np.count_nonzero(mine & edge))
            record.edge_closing_rad_per_yr += float(closing[mine & edge].sum())
    return dict(out)


def finish_deform_pass(world: CollisionPolarityHost, years: float = 0.0) -> None:
    """Book how much of the deform pass the prepass's searches spared, and drop the step's
    search cache."""
    contact_fronts.commit_deform_pass(world, years)
    cache = world.boundary_search_cache
    if cache is not None:
        stats = _stats(world)
        searches, reused = cache.prepass_mark
        stats["deform_searches"] += cache.searches - searches
        stats["deform_searches_reused"] += cache.reused - reused
    world.boundary_search_cache = None


def _observe(world: CollisionPolarityHost, by_id: dict, c: _Contact, mask: np.ndarray, source: int, role: int) -> None:
    """Evidence on both sides: `role` on this plate's `mask` nodes, the opposite role on each
    responsible neighbour's nearest node. Neighbours are observed in whatever order plates
    are visited; `_merge_rows` sorts, so that order doesn't show in the store."""
    idx = np.flatnonzero(mask & (c.inputs.neighbor_plate_id >= 0))
    if not len(idx):
        return
    ids = c.inputs.neighbor_plate_id[idx]
    add_evidence(world, c.plate, c.points[idx], source, role, ids)
    for neighbour_id in np.unique(ids):
        neighbour = by_id.get(int(neighbour_id))
        if neighbour is None:
            continue
        sel = idx[ids == neighbour_id]
        points = neighbour.all_points_and_elevation()[0][c.inputs.neighbor_node_index[sel]]
        add_evidence(world, neighbour, points, source, -role, c.plate.plate_id)


def _front_component_labels(points: np.ndarray, link: float) -> np.ndarray:
    return _rust.collision_front_labels_rs(np.ascontiguousarray(points, dtype=np.float64), link, spatial_index.FUSED)


def _overlap_points(pts: np.ndarray, stored_pts: np.ndarray, tol: float) -> float:
    if not len(pts) or not len(stored_pts):
        return 0.0
    near_f = np.isfinite(cKDTree(stored_pts).query(pts, distance_upper_bound=tol)[0])
    near_r = np.isfinite(cKDTree(pts).query(stored_pts, distance_upper_bound=tol)[0])
    return float(near_f.sum() + near_r.sum()) / float(len(pts) + len(stored_pts))


def _match_or_create_continental_fallback(
    world: CollisionPolarityHost,
    pair: tuple[int, int],
    contact_a: _Contact,
    idx_a: np.ndarray,
    contact_b: _Contact,
    idx_b: np.ndarray,
    spacing_rad: float,
) -> ContactFront:
    """Reuse an unmatched `ContactFront` of `pair` overlapping an uncovered continental-collision
    component, or create a fallback `ContactFront` for it."""
    a, b = pair
    tol = FRONT_MATCH_SPACINGS * spacing_rad
    pts_a = contact_a.points[idx_a]
    pts_b = contact_b.points[idx_b]
    best_score = 0.0
    best_front: ContactFront | None = None
    for f in world.contact_fronts:
        if f.plate_ids != pair or math.isnan(f.inactive_since_years):
            continue
        score = 0.5 * _overlap_points(pts_a, geometry.to_world(contact_a.plate.frame, f.side_a_points), tol)
        score += 0.5 * _overlap_points(pts_b, geometry.to_world(contact_b.plate.frame, f.side_b_points), tol)
        if score > best_score:
            best_score, best_front = score, f

    if best_front is not None and best_score >= MIN_FALLBACK_REUSE_SCORE:
        return contact_fronts.make_continental_fallback_front(
            world, pair, contact_a, idx_a, contact_b, idx_b, spacing_rad, reuse_front=best_front
        )
    created = contact_fronts.make_continental_fallback_front(world, pair, contact_a, idx_a, contact_b, idx_b, spacing_rad)
    world.contact_fronts.append(created)
    return created


def _assign_component_to_fronts(
    world: CollisionPolarityHost,
    pair: tuple[int, int],
    contacts: dict[int, _Contact],
    step: contact_fronts.SlabStep,
    pair_fronts: dict[int, ContactFront],
    comp_a: np.ndarray,
    comp_b: np.ndarray,
    per_front: dict[int, dict[int, list[np.ndarray]]],
    spacing_rad: float,
) -> None:
    a, b = pair
    fids_a = step.node_front_id[a][comp_a]
    fids_b = step.node_front_id[b][comp_b]
    cov_a = np.isin(fids_a, list(pair_fronts)) if pair_fronts else np.zeros(len(comp_a), dtype=bool)
    cov_b = np.isin(fids_b, list(pair_fronts)) if pair_fronts else np.zeros(len(comp_b), dtype=bool)
    if np.any(cov_a) or np.any(cov_b):
        for side, comp_idx, fids, cov in ((a, comp_a, fids_a, cov_a), (b, comp_b, fids_b, cov_b)):
            for fid in np.unique(fids[cov]):
                per_front[int(fid)][side].append(comp_idx[cov & (fids == fid)])
        if not np.all(cov_a) or not np.all(cov_b):
            cov_pts = np.concatenate([contacts[a].points[comp_a[cov_a]], contacts[b].points[comp_b[cov_b]]])
            cov_fids = np.concatenate([fids_a[cov_a], fids_b[cov_b]])
            tree = cKDTree(cov_pts)
            for side, comp_idx, cov in ((a, comp_a, cov_a), (b, comp_b, cov_b)):
                if not np.all(cov):
                    uncov = comp_idx[~cov]
                    _, near = tree.query(contacts[side].points[uncov])
                    assigned = cov_fids[near]
                    for fid in np.unique(assigned):
                        per_front[int(fid)][side].append(uncov[assigned == fid])
        return
    fb = _match_or_create_continental_fallback(world, pair, contacts[a], comp_a, contacts[b], comp_b, spacing_rad)
    pair_fronts[fb.front_id] = fb
    if len(comp_a):
        step.node_front_id[a][comp_a] = fb.front_id
    if len(comp_b):
        step.node_front_id[b][comp_b] = fb.front_id
    per_front[fb.front_id][a].append(comp_a)
    per_front[fb.front_id][b].append(comp_b)


def _collect_pair_collision_fronts(
    world: CollisionPolarityHost,
    contacts: dict[int, _Contact],
    step: contact_fronts.SlabStep,
    spacing_rad: float,
) -> dict[tuple[int, int], list[tuple[ContactFront, dict[int, np.ndarray]]]]:
    """Group continental-collision nodes into connected components (`>= FRONT_MIN_NODES`) and project
    eligible cells onto `ContactFront`s (creating fallback fronts only for uncovered components)."""
    sides: dict[tuple[int, int], dict[int, np.ndarray]] = defaultdict(dict)
    for pid, c in contacts.items():
        nb = c.inputs.neighbor_plate_id
        idx = np.flatnonzero(c.convergent & c.continental & (nb >= 0))
        for q in np.unique(nb[idx]):
            q = int(q)
            if q not in contacts:
                continue
            sel = idx[nb[idx] == q]
            sel = sel[contacts[q].continental[c.inputs.neighbor_node_index[sel]]]
            if len(sel):
                sides[(min(pid, q), max(pid, q))][pid] = sel

    active_by_pair: dict[tuple[int, int], dict[int, ContactFront]] = defaultdict(dict)
    for f in world.contact_fronts:
        if math.isnan(f.inactive_since_years):
            active_by_pair[f.plate_ids][f.front_id] = f

    link = FRONT_LINK_SPACINGS * spacing_rad
    out: dict[tuple[int, int], list[tuple[ContactFront, dict[int, np.ndarray]]]] = {}
    for pair in sorted(sides):
        a, b = pair
        ia = sides[pair].get(a, np.zeros(0, dtype=np.int64))
        ib = sides[pair].get(b, np.zeros(0, dtype=np.int64))
        points = np.concatenate([contacts[a].points[ia], contacts[b].points[ib]])
        if len(points) < FRONT_MIN_NODES:
            continue
        labels = _front_component_labels(points, link)
        _, first = np.unique(labels, return_index=True)
        pair_fronts = active_by_pair[pair]
        per_front: dict[int, dict[int, list[np.ndarray]]] = defaultdict(lambda: {a: [], b: []})
        for label in labels[np.sort(first)]:
            members = np.flatnonzero(labels == label)
            if len(members) < FRONT_MIN_NODES:
                continue
            comp_a = ia[members[members < len(ia)]]
            comp_b = ib[members[members >= len(ia)] - len(ia)]
            _assign_component_to_fronts(world, pair, contacts, step, pair_fronts, comp_a, comp_b, per_front, spacing_rad)
        if per_front:
            out[pair] = [
                (
                    pair_fronts[fid],
                    {
                        side: (np.concatenate(parts) if parts else np.zeros(0, dtype=np.int64))
                        for side, parts in per_front[fid].items()
                    },
                )
                for fid in sorted(per_front)
            ]
    return out


def _new_polarity(pair: tuple[int, int], now: float) -> CollisionPolarity:
    return CollisionPolarity(
        lower_plate_id=int(pair[0]),
        source="fallback",
        ambiguous=False,
        fallback_basis=None,
        votes={},
        established_years=float(now),
        last_contact_years=float(now),
    )


def _update_pair_polarities(
    world: CollisionPolarityHost,
    pair: tuple[int, int],
    front_segments: list[tuple[ContactFront, dict[int, np.ndarray]]],
    contacts: dict[int, _Contact],
    spacing_rad: float,
    now: float,
    stats: dict,
) -> None:
    """Update existing polarities and run two-pass order-independent decision for newly colliding fronts."""
    undecided: list[tuple[ContactFront, dict[int, np.ndarray]]] = []
    for front, seg in front_segments:
        if front.polarity is not None:
            front.polarity.last_contact_years = float(now)
            front.polarity.contact_steps += 1
        else:
            undecided.append((front, seg))
    if not undecided:
        return

    a, b = pair
    radius = EVIDENCE_LOOKUP_SPACINGS * spacing_rad
    ambiguous_local: dict[int, dict[str, float]] = {}
    remaining: list[tuple[ContactFront, dict[int, np.ndarray]]] = []

    # Pass 1: evaluate local "front" evidence across all newly colliding fronts first.
    for front, seg in undecided:
        def near_front(side: int, store: EvidenceStore, seg=seg) -> np.ndarray:
            other = b if side == a else a
            look = contacts[side].points[seg[side]] if len(seg[side]) else contacts[other].points[seg[other]]
            rows = geometry.to_world(contacts[side].plate.frame, store.local_points())
            return np.isfinite(cKDTree(look).query(rows, distance_upper_bound=radius)[0])

        pol = _new_polarity(pair, now)
        positive, negative = _tally(world, pair, near_front)
        outcome = _judge(world, pair, pol, positive, negative)
        if outcome == "decided":
            pol.votes = {name: float(positive[k] - negative[k]) for k, name in enumerate(SOURCE_NAMES)}
            pol.scope = "front"
            front.polarity = pol
            stats["fronts_created"] += 1
            stats[f"decided_{pol.source}"] += 1
            stats["scope_front"] += 1
        elif outcome == "ambiguous":
            ambiguous_local[front.front_id] = {name: float(positive[k] - negative[k]) for k, name in enumerate(SOURCE_NAMES)}
            remaining.append((front, seg))
        else:
            remaining.append((front, seg))

    # Pass 2a: locally ambiguous fronts go straight to fallback.
    still_undecided: list[tuple[ContactFront, dict[int, np.ndarray]]] = []
    for front, seg in remaining:
        if front.front_id in ambiguous_local:
            pol = _new_polarity(pair, now)
            pol.ambiguous = True
            pol.votes = ambiguous_local[front.front_id]
            pol.source = "fallback"
            pol.scope = "fallback"
            pol.lower_plate_id, pol.fallback_basis = _fallback(front, seg, contacts, spacing_rad)
            front.polarity = pol
            stats["fronts_created"] += 1
            stats["decided_fallback"] += 1
            stats["fallback_ambiguous"] += 1
            stats[f"fallback_{pol.fallback_basis}"] += 1
        else:
            still_undecided.append((front, seg))

    # Pass 2b: propagate / pair-evidence / fallback in deterministic nearest-sibling order.
    while still_undecided:
        candidates = []
        for idx, (front, seg) in enumerate(still_undecided):
            sibling, gap = _nearest_pair_record(world, front, seg, contacts)
            candidates.append((gap, front.front_id, idx, front, seg, sibling))
        candidates.sort(key=lambda item: (item[0], item[1]))
        gap, _, chosen_idx, front, seg, sibling = candidates[0]
        still_undecided.pop(chosen_idx)
        pol = _new_polarity(pair, now)
        _decide_nonlocal(world, pair, pol, front, seg, contacts, spacing_rad, (sibling, gap))
        front.polarity = pol
        stats["fronts_created"] += 1


def _verdict(positive: float, negative: float) -> str | None:
    """"a" (positive wins), "b", "ambiguous", or None for no evidence."""
    total = positive + negative
    if total <= 0.0:
        return None
    if min(positive, negative) / total > AMBIGUOUS_MINORITY_SHARE:
        return "ambiguous"
    return "a" if positive > negative else "b"


def _tally(world: CollisionPolarityHost, pair: tuple[int, int], select) -> tuple[np.ndarray, np.ndarray]:
    """Evidence weight per source on both plates of `pair`, over the rows `select(side, store)`
    picks: (toward `pair[0]` upper, toward `pair[1]` upper)."""
    a, b = pair
    positive = np.zeros(len(SOURCE_NAMES))
    negative = np.zeros(len(SOURCE_NAMES))
    for side in pair:
        store = world.collision_evidence.get(side)
        if store is None or not len(store):
            continue
        rows = select(side, store)
        if not np.any(rows):
            continue
        # Upper on `a` (or lower on `b`) says `a` is upper.
        toward_a = (store.role[rows] == ROLE_UPPER) == (side == a)
        np.add.at(positive, store.source[rows][toward_a], store.count[rows][toward_a])
        np.add.at(negative, store.source[rows][~toward_a], store.count[rows][~toward_a])
    return positive, negative


def _judge(world: CollisionPolarityHost, pair: tuple[int, int], pol: CollisionPolarity, positive: np.ndarray, negative: np.ndarray) -> str | None:
    """Apply one tier's evidence to `pol`: physical sources decide when they agree, the arc
    cue only without them. Returns "decided", "ambiguous" or None (no evidence)."""
    stats = _stats(world)
    a, b = pair
    physical = list(_PHYSICAL_SOURCES)
    verdict = _verdict(float(positive[physical].sum()), float(negative[physical].sum()))
    arc_verdict = _verdict(float(positive[SOURCE_ARC]), float(negative[SOURCE_ARC]))
    if verdict in ("a", "b"):
        winning = positive if verdict == "a" else negative
        pol.source = SOURCE_NAMES[physical[int(np.argmax(winning[physical]))]]
        pol.lower_plate_id = int(b if verdict == "a" else a)
        if arc_verdict in ("a", "b") and arc_verdict != verdict:
            stats["arc_overruled"] += 1
        return "decided"
    if verdict == "ambiguous":
        stats["ambiguous_physical"] += 1
        return "ambiguous"
    if arc_verdict in ("a", "b"):
        pol.source = "arc"
        pol.lower_plate_id = int(b if arc_verdict == "a" else a)
        return "decided"
    if arc_verdict == "ambiguous":
        stats["ambiguous_opposing_arcs"] += 1
        return "ambiguous"
    return None


def _decide_nonlocal(
    world: CollisionPolarityHost,
    pair: tuple[int, int],
    pol: CollisionPolarity,
    front: ContactFront,
    seg: dict[int, np.ndarray],
    contacts: dict[int, _Contact],
    spacing_rad: float,
    sibling_info: tuple[ContactFront | None, float],
) -> None:
    """Pass 2b tiers (adjacent -> pair -> any_record -> fallback) for a newly colliding front
    that had no local tier-1 evidence in Pass 1."""
    stats = _stats(world)
    a, b = pair
    sibling, gap = sibling_info

    def naming_other(side: int, store: EvidenceStore) -> np.ndarray:
        return store.neighbour == (b if side == a else a)

    def inherit() -> bool:
        if sibling is None or sibling.polarity is None:
            return False
        pol.lower_plate_id = int(sibling.polarity.lower_plate_id)
        pol.source = "inherited"
        pol.scope = "record"
        pol.parent_id = int(sibling.front_id)
        stats["decided_inherited"] += 1
        stats["scope_record"] += 1
        return True

    if gap <= FRONT_INHERIT_SPACINGS * spacing_rad and inherit():
        return

    positive, negative = _tally(world, pair, naming_other)
    outcome = _judge(world, pair, pol, positive, negative)
    if outcome is not None:
        pol.votes = {name: float(positive[k] - negative[k]) for k, name in enumerate(SOURCE_NAMES)}
        pol.scope = "pair"
        if outcome == "decided":
            stats[f"decided_{pol.source}"] += 1
            stats["scope_pair"] += 1
            return
        pol.ambiguous = True
    elif inherit():
        return

    pol.source = "fallback"
    pol.scope = "fallback"
    pol.lower_plate_id, pol.fallback_basis = _fallback(front, seg, contacts, spacing_rad)
    stats["decided_fallback"] += 1
    stats["fallback_ambiguous" if pol.ambiguous else "fallback_no_evidence"] += 1
    stats[f"fallback_{pol.fallback_basis}"] += 1


def _nearest_pair_record(
    world: CollisionPolarityHost, front: ContactFront, seg: dict[int, np.ndarray], contacts: dict[int, _Contact]
) -> tuple[ContactFront | None, float]:
    """The live polarized front of the same pair whose stored nodes come closest to `seg`, ties
    to the lower id, and that distance; (None, inf) if the pair has no other polarized front."""
    best: tuple[float, int] | None = None
    chosen = None
    a, b = front.plate_ids
    for other in world.contact_fronts:
        if other.plate_ids != front.plate_ids or other.front_id == front.front_id or other.polarity is None:
            continue
        if not math.isnan(other.inactive_since_years):
            continue
        gap = np.inf
        for side, stored in ((a, other.side_a_points), (b, other.side_b_points)):
            if not len(stored) or not len(seg[side]):
                continue
            stored_world = geometry.to_world(contacts[side].plate.frame, stored)
            gap = min(gap, float(cKDTree(stored_world).query(contacts[side].points[seg[side]])[0].min()))
        key = (gap, other.front_id)
        if best is None or key < best:
            best, chosen = key, other
    return chosen, (best[0] if best is not None else np.inf)


def _fallback(
    front: ContactFront, seg: dict[int, np.ndarray], contacts: dict[int, _Contact], spacing_rad: float
) -> tuple[int, str]:
    """Heuristic polarity when the evidence can't decide. Returns (lower plate id, basis)."""
    a, b = front.plate_ids
    speed = {}
    for side in (a, b):
        other = b if side == a else a
        points = contacts[side].points[seg[side]] if len(seg[side]) else contacts[other].points[seg[other]]
        toward = front.normal if side == a else -front.normal
        velocity = np.cross(np.asarray(contacts[side].plate.omega, dtype=float), points)
        plate_radius_m = float(getattr(contacts[side].plate, "planet_radius_m", lithosphere.PLANET_RADIUS_M))
        speed[side] = float(np.mean(np.sum(velocity * toward, axis=-1))) * plate_radius_m / torque.SECONDS_PER_YEAR
    if abs(speed[a] - speed[b]) > FALLBACK_SPEED_TIE_M_PER_S:
        return (a if speed[a] > speed[b] else b), "motion"
    area = {side: float(np.sum(contacts[side].plate.accounting_areas_m2(spacing_rad))) for side in (a, b)}
    if not np.isclose(area[a], area[b], rtol=1e-9, atol=0.0):
        return (a if area[a] < area[b] else b), "size"
    return a, "plate_id"


# --- Topology --------------------------------------------------------------------------------


def begin_topology(world: CollisionPolarityHost) -> dict[int, np.ndarray]:
    """Before `merge_split.apply_topology_changes`: start recording plate lineage and keep
    each plate's frame, so stored local points can still be placed in the world afterwards."""
    world.topology_lineage = []
    frames = {p.plate_id: p.frame.copy() for p in world.plates}
    world._topology_state = (frames, 0)
    return frames


def _topology_unchanged(world: CollisionPolarityHost, frames_before: dict[int, np.ndarray], lineage: list[tuple[int, int]]) -> bool:
    if lineage or len(world.plates) != len(frames_before):
        return False
    return all(
        (prev := frames_before.get(p.plate_id)) is not None and np.array_equal(p.frame, prev)
        for p in world.plates
    )


def rehome_pre_merge(world: CollisionPolarityHost) -> None:
    """Re-home contact fronts after defunct-plate removal and defragmentation, before
    `merge_split.update_collision_progress` reads active fronts."""
    state = getattr(world, "_topology_state", None)
    if state is None:
        return
    frames_before, offset = state
    lineage = world.topology_lineage or []
    slice_lin = lineage[offset:]
    if world.contact_fronts and not _topology_unchanged(world, frames_before, slice_lin):
        contact_fronts.rehome_topology(world, frames_before, slice_lin, stats=_stats(world))
    world._topology_state = ({p.plate_id: p.frame.copy() for p in world.plates}, len(lineage))


def rehome_pre_split(world: CollisionPolarityHost) -> None:
    """Re-home contact fronts for merges before `rift_damage.damage_pass`, and refresh front classes."""
    state = getattr(world, "_topology_state", None)
    if state is None:
        return
    frames_before, offset = state
    lineage = world.topology_lineage or []
    slice_lin = lineage[offset:]
    if world.contact_fronts and not _topology_unchanged(world, frames_before, slice_lin):
        contact_fronts.rehome_topology(world, frames_before, slice_lin, stats=_stats(world))
        contact_fronts.refresh_front_classes(world)
    world._topology_state = ({p.plate_id: p.frame.copy() for p in world.plates}, len(lineage))


def end_topology(world: CollisionPolarityHost, frames_before: dict[int, np.ndarray]) -> None:
    """Move evidence and unified `ContactFront` records onto the plates that now carry them."""
    lineage = world.topology_lineage or []
    world.topology_lineage = None
    state = getattr(world, "_topology_state", None)
    world._topology_state = None
    stats = _stats(world)
    if world.contact_fronts:
        if state is not None:
            cf_frames, offset = state
            slice_lin = lineage[offset:]
            if not _topology_unchanged(world, cf_frames, slice_lin):
                contact_fronts.rehome_topology(world, cf_frames, slice_lin, stats=stats)
        elif not _topology_unchanged(world, frames_before, lineage):
            contact_fronts.rehome_topology(world, frames_before, lineage, stats=stats)
    live, children, tol = contact_fronts.topology_context(world, frames_before, lineage)

    for pid in sorted(world.collision_evidence):
        if not contact_fronts.plate_changed(pid, live, children, frames_before):
            continue
        store = world.collision_evidence.pop(pid)
        world_xyz, owner = contact_fronts.topology_owners(pid, store.local_points(), frames_before, children, live, tol)
        for new_pid in np.unique(owner[owner >= 0]):
            sel = owner == new_pid
            target = _store_for(world, int(new_pid))
            _merge_rows(
                target,
                {
                    "keys": _bin_keys(geometry.to_local(live[int(new_pid)].frame, world_xyz[sel]), target.bin_rad),
                    "source": store.source[sel],
                    "role": store.role[sel],
                    "neighbour": store.neighbour[sel],
                    "first_seen": store.first_seen[sel],
                    "last_seen": store.last_seen[sel],
                    "count": store.count[sel],
                },
            )


def note_lineage(world: CollisionPolarityHost, parent_id: int, child_id: int) -> None:
    """Record that `child_id` now carries ground that belonged to `parent_id` (a merge, a
    split, a fragment), for `end_topology`. A no-op outside a topology pass."""
    lineage = getattr(world, "topology_lineage", None)
    if lineage is not None:
        lineage.append((int(parent_id), int(child_id)))


# --- Reporting -------------------------------------------------------------------------------


def summary(world: CollisionPolarityHost) -> dict:
    """The replay diagnostics: decision-source shares, fallback and ambiguity rates, record
    churn, and what the prepass cost and saved."""
    stats = dict(_stats(world))
    sources = ("consumption", "slab", "arc", "inherited", "fallback")
    decided = sum(stats[f"decided_{name}"] for name in sources)
    share = (lambda n: n / decided) if decided else (lambda n: 0.0)
    observed = sum(stats[f"evidence_obs_{name}"] for name in SOURCE_NAMES)
    deform_total = stats["deform_searches"] + stats["deform_searches_reused"]
    return {
        "counters": stats,
        "fronts_active": len(world.collision_polarity_frame.polarity) if world.collision_polarity_frame is not None else 0,
        "front_records": sum(1 for f in world.contact_fronts if f.polarity is not None),
        "evidence_bins": int(sum(len(s) for s in world.collision_evidence.values())),
        "decision_share": {name: share(stats[f"decided_{name}"]) for name in sources},
        "scope_share": {name: share(stats[f"scope_{name}"]) for name in ("front", "record", "pair")},
        "fallback_rate": share(stats["decided_fallback"]),
        "ambiguity_rate": share(stats["ambiguous_physical"] + stats["ambiguous_opposing_arcs"]),
        "evidence_obs_share": {name: (stats[f"evidence_obs_{name}"] / observed if observed else 0.0) for name in SOURCE_NAMES},
        "churn": {key: stats[key] for key in ("fronts_created", "fronts_split", "fronts_merged", "conflicts_kept_apart", "fronts_expired", "fronts_dropped_topology", "fronts_split_topology", "fronts_fused")},
        "prepass_seconds_per_step": stats["prepass_seconds"] / stats["prepass_calls"] if stats["prepass_calls"] else 0.0,
        # Searches deform() would have run without the cache, and how many the cache answered.
        "deform_search_reuse": stats["deform_searches_reused"] / deform_total if deform_total else 0.0,
        "net_extra_searches_per_step": (
            (stats["prepass_searches"] - stats["deform_searches_reused"]) / stats["prepass_calls"] if stats["prepass_calls"] else 0.0
        ),
    }
