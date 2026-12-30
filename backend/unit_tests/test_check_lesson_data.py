"""Lesson freshness must fail before test selection or worker startup (#1333)."""

import json
from pathlib import Path
import runpy
import shutil
import subprocess
import sys

import pytest

from app import lesson_ice_sea, lesson_melting, lesson_water

BIN = Path(__file__).resolve().parents[2] / "bin"
CHECK = BIN / "check_lesson_data.py"


def test_committed_data_passes_without_site_packages_or_repo_cwd(tmp_path):
    subprocess.run([sys.executable, "-I", "-S", CHECK], cwd=tmp_path, check=True)


@pytest.fixture
def check(monkeypatch):
    # The script adds backend to its import path when run outside the checkout.
    monkeypatch.setattr(sys, "path", sys.path.copy())
    return runpy.run_path(str(CHECK))["_check"]


def _stale_copy(path, directory):
    data = json.loads(path.read_bytes())
    data["fingerprints"]["engine_input"] = "0" * 64
    (directory / path.name).write_text(json.dumps(data, separators=(",", ":")))


@pytest.mark.parametrize("malformed_row", [False, True], ids=["invalid-json", "invalid-row"])
def test_reports_both_stale_lessons_and_an_invalid_planet_together(check, tmp_path, capsys, malformed_row):
    _stale_copy(lesson_water.planet_path("made_up"), tmp_path)
    _stale_copy(lesson_melting.DATA_PATH, tmp_path)
    _stale_copy(lesson_ice_sea.DATA_PATH, tmp_path)
    earth = tmp_path / lesson_water.DATA_PATH.name
    if malformed_row:
        data = json.loads(lesson_water.DATA_PATH.read_bytes())
        data["scenarios"]["0"]["rows"]["ocean"]["status"] = []
        earth.write_text(json.dumps(data))
    else:
        earth.write_text("broken")
    assert check(tmp_path) == 1
    errors = capsys.readouterr().err
    assert "Invalid water_lesson.json" in errors
    for name in ("water_lesson_made_up.json", "melting_lesson.json", "ice_sea_lesson.json"):
        assert f"stale {name}" in errors
    assert "build_water_lesson.py" in errors and "build_melting_lesson.py" in errors
    ice_help = errors.split("stale ice_sea_lesson.json", 1)[1]
    assert "regenerate_lesson_worlds.py --only ice-sea" in ice_help
    assert "verify_lesson_data.py" not in ice_help


def test_missing_engine_input_does_not_hide_missing_data(check, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(lesson_water, "FINGERPRINT_MANIFEST", ("missing-input.py",))
    assert check(tmp_path) == 1
    errors = capsys.readouterr().err
    assert "missing-input.py" in errors and "melting_lesson.json" in errors


@pytest.mark.parametrize("wrapper", ["unit_test.sh", "affected_test.sh"])
def test_wrapper_uses_budget_workers_and_preserves_pytest_args(tmp_path, wrapper):
    scripts = tmp_path / "bin"
    scripts.mkdir()
    script = shutil.copy(BIN / wrapper, scripts)
    args = ["bash", script, "-k", "lesson or water", "-n", "0"]
    if wrapper == "affected_test.sh":
        args.extend(["--base", "test-base"])
    (scripts / "compute_budget.py").write_text("print(2)\n")
    (scripts / "list_affected_tests.py").write_text(
        "import sys\nassert sys.argv[1:] == ['--base', 'test-base']\nprint('unit_tests/test_x.py')\n"
    )
    venv = tmp_path / "backend/.venv/bin"
    venv.mkdir(parents=True)
    (venv / "activate").write_text('python() { printf "%s\\n" "$@"; }\n')
    result = subprocess.run(args, cwd=tmp_path, check=True, capture_output=True, text=True)
    expected = ["-m", "pytest", "unit_tests/"]
    if wrapper == "unit_test.sh":
        expected.append("--ignore-glob=*lesson*.py")
    else:
        expected[2] = "unit_tests/test_x.py"
    expected += ["-q", "-n", "2", "-k", "lesson or water", "-n", "0"]
    assert result.stdout.splitlines() == expected


def test_preflight_accepts_real_comment_edits_without_restamping(check, tmp_path, monkeypatch):
    from app import lesson_dataset

    root = BIN.parent
    manifest = lesson_water.FINGERPRINT_MANIFEST + lesson_melting.FINGERPRINT_MANIFEST + lesson_ice_sea.FINGERPRINT_MANIFEST
    for source in lesson_dataset.manifest_files(root, manifest):
        dest = tmp_path / source.relative_to(root)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, dest)
    with (tmp_path / "backend/rust/src/ocean.rs").open("a") as rust:
        rust.write("\n// Documentation only\n")
    world = tmp_path / "backend/app/world.py"
    world.write_bytes(b"# Describe the shared world\n" + world.read_bytes())
    monkeypatch.setitem(check.__globals__, "ROOT", tmp_path)
    assert check(lesson_water.DATA_DIR) == 0


def test_repinning_water_rejects_old_data_without_invalidating_ice(check, tmp_path, monkeypatch, capsys):
    earth = check.__globals__["lesson_earth_inputs"]
    pins, versions = earth.registry()
    # A newly registered preparation may even have the same bytes with a different object name.
    current = versions[pins["earth"]]
    other = {**current, "settled": {**current["settled"], "object": "another.bloom"}}
    candidate = earth.version_id(other)
    path = tmp_path / "registry.json"
    path.write_text(json.dumps({"pins": {**pins, "earth": candidate}, "versions": {**versions, candidate: other}}))
    monkeypatch.setattr(earth, "MANIFEST", path)
    assert check(lesson_water.DATA_DIR) == 1
    errors = capsys.readouterr().err
    assert "does not match Earth pin" in errors
    assert "ice_sea_lesson.json" not in errors and "water_lesson_made_up.json" not in errors
