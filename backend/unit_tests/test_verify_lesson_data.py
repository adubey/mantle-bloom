"""Run the real verification comparisons and atomic write with small, stubbed engine outputs (#1335)."""

import copy
import hashlib
import json
from pathlib import Path
import sys

import pytest

from app import lesson_dataset, lesson_ice_sea, lesson_melting, lesson_water


@pytest.fixture
def verifier(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "bin/debug"))
    import verify_lesson_data

    return verify_lesson_data


@pytest.fixture
def pinned(tmp_path, monkeypatch, verifier):
    save = tmp_path / "pinned.bloom"
    save.write_bytes(b"pinned")
    for lesson in (lesson_water, lesson_melting):
        data = lesson.load()
        path = tmp_path / lesson.DATA_PATH.name
        data["source"]["sha256"] = hashlib.sha256(save.read_bytes()).hexdigest()
        data["fingerprints"] = {"engine_input": "0" * 64, "content": lesson.content_fingerprint(data)}
        path.write_text(json.dumps(data, separators=(",", ":")))
        monkeypatch.setattr(lesson, "DATA_PATH", path)
        monkeypatch.setattr(lesson, "DATA_DIR", tmp_path)
        monkeypatch.setattr(lesson, "FINGERPRINT_MANIFEST", ("world.py",))
    (tmp_path / "world.py").write_text("def unrelated(): return 2\n")
    monkeypatch.setattr(verifier, "_load_native", lambda directory: None)
    return save


@pytest.fixture
def water(pinned, monkeypatch, verifier):
    import build_water_lesson as builder
    import lesson_earth_inputs

    # Only this toy fixture replaces the pin. Keep the comparison and recording paths real.
    monkeypatch.setattr(lesson_earth_inputs, "check_source", lambda *args: None)
    monkeypatch.setattr(builder, "_bind_earth", lambda *args: None)

    monkeypatch.setattr(verifier, "ROOT", pinned.parent)
    rebuilt = lesson_water.load(lesson_water.DATA_PATH)

    def run(save, stops, settings):
        assert save == b"pinned" and stops == rebuilt["control"]["allowed"] and settings == rebuilt["settings"]
        return []

    monkeypatch.setattr(builder, "run_stops", run)
    monkeypatch.setattr(builder, "build_map", lambda *args: rebuilt["map"])
    monkeypatch.setattr(builder, "build_dataset", lambda *args: rebuilt)
    return rebuilt


def test_verifying_one_unrelated_edit_keeps_the_original_build(verifier, water, pinned):
    path = lesson_water.DATA_PATH
    before = path.read_bytes()
    other = lesson_melting.DATA_PATH.read_bytes()
    assert verifier.verify("earth", pinned, record=False) == 0
    assert path.read_bytes() == before
    for value in [2, 3]:
        (pinned.parent / "world.py").write_text(f"def unrelated(): return {value}\n")
        current = lesson_water.engine_input_fingerprint(pinned.parent)
        assert not lesson_dataset.is_current(lesson_water.load(path), current)
        assert verifier.verify("earth", pinned, record=True) == 0
        checked = lesson_water.load(path)
        assert lesson_dataset.is_current(checked, current)
        del checked["fingerprints"]["verified"]
        assert checked == json.loads(before)
        assert lesson_melting.DATA_PATH.read_bytes() == other


@pytest.mark.parametrize("failure", ["row", "map", "infinite", "wrong-save", "incomplete", "engine-edit", "write"])
def test_no_partial_water_update(verifier, water, pinned, failure, monkeypatch):
    path = lesson_water.DATA_PATH
    before = path.read_bytes()
    if failure == "row":
        water["scenarios"]["4"]["rows"]["ocean"]["residence_years"] *= 1 + 1e-7
    elif failure == "infinite":
        water["scenarios"]["4"]["rows"]["ocean"]["residence_years"] = float("inf")
    elif failure == "map":
        water["map"]["river_flow_m3_s"]["0"][0] += 10
    elif failure == "wrong-save":
        pinned.write_bytes(b"wrong")
        monkeypatch.setattr(verifier, "_load_native", lambda _: pytest.fail("wrong save must stop before loading"))
    elif failure == "incomplete":
        monkeypatch.setattr(verifier, "_compare", lambda *args: sys.exit(2))
    elif failure == "engine-edit":
        monkeypatch.setattr(verifier, "_load_native", lambda _: (pinned.parent / "world.py").write_text("changed"))
    else:
        def fail(*args):
            raise OSError("write failed")

        monkeypatch.setattr(Path, "replace", fail)
    if failure in ("row", "map", "infinite"):
        water["fingerprints"]["content"] = lesson_water.content_fingerprint(water)
        if failure != "infinite":
            lesson_water.validate(water)
        assert verifier.verify("earth", pinned, record=True) == 1
    else:
        with pytest.raises({"incomplete": SystemExit, "write": OSError}.get(failure, ValueError)):
            verifier.verify("earth", pinned, record=True)
    assert path.read_bytes() == before


@pytest.mark.parametrize("failure", ["profile", "render", "picture", None])
def test_melting_checks_extraction_and_both_pictures(verifier, pinned, monkeypatch, failure):
    import build_melting_lesson as builder

    path = lesson_melting.DATA_PATH
    before = path.read_bytes()
    original = lesson_melting.load(path)
    source = original["source"]
    rebuilt = copy.deepcopy(original)
    if failure == "profile":
        rebuilt["sites"][0]["profile"]["surface_depth_km"][0] += 0.1
    if failure == "render":
        rebuilt["picture"]["sha256"] = "1" * 64
    if failure == "picture":
        monkeypatch.setattr(builder, "DEFAULT_PICTURE_DIR", pinned.parent)
        (pinned.parent / original["picture"]["file"]).write_bytes(b"wrong")
    monkeypatch.setattr(lesson_melting, "engine_input_fingerprint", lambda root: "1" * 64)
    monkeypatch.setattr(builder.persistence, "load_world_bytes", lambda save: None)
    monkeypatch.setattr(builder, "provenance", lambda world: {k: source[k] for k in ("seed", "steps_myr")})
    monkeypatch.setattr(builder.sections, "radius_m", lambda world: 6_371_000)
    monkeypatch.setattr(builder, "picture_bytes", lambda world: b"render")
    monkeypatch.setattr(builder, "build_dataset", lambda *args: rebuilt)
    assert verifier.verify("melting", pinned, record=True) == int(bool(failure))
    if failure:
        assert path.read_bytes() == before
    else:
        assert lesson_dataset.is_current(lesson_melting.load(path), "1" * 64)


def test_refuse_an_already_loaded_native_extension(verifier, tmp_path, monkeypatch):
    monkeypatch.setattr(verifier.subprocess, "run", lambda *args, **kwargs: None)
    monkeypatch.setitem(sys.modules, "mantle_bloom_rust", lesson_water)
    monkeypatch.setattr(sys, "path", sys.path.copy())
    with pytest.raises(RuntimeError, match="different Rust extension"):
        verifier._load_native(tmp_path)

def test_concurrent_data_edit_is_preserved(verifier, pinned, water, monkeypatch):
    path = lesson_water.DATA_PATH

    fingerprint = lesson_water.engine_input_fingerprint

    def edited_during_scan(root):
        result = fingerprint(root)
        path.write_bytes(b"concurrent edit")
        return result

    def compare(*args):
        monkeypatch.setattr(lesson_water, "engine_input_fingerprint", edited_during_scan)
        return True

    monkeypatch.setattr(verifier, "_compare", compare)
    with pytest.raises(ValueError, match="changed during verification"):
        verifier.verify("earth", pinned, record=True)
    assert path.read_bytes() == b"concurrent edit"


@pytest.mark.parametrize("name", ["earth", "ice-sea"])
@pytest.mark.parametrize("field", ["history_sha256", "raw_sha256"])
def test_serving_loaders_require_string_earth_hashes(name, field, tmp_path):
    lesson = lesson_water if name == "earth" else lesson_ice_sea
    data = lesson.load()
    data["source"][field] = int("1" * 64)
    data["fingerprints"]["content"] = lesson_dataset.content_fingerprint(data)
    path = tmp_path / lesson.DATA_PATH.name
    path.write_text(json.dumps(data))
    error = lesson_water.WaterDataUnavailable if name == "earth" else ValueError
    with pytest.raises(error, match="invalid Earth preparation"):
        lesson.load(path)


@pytest.mark.parametrize("name", ["earth", "ice-sea"])
def test_repin_same_bytes_stops_verification_before_replay(name, tmp_path, monkeypatch, verifier):
    import lesson_earth_inputs as earth

    pins, versions = earth.registry()
    entry = dict(versions[pins[name]], preparation_fingerprint="1" * 64)
    pins[name] = earth.version_id(entry)
    versions[pins[name]] = entry
    monkeypatch.setattr(earth, "MANIFEST", tmp_path / "registry.json")
    earth.MANIFEST.write_text(json.dumps({"pins": pins, "versions": versions}))

    lesson = lesson_water if name == "earth" else lesson_ice_sea
    original = lesson.DATA_PATH.read_bytes()
    path = tmp_path / lesson.DATA_PATH.name
    path.write_bytes(original)
    monkeypatch.setattr(lesson, "DATA_PATH", path)
    monkeypatch.setattr(lesson_water, "DATA_DIR", tmp_path)
    monkeypatch.setattr(verifier, "_load_native", lambda *_: pytest.fail("started replay"))
    with pytest.raises(ValueError, match="does not match Earth pin"):
        verifier.verify(name, tmp_path / "unread.bloom", record=name == "earth")
    assert path.read_bytes() == original
