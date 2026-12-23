"""The water lesson's prepared engine scenarios (#1220): load, validate and select, with no simulation.

"Where the water is" shows each reservoir's stored volume and the water leaving it for five sunlight
settings. The engine made those numbers offline (`bin/debug/build_water_lesson.py`) and committed them as
`data/water_lesson.json`; this module reads that file with the standard library only, so the hosted public
process can answer a request without waking the worker (see `test_hosted_entry_point_does_not_import_simulation`).

The dataset is stamped with a fingerprint of the engine files its numbers depend on (`FINGERPRINT_MANIFEST`).
`engine_input_fingerprint` recomputes it from a checkout, and a unit test compares the two, so a change to the
engine that could move the numbers fails CI until the dataset is rebuilt or the manifest is corrected.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import threading
from pathlib import Path

from . import lesson_params, lesson_water_map_format

_logger = logging.getLogger(__name__)

# What an anonymous client is told when the dataset is unusable; the reason (which can name a path) is logged.
UNAVAILABLE_MESSAGE = "the water lesson is temporarily unavailable"
DATA_DIR = Path(__file__).resolve().parent / "data"
DATA_PATH = DATA_DIR / "water_lesson.json"
SCHEMA_VERSION = 2
# One dataset file per planet. Earth's keeps the original name, so a caller that never names a planet is unchanged.
PLANET_FILES = {"earth": "water_lesson.json", "made_up": "water_lesson_made_up.json"}


def planet_path(planet: str) -> Path:
    """The dataset file for a prepared planet; ValueError for any other name (it never reaches a file path)."""
    lesson_params.check_water_planet(planet)
    return DATA_DIR / PLANET_FILES[planet]


# The reservoirs a response lists, in the order the table shows them, and the stores the engine does not
# track (the lesson names them so the table is not read as the whole water cycle).
RESERVOIR_IDS = ("atmosphere", "ocean", "rivers", "lakes", "ice")
NOT_MODELLED = ("groundwater", "soil_water", "biological_water", "sea_ice", "seasonal_snow")

# A row is a calculated residence time only when it is `qualified`; every other status says why not.
STATUSES = frozenset({
    "qualified", "still_filling", "still_draining", "interval_sensitive", "empty", "no_outflow", "unavailable",
})
# The convergence bounds a stored scenario must satisfy, copied from `hydroclimate/reservoir_run.py` (MIN_PASSES,
# RAIN_L1_TOLERANCE) because this module cannot import the simulation; `test_lesson_water.py` asserts they agree.
MIN_PASSES = 3
RAIN_L1_TOLERANCE = 5e-3
# Relative agreement between a stored residence time and stock over outflow, so a hand edit of one number fails.
QUOTIENT_TOLERANCE = 1e-6

# The engine files the numbers depend on, relative to the repository root. Globs are expanded and sorted.
# Add a file here when a change to it can move a prepared number; leave out what cannot (unrelated commits
# must keep the dataset valid, so a bare Git revision is not the test).
FINGERPRINT_MANIFEST = (
    "backend/app/hydroclimate/_*_rust.py",
    "backend/app/hydroclimate/atmosphere_cfd.py",
    "backend/app/hydroclimate/biomes.py",
    "backend/app/hydroclimate/breaching.py",
    "backend/app/hydroclimate/climate*.py",
    "backend/app/hydroclimate/coupled_climate.py",
    "backend/app/hydroclimate/erosion.py",
    "backend/app/hydroclimate/eustasy.py",
    "backend/app/hydroclimate/fluid_dynamics*.py",
    "backend/app/hydroclimate/groundwater.py",
    "backend/app/hydroclimate/glacier_erosion.py",
    "backend/app/hydroclimate/hydrology*.py",
    "backend/app/hydroclimate/ice_sheet.py",
    "backend/app/hydroclimate/insolation.py",
    "backend/app/hydroclimate/lakes.py",
    "backend/app/hydroclimate/lfpm*.py",
    "backend/app/hydroclimate/mobile_cover.py",
    "backend/app/hydroclimate/reservoir_run.py",
    "backend/app/hydroclimate/reservoirs.py",
    "backend/app/hydroclimate/river_substeps.py",
    "backend/app/hydroclimate/sea_ice.py",
    "backend/app/hydroclimate/settle.py",
    "backend/app/hydroclimate/stranded_basins.py",
    "backend/app/lesson_water_map.py",
    "backend/app/lesson_water_map_format.py",
    "backend/app/cratons.py",
    "backend/app/elevation_lines.py",
    "backend/app/geometry.py",
    "backend/app/healpix_*.py",
    "backend/app/lithosphere.py",
    "backend/app/mantle.py",
    "backend/app/npz_save.py",
    "backend/app/orogeny.py",
    "backend/app/persistence.py",
    "backend/app/planet.py",
    "backend/app/plates.py",
    "backend/app/slabs.py",
    "backend/app/sparse_quad_patch.py",
    "backend/app/spatial_index.py",
    "backend/app/surface_fields.py",
    "backend/app/terranes.py",
    "backend/app/world.py",
    "backend/rust/Cargo.lock",
    "backend/rust/Cargo.toml",
    "backend/rust/src/**/*.rs",
    "bin/debug/build_water_lesson.py",
    "bin/debug/settle_water_world.py",
)
# Engine files a scenario run executes or the hydroclimate modules import, which cannot move a prepared number,
# and why. Two tests hold the manifest to this: one profiles a real run (called code) and one reads the imports of
# the fingerprinted hydroclimate files (module constants and defaults, which a profile cannot see). A file that is
# neither fingerprinted nor here fails them. Limits: constants a profile does not call, in modules only the other
# fingerprinted files (plates, persistence, world, ...) import, and library or toolchain versions, are not watched.
# `--verify` is a manual check (run it after a numpy, scipy or Rust toolchain upgrade); it compares to 1e-9.
EXECUTED_BUT_NOT_FINGERPRINTED = {
    "backend/app/trace.py": "wall-clock timing spans only",
    "backend/app/climate_status.py": "the wording of an availability message on the wire",
    "backend/app/continental_ledger.py": "tectonic-mass bookkeeping inside apply_erosion, which a scenario never runs",
    "backend/app/faults.py": "earthquake-triggered landslides inside apply_erosion, which a scenario never runs",
}


class WaterDataUnavailable(Exception):
    """The prepared dataset is missing, unreadable or does not match the schema the code expects."""


def manifest_files(root: Path) -> list[Path]:
    """The files under `root` that `FINGERPRINT_MANIFEST` names, sorted. Raises FileNotFoundError when an
    entry matches no file, so a renamed engine file cannot silently drop out of the fingerprint."""
    paths: set[Path] = set()
    for pattern in FINGERPRINT_MANIFEST:
        matched = [p for p in root.glob(pattern) if p.is_file() and "__pycache__" not in p.parts]
        if not matched:
            raise FileNotFoundError(f"fingerprint manifest entry matches no file: {pattern}")
        paths.update(matched)
    return sorted(paths)


def engine_input_fingerprint(root: Path) -> str:
    """SHA-256 over the manifest's files under `root`: each relative path and the hash of its text with
    line endings normalised, so a Windows checkout agrees with a Linux one."""
    digest = hashlib.sha256()
    for path in manifest_files(root):
        text = path.read_bytes().replace(b"\r\n", b"\n")
        digest.update(path.relative_to(root).as_posix().encode() + b"\0" + hashlib.sha256(text).digest())
    return digest.hexdigest()


def content_fingerprint(dataset: dict) -> str:
    """SHA-256 of the dataset's numbers and provenance: everything but the `fingerprints` block and
    the volatile preparation fields, as sorted compact JSON."""
    content = {k: v for k, v in dataset.items() if k not in ("fingerprints", "prepared")}
    return hashlib.sha256(json.dumps(content, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _fail(message: str) -> WaterDataUnavailable:
    return WaterDataUnavailable(f"water lesson dataset: {message}")


def _is_sha256(value: object) -> bool:
    return isinstance(value, str) and len(value) == 64 and all(c in "0123456789abcdef" for c in value)


def _saved_multiplier(dataset: dict) -> float:
    """The saved world's sunlight multiplier, which every stop's multiplier is a percentage change of: the
    baseline stop's own multiplier (the baseline is no change)."""
    baseline = dataset["scenarios"][str(lesson_params.WATER_SUNLIGHT_BASELINE)]
    multiplier = baseline.get("solar_multiplier") if isinstance(baseline, dict) else None
    return float(multiplier) if _finite(multiplier) else math.nan


def _finite(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _check_row(stop: str, key: str, row: object) -> None:
    where = f"sunlight {stop} reservoir {key}"
    if not isinstance(row, dict):
        raise _fail(f"{where} is not an object")
    if row.get("key") != key:
        raise _fail(f"{where} is stored under the wrong reservoir (it says {row.get('key')!r})")
    status = row.get("status")
    if status not in STATUSES:
        raise _fail(f"{where} has unknown status {status!r}")
    if not isinstance(row.get("reason"), str) or not row["reason"]:
        raise _fail(f"{where} has no reason code")
    stock, outflow, residence = row.get("stock_m3"), row.get("annual_outflow_m3"), row.get("residence_years")
    for name, value in (("stock_m3", stock), ("annual_outflow_m3", outflow)):
        if value is not None and (not _finite(value) or value < 0):
            raise _fail(f"{where} {name} is not a finite non-negative number")
    components = row.get("components_m3_per_year")
    if not isinstance(components, dict) or not all(_finite(v) and v >= 0 for v in components.values()):
        raise _fail(f"{where} components are not finite non-negative numbers")
    # Components always add up to the outflow, and a row with no outflow has no components: a hand edit that drops
    # one of the two (so the sum cannot be checked) is refused too.
    if outflow is None:
        if components:
            raise _fail(f"{where} has components but no outflow")
    elif not math.isclose(sum(components.values()), outflow, rel_tol=QUOTIENT_TOLERANCE, abs_tol=1.0):
        raise _fail(f"{where} outflow is not the sum of its components")
    notes = row.get("notes")
    if not isinstance(notes, dict) or not all(
        isinstance(v, (str, bool)) or _finite(v) for v in notes.values()
    ):
        raise _fail(f"{where} notes are not an object of strings, booleans and finite numbers")
    for name in ("longer_residence_years", "storage_change_fraction", "interval_years"):
        value = row.get(name)
        if value is not None and (not _finite(value) or value < 0):
            raise _fail(f"{where} {name} is not a finite non-negative number")
    if status == "qualified":
        if not (_finite(stock) and _finite(outflow) and outflow > 0 and _finite(residence) and residence > 0):
            raise _fail(f"{where} is qualified without a positive stock, outflow and residence time")
        if not math.isclose(residence, stock / outflow, rel_tol=QUOTIENT_TOLERANCE):
            raise _fail(f"{where} residence time does not equal stock over outflow")
    elif residence is not None:
        raise _fail(f"{where} is {status} but carries a residence time")


def _check_scenario(dataset: dict, stop: str, scenario: dict) -> None:
    if scenario.get("converged") is not True:
        raise _fail(f"sunlight {stop} did not converge")
    passes, rain_change = scenario.get("passes"), scenario.get("final_rain_l1_change")
    if (
        not isinstance(passes, int) or isinstance(passes, bool) or passes < MIN_PASSES
        or not isinstance(scenario.get("provenance"), dict)
        or not _finite(rain_change) or not 0 <= rain_change <= RAIN_L1_TOLERANCE
    ):
        raise _fail(f"sunlight {stop} has no convergence evidence (at least {MIN_PASSES} passes and a rain change within {RAIN_L1_TOLERANCE})")
    multiplier = scenario.get("solar_multiplier")
    if scenario.get("change_pct") != int(stop) or not _finite(multiplier) or not math.isclose(
        multiplier, (1.0 + int(stop) / 100.0) * _saved_multiplier(dataset), rel_tol=1e-9,
    ):
        raise _fail(f"sunlight {stop} does not record its own change and multiplier")
    rows = scenario.get("rows")
    if not isinstance(rows, dict) or sorted(rows) != sorted(RESERVOIR_IDS):
        raise _fail(f"sunlight {stop} does not list exactly the five reservoirs")
    for key in RESERVOIR_IDS:
        _check_row(stop, key, rows[key])
        measured = rows[key].get("interval_years")
        if measured is not None and measured != dataset["interval"]["hydrology_years"]:
            raise _fail(f"sunlight {stop} reservoir {key} was measured over a different interval than the dataset states")


def _check_control_and_interval(dataset: dict) -> None:
    control = dataset.get("control")
    if not isinstance(control, dict) or control.get("allowed") != list(lesson_params.WATER_SUNLIGHT_STOPS):
        raise _fail("control stops differ from lesson_params.WATER_SUNLIGHT_STOPS")
    if control.get("guided_target") != lesson_params.WATER_SUNLIGHT_GUIDED:
        raise _fail("guided target differs from lesson_params.WATER_SUNLIGHT_GUIDED")
    if control.get("id") != "sunlight" or control.get("default") != lesson_params.WATER_SUNLIGHT_BASELINE:
        raise _fail("control id or default differs from the lesson's")
    for block in ("source", "interval", "settings", "prepared", "map"):
        if not isinstance(dataset.get(block), dict):
            raise _fail(f"missing {block} block")
    interval, settings = dataset["interval"], dataset["settings"]
    years, longer, damping = settings.get("years"), settings.get("sensitivity_years"), settings.get("damping")
    if not (_finite(years) and _finite(longer) and _finite(damping) and 0 < years < longer and 0 <= damping < 1):
        raise _fail("settings are not a positive interval, a longer one and a damping in [0, 1)")
    if not isinstance(settings.get("max_passes"), int) or settings["max_passes"] < MIN_PASSES:
        raise _fail(f"settings allow fewer than {MIN_PASSES} passes")
    for served, recorded in (("hydrology_years", "years"), ("spinup_years", "spinup_years"), ("longer_years", "sensitivity_years")):
        if not _finite(interval.get(served)) or interval[served] != settings.get(recorded):
            raise _fail(f"interval {served} differs from the settings the scenarios ran with")


def _check_provenance(dataset: dict) -> None:
    for name in ("id", "engine_revision", "planet"):
        if not isinstance(dataset.get(name), str) or not dataset[name]:
            raise _fail(f"missing {name}")
    if not _is_sha256(dataset["source"].get("sha256")) or not isinstance(dataset["prepared"].get("date"), str):
        raise _fail("source checksum or preparation date missing")
    fingerprints = dataset.get("fingerprints")
    if not isinstance(fingerprints, dict) or not all(_is_sha256(fingerprints.get(n)) for n in ("engine_input", "content")):
        raise _fail("missing fingerprints")
    if fingerprints["content"] != content_fingerprint(dataset):
        raise _fail("content does not match its fingerprint")


def validate(dataset: object) -> dict:
    """Return `dataset` if it is well formed and complete, else raise WaterDataUnavailable."""
    if not isinstance(dataset, dict):
        raise _fail("is not an object")
    if dataset.get("schema_version") != SCHEMA_VERSION:
        raise _fail(f"schema version {dataset.get('schema_version')!r} is not {SCHEMA_VERSION}")
    _check_control_and_interval(dataset)
    stops = [str(s) for s in lesson_params.WATER_SUNLIGHT_STOPS]
    scenarios = dataset.get("scenarios")
    if not isinstance(scenarios, dict) or sorted(scenarios) != sorted(stops):
        raise _fail("scenarios are not exactly the allowed stops")
    if not all(isinstance(scenarios[stop], dict) for stop in stops):
        raise _fail("a scenario is not an object")
    for stop in stops:
        _check_scenario(dataset, stop, scenarios[stop])
    _check_provenance(dataset)
    try:
        lesson_water_map_format.check_map(dataset["map"], stops)
    except lesson_water_map_format.MapInvalid as error:
        raise _fail(str(error)) from error
    return dataset


def load(path: Path = DATA_PATH, planet: str | None = None) -> dict:
    """Read and validate the dataset at `path`, and for `planet` (if given) check it is that planet's. Raises
    WaterDataUnavailable if it cannot."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise WaterDataUnavailable(f"water lesson dataset cannot be read: {error}") from error
    dataset = validate(raw)
    if planet is not None and dataset["planet"] != planet:
        raise _fail(f"is for planet {dataset['planet']!r}, not {planet!r}")
    return dataset


class WaterLesson:
    """The validated dataset and the response for a requested sunlight, loaded on first use.

    Thread-safe and bounded: at most five distinct number responses and one map response exist, so each is built
    once and kept. One instance serves one planet."""

    def __init__(self, path: Path = DATA_PATH, planet: str = lesson_params.WATER_PLANET_DEFAULT) -> None:
        self._path = path
        self._planet = planet
        self._lock = threading.Lock()
        self._dataset: dict | None = None
        self._responses: dict[int, dict] = {}
        self._map_response: dict | None = None

    def _loaded(self) -> dict:
        """The validated dataset, read on first use. An unusable one is not remembered (the lock is held)."""
        if self._dataset is None:
            try:
                self._dataset = load(self._path, self._planet)
            except WaterDataUnavailable as error:
                _logger.error("%s", error)
                raise
        return self._dataset

    def map_response(self) -> dict:
        """The planet's prepared map (`lesson_water_map_format`) with the provenance the numbers carry, built once.
        The dict is shared by every request: a route must serialise it, not annotate it."""
        with self._lock:
            if self._map_response is None:
                dataset = self._loaded()
                self._map_response = {"dataset": self._provenance(dataset), "planet": dataset["planet"], "map": dataset["map"]}
            return self._map_response

    @staticmethod
    def _provenance(dataset: dict) -> dict:
        return {
            "id": dataset["id"], "schema_version": dataset["schema_version"],
            "engine_revision": dataset["engine_revision"], "prepared": dataset["prepared"],
            "fingerprint": dataset["fingerprints"]["content"],
        }

    def response(self, sunlight: float | None) -> dict:
        """The answer for the prepared stop nearest `sunlight` (today's sunlight when None). Raises ValueError
        for NaN or infinity and WaterDataUnavailable when the dataset is unusable. An unusable dataset is not
        remembered, so a repaired file is served on the next request without a restart."""
        stop = lesson_params.WATER_SUNLIGHT_BASELINE if sunlight is None else lesson_params.snap_water_sunlight(sunlight)
        with self._lock:
            dataset = self._loaded()
            if stop not in self._responses:
                self._responses[stop] = self._build(dataset, stop)
            return self._responses[stop]

    @staticmethod
    def _build(dataset: dict, stop: int) -> dict:
        # The dicts below are shared by every request for this stop: a route must serialise them, not annotate them.
        scenario = dataset["scenarios"][str(stop)]
        return {
            "dataset": WaterLesson._provenance(dataset),
            "planet": dataset["planet"],
            "control": dataset["control"],
            "interval": dataset["interval"],
            "sunlight": stop,
            "reservoirs": [scenario["rows"][key] for key in RESERVOIR_IDS],
            "not_modelled": list(NOT_MODELLED),
        }


# Both entry points (the worker's `lesson_routes` and the hosted front process) answer with these headers: the same
# dataset every time, so a shared cache may keep it for an hour like the other public lessons.
CACHE_HEADERS = {"Cache-Control": "public, max-age=3600"}

_shared: dict[str, WaterLesson] = {}
_shared_lock = threading.Lock()


def shared(planet: str = lesson_params.WATER_PLANET_DEFAULT) -> WaterLesson:
    """The process-wide lesson for a planet, so the hosted process and the worker route each load its dataset once
    per process. ValueError for a planet that is not prepared."""
    path = planet_path(planet)
    with _shared_lock:
        if planet not in _shared:
            _shared[planet] = WaterLesson(path, planet)
        return _shared[planet]
