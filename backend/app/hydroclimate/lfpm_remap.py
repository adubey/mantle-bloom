"""Conservative flux transfers for the RFC 0022 HEALPix moisture solve."""

from functools import lru_cache

import numpy as np
from scipy.sparse import csr_matrix

from .._native import require_rust

_rust_remap = require_rust("area_remap_rs")


@lru_cache(maxsize=16)
def _area_remap_cached(nside: int, order: int, rows: int, cols: int, samples: int):
    data, indices, indptr, target_fraction = _rust_remap.area_remap_rs(
        nside, order, rows, cols, samples,
    )
    overlaps = csr_matrix((data, indices, indptr), shape=(rows * cols, 12 * nside * nside))
    overlaps.has_sorted_indices = True
    overlaps.has_canonical_format = True
    for array in (overlaps.data, overlaps.indices, overlaps.indptr, target_fraction):
        array.flags.writeable = False
    return overlaps, target_fraction


def area_remap(hp, shape, samples=16):
    """Approximate overlaps by equal-area sampling, then close source columns.

    Pure spherical geometry depending only on `(nside, order, rows, cols, samples)`,
    cached across callers and planet radii (#1546)."""
    rows, cols = shape
    return _area_remap_cached(int(hp.nside), int(hp.order), int(rows), int(cols), int(samples))


def prolong(rain, beta):
    beta = np.asarray(beta)
    if beta.ndim != 1 or beta.size % rain.size:
        raise ValueError("fine beta must contain a whole number of children per parent")
    child_count = beta.size // rain.size
    if child_count < 1:
        raise ValueError("fine beta must contain at least one child per parent")
    weights = (1 / beta).reshape(rain.size, child_count)
    return (rain[:, None] * child_count * weights / weights.sum(axis=1, keepdims=True)).ravel()


def parent_transfer_residual(parent_rain, child_rain):
    scale = parent_rain.max()
    if child_rain.size % parent_rain.size:
        raise ValueError("fine rain must contain a whole number of children per parent")
    child_count = child_rain.size // parent_rain.size
    if child_count < 1:
        raise ValueError("fine rain must contain at least one child per parent")
    discrepancy = np.max(abs(child_rain.reshape(parent_rain.size, child_count).mean(axis=1) - parent_rain))
    return float(discrepancy / scale if scale else discrepancy)
