"""Offline slab and persistent-boundary scorer for RFC 0023's diagnosis gates (#1173).

Builds fronts offline with #1170's construction from each sampled step's pre-rotation solve geometry, so every arm
(A0 control and Phases 1-3 treatments alike) is judged by one yardstick. In the run it scores, `torque.SOLVE_CAPTURE`
records each plate's boundary band, line weights (`boundary_node_length_m`) and applied pull forces from the actual
solve, and a tap on `quad_tectonics._retreat` records each step's removed cells with their world positions, areas,
oceanic flags, mantle-lithosphere volumes and subducted vs donor dispositions.

Subcommands:
    flow-rms  Measure G0's fixed physical constants (RMS of today's x1 and x4 random surface mantle flow in cm/yr on
              the nside=16 HEALPix grid across the 20 development seeds):
              backend/.venv/bin/python bin/debug/slab_scorer.py flow-rms \\
                  --seeds-file analysis/issue958/development-seeds.json --out analysis/rfc0023/flow-rms.json

    run       Step one seed plates-only and write its compact per-seed score JSON:
              backend/.venv/bin/python bin/debug/slab_scorer.py run --settings analysis/issue1170/settings.json \\
                  --setting flow4-brake0.5 --seed 591453549 --years 200 --step-myr 1 \\
                  --pb2002-steps ~/mantle-bloom-captures/rfc0023/pb2002/PB2002_steps.dat.txt \\
                  --out ~/mantle-bloom-captures/rfc0023/a0/591453549.json

    queue     Run a seed list sequentially (one process per seed, skipping existing outputs so interrupted runs resume):
              backend/.venv/bin/python bin/debug/slab_scorer.py queue --settings analysis/issue1170/settings.json \\
                  --setting flow4-brake0.5 --seeds-file analysis/issue958/development-seeds.json --years 200 \\
                  --pb2002-steps ~/mantle-bloom-captures/rfc0023/pb2002/PB2002_steps.dat.txt \\
                  --out ~/mantle-bloom-captures/rfc0023/a0

    summarize Aggregate per-seed score JSONs into cohort medians (and optional P1 regression validation):
              backend/.venv/bin/python bin/debug/slab_scorer.py summarize \\
                  --runs ~/mantle-bloom-captures/rfc0023/a0 --flow-rms analysis/rfc0023/flow-rms.json \\
                  --p1 analysis/issue1170/trench-persistence.json --out analysis/rfc0023/g0-baseline.json
"""

from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
import time
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path[:0] = [str(HERE), str(REPO / "backend")]

RADIUS_M = 6_371_000.0
CHUNK_M = 1_250_000.0
LINK_SPACINGS = 2.5
MIN_CHUNK_NODES = 4
MIN_ASPECT = 1.2
MATCH_SPACINGS = 1.5
MATCH_CAP_M = 625_000.0
TOTAL_INHERIT_MIN = 0.50
TOP_INHERIT_MIN = 0.35
EPISODE_GAP_MYR = 3.0
ESTABLISHED_SLAB_C_M = 150_000.0  # RFC 0023 established-slab age: consumption that counts as self-sustaining
SMEAR_WINDOW_MYR = 10.0
SAMPLE_MYR = (50.0, 100.0, 150.0, 200.0)
P1_MATCH_BINS = 2.5
P1_GAP_STEPS = 3
HELDOUT_0023 = REPO / "analysis/rfc0023/heldout-seeds.json"
FULLSTEP_SEED_0023 = 1208867245
LARGE_PLATE_MIN_SR = 0.25
SCRAMBLE_STREAM_TAG = 902301


# --- Geometry and interval algebra -----------------------------------------------------------------------------------


def merge_intervals(intervals: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Coalesce overlapping or touching `[lo, hi]` intervals along a 1-D front axis."""
    clean = sorted((float(lo), float(hi)) for lo, hi in intervals if hi > lo)
    if not clean:
        return []
    merged = [clean[0]]
    for lo, hi in clean[1:]:
        prev_lo, prev_hi = merged[-1]
        if lo <= prev_hi + 1e-12:
            merged[-1] = (prev_lo, max(prev_hi, hi))
        else:
            merged.append((lo, hi))
    return merged


def intervals_length(intervals: list[tuple[float, float]]) -> float:
    return float(sum(hi - lo for lo, hi in merge_intervals(intervals)))


def intersect_intervals(a: list[tuple[float, float]], b: list[tuple[float, float]]) -> list[tuple[float, float]]:
    ma, mb = merge_intervals(a), merge_intervals(b)
    out: list[tuple[float, float]] = []
    i = j = 0
    while i < len(ma) and j < len(mb):
        lo = max(ma[i][0], mb[j][0])
        hi = min(ma[i][1], mb[j][1])
        if hi > lo:
            out.append((lo, hi))
        if ma[i][1] < mb[j][1]:
            i += 1
        else:
            j += 1
    return out


def project_side_intervals(
    along_m: np.ndarray,
    weights_m: np.ndarray,
    active: np.ndarray,
    front_len_m: float,
) -> list[tuple[float, float]]:
    """Map one side's active nodes onto `[0, front_len_m]` as boundary-length intervals.

    Several band rows can share one front location (and `boundary_node_length_m` already split `ds` across them).
    Active intervals are centred on each node's projected coordinate, clipped to `[0, front_len_m]`; when multiple
    active rows sit at nearly the same coordinate, coalescing overlaps could lose their shared `ds` sum if they were
    centred identically, so coincident active nodes within `1e-6` m are packed edge-to-edge around their centroid first.
    """
    sel = np.asarray(active, dtype=bool) & (np.asarray(weights_m, dtype=float) > 0.0)
    if not np.any(sel) or front_len_m <= 0.0:
        return []
    pos = np.asarray(along_m, dtype=float)[sel]
    w = np.asarray(weights_m, dtype=float)[sel]
    order = np.argsort(pos)
    pos, w = pos[order], w[order]
    intervals: list[tuple[float, float]] = []
    k = 0
    while k < len(pos):
        end = k + 1
        while end < len(pos) and pos[end] - pos[k] <= 1e-3:
            end += 1
        total_w = float(w[k:end].sum())
        mid = float(pos[k:end].mean())
        lo, hi = mid - 0.5 * total_w, mid + 0.5 * total_w
        if lo < 0.0:
            lo, hi = 0.0, min(front_len_m, hi - lo)
        elif hi > front_len_m:
            lo, hi = max(0.0, lo - (hi - front_len_m)), front_len_m
        if hi > lo:
            intervals.append((lo, hi))
        k = end
    return merge_intervals(intervals)


def front_pull_shares(fronts: list[dict]) -> dict[str, float]:
    """Compute S1, two-sided share and total front length from per-front side projections."""
    total_len = 0.0
    union_len = 0.0
    inter_len = 0.0
    for f in fronts:
        L = float(f["length_m"])
        if L <= 0.0:
            continue
        ia = project_side_intervals(f["along_a_m"], f["weight_a_m"], f["pull_a"], L)
        ib = project_side_intervals(f["along_b_m"], f["weight_b_m"], f["pull_b"], L)
        u = intervals_length(ia + ib)
        it = intervals_length(intersect_intervals(ia, ib))
        total_len += L
        union_len += min(u, L)
        inter_len += min(it, L)
    return {
        "total_front_length_m": total_len,
        "pull_union_length_m": union_len,
        "pull_intersection_length_m": inter_len,
        "s1_pulling_share_once": union_len / total_len if total_len > 0.0 else float("nan"),
        "two_sided_share": inter_len / union_len if union_len > 0.0 else 0.0,
    }


def _connected_labels(pts: np.ndarray, link_rad: float) -> np.ndarray:
    n = len(pts)
    if n < 2:
        return np.zeros(n, dtype=int)
    pairs = cKDTree(pts).query_pairs(link_rad, output_type="ndarray")
    graph = coo_matrix((np.ones(len(pairs)), (pairs[:, 0], pairs[:, 1])), shape=(n, n)) if len(pairs) else coo_matrix((n, n))
    return connected_components(graph, directed=False)[1]


def _tangent_normal(pts: np.ndarray, a_pts: np.ndarray, b_pts: np.ndarray) -> tuple[np.ndarray, np.ndarray, float]:
    centre = pts.mean(axis=0)
    norm = float(np.linalg.norm(centre))
    up = centre / (norm if norm > 1e-12 else 1.0)
    flat = pts - np.outer(pts @ up, up)
    flat -= flat.mean(axis=0)
    vals, vecs = np.linalg.eigh(flat.T @ flat)
    tangent = vecs[:, -1]
    tangent -= up * float(tangent @ up)
    t_norm = float(np.linalg.norm(tangent))
    if t_norm <= 1e-12:
        return np.zeros(3), np.zeros(3), 0.0
    tangent /= t_norm
    normal = np.cross(up, tangent)
    if float((b_pts.mean(axis=0) - a_pts.mean(axis=0)) @ normal) < 0.0:
        normal = -normal
    aspect = float(np.sqrt(max(vals[-1], 0.0) / max(float(vals[-2]), 1e-30)))
    return tangent, normal, aspect


def _chunk_stretch(
    pts: np.ndarray,
    owner: np.ndarray,
    row_idx: np.ndarray,
    lo: int,
    hi: int,
    spacing_rad: float,
    chunk_m: float,
) -> tuple[list[dict], dict[str, int]]:
    """Bucket a connected stretch along its principal axis, split each bucket into connected components (so U-turns do
    not fold two walls into one chunk), and fit each valid chunk's tangent, normal and projected coordinates."""
    dropped = {"too_few_nodes": 0, "one_sided": 0, "no_clear_direction": 0}
    centre = pts.mean(axis=0)
    up = centre / max(float(np.linalg.norm(centre)), 1e-12)
    flat = pts - np.outer(pts @ up, up)
    flat_c = flat - flat.mean(axis=0)
    _, vecs = np.linalg.eigh(flat_c.T @ flat_c)
    along = flat_c @ vecs[:, -1]
    chunk_rad = chunk_m / RADIUS_M
    nchunk = max(1, int(round(float(along.max() - along.min()) / chunk_rad)))
    edges = np.linspace(float(along.min()), float(along.max()) + 1e-12, nchunk + 1)
    bucket = np.clip(np.searchsorted(edges, along, side="right") - 1, 0, nchunk - 1)
    chunks: list[dict] = []
    for c in range(nchunk):
        in_b = np.flatnonzero(bucket == c)
        if not len(in_b):
            continue
        sub_labels = _connected_labels(pts[in_b], LINK_SPACINGS * spacing_rad)
        for sl in np.unique(sub_labels):
            m = in_b[sub_labels == sl]
            ma, mb = m[owner[m] == lo], m[owner[m] == hi]
            if len(m) < MIN_CHUNK_NODES:
                dropped["too_few_nodes"] += len(m)
                continue
            if not len(ma) or not len(mb):
                dropped["one_sided"] += len(m)
                continue
            tangent, normal, aspect = _tangent_normal(pts[m], pts[ma], pts[mb])
            if aspect < MIN_ASPECT:
                dropped["no_clear_direction"] += len(m)
                continue
            mid = pts[m].mean(axis=0)
            mid /= max(float(np.linalg.norm(mid)), 1e-12)
            proj = (pts[m] - mid) @ tangent
            p_min = float(proj.min()) - 0.5 * spacing_rad
            length_m = (float(proj.max() - proj.min()) + spacing_rad) * RADIUS_M
            along_m = np.clip((proj - p_min) * RADIUS_M, 0.0, length_m)
            is_a = owner[m] == lo
            chunks.append({
                "plates": (lo, hi),
                "midpoint": mid,
                "tangent": tangent,
                "normal": normal,
                "origin": mid + p_min * tangent,
                "length_m": length_m,
                "aspect": aspect,
                "pts": pts[m],
                "owner": owner[m],
                "rows_a": row_idx[m[is_a]],
                "rows_b": row_idx[m[~is_a]],
                "along_a_m": along_m[is_a],
                "along_b_m": along_m[~is_a],
            })
    return chunks, dropped


def build_offline_fronts(
    captures: list[dict],
    spacing_rad: float,
    chunk_m: float = CHUNK_M,
    initial_front_keys: set[tuple[int, int, int]] | None = None,
) -> dict:
    """Build offline fronts from `torque.SOLVE_CAPTURE` records for one step."""
    by_plate = {int(c["plate_id"]): c for c in captures}
    pairs: dict[tuple[int, int], list[tuple[int, np.ndarray, np.ndarray]]] = defaultdict(list)
    for pid, cap in sorted(by_plate.items()):
        nbr = cap["neighbour"]
        for other in np.unique(nbr):
            other_id = int(other)
            if other_id < 0 or other_id not in by_plate:
                continue
            rows = np.flatnonzero(nbr == other_id)
            key = (min(pid, other_id), max(pid, other_id))
            pairs[key].append((pid, rows, cap["points"][rows]))
    fronts: list[dict] = []
    dropped_total = {"too_few_nodes": 0, "one_sided": 0, "no_clear_direction": 0}
    covered_weight_m = 0.0
    total_band_weight_m = sum(float(c["length_m"].sum()) for c in captures)
    covered_nodes = 0
    total_band_nodes = sum(len(c["length_m"]) for c in captures)
    for (lo, hi), sides in sorted(pairs.items()):
        pts = np.concatenate([s[2] for s in sides])
        owner = np.concatenate([np.full(len(s[1]), s[0], dtype=np.int64) for s in sides])
        row_idx = np.concatenate([s[1] for s in sides])
        labels = _connected_labels(pts, LINK_SPACINGS * spacing_rad)
        for lab in np.unique(labels):
            sel = labels == lab
            chunks, dropped = _chunk_stretch(pts[sel], owner[sel], row_idx[sel], lo, hi, spacing_rad, chunk_m)
            for k, v in dropped.items():
                dropped_total[k] += v
            for ch in chunks:
                ca, cb = by_plate[lo], by_plate[hi]
                ra, rb = ch["rows_a"], ch["rows_b"]
                ds_m = spacing_rad * RADIUS_M
                # Interval projection uses each node's grid spacing `ds_m` (overlapping band rows coalesce via
                # `merge_intervals`), whereas `covered_weight_m` and `S1w` use `boundary_node_length_m`.
                ch["weight_a_m"] = np.full(len(ra), ds_m)
                ch["weight_b_m"] = np.full(len(rb), ds_m)
                ch["pull_a_n"] = ca["pull_n"][ra]
                ch["pull_b_n"] = cb["pull_n"][rb]
                ch["pull_a"] = ch["pull_a_n"] > 0.0
                ch["pull_b"] = ch["pull_b_n"] > 0.0
                ch["initial_seeded"] = False if initial_front_keys is None else ((lo, hi, len(fronts)) in initial_front_keys)
                covered_weight_m += float(ca["length_m"][ra].sum() + cb["length_m"][rb].sum())
                covered_nodes += len(ra) + len(rb)
                fronts.append(ch)
    return {
        "fronts": fronts,
        "dropped": dropped_total,
        "band_nodes": total_band_nodes,
        "covered_nodes": covered_nodes,
        "band_weight_m": total_band_weight_m,
        "covered_weight_m": covered_weight_m,
        "uncovered_perimeter_share": (
            max(0.0, 1.0 - covered_weight_m / total_band_weight_m) if total_band_weight_m > 0.0 else 0.0
        ),
    }


# --- Offline front tracker, consumption episodes and smearing watch --------------------------------------------------


@dataclass
class TrackedFront:
    track_id: int
    plates: tuple[int, int]
    pts: np.ndarray
    midpoint: np.ndarray
    tangent: np.ndarray
    normal: np.ndarray
    origin: np.ndarray
    length_m: float
    from_initial_slab: bool = False
    episode_onset_myr: float | None = None
    last_consumed_myr: float | None = None
    attached_side: int | None = None  # plate_id of first consuming side in current episode (offline proxy when model has none)
    model_attached: bool = False
    consumption_events: list[tuple[float, np.ndarray]] = field(default_factory=list)  # (myr, world_xyz[k, 3])


class OfflineFrontTracker:
    """Tracks offline-built fronts across steps, maintaining consumption episodes (3 Myr gap allowance), longest-parent
    merge inheritance, initial-slab lineage, smearing-watch history and non-attached consumption."""

    def __init__(self, spacing_rad: float, episode_gap_myr: float = EPISODE_GAP_MYR, chunk_m: float = CHUNK_M) -> None:
        self.spacing_rad = spacing_rad
        self.episode_gap_myr = episode_gap_myr
        self.chunk_m = chunk_m
        self.next_id = 0
        self.live: dict[int, TrackedFront] = {}

    def _match_chunks(self, chunks: list[dict], max_shift_rad: float) -> tuple[dict[int, int], dict[int, list[int]]]:
        """Return `(chunk_idx -> inherited_track_id, chunk_idx -> same-pair overlapping parent_ids)`."""
        if not self.live or not chunks:
            return {}, {}
        by_pair: dict[tuple[int, int], list[TrackedFront]] = defaultdict(list)
        for tf in self.live.values():
            if len(tf.pts):
                by_pair[tf.plates].append(tf)
        if not by_pair:
            return {}, {}
        pair_trees = {
            pair: (
                cKDTree(np.concatenate([tf.pts for tf in tfs])),
                np.concatenate([np.full(len(tf.pts), tf.track_id, dtype=np.int64) for tf in tfs]),
            )
            for pair, tfs in by_pair.items()
        }
        match_rad = min(max(MATCH_SPACINGS * self.spacing_rad, max_shift_rad), MATCH_CAP_M / RADIUS_M)
        claims: dict[int, list[tuple[int, float, int]]] = defaultdict(list)
        parents_of: dict[int, list[int]] = {}
        for ci, ch in enumerate(chunks):
            entry = pair_trees.get(ch["plates"])
            if entry is None:
                continue
            tree, prev_tids = entry
            d, idx = tree.query(ch["pts"], distance_upper_bound=match_rad)
            hit = np.isfinite(d)
            total_share = float(np.mean(hit)) if len(hit) else 0.0
            if total_share < TOTAL_INHERIT_MIN:
                continue
            vals, counts = np.unique(prev_tids[idx[hit]], return_counts=True)
            order = np.argsort(-counts)
            top_tid = int(vals[order[0]])
            top_share = float(counts[order[0]] / len(ch["pts"]))
            if top_share < TOP_INHERIT_MIN:
                continue
            parents_of[ci] = [int(v) for v in vals[order]]
            claims[top_tid].append((int(counts[order[0]]), top_share, ci))
        return {max(cl)[2]: tid for tid, cl in claims.items()}, parents_of

    def step(
        self,
        myr: float,
        chunks: list[dict],
        removals: list[dict],
        max_shift_rad: float = 0.0,
        model_initial_matcher=None,
        model_attached_side=None,
    ) -> dict:
        """Advance front tracking to `myr`, attribute `removals` (subducted cells) to fronts, update episode ages, and
        return this step's front-level metrics."""
        winner, parents_of = self._match_chunks(chunks, max_shift_rad)
        new_live: dict[int, TrackedFront] = {}
        for ci, ch in enumerate(chunks):
            parents = [self.live[p] for p in parents_of.get(ci, []) if p in self.live]
            match_val = model_initial_matcher(ch) if model_initial_matcher is not None else None
            seeded = bool(ch.get("initial_seeded", False)) or bool(match_val)
            if ci in winner or parents:
                if ci in winner:
                    tid = winner[ci]
                    donor = max(parents, key=lambda p: p.length_m) if len(parents) > 1 else self.live[tid]
                    ev_sources = parents
                else:
                    # Split child (another chunk won the parent's id): copy longest parent's episode state & lineage.
                    donor = max(parents, key=lambda p: p.length_m)
                    tid = self.next_id
                    self.next_id += 1
                    ev_sources = [donor]
                events = [ev for p in ev_sources for ev in p.consumption_events if myr - ev[0] <= SMEAR_WINDOW_MYR + 1e-9]
                from_init = bool(match_val) if model_initial_matcher is not None else (donor.from_initial_slab or seeded)
                tf = TrackedFront(
                    track_id=tid, plates=ch["plates"], pts=ch["pts"], midpoint=ch["midpoint"],
                    tangent=ch["tangent"], normal=ch["normal"], origin=ch["origin"], length_m=ch["length_m"],
                    from_initial_slab=from_init,
                    episode_onset_myr=donor.episode_onset_myr, last_consumed_myr=donor.last_consumed_myr,
                    attached_side=donor.attached_side, model_attached=donor.model_attached,
                    consumption_events=events,
                )
            else:
                tid = self.next_id
                self.next_id += 1
                tf = TrackedFront(
                    track_id=tid, plates=ch["plates"], pts=ch["pts"], midpoint=ch["midpoint"],
                    tangent=ch["tangent"], normal=ch["normal"], origin=ch["origin"], length_m=ch["length_m"],
                    from_initial_slab=seeded,
                )
            if model_attached_side is not None:
                prev_model_side = tf.attached_side if tf.model_attached else None
                try:
                    side = model_attached_side(ch, prev_model_side)
                except TypeError:
                    side = model_attached_side(ch)
                if side is None:
                    # Only reset if a previously model-attached front actually detached/died (#1277).
                    if tf.model_attached:
                        tf.attached_side = None
                        tf.model_attached = False
                        tf.episode_onset_myr = None
                        tf.last_consumed_myr = None
                        tf.consumption_events = []
                else:
                    if tf.model_attached and tf.attached_side is not None and tf.attached_side != side:
                        tf.episode_onset_myr = None
                        tf.last_consumed_myr = None
                        tf.consumption_events = []
                    tf.attached_side = side
                    tf.model_attached = True
            ch["track_id"] = tf.track_id
            new_live[tf.track_id] = tf
        self.live = new_live
        return self._attribute_consumption(myr, chunks, removals, max_shift_rad)

    def _attribute_consumption(self, myr: float, chunks: list[dict], removals: list[dict], max_shift_rad: float) -> dict:
        match_rad = min(max(MATCH_SPACINGS * self.spacing_rad, max_shift_rad), MATCH_CAP_M / RADIUS_M)
        by_plate_pts: dict[int, list[np.ndarray]] = defaultdict(list)
        by_plate_tids: dict[int, list[np.ndarray]] = defaultdict(list)
        for tf in self.live.values():
            if not len(tf.pts):
                continue
            tids_arr = np.full(len(tf.pts), tf.track_id, dtype=np.int64)
            for pid in tf.plates:
                by_plate_pts[pid].append(tf.pts)
                by_plate_tids[pid].append(tids_arr)
        plate_trees: dict[int, tuple[cKDTree, np.ndarray]] = {
            pid: (cKDTree(np.concatenate(by_plate_pts[pid])), np.concatenate(by_plate_tids[pid]))
            for pid in by_plate_pts
        }

        routed_hm_vol = 0.0
        unfronted_hm_vol = 0.0
        consumed_ocean_area_by_front_side: dict[tuple[int, int], float] = defaultdict(float)
        consumed_pts_by_front: dict[int, list[np.ndarray]] = defaultdict(list)
        unfronted_ocean_area = 0.0

        for rec in removals:
            sub = rec["subducted"]
            if not np.any(sub):
                continue
            pts = rec["points"][sub]
            areas = rec["areas_m2"][sub]
            hm_vol = rec["hm_m"][sub] * areas
            oceanic = rec["is_oceanic"][sub]
            pid = int(rec["plate_id"])
            routed_hm_vol += float(hm_vol.sum())
            entry = plate_trees.get(pid)
            if entry is None:
                unfronted_hm_vol += float(hm_vol.sum())
                unfronted_ocean_area += float(areas[oceanic].sum())
                continue
            tree, front_tids = entry
            d, idx = tree.query(pts, distance_upper_bound=match_rad)
            hit = np.isfinite(d)
            unfronted_hm_vol += float(hm_vol[~hit].sum())
            unfronted_ocean_area += float(areas[(~hit) & oceanic].sum())
            for k in np.flatnonzero(hit):
                if oceanic[k]:
                    tid = int(front_tids[idx[k]])
                    consumed_ocean_area_by_front_side[(tid, pid)] += float(areas[k])
                    consumed_pts_by_front[tid].append(pts[k])

        non_attached_area = 0.0
        fronted_ocean_area = 0.0
        consuming_tids: set[int] = set()
        for tid, tf in self.live.items():
            # Expire stale episode before checking new consumption (clearing initial-slab lineage too).
            if tf.last_consumed_myr is not None and (myr - tf.last_consumed_myr) > self.episode_gap_myr + 1e-9:
                tf.episode_onset_myr = None
                tf.last_consumed_myr = None
                tf.attached_side = None
                tf.model_attached = False
                tf.from_initial_slab = False
            a_id, b_id = tf.plates
            area_a = consumed_ocean_area_by_front_side.get((tid, a_id), 0.0)
            area_b = consumed_ocean_area_by_front_side.get((tid, b_id), 0.0)
            tot = area_a + area_b
            if tot > 0.0:
                consuming_tids.add(tid)
                fronted_ocean_area += tot
                if tf.episode_onset_myr is None:
                    tf.episode_onset_myr = myr
                tf.last_consumed_myr = myr
                if tf.attached_side is None:
                    tf.attached_side = a_id if area_a >= area_b else b_id
                other_area = area_b if tf.attached_side == a_id else area_a
                non_attached_area += other_area
                tf.consumption_events.append((myr, np.asarray(consumed_pts_by_front[tid], dtype=float)))
            tf.consumption_events = [ev for ev in tf.consumption_events if myr - ev[0] <= SMEAR_WINDOW_MYR + 1e-9]

        return {
            "routed_hm_volume_m3": routed_hm_vol,
            "unfronted_hm_volume_m3": unfronted_hm_vol,
            "fronted_ocean_area_m2": fronted_ocean_area,
            "unfronted_ocean_area_m2": unfronted_ocean_area,
            "non_attached_ocean_area_m2": non_attached_area,
            "consuming_front_ids": consuming_tids,
        }

    def score_episodes_and_smearing(self, myr: float, chunks: list[dict]) -> dict:
        """Compute length-weighted episode trench ages (all & fresh-only), fresh-trench share, and smearing watch."""
        ages_all, w_all = [], []
        ages_fresh, w_fresh = [], []
        consuming_len = 0.0
        fresh_consuming_len = 0.0
        pulling_len = 0.0
        smeared_len = 0.0
        chunk_rad = self.chunk_m / RADIUS_M

        for ch in chunks:
            tf = self.live.get(int(ch["track_id"]))
            if tf is None:
                continue
            L = float(ch["length_m"])
            active_ep = (
                tf.episode_onset_myr is not None
                and tf.last_consumed_myr is not None
                and (myr - tf.last_consumed_myr) <= self.episode_gap_myr + 1e-9
            )
            if active_ep:
                age = max(0.0, myr - float(tf.episode_onset_myr))
                ages_all.append(age)
                w_all.append(L)
                consuming_len += L
                if not tf.from_initial_slab:
                    ages_fresh.append(age)
                    w_fresh.append(L)
                    fresh_consuming_len += L

            ia = project_side_intervals(ch["along_a_m"], ch["weight_a_m"], ch["pull_a"], L)
            ib = project_side_intervals(ch["along_b_m"], ch["weight_b_m"], ch["pull_b"], L)
            u_iv = merge_intervals(ia + ib)
            u_len = min(intervals_length(u_iv), L)
            if u_len <= 0.0:
                continue
            pulling_len += u_len
            recent = [ev[1] for ev in tf.consumption_events if myr - ev[0] <= SMEAR_WINDOW_MYR + 1e-9 and len(ev[1])]
            if not recent:
                smeared_len += u_len
                continue
            c_pts = np.concatenate(recent, axis=0)
            # Consumption points within match band of this front, projected onto `[0, L]` with +-chunk_m window.
            d_front, _ = cKDTree(tf.pts).query(c_pts)
            near = c_pts[d_front <= chunk_rad]
            if not len(near):
                smeared_len += u_len
                continue
            c_along = ((near - tf.origin) @ tf.tangent) * RADIUS_M
            covered_iv = merge_intervals([(float(x - self.chunk_m), float(x + self.chunk_m)) for x in c_along])
            near_len = intervals_length(intersect_intervals(u_iv, covered_iv))
            smeared_len += max(0.0, u_len - min(near_len, u_len))

        return {
            "active_consuming_fronts": len(ages_all),
            "trench_age_all_median_myr": weighted_median(np.array(ages_all, dtype=float), np.array(w_all, dtype=float)),
            "trench_age_all_p90_myr": weighted_quantile(np.array(ages_all, dtype=float), np.array(w_all, dtype=float), 0.9),
            "trench_age_fresh_median_myr": weighted_median(np.array(ages_fresh, dtype=float), np.array(w_fresh, dtype=float)),
            "fresh_trench_age_fail_closed": len(ages_fresh) == 0,
            "fresh_trench_share": fresh_consuming_len / consuming_len if consuming_len > 0.0 else float("nan"),
            "smearing_no_consumption_share": smeared_len / pulling_len if pulling_len > 0.0 else float("nan"),
        }


def weighted_quantile(values: np.ndarray, weights: np.ndarray, q: float) -> float:
    if not len(values) or float(weights.sum()) <= 0.0:
        return float("nan")
    order = np.argsort(values)
    v, w = values[order], weights[order]
    cum = np.cumsum(w)
    idx = min(int(np.searchsorted(cum, q * cum[-1])), len(v) - 1)
    return float(v[idx])


def weighted_median(values: np.ndarray, weights: np.ndarray) -> float:
    return weighted_quantile(values, weights, 0.5)


def established_slab_ages(world) -> dict[str, float | bool]:
    """RFC 0023's trench-life guard, read from the model's own `ContactFront`s rather than the offline fronts.

    The sample is the fresh attached slabs (model-started, not seeded) with `C >= ESTABLISHED_SLAB_C_M`. Age runs from
    the attached side's first consumption, and medians are weighted by front length. A world with no such slab fails
    closed. Also returns the share of fresh attached length that is established, and the age of all fresh slabs.
    """
    ages, lengths, established = [], [], []
    for f in world.contact_fronts:
        if not math.isnan(f.inactive_since_years) or f.attached_side < 0:
            continue
        on_a = f.attached_side == f.plate_ids[0]
        onset = f.onset_a_years if on_a else f.onset_b_years
        if (f.initial_slab_a if on_a else f.initial_slab_b) or not math.isfinite(onset):
            continue
        ages.append((world.elapsed_years - onset) / 1e6)
        lengths.append(f.length_m)
        established.append(f.side_c(f.attached_side) >= ESTABLISHED_SLAB_C_M)
    a, w, keep = np.array(ages, dtype=float), np.array(lengths, dtype=float), np.array(established, dtype=bool)
    total = float(w.sum())
    return {
        "established_slab_age_median_myr": weighted_median(a[keep], w[keep]),
        "established_slab_age_fail_closed": not bool(keep.any()),
        "established_slab_length_share": float(w[keep].sum()) / total if total > 0.0 else float("nan"),
        "fresh_attached_slab_age_median_myr": weighted_median(a, w),
    }


# --- Plate-level S1w, S2, P1 per-site age, flow watch & #998 acceptance ----------------------------------------------


def score_plate_pull(captures: list[dict]) -> dict[str, float]:
    """Compute S1w (total applied pull / reference L_sink pull of all down-going band nodes) and S2 (area share of
    plates with <10% of their own band perimeter pulled)."""
    total_pull_n = sum(float(c["pull_n"].sum()) for c in captures)
    total_ref_n = sum(float(c["ref_pull_n"].sum()) for c in captures)
    total_area = sum(float(c["area_m2"]) for c in captures)
    low_pull_area = 0.0
    total_band_m = 0.0
    total_pulling_m = 0.0
    for c in captures:
        band_m = float(c["length_m"].sum())
        pull_m = float(c["length_m"][c["pull_n"] > 0.0].sum())
        total_band_m += band_m
        total_pulling_m += pull_m
        share = pull_m / band_m if band_m > 0.0 else 0.0
        if share < 0.10:
            low_pull_area += float(c["area_m2"])
    return {
        "s1w_force_weighted": total_pull_n / total_ref_n if total_ref_n > 0.0 else float("nan"),
        "s2_area_share_plates_pulled_under_10pct": low_pull_area / total_area if total_area > 0.0 else float("nan"),
        "band_perimeter_both_sides_m": total_band_m,
        "pulling_perimeter_both_sides_m": total_pulling_m,
    }


def p1_site_ages(site_history: list[tuple[float, np.ndarray]], bin_rad: float, step_myr: float, sample_myr: float) -> np.ndarray:
    """#1170 P1's per-site consumption age (`trench_persistence.site_ages`), kept alongside episode age for continuity."""
    by_t = {round(t, 6): pts for t, pts in site_history if len(pts)}
    pts = by_t.get(round(sample_myr, 6))
    if pts is None or not len(pts):
        return np.zeros(0, dtype=float)
    ages = np.full(len(pts), step_myr, dtype=float)
    alive = np.ones(len(pts), dtype=bool)
    misses = np.zeros(len(pts), dtype=int)
    t = sample_myr - step_myr
    min_t = min(by_t) if by_t else sample_myr
    while alive.any() and t >= min_t - 1e-6:
        prev = by_t.get(round(t, 6))
        if prev is not None and len(prev):
            d, _ = cKDTree(prev).query(pts[alive])
            hit = d <= P1_MATCH_BINS * bin_rad
        else:
            hit = np.zeros(int(alive.sum()), dtype=bool)
        idx = np.flatnonzero(alive)
        misses[idx[hit]] = 0
        ages[idx[hit]] = sample_myr - t + step_myr
        misses[idx[~hit]] += 1
        alive[idx[misses[idx] > P1_GAP_STEPS]] = False
        t -= step_myr
    return ages


def measure_flow_rms_cm_per_yr(seeds: list[int], nside: int = 16) -> dict:
    """Measure G0's fixed physical constants: RMS of today's x1 and x4 random surface mantle flow on the 3,072-pixel
    `nside=16` equal-area HEALPix grid across the 20 development worlds."""
    from app import healpix_grid, mantle
    from app import world as world_module

    grid = healpix_grid.build(nside)
    per_seed = []
    sq_all = []
    for seed in seeds:
        w = world_module.generate_world(int(seed), node_density=1.0)
        flow_x1 = mantle.flow_at(grid.world_xyz, w.mantle_centers)  # rad/yr
        speed_cm = mantle.rad_per_yr_to_cm_per_yr(np.linalg.norm(flow_x1, axis=1))
        rms1 = float(np.sqrt(np.mean(speed_cm ** 2)))
        sq_all.append(speed_cm ** 2)
        per_seed.append({
            "seed": int(seed),
            "rms_x1_cm_per_yr": rms1,
            "rms_x4_cm_per_yr": 4.0 * rms1,
            "peak_x1_cm_per_yr": float(speed_cm.max()),
            "peak_x4_cm_per_yr": float(4.0 * speed_cm.max()),
        })
    pooled_rms_x1 = float(np.sqrt(np.mean(np.concatenate(sq_all))))
    median_rms_x1 = float(np.median([r["rms_x1_cm_per_yr"] for r in per_seed]))
    mean_rms_x1 = float(np.mean([r["rms_x1_cm_per_yr"] for r in per_seed]))
    return {
        "protocol": "RFC0023-G0-flow-rms-v1",
        "grid": f"HEALPix nside={nside} ({grid.npix} equal-area pixels)",
        "n_seeds": len(seeds),
        "rms_x1_pooled_cm_per_yr": pooled_rms_x1,
        "rms_x4_pooled_cm_per_yr": 4.0 * pooled_rms_x1,
        "rms_x1_mean_over_seeds_cm_per_yr": mean_rms_x1,
        "rms_x4_mean_over_seeds_cm_per_yr": 4.0 * mean_rms_x1,
        "rms_x1_median_over_seeds_cm_per_yr": median_rms_x1,
        "rms_x4_median_over_seeds_cm_per_yr": 4.0 * median_rms_x1,
        "per_seed": per_seed,
    }


def validity_and_flow_watch(world, chunks: list[dict], tracker: OfflineFrontTracker, grid) -> dict[str, float]:
    """Validity watch at a sample step: plate count, land fraction, craton area, mean crust speed, and composed flow's
    RMS, peak, along-trench and overriding-plate trench-normal speeds (cm/yr)."""
    from app import cratons, mantle
    from app.elevation_lines import effective_is_continental_from_codes

    flow_grid = mantle.world_flow_at(world, grid.world_xyz)
    speed_grid_cm = mantle.rad_per_yr_to_cm_per_yr(np.linalg.norm(flow_grid, axis=1))
    flow_rms_cm = float(np.sqrt(np.mean(speed_grid_cm ** 2)))
    flow_peak_cm = float(speed_grid_cm.max())

    along_speeds, along_w = [], []
    over_normal_speeds, over_w = [], []
    for ch in chunks:
        tf = tracker.live.get(int(ch.get("track_id", -1)))
        if tf is None:
            continue
        pull_a_len = float(ch["weight_a_m"][ch["pull_a"]].sum())
        pull_b_len = float(ch["weight_b_m"][ch["pull_b"]].sum())
        if pull_a_len <= 0.0 and pull_b_len <= 0.0:
            continue
        # Down-going side: attached side if known, else the side with more pulling length.
        lo, hi = ch["plates"]
        if tf.attached_side in (lo, hi):
            down_id = tf.attached_side
        else:
            down_id = lo if pull_a_len >= pull_b_len else hi
        into_overriding = ch["normal"] if down_id == lo else -ch["normal"]
        v_mid = mantle.world_flow_at(world, ch["midpoint"][None, :])[0]
        v_along_cm = abs(float(mantle.rad_per_yr_to_cm_per_yr(float(v_mid @ ch["tangent"]))))
        along_speeds.append(v_along_cm)
        along_w.append(float(ch["length_m"]))
        # Sample composed flow 300 km into the overriding plate (where overriding-plate suction acts).
        offset_rad = 300_000.0 / RADIUS_M
        over_pt = math.cos(offset_rad) * ch["midpoint"] + math.sin(offset_rad) * into_overriding
        over_pt /= max(float(np.linalg.norm(over_pt)), 1e-12)
        v_over = mantle.world_flow_at(world, over_pt[None, :])[0]
        # Positive when flow pulls the overriding plate trenchward (against `into_overriding`).
        trenchward_cm = float(mantle.rad_per_yr_to_cm_per_yr(float(-v_over @ into_overriding)))
        over_normal_speeds.append(trenchward_cm)
        over_w.append(float(ch["length_m"]))

    total_area = 0.0
    land_area = 0.0
    speed_area_sum = 0.0
    cont_speed_sum, cont_area = 0.0, 0.0
    ocean_speed_sum, ocean_area = 0.0, 0.0
    plate_areas_m2: list[float] = []
    plates = [p for p in world.plates if p.node_count() > 0]
    for p in plates:
        pts, elev = p.all_points_and_elevation()
        areas = p.node_areas_m2()
        a_sum = float(areas.sum())
        plate_areas_m2.append(a_sum)
        total_area += a_sum
        land_area += float(areas[elev > world.sea_level_m].sum())
        sp_cm = np.linalg.norm(np.cross(p.omega, pts), axis=1) * RADIUS_M * 100.0
        speed_area_sum += float(np.dot(sp_cm, areas))
        cont = effective_is_continental_from_codes(p.collect("crust_type_code"), p.crust_type == "continental")
        cont_speed_sum += float(np.dot(sp_cm[cont], areas[cont]))
        cont_area += float(areas[cont].sum())
        ocean_speed_sum += float(np.dot(sp_cm[~cont], areas[~cont]))
        ocean_area += float(areas[~cont].sum())
    craton_diag = cratons.diagnostics(world)

    large_min_m2 = LARGE_PLATE_MIN_SR * (RADIUS_M ** 2)
    large_count = sum(1 for a in plate_areas_m2 if a >= large_min_m2)
    small_count = len(plate_areas_m2) - large_count
    top7_area = sum(sorted(plate_areas_m2, reverse=True)[:7])

    from app import slabs

    _, src_depth, src_load, src_init = slabs.extract_slab_flow_sources(world)
    total_src_load = float(src_load.sum()) if len(src_load) else 0.0
    init_src_load = float(src_load[src_init].sum()) if len(src_load) else 0.0
    z_att = float(getattr(world, "z_att_m", mantle.SLAB_FLOW_Z_ATT_DEFAULT_M))
    f0 = float(getattr(world, "slab_flow_f0_rad", mantle.SLAB_FLOW_F0_DEFAULT_RAD))
    if len(src_load):
        fz = f0 + 0.8 * (src_depth / mantle.SLAB_FLOW_Z_CMB_M)
        forcing = src_load * np.exp(-src_depth / z_att) * ((f0 / fz) ** 2)
        tot_forcing = float(forcing.sum())
        init_forcing = float(forcing[src_init].sum())
    else:
        tot_forcing, init_forcing = 0.0, 0.0
    sat_total = int(getattr(world, "slab_flow_total_steps", 0))
    sat_steps = int(getattr(world, "slab_flow_saturated_steps", 0))

    return {
        "plates": len(plates),
        "large_plate_count": int(large_count),
        "small_plate_count": int(small_count),
        "top7_area_share": top7_area / total_area if total_area > 0.0 else float("nan"),
        "land_fraction": land_area / total_area if total_area > 0.0 else float("nan"),
        "craton_area_km2": float(craton_diag["craton_area_m2"]) / 1e6,
        "mean_crust_speed_cm_per_yr": speed_area_sum / total_area if total_area > 0.0 else float("nan"),
        "continental_speed_cm_per_yr": cont_speed_sum / cont_area if cont_area > 0.0 else float("nan"),
        "oceanic_speed_cm_per_yr": ocean_speed_sum / ocean_area if ocean_area > 0.0 else float("nan"),
        "composed_flow_rms_cm_per_yr": flow_rms_cm,
        "composed_flow_peak_cm_per_yr": flow_peak_cm,
        "composed_flow_along_trench_median_cm_per_yr": weighted_median(np.array(along_speeds), np.array(along_w)),
        "composed_flow_overriding_trenchward_median_cm_per_yr": weighted_median(np.array(over_normal_speeds), np.array(over_w)),
        "initial_slab_load_share": init_src_load / total_src_load if total_src_load > 0.0 else 0.0,
        "initial_flow_forcing_share": init_forcing / tot_forcing if tot_forcing > 0.0 else 0.0,
        "slab_flow_saturated_steps": sat_steps,
        "slab_flow_total_steps": sat_total,
        "slab_flow_saturation_share": sat_steps / sat_total if sat_total > 0 else 0.0,
    }


def build_speed_acceptance_evaluator(pb2002_steps: Path | None):
    """Build #998's amended speed acceptance scorer (`score_speed_samples.py`) when PB2002 steps are supplied."""
    if pb2002_steps is None:
        return None
    import earth_speed_reference as earth
    import plate_speed_samples as pss
    import score_speed_samples as sss

    ref = json.loads((REPO / "analysis/issue998/earth-reference.json").read_text())
    node_loglik = sss.make_scorer(ref)
    threshold = sss.earth_threshold(earth.read_steps(pb2002_steps), node_loglik, np.random.default_rng(998))

    def evaluate(world, seed: int, myr: float) -> dict:
        from app import torque

        # Mute SOLVE_CAPTURE during this read-only diagnostic solve.
        saved = torque.SOLVE_CAPTURE
        torque.SOLVE_CAPTURE = None
        try:
            omegas = torque.solve_plates_quasistatic(world)
        finally:
            torque.SOLVE_CAPTURE = saved
        sample = {"myr": myr, **pss.record_contacts(world, omegas)}
        row, _ = sss.score_sample(sample, node_loglik, seed, threshold)
        return {
            "speed_998_accepted": not row["rejected"],
            "speed_998_accepted_v1_one_sided": not row["rejected_v1"],
            "speed_998_L": float(row["L"]),
            "speed_998_ks": float(row["ks"]),
            "median_contact_speed_cm_per_yr": float(row["median_contact_speed"]) if row["median_contact_speed"] is not None else float("nan"),
        }

    return evaluate


# --- Stepping runner (`run`, `queue`, `summarize`, `flow-rms`) -------------------------------------------------------


def verify_freeze_manifest(manifest_path: Path | None, *, active_config: dict | None = None) -> dict:
    """Verify `--final-heldout-after-freeze <manifest.json>` before allowing held-out scoring."""
    import hashlib
    from app import mantle

    if manifest_path is None:
        raise ValueError("held-out seeds require --final-heldout-after-freeze <freeze-manifest.json>")
    if not manifest_path.exists():
        raise ValueError(f"freeze manifest not found: {manifest_path}")
    data = json.loads(manifest_path.read_text())
    required = ("protocol", "git_sha", "k_suction_ref_rad_yr_per_n", "frozen_defaults", "sha256")
    missing = [k for k in required if k not in data]
    if missing:
        raise ValueError(f"freeze manifest {manifest_path} missing required keys: {missing}")
    if data.get("protocol") != "RFC0023-Stage3-freeze-v1" or not str(data.get("git_sha", "")).strip():
        raise ValueError(f"freeze manifest {manifest_path} has invalid protocol or empty git_sha")

    canonical = json.dumps({k: v for k, v in data.items() if k != "sha256"}, sort_keys=True, indent=1)
    expected_sha = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    if data["sha256"] != expected_sha:
        raise ValueError(f"freeze manifest {manifest_path} sha256 mismatch")

    head_sha = subprocess.check_output(["git", "-C", str(REPO), "rev-parse", "HEAD"], text=True).strip()
    if data["git_sha"] != head_sha:
        raise ValueError(f"freeze manifest git_sha {data['git_sha']!r} != current HEAD {head_sha!r}")

    if not math.isclose(float(data["k_suction_ref_rad_yr_per_n"]), float(mantle.K_SUCTION_REF), rel_tol=1e-12, abs_tol=0.0):
        raise ValueError("freeze manifest k_suction_ref_rad_yr_per_n does not match app.mantle.K_SUCTION_REF")

    if active_config is not None:
        frozen = data["frozen_defaults"]
        if not isinstance(frozen, dict) or not frozen:
            raise ValueError("freeze manifest frozen_defaults must be a non-empty dict")
        if frozen != active_config:
            raise ValueError(f"run configuration {active_config!r} does not match frozen_defaults {frozen!r}")
    return data


def refused_seeds(
    allow_heldout: bool = False,
    freeze_manifest: Path | None = None,
    *,
    active_config: dict | None = None,
) -> set[int]:
    import calibrate_plate_forces as cal

    excluded = cal.refused_seeds()
    if allow_heldout or freeze_manifest is not None:
        if freeze_manifest is not None:
            verify_freeze_manifest(freeze_manifest, active_config=active_config)
            return excluded
        raise ValueError("bare allow_heldout is disabled; pass freeze_manifest")
    seeds = excluded | {FULLSTEP_SEED_0023}
    if HELDOUT_0023.exists():
        seeds |= {int(s) for s in json.loads(HELDOUT_0023.read_text())["heldout_seeds"]}
    return seeds


class FrozenModelLineage:
    """Scorer-owned initial-slab lineage & model attached-side matcher using pre-rotation node overlap.

    Initialized from `t = 0` seeded fronts and propagated strictly to child fronts overlapping an
    already-seeded parent by `>= 0.35` on the same `attached_side`, clearing on `attached_side < 0` or
    after `EPISODE_GAP_MYR` (3 Myr) consumption silence.
    """

    def __init__(self, world, spacing_rad: float, episode_gap_myr: float = EPISODE_GAP_MYR) -> None:
        self.spacing_rad = spacing_rad
        self.episode_gap_myr = episode_gap_myr
        self.frozen_initial_by_front_id: dict[int, bool] = {}
        self.last_consumed_by_front_id: dict[int, float] = {}
        self._prev_max_shift_rad = 0.0
        plates_by_id = {p.plate_id: p for p in world.plates if p.node_count() > 0}
        self.prev_snaps: list[dict] = []
        for f in getattr(world, "contact_fronts", ()):
            if not math.isnan(f.inactive_since_years) or f.attached_side < 0:
                continue
            a, b = f.plate_ids
            is_init = bool(f.initial_slab_a if f.attached_side == a else f.initial_slab_b)
            self.frozen_initial_by_front_id[f.front_id] = is_init
            lc = f.last_consumption_a_years if f.attached_side == a else f.last_consumption_b_years
            if math.isfinite(lc):
                self.last_consumed_by_front_id[f.front_id] = float(lc) / 1e6
            pts_a, pts_b = self._front_world_sides(f, plates_by_id)
            self.prev_snaps.append({
                "front_id": f.front_id,
                "plate_ids": f.plate_ids,
                "attached_side": f.attached_side,
                "pts_a_w": pts_a,
                "pts_b_w": pts_b,
                "frozen_initial": is_init,
            })

    @staticmethod
    def _front_world_sides(front, plates_by_id: dict) -> tuple[np.ndarray, np.ndarray]:
        from app import geometry

        a, b = front.plate_ids
        pa, pb = plates_by_id.get(a), plates_by_id.get(b)
        pts_a = (
            geometry.to_world(pa.frame, front.side_a_points)
            if pa is not None and len(front.side_a_points)
            else np.zeros((0, 3))
        )
        pts_b = (
            geometry.to_world(pb.frame, front.side_b_points)
            if pb is not None and len(front.side_b_points)
            else np.zeros((0, 3))
        )
        return pts_a, pts_b

    def snapshot_pre_rotation(self, world, max_shift_rad: float) -> list[dict]:
        """Snapshot active `ContactFront`s in world frame before rotation and update frozen lineage."""
        plates_by_id = {p.plate_id: p for p in world.plates if p.node_count() > 0}
        now_myr = float(world.elapsed_years) / 1e6
        eff_shift = max(float(max_shift_rad), self._prev_max_shift_rad)
        match_rad = min(max(MATCH_SPACINGS * self.spacing_rad, eff_shift), MATCH_CAP_M / RADIUS_M)
        prev_by_pair: dict[tuple[int, int], list[dict]] = defaultdict(list)
        for ps in self.prev_snaps:
            prev_by_pair[ps["plate_ids"]].append(ps)

        snaps: list[dict] = []
        next_frozen: dict[int, bool] = {}
        next_lc: dict[int, float] = {}
        for f in getattr(world, "contact_fronts", ()):
            if not math.isnan(f.inactive_since_years):
                continue
            pts_a, pts_b = self._front_world_sides(f, plates_by_id)
            a, b = f.plate_ids
            att = f.attached_side
            is_init = False
            if att >= 0:
                lc = f.last_consumption_a_years if att == a else f.last_consumption_b_years
                lc_myr = float(lc) / 1e6 if math.isfinite(lc) else None
                if lc_myr is not None:
                    next_lc[f.front_id] = lc_myr
                silent = lc_myr is not None and (now_myr - lc_myr) > self.episode_gap_myr + 1e-9
                if not silent:
                    is_init = self._inherits_frozen_initial(
                        f.plate_ids, att, pts_a if att == a else pts_b, prev_by_pair, match_rad
                    )
            next_frozen[f.front_id] = is_init
            snaps.append({
                "front_id": f.front_id,
                "plate_ids": f.plate_ids,
                "attached_side": att,
                "pts_a_w": pts_a,
                "pts_b_w": pts_b,
                "frozen_initial": is_init,
            })
        self.frozen_initial_by_front_id = next_frozen
        self.last_consumed_by_front_id = next_lc
        self.prev_snaps = snaps
        self._prev_max_shift_rad = float(max_shift_rad)
        return snaps

    def _inherits_frozen_initial(
        self,
        plate_ids: tuple[int, int],
        att: int,
        att_pts: np.ndarray,
        prev_by_pair: dict[tuple[int, int], list[dict]],
        match_rad: float,
    ) -> bool:
        if not len(att_pts):
            return False
        covered = np.zeros(len(att_pts), dtype=bool)
        for ps in prev_by_pair.get(plate_ids, ()):
            if ps["attached_side"] != att or not self.frozen_initial_by_front_id.get(ps["front_id"], False):
                continue
            p_pts = ps["pts_a_w"] if att == plate_ids[0] else ps["pts_b_w"]
            if not len(p_pts):
                continue
            d, _ = cKDTree(p_pts).query(att_pts, distance_upper_bound=match_rad)
            covered |= np.isfinite(d)
        return float(np.mean(covered)) >= TOP_INHERIT_MIN

    @staticmethod
    def _chunk_snap_overlap(pts: np.ndarray, owner: np.ndarray, snap: dict, pair: tuple[int, int], match_rad: float) -> float:
        att = snap["attached_side"]
        c_pts = pts[owner == att]
        s_pts = snap["pts_a_w"] if att == pair[0] else snap["pts_b_w"]
        if not len(c_pts) or not len(s_pts):
            return 0.0
        d1, _ = cKDTree(s_pts).query(c_pts, distance_upper_bound=match_rad)
        d2, _ = cKDTree(c_pts).query(s_pts, distance_upper_bound=match_rad)
        return max(float(np.mean(np.isfinite(d1))), float(np.mean(np.isfinite(d2))))

    def match_chunk(
        self, chunk: dict, snaps: list[dict], max_shift_rad: float, prev_side: int | None = None
    ) -> tuple[bool, int | None]:
        """Return `(frozen_initial, model_attached_side)` for an offline chunk from pre-rotation `snaps`."""
        pair = chunk["plates"]
        cands = [s for s in snaps if s["plate_ids"] == pair and s["attached_side"] >= 0]
        if not cands:
            return False, None
        match_rad = min(max(MATCH_SPACINGS * self.spacing_rad, max_shift_rad), MATCH_CAP_M / RADIUS_M)
        pts, owner = chunk["pts"], chunk["owner"]
        if prev_side is not None and prev_side in pair:
            # Keep continuity while a live same-side attached front still overlaps the chunk (>= 0.15),
            # preventing 1250 km chop shifts from ping-ponging across adjacent opposing/unattached fronts.
            keep_best, keep_init = 0.0, False
            for s in cands:
                if s["attached_side"] == prev_side:
                    sh = self._chunk_snap_overlap(pts, owner, s, pair, match_rad)
                    if sh > keep_best:
                        keep_best, keep_init = sh, bool(s["frozen_initial"])
            if keep_best >= 0.15:
                return keep_init, prev_side
        best_share, best_side, best_init = 0.0, None, False
        for s in cands:
            share = self._chunk_snap_overlap(pts, owner, s, pair, match_rad)
            if share >= TOP_INHERIT_MIN and share > best_share:
                best_share = share
                best_side = s["attached_side"]
                best_init = bool(s["frozen_initial"])
        return best_init, best_side


class PlateLifecycleTracker:
    """Tracks 5-channel plate births/deaths (#1276) and dual-population plate lifetimes."""

    def __init__(self, world) -> None:
        self.plates_0myr = sum(1 for p in world.plates if p.node_count() > 0)
        self.birth_myr: dict[int, float] = {p.plate_id: 0.0 for p in world.plates if p.node_count() > 0}
        self.last_area_sr: dict[int, float] = {
            p.plate_id: float(p.node_areas_m2().sum()) / (RADIUS_M ** 2)
            for p in world.plates
            if p.node_count() > 0
        }
        self.births_rift_split = 0
        self.births_defrag_spawn = 0
        self.deaths_subducted = 0
        self.deaths_negligible = 0
        self.deaths_merged = 0
        self.dead_lifetimes_myr: list[float] = []
        self.dead_small_lifetimes_myr: list[float] = []

    def record_step_areas(self, world) -> None:
        for p in world.plates:
            if p.node_count() > 0:
                self.last_area_sr[p.plate_id] = float(p.node_areas_m2().sum()) / (RADIUS_M ** 2)

    def _record_death(self, pid: int, myr: float) -> None:
        born = self.birth_myr.pop(pid, 0.0)
        age = max(0.0, myr - born)
        self.dead_lifetimes_myr.append(age)
        if self.last_area_sr.get(pid, 0.0) < LARGE_PLATE_MIN_SR:
            self.dead_small_lifetimes_myr.append(age)

    def observe_topology(self, world, events: list[str], myr: float) -> None:
        for msg in events:
            if " was fully subducted and disappeared." in msg:
                pid = int(msg.split()[1])
                self.deaths_subducted += 1
                self._record_death(pid, myr)
            elif " had no land left and disappeared." in msg:
                pid = int(msg.split()[1])
                self.deaths_negligible += 1
                self._record_death(pid, myr)
            elif " collided and merged into plate " in msg or " had overlapped so long they fused into plate " in msg:
                pid = int(msg.split()[3])
                self.deaths_merged += 1
                self._record_death(pid, myr)
            elif " split into plates " in msg:
                self.births_rift_split += 1
                tail = msg.rstrip(".").split(" and ")[-1]
                self.birth_myr.setdefault(int(tail), myr)
            elif " fragmented into disconnected landmasses; spawned plate(s) " in msg:
                spawned_str = msg.rstrip(".").split("spawned plate(s) ")[-1]
                for tok in spawned_str.split(","):
                    self.births_defrag_spawn += 1
                    self.birth_myr.setdefault(int(tok.strip()), myr)
        for p in world.plates:
            if p.node_count() > 0 and p.plate_id not in self.birth_myr:
                self.birth_myr[p.plate_id] = myr

    def sample_metrics(self, myr: float, live_plates: int) -> dict[str, float | int]:
        scale = max(myr / 100.0, 1e-9)
        tot_births = self.births_rift_split + self.births_defrag_spawn
        tot_deaths = self.deaths_subducted + self.deaths_negligible + self.deaths_merged
        return {
            "plates_0myr": int(self.plates_0myr),
            "births_rift_split": int(self.births_rift_split),
            "births_defrag_spawn": int(self.births_defrag_spawn),
            "deaths_subducted": int(self.deaths_subducted),
            "deaths_negligible": int(self.deaths_negligible),
            "deaths_merged": int(self.deaths_merged),
            "births_rift_split_per_100myr": self.births_rift_split / scale,
            "births_defrag_spawn_per_100myr": self.births_defrag_spawn / scale,
            "deaths_subducted_per_100myr": self.deaths_subducted / scale,
            "deaths_negligible_per_100myr": self.deaths_negligible / scale,
            "deaths_merged_per_100myr": self.deaths_merged / scale,
            "net_plate_drift_per_100myr": (live_plates - self.plates_0myr) / scale,
            "birth_to_death_ratio": tot_births / max(tot_deaths, 1),
            "median_plate_lifetime_myr": (
                float(np.median(self.dead_lifetimes_myr)) if self.dead_lifetimes_myr else float("nan")
            ),
            "median_small_plate_lifetime_myr": (
                float(np.median(self.dead_small_lifetimes_myr)) if self.dead_small_lifetimes_myr else float("nan")
            ),
        }


class RetreatCaptureTap:
    """Wraps `quad_tectonics._retreat` and `_dock_consumable_patches` to capture each step's removed cells and their
    exact `subducted = removed & ~donors` dispositions without changing simulation behaviour or RNG state."""

    def __init__(self) -> None:
        self.step_removals: list[dict] = []
        self._orig_retreat = None
        self._orig_dock = None

    def __enter__(self):
        from app import quad_tectonics as qt
        from app.elevation_lines import effective_is_continental_from_codes

        self._orig_retreat = qt._retreat
        self._orig_dock = qt._dock_consumable_patches
        tap = self
        last_docked: dict[str, np.ndarray | None] = {"mask": None}

        def tapped_dock(world, plate, consumable, plateau, arc, moment, hc, areas):
            docked = tap._orig_dock(world, plate, consumable, plateau, arc, moment, hc, areas)
            last_docked["mask"] = docked.copy()
            return docked

        def tapped_retreat(plate, world, ctx, max_distance, max_cells, years=0.0):
            codes = plate.collect("crust_type_code").copy()
            continental = effective_is_continental_from_codes(codes, plate.crust_type == "continental")
            fate = qt._retreat_disposition(ctx, continental)
            own_points = ctx.own_points.copy()
            areas = plate.node_areas_m2().copy()
            hm = plate.collect("mantle_lithosphere_thickness_m").copy()
            last_docked["mask"] = None

            survivors = tap._orig_retreat(plate, world, ctx, max_distance, max_cells, years=years)
            removed = ~survivors
            if np.any(removed):
                donors = removed & fate.donor
                if last_docked["mask"] is not None:
                    donors = donors | last_docked["mask"]
                tap.step_removals.append({
                    "plate_id": plate.plate_id,
                    "points": own_points[removed],
                    "areas_m2": areas[removed],
                    "hm_m": hm[removed],
                    "is_oceanic": ~continental[removed],
                    "subducted": (~donors)[removed],
                })
            return survivors

        qt._dock_consumable_patches = tapped_dock
        qt._retreat = tapped_retreat
        return self

    def __exit__(self, *exc) -> None:
        from app import quad_tectonics as qt

        if self._orig_dock is not None:
            qt._dock_consumable_patches = self._orig_dock
        if self._orig_retreat is not None:
            qt._retreat = self._orig_retreat


def _finalize_pending_sample(
    pending: tuple[str, dict] | None,
    captures: list[dict],
    built: dict,
    samples: dict[str, dict],
) -> None:
    """Attach pre-rotation solve metrics (`S1`, `S1w`, `S2`, `two_sided_share`, front coverage) captured at
    `elapsed = t` to the sample recorded at the end of the previous step (`myr == t`)."""
    if pending is None:
        return
    key, row = pending
    pull_shares = front_pull_shares(built["fronts"])
    plate_pull = score_plate_pull(captures)
    row.update({
        "fronts": len(built["fronts"]),
        "band_coverage_node_share": built["covered_nodes"] / built["band_nodes"] if built["band_nodes"] else float("nan"),
        "uncovered_perimeter_share": built["uncovered_perimeter_share"],
        **pull_shares,
        **plate_pull,
    })
    samples[key] = row


_WORLD_GEN_OPTION_KEYS = frozenset({
    "slab_memory",
    "slab_f_seed",
    "age_force_column",
    "slab_pull_enabled",
    "slab_couplings_enabled",
    "slab_flow_enabled",
    "z_pull_m",
    "slab_drag_scale",
    "slab_pull_mass_mode",
    "k_suction_scale",
    "z_att_m",
    "slab_flow_f0_rad",
    "slab_flow_allow_null_control",
})


def random_o3_matrix(seed: int, step_index: int) -> np.ndarray:
    """Deterministic Haar-uniform orthogonal `Q_s in O(3)` for spatial slab-flow scrambling."""
    rng = np.random.default_rng([int(seed), int(step_index), SCRAMBLE_STREAM_TAG])
    z = rng.standard_normal((3, 3))
    q, r = np.linalg.qr(z)
    diag = np.sign(np.diag(r))
    diag[diag == 0.0] = 1.0
    q = q * diag
    if int(rng.integers(0, 2)):
        q[:, 0] = -q[:, 0]
    return q


def make_scrambled_flow_wrapper(orig_build, seed: int, step_ref: list[int]):
    """Wrap `mantle.build_slab_flow_snapshot` to orthogonally rotate source vectors on commit steps."""
    from app import slabs

    def wrapped_build(world, *, count_step: bool = False, src_override=None, k_suction_override=None):
        if count_step and src_override is None:
            pos, dep, load, _ = slabs.extract_slab_flow_sources(world)
            if len(pos):
                q = random_o3_matrix(seed, step_ref[0])
                pos = pos @ q.T
            src_override = (pos, dep, load)
        return orig_build(
            world, count_step=count_step, src_override=src_override, k_suction_override=k_suction_override
        )

    return wrapped_build


def make_flat_rung3_eval_wrapper(orig_eval):
    """Wrap `slabs.evaluate_front_ribbon_pull` to apply flat `L_sink` one-sided pull on attached slabs."""
    from app import slabs

    def wrapped_eval(rows, front_length_m: float, *, z_pull_m: float = slabs.Z_PULL_DEFAULT_M, f_pull: float = 1.0, **kw):
        _ = orig_eval, front_length_m, kw
        if not len(rows) or z_pull_m <= 0.0:
            return 0.0, 0.0
        tot_load = float(rows.load_n.sum())
        if tot_load <= 0.0:
            return 0.0, 0.0
        w_mean = max(0.0, tot_load / max(float(rows.area_m2.sum()), 1.0))
        l_ref = float(z_pull_m) / slabs.SIN_DELTA_REF
        return max(0.0, float(f_pull) * w_mean * l_ref), l_ref

    return wrapped_eval


def _load_pooled_x1_rms_cm_per_yr() -> float:
    path = REPO / "analysis/rfc0023/flow-rms.json"
    if path.exists():
        return float(json.loads(path.read_text())["rms_x1_pooled_cm_per_yr"])
    return 3.873643367485177


def _parse_world_knobs_arg(raw: str | None) -> dict:
    if not raw:
        return {}
    text = Path(raw[1:]).read_text() if raw.startswith("@") else raw
    parsed = json.loads(text)
    if not isinstance(parsed, dict):
        sys.exit("--world-knobs must decode to a JSON object")
    return parsed


def make_a1m_closing_wrappers():
    """Return `(wrapped_gather, wrapped_subducting)` enforcing one-sided A1m closing pull on ocean-ocean boundaries."""
    from app import torque

    orig_gather = torque.gather_boundary_force_inputs
    orig_subducting = torque.subducting_boundary_mask

    def wrapped_gather(plate, neighbours, spacing_rad, reach_rad, cache=None, *, world=None, **kw):
        inputs = orig_gather(plate, neighbours, spacing_rad, reach_rad, cache, world=world, **kw)
        if world is not None and len(inputs.own_points) and getattr(inputs, "neighbor_plate_id", None) is not None:
            if inputs.own_age_yr is None:
                inputs.own_age_yr = torque.node_age_yr(world, plate)
            if inputs.neighbor_age_yr is None:
                nbr_age = np.full(len(inputs.own_points), np.nan)
                for neighbour in neighbours:
                    at = (inputs.neighbor_plate_id == neighbour.plate_id) & (inputs.neighbor_node_index >= 0)
                    if np.any(at):
                        nbr_age[at] = torque.node_age_yr(world, neighbour)[inputs.neighbor_node_index[at]]
                inputs.neighbor_age_yr = nbr_age
        return inputs

    def wrapped_subducting(plate, inputs, reach_rad):
        mask = orig_subducting(plate, inputs, reach_rad)
        if not np.any(mask) or getattr(inputs, "slab_pull_enabled", False):
            return mask
        own_oc = ~torque.own_is_continental(plate, inputs)
        oo = mask & own_oc & inputs.neighbor_is_oceanic & (inputs.neighbor_plate_id >= 0)
        if not np.any(oo):
            return mask
        own_age = getattr(inputs, "own_age_yr", None)
        nbr_age = getattr(inputs, "neighbor_age_yr", None)
        pid = plate.plate_id
        tie_win = pid < inputs.neighbor_plate_id
        if own_age is not None and nbr_age is not None:
            both_finite = np.isfinite(own_age) & np.isfinite(nbr_age)
            equal_or_missing = ~both_finite | (own_age == nbr_age)
            winner = (both_finite & (own_age > nbr_age)) | (equal_or_missing & tie_win)
        else:
            winner = tie_win
        return mask & (~oo | winner)

    return wrapped_gather, wrapped_subducting


def _resolve_scorer_knobs(args: argparse.Namespace, setting: dict) -> dict:
    knobs = dict(setting.get("world_knobs", {}))
    knobs.update(_parse_world_knobs_arg(getattr(args, "world_knobs", None)))
    if getattr(args, "f_seed", None) is not None:
        knobs["slab_f_seed"] = float(args.f_seed)
        knobs.setdefault("slab_memory", True)

    pull_mode = getattr(args, "pull_mode", "default")
    if pull_mode == "a1m-closing":
        knobs["slab_pull_enabled"] = False
        knobs["slab_couplings_enabled"] = False

    flow_mode = getattr(args, "flow_mode", "default")
    if flow_mode == "amplitude-matched-random":
        knobs["slab_flow_enabled"] = False
        knobs["slab_flow_allow_null_control"] = True
        if getattr(args, "match_rms_cm_per_yr", None) is not None:
            knobs["mantle_flow_multiplier"] = float(args.match_rms_cm_per_yr) / _load_pooled_x1_rms_cm_per_yr()
    elif flow_mode == "scrambled-slab":
        knobs["slab_flow_enabled"] = True
    return knobs


def _build_world_for_scorer(args: argparse.Namespace, cal, setting: dict, effective_knobs: dict | None = None):
    from app import merge_split, slabs
    from app import world as world_module

    knobs = dict(effective_knobs if effective_knobs is not None else _resolve_scorer_knobs(args, setting))
    gen_kwargs = {k: knobs.pop(k) for k in list(knobs) if k in _WORLD_GEN_OPTION_KEYS}
    world = world_module.generate_world(args.seed, node_density=args.node_density, **gen_kwargs)
    world.simulate_climate_biomes = False
    for name, value in knobs.items():
        if not hasattr(world, name):
            sys.exit(f"the world has no knob {name!r}")
        setattr(world, name, value)
    world.split_method = setting["split_method"]
    world.rift_line_params = dict(setting["params"])
    merge_split.check_split_settings(world)
    cal.apply_module_knobs(setting["module_knobs"])
    slabs.validate_slab_flow_startup(world)
    return world, {**gen_kwargs, **knobs}


class _ScorerHooks:
    """Temporarily wrap topology, timeout, flow-scramble, and pull hooks during a `run_seed` trajectory."""

    def __init__(self, args: argparse.Namespace, lifecycle: PlateLifecycleTracker, step_ref: list[int], myr_ref: list[float]) -> None:
        self.args = args
        self.lifecycle = lifecycle
        self.step_ref = step_ref
        self.myr_ref = myr_ref
        self.splits_count = 0
        self.merges_count = 0
        self._saved: list[tuple[object, str, object]] = []

    def _patch(self, mod, attr: str, replacement) -> None:
        self._saved.append((mod, attr, getattr(mod, attr)))
        setattr(mod, attr, replacement)

    def __enter__(self):
        from app import contact_fronts, mantle, merge_split, slabs, torque

        orig_split = merge_split.maybe_split_plate
        orig_merge = merge_split.merge_plates
        orig_apply = merge_split.apply_topology_changes

        def counting_split(w, plate, step_years=0.0):
            res = orig_split(w, plate, step_years)
            if res is not None:
                self.splits_count += 1
            return res

        def counting_merge(w, id_keep, id_absorb):
            orig_merge(w, id_keep, id_absorb)
            self.merges_count += 1

        def tracking_apply(w, years):
            events = orig_apply(w, years)
            if events:
                self.lifecycle.observe_topology(w, events, self.myr_ref[0])
            return events

        self._patch(merge_split, "maybe_split_plate", counting_split)
        self._patch(merge_split, "merge_plates", counting_merge)
        self._patch(merge_split, "apply_topology_changes", tracking_apply)

        if getattr(self.args, "t_dead_myr", None) is not None:
            self._patch(contact_fronts, "T_DEAD_YEARS", float(self.args.t_dead_myr) * 1e6)
        if getattr(self.args, "flow_mode", "default") == "scrambled-slab":
            wrapped_build = make_scrambled_flow_wrapper(mantle.build_slab_flow_snapshot, int(self.args.seed), self.step_ref)
            self._patch(mantle, "build_slab_flow_snapshot", wrapped_build)
        if getattr(self.args, "pull_mode", "default") == "flat-rung3":
            self._patch(slabs, "evaluate_front_ribbon_pull", make_flat_rung3_eval_wrapper(slabs.evaluate_front_ribbon_pull))
        elif getattr(self.args, "pull_mode", "default") == "a1m-closing":
            wrap_gather, wrap_sub = make_a1m_closing_wrappers()
            self._patch(torque, "gather_boundary_force_inputs", wrap_gather)
            self._patch(torque, "subducting_boundary_mask", wrap_sub)
        return self

    def __exit__(self, *exc) -> None:
        for mod, attr, orig in reversed(self._saved):
            setattr(mod, attr, orig)


def _collect_upper_sites(world, since_elapsed: float) -> np.ndarray:
    from app import collision_polarity as cp
    from app import geometry

    step_sites = []
    for p in world.plates:
        store = world.collision_evidence.get(p.plate_id)
        if store is None or not len(store) or p.node_count() == 0:
            continue
        sel = (store.last_seen >= since_elapsed) & (store.source == cp.SOURCE_CONSUMPTION) & (store.role == cp.ROLE_UPPER)
        if np.any(sel):
            step_sites.append(geometry.to_world(p.frame, store.local_points()[sel]))
    return np.concatenate(step_sites, axis=0) if step_sites else np.zeros((0, 3))


def _assemble_sample_row(
    world,
    myr: float,
    built_fronts: list[dict],
    tracker: OfflineFrontTracker,
    lifecycle: PlateLifecycleTracker,
    grid,
    site_history: list[tuple[float, np.ndarray]],
    bin_rad: float,
    step_myr: float,
    cum: dict[str, float],
    hooks: _ScorerHooks,
    speed_eval,
    seed: int,
) -> dict:
    ep_scores = tracker.score_episodes_and_smearing(myr, built_fronts)
    p1_ages = p1_site_ages(site_history, bin_rad, step_myr, myr)
    watch = validity_and_flow_watch(world, built_fronts, tracker, grid)
    life = lifecycle.sample_metrics(myr, int(watch["plates"]))
    row = {
        "myr": myr,
        **ep_scores,
        **established_slab_ages(world),
        "p1_site_median_age_myr": float(np.median(p1_ages)) if len(p1_ages) else float("nan"),
        "p1_site_count": int(len(p1_ages)),
        "non_attached_consumed_area_share_cum": (
            cum["non_attached_area"] / cum["fronted_ocean_area"] if cum["fronted_ocean_area"] > 0.0 else 0.0
        ),
        "unfronted_routed_volume_share_cum": (
            cum["unfronted_hm"] / cum["routed_hm"] if cum["routed_hm"] > 0.0 else 0.0
        ),
        "splits_per_100myr": hooks.splits_count / (myr / 100.0),
        "merges_per_100myr": hooks.merges_count / (myr / 100.0),
        **life,
        **watch,
    }
    if speed_eval is not None:
        row.update(speed_eval(world, seed, myr))
    return row


def run_seed(args: argparse.Namespace) -> dict:
    import calibrate_plate_forces as cal
    from app import collision_polarity as cp
    from app import healpix_grid, rift_damage, torque
    from app import world as world_module
    from app.elevation_lines import line_spacing_rad

    setting = cal.load_setting(args.settings, args.setting)
    resolved_knobs = _resolve_scorer_knobs(args, setting)
    run_config = {
        "setting": args.setting,
        "years_myr": float(args.years),
        "step_myr": float(args.step_myr),
        "node_density": float(args.node_density),
        "pull_mode": getattr(args, "pull_mode", "default"),
        "flow_mode": getattr(args, "flow_mode", "default"),
        "match_rms_cm_per_yr": getattr(args, "match_rms_cm_per_yr", None),
        "f_seed": getattr(args, "f_seed", None),
        "t_dead_myr": getattr(args, "t_dead_myr", None),
        "world_knobs": resolved_knobs,
    }
    freeze_manifest = getattr(args, "final_heldout_after_freeze", None)
    if int(args.seed) in refused_seeds(
        allow_heldout=freeze_manifest is not None, freeze_manifest=freeze_manifest, active_config=run_config
    ):
        sys.exit(f"seed {args.seed} is held out (pass --final-heldout-after-freeze MANIFEST only after freeze)")

    t_gen0 = time.perf_counter()
    world, effective_knobs = _build_world_for_scorer(args, cal, setting, resolved_knobs)
    gen_s = time.perf_counter() - t_gen0

    spacing = line_spacing_rad(world.node_density)
    bin_rad = cp.EVIDENCE_BIN_SPACINGS * spacing
    tracker = OfflineFrontTracker(spacing_rad=spacing, episode_gap_myr=EPISODE_GAP_MYR, chunk_m=args.chunk_km * 1e3)
    use_model_lineage = bool(
        getattr(world, "slab_memory", False)
        or getattr(world, "slab_pull_enabled", False)
        or getattr(world, "slab_couplings_enabled", False)
    )
    lineage = FrozenModelLineage(world, spacing_rad=spacing) if use_model_lineage else None
    lifecycle = PlateLifecycleTracker(world)
    grid = healpix_grid.build(16)
    speed_eval = build_speed_acceptance_evaluator(args.pb2002_steps)
    samples_wanted = {round(float(t), 6) for t in args.at}
    steps = round(args.years / args.step_myr)
    max_pos = max((t for t in samples_wanted if t > 0.0), default=0.0)
    total_steps = max(steps, round(max_pos / args.step_myr) + 1) if max_pos > 0.0 else steps
    pending_sample: tuple[str, dict] | None = None

    cum = {"routed_hm": 0.0, "unfronted_hm": 0.0, "fronted_ocean_area": 0.0, "non_attached_area": 0.0}
    scorer_s, step_sim_s = 0.0, 0.0
    site_history: list[tuple[float, np.ndarray]] = []
    samples: dict[str, dict] = {}
    since_elapsed = world.elapsed_years
    step_ref, myr_ref = [1], [args.step_myr]
    horizon_totals: dict | None = None

    recorder = None
    if setting["split_method"] == "rift_lines":
        import rift_line_recorder as rec

        recorder = rec.Recorder(rift_damage.runtime(world).params.eps_cand)

    if 0.0 in samples_wanted and speed_eval is not None:
        samples["0"] = speed_eval(world, args.seed, 0.0)

    with _ScorerHooks(args, lifecycle, step_ref, myr_ref) as hooks, RetreatCaptureTap() as retreat_tap:
        for k in range(1, total_steps + 1):
            myr = round(k * args.step_myr, 6)
            step_ref[0] = k
            myr_ref[0] = myr
            max_rate = max((float(np.linalg.norm(p.omega)) for p in world.plates if p.node_count() > 0), default=0.0)
            max_shift_rad = max_rate * args.step_myr * 1e6
            pre_snaps = lineage.snapshot_pre_rotation(world, max_shift_rad) if lineage is not None else None
            lifecycle.record_step_areas(world)

            captures: list[dict] = []
            retreat_tap.step_removals.clear()
            torque.SOLVE_CAPTURE = captures
            t0 = time.perf_counter()
            try:
                world_module.step_world(world, args.step_myr * 1e6)
            finally:
                torque.SOLVE_CAPTURE = None
            if k <= steps:
                step_sim_s += time.perf_counter() - t0
            if recorder is not None and k <= steps:
                recorder.observe(world, args.step_myr * 1e6)

            t_sc0 = time.perf_counter()
            built = build_offline_fronts(captures, spacing, chunk_m=args.chunk_km * 1e3)
            if pending_sample is not None:
                _finalize_pending_sample(pending_sample, captures, built, samples)
                pending_sample = None
            if k > steps:
                scorer_s += time.perf_counter() - t_sc0
                break

            since_elapsed, site_pts = world.elapsed_years, _collect_upper_sites(world, since_elapsed)
            site_history.append((myr, site_pts))

            if lineage is not None and pre_snaps is not None:
                def _match_init(ch, _sn=pre_snaps, _ms=max_shift_rad):
                    return lineage.match_chunk(ch, _sn, _ms)[0]

                def _match_side(ch, prev_side=None, _sn=pre_snaps, _ms=max_shift_rad):
                    return lineage.match_chunk(ch, _sn, _ms, prev_side=prev_side)[1]

                att = tracker.step(
                    myr, built["fronts"], retreat_tap.step_removals, max_shift_rad=max_shift_rad,
                    model_initial_matcher=_match_init, model_attached_side=_match_side,
                )
            else:
                att = tracker.step(myr, built["fronts"], retreat_tap.step_removals, max_shift_rad=max_shift_rad)

            cum["routed_hm"] += att["routed_hm_volume_m3"]
            cum["unfronted_hm"] += att["unfronted_hm_volume_m3"]
            cum["fronted_ocean_area"] += att["fronted_ocean_area_m2"]
            cum["non_attached_area"] += att["non_attached_ocean_area_m2"]

            if myr in samples_wanted:
                row = _assemble_sample_row(
                    world, myr, built["fronts"], tracker, lifecycle, grid,
                    site_history, bin_rad, args.step_myr, cum, hooks, speed_eval, args.seed,
                )
                key = str(int(myr)) if float(myr).is_integer() else str(myr)
                pending_sample = (key, row)
            if k == steps:
                sat_steps = int(getattr(world, "slab_flow_saturated_steps", 0))
                tot_flow_steps = int(getattr(world, "slab_flow_total_steps", 0))
                life_end = lifecycle.sample_metrics(
                    max(steps * args.step_myr, 1e-9), sum(1 for p in world.plates if p.node_count() > 0)
                )
                horizon_totals = {
                    "splits": hooks.splits_count,
                    "merges": hooks.merges_count,
                    "routed_hm_volume_m3": cum["routed_hm"],
                    "unfronted_hm_volume_m3": cum["unfronted_hm"],
                    "fronted_ocean_area_m2": cum["fronted_ocean_area"],
                    "non_attached_ocean_area_m2": cum["non_attached_area"],
                    "slab_flow_saturated_steps": sat_steps,
                    "slab_flow_total_steps": tot_flow_steps,
                    "slab_flow_saturation_share": sat_steps / tot_flow_steps if tot_flow_steps > 0 else 0.0,
                    "plates_0myr": life_end["plates_0myr"],
                    "births_rift_split": life_end["births_rift_split"],
                    "births_defrag_spawn": life_end["births_defrag_spawn"],
                    "deaths_subducted": life_end["deaths_subducted"],
                    "deaths_negligible": life_end["deaths_negligible"],
                    "deaths_merged": life_end["deaths_merged"],
                    "median_plate_lifetime_myr": life_end["median_plate_lifetime_myr"],
                    "median_small_plate_lifetime_myr": life_end["median_small_plate_lifetime_myr"],
                }
            scorer_s += time.perf_counter() - t_sc0
            if k % 25 == 0 or myr in samples_wanted:
                print(json.dumps({
                    "seed": args.seed, "myr": myr, "plates": len(world.plates), "fronts": len(built["fronts"]),
                    "sim_s": round(step_sim_s, 1), "scorer_s": round(scorer_s, 2),
                }), flush=True)

    result = {
        "protocol": "RFC0023-slab-scorer-v2",
        "seed": int(args.seed),
        "setting": args.setting,
        "years_myr": float(steps * args.step_myr),
        "step_myr": float(args.step_myr),
        "node_density": float(args.node_density),
        "chunk_km": float(args.chunk_km),
        "run_config": {
            "pull_mode": getattr(args, "pull_mode", "default"),
            "flow_mode": getattr(args, "flow_mode", "default"),
            "match_rms_cm_per_yr": getattr(args, "match_rms_cm_per_yr", None),
            "f_seed": getattr(args, "f_seed", None),
            "t_dead_myr": getattr(args, "t_dead_myr", None),
            "world_knobs": effective_knobs,
        },
        "timings": {
            "generate_s": gen_s,
            "step_sim_s": step_sim_s,
            "scorer_s": scorer_s,
            "scorer_share_of_step": scorer_s / step_sim_s if step_sim_s > 0.0 else 0.0,
            "scorer_ms_per_step": 1e3 * scorer_s / max(steps, 1),
        },
        "totals": horizon_totals if horizon_totals is not None else {},
        "samples": samples,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=1) + "\n")
    return result


def validate_against_p1(runs: list[dict], p1_path: Path, setting: str = "flow4-brake0.5") -> dict:
    """Compare per-seed S2 and S1 on RFC 0018's 5 stage-1 seeds against P1 (`analysis/issue1170/trench-persistence.json`)."""
    p1 = json.loads(p1_path.read_text())
    p1_by_seed = {int(r["seed"]): r for r in p1["runs"] if r["setting"] == setting}
    by_seed = {int(r["seed"]): r for r in runs if r["setting"] == setting and int(r["seed"]) in p1_by_seed}
    checks = []
    max_s2_diff = 0.0
    all_s2_within_002 = True
    all_s1_in_bounds = True
    age_unsaturated = True
    for seed, run in sorted(by_seed.items()):
        p1_run = p1_by_seed[seed]
        for t in ("50", "100", "150", "200"):
            if t not in run["samples"] or t not in p1_run["samples"]:
                continue
            s = run["samples"][t]
            ps = p1_run["samples"][t]
            s2 = float(s["s2_area_share_plates_pulled_under_10pct"])
            p1_s2 = float(ps["area_share_plates_pulled_under_10pct"])
            s2_diff = abs(s2 - p1_s2)
            max_s2_diff = max(max_s2_diff, s2_diff)
            s2_ok = s2_diff <= 0.02
            all_s2_within_002 = all_s2_within_002 and s2_ok

            s1 = float(s["s1_pulling_share_once"])
            lo = float(ps["pulling_share_once_lower"])
            hi = float(ps["pulling_share_once_upper"])
            s1_ok = lo <= s1 <= hi
            all_s1_in_bounds = all_s1_in_bounds and s1_ok

            ep_age = float(s["trench_age_all_median_myr"])
            p1_track_age = float(ps["median_trench_age_myr"])
            if float(t) >= 100.0 and ep_age >= float(t) - 5.0:
                age_unsaturated = False
            checks.append({
                "seed": seed, "myr": int(t),
                "s2": s2, "p1_s2": p1_s2, "s2_diff": s2_diff, "s2_within_0.02": s2_ok,
                "s1": s1, "p1_s1_lower": lo, "p1_s1_upper": hi, "s1_in_p1_interval": s1_ok,
                "trench_age_all_median_myr": ep_age, "p1_track_age_myr": p1_track_age,
                "p1_site_median_age_myr": float(s["p1_site_median_age_myr"]),
                "historical_p1_site_median_age_myr": float(ps["site_median_age_myr"]),
            })
    return {
        "setting": setting,
        "seeds_compared": sorted(by_seed),
        "n_Seed_samples": len(checks),
        "max_abs_s2_diff": max_s2_diff,
        "all_s2_within_0.02": all_s2_within_002,
        "all_s1_inside_p1_interval": all_s1_in_bounds,
        "all_trench_age_unsaturated": age_unsaturated,
        "passed": bool(by_seed) and all_s2_within_002 and all_s1_in_bounds and age_unsaturated,
        "per_seed_sample": checks,
    }


def _aggregate_sample_rows(rows: list[dict]) -> dict[str, float | int | None]:
    med_row: dict[str, float | int | None] = {"n_worlds": len(rows)}
    numeric_keys = [k for k, v in rows[0].items() if k != "myr" and isinstance(v, (int, float)) and not isinstance(v, bool)]
    for nk in numeric_keys:
        vals = [float(row[nk]) for row in rows if nk in row and np.isfinite(row[nk])]
        med_row[nk] = float(np.median(vals)) if vals else None
    if "mean_crust_speed_cm_per_yr" in rows[0]:
        speeds = [float(row["mean_crust_speed_cm_per_yr"]) for row in rows if np.isfinite(row.get("mean_crust_speed_cm_per_yr", float("nan")))]
        if speeds and min(speeds) > 0.0:
            med_row["fastest_to_slowest_world_speed_ratio"] = float(max(speeds) / min(speeds))
    if "speed_998_accepted" in rows[0]:
        med_row["speed_998_accepted_count"] = int(sum(bool(row["speed_998_accepted"]) for row in rows))
        med_row["speed_998_accepted_v1_count"] = int(sum(bool(row["speed_998_accepted_v1_one_sided"]) for row in rows))
    for key in ("fresh_trench_age_fail_closed", "established_slab_age_fail_closed"):
        if key in rows[0]:
            med_row[f"{key}_count"] = int(sum(bool(row.get(key, False)) for row in rows))
    return med_row


def summarize_runs(runs: list[dict], flow_rms: dict | None = None, p1_path: Path | None = None) -> dict:
    """Aggregate per-seed `slab_scorer.py run` JSON files into cohort medians, speed ratios, and Gate S3 checks."""
    by_setting: dict[str, dict] = {}
    for setting in sorted({r["setting"] for r in runs}):
        group = sorted((r for r in runs if r["setting"] == setting), key=lambda r: int(r["seed"]))
        sample_keys = sorted({k for r in group for k in r["samples"]}, key=float)
        medians = {
            sk: _aggregate_sample_rows(rows)
            for sk in sample_keys
            if (rows := [r["samples"][sk] for r in group if sk in r["samples"]])
        }
        shares = [float(r["timings"]["scorer_share_of_step"]) for r in group]
        ms = [float(r["timings"]["scorer_ms_per_step"]) for r in group]
        sim_s = [float(r["timings"]["step_sim_s"]) for r in group]
        sat_steps = sum(int(r.get("totals", {}).get("slab_flow_saturated_steps", 0)) for r in group)
        tot_steps = sum(int(r.get("totals", {}).get("slab_flow_total_steps", 0)) for r in group)
        by_setting[setting] = {
            "n_seeds": len(group),
            "seeds": [int(r["seed"]) for r in group],
            "cost": {
                "median_step_sim_s": float(np.median(sim_s)),
                "median_scorer_ms_per_step": float(np.median(ms)),
                "median_scorer_share_of_step": float(np.median(shares)),
                "slab_flow_saturated_steps": sat_steps,
                "slab_flow_total_steps": tot_steps,
                "slab_flow_saturation_share": sat_steps / tot_steps if tot_steps > 0 else 0.0,
            },
            "median_over_seeds": medians,
        }
    out: dict = {"protocol": "RFC0023-slab-scorer-summary-v2", "summary": by_setting}
    if flow_rms is not None:
        out["flow_rms_constants"] = {k: v for k, v in flow_rms.items() if k != "per_seed"}
    if p1_path is not None:
        out["p1_validation"] = validate_against_p1(runs, p1_path)
    out["runs"] = runs
    return out


def cmd_flow_rms(args: argparse.Namespace) -> None:
    seeds = args.seeds or [int(s) for s in json.loads(args.seeds_file.read_text())[args.seed_key]]
    res = measure_flow_rms_cm_per_yr(seeds, nside=args.nside)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(res, indent=1) + "\n")
    print(json.dumps({k: v for k, v in res.items() if k != "per_seed"}, indent=1))


def cmd_k_suction_ref(args: argparse.Namespace) -> None:
    import calibrate_plate_forces as cal
    from app import healpix_grid, mantle, slabs
    from app import world as world_module

    seeds = args.seeds or [int(s) for s in json.loads(args.seeds_file.read_text())[args.seed_key]]
    target_cm = _load_pooled_x1_rms_cm_per_yr() if args.target_rms_cm_per_yr is None else float(args.target_rms_cm_per_yr)
    target_rad = mantle.cm_per_yr_to_rad_per_yr(target_cm)
    setting = cal.load_setting(args.settings, args.setting)
    grid_xyz = healpix_grid.build(16).world_xyz
    t0 = time.perf_counter()
    sum_sq = 0.0
    n_pix_tot = 0
    per_seed = []
    for s in seeds:
        w = world_module.generate_world(
            int(s), node_density=args.node_density, slab_memory=False, slab_f_seed=args.f_seed,
            z_pull_m=args.z_pull_m, z_att_m=args.z_att_m, slab_flow_f0_rad=args.f0_rad,
            age_force_column=bool(setting["world_knobs"].get("age_force_column", True)),
        )
        w.slab_attached_flow = args.slab_attached_flow
        src_pos, src_dep, src_load, _ = slabs.extract_slab_flow_sources(w)
        grid_v = mantle.evaluate_slab_sources_at(
            grid_xyz, src_pos, src_dep, src_load,
            k_suction=1.0, z_att_m=float(w.z_att_m), f0_rad=float(w.slab_flow_f0_rad),
        )
        sq = float(np.sum(grid_v * grid_v))
        sum_sq += sq
        n_pix_tot += len(grid_v)
        per_seed.append({
            "seed": int(s), "sources": int(len(src_pos)),
            "unit_rms_rad_yr": float(math.sqrt(sq / max(len(grid_v), 1))),
        })
    pooled_unit_rms = math.sqrt(sum_sq / max(n_pix_tot, 1))
    k_ref = target_rad / pooled_unit_rms
    out = {
        "protocol": "RFC0023-Stage2b-k-suction-ref-v1",
        "target_rms_x1_cm_per_yr": target_cm,
        "target_rms_x1_rad_per_yr": target_rad,
        "k_suction_ref_rad_yr_per_n": k_ref,
        "pooled_unit_rms_rad_per_yr": pooled_unit_rms,
        "elapsed_s": round(time.perf_counter() - t0, 2),
        "recipe": {
            "seeds_file": str(args.seeds_file),
            "n_seeds": len(seeds),
            "t_myr": 0.0,
            "node_density": float(args.node_density),
            "slab_f_seed": float(args.f_seed),
            "slab_attached_flow": args.slab_attached_flow,
            "z_pull_m": float(args.z_pull_m),
            "z_att_m": float(args.z_att_m),
            "f0_rad": float(args.f0_rad),
            "settings_file": str(args.settings),
            "setting": args.setting,
            "age_force_column": bool(setting["world_knobs"].get("age_force_column", True)),
            "plates_only": True,
        },
        "per_seed": per_seed,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(out, indent=1) + "\n")
    print(json.dumps({k: v for k, v in out.items() if k != "per_seed"}, indent=1))


def cmd_queue(args: argparse.Namespace) -> None:
    seeds = args.seeds or [int(s) for s in json.loads(args.seeds_file.read_text())[args.seed_key]]
    args.out.mkdir(parents=True, exist_ok=True)
    extra: list[str] = []
    if args.pb2002_steps is not None:
        extra += ["--pb2002-steps", str(args.pb2002_steps)]
    if args.final_heldout_after_freeze is not None:
        extra += ["--final-heldout-after-freeze", str(args.final_heldout_after_freeze)]
    if args.pull_mode != "default":
        extra += ["--pull-mode", args.pull_mode]
    if args.flow_mode != "default":
        extra += ["--flow-mode", args.flow_mode]
    if args.match_rms_cm_per_yr is not None:
        extra += ["--match-rms-cm-per-yr", str(args.match_rms_cm_per_yr)]
    if args.f_seed is not None:
        extra += ["--f-seed", str(args.f_seed)]
    if args.t_dead_myr is not None:
        extra += ["--t-dead-myr", str(args.t_dead_myr)]
    if args.world_knobs is not None:
        extra += ["--world-knobs", args.world_knobs]

    for idx, seed in enumerate(seeds, start=1):
        target = args.out / f"{seed}.json"
        if target.exists():
            print(f"[{idx}/{len(seeds)}] seed {seed}: exists, skipping", flush=True)
            continue
        cmd = [
            sys.executable, str(Path(__file__).resolve()), "run",
            "--settings", str(args.settings), "--setting", args.setting, "--seed", str(seed),
            "--years", str(args.years), "--step-myr", str(args.step_myr),
            "--node-density", str(args.node_density), "--chunk-km", str(args.chunk_km),
            "--at", *(str(t) for t in args.at), *extra, "--out", str(target),
        ]
        print(f"[{idx}/{len(seeds)}] running seed {seed} -> {target}", flush=True)
        rc = subprocess.run(cmd).returncode
        if rc != 0:
            sys.exit(f"seed {seed} failed with exit code {rc}")


def cmd_summarize(args: argparse.Namespace) -> None:
    files = sorted(p for p in args.runs.glob("*.json") if p.stem.isdigit())
    if args.seeds_file is not None:
        allow = {int(s) for s in json.loads(args.seeds_file.read_text())[args.seed_key]}
        files = [p for p in files if int(p.stem) in allow]
    runs = [json.loads(p.read_text()) for p in files]
    flow_rms = json.loads(args.flow_rms.read_text()) if args.flow_rms else None
    result = summarize_runs(runs, flow_rms=flow_rms, p1_path=args.p1)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps({k: v for k, v in result.items() if k != "runs"}, indent=1))


def build_arg_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    f = sub.add_parser("flow-rms")
    f.add_argument("--seeds-file", type=Path, default=REPO / "analysis/issue958/development-seeds.json")
    f.add_argument("--seed-key", default="seeds")
    f.add_argument("--seeds", type=int, nargs="*")
    f.add_argument("--nside", type=int, default=16)
    f.add_argument("--out", type=Path, required=True)
    f.set_defaults(fn=cmd_flow_rms)

    kr = sub.add_parser("k-suction-ref")
    kr.add_argument("--settings", type=Path, default=REPO / "analysis/issue1170/settings.json")
    kr.add_argument("--setting", default="flow4-brake0.5")
    kr.add_argument("--seeds-file", type=Path, default=REPO / "analysis/issue958/development-seeds.json")
    kr.add_argument("--seed-key", default="seeds")
    kr.add_argument("--seeds", type=int, nargs="*")
    kr.add_argument("--node-density", type=float, default=1.0)
    kr.add_argument("--f-seed", type=float, default=0.20)
    kr.add_argument("--slab-attached-flow", default="split")
    kr.add_argument("--z-pull-m", type=float, default=212_000.0)
    kr.add_argument("--z-att-m", type=float, default=1_000_000.0)
    kr.add_argument("--f0-rad", type=float, default=0.4)
    kr.add_argument("--target-rms-cm-per-yr", type=float)
    kr.add_argument("--out", type=Path, default=REPO / "analysis/rfc0023/k-suction-ref.json")
    kr.set_defaults(fn=cmd_k_suction_ref)

    for name, fn in (("run", run_seed), ("queue", cmd_queue)):
        p = sub.add_parser(name)
        p.add_argument("--settings", type=Path, required=True)
        p.add_argument("--setting", required=True)
        if name == "run":
            p.add_argument("--seed", type=int, required=True)
        else:
            p.add_argument("--seeds-file", type=Path, default=REPO / "analysis/issue958/development-seeds.json")
            p.add_argument("--seed-key", default="seeds")
            p.add_argument("--seeds", type=int, nargs="*")
        p.add_argument("--years", type=float, default=200.0)
        p.add_argument("--step-myr", type=float, default=1.0)
        p.add_argument("--node-density", type=float, default=1.0)
        p.add_argument("--chunk-km", type=float, default=1250.0)
        p.add_argument("--at", type=float, nargs="+", default=[0.0, 50.0, 100.0, 150.0, 200.0])
        p.add_argument("--pb2002-steps", type=Path)
        p.add_argument("--final-heldout-after-freeze", type=Path)
        p.add_argument("--pull-mode", choices=("default", "a1m-closing", "flat-rung3"), default="default")
        p.add_argument("--flow-mode", choices=("default", "amplitude-matched-random", "scrambled-slab"), default="default")
        p.add_argument("--match-rms-cm-per-yr", type=float)
        p.add_argument("--f-seed", type=float)
        p.add_argument("--t-dead-myr", type=float)
        p.add_argument("--world-knobs", type=str)
        p.add_argument("--out", type=Path, required=True)
        p.set_defaults(fn=fn)

    s = sub.add_parser("summarize")
    s.add_argument("--runs", type=Path, required=True)
    s.add_argument("--seeds-file", type=Path)
    s.add_argument("--seed-key", default="seeds")
    s.add_argument("--flow-rms", type=Path)
    s.add_argument("--p1", type=Path)
    s.add_argument("--out", type=Path, required=True)
    s.set_defaults(fn=cmd_summarize)
    return ap


def main() -> None:
    args = build_arg_parser().parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
