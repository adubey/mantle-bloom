"""What a lesson page may ask for (#1229). No numpy, so the hosted public process can validate a
request without importing the simulation (see test_hosted_entry_point_does_not_import_simulation)."""

from __future__ import annotations

import math

# The sea-level lesson's slider: -150 to +250 m in 10 m steps, so 41 distinct maps exist.
SEA_LEVEL_MIN_M = -150
SEA_LEVEL_MAX_M = 250
SEA_LEVEL_STEP_M = 10
SEA_LEVEL_LESSON_WIDTH = 1100
SEA_LEVEL_LESSON_HEIGHT = 611

# The save each lesson world is loaded from, inside the lesson directory. This is the file
# `bin/debug/build_earth_save.py` writes by default.
LESSON_SAVE_FILES = {"sea-level": "earth-etopo2022.bloom"}


def snap_sea_level(level_m: float) -> int:
    """The lesson's own sea level nearest to `level_m`, clamped to its range (a tie goes to the
    even multiple of the step, as Python's `round` does).

    Snapping bounds the number of renders any client can cause to 41, which is also what lets
    the server cache them all. Raises ValueError for NaN or infinity."""
    if not math.isfinite(level_m):
        raise ValueError("sea level must be a finite number of metres")
    clamped = min(max(level_m, SEA_LEVEL_MIN_M), SEA_LEVEL_MAX_M)
    return int(round(clamped / SEA_LEVEL_STEP_M)) * SEA_LEVEL_STEP_M


# The river lesson's slider: how far the outlet moves from where the river started, in 100 m
# steps (a fall is negative). Nine distinct runs exist, so the server can cache them all.
RIVER_CHANGE_MIN_M = -500
RIVER_CHANGE_MAX_M = 300
RIVER_CHANGE_STEP_M = 100


def snap_river_change(change_m: float) -> int:
    """The river lesson's outlet change nearest to `change_m`, clamped to its range. Raises
    ValueError for NaN or infinity."""
    if not math.isfinite(change_m):
        raise ValueError("the outlet change must be a finite number of metres")
    clamped = min(max(change_m, RIVER_CHANGE_MIN_M), RIVER_CHANGE_MAX_M)
    return int(round(clamped / RIVER_CHANGE_STEP_M)) * RIVER_CHANGE_STEP_M


# The glacier lesson's slider: temperature offset from today's mountain climate, in 1 deg C
# steps (-4 to +4 C). Nine distinct runs exist, so the server can cache them all.
GLACIER_TEMP_MIN_C = -4
GLACIER_TEMP_MAX_C = 4
GLACIER_TEMP_STEP_C = 1
GLACIER_PROFILE_POINTS = 40
GLACIER_BED_MIN_M = 0.0
GLACIER_BED_MAX_M = 5000.0


def snap_glacier_temp(temp_c: float) -> int:
    """The glacier lesson's temperature offset nearest to `temp_c`, clamped to its range.
    Raises ValueError for NaN or infinity."""
    if not math.isfinite(temp_c):
        raise ValueError("temperature change must be a finite number of degrees")
    clamped = min(max(temp_c, GLACIER_TEMP_MIN_C), GLACIER_TEMP_MAX_C)
    return int(round(clamped / GLACIER_TEMP_STEP_C)) * GLACIER_TEMP_STEP_C


# The rain-shadow lesson (#1221) turns the wind between the two directions that cross its range: from the
# south (180) and from the north (0). Two answers exist, so the server can cache both.
RAIN_WINDS = (0, 180)


def snap_rain_wind(wind_from_deg: float) -> int:
    """The rain lesson's wind nearest to the compass bearing `wind_from_deg` (any angle, so 359 is a wind
    from the north). A tie goes to the south wind. Raises ValueError for NaN or infinity."""
    if not math.isfinite(wind_from_deg):
        raise ValueError("the wind must be a finite compass bearing")
    # Distance of the bearing from due north, 0 (north) to 180 (south).
    from_north = abs((wind_from_deg + 180.0) % 360.0 - 180.0)
    return 0 if from_north < 90.0 else 180


# The rain lesson's "draw your own range" step (#1221): a square of SANDBOX_CELLS x SANDBOX_CELLS cells, each a
# height level 0 to 9, one digit each (SANDBOX_LEVEL_M metres a level), sent row by row from the top of the picture, and a wind from
# one of eight directions. The request is the whole of the student's state, so nothing is kept per student.
SANDBOX_CELLS = 40
SANDBOX_LEVEL_M = 500


def parse_sandbox_terrain(terrain: str) -> tuple[int, ...]:
    """The drawn terrain as heights levels, from SANDBOX_CELLS * SANDBOX_CELLS digits. Raises ValueError for
    anything else, so a client cannot make the server compute from a malformed or oversized request."""
    if len(terrain) != SANDBOX_CELLS * SANDBOX_CELLS or not terrain.isascii() or not terrain.isdigit():
        raise ValueError(f"the terrain must be {SANDBOX_CELLS * SANDBOX_CELLS} digits, one per cell")
    return tuple(int(c) for c in terrain)


def snap_sandbox_wind(wind_from_deg: float) -> int:
    """The sandbox wind nearest to the compass bearing `wind_from_deg`, one of eight 45 degree steps (any
    angle: 350 is a wind from the north). Raises ValueError for NaN or infinity."""
    if not math.isfinite(wind_from_deg):
        raise ValueError("the wind must be a finite compass bearing")
    return int(round((wind_from_deg % 360.0) / 45.0)) % 8 * 45


def clamp_glacier_bed(bed_m: list[float]) -> list[float]:
    """Validate and clamp a user-drawn 1D mountain profile for `/public/lessons/glacier/custom`."""
    if len(bed_m) != GLACIER_PROFILE_POINTS:
        raise ValueError(f"bed_m must have {GLACIER_PROFILE_POINTS} elevation points")
    out: list[float] = []
    for v in bed_m:
        if not math.isfinite(v):
            raise ValueError("bed elevations must be finite numbers of metres")
        out.append(min(max(float(v), GLACIER_BED_MIN_M), GLACIER_BED_MAX_M))
    return out


# The water lesson (#1220) turns the sun's strength, in percent of today's, across five prepared engine
# runs (`backend/app/data/water_lesson.json`). A stop is a run the engine really made; nothing between them is
# interpolated, so the slider snaps to a stop.
WATER_SUNLIGHT_STOPS = (-4, -2, 0, 2, 4)
WATER_SUNLIGHT_BASELINE = 0
# The setting the guided prediction compares with today's: the change the ocean's residence time shows.
WATER_SUNLIGHT_GUIDED = 4


# The planets the water lesson has prepared answers for (one dataset file each, `lesson_water.planet_path`). The first
# is the default, so a caller that never names a planet gets Earth.
WATER_PLANETS = ("earth", "made_up")
WATER_PLANET_DEFAULT = WATER_PLANETS[0]


def check_water_planet(planet: str) -> str:
    """`planet` if the water lesson has prepared it, else ValueError (a route answers 400)."""
    if planet not in WATER_PLANETS:
        raise ValueError(f"unknown planet; choose one of {', '.join(WATER_PLANETS)}")
    return planet


def snap_water_sunlight(change_pct: float) -> int:
    """The water lesson's prepared sunlight change nearest to `change_pct`, clamped to its range (a tie
    goes to the stop nearer today's sunlight, the one with the smaller magnitude). Raises ValueError for
    NaN or infinity."""
    if not math.isfinite(change_pct):
        raise ValueError("the sunlight change must be a finite percentage")
    return min(WATER_SUNLIGHT_STOPS, key=lambda stop: (abs(stop - change_pct), abs(stop)))


# The watershed lesson (#1223) runs on a 1,000 km x 1,000 km regional range at four rainfall percentages.
WATERSHED_RAIN_STOPS = (50, 100, 150, 200)
WATERSHED_SIZE_KM = 1000.0


def snap_watershed_point(east_km: float, north_km: float) -> tuple[float, float]:
    """Clamp a watershed map coordinate to `[0, WATERSHED_SIZE_KM]`. Raises ValueError for NaN or infinity."""
    if not (math.isfinite(east_km) and math.isfinite(north_km)):
        raise ValueError("coordinates must be finite numbers of kilometres")
    return (
        min(max(float(east_km), 0.0), WATERSHED_SIZE_KM),
        min(max(float(north_km), 0.0), WATERSHED_SIZE_KM),
    )
