"""Probe D (#1274): score Earth-map terrain versions against HydroRIVERS / HydroLAKES, with a
through-node port-graph arm built from 60-arc-second ETOPO.

Read-only. See the preregistration on #1274. Runs with numba (no project code imported).

Usage:
  python analysis/issue1274/probe_d_hydrorivers.py --selftest
  python analysis/issue1274/probe_d_hydrorivers.py --nodes NODES.npz --bed BED.tif --surface SURFACE.tif \
      --rivers reaches_ge1000.npz --lakes lakes_ge1000.npz --out-dir DIR
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np
from numba import njit
from PIL import Image, ImageDraw
from scipy import ndimage
from scipy.spatial import cKDTree

from coarse_fill import coarse_outlet_levels, graph_components
from probe_a_passes import (
    BLACK_SEA_LATLON, DC, DR, ICE_RULE_BED_MIN_M, ICE_RULE_MIN_M, PONDED_DEPTH_M, PX_PER_DEG, SOUTH_LIMIT_DEG,
    _heap_pop, _heap_push, boundary_pairs, fine_ocean_mask, great_circle_deg, load_tif, log, priority_flood,
    reduce_by_key, row_area_km2, row_lat_deg, sha256,
)

MAX_PORTS = 32
LAKE_EXCLUDE_FRACTION = 0.25
BIG_RIVER_KM2 = 100_000.0
BIG_SINK_KM2 = 10_000.0
SINK = 0
NEG = np.float32(-3.0e38)
POS = np.float32(3.0e38)


# ---------------------------------------------------------------- per-node internal passes


@njit(cache=True)
def node_internal(pix, starts, ends, nodes, floor_px, node_of, z, sea_px, h, w):  # noqa: C901
    """For each node in `nodes`: its ports (neighbour node ids, -2 = sea) and the minimax level
    from each source (0 = floor, 1 + k = port k) to each port, searching the node's own pixels."""
    n = len(nodes)
    port_ids = np.full((n, MAX_PORTS), -1, dtype=np.int64)
    n_ports = np.zeros(n, dtype=np.int64)
    mat = np.full((n, MAX_PORTS + 1, MAX_PORTS), POS, dtype=np.float32)
    local = np.full(h * w, -1, dtype=np.int32)
    for t in range(n):
        a = nodes[t]
        s0, s1 = starts[a], ends[a]
        npx = s1 - s0
        if npx == 0 or floor_px[a] < 0:
            continue
        for k in range(npx):
            local[pix[s0 + k]] = k
        mask = np.zeros(npx, dtype=np.int64)
        P = 0
        for k in range(npx):
            p = pix[s0 + k]
            r = p // w
            c = p % w
            for d in range(9):
                if d == 8:
                    if not sea_px[p]:
                        continue
                    pid = -2
                else:
                    rr = r + DR[d]
                    if rr < 0 or rr >= h:
                        continue
                    nb = rr * w + (c + DC[d]) % w
                    b = node_of[nb]
                    if b == a:
                        continue
                    pid = b if b >= 0 else -2
                j = -1
                for q in range(P):
                    if port_ids[t, q] == pid:
                        j = q
                        break
                if j < 0:
                    if P >= MAX_PORTS:
                        raise RuntimeError("too many ports")
                    port_ids[t, P] = pid
                    j = P
                    P += 1
                mask[k] |= np.int64(1) << j
        n_ports[t] = P
        cap = npx * 9 + 16
        hk = np.empty(cap, dtype=np.float32)
        hv = np.empty(cap, dtype=np.int32)
        lev = np.empty(npx, dtype=np.float32)
        for s in range(P + 1):
            for k in range(npx):
                lev[k] = POS
            hn = 0
            if s == 0:
                k0 = local[floor_px[a]]
                lev[k0] = z[floor_px[a]]
                hn = _heap_push(hk, hv, hn, lev[k0], k0)
            else:
                bit = np.int64(1) << (s - 1)
                for k in range(npx):
                    if mask[k] & bit:
                        lev[k] = z[pix[s0 + k]]
                        hn = _heap_push(hk, hv, hn, lev[k], k)
            while hn > 0:
                lv_top = hk[0]
                u, hn = _heap_pop(hk, hv, hn)
                if lv_top > lev[u]:
                    continue
                p = pix[s0 + u]
                r = p // w
                c = p % w
                for d in range(8):
                    rr = r + DR[d]
                    if rr < 0 or rr >= h:
                        continue
                    nb = rr * w + (c + DC[d]) % w
                    v = local[nb]
                    if v < 0:
                        continue
                    nl = max(lev[u], z[nb])
                    if nl < lev[v]:
                        lev[v] = nl
                        if hn >= cap:
                            raise RuntimeError("node heap capacity")
                        hn = _heap_push(hk, hv, hn, nl, v)
            for k in range(npx):
                m = mask[k]
                if m == 0:
                    continue
                for q in range(P):
                    if m & (np.int64(1) << q):
                        if lev[k] < mat[t, s, q]:
                            mat[t, s, q] = lev[k]
        for k in range(npx):
            local[pix[s0 + k]] = -1
    return port_ids, n_ports, mat


@njit(cache=True)
def minimax_from_sink(indptr, indices, weights, n_vertices):
    level = np.full(n_vertices, POS, dtype=np.float32)
    done = np.zeros(n_vertices, dtype=np.uint8)
    cap = len(indices) + 16
    hk = np.empty(cap, dtype=np.float32)
    hv = np.empty(cap, dtype=np.int32)
    level[SINK] = NEG
    hn = _heap_push(hk, hv, 0, NEG, SINK)
    while hn > 0:
        u, hn = _heap_pop(hk, hv, hn)
        if done[u]:
            continue
        done[u] = 1
        for e in range(indptr[u], indptr[u + 1]):
            v = indices[e]
            if done[v]:
                continue
            nl = max(level[u], weights[e])
            if nl < level[v]:
                level[v] = nl
                hn = _heap_push(hk, hv, hn, nl, v)
    return level


def through_node_levels(z, sea_px, node_of, h, w, n_nodes, sink_node, floor_px, pass_keys, pass_vals):
    """Outlet level at each node's floor over the port graph; NaN for nodes not processed."""
    assigned = np.flatnonzero(node_of >= 0)
    order = np.argsort(node_of[assigned], kind="stable")
    pix = assigned[order].astype(np.int64)
    owner = node_of[pix]
    starts = np.searchsorted(owner, np.arange(n_nodes), side="left")
    ends = np.searchsorted(owner, np.arange(n_nodes), side="right")
    nodes = np.flatnonzero(~sink_node & (floor_px >= 0)).astype(np.int64)
    port_ids, n_ports, mat = node_internal(pix, starts, ends, nodes, floor_px, node_of, z, sea_px, h, w)

    # Vertices: 0 = sink; per processed node, floor then its ports.
    floor_v = np.full(n_nodes, -1, dtype=np.int64)
    base = np.zeros(len(nodes), dtype=np.int64)
    nxt = 1
    for t, a in enumerate(nodes):
        floor_v[a] = nxt
        base[t] = nxt + 1
        nxt += 1 + n_ports[t]
    n_vertices = nxt
    ea, eb, ew = [], [], []
    pk_node, pk_nbr, pk_vert = [], [], []
    for t, a in enumerate(nodes):
        P = n_ports[t]
        for s in range(P + 1):
            vs = floor_v[a] if s == 0 else base[t] + s - 1
            for q in range(P):
                if s - 1 == q:
                    continue
                if s > 0 and q < s - 1:
                    continue  # symmetric: keep one internal edge per port pair, with the lower level
                wgt = mat[t, s, q] if s == 0 else min(mat[t, s, q], mat[t, q + 1, s - 1])
                if wgt < POS:
                    ea.append(vs)
                    eb.append(base[t] + q)
                    ew.append(wgt)
        for q in range(P):
            pk_node.append(a)
            pk_nbr.append(port_ids[t, q])
            pk_vert.append(base[t] + q)
    pk_node = np.asarray(pk_node, dtype=np.int64)
    pk_nbr = np.asarray(pk_nbr, dtype=np.int64)
    pk_vert = np.asarray(pk_vert, dtype=np.int64)
    # Sea ports drain at once.
    sea = pk_nbr == -2
    ea += [SINK] * int(sea.sum())
    eb += pk_vert[sea].tolist()
    ew += [float(NEG)] * int(sea.sum())
    # Crossings.
    land_port = ~sea
    a_ = pk_node[land_port]
    b_ = pk_nbr[land_port]
    v_ = pk_vert[land_port]
    key = np.minimum(a_, b_) * n_nodes + np.maximum(a_, b_)
    pos = np.minimum(np.searchsorted(pass_keys, key), len(pass_keys) - 1)
    has = pass_keys[pos] == key
    pv = np.where(has, pass_vals[pos], POS)
    to_sink = sink_node[b_] | (floor_v[b_] < 0)
    ea += [SINK] * int(to_sink.sum())
    eb += v_[to_sink].tolist()
    ew += pv[to_sink].tolist()
    # Land-land: link port (a, b) to port (b, a), once per unordered pair.
    other = ~to_sink & (a_ < b_)
    lk = pk_node[land_port] * n_nodes + pk_nbr[land_port]
    srt = np.argsort(lk)
    rev = b_[other] * n_nodes + a_[other]
    rpos = np.minimum(np.searchsorted(lk[srt], rev), len(lk) - 1)
    rfound = lk[srt][rpos] == rev
    ea += v_[other][rfound].tolist()
    eb += v_[srt][rpos][rfound].tolist()
    ew += pv[other][rfound].tolist()

    ea = np.asarray(ea, dtype=np.int64)
    eb = np.asarray(eb, dtype=np.int64)
    ew = np.asarray(ew, dtype=np.float32)
    src = np.r_[ea, eb]
    dst = np.r_[eb, ea]
    wgt = np.r_[ew, ew]
    o = np.argsort(src, kind="stable")
    src, dst, wgt = src[o], dst[o], wgt[o]
    indptr = np.zeros(n_vertices + 1, dtype=np.int64)
    np.add.at(indptr, src + 1, 1)
    indptr = np.cumsum(indptr)
    level = minimax_from_sink(indptr, dst.astype(np.int32), wgt, n_vertices)
    out = np.full(n_nodes, np.nan)
    ok = floor_v >= 0
    out[ok] = level[floor_v[ok]]
    stats = {"processed_nodes": int(len(nodes)), "ports": int(n_ports.sum()), "max_ports": int(n_ports.max()) if len(nodes) else 0,
             "port_graph_vertices": int(n_vertices), "port_graph_edges": int(len(ea))}
    return out, stats


def passes_for(z, node_of, h, w, n_nodes):
    m = boundary_pairs(z, node_of, h, w, n_nodes, True, np.empty(0, np.int64), np.empty(0, np.float32))
    pk, pv = np.empty(m, np.int64), np.empty(m, np.float32)
    boundary_pairs(z, node_of, h, w, n_nodes, False, pk, pv)
    return reduce_by_key(pk, pv, np.minimum)


def floors_for(z, land_px, node_of, n_nodes):
    idx = np.flatnonzero(land_px & (node_of >= 0))
    o = np.lexsort((z[idx], node_of[idx]))
    idx = idx[o]
    nodes = node_of[idx]
    first = np.r_[True, nodes[1:] != nodes[:-1]]
    floor = np.full(n_nodes, -1, dtype=np.int64)
    floor[nodes[first]] = idx[first]
    return floor


# ---------------------------------------------------------------- self-test


def selftest() -> int:
    rng = np.random.default_rng(1274)
    worst, equal, total = -np.inf, 0, 0
    for trial in range(200):
        h, w = 24, 36
        z = ndimage.gaussian_filter(rng.normal(size=(h, w)), 1.2).astype(np.float32) * 100 + 30
        z[:, :3] = -50  # sea strip
        sea = (z <= 0).ravel()
        k = 10
        cy, cx = rng.uniform(0, h, k), rng.uniform(3, w, k)
        yy, xx = np.mgrid[0:h, 0:w]
        dist = (yy[..., None] - cy) ** 2 + (xx[..., None] - cx) ** 2
        node_of = np.argmin(dist, axis=2).astype(np.int32)
        node_of[:, :3] = k  # one sea node
        node_of = node_of.ravel()
        n_nodes = k + 1
        sink_node = np.zeros(n_nodes, dtype=bool)
        sink_node[k] = True
        zf = z.ravel()
        land = ~sea
        floor = floors_for(zf, land, node_of, n_nodes)
        pk, pv = passes_for(zf, node_of, h, w, n_nodes)
        lv, _ = through_node_levels(zf, sea & (node_of != k), node_of, h, w, n_nodes, sink_node, floor, pk, pv)
        filled, _, _ = priority_flood(zf, sea, h, w, int(land.sum()), 10_000, 10_000)
        for a in range(k):
            if floor[a] < 0 or np.isnan(lv[a]):
                continue
            d = float(lv[a] - max(filled[floor[a]], zf[floor[a]]))
            worst = max(worst, d)
            equal += abs(d) < 1e-3
            total += 1
    print(json.dumps({"selftest_nodes": total, "max_port_minus_fine_m": worst, "share_equal": equal / total}))
    return 0 if worst <= 1e-3 else 1


# ---------------------------------------------------------------- main


def lake_mask(lakes, h, w) -> np.ndarray:
    img = Image.new("L", (w, h), 0)
    draw = ImageDraw.Draw(img)
    xy = lakes["xy"]
    ps, pc = lakes["part_starts"], lakes["part_count"]
    pt0, ptn = lakes["point_start"], lakes["point_count"]
    absolute = len(pc) < 2 or ps[pc[0]] == pt0[1]
    holes = []
    part_i = 0
    for i in range(len(pt0)):
        starts = ps[part_i:part_i + pc[i]]
        part_i += pc[i]
        starts = starts if absolute else starts + pt0[i]
        ends = np.r_[starts[1:], pt0[i] + ptn[i]]
        for s, e in zip(starts, ends):
            ring = xy[s:e]
            if len(ring) < 3:
                continue
            area = 0.5 * np.sum(ring[:-1, 0] * ring[1:, 1] - ring[1:, 0] * ring[:-1, 1])
            pts = [((x + 180.0) * PX_PER_DEG, (90.0 - y) * PX_PER_DEG) for x, y in ring]
            if area < 0:
                draw.polygon(pts, fill=1)
            else:
                holes.append(pts)
    for pts in holes:
        draw.polygon(pts, fill=0)
    return np.asarray(img, dtype=np.uint8).ravel() > 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--nodes", type=Path)
    ap.add_argument("--bed", type=Path)
    ap.add_argument("--surface", type=Path)
    ap.add_argument("--rivers", type=Path)
    ap.add_argument("--lakes", type=Path)
    ap.add_argument("--out-dir", type=Path)
    args = ap.parse_args()
    if args.selftest:
        return selftest()
    args.out_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    nd = np.load(args.nodes)
    pts, z_save, areas = nd["points"], nd["elevation"], nd["areas_m2"] / 1e6
    is_ocean, nbr = nd["is_ocean"], nd["neighbor_idx"]
    n = len(pts)
    node_lat = np.degrees(np.arcsin(np.clip(pts[:, 2], -1, 1)))
    node_lon = np.degrees(np.arctan2(pts[:, 1], pts[:, 0]))
    ea = np.repeat(np.arange(n), nbr.shape[1])
    eb = nbr.ravel()
    ekey = np.unique(np.minimum(ea, eb).astype(np.int64) * n + np.maximum(ea, eb))
    edges_a, edges_b = ekey // n, ekey % n
    below_land = (z_save <= 0.0) & ~is_ocean
    lab = graph_components(below_land, edges_a, edges_b, n)
    bs = int(np.argmin(great_circle_deg(node_lat, node_lon, *BLACK_SEA_LATLON)))
    black_sea = below_land & (lab == lab[bs]) if below_land[bs] else np.zeros(n, dtype=bool)

    z = load_tif(args.bed)
    h, w = z.shape
    south_rows = int(np.sum(row_lat_deg(h) < SOUTH_LIMIT_DEG))
    surf = load_tif(args.surface)
    ice = (((surf - z) > ICE_RULE_MIN_M) & (z > ICE_RULE_BED_MIN_M)).ravel()
    del surf
    ocean = fine_ocean_mask(z, south_rows)
    ocean[h - south_rows:, :] = True
    land = ~ocean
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
    zf, of, landf = z.ravel(), ocean.ravel(), land.ravel()
    area_row = row_area_km2(h)
    log("fine grid, ocean and node assignment done", t0)

    filled, _, _ = priority_flood(zf, of, h, w, int((~of).sum()), 80_000_000, 40_000_000)
    pond_px = landf & ((filled - zf) > PONDED_DEPTH_M)
    log("fine flood done", t0)

    # Node statistics (as probe A).
    lidx = np.flatnonzero(landf & (node_of >= 0))
    lnode = node_of[lidx]
    lz = zf[lidx]
    la_ = area_row[lidx // w]
    a_sum = np.bincount(lnode, weights=la_, minlength=n)
    has = a_sum > 0
    z_mean = np.bincount(lnode, weights=la_ * lz, minlength=n) / np.maximum(a_sum, 1e-12)
    ice_frac = np.bincount(lnode, weights=la_ * ice[lidx], minlength=n) / np.maximum(a_sum, 1e-12)
    srt = np.lexsort((lz, lnode))
    s_node, s_z = lnode[srt], lz[srt]
    st_ = np.searchsorted(s_node, np.arange(n), side="left")
    en_ = np.searchsorted(s_node, np.arange(n), side="right")
    cnt = en_ - st_
    p10 = np.full(n, np.nan)
    p01 = np.full(n, np.nan)
    p10[has] = s_z[st_[has] + np.floor(0.10 * (cnt[has] - 1)).astype(np.int64)]
    p01[has] = s_z[st_[has] + np.floor(0.01 * (cnt[has] - 1)).astype(np.int64)]
    floor_px = np.full(n, -1, dtype=np.int64)
    floor_px[has] = lidx[srt[st_[has]]]
    del lidx, lnode, lz, la_, srt, s_node, s_z
    log("node statistics done", t0)

    pk, pv = passes_for(zf, node_of, h, w, n)
    log(f"passes: {len(pk)} node pairs", t0)

    # Arms on the 8-NN graph (probe A).
    pos = np.minimum(np.searchsorted(pk, ekey), len(pk) - 1)
    has_pass = pk[pos] == ekey
    edge_pass = np.where(has_pass, pv[pos], np.nan).astype(float)
    mean_g = np.where(has, z_mean, z_save)
    p10_g = np.where(has, p10, z_save)
    p01_g = np.where(has, p01, z_save)
    arms_nn = {
        "point": (z_save, np.maximum(z_save[edges_a], z_save[edges_b])),
        "mean": (mean_g, np.maximum(mean_g[edges_a], mean_g[edges_b])),
        "low-quantile": (p10_g, np.maximum(p10_g[edges_a], p10_g[edges_b])),
        "edge-pass": (mean_g, np.where(has_pass, edge_pass, np.maximum(p01_g[edges_a], p01_g[edges_b]))),
    }
    ponded = {}
    for name, (ground, cross) in arms_nn.items():
        level = coarse_outlet_levels(n, edges_a, edges_b, cross, is_ocean)
        ponded[name] = ~is_ocean & (level > ground + PONDED_DEPTH_M)

    # Through-node arm.
    sea_px = of & (node_of >= 0)
    t_level, t_stats = through_node_levels(zf, sea_px, node_of, h, w, n, is_ocean, floor_px, pk, pv)
    z_floor = np.where(floor_px >= 0, zf[np.maximum(floor_px, 0)], np.nan)
    ponded["through-node"] = ~is_ocean & (floor_px >= 0) & (t_level > z_floor + PONDED_DEPTH_M)
    fine_floor_fill = np.where(floor_px >= 0, filled[np.maximum(floor_px, 0)], np.nan)
    ponded["fine-direct"] = ~is_ocean & (floor_px >= 0) & ((fine_floor_fill - z_floor) > PONDED_DEPTH_M)
    log(f"through-node done: {t_stats}", t0)

    # Lakes.
    lakes = np.load(args.lakes)
    lake_px = lake_mask(lakes, h, w)
    lk = np.flatnonzero(lake_px & (node_of >= 0))
    lake_frac = np.bincount(node_of[lk], weights=area_row[lk // w], minlength=n) / np.maximum(a_sum, 1e-12)
    log(f"lake mask: {lake_px.sum()} pixels", t0)

    # Rivers.
    rv = np.load(args.rivers)
    xy, reach, endo, nxt_down, up = rv["xy"], rv["reach"], rv["endorheic"], rv["next_down"], rv["upland_km2"]
    lon_r, lat_r_ = np.radians(xy[:, 0]), np.radians(xy[:, 1])
    vxyz = np.column_stack((np.cos(lat_r_) * np.cos(lon_r), np.cos(lat_r_) * np.sin(lon_r), np.sin(lat_r_)))
    vdist, vnode = tree.query(vxyz, k=1, workers=8)
    v_endo = endo[reach] > 0.5
    exo_node = np.zeros(n, dtype=bool)
    exo_node[vnode[~v_endo]] = True
    big_exo_node = np.zeros(n, dtype=bool)
    big_exo_node[vnode[~v_endo & (up[reach] >= BIG_RIVER_KM2)]] = True
    last = np.searchsorted(reach, np.arange(len(endo)), side="right") - 1
    sink_reach = np.flatnonzero((nxt_down == 0) & (endo > 0.5))
    sink_node = vnode[last[sink_reach]]
    sink_up = up[sink_reach]

    included = ~is_ocean & ~black_sea & (node_lat >= SOUTH_LIMIT_DEG) & has & (ice_frac < 0.5)
    a_set = exo_node & included & (lake_frac < LAKE_EXCLUDE_FRACTION)
    a_big = big_exo_node & included & (lake_frac < LAKE_EXCLUDE_FRACTION)
    b_mask = np.zeros(n, dtype=bool)
    b_mask[sink_node] = True
    b_mask &= included
    b_big = np.zeros(n, dtype=bool)
    b_big[sink_node[sink_up >= BIG_SINK_KM2]] = True
    b_big &= included

    # Fine river pixels ponded (exorheic vertices on fine land).
    vr = np.clip(((90.0 - xy[:, 1]) * PX_PER_DEG).astype(np.int64), 0, h - 1)
    vc = np.clip(((xy[:, 0] + 180.0) * PX_PER_DEG).astype(np.int64), 0, w - 1)
    vp = vr * w + vc
    exo_v_land = ~v_endo & landf[vp] & ~ice[vp] & (xy[:, 1] >= SOUTH_LIMIT_DEG)

    result = {
        "inputs": {"bed_sha256": sha256(args.bed), "rivers_sha256": sha256(args.rivers), "lakes_sha256": sha256(args.lakes)},
        "validity": {
            "river_vertex_to_node_median_km": float(np.median(vdist) * 6371.0),
            "river_vertex_to_node_p95_km": float(np.percentile(vdist, 95) * 6371.0),
            "through_minus_fine_floor_max_m": float(np.nanmax((t_level - np.maximum(fine_floor_fill, z_floor))[included])),
            "through_le_fine_share": float(np.mean((t_level <= np.maximum(fine_floor_fill, z_floor) + 1e-3)[included & (floor_px >= 0)])),
            "through_node_stats": t_stats,
            "sink_reaches": int(len(sink_reach)),
            "sink_nodes_scored": int(b_mask.sum()), "big_sink_nodes_scored": int(b_big.sum()),
            "exo_river_nodes_scored": int(a_set.sum()), "big_exo_river_nodes_scored": int(a_big.sum()),
            "exo_river_nodes_lake_excluded": int((exo_node & included & (lake_frac >= LAKE_EXCLUDE_FRACTION)).sum()),
            "lake_pixels": int(lake_px.sum()),
        },
        "fine_exorheic_river_vertices_ponded_share": float(pond_px[vp[exo_v_land]].mean()),
        "arms": {},
    }
    for name, pond in ponded.items():
        A = float(areas[a_set & pond].sum() / areas[a_set].sum())
        A_big = float(areas[a_big & pond].sum() / areas[a_big].sum())
        B = float((b_mask & pond).sum() / b_mask.sum())
        B_big = float((b_big & pond).sum() / b_big.sum())
        result["arms"][name] = {
            "A_false_ponding": A, "A_big_rivers": A_big, "B_sink_recall": B, "B_big_sinks": B_big,
            "C_balanced": 0.5 * ((1 - A) + B),
            "ponded_share_of_included_land": float(areas[pond & included].sum() / areas[included].sum()),
        }
    (args.out_dir / "probe_d.json").write_text(json.dumps(result, indent=2) + "\n")
    np.savez_compressed(args.out_dir / "probe_d_nodes.npz", t_level=t_level, z_floor=z_floor, fine_floor_fill=fine_floor_fill,
                        lake_frac=lake_frac, exo_node=exo_node, included=included, **{f"ponded_{k}": v for k, v in ponded.items()})
    log("done", t0)
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
