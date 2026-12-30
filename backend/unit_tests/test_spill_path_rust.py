"""Contract tests for the native lake spill-path adapter and hydrology's dispatch to it (#1184)."""

from __future__ import annotations

import numpy as np
import pytest
from app.hydroclimate import _spill_path_rust



def _diamond_graph():
    # Diamond graph with an equal-elevation tie (source 0 -> {1, 2} -> 3), high rim 4, ocean 5.
    adj = [
        [1, 2, 4],
        [0, 3],
        [0, 3],
        [1, 2, 5],
        [0, 5],
        [3, 4],
    ]
    indptr = np.zeros(len(adj) + 1, dtype=np.int64)
    flat = []
    for i, nbrs in enumerate(adj):
        indptr[i + 1] = indptr[i] + len(nbrs)
        flat.extend(nbrs)
    indices = np.asarray(flat, dtype=np.int64)
    elev = np.array([10.0, 20.0, 20.0, 15.0, 80.0, -5.0], dtype=np.float64)
    is_ocean = np.array([False, False, False, False, False, True], dtype=np.bool_)
    return indptr, indices, elev, is_ocean



@pytest.mark.parametrize(
    ("target", "ceiling", "max_nodes"),
    [
        (5, 50.0, 64),  # reaches the ocean across the tied pair
        (5, 19.0, 64),  # the ceiling blocks every route
        (5, 50.0, 2),  # the node limit stops the search
        (3, 50.0, 64),  # an inland target
    ],
)
def test_spill_path_respects_ties_ceiling_and_search_limit(target, ceiling, max_nodes):
    indptr, indices, elev, is_ocean = _diamond_graph()
    expected = ([0, 1, 3] + ([5] if target == 5 else [])) if ceiling >= 20 and max_nodes >= 4 else []
    assert _spill_path_rust.spill_path(indptr, indices, elev, is_ocean, 0, target, ceiling, max_nodes) == expected


def test_spill_path_converts_input_dtypes():
    indptr, indices, elev, is_ocean = _diamond_graph()
    expected = _spill_path_rust.spill_path(indptr, indices, elev, is_ocean, 0, 5, 50.0, 64)
    converted = _spill_path_rust.spill_path(
        indptr.astype(np.int32), indices.astype(np.int32), elev.astype(np.float32), is_ocean.astype(np.uint8),
        np.int64(0), np.int64(5), np.float32(50.0), np.int64(64),
    )
    assert converted == expected


def test_spill_path_kernel_validates_inputs_without_panicking():
    rust = _spill_path_rust._rust
    indptr = np.array([0, 1, 2], dtype=np.int64)
    indices = np.array([1, 0], dtype=np.int64)
    elev = np.array([10.0, 5.0], dtype=np.float64)
    ocean = np.array([False, True], dtype=np.bool_)

    with pytest.raises(ValueError, match="out of bounds"):
        rust.spill_path_rs(indptr, indices, elev, ocean, 99, 1, 50.0, 16)
    with pytest.raises(ValueError, match="out of bounds"):
        rust.spill_path_rs(indptr, indices, elev, ocean, 0, 99, 50.0, 16)
    with pytest.raises(ValueError, match="shape mismatch"):
        rust.spill_path_rs(np.array([0, 1], dtype=np.int64), indices, elev, ocean, 0, 1, 50.0, 16)
    with pytest.raises(ValueError, match="neighbor index out of bounds"):
        rust.spill_path_rs(indptr, np.array([5, 0], dtype=np.int64), elev, ocean, 0, 1, 50.0, 16)
