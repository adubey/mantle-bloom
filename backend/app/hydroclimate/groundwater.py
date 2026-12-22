"""Groundwater bypass: rain runoff that travels underground past closed basins (#1285).

Surface routing sends every node's runoff down the depression-filled path, so a closed basin
upstream of the sea collects its whole catchment and holds far more lake than Earth does.
Real runoff splits: a large share (the global baseflow index, 59 +/- 7%, Xie et al. 2024,
"Global baseflow index from observations") moves through the ground and re-enters a river
where the water table meets the surface, not at the basin's floor. This module moves that
share. `groundwater_emergence` names, for each land node, where its groundwater comes back up:
the first node past every closed basin on the depression-filled path (the outlet target of the
node's root lake, the same notion as `lakes.build_lake_hierarchy`'s own rim). `relocate_groundwater`
then moves the share there, conserving volume exactly. Water whose emergence node is the sea
is submarine groundwater discharge and is reported separately, not lost.
"""

from dataclasses import dataclass

import numpy as np


# Default share of each land node's rain runoff that bypasses surface transport. The global
# baseflow index is 59 +/- 7% of river flow (Xie et al. 2024); applied to runoff, not rainfall,
# because 60% of rainfall would exceed runoff in most climates (D1 of the #1285 plan).
GROUNDWATER_SHARE_DEFAULT = 0.6


@dataclass
class GroundwaterRelocation:
    """Result of `relocate_groundwater`, all volumes in the caller's units (m^3/yr)."""

    runoff_m3: np.ndarray  # runoff after relocation (ocean entries are left as given)
    to_ocean_m3: np.ndarray  # submarine groundwater discharge, per ocean node
    moved_m3: float  # total volume moved between distinct nodes (land to land plus to ocean)
    to_ocean_total_m3: float
    conservation_error: float  # |after - before| / before, 0 when nothing moved


def groundwater_emergence(
    forest: list,
    is_ocean: np.ndarray,
    points: np.ndarray | None = None,
    reach_km: float | None = None,
    planet_radius_m: float = 6.371e6,
) -> np.ndarray:
    """Return, per node, the node where its groundwater re-emerges.

    A node inside a root lake's catchment emerges at that root's `outlet_target_idx`, past the
    whole closed basin. A node outside every root (it already drains to the sea by surface),
    ocean nodes, and members of a root with no outlet (a closed world) emerge at themselves, so
    nothing moves. When `reach_km` is set, a node farther than that great-circle distance from
    its emergence node keeps its water.
    """
    n = len(is_ocean)
    emergence = np.arange(n, dtype=np.int64)
    for root in forest:
        target = int(root.outlet_target_idx)
        if target < 0 or target >= n:
            continue
        members = np.asarray(root.members, dtype=np.int64)
        emergence[members] = target
    emergence[is_ocean] = np.flatnonzero(is_ocean)
    # A root merged later can open into a catchment finalized earlier (its outlet target is a
    # member of another root), so follow the chain to the first node outside every root's
    # catchment. Pointer doubling; a chain is at most the forest's depth long.
    for _ in range(64):
        onward = emergence[emergence]
        if np.array_equal(onward, emergence):
            break
        emergence = onward
    if reach_km is not None and points is not None:
        moving = np.flatnonzero(emergence != np.arange(n))
        if len(moving):
            chord = np.linalg.norm(points[moving] - points[emergence[moving]], axis=1)
            unit_chord = chord / max(float(np.linalg.norm(points[0])), 1e-30)
            distance_km = 2.0 * np.arcsin(np.clip(unit_chord / 2.0, 0.0, 1.0)) * planet_radius_m / 1000.0
            too_far = moving[distance_km > reach_km]
            emergence[too_far] = too_far
    return emergence


def relocate_groundwater(
    rain_runoff_m3: np.ndarray,
    share: float,
    emergence: np.ndarray,
    is_ocean: np.ndarray,
) -> GroundwaterRelocation:
    """Move `share` of each land node's rain runoff to its emergence node.

    Volume is conserved: what leaves a node arrives at its emergence node, or at an ocean node
    when the basin's rim opens straight onto the sea (reported in `to_ocean_m3`). `share == 0`
    returns the input unchanged. Ocean nodes' own runoff is left as given.
    """
    if not 0.0 <= share <= 1.0:
        raise ValueError(f"groundwater share must be in [0, 1] (got {share})")
    n = len(rain_runoff_m3)
    if share <= 0.0:
        return GroundwaterRelocation(rain_runoff_m3.copy(), np.zeros(n), 0.0, 0.0, 0.0)
    moves = (emergence != np.arange(n)) & ~is_ocean
    moved = np.where(moves, share * rain_runoff_m3, 0.0)
    after = rain_runoff_m3 - moved
    arrivals = np.bincount(emergence[moves], weights=moved[moves], minlength=n).astype(float)
    to_ocean = np.where(is_ocean, arrivals, 0.0)
    after = after + np.where(is_ocean, 0.0, arrivals)
    before_total = float(rain_runoff_m3[~is_ocean].sum())
    after_total = float(after[~is_ocean].sum() + to_ocean.sum())
    error = abs(after_total - before_total) / before_total if before_total > 0.0 else 0.0
    return GroundwaterRelocation(after, to_ocean, float(moved.sum()), float(to_ocean.sum()), error)
