"""Probe A (#1274): real passes between Earth-map nodes, from 60-arc-second ETOPO bed.

Read-only. Compares the fine-scale truth of where water ponds with four coarse versions
of the save's nodes: centre sample (production), area mean, 10th percentile, and area mean
with fine edge passes. See the preregistration and its amendment on #1274.

Usage:
  backend/.venv/bin/python analysis/issue1274/probe_a_passes.py \
      --nodes NODES.npz --bed BED.tif --surface SURFACE.tif --out-dir DIR
"""

from __future__ import annotations

import argparse
import hashlib
import heapq
import json
import time
from pathlib import Path

import numpy as np
from numba import njit
from PIL import Image
from scipy import ndimage
from scipy.spatial import cKDTree
from scipy.stats import spearmanr

R_KM = 6371.0
PX_PER_DEG = 60
PONDED_DEPTH_M = 1.0
OCEAN_COMPONENT_MIN_KM2 = 1.0e6
SOUTH_LIMIT_DEG = -60.0
ICE_RULE_MIN_M = 5.0
ICE_RULE_BED_MIN_M = -500.0
NAMED_RADIUS_DEG = 3.0
BLACK_SEA_LATLON = (43.5, 34.0)

REAL_CLOSED = {
    "Caspian": (42.0, 50.0), "Aral": (45.0, 60.0), "Great Basin": (40.0, -117.0),
    "Lake Eyre": (-28.5, 137.5), "Chad": (13.0, 14.0), "Tarim": (40.0, 83.0),
}
SPURIOUS = {
    "Pannonian": (46.5, 20.0), "Columbia": (46.0, -118.0), "Amazon E": (-3.0, -57.0),
    "Amazon W": (0.0, -63.0), "Lower Egypt": (24.0, 31.0),
}

# 8 neighbours; index d and its opposite 7 - d.
DR = np.array([-1, -1, -1, 0, 0, 1, 1, 1], dtype=np.int64)
DC = np.array([-1, 0, 1, -1, 1, -1, 0, 1], dtype=np.int64)


def log(msg: str, t0: float) -> None:
    print(f"[{time.time() - t0:7.1f} s] {msg}", flush=True)


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 24), b""):
            h.update(chunk)
    return h.hexdigest()


def load_tif(path: Path) -> np.ndarray:
    Image.MAX_IMAGE_PIXELS = None
    with Image.open(path) as img:
        return np.asarray(img, dtype=np.float32)


def row_lat_deg(h: int) -> np.ndarray:
    return 90.0 - (np.arange(h) + 0.5) / PX_PER_DEG


def row_area_km2(h: int) -> np.ndarray:
    d = np.radians(1.0 / PX_PER_DEG)
    return (R_KM * d) ** 2 * np.cos(np.radians(row_lat_deg(h)))


def great_circle_deg(lat1, lon1, lat2, lon2):
    a, b = np.radians(lat1), np.radians(lat2)
    c = np.sin(a) * np.sin(b) + np.cos(a) * np.cos(b) * np.cos(np.radians(lon1 - lon2))
    return np.degrees(np.arccos(np.clip(c, -1.0, 1.0)))


# ---------------------------------------------------------------- fine ocean


def fine_ocean_mask(z: np.ndarray, south_rows: int) -> np.ndarray:
    h, w = z.shape
    below = z <= 0.0
    below[h - south_rows:, :] = True
    labels, n = ndimage.label(below, structure=np.ones((3, 3), dtype=bool))
    # Merge components across the date line (columns 0 and w-1).
    parent = np.arange(n + 1)

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    left, right = labels[:, 0], labels[:, -1]
    for dr in (-1, 0, 1):
        r_shift = np.roll(right, dr)
        both = (left > 0) & (r_shift > 0)
        for a, b in zip(left[both], r_shift[both]):
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[ra] = rb
    roots = np.array([find(i) for i in range(n + 1)])
    area_row = row_area_km2(h)
    comp_area = np.zeros(n + 1)
    for r0 in range(0, h, 600):
        lab = roots[labels[r0:r0 + 600]]
        comp_area += np.bincount(lab.ravel(), weights=np.repeat(area_row[r0:r0 + 600], w), minlength=n + 1)
    keep = comp_area >= OCEAN_COMPONENT_MIN_KM2
    keep[0] = False
    south_roots = np.unique(roots[labels[h - south_rows:, :]])
    keep[south_roots[south_roots > 0]] = True
    ocean = np.zeros_like(below)
    for r0 in range(0, h, 600):
        ocean[r0:r0 + 600] = keep[roots[labels[r0:r0 + 600]]]
    return ocean


# ---------------------------------------------------------------- priority flood


@njit(cache=True)
def _heap_push(hk, hv, n, key, val):
    i = n
    hk[i] = key
    hv[i] = val
    while i > 0:
        p = (i - 1) >> 1
        if hk[p] <= hk[i]:
            break
        hk[p], hk[i] = hk[i], hk[p]
        hv[p], hv[i] = hv[i], hv[p]
        i = p
    return n + 1


@njit(cache=True)
def _heap_pop(hk, hv, n):
    val = hv[0]
    n -= 1
    hk[0] = hk[n]
    hv[0] = hv[n]
    i = 0
    while True:
        lft = 2 * i + 1
        if lft >= n:
            break
        m = lft
        if lft + 1 < n and hk[lft + 1] < hk[lft]:
            m = lft + 1
        if hk[i] <= hk[m]:
            break
        hk[m], hk[i] = hk[i], hk[m]
        hv[m], hv[i] = hv[i], hv[m]
        i = m
    return val, n


@njit(cache=True)
def priority_flood(z, ocean, h, w, n_land, heap_cap, queue_cap):
    """Barnes et al. (2014) priority flood with a pit queue. Returns filled heights, the
    direction (0-7) from each land pixel to the pixel that flooded it, and land pop order."""
    filled = z.copy()
    state = np.zeros(h * w, dtype=np.uint8)
    rdir = np.full(h * w, 255, dtype=np.uint8)
    order = np.empty(n_land, dtype=np.int32)
    hk = np.empty(heap_cap, dtype=np.float32)
    hv = np.empty(heap_cap, dtype=np.int32)
    hn = 0
    q = np.empty(queue_cap, dtype=np.int32)
    qh = 0
    qn = 0
    for p in range(h * w):
        if ocean[p]:
            state[p] = 1
    for p in range(h * w):
        if not ocean[p]:
            continue
        r = p // w
        c = p % w
        border = False
        for d in range(8):
            rr = r + DR[d]
            if rr < 0 or rr >= h:
                continue
            cc = (c + DC[d]) % w
            if not ocean[rr * w + cc]:
                border = True
                break
        if border:
            if hn >= heap_cap:
                raise RuntimeError("heap capacity")
            hn = _heap_push(hk, hv, hn, filled[p], p)
    k = 0
    while True:
        if qn > 0:
            p = q[qh]
            qh = (qh + 1) % queue_cap
            qn -= 1
        elif hn > 0:
            p, hn = _heap_pop(hk, hv, hn)
        else:
            break
        if not ocean[p]:
            order[k] = p
            k += 1
        r = p // w
        c = p % w
        for d in range(8):
            rr = r + DR[d]
            if rr < 0 or rr >= h:
                continue
            cc = (c + DC[d]) % w
            nb = rr * w + cc
            if state[nb]:
                continue
            state[nb] = 1
            rdir[nb] = 7 - d
            if filled[nb] <= filled[p]:
                filled[nb] = filled[p]
                if qn >= queue_cap:
                    raise RuntimeError("queue capacity")
                q[(qh + qn) % queue_cap] = nb
                qn += 1
            else:
                if hn >= heap_cap:
                    raise RuntimeError("heap capacity")
                hn = _heap_push(hk, hv, hn, filled[nb], nb)
    return filled, rdir, order[:k]


@njit(cache=True)
def flow_accumulate(order, rdir, ocean, area_px, h, w):
    acc = np.zeros(h * w, dtype=np.float32)
    for i in range(len(order)):
        p = order[i]
        acc[p] = area_px[p // w]
    for i in range(len(order) - 1, -1, -1):
        p = order[i]
        d = rdir[p]
        r = p // w + DR[d]
        c = (p % w + DC[d]) % w
        nb = r * w + c
        if not ocean[nb]:
            acc[nb] += acc[p]
    return acc


@njit(cache=True)
def boundary_pairs(z, node_of, h, w, n_nodes, count_only, keys, vals):
    """Every 8-adjacent pixel pair whose nodes differ: key (min*N + max) and the higher z."""
    m = 0
    for r in range(h):
        for c in range(w):
            p = r * w + c
            a = node_of[p]
            if a < 0:
                continue
            for d in range(4, 8):  # E, SW, S, SE: each unordered pair once
                rr = r + DR[d]
                if rr >= h:
                    continue
                cc = (c + DC[d]) % w
                nb = rr * w + cc
                b = node_of[nb]
                if b < 0 or b == a:
                    continue
                if not count_only:
                    lo = min(a, b)
                    hi = max(a, b)
                    keys[m] = np.int64(lo) * n_nodes + hi
                    vals[m] = max(z[p], z[nb])
                m += 1
    return m


@njit(cache=True)
def flow_crossings(order, rdir, node_of, acc, h, w, n_nodes, count_only, keys, vals):
    m = 0
    for i in range(len(order)):
        p = order[i]
        a = node_of[p]
        if a < 0:
            continue
        d = rdir[p]
        r = p // w + DR[d]
        c = (p % w + DC[d]) % w
        b = node_of[r * w + c]
        if b < 0 or b == a:
            continue
        if not count_only:
            lo = min(a, b)
            hi = max(a, b)
            keys[m] = np.int64(lo) * n_nodes + hi
            vals[m] = acc[p]
        m += 1
    return m


def reduce_by_key(keys, vals, op):
    order = np.argsort(keys, kind="stable")
    keys, vals = keys[order], vals[order]
    starts = np.flatnonzero(np.r_[True, keys[1:] != keys[:-1]])
    return keys[starts], op.reduceat(vals, starts)


# ---------------------------------------------------------------- coarse flood


def coarse_outlet_levels(n, edges_a, edges_b, cross, is_ocean):
    """Minimax outlet level per node: lowest possible highest crossing on a path to ocean."""
    nbr_ptr = np.zeros(n + 1, dtype=np.int64)
    a = np.r_[edges_a, edges_b]
    b = np.r_[edges_b, edges_a]
    x = np.r_[cross, cross]
    order = np.argsort(a, kind="stable")
    a, b, x = a[order], b[order], x[order]
    np.add.at(nbr_ptr, a + 1, 1)
    nbr_ptr = np.cumsum(nbr_ptr)
    level = np.full(n, np.inf)
    done = np.zeros(n, dtype=bool)
    heap = [(-np.inf, int(i)) for i in np.flatnonzero(is_ocean)]
    for i in np.flatnonzero(is_ocean):
        level[i] = -np.inf
    heapq.heapify(heap)
    while heap:
        lv, u = heapq.heappop(heap)
        if done[u]:
            continue
        done[u] = True
        for k in range(nbr_ptr[u], nbr_ptr[u + 1]):
            v = b[k]
            if done[v]:
                continue
            nl = max(x[k], lv)
            if nl < level[v]:
                level[v] = nl
                heapq.heappush(heap, (nl, int(v)))
    return level


def graph_components(mask, edges_a, edges_b, n):
    keep = mask[edges_a] & mask[edges_b]
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    g = coo_matrix((np.ones(keep.sum()), (edges_a[keep], edges_b[keep])), shape=(n, n))
    _, lab = connected_components(g, directed=False)
    return lab


# ---------------------------------------------------------------- main


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--nodes", type=Path, required=True)
    ap.add_argument("--bed", type=Path, required=True)
    ap.add_argument("--surface", type=Path, required=True)
    ap.add_argument("--out-dir", type=Path, required=True)
    args = ap.parse_args()
    args.out_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    nd = np.load(args.nodes)
    pts, z_save, areas = nd["points"], nd["elevation"], nd["areas_m2"] / 1e6
    is_ocean, nbr = nd["is_ocean"], nd["neighbor_idx"]
    n = len(pts)
    node_lat = np.degrees(np.arcsin(np.clip(pts[:, 2], -1, 1)))
    node_lon = np.degrees(np.arctan2(pts[:, 1], pts[:, 0]))

    # Symmetric production graph.
    ea = np.repeat(np.arange(n), nbr.shape[1])
    eb = nbr.ravel()
    lo, hi = np.minimum(ea, eb), np.maximum(ea, eb)
    ekey = np.unique(lo.astype(np.int64) * n + hi)
    edges_a, edges_b = (ekey // n).astype(np.int64), (ekey % n).astype(np.int64)
    log(f"graph: {n} nodes, {len(ekey)} undirected edges", t0)

    # Black Sea component of the save (below sea level, not ocean), excluded from metrics.
    below_land = (z_save <= 0.0) & ~is_ocean
    lab = graph_components(below_land, edges_a, edges_b, n)
    bs = int(np.argmin(great_circle_deg(node_lat, node_lon, *BLACK_SEA_LATLON)))
    black_sea = below_land & (lab == lab[bs]) if below_land[bs] else np.zeros(n, dtype=bool)
    log(f"Black Sea component: {black_sea.sum()} nodes, {areas[black_sea].sum():.0f} km2", t0)

    # Fine grids.
    z = load_tif(args.bed)
    h, w = z.shape
    south_rows = int(np.sum(row_lat_deg(h) < SOUTH_LIMIT_DEG))
    surf = load_tif(args.surface)
    ice = ((surf - z) > ICE_RULE_MIN_M) & (z > ICE_RULE_BED_MIN_M)
    del surf
    log(f"loaded {h}x{w}; ice pixels {ice.sum()}", t0)

    ocean = fine_ocean_mask(z, south_rows)
    ocean[h - south_rows:, :] = True
    land = ~ocean
    land[h - south_rows:, :] = False
    log(f"fine ocean done; land pixels {land.sum()}", t0)

    # Assign land pixels and ocean pixels touching land to their nearest node.
    near = ndimage.binary_dilation(land, structure=np.ones((3, 3), dtype=bool))
    near[h - south_rows:, :] = False
    tree = cKDTree(pts)
    node_of = np.full(h * w, -1, dtype=np.int32)
    lat_r, lon_c = np.radians(row_lat_deg(h)), np.radians(-180.0 + (np.arange(w) + 0.5) / PX_PER_DEG)
    idx_all = np.flatnonzero(near.ravel())
    for s in range(0, len(idx_all), 5_000_000):
        idx = idx_all[s:s + 5_000_000]
        la, lo_ = lat_r[idx // w], lon_c[idx % w]
        xyz = np.column_stack((np.cos(la) * np.cos(lo_), np.cos(la) * np.sin(lo_), np.sin(la)))
        node_of[idx] = tree.query(xyz, k=1, workers=8)[1]
    del idx_all, near
    log("node assignment done", t0)

    # Fine truth.
    zf, of = z.ravel(), ocean.ravel()
    filled, rdir, order = priority_flood(zf, of, h, w, int((~of).sum()), 80_000_000, 40_000_000)
    log(f"priority flood done; popped {len(order)} land pixels", t0)
    refill, _, _ = priority_flood(filled, of, h, w, int((~of).sum()), 80_000_000, 40_000_000)
    idempotent = bool(np.array_equal(refill, filled))
    del refill
    log(f"refill idempotent: {idempotent}", t0)
    area_row = row_area_km2(h)
    acc = flow_accumulate(order, rdir, of, area_row, h, w)
    log("flow accumulation done", t0)

    landf = land.ravel()
    icef = ice.ravel()
    ponded = landf & ((filled - zf) > PONDED_DEPTH_M)
    depth = (filled - zf)
    del filled

    # Node statistics over each node's land pixels.
    lidx = np.flatnonzero(landf & (node_of >= 0))
    lnode = node_of[lidx]
    lz = zf[lidx]
    la_ = area_row[lidx // w]
    a_sum = np.bincount(lnode, weights=la_, minlength=n)
    z_mean = np.bincount(lnode, weights=la_ * lz, minlength=n) / np.maximum(a_sum, 1e-12)
    z_sq = np.bincount(lnode, weights=la_ * lz.astype(np.float64) ** 2, minlength=n) / np.maximum(a_sum, 1e-12)
    z_std = np.sqrt(np.maximum(z_sq - z_mean ** 2, 0.0))
    pond_frac = np.bincount(lnode, weights=la_ * ponded[lidx], minlength=n) / np.maximum(a_sum, 1e-12)
    ice_frac = np.bincount(lnode, weights=la_ * icef[lidx], minlength=n) / np.maximum(a_sum, 1e-12)
    srt = np.lexsort((lz, lnode))
    s_node, s_z = lnode[srt], lz[srt]
    starts = np.searchsorted(s_node, np.arange(n), side="left")
    ends = np.searchsorted(s_node, np.arange(n), side="right")
    cnt = ends - starts
    has = cnt > 0
    p10 = np.full(n, np.nan)
    p01 = np.full(n, np.nan)
    p10[has] = s_z[starts[has] + np.floor(0.10 * (cnt[has] - 1)).astype(np.int64)]
    p01[has] = s_z[starts[has] + np.floor(0.01 * (cnt[has] - 1)).astype(np.int64)]
    del srt, s_node, s_z, lidx, lnode, lz, la_
    log("node statistics done", t0)

    # Edge passes and flow crossings.
    m = boundary_pairs(zf, node_of, h, w, n, True, np.empty(0, np.int64), np.empty(0, np.float32))
    pk, pv = np.empty(m, np.int64), np.empty(m, np.float32)
    boundary_pairs(zf, node_of, h, w, n, False, pk, pv)
    pk, pv = reduce_by_key(pk, pv, np.minimum)
    m = flow_crossings(order, rdir, node_of, acc, h, w, n, True, np.empty(0, np.int64), np.empty(0, np.float32))
    fk, fv = np.empty(m, np.int64), np.empty(m, np.float32)
    flow_crossings(order, rdir, node_of, acc, h, w, n, False, fk, fv)
    fk, fv = reduce_by_key(fk, fv, np.maximum)
    log(f"passes: {len(pk)} node pairs with a shared boundary; {len(fk)} with a flow crossing", t0)

    pos = np.searchsorted(pk, ekey)
    pos_c = np.minimum(pos, len(pk) - 1)
    has_pass = pk[pos_c] == ekey
    edge_pass = np.where(has_pass, pv[pos_c], np.nan).astype(float)
    fpos = np.minimum(np.searchsorted(fk, ekey), len(fk) - 1)
    edge_flow = np.where(fk[fpos] == ekey, fv[fpos], 0.0).astype(float)

    # Node ground per arm; nodes without fine land pixels keep the save's elevation.
    mean_g = np.where(has, z_mean, z_save)
    p10_g = np.where(has, p10, z_save)
    p01_g = np.where(has, p01, z_save)
    fallback = np.maximum(p01_g[edges_a], p01_g[edges_b])
    edge_cross_pass = np.where(has_pass, edge_pass, fallback)

    arms = {
        "point": (z_save, np.maximum(z_save[edges_a], z_save[edges_b])),
        "mean": (mean_g, np.maximum(mean_g[edges_a], mean_g[edges_b])),
        "low-quantile": (p10_g, np.maximum(p10_g[edges_a], p10_g[edges_b])),
        "edge-pass": (mean_g, edge_cross_pass),
    }

    # Metric masks.
    included = ~is_ocean & ~black_sea & (node_lat >= SOUTH_LIMIT_DEG) & has & (ice_frac < 0.5)
    excl_px = np.zeros(h * w, dtype=bool)
    excl_px[node_of >= 0] = ~included[node_of[node_of >= 0]]
    fine_metric = landf & ~icef & ~excl_px
    fine_area = area_row[np.flatnonzero(fine_metric) // w]
    fine_land_km2 = float(fine_area.sum())
    fine_pond_idx = np.flatnonzero(fine_metric & ponded)
    fine_pond_km2 = float(area_row[fine_pond_idx // w].sum())
    truth_share = fine_pond_km2 / fine_land_km2
    node_truth = pond_frac >= 0.5
    med_area = float(np.median(areas))

    # Truth basins (connected ponded pixels, metric area only).
    pond_grid = (fine_metric & ponded).reshape(h, w)
    blab, nb_ = ndimage.label(pond_grid, structure=np.ones((3, 3), dtype=bool))
    b_area = np.bincount(blab.ravel()[fine_pond_idx], weights=area_row[fine_pond_idx // w], minlength=nb_ + 1)
    del blab, pond_grid
    truth_basins = {"all": int(nb_), "at_least_one_node": int(np.sum(b_area >= med_area))}

    def named(lat0, lon0, fine: bool, ponded_nodes=None):
        if fine:
            r_lo = max(int((90 - (lat0 + NAMED_RADIUS_DEG)) * PX_PER_DEG), 0)
            r_hi = min(int((90 - (lat0 - NAMED_RADIUS_DEG)) * PX_PER_DEG), h)
            sel = fine_pond_idx[(fine_pond_idx // w >= r_lo) & (fine_pond_idx // w < r_hi)]
            plat = row_lat_deg(h)[sel // w]
            plon = -180.0 + (sel % w + 0.5) / PX_PER_DEG
            near_ = great_circle_deg(plat, plon, lat0, lon0) <= NAMED_RADIUS_DEG
            return float(area_row[sel[near_] // w].sum())
        near_ = great_circle_deg(node_lat, node_lon, lat0, lon0) <= NAMED_RADIUS_DEG
        return float(areas[near_ & ponded_nodes & included].sum())

    result = {
        "inputs": {
            "nodes_npz": args.nodes.name, "bed_sha256": sha256(args.bed),
            "surface_sha256": sha256(args.surface),
        },
        "validity": {
            "fine_land_pixels_assigned": bool(np.all(node_of[np.flatnonzero(landf)] >= 0)),
            "refill_idempotent": idempotent,
            "land_nodes_without_fine_land": int(np.sum(~is_ocean & ~has)),
            "fine_area_over_accounting_area_median": float(np.median(a_sum[included] / areas[included])),
            "fine_area_over_accounting_area_p05_p95": [
                float(np.percentile(a_sum[included] / areas[included], 5)),
                float(np.percentile(a_sum[included] / areas[included], 95)),
            ],
            "black_sea_nodes_excluded": int(black_sea.sum()),
            "ice_nodes_excluded": int(np.sum(~is_ocean & has & (ice_frac >= 0.5))),
            "edges_without_shared_boundary": int(np.sum(~has_pass)),
        },
        "truth": {
            "metric_land_km2": fine_land_km2, "ponded_km2": fine_pond_km2, "ponded_share": truth_share,
            "basins": truth_basins,
            "ponded_depth_quantiles_m": {
                q: float(np.percentile(depth[fine_pond_idx], q)) for q in (10, 50, 90)
            },
            "named_ponded_km2": {k: named(*v, fine=True) for k, v in {**REAL_CLOSED, **SPURIOUS}.items()},
        },
        "median_node_area_km2": med_area,
        "arms": {},
    }

    inc_area = float(areas[included].sum())
    point_share = None
    node_out = {"node_truth_frac": pond_frac, "included": included, "z_mean": z_mean, "z_std": z_std}
    for name, (ground, cross) in arms.items():
        level = coarse_outlet_levels(n, edges_a, edges_b, cross, is_ocean)
        pond = ~is_ocean & (level > ground + PONDED_DEPTH_M)
        node_out[f"level_{name}"] = level
        share = float(areas[pond & included].sum() / inc_area)
        if name == "point":
            point_share = share
        lab_ = graph_components(pond & included, edges_a, edges_b, n)
        comp = np.unique(lab_[pond & included])
        sel_ = pond & included
        comp_area = np.bincount(lab_[sel_], weights=areas[sel_])[comp] if len(comp) else np.zeros(0)
        agree = float(areas[included & (pond == node_truth)].sum() / inc_area)
        nbr_ground = ground[nbr]
        nbr_ground = np.where(is_ocean[nbr], np.minimum(nbr_ground, 0.0), nbr_ground)
        pits = int(np.sum(~is_ocean & np.all(nbr_ground >= ground[:, None], axis=1)))
        result["arms"][name] = {
            "ponded_share": share,
            "basins": {"all": int(len(comp)), "at_least_one_node": int(np.sum(comp_area >= med_area))},
            "agreement": agree,
            "land_local_minima": pits,
            "named_ponded_km2": {
                k: named(*v, fine=False, ponded_nodes=pond) for k, v in {**REAL_CLOSED, **SPURIOUS}.items()
            },
        }
    for name, arm in result["arms"].items():
        denom = point_share - truth_share
        arm["gap_closed"] = float((point_share - arm["ponded_share"]) / denom) if denom != 0 else None
        arm["real_closed_kept"] = int(sum(arm["named_ponded_km2"][k] >= med_area for k in REAL_CLOSED))
        arm["spurious_opened"] = int(sum(arm["named_ponded_km2"][k] < med_area for k in SPURIOUS))
    t = result["truth"]
    t["real_closed_ponded"] = int(sum(t["named_ponded_km2"][k] >= med_area for k in REAL_CLOSED))
    t["spurious_ponded"] = int(sum(t["named_ponded_km2"][k] >= med_area for k in SPURIOUS))

    # Calibration on land-land edges with a real shared boundary.
    ll = included[edges_a] & included[edges_b] & has_pass
    offset = np.maximum(mean_g[edges_a], mean_g[edges_b])[ll] - edge_pass[ll]
    relief = 0.5 * (z_std[edges_a] + z_std[edges_b])[ll]
    flow = edge_flow[ll]
    rho_relief = spearmanr(offset, relief).statistic
    rho_flow = spearmanr(offset, flow).statistic
    terciles = np.percentile(relief, [33.3, 66.7])
    cls = np.digitize(relief, terciles)
    result["calibration"] = {
        "land_edges": int(ll.sum()),
        "offset_quantiles_m": {q: float(np.percentile(offset, q)) for q in (5, 25, 50, 75, 95)},
        "share_offset_positive": float(np.mean(offset > 0)),
        "spearman_offset_vs_relief": float(rho_relief),
        "spearman_offset_vs_upstream_area": float(rho_flow),
        "relief_tercile_bounds_m": [float(x) for x in terciles],
        "offset_median_by_relief_tercile_m": [float(np.median(offset[cls == i])) for i in range(3)],
        "offset_over_relief_median_by_tercile": [
            float(np.median(offset[cls == i] / np.maximum(relief[cls == i], 1.0))) for i in range(3)
        ],
    }
    flow_bins = [0.0, 1e2, 1e3, 1e4, 1e5, 1e7]
    fcls = np.digitize(flow, flow_bins[1:-1])
    result["calibration"]["offset_median_by_upstream_area_km2"] = {
        f"{flow_bins[i]:g}-{flow_bins[i + 1]:g}": float(np.median(offset[fcls == i])) if np.any(fcls == i) else None
        for i in range(len(flow_bins) - 1)
    }

    (args.out_dir / "probe_a.json").write_text(json.dumps(result, indent=2) + "\n")
    np.savez_compressed(
        args.out_dir / "probe_a_nodes.npz", edges_a=edges_a, edges_b=edges_b, edge_pass=edge_pass,
        edge_flow=edge_flow, p10=p10, **node_out,
    )
    log("done", t0)
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
