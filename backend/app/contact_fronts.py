"""Persistent contact fronts (RFC 0023, Phase 1a; #1174).

A `ContactFront` is a ~1,250 km paired segment of boundary between two plates, tracked from step to step in each
plate's own local frame. Its stored schema is fixed for Phases 1-3 so later phases add no stored fields.

In Phase 1a, fronts and ribbons are built and tracked only when `World.slab_memory` or `World.slab_diagnostics` is on.
When `slab_memory` is False (the Phase 1a default), no force, retreat, or polarity consumer reads them, so replays are
bit-identical to `origin/main`.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

import numpy as np
from scipy.sparse import coo_matrix, csr_matrix
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree

from . import geometry, lithosphere, slabs, terranes, torque
from .elevation_lines import effective_is_continental_from_codes, line_spacing_rad
from .surface_fields import SURFACE_FIELDS

if TYPE_CHECKING:
    from .world import World

LINK_SPACINGS = 2.5
CHUNK_LENGTH_M = 1_250_000.0
MIN_CHUNK_NODES = 4
MIN_ASPECT = 1.2

MATCH_SPACINGS = 1.5
MAX_MATCH_DISTANCE_M = 625_000.0
MIN_TOTAL_INHERIT = 0.5
MIN_TOP_INHERIT = 0.35
T_DEAD_YEARS = 10_000_000.0
REHOME_SPACINGS = 2.0


@dataclass
class ContactFront:
    """One paired boundary segment between two plates (`plate_ids[0] < plate_ids[1]`).

    Schema fixed from Phase 1 on: later phases add no stored fields.
    """

    front_id: int
    plate_ids: tuple[int, int]
    side_a_points: np.ndarray  # (Na, 3) in plate_ids[0]'s local frame
    side_b_points: np.ndarray  # (Nb, 3) in plate_ids[1]'s local frame
    normal: np.ndarray  # (3,) unit vector in world frame, pointing from side A to side B
    length_m: float
    contact_age_years: float = 0.0
    boundary_class: str = "transform"  # "convergent", "divergent", or "transform"
    attached_side: int = -1  # plate_id of attached side, or -1 for none
    c_a_m: float = 0.0
    c_b_m: float = 0.0
    onset_a_years: float = math.nan
    onset_b_years: float = math.nan
    last_consumption_a_years: float = math.nan
    last_consumption_b_years: float = math.nan
    initial_slab_a: bool = False
    initial_slab_b: bool = False
    consumption_rate_a_m_per_yr: float = 0.0
    consumption_rate_b_m_per_yr: float = 0.0
    l_bar_solve_a_m: float = 0.0
    l_bar_solve_b_m: float = 0.0
    jam_clock_years: float = 0.0
    inactive_since_years: float = math.nan

    def side_c(self, plate_id: int) -> float:
        return self.c_a_m if plate_id == self.plate_ids[0] else self.c_b_m

    def set_side_c(self, plate_id: int, value: float) -> None:
        if plate_id == self.plate_ids[0]:
            self.c_a_m = value
        else:
            self.c_b_m = value


@dataclass
class _BuiltChunk:
    pair: tuple[int, int]
    idx_a: np.ndarray
    idx_b: np.ndarray
    pts_a_world: np.ndarray
    pts_b_world: np.ndarray
    normal: np.ndarray
    length_m: float
    boundary_class: str


@dataclass
class _SideTally:
    volume_m3: float = 0.0
    area_m2: float = 0.0
    age_area_sum: float = 0.0
    dated_area_m2: float = 0.0
    load_n: float = 0.0
    plateau_area_sum: float = 0.0
    arc_area_sum: float = 0.0
    pos_weighted: np.ndarray = field(default_factory=lambda: np.zeros(3, dtype=np.float64))

    def add(
        self,
        hm: np.ndarray,
        force_hm: np.ndarray,
        areas: np.ndarray,
        age_yr: np.ndarray,
        plateau: np.ndarray,
        arc: np.ndarray,
        points: np.ndarray,
    ) -> None:
        a = float(areas.sum())
        if a <= 0.0:
            return
        g_drho = lithosphere.GRAVITY_M_S2 * (lithosphere.RHO_LITHOSPHERE_MANTLE - lithosphere.RHO_ASTHENOSPHERE)
        self.volume_m3 += float(np.dot(hm, areas))
        self.area_m2 += a
        self.load_n += float(g_drho * np.dot(np.maximum(force_hm, 0.0), areas))
        dated = np.isfinite(age_yr)
        if np.any(dated):
            self.dated_area_m2 += float(areas[dated].sum())
            self.age_area_sum += float(np.dot(age_yr[dated], areas[dated]))
        self.plateau_area_sum += float(np.dot(plateau, areas))
        self.arc_area_sum += float(np.dot(arc, areas))
        self.pos_weighted += np.sum(points * areas[:, None], axis=0)

    def mean_age(self) -> float:
        return self.age_area_sum / self.dated_area_m2 if self.dated_area_m2 > 0.0 else math.nan

    def mean_position(self) -> np.ndarray:
        norm = float(np.linalg.norm(self.pos_weighted))
        return self.pos_weighted / norm if norm > 0.0 else np.array([1.0, 0.0, 0.0])


@dataclass
class SlabStep:
    """Step-scoped scratch linking each plate's prepass node keys to its assigned `ContactFront` id."""

    node_keys: dict[int, np.ndarray] = field(default_factory=dict)
    node_front_id: dict[int, np.ndarray] = field(default_factory=dict)
    front_tallies: dict[tuple[int, int], _SideTally] = field(default_factory=dict)
    continental_tallies: list[tuple[int, _SideTally]] = field(default_factory=list)
    unfronted_tally: _SideTally = field(default_factory=_SideTally)
    side_blocked: dict[tuple[int, int], bool] = field(default_factory=dict)


# --- Construction ----------------------------------------------------------------------------


def tangent_normal(pts: np.ndarray, a_pts: np.ndarray, b_pts: np.ndarray) -> tuple[np.ndarray, np.ndarray, float]:
    """`(tangent, normal, aspect)` in the tangent plane at `pts` centroid, normal pointing from A to B."""
    centre = pts.mean(axis=0)
    up = centre / np.linalg.norm(centre)
    flat = pts - np.outer(pts @ up, up)
    flat -= flat.mean(axis=0)
    vals, vecs = np.linalg.eigh(flat.T @ flat)
    tangent = vecs[:, -1]
    tangent -= up * (tangent @ up)
    tangent /= max(float(np.linalg.norm(tangent)), 1e-30)
    normal = np.cross(up, tangent)
    across = b_pts.mean(axis=0) - a_pts.mean(axis=0)
    if across @ normal < 0.0:
        normal = -normal
    aspect = float(np.sqrt(vals[-1] / max(vals[-2:-1].sum(), 1e-30)))
    return tangent, normal, aspect


def _link_graph(points: np.ndarray, link_rad: float) -> csr_matrix:
    """Sparse adjacency graph for `points` linked within `link_rad`, using a local cKDTree."""
    n = len(points)
    if n < 2:
        return csr_matrix((n, n))
    pairs = cKDTree(points).query_pairs(link_rad, output_type="ndarray")
    if not len(pairs):
        return csr_matrix((n, n))
    return coo_matrix((np.ones(len(pairs)), (pairs[:, 0], pairs[:, 1])), shape=(n, n)).tocsr()


def _boundary_class(plate_a, plate_b, centre: np.ndarray, normal: np.ndarray) -> str:
    """Convergent, divergent or transform from relative motion of A toward B along `normal`."""
    v_rel = np.cross(plate_a.omega - plate_b.omega, centre)
    closing_m_per_s = float(np.dot(v_rel, normal)) * lithosphere.PLANET_RADIUS_M / torque.SECONDS_PER_YEAR
    thr = torque.BOUNDARY_TRANSFORM_RATE_M_PER_S
    if closing_m_per_s > thr:
        return "convergent"
    if closing_m_per_s < -thr:
        return "divergent"
    return "transform"


def _chunk_stretch(
    pair: tuple[int, int],
    pts: np.ndarray,
    owner: np.ndarray,
    node_idx: np.ndarray,
    members: np.ndarray,
    graph: csr_matrix,
    spacing_rad: float,
    plates_by_id: dict,
) -> list[_BuiltChunk]:
    """Bucket one stretch into ~1,250 km bins along its principal axis, then split each bucket into connected
    components (reusing `graph`) so a U-shaped or closed boundary cannot fold two walls into one chunk."""
    lo, hi = pair
    sub = pts[members]
    centre = sub.mean(axis=0)
    up = centre / np.linalg.norm(centre)
    flat = sub - np.outer(sub @ up, up)
    flat -= flat.mean(axis=0)
    _, vecs = np.linalg.eigh(flat.T @ flat)
    along = flat @ vecs[:, -1]
    span_m = float(along.max() - along.min()) * lithosphere.PLANET_RADIUS_M
    nchunk = max(1, int(round(span_m / CHUNK_LENGTH_M)))
    if nchunk == 1:
        buckets = [members]
    else:
        edges = np.linspace(along.min(), along.max() + 1e-12, nchunk + 1)
        bucket = np.clip(np.searchsorted(edges, along, side="right") - 1, 0, nchunk - 1)
        buckets = []
        for c in range(nchunk):
            bm = members[bucket == c]
            if len(bm) < MIN_CHUNK_NODES:
                continue
            comp_labels = connected_components(graph[bm][:, bm], directed=False)[1]
            for lab in np.unique(comp_labels):
                m = bm[comp_labels == lab]
                if len(m) >= MIN_CHUNK_NODES:
                    buckets.append(m)

    chunks: list[_BuiltChunk] = []
    for m in buckets:
        a_mask, b_mask = owner[m] == lo, owner[m] == hi
        if not np.any(a_mask) or not np.any(b_mask):
            continue
        tangent, normal, aspect = tangent_normal(pts[m], pts[m[a_mask]], pts[m[b_mask]])
        if aspect < MIN_ASPECT:
            continue
        chunk_centre = pts[m].mean(axis=0)
        length_m = (float(np.ptp((pts[m] - chunk_centre) @ tangent)) + spacing_rad) * lithosphere.PLANET_RADIUS_M
        bclass = _boundary_class(plates_by_id[lo], plates_by_id[hi], chunk_centre, normal)
        chunks.append(
            _BuiltChunk(
                pair=pair,
                idx_a=node_idx[m[a_mask]],
                idx_b=node_idx[m[b_mask]],
                pts_a_world=pts[m[a_mask]],
                pts_b_world=pts[m[b_mask]],
                normal=normal,
                length_m=length_m,
                boundary_class=bclass,
            )
        )
    return chunks


def build_chunks(contacts: dict, spacing_rad: float, reach_rad: float) -> dict[tuple[int, int], list[_BuiltChunk]]:
    """Build candidate contact-front chunks for every plate pair from the prepass's boundary band."""
    pairs: dict[tuple[int, int], list[tuple[int, np.ndarray, np.ndarray]]] = defaultdict(list)
    plates_by_id = {pid: c.plate for pid, c in contacts.items()}
    for pid, c in contacts.items():
        nb = c.inputs.neighbor_plate_id
        band = (c.inputs.dist_to_neighbor <= reach_rad) & (nb >= 0)
        idx = np.flatnonzero(band)
        for other in np.unique(nb[idx]):
            other_i = int(other)
            if other_i not in contacts:
                continue
            sel = idx[nb[idx] == other_i]
            key = (min(pid, other_i), max(pid, other_i))
            pairs[key].append((pid, sel, c.points[sel]))

    link_rad = LINK_SPACINGS * spacing_rad
    out: dict[tuple[int, int], list[_BuiltChunk]] = {}
    for pair in sorted(pairs):
        sides = pairs[pair]
        if len(sides) < 2:
            continue
        pts = np.concatenate([s[2] for s in sides])
        owner = np.concatenate([np.full(len(s[1]), s[0], dtype=np.int64) for s in sides])
        node_idx = np.concatenate([s[1] for s in sides])
        graph = _link_graph(pts, link_rad)
        labels = connected_components(graph, directed=False)[1]
        chunks: list[_BuiltChunk] = []
        for lab in np.unique(labels):
            members = np.flatnonzero(labels == lab)
            if len(members) >= MIN_CHUNK_NODES:
                chunks.extend(_chunk_stretch(pair, pts, owner, node_idx, members, graph, spacing_rad, plates_by_id))
        if chunks:
            out[pair] = chunks
    return out


# --- Identity and matching -------------------------------------------------------------------


def _match_distance_rad(plate_id: int, spacing_rad: float, retreat_distances: dict[int, float]) -> float:
    retreat_rad = max(float(retreat_distances.get(plate_id, 0.0)), 0.0)
    max_rad = MAX_MATCH_DISTANCE_M / lithosphere.PLANET_RADIUS_M
    return min(max(MATCH_SPACINGS * spacing_rad, retreat_rad), max_rad)


def _compute_overlap_shares(
    chunks: list[_BuiltChunk],
    stored: list[ContactFront],
    plate_a,
    plate_b,
    tol_a: float,
    tol_b: float,
) -> np.ndarray:
    """`(len(chunks), len(stored))` matrix where entry `(i, j)` is the share of chunk `i`'s nodes whose nearest
    rotated node of stored front `j` on the same side lies within `tol`. Each chunk node votes for at most one
    stored front (its nearest within `tol`), so row sums stay <= 1.0."""
    n_chunks, n_stored = len(chunks), len(stored)
    shares = np.zeros((n_chunks, n_stored), dtype=np.float64)
    if not n_chunks or not n_stored:
        return shares

    def side_votes(chunk_pts_list: list[np.ndarray], stored_pts_list: list[np.ndarray], tol: float) -> np.ndarray:
        pts_all = [p for p in stored_pts_list if len(p)]
        if not pts_all:
            return np.zeros((n_chunks, n_stored), dtype=np.int64)
        owner = np.concatenate([np.full(len(p), j, dtype=np.int64) for j, p in enumerate(stored_pts_list) if len(p)])
        tree = cKDTree(np.concatenate(pts_all))
        votes = np.zeros((n_chunks, n_stored), dtype=np.int64)
        for i, qpts in enumerate(chunk_pts_list):
            if not len(qpts):
                continue
            d, idx = tree.query(qpts, distance_upper_bound=tol)
            hit = np.isfinite(d)
            if np.any(hit):
                vals, cnts = np.unique(owner[idx[hit]], return_counts=True)
                votes[i, vals] = cnts
        return votes

    stored_a = [geometry.to_world(plate_a.frame, f.side_a_points) for f in stored]
    stored_b = [geometry.to_world(plate_b.frame, f.side_b_points) for f in stored]
    va = side_votes([c.pts_a_world for c in chunks], stored_a, tol_a)
    vb = side_votes([c.pts_b_world for c in chunks], stored_b, tol_b)
    totals = np.array([len(c.idx_a) + len(c.idx_b) for c in chunks], dtype=np.float64)
    return (va + vb) / np.maximum(totals[:, None], 1.0)


def _new_front(world: "World", chunk: _BuiltChunk, plate_a, plate_b) -> ContactFront:
    fid = world.next_contact_front_id
    world.next_contact_front_id += 1
    return ContactFront(
        front_id=fid,
        plate_ids=chunk.pair,
        side_a_points=geometry.to_local(plate_a.frame, chunk.pts_a_world),
        side_b_points=geometry.to_local(plate_b.frame, chunk.pts_b_world),
        normal=chunk.normal.copy(),
        length_m=chunk.length_m,
        boundary_class=chunk.boundary_class,
    )


def _copy_front_state(src: ContactFront, dst: ContactFront) -> None:
    dst.contact_age_years = src.contact_age_years
    dst.attached_side = src.attached_side
    dst.c_a_m, dst.c_b_m = src.c_a_m, src.c_b_m
    dst.onset_a_years, dst.onset_b_years = src.onset_a_years, src.onset_b_years
    dst.last_consumption_a_years, dst.last_consumption_b_years = src.last_consumption_a_years, src.last_consumption_b_years
    dst.initial_slab_a, dst.initial_slab_b = src.initial_slab_a, src.initial_slab_b
    dst.consumption_rate_a_m_per_yr, dst.consumption_rate_b_m_per_yr = src.consumption_rate_a_m_per_yr, src.consumption_rate_b_m_per_yr
    dst.l_bar_solve_a_m, dst.l_bar_solve_b_m = src.l_bar_solve_a_m, src.l_bar_solve_b_m
    dst.jam_clock_years = src.jam_clock_years
    dst.inactive_since_years = math.nan


def front_world_midpoint(front: ContactFront, plate_a, plate_b) -> np.ndarray:
    pts = []
    if len(front.side_a_points):
        pts.append(geometry.to_world(plate_a.frame, front.side_a_points))
    if len(front.side_b_points):
        pts.append(geometry.to_world(plate_b.frame, front.side_b_points))
    if not pts:
        return np.array([1.0, 0.0, 0.0])
    mean = np.concatenate(pts).mean(axis=0)
    norm = float(np.linalg.norm(mean))
    return mean / norm if norm > 0.0 else np.array([1.0, 0.0, 0.0])


def _clear_side_state(front: ContactFront, side: int) -> None:
    """Reset one side's accumulated slab-memory fields on `front`."""
    front.set_side_c(side, 0.0)
    if side == front.plate_ids[0]:
        front.onset_a_years = math.nan
        front.last_consumption_a_years = math.nan
        front.initial_slab_a = False
        front.consumption_rate_a_m_per_yr = 0.0
        front.l_bar_solve_a_m = 0.0
    else:
        front.onset_b_years = math.nan
        front.last_consumption_b_years = math.nan
        front.initial_slab_b = False
        front.consumption_rate_b_m_per_yr = 0.0
        front.l_bar_solve_b_m = 0.0


def _copy_side_fields(src: ContactFront, dst: ContactFront, side: int, mean_c: float | None = None) -> None:
    """Copy one side's slab-memory state from `src` to `dst`, optionally overriding `C`."""
    c_val = src.side_c(side) if mean_c is None else mean_c
    dst.set_side_c(side, c_val)
    if side == dst.plate_ids[0]:
        src_is_a = src.plate_ids[0] == side
        dst.onset_a_years = src.onset_a_years if src_is_a else src.onset_b_years
        dst.last_consumption_a_years = src.last_consumption_a_years if src_is_a else src.last_consumption_b_years
        dst.initial_slab_a = src.initial_slab_a if src_is_a else src.initial_slab_b
        dst.consumption_rate_a_m_per_yr = src.consumption_rate_a_m_per_yr if src_is_a else src.consumption_rate_b_m_per_yr
        dst.l_bar_solve_a_m = src.l_bar_solve_a_m if src_is_a else src.l_bar_solve_b_m
    else:
        src_is_a = src.plate_ids[0] == side
        dst.onset_b_years = src.onset_a_years if src_is_a else src.onset_b_years
        dst.last_consumption_b_years = src.last_consumption_a_years if src_is_a else src.last_consumption_b_years
        dst.initial_slab_b = src.initial_slab_a if src_is_a else src.initial_slab_b
        dst.consumption_rate_b_m_per_yr = src.consumption_rate_a_m_per_yr if src_is_a else src.consumption_rate_b_m_per_yr
        dst.l_bar_solve_b_m = src.l_bar_solve_a_m if src_is_a else src.l_bar_solve_b_m


def _merge_a1m_parts(world: "World", parts: list[tuple[ContactFront, slabs.SlabRibbon]], target: ContactFront) -> None:
    """Merge front history independently per side for A1m, where `attached_side` stays `-1`."""
    longest = max(parts, key=lambda pr: (pr[0].length_m, -pr[0].front_id))[0]
    target.contact_age_years = longest.contact_age_years
    target.attached_side = -1
    target.jam_clock_years = max(p.jam_clock_years for p, _ in parts)
    target.inactive_since_years = math.nan
    for side in target.plate_ids:
        side_parts = [p for p, _ in parts if p.side_c(side) > 0.0]
        if not side_parts:
            _clear_side_state(target, side)
            continue
        winner = max(side_parts, key=lambda p: (p.length_m, -p.front_id))
        total_len = sum(max(p.length_m, 1.0) for p in side_parts)
        mean_c = sum(p.side_c(side) * max(p.length_m, 1.0) for p in side_parts) / total_len
        _copy_side_fields(winner, target, side, mean_c=mean_c)
    for _, rows in parts:
        if len(rows):
            relabeled = slabs.ribbon_scaled(rows, 1.0, front_id=target.front_id)
            world.slab_ribbons = slabs.ribbon_append(world.slab_ribbons, relabeled)


def _merge_contributing_parts(
    world: "World",
    parts: list[tuple[ContactFront, slabs.SlabRibbon]],
    target: ContactFront,
    plate_a,
    plate_b,
    now_years: float,
) -> None:
    """Merge contributing `(parent_snapshot, ribbon_rows)` parts into `target`."""
    if getattr(world, "slab_arm", "A4") == "A1m":
        _merge_a1m_parts(world, parts, target)
        return
    attached_parts = [(p, r) for p, r in parts if p.attached_side >= 0]
    if not attached_parts:
        longest = max(parts, key=lambda pr: (pr[0].length_m, -pr[0].front_id))[0]
        target.contact_age_years = longest.contact_age_years
        target.attached_side = -1
        target.c_a_m = target.c_b_m = 0.0
        target.inactive_since_years = math.nan
        return

    winner, _ = max(attached_parts, key=lambda pr: (pr[0].length_m, -pr[0].front_id))
    win_side = winner.attached_side
    same_side = [(p, r) for p, r in attached_parts if p.attached_side == win_side]
    opposite = [(p, r) for p, r in attached_parts if p.attached_side != win_side]

    _copy_front_state(winner, target)
    if getattr(world, "slab_sticky_initial_slabs", False):
        # MVP repair (#1180): a seeded slab merged into a longer front keeps its
        # initial-slab lineage on the winning side, instead of losing it to the
        # longest-part rule that the G2 fate probes showed killing persistence.
        if any(p.initial_slab_a if win_side == p.plate_ids[0] else p.initial_slab_b for p, _ in same_side):
            if win_side == target.plate_ids[0]:
                target.initial_slab_a = True
            else:
                target.initial_slab_b = True
    total_len = sum(max(p.length_m, 1.0) for p, _ in same_side)
    mean_c = sum(p.side_c(win_side) * max(p.length_m, 1.0) for p, _ in same_side) / total_len
    other_id = target.plate_ids[1] if win_side == target.plate_ids[0] else target.plate_ids[0]
    target.set_side_c(win_side, mean_c)
    _clear_side_state(target, other_id)

    for _, rows in same_side:
        if len(rows):
            relabeled = slabs.ribbon_scaled(rows, 1.0, front_id=target.front_id)
            world.slab_ribbons = slabs.ribbon_append(world.slab_ribbons, relabeled)

    for opp, rows in opposite:
        if len(rows):
            vol, load, age = slabs.ribbon_totals(rows)
            pos = front_world_midpoint(opp, plate_a, plate_b)
            world.slab_inventory = slabs.inventory_add(
                world.slab_inventory, pos, vol, load, age, now_years, slabs.ORIGIN_DETACHED, opp.front_id
            )


def _match_pair(
    world: "World",
    pair: tuple[int, int],
    chunks: list[_BuiltChunk],
    stored: list[ContactFront],
    plate_a,
    plate_b,
    spacing_rad: float,
    retreat_distances: dict[int, float],
    now_years: float,
) -> tuple[list[ContactFront], list[ContactFront]]:
    """Match one plate pair's new `chunks` against `stored` fronts. Returns `(active_fronts, surviving_unmatched)`."""
    tol_a = _match_distance_rad(pair[0], spacing_rad, retreat_distances)
    tol_b = _match_distance_rad(pair[1], spacing_rad, retreat_distances)
    shares = _compute_overlap_shares(chunks, stored, plate_a, plate_b, tol_a, tol_b)

    # Identify qualifying parents for each chunk.
    chunk_parents: dict[int, list[int]] = {}
    top_parent_of: dict[int, int] = {}
    for i in range(len(chunks)):
        total = float(shares[i].sum())
        if len(stored) and total >= MIN_TOTAL_INHERIT:
            top = int(np.argmax(shares[i]))
            if shares[i, top] >= MIN_TOP_INHERIT:
                chunk_parents[i] = [int(j) for j in np.flatnonzero(shares[i] > 0.0)]
                top_parent_of[i] = top

    # Which chunk keeps each stored front's id: largest overlap among chunks whose top_parent is j (else any overlap).
    id_keeper: dict[int, int] = {}
    for j in range(len(stored)):
        claimants = [i for i, top in top_parent_of.items() if top == j]
        if claimants:
            id_keeper[j] = max(claimants, key=lambda i: (shares[i, j], -i))

    # Pop ribbons of all matched stored fronts and divide among the chunks overlapping each parent by along-strike share.
    matched_parents = {j for ps in chunk_parents.values() for j in ps}
    parent_chunks: dict[int, list[int]] = defaultdict(list)
    for i, ps in chunk_parents.items():
        for j in ps:
            parent_chunks[j].append(i)

    chunk_parts: dict[int, list[tuple[ContactFront, slabs.SlabRibbon]]] = defaultdict(list)
    for j in matched_parents:
        parent = replace(stored[j])
        world.slab_ribbons, rows = slabs.ribbon_pop(world.slab_ribbons, parent.front_id)
        consumers = parent_chunks[j]
        total_len = sum(max(chunks[i].length_m, 1.0) for i in consumers)
        for i in consumers:
            share = max(chunks[i].length_m, 1.0) / total_len
            chunk_parts[i].append((parent, slabs.ribbon_scaled(rows, share) if len(rows) else rows))

    active: list[ContactFront] = []
    for i, chunk in enumerate(chunks):
        if i not in chunk_parents:
            active.append(_new_front(world, chunk, plate_a, plate_b))
            continue
        top = top_parent_of[i]
        if id_keeper.get(top) == i:
            front = stored[top]
            front.side_a_points = geometry.to_local(plate_a.frame, chunk.pts_a_world)
            front.side_b_points = geometry.to_local(plate_b.frame, chunk.pts_b_world)
            front.normal = chunk.normal.copy()
            front.length_m = chunk.length_m
            front.boundary_class = chunk.boundary_class
        else:
            front = _new_front(world, chunk, plate_a, plate_b)
        _merge_contributing_parts(world, chunk_parts[i], front, plate_a, plate_b, now_years)
        active.append(front)

    unmatched: list[ContactFront] = []
    t_dead = float(getattr(world, "slab_t_dead_years", T_DEAD_YEARS))
    for j, front in enumerate(stored):
        if j in matched_parents:
            continue
        if math.isnan(front.inactive_since_years):
            front.inactive_since_years = now_years
        if now_years - front.inactive_since_years >= t_dead:
            pos = front_world_midpoint(front, plate_a, plate_b)
            world.slab_ribbons, world.slab_inventory = slabs.detach_ribbon(
                world.slab_ribbons, world.slab_inventory, front.front_id, pos, now_years
            )
        else:
            unmatched.append(front)
    return active, unmatched


def _assign_contested_nodes(plate, contested: np.ndarray, front_ids: np.ndarray, points: np.ndarray) -> np.ndarray:
    """Assign any contested node not yet in a front to the front of its nearest assigned band node."""
    need = contested & (front_ids < 0)
    have = front_ids >= 0
    if not np.any(need) or not np.any(have):
        return front_ids
    out = front_ids.copy()
    have_idx = np.flatnonzero(have)
    _, nearest = cKDTree(points[have_idx]).query(points[need])
    out[need] = front_ids[have_idx[nearest]]
    return out


def _side_blocked_flags(
    fronts: list[ContactFront],
    contacts: dict,
    node_front_id: dict[int, np.ndarray],
    reach_rad: float,
) -> dict[tuple[int, int], bool]:
    """Record per-(front_id, plate_id) whether the contact was jammed or diverging when observed."""
    active_by_id = {f.front_id: f for f in fronts if math.isnan(f.inactive_since_years)}
    blocked: dict[tuple[int, int], bool] = {}
    for pid, c in contacts.items():
        inputs = c.inputs
        if not isinstance(inputs, torque.BoundaryForceInputs) or len(c.points) == 0:
            continue
        fids = node_front_id[pid]
        if not np.any(fids >= 0):
            continue
        own_cont = torque.own_is_continental(c.plate, inputs)
        own_jam_fac = torque.jam_factor(torque.continental_crust_m(c.plate, inputs))
        non_div = torque._jam_contact(c.plate, inputs, reach_rad)
        in_band = inputs.dist_to_neighbor <= reach_rad
        for fid in np.unique(fids[fids >= 0]):
            front = active_by_id.get(int(fid))
            if front is None:
                continue
            band_sel = (fids == int(fid)) & in_band
            jammed = bool(np.any(band_sel) and np.any(own_cont[band_sel] & (own_jam_fac[band_sel] > 0.0) & non_div[band_sel]))
            diverging = (front.boundary_class == "divergent") or (np.any(band_sel) and not np.any(non_div[band_sel]))
            blocked[(int(fid), pid)] = jammed or diverging
    return blocked


def update_fronts(
    world: "World",
    contacts: dict,
    spacing_rad: float,
    reach_rad: float,
    retreat_distances: dict[int, float] | None = None,
) -> SlabStep:
    """Build chunks, match against `world.contact_fronts`, expire dead fronts, and return `SlabStep`."""
    now_years = world.elapsed_years
    retreat_distances = retreat_distances or {}
    chunks_by_pair = build_chunks(contacts, spacing_rad, reach_rad)

    stored_by_pair: dict[tuple[int, int], list[ContactFront]] = defaultdict(list)
    for f in world.contact_fronts:
        stored_by_pair[f.plate_ids].append(f)

    plates_by_id = {pid: c.plate for pid, c in contacts.items()}
    node_front_id = {pid: np.full(len(c.points), -1, dtype=np.int64) for pid, c in contacts.items()}
    next_fronts: list[ContactFront] = []

    for pair in sorted(set(chunks_by_pair) | set(stored_by_pair)):
        a, b = pair
        if a not in plates_by_id or b not in plates_by_id:
            for f in stored_by_pair.get(pair, ()):
                pos = np.array([1.0, 0.0, 0.0])
                world.slab_ribbons, world.slab_inventory = slabs.detach_ribbon(
                    world.slab_ribbons, world.slab_inventory, f.front_id, pos, now_years
                )
            continue
        chunks = chunks_by_pair.get(pair, [])
        stored = stored_by_pair.get(pair, [])
        active, unmatched = _match_pair(
            world, pair, chunks, stored, plates_by_id[a], plates_by_id[b], spacing_rad, retreat_distances, now_years
        )
        for chunk, front in zip(chunks, active):
            node_front_id[a][chunk.idx_a] = front.front_id
            node_front_id[b][chunk.idx_b] = front.front_id
        next_fronts.extend(active)
        next_fronts.extend(unmatched)

    for pid, c in contacts.items():
        node_front_id[pid] = _assign_contested_nodes(c.plate, c.contested, node_front_id[pid], c.points)

    world.contact_fronts = next_fronts
    step = SlabStep(
        node_keys={pid: c.plate.cell_keys.copy() for pid, c in contacts.items()},
        node_front_id=node_front_id,
        side_blocked=_side_blocked_flags(next_fronts, contacts, node_front_id, reach_rad),
    )
    world.slab_step = step
    return step


# --- Deform attribution and commit -----------------------------------------------------------


def record_subduction(
    world: "World",
    plate,
    subducted_mask: np.ndarray,
    own_points: np.ndarray,
    codes: np.ndarray,
    areas: np.ndarray,
) -> None:
    """Attribute `subducted = removed & ~donors` cells in `_retreat` to front sides or unfronted/continental tallies."""
    step: SlabStep | None = getattr(world, "slab_step", None)
    if step is None or not np.any(subducted_mask):
        return
    pid = plate.plate_id
    fids = step.node_front_id.get(pid)
    if fids is None or len(fids) != len(subducted_mask):
        fids = np.full(len(subducted_mask), -1, dtype=np.int64)

    hm = plate.collect("mantle_lithosphere_thickness_m")
    created = plate.collect("node_created_years")
    age_yr = np.where(created == SURFACE_FIELDS["node_created_years"].sentinel, np.nan, world.elapsed_years - created)
    if getattr(world, "age_force_column", False):
        from . import rift_strength

        params = rift_strength.RiftLineParams.with_overrides(world.rift_line_params)
        force_hm = rift_strength.oceanic_strength_hm(
            plate.collect("crustal_thickness_m"), hm, age_yr, 0.0,
            rift_strength.RiftLineParams(
                ocean_cooling_m_per_sqrt_myr=params.ocean_cooling_m_per_sqrt_myr,
                ocean_plate_thickness_m=params.ocean_plate_thickness_m,
            ),
        )
    else:
        force_hm = hm

    plateau, arc, _ = terranes.plate_tracers(plate)
    continental = effective_is_continental_from_codes(codes, plate.crust_type == "continental")

    # Unfronted cells
    unfronted = subducted_mask & (fids < 0)
    if np.any(unfronted):
        step.unfronted_tally.add(
            hm[unfronted], force_hm[unfronted], areas[unfronted], age_yr[unfronted],
            plateau[unfronted], arc[unfronted], own_points[unfronted],
        )

    # Fronted continental cells -> inventory at surface
    fronted_cont = subducted_mask & (fids >= 0) & continental
    if np.any(fronted_cont):
        for fid in np.unique(fids[fronted_cont]):
            sel = fronted_cont & (fids == fid)
            t = _SideTally()
            t.add(hm[sel], force_hm[sel], areas[sel], age_yr[sel], plateau[sel], arc[sel], own_points[sel])
            step.continental_tallies.append((int(fid), t))

    # Fronted oceanic cells -> per-(front_id, plate_id) tally
    fronted_ocean = subducted_mask & (fids >= 0) & ~continental
    if np.any(fronted_ocean):
        for fid in np.unique(fids[fronted_ocean]):
            sel = fronted_ocean & (fids == fid)
            key = (int(fid), pid)
            t = step.front_tallies.setdefault(key, _SideTally())
            t.add(hm[sel], force_hm[sel], areas[sel], age_yr[sel], plateau[sel], arc[sel], own_points[sel])


BUOYANCY_ONSET_MIN_CONTRAST_YEARS = 20_000_000.0


def _buoyancy_allows_onset(front: ContactFront, ta: _SideTally | None, tb: _SideTally | None, candidate: int) -> bool:
    """MVP repair gate (#1180): with both sides consuming and dated, attach only to the older
    floor and only when the age contrast is at least `BUOYANCY_ONSET_MIN_CONTRAST_YEARS`.
    Equal-buoyancy oceanic collisions then consume to inventory without earning slab pull.
    A single consuming side, or an undated side, is allowed: no contrast can be proven."""
    if ta is None or tb is None:
        return True
    age_a, age_b = ta.mean_age(), tb.mean_age()
    if math.isnan(age_a) or math.isnan(age_b):
        return True
    older = front.plate_ids[0] if age_a > age_b else front.plate_ids[1]
    return candidate == older and abs(age_a - age_b) >= BUOYANCY_ONSET_MIN_CONTRAST_YEARS


def _choose_onset_side(front: ContactFront, ta: _SideTally | None, tb: _SideTally | None) -> int:
    """Pick the attached side for an unattached front: larger consumed area, tie by older floor (NaN = older),
    then lower plate id."""
    area_a = ta.area_m2 if ta is not None else 0.0
    area_b = tb.area_m2 if tb is not None else 0.0
    if not math.isclose(area_a, area_b, rel_tol=1e-12, abs_tol=0.0):
        return front.plate_ids[0] if area_a > area_b else front.plate_ids[1]
    age_a = ta.mean_age() if ta is not None else -1.0
    age_b = tb.mean_age() if tb is not None else -1.0
    # Undated (NaN) counts as older per RFC 0021 B.4b
    if math.isnan(age_a) and not math.isnan(age_b):
        return front.plate_ids[0]
    if math.isnan(age_b) and not math.isnan(age_a):
        return front.plate_ids[1]
    if not math.isnan(age_a) and not math.isnan(age_b) and not math.isclose(age_a, age_b, rel_tol=1e-12, abs_tol=0.0):
        return front.plate_ids[0] if age_a > age_b else front.plate_ids[1]
    return front.plate_ids[0]


def _book_inventory_tally(world: "World", tally: _SideTally, t1: float, origin: int, front_id: int) -> None:
    if tally.volume_m3 <= 0.0 and tally.load_n <= 0.0:
        return
    world.slab_inventory = slabs.inventory_add(
        world.slab_inventory,
        tally.mean_position(),
        tally.volume_m3,
        tally.load_n,
        tally.mean_age(),
        t1,
        origin,
        front_id,
    )
    world.slab_ledger.routed_subduction_m3 += tally.volume_m3
    if origin == slabs.ORIGIN_UNFRONTED:
        world.slab_ledger.routed_unfronted_m3 += tally.volume_m3
    elif origin == slabs.ORIGIN_CONTINENTAL:
        world.slab_ledger.routed_continental_m3 += tally.volume_m3
    elif origin == slabs.ORIGIN_OTHER_SIDE:
        world.slab_ledger.routed_other_side_m3 += tally.volume_m3


def _record_side_consumption(
    world: "World",
    front: ContactFront,
    side: int,
    tally: _SideTally,
    step: SlabStep,
    t0: float,
    t1: float,
    dt_years: float,
) -> None:
    """Append `tally` to `C`, rate, and `slab_ribbons` on `side`."""
    dc = tally.area_m2 / max(front.length_m, 1.0)
    front.set_side_c(side, front.side_c(side) + dc)
    rate = 0.0 if step.side_blocked.get((front.front_id, side), False) else (dc / dt_years if dt_years > 0.0 else 0.0)
    if side == front.plate_ids[0]:
        if math.isnan(front.onset_a_years):
            front.onset_a_years = t1
        front.last_consumption_a_years = t1
        front.consumption_rate_a_m_per_yr = rate
    else:
        if math.isnan(front.onset_b_years):
            front.onset_b_years = t1
        front.last_consumption_b_years = t1
        front.consumption_rate_b_m_per_yr = rate
    world.slab_ribbons = slabs.ribbon_add(
        world.slab_ribbons,
        front.front_id,
        t0,
        t1,
        tally.volume_m3,
        tally.area_m2,
        tally.mean_age(),
        tally.load_n,
        tally.plateau_area_sum / tally.area_m2,
        tally.arc_area_sum / tally.area_m2,
    )
    world.slab_ledger.routed_subduction_m3 += tally.volume_m3
    world.slab_ledger.routed_ribbon_m3 += tally.volume_m3


def _last_side_consumption(front: ContactFront, side: int) -> float:
    if side == front.plate_ids[0]:
        return front.last_consumption_a_years if not math.isnan(front.last_consumption_a_years) else front.onset_a_years
    return front.last_consumption_b_years if not math.isnan(front.last_consumption_b_years) else front.onset_b_years


def _detach_front_ribbon(world: "World", front: ContactFront, plates_by_id: dict, t1: float) -> None:
    """Detach `front`'s active ribbon into `world.slab_inventory` at its current world midpoint."""
    a, b = front.plate_ids
    pa, pb = plates_by_id.get(a), plates_by_id.get(b)
    pos = front_world_midpoint(front, pa, pb) if (pa and pb) else np.array([1.0, 0.0, 0.0])
    world.slab_ribbons, world.slab_inventory = slabs.detach_ribbon(
        world.slab_ribbons, world.slab_inventory, front.front_id, pos, t1
    )


def _commit_a1m_front(
    world: "World",
    front: ContactFront,
    ta: _SideTally | None,
    tb: _SideTally | None,
    step: SlabStep,
    plates_by_id: dict,
    t0: float,
    t1: float,
    dt_years: float,
    t_dead: float,
) -> None:
    """Under A1m, record consumption (`C`) and `T_dead` expiry per side without choosing an `attached_side`."""
    a, b = front.plate_ids
    for side, tally in ((a, ta), (b, tb)):
        if tally is None:
            if side == a:
                front.consumption_rate_a_m_per_yr = 0.0
            else:
                front.consumption_rate_b_m_per_yr = 0.0
        else:
            _record_side_consumption(world, front, side, tally, step, t0, t1, dt_years)

    if front.jam_clock_years <= 0.0:
        expired_any = False
        for side in (a, b):
            if front.side_c(side) <= 0.0:
                continue
            last_c = _last_side_consumption(front, side)
            if not math.isnan(last_c) and t1 - last_c >= t_dead:
                _clear_side_state(front, side)
                expired_any = True
        if expired_any and front.c_a_m <= 0.0 and front.c_b_m <= 0.0:
            _detach_front_ribbon(world, front, plates_by_id, t1)


def commit_deform_pass(world: "World", dt_years: float) -> None:
    """Commit this step's subduction tallies to ribbons, `C`, inventory and `slab_ledger`."""
    step: SlabStep | None = getattr(world, "slab_step", None)
    if step is None:
        return
    t0 = world.elapsed_years
    t1 = t0 + dt_years
    plates_by_id = {p.plate_id: p for p in world.plates}
    t_dead = float(getattr(world, "slab_t_dead_years", T_DEAD_YEARS))
    is_a1m = getattr(world, "slab_arm", "A4") == "A1m"

    _book_inventory_tally(world, step.unfronted_tally, t1, slabs.ORIGIN_UNFRONTED, -1)
    for fid, tally in step.continental_tallies:
        _book_inventory_tally(world, tally, t1, slabs.ORIGIN_CONTINENTAL, fid)

    for front in world.contact_fronts:
        if not math.isnan(front.inactive_since_years):
            continue
        front.contact_age_years += dt_years
        a, b = front.plate_ids
        ta = step.front_tallies.get((front.front_id, a))
        tb = step.front_tallies.get((front.front_id, b))

        if is_a1m:
            _commit_a1m_front(world, front, ta, tb, step, plates_by_id, t0, t1, dt_years, t_dead)
            continue

        if front.attached_side < 0 and (ta is not None or tb is not None):
            candidate = _choose_onset_side(front, ta, tb)
            # MVP repair (#1180): buoyant, evenly matched collisions earn no slab pull.
            if not getattr(world, "slab_buoyancy_onset", False) or _buoyancy_allows_onset(front, ta, tb, candidate):
                front.attached_side = candidate
                if front.attached_side == a:
                    front.onset_a_years = t1
                else:
                    front.onset_b_years = t1

        for side, tally in ((a, ta), (b, tb)):
            if tally is None:
                if side == front.attached_side:
                    if side == a:
                        front.consumption_rate_a_m_per_yr = 0.0
                    else:
                        front.consumption_rate_b_m_per_yr = 0.0
                continue
            if side == front.attached_side:
                _record_side_consumption(world, front, side, tally, step, t0, t1, dt_years)
            else:
                _book_inventory_tally(world, tally, t1, slabs.ORIGIN_OTHER_SIDE, front.front_id)

        # Trench death for attached side silent >= T_dead (suspended when jam_clock > 0).
        # MVP repair (#1180): seeded slabs are exempt -- a consumption pause does not kill them.
        attached_is_initial = front.attached_side >= 0 and (
            front.initial_slab_a if front.attached_side == front.plate_ids[0] else front.initial_slab_b
        )
        if front.attached_side >= 0 and front.jam_clock_years <= 0.0 and not (
            getattr(world, "slab_sticky_initial_slabs", False) and attached_is_initial
        ):
            last_c = _last_side_consumption(front, front.attached_side)
            if not math.isnan(last_c) and t1 - last_c >= t_dead:
                _detach_front_ribbon(world, front, plates_by_id, t1)
                _clear_side_state(front, front.attached_side)
                front.attached_side = -1

    world.slab_step = None


# --- Solve / force-pass lookups --------------------------------------------------------------


MAX_EXTRAPOLATION_DT_YEARS = 2_000_000.0


def step_mean_l_bar(
    c_m: float,
    rate_m_per_yr: float,
    dt_years: float,
    l_sink_m: float,
    *,
    extrapolate: bool = True,
) -> float:
    """Closed-form step mean `(1/dt) * integral_0^dt min(C + r * t, L_sink) dt`.

    Extrapolates only when `extrapolate` is True and `0 < dt_years <= 2 Myr`; otherwise returns `min(C, L_sink)`.
    """
    c_clamped = min(max(float(c_m), 0.0), float(l_sink_m))
    if (
        not extrapolate
        or dt_years <= 0.0
        or dt_years > MAX_EXTRAPOLATION_DT_YEARS
        or rate_m_per_yr <= 0.0
        or c_clamped >= l_sink_m
    ):
        return c_clamped
    t_cap = (l_sink_m - c_clamped) / rate_m_per_yr
    if t_cap >= dt_years:
        return c_clamped + 0.5 * rate_m_per_yr * dt_years
    area_ramp = 0.5 * (c_clamped + l_sink_m) * t_cap
    area_flat = l_sink_m * (dt_years - t_cap)
    return (area_ramp + area_flat) / dt_years


def clear_step_solve_lengths(world: "World") -> None:
    """Clear per-step `L_bar_solve` values at the end of a step or on cache drop."""
    for front in getattr(world, "contact_fronts", ()):
        front.l_bar_solve_a_m = 0.0
        front.l_bar_solve_b_m = 0.0


def band_front_lookup(
    world: "World",
    plate,
    inputs,
    reach_rad: float,
) -> tuple[list[ContactFront], np.ndarray]:
    """Match each node of `plate` with a valid `neighbor_plate_id` to its nearest active `ContactFront`
    of the corresponding plate pair using its own KD-trees (never touching `BoundarySearchCache`).

    Returns `(active_fronts, node_front_idx)` where `node_front_idx` holds `-1` for unmatched nodes.
    """
    n = len(inputs.own_points)
    active = [f for f in getattr(world, "contact_fronts", ()) if math.isnan(f.inactive_since_years)]
    node_front_idx = np.full(n, -1, dtype=np.int64)
    if not n or not active:
        return active, node_front_idx

    pid = plate.plate_id
    by_pair: dict[tuple[int, int], list[int]] = defaultdict(list)
    for fi, front in enumerate(active):
        if pid in front.plate_ids:
            by_pair[front.plate_ids].append(fi)
    if not by_pair:
        return active, node_front_idx

    nb = inputs.neighbor_plate_id
    in_band = inputs.dist_to_neighbor <= reach_rad
    for other_id in np.unique(nb[nb >= 0]):
        other_i = int(other_id)
        pair = (min(pid, other_i), max(pid, other_i))
        front_indices = by_pair.get(pair)
        if not front_indices:
            continue
        pts_list, owner_list = [], []
        for fi in front_indices:
            f = active[fi]
            local = f.side_a_points if f.plate_ids[0] == pid else f.side_b_points
            if not len(local):
                continue
            pts_list.append(geometry.to_world(plate.frame, local))
            owner_list.append(np.full(len(local), fi, dtype=np.int64))
        if not pts_list:
            continue
        tree = cKDTree(np.concatenate(pts_list))
        owners = np.concatenate(owner_list)
        sel = np.flatnonzero(nb == other_i)
        d, idx = tree.query(inputs.own_points[sel], distance_upper_bound=2.0 * reach_rad)
        max_d = np.where(in_band[sel], reach_rad, 2.0 * reach_rad)
        hit = np.isfinite(d) & (d <= max_d)
        if np.any(hit):
            node_front_idx[sel[hit]] = owners[idx[hit]]
    return active, node_front_idx


# --- Topology re-homing ----------------------------------------------------------------------


def topology_context(
    world: "World", frames_before: dict[int, np.ndarray], lineage: list[tuple[int, int]]
) -> tuple[dict[int, object], dict[int, list[int]], float]:
    """Shared pre-topology lookup `(live_by_id, children, rehome_tol_rad)`."""
    live = {p.plate_id: p for p in world.plates}
    children: dict[int, list[int]] = defaultdict(list)
    for parent, child in lineage:
        children[parent].append(child)
    return live, children, REHOME_SPACINGS * line_spacing_rad(world.node_density)


def plate_changed(pid: int, live: dict, children: dict[int, list[int]], frames_before: dict[int, np.ndarray]) -> bool:
    plate = live.get(pid)
    return plate is None or pid in children or not np.allclose(plate.frame, frames_before.get(pid, plate.frame))


def _descendants(pid: int, children: dict[int, list[int]], live: dict[int, object]) -> list[int]:
    seen, stack, out = {pid}, [pid], []
    if pid in live:
        out.append(pid)
    while stack:
        for child in children.get(stack.pop(), []):
            if child not in seen:
                seen.add(child)
                stack.append(child)
                if child in live:
                    out.append(child)
    return sorted(set(out))


def topology_owners(
    pid: int, local: np.ndarray, frames_before: dict[int, np.ndarray], children: dict[int, list[int]], live: dict, tol: float
) -> tuple[np.ndarray, np.ndarray]:
    """World positions of `local` (in `pid`'s pre-topology frame) and the descendant plate now holding each (-1 if none)."""
    frame = frames_before.get(pid)
    if frame is None or not len(local):
        return np.zeros((0, 3)), np.zeros(0, dtype=np.int64)
    world_xyz = geometry.to_world(frame, local)
    best = np.full(len(world_xyz), np.inf)
    owner = np.full(len(world_xyz), -1, dtype=np.int64)
    for cand in _descendants(pid, children, live):
        tree = live[cand].get_node_kdtree()
        if tree is None:
            continue
        dist, _ = tree.query(world_xyz, distance_upper_bound=tol)
        closer = dist < best
        best[closer] = dist[closer]
        owner[closer] = cand
    return world_xyz, owner


def topology_partners(parts: list[tuple[int, np.ndarray]], others: list[tuple[int, np.ndarray]]) -> list[np.ndarray]:
    if len(others) == 1:
        return [np.zeros(len(pts), dtype=int) for _, pts in parts]
    trees = [cKDTree(pts) for _, pts in others]
    return [np.argmin(np.stack([tree.query(pts)[0] for tree in trees]), axis=0) for _, pts in parts]


def _detach_front_midpoint(front: ContactFront, frames_before: dict[int, np.ndarray]) -> np.ndarray:
    pts = []
    for side, local in ((front.plate_ids[0], front.side_a_points), (front.plate_ids[1], front.side_b_points)):
        fr = frames_before.get(side)
        if fr is not None and len(local):
            pts.append(geometry.to_world(fr, local))
    if not pts:
        return np.array([1.0, 0.0, 0.0])
    m = np.concatenate(pts).mean(axis=0)
    n = float(np.linalg.norm(m))
    return m / n if n > 0.0 else np.array([1.0, 0.0, 0.0])


def _swap_side_fields(target: ContactFront, src: ContactFront) -> None:
    target.c_a_m, target.c_b_m = src.c_b_m, src.c_a_m
    target.onset_a_years, target.onset_b_years = src.onset_b_years, src.onset_a_years
    target.last_consumption_a_years, target.last_consumption_b_years = (
        src.last_consumption_b_years, src.last_consumption_a_years
    )
    target.initial_slab_a, target.initial_slab_b = src.initial_slab_b, src.initial_slab_a
    target.consumption_rate_a_m_per_yr, target.consumption_rate_b_m_per_yr = (
        src.consumption_rate_b_m_per_yr, src.consumption_rate_a_m_per_yr
    )
    target.l_bar_solve_a_m, target.l_bar_solve_b_m = src.l_bar_solve_b_m, src.l_bar_solve_a_m


def _make_rehomed_piece(
    world: "World",
    front: ContactFront,
    live: dict,
    a: int,
    pid_a: int,
    pid_b: int,
    pa: np.ndarray,
    pb: np.ndarray,
    share: float,
    orig_rows: slabs.SlabRibbon,
    reuse_front: bool,
) -> ContactFront:
    lo, hi = (pid_a, pid_b) if pid_a < pid_b else (pid_b, pid_a)
    swapped = pid_a > pid_b
    pts_lo = geometry.to_local(live[lo].frame, pb if swapped else pa)
    pts_hi = geometry.to_local(live[hi].frame, pa if swapped else pb)
    if reuse_front:
        target = front
    else:
        target = ContactFront(
            front_id=world.next_contact_front_id,
            plate_ids=(lo, hi),
            side_a_points=pts_lo,
            side_b_points=pts_hi,
            normal=-front.normal if swapped else front.normal.copy(),
            length_m=front.length_m * share,
        )
        world.next_contact_front_id += 1
        _copy_front_state(front, target)
        target.inactive_since_years = front.inactive_since_years
    target.plate_ids = (lo, hi)
    target.side_a_points = pts_lo
    target.side_b_points = pts_hi
    if reuse_front:
        target.normal = -front.normal if swapped else front.normal
        target.length_m = front.length_m * share
    if front.attached_side >= 0:
        target.attached_side = pid_a if front.attached_side == a else pid_b
    if swapped:
        _swap_side_fields(target, front)
    if len(orig_rows):
        scaled = slabs.ribbon_scaled(orig_rows, share, front_id=target.front_id)
        world.slab_ribbons = slabs.ribbon_append(world.slab_ribbons, scaled)
    return target


def rehome_topology(world: "World", frames_before: dict[int, np.ndarray], lineage: list[tuple[int, int]]) -> None:
    """Re-home `world.contact_fronts` across plate merges, removals, defragmentation and splits."""
    if not world.contact_fronts:
        return
    live, children, tol = topology_context(world, frames_before, lineage)
    now_years = world.elapsed_years
    kept: list[ContactFront] = []

    for front in world.contact_fronts:
        a, b = front.plate_ids
        if not plate_changed(a, live, children, frames_before) and not plate_changed(b, live, children, frames_before):
            kept.append(front)
            continue

        parts: dict[int, list[tuple[int, np.ndarray]]] = {}
        for side, local in ((a, front.side_a_points), (b, front.side_b_points)):
            if not plate_changed(side, live, children, frames_before):
                parts[side] = [(side, geometry.to_world(live[side].frame, local))]
            else:
                wxyz, own = topology_owners(side, local, frames_before, children, live, tol)
                parts[side] = [(int(pid), wxyz[own == pid]) for pid in np.unique(own[own >= 0])]

        if not parts[a] or not parts[b]:
            pos = _detach_front_midpoint(front, frames_before)
            world.slab_ribbons, world.slab_inventory = slabs.detach_ribbon(
                world.slab_ribbons, world.slab_inventory, front.front_id, pos, now_years
            )
            continue

        partner = {a: topology_partners(parts[a], parts[b]), b: topology_partners(parts[b], parts[a])}
        combos = {(ka, int(kb)) for ka, near in enumerate(partner[a]) for kb in np.unique(near)}
        combos |= {(int(ka), kb) for kb, near in enumerate(partner[b]) for ka in np.unique(near)}

        valid_pieces = []
        fused_weight = 0
        for ka, kb in sorted(combos):
            (pid_a, pts_a), (pid_b, pts_b) = parts[a][ka], parts[b][kb]
            pa = pts_a[partner[a][ka] == kb]
            pb = pts_b[partner[b][kb] == ka]
            npts = len(pa) + len(pb)
            if pid_a == pid_b:
                fused_weight += max(npts, 1)
                continue
            valid_pieces.append((npts, pid_a, pid_b, pa, pb))

        valid_pieces.sort(key=lambda pc: (-pc[0], pc[1], pc[2]))
        valid_pieces = valid_pieces[:1] + [pc for pc in valid_pieces[1:] if pc[0] >= MIN_CHUNK_NODES]
        if not valid_pieces:
            pos = _detach_front_midpoint(front, frames_before)
            world.slab_ribbons, world.slab_inventory = slabs.detach_ribbon(
                world.slab_ribbons, world.slab_inventory, front.front_id, pos, now_years
            )
            continue

        total_weight = fused_weight + sum(max(pc[0], 1) for pc in valid_pieces)
        world.slab_ribbons, orig_rows = slabs.ribbon_pop(world.slab_ribbons, front.front_id)
        if fused_weight > 0 and len(orig_rows):
            pos = _detach_front_midpoint(front, frames_before)
            vol, load, age = slabs.ribbon_totals(slabs.ribbon_scaled(orig_rows, fused_weight / total_weight))
            world.slab_inventory = slabs.inventory_add(
                world.slab_inventory, pos, vol, load, age, now_years, slabs.ORIGIN_DETACHED, front.front_id
            )

        pieces_out: list[ContactFront] = []
        for n in range(len(valid_pieces) - 1, -1, -1):
            npts, pid_a, pid_b, pa, pb = valid_pieces[n]
            share = max(npts, 1) / total_weight
            pieces_out.append(_make_rehomed_piece(world, front, live, a, pid_a, pid_b, pa, pb, share, orig_rows, n == 0))
        kept.extend(reversed(pieces_out))

    world.contact_fronts = kept
