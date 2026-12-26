"""Only unambiguous comment edits may skip offline verification (#1335)."""

import pytest

from app import lesson_dataset, lesson_melting, lesson_water


def _digest(path, text):
    path.write_text(text)
    return lesson_dataset.engine_input_fingerprint(path.parent, [path.name])


def test_ordinary_comments_do_not_change_the_digest(tmp_path):
    py = tmp_path / "world.py"
    rust = tmp_path / "ocean.rs"
    assert _digest(py, "def f():\n    # Calculate a value\n    return 1\n") == _digest(py, "def f():\n    return 1\n")
    assert _digest(rust, "fn f() {}\n") == _digest(rust, "fn f() {}\n\n// Documentation only\n")


@pytest.mark.parametrize("suffix,before,after", [
    ("py", "s = '''\n# old\n'''", "s = '''\n# new\n'''"),
    ("py", "# coding: utf-8\nx = 1", "# coding: latin-1\nx = 1"),
    ("py", "x = 1\n", "x = 1\n# type: ignore\n"),
    ("py", "x = (\n1)", "x = (\n# keep\n1)"),
    ("py", "x = 1", "x = 2"),
    ("py", "x = 1\n", "x = 1\n# comment\rx = 2\n"),
    ("py", "# one\n# two\n# coding: latin-1\ns = 'é'", "# two\n# coding: latin-1\ns = 'é'"),
    ("py", "x = 1 + \\\n2", "x = 1 + \\\n# continuation\n2"),
    ("rs", "/*\n// */ fn one() {}\n", "/*\n// */ fn two() {}\n"),
    ("rs", "fn f() {}\n", "fn f() {}\n/// documentation\n"),
    ("rs", "fn f() {}\n", "fn f() {}\n#[cfg(test)]\n"),
    ("rs", 'r#"\n// old\n"#', 'r#"\n// new\n"#'),
    ("rs", "fn f() {}\n", "fn f() {}\n// comment\nfn other() {}\n"),
])
def test_uncertain_or_meaningful_changes_still_count(tmp_path, suffix, before, after):
    path = tmp_path / f"input.{suffix}"
    assert _digest(path, before) != _digest(path, after)


def test_verification_is_for_one_original_build_save_content_and_engine_only():
    earth = lesson_water.load()
    current = "1" * 64
    stamps = earth["fingerprints"]
    stamps["verified"] = record = lesson_dataset.verification_record(earth, current)
    assert lesson_dataset.is_current(earth, current)
    assert not lesson_dataset.is_current(earth, "2" * 64)
    for key in record:
        stamps["verified"] = {k: v for k, v in record.items() if k != key}
        assert not lesson_dataset.is_current(earth, current)
    for other in (lesson_water.load(lesson_water.planet_path("made_up")), lesson_melting.load()):
        other["fingerprints"]["verified"] = record
        assert not lesson_dataset.is_current(other, current)
    stamps["verified"] = record
    stamps["engine_input"] = "0" * 64
    assert not lesson_dataset.is_current(earth, current)


@pytest.mark.parametrize("filename,affected", [
    ("reservoirs.py", {"water"}),
    ("lesson_melting_sections.py", {"melting"}),
    ("world.py", {"water", "melting"}),
])
def test_changes_stale_only_dependent_lessons(tmp_path, monkeypatch, filename, affected):
    # Small manifests keep the test independent of the full checkout's size.
    modules = {"water": lesson_water, "melting": lesson_melting}
    files = {"water": "reservoirs.py", "melting": "lesson_melting_sections.py"}
    for name, lesson in modules.items():
        assert f"backend/app/{'hydroclimate/' if name == 'water' else ''}{files[name]}" in lesson.FINGERPRINT_MANIFEST
        assert "backend/app/world.py" in lesson.FINGERPRINT_MANIFEST
        monkeypatch.setattr(lesson, "FINGERPRINT_MANIFEST", ("world.py", files[name]))
        (tmp_path / files[name]).write_text("depth = 1\n")
    (tmp_path / "world.py").write_text("depth = 1\n")
    before = {name: lesson.engine_input_fingerprint(tmp_path) for name, lesson in modules.items()}
    (tmp_path / filename).write_text("depth = 2\n")
    assert {n for n, lesson in modules.items() if lesson.engine_input_fingerprint(tmp_path) != before[n]} == affected
