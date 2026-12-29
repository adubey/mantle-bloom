"""Two fixed-bed Earth experiments (#1436). The hosted process needs only the standard library."""

import base64
from datetime import date
from functools import lru_cache
import json
import logging
import math
from pathlib import Path
import re

from . import lesson_dataset, lesson_water

DATA_PATH = lesson_water.DATA_DIR / "ice_sea_lesson.json"
MAX_BYTES = 1024 * 1024
MAP_COLS, MAP_ROWS = 720, 360
CHANGE_M = 10
OCEAN, LAND, ICE, LAKE, RIVER = range(5)
# Keep the underlying surface recoverable even after complete ice loss (#1436).
GAIN, LOSS = 5, 10
DENSITY = 4
PPM = (400, 800)
INTERVALS = (100, 250)
END_YEAR = 1000
# For reporting closure only. The engine solves sea level using the actual basin geometry.
AREA_M2 = 3.6e14
RULE = {"chunk_years": 100, "refresh_years": 1000, "window_years": 1000, "max_years": 30000, "tolerance": 0.01}
CONTROL = {
    "atmosphere_mode": "composition", "background_pressure_bar": 1.0128447, "ice_age_period_years": 0,
    "held_climate": True, "fixed_bed": True, "glacier_march": True, "march_cost": "approx-pred-tight",
}
FINGERPRINT_MANIFEST = (*lesson_water.FINGERPRINT_MANIFEST,
    "backend/app/lesson_ice_sea.py", "bin/debug/build_ice_sea_lesson.py", "bin/debug/build_earth_save.py",
    "bin/debug/regenerate_lesson_worlds.py", "backend/app/initial_terrain.py", "backend/app/real_plates.py", "backend/app/hydroclimate/geology.py",
    "backend/app/worldsketch.py", "backend/app/data/real_land_mask.npz",
    "backend/app/initial_rock_ages.py", "backend/app/torque.py", "backend/app/data/major_plates.json",
    "backend/app/data/ridge_trench_centers.json", "backend/app/data/plate_owner_grid.npz",
)


def engine_input_fingerprint(root: Path) -> str:
    return lesson_dataset.engine_input_fingerprint(root, FINGERPRINT_MANIFEST)


def _require(condition, reason):
    if not condition:
        raise ValueError(reason)


def _number(value) -> bool:
    return type(value) in (int, float) and math.isfinite(value)


def _provenance(data):
    source = data["source"]
    _require(data["fingerprints"].keys() == {"engine_input", "content"}, "unexpected verification record")
    _require(type(data["schema"]) is int and data["schema"] == 3 and data["control"] == CONTROL, "unexpected controls")
    _require(re.fullmatch("[0-9a-f]{40}", data["engine_revision"]), "invalid engine revision")
    _require(date.fromisoformat(data["prepared"]).isoformat() == data["prepared"], "invalid build date")
    _require(type(source["seed"]) is int and source["seed"] == 1 and source["node_density"] == DENSITY and source["climate_density"] == 4, "wrong Earth")
    _require(source["save_name"] == "earth-etopo2022-settled.bloom" and
             source["raw_name"] == "earth-etopo2022.bloom", "unexpected save names")
    for digest in (source["sha256"], source["raw_sha256"], data["fingerprints"]["engine_input"]):
        _require(re.fullmatch("[0-9a-f]{64}", digest), "invalid checksum")
    years = source["settled_years"]
    _require(source["rule"] == RULE and type(years) is int and RULE["window_years"] <= years <= RULE["max_years"]
             and years % RULE["chunk_years"] == 0, "invalid settlement")
    _require(_number(source["total_m3"]) and source["total_m3"] > 0, "invalid inventory")


STOCKS = {"year", "level_m", "ice_km3", "other_km3", "ocean_km3", "water_error_m"}
DIAGNOSTICS = {"ice_error_fraction", "capped_m3", "unresolved_m3", "marched_years", "held_years",
               "substeps", "lake_overflow_m3", "lake_residual_m3", "stranded_overflow_m3", "land_residual_m3"}


def _check_map(encoded, year):
    # Four bits of class and four of (run length - 1), row major from the north-west.
    _require(isinstance(encoded, str), "missing globe")
    runs = base64.b64decode(encoded, validate=True)
    _require(sum((byte & 15) + 1 for byte in runs) == MAP_COLS * MAP_ROWS, "wrong globe size")
    classes = {byte >> 4 for byte in runs}
    _require({OCEAN, LAND}.issubset(classes) and max(classes) <= (LOSS + RIVER if year else RIVER), "bad globe classes")


def check_point(row, year, interval, total):
    keys = STOCKS | DIAGNOSTICS if year else STOCKS
    if interval == INTERVALS[0]:
        _check_map(row.get("map"), year)
        keys = keys | {"map"}
    _require(row.keys() == keys and all(_number(v) for k, v in row.items() if k != "map")
             and row["year"] == year, "invalid checkpoint")
    stores = (row["ice_km3"], row["other_km3"], row["ocean_km3"])
    error = (math.fsum(stores) * 1e9 - total) / AREA_M2
    _require(min(stores) >= 0 and abs(error) <= 0.01 and math.isclose(error, row["water_error_m"], abs_tol=1e-12), "water inventory")
    if year:
        _require(row["marched_years"] == interval and row["held_years"] == 0 and row["substeps"] == 1,
                 "incomplete glacier march")
        _require(0 <= row["ice_error_fraction"] <= 1e-6, "glacier residual")
        _require(row["capped_m3"] == 0, f"ice depth guard removed {row['capped_m3']} m³")
        _require(row["unresolved_m3"] == 0, f"unresolved glacier drainage {row['unresolved_m3']} m³")
        _require(row["lake_overflow_m3"] >= 0 and abs(row["lake_residual_m3"]) <= 0.01 * AREA_M2,
                 "unaccounted lake water")
        _require(row["stranded_overflow_m3"] == 0 and abs(row["land_residual_m3"]) <= 0.01 * AREA_M2,
                 f"stranded overflow or downstream imbalance: {row['stranded_overflow_m3']}, {row['land_residual_m3']} m³")


def _check_pair(pair, interval, opening, total):
    _require(pair.keys() == {"400", "800"}, "expected both concentrations")
    for run in pair.values():
        rows = run["points"]
        _require(_number(run["mean_c"]) and isinstance(rows, list) and len(rows) == END_YEAR // interval + 1,
                 "incomplete run")
        for index, row in enumerate(rows):
            check_point(row, index * interval, interval, total)
        _require(all(rows[0][k] == opening[k] for k in STOCKS), "different opening")
        if interval == INTERVALS[0]:
            _require(rows[0]["map"] == opening["map"], "different opening globe")
    reference, warm = pair["400"], pair["800"]
    a, b = reference["points"][-1], warm["points"][-1]
    _require(warm["mean_c"] > reference["mean_c"] and b["ice_km3"] < a["ice_km3"]
             and b["level_m"] - a["level_m"] >= 0.10, f"failed comparison at {interval} years")


def validate(data):
    _provenance(data)
    pairs = data["pairs"]
    _require(pairs.keys() == {"100", "250"}, "missing interval check")
    for interval in INTERVALS:
        _check_pair(pairs[str(interval)], interval, pairs["100"]["400"]["points"][0], data["source"]["total_m3"])
    _require(data["fingerprints"]["content"] == lesson_dataset.content_fingerprint(data), "content checksum mismatch")


def load(path=DATA_PATH):
    try:
        with path.open("rb") as file:
            raw = file.read(MAX_BYTES + 1)
        _require(len(raw) <= MAX_BYTES, "oversized dataset")
        data = json.loads(raw)
        validate(data)
        return data
    except (AttributeError, KeyError, IndexError, OverflowError, RecursionError, TypeError) as exc:
        raise ValueError("malformed ice and sea dataset") from exc


@lru_cache(maxsize=1)
def shared():
    """Publish one matched pair. Keep the second cadence and budget diagnostics offline."""
    try:
        data = load(DATA_PATH)
    except (OSError, ValueError):
        logging.getLogger(__name__).exception("Cannot read ice and sea lesson")
        raise
    runs = {ppm: {"mean_c": run["mean_c"], "points": [
        {k: v for k, v in row.items() if k in (STOCKS - {"water_error_m"}) | {"map"}} for row in run["points"]
    ]} for ppm, run in data["pairs"]["100"].items()}
    return {"revision": data["engine_revision"], "prepared": data["prepared"],
            "node_density": data["source"]["node_density"], "map_change_m": CHANGE_M, "runs": runs}
