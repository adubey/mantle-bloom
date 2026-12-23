"""The water lesson's prepared dataset (#1220): snapping, validation, fingerprints and selection.

These tests need neither the ETOPO save nor a simulation. The committed `water_lesson.json` was made offline
by `bin/debug/build_water_lesson.py`; here it is only read, checked for internal consistency and compared with
the fingerprint of the engine files it was built from."""

import copy
import gzip
import json
import math
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from app import lesson_params, lesson_water, lesson_water_map, lesson_water_map_format

ROOT = Path(__file__).resolve().parents[2]
STOPS = lesson_params.WATER_SUNLIGHT_STOPS


@pytest.fixture(scope="module")
def committed() -> dict:
    return lesson_water.load()


def _row(dataset: dict, stop: int, key: str) -> dict:
    return dataset["scenarios"][str(stop)]["rows"][key]


# --- snapping ---------------------------------------------------------------------------------------------


def test_sunlight_snaps_to_the_nearest_prepared_stop_and_clamps():
    snapped = [lesson_params.snap_water_sunlight(x) for x in (-9, -4, -3.1, -2.4, -0.4, 0.4, 1.2, 2.9, 3.4, 12)]
    assert snapped == [-4, -4, -4, -2, 0, 0, 2, 2, 4, 4]
    assert all(isinstance(lesson_params.snap_water_sunlight(x), int) for x in (-4.0, 0.0, 3.0))


def test_a_sunlight_tie_goes_to_the_stop_nearer_todays_sun():
    assert [lesson_params.snap_water_sunlight(x) for x in (-3, -1, 1, 3)] == [-2, 0, 0, 2]


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
def test_sunlight_rejects_non_finite_numbers(bad):
    with pytest.raises(ValueError):
        lesson_params.snap_water_sunlight(bad)


# --- the committed dataset ---------------------------------------------------------------------------------


def test_the_committed_dataset_is_complete_and_every_stop_converged(committed):
    assert sorted(committed["scenarios"]) == sorted(str(s) for s in STOPS)
    assert committed["control"]["guided_target"] == 4 and committed["control"]["default"] == 0
    for stop in STOPS:
        scenario = committed["scenarios"][str(stop)]
        assert scenario["converged"] is True
        assert sorted(scenario["rows"]) == sorted(lesson_water.RESERVOIR_IDS)


def test_the_dataset_matches_the_engine_files_it_was_built_from(committed):
    """The staleness gate. A change to a manifest file that can move a number fails here until the dataset is rebuilt
    (`bin/debug/build_water_lesson.py --build`, see docs/lessons.md) or `FINGERPRINT_MANIFEST` is corrected."""
    assert lesson_water.engine_input_fingerprint(ROOT) == committed["fingerprints"]["engine_input"], (
        "an engine file the water lesson depends on changed: rebuild backend/app/data/water_lesson.json "
        "or, if the file cannot move a prepared number, take it out of lesson_water.FINGERPRINT_MANIFEST"
    )


def test_the_dataset_content_matches_its_own_fingerprint(committed):
    assert lesson_water.content_fingerprint(committed) == committed["fingerprints"]["content"]


def test_a_flow_is_the_sum_of_its_components(committed):
    for stop in STOPS:
        for key in lesson_water.RESERVOIR_IDS:
            row = _row(committed, stop, key)
            assert row["annual_outflow_m3"] == pytest.approx(sum(row["components_m3_per_year"].values()), rel=1e-9), (stop, key)


def test_four_reservoirs_give_a_time_at_every_stop_and_the_ice_only_at_todays_sunlight(committed):
    """The dataset is built from a settled planet (milestone 8), so the lakes and, at today's sunlight, the ice are
    in balance. The other stops run two years from that planet: its ice is still adjusting to the changed climate, so
    those rows say why they give no time instead of showing one."""
    for stop in STOPS:
        for key in ("atmosphere", "ocean", "rivers", "lakes"):
            assert _row(committed, stop, key)["status"] == "qualified", (stop, key)
            assert _row(committed, stop, key)["residence_years"] > 0.0, (stop, key)
    assert _row(committed, 0, "ice")["status"] == "qualified"
    assert _row(committed, 0, "ice")["residence_years"] > 0.0
    for stop in (stop for stop in STOPS if stop != 0):
        ice = _row(committed, stop, "ice")
        assert ice["status"] in ("still_filling", "still_draining"), stop
        assert ice["residence_years"] is None and ice["reason"], stop


def test_the_guided_experiment_shows_in_the_oceans_displayed_time(committed):
    """The fixed rule from plan amendment v2.1: at least a 5% change in the displayed residence time."""
    base = round(_row(committed, 0, "ocean")["residence_years"])
    sunnier = round(_row(committed, 4, "ocean")["residence_years"])
    assert (sunnier - base) / base <= -0.05


def test_a_sunnier_world_cycles_its_water_faster_and_holds_the_ocean_fixed(committed):
    seen = [_row(committed, s, "ocean")["residence_years"] for s in STOPS]
    assert seen == sorted(seen, reverse=True)
    assert len({_row(committed, s, "ocean")["stock_m3"] for s in STOPS}) == 1
    outflows = [_row(committed, s, "atmosphere")["annual_outflow_m3"] for s in STOPS]
    assert outflows == sorted(outflows)


def test_the_stocks_are_the_sizes_the_real_water_cycle_has_to_within_an_order_of_magnitude(committed):
    """Textbook figures (km3): atmosphere 13,000, ocean 1.34 billion, rivers about 2,000. The model's rivers are
    smaller because it holds only the water in channels at one time; the guard is against a units slip."""
    km3 = 1.0e9
    base = lambda key: _row(committed, 0, key)["stock_m3"] / km3  # noqa: E731
    assert 3_000 < base("atmosphere") < 30_000
    assert 1.2e9 < base("ocean") < 1.5e9
    assert 100 < base("rivers") < 5_000
    assert 1.0e7 < base("ice") < 4.0e7


def test_the_response_for_one_setting_is_small(committed):
    size = len(json.dumps(lesson_water.WaterLesson().response(4)).encode())
    assert size < 32 * 1024
    assert len(json.dumps(committed).encode()) < 1024 * 1024


# --- validation catches a bad file --------------------------------------------------------------------------


def _broken(committed: dict, edit) -> dict:
    copy_ = copy.deepcopy(committed)
    edit(copy_)
    return copy_


@pytest.mark.parametrize("name, edit", [
    ("schema version", lambda d: d.__setitem__("schema_version", 99)),
    ("a missing stop", lambda d: d["scenarios"].pop("2")),
    ("an extra stop", lambda d: d["scenarios"].__setitem__("6", d["scenarios"]["0"])),
    ("changed allowed stops", lambda d: d["control"].__setitem__("allowed", [-4, -2, 0, 2, 3])),
    ("a changed guided target", lambda d: d["control"].__setitem__("guided_target", 2)),
    ("an unconverged scenario", lambda d: d["scenarios"]["4"].__setitem__("converged", False)),
    ("a missing reservoir", lambda d: d["scenarios"]["0"]["rows"].pop("lakes")),
    ("an unknown status", lambda d: d["scenarios"]["0"]["rows"]["lakes"].__setitem__("status", "guessing")),
    ("no reason", lambda d: d["scenarios"]["0"]["rows"]["lakes"].__setitem__("reason", "")),
    ("a quotient that is not stock over outflow", lambda d: d["scenarios"]["0"]["rows"]["ocean"].__setitem__("residence_years", 3000.0)),
    ("a qualified row with no outflow", lambda d: d["scenarios"]["0"]["rows"]["rivers"].__setitem__("annual_outflow_m3", 0.0)),
    ("a not-a-number stock", lambda d: d["scenarios"]["0"]["rows"]["rivers"].__setitem__("stock_m3", float("nan"))),
    ("a negative flow component", lambda d: d["scenarios"]["0"]["rows"]["rivers"]["components_m3_per_year"].__setitem__("evaporation", -1.0)),
    ("a quotient on a row that is still filling", lambda d: d["scenarios"]["0"]["rows"]["lakes"].__setitem__("residence_years", 5.0)),
    ("no fingerprints", lambda d: d.pop("fingerprints")),
    ("no dataset id", lambda d: d.pop("id")),
    ("no engine revision", lambda d: d.pop("engine_revision")),
    ("no preparation date", lambda d: d.pop("prepared")),
    ("a row stored under the wrong reservoir", lambda d: d["scenarios"]["0"]["rows"]["ocean"].__setitem__("key", "rivers")),
    ("a qualified row with no components", lambda d: d["scenarios"]["0"]["rows"]["rivers"].__setitem__("components_m3_per_year", {})),
    ("an outflow that is not its components' sum", lambda d: (
        d["scenarios"]["0"]["rows"]["ocean"].__setitem__("annual_outflow_m3", d["scenarios"]["0"]["rows"]["ocean"]["annual_outflow_m3"] * 2),
        d["scenarios"]["0"]["rows"]["ocean"].__setitem__("residence_years", d["scenarios"]["0"]["rows"]["ocean"]["residence_years"] / 2))),
    ("a stop that records another change", lambda d: d["scenarios"]["2"].__setitem__("change_pct", 99)),
    ("a stop that records another multiplier", lambda d: d["scenarios"]["2"].__setitem__("solar_multiplier", 5.0)),
    ("a source checksum that is not a SHA-256", lambda d: d["source"].__setitem__("sha256", "not-a-sha")),
    ("a content fingerprint that does not match", lambda d: d["fingerprints"].__setitem__("content", "a" * 64)),
    ("notes that are not an object", lambda d: d["scenarios"]["0"]["rows"]["ocean"].__setitem__("notes", "text")),
    ("a missing notes object", lambda d: d["scenarios"]["0"]["rows"]["ocean"].pop("notes")),
    ("a NaN inside notes", lambda d: d["scenarios"]["0"]["rows"]["ocean"]["notes"].__setitem__("balance", float("nan"))),
    ("a nested value inside notes", lambda d: d["scenarios"]["0"]["rows"]["ocean"]["notes"].__setitem__("x", [1])),
    ("fewer passes than convergence needs", lambda d: d["scenarios"]["0"].__setitem__("passes", 1)),
    ("a rain change above the bound", lambda d: d["scenarios"]["0"].__setitem__("final_rain_l1_change", 0.9)),
    ("no rain change", lambda d: d["scenarios"]["0"].__setitem__("final_rain_l1_change", None)),
    ("a non-positive interval", lambda d: (d["settings"].__setitem__("years", 0.0), d["interval"].__setitem__("hydrology_years", 0.0))),
    ("a damping outside [0, 1)", lambda d: d["settings"].__setitem__("damping", 99.0)),
    ("too few allowed passes", lambda d: d["settings"].__setitem__("max_passes", 2)),
    ("a row measured over another interval", lambda d: d["scenarios"]["0"]["rows"]["rivers"].__setitem__("interval_years", 5.0)),
    ("a negative pass count", lambda d: d["scenarios"]["0"].__setitem__("passes", -5)),
    ("a NaN rain change", lambda d: d["scenarios"]["0"].__setitem__("final_rain_l1_change", float("nan"))),
    ("provenance that is not an object", lambda d: d["scenarios"]["0"].__setitem__("provenance", 12345)),
    ("a scenario that is not an object", lambda d: d["scenarios"].__setitem__("0", None)),
    ("a baseline scenario that is a list", lambda d: d["scenarios"].__setitem__("0", [])),
    ("a wrong control id", lambda d: d["control"].__setitem__("id", "rain")),
    ("a wrong default stop", lambda d: d["control"].__setitem__("default", 2)),
    ("a served interval that differs from the settings", lambda d: d["interval"].__setitem__("hydrology_years", 99.0)),
    ("a negative longer-interval time", lambda d: d["scenarios"]["0"]["rows"]["rivers"].__setitem__("longer_residence_years", -5.0)),
    ("a NaN storage change", lambda d: d["scenarios"]["0"]["rows"]["rivers"].__setitem__("storage_change_fraction", float("nan"))),
    ("a content edit no rule can see, without its fingerprint", lambda d: d["source"].__setitem__("save_name", "other.bloom")),
    ("no interval block", lambda d: d.pop("interval")),
    ("no map", lambda d: d.pop("map")),
    ("a map of another version", lambda d: d["map"].__setitem__("version", 99)),
    ("a raster row that does not cover the grid", lambda d: d["map"]["rows"][10].extend([0, 1])),
    ("a raster class no lake has", lambda d: d["map"]["rows"][10].__setitem__(0, 255)),
    ("a raster run of zero cells", lambda d: d["map"]["rows"][10].__setitem__(1, 0)),
    ("a raster with a row missing", lambda d: d["map"]["rows"].pop()),
    ("lakes that are not largest first", lambda d: d["map"]["lakes"].reverse()),
    ("a lake with a NaN volume", lambda d: d["map"]["lakes"][0].__setitem__("volume_km3", float("nan"))),
    ("a lake off the globe", lambda d: d["map"]["lakes"][0].__setitem__("lat", 95.0)),
    ("more lakes than a class byte allows", lambda d: d["map"].__setitem__("lakes", d["map"]["lakes"] * 2)),
    ("no ice block", lambda d: d["map"].pop("ice")),
    ("a river with an unknown kind of mouth", lambda d: d["map"]["rivers"][0].__setitem__("mouth", "sea")),
    ("a river segment off the globe", lambda d: d["map"]["rivers"][0]["segments"][0].__setitem__(1, 9999)),
    ("a river segment that is not whole tenths", lambda d: d["map"]["rivers"][0]["segments"][0].__setitem__(0, 1.5)),
    ("river flows missing a stop", lambda d: d["map"]["river_flow_m3_s"].pop("4")),
    ("river flows of the wrong length", lambda d: d["map"]["river_flow_m3_s"]["0"].pop()),
    ("a negative river flow", lambda d: d["map"]["river_flow_m3_s"]["0"].__setitem__(0, -1.0)),
    ("a map over its size budget", lambda d: d["map"].__setitem__("padding", "x" * (lesson_water_map_format.MAX_MAP_BYTES + 1))),
    ("no planet", lambda d: d.pop("planet")),
    ("an outflow dropped while its components remain", lambda d: d["scenarios"]["4"]["rows"]["ice"].__setitem__("annual_outflow_m3", None)),
])
def test_validation_rejects(committed, name, edit):
    with pytest.raises(lesson_water.WaterDataUnavailable):
        lesson_water.validate(_broken(committed, edit))
    # The same edit with the content fingerprint recomputed must still be refused, so it is the consistency
    # rule that catches it and not only the fingerprint (a wrong rebuild fingerprints itself correctly).
    refingerprinted = _broken(committed, edit)
    if "fingerprint" not in name and isinstance(refingerprinted.get("fingerprints"), dict):
        refingerprinted["fingerprints"]["content"] = lesson_water.content_fingerprint(refingerprinted)
        with pytest.raises(lesson_water.WaterDataUnavailable):
            lesson_water.validate(refingerprinted)


def test_a_fingerprint_only_edit_is_refused_as_written_and_accepted_once_refingerprinted(committed):
    """What the content fingerprint is for: an edit no consistency rule can see."""
    edited = _broken(committed, lambda d: d["source"].__setitem__("save_name", "other.bloom"))
    with pytest.raises(lesson_water.WaterDataUnavailable):
        lesson_water.validate(edited)
    edited["fingerprints"]["content"] = lesson_water.content_fingerprint(edited)
    assert lesson_water.validate(edited) is edited


def test_the_convergence_bounds_copied_into_the_loader_are_the_runners():
    from app.hydroclimate import reservoir_run

    assert lesson_water.MIN_PASSES == reservoir_run.MIN_PASSES
    assert lesson_water.RAIN_L1_TOLERANCE == reservoir_run.RAIN_L1_TOLERANCE


def test_validation_rejects_a_dataset_that_is_not_an_object():
    with pytest.raises(lesson_water.WaterDataUnavailable):
        lesson_water.validate([])


def test_a_missing_or_malformed_file_is_unavailable_not_a_crash(tmp_path):
    with pytest.raises(lesson_water.WaterDataUnavailable):
        lesson_water.load(tmp_path / "absent.json")
    bad = tmp_path / "bad.json"
    bad.write_text("{not json")
    with pytest.raises(lesson_water.WaterDataUnavailable):
        lesson_water.load(bad)


# --- selecting a response -----------------------------------------------------------------------------------


def test_the_default_response_is_todays_sunlight_and_names_its_provenance(committed):
    response = lesson_water.WaterLesson().response(None)
    assert response["sunlight"] == 0
    assert [row["key"] for row in response["reservoirs"]] == list(lesson_water.RESERVOIR_IDS)
    assert response["dataset"]["engine_revision"] == committed["engine_revision"]
    assert response["dataset"]["prepared"] == committed["prepared"]
    assert response["not_modelled"] == list(lesson_water.NOT_MODELLED)
    assert response["interval"]["hydrology_years"] == 1.0


def test_a_requested_sunlight_snaps_to_a_stop_and_returns_that_stops_numbers(committed):
    lesson = lesson_water.WaterLesson()
    for requested, stop in ((3.2, 4), (-9, -4), (0.4, 0), (-1.5, -2), (2, 2)):
        response = lesson.response(requested)
        assert response["sunlight"] == stop
        ocean = next(r for r in response["reservoirs"] if r["key"] == "ocean")
        assert ocean["annual_outflow_m3"] == _row(committed, stop, "ocean")["annual_outflow_m3"]


def test_a_response_is_built_once_per_stop():
    lesson = lesson_water.WaterLesson()
    assert lesson.response(4) is lesson.response(3.6)
    assert lesson.response(4) is not lesson.response(2)


def test_non_finite_sunlight_is_a_value_error_before_any_file_is_read(tmp_path):
    lesson = lesson_water.WaterLesson(tmp_path / "absent.json")
    with pytest.raises(ValueError):
        lesson.response(math.nan)


def test_an_unusable_dataset_raises_unavailable_on_every_request_and_recovers_when_it_is_fixed(tmp_path, committed):
    path = tmp_path / "water.json"
    lesson = lesson_water.WaterLesson(path)
    for _ in range(2):
        with pytest.raises(lesson_water.WaterDataUnavailable):
            lesson.response(0)
    path.write_text(json.dumps(committed))
    assert lesson.response(0)["sunlight"] == 0


def test_concurrent_first_requests_load_one_dataset_and_agree():
    lesson = lesson_water.WaterLesson()
    answers: list[dict] = []
    gate = threading.Barrier(8)

    def ask(sunlight):
        gate.wait()
        answers.append(lesson.response(sunlight))

    threads = [threading.Thread(target=ask, args=(4 if i % 2 else 0,)) for i in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(answers) == 8
    assert len({id(a) for a in answers if a["sunlight"] == 4}) == 1


def test_the_loader_does_not_import_the_simulation():
    """The hosted process serves this data, and must not import numpy or the simulation to do it."""
    code = (
        "import sys\nfrom app import lesson_water\nlesson = lesson_water.WaterLesson()\nlesson.response(4)\nlesson.map_response()\n"
        "bad = [m for m in ('numpy', 'scipy', 'app.main', 'app.plates', 'app.lesson_store', 'app.lesson_water_map') if m in sys.modules]\n"
        "print(bad)\nsys.exit(1 if bad else 0)\n"
    )
    result = subprocess.run([sys.executable, "-c", code], cwd=ROOT / "backend", capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr


# --- the fingerprint ----------------------------------------------------------------------------------------


def _tiny_tree(root: Path) -> None:
    (root / "a").mkdir()
    (root / "a" / "one.py").write_text("x = 1\n")
    (root / "a" / "two.py").write_text("y = 2\n")


def test_the_fingerprint_changes_with_a_file_and_not_with_line_endings(tmp_path, monkeypatch):
    monkeypatch.setattr(lesson_water, "FINGERPRINT_MANIFEST", ("a/*.py",))
    _tiny_tree(tmp_path)
    before = lesson_water.engine_input_fingerprint(tmp_path)
    (tmp_path / "a" / "one.py").write_bytes(b"x = 1\r\n")
    assert lesson_water.engine_input_fingerprint(tmp_path) == before
    (tmp_path / "a" / "one.py").write_text("x = 2\n")
    assert lesson_water.engine_input_fingerprint(tmp_path) != before


def test_the_fingerprint_sees_a_renamed_file_and_a_manifest_entry_that_matches_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(lesson_water, "FINGERPRINT_MANIFEST", ("a/*.py",))
    _tiny_tree(tmp_path)
    before = lesson_water.engine_input_fingerprint(tmp_path)
    (tmp_path / "a" / "two.py").rename(tmp_path / "a" / "three.py")
    assert lesson_water.engine_input_fingerprint(tmp_path) != before
    monkeypatch.setattr(lesson_water, "FINGERPRINT_MANIFEST", ("a/*.py", "missing/*.py"))
    with pytest.raises(FileNotFoundError):
        lesson_water.engine_input_fingerprint(tmp_path)


def test_the_manifest_covers_the_engine_files_a_prepared_number_depends_on():
    """Files a reviewer found missing, and a spot check of the core: if a rename drops one from the manifest the
    fingerprint would stop watching it."""
    watched = {p.relative_to(ROOT).as_posix() for p in lesson_water.manifest_files(ROOT)}
    for path in ("backend/app/lithosphere.py", "backend/app/planet.py", "backend/app/hydroclimate/climate.py",
                 "backend/app/hydroclimate/hydrology.py", "backend/app/hydroclimate/reservoirs.py",
                 "backend/rust/src/lib.rs", "bin/debug/build_water_lesson.py", "backend/app/lesson_water_map.py",
                 "backend/app/lesson_water_map_format.py"):
        assert path in watched, path


def _app_imports(path: Path) -> set[str]:
    """The repository paths of the `app` modules a file imports (`from .. import x`, `from . import y`,
    `from app.x import y`), read from its source."""
    import ast

    package = list(path.relative_to(ROOT / "backend").parent.parts)
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if not isinstance(node, ast.ImportFrom):
            continue
        if node.level:
            base = package[: len(package) - (node.level - 1)]
        elif node.module and node.module.split(".")[0] == "app":
            base = []
        else:
            continue
        module = node.module.split(".") if node.module else []
        for parts in [base + module] + [base + module + [alias.name] for alias in node.names]:
            candidate = ROOT / "backend" / Path(*parts).with_suffix(".py")
            if parts and parts[0] == "app" and candidate.exists():
                found.add(candidate.relative_to(ROOT).as_posix())
    return found


def test_a_module_the_hydroclimate_files_import_is_fingerprinted_or_excused():
    """A profile cannot see a module constant or a dataclass default, so read the imports: anything the fingerprinted
    hydroclimate files import must itself be watched (or excused with a reason)."""
    watched = {p.relative_to(ROOT).as_posix() for p in lesson_water.manifest_files(ROOT)}
    unwatched: dict[str, list[str]] = {}
    for rel in sorted(watched):
        if rel.startswith("backend/app/hydroclimate/") and rel.endswith(".py"):
            for imported in _app_imports(ROOT / rel):
                if imported not in watched and imported not in lesson_water.EXECUTED_BUT_NOT_FINGERPRINTED:
                    unwatched.setdefault(imported, []).append(rel.rsplit("/", 1)[1])
    assert not unwatched, f"add to lesson_water.FINGERPRINT_MANIFEST or excuse with a reason: {unwatched}"


def test_every_manifest_entry_matches_a_file_in_this_checkout():
    for pattern in lesson_water.FINGERPRINT_MANIFEST:
        assert any(p.is_file() for p in ROOT.glob(pattern)), pattern


# --- the builder's comparison and guided-target rule ------------------------------------------------------


@pytest.fixture(scope="module")
def builder():
    import importlib.util

    spec = importlib.util.spec_from_file_location("build_water_lesson", ROOT / "bin" / "debug" / "build_water_lesson.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_verify_compares_numbers_to_a_tolerance_and_everything_else_exactly(builder):
    base = {"a": 1.0e18, "b": [1, 2], "c": {"d": None, "e": "x"}, "f": True}
    assert builder._differences(base, copy.deepcopy(base)) == []
    nudged = copy.deepcopy(base)
    nudged["a"] = 1.0e18 * (1 + 1e-12)
    assert builder._differences(base, nudged) == []
    for edit in (
        lambda d: d.__setitem__("a", 1.0e18 * (1 + 1e-6)),
        lambda d: d["c"].__setitem__("e", "y"),
        lambda d: d["c"].__setitem__("d", 0.0),
        lambda d: d.__setitem__("f", False),
        lambda d: d.__setitem__("g", 1),
        lambda d: d.__setitem__("b", [1, 3]),
    ):
        changed = copy.deepcopy(base)
        edit(changed)
        assert builder._differences(base, changed), edit


def test_the_guided_rule_needs_a_five_percent_move_two_qualified_rows_and_converged_scenarios(builder):
    rr = builder.rr

    def ocean(years, status="qualified"):
        return rr.Row("ocean", 1.0, 1.0, {}, status, "turnover_estimate", years)

    assert builder.ocean_guided_verdict(ocean(2730.0), ocean(2289.0), True)[0] is True
    assert builder.ocean_guided_verdict(ocean(2730.0), ocean(2700.0), True)[0] is False
    assert builder.ocean_guided_verdict(ocean(2730.0), ocean(2289.0), False)[0] is False
    assert builder.ocean_guided_verdict(ocean(2730.0), ocean(None, "unavailable"), True)[0] is False
    assert builder.ocean_guided_verdict(ocean(2730.0), ocean(2289.0, "still_filling"), True)[0] is False


# --- the two entry points ---------------------------------------------------------------------------------


@pytest.fixture
def worker_calls(monkeypatch):
    """Every request the hosted process forwards to the worker, which a prepared lesson must never make."""
    from fastapi import Response

    from app.hosted_worker import HostedWorker

    calls: list[str] = []

    async def forward(self, request, activity=True):
        calls.append(request.url.path)
        return Response(b"{}", media_type="application/json")

    async def ensure_ready(self):
        calls.append("wake")  # the one place the hosted process starts the worker

    monkeypatch.setattr(HostedWorker, "forward", forward)
    monkeypatch.setattr(HostedWorker, "_ensure_ready", ensure_ready)
    return calls


@pytest.fixture
def hosted_client(tmp_path, monkeypatch, worker_calls):
    from fastapi.testclient import TestClient

    from app import hosted
    from unit_tests.hosted_test_helpers import checkpoint_fixture

    checkpoint_fixture(tmp_path, monkeypatch)
    with TestClient(hosted.create_app()) as client:
        yield client


@pytest.fixture
def worker_client():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app import lesson_routes, lesson_store

    app = FastAPI()
    app.include_router(lesson_routes.create_router(lesson_store.LessonStore(None)))
    return TestClient(app)


def test_the_hosted_process_and_the_worker_serve_the_same_answer_for_every_stop(hosted_client, worker_client, worker_calls):
    for stop in STOPS:
        hosted_reply = hosted_client.get("/public/lessons/water", params={"sunlight": stop})
        worker_reply = worker_client.get("/public/lessons/water", params={"sunlight": stop})
        assert hosted_reply.status_code == worker_reply.status_code == 200
        assert hosted_reply.json() == worker_reply.json()
        assert hosted_reply.json()["sunlight"] == stop
        assert hosted_reply.headers["cache-control"] == worker_reply.headers["cache-control"] == "public, max-age=3600"
    assert worker_calls == [], "a prepared lesson never wakes the worker"


def test_both_entry_points_default_to_todays_sunlight_and_snap_and_clamp(hosted_client, worker_client):
    for client in (hosted_client, worker_client):
        assert client.get("/public/lessons/water").json()["sunlight"] == 0
        assert client.get("/public/lessons/water", params={"sunlight": 2.7}).json()["sunlight"] == 2
        assert client.get("/public/lessons/water", params={"sunlight": 1e9}).json()["sunlight"] == 4
        assert client.get("/public/lessons/water", params={"sunlight": -1e9}).json()["sunlight"] == -4


def test_both_entry_points_reject_nonsense_the_way_the_other_lessons_do(hosted_client, worker_client, worker_calls):
    for client in (hosted_client, worker_client):
        for bad in ("nan", "inf", "-inf"):
            assert client.get("/public/lessons/water", params={"sunlight": bad}).status_code == 400, bad
        assert client.get("/public/lessons/water", params={"sunlight": "warm"}).status_code == 422
    assert worker_calls == []


def test_the_hosted_process_limits_water_requests_per_client_before_reading_the_dataset(tmp_path, monkeypatch, worker_calls):
    from fastapi.testclient import TestClient

    from app import hosted
    from unit_tests.hosted_test_helpers import checkpoint_fixture

    checkpoint_fixture(tmp_path, monkeypatch)
    monkeypatch.setattr(hosted, "_LESSON_REQUESTS", 3)  # read when the app starts, so patch before building it
    with TestClient(hosted.create_app()) as client:
        codes = [client.get("/public/lessons/water", params={"sunlight": s}).status_code for s in (0, 2, 4)]
        assert codes == [200, 200, 200]
        # The allowance is spent. A request over it must be refused without touching the dataset at all: with
        # the dataset unusable and counting every read, the answer is still 429, not 503, and no read happens.
        reads = []

        def unusable(planet="earth"):
            reads.append(1)
            return lesson_water.WaterLesson(tmp_path / "absent.json")

        monkeypatch.setattr(lesson_water, "shared", unusable)
        assert client.get("/public/lessons/water").status_code == 429
        assert reads == []
        # Another client address has its own allowance, and then meets the (now unusable) dataset.
        assert client.get("/public/lessons/water", headers={"x-forwarded-for": "1.2.3.4, 9.9.9.9"}).status_code == 503
        assert reads == [1]
    assert worker_calls == []


def test_an_unusable_dataset_is_a_503_from_both_entry_points_and_never_a_crash(hosted_client, worker_client, monkeypatch, tmp_path, worker_calls):
    bad = tmp_path / "bad.json"
    bad.write_text("{}")
    monkeypatch.setattr(lesson_water, "shared", lambda planet="earth": lesson_water.WaterLesson(bad))
    for client in (hosted_client, worker_client):
        reply = client.get("/public/lessons/water")
        assert reply.status_code == 503
        assert reply.json()["detail"] == lesson_water.UNAVAILABLE_MESSAGE  # no file path reaches an anonymous client
    assert worker_calls == []


def test_repeated_and_interleaved_requests_return_the_stops_own_numbers(hosted_client, worker_client):
    order = [4, -4, 0, 4, 2, -2, 0, -4, 4]
    seen = {}
    for stop in order:
        for client in (hosted_client, worker_client):
            body = client.get("/public/lessons/water", params={"sunlight": stop}).json()
            assert body["sunlight"] == stop
            ocean = next(r for r in body["reservoirs"] if r["key"] == "ocean")
            assert seen.setdefault(stop, ocean["residence_years"]) == ocean["residence_years"]
    assert seen[4] < seen[0] < seen[-4]


def test_the_hosted_limit_is_the_documented_sixty_per_ten_seconds():
    from app import hosted

    assert (hosted._LESSON_REQUESTS, hosted._LESSON_WINDOW_S) == (60, 10.0)


def test_serving_never_changes_the_cached_answers(hosted_client, worker_client):
    """The responses are shared by every request, so a handler that annotated or rounded one in place would change
    all later answers (and the other entry point's). Request every stop several times through both entry points,
    then compare what each served and what is cached with the committed file's rows, untouched."""
    committed_rows = json.loads(lesson_water.DATA_PATH.read_text())["scenarios"]
    for _ in range(2):
        for stop in (4, -4, 0, 2, -2, 4):
            for client in (hosted_client, worker_client):
                reply = client.get("/public/lessons/water", params={"sunlight": stop}).json()
                expected = [committed_rows[str(stop)]["rows"][key] for key in lesson_water.RESERVOIR_IDS]
                assert reply["reservoirs"] == expected, stop
    cached = lesson_water.shared()._responses
    assert sorted(cached) == sorted(STOPS)
    fresh = lesson_water.load()
    for stop, answer in cached.items():
        assert answer == lesson_water.WaterLesson._build(fresh, stop), stop


def test_a_water_request_in_a_fresh_hosted_process_still_imports_no_simulation(tmp_path):
    """The existing import test never serves a request; a lazy import inside the water path would slip past it."""
    code = (
        "import sys\n"
        "from fastapi.testclient import TestClient\n"
        "from app import hosted\n"
        "from app import lesson_limits\n"
        "app = hosted.create_app()\n"
        "app.state.lesson_limiter = lesson_limits.RateLimiter(60, 10.0)  # the lifespan sets it; it would also warm the worker\n"
        "client = TestClient(app)\n"
        "for sunlight in (4, 0):\n"
        "    reply = client.get('/public/lessons/water', params={'sunlight': sunlight})\n"
        "    assert reply.status_code == 200, reply.text\n"
        "reply = client.get('/public/lessons/water/map')\n"
        "assert reply.status_code == 200, reply.text\n"
        "banned = {'app.main', 'numpy', 'scipy', 'app.lesson_routes', 'app.lesson_store', 'app.plates', 'app.lesson_water_map'}\n"
        "found = sorted(banned & sys.modules.keys())\n"
        "assert not found, found\n"
    )
    env = {**__import__("os").environ, "MANTLE_BLOOM_CHECKPOINT_DIR": str(tmp_path)}
    result = subprocess.run([sys.executable, "-c", code], cwd=ROOT / "backend", env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr


# --- the planet and the prepared map (milestone 9) -------------------------------------------------------------


def test_the_committed_dataset_names_its_planet_and_the_planet_list_matches_the_files():
    assert lesson_water.load()["planet"] == "earth"
    assert tuple(lesson_water.PLANET_FILES) == lesson_params.WATER_PLANETS
    for planet in lesson_params.WATER_PLANETS:
        assert lesson_water.planet_path(planet).is_file()
        assert lesson_water.load(lesson_water.planet_path(planet), planet)["planet"] == planet


def test_an_unknown_planet_is_a_value_error_before_any_path_is_built():
    for bad in ("mars", "", "../earth", "EARTH", "earth/../earth"):
        with pytest.raises(ValueError):
            lesson_water.planet_path(bad)
        with pytest.raises(ValueError):
            lesson_water.shared(bad)


def test_a_dataset_for_another_planet_is_refused(committed, tmp_path):
    other = _broken(committed, lambda d: d.__setitem__("planet", "elsewhere"))
    other["fingerprints"]["content"] = lesson_water.content_fingerprint(other)
    path = tmp_path / "other.json"
    path.write_text(json.dumps(other))
    with pytest.raises(lesson_water.WaterDataUnavailable):
        lesson_water.load(path, "earth")
    assert lesson_water.load(path)["planet"] == "elsewhere", "naming no planet accepts any valid file"


def test_the_committed_map_is_inside_its_size_budget(committed):
    raw = json.dumps(committed["map"], separators=(",", ":")).encode()
    assert len(raw) <= lesson_water_map_format.MAX_MAP_BYTES
    assert len(gzip.compress(raw)) <= 150 * 1024
    assert len(json.dumps(lesson_water.WaterLesson().response(0)).encode()) <= 32 * 1024, "the numbers response did not grow"


def test_the_maps_lakes_and_ice_add_up_to_the_baseline_rows(committed):
    assert lesson_water_map.reconcile(committed["map"], committed["scenarios"]["0"]["rows"]) == []
    assert lesson_water_map.ICE_WATER_EQUIVALENT == __import__("app.hydroclimate.eustasy", fromlist=["x"])._ICE_WATER_EQUIVALENT


def test_reconcile_names_the_reservoir_whose_water_does_not_add_up(committed):
    rows = copy.deepcopy(committed["scenarios"]["0"]["rows"])
    rows["ice"]["notes"]["closing_m3"] *= 1.05
    problems = lesson_water_map.reconcile(committed["map"], rows)
    assert len(problems) == 1 and "ice" in problems[0]
    rows["lakes"]["notes"]["closing_m3"] *= 0.9
    assert len(lesson_water_map.reconcile(committed["map"], rows)) == 2


def test_every_feature_a_click_can_report_exists_in_the_raster(committed):
    """A lake the raster shows can be read in the table of lakes and the other way round; ice and ocean are present."""
    grid = committed["map"]
    seen = {value for runs in grid["rows"] for value in runs[0::2]}
    assert {lesson_water_map_format.CLASS_OCEAN, lesson_water_map_format.CLASS_LAND, lesson_water_map_format.CLASS_ICE} <= seen
    lake_classes = {v for v in seen if v >= lesson_water_map_format.CLASS_FIRST_LAKE}
    assert lake_classes <= set(range(lesson_water_map_format.CLASS_FIRST_LAKE, lesson_water_map_format.CLASS_FIRST_LAKE + len(grid["lakes"])))
    assert len(lake_classes) >= 20, "the largest lakes are on the picture"


def test_the_raster_agrees_with_the_listed_rivers_and_lakes_on_where_the_land_is(committed):
    grid = committed["map"]
    ocean = lesson_water_map_format.CLASS_OCEAN
    for lake in grid["lakes"][:20]:
        row, col = lesson_water_map_format.cell_at(lake["lat"], lake["lon"])
        assert lesson_water_map_format.cell_class(grid, row, col) != ocean, "a lake's centre is not in the sea"
    inland = 0
    for river in grid["rivers"]:
        for lon1, lat1, _, _ in river["segments"]:
            row, col = lesson_water_map_format.cell_at(lat1 / 10, lon1 / 10)
            inland += lesson_water_map_format.cell_class(grid, row, col) != ocean
    assert inland > 0.9 * sum(len(r["segments"]) for r in grid["rivers"]), "river courses lie on land"


def test_the_map_follows_the_sunlight_only_in_the_river_flows(committed):
    flows = committed["map"]["river_flow_m3_s"]
    assert flows["-4"] != flows["4"], "the stops differ, or the page would show nothing change"
    assert any(b != a for a, b in zip(flows["0"], flows["4"]))
    assert all(len(v) == len(committed["map"]["rivers"]) for v in flows.values())


def test_both_entry_points_serve_the_same_map_and_never_wake_the_worker(hosted_client, worker_client, worker_calls):
    hosted_reply = hosted_client.get("/public/lessons/water/map")
    worker_reply = worker_client.get("/public/lessons/water/map", params={"planet": "earth"})
    assert hosted_reply.status_code == worker_reply.status_code == 200
    assert hosted_reply.json() == worker_reply.json()
    body = hosted_reply.json()
    assert body["planet"] == "earth" and body["dataset"]["fingerprint"] == lesson_water.load()["fingerprints"]["content"]
    assert body["map"] == lesson_water.load()["map"]
    assert hosted_reply.headers["cache-control"] == worker_reply.headers["cache-control"] == "public, max-age=3600"
    assert worker_calls == []


def test_both_entry_points_refuse_an_unknown_planet_on_both_routes(hosted_client, worker_client, worker_calls):
    for client in (hosted_client, worker_client):
        for path in ("/public/lessons/water", "/public/lessons/water/map"):
            assert client.get(path, params={"planet": "mars"}).status_code == 400, path
            assert client.get(path, params={"planet": "earth"}).status_code == 200, path
        assert client.get("/public/lessons/water", params={"planet": "earth", "sunlight": 4}).json()["planet"] == "earth"
    assert worker_calls == []


def test_serving_the_map_never_changes_the_cached_answer(hosted_client, worker_client):
    committed_map = json.loads(lesson_water.DATA_PATH.read_text())["map"]
    for _ in range(3):
        for client in (hosted_client, worker_client):
            assert client.get("/public/lessons/water/map").json()["map"] == committed_map
    assert lesson_water.shared()._map_response["map"] == committed_map
    assert lesson_water.shared().map_response() is lesson_water.shared().map_response(), "built once"


def test_the_hosted_process_counts_a_map_request_against_the_limit_before_reading_the_file(tmp_path, monkeypatch, worker_calls):
    from fastapi.testclient import TestClient

    from app import hosted
    from unit_tests.hosted_test_helpers import checkpoint_fixture

    checkpoint_fixture(tmp_path, monkeypatch)
    monkeypatch.setattr(hosted, "_LESSON_REQUESTS", 2)
    with TestClient(hosted.create_app()) as client:
        assert [client.get("/public/lessons/water/map").status_code for _ in range(2)] == [200, 200]
        reads = []

        def unusable(planet="earth"):
            reads.append(1)
            return lesson_water.WaterLesson(tmp_path / "absent.json")

        monkeypatch.setattr(lesson_water, "shared", unusable)
        assert client.get("/public/lessons/water/map").status_code == 429 and reads == []
        assert client.get("/public/lessons/water/map", headers={"x-forwarded-for": "1.2.3.4"}).status_code == 503
        assert client.get("/public/lessons/water/map", params={"planet": "mars"}, headers={"x-forwarded-for": "5.6.7.8"}).status_code == 400
        assert reads == [1], "a bad planet is refused before the dataset is read"
    assert worker_calls == []


# --- the second planet (milestone 11) -----------------------------------------------------------------------------


@pytest.fixture(scope="module", params=lesson_params.WATER_PLANETS)
def planet_dataset(request) -> tuple[str, dict]:
    return request.param, lesson_water.load(lesson_water.planet_path(request.param), request.param)


def test_every_prepared_planet_is_complete_converged_and_current(planet_dataset):
    """Each planet's file passes the same gates Earth's does: every stop converged, the staleness fingerprint matches,
    the guided ocean change is big enough to guess, and its map reconciles with its own rows."""
    planet, dataset = planet_dataset
    assert dataset["planet"] == planet
    assert sorted(dataset["scenarios"]) == sorted(str(s) for s in STOPS)
    assert all(dataset["scenarios"][str(s)]["converged"] is True for s in STOPS)
    assert lesson_water.engine_input_fingerprint(ROOT) == dataset["fingerprints"]["engine_input"], (
        f"an engine file the water lesson depends on changed: rebuild the {planet} dataset"
    )
    today, guided = (_row(dataset, s, "ocean") for s in (0, dataset["control"]["guided_target"]))
    assert today["status"] == guided["status"] == "qualified"
    assert abs(guided["residence_years"] / today["residence_years"] - 1) >= 0.05, "the guided prediction is a real change"
    assert lesson_water_map.reconcile(dataset["map"], dataset["scenarios"]["0"]["rows"]) == []
    assert len(json.dumps(dataset["map"], separators=(",", ":")).encode()) <= lesson_water_map_format.MAX_MAP_BYTES


def test_the_planets_are_different_worlds_with_their_own_provenance():
    earth, made_up = (lesson_water.load(lesson_water.planet_path(p), p) for p in ("earth", "made_up"))
    assert earth["fingerprints"]["content"] != made_up["fingerprints"]["content"]
    assert earth["source"]["sha256"] != made_up["source"]["sha256"]
    assert earth["source"]["save_name"] != made_up["source"]["save_name"]
    assert earth["map"] != made_up["map"]
    assert _row(earth, 0, "ocean")["residence_years"] != _row(made_up, 0, "ocean")["residence_years"]
    assert _row(earth, 0, "ocean")["stock_m3"] != _row(made_up, 0, "ocean")["stock_m3"]


def test_a_planets_file_is_refused_when_asked_for_as_the_other_planet():
    with pytest.raises(lesson_water.WaterDataUnavailable):
        lesson_water.load(lesson_water.planet_path("made_up"), "earth")
    with pytest.raises(lesson_water.WaterDataUnavailable):
        lesson_water.load(lesson_water.planet_path("earth"), "made_up")


def test_the_made_up_planet_is_served_by_both_entry_points_from_its_own_file(hosted_client, worker_client, worker_calls):
    expected = lesson_water.load(lesson_water.planet_path("made_up"), "made_up")
    for client in (hosted_client, worker_client):
        numbers = client.get("/public/lessons/water", params={"planet": "made_up", "sunlight": 4}).json()
        grid = client.get("/public/lessons/water/map", params={"planet": "made_up"}).json()
        assert numbers["planet"] == grid["planet"] == "made_up"
        assert numbers["dataset"]["fingerprint"] == grid["dataset"]["fingerprint"] == expected["fingerprints"]["content"]
        assert numbers["reservoirs"][1]["stock_m3"] == _row(expected, 4, "ocean")["stock_m3"]
        assert grid["map"] == expected["map"]
        earth = client.get("/public/lessons/water", params={"sunlight": 4}).json()
        assert earth["planet"] == "earth" and earth["dataset"]["fingerprint"] != numbers["dataset"]["fingerprint"]
    assert worker_calls == []
