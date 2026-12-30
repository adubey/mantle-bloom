"""`bin/debug/regenerate_lesson_worlds.py` (#1220): it must cover every stored lesson world, in an order that leaves
the repository unchanged when a step fails. The engine steps themselves are replaced by a fake."""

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
    assert set(regen.SETTLED_SAVES) == set(lesson_params.WATER_PLANETS) == set(lesson_water.PLANET_FILES)
    assert lesson_params.LESSON_SAVE_FILES == {"sea-level": regen.earth.RAW}
    assert set(regen.TARGETS) == {"melting", "earth", "made_up", "ice-sea", "sea-level"}
    assert "npm run test:lessons" in regen.follow_up(["ice-sea"], Path("saves"))


def test_plan_uses_selected_versions_and_stages_only_requested_pictures():
    selected = {"earth": "a", "ice-sea": "b"}
    commands = regen.plan(["earth", "ice-sea", "made_up"], selected, Path("work"))
    assert [_script(command) for command in commands] == [
        "build_ice_sea_lesson.py", "build_water_lesson.py", "render_water_planets.ts",
        "regenerate_lesson_worlds.py", "settle_water_world.py", "build_water_lesson.py", "render_water_planets.ts",
    ]
    ice, water, render, generate, settle, measure, other = commands
    assert Path(ice[ice.index("--save") + 1]).parent == Path("work/b")
    assert Path(water[water.index("--save") + 1]).parent == Path("work/a")
    assert generate[-1] == settle[settle.index("--save") + 1]
    assert settle[settle.index("--out") + 1] == measure[measure.index("--save") + 1]
    assert [cmd[cmd.index("--planet") + 1] for cmd in (render, other)] == ["earth", "made_up"]
    assert render[-1] == str(Path("work/water-lesson"))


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
    everything = regen.plan(list(regen.TARGETS), regen.selection(regen.TARGETS), tmp_path)
    assert [_script(command) for command in everything[:3]] == ["build_melting_lesson.py"] * 3
    assert "test_lesson_melting.py" in regen.follow_up(["melting"], tmp_path)
    assert "test_lesson_water" not in regen.follow_up(["melting"], tmp_path)


def _fake_inputs(selected, cache, work):
    for version in set(selected.values()):
        directory = work / version
        directory.mkdir()
        for name in (regen.earth.RAW, regen.earth.SETTLED, regen.earth.HISTORY):
            (directory / name).write_text("new")


@pytest.mark.parametrize("failure", ["render", "install", None])
def test_selected_picture_and_all_requested_lessons_roll_back_together(tmp_path, monkeypatch, failure):
    work, data, saves, public, old = _melting_tree(tmp_path)
    monkeypatch.setattr(regen.earth, "resolve", _fake_inputs)
    version = regen.selection(["earth"])["earth"]
    source = regen.earth.provenance(version, regen.earth.registry()[1][version])
    monkeypatch.setattr(lesson_water, "load", lambda path, planet: {"source": source})
    (public / "water-lesson").mkdir()
    picture = public / "water-lesson/planet-earth.png"
    other = [public / "water-lesson/planet-made-up.png", data / "ice_sea_lesson.json", saves / regen.earth.RAW]
    dataset = data / lesson_water.PLANET_FILES["earth"]
    for path in [dataset, picture, *other]:
        path.write_text("old")
    fake = _fake_run([])

    def run(command, cwd):
        if _script(command) != "render_water_planets.ts":
            return fake(command, cwd)
        if failure == "render":
            raise OSError("render")
        staged = Path(command[-1])
        staged.mkdir()
        (staged / picture.name).write_text("new")

    original = Path.replace

    def replace(path, target):
        if failure == "install" and target == picture and path.read_text() == "new":
            raise OSError("install")
        return original(path, target)

    monkeypatch.setattr(Path, "replace", replace)
    args = (["melting", "earth"], saves, tmp_path, work, data, run)
    saved = saves / "earth" / version / regen.earth.SETTLED
    if failure:
        with pytest.raises(OSError, match=failure):
            regen.regenerate(*args, public_dir=public)
        assert not saved.exists()
        assert all(path.read_text() == "old" for path in [dataset, picture, *old])
    else:
        regen.regenerate(*args, public_dir=public)
        assert saved.read_text() == picture.read_text() == dataset.read_text() == "new"
    assert all(path.read_text() == "old" for path in other)
    assert not list(tmp_path.rglob("*.install"))


def test_targeted_ice_build_cannot_install_a_different_version(tmp_path, monkeypatch):
    work, data, saves, _, _ = _melting_tree(tmp_path)
    monkeypatch.setattr(regen.earth, "resolve", _fake_inputs)
    monkeypatch.setattr(regen.lesson_ice_sea, "load", lambda path: {"source": {"earth_version": "wrong"}})
    dataset = data / "ice_sea_lesson.json"
    dataset.write_text("old")
    with pytest.raises(ValueError, match="does not match Earth pin"):
        regen.regenerate(["ice-sea"], saves, tmp_path, work, data, _fake_run([]))
    assert dataset.read_text() == "old"
    assert not (saves / "ice-sea").exists()


def test_dry_run_is_offline_and_candidate_needs_a_new_directory(tmp_path, monkeypatch):
    version = regen.selection(["earth"])["earth"]
    argv = ["regen", "--only", "earth", "--candidate", version, "--out-dir", str(tmp_path)]
    monkeypatch.setattr(sys, "argv", [*argv, "--dry-run"])
    monkeypatch.setattr(regen.earth, "resolve", lambda *args: pytest.fail("resolved during dry run"))
    monkeypatch.setattr(regen, "_dirty", lambda: False)
    assert regen.main() == 0 and not list(tmp_path.iterdir())
    monkeypatch.setattr(sys, "argv", argv)
    with pytest.raises(FileExistsError):
        regen.main()
    monkeypatch.setattr(sys, "argv", argv[:-2])
    with pytest.raises(SystemExit):
        regen.main()
