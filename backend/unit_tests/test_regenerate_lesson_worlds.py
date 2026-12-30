"""`bin/debug/regenerate_lesson_worlds.py` (#1220): it must cover every stored lesson world, in an order that leaves
the repository unchanged when a step fails. The engine steps themselves are replaced by a fake."""

import json
from pathlib import Path
import sys

import pytest

from app import lesson_params, lesson_water

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "bin" / "debug"))
import regenerate_lesson_worlds as regen  # noqa: E402


def _script(command):
    return next(Path(part).name for part in command if part.endswith((".py", ".ts")))


def _fake_melting_step(command):
    flag = command[2]
    if flag == "--make-world":
        Path(command[3]).write_text("new")
    elif flag == "--build":
        Path(command[command.index("--dataset") + 1]).write_text("new")
        pictures = Path(command[command.index("--picture-dir") + 1])
        pictures.mkdir(parents=True, exist_ok=True)
        (pictures / "planet-new.jpg").write_text("new")


def _fake_run(calls, fail_at=None):
    def run(command, cwd):
        calls.append(command)
        if fail_at is not None and len(calls) == fail_at:
            raise RuntimeError("step failed")
        # Every step writes what its command names.
        if _script(command) == "build_melting_lesson.py":
            _fake_melting_step(command)
            return
        if _script(command) == "regenerate_lesson_worlds.py":
            Path(command[-1]).write_text("new")
        for flag in ("--out", "--history"):
            if flag in command:
                Path(command[command.index(flag) + 1]).write_text("new")

    return run


def test_it_covers_every_stored_lesson_world():
    assert set(regen.SETTLED_SAVES) == set(lesson_params.WATER_PLANETS)
    assert set(lesson_water.PLANET_FILES) == set(lesson_params.WATER_PLANETS)
    # The sea-level lesson's save is the one the Earth steps build.
    assert set(lesson_params.LESSON_SAVE_FILES) == {"sea-level"}
    assert regen.source_save("earth") == lesson_params.LESSON_SAVE_FILES["sea-level"]
    assert lesson_params.LESSON_SAVE_FILES["sea-level"] in regen.kept_saves(["earth"])


def test_each_planet_is_built_settled_then_measured():
    commands = regen.plan(["earth", "made_up"], Path("cache"), Path("work"))
    assert [_script(command) for command in commands] == [
        "build_earth_save.py", "settle_water_world.py", "build_water_lesson.py",
        "regenerate_lesson_worlds.py", "settle_water_world.py", "build_water_lesson.py",
    ]
    for built, settled, measured in (commands[:3], commands[3:]):
        source = built[built.index("--out") + 1] if "--out" in built else built[-1]
        assert settled[settled.index("--save") + 1] == source
        assert measured[measured.index("--save") + 1] == settled[settled.index("--out") + 1]


def test_nothing_is_replaced_unless_every_build_passed(tmp_path):
    work, data, saves = tmp_path / "work", tmp_path / "data", tmp_path / "saves"
    work.mkdir(), data.mkdir(), saves.mkdir()
    old_files = [data / name for name in lesson_water.PLANET_FILES.values()]
    old_files += [saves / name for name in regen.kept_saves(["earth", "made_up"])]
    for path in old_files:
        path.write_text("old")

    with pytest.raises(RuntimeError):
        regen.regenerate(["earth", "made_up"], saves, tmp_path, work, data, _fake_run([], fail_at=6))
    assert {path.read_text() for path in old_files} == {"old"}

    calls = []
    regen.regenerate(["made_up"], saves, tmp_path, work, data, _fake_run(calls))
    assert (data / lesson_water.PLANET_FILES["made_up"]).read_text() == "new"
    assert (saves / regen.SETTLED_SAVES["made_up"]).read_text() == "new"
    assert (data / lesson_water.PLANET_FILES["earth"]).read_text() == "old"
    assert (saves / regen.SETTLED_SAVES["earth"]).read_text() == "old"
    assert _script(calls[-1]) == "render_water_planets.ts", "the pictures are repainted from the new datasets"


def test_follow_up_names_the_saves_to_keep():
    text = regen.follow_up(["earth"], Path("saves"))
    assert "earth-etopo2022.bloom" in text and "earth-etopo2022-settled.bloom" in text
    assert "made-up" not in text
    assert "npm run test:lessons" in regen.follow_up(["ice-sea"], Path("saves"))


def _melting_tree(tmp_path):
    work, data, saves, public = (tmp_path / name for name in ("work", "data", "saves", "public"))
    for path in (work, data, saves, public / "melting-lesson"):
        path.mkdir(parents=True)
    old = [data / "melting_lesson.json", saves / regen.MELTING_SAVE, public / "melting-lesson" / "planet-old.jpg"]
    for path in old:
        path.write_text("old")
    return work, data, saves, public, old


def test_the_melting_lesson_is_built_checked_against_the_approval_and_installed(tmp_path):
    work, data, saves, public, old = _melting_tree(tmp_path)
    calls = []
    regen.regenerate(["melting"], saves, tmp_path, work, data, _fake_run(calls), public_dir=public)
    assert [c[2] for c in calls] == ["--make-world", "--build", "--verify"], "no water step and no repaint"
    assert calls[-1][calls[-1].index("--approved") + 1] == str(regen.MELTING_APPROVED)
    assert (data / "melting_lesson.json").read_text() == "new"
    assert (saves / regen.MELTING_SAVE).read_text() == "new"
    assert [p.name for p in (public / "melting-lesson").iterdir()] == ["planet-new.jpg"]


def test_a_failed_last_melting_step_leaves_the_old_files(tmp_path):
    work, data, saves, public, old = _melting_tree(tmp_path)
    with pytest.raises(RuntimeError):
        regen.regenerate(["melting"], saves, tmp_path, work, data, _fake_run([], fail_at=3), public_dir=public)
    assert [path.read_text() for path in old] == ["old", "old", "old"]


@pytest.mark.parametrize("failing", ["melting-lesson.bloom", "planet-new.jpg", "melting_lesson.json"])
def test_a_failed_install_keeps_every_old_melting_file(tmp_path, monkeypatch, failing):
    work, data, saves, public, old = _melting_tree(tmp_path)
    real = regen.shutil.copyfile

    def copy(source, destination):
        if Path(source).name == failing:
            raise OSError("disk full")
        return real(source, destination)

    monkeypatch.setattr(regen.shutil, "copyfile", copy)
    with pytest.raises(OSError):
        regen.regenerate(["melting"], saves, tmp_path, work, data, _fake_run([]), public_dir=public)
    assert [path.read_text() for path in old] == ["old", "old", "old"]
    left = sorted(p.name for folder in (data, saves, public / "melting-lesson") for p in folder.iterdir())
    assert left == sorted(path.name for path in old)


@pytest.mark.parametrize("fail", [False, True])
def test_installing_leaves_files_it_did_not_make(tmp_path, monkeypatch, fail):
    work, data, saves, public, old = _melting_tree(tmp_path)
    theirs = [saves / f"{regen.MELTING_SAVE}.old", data / "melting_lesson.json.new"]
    for path in theirs:
        path.write_text("theirs")
    if fail:
        def copy(source, destination):
            raise OSError("disk full")

        monkeypatch.setattr(regen.shutil, "copyfile", copy)
        with pytest.raises(OSError):
            regen.regenerate(["melting"], saves, tmp_path, work, data, _fake_run([]), public_dir=public)
    else:
        regen.regenerate(["melting"], saves, tmp_path, work, data, _fake_run([]), public_dir=public)
    assert [path.read_text() for path in theirs] == ["theirs", "theirs"]
    assert not list(tmp_path.rglob("*.install"))


def test_melting_needs_a_public_directory_and_builds_first(tmp_path):
    with pytest.raises(ValueError, match="public_dir"):
        regen.regenerate(["melting"], tmp_path, tmp_path, tmp_path, tmp_path, _fake_run([]))
    assert regen.TARGETS == ("melting", "earth", "made_up", "ice-sea")
    everything = regen.plan(list(regen.TARGETS), tmp_path, tmp_path)
    assert [_script(command) for command in everything[:3]] == ["build_melting_lesson.py"] * 3
    assert len(everything) == 10
    scripts = [_script(command) for command in everything]
    assert scripts.count("build_earth_save.py") == scripts.count("build_ice_sea_lesson.py") == 1
    assert everything[5][everything[5].index("--save") + 1] == everything[6][everything[6].index("--save") + 1]
    assert "test_lesson_melting.py" in regen.follow_up(["melting"], tmp_path)
    assert "test_lesson_water" not in regen.follow_up(["melting"], tmp_path)


def test_ice_sea_isolated_refresh_rolls_back_on_install_failure(tmp_path, monkeypatch):
    work, saves, data = (tmp_path / item for item in ("work", "saves", "data"))
    for directory in (work, saves / "ice-sea", data):
        directory.mkdir(parents=True)
    raw = regen.source_save("earth")
    dataset = data / "ice_sea_lesson.json"
    shared = saves / raw
    for path in (shared, saves / "ice-sea" / raw, dataset):
        path.write_text("old")
    replace = Path.replace

    def fail_last(path, target):
        if target == dataset and path.read_text() == "new":
            raise OSError("dataset installation failed")
        return replace(path, target)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "replace", fail_last)
        with pytest.raises(OSError, match="installation"):
            regen.regenerate(["ice-sea"], saves, tmp_path, work, data, _fake_run([]))
    assert dataset.read_text() == (saves / "ice-sea" / raw).read_text() == "old"
    calls = []
    regen.regenerate(["ice-sea"], saves, tmp_path, work, data, _fake_run(calls))
    assert [_script(c) for c in calls] == ["build_earth_save.py", "settle_water_world.py", "build_ice_sea_lesson.py"]
    assert dataset.read_text() == (saves / "ice-sea" / regen.EARTH_HISTORY).read_text() == "new"
    assert shared.read_text() == "old"

def test_previous_earth_cannot_be_recertified_after_a_preparation_change(tmp_path, monkeypatch):
    import build_ice_sea_lesson as builder

    work = tmp_path / "work"
    work.mkdir()
    raw, saved, history = [work / name for name in (regen.source_save("earth"), regen.SETTLED_SAVES["earth"], regen.EARTH_HISTORY)]
    stamp = "a" * 64
    monkeypatch.setattr(regen.lesson_ice_sea, "engine_input_fingerprint", lambda root: stamp)

    def run(command, cwd):
        if _script(command) == "build_ice_sea_lesson.py":
            return
        _fake_run([])(command, cwd)
        if _script(command) == "settle_water_world.py":
            history.write_text("{}")

    regen._build_steps(["ice-sea"], tmp_path, work, run)
    record = json.loads((work / regen.ICE_INPUTS).read_bytes())
    assert record["engine_input"] == stamp
    assert set(record["sha256"]) == {raw.name, saved.name, history.name}
    stamp = "b" * 64
    with pytest.raises(ValueError, match="stale"):
        builder.build(raw, saved, history)
    stamp = "a" * 64
    raw.write_bytes(b"different")
    with pytest.raises(ValueError, match="mismatched"):
        builder.build(raw, saved, history)
