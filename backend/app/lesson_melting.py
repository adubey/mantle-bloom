"""The "Three ways to melt rock" lesson's prepared dataset (#1219): load and validate, with no simulation.

The lesson shows three places on a made-up planet: a spreading ridge, a trench where ocean floor sinks under
ocean floor, and an undersea hotspot volcano. `bin/debug/build_melting_lesson.py` extracts their cross-sections
from a stepped world and commits `data/melting_lesson.json`; this module reads it with the standard library only,
so the hosted public process can answer without waking the worker.

Every block the engine produced is marked `source: "model"`. The model has no mantle temperature or melting, so
the dataset carries none: the textbook curves live in the frontend (`lessons/melting/meltingCurve.ts`).

Depths are kilometres below the model's sea level, positive downward.
"""

from __future__ import annotations

import json
import logging
import math
from functools import lru_cache
from pathlib import Path

from . import lesson_dataset

_logger = logging.getLogger(__name__)

DATA_DIR = Path(__file__).resolve().parent / "data"
DATA_PATH = DATA_DIR / "melting_lesson.json"
SCHEMA_VERSION = 1
MAX_BYTES = 64 * 1024
# `WET_MAX_DEPTH_KM` in the page's `meltingCurve.ts`.
WET_CURVE_MAX_DEPTH_KM = 110.0
KINDS = ("ridge", "trench", "hotspot")
# The answer depends only on the committed file.
CACHE_HEADERS = {"Cache-Control": "public, max-age=3600"}
UNAVAILABLE_MESSAGE = "the melting lesson's prepared data is unavailable"
GUIDE_DEPTHS = ("hot_rock_depth_km", "rise_start_depth_km", "target_slab_depth_km", "marker_max_depth_km")
# Arrays every section carries, one value per `distance_km` sample.
PROFILES = ("distance_km", "surface_depth_km", "crust_base_depth_km", "plate_base_depth_km")

# The engine files the sections depend on, relative to the repository root. A change to one means the dataset has
# to be re-extracted from its pinned save (not that the world has to be rebuilt).
FINGERPRINT_MANIFEST = (
    "backend/app/contact_fronts.py",
    "backend/app/cratons.py",
    "backend/app/cross_section.py",
    "backend/app/elevation_lines.py",
    "backend/app/geometry.py",
    "backend/app/lesson_melting_sections.py",
    "backend/app/lithosphere.py",
    "backend/app/npz_save.py",
    "backend/app/orogeny.py",
    "backend/app/persistence.py",
    "backend/app/planet.py",
    "backend/app/plates.py",
    "backend/app/plumes.py",
    "backend/app/slabs.py",
    "backend/app/sparse_quad_patch.py",
    "backend/app/_native.py",
    "backend/app/spatial_index.py",
    "backend/app/surface_fields.py",
    "backend/app/terranes.py",
    "backend/app/torque.py",
    "backend/app/world.py",
    "bin/debug/build_melting_lesson.py",
)


# Imported or executed by the extractor, but unable to move a section's numbers, and why. Tests hold the manifest
# to this: one reads the extractor's and builder's imports, one profiles a real load and extraction.
EXECUTED_BUT_NOT_FINGERPRINTED = {
    "backend/app/lesson_melting.py": "this dataset's schema; a change to it shows in validation",
    "backend/app/hydroclimate/climate.py": "loading restores climate state that no section reads",
    "backend/app/hydroclimate/mobile_cover.py": "loading restores sediment-cover state that no section reads",
    "backend/app/lesson_dataset.py": "how fingerprints are computed; a change to it changes them",
    "backend/app/node_sampling.py": "loading invalidates cached sampling geometry; no section reads it",
    "backend/app/projections.py": "the map picture and button positions, which the dataset stores together",
    "backend/app/render_image.py": "the map picture and button positions, which the dataset stores together",
    "backend/app/sphere_projection.py": "the map picture and button positions, which the dataset stores together",
}


class MeltingDataUnavailable(RuntimeError):
    """The prepared dataset is missing, unreadable or does not match the schema the code expects."""


def engine_input_fingerprint(root: Path) -> str:
    return lesson_dataset.engine_input_fingerprint(root, FINGERPRINT_MANIFEST)


content_fingerprint = lesson_dataset.content_fingerprint


def picture_name(sha256: str) -> str:
    """The picture's file name carries its digest, so a cached dataset cannot show a later planet (#1219)."""
    return f"planet-{sha256[:12]}.jpg"


def _fail(message: str) -> MeltingDataUnavailable:
    return MeltingDataUnavailable(f"melting lesson dataset: {message}")


def _finite(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _is_sha256(value: object) -> bool:
    return isinstance(value, str) and len(value) == 64 and all(c in "0123456789abcdef" for c in value)


def _numbers(value: object, length: int | None = None) -> bool:
    return isinstance(value, list) and (length is None or len(value) == length) and all(_finite(v) for v in value)


def _keys(value: object):
    """Every dictionary key at any depth."""
    if isinstance(value, dict):
        for key, child in value.items():
            yield key
            yield from _keys(child)
    elif isinstance(value, list):
        for child in value:
            yield from _keys(child)


def _positive(value: object) -> bool:
    return _finite(value) and value > 0


def _check_no_melting(where: str, block: dict) -> None:
    if any(word in str(key).lower() for key in _keys(block) for word in ("temperature", "melt")):
        raise _fail(f"{where} carries a temperature or melting field, which the model does not compute")


def _check_site(site: dict) -> None:
    name = site.get("id")
    if not isinstance(name, str) or site.get("kind") not in KINDS or site.get("source") != "model":
        raise _fail(f"site {name!r} needs an id, a known kind and source 'model'")
    _check_no_melting(f"site {name}", site)
    profile = site.get("profile")
    if not isinstance(profile, dict) or not _numbers(profile.get("distance_km")) or len(profile["distance_km"]) < 2:
        raise _fail(f"site {name} has no section")
    distance = profile["distance_km"]
    if any(b <= a for a, b in zip(distance, distance[1:])):
        raise _fail(f"site {name} has a section that doubles back")
    count = len(distance)
    if not all(_numbers(profile.get(key), count) for key in PROFILES):
        raise _fail(f"site {name} has section arrays of different lengths")
    if not all(_finite(site.get(key)) for key in ("lat_deg", "lon_deg", "bearing_deg")):
        raise _fail(f"site {name} has no position")
    button = site.get("button")
    if not isinstance(button, dict) or not all(_finite(button.get(k)) and 0 <= button[k] <= 100 for k in ("x_pct", "y_pct")):
        raise _fail(f"site {name} has no button position")
    _check_kind(name, site)


def _check_kind(name: str, site: dict) -> None:
    rate = {"ridge": "opening_cm_per_yr", "trench": "closing_cm_per_yr", "hotspot": "lava_km3_per_yr"}[site["kind"]]
    if not _finite(site.get(rate)) or site[rate] <= 0:
        raise _fail(f"site {name} has no {rate}")
    if site["kind"] != "trench":
        return
    slab = site.get("slab")
    if not isinstance(slab, dict) or not _numbers(slab.get("distance_km")) or not _positive(slab.get("thickness_km")):
        raise _fail(f"site {name} has no sinking plate")
    if len(slab["distance_km"]) < 2 or not _numbers(slab.get("top_depth_km"), len(slab["distance_km"])):
        raise _fail(f"site {name} has an incomplete sinking plate")
    distance = slab["distance_km"]
    # The page reads the path both ways: depth at a distance, and distance at a depth.
    if any(b <= a for values in (distance, slab["top_depth_km"]) for a, b in zip(values, values[1:])):
        raise _fail(f"site {name} has a sinking plate that doubles back")
    target, marker = site.get("target_x_km"), site.get("marker_max_km")
    # The stored path is rounded, so its end may differ from the marker's in the last place.
    if not (_positive(target) and _positive(marker) and target <= marker <= distance[-1] + 1e-3):
        raise _fail(f"site {name} has no usable marker range")


def _check_provenance(dataset: dict) -> None:
    source = dataset["source"]
    if not isinstance(dataset.get("engine_revision"), str) or not dataset["engine_revision"]:
        raise _fail("missing engine_revision")
    if not isinstance(dataset["prepared"].get("date"), str) or not _is_sha256(dataset["fingerprints"].get("engine_input")):
        raise _fail("missing preparation date or engine fingerprint")
    if type(source.get("seed")) is not int or type(source.get("steps_myr")) is not int:
        raise _fail("source block does not say the seed and step count")


def validate(dataset: object) -> None:
    """Raise `MeltingDataUnavailable` unless `dataset` has the shape the lesson page reads."""
    version = dataset.get("schema_version") if isinstance(dataset, dict) else None
    if type(version) is not int or version != SCHEMA_VERSION:
        raise _fail(f"not schema version {SCHEMA_VERSION}")
    for block in ("source", "guide", "picture", "fingerprints", "prepared"):
        if not isinstance(dataset.get(block), dict):
            raise _fail(f"missing {block} block")
    if dataset["source"].get("source") != "model" or not _is_sha256(dataset["source"].get("sha256")):
        raise _fail("source block is not a model save with a checksum")
    _check_no_melting("source block", dataset["source"])
    _check_provenance(dataset)
    guide = dataset["guide"]
    if guide.get("source") != "lesson" or not all(_positive(guide.get(key)) for key in GUIDE_DEPTHS):
        raise _fail("guide block must be marked as the lesson's own numbers and give all its depths")
    # The page draws the curve with water at the hot rock's depth, and that curve stops at 110 km.
    if guide["hot_rock_depth_km"] > WET_CURVE_MAX_DEPTH_KM:
        raise _fail(f"the hot rock is below the {WET_CURVE_MAX_DEPTH_KM:.0f} km the curve with water is drawn to")
    picture = dataset["picture"]
    if not _is_sha256(picture.get("sha256")) or picture.get("file") != picture_name(picture["sha256"]):
        raise _fail("picture file name does not carry its checksum")
    if not _positive(picture.get("width")) or not _positive(picture.get("height")):
        raise _fail("picture has no size")
    sites = dataset.get("sites")
    if not isinstance(sites, list) or not all(isinstance(site, dict) for site in sites):
        raise _fail("sites is not a list")
    for site in sites:
        _check_site(site)
    for kind in KINDS:
        if sum(1 for site in sites if site["kind"] == kind and site.get("guided") is True) != 1:
            raise _fail(f"there must be exactly one guided {kind}")


def load(path: Path = DATA_PATH) -> dict:
    """Read, validate and checksum the committed dataset."""
    try:
        raw = path.read_bytes()
        if len(raw) > MAX_BYTES:
            raise _fail(f"larger than {MAX_BYTES} bytes")
        dataset = json.loads(raw)
    except (OSError, ValueError) as exc:
        raise _fail(f"cannot read {path.name}: {exc}") from exc
    validate(dataset)
    if dataset["fingerprints"].get("content") != content_fingerprint(dataset):
        raise _fail("content checksum does not match; the file was edited by hand")
    return dataset


@lru_cache(maxsize=1)
def shared() -> dict:
    """The committed dataset, read once per process (a failed load is not remembered). Callers must not modify it."""
    try:
        return load()
    except MeltingDataUnavailable as exc:
        _logger.error("%s", exc)  # the routes answer 503 without the reason
        raise
