"""Landslide removal integrated over the relief it changes (#1471).

A slope fails at a rate proportional to its drop to the lowest neighbour. Taking the rock off
unloads the column, which rebounds, so a metre removed lowers the surface by only a fraction of
a metre and most of the drop is still there to fail. Evaluating the law once per step and
limiting it to the opening drop therefore made a long step remove far less than many short ones
over the same years (design principle 3). Here the law is sub-cycled on the terrain alone, with
no new climate, ice or river solve.

Within one sub-cycle a single link with a fixed receiver obeys dx/dt = k (D - b x), for x metres
of rock taken from a drop D that falls b metres per metre removed, so the sub-cycle removes
D/b (1 - exp(-b k dt)). That never takes the surface below the receiver.
"""

from __future__ import annotations

from collections.abc import Callable

import numpy as np

from . import mobile_cover

# Longest sub-cycle. Nodes and receivers both move, which the one-link solution above ignores,
# so the sub-cycle stays at the shortest world step in use.
SUBCYCLE_YEARS = 10_000.0


def integrate(
    *,
    elevation_m: np.ndarray,
    neighbor_idx: np.ndarray,
    distance_m: np.ndarray,
    years: float,
    bare_rate_m_per_yr: np.ndarray,
    height_weight: Callable[[np.ndarray], np.ndarray],
    relief_per_m: np.ndarray,
    area_m2: np.ndarray,
    cover_m: np.ndarray,
    substrate_keep: np.ndarray,
    limit_m: np.ndarray,
    is_ocean: np.ndarray,
    runout_slope: float,
) -> tuple[np.ndarray, np.ndarray]:
    """Metres of (mobile cover, substrate) each node sheds over `years`.

    `bare_rate_m_per_yr` is the detachment rate of bare rock per unit slope and unit
    `height_weight`; `neighbor_idx` and `distance_m` are (n, k) candidate receivers.
    `relief_per_m` is the surface drop per metre of column removed. Cover goes first, at its
    higher erodibility; `substrate_keep` (craton resistance) scales only the substrate, and no
    node gives up more than `limit_m` in total. Debris raises a flat receiver (slope under
    `runout_slope`), which shortens the drop; routing the debris stays with the caller.
    """
    n = len(elevation_m)
    rows = np.arange(n)
    z = np.array(elevation_m, dtype=float)
    cover_left = np.array(cover_m, dtype=float)
    cover_total = np.zeros(n)
    substrate_total = np.zeros(n)
    count = max(1, int(np.ceil(years / SUBCYCLE_YEARS - 1e-9)))
    dt = years / count
    for _ in range(count):
        lowest = np.argmin(z[neighbor_idx], axis=1)
        receiver = neighbor_idx[rows, lowest]
        drop = np.clip(z - z[receiver], 0.0, None)
        slope = drop / np.maximum(distance_m[rows, lowest], 1.0)
        capacity = bare_rate_m_per_yr * height_weight(z) * slope * dt
        entrained, detached = mobile_cover.strip_cover(cover_left, capacity)
        demand = entrained + detached * substrate_keep
        # Metres of surface fall per metre removed, counting the rise of a receiver that
        # keeps the debris. A submerged receiver keeps none here.
        settled = np.where(is_ocean[receiver], 0.0, np.clip(1.0 - slope[receiver] / runout_slope, 0.0, 1.0))
        rise_per_m = relief_per_m[receiver] * settled * area_m2 / area_m2[receiver]
        closing = relief_per_m + rise_per_m
        spent = np.divide(closing * demand, drop, out=np.zeros(n), where=drop > 0.0)
        relaxed = demand * np.divide(-np.expm1(-spent), spent, out=np.ones(n), where=spent > 0.0)
        removed = np.minimum(relaxed, np.clip(limit_m - cover_total - substrate_total, 0.0, None))
        from_cover = np.minimum(entrained, removed)
        cover_left -= from_cover
        cover_total += from_cover
        substrate_total += removed - from_cover
        z -= relief_per_m * removed
        np.add.at(z, receiver, rise_per_m * removed)
    return cover_total, substrate_total
