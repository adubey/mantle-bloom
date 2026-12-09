"""Contract tests for the native lake spill-path adapter and hydrology's dispatch to it (#1184)."""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest
from app.hydroclimate import _spill_path_rust, hydrology

from .river_fixtures import DRY_SPILL_PATH, segment_pairs, spill_hop_fields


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


def _reference_path(indptr, indices, elev, is_ocean, source, target, ceiling, max_nodes):
    level = hydrology._spill_pass_level(indptr, indices, elev, is_ocean, source, target, float(ceiling), int(max_nodes))
    if not np.isfinite(level):
        return []
    return list(hydrology._fewest_hops_path(indptr, indices, elev, is_ocean, source, target, float(level)))


def test_spill_path_kernel_is_available():
    assert _spill_path_rust.RUST_AVAILABLE is True
    assert hydrology._spill_path_can_use_rust() is True


@pytest.mark.parametrize(
    ("target", "ceiling", "max_nodes"),
    [
        (5, 50.0, 64),  # reaches the ocean across the tied pair
        (5, 19.0, 64),  # the ceiling blocks every route
        (5, 50.0, 2),  # the node limit stops the search
        (3, 50.0, 64),  # an inland target
    ],
)
def test_spill_path_matches_reference_search(target, ceiling, max_nodes):
    indptr, indices, elev, is_ocean = _diamond_graph()
    expected = _reference_path(indptr, indices, elev, is_ocean, 0, target, ceiling, max_nodes)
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


def test_stale_module_missing_spill_path_export_falls_back(caplog):
    assert _spill_path_rust._resolve_rust_module(_spill_path_rust._rust) is _spill_path_rust._rust
    with caplog.at_level("WARNING", logger=_spill_path_rust.__name__):
        resolved = _spill_path_rust._resolve_rust_module(SimpleNamespace(render_elevation=object()))
    assert resolved is None
    assert "spill_path_rs" in caplog.text
    assert "bin/build_rust.py" in caplog.text


def test_hydrology_spill_path_is_the_same_with_and_without_the_kernel(monkeypatch):
    assert segment_pairs(spill_hop_fields(lake_m=0.0), [2]) == DRY_SPILL_PATH

    monkeypatch.setattr(_spill_path_rust, "RUST_AVAILABLE", False)
    assert hydrology._spill_path_can_use_rust() is False
    assert segment_pairs(spill_hop_fields(lake_m=0.0), [2]) == DRY_SPILL_PATH


@pytest.mark.parametrize("attr", ["_spill_pass_level", "_fewest_hops_path"])
def test_monkeypatched_reference_search_bypasses_the_kernel(monkeypatch, attr):
    calls = []
    original = getattr(hydrology, attr)

    def _counted(*args):
        calls.append(attr)
        return original(*args)

    monkeypatch.setattr(hydrology, attr, _counted)
    assert hydrology._spill_path_can_use_rust() is False
    assert segment_pairs(spill_hop_fields(lake_m=0.0), [2]) == DRY_SPILL_PATH
    assert calls
