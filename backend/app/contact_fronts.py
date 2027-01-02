"""Persistent contact fronts (RFC 0023, Phase 1a / #1174, unified in #1261, Stage 1a / #1271).

A `ContactFront` is a ~1,250 km paired segment of boundary between two plates, tracked from step to step in each
plate's own local frame.

Boundary construction, matching, lifecycle aging, topology re-homing, and passive slab recording
(`attached_side`, `C`, ribbons, spatially binned inventory, and `slab_ledger`) run unconditionally.
Stage 2 force/coupling/flow consumers remain gated off (`slab_pull_enabled`, `slab_couplings_enabled`,
`slab_flow_enabled` are all `False`).
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field, replace
from types import SimpleNamespace
from collections.abc import Sequence
from typing import Any, Protocol

import numpy as np
from scipy.sparse import coo_matrix, csr_matrix
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree

from . import geometry, lithosphere, planet, slabs, terranes, torque
from .elevation_lines import effective_is_continental_from_codes, line_spacing_rad
from .surface_fields import SURFACE_FIELDS


class ContactFrontsHost(Protocol):
    """Minimum host surface used by contact_fronts."""

    contact_fronts: Any
    elapsed_years: float
    next_contact_front_id: int
    node_density: float
    plates: Sequence[Any]
    rift_line_params: Any
    slab_inventory: Any
    slab_ledger: Any
    slab_ribbons: Any
    slab_solve_cache: Any
    slab_step: int


LINK_SPACINGS = 2.5
CHUNK_LENGTH_M = 1_250_000.0
MIN_CHUNK_NODES = 4
MIN_ASPECT = 1.2
FRONT_MIN_NODES = 3

MATCH_SPACINGS = 1.5
MAX_MATCH_DISTANCE_M = 625_000.0
MIN_TOTAL_INHERIT = 0.5
MIN_TOP_INHERIT = 0.35
MIN_PARENT_SPLIT_SHARE = 0.25
MIN_POLARITY_SHARE = 0.15
T_DEAD_YEARS = 10_000_000.0
FRONT_EXPIRY_YEARS = 5_000_000.0
REHOME_SPACINGS = 2.0


@dataclass
class CollisionPolarity:
    """Frozen continental collision polarity attached to a `ContactFront`."""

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


@dataclass
class ContactFront:
    """One paired boundary segment between two plates (`plate_ids[0] < plate_ids[1]`)."""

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
    jam_break_age_years: float = math.nan
    last_jam_years: float = math.nan
    inactive_since_years: float = math.nan
    polarity: CollisionPolarity | None = None

    @property
    def upper_plate_id(self) -> int | None:
        if self.polarity is None:
            return None
        a, b = self.plate_ids
        return b if self.polarity.lower_plate_id == a else a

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
        gravity_m_s2: float = lithosphere.GRAVITY_M_S2,
    ) -> None:
        a = float(areas.sum())
        if a <= 0.0:
            return
        g_drho = gravity_m_s2 * (lithosphere.RHO_LITHOSPHERE_MANTLE - lithosphere.RHO_ASTHENOSPHERE)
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

    def add_from(self, other: "_SideTally") -> None:
        self.volume_m3 += other.volume_m3
        self.area_m2 += other.area_m2
        self.age_area_sum += other.age_area_sum
        self.dated_area_m2 += other.dated_area_m2
        self.load_n += other.load_n
        self.plateau_area_sum += other.plateau_area_sum
        self.arc_area_sum += other.arc_area_sum
        self.pos_weighted += other.pos_weighted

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
    # Spatial HEALPix nside=16 sub-tallies preserved for both candidate sides until onset is decided at commit.
    front_spatial_tallies: dict[tuple[int, int], dict[int, _SideTally]] = field(default_factory=dict)
    continental_tallies: dict[tuple[int, int], _SideTally] = field(default_factory=dict)
    unfronted_tallies: dict[int, _SideTally] = field(default_factory=dict)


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
    across_t = across - up * (across @ up)
    across_norm = float(np.linalg.norm(across_t))
    if across_norm > 1e-30:
        across_u = across_t / across_norm
        # A 1-column stub is deeper across the band than long along strike, so PCA's major
        # axis points across the boundary rather than along strike.
        if abs(float(across_u @ tangent)) > abs(float(across_u @ normal)):
            normal = across_u
            tangent = np.cross(normal, up)
            tangent /= max(float(np.linalg.norm(tangent)), 1e-30)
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
    radius_m = float(getattr(plate_a, "planet_radius_m", lithosphere.PLANET_RADIUS_M))
    closing_m_per_s = float(np.dot(v_rel, normal)) * radius_m / torque.SECONDS_PER_YEAR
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
    radius_m = float(getattr(plates_by_id[lo], "planet_radius_m", lithosphere.PLANET_RADIUS_M))
    span_m = float(along.max() - along.min()) * radius_m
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
        length_m = (float(np.ptp((pts[m] - chunk_centre) @ tangent)) + spacing_rad) * radius_m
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


def _world_radius_m(world) -> float:
    return float(getattr(world, "planet_radius_km", lithosphere.PLANET_RADIUS_KM)) * 1000.0


def _match_distance_rad(
    plate_id: int, spacing_rad: float, retreat_distances: dict[int, float],
    planet_radius_m: float = lithosphere.PLANET_RADIUS_M,
) -> float:
    retreat_rad = max(float(retreat_distances.get(plate_id, 0.0)), 0.0)
    max_rad = MAX_MATCH_DISTANCE_M / float(planet_radius_m)
    return min(max(MATCH_SPACINGS * spacing_rad, retreat_rad), max_rad)


def _compute_overlap_shares(
    chunks: list[_BuiltChunk],
    stored: list[ContactFront],
    plate_a,
    plate_b,
    tol_a: float,
    tol_b: float,
) -> tuple[np.ndarray, np.ndarray]:
    """`(shares, counts)` matrices of shape `(len(chunks), len(stored))`. Each chunk node votes for
    at most one stored front (its nearest within `tol`), so `shares` row sums stay <= 1.0."""
    n_chunks, n_stored = len(chunks), len(stored)
    counts = np.zeros((n_chunks, n_stored), dtype=np.int64)
    if not n_chunks or not n_stored:
        return np.zeros((n_chunks, n_stored), dtype=np.float64), counts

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
    counts = va + vb
    totals = np.array([len(c.idx_a) + len(c.idx_b) for c in chunks], dtype=np.float64)
    return counts / np.maximum(totals[:, None], 1.0), counts


def clone_polarity(pol: CollisionPolarity, *, parent_id: int | None = None) -> CollisionPolarity:
    """Copy `pol` with exact Python scalar types and optional updated `parent_id`."""
    return CollisionPolarity(
        lower_plate_id=int(pol.lower_plate_id),
        source=pol.source,
        ambiguous=bool(pol.ambiguous),
        fallback_basis=pol.fallback_basis,
        votes=dict(pol.votes),
        established_years=float(pol.established_years),
        last_contact_years=float(pol.last_contact_years),
        contact_steps=int(pol.contact_steps),
        parent_id=pol.parent_id if parent_id is None else int(parent_id),
        scope=pol.scope,
    )


def _new_front(world: ContactFrontsHost, chunk: _BuiltChunk, plate_a, plate_b) -> ContactFront:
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
    dst.jam_break_age_years = src.jam_break_age_years
    dst.last_jam_years = src.last_jam_years
    dst.inactive_since_years = math.nan


def _clear_attached_state(front: ContactFront) -> None:
    """Reset all slab attachment, consumption, onset, lineage, and jam fields on `front`."""
    front.attached_side = -1
    front.c_a_m = 0.0
    front.c_b_m = 0.0
    front.onset_a_years = math.nan
    front.onset_b_years = math.nan
    front.last_consumption_a_years = math.nan
    front.last_consumption_b_years = math.nan
    front.initial_slab_a = False
    front.initial_slab_b = False
    front.consumption_rate_a_m_per_yr = 0.0
    front.consumption_rate_b_m_per_yr = 0.0
    front.l_bar_solve_a_m = 0.0
    front.l_bar_solve_b_m = 0.0
    front.jam_clock_years = 0.0
    front.jam_break_age_years = math.nan
    front.last_jam_years = math.nan


def _front_upper_normal(front: ContactFront) -> np.ndarray | None:
    """Unit normal pointing from the attached side toward the overriding plate, or `None` if unattached."""
    if front.attached_side < 0:
        return None
    return front.normal if front.attached_side == front.plate_ids[0] else -front.normal


def front_world_midpoint_and_upper_normal(
    front: ContactFront, plates_by_id: dict
) -> tuple[np.ndarray, np.ndarray | None]:
    """World-frame midpoint and overriding-plate unit normal for `front` (#1277)."""
    a, b = front.plate_ids
    return _front_world_midpoint(front, plates_by_id.get(a), plates_by_id.get(b)), _front_upper_normal(front)


def _front_world_midpoint(front: ContactFront, plate_a, plate_b) -> np.ndarray:
    pts = []
    if plate_a is not None and len(front.side_a_points):
        pts.append(geometry.to_world(plate_a.frame, front.side_a_points))
    if plate_b is not None and len(front.side_b_points):
        pts.append(geometry.to_world(plate_b.frame, front.side_b_points))
    if not pts:
        return np.array([1.0, 0.0, 0.0])
    mean = np.concatenate(pts).mean(axis=0)
    norm = float(np.linalg.norm(mean))
    return mean / norm if norm > 0.0 else np.array([1.0, 0.0, 0.0])


def _merge_contributing_parts(
    world: ContactFrontsHost,
    parts: list[tuple[ContactFront, slabs.SlabRibbon]],
    target: ContactFront,
    plate_a,
    plate_b,
    now_years: float,
    *,
    part_weights: list[float] | None = None,
    orig_solve_cache: dict[int, slabs.FrontSolveValues] | None = None,
) -> None:
    """Merge contributing `(parent_snapshot, ribbon_rows)` parts into `target`, ranking winner,
    jam inheritance, and `C` weighting by each part's contributing overlap weight."""
    weights = (
        [max(float(w), 1.0) for w in part_weights]
        if part_weights is not None
        else [max(p.length_m, 1.0) for p, _ in parts]
    )
    attached_parts = [(p, r, w) for (p, r), w in zip(parts, weights) if p.attached_side >= 0]
    solve_cache = getattr(world, "slab_solve_cache", None)
    if not attached_parts:
        longest = max(zip(parts, weights), key=lambda pw: (pw[1], -pw[0][0].front_id))[0][0]
        target.contact_age_years = longest.contact_age_years
        _clear_attached_state(target)
        target.inactive_since_years = math.nan
        if solve_cache is not None:
            solve_cache.pop(target.front_id, None)
        return

    winner, _, _ = max(attached_parts, key=lambda prw: (prw[2], -prw[0].front_id))
    win_side = winner.attached_side
    same_side = [(p, r, w) for p, r, w in attached_parts if p.attached_side == win_side]
    opposite = [(p, r) for p, r, _ in attached_parts if p.attached_side != win_side]

    _copy_front_state(winner, target)
    jammed_parts = [(p, w) for p, _, w in same_side if p.jam_clock_years > 0.0]
    if jammed_parts:
        jam_winner, _ = max(jammed_parts, key=lambda pw: (pw[1], -pw[0].front_id))
        target.jam_clock_years = jam_winner.jam_clock_years
        target.jam_break_age_years = jam_winner.jam_break_age_years
        target.last_jam_years = jam_winner.last_jam_years
    else:
        target.jam_clock_years = 0.0
        target.jam_break_age_years = math.nan
        target.last_jam_years = math.nan
    total_w = sum(w for _, _, w in same_side)
    mean_c = sum(p.side_c(win_side) * w for p, _, w in same_side) / total_w
    other_id = target.plate_ids[1] if win_side == target.plate_ids[0] else target.plate_ids[0]
    target.set_side_c(win_side, mean_c)
    target.set_side_c(other_id, 0.0)
    # Retain the latest finite consumption timestamp across winning-side parts so merging a silent
    # parent with a recently active parent does not prematurely trigger T_dead (#1273).
    if win_side == target.plate_ids[0]:
        win_last_c = [p.last_consumption_a_years for p, _, _ in same_side if math.isfinite(p.last_consumption_a_years)]
        if win_last_c:
            target.last_consumption_a_years = max(win_last_c)
        target.onset_b_years = math.nan
        target.last_consumption_b_years = math.nan
        target.initial_slab_b = False
        target.consumption_rate_b_m_per_yr = 0.0
        target.l_bar_solve_b_m = 0.0
    else:
        win_last_c = [p.last_consumption_b_years for p, _, _ in same_side if math.isfinite(p.last_consumption_b_years)]
        if win_last_c:
            target.last_consumption_b_years = max(win_last_c)
        target.onset_a_years = math.nan
        target.last_consumption_a_years = math.nan
        target.initial_slab_a = False
        target.consumption_rate_a_m_per_yr = 0.0
        target.l_bar_solve_a_m = 0.0

    for _, rows, _ in same_side:
        if len(rows):
            relabeled = slabs.ribbon_scaled(rows, 1.0, front_id=target.front_id)
            world.slab_ribbons = slabs.ribbon_append(world.slab_ribbons, relabeled)

    for opp, rows in opposite:
        if len(rows):
            pos = _front_world_midpoint(opp, plate_a, plate_b)
            world.slab_inventory = slabs.detach_ribbon_rows_3d(
                rows, world.slab_inventory, pos, _front_upper_normal(opp), now_years, opp.front_id,
                planet_radius_m=_world_radius_m(world),
            )
    if solve_cache is not None:
        _propagate_merged_solve_cache(solve_cache, orig_solve_cache, target, same_side, win_side)


def _propagate_merged_solve_cache(
    solve_cache: dict[int, slabs.FrontSolveValues],
    orig_solve_cache: dict[int, slabs.FrontSolveValues] | None,
    target: ContactFront,
    same_side: list[tuple[ContactFront, slabs.SlabRibbon, float]],
    win_side: int,
) -> None:
    """Keep `world.slab_solve_cache` aligned from immutable pre-remap parent entries (#1277)."""
    reader = solve_cache if orig_solve_cache is None else orig_solve_cache
    cached = [(reader[p.front_id], w) for p, _, w in same_side if p.front_id in reader]
    if not cached:
        solve_cache.pop(target.front_id, None)
        return
    tot = sum(w for _, w in cached)
    f_line = sum(entry.f_line_n_per_m * w for entry, w in cached) / tot
    l_bar = sum(entry.l_bar_m * w for entry, w in cached) / tot
    solve_cache[target.front_id] = slabs.FrontSolveValues(win_side, f_line, l_bar)
    if win_side == target.plate_ids[0]:
        target.l_bar_solve_a_m = l_bar
        target.l_bar_solve_b_m = 0.0
    else:
        target.l_bar_solve_a_m = 0.0
        target.l_bar_solve_b_m = l_bar


def _inc_stat(stats: dict | None, key: str, delta: int = 1) -> None:
    if stats is not None and delta:
        stats[key] = stats.get(key, 0) + delta


def _segment_conflicting_chunk(
    chunk: _BuiltChunk,
    reps: list[ContactFront],
    plate_a,
    plate_b,
    spacing_rad: float,
) -> list[tuple[_BuiltChunk, ContactFront]]:
    """Split one `chunk` among `reps` (stored fronts with disagreeing polarity) by nearest
    rotated stored points on each side."""
    n_reps = len(reps)
    owners = []
    for pts_w, frame, attr in (
        (chunk.pts_a_world, plate_a.frame, "side_a_points"),
        (chunk.pts_b_world, plate_b.frame, "side_b_points"),
    ):
        if not len(pts_w):
            owners.append(np.zeros(0, dtype=int))
            continue
        dist = np.full((n_reps, len(pts_w)), np.inf)
        for k, rep in enumerate(reps):
            stored_pts = geometry.to_world(frame, getattr(rep, attr))
            if len(stored_pts):
                dist[k] = cKDTree(stored_pts).query(pts_w)[0]
        owners.append(np.argmin(dist, axis=0))
    owner_a, owner_b = owners
    total_nodes = max(1, len(chunk.idx_a) + len(chunk.idx_b))
    out: list[tuple[_BuiltChunk, ContactFront]] = []
    for k, rep in enumerate(reps):
        ma = owner_a == k
        mb = owner_b == k
        if not np.any(ma) and not np.any(mb):
            continue
        pts_a_sub = chunk.pts_a_world[ma]
        pts_b_sub = chunk.pts_b_world[mb]
        if len(pts_a_sub) and len(pts_b_sub) and (len(pts_a_sub) + len(pts_b_sub)) >= 2:
            combined = np.concatenate([pts_a_sub, pts_b_sub])
            tangent, normal, _ = tangent_normal(combined, pts_a_sub, pts_b_sub)
            centre = combined.mean(axis=0)
            radius_m = float(getattr(plate_a, "planet_radius_m", lithosphere.PLANET_RADIUS_M))
            length_m = (float(np.ptp((combined - centre) @ tangent)) + spacing_rad) * radius_m
        else:
            combined = pts_a_sub if len(pts_a_sub) else pts_b_sub
            centre = combined.mean(axis=0)
            normal = rep.normal.copy()
            length_m = chunk.length_m * (len(pts_a_sub) + len(pts_b_sub)) / total_nodes
        bclass = _boundary_class(plate_a, plate_b, centre, normal)
        sub_chunk = _BuiltChunk(
            pair=chunk.pair,
            idx_a=chunk.idx_a[ma],
            idx_b=chunk.idx_b[mb],
            pts_a_world=pts_a_sub,
            pts_b_world=pts_b_sub,
            normal=normal,
            length_m=length_m,
            boundary_class=bclass,
        )
        out.append((sub_chunk, rep))
    return out


def _update_front_geometry(front: ContactFront, chunk: _BuiltChunk, plate_a, plate_b) -> None:
    front.side_a_points = geometry.to_local(plate_a.frame, chunk.pts_a_world)
    front.side_b_points = geometry.to_local(plate_b.frame, chunk.pts_b_world)
    front.normal = chunk.normal.copy()
    front.length_m = chunk.length_m
    front.boundary_class = chunk.boundary_class


def _assign_non_conflicting_polarity(
    front: ContactFront,
    parents: list[ContactFront],
    reused_stored: bool,
    stats: dict | None,
) -> None:
    pol_parents = sorted(
        (p for p in parents if p.polarity is not None),
        key=lambda p: (p.polarity.established_years, p.front_id),
    )
    if not pol_parents:
        front.polarity = None
        return
    oldest = pol_parents[0]
    if not (reused_stored and front.front_id == oldest.front_id):
        front.polarity = clone_polarity(oldest.polarity, parent_id=oldest.front_id)
        _inc_stat(stats, "fronts_split")
    if len(pol_parents) > 1:
        _inc_stat(stats, "fronts_merged", len(pol_parents) - 1)


def _resolve_conflict_chunk(
    world: ContactFrontsHost,
    chunk: _BuiltChunk,
    parents: list[ContactFront],
    parts: list[tuple[ContactFront, slabs.SlabRibbon]],
    id_keeper_map: dict[int, int],
    reused_front_ids: set[int],
    chunk_index: int,
    stored: list[ContactFront],
    stored_snapshots: list[ContactFront],
    plate_a,
    plate_b,
    spacing_rad: float,
    now_years: float,
    stats: dict | None,
    *,
    tol_a: float = 0.0,
    tol_b: float = 0.0,
    orig_solve_cache: dict[int, slabs.FrontSolveValues] | None = None,
) -> list[tuple[_BuiltChunk, ContactFront]]:
    """Split a chunk overlapped by stored fronts with disagreeing polarity, dividing each parent's
    ribbon strictly by matched sub-segment overlap (never spreading attachment to minor overlaps)."""
    by_lower: dict[int, list[int]] = defaultdict(list)
    for j, p in enumerate(parents):
        if p.polarity is not None:
            by_lower[p.polarity.lower_plate_id].append(j)
    reps: list[ContactFront] = []
    for lower in sorted(by_lower):
        ordered = sorted(by_lower[lower], key=lambda idx: (parents[idx].polarity.established_years, parents[idx].front_id))
        reps.append(parents[ordered[0]])
        _inc_stat(stats, "fronts_merged", len(ordered) - 1)

    segments = _segment_conflicting_chunk(chunk, reps, plate_a, plate_b, spacing_rad)
    if not segments:
        return []
    _inc_stat(stats, "conflicts_kept_apart", len(segments) - 1)

    # Overlap-weighted shares per contributing parent across conflict sub-segments,
    # using the same nearest-parent single-vote rule as `_match_pair`.
    seg_chunks = [sub for sub, _ in segments]
    part_fronts = [p for p, _ in parts]
    seg_shares, seg_counts = _compute_overlap_shares(seg_chunks, part_fronts, plate_a, plate_b, tol_a, tol_b)
    seg_parts: list[list[tuple[ContactFront, slabs.SlabRibbon]]] = [[] for _ in segments]
    seg_weights: list[list[float]] = [[] for _ in segments]
    for j, (p, rows) in enumerate(parts):
        ov = [int(seg_counts[k, j]) for k in range(len(segments))]
        ov_total = sum(ov)
        if p.attached_side >= 0:
            eligible = (
                [
                    k for k in range(len(segments))
                    if seg_shares[k, j] >= MIN_TOP_INHERIT or (ov[k] / ov_total) >= MIN_PARENT_SPLIT_SHARE
                ]
                if ov_total > 0
                else []
            )
            if not eligible:
                if len(rows):
                    pos = _front_world_midpoint(p, plate_a, plate_b)
                    world.slab_inventory = slabs.detach_ribbon_rows_3d(
                        rows, world.slab_inventory, pos, _front_upper_normal(p), now_years, p.front_id,
                        planet_radius_m=_world_radius_m(world),
                    )
                continue
            elig_total = sum(ov[k] for k in eligible)
            for k in eligible:
                share = ov[k] / elig_total
                seg_parts[k].append((p, slabs.ribbon_scaled(rows, share) if len(rows) else rows))
                seg_weights[k].append(float(ov[k]))
        else:
            total_nodes = sum(max(len(sub.idx_a) + len(sub.idx_b), 1) for sub, _ in segments)
            for k, (sub, _) in enumerate(segments):
                sub_nodes = max(len(sub.idx_a) + len(sub.idx_b), 1)
                share = sub_nodes / total_nodes
                seg_parts[k].append((p, slabs.ribbon_scaled(rows, share) if len(rows) else rows))
                seg_weights[k].append(float(sub_nodes))

    stored_idx_by_id = {s.front_id: idx for idx, s in enumerate(stored_snapshots)}
    out: list[tuple[_BuiltChunk, ContactFront]] = []
    for k, (sub, rep) in enumerate(segments):
        rep_idx = stored_idx_by_id.get(rep.front_id)
        keeper = id_keeper_map.get(rep_idx) if rep_idx is not None else -1
        # Reuse a stored front object at most once across all conflicting and non-conflicting chunks.
        can_reuse = (
            rep_idx is not None
            and rep.front_id not in reused_front_ids
            and (keeper is None or keeper == chunk_index)
        )
        if can_reuse:
            front = stored[rep_idx]
            reused_front_ids.add(front.front_id)
            _update_front_geometry(front, sub, plate_a, plate_b)
        else:
            front = _new_front(world, sub, plate_a, plate_b)
            front.polarity = clone_polarity(rep.polarity, parent_id=rep.front_id)
            _inc_stat(stats, "fronts_split")
        if seg_parts[k]:
            _merge_contributing_parts(
                world, seg_parts[k], front, plate_a, plate_b, now_years,
                part_weights=seg_weights[k], orig_solve_cache=orig_solve_cache,
            )
        else:
            _clear_attached_state(front)
            if orig_solve_cache is not None and getattr(world, "slab_solve_cache", None) is not None:
                world.slab_solve_cache.pop(front.front_id, None)
        out.append((sub, front))
    return out


def _distribute_parent_ribbons(
    world: ContactFrontsHost,
    matched_parents: set[int],
    parent_chunks: dict[int, list[int]],
    stored_snapshots: list[ContactFront],
    shares: np.ndarray,
    counts: np.ndarray,
    plate_a,
    plate_b,
    now_years: float,
) -> tuple[dict[int, list[tuple[ContactFront, slabs.SlabRibbon]]], dict[int, list[float]]]:
    """Pop each matched parent's ribbon and divide it strictly by matched overlap counts across
    eligible consumers (chunk share >= 0.35 OR parent overlap share >= 0.25). Ineligible minor
    overlaps receive neither attachment nor ribbon; all-minor shatters detach in 3-D."""
    chunk_parts: dict[int, list[tuple[ContactFront, slabs.SlabRibbon]]] = defaultdict(list)
    chunk_weights: dict[int, list[float]] = defaultdict(list)
    for j in sorted(matched_parents):
        parent = stored_snapshots[j]
        world.slab_ribbons, rows = slabs.ribbon_pop(world.slab_ribbons, parent.front_id)
        consumers = parent_chunks[j]
        if parent.attached_side >= 0:
            parent_total = int(sum(int(counts[i, j]) for i in consumers))
            eligible = [
                i for i in consumers
                if shares[i, j] >= MIN_TOP_INHERIT
                or (parent_total > 0 and (int(counts[i, j]) / parent_total) >= MIN_PARENT_SPLIT_SHARE)
            ]
            if not eligible:
                if len(rows):
                    pos = _front_world_midpoint(parent, plate_a, plate_b)
                    world.slab_inventory = slabs.detach_ribbon_rows_3d(
                        rows, world.slab_inventory, pos, _front_upper_normal(parent), now_years, parent.front_id,
                        planet_radius_m=_world_radius_m(world),
                    )
                continue
            elig_total = float(sum(int(counts[i, j]) for i in eligible))
            for i in eligible:
                ov_count = float(int(counts[i, j]))
                share = ov_count / elig_total if elig_total > 0.0 else 1.0 / len(eligible)
                chunk_parts[i].append((parent, slabs.ribbon_scaled(rows, share) if len(rows) else rows))
                chunk_weights[i].append(max(ov_count, 1.0))
        else:
            assert not len(rows), f"Unattached front {parent.front_id} unexpectedly owns ribbon rows"
            for i in consumers:
                chunk_parts[i].append((parent, slabs.SlabRibbon()))
                chunk_weights[i].append(max(float(int(counts[i, j])), 1.0))
    return chunk_parts, chunk_weights


def _match_pair(
    world: ContactFrontsHost,
    pair: tuple[int, int],
    chunks: list[_BuiltChunk],
    stored: list[ContactFront],
    plate_a,
    plate_b,
    spacing_rad: float,
    retreat_distances: dict[int, float],
    now_years: float,
    stats: dict | None = None,
) -> tuple[list[tuple[_BuiltChunk, ContactFront]], list[ContactFront]]:
    """Match one plate pair's new `chunks` against `stored` fronts. Returns `(active_pairs, surviving_unmatched)`."""
    radius_a = float(getattr(plate_a, "planet_radius_m", lithosphere.PLANET_RADIUS_M))
    radius_b = float(getattr(plate_b, "planet_radius_m", lithosphere.PLANET_RADIUS_M))
    tol_a = _match_distance_rad(pair[0], spacing_rad, retreat_distances, radius_a)
    tol_b = _match_distance_rad(pair[1], spacing_rad, retreat_distances, radius_b)
    shares, counts = _compute_overlap_shares(chunks, stored, plate_a, plate_b, tol_a, tol_b)
    stored_snapshots = [replace(f, polarity=clone_polarity(f.polarity) if f.polarity is not None else None) for f in stored]

    # Identify qualifying parents for each chunk. Keep argmax(shares[i]) for chunk ID identity,
    # and require >= MIN_POLARITY_SHARE for polarized inheritance or conflict splitting.
    chunk_parents: dict[int, list[int]] = {}
    polarity_parents: dict[int, list[int]] = {}
    top_parent_of: dict[int, int] = {}
    conflicting_chunks: set[int] = set()
    for i in range(len(chunks)):
        total = float(shares[i].sum())
        if len(stored) and total >= MIN_TOTAL_INHERIT:
            top = int(np.argmax(shares[i]))
            if shares[i, top] >= MIN_TOP_INHERIT:
                ps = [int(j) for j in np.flatnonzero(shares[i] > 0.0)]
                chunk_parents[i] = ps
                top_parent_of[i] = top
                pol_ps = [
                    j for j in ps
                    if stored_snapshots[j].polarity is not None and shares[i, j] >= MIN_POLARITY_SHARE
                ]
                polarity_parents[i] = pol_ps
                distinct_lowers = {stored_snapshots[j].polarity.lower_plate_id for j in pol_ps}
                if len(distinct_lowers) > 1:
                    conflicting_chunks.add(i)
                elif len(distinct_lowers) == 1 and stored_snapshots[top].polarity is not None:
                    # Agreeing polarized fronts growing together merge into the oldest qualifying parent,
                    # whereas an unpolarized majority parent keeps its own id against weak polarized overlap.
                    top_parent_of[i] = min(
                        pol_ps,
                        key=lambda j: (stored_snapshots[j].polarity.established_years, stored_snapshots[j].front_id),
                    )

    # Which chunk keeps each stored front's id: largest matched overlap count among non-conflicting claimants.
    id_keeper: dict[int, int] = {}
    for j in range(len(stored)):
        claimants = [i for i, top in top_parent_of.items() if top == j and i not in conflicting_chunks]
        if claimants:
            id_keeper[j] = max(claimants, key=lambda i: (int(counts[i, j]), shares[i, j], -i))

    # Pop ribbons of all matched stored fronts and divide among the chunks overlapping each parent by along-strike share.
    matched_parents = {j for ps in chunk_parents.values() for j in ps}
    parent_chunks: dict[int, list[int]] = defaultdict(list)
    for i, ps in chunk_parents.items():
        for j in ps:
            parent_chunks[j].append(i)

    chunk_parts, chunk_weights = _distribute_parent_ribbons(
        world, matched_parents, parent_chunks, stored_snapshots, shares, counts, plate_a, plate_b, now_years
    )

    orig_solve_cache = dict(world.slab_solve_cache) if getattr(world, "slab_solve_cache", None) is not None else None
    active_pairs: list[tuple[_BuiltChunk, ContactFront]] = []
    reused_front_ids: set[int] = set()
    for i, chunk in enumerate(chunks):
        if i not in chunk_parents:
            active_pairs.append((chunk, _new_front(world, chunk, plate_a, plate_b)))
            continue
        if i in conflicting_chunks:
            pol_snaps = [stored_snapshots[j] for j in polarity_parents[i]]
            active_pairs.extend(
                _resolve_conflict_chunk(
                    world,
                    chunk,
                    pol_snaps,
                    chunk_parts[i],
                    id_keeper,
                    reused_front_ids,
                    i,
                    stored,
                    stored_snapshots,
                    plate_a,
                    plate_b,
                    spacing_rad,
                    now_years,
                    stats,
                    tol_a=tol_a,
                    tol_b=tol_b,
                    orig_solve_cache=orig_solve_cache,
                )
            )
            continue
        top = top_parent_of[i]
        reused = id_keeper.get(top) == i and stored[top].front_id not in reused_front_ids
        if reused:
            front = stored[top]
            reused_front_ids.add(front.front_id)
            _update_front_geometry(front, chunk, plate_a, plate_b)
        else:
            front = _new_front(world, chunk, plate_a, plate_b)
        if chunk_parts[i]:
            _merge_contributing_parts(
                world, chunk_parts[i], front, plate_a, plate_b, now_years,
                part_weights=chunk_weights[i], orig_solve_cache=orig_solve_cache,
            )
        else:
            _clear_attached_state(front)
            if getattr(world, "slab_solve_cache", None) is not None:
                world.slab_solve_cache.pop(front.front_id, None)
        pol_snaps = [stored_snapshots[j] for j in polarity_parents[i]]
        _assign_non_conflicting_polarity(front, pol_snaps, reused, stats)
        active_pairs.append((chunk, front))

    unmatched: list[ContactFront] = []
    for j, front in enumerate(stored):
        if j in matched_parents:
            continue
        if math.isnan(front.inactive_since_years):
            front.inactive_since_years = now_years
        if now_years - front.inactive_since_years >= T_DEAD_YEARS:
            pos = _front_world_midpoint(front, plate_a, plate_b)
            world.slab_ribbons, world.slab_inventory = slabs.detach_ribbon(
                world.slab_ribbons, world.slab_inventory, front.front_id, pos, now_years,
                upper_normal=_front_upper_normal(front), planet_radius_m=_world_radius_m(world),
            )
        else:
            unmatched.append(front)
    return active_pairs, unmatched


def _assign_contested_nodes(
    contested: np.ndarray,
    front_ids: np.ndarray,
    points: np.ndarray,
    neighbor_plate_id: np.ndarray | None = None,
    front_opponent: np.ndarray | None = None,
) -> np.ndarray:
    """Assign any contested node not yet in a front to the front of its nearest assigned band node
    facing the same opponent plate (`neighbor_plate_id == front_opponent`), avoiding triple-junction
    cross-plate mixing."""
    need = contested & (front_ids < 0)
    have = front_ids >= 0
    if not np.any(need) or not np.any(have):
        return front_ids
    out = front_ids.copy()
    if neighbor_plate_id is None or front_opponent is None:
        have_idx = np.flatnonzero(have)
        _, nearest = cKDTree(points[have_idx]).query(points[need])
        out[need] = front_ids[have_idx[nearest]]
        return out
    need_idx = np.flatnonzero(need)
    for opp in np.unique(neighbor_plate_id[need_idx]):
        if opp < 0:
            continue
        opp_need = need_idx[neighbor_plate_id[need_idx] == opp]
        opp_have = np.flatnonzero(have & (front_opponent == opp))
        if not len(opp_have):
            continue
        _, nearest = cKDTree(points[opp_have]).query(points[opp_need])
        out[opp_need] = front_ids[opp_have[nearest]]
    return out


def _expire_stale_polarities(world: ContactFrontsHost, now_years: float, stats: dict | None) -> None:
    """Clear collision polarity on fronts silent past `FRONT_EXPIRY_YEARS` without dropping the `ContactFront`."""
    for f in world.contact_fronts:
        if f.polarity is not None and f.polarity.last_contact_years < now_years - FRONT_EXPIRY_YEARS:
            f.polarity = None
            _inc_stat(stats, "fronts_expired")


def make_continental_fallback_front(
    world: ContactFrontsHost,
    pair: tuple[int, int],
    contact_a,
    idx_a: np.ndarray,
    contact_b,
    idx_b: np.ndarray,
    spacing_rad: float,
    *,
    reuse_front: ContactFront | None = None,
) -> ContactFront:
    """Create or update a `ContactFront` for an eligible continental collision component uncovered by
    ordinary chunks (e.g. a 3-node patch, low-aspect cluster, or one-sided contact)."""
    pts_a = contact_a.points[idx_a] if len(idx_a) else np.zeros((0, 3))
    pts_b = contact_b.points[idx_b] if len(idx_b) else np.zeros((0, 3))
    combined = np.concatenate([pts_a, pts_b]) if (len(pts_a) and len(pts_b)) else (pts_a if len(pts_a) else pts_b)
    centre = combined.mean(axis=0)
    up = centre / max(float(np.linalg.norm(centre)), 1e-30)
    radius_m = float(getattr(contact_a.plate, "planet_radius_m", lithosphere.PLANET_RADIUS_M))
    if len(pts_a) and len(pts_b) and len(combined) >= 2:
        tangent, normal, _ = tangent_normal(combined, pts_a, pts_b)
        length_m = (float(np.ptp((combined - centre) @ tangent)) + spacing_rad) * radius_m
    else:
        if len(pts_a):
            toward = contact_a.inputs.direction_to_neighbor[idx_a].mean(axis=0)
        else:
            toward = -contact_b.inputs.direction_to_neighbor[idx_b].mean(axis=0)
        toward = toward - up * (toward @ up)
        tnorm = float(np.linalg.norm(toward))
        normal = toward / tnorm if tnorm > 1e-30 else np.array([1.0, 0.0, 0.0])
        length_m = max(1, len(combined)) * spacing_rad * radius_m
    bclass = _boundary_class(contact_a.plate, contact_b.plate, centre, normal)
    chunk = _BuiltChunk(
        pair=pair,
        idx_a=idx_a,
        idx_b=idx_b,
        pts_a_world=pts_a,
        pts_b_world=pts_b,
        normal=normal,
        length_m=length_m,
        boundary_class=bclass,
    )
    if reuse_front is not None:
        _update_front_geometry(reuse_front, chunk, contact_a.plate, contact_b.plate)
        reuse_front.inactive_since_years = math.nan
        return reuse_front
    return _new_front(world, chunk, contact_a.plate, contact_b.plate)


def update_fronts(
    world: ContactFrontsHost,
    contacts: dict,
    spacing_rad: float,
    reach_rad: float,
    retreat_distances: dict[int, float] | None = None,
    *,
    stats: dict | None = None,
) -> SlabStep:
    """Build chunks, match against `world.contact_fronts`, expire dead fronts, and return `SlabStep`."""
    now_years = world.elapsed_years
    retreat_distances = retreat_distances or {}
    _expire_stale_polarities(world, now_years, stats)
    chunks_by_pair = build_chunks(contacts, spacing_rad, reach_rad)

    stored_by_pair: dict[tuple[int, int], list[ContactFront]] = defaultdict(list)
    for f in world.contact_fronts:
        stored_by_pair[f.plate_ids].append(f)

    plates_by_id = {pid: c.plate for pid, c in contacts.items()}
    node_front_id = {pid: np.full(len(c.points), -1, dtype=np.int64) for pid, c in contacts.items()}
    node_opponent = {pid: np.full(len(c.points), -1, dtype=np.int64) for pid, c in contacts.items()}
    next_fronts: list[ContactFront] = []

    for pair in sorted(set(chunks_by_pair) | set(stored_by_pair)):
        a, b = pair
        if a not in plates_by_id or b not in plates_by_id:
            pa, pb = plates_by_id.get(a), plates_by_id.get(b)
            for f in stored_by_pair.get(pair, ()):
                pos = _front_world_midpoint(f, pa, pb)
                world.slab_ribbons, world.slab_inventory = slabs.detach_ribbon(
                    world.slab_ribbons, world.slab_inventory, f.front_id, pos, now_years,
                    upper_normal=_front_upper_normal(f), planet_radius_m=_world_radius_m(world),
                )
            continue
        chunks = chunks_by_pair.get(pair, [])
        stored = stored_by_pair.get(pair, [])
        active_pairs, unmatched = _match_pair(
            world, pair, chunks, stored, plates_by_id[a], plates_by_id[b], spacing_rad, retreat_distances, now_years, stats
        )
        for chunk, front in active_pairs:
            node_front_id[a][chunk.idx_a] = front.front_id
            node_front_id[b][chunk.idx_b] = front.front_id
            node_opponent[a][chunk.idx_a] = b
            node_opponent[b][chunk.idx_b] = a
            next_fronts.append(front)
        next_fronts.extend(unmatched)

    for pid, c in contacts.items():
        nb = getattr(c.inputs, "neighbor_plate_id", None)
        node_front_id[pid] = _assign_contested_nodes(c.contested, node_front_id[pid], c.points, nb, node_opponent[pid])

    world.contact_fronts = next_fronts
    step = SlabStep(
        node_keys={pid: c.plate.cell_keys.copy() for pid, c in contacts.items()},
        node_front_id=node_front_id,
    )
    world.slab_step = step
    return step


def initialize_fronts(world: ContactFrontsHost) -> None:
    """Build initial `world.contact_fronts` from current plate geometry without mutating polarity or slab state."""
    plates = sorted((p for p in world.plates if p.node_count() > 0), key=lambda p: p.plate_id)
    if len(plates) < 2:
        return
    spacing_rad = line_spacing_rad(world.node_density)
    reach_rad = torque.BOUNDARY_FORCE_REACH_MULTIPLIER * spacing_rad
    cache = getattr(world, "boundary_search_cache", None) or torque.BoundarySearchCache()
    contacts = {}
    for plate in plates:
        neighbours = cache.neighbours(plate, plates, reach_rad)
        inputs = torque.gather_boundary_force_inputs(plate, neighbours, spacing_rad, reach_rad, cache)
        contacts[plate.plate_id] = SimpleNamespace(
            plate=plate,
            points=inputs.own_points,
            inputs=inputs,
            contested=np.zeros(len(inputs.own_points), dtype=bool),
        )
    update_fronts(world, contacts, spacing_rad, reach_rad)
    world.slab_step = None


def ensure_fronts(world: ContactFrontsHost) -> None:
    """Lazily populate `world.contact_fronts` when empty on a multi-plate world."""
    if getattr(world, "contact_fronts", None):
        return
    # A live `slab_step` means the prepass already ran for the current configuration and
    # legitimately produced zero fronts; re-initializing here would wipe its subduction tallies.
    if getattr(world, "slab_step", None) is not None:
        return
    if sum(1 for p in world.plates if p.node_count() > 0) < 2:
        return
    initialize_fronts(world)


def refresh_front_classes(world: ContactFrontsHost) -> None:
    """Recompute `boundary_class` on active fronts from live plate omegas."""
    if not getattr(world, "contact_fronts", None):
        return
    plates_by_id = {p.plate_id: p for p in world.plates if p.node_count() > 0}
    for front in world.contact_fronts:
        if not math.isnan(front.inactive_since_years):
            continue
        pa = plates_by_id.get(front.plate_ids[0])
        pb = plates_by_id.get(front.plate_ids[1])
        if pa is None or pb is None:
            continue
        centre = _front_world_midpoint(front, pa, pb)
        front.boundary_class = _boundary_class(pa, pb, centre, front.normal)


# --- Deform attribution and commit -----------------------------------------------------------


def record_subduction(
    world: ContactFrontsHost,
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
    gravity_m_s2 = planet.gravity_m_s2(world)

    # Unfronted cells -> binned spatially by HEALPix nside=16
    unfronted = subducted_mask & (fids < 0)
    if np.any(unfronted):
        _bin_spatial_mask(
            step.unfronted_tallies, unfronted, hm, force_hm, areas, age_yr, plateau, arc, own_points,
            gravity_m_s2=gravity_m_s2,
        )

    # Fronted continental cells -> binned by (front_id, hpix) for inventory at surface
    fronted_cont = subducted_mask & (fids >= 0) & continental
    if np.any(fronted_cont):
        for fid in np.unique(fids[fronted_cont]):
            sel = fronted_cont & (fids == fid)
            hpix = slabs.xyz_to_healpix_nside16(own_points[sel])
            sel_idx = np.flatnonzero(sel)
            for cell in np.unique(hpix):
                cell_idx = sel_idx[hpix == cell]
                t = step.continental_tallies.setdefault((int(fid), int(cell)), _SideTally())
                t.add(
                    hm[cell_idx], force_hm[cell_idx], areas[cell_idx], age_yr[cell_idx],
                    plateau[cell_idx], arc[cell_idx], own_points[cell_idx],
                    gravity_m_s2=gravity_m_s2,
                )

    # Fronted oceanic cells -> per-(front_id, plate_id) HEALPix sub-tallies preserved until onset commit
    fronted_ocean = subducted_mask & (fids >= 0) & ~continental
    if np.any(fronted_ocean):
        for fid in np.unique(fids[fronted_ocean]):
            sel = fronted_ocean & (fids == fid)
            bucket = step.front_spatial_tallies.setdefault((int(fid), pid), {})
            _bin_spatial_mask(
                bucket, sel, hm, force_hm, areas, age_yr, plateau, arc, own_points,
                gravity_m_s2=gravity_m_s2,
            )


def _bin_spatial_mask(
    bucket: dict[int, _SideTally],
    mask: np.ndarray,
    hm: np.ndarray,
    force_hm: np.ndarray,
    areas: np.ndarray,
    age_yr: np.ndarray,
    plateau: np.ndarray,
    arc: np.ndarray,
    own_points: np.ndarray,
    gravity_m_s2: float = lithosphere.GRAVITY_M_S2,
) -> None:
    """Group masked cells into `bucket` keyed by HEALPix nside=16 pixel index."""
    idx = np.flatnonzero(mask)
    hpix = slabs.xyz_to_healpix_nside16(own_points[idx])
    for cell in np.unique(hpix):
        cell_idx = idx[hpix == cell]
        t = bucket.setdefault(int(cell), _SideTally())
        t.add(
            hm[cell_idx], force_hm[cell_idx], areas[cell_idx], age_yr[cell_idx],
            plateau[cell_idx], arc[cell_idx], own_points[cell_idx],
            gravity_m_s2=gravity_m_s2,
        )


def _sum_spatial_tallies(spatial: dict[int, _SideTally] | None) -> _SideTally | None:
    """Aggregate per-HEALPix sub-tallies for whole-side onset tie-breaking and winning-side ribbon entry."""
    if not spatial:
        return None
    total = _SideTally()
    for cell in sorted(spatial):
        total.add_from(spatial[cell])
    return total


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


def _book_inventory_tally(
    world: ContactFrontsHost,
    tally: _SideTally,
    t1: float,
    origin: int,
    front_id: int,
    inv_batches: list[slabs.SlabInventory],
) -> None:
    if tally.volume_m3 <= 0.0 and tally.load_n <= 0.0:
        return
    inv_batches.append(
        slabs.inventory_add(
            slabs.SlabInventory(),
            tally.mean_position(),
            tally.volume_m3,
            tally.load_n,
            tally.mean_age(),
            t1,
            origin,
            front_id,
        )
    )
    world.slab_ledger.routed_subduction_m3 += tally.volume_m3
    if origin == slabs.ORIGIN_UNFRONTED:
        world.slab_ledger.routed_unfronted_m3 += tally.volume_m3
    elif origin == slabs.ORIGIN_CONTINENTAL:
        world.slab_ledger.routed_continental_m3 += tally.volume_m3
    elif origin == slabs.ORIGIN_OTHER_SIDE:
        world.slab_ledger.routed_other_side_m3 += tally.volume_m3


def _front_overriding_geometry(front: ContactFront, plates_by_id: dict) -> tuple[bool, float, np.ndarray, np.ndarray]:
    """`(overriding_is_continental, v_up_cm_per_yr, midpoint, upper_normal)` for an attached `front`."""
    a, b = front.plate_ids
    pa, pb = plates_by_id.get(a), plates_by_id.get(b)
    midpoint = _front_world_midpoint(front, pa, pb) if (pa and pb) else np.array([1.0, 0.0, 0.0])
    upper_normal = front.normal if front.attached_side == a else -front.normal
    over_id = b if front.attached_side == a else a
    over_plate = plates_by_id.get(over_id)
    over_is_cont = True if over_plate is None else (over_plate.crust_type == "continental")
    v_up_cm_per_yr = 0.0
    if over_plate is not None:
        v_world = np.cross(over_plate.omega, midpoint) * float(
            getattr(over_plate, "planet_radius_m", lithosphere.PLANET_RADIUS_M)
        )
        v_up_cm_per_yr = float(np.dot(v_world, upper_normal)) * 100.0
    return over_is_cont, v_up_cm_per_yr, midpoint, upper_normal


def _build_plate_jam_lookup(plate, step: SlabStep) -> dict[int, bool] | None:
    """Precompute per-front jammed status (`> 50%` of surviving committed band nodes continental with `jam_factor > 0`)."""
    pid = plate.plate_id
    node_keys = step.node_keys.get(pid)
    node_fids = step.node_front_id.get(pid)
    if node_keys is None or node_fids is None or not len(node_keys) or not hasattr(plate, "cell_keys"):
        return None
    live_keys = plate.cell_keys
    if not len(live_keys):
        return {}
    # Fast path when cell_keys are unchanged; otherwise match surviving keys against prepass keys.
    codes = plate.collect("crust_type_code")
    hc = plate.collect("crustal_thickness_m")
    cont = effective_is_continental_from_codes(codes, plate.crust_type == "continental")
    jammed_node = cont & (torque.jam_factor(hc) > 0.0)
    if np.array_equal(live_keys, node_keys):
        fids = node_fids
        jm = jammed_node
    else:
        order = np.argsort(live_keys)
        sorted_live = live_keys[order]
        pos_in_live = np.searchsorted(sorted_live, node_keys)
        valid = pos_in_live < len(sorted_live)
        matched = np.zeros(len(node_keys), dtype=bool)
        if np.any(valid):
            matched[valid] = sorted_live[pos_in_live[valid]] == node_keys[valid]
        if not np.any(matched):
            return {}
        fids = node_fids[matched]
        jm = jammed_node[order[pos_in_live[matched]]]
    pos = fids >= 0
    if not np.any(pos):
        return {}
    pf = fids[pos]
    pj = jm[pos]
    out: dict[int, bool] = {}
    for fid in np.unique(pf):
        sel = pf == fid
        out[int(fid)] = int(np.count_nonzero(pj[sel])) * 2 > int(np.count_nonzero(sel))
    return out


def _advance_jam_and_detach(
    world: ContactFrontsHost,
    front: ContactFront,
    is_jammed: bool,
    midpoint: np.ndarray,
    upper_normal: np.ndarray | None,
    t1: float,
    dt_years: float,
    ribbon_front_ids: set[int] | None,
) -> None:
    """Advance `jam_clock_years` / `last_jam_years`, detach in 3-D at `T_break(a)`, or expire after `T_dead`."""
    # `ribbon_pop` is pure: early return or non-detach branches leave `world.slab_ribbons` intact.
    rest, rows = slabs.ribbon_pop(world.slab_ribbons, front.front_id)
    if is_jammed:
        if not len(rows):
            # Empty ribbon never detaches or advances jam clock under jam.
            return
        if front.jam_clock_years <= 0.0 or math.isnan(front.jam_break_age_years):
            front.jam_break_age_years = slabs.ribbon_necking_age_years(rows)
        front.jam_clock_years += dt_years
        front.last_jam_years = t1
        if front.jam_clock_years >= slabs.jam_break_time_years(front.jam_break_age_years):
            world.slab_ribbons = rest
            world.slab_inventory = slabs.detach_ribbon_rows_3d(
                rows, world.slab_inventory, midpoint, upper_normal, t1, front.front_id,
                planet_radius_m=_world_radius_m(world),
            )
            _clear_attached_state(front)
            if ribbon_front_ids is not None:
                ribbon_front_ids.discard(front.front_id)
        return
    if front.jam_clock_years > 0.0 and not math.isnan(front.last_jam_years) and t1 - front.last_jam_years >= T_DEAD_YEARS:
        front.jam_clock_years = 0.0
        front.jam_break_age_years = math.nan
        front.last_jam_years = math.nan
    # Option B (#1273): suspend trench death while jam_clock_years > 0 (including paused state until
    # reset at last_jam + T_dead) to avoid premature death from brief jam flickering. Empty ribbons
    # still clear attached state once silent >= T_dead.
    if front.jam_clock_years <= 0.0:
        a = front.plate_ids[0]
        last_c = front.last_consumption_a_years if front.attached_side == a else front.last_consumption_b_years
        if not math.isnan(last_c) and t1 - last_c >= T_DEAD_YEARS:
            if len(rows):
                world.slab_ribbons = rest
                world.slab_inventory = slabs.detach_ribbon_rows_3d(
                    rows, world.slab_inventory, midpoint, upper_normal, t1, front.front_id,
                    planet_radius_m=_world_radius_m(world),
                )
            _clear_attached_state(front)
            if ribbon_front_ids is not None:
                ribbon_front_ids.discard(front.front_id)


def _commit_front_slab_tallies(
    world: ContactFrontsHost,
    front: ContactFront,
    step: SlabStep,
    plates_by_id: dict,
    t0: float,
    t1: float,
    dt_years: float,
    *,
    ribbon_front_ids: set[int] | None = None,
    jam_lookups: dict[int, dict[int, bool] | None] | None = None,
    inv_batches: list[slabs.SlabInventory],
) -> None:
    """Commit one active front's consumption tallies to `C`, ribbons, inventory, 660 km transfer, jam, and trench death."""
    a, b = front.plate_ids
    spatial_a = step.front_spatial_tallies.get((front.front_id, a))
    spatial_b = step.front_spatial_tallies.get((front.front_id, b))
    ta = _sum_spatial_tallies(spatial_a)
    tb = _sum_spatial_tallies(spatial_b)

    if front.attached_side < 0 and (ta is not None or tb is not None):
        front.attached_side = _choose_onset_side(front, ta, tb)
        if front.attached_side == a:
            front.onset_a_years = t1
        else:
            front.onset_b_years = t1

    # Compute the overriding plate's shallow/deep dip pair once using solve velocity and k_v.
    shallow_now_rad = math.nan
    deep_dip_now_rad = math.nan
    midpoint = np.array([1.0, 0.0, 0.0])
    upper_normal = front.normal
    if front.attached_side >= 0:
        over_is_cont, v_up_cm_per_yr, midpoint, upper_normal = _front_overriding_geometry(front, plates_by_id)
        k_v = float(getattr(world, "slab_dip_kv", 0.0))
        shallow_now_rad, deep_dip_now_rad = slabs.compute_dips_rad(over_is_cont, v_up_cm_per_yr, k_v=k_v)

    for side, tally, spatial in ((a, ta, spatial_a), (b, tb, spatial_b)):
        if tally is None:
            if side == front.attached_side:
                if side == a:
                    front.consumption_rate_a_m_per_yr = 0.0
                else:
                    front.consumption_rate_b_m_per_yr = 0.0
            continue
        if side == front.attached_side:
            dc = tally.area_m2 / max(front.length_m, 1.0)
            front.set_side_c(side, front.side_c(side) + dc)
            rate = dc / dt_years if dt_years > 0.0 else 0.0
            if side == a:
                front.last_consumption_a_years = t1
                front.consumption_rate_a_m_per_yr = rate
            else:
                front.last_consumption_b_years = t1
                front.consumption_rate_b_m_per_yr = rate
            plateau_m = tally.plateau_area_sum / tally.area_m2
            arc_m = tally.arc_area_sum / tally.area_m2
            dip_shallow_rad = (
                math.radians(slabs.DIP_FLAT_DEG) if plateau_m + arc_m > slabs.H_FLAT_M else shallow_now_rad
            )
            world.slab_ribbons = slabs.ribbon_add(
                world.slab_ribbons,
                front.front_id,
                t0,
                t1,
                tally.volume_m3,
                tally.area_m2,
                tally.mean_age(),
                tally.load_n,
                plateau_m,
                arc_m,
                down_dip_length_m=dc,
                dip_shallow_rad=dip_shallow_rad,
            )
            if ribbon_front_ids is not None:
                ribbon_front_ids.add(front.front_id)
            world.slab_ledger.routed_subduction_m3 += tally.volume_m3
            world.slab_ledger.routed_ribbon_m3 += tally.volume_m3
        else:
            # Book losing-side removals directly from their preserved per-HEALPix spatial sub-tallies.
            for cell in sorted(spatial):
                _book_inventory_tally(world, spatial[cell], t1, slabs.ORIGIN_OTHER_SIDE, front.front_id, inv_batches)

    # Freeze dip_deep_rad once a segment's top passes 125 km and transfer sub-660 km portions conservatively.
    has_rows = ribbon_front_ids is None or front.front_id in ribbon_front_ids
    if front.attached_side >= 0 and has_rows and len(world.slab_ribbons):
        rest, rows = slabs.ribbon_pop(world.slab_ribbons, front.front_id)
        if len(rows):
            kept, world.slab_inventory = slabs.freeze_dips_and_transfer_660(
                rows, world.slab_inventory, deep_dip_now_rad, midpoint, upper_normal, t1, front.front_id,
                planet_radius_m=_world_radius_m(world),
            )
            world.slab_ribbons = slabs.ribbon_append(rest, kept)
            if not len(kept) and ribbon_front_ids is not None:
                ribbon_front_ids.discard(front.front_id)

    # Persisted jam clock (T_break(a)) and trench death (T_dead) — 3-D segment detachments.
    # Populate jam_lookups lazily after onset assigns `attached_side` (#1273).
    if front.attached_side >= 0:
        is_jammed = False
        if front.boundary_class != "divergent" and jam_lookups is not None:
            pid = front.attached_side
            if pid not in jam_lookups:
                plate = plates_by_id.get(pid)
                jam_lookups[pid] = _build_plate_jam_lookup(plate, step) if plate is not None else None
            lookup = jam_lookups.get(pid)
            if lookup:
                is_jammed = bool(lookup.get(front.front_id, False))
        _advance_jam_and_detach(world, front, is_jammed, midpoint, upper_normal, t1, dt_years, ribbon_front_ids)


def commit_deform_pass(world: ContactFrontsHost, dt_years: float) -> None:
    """Advance active front ages, book passive slab tallies unconditionally, and clear `slab_step`."""
    step: SlabStep | None = getattr(world, "slab_step", None)
    if step is None:
        return
    t0 = world.elapsed_years
    t1 = t0 + dt_years
    plates_by_id = {p.plate_id: p for p in world.plates}

    inv_batches: list[slabs.SlabInventory] = [world.slab_inventory] if len(world.slab_inventory) else []
    for cell in sorted(step.unfronted_tallies):
        _book_inventory_tally(world, step.unfronted_tallies[cell], t1, slabs.ORIGIN_UNFRONTED, -1, inv_batches)
    for fid, cell in sorted(step.continental_tallies):
        _book_inventory_tally(
            world, step.continental_tallies[(fid, cell)], t1, slabs.ORIGIN_CONTINENTAL, fid, inv_batches
        )

    ribbon_front_ids = set(np.unique(world.slab_ribbons.front_id).tolist()) if len(world.slab_ribbons) else set()
    jam_lookups: dict[int, dict[int, bool] | None] = {}
    front_inv_batches: list[slabs.SlabInventory] = []
    # Keep `world.slab_inventory` empty during the loop so per-front detaches/transfers don't copy history;
    # always restore in `finally` so an exception never strands booked inventory (#1273).
    world.slab_inventory = slabs.SlabInventory()
    try:
        for front in world.contact_fronts:
            if not math.isnan(front.inactive_since_years):
                continue
            front.contact_age_years += dt_years
            _commit_front_slab_tallies(
                world, front, step, plates_by_id, t0, t1, dt_years,
                ribbon_front_ids=ribbon_front_ids,
                jam_lookups=jam_lookups,
                inv_batches=front_inv_batches,
            )
            if len(world.slab_inventory):
                front_inv_batches.append(world.slab_inventory)
                world.slab_inventory = slabs.SlabInventory()
    finally:
        if len(world.slab_inventory):
            front_inv_batches.append(world.slab_inventory)
        world.slab_inventory = slabs.inventory_concat(inv_batches + front_inv_batches)

    world.slab_inventory = slabs.advance_inventory(
        world.slab_inventory, world.slab_ledger, t1, dt_years, planet_radius_m=_world_radius_m(world),
    )
    if getattr(world, "debug_diagnostics", False):
        res = slabs.ledger_residual(world.slab_ribbons, world.slab_inventory, world.slab_ledger)
        assert slabs.ledger_closes(world.slab_ribbons, world.slab_inventory, world.slab_ledger), (
            f"SlabLedger failed to close at t={t1}: rel_residual={res:.3e}"
        )

    world.slab_step = None


# --- Topology re-homing ----------------------------------------------------------------------


def topology_context(
    world: ContactFrontsHost, frames_before: dict[int, np.ndarray], lineage: list[tuple[int, int]]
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
    nonempty = [(idx, pts) for idx, (_, pts) in enumerate(others) if len(pts)]
    if not nonempty:
        return [np.zeros(len(pts), dtype=int) for _, pts in parts]
    trees = [(idx, cKDTree(pts)) for idx, pts in nonempty]
    out: list[np.ndarray] = []
    for _, pts in parts:
        if not len(pts):
            out.append(np.zeros(0, dtype=int))
        else:
            best = np.argmin(np.stack([tree.query(pts)[0] for _, tree in trees]), axis=0)
            out.append(np.array([trees[k][0] for k in best], dtype=int))
    return out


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
    world: ContactFrontsHost,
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
    stats: dict | None = None,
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
        if front.polarity is not None:
            target.polarity = clone_polarity(front.polarity, parent_id=front.front_id)
            _inc_stat(stats, "fronts_split_topology")
    target.plate_ids = (lo, hi)
    target.side_a_points = pts_lo
    target.side_b_points = pts_hi
    if reuse_front:
        target.normal = -front.normal if swapped else front.normal
        target.length_m = front.length_m * share
    if target.polarity is not None:
        target.polarity.lower_plate_id = int(pid_a if target.polarity.lower_plate_id == a else pid_b)
    if front.attached_side >= 0:
        target.attached_side = pid_a if front.attached_side == a else pid_b
    if swapped:
        _swap_side_fields(target, front)
    if len(orig_rows):
        scaled = slabs.ribbon_scaled(orig_rows, share, front_id=target.front_id)
        world.slab_ribbons = slabs.ribbon_append(world.slab_ribbons, scaled)
    solve_cache = getattr(world, "slab_solve_cache", None)
    if solve_cache is not None and target.attached_side >= 0 and front.front_id in solve_cache:
        entry = solve_cache[front.front_id]
        solve_cache[target.front_id] = slabs.FrontSolveValues(target.attached_side, entry.f_line_n_per_m, entry.l_bar_m)
    return target


def _rehome_empty_side(
    desc: list[int],
    other_parts: list[tuple[int, np.ndarray]],
    live: dict,
    tol: float,
) -> list[tuple[int, np.ndarray]]:
    """Assign an empty front side across descendant plates nearest the populated opponent side."""
    if not desc:
        return []
    non_empty = [pts for _, pts in other_parts if len(pts)]
    if len(desc) == 1 or not non_empty:
        return [(desc[0], np.zeros((0, 3)))]
    other_tree = cKDTree(np.concatenate(non_empty))
    near_desc = []
    best_pid, best_dist = desc[0], math.inf
    for d_pid in desc:
        d_pts, _ = live[d_pid].all_points_and_elevation()
        if not len(d_pts):
            continue
        min_d = float(np.min(other_tree.query(d_pts)[0]))
        if min_d <= tol:
            near_desc.append(d_pid)
        if min_d < best_dist:
            best_pid, best_dist = d_pid, min_d
    return [(d_pid, np.zeros((0, 3))) for d_pid in (near_desc if near_desc else [best_pid])]


def rehome_topology(
    world: ContactFrontsHost,
    frames_before: dict[int, np.ndarray],
    lineage: list[tuple[int, int]],
    stats: dict | None = None,
) -> None:
    """Re-home `world.contact_fronts` across plate merges, removals, defragmentation and splits."""
    if not world.contact_fronts:
        return
    if stats is None:
        stats = getattr(world, "collision_polarity_stats", None)
    live, children, tol = topology_context(world, frames_before, lineage)
    now_years = world.elapsed_years
    kept: list[ContactFront] = []

    changed_cache: dict[int, bool] = {}

    def _is_changed(pid: int) -> bool:
        val = changed_cache.get(pid)
        if val is None:
            val = plate_changed(pid, live, children, frames_before)
            changed_cache[pid] = val
        return val

    for front in world.contact_fronts:
        a, b = front.plate_ids
        if not _is_changed(a) and not _is_changed(b):
            kept.append(front)
            continue

        parts: dict[int, list[tuple[int, np.ndarray]]] = {}
        orig_empty = {a: len(front.side_a_points) == 0, b: len(front.side_b_points) == 0}
        for side, local in ((a, front.side_a_points), (b, front.side_b_points)):
            if not _is_changed(side):
                parts[side] = [(side, geometry.to_world(live[side].frame, local))]
            elif not orig_empty[side]:
                wxyz, own = topology_owners(side, local, frames_before, children, live, tol)
                parts[side] = [(int(pid), wxyz[own == pid]) for pid in np.unique(own[own >= 0])]

        for side in (a, b):
            if side not in parts:
                other = b if side == a else a
                parts[side] = _rehome_empty_side(_descendants(side, children, live), parts.get(other, ()), live, tol)

        if not parts[a] or not parts[b]:
            if front.polarity is not None:
                _inc_stat(stats, "fronts_dropped_topology")
            pos = _detach_front_midpoint(front, frames_before)
            world.slab_ribbons, world.slab_inventory = slabs.detach_ribbon(
                world.slab_ribbons, world.slab_inventory, front.front_id, pos, now_years,
                upper_normal=_front_upper_normal(front), planet_radius_m=_world_radius_m(world),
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
                if front.polarity is not None:
                    _inc_stat(stats, "fronts_fused")
                fused_weight += max(npts, 1)
                continue
            valid_pieces.append((npts, pid_a, pid_b, pa, pb))

        min_nodes = FRONT_MIN_NODES if front.polarity is not None else MIN_CHUNK_NODES
        valid_pieces.sort(key=lambda pc: (-pc[0], pc[1], pc[2]))
        valid_pieces = valid_pieces[:1] + [pc for pc in valid_pieces[1:] if pc[0] >= min_nodes]
        if not valid_pieces:
            pos = _detach_front_midpoint(front, frames_before)
            world.slab_ribbons, world.slab_inventory = slabs.detach_ribbon(
                world.slab_ribbons, world.slab_inventory, front.front_id, pos, now_years,
                upper_normal=_front_upper_normal(front), planet_radius_m=_world_radius_m(world),
            )
            continue

        total_weight = fused_weight + sum(max(pc[0], 1) for pc in valid_pieces)
        world.slab_ribbons, orig_rows = slabs.ribbon_pop(world.slab_ribbons, front.front_id)
        if fused_weight > 0 and len(orig_rows):
            pos = _detach_front_midpoint(front, frames_before)
            fused_rows = slabs.ribbon_scaled(orig_rows, fused_weight / total_weight)
            world.slab_inventory = slabs.detach_ribbon_rows_3d(
                fused_rows, world.slab_inventory, pos, _front_upper_normal(front), now_years, front.front_id,
                planet_radius_m=_world_radius_m(world),
            )

        pieces_out: list[ContactFront] = []
        for n in range(len(valid_pieces) - 1, -1, -1):
            npts, pid_a, pid_b, pa, pb = valid_pieces[n]
            share = max(npts, 1) / total_weight
            pieces_out.append(
                _make_rehomed_piece(world, front, live, a, pid_a, pid_b, pa, pb, share, orig_rows, n == 0, stats)
            )
        kept.extend(reversed(pieces_out))

    world.contact_fronts = kept


def _populate_front_fields(
    active_by_id: dict[int, ContactFront],
    pid: int,
    inputs,
    fids: np.ndarray,
    *,
    in_band: np.ndarray | None = None,
) -> None:
    """Populate `front_id`, tangent-projected `front_normal`, in-band normalized `front_length_m`,
    and `front_neighbor_plate_id` on `inputs` from per-node front assignments `fids`.

    When `in_band` is supplied, only `(fids >= 0) & in_band` nodes share `front.length_m` so out-of-reach
    deep contested nodes inherit `front_id` and `front_normal` without diluting in-band length loads.
    """
    n = len(inputs.own_points)
    front_id = np.full(n, -1, dtype=np.int64)
    front_normal = np.zeros((n, 3), dtype=np.float64)
    front_length_m = np.full(n, np.nan, dtype=np.float64)
    front_neighbor = np.full(n, -1, dtype=np.int64)

    pos_idx = np.flatnonzero(fids >= 0)
    if len(pos_idx):
        fid_pos = fids[pos_idx]
        uniq_fids, inverse = np.unique(fid_pos, return_inverse=True)
        in_band_mask = np.ones(n, dtype=bool) if in_band is None else np.asarray(in_band, dtype=bool)
        band_pos = in_band_mask[pos_idx]
        band_counts = np.bincount(inverse[band_pos], minlength=len(uniq_fids))

        k = len(uniq_fids)
        opp_arr = np.full(k, -1, dtype=np.int64)
        len_arr = np.full(k, np.nan, dtype=np.float64)
        raw_arr = np.zeros((k, 3), dtype=np.float64)
        valid_group = np.ones(k, dtype=bool)
        for idx_g, fid in enumerate(uniq_fids):
            front = active_by_id.get(int(fid))
            if front is None:
                valid_group[idx_g] = False
                continue
            opp_arr[idx_g] = front.plate_ids[1] if front.plate_ids[0] == pid else front.plate_ids[0]
            if band_counts[idx_g] > 0:
                len_arr[idx_g] = front.length_m / float(band_counts[idx_g])
            raw_arr[idx_g] = front.normal if pid == front.plate_ids[0] else -front.normal
        keep = valid_group[inverse]
        if np.any(keep):
            kept_idx = pos_idx[keep]
            inv = inverse[keep]
            raw = raw_arr[inv]
            pts = inputs.own_points[kept_idx]
            tangent = raw - np.sum(raw * pts, axis=1, keepdims=True) * pts
            norms = np.linalg.norm(tangent, axis=1, keepdims=True)
            front_normal[kept_idx] = np.divide(tangent, norms, out=np.zeros_like(tangent), where=norms > 1e-12)
            front_id[kept_idx] = fid_pos[keep]
            front_neighbor[kept_idx] = opp_arr[inv]
            len_keep = keep & band_pos
            if np.any(len_keep):
                front_length_m[pos_idx[len_keep]] = len_arr[inverse[len_keep]]

    inputs.front_id = front_id
    inputs.front_normal = front_normal
    inputs.front_length_m = front_length_m
    inputs.front_neighbor_plate_id = front_neighbor
    inputs._front_by_id = active_by_id


def _spatial_front_ids(
    plate,
    inputs,
    active: list[ContactFront],
    spacing_rad: float,
    reach: float,
    *,
    mask: np.ndarray | None = None,
) -> np.ndarray:
    """Match band nodes to active `ContactFront`s with one batched `cKDTree` per opponent plate."""
    pid = plate.plate_id
    fids = np.full(len(inputs.own_points), -1, dtype=np.int64)
    in_band = (inputs.dist_to_neighbor <= reach) & (inputs.neighbor_plate_id >= 0)
    if mask is not None:
        in_band &= mask
    band_idx = np.flatnonzero(in_band)
    if not len(band_idx):
        return fids

    by_opp: dict[int, list[tuple[int, np.ndarray]]] = defaultdict(list)
    for front in active:
        opp = front.plate_ids[1] if front.plate_ids[0] == pid else front.plate_ids[0]
        local_pts = front.side_a_points if front.plate_ids[0] == pid else front.side_b_points
        if len(local_pts):
            by_opp[opp].append((front.front_id, local_pts))
    if not by_opp:
        return fids

    match_tol = max(MATCH_SPACINGS * spacing_rad, reach)
    band_opp = inputs.neighbor_plate_id[band_idx]
    for opp in np.unique(band_opp):
        entries = by_opp.get(int(opp))
        if not entries:
            continue
        opp_idx = band_idx[band_opp == opp]
        if len(entries) == 1:
            fid, local_pts = entries[0]
            pts_w = geometry.to_world(plate.frame, local_pts)
            dists, _ = cKDTree(pts_w).query(inputs.own_points[opp_idx], distance_upper_bound=match_tol)
            fids[opp_idx[np.isfinite(dists)]] = fid
        else:
            local_all = np.concatenate([pts for _, pts in entries])
            owner_fid = np.concatenate([np.full(len(pts), fid, dtype=np.int64) for fid, pts in entries])
            pts_w = geometry.to_world(plate.frame, local_all)
            dists, nearest = cKDTree(pts_w).query(inputs.own_points[opp_idx], distance_upper_bound=match_tol)
            ok = np.isfinite(dists)
            fids[opp_idx[ok]] = owner_fid[nearest[ok]]
    return fids


def attach_fronts_to_inputs(
    world: ContactFrontsHost | None,
    plate,
    inputs,
    *,
    reach_rad: float | None = None,
    skip_solve_cache_fallback: bool = False,
) -> None:
    """Attach active `ContactFront` ids, tangent-projected outward normals, and in-band normalized
    per-node lengths (`sum == front.length_m`) onto `BoundaryForceInputs`."""
    if world is None:
        return
    inputs.own_plate_id = plate.plate_id
    inputs.slab_pull_enabled = bool(getattr(world, "slab_pull_enabled", False))
    inputs.slab_couplings_enabled = bool(getattr(world, "slab_couplings_enabled", False))
    inputs.slab_drag_scale = float(getattr(world, "slab_drag_scale", 1.0))
    inputs.slab_pull_closing_gate = str(getattr(world, "slab_pull_closing_gate", "jam"))
    if inputs.slab_pull_enabled or inputs.slab_couplings_enabled:
        ribbons = getattr(world, "slab_ribbons", None)
        inputs._ribbon_front_ids = (
            frozenset(int(fid) for fid in np.unique(ribbons.front_id))
            if ribbons is not None and len(ribbons)
            else frozenset()
        )
    else:
        inputs._ribbon_front_ids = None
    if not getattr(world, "contact_fronts", None) or len(inputs.own_points) == 0:
        return
    pid = plate.plate_id
    active = [f for f in world.contact_fronts if math.isnan(f.inactive_since_years) and pid in f.plate_ids]
    if not active:
        return
    active_by_id = {f.front_id: f for f in active}
    spacing_rad = line_spacing_rad(world.node_density)
    reach = torque.BOUNDARY_FORCE_REACH_MULTIPLIER * spacing_rad if reach_rad is None else reach_rad
    in_band = (inputs.dist_to_neighbor <= reach) & (inputs.neighbor_plate_id >= 0)
    step = getattr(world, "slab_step", None)
    if step is not None and pid in step.node_keys and np.array_equal(step.node_keys[pid], plate.cell_keys):
        fids = step.node_front_id[pid].copy()
        cached_pos = np.flatnonzero(fids >= 0)
        if len(cached_pos):
            opp_by_fid = {f.front_id: (f.plate_ids[1] if f.plate_ids[0] == pid else f.plate_ids[0]) for f in active}
            cached_fids = fids[cached_pos]
            expected_opp = np.array([opp_by_fid.get(int(fid), -1) for fid in cached_fids], dtype=np.int64)
            mismatch = (expected_opp < 0) | (expected_opp != inputs.neighbor_plate_id[cached_pos])
            if np.any(mismatch):
                bad_idx = cached_pos[mismatch]
                fids[bad_idx] = -1
                rematch = np.zeros(len(fids), dtype=bool)
                rematch[bad_idx] = True
                rematch &= in_band
                if np.any(rematch):
                    rematched = _spatial_front_ids(plate, inputs, active, spacing_rad, reach, mask=rematch)
                    fids[rematch] = rematched[rematch]
    else:
        fids = _spatial_front_ids(plate, inputs, active, spacing_rad, reach)
    inputs._front_reach_rad = reach
    _populate_front_fields(active_by_id, pid, inputs, fids, in_band=in_band)
    if inputs.slab_pull_enabled:
        solve_cache = getattr(world, "slab_solve_cache", None)
        inputs.slab_solve_cache = (
            solve_cache
            if solve_cache is not None
            else (
                None
                if skip_solve_cache_fallback
                else slabs.front_solve_values_for_plate(world, plate, active, reach_rad=reach)
            )
        )


def assign_contested_to_inputs(plate, inputs, contested: np.ndarray, *, reach_rad: float | None = None) -> None:
    """Propagate deep unfronted `contested` nodes on `inputs` to nearest same-opponent band front."""
    if inputs.front_id is None or inputs.front_neighbor_plate_id is None or not getattr(inputs, "_front_by_id", None):
        return
    if not np.any(contested & (inputs.front_id < 0)):
        return
    reach = getattr(inputs, "_front_reach_rad", None) if reach_rad is None else reach_rad
    in_band = None if reach is None else ((inputs.dist_to_neighbor <= reach) & (inputs.neighbor_plate_id >= 0))
    updated = _assign_contested_nodes(
        contested,
        inputs.front_id,
        inputs.own_points,
        inputs.neighbor_plate_id,
        inputs.front_neighbor_plate_id,
    )
    if not np.array_equal(updated, inputs.front_id):
        _populate_front_fields(inputs._front_by_id, plate.plate_id, inputs, updated, in_band=in_band)
