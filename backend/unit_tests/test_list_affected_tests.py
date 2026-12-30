"""Tests for bin/list_affected_tests.py's import-graph and git-diff logic -- see its
docstring for what "affected" means. Runs the real script as a subprocess against a
throwaway git repo shaped like backend/app + backend/unit_tests, since the script's
REPO_ROOT/APP_DIR/etc. are derived from its own file location and its diffing needs a real
git repo -- there's no meaningful way to unit-test that in-process."""

from __future__ import annotations

import importlib.util
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "bin" / "list_affected_tests.py"


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=repo, check=True, capture_output=True, text=True
    ).stdout


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)


@pytest.fixture
def fake_repo(tmp_path) -> Path:
    """backend/app/{a,b,c}.py chained a <- b <- c (c imports b, b imports a), each with its
    own backend/unit_tests/test_*.py importing only its own module, committed on `main`."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "symbolic-ref", "HEAD", "refs/heads/main")  # git init -b needs git 2.28+
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test")

    _write(repo / "backend/app/__init__.py", "")
    _write(repo / "backend/app/a.py", "VALUE = 1\n")
    _write(repo / "backend/app/b.py", "from . import a\nVALUE = a.VALUE + 1\n")
    _write(repo / "backend/app/c.py", "from .b import VALUE as b_value\nVALUE = b_value + 1\n")
    _write(repo / "backend/unit_tests/__init__.py", "")
    _write(repo / "backend/unit_tests/test_a.py", "from app import a\n\n\ndef test_a():\n    assert a.VALUE == 1\n")
    _write(repo / "backend/unit_tests/test_b.py", "from app.b import VALUE\n\n\ndef test_b():\n    assert VALUE == 2\n")
    _write(repo / "backend/unit_tests/test_c.py", "from app import c\n\n\ndef test_c():\n    assert c.VALUE == 3\n")

    script_dest = repo / "bin" / "list_affected_tests.py"
    script_dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(SCRIPT, script_dest)

    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "initial")
    return repo


def _run(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(repo / "bin" / "list_affected_tests.py"), *args],
        cwd=repo,
        capture_output=True,
        text=True,
    )


def _affected(result: subprocess.CompletedProcess) -> set[str]:
    assert result.returncode == 0, result.stderr
    return {line for line in result.stdout.splitlines() if line.strip()}


def _load_selector():
    spec = importlib.util.spec_from_file_location("list_affected_tests_real", SCRIPT)
    selector = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(selector)
    return selector


def test_no_changes_reports_nothing(fake_repo):
    result = _run(fake_repo)
    assert _affected(result) == set()
    assert "no changes" in result.stderr


def test_leaf_module_change_affects_only_its_own_test(fake_repo):
    (fake_repo / "backend/app/c.py").write_text("from .b import VALUE as b_value\nVALUE = b_value + 100\n")
    assert _affected(_run(fake_repo)) == {"unit_tests/test_c.py"}


def test_change_propagates_to_transitive_importers(fake_repo):
    # a is imported by b, b by c -- a change to a should reach every test in the chain
    (fake_repo / "backend/app/a.py").write_text("VALUE = 999\n")
    assert _affected(_run(fake_repo)) == {
        "unit_tests/test_a.py",
        "unit_tests/test_b.py",
        "unit_tests/test_c.py",
    }


def test_changed_test_file_itself_is_affected(fake_repo):
    (fake_repo / "backend/unit_tests/test_b.py").write_text(
        "from app.b import VALUE\n\n\ndef test_b():\n    assert VALUE == 2\n\n\ndef test_b_extra():\n    pass\n"
    )
    assert _affected(_run(fake_repo)) == {"unit_tests/test_b.py"}


def test_uncommitted_changes_are_picked_up(fake_repo):
    (fake_repo / "backend/app/c.py").write_text("from .b import VALUE as b_value\nVALUE = b_value + 5\n")
    assert _affected(_run(fake_repo)) == {"unit_tests/test_c.py"}


def test_new_leaf_module_with_no_importers_affects_nothing(fake_repo):
    # nothing imports it yet, so nothing currently exercises it -- correctly, not a fallback
    _write(fake_repo / "backend/app/new_module.py", "VALUE = 1\n")
    assert _affected(_run(fake_repo)) == set()


def test_new_module_wired_into_an_existing_one_affects_its_importers(fake_repo):
    _write(fake_repo / "backend/app/new_module.py", "VALUE = 1\n")
    (fake_repo / "backend/app/a.py").write_text("from . import new_module\nVALUE = new_module.VALUE\n")
    assert _affected(_run(fake_repo)) == {
        "unit_tests/test_a.py",
        "unit_tests/test_b.py",
        "unit_tests/test_c.py",
    }


def test_changed_app_init_falls_back_to_full_suite(fake_repo):
    (fake_repo / "backend/app/__init__.py").write_text("# no longer empty\n")
    assert _affected(_run(fake_repo)) == {
        "unit_tests/test_a.py",
        "unit_tests/test_b.py",
        "unit_tests/test_c.py",
    }


def test_syntax_error_in_app_module_falls_back_to_full_suite(fake_repo):
    (fake_repo / "backend/app/a.py").write_text("def broken(:\n")
    assert _affected(_run(fake_repo)) == {
        "unit_tests/test_a.py",
        "unit_tests/test_b.py",
        "unit_tests/test_c.py",
    }


def test_deleted_module_still_propagates_to_a_stale_importer(fake_repo):
    # b.py still says `from . import a` even though a.py is gone -- a real bug (b will
    # ImportError), but that's exactly when running b's test matters most
    (fake_repo / "backend/app/a.py").unlink()
    assert _affected(_run(fake_repo)) == {
        "unit_tests/test_a.py",
        "unit_tests/test_b.py",
        "unit_tests/test_c.py",
    }


def test_deleted_test_file_is_not_listed(fake_repo):
    (fake_repo / "backend/unit_tests/test_c.py").unlink()
    assert _affected(_run(fake_repo)) == set()


def test_absolute_self_import_inside_app_is_tracked(fake_repo):
    # a couple of real app/ files import absolutely rather than relatively, e.g. desktop.py's
    # `from app.main import app` -- that must count as a dependency edge just like `from . import`
    _write(fake_repo / "backend/app/d.py", "from app.a import VALUE\n")
    _write(
        fake_repo / "backend/unit_tests/test_d.py",
        "from app import d\n\n\ndef test_d():\n    assert d.VALUE == 1\n",
    )
    _git(fake_repo, "add", "-A")
    _git(fake_repo, "commit", "-q", "-m", "add d")

    (fake_repo / "backend/app/a.py").write_text("VALUE = 2\n")
    assert _affected(_run(fake_repo)) == {
        "unit_tests/test_a.py",
        "unit_tests/test_b.py",
        "unit_tests/test_c.py",
        "unit_tests/test_d.py",
    }


def test_change_under_app_subdirectory_falls_back_to_full_suite(fake_repo):
    # e.g. the real backend/app/data/major_plates.json that real_plates.py reads -- not a
    # top-level app/*.py module, so it can't be mapped and must not be silently dropped
    _write(fake_repo / "backend/app/data/plates.json", "{}\n")
    assert _affected(_run(fake_repo)) == {
        "unit_tests/test_a.py",
        "unit_tests/test_b.py",
        "unit_tests/test_c.py",
    }


_ALL = {"unit_tests/test_a.py", "unit_tests/test_b.py", "unit_tests/test_c.py"}


def _add_readers(repo: Path, **sources: str) -> None:
    """Appends to fake_repo's modules and commits, so only the data file is left to change."""
    for module, source in sources.items():
        path = repo / f"backend/app/{module}.py"
        path.write_text(path.read_text() + source)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "add readers")


def _change_data(repo: Path) -> set[str]:
    _write(repo / "backend/app/data/plates.json", "{}\n")
    return _affected(_run(repo))


@pytest.mark.parametrize("literal", ['"plates.json"', '"data/plates.json"'])
def test_data_file_selects_its_readers_tests_and_their_importers(fake_repo, literal):
    _add_readers(fake_repo, b=f"PATH = {literal}\n")
    assert _change_data(fake_repo) == {"unit_tests/test_b.py", "unit_tests/test_c.py"}


def test_data_file_read_by_two_modules_selects_both(fake_repo):
    _write(fake_repo / "backend/app/d.py", "")
    _write(fake_repo / "backend/unit_tests/test_d.py", "from app import d\n")
    _add_readers(fake_repo, c='PATH = "plates.json"\n', d='PATH = "plates.json"\n')
    assert _change_data(fake_repo) == {"unit_tests/test_c.py", "unit_tests/test_d.py"}


def test_test_file_naming_a_data_file_is_selected(fake_repo):
    _write(fake_repo / "backend/unit_tests/test_raw.py", 'PATH = "app/data/plates.json"\n')
    _add_readers(fake_repo, c='PATH = "plates.json"\n')
    assert _change_data(fake_repo) == {"unit_tests/test_c.py", "unit_tests/test_raw.py"}


def test_data_file_only_mentioned_in_prose_falls_back(fake_repo):
    # the real reader may build the name at run time, so a mention must not stand in for it
    _add_readers(fake_repo, c='def f():\n    """plates.json"""\n    # "plates.json"\n')
    assert _change_data(fake_repo) == _ALL


@pytest.mark.parametrize(
    ("path", "content"),
    [
        ("backend/app/__init__.py", 'PATH = "plates.json"\n'),
        ("backend/unit_tests/fixtures.py", 'PATH = "plates.json"\n'),
        ("backend/rust/src/ice.rs", 'include_str!("../../app/data/plates.json");\n'),
    ],
)
def test_data_file_named_by_something_untraceable_falls_back(fake_repo, path, content):
    _write(fake_repo / path, content)
    _add_readers(fake_repo, c='PATH = "plates.json"\n')
    assert _change_data(fake_repo) == _ALL


def test_resolved_data_file_does_not_hide_an_unresolvable_one(fake_repo):
    _add_readers(fake_repo, c='PATH = "plates.json"\n')
    _write(fake_repo / "backend/app/data/unread.json", "{}\n")
    assert _change_data(fake_repo) == _ALL


@pytest.mark.parametrize("committed", [True, False], ids=["committed", "staged"])
def test_renamed_data_file_still_selects_the_old_names_readers(fake_repo, committed):
    _write(fake_repo / "backend/app/data/old.json", '{"plates": 16}\n')
    _write(fake_repo / "backend/app/d.py", 'PATH = "old.json"\n')
    _write(fake_repo / "backend/unit_tests/test_d.py", "from app import d\n")
    _add_readers(fake_repo, c='PATH = "old.json"\n')
    base = _git(fake_repo, "rev-parse", "HEAD").strip()
    _git(fake_repo, "mv", "backend/app/data/old.json", "backend/app/data/new.json")
    (fake_repo / "backend/app/c.py").write_text('PATH = "new.json"\n')
    _git(fake_repo, "add", "-A")
    if committed:
        _git(fake_repo, "commit", "-q", "-m", "rename")
    assert _affected(_run(fake_repo, "--base", base)) == {"unit_tests/test_c.py", "unit_tests/test_d.py"}


def test_every_data_file_has_a_reader():
    """A data file the selector can't trace runs the whole suite on every push that touches it.
    A failure means no app module names the file, or a unit_tests/ helper, a Rust source or a
    package __init__.py does (see data_readers)."""
    selector = _load_selector()
    app_files = sorted(selector.APP_DIR.rglob("*.py"))
    test_files = sorted(selector.TESTS_DIR.glob("test_*.py"))
    # tracked files only: a stray .DS_Store is nobody's data
    data = [REPO_ROOT / line for line in _git(REPO_ROOT, "ls-files", "backend/app/data").splitlines()]
    assert data
    assert [f.name for f in data if not selector.data_readers(f, app_files, test_files)] == []


def test_base_override(fake_repo):
    (fake_repo / "backend/app/a.py").write_text("VALUE = 2\n")
    _git(fake_repo, "add", "-A")
    _git(fake_repo, "commit", "-q", "-m", "bump a")
    previous = _git(fake_repo, "rev-parse", "HEAD~1").strip()

    # default base (main, == HEAD) sees no changes: the bump is already committed on main
    assert _affected(_run(fake_repo)) == set()
    # explicitly diffing against the commit before it surfaces the whole downstream
    assert _affected(_run(fake_repo, "--base", previous)) == {
        "unit_tests/test_a.py",
        "unit_tests/test_b.py",
        "unit_tests/test_c.py",
    }


def _add_subpackage(repo: Path) -> None:
    # app/pkg/d.py reaches up a level for a (`from .. import a`), like app/hydroclimate/*.py
    # importing app/geometry.py; test_d imports it absolutely through the package
    _write(repo / "backend/app/pkg/__init__.py", "")
    _write(repo / "backend/app/pkg/d.py", "from .. import a\nVALUE = a.VALUE\n")
    _write(repo / "backend/app/pkg/e.py", "from .d import VALUE\n")
    _write(
        repo / "backend/unit_tests/test_d.py",
        "from app.pkg import d\n\n\ndef test_d():\n    assert d.VALUE == 1\n",
    )
    _write(
        repo / "backend/unit_tests/test_e.py",
        "from app.pkg.e import VALUE\n\n\ndef test_e():\n    assert VALUE == 1\n",
    )
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "add pkg")


def test_change_propagates_into_a_subpackage(fake_repo):
    # #329 moved the climate modules into app/hydroclimate/; a change to a top-level module
    # they import must still reach their tests
    _add_subpackage(fake_repo)
    (fake_repo / "backend/app/a.py").write_text("VALUE = 2\n")
    assert _affected(_run(fake_repo)) == {
        "unit_tests/test_a.py",
        "unit_tests/test_b.py",
        "unit_tests/test_c.py",
        "unit_tests/test_d.py",
        "unit_tests/test_e.py",
    }


def test_subpackage_module_change_is_mapped_not_a_full_suite_fallback(fake_repo):
    _add_subpackage(fake_repo)
    (fake_repo / "backend/app/pkg/d.py").write_text("from .. import a\nVALUE = a.VALUE * 1\n")
    assert _affected(_run(fake_repo)) == {"unit_tests/test_d.py", "unit_tests/test_e.py"}


def test_changed_subpackage_init_falls_back_to_full_suite(fake_repo):
    _add_subpackage(fake_repo)
    (fake_repo / "backend/app/pkg/__init__.py").write_text("X = 1\n")
    assert len(_affected(_run(fake_repo))) == 5


def test_changed_dependency_pins_fall_back_to_full_suite(fake_repo):
    # a numpy/scipy/numba bump can change any test's outcome without touching an import
    _write(fake_repo / "backend/constraints.txt", "numpy==9.9\n")
    assert _affected(_run(fake_repo)) == {
        "unit_tests/test_a.py",
        "unit_tests/test_b.py",
        "unit_tests/test_c.py",
    }


def test_changed_script_affects_its_own_test(fake_repo):
    # test_list_affected_tests.py runs the script as a subprocess, so no import edge links them
    _write(fake_repo / "backend/unit_tests/test_list_affected_tests.py", "def test_x():\n    pass\n")
    _git(fake_repo, "add", "-A")
    _git(fake_repo, "commit", "-q", "-m", "add script test")
    script = fake_repo / "bin" / "list_affected_tests.py"
    script.write_text(script.read_text() + "\n# tweak\n")
    assert _affected(_run(fake_repo)) == {"unit_tests/test_list_affected_tests.py"}


@pytest.fixture
def rust_repo(fake_repo) -> Path:
    """fake_repo plus a crate: ice.rs and lakes.rs each export one function to their own
    bridge, both use shared.rs, and probe.rs is called only by a test."""
    src = fake_repo / "backend/rust/src"
    _write(
        src / "lib.rs",
        "mod ice;\nmod lakes;\nmod probe;\nmod shared;\n"
        "m.add_function(wrap_pyfunction!(ice::step_ice, m)?)?;\n"
        "m.add_function(wrap_pyfunction!(lakes::fill_lakes, m)?)?;\n"
        "m.add_class::<probe::Probe>()?;\n",
    )
    _write(src / "ice.rs", "use crate::shared::Grid;\n")
    _write(src / "lakes.rs", "use crate::{shared::Grid};\n")
    _write(src / "probe.rs", "\n")
    _write(src / "shared.rs", "\n")
    _write(fake_repo / "backend/rust/Cargo.toml", "[package]\n")
    for name, call in (("ice_bridge", "step_ice"), ("lake_bridge", "fill_lakes")):
        _write(fake_repo / f"backend/app/{name}.py", f"import mantle_bloom_rust\nrun = mantle_bloom_rust.{call}\n")
        _write(fake_repo / f"backend/unit_tests/test_{name}.py", f"from app import {name}\n")
    _write(fake_repo / "backend/unit_tests/test_probe.py", "import mantle_bloom_rust\nmantle_bloom_rust.Probe()\n")
    _git(fake_repo, "add", "-A")
    _git(fake_repo, "commit", "-q", "-m", "add crate")
    return fake_repo


_ICE = "unit_tests/test_ice_bridge.py"
_LAKE = "unit_tests/test_lake_bridge.py"
_PROBE = "unit_tests/test_probe.py"


@pytest.mark.parametrize(
    ("changed", "expected"),
    [
        ("src/ice.rs", {_ICE}),
        ("src/lakes.rs", {_LAKE}),
        # used by both ice.rs and lakes.rs
        ("src/shared.rs", {_ICE, _LAKE}),
        # no app caller, only a test that imports the extension itself
        ("src/probe.rs", {_PROBE}),
        # nothing to trace from: every caller
        ("src/lib.rs", {_ICE, _LAKE, _PROBE}),
        ("Cargo.toml", {_ICE, _LAKE, _PROBE}),
        ("src/unregistered.rs", {_ICE, _LAKE, _PROBE}),
    ],
)
def test_rust_change_follows_exports_to_their_callers(rust_repo, changed, expected):
    path = rust_repo / "backend/rust" / changed
    _write(path, (path.read_text() if path.exists() else "") + "// updated\n")
    assert _affected(_run(rust_repo)) == expected


def test_every_native_export_is_traceable():
    """The trace above relies on lib.rs registering each export in a form it parses, and on
    Python naming it. This file mentions mantle_bloom_rust, so a lib.rs edit runs it."""
    selector = _load_selector()

    lib = (selector.RUST_SOURCE / "lib.rs").read_text()
    exports = selector.rust_exports()
    names = {name for module_names in exports.values() for name in module_names}
    # API_VERSION belongs to lib.rs itself, whose edits already select every native caller.
    # SUPPORTS_SPLIT_ICE_CONTRAST is a scalar feature flag exported from lib.rs (#1286).
    lib = lib.replace('m.add("API_VERSION",', '').replace('m.add("SUPPORTS_SPLIT_ICE_CONTRAST",', '')
    assert len(names) == len(re.findall(r"\bm\.add\w*", lib)), "a registration the selector can't parse"
    python = [*selector.APP_DIR.rglob("*.py"), *selector.TESTS_DIR.glob("*.py")]
    text = "\n".join(p.read_text() for p in python if p != Path(__file__).resolve())
    untraceable = {
        module for module, module_names in exports.items()
        if not any(re.search(rf"\b{name}\b", text) for name in module_names)
    }
    assert untraceable == set()


@pytest.mark.parametrize("script,test", [
    ("render_ab_maps.py", "test_render_ab_maps.py"),
    ("build_ice_sea_lesson.py", "test_earth_inputs.py"),
    ("build_melting_lesson.py", "test_lesson_melting.py"),
    ("regenerate_lesson_worlds.py", "test_regenerate_lesson_worlds.py"),
])
def test_a_debug_script_changed_alone_selects_its_test(fake_repo, script, test):
    # Committed first: a new or edited test file is always selected, whatever the script needs.
    _write(fake_repo / "bin" / "debug" / script, "# first\n")
    _write(fake_repo / "backend/unit_tests" / test, "def test_x():\n    pass\n")
    _git(fake_repo, "add", "-A")
    _git(fake_repo, "commit", "-q", "-m", "add debug script")
    _write(fake_repo / "bin" / "debug" / script, "# changed\n")
    assert _affected(_run(fake_repo)) == {f"unit_tests/{test}"}


def test_local_and_type_checking_imports_remain_visible(fake_repo):
    # Function-local and TYPE_CHECKING imports must stay in the static dependency graph (#1341).
    _write(
        fake_repo / "backend/app/b.py",
        "from typing import TYPE_CHECKING\n"
        "if TYPE_CHECKING:\n"
        "    from . import a\n"
        "VALUE = 2\n",
    )
    _write(
        fake_repo / "backend/app/c.py",
        "def load():\n"
        "    from . import b\n"
        "    return b.VALUE\n"
        "VALUE = 3\n",
    )
    _git(fake_repo, "add", "-A")
    _git(fake_repo, "commit", "-q", "-m", "local and type-checking imports")
    _write(fake_repo / "backend/app/a.py", "VALUE = 42\n")
    assert _affected(_run(fake_repo)) == {
        "unit_tests/test_a.py",
        "unit_tests/test_b.py",
        "unit_tests/test_c.py",
    }


# --- bin/check_import_boundaries.py (#1184) -----------------------------------------------------------------

BOUNDARY_SCRIPT = REPO_ROOT / "bin" / "check_import_boundaries.py"


def _command(assignments: str) -> str:
    """A test file that runs `CODE`, built by `assignments`, in a subprocess."""
    return f'import subprocess, sys\n{assignments}\nsubprocess.run([sys.executable, "-c", CODE])\n'


@pytest.fixture
def boundary_repo(fake_repo) -> Path:
    """fake_repo plus the checker and the modules its rules name, importing only as allowed."""
    shutil.copy(BOUNDARY_SCRIPT, fake_repo / "bin" / BOUNDARY_SCRIPT.name)
    app = fake_repo / "backend/app"
    _write(app / "render_image.py", "from . import _render_rust\n")
    _write(app / "_render_rust.py", "def draw():\n    from . import render_image\n")
    _write(app / "map_overlays.py", "from . import render_image\n")
    _write(app / "main.py", "from . import map_overlays\n")
    _write(app / "desktop.py", "def run():\n    from .main import app\n")
    _write(app / "hosted.py", "VALUE = 1\n")
    _write(app / "hosted_worker.py", "VALUE = 1\n")
    _write(app / "sub/__init__.py", "")
    _write(app / "sub/wiring.py", "from .. import hosted as x\n")
    _write(fake_repo / "backend/unit_tests/test_main.py", "from app.main import app\n")
    _write(fake_repo / "backend/unit_tests/test_hosted.py", "from app import hosted\n")
    _write(fake_repo / "backend/unit_tests/test_worker.py",
           '"""from app import hosted"""\n'
           "from app import hosted_worker\n"
           "from app.phase_budget_diagnostics import main  # from app import main\n"
           'NOTE = "the hosted process imports app.main"\n'
           'expected = "from app import hosted"\n'
           'argv = ["python", "-c", "from app import hosted"]\n'
           "def test_other():\n"
           "    import subprocess\n"
           "    code = 'from app import hosted'\n"
           "def test_run():\n"
           "    import subprocess, sys\n"
           "    code = 'print(1)'\n"
           "    subprocess.run([sys.executable, '-c', code])\n"
           "    code = 'from app import hosted'\n"
           "def test_arguments():\n"
           "    import subprocess, sys\n"
           "    subprocess.run([sys.executable, '-c', 'print(1)', '-c', 'from app import hosted'])\n"
           "    subprocess.run([sys.executable, 'script.py', '-c', 'from app import hosted'])\n"
           "    subprocess.run(['echo', '-c', 'from app import hosted'])\n"
           "banned = 'from app import hosted'\n"
           "def test_shadow():\n"
           "    import subprocess, sys\n"
           "    banned = 'pass'\n"
           "    def go():\n"
           "        subprocess.run([sys.executable, '-c', banned])\n")
    return fake_repo


def _check(repo: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(repo / "bin" / BOUNDARY_SCRIPT.name)], cwd=repo, capture_output=True, text=True,
    )


def test_import_boundaries_accept_the_allowed_imports(boundary_repo):
    result = _check(boundary_repo)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(("path", "source", "complaint"), [
    ("app/store.py", "from . import render_image\n", "app module store imports render_image"),
    ("app/store.py", "from app.render_image import (\n    draw,\n)\n", "app module store imports render_image"),
    ("app/store.py", "def f():\n    import app.render_image as renderer\n", "app module store imports render_image"),
    ("app/store.py", "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    from . import render_image\n",
     "app module store imports render_image"),
    ("app/hydroclimate/__init__.py", "from .. import render_image\n", "app module hydroclimate.__init__ imports"),
    ("app/store.py", "from . import _render_rust\n", "app module store imports _render_rust"),
    ("app/store.py", "from . import map_overlays\n", "store reaches render_image through map_overlays"),
    ("unit_tests/test_a.py", "from app import main as web\n", "test_a.py loads app.main"),
    ("unit_tests/test_a.py", "def test_a():\n    from app import hosted\n", "test_a.py loads app.hosted"),
    ("unit_tests/test_a.py", "from app import desktop\n", "test_a.py loads app.main through desktop"),
    ("unit_tests/helpers.py", "from app.main import app\n", "helpers.py loads app.main"),
    ("unit_tests/conftest.py", "from app import hosted\n", "conftest.py loads app.hosted"),
    ("unit_tests/test_a.py", _command('CODE = (\n    "import sys\\n"\n    "from app import hosted\\n"\n)'),
     "test_a.py loads app.hosted"),
    ("unit_tests/test_a.py", _command('ROUTE = "/x"\nCODE = f"from app import main\\nprint({ROUTE!r})\\n"'),
     "test_a.py loads app.main"),
    ("unit_tests/test_a.py", _command('CODE = "from app import " + "hosted"'), "test_a.py loads app.hosted"),
    ("unit_tests/test_a.py", _command('NAME = "hosted"\nCODE = f"from app import {NAME}"'), "test_a.py loads app.hosted"),
    ("unit_tests/test_a.py", _command('CODE = "import sys\\n"\nCODE += "from app import hosted"'), "test_a.py loads app.hosted"),
    ("unit_tests/test_a.py", _command('CODE = """\\n    from app import main\\n"""'), "test_a.py loads app.main"),
    ("unit_tests/test_a.py", _command('CODE = "from app.sub.wiring import x"'), "test_a.py loads app.hosted through sub.wiring"),
    ("unit_tests/test_a.py", _command('CODE = "from app import "\nCODE += "hosted"'), "test_a.py loads app.hosted"),
    ("unit_tests/test_a.py", "import subprocess, sys\n"
     "def test_a():\n    name = 'os'\n    subprocess.run([sys.executable, '-c', f'import {name}'])\n"
     "def test_b():\n    name = 'app.hosted'\n    subprocess.run([sys.executable, '-c', f'import {name}'])\n",
     "test_a.py loads app.hosted"),
    ("unit_tests/test_a.py", "from subprocess import check_output\nimport sys\n"
     "command = [sys.executable] + ['-c', 'from app import hosted']\ncheck_output(args=command)\n",
     "test_a.py loads app.hosted"),
    # the command is what the names held at the call, not what they hold later
    ("unit_tests/test_a.py", _command('CODE = "from app import hosted"')
     + 'CODE += "_worker"\n', "test_a.py loads app.hosted"),
    ("unit_tests/test_a.py", "from subprocess import run as launch\nimport sys\n"
     "launch([sys.executable, '-c', 'from app import hosted'])\n", "test_a.py loads app.hosted"),
    ("unit_tests/test_a.py", "import subprocess as sp, sys\n"
     "sp.check_call([sys.executable, '-I', '-X', 'utf8', '-c', 'from app import hosted'])\n", "test_a.py loads app.hosted"),
    ("unit_tests/test_a.py", _command('if sys.argv:\n    CODE = "from app import hosted"\nelse:\n    CODE = "pass"'),
     "test_a.py loads app.hosted"),
    ("unit_tests/test_a.py", "import asyncio, sys\nasync def test_a():\n"
     "    await asyncio.create_subprocess_exec(sys.executable, '-c', 'from app import hosted')\n",
     "test_a.py loads app.hosted"),
    # an import or a variable in one function says nothing about another
    ("unit_tests/test_a.py", "import sys\n"
     "def test_a():\n    from subprocess import run\n    run([sys.executable, '-c', 'from app import hosted'])\n"
     "def test_b():\n    from asyncio import run, sleep\n    run(sleep(0))\n", "test_a.py loads app.hosted"),
    # a nested helper sees the enclosing function's variable, not the module's
    ("unit_tests/test_a.py", "import subprocess, sys\ncode = 'pass'\n"
     "def test_a():\n    code = 'from app import hosted'\n"
     "    def go():\n        subprocess.run([sys.executable, '-c', code])\n    go()\n", "test_a.py loads app.hosted"),
    ("unit_tests/test_a.py", "def broken(:\n", "test_a.py does not parse"),
    ("app/store.py", "def broken(:\n", "app/store.py does not parse"),
])
def test_import_boundaries_report_a_crossing(boundary_repo, path, source, complaint):
    _write(boundary_repo / "backend" / path, source)
    result = _check(boundary_repo)
    assert result.returncode == 1, result.stderr
    assert complaint in result.stderr, result.stderr


def test_a_checker_edit_selects_its_test(boundary_repo):
    _write(boundary_repo / "backend/unit_tests/test_list_affected_tests.py", "def test_selector():\n    pass\n")
    _git(boundary_repo, "add", "-A")
    _git(boundary_repo, "commit", "-q", "-m", "add the checker")
    with (boundary_repo / "bin" / BOUNDARY_SCRIPT.name).open("a") as script:
        script.write("\n# edited\n")
    assert _affected(_run(boundary_repo)) == {"unit_tests/test_list_affected_tests.py"}


def test_deleted_earth_history_selects_registry_checks(fake_repo):
    history = fake_repo / "bin/lesson_earth_history/example.json"
    _write(history, "{}")
    _write(fake_repo / "backend/unit_tests/test_earth_inputs.py", "def test_x(): pass\n")
    _git(fake_repo, "add", "-A")
    _git(fake_repo, "commit", "-q", "-m", "add history")
    history.unlink()
    assert _affected(_run(fake_repo)) == {"unit_tests/test_earth_inputs.py"}


@pytest.mark.parametrize("source", ["lesson_earth_inputs.json", "debug/lesson_earth_inputs.py"])
def test_earth_registry_edits_select_resolution_and_retention(fake_repo, source):
    tests = {"unit_tests/test_earth_inputs.py", "unit_tests/test_b2_saves.py"}
    for test in tests:
        _write(fake_repo / "backend" / test, "def test_x(): pass\n")
    _git(fake_repo, "add", "-A")
    _git(fake_repo, "commit", "-q", "-m", "add registry tests")
    _write(fake_repo / "bin" / source, "{}")
    assert _affected(_run(fake_repo)) == tests
