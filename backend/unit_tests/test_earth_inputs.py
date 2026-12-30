"""Private input handling for #1448, using tiny save headers and no simulator or network."""

import io
import json
from pathlib import Path
import sys
import zipfile

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "bin/debug"))
import lesson_earth_inputs as earth  # noqa: E402


def _save(seed=1):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        world = {**earth.GRID, "seed": seed, "premade_world_id": "earth", "steps_taken": 0}
        archive.writestr("manifest.json", json.dumps({"world": world, "version": 5, "format": "mantle-bloom-world"}))
    return stream.getvalue()


def test_cache_hit_works_offline_and_changed_cache_fails_closed(tmp_path, monkeypatch):
    payload = _save()
    item = {"object": "one.bloom", "sha256": earth.digest(payload)}
    calls = []

    def download(name, directory):
        calls.append(name)
        (directory / name).write_bytes(payload)

    monkeypatch.setattr(earth, "_download", download)
    path = earth.cached(item, tmp_path)
    assert earth.cached(item, tmp_path).read_bytes() == payload
    path.write_bytes(b"different")
    with pytest.raises(ValueError, match="SHA-256"):
        earth.cached(item, tmp_path)
    assert calls == ["one.bloom"]


@pytest.mark.parametrize("failure", ["interrupted", "SHA-256", "incompatible"])
def test_failed_download_never_becomes_a_cache_hit(tmp_path, monkeypatch, failure):
    payload = _save(seed=2)
    item = {"object": "one.bloom", "sha256": earth.digest(payload)}

    def download(name, directory):
        (directory / name).write_bytes(payload if failure == "incompatible" else b"partial")
        if failure == "interrupted":
            raise OSError("interrupted")

    monkeypatch.setattr(earth, "_download", download)
    with pytest.raises((OSError, ValueError), match=failure):
        earth.cached(item, tmp_path)
    assert not list(tmp_path.iterdir())


def test_registered_histories_are_bound_to_both_saves_and_version(tmp_path, monkeypatch):
    pins, versions = earth.registry()
    for version, entry in versions.items():
        report = json.loads(earth.history_bytes(entry))
        assert report["settled"] and report["years"] == 100 * len(report["history"])
        assert report["rule"]["tolerance"] == 0.01
        assert earth.version_id(entry) == version
    version = pins["earth"]
    source = earth.provenance(version, versions[version])
    earth.check_source(source, "earth")
    for field in ("raw_sha256", "sha256", "history_sha256", "earth_version", "rule"):
        with pytest.raises(ValueError, match="pin"):
            earth.check_source({**source, field: "changed"}, "earth")
    entry = versions[version]
    entry["settled"]["revision"] = "0" * 40
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"pins": pins, "versions": versions}))
    monkeypatch.setattr(earth, "MANIFEST", manifest)
    with pytest.raises(ValueError, match="changed Earth preparation"):
        earth.registry()


def test_same_raw_is_fetched_once_for_two_distinct_settlements(tmp_path, monkeypatch):
    import build_ice_sea_lesson as ice

    payloads = {earth.digest(data): data for data in (b"raw", b"a", b"b")}
    raw, a, b = payloads
    versions = {v: {"raw": {"sha256": raw}, "settled": {"sha256": v}} for v in (a, b)}
    calls = []

    def resolve(save, cache):
        key = save["sha256"]
        calls.append(key)
        path = cache / (key + ".bloom")
        path.write_bytes(payloads[key])
        return path

    monkeypatch.setattr(earth, "registry", lambda: ({}, versions))
    monkeypatch.setattr(earth, "cached", resolve)
    monkeypatch.setattr(earth, "history_bytes", lambda _: b"{}")
    monkeypatch.setattr(ice, "check_history", lambda *args: None)
    earth.resolve({"earth": a, "ice-sea": b, "sea-level": a}, tmp_path, tmp_path)
    assert calls == [raw, a, b]
    assert (tmp_path / a / earth.SETTLED).read_bytes() == b"a"
    assert (tmp_path / b / earth.SETTLED).read_bytes() == b"b"


def test_mismatched_settlement_cannot_be_recertified(tmp_path, monkeypatch):
    pins, versions = earth.registry()
    entry = versions[pins["ice-sea"]]
    content = earth.history_bytes(entry)
    monkeypatch.setattr(earth, "HISTORIES", tmp_path)
    path = tmp_path / (entry["settled"]["sha256"][:12] + ".json")
    path.write_bytes(content + b" ")
    with pytest.raises(ValueError, match="changed settlement history"):
        earth.history_bytes(entry)
    path.write_bytes(content)
    with pytest.raises(ValueError, match="mismatched"):
        earth.history_bytes({**entry, "raw": {"sha256": "0" * 64}})


def test_unknown_pin_or_duplicate_version_is_rejected(tmp_path, monkeypatch):
    pins, versions = earth.registry()
    path = tmp_path / "manifest.json"
    monkeypatch.setattr(earth, "MANIFEST", path)
    path.write_text(json.dumps({"pins": {**pins, "earth": "not-registered"}, "versions": versions}))
    with pytest.raises(ValueError, match="unknown Earth pin"):
        earth.registry()
    path.write_text('{"versions":{"old": 1, "old": 2}}')
    with pytest.raises(ValueError, match="duplicate"):
        earth.registry()


def test_missing_or_incompatible_preparation_never_reaches_a_scenario(tmp_path, monkeypatch):
    import regenerate_lesson_worlds as regen

    target = tmp_path / "water_lesson.json"
    target.write_text("published")
    raw, settled = b"raw", b"settled"
    entry = {"raw": {"sha256": earth.digest(raw)}, "settled": {"sha256": earth.digest(settled)}}
    pins = {"earth": "trial"}
    monkeypatch.setattr(earth, "registry", lambda: (pins, {"trial": entry}))
    monkeypatch.setattr(earth, "history_bytes", lambda _: b'{"settled":false}')

    def fake_save(save, cache):
        path = cache / save["sha256"]
        path.write_bytes(raw if save == entry["raw"] else settled)
        return path

    monkeypatch.setattr(earth, "cached", fake_save)
    with pytest.raises(ValueError, match="wrong settlement"):
        regen.regenerate(["earth"], tmp_path, tmp_path, tmp_path, tmp_path,
                         lambda *_: pytest.fail("ran a scenario"), public_dir=tmp_path)
    assert target.read_text() == "published"
