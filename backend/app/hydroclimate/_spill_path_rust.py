"""Rust kernel for hydrology's lake spill paths (#1039, #1184)."""

import numpy as np

from .._native import require_rust

_rust = require_rust("spill_path_rs", "undirected_neighbors_csr_rs")


def undirected_neighbors(neighbor_idx: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Canonical sorted, deduplicated undirected CSR `(indptr, indices)` of the k-NN graph."""
    return _rust.undirected_neighbors_csr_rs(np.ascontiguousarray(neighbor_idx, dtype=np.int64))


def spill_path(
    indptr: np.ndarray,
    indices: np.ndarray,
    elevation: np.ndarray,
    is_ocean: np.ndarray,
    source: int,
    target: int,
    ceiling: float,
    max_nodes: int,
) -> list[int]:
    """The minimax, then fewest-hop, spill path from `source` to `target` over the CSR
    neighbour graph (`indptr`, `indices`), never rising above `ceiling` nor searching more than
    `max_nodes` nodes; ocean nodes other than `target` are excluded. Empty when unreachable."""
    return list(
        _rust.spill_path_rs(
            np.ascontiguousarray(indptr, dtype=np.int64),
            np.ascontiguousarray(indices, dtype=np.int64),
            np.ascontiguousarray(elevation, dtype=np.float64),
            np.ascontiguousarray(is_ocean, dtype=np.bool_),
            int(source),
            int(target),
            float(ceiling),
            int(max_nodes),
        )
    )
