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


def _fake_run(calls, fail_at=None):
    def run(command, cwd):
        calls.append(command)
        if fail_at is not None and len(calls) == fail_at:
            raise RuntimeError("step failed")
        # Every step writes what its command names.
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
