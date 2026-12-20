#!/usr/bin/env python3
"""#1208 follow-up (scratch perturbation, no model change): river water split among all lower neighbours.

The model sends all of a node's water to one neighbour, `flow_target`. Here the same water is split among every neighbour j
whose channel floor is lower than the node's own: bed_j = elevation_j - channel_depth_j < bed_i, in proportion to the drop
bed_i - bed_j. The lake hierarchy's crossing levels are NOT changed (they stay max(passage_i, passage_j)), and `flow_target`
stays the one primary edge, which is what the model draws and what everything outside the hooks below keeps using.

Where it applies (identified by the calling function):
  * hydrology_routing.route_downstream for compute_hydrology's water calls (runoff to lakes and to the sea, lake overflow) and
    for erosion's river-sediment calls; glacier and ice calls keep the single target.
  * the reservoir sweep behind route_river_reservoirs, which sets river discharge (and so erosion and river speed).
Lake rule: a node in a lake body sends its water along its primary edge (to the lake's sink) unchanged. The one exception is a lake
node whose primary target lies outside its lake: that outflow is split only among neighbours outside the lake, those no higher
than the crossing level max(bed_o, bed_target). A cell that receives such outflow never sends water back into the lake it came from.
A node whose primary target is not a neighbour, is uphill in bed terms, or is a lake sink keeps a single edge. The primary edge
always keeps a weight of at least W_FLOOR_M metres of drop so it is never dropped from the split.
If the split graph has a cycle, the nodes the sweep cannot order fall back to their primary edge; any that still cannot be ordered
settle where they are (cycle settlement), as in the model.

    from mfd_routing import install, STATE
"""
from __future__ import annotations

import os
import sys

import numpy as np
from numba import njit

from app.hydroclimate import hydrology, hydrology_routing as hr

STATE: dict = {"nb": None, "depth": None, "log": [], "res": None}
W_FLOOR_M = 0.5
EQUAL_SPLIT = False  # True splits evenly instead of in proportion to the drop
SINGLE = False  # True keeps only the primary edge through this machinery (must reproduce the model exactly)


@njit(cache=True)
def _kahn(nbx, wx, ocean):
    n, kx = nbx.shape
    indeg = np.zeros(n, np.int64)
    for i in range(n):
        if ocean[i]:
            continue
        for s in range(kx):
            j = nbx[i, s]
            if j >= 0 and wx[i, s] > 0.0 and not ocean[j]:
                indeg[j] += 1
    order = np.empty(n, np.int64)
    head = 0
    tail = 0
    for i in range(n):
        if not ocean[i] and indeg[i] == 0:
            order[tail] = i
            tail += 1
    while head < tail:
        i = order[head]
        head += 1
        for s in range(kx):
            j = nbx[i, s]
            if j >= 0 and wx[i, s] > 0.0 and not ocean[j]:
                indeg[j] -= 1
                if indeg[j] == 0:
                    order[tail] = j
                    tail += 1
    return order[:tail], indeg


@njit(cache=True)
def _route(order, stuck, nbx, wx, ocean, source, retain, loss, eros, use_eros):
    n = len(source)
    through = np.zeros(n)
    et = np.zeros(n)
    for i in range(n):
        if not ocean[i]:
            through[i] = source[i]
            if use_eros:
                et[i] = eros[i]
    deposited = np.zeros(n)
    retained = np.zeros(n)
    sink = np.zeros(n)
    export = np.zeros(n)
    cycle = np.zeros(n)
    evap = np.zeros(n)
    kx = nbx.shape[1]
    for pass_ in range(2):
        seq = order if pass_ == 0 else stuck
        for q in range(len(seq)):
            i = seq[q]
            e = through[i] * loss[i]
            through[i] -= e
            evap[i] += e
            if use_eros:
                et[i] -= et[i] * loss[i]
            r = through[i] * retain[i]
            through[i] -= r
            deposited[i] += r
            retained[i] += r
            if pass_ == 1:
                deposited[i] += through[i]
                cycle[i] += through[i]
                if use_eros:
                    et[i] = 0.0
                continue
            wsum = 0.0
            for s in range(kx):
                if nbx[i, s] >= 0:
                    wsum += wx[i, s]
            if wsum <= 0.0:
                deposited[i] += through[i]
                sink[i] += through[i]
                continue
            for s in range(kx):
                j = nbx[i, s]
                if j < 0 or wx[i, s] <= 0.0:
                    continue
                share = through[i] * wx[i, s] / wsum
                if ocean[j]:
                    deposited[j] += share
                    export[j] += share
                else:
                    through[j] += share
                    if use_eros:
                        et[j] += et[i] * wx[i, s] / wsum
    return through, deposited, retained, sink, export, cycle, evap, et


@njit(cache=True)
def _sweep(order, stuck, nbx, wx, ocean, stores, tau_s, dt_s, storage_0, runoff, melt, prior, runoff_loss, melt_loss):
    n = len(storage_0)
    storage_1 = np.zeros(n)
    gross_out = np.zeros(n)
    routed = np.zeros(n)
    s_run = np.zeros(n)
    s_melt = np.zeros(n)
    s_prior = np.zeros(n)
    export = np.zeros(n)
    evap = np.zeros(n)
    inflow = np.zeros(n)
    resid = np.zeros(n)
    kx = nbx.shape[1]
    for pass_ in range(2):
        seq = order if pass_ == 0 else stuck
        for q in range(len(seq)):
            i = seq[q]
            total_in = runoff[i] + melt[i] + prior[i]
            inflow[i] = total_in
            pass_fraction = 1.0
            released = storage_0[i]
            st = stores[i] and pass_ == 0
            if st and dt_s > 0.0:
                ratio = dt_s / tau_s[i]
                drained = -np.expm1(-ratio)
                released = storage_0[i] * drained
                held = total_in * drained / ratio
                storage_1[i] = storage_0[i] - released + held
                pass_fraction = 1.0 - drained / ratio
            elif st:
                released = 0.0
                pass_fraction = 0.0
                storage_1[i] = storage_0[i]
            out_run = runoff[i] * pass_fraction
            out_melt = melt[i] * pass_fraction
            out_prior = prior[i] * pass_fraction + released
            gross_out[i] = out_run + out_melt + out_prior
            resid[i] = storage_0[i] + total_in - storage_1[i] - gross_out[i]
            k_run = out_run * (1.0 - runoff_loss[i])
            k_melt = out_melt * (1.0 - melt_loss[i])
            k_prior = out_prior * (1.0 - runoff_loss[i])
            routed[i] = k_run + k_melt + k_prior
            evap[i] = gross_out[i] - routed[i]
            wsum = 0.0
            if pass_ == 0:
                for s in range(kx):
                    if nbx[i, s] >= 0:
                        wsum += wx[i, s]
            if wsum <= 0.0:
                s_run[i] += k_run
                s_melt[i] += k_melt
                s_prior[i] += k_prior
                continue
            for s in range(kx):
                j = nbx[i, s]
                if j < 0 or wx[i, s] <= 0.0:
                    continue
                f = wx[i, s] / wsum
                if ocean[j]:
                    s_run[j] += k_run * f
                    s_melt[j] += k_melt * f
                    s_prior[j] += k_prior * f
                    export[j] += routed[i] * f
                else:
                    runoff[j] += k_run * f
                    melt[j] += k_melt * f
                    prior[j] += k_prior * f
    return storage_1, gross_out, routed, s_run, s_melt, s_prior, export, evap, inflow, resid


def _find_context():
    """Locals of the nearest compute_hydrology / apply_erosion frame above the caller, and the caller's function name."""
    frame = sys._getframe(1)
    while frame is not None and "/analysis/" in frame.f_code.co_filename:  # skip this module's and other probes' wrappers
        frame = frame.f_back
    caller = frame.f_code.co_name
    chain = {}
    f = frame
    for _ in range(8):
        if f is None:
            break
        if f.f_code.co_name in ("compute_hydrology", "apply_erosion") and f.f_code.co_name not in chain:
            chain[f.f_code.co_name] = f.f_locals
        f = f.f_back
    return caller, chain


def _lake_labels(wet, nb):
    n = len(wet)
    lid = np.full(n, -1, dtype=np.int64)
    for b, members in enumerate(hydrology.lake_components(wet, nb)):
        lid[np.asarray(members, dtype=np.int64)] = b
    return lid


def build_graph(elevation, ocean, target, wet):
    """Dense out-edge arrays (n, k+1): neighbour slots plus one extra slot for a primary edge that is not a neighbour."""
    nb = STATE["nb"]
    n, k = nb.shape
    depth = STATE["depth"] if STATE["depth"] is not None and len(STATE["depth"]) == n else np.zeros(n)
    bed = np.asarray(elevation, dtype=float) - np.clip(np.asarray(depth, dtype=float), 0.0, None)
    safe = np.maximum(nb, 0)
    src_ok = (nb >= 0) & ~ocean[:, None]
    tgt = np.asarray(target, dtype=np.int64)
    lid = _lake_labels(wet, nb) if wet is not None else np.full(n, -1, dtype=np.int64)
    ref = bed.copy()
    drop = bed[:, None] - bed[safe]
    cand = src_ok & (drop > 0.0)
    is_wet = lid >= 0
    t_safe = np.maximum(tgt, 0)
    outflow = is_wet & (tgt >= 0) & (lid[t_safe] != lid) & ~ocean[t_safe]
    # Lake nodes send water along their primary edge, except the outflow edge, which is split among cells outside the lake.
    cand[is_wet & ~outflow] = False
    if outflow.any():
        o = np.flatnonzero(outflow)
        ref_o = np.maximum(bed[o], bed[tgt[o]])
        outside = lid[safe[o]] != lid[o][:, None]
        cand[o] = src_ok[o] & outside & (bed[safe[o]] <= ref_o[:, None] + 1e-9)
        drop[o] = ref_o[:, None] - bed[safe[o]]
        # the receiving cell never sends water back into the lake it came from
        recv, from_lake = tgt[o], lid[o]
        for r, lk in zip(recv.tolist(), from_lake.tolist()):
            if not is_wet[r]:
                cand[r] &= lid[safe[r]] != lk
    w = np.where(cand, drop, 0.0)
    if EQUAL_SPLIT:
        w = np.where(cand, 1.0, 0.0)
    prim_slot = (nb == tgt[:, None]) & (tgt[:, None] >= 0)
    has_adj_primary = prim_slot.any(axis=1)
    uphill_primary = has_adj_primary & ~(w * prim_slot).any(axis=1) & ~outflow  # primary neighbour not lower in bed terms
    w = np.where(prim_slot & cand, np.maximum(w, W_FLOOR_M), w)
    # Nodes that keep a single primary edge: not-a-neighbour targets, lake non-outflow nodes, uphill primaries, nodes with no candidates.
    single = ((tgt >= 0) & ~has_adj_primary) | (is_wet & ~outflow) | uphill_primary | (cand.sum(axis=1) == 0)
    if SINGLE:
        single = (tgt >= 0) & ~ocean
    single &= ~ocean & (tgt >= 0)
    w[single] = 0.0
    w[tgt < 0] = 0.0  # a sink (no flow target) stays a sink
    wx = np.concatenate([w, np.where(single, 1.0, 0.0)[:, None]], axis=1)
    nbx = np.concatenate([nb, np.where(single, tgt, -1)[:, None]], axis=1)
    wx[ocean] = 0.0
    sw = wx.sum(axis=1, keepdims=True)
    wx = np.divide(wx, sw, out=np.zeros_like(wx), where=sw > 0.0)
    # Acyclic order: nodes Kahn cannot order fall back to their primary edge, then to settling.
    stuck_total = 0
    for _ in range(3):
        order, indeg = _kahn(np.ascontiguousarray(nbx), np.ascontiguousarray(wx), ocean)
        placed = np.zeros(n, dtype=bool)
        placed[order] = True
        stuck = np.flatnonzero(~placed & ~ocean)
        if len(stuck) == 0:
            break
        stuck_total = len(stuck)
        fix = stuck[tgt[stuck] >= 0]
        wx[fix] = 0.0
        has_t = np.ones(len(fix))
        nbx[fix, -1] = tgt[fix]
        wx[fix, -1] = has_t
    order, indeg = _kahn(np.ascontiguousarray(nbx), np.ascontiguousarray(wx), ocean)
    placed = np.zeros(n, dtype=bool)
    placed[order] = True
    stuck = np.flatnonzero(~placed & ~ocean)
    multi = (wx > 0).sum(axis=1) > 1
    STATE["log"].append({"nodes_multi": int(multi.sum()), "land": int((~ocean).sum()), "mean_edges_multi": float((wx > 0).sum(axis=1)[multi].mean()) if multi.any() else 0.0,
                         "lake_outflow_nodes": int(outflow.sum()), "stuck_initial": int(stuck_total), "stuck_final": int(len(stuck))})
    return order, stuck, np.ascontiguousarray(nbx), np.ascontiguousarray(wx)


def install(equal_split: bool = False, single: bool = False) -> None:
    global EQUAL_SPLIT, SINGLE
    EQUAL_SPLIT = equal_split
    SINGLE = single
    orig_flow_dir = hydrology._compute_flow_direction
    orig_route = hr.route_downstream
    orig_res = hr.route_river_reservoirs
    orig_sweep = hr._sweep_river_reaches

    def flow_dir(*args, **kw):
        STATE["nb"] = np.asarray(args[2])
        STATE["depth"] = np.asarray(args[6], dtype=float)
        return orig_flow_dir(*args, **kw)

    def wet_mask(chain):
        ch = chain.get("compute_hydrology")
        if ch is not None:
            lr = ch.get("lake_result")
            depth = (np.asarray(lr.lake_depth) if lr is not None else np.asarray(ch.get("prev_lake_depth")))
            return depth > hydrology.LAKE_MIN_VISIBLE_DEPTH_M
        ae = chain.get("apply_erosion")
        if ae is not None and "hydro" in ae:
            return np.asarray(ae["hydro"].lake_depth) > hydrology.LAKE_MIN_VISIBLE_DEPTH_M
        return None

    def route(elevation, is_ocean, flow_target, source_amount, retain_fraction=None, loss_fraction=None, erosion_only_source_amount=None):
        caller, chain = _find_context()
        eligible = STATE["nb"] is not None and len(elevation) == len(STATE["nb"]) and (
            caller in ("compute_hydrology", "_route_external_water_sources")
            or (caller == "apply_erosion" and flow_target is not getattr(chain["apply_erosion"].get("hydro"), "ice_flow_target", None))
        )
        if not eligible:
            return orig_route(elevation, is_ocean, flow_target, source_amount, retain_fraction, loss_fraction, erosion_only_source_amount)
        wet = wet_mask(chain)
        ocean = np.asarray(is_ocean, dtype=bool)
        order, stuck, nbx, wx = build_graph(elevation, ocean, flow_target, wet)
        n = len(elevation)
        src = np.where(ocean, 0.0, np.asarray(source_amount, dtype=np.float64))
        use = erosion_only_source_amount is not None
        eros = np.where(ocean, 0.0, np.asarray(erosion_only_source_amount, dtype=np.float64)) if use else np.zeros(n)
        retain = np.zeros(n) if retain_fraction is None else np.asarray(retain_fraction, dtype=np.float64)
        loss = np.zeros(n) if loss_fraction is None else np.asarray(loss_fraction, dtype=np.float64)
        through, dep, ret, sink, export, cycle, evap, et = _route(order, stuck, nbx, wx, ocean, src, retain, loss, eros, use)
        residual = float(src.sum()) - (ret.sum() + sink.sum() + export.sum() + cycle.sum() + evap.sum())
        STATE["log"][-1]["route_residual_rel"] = residual / max(float(src.sum()), 1e-300)
        if SINGLE and os.environ.get("MFD_CHECK"):
            o = orig_route(elevation, is_ocean, flow_target, source_amount, retain_fraction, loss_fraction, erosion_only_source_amount)
            for nm, a, b in (("through", through, o.through_flux), ("dep", dep, o.deposited), ("ret", ret, o.retained), ("sink", sink, o.sink_settlement),
                             ("export", export, o.ocean_export), ("cycle", cycle, o.cycle_settlement)):
                d = float(np.max(np.abs(a - b))) / max(float(np.max(np.abs(b))), 1e-300)
                print(f"CHK route {caller} {nm} maxreldiff {d:.2e}", file=sys.stderr)
            if float(np.abs(cycle).sum()) != float(np.abs(o.cycle_settlement).sum()):
                tg = np.asarray(flow_target); ld = np.flatnonzero(~ocean)
                nbs = STATE["nb"]
                isnb = np.array([(tg[i] >= 0) and (tg[i] in nbs[i]) for i in ld])
                i0 = int(np.flatnonzero(cycle > 0)[0]); ch = [i0]
                for _q in range(8):
                    ch.append(int(tg[ch[-1]]))
                    if ch[-1] < 0 or ch[-1] == i0: break
                for st0 in stuck.tolist():
                    seen = {}; c = st0; stp = 0
                    while c >= 0 and c not in seen and not ocean[c] and stp < 5000:
                        seen[c] = stp; c = int(tg[c]); stp += 1
                    if c in seen:
                        cyc = [k for k, v in seen.items() if v >= seen[c]]
                        print("CHK CYCLE", cyc[:6], "len", len(cyc), "elev", [round(float(elevation[k]), 2) for k in cyc[:6]], file=sys.stderr); break
                print("CHK CHAIN", ch, [round(float(elevation[c]), 1) for c in ch if c >= 0], [bool(ocean[c]) for c in ch if c >= 0],
                      "orig_through_on_chain", [float(o.through_flux[c]) for c in ch if c >= 0], file=sys.stderr)
                print(f"CHK DIAG stuck={len(stuck)} mycycle_nodes={int((cycle>0).sum())} origcycle_nodes={int((o.cycle_settlement>0).sum())} "
                      f"land={len(ld)} tgt<0={int((tg[ld]<0).sum())} nonadjacent={int((~isnb & (tg[ld]>=0)).sum())} selfloop={int((tg[ld]==ld).sum())} "
                      f"tgt_is_ocean={int(ocean[np.maximum(tg[ld],0)][tg[ld]>=0].sum())}", file=sys.stderr)
        return hr.DownstreamRoutingResult(through, dep, ret, sink, export, cycle, evap, et if use else None, residual)

    def reservoirs(points, elevation, is_ocean, flow_target, *a, **k):
        caller, chain = _find_context()
        STATE["res"] = {"elevation": elevation, "target": np.asarray(flow_target, dtype=np.int64), "wet": wet_mask(chain)} if caller == "compute_hydrology" else None
        try:
            return orig_res(points, elevation, is_ocean, flow_target, *a, **k)
        finally:
            STATE["res"] = None

    def sweep(order, target, is_ocean, stores, tau_s, dt_s, storage_0, runoff, melt, prior, runoff_loss, melt_loss):
        r = STATE["res"]
        if r is None or STATE["nb"] is None or len(target) != len(STATE["nb"]):
            return orig_sweep(order, target, is_ocean, stores, tau_s, dt_s, storage_0, runoff, melt, prior, runoff_loss, melt_loss)
        if os.environ.get("MFD_CHECK"):
            print(f"CHK sweepargs target_same={bool(np.array_equal(np.asarray(target), r['target']))} n_order={len(order)} n={len(target)} "
                  f"ocean_in_order={int(np.asarray(is_ocean)[order].sum())}", file=sys.stderr)
        cp = (runoff.copy(), melt.copy(), prior.copy()) if (SINGLE and os.environ.get("MFD_CHECK")) else None
        ocean = np.asarray(is_ocean, dtype=bool)
        o, stuck, nbx, wx = build_graph(r["elevation"], ocean, np.asarray(target, dtype=np.int64), r["wet"])
        out = _sweep(o, stuck, nbx, wx, ocean, np.asarray(stores, dtype=bool), np.asarray(tau_s, dtype=np.float64), float(dt_s),
                     np.asarray(storage_0, dtype=np.float64), runoff, melt, prior, np.asarray(runoff_loss, dtype=np.float64),
                     np.asarray(melt_loss, dtype=np.float64))
        if SINGLE and os.environ.get("MFD_CHECK"):
            o2 = orig_sweep(order, target, is_ocean, stores, tau_s, dt_s, storage_0, *cp, runoff_loss, melt_loss)
            for i, (a, b) in enumerate(zip(out, o2)):
                a = np.asarray(a); b = np.asarray(b)
                print(f"CHK sweep out{i} maxreldiff {float(np.max(np.abs(a - b))) / max(float(np.max(np.abs(b))), 1e-300):.2e}", file=sys.stderr)
        return out

    hydrology._compute_flow_direction = flow_dir
    hr.route_downstream = route
    hydrology.route_downstream = route
    hr.route_river_reservoirs = reservoirs
    hydrology.route_river_reservoirs = reservoirs
    hr._sweep_river_reaches = sweep
    hydrology._sweep_river_reaches = sweep
