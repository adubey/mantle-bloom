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
    versions = {v: {"raw": {"sha256": raw, "object": raw}, "settled": {"sha256": v, "object": v}} for v in (a, b)}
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
    entry = {"raw": {"sha256": earth.digest(raw), "object": "raw"}, "settled": {"sha256": earth.digest(settled), "object": "settled"}}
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


def test_water_rejects_wrong_save_before_build_and_before_stamping(tmp_path, monkeypatch):
    import build_water_lesson as water

    version = earth.registry()[0]["earth"]
    path = tmp_path / earth.SETTLED
    path.write_bytes(b"another planet")
    monkeypatch.setattr(sys, "argv", ["builder", "--build", "--planet", "earth", "--earth-version", version,
                                      "--save", str(path), "--out", str(tmp_path / "data.json")])
    monkeypatch.setattr(water, "build", lambda *_: pytest.fail("started water build"))
    with pytest.raises(ValueError, match="wrong settled Earth"):
        water.main()
    data = {"source": {"sha256": earth.digest(path.read_bytes())}}
    with pytest.raises(ValueError, match="wrong settled Earth"):
        water._bind_earth(data, version)


@pytest.mark.parametrize("wrong_history", [True, False])
def test_ice_rejects_mixed_inputs_before_loading(tmp_path, monkeypatch, wrong_history):
    import build_ice_sea_lesson as ice

    pins, versions = earth.registry()
    version = pins["ice-sea"]
    raw, settled, history = (tmp_path / name for name in (earth.RAW, earth.SETTLED, earth.HISTORY))
    history.write_bytes(earth.history_bytes(versions[version]) + (b" " if wrong_history else b""))
    raw.write_bytes(b"other raw")
    settled.write_bytes(b"other settlement")
    monkeypatch.setattr(ice.persistence, "load_world_bytes", lambda *_: pytest.fail("loaded unverified world"))
    with pytest.raises(ValueError, match="mismatched Earth history" if wrong_history else "checksums"):
        ice.build(raw, settled, history, version)


def test_prepare_registers_reusable_files_without_changing_pins(tmp_path, monkeypatch):
    import subprocess

    import build_earth_save as builder

    original = earth.MANIFEST.read_bytes()
    raw, settled = _save(), _save() + b"settled"
    pins, existing = earth.registry()
    report = dict(json.loads(earth.history_bytes(existing[pins["earth"]])),
                  source_sha256=earth.digest(raw), settled_sha256=earth.digest(settled))

    def generate(command, *, check):
        assert check
        out = command[command.index("--out") + 1]
        if command[1].name == "build_earth_save.py":
            for url in (builder.ETOPO_BED_URL, builder.ETOPO_SURFACE_URL):
                (command[command.index("--cache-dir") + 1] / Path(url).name).write_bytes(b"grid")
            out.write_bytes(raw)
        else:
            assert command[1].name == "settle_water_world.py"
            assert command[command.index("--save") + 1].read_bytes() == raw
            command[command.index("--history") + 1].write_text(json.dumps(report))
            out.write_bytes(settled)

    monkeypatch.setattr(subprocess, "check_output", lambda *a, **kw: "1" * 40)
    monkeypatch.setattr(subprocess, "run", generate)
    earth.prepare(tmp_path)
    assert earth.MANIFEST.read_bytes() == original
    versions = json.loads((tmp_path / "registration.json").read_bytes())
    version, = versions
    monkeypatch.setattr(earth, "MANIFEST", tmp_path / "manifest.json")
    earth.MANIFEST.write_text(json.dumps({"pins": dict.fromkeys(earth.TARGETS, version), "versions": versions}))
    entry = earth.registry()[1][version]
    monkeypatch.setattr(earth, "_download", lambda *_: pytest.fail("missing proposed object"))
    assert earth.cached(entry["raw"], tmp_path).read_bytes() == raw
    assert earth.cached(entry["settled"], tmp_path).read_bytes() == settled
    monkeypatch.setattr(earth, "HISTORIES", tmp_path)
    (tmp_path / earth.HISTORY).rename(tmp_path / (entry["settled"]["sha256"][:12] + ".json"))
    assert json.loads(earth.history_bytes(entry)) == report


def test_prefetch_caches_each_raw_name_for_an_offline_sea_level_build(tmp_path, monkeypatch):
    import build_ice_sea_lesson as ice
    import regenerate_lesson_worlds as regen

    payload = _save()

    def item(name):
        return {"sha256": earth.digest(payload), "object": name}

    pins = {"earth": "water", "ice-sea": "water", "sea-level": "sea"}
    versions = {"water": {"raw": item("a.bloom"), "settled": item("b.bloom")}, "sea": {"raw": item("c.bloom")}}
    monkeypatch.setattr(earth, "registry", lambda: (pins, versions))
    monkeypatch.setattr(earth, "history_bytes", lambda _: b"{}")
    monkeypatch.setattr(ice, "check_history", lambda *_: None)
    monkeypatch.setattr(earth, "_download", lambda name, folder: (folder / name).write_bytes(payload))
    cache, saves = tmp_path / "cache", tmp_path / "saves"
    regen.regenerate(regen.TARGETS, saves, cache, tmp_path, tmp_path, pytest.fail, fetch_only=True)
    monkeypatch.setattr(earth, "_download", lambda *_: pytest.fail("offline"))
    monkeypatch.setattr(ice.persistence, "load_world_bytes", lambda data: None)
    work = tmp_path / "other"
    work.mkdir()
    regen.regenerate(["sea-level"], saves, cache, work, tmp_path, pytest.fail)
    assert (saves / "sea-level" / "sea" / earth.RAW).read_bytes() == payload


def test_unloadable_raw_earth_does_not_replace_sea_level_save(tmp_path, monkeypatch):
    import regenerate_lesson_worlds as regen
    from app import persistence

    payload = _save()
    name = "unloadable.bloom"
    entry = {"raw": {"object": name, "sha256": earth.digest(payload)}}
    monkeypatch.setattr(earth, "registry", lambda: ({"sea-level": "version"}, {"version": entry}))
    (tmp_path / name).write_bytes(payload)
    old = tmp_path / "sea-level" / "version" / earth.RAW
    old.parent.mkdir(parents=True)
    old.write_bytes(b"published")

    def reject(data):
        assert data == payload
        raise ValueError("unsupported surface version")

    monkeypatch.setattr(persistence, "load_world_bytes", reject)
    with pytest.raises(ValueError, match="unsupported surface version"):
        regen.regenerate(["sea-level"], tmp_path, tmp_path, tmp_path, tmp_path, pytest.fail)
    assert old.read_bytes() == b"published"
