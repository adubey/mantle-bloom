"""The prepared map of the water lesson's planet: its format and its checks (#1220).

Standard library only, so the hosted front process (which never imports the simulation) can validate and serve it.
`lesson_water_map.py` writes this format at build time from a settled world; `lesson_water.validate` checks it here.

The map is a class raster plus a few features, not a node list, so it stays small:

- `rows`: one list per latitude row, north first, of alternating (class, run length) pairs that sum to `cols`.
  Column 0 starts at longitude -180 degrees and each cell is `360 / cols` degrees wide. A class is `CLASS_OCEAN`,
  `CLASS_LAND`, `CLASS_ICE`, or `CLASS_FIRST_LAKE + i` for the i-th entry of `lakes` (largest first).
- `lakes`, `ice`, `ocean`: what a click on that class reports.
- `rivers`: the largest networks by discharge, as flat edge lists in tenths of a degree, and `river_flow_m3_s`: each
  river's mouth discharge at every prepared stop (the one thing the map shows changing across the stops: lakes and
  ice extent take centuries to change, the stops run for two years).
"""

from __future__ import annotations

import json
import math

MAP_VERSION = 1
GRID_COLS = 720
GRID_ROWS = 360
CLASS_OCEAN = 0
CLASS_LAND = 1
CLASS_ICE = 2
CLASS_FIRST_LAKE = 3
MAX_LAKES = 250  # so a class fits in one byte
MAX_RIVERS = 30
RIVER_UNIT_DEG = 0.1
RIVER_MOUTHS = ("ocean", "lake", "other")
# The uncompressed size a served map may not exceed (plan v3, M9 budget).
MAX_MAP_BYTES = 400 * 1024


class MapInvalid(ValueError):
    """The map block is malformed; `lesson_water.validate` turns it into WaterDataUnavailable."""


def _finite(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _non_negative(value: object) -> bool:
    return _finite(value) and value >= 0


def _check_rows(map_data: dict, lake_count: int) -> None:
    rows = map_data.get("rows")
    if map_data.get("cols") != GRID_COLS or map_data.get("row_count") != GRID_ROWS:
        raise MapInvalid("the raster is not the grid this code expects")
    if not isinstance(rows, list) or len(rows) != GRID_ROWS:
        raise MapInvalid("the raster does not have one run list per row")
    highest = CLASS_FIRST_LAKE + lake_count - 1
    for index, runs in enumerate(rows):
        if not isinstance(runs, list) or not runs or len(runs) % 2:
            raise MapInvalid(f"raster row {index} is not (class, length) pairs")
        total = 0
        for cell_class, length in zip(runs[0::2], runs[1::2]):
            if not (isinstance(cell_class, int) and not isinstance(cell_class, bool) and CLASS_OCEAN <= cell_class <= max(highest, CLASS_ICE)):
                raise MapInvalid(f"raster row {index} has an unknown class {cell_class!r}")
            if not (isinstance(length, int) and not isinstance(length, bool) and length > 0):
                raise MapInvalid(f"raster row {index} has a run that is not a positive whole number")
            total += length
        if total != GRID_COLS:
            raise MapInvalid(f"raster row {index} covers {total} cells, not {GRID_COLS}")


def _check_features(map_data: dict) -> int:
    lakes = map_data.get("lakes")
    if not isinstance(lakes, list) or len(lakes) > MAX_LAKES:
        raise MapInvalid(f"lakes are not a list of at most {MAX_LAKES}")
    for lake in lakes:
        if not isinstance(lake, dict) or not all(_non_negative(lake.get(k)) for k in ("area_km2", "volume_km3", "max_depth_m")):
            raise MapInvalid("a lake lacks a finite non-negative area, volume or depth")
        if not (_finite(lake.get("lat")) and abs(lake["lat"]) <= 90 and _finite(lake.get("lon")) and abs(lake["lon"]) <= 180):
            raise MapInvalid("a lake has no position on the globe")
    volumes = [lake["volume_km3"] for lake in lakes]
    if volumes != sorted(volumes, reverse=True):
        raise MapInvalid("lakes are not ordered largest first")
    if not _non_negative(map_data.get("other_lakes_km3")):
        raise MapInvalid("the volume of the lakes outside the list is missing")
    for name, keys in (("ice", ("area_km2", "mean_thickness_m", "max_thickness_m", "water_km3")), ("ocean", ("area_km2",))):
        block = map_data.get(name)
        if not isinstance(block, dict) or not all(_non_negative(block.get(k)) for k in keys):
            raise MapInvalid(f"the {name} block lacks finite non-negative numbers")
    return len(lakes)


def _check_rivers(map_data: dict, stops: list[str]) -> None:
    rivers = map_data.get("rivers")
    if not isinstance(rivers, list) or len(rivers) > MAX_RIVERS:
        raise MapInvalid(f"rivers are not a list of at most {MAX_RIVERS}")
    limit_lon, limit_lat = round(180 / RIVER_UNIT_DEG), round(90 / RIVER_UNIT_DEG)
    for river in rivers:
        if not isinstance(river, dict) or not _non_negative(river.get("length_km")) or river.get("mouth") not in RIVER_MOUTHS:
            raise MapInvalid("a river lacks a length or a known kind of mouth")
        segments = river.get("segments")
        if not isinstance(segments, list) or not segments:
            raise MapInvalid("a river has no segments")
        for segment in segments:
            ok = isinstance(segment, list) and len(segment) == 4 and all(isinstance(v, int) and not isinstance(v, bool) for v in segment)
            if not ok or abs(segment[0]) > limit_lon or abs(segment[2]) > limit_lon or abs(segment[1]) > limit_lat or abs(segment[3]) > limit_lat:
                raise MapInvalid("a river segment is not four whole tenths of a degree on the globe")
    flows = map_data.get("river_flow_m3_s")
    if not isinstance(flows, dict) or sorted(flows) != sorted(stops):
        raise MapInvalid("river flows are not given for exactly the prepared stops")
    for stop in stops:
        values = flows[stop]
        if not isinstance(values, list) or len(values) != len(rivers) or not all(_non_negative(v) for v in values):
            raise MapInvalid(f"river flows at sunlight {stop} are not one finite non-negative number per river")


def check_map(map_data: object, stops: list[str]) -> dict:
    """Return `map_data` if it is a well-formed map for these stops, else raise MapInvalid."""
    if not isinstance(map_data, dict) or map_data.get("version") != MAP_VERSION:
        raise MapInvalid(f"the map is not version {MAP_VERSION}")
    lake_count = _check_features(map_data)
    _check_rows(map_data, lake_count)
    _check_rivers(map_data, stops)
    size = len(json.dumps(map_data, separators=(",", ":")))
    if size > MAX_MAP_BYTES:
        raise MapInvalid(f"the map is {size} bytes, over the {MAX_MAP_BYTES} byte budget")
    return map_data


def cell_class(map_data: dict, row: int, col: int) -> int:
    """The class of the raster cell at (row, col), for tests and tools; the browser has its own decoder."""
    position = 0
    runs = map_data["rows"][row]
    for value, length in zip(runs[0::2], runs[1::2]):
        position += length
        if col < position:
            return value
    raise IndexError(col)


def cell_at(lat_deg: float, lon_deg: float) -> tuple[int, int]:
    """The (row, col) of the cell holding a point, with the poles and the antimeridian folded into the grid."""
    row = min(GRID_ROWS - 1, max(0, int((90.0 - lat_deg) / (180.0 / GRID_ROWS))))
    col = int(((lon_deg + 180.0) % 360.0) / (360.0 / GRID_COLS))
    return row, min(GRID_COLS - 1, col)
