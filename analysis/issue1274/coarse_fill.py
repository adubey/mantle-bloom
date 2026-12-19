"""Coarse-graph outlet levels and components shared by #1274 probes (no numba)."""

from __future__ import annotations

import heapq

import numpy as np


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
