"""Conservative flux transfers for the RFC 0022 HEALPix moisture solve."""

import numpy as np
from scipy.sparse import coo_matrix, vstack


def area_remap(hp, shape, samples=16):
    """Approximate overlaps by equal-area sampling, then close source columns."""
    rows, cols = shape
    sine_edges = np.sin(np.linspace(np.pi / 2, -np.pi / 2, rows + 1))
    delta = sine_edges[:-1] - sine_edges[1:]
    target_fraction = np.repeat(delta / (2 * cols), cols)
    offsets = (np.arange(samples) + 0.5) / samples
    slabs = []
    for start in range(0, rows, 16):
        end = min(start + 16, rows)
        slabs.append(overlap_slab(hp, cols, sine_edges[start:end], delta[start:end], offsets))
    overlaps = vstack(slabs, format="csr")
    shares = np.asarray(overlaps.sum(axis=0)).ravel()
    if np.any(shares == 0.0):
        raise ValueError("Increase overlap sampling so every HEALPix cell is covered")
    overlaps.data /= shares[overlaps.indices] * hp.npix
    return overlaps, target_fraction


def overlap_slab(hp, width, sine_top, delta, offsets):
    rows = len(delta)
    targets = np.arange(rows * width)
    longitude_subpoints = -np.pi + (np.arange(width)[:, None] + offsets) * (2 * np.pi / width)
    latitude_subpoints = np.arcsin(sine_top[:, None] - delta[:, None] * offsets)
    samples = len(offsets)
    # Use a Cartesian product within each slab. Small slabs bound the temporary
    # coordinate arrays while each output row keeps all of its samples.
    lat = np.broadcast_to(latitude_subpoints[:, None, :, None], (rows, width, samples, samples))
    lon = np.broadcast_to(longitude_subpoints[None, :, None, :], lat.shape)
    source = hp.ang2pix(lon.ravel(), lat.ravel())
    weights = np.repeat(delta / (2 * width * samples**2), width * samples**2)
    return coo_matrix((weights, (np.repeat(targets, samples**2), source)),
                      shape=(len(targets), hp.npix)).tocsr()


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
