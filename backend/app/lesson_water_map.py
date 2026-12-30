"""Builds the water lesson's prepared map from a settled world (#1220). Used only by the dataset builder
(`bin/debug/build_water_lesson.py`): the hosted process serves the result and never imports this module, which needs
numpy and scipy. The format and its checks live in `lesson_water_map_format.py`.

The map is read from the world's own hydrology result (`hydrology.display_cache`), with the same helpers the River
and Lake Inspectors use (`hydrology.lake_components`, `group_rivers`, `flow_segments`), so a lake or river here is
the one those views show for the same world. The coastline is not stored: the page draws it where the raster passes
from ocean to land, which keeps the file under budget (the real Earth's coastline is about 25,000 segments).
"""

from __future__ import annotations

import numpy as np
from scipy.spatial import cKDTree

from . import geometry, plates
from .elevation_lines import line_spacing_rad
from .hydroclimate import hydrology
from .lesson_water_map_format import (
    CLASS_FIRST_LAKE, CLASS_ICE, CLASS_LAND, CLASS_OCEAN, GRID_COLS, GRID_ROWS, MAP_VERSION, MAX_LAKES, MAX_RIVERS,
    RIVER_UNIT_DEG,
)

KM2 = 1.0e6
KM3 = 1.0e9
# Water in a metre of ice, as the sea-level solver counts it (`eustasy._ICE_WATER_EQUIVALENT`; a test holds them equal).
ICE_WATER_EQUIVALENT = 0.917


class MapSourceMissing(ValueError):
    """The world has no hydrology result for its current step, so there is nothing to draw."""


def _degrees(xyz: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    lat, lon = geometry.xyz_to_latlon(xyz)
    return np.degrees(lat), np.degrees(lon)


def _run_lengths(row: np.ndarray) -> list[int]:
    """One raster row as alternating class and run length."""
    change = np.flatnonzero(np.diff(row)) + 1
    starts = np.concatenate([[0], change])
    lengths = np.diff(np.concatenate([starts, [len(row)]]))
    out: list[int] = []
    for start, length in zip(starts.tolist(), lengths.tolist()):
        out += [int(row[start]), int(length)]
    return out


def _lakes(h, areas_m2: np.ndarray) -> tuple[list[dict], list[np.ndarray], float]:
    """The lake bodies (connected visible-lake nodes), largest first: those listed (at most MAX_LAKES) with their
    node groups, and the volume of the rest."""
    is_lake = np.asarray(h.lake_depth) > hydrology.LAKE_MIN_VISIBLE_DEPTH_M
    bodies = hydrology.lake_components(is_lake, h.neighbor_idx)
    volumes = [float(np.dot(areas_m2[m], h.lake_depth[m])) for m in bodies]
    order = sorted(range(len(bodies)), key=lambda i: -volumes[i])
    listed, groups = [], []
    for i in order[:MAX_LAKES]:
        members = bodies[i]
        centre = h.points[members].mean(axis=0)
        centre /= np.linalg.norm(centre)
        lat, lon = _degrees(centre)
        listed.append({
            "lat": round(float(lat), 2), "lon": round(float(lon), 2), "area_km2": float(areas_m2[members].sum() / KM2),
            "volume_km3": volumes[i] / KM3, "max_depth_m": float(h.lake_depth[members].max()),
        })
        groups.append(members)
    return listed, groups, sum(volumes[i] for i in order[MAX_LAKES:]) / KM3


def _node_classes(h, lake_groups: list[np.ndarray]) -> np.ndarray:
    classes = np.full(len(h.points), CLASS_LAND, dtype=np.uint8)
    classes[np.asarray(h.glacier_depth) > 0.0] = CLASS_ICE
    for index, members in enumerate(lake_groups):
        classes[members] = CLASS_FIRST_LAKE + index
    classes[np.asarray(h.is_ocean, dtype=bool)] = CLASS_OCEAN
    return classes


def _raster(h, classes: np.ndarray) -> list[list[int]]:
    """Each half-degree cell takes the class of the mesh node nearest its centre."""
    lats = 90.0 - (np.arange(GRID_ROWS) + 0.5) * (180.0 / GRID_ROWS)
    lons = -180.0 + (np.arange(GRID_COLS) + 0.5) * (360.0 / GRID_COLS)
    lon_grid, lat_grid = np.meshgrid(np.radians(lons), np.radians(lats))
    centres = geometry.latlon_to_xyz(lat_grid.ravel(), lon_grid.ravel())
    _, nearest = cKDTree(np.asarray(h.points)).query(centres)
    grid = classes[nearest].reshape(GRID_ROWS, GRID_COLS)
    return [_run_lengths(grid[row]) for row in range(GRID_ROWS)]


def _tenths(points: np.ndarray) -> np.ndarray:
    lat, lon = _degrees(points)
    return np.stack([np.round(lon / RIVER_UNIT_DEG), np.round(lat / RIVER_UNIT_DEG)], axis=1).astype(int)


def _rivers(h) -> tuple[list[dict], list[int]]:
    """The MAX_RIVERS networks with the greatest mouth discharge: their edges in tenths of a degree, and their
    mouth nodes (the index each stop's discharge is read at)."""
    networks = sorted(hydrology.group_rivers(h), key=lambda river: -river.flow_rate)[:MAX_RIVERS]
    out, mouths = [], []
    for river in networks:
        from_idx, to_idx, _, _ = hydrology.flow_segments(h, river.member_idx)
        start, end = _tenths(h.points[from_idx]), _tenths(h.points[to_idx])
        segments = [[int(a[0]), int(a[1]), int(b[0]), int(b[1])] for a, b in zip(start, end) if (a != b).any()]
        if not segments:
            continue
        out.append({"length_km": float((river.length_m or 0.0) / 1000.0), "mouth": river.mouth_type, "segments": segments})
        mouths.append(int(river.mouth_idx))
    return out, mouths


def build_shared_map(world) -> tuple[dict, list[int]]:
    """The map every stop shares, from `world`'s hydrology result, and the mouth node of each listed river.
    Raises MapSourceMissing if the world has none for its current step."""
    h = hydrology.display_cache(world)
    if h is None:
        raise MapSourceMissing("the world has no hydrology result for its current step")
    areas_m2 = plates.collect_all_accounting_areas_m2(h.plates_in_order, line_spacing_rad(world.node_density))
    lakes, groups, other_km3 = _lakes(h, areas_m2)
    classes = _node_classes(h, groups)
    # Every node that holds ice, including the few under a lake or at the shore, so the water in it adds up to the
    # ice row's stock (the raster shows a cell as ice only where it is not water).
    ice = np.asarray(h.glacier_depth) > 0.0
    ice_area = float(areas_m2[ice].sum())
    rivers, mouths = _rivers(h)
    return {
        "version": MAP_VERSION, "cols": GRID_COLS, "row_count": GRID_ROWS, "rows": _raster(h, classes),
        "lakes": lakes, "other_lakes_km3": other_km3,
        "ice": {
            "area_km2": ice_area / KM2,
            "mean_thickness_m": float(np.dot(areas_m2[ice], h.glacier_depth[ice]) / ice_area) if ice_area > 0 else 0.0,
            "max_thickness_m": float(np.max(h.glacier_depth[ice])) if ice.any() else 0.0,
            "water_km3": float(ICE_WATER_EQUIVALENT * np.dot(areas_m2[ice], h.glacier_depth[ice]) / KM3),
        },
        "ocean": {"area_km2": float(areas_m2[classes == CLASS_OCEAN].sum() / KM2)},
        "rivers": rivers,
    }, mouths


def river_flows(discharge_m3_s: np.ndarray, mouths: list[int]) -> list[float]:
    """Each listed river's mouth discharge from one stop's hydrology result."""
    return [float(discharge_m3_s[m]) for m in mouths]


# How closely the map's water must match the reservoir rows it illustrates (plan v3.1: 2%). The lake row's closing stock
# also holds the ice floating on lakes, which the map's liquid lakes leave out.
RECONCILE_TOLERANCE = 0.02


def reconcile(map_data: dict, rows: dict) -> list[str]:
    """What is wrong where the map's lakes and ice do not add up to the baseline stop's rows (`rows` is that
    scenario's `rows` object); an empty list when they do."""
    problems = []
    lake_km3 = sum(lake["volume_km3"] for lake in map_data["lakes"]) + map_data["other_lakes_km3"]
    for name, mapped, closing_m3 in (
        ("lakes", lake_km3, rows["lakes"]["notes"]["closing_m3"]), ("ice", map_data["ice"]["water_km3"], rows["ice"]["notes"]["closing_m3"]),
    ):
        stored = closing_m3 / KM3
        if not abs(mapped - stored) <= RECONCILE_TOLERANCE * stored:
            problems.append(f"the map's {name} hold {mapped:.6g} km3 of water, the {name} row's closing stock is {stored:.6g} km3")
    return problems
