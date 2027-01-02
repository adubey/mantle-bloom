"""Stranded-basin detection and cross-step persistence tracking (#122, #1341).

Split out from `stranded_basins.py` so `world.py`, `main.py` and `surface_parity.py` can
detect and reconcile endorheic below-sea-level basins without importing the offline CLI
module and its `persistence` dependency into the simulation import cycle.

- `find_stranded_basins` is a pure read of one already-resolved depression hierarchy
  (`lakes.build_lake_hierarchy`'s forest, exposed on `hydrology.HydrologyFields.lake_forest`).
  A top-level `Lake` with `max_depth is None` is exactly "no known spill to the ocean"; keep
  the ones whose floor is also below sea level.
- `reconcile_world_tracks` (called once per hydrology step from `world.step_world_progress`)
  matches this step's basins to last step's by centroid proximity and carries a first-seen
  timestamp forward on `world.stranded_basin_tracks`.
- `enrich_with_persistence` is the read-only side, shared by the server endpoint and the
  offline CLI dump.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol


class StrandedBasinHost(Protocol):
    """Minimum host surface read/updated by stranded-basin tracking."""

    elapsed_years: float
    hydrology_cache: Any
    sea_level_m: float
    stranded_basin_tracks: Any

import numpy as np

from .. import geometry
from . import hydrology, lakes


# A stranded basin drifts with its own plate at most ~MAX_PLATE_RATE (15 cm/yr) -> ~15 km per
# 100-ky step, far under this; two genuinely distinct stranded basins in the GitHub issue #122
# investigation were different depths and well separated. So a fixed ~0.08 rad (~500 km)
# centroid gate reliably re-identifies the same basin step to step without ever fusing two.
MATCH_DISTANCE_RAD = 0.08


@dataclass
class StrandedBasin:
    """One endorheic, below-sea-level, ocean-disconnected basin as of the step it's read from.
    `first_seen_years`/`persisted_years`/`steps_seen` are `None` straight out of
    `find_stranded_basins` and filled in by `enrich_with_persistence` (or
    `reconcile_world_tracks`)."""

    floor_elevation_m: float
    depth_below_sea_level_m: float  # sea_level_m - floor_elevation_m, always > 0
    catchment_node_count: int  # the full geometric catchment (Lake.members)
    flooded_node_count: int  # members currently holding visible standing water
    water_elevation_m: float | None  # current standing-water surface; None if bone dry
    centroid_xyz: tuple[float, float, float]  # unit vector, catchment centroid
    centroid_lat_deg: float
    centroid_lon_deg: float
    floor_xyz: tuple[float, float, float]  # the lowest member node's position
    first_seen_years: float | None = None
    persisted_years: float | None = None
    steps_seen: int | None = None


@dataclass
class StrandedBasinTrack:
    """One entry in `world.stranded_basin_tracks`: the minimal cross-step memory a stranded
    basin needs, reconciled by centroid proximity each step (see the module docstring)."""

    centroid_xyz: np.ndarray  # (3,) unit vector
    first_seen_years: float
    last_seen_years: float
    steps_seen: int


def find_stranded_basins(
    forest: list[lakes.Lake],
    elevation: np.ndarray,
    points: np.ndarray,
    lake_depth: np.ndarray,
    sea_level_m: float,
) -> list[StrandedBasin]:
    """Every top-level basin in `forest` that is endorheic (`max_depth is None` -- no path to
    the ocean at any fill level) *and* whose floor sits below `sea_level_m`. Roots only: an
    endorheic root is the maximal "no drainage" unit, and its floor is the min over every
    descendant, so a deep sub-basin below sea level is already covered by its root."""
    visible = hydrology.LAKE_MIN_VISIBLE_DEPTH_M
    basins: list[StrandedBasin] = []
    for lake in forest:
        if lake.max_depth is not None:
            continue  # has a spill path to the ocean -- drains eventually, not stranded
        if lake.floor_elevation >= sea_level_m:
            continue  # endorheic but above sea level -- an ordinary closed basin, not the pit
        members = lake.members
        member_pts = points[members]
        centroid = geometry.normalize(member_pts.mean(axis=0))
        lat, lon = geometry.xyz_to_latlon(centroid)
        flooded = members[lake_depth[members] > visible]
        floor_node = int(members[np.argmin(elevation[members])])
        basins.append(
            StrandedBasin(
                floor_elevation_m=float(lake.floor_elevation),
                depth_below_sea_level_m=float(sea_level_m - lake.floor_elevation),
                catchment_node_count=int(len(members)),
                flooded_node_count=int(len(flooded)),
                water_elevation_m=float(lake.current_water_elevation) if len(flooded) > 0 else None,
                centroid_xyz=tuple(float(c) for c in centroid),
                centroid_lat_deg=round(float(np.degrees(lat)), 3),
                centroid_lon_deg=round(float(np.degrees(lon)), 3),
                floor_xyz=tuple(float(c) for c in points[floor_node]),
            )
        )
    # Deepest first -- the ones the coastal section cares about most sit at the top.
    basins.sort(key=lambda b: -b.depth_below_sea_level_m)
    return basins


def _nearest_track(
    prev_centroids: np.ndarray | None, used: np.ndarray | None, centroid: np.ndarray
) -> int | None:
    """Index of the closest not-yet-claimed previous track within `MATCH_DISTANCE_RAD` of
    `centroid`, or `None`."""
    if prev_centroids is None or len(prev_centroids) == 0:
        return None
    dist = geometry.angular_distance(prev_centroids, centroid)
    dist = np.where(used, np.inf, dist)
    j = int(np.argmin(dist))
    return j if dist[j] <= MATCH_DISTANCE_RAD else None


def enrich_with_persistence(
    basins: list[StrandedBasin], tracks: list[StrandedBasinTrack], elapsed_years: float
) -> list[StrandedBasin]:
    """Fill each basin's `first_seen_years`/`persisted_years`/`steps_seen` from whichever
    stored track its centroid matches -- read-only, no track mutation (the server endpoint and
    the offline dump both go through here against an at-most-one-step-stale
    `world.stranded_basin_tracks`, the same staleness tolerance `hydrology_cache` itself
    carries). A basin with no matching track is brand new this step: persisted 0, 1 step."""
    prev_centroids = np.array([t.centroid_xyz for t in tracks]) if tracks else None
    used = np.zeros(len(tracks), dtype=bool)
    for basin in basins:
        centroid = np.asarray(basin.centroid_xyz)
        match = _nearest_track(prev_centroids, used, centroid)
        if match is None:
            basin.first_seen_years = elapsed_years
            basin.persisted_years = 0.0
            basin.steps_seen = 1
        else:
            used[match] = True
            track = tracks[match]
            basin.first_seen_years = track.first_seen_years
            basin.persisted_years = elapsed_years - track.first_seen_years
            basin.steps_seen = track.steps_seen + 1
    return basins


def reconcile_world_tracks(world: StrandedBasinHost) -> list[StrandedBasin]:
    """Recompute this step's stranded basins from `world.hydrology_cache` and replace
    `world.stranded_basin_tracks` with the reconciled set: matched basins keep their
    first-seen timestamp and bump `steps_seen`; unmatched basins start a fresh track; tracks
    with no basin this step are dropped. Called once per step from `world.step_world`, only on
    a step that actually recomputed hydrology. Returns the enriched basin list."""
    fields = world.hydrology_cache
    if fields is None or len(fields.points) == 0:
        world.stranded_basin_tracks = []
        return []
    basins = find_stranded_basins(
        fields.lake_forest, fields.elevation, fields.points, fields.lake_depth, world.sea_level_m
    )
    enrich_with_persistence(basins, world.stranded_basin_tracks, world.elapsed_years)
    world.stranded_basin_tracks = [
        StrandedBasinTrack(
            centroid_xyz=np.asarray(basin.centroid_xyz, dtype=float),
            first_seen_years=float(basin.first_seen_years),
            last_seen_years=world.elapsed_years,
            steps_seen=int(basin.steps_seen),
        )
        for basin in basins
    ]
    return basins
