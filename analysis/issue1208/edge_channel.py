#!/usr/bin/env python3
"""#1208 follow-up (scratch perturbation, no model change): rivers as directed channels on edges instead of on nodes.

Today `breaching.interface_pass_elevation(passage, neighbor_idx)` gives the lake hierarchy a crossing level for every edge
(i, j) of max(passage_i, passage_j), where a node's passage is its centre minus its whole channel depth (persisted channel
depth plus breach notches). A node's channel therefore lowers its crossing toward ALL of its neighbours.

This hook keeps the same per-node depths but treats each node's depth as the depth of the channel on its one directed
outgoing edge i -> target_i (the previous step's flow_target, or this step's breach next_hop where this step cut a notch).
An edge (i, j) is then lowered only by a channel that really runs along it:
    level(i, j) = max(z_i - D_i * [j == target_i], z_j - D_j * [i == target_j])
with D = centre - passage (the node rule's own depth, so the clip at the lowest neighbour centre is the same).
Only the call from hydrology.compute_hydrology is replaced; breaching's own search for pits to cut, and erosion, are unchanged.
The first step, with no previous flow target, uses the node rule (counted in the log).

Modes (install(mode)):
  target   (first probe) the channel lowers only the edge to the node's own flow target / breach next hop.
  downhill every neighbour j lower than node i (z_j < z_i) is reachable through i's channel at max(z_i - D_i, z_j).
  bed      every neighbour whose ground is below i's channel floor (z_j < z_i - D_i) is reachable at z_i - D_i.
In `downhill` and `bed` routing keeps its single flow target; only the lake hierarchy's crossing levels see all the edges.
An edge's level is the lowest of the raw crossing max(z_i, z_j) and the open directed levels in either direction.

    from edge_channel import install, LOG
"""
from __future__ import annotations

import sys

import numpy as np

from app.hydroclimate import breaching

LOG: list = []
STATE: dict = {"world": None}


def install(mode: str = "target") -> None:
    orig = breaching.interface_pass_elevation

    def edge_level(passage, neighbor_idx):
        frame = sys._getframe(1)
        f = frame.f_locals
        if frame.f_code.co_name != "compute_hydrology" or "breach" not in f or "elevation" not in f:
            return orig(passage, neighbor_idx)
        node_rule = orig(passage, neighbor_idx)
        elevation = np.asarray(f["elevation"], dtype=float)
        breach = f["breach"]
        cache = getattr(STATE["world"], "hydrology_cache", None)
        n = len(elevation)
        flow = None if cache is None else np.asarray(getattr(cache, "flow_target", np.zeros(0)), dtype=np.int64)
        if flow is None or len(flow) != n:
            LOG.append({"fallback_node_rule": True})
            return node_rule
        depth = np.clip(elevation - np.asarray(passage, dtype=float), 0.0, None)
        target = flow.copy()
        cut = np.asarray(breach.notch_m, dtype=float) > 0.0
        target[cut] = np.asarray(breach.next_hop, dtype=np.int64)[cut]
        nb = np.asarray(neighbor_idx)
        if mode == "target":
            own = elevation[:, None] - np.where(nb == target[:, None], depth[:, None], 0.0)          # i's side of edge (i, j)
            back = np.where(target[np.maximum(nb, 0)] == np.arange(n)[:, None], depth[np.maximum(nb, 0)], 0.0)
            other = elevation[np.maximum(nb, 0)] - back                                              # j's side
            edge = np.maximum(own, other)
        else:
            safe = np.maximum(nb, 0)
            zi, zj, bed = elevation[:, None], elevation[safe], (elevation - depth)[:, None]
            if mode == "downhill":
                directed = np.where(zj < zi, np.maximum(bed, zj), np.inf)
            else:  # bed
                directed = np.where(zj < bed, bed, np.inf)
            directed = np.where(nb >= 0, directed, np.inf)
            match = nb[safe] == np.arange(n)[:, None, None]                                           # (n, k, k): slot s of j points back at i
            reverse = np.where(match, directed[safe], np.inf).min(axis=2)
            edge = np.minimum(np.maximum(zi, zj), np.minimum(directed, reverse))
        edge = np.where(nb >= 0, edge, node_rule)
        raised = (edge > node_rule + 1e-9) & (nb >= 0)
        LOG.append({"fallback_node_rule": False, "edges": int((nb >= 0).sum()), "edges_raised": int(raised.sum()),
                    "mean_raise_m_on_raised": float((edge - node_rule)[raised].mean()) if raised.any() else 0.0,
                    "edges_lowered": int(((edge < node_rule - 1e-9) & (nb >= 0)).sum()),
                    "nodes_with_depth": int((depth > 0).sum())})
        return edge

    breaching.interface_pass_elevation = edge_level
