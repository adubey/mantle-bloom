"""Offline acceptance gates for #1436, without rerunning a millennium in a unit test."""

import base64
import hashlib
import json
from pathlib import Path
import shlex
import tarfile
from types import SimpleNamespace

import numpy as np
import pytest

from app import lesson_dataset, lesson_ice_sea as lesson

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def builder(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "bin/debug"))
    import build_ice_sea_lesson

    return build_ice_sea_lesson


def test_prepared_runs_current_and_in_release_archive(tmp_path):
    data = lesson.load()
    assert data["fingerprints"]["engine_input"] == lesson.engine_input_fingerprint(ROOT)
    workflow = (ROOT / ".github/workflows/package.yml").read_text()
    files = shlex.split(next(line for line in workflow.splitlines() if "run: tar -czf" in line))[4:]
    path = lesson.DATA_PATH.relative_to(ROOT).as_posix()
    archive = tmp_path / "lesson-data.tar.gz"
    with tarfile.open(archive, "w:gz") as output:
        for name in files:
            output.add(ROOT / name, arcname=name)
    with tarfile.open(archive) as saved:
        assert saved.extractfile(path).read() == lesson.DATA_PATH.read_bytes()


@pytest.mark.parametrize("field,value", [
    ("map", "!"), ("map", "AA=="),
    ("ice_error_fraction", 1.01e-6), ("capped_m3", 0.001), ("unresolved_m3", 1e-5),
    ("marched_years", 99), ("held_years", 1), ("substeps", 0), ("lake_overflow_m3", -1),
    ("stranded_overflow_m3", 1), ("land_residual_m3", -4e12),
    ("lake_residual_m3", 4e12), ("level_m", float("nan")), ("year", 250), ("ocean_km3", 0),
])
def test_reject_a_bad_interval_even_with_new_checksum(field, value):
    data = lesson.load()
    data["pairs"]["100"]["400"]["points"][1][field] = value
    data["fingerprints"]["content"] = lesson_dataset.content_fingerprint(data)
    with pytest.raises(ValueError):
        lesson.validate(data)


@pytest.mark.parametrize("cadence", ["100", "250"])
@pytest.mark.parametrize("problem", ["opening", "missing", "cold", "ice", "gap", "inventory"])
def test_both_intervals_must_qualify(cadence, problem):
    data = lesson.load()
    pair = data["pairs"][cadence]
    warm = pair["800"]
    rows = warm["points"]
    reference = pair["400"]["points"][-1]
    if problem == "opening":
        rows[0]["level_m"] += 1
    elif problem == "missing":
        rows.pop(2)
    elif problem == "cold":
        warm["mean_c"] = pair["400"]["mean_c"]
    elif problem == "ice":
        rows[-1] = {**reference, "level_m": rows[-1]["level_m"]}
    elif problem == "gap":
        rows[-1]["level_m"] = reference["level_m"] + 0.0999
    else:
        data["source"]["total_m3"] += 1e14
    data["fingerprints"]["content"] = lesson_dataset.content_fingerprint(data)
    with pytest.raises(ValueError):
        lesson.validate(data)


def test_require_a_complete_hash_bound_settlement(builder):
    report = {
        "settled": True, "rule": lesson.RULE, "years": 1100,
        "source_sha256": hashlib.sha256(b"raw").hexdigest(), "settled_sha256": hashlib.sha256(b"settled").hexdigest(),
        "history": [dict(years=i * 100, lake_m3=100, ice_m3=100, ice_outflow_m3_per_year=0, ice_capped_m3=0,
                         sea_level_m=10, inventory_residual_m3=0, max_lake_depth_m=5)
                    for i in range(1, 12)],
    }
    builder.check_history(report, b"raw", b"settled")
    with pytest.raises(ValueError):
        builder.check_history(report, b"raw", b"wrong")
    for changes in ({"settled": False}, {"rule": {}}, {"history": report["history"][1:]}):
        with pytest.raises(ValueError):
            builder.check_history({**report, **changes}, b"raw", b"settled")
    for key in report["history"][0]:
        for bad in (None, float("nan")):
            rows = [dict(row) for row in report["history"]]
            if bad is None:
                del rows[4][key]
            else:
                rows[4][key] = bad
            with pytest.raises(ValueError, match="measurement"):
                builder.check_history({**report, "history": rows}, b"raw", b"settled")
    report["history"][4]["ice_m3"] = 103
    with pytest.raises(ValueError, match="not settled"):
        builder.check_history(report, b"raw", b"settled")


def test_save_replay_only_checks_current_data(builder, tmp_path, monkeypatch):
    import verify_lesson_data as verifier

    path = tmp_path / "dataset.json"
    saved = tmp_path / "earth.bloom"
    saved.write_bytes(b"saved")
    data = lesson.load()
    # This fixture uses a toy save. Exercise the real registry checks in test_earth_inputs.
    import lesson_earth_inputs
    monkeypatch.setattr(lesson_earth_inputs, "check_source", lambda *args: None)
    data["source"]["sha256"] = hashlib.sha256(b"saved").hexdigest()
    data["fingerprints"]["content"] = lesson_dataset.content_fingerprint(data)
    path.write_text(json.dumps(data))
    monkeypatch.setattr(lesson, "DATA_PATH", path)
    monkeypatch.setattr(verifier, "_load_native", lambda directory: None)
    monkeypatch.setattr(builder, "experiment", lambda save, total: data["pairs"])
    with pytest.raises(ValueError, match="regenerate"):
        verifier.verify("ice-sea", saved, True)
    assert verifier.verify("ice-sea", saved, False) == 0
    data["pairs"]["250"]["800"]["points"][1]["level_m"] += 1
    assert verifier.verify("ice-sea", saved, False) == 1
    monkeypatch.setattr(lesson, "engine_input_fingerprint", lambda root: "f" * 64)
    with pytest.raises(ValueError, match="stale"):
        verifier.verify("ice-sea", saved, False)

@pytest.mark.parametrize("name", ["backend/app/data/real_land_mask.npz", "backend/app/worldsketch.py"])
def test_changing_generation_does_not_change_pinned_experiments(monkeypatch, name):
    original = Path.read_bytes

    def changed(path):
        data = original(path)
        return data + b"\nx = 1\n" if path == ROOT / name else data

    stamp = lesson.engine_input_fingerprint(ROOT)
    monkeypatch.setattr(Path, "read_bytes", changed)
    assert lesson.engine_input_fingerprint(ROOT) == stamp

def test_globe_uses_local_ice_change_including_complete_loss(builder):
    fields = SimpleNamespace(is_ocean=np.arange(8) == 0, is_river=np.arange(8) == 4,
                             lake_depth=np.where(np.arange(8) == 3, 100.0, 0.0))
    opening = np.array([0, 0, 20, 0, 0, 0, 10, 30])
    final = np.array([0, 0, 21, 0, 0, 10, 0, 20])
    sample = np.repeat(np.arange(8), 35)
    runs = base64.b64decode(builder._map_frame(fields, fields.is_ocean, final, opening, sample))
    codes = [b >> 4 for b in runs for _ in range((b & 15) + 1)]
    # Expose bare land after complete melt and remaining ice after partial melt.
    assert codes == np.repeat([0, 1, 2, 3, 4, 7, 11, 12], 35).tolist()


def test_maps_only_at_displayed_checkpoints():
    data = lesson.load()
    first, second = data["pairs"]["100"].values()
    assert first["points"][0]["map"] == second["points"][0]["map"]
    assert first["points"][-1]["map"] != second["points"][-1]["map"]
    for run in data["pairs"]["250"].values():
        assert all("map" not in point for point in run["points"])

def test_globe_tracks_solved_shore_without_changing_the_routing_seed(builder, monkeypatch):
    seed = np.array([True, False, True])
    hydro = SimpleNamespace(points=np.zeros((3, 3)), is_ocean=seed.copy(),
                            neighbor_idx=np.array([[1, 2], [0, 2], [0, 1]], dtype=np.int32))
    world = SimpleNamespace(hydrology_cache=hydro, sea_level_m=21.03, partial_ocean_fill=None)
    bed = np.array([-100., 21., 20.])
    ice = np.array([0., 0., 3.])
    monkeypatch.setattr(builder.eustasy, "hypsometry", lambda w: (bed, np.ones(3)))
    assert builder._mapped_ocean(world, ice).tolist() == [True, True, False]
    world.sea_level_m = 20.82
    assert builder._mapped_ocean(world, ice).tolist() == [True, False, False]
    np.testing.assert_array_equal(hydro.is_ocean, seed)
