"""Plate topology changes: consumption, continental-collision merging, and mantle-flow-
driven splitting.

Unlike rotation and boundary evolution, these are rare, discrete, topology-changing events,
so a one-time resample onto a fresh local lattice (merge) or a plane cut through existing
nodes (split) is an acceptable cost here -- the exact, no-resampling guarantee only matters
for routine per-step motion.

Merging in particular is deliberately slow: a pair of continental plates has to stay
continuously close and converging (see find_continental_collision_pairs) for a sustained,
randomized 0-100 Myr (COLLISION_MERGE_MIN/MAX_YEARS, tracked in World.collision_progress)
before they're even eligible to merge, and at most one merge happens per step -- see
update_collision_progress and apply_topology_changes. apply_topology_changes returns a list
of human-readable event strings for whatever happened, which world.step_world threads
through to the API for the frontend's event console.

COLLISION_MERGE_MIN_YEARS dropped 50M -> 0 (2026-09-20, issue #120: a #171-style sweep found
this the single strongest lever on the long-run land-fraction decline -- shortening the
wait window raised land fraction monotonically across every tested setting, see
https://github.com/adubey/mantle-bloom/issues/120#issuecomment-5753096565). Zeroing the
minimum removes the guaranteed wait entirely, so a pair becomes eligible to roll for merge
from its very first continuously-colliding step -- MERGE_PROBABILITY_SCALE (see
_merge_probability) is what now keeps that from reading as instant fusion the moment two
continents touch, since _merge_probability's own size/speed formula already returns close to
1.0 for a small pair regardless of MERGE_PROBABILITY_FLOOR (that floor only bites for a
pair large enough to approach MERGE_SIZE_UNLIKELY_FRACTION).
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any, Protocol

import numpy as np
from scipy.cluster.vq import kmeans2
from scipy.spatial import cKDTree

from . import (
    collision_polarity,
    continental_ledger,
    cratons,
    geometry,
    mantle,
    phase_budget,
    plates as plates_mod,
    rift_damage,
    torque,
    trace,
)
from .hydroclimate import mobile_cover
from .boundary import MERGE_THRESHOLD_RAD, TRANSFORM_RATE_THRESHOLD, closing_rate
from .elevation_lines import (
    DEFRAG_CONNECT_RADIUS_MULT,
    TARGET_LINE_SPACING_RAD,
    line_spacing_rad,
)
from .plates import Plate, query_workers
from .spatial_index import SpatialIndex


class MergeSplitHost(Protocol):
    """Minimum host surface used by merge_split."""

    collision_polarity_frame: Any
    collision_progress: Any
    debug_diagnostics: bool
    elapsed_years: float
    next_plate_id: int
    node_density: float
    overlap_progress: Any
    plates: Sequence[Any]
    seed: int
    split_method: str
    steps_taken: int
    def log_event(self, message: str) -> None: ...
    def record_removed_points(self, points_xyz: Any, plate_id: int) -> None: ...


# Reference (World.node_density == 1.0) values -- kept as bare module constants (still the
# default any direct caller/test without a World gets), scaled at the point of use inside
# find_continental_collision_pairs/merge_plates by this world's own node_density instead of
# read bare, same reasoning as boundary.py's own _far_threshold_rad and friends.
MERGE_CONTACT_DISTANCE_RAD = MERGE_THRESHOLD_RAD
MERGE_MIN_CONTACT_NODES = 4
# A single step can already show a real (not just proximity-driven) closing rate over part
# of a shared boundary without the two plates being in anything like a genuine, sustained
# collision -- a curving boundary is often locally convergent in one stretch even while the
# plates as a whole are just sliding past each other. Checking the instantaneous rate alone
# still merged plates within a step or two of first contact. Real continental collisions
# play out over tens of millions of years, so a pair only actually merges once they've been
# continuously close-and-converging (see find_continental_collision_pairs) for a sustained
# duration, randomized per pair within this range so unrelated collisions don't all resolve
# in lockstep.
COLLISION_MERGE_MIN_YEARS = 0
COLLISION_MERGE_MAX_YEARS = 100_000_000

# Even a pair that's collided long enough shouldn't merge for certain if the result would be
# a large chunk of the whole world -- real supercontinents form slowly and are the exception,
# not the norm every sustained collision should produce. Combined *node-count* share of the
# world is resolution-independent (a fraction, not a raw count) and directly targets what a
# merge actually produces: how much of the sphere the surviving plate would cover.
MERGE_SIZE_UNLIKELY_FRACTION = 0.25
MERGE_PROBABILITY_FLOOR = 0.02  # never impossible -- real supercontinents do form eventually

# Uniform scale-down on _merge_probability's own size/speed-based value, introduced alongside
# COLLISION_MERGE_MIN_YEARS -> 0 above. A pair no longer has to wait a guaranteed minimum
# before its first merge roll -- but without this, a small/typical pair (whose own `base`
# below is already close to 1.0 regardless of MERGE_PROBABILITY_FLOOR) would then be nearly
# certain to fuse on the very next step it's continuously colliding, i.e. effectively the
# instant two continents touch. This is a starting guess, "slightly" below 1.0, not derived
# from a target annual rate -- needs its own #120-style sweep to actually tune, same as every
# other constant this file's own review history has landed as a placeholder.
MERGE_PROBABILITY_SCALE = 0.85

# A fast relative motion between two colliding continental plates means a decisive, head-on
# convergence rather than a slow oblique graze -- it should resolve more readily, even for a
# large pair the size gate above would otherwise crush to the floor. Requested directly from
# a long-run save where a cluster of continental plates had piled into a stationary
# "supercontinent" of ~9 mutually-overlapping plates that essentially never fused. A pair
# whose relative rotation rate approaches MAX_PLATE_RATE gets up to this fraction of the
# remaining distance from its size-gated probability to certainty.
SPEED_MERGE_BOOST = 0.5

# Backstop for the same pile-up: two continental plates whose node clouds have genuinely
# interpenetrated by at least this fraction (of the more-covered plate's nodes) and stayed
# that way for at least FORCED_MERGE_SUSTAINED_YEARS have, physically, already merged -- only
# the bookkeeping hasn't caught up. Fuse them regardless of the closing-rate / size roll
# (which the deepest overlaps fail anyway: they overlap so completely they no longer register
# a closing rate, so `find_continental_collision_pairs` stops tracking them and their
# collision timer never accumulates). Tracked exactly like the closing-rate collision timer
# -- see `update_overlap_progress` / `World.overlap_progress` -- and, like every other
# topology change, at most one forced fusion resolves per step.
FORCED_MERGE_OVERLAP_FRACTION = 0.30
FORCED_MERGE_SUSTAINED_YEARS = 30_000_000

# A node count, not a distance -- doesn't scale automatically with TARGET_LINE_SPACING_RAD
# the way the distance-based thresholds elsewhere do. Node count for a given physical plate
# area scales with the *square* of resolution, so this
# is scaled by node_density directly at the point of use.
#
# Halved 1200 -> 600 (2026): the great-circle cut between the two k-means flow centroids is
# frequently lopsided, so at 1200 a plate needed well over 2*1200 well-distributed nodes for
# *both* halves to clear the floor -- instrumenting a real run showed plates repeatedly
# clearing both physics gates only to have plate.split() reject the cut on size, and true
# rift-splits essentially never happening while merges/consumption ran unchecked (reported:
# "the number of plates is decreasing over time"). 600 still means each half is a genuinely
# plate-sized fragment, not a near-continent; SPLIT_MIN_AGE_YEARS is what actually blocks the
# freshly-split-daughter sliver cascade.
SPLIT_MIN_NODES = 700
# A single rigid rotation essentially never fits a wide footprint's flow samples exactly
# -- any spatially-varying field sampled over a large angular extent has *some* residual,
# even for a plate that has no business splitting. These thresholds need to sit well above
# that everyday baseline, or the split check fires on ordinary plates every time it runs.
# Lowered from 9.0/6.0 cm/yr (2026) -- with the torque engine a large continental plate gets
# a *good* rigid-rotation fit (measured residual ~0.3-0.7x the old threshold), so ordinary
# supercontinent-scale plates never tripped the residual gate and never rifted; 6.0/4.0 is
# still ~3-4x the everyday oceanic-plate baseline the instrumented run showed.
SPLIT_RMS_RESIDUAL_THRESHOLD = mantle.cm_per_yr_to_rad_per_yr(6.0)
SPLIT_MIN_POLE_SEPARATION = mantle.cm_per_yr_to_rad_per_yr(4.0)
# Cooldown after a plate is created (by generation, split, or merge) before it's eligible
# to split again. Without this, a freshly-split daughter plate -- still not a perfect rigid-
# rotation fit, since the field it was cut from was continuous, not truly bimodal -- would
# often clear the thresholds above again on the very next step, and the next, recursively
# slicing the original plate into many thin near-parallel slivers within a handful of
# steps (this happened during development: what looked like elevation "banding" turned out
# to be dozens of sliver plates, each rotating almost identically to its neighbors).
# Raised 15 -> 20 (2026) alongside the more permissive split gates below -- it also spaces
# out the otherwise-synchronized first rift of every freshly-generated plate (they all clear
# their cooldown on the same step).
# Counted in years since #358: 20 steps at the UI's default 100 kyr step. As a step count the
# cooldown ran from 200 kyr to 200 Myr depending on the chosen step length.
SPLIT_MIN_AGE_YEARS = 2_000_000.0

# A plate's own sheer size independently raises its odds of rifting, on top of (not instead
# of) the mantle-flow-fit criteria above -- a bigger footprint is both more likely to
# straddle genuinely different mantle flow regimes and, mechanically, more likely to run its
# local frame into trouble the longer it's left uncut). Modeled as linearly relaxing the two split gates (residual-fit and pole-separation)
# toward zero as the plate's own angular radius (`geometry.bounding_sphere`, centroid to
# farthest node) approaches SPLIT_SIZE_CERTAIN_RIFT_RAD -- at that size essentially any
# mantle-flow variation at all, however small, is enough to both trigger and pass a split,
# i.e. rifting probability is effectively 100%. At radius 0 this changes nothing (both gates
# at their normal full strength); the plate still needs kmeans to find two genuinely
# separate clusters either way, since there's no sensible cut without one.
#
# Lowered pi -> 2.2 rad (2026): at pi the relaxation only bit for near-hemisphere plates, so
# real supercontinent-scale plates (radius ~1.3-2.0 rad) barely felt it and effectively
# never rifted. 2.2 rad still forces a genuinely huge plate to rift eventually while leaving
# ordinary large plates to the flow-fit gates -- 1.8 was tried first and shattered every
# freshly-generated plate within the first ~30 Myr (they all start near radius 1.3-1.5).
SPLIT_SIZE_CERTAIN_RIFT_RAD = 2.2

# maybe_split_plate's k-means call below clusters purely on velocity, so a node whose local
# mantle-flow sample is merely noisy relative to its true regime can land in the "wrong"
# cluster even while sitting deep inside one spatial half -- fitting a daughter's Euler pole
# straight from those labels then fits it from a body spatially intermingled with the other
# daughter's, and `centroid_a - centroid_b` (the great-circle cut plate.split() actually uses)
# ends up a poor separator too (GH #119: disjoint daughters drifting back over each other,
# poles fit far from the daughter body). _refine_split_cut alternates "refit the great circle
# from the current halves' position centroids" / "resort every node to whichever side of that
# circle it's actually on" -- a spatially-contiguous cut by construction -- until it converges;
# this many rounds is comfortably more than a genuinely bimodal field needs (2-3 in practice)
# without looping long on a field that never separates cleanly.
SPLIT_CUT_REFINE_ITERS = 5

# --- Accumulated breakup stress (Plate.internal_stress) -----------------------------------
#
# SPLIT_SIZE_CERTAIN_RIFT_RAD above already relaxes the split gates by a plate's *current*
# size, but that is a snapshot -- it says nothing about how long a plate has *stayed* large,
# or about the extra pressure a sustained territorial overlap piles onto whichever plate in
# the pair is the bigger one ("if one of the plates is particularly large, it increases the
# pressure to split that plate"). `Plate.internal_stress` is a real accumulator: it rises
# every step in proportion to a plate's own angular radius (a bigger footprint both spans more
# genuinely different mantle-flow regimes and carries more differential force between its
# quietly-interior center and its actively-forced edges) and, on top of that, in proportion to
# how much of the plate is currently overlapping a neighbour -- weighted so the *larger* plate
# of an overlapping pair accumulates the lion's share, not the smaller one it's crushing.
# Decays exponentially (real crust viscously relaxes accumulated strain) so a plate that
# shrinks back down or sheds its overlap cools off again rather than carrying stress forever.
#
# Dimensionless (a relaxation-time-scaled accumulator tuned directly against
# SPLIT_SIZE_CERTAIN_RIFT_RAD's own units, not a literal Pa stress) -- `accumulate_plate_stress`
# below is the one place that reads/writes it every step; `maybe_split_plate` is the one place
# that turns it into split-gate relaxation.
STRESS_DECAY_PER_MYR = 0.02  # viscous relaxation half-life ~35 Myr absent any renewed forcing
BASE_STRESS_RATE_PER_MYR_PER_RAD = 0.05  # background size-driven accumulation
OVERLAP_STRESS_RATE_PER_MYR = 1.5  # overlap-driven top-up at full (100%-overlapped) severity
# The accumulated-stress analogue of SPLIT_SIZE_CERTAIN_RIFT_RAD: at this much accumulated
# stress, `maybe_split_plate` relaxes the flow-fit/pole-separation gates all the way to zero
# (rifting probability effectively 100%) regardless of the plate's *current* instantaneous
# radius -- a plate that has stayed large and kept getting shoved by an overlap for a long
# stretch should eventually rift even if its size alone hasn't crossed SPLIT_SIZE_CERTAIN_RIFT_RAD.
STRESS_CERTAIN_RIFT = 3.0
# A failed rift (RIFT_SUCCESS_PROBABILITY) didn't fully break the plate up, but it did relieve
# some of the accumulated pressure that drove the attempt -- halved, not zeroed, since the
# underlying size/overlap forcing that built the stress up is usually still there next step.
FAILED_RIFT_STRESS_RELIEF = 0.5

# Rift failure. Continental rifts routinely *arrest* before breakup -- the extension localizes
# elsewhere, or the driving stress relaxes -- leaving a thinned but intact continental sag
# basin (an aulacogen: the North Sea, the Benue Trough, the failed arm of a triple junction),
# not a new ocean. In the model a *successful* rift is expensive for land area: it puts the
# whole would-be-cut zone through sustained `apply_divergent_deformation` thinning on *both*
# daughters, ending in decompression melting -> oceanic crust and permanently drowned passive
# margins. So a plate that clears every split gate (flow-fit, pole separation, size, and a
# viable great-circle cut) still only actually breaks up with this probability; otherwise the
# rift fails -- `PlateWithSparseQuadPatch.apply_failed_rift` books a one-off aulacogen thinning along
# the cut and the plate's split cooldown is reset (`reset_age`), and it stays one plate.
# Tuned against plate-count churn: 0.55 keeps the healthy ~18-26 oscillation from the 2026
# split-gate loosening (GitHub issue #119, "Plate count only decreases") while roughly halving the
# rifted-margin drowning.
RIFT_SUCCESS_PROBABILITY = 0.55
_RIFT_OUTCOME_SEED_TAG = 71  # np.random.default_rng tuple slot, distinct from other per-plate draws

# Aulacogen thinning a *failed* rift leaves behind: crust thinned by up to this fraction
# within FAILED_RIFT_BAND_MULT node spacings of the would-be cut great circle, tapering to
# zero at the band edge. A sag basin (a few hundred m of subsidence on a 35 km column), not a
# breakup -- far less crust lost than the sustained divergent thinning a successful rift
# inflicts. See PlateWithSparseQuadPatch.apply_failed_rift.
FAILED_RIFT_THINNING_FRACTION = 0.10
FAILED_RIFT_BAND_MULT = 2.5

# Defragmentation (see defragment_plates / Plate.defragment). Ordinary deform() only adds
# and removes cells at the boundary, so subduction/transform can sever a plate's cells into
# two disconnected landmasses (still carried as one Plate) or leave a few stranded cells
# behind; maybe_split_plate only cuts on mantle-flow disagreement, not geometry, so neither
# case is caught. This pass finds them.
#
# Connectivity radius (see elevation_lines.DEFRAG_CONNECT_RADIUS_MULT, shared with
# quad_tectonics.py's boundary growth so new cells it adds are guaranteed to survive this
# same connected-components check) -- re-exported under this module's own
# name since callers/tests already refer to it as merge_split.DEFRAG_CONNECT_RADIUS_MULT.
# A component smaller than this becomes stranded crust rather than its own plate: accreted
# as a terrane onto the plate it touches when it carries continental material, dropped
# otherwise (see defragment_plates). A node count, not a distance -- scales with
# node_density directly (an area), same reasoning as SPLIT_MIN_NODES.
DEFRAG_FRAGMENT_MIN_NODES = 50
# Cadence: this is a whole-world O(nodes) k-d-tree pass, cheap but not free, and plate
# topology doesn't fragment fast. cf. the removed reassign.py's REASSIGN_INTERVAL_STEPS = 5.
DEFRAG_INTERVAL_STEPS = 4

def remove_defunct_plates(world: MergeSplitHost) -> list[str]:
    """A plate whose every elevation node was deleted (fully subducted), or that's been
    whittled down to negligible territory (`Plate.has_negligible_territory`) -- simply
    vanishes. No special-cased merge algorithm needed
    either way; see apply_topology_changes for the distinct log messages for each case. A
    sliver still carrying continental material is accreted as a terrane onto the plate it
    touches instead (see `_accrete_stranded_terrane`, issue #305); returns an event string
    for each one.

    Called every step via apply_topology_changes, so an empty or negligible plate never
    lingers more than one step (still counted by /world/summary's num_plates, still iterated
    by every other per-step pass). `has_negligible_territory` is `Plate`'s own
    representation-generic method (see plates.py)."""
    defunct = [p for p in world.plates if p.node_count() == 0 or p.has_negligible_territory()]
    world.plates = [p for p in world.plates if p.node_count() > 0 and not p.has_negligible_territory()]
    spacing_rad = line_spacing_rad(world.node_density)
    connect_radius_rad = DEFRAG_CONNECT_RADIUS_MULT * spacing_rad
    events: list[str] = []
    for plate in defunct:
        world.record_removed_points(plate.all_points_and_elevation()[0], plate.plate_id)
        receiver = _accrete_stranded_terrane(world, plate, connect_radius_rad, _ContactIndex(world.plates))
        if receiver is not None:
            events.append(f"Plate {plate.plate_id}'s last crust accreted onto plate {receiver.plate_id}.")
            continue
        continental_ledger.record(world, "topology_removed_m3", _material_m3(plate, spacing_rad))
        if world.debug_diagnostics and plate.node_count() > 0:
            # GitHub issue #216 item 4: budget this cleanup deletion separately from actual
            # subduction -- a plate can reach here with real (if negligible) remaining
            # territory that never went through a retreat/carve phase at all.
            before = phase_budget.snapshot(plate, line_spacing_rad(world.node_density))
            empty = np.array([])
            after = phase_budget.Snapshot(
                empty,
                empty,
                np.array([], dtype=before.codes.dtype),
                empty,
                empty,
                np.empty((0, before.node_ids.shape[1]), dtype=before.node_ids.dtype),
                np.array([], dtype=bool),
            )
            phase_budget.record_snapshots(world, plate, "plate_cleanup_removal", before, after)
    return events


def _material_m3(plate: Plate, spacing_rad: float) -> float:
    """Continental-derived material (continental_ledger.py) a plate holds."""
    if plate.node_count() == 0:
        return 0.0
    return float(np.dot(plate.collect("continental_material_m"), plate.accounting_areas_m2(spacing_rad)))


class _ContactIndex:
    """Per-plate node k-d trees over `plates`, built on first use, for finding which plate a
    stranded fragment touches. `invalidate` after a plate's node set changes."""

    def __init__(self, plates: list[Plate]):
        self.plates = plates
        self._points: dict[int, np.ndarray] = {}
        self._spheres: dict[int, tuple[np.ndarray, float]] = {}
        self._trees: dict[int, SpatialIndex] = {}

    def invalidate(self, plate: Plate) -> None:
        for cache in (self._points, self._spheres, self._trees):
            cache.pop(id(plate), None)

    def contact_counts(self, points: np.ndarray, radius_rad: float) -> list[tuple[Plate, int, float]]:
        """(plate, nodes of `points` within `radius_rad` of it, nearest distance) for every
        plate whose bounding sphere comes within `radius_rad` of the points' own."""
        centre, spread = geometry.bounding_sphere(points)
        found = []
        for plate in self.plates:
            key = id(plate)
            if key not in self._points:
                self._points[key] = plate.all_points_and_elevation()[0]
                if len(self._points[key]):
                    self._spheres[key] = geometry.bounding_sphere(self._points[key])
            if key not in self._spheres:
                continue
            other_centre, other_spread = self._spheres[key]
            if float(geometry.angular_distance(centre, other_centre)) - spread - other_spread > radius_rad:
                continue
            if key not in self._trees:
                self._trees[key] = SpatialIndex(self._points[key])
            # Chord distance; angles this small make it the arc to well within tolerance.
            dist, _ = self._trees[key].query(points)
            found.append((plate, int(np.count_nonzero(dist <= radius_rad)), float(dist.min())))
        return found


def _accrete_stranded_terrane(
    world: MergeSplitHost, fragment: Plate, connect_radius_rad: float, contacts: _ContactIndex
) -> Plate | None:
    """Accrete a stranded piece of crust that carries continental material (a
    defragmentation fragment, or a plate with negligible territory left) as a terrane onto
    the live plate it touches -- the one with most of its nodes within `connect_radius_rad`,
    ties to the nearest -- rather than deleting a microcontinent as geometric cleanup (issue
    #305). The fusion is the collision merge's own (`_fuse_plates`), so the terrane keeps its
    fields; the receiver keeps its own age, since a terrane this small doesn't make it a new
    plate.

    The test is the continental-material tracer, not crust type: over 300 Myr on seeds 2-4
    and 6, all the material that a continental-crust test still dropped (0.3-1% of the
    starting inventory) sat on fragments with no continental crust cells -- continental
    sediment on oceanic slivers, every one of them touching a plate
    (`bin/debug/attribute_topology_removed.py`). An oceanic fragment with no material on it
    is still dropped.

    Returns the receiver, or None -- for a fragment with no continental material or one no
    plate touches -- leaving the caller to drop it and book its material as
    `topology_removed_m3`. A fragment
    no plate touches isn't handed to the nearest one anyway: it would sit there as another
    disconnected lobe, cut off again by the next defragmentation."""
    if _material_m3(fragment, line_spacing_rad(world.node_density)) <= 0.0:
        return None
    points = fragment.all_points_and_elevation()[0]
    touching = [
        (count, -nearest, plate)
        for plate, count, nearest in contacts.contact_counts(points, connect_radius_rad)
        if count > 0 and plate is not fragment
    ]
    if not touching:
        return None
    receiver = max(touching, key=lambda entry: entry[:2])[2]
    age = receiver.age_years
    _fuse_plates(world, receiver, fragment, "terrane_accretion")
    receiver.set_age_years(age)
    contacts.invalidate(receiver)
    return receiver


def _front_target_points(
    a: Plate,
    b: Plate,
    close_points: np.ndarray,
    fallback_neighbors: np.ndarray,
    active_fronts: list,
    reach_rad: float,
) -> np.ndarray:
    """Use tangent-projected active `ContactFront` normals as closing targets where available,
    falling back to raw nearest-neighbour points elsewhere (#1261)."""
    if not active_fronts or len(close_points) == 0:
        return fallback_neighbors
    best_dist = np.full(len(close_points), np.inf)
    best_normal = np.zeros_like(close_points)
    for front in active_fronts:
        a_is_first = front.plate_ids[0] == a.plate_id
        local_pts = front.side_a_points if a_is_first else front.side_b_points
        plate_ref = a
        if len(local_pts) == 0:
            local_pts = front.side_b_points if a_is_first else front.side_a_points
            plate_ref = b
        if len(local_pts) == 0:
            continue
        pts_w = geometry.to_world(plate_ref.frame, local_pts)
        dists, _ = cKDTree(pts_w).query(close_points, distance_upper_bound=reach_rad)
        closer = dists < best_dist
        if np.any(closer):
            best_dist[closer] = dists[closer]
            best_normal[closer] = front.normal if a_is_first else -front.normal
    matched = np.isfinite(best_dist)
    if not np.any(matched):
        return fallback_neighbors
    pts = close_points[matched]
    raw = best_normal[matched]
    tangent = raw - np.sum(raw * pts, axis=-1, keepdims=True) * pts
    norms = np.linalg.norm(tangent, axis=-1, keepdims=True)
    ok = norms[:, 0] > 1e-12
    targets = fallback_neighbors.copy()
    matched_idx = np.flatnonzero(matched)[ok]
    targets[matched_idx] = close_points[matched_idx] + tangent[ok] / norms[ok]
    return targets


def _pair_is_colliding(
    a: Plate,
    b: Plate,
    pa: np.ndarray,
    pb: np.ndarray,
    ca: np.ndarray,
    ra: float,
    cb: np.ndarray,
    rb: float,
    merge_contact_distance_rad: float,
    reach_rad: float,
    trees: dict[int, SpatialIndex],
    active_fronts: list,
) -> bool:
    centroid_dist = float(geometry.angular_distance(ca, cb))
    if centroid_dist - ra - rb > merge_contact_distance_rad:
        return False  # no point in either cloud can possibly be within contact distance

    if b.plate_id not in trees:
        trees[b.plate_id] = SpatialIndex(pb)

    candidate_mask = geometry.angular_distance(pa, cb) <= rb + merge_contact_distance_rad
    if not np.any(candidate_mask):
        return False
    candidate_idx = np.nonzero(candidate_mask)[0]
    dist, idx = trees[b.plate_id].query(pa[candidate_idx], workers=query_workers(len(candidate_idx)))
    close = dist < merge_contact_distance_rad
    if np.sum(close) < MERGE_MIN_CONTACT_NODES:
        return False

    close_points = pa[candidate_idx[close]]
    neighbor_points = _front_target_points(a, b, close_points, pb[idx[close]], active_fronts, reach_rad)
    closing = closing_rate(close_points, a.omega, b.omega, neighbor_points)
    threshold = mantle.rate_for_radius(
        TRANSFORM_RATE_THRESHOLD, float(getattr(a, "planet_radius_m", mantle.PLANET_RADIUS_M)) / 1000.0,
    )
    return int(np.sum(closing > threshold)) >= MERGE_MIN_CONTACT_NODES


def find_continental_collision_pairs(world: MergeSplitHost) -> list[tuple[int, int]]:
    """Continental plate pairs that are both close *and* actively converging.

    Distance alone isn't enough: plates.py's tiling has no gaps, so every pair of
    neighboring plates is already touching along their shared boundary the moment they're
    generated, whether that boundary is convergent, divergent, or transform. Checking
    distance only would flag ordinary neighbors as "colliding" before they've moved at all
    -- confirmed directly: for a meaningful fraction of random seeds, this fired on the very
    first step regardless of how small `years` was, because the pre-existing generation-time
    proximity was already enough on its own. Requiring a real closing rate (the same check
    boundary.py uses to classify convergent boundaries) is what actually distinguishes a
    genuine collision from any other pair of neighbors.

    Most continental pairs are nowhere near each other (separated by oceanic plates, or just
    on opposite sides of the sphere), and building/querying a full point-cloud k-d tree for
    every one of the O(n^2) pairs dominated step time once plates carry thousands of nodes
    each (see docs/simulation-model.md's resolution note). Each plate's cheap bounding
    sphere (see geometry.bounding_sphere) rules most pairs out with one arccos instead of a
    full tree query, and each plate's tree is built once and reused across every pair it
    appears in, rather than rebuilt per pair."""
    # Scaled to this world's own node_density (see the module constants' own comment) --
    # ratio against TARGET_LINE_SPACING_RAD rather than a fresh 0.4 multiplier, so this
    # doesn't duplicate boundary.py's own MERGE_THRESHOLD_RAD derivation.
    spacing_rad = line_spacing_rad(world.node_density)
    merge_contact_distance_rad = MERGE_THRESHOLD_RAD * (spacing_rad / TARGET_LINE_SPACING_RAD)
    reach_rad = torque.BOUNDARY_FORCE_REACH_MULTIPLIER * spacing_rad

    active_by_pair: dict[tuple[int, int], list] = {}
    for front in getattr(world, "contact_fronts", ()):
        if math.isnan(front.inactive_since_years):
            active_by_pair.setdefault(front.plate_ids, []).append(front)

    # Each plate's continental nodes, whatever its majority type (RFC 0009, #447): a continent
    # on a mostly oceanic plate collides, and a continental plate's ocean floor doesn't.
    points = {}
    for p in world.plates:
        if p.node_count() > 0:
            mask = plates_mod.node_is_continental(p)
            if np.any(mask):
                points[p.plate_id] = p.all_points_and_elevation()[0][mask]
    continental = [p for p in world.plates if p.plate_id in points]
    spheres = {pid: geometry.bounding_sphere(pts) for pid, pts in points.items()}
    trees: dict[int, SpatialIndex] = {}

    pairs = []
    for i, a in enumerate(continental):
        for b in continental[i + 1 :]:
            pa, pb = points[a.plate_id], points[b.plate_id]
            if len(pa) == 0 or len(pb) == 0:
                continue
            pair = tuple(sorted((a.plate_id, b.plate_id)))
            if _pair_is_colliding(
                a,
                b,
                pa,
                pb,
                *spheres[a.plate_id],
                *spheres[b.plate_id],
                merge_contact_distance_rad,
                reach_rad,
                trees,
                active_by_pair.get(pair, []),
            ):
                pairs.append(pair)
    return pairs


def find_jammed_pairs(world: MergeSplitHost) -> dict[tuple[int, int], float]:
    """Plate pairs a craton jams this step (RFC 0008, #401), with f, the jammed share of their
    contact nodes. A pair is jammed when at least MERGE_MIN_CONTACT_NODES of its contact nodes
    are (`collision_polarity._pair_contacts`), both plates reach the contact, and its edge
    isn't diverging: mean closing >= -TRANSFORM_RATE_THRESHOLD. A band through zero, as in
    `torque.jam_mask`: the jam brakes a contact below +1 cm/yr, so it can't need the closing
    `find_continental_collision_pairs` does. Read from this step's prepass frame; empty when
    it hasn't run (a loaded save before its first step)."""
    frame = world.collision_polarity_frame
    if frame is None:
        return {}
    jammed = {}
    threshold = mantle.rate_for_radius(
        TRANSFORM_RATE_THRESHOLD, float(getattr(world, "planet_radius_km", mantle.PLANET_RADIUS_KM)),
    )
    for pair, contact in frame.contacts.items():
        if contact.sides < 2 or contact.jammed < MERGE_MIN_CONTACT_NODES:
            continue
        closing = contact.edge_closing_rad_per_yr / contact.edge if contact.edge else 0.0
        if closing >= -threshold:
            jammed[pair] = contact.jammed / contact.nodes
    return jammed


def _collision_threshold_years(seed: int, pair: tuple[int, int]) -> float:
    """How long `pair` needs to stay continuously close-and-converging before it's eligible to
    roll for a merge (see _merge_probability for the roll itself) -- deterministic per (world
    seed, pair) so it doesn't need to be stored, just recomputed whenever it's needed. Can be
    0 (COLLISION_MERGE_MIN_YEARS), so a pair may be eligible from its very first colliding
    step."""
    rng = np.random.default_rng((seed, pair[0], pair[1]))
    return float(rng.uniform(COLLISION_MERGE_MIN_YEARS, COLLISION_MERGE_MAX_YEARS))


def _merge_probability(world: MergeSplitHost, pair: tuple[int, int]) -> float:
    """How likely `pair` is to actually merge this step, given it's already eligible (see
    COLLISION_MERGE_MIN_YEARS) -- close to 1.0 for two small plates, relaxing linearly toward
    MERGE_PROBABILITY_FLOOR as their combined share of the world's total nodes approaches
    MERGE_SIZE_UNLIKELY_FRACTION, then uniformly scaled by MERGE_PROBABILITY_SCALE (see that
    constant's own comment for why this scale exists). Eligibility alone isn't enough for a
    pair that would produce a large chunk of the whole world; this is an independent,
    size-only gate on top of it."""
    total_nodes = sum(p.node_count() for p in world.plates)
    if total_nodes == 0:
        return MERGE_PROBABILITY_SCALE
    a = next(p for p in world.plates if p.plate_id == pair[0])
    b = next(p for p in world.plates if p.plate_id == pair[1])
    combined_frac = (a.node_count() + b.node_count()) / total_nodes
    size_frac = min(1.0, combined_frac / MERGE_SIZE_UNLIKELY_FRACTION)
    base = 1.0 - size_frac * (1.0 - MERGE_PROBABILITY_FLOOR)
    # |omega_a - omega_b| is the two plates' relative rotation rate; near MAX_PLATE_RATE it is
    # a genuinely fast, decisive convergence that should merge more readily than a slow graze
    # regardless of size (see SPEED_MERGE_BOOST).
    max_rate = mantle.rate_for_radius(
        mantle.MAX_PLATE_RATE, float(getattr(world, "planet_radius_km", mantle.PLANET_RADIUS_KM)),
    )
    speed_frac = min(1.0, float(np.linalg.norm(a.omega - b.omega)) / max_rate)
    return (base + (1.0 - base) * SPEED_MERGE_BOOST * speed_frac) * MERGE_PROBABILITY_SCALE


def update_collision_progress(world: MergeSplitHost, years: float) -> list[tuple[int, int]]:
    """Advance sustained-collision tracking by `years` for every pair currently close and
    converging (world.collision_progress: pair -> accumulated convergent years). Returns
    pairs that have now accumulated enough to merge *and* cleared this step's size-based
    probability roll (see _merge_probability) -- a pair that clears the duration threshold but
    fails the roll keeps its accumulated progress untouched (it's still >= threshold, so it's
    re-rolled fresh, with a freshly recomputed size, on every subsequent step it stays close-
    and-converging) rather than losing credit toward a future attempt. A pair that stops being
    close-and-converging before reaching its threshold has its progress dropped entirely --
    the collision didn't sustain, so it doesn't get partial credit toward a future one --
    unless a craton jams it (`find_jammed_pairs`): a tracked jammed pair keeps accumulating,
    and rolling, as if still converging (RFC 0008 solution 5, #401). The jam brakes a contact
    below the closing threshold, and dropping its time then reset the clock that would fuse
    it: 26-48% of drops were of jammed pairs, 270-955 Myr per seed to 1 Gyr (#395). A jam
    doesn't start tracking a pair; only separating or diverging drops it.

    A collision *starting* isn't logged to the UI's event console (see
    apply_topology_changes) -- plates.py's tiling has every neighbor pair already touching
    at generation, so a real fraction of pairs pass this check at some point without ever
    actually merging; only the outcomes that actually change the world (a completed merge,
    a plate disappearing) are worth surfacing there."""
    current_pairs = find_continental_collision_pairs(world)
    current_set = set(current_pairs)
    # The jam map is the prepass's, and topology has removed defunct plates since: keep only
    # pairs of continental plates still live, the ones find_continental_collision_pairs sees.
    jammed = find_jammed_pairs(world)
    live = {p.plate_id for p in world.plates if p.node_count() > 0 and np.any(plates_mod.node_is_continental(p))}
    current_pairs += [
        pair
        for pair in world.collision_progress
        if pair in jammed and pair not in current_set and pair[0] in live and pair[1] in live
    ]
    current_set.update(current_pairs)

    ready = []
    for pair in current_pairs:
        accumulated = world.collision_progress.get(pair, 0.0) + years
        world.collision_progress[pair] = accumulated
        if accumulated >= _collision_threshold_years(world.seed, pair):
            # Keyed by elapsed_years (rounded, since np.random.default_rng's seed tuple only
            # accepts ints) alongside the pair, so a pair that fails this roll gets an
            # independent fresh one next step rather than being stuck forever.
            rng = np.random.default_rng((world.seed, pair[0], pair[1], round(world.elapsed_years)))
            if rng.random() < _merge_probability(world, pair):
                ready.append(pair)

    for pair in list(world.collision_progress):
        if pair not in current_set:
            del world.collision_progress[pair]

    return ready


def _deep_continental_overlap_fractions(world: MergeSplitHost, overlap: dict[int, dict]) -> dict[tuple[int, int], float]:
    """For every pair of plates whose continental crust currently interpenetrates, the fraction
    of the *more-covered* plate's own continental nodes sitting on the other's continental
    crust -- keyed by sorted (id, id). `overlap` is a `plates.compute_node_overlap` result (the
    same node-cloud read behind the Plate Inspector / `overlapAge` view). Continental crust
    node by node, not plates by majority type (RFC 0009, #447); for wholly continental plates
    it is the share of the plate the UI shows."""
    continental_nodes = {
        p.plate_id: int(np.count_nonzero(plates_mod.node_is_continental(p))) for p in world.plates if p.node_count() > 0
    }

    fractions: dict[tuple[int, int], float] = {}
    for pid_a, info_a in overlap.items():
        for pid_b, count_a_on_b in info_a.get("continental_by_partner", {}).items():
            pair = (pid_a, pid_b) if pid_a < pid_b else (pid_b, pid_a)
            frac = count_a_on_b / max(1, continental_nodes.get(pid_a, 0))
            fractions[pair] = max(fractions.get(pair, 0.0), frac)
    return fractions


def update_overlap_progress(world: MergeSplitHost, years: float, overlap: dict[int, dict]) -> None:
    """Advance `world.overlap_progress` (pair -> accumulated years of sustained deep overlap):
    `+= years` for every continental pair currently overlapping by at least
    `FORCED_MERGE_OVERLAP_FRACTION`, and drop any pair that has fallen back below it (the
    overlap didn't sustain). Mirror of `update_collision_progress`, on the territory-overlap
    signal instead of the closing-rate one -- a deep overlap that persists for tens of Myr
    *is* a finished continental collision, including the case the closing-rate tracker
    structurally misses: two plates so completely superimposed they no longer register any
    closing rate at all, so `find_continental_collision_pairs` never sees them.

    Called once per step from `world.step_world` (via `update_overlap_tracking`, which already
    computes the same overlap read for the `overlapAge` diagnostic). `apply_topology_changes`
    consumes the result on the *next* step through `pop_ready_forced_merge` -- a one-step lag
    that is immaterial for a tens-of-Myr-sustained decision."""
    fractions = _deep_continental_overlap_fractions(world, overlap)
    for pair, frac in fractions.items():
        if frac >= FORCED_MERGE_OVERLAP_FRACTION:
            world.overlap_progress[pair] = world.overlap_progress.get(pair, 0.0) + years
    for pair in list(world.overlap_progress):
        if fractions.get(pair, 0.0) < FORCED_MERGE_OVERLAP_FRACTION:
            del world.overlap_progress[pair]


def accumulate_plate_stress(world: MergeSplitHost, years: float, overlap: dict[int, dict]) -> None:
    """Advance every plate's `internal_stress` (see the constants' own comment above) by
    `years`: exponential decay, plus a background rate proportional to the plate's own
    current angular radius, plus (for whichever plates are currently overlapping anyone --
    not continental-only, since an oceanic plate can pile up on a continent too) an
    overlap-driven top-up weighted by `relative_largeness` -- `own_nodes / (own_nodes +
    overlapping_neighbours'_nodes)`, so a plate that is the *bigger* one in its own overlap(s)
    accumulates most of the extra pressure, not the smaller plate it's overriding.

    Reuses the `overlap` read `update_overlap_tracking` already computed this step for the
    `overlapAge` diagnostic -- no separate whole-sphere pass. `maybe_split_plate` is the one
    place this accumulator is actually read."""
    years_myr = years / 1e6
    decay = float(np.exp(-STRESS_DECAY_PER_MYR * years_myr))
    plates_by_id = {p.plate_id: p for p in world.plates}
    for plate in world.plates:
        n = plate.node_count()
        if n == 0:
            plate.set_internal_stress(plate.internal_stress * decay)
            continue
        points, _ = plate.all_points_and_elevation()
        _, radius = geometry.bounding_sphere(points)

        info = overlap.get(plate.plate_id)
        if info is not None:
            overlap_frac = float(np.count_nonzero(info["overlap_mask"])) / n
            neighbour_nodes = sum(plates_by_id[pid].node_count() for pid in info["by_partner"] if pid in plates_by_id)
            relative_largeness = n / max(1, n + neighbour_nodes)
        else:
            overlap_frac = 0.0
            relative_largeness = 0.0

        rate = BASE_STRESS_RATE_PER_MYR_PER_RAD * radius + OVERLAP_STRESS_RATE_PER_MYR * overlap_frac * relative_largeness
        plate.set_internal_stress(plate.internal_stress * decay + rate * years_myr)


def pop_ready_forced_merge(world: MergeSplitHost) -> tuple[int, int] | None:
    """The continental pair that has sustained a deep overlap longest past
    `FORCED_MERGE_SUSTAINED_YEARS`, as `(id_keep, id_absorb)` with `id_keep` the larger plate
    (more territory, more stable frame -- `merge_plates`' own keep/absorb sense) -- removed
    from `world.overlap_progress` and returned, or `None`. At most one per step, same as every
    other topology change. A pair whose plate has since vanished (subducted, defragmented) is
    silently dropped."""
    live = {p.plate_id: p for p in world.plates if p.node_count() > 0 and np.any(plates_mod.node_is_continental(p))}
    ready = [
        pair
        for pair, acc in world.overlap_progress.items()
        if acc >= FORCED_MERGE_SUSTAINED_YEARS and pair[0] in live and pair[1] in live
    ]
    for pair in list(world.overlap_progress):
        if pair[0] not in live or pair[1] not in live:
            del world.overlap_progress[pair]
    if not ready:
        return None
    pair = max(ready, key=lambda p: world.overlap_progress[p])
    del world.overlap_progress[pair]
    a, b = pair
    return (a, b) if live[a].node_count() >= live[b].node_count() else (b, a)


def merge_plates(world: MergeSplitHost, id_keep: int, id_absorb: int) -> None:
    """Fuse `id_absorb` into `id_keep`: keep `id_keep`'s frame, absorb `id_absorb`'s territory
    (see Plate.merge_with for how each representation actually folds the two node sets
    together), and drop `id_absorb`.

    Exclusivity against every *other* live plate is enforced the same way initial generation
    guarantees it (see plates.generate_plates' nearest-seed Voronoi query) -- see
    Plate.merge_with's own docstring for the cross-plate overlap bug this guards against."""
    keep = next(p for p in world.plates if p.plate_id == id_keep)
    absorb = next(p for p in world.plates if p.plate_id == id_absorb)

    # The absorbed plate's own separate identity ends here, whether or not the fused resample
    # happens to re-adopt a given point at the same lattice position -- see
    # World.removed_points_log's own comment.
    world.record_removed_points(absorb.all_points_and_elevation()[0], absorb.plate_id)
    _fuse_plates(world, keep, absorb, "plate_merge")
    world.plates = [p for p in world.plates if p.plate_id != id_absorb]


def _fuse_plates(world: MergeSplitHost, keep: Plate, absorb: Plate, phase: str) -> None:
    """Fold `absorb`'s territory and fields into `keep` (Plate.merge_with), excluding every
    other plate in `world.plates`. `absorb` needn't be live; removing it is the caller's job.
    `phase` labels the debug phase budget."""
    spacing_rad = line_spacing_rad(world.node_density)

    others = [p for p in world.plates if p is not keep and p is not absorb]
    other_points_list = [p.all_points_and_elevation()[0] for p in others]
    other_points = np.concatenate(other_points_list, axis=0) if other_points_list else np.zeros((0, 3))

    if world.debug_diagnostics:
        # GitHub issue #216 item 4: the merge folding the two plates' cells
        # together (Plate.merge_with) against both plates' own pre-merge totals, keyed to
        # `keep`'s own crust_type. A quad merge remaps onto a rotated lattice whose cells
        # differ in size from the absorbed plate's -- the snapshots' own cell areas keep that
        # out of the volumes.
        pair = [phase_budget.snapshot(keep, spacing_rad), phase_budget.snapshot(absorb, spacing_rad)]
        before = phase_budget.Snapshot(*(np.concatenate(parts) for parts in zip(*pair)))
    keep.merge_with(absorb, other_points, others, world)
    collision_polarity.note_lineage(world, absorb.plate_id, keep.plate_id)
    # Continental material stacked past the suture cap that the merge couldn't place leaves
    # with the crust that carried it, booked as collision subduction (issue #276).
    material = keep.collect("continental_material_m")
    excess = np.maximum(material - keep.collect("crustal_thickness_m"), 0.0)
    if np.any(excess > 0.0):
        keep.set_fields_on_plate(continental_material_m=material - excess)
        continental_ledger.record(world, "collision_subducted_m3", float(excess @ keep.accounting_areas_m2(spacing_rad)))
    if world.debug_diagnostics:
        phase_budget.record_snapshots(world, keep, phase, before, phase_budget.snapshot(keep, spacing_rad))


def _fit_residual_rms(points: np.ndarray, velocities: np.ndarray, omega: np.ndarray) -> float:
    predicted = np.cross(omega, points)
    return float(np.sqrt(np.mean(np.sum((predicted - velocities) ** 2, axis=-1))))


def _refine_split_cut(points: np.ndarray, mask_a: np.ndarray) -> tuple[np.ndarray, np.ndarray] | None:
    """Turn a raw velocity-space cluster mask into the spatially-contiguous great-circle cut
    plate.split() will actually use -- see SPLIT_CUT_REFINE_ITERS' own comment for why the raw
    mask can't be trusted as-is. Returns (mask_a, cut_normal) for the converged cut, or None if
    a side ever empties out completely (the two velocity clusters were spatially inseparable,
    with nothing left to refine toward).

    Each round refits the great circle from the *current* halves' position centroids (via
    geometry.normalize, which -- as ever -- treats a degenerate, ~coincident centroid pair as
    "no clear separating direction" rather than raising), then resorts every node to whichever
    side of that circle it's actually on: by construction a spatially-contiguous partition,
    unlike the raw label mask that seeded it. A round that reproduces the same split it started
    from has converged."""
    cut_normal = np.zeros(3)
    for _ in range(SPLIT_CUT_REFINE_ITERS):
        if mask_a.sum() == 0 or (~mask_a).sum() == 0:
            return None
        centroid_a = geometry.normalize(points[mask_a].mean(axis=0))
        centroid_b = geometry.normalize(points[~mask_a].mean(axis=0))
        # The great circle equidistant from two points has normal (a - b): P.a == P.b iff
        # P.(a-b) == 0.
        new_cut_normal = geometry.normalize(centroid_a - centroid_b)
        new_mask_a = np.sum(points * new_cut_normal, axis=-1) > 0
        converged = np.array_equal(new_mask_a, mask_a)
        cut_normal, mask_a = new_cut_normal, new_mask_a
        if converged:
            break
    return mask_a, cut_normal


def maybe_split_plate(world: MergeSplitHost, plate: Plate, step_years: float = 0.0) -> tuple[Plate, Plate] | None:
    """If a single rigid rotation poorly explains the mantle flow across this plate's
    footprint, cluster the flow into two regimes and, if they're genuinely different, cut
    the plate along the great circle separating them (see Plate.split for the actual
    representation-specific partition)."""
    # An area-based count -- scales with node_density directly (see SPLIT_MIN_NODES' own
    # comment), not with spacing_rad the way the distance thresholds elsewhere do.
    min_nodes = max(1, round(SPLIT_MIN_NODES * world.node_density))
    if plate.node_count() < min_nodes:
        return None
    if plate.age_years < SPLIT_MIN_AGE_YEARS:
        return None
    if world.split_method == "rift_lines":
        # RFC 0018: the plate splits along its rift line once that line has broken, under the same size and
        # cooldown gates. `apply_topology_changes` has already strained every plate this step.
        return rift_damage.breakthrough(world, plate)

    points, _ = plate.all_points_and_elevation()
    velocities = mantle.world_flow_at(world, points)

    # See SPLIT_SIZE_CERTAIN_RIFT_RAD's own comment: the bigger this plate already is, the
    # less additional mantle-flow evidence it should take to justify cutting it. Accumulated
    # breakup stress (see the constants' own comment) is an independent, time-integrated
    # signal on top of that instantaneous-size one -- a plate that has *stayed* large, or been
    # shoved by a sustained overlap as the larger party, relaxes the same two gates even if its
    # current radius alone hasn't crossed SPLIT_SIZE_CERTAIN_RIFT_RAD. Whichever signal is
    # further along wins; either can independently push relaxation to 1.0 (certain rift).
    _, radius_rad = geometry.bounding_sphere(points)
    size_frac = min(1.0, radius_rad / SPLIT_SIZE_CERTAIN_RIFT_RAD)
    stress_frac = min(1.0, plate.internal_stress / STRESS_CERTAIN_RIFT)
    relax = max(size_frac, stress_frac)
    radius_km = float(getattr(plate, "planet_radius_m", mantle.PLANET_RADIUS_M)) / 1000.0
    residual_threshold = mantle.rate_for_radius(SPLIT_RMS_RESIDUAL_THRESHOLD, radius_km) * (1.0 - relax)
    pole_separation_threshold = mantle.rate_for_radius(SPLIT_MIN_POLE_SEPARATION, radius_km) * (1.0 - relax)

    if _fit_residual_rms(points, velocities, plate.omega) < residual_threshold:
        return None

    _, labels = kmeans2(velocities, k=2, minit="++", seed=plate.plate_id)
    if len(np.unique(labels)) < 2:
        return None

    refined = _refine_split_cut(points, labels == 0)
    if refined is None:
        return None
    mask_a, cut_normal = refined
    mask_b = ~mask_a

    pole_a = mantle.fit_euler_pole(points[mask_a], velocities[mask_a])
    pole_b = mantle.fit_euler_pole(points[mask_b], velocities[mask_b])
    if np.linalg.norm(pole_a - pole_b) < pole_separation_threshold:
        return None

    # Peek at next_plate_id without consuming it yet -- plate.split returns None (no id
    # actually used) if either resulting half would be too small, and a rejected split
    # shouldn't burn an id.
    split_result = plate.split(world.next_plate_id, cut_normal, min_nodes)
    if split_result is None:
        return None

    # A rift that clears every gate still only *breaks up* with RIFT_SUCCESS_PROBABILITY --
    # otherwise it arrests as an aulacogen (see the constant). Deterministic per
    # (seed, elapsed_years, plate). The split_result is discarded (next_plate_id never
    # incremented), the failed-rift thinning is booked, and the plate's cooldown resets.
    outcome_rng = np.random.default_rng((world.seed, round(world.elapsed_years), plate.plate_id, _RIFT_OUTCOME_SEED_TAG))
    failed = outcome_rng.random() >= RIFT_SUCCESS_PROBABILITY
    # RFC 0003 phase 1: how often a cut crosses craton, in the band a failed rift thins.
    band_sin = float(np.sin(FAILED_RIFT_BAND_MULT * line_spacing_rad(world.node_density)))
    cratons.record_rift_cut(world, plate, points, cut_normal, band_sin, "failed_rift" if failed else "split")
    if failed:
        if world.debug_diagnostics:
            before = phase_budget.snapshot(plate, line_spacing_rad(world.node_density))
        hc_before = plate.collect("crustal_thickness_m")
        plate.apply_failed_rift(cut_normal, line_spacing_rad(world.node_density), world, step_years=step_years)
        cratons.thin_with_column(world, plate, hc_before, "rifted_failed_m3")
        mobile_cover.thin_with_column(world, plate, hc_before, "rift_thinned_m3")
        continental_ledger.thin_with_column(world, plate, hc_before, "rift_thinned_m3")
        if world.debug_diagnostics:
            after = phase_budget.snapshot(plate, line_spacing_rad(world.node_density))
            phase_budget.record_snapshots(world, plate, "failed_rift_thinning", before, after)
        plate.reset_age()
        # The attempt released some, but not all, of the accumulated pressure that drove it --
        # see FAILED_RIFT_STRESS_RELIEF's own comment.
        plate.set_internal_stress(plate.internal_stress * FAILED_RIFT_STRESS_RELIEF)
        world.log_event(f"Plate {plate.plate_id} began rifting but the rift failed, leaving an aulacogen basin.")
        return None
    world.next_plate_id += 1

    plate_a, plate_b = split_result
    # The crust along the cut was stretched to breaking: both margins are belt (RFC 0009),
    # over the band a failed rift would have thinned.
    for daughter in (plate_a, plate_b):
        cratons.mark_belt(world, daughter, np.abs(daughter.all_points_and_elevation()[0] @ cut_normal) < band_sin)
    plate_a.set_omega(mantle.clamp_rate(pole_a, planet_radius_km=radius_km))
    plate_b.set_omega(mantle.clamp_rate(pole_b, planet_radius_km=radius_km))
    # A completed rift fully releases the accumulated breakup pressure that drove it -- both
    # daughters start fresh, the same "topology event resets accumulated state" precedent
    # reset_age already sets for age_years.
    plate_a.set_internal_stress(0.0)
    plate_b.set_internal_stress(0.0)
    return plate_a, plate_b


def defragment_plates(world: MergeSplitHost) -> list[str]:
    """Split any plate whose nodes form more than one disconnected landmass into that many
    plates, and cut off stranded sub-fragments -- the geometric cleanup ordinary deform()/
    maybe_split_plate structurally can't do (see Plate.defragment). A stranded fragment
    carrying continental material is a microcontinent, not debris: it accretes as a terrane
    onto the plate it touches (`_accrete_stranded_terrane`, issue #305). The rest are dropped,
    their mobile cover and continental material booked. Mutates world.plates and
    world.next_plate_id in place; returns event strings for whatever actually changed."""
    spacing_rad = line_spacing_rad(world.node_density)
    connect_radius_rad = DEFRAG_CONNECT_RADIUS_MULT * spacing_rad
    min_fragment_nodes = max(1, round(DEFRAG_FRAGMENT_MIN_NODES * world.node_density))

    events: list[str] = []
    new_plates: list[Plate] = []
    stranded: list[Plate] = []

    def cover_m3(plate: Plate) -> float:
        return float(np.dot(plate.collect("mobile_cover_m"), plate.accounting_areas_m2(spacing_rad)))

    for plate in world.plates:
        result = plate.defragment(
            world.next_plate_id, connect_radius_rad, min_fragment_nodes, world.record_removed_points
        )
        if result is None:
            new_plates.append(plate)
            continue

        replacements, ids_consumed, fragments = result
        world.next_plate_id += ids_consumed
        for piece in (*replacements, *fragments):
            collision_polarity.note_lineage(world, plate.plate_id, piece.plate_id)
        new_plates.extend(replacements)
        stranded.extend(fragments)
        if len(replacements) > 1:
            spawned = ", ".join(str(p.plate_id) for p in replacements[1:])
            events.append(
                f"Plate {plate.plate_id} fragmented into disconnected landmasses; spawned plate(s) {spawned}."
            )

    world.plates = new_plates

    # Placed only once every plate is defragmented, so a terrane never lands on a lobe that's
    # about to be cut off itself.
    contacts = _ContactIndex(world.plates)
    shed: dict[int, int] = {}
    for fragment in stranded:
        receiver = _accrete_stranded_terrane(world, fragment, connect_radius_rad, contacts)
        if receiver is not None:
            events.append(
                f"Plate {fragment.plate_id}'s stranded fragment ({fragment.node_count()} nodes) "
                f"accreted onto plate {receiver.plate_id}."
            )
            continue
        shed[fragment.plate_id] = shed.get(fragment.plate_id, 0) + fragment.node_count()
        # The stranded crust dropped takes its mobile cover with it...
        mobile_cover.record(world, "stranded_m3", cover_m3(fragment))
        # ...and its continental material, which the ledger books rather than losing.
        continental_ledger.record(world, "topology_removed_m3", _material_m3(fragment, spacing_rad))
    events.extend(f"Plate {plate_id} shed {count} stranded nodes." for plate_id, count in shed.items())

    # A fragmented/removed plate can leave stale cross-step tracker keys behind -- same
    # cleanup update_collision_progress / pop_ready_forced_merge do for their own dicts.
    live_ids = {p.plate_id for p in world.plates}
    for tracker in (world.collision_progress, world.overlap_progress):
        for pair in list(tracker):
            if pair[0] not in live_ids or pair[1] not in live_ids:
                del tracker[pair]

    return events


def update_overlap_tracking(world: MergeSplitHost, years: float) -> None:
    """Per-step overlap bookkeeping, run once from `world.step_world` right after
    `apply_topology_changes` so it sees this step's final geometry:

    - Diagnostic (nothing in the physics reads it back): stamp
      the `overlap_onset_years` field with `world.elapsed_years` on every node that has
      *just* started sitting on top of another plate's territory, and clear it (to 0.0) on
      every node no longer overlapping anything.
    - `update_overlap_progress`: advance `World.overlap_progress`, the sustained-deep-overlap
      timer the forced continental merge (`pop_ready_forced_merge`) consumes.
    - `accumulate_plate_stress`: advance every plate's `Plate.internal_stress`, the breakup-
      pressure accumulator `maybe_split_plate` reads.

    All three go through the one `plates.compute_node_overlap` read the Plate Inspector /
    `plate_diagnostics.py` overlap view also uses, so "15% of plate 21 is on plate 0" and
    "...since 178 My" are the same underlying node set. Mirrors
    `stranded_basins.reconcile_world_tracks` / `World.collision_progress` -- lightweight
    cross-step trackers, persisted in the save."""
    overlap = plates_mod.compute_node_overlap(world.plates)
    update_overlap_progress(world, years, overlap)
    accumulate_plate_stress(world, years, overlap)
    for plate in world.plates:
        n = plate.node_count()
        if n == 0:
            continue
        info = overlap.get(plate.plate_id)
        mask = info["overlap_mask"] if info is not None else np.zeros(n, dtype=bool)
        onset = np.asarray(plate.collect("overlap_onset_years"), dtype=float).copy()
        onset[mask & (onset == 0.0)] = world.elapsed_years
        onset[~mask] = 0.0
        plate.set_fields_on_plate(overlap_onset_years=onset)


def _merge_plates_with_craton_audit(world: MergeSplitHost, id_keep: int, id_absorb: int) -> None:
    """`merge_plates`, booking craton clipped to the host column or unplaceable in the merge
    remap to `merge_capped_m3` (RFC 0001, #441, #443): these are merge-capacity losses, not
    root delamination."""
    audit = cratons.PhaseAudit(world)
    merge_plates(world, id_keep, id_absorb)
    audit.settle("merge_capped_m3", residual_account="merge_capped_m3")


def check_split_settings(world: MergeSplitHost) -> None:
    """Raise ValueError for an unknown `split_method` or, on rift lines, a bad `rift_line_params`. Called before a
    step changes anything, so a bad setting leaves the world as it was rather than half stepped (PR #950 review)."""
    if world.split_method not in rift_damage.SPLIT_METHODS:
        raise ValueError(f"unknown split_method {world.split_method!r}; choices are {rift_damage.SPLIT_METHODS}")
    if world.split_method == "rift_lines":
        rift_damage.runtime(world)  # builds the params from the overrides, which validates them


# The label sits here, not on `check_split_settings`: #846 inserted that validator under this decorator,
# which left the label covering a no-op while the merge and split work ran unlabelled (#801).
@trace.traced("Merging and splitting plates", trace.PLATES, user=True)
def apply_topology_changes(world: MergeSplitHost, years: float) -> list[str]:
    """Consumption, then at most one collision merge, then splits. Returns human-readable
    event messages for anything that happened, for the UI's event console -- a plate
    disappearing (fully subducted, or eroded down to no real land), two plates merging, or
    a new plate being created by a split. A collision merely *starting* is deliberately not
    logged here -- see update_collision_progress."""
    check_split_settings(world)
    events: list[str] = []
    for plate in world.plates:
        plate.advance_age(years)

    consumed = [p for p in world.plates if p.node_count() == 0]
    for p in consumed:
        events.append(f"Plate {p.plate_id} ({p.crust_type}) was fully subducted and disappeared.")

    # "No land" here means no real remaining territory (or, if it also has zero nodes,
    # already counted as consumed above) -- not the crust_type sense of dry-land-above-sea-
    # level; see remove_defunct_plates and Plate.has_negligible_territory.
    no_land = [p for p in world.plates if p.node_count() > 0 and p.has_negligible_territory()]
    for p in no_land:
        events.append(f"Plate {p.plate_id} ({p.crust_type}) had no land left and disappeared.")

    events.extend(remove_defunct_plates(world))

    # Geometric cleanup before collision/split so a severed lobe or a ghost comb of stranded
    # nodes stops polluting neighbour polygons and collision detection. Gated to every
    # DEFRAG_INTERVAL_STEPS steps -- it's a whole-world pass and topology doesn't fragment
    # fast (see the constant's own comment).
    if world.steps_taken % DEFRAG_INTERVAL_STEPS == 0:
        events.extend(defragment_plates(world))

    collision_polarity.rehome_pre_merge(world)

    ready_pairs = update_collision_progress(world, years)
    merged_this_step = False
    if ready_pairs:
        # Real continental collisions don't resolve all at once, and merging every ready
        # pair in the same call could still cascade through a whole chain of plates in one
        # step -- fuse at most one collision per step, same as every other change here.
        id_keep, id_absorb = ready_pairs[0]
        elapsed_years = world.collision_progress.pop((id_keep, id_absorb), 0.0)
        _merge_plates_with_craton_audit(world, id_keep, id_absorb)
        merged_this_step = True
        events.append(
            f"Plates {id_keep} and {id_absorb} collided and merged into plate {id_keep} "
            f"after {elapsed_years / 1e6:.0f} million years."
        )

    # Backstop: a continental pair that has physically interpenetrated and stayed stuck for
    # tens of Myr is already one landmass -- fuse it even though the closing-rate/size roll
    # above never fired (see update_overlap_progress / FORCED_MERGE_OVERLAP_FRACTION). Still at
    # most one fusion per step; skipped on a step that already merged a ready pair.
    if not merged_this_step:
        forced = pop_ready_forced_merge(world)
        if forced is not None:
            id_keep, id_absorb = forced
            _merge_plates_with_craton_audit(world, id_keep, id_absorb)
            events.append(
                f"Plates {id_keep} and {id_absorb} had overlapped so long they fused into plate {id_keep}."
            )

    # At most one rift per step, same incremental-change rule as the merge above -- real
    # continental breakup plays out over tens of Myr, and splitting every eligible plate in
    # one call shatters a freshly-generated world (every plate clears its identical cooldown
    # on the same step) instead of staggering the rifts over time.
    collision_polarity.rehome_pre_split(world)
    if world.split_method == "rift_lines":
        # Every plate strains every step, in its own pass before any split is decided, so the one-split-per-step
        # rule below cannot skip a plate's straining or healing (RFC 0018).
        rift_damage.damage_pass(world, years)
    new_plates: list[Plate] = []
    split_done = False
    for plate in world.plates:
        split_result = None if split_done else maybe_split_plate(world, plate, step_years=years)
        if split_result is None:
            new_plates.append(plate)
        else:
            split_done = True
            new_plates.extend(split_result)
            for piece in split_result:
                collision_polarity.note_lineage(world, plate.plate_id, piece.plate_id)
            events.append(
                f"Plate {plate.plate_id} split into plates {split_result[0].plate_id} "
                f"and {split_result[1].plate_id}."
            )
    world.plates = new_plates
    return events
