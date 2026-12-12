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
