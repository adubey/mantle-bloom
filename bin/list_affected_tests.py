#!/usr/bin/env python3
"""Prints the backend/unit_tests/ files affected by the changes on this branch, one per line
-- used by bin/affected_test.sh to run only the tests worth running instead of the whole
suite. "Affected" means: the test file's own module changed, or it imports (directly or
transitively, through app/'s own internal imports) a module that changed.

Change set = committed diff against the merge-base with origin/main (or main), unioned with
whatever's currently uncommitted (staged, unstaged, and untracked) -- so this is useful both
mid-edit and right after committing on a branch, without a --base flag to remember.

The dependency graph is built by statically parsing every app/**/*.py module and
unit_tests/test_*.py file with ast (not by importing them -- app/ pulls in numba/scipy at
import time, too slow to pay per invocation). Modules are keyed by their dotted name under
app/ ("world", "hydroclimate.climate"), and the parser understands this codebase's import
styles: relative imports at any depth (`from . import x`, `from .x import y`,
`from .. import geometry` inside app/hydroclimate/), and absolute imports of app's own
modules (`from app import x` / `from app.hydroclimate.climate import y` / `import app.x`)
wherever they appear -- tests use these exclusively, and a couple of app/ files do too (e.g.
desktop.py's `from app.main import app`). A new leaf module with no importers yet is handled
directly by the graph (it affects nothing, correctly -- nothing exercises it).

A changed non-Python file under app/ (app/data/*.json, *.npz) counts as a change to the app
modules that name it in a string literal (data_readers), plus the test files that name it. A module
that builds the name at run time is missed if another module spells out the same file name.

What this can't map to an app module or unit_tests/test_*.py file -- any changed __init__.py, a
non-Python file that no app module names (or that a unit_tests/ helper or a Rust source names),
a unit_tests/ helper such as quad_fixtures.py, a parse error -- falls back to "affected ==
everything", as does a change to the backend's dependency pins (FULL_SUITE_FILES), since a
wrong "nothing affected" is a silent gap in coverage where a wrong "run everything" just costs
time.

A change under backend/rust/ is traced through the extension (rust_dependents): the edited
source file, the Rust files that use it, the functions and classes lib.rs registers from
those, and the app modules and tests that name them. Anything that can't be traced that way
(lib.rs, Cargo files, a source nothing in Python names) counts as every Rust caller.
"""

from __future__ import annotations

import argparse
import ast
import re
import subprocess
import sys
from fnmatch import fnmatch
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
BACKEND = REPO_ROOT / "backend"
APP_DIR = BACKEND / "app"
RUST_DIR = BACKEND / "rust"
TESTS_DIR = BACKEND / "unit_tests"

# Changing these can change any test's outcome without touching an import edge.
FULL_SUITE_FILES = {
    BACKEND / "constraints.txt",
    BACKEND / "requirements.txt",
    BACKEND / "requirements-runtime.txt",
}
# The native extension built from RUST_DIR, and how its sources name each other and register
# what Python can call (see rust_dependents).
RUST_EXTENSION = "mantle_bloom_rust"
RUST_SOURCE = RUST_DIR / "src"
RUST_REGISTRATION = re.compile(r"(?:wrap_pyfunction!\(\s*|add_class::<\s*)(\w+)::(?:\w+::)*(\w+)")
RUST_PATH = re.compile(r"\b(?:crate|super)::(\w+)")
RUST_PATH_GROUP = re.compile(r"\b(?:crate|super)::\{([^;]*)\}")
# Files outside backend/ that a test exercises without importing them.
EARTH_TESTS = (TESTS_DIR / "test_earth_inputs.py", TESTS_DIR / "test_b2_saves.py")
EXTRA_TEST_DEPENDENCIES = {
    REPO_ROOT / "bin" / "b2_saves.py": TESTS_DIR / "test_b2_saves.py",
    REPO_ROOT / "bin" / "lesson_earth_history": TESTS_DIR / "test_earth_inputs.py",
    REPO_ROOT / "bin" / "lesson_earth_inputs.json": EARTH_TESTS,
    REPO_ROOT / "bin" / "debug" / "lesson_earth_inputs.py": EARTH_TESTS,
    REPO_ROOT / "bin" / "debug" / "build_ice_sea_lesson.py": TESTS_DIR / "test_earth_inputs.py",
    REPO_ROOT / "bin" / "check_import_boundaries.py": TESTS_DIR / "test_list_affected_tests.py",
    REPO_ROOT / "bin" / "check_lesson_data.py": TESTS_DIR / "test_check_lesson_data.py",
    REPO_ROOT / "bin" / "list_affected_tests.py": TESTS_DIR / "test_list_affected_tests.py",
    REPO_ROOT / "bin" / "peer_review.py": TESTS_DIR / "test_peer_review.py",
    REPO_ROOT / "bin" / "debug" / "render_ab_maps.py": TESTS_DIR / "test_render_ab_maps.py",
    REPO_ROOT / "bin" / "debug" / "probe_cold_drainage.py": TESTS_DIR / "test_probe_cold_drainage.py",
    REPO_ROOT / "bin" / "debug" / "probe_1451_grounding.py": TESTS_DIR / "test_probe_1451_grounding.py",
    REPO_ROOT / "bin" / "debug" / "ledger_history.py": TESTS_DIR / "test_ledger_history.py",
    REPO_ROOT / "bin" / "debug" / "build_earth_save.py": TESTS_DIR / "test_build_earth_save.py",
    REPO_ROOT / "bin" / "debug" / "build_water_lesson.py": TESTS_DIR / "test_lesson_water.py",
    REPO_ROOT / "bin" / "debug" / "verify_lesson_data.py": TESTS_DIR / "test_verify_lesson_data.py",
    REPO_ROOT / "bin" / "debug" / "build_melting_lesson.py": TESTS_DIR / "test_lesson_melting.py",
    REPO_ROOT / "bin" / "debug" / "regenerate_lesson_worlds.py": TESTS_DIR / "test_regenerate_lesson_worlds.py",
    REPO_ROOT / "bin" / "debug" / "tidal_active_timing.py": TESTS_DIR / "test_tidal_active_timing.py",
    REPO_ROOT / "bin" / "debug" / "tidal_integration_probe.py": TESTS_DIR / "test_tidal_active_timing.py",
}


def run_git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=REPO_ROOT, check=True, capture_output=True, text=True
    ).stdout


def merge_base_with_main() -> str:
    for candidate in ("origin/main", "main"):
        result = subprocess.run(
            ["git", "merge-base", "HEAD", candidate],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
        )
        if result.returncode == 0:
            return result.stdout.strip()
    raise SystemExit("could not find a merge-base with origin/main or main")


def changed_backend_files(base: str) -> set[Path]:
    """Every backend/app or backend/unit_tests file (plus FULL_SUITE_FILES and
    EXTRA_TEST_DEPENDENCIES) touched since `base`, plus whatever's currently uncommitted -- as
    absolute paths, additions/deletions/renames included (a rename is a deletion of the old
    path and an addition of the new one)."""
    changed = set()
    paths = ["backend/app", "backend/rust", "backend/unit_tests"] + [
        str(f.relative_to(REPO_ROOT)) for f in sorted(FULL_SUITE_FILES | set(EXTRA_TEST_DEPENDENCIES))
    ]
    # --no-renames: a module still reading the old name of a renamed data file has to be found
    committed = run_git("diff", "--name-only", "--no-renames", base, "HEAD", "--", *paths)
    working_tree = run_git("status", "--porcelain", "--no-renames", "--untracked-files=all", "--", *paths)
    for line in committed.splitlines():
        if line.strip():
            changed.add(REPO_ROOT / line.strip())
    for line in working_tree.splitlines():
        # e.g. " M backend/app/world.py", "?? backend/app/new_file.py"
        path_part = line[3:].strip()
        if path_part:
            changed.add(REPO_ROOT / path_part)
    return changed


def module_name(path: Path) -> str | None:
    """Dotted name under app/ ("world", "hydroclimate.climate"), or None for an __init__.py or
    a non-Python file."""
    if path.suffix != ".py" or path.name == "__init__.py":
        return None
    return ".".join(path.relative_to(APP_DIR).with_suffix("").parts)


def rust_source_module(path: Path) -> str | None:
    """The crate's top-level module a source file belongs to ("render" for
    src/render/biomes.rs), or None for lib.rs and anything that isn't a Rust source."""
    if path.suffix != ".rs" or RUST_SOURCE not in path.parents:
        return None
    name = Path(path.relative_to(RUST_SOURCE).parts[0]).stem
    return None if name == "lib" else name


def rust_exports() -> dict[str, set[str]]:
    """Crate module -> the Python names lib.rs registers from it."""
    lib = RUST_SOURCE / "lib.rs"
    exports: dict[str, set[str]] = {}
    for module, name in RUST_REGISTRATION.findall(lib.read_text() if lib.exists() else ""):
        exports.setdefault(module, set()).add(name)
    return exports


def rust_users() -> dict[str, set[str]]:
    """Crate module -> the other crate modules that refer to it through `crate::`/`super::`."""
    users: dict[str, set[str]] = {}
    for path in RUST_SOURCE.rglob("*.rs"):
        module = rust_source_module(path)
        if module is None:
            continue
        text = path.read_text()
        used = set(RUST_PATH.findall(text))
        for group in RUST_PATH_GROUP.findall(text):
            used.update(re.findall(r"(?:^|,)\s*(\w+)", group))
        for other in used - {module}:
            users.setdefault(other, set()).add(module)
    return users


def rust_dependents(changed: set[Path], python_files: list[Path]) -> set[Path]:
    """The app modules and test files among `python_files` that changes to these backend/rust
    files can reach."""
    sources = {path: path.read_text() for path in python_files}
    exports, users = rust_exports(), rust_users()

    def naming(names: set[str]) -> set[Path]:
        if not names:
            return set()
        pattern = re.compile(r"\b(?:" + "|".join(sorted(names)) + r")\b")
        return {path for path, text in sources.items() if pattern.search(text)}

    every_caller = {path for path, text in sources.items() if RUST_EXTENSION in text}
    every_caller |= naming(set().union(*exports.values()) if exports else set())

    reached: set[Path] = set()
    for path in changed:
        module = rust_source_module(path)
        affected: set[str] = set()
        frontier = [module] if module else []
        while frontier:
            current = frontier.pop()
            if current not in affected:
                affected.add(current)
                frontier.extend(users.get(current, ()))
        reached |= naming({name for m in affected for name in exports.get(m, ())}) or every_caller
    return reached


def imported_app_modules(path: Path, known_modules: set[str]) -> set[str] | None:
    """App modules this file imports, however deep in its body (app/world.py lazy-imports
    app/stats.py inside a method) -- or None if the file doesn't parse, which the caller
    treats as "assume it could depend on anything".

    Each imported name resolves to the longest prefix that's a module in `known_modules`:
    `from app.hydroclimate import climate` and `from app.hydroclimate.climate import X` both
    mean hydroclimate.climate. The caller puts deleted modules in `known_modules` too, so a
    module that still imports a just-deleted one keeps counting as depending on it -- otherwise
    removing a module would silently stop propagating to its callers' tests. A bare package
    import resolves to nothing; package __init__.py changes take the full-suite fallback."""
    try:
        tree = ast.parse(path.read_text(), filename=str(path))
    except SyntaxError:
        return None

    # the file's own package under app/ ([] for app/world.py, ["hydroclimate"] for
    # app/hydroclimate/climate.py), or None outside app/, where relative imports aren't ours
    package = list(path.relative_to(APP_DIR).parent.parts) if APP_DIR in path.parents else None
    deps: set[str] = set()

    def add(parts: list[str]) -> None:
        for n in range(len(parts), 0, -1):
            name = ".".join(parts[:n])
            if name in known_modules:
                deps.add(name)
                return

    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            if node.level:
                if package is None or node.level - 1 > len(package):
                    continue
                base = package[: len(package) - (node.level - 1)]
                if node.module:
                    base = base + node.module.split(".")
            elif node.module and node.module.split(".")[0] == "app":
                base = node.module.split(".")[1:]
            else:
                continue
            # each imported name is either a submodule (`from . import x`) or an attribute of
            # `base` itself, which the longest-prefix walk resolves to `base`
            for alias in node.names:
                add(base + [alias.name])
        elif isinstance(node, ast.Import):
            for alias in node.names:
                parts = alias.name.split(".")
                if parts[0] == "app":
                    add(parts[1:])
    return deps


def names_file(path: Path, name: str) -> bool:
    """Whether this Python file has a string literal naming the file `name`, bare or at the end
    of a path. Comments and docstrings don't count (#1309): a module that only mentions a data
    file would pass for its reader and hide that the real one wasn't found. A file that doesn't
    parse names nothing here; main() handles parse errors itself."""
    text = path.read_text()
    if name not in text:
        return False  # skips parsing nearly every file; a parse of each takes seconds
    try:
        tree = ast.parse(text, filename=str(path))
    except SyntaxError:
        return False
    # a string that is a whole statement is a docstring or a commented-out block
    prose = {id(node.value) for node in ast.walk(tree) if isinstance(node, ast.Expr)}
    return any(
        isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and id(node) not in prose
        and (node.value == name or node.value.endswith("/" + name))
        for node in ast.walk(tree)
    )


def data_readers(
    data_file: Path, app_files: list[Path], test_files: list[Path]
) -> tuple[set[str], set[Path]] | None:
    """The app modules and test files that name a non-Python file under app/, or None if its
    readers can't be trusted: no app module names it (its path may be built at run time), or
    something this can't trace to tests does (a package __init__.py, a unit_tests/ helper, a
    Rust source)."""
    name = data_file.name
    readers = [f for f in app_files if names_file(f, name)]
    modules = {mod for f in readers if (mod := module_name(f))}
    if not readers or len(modules) != len(readers):
        return None
    helpers = set(TESTS_DIR.rglob("*.py")) - set(test_files)
    if any(names_file(f, name) for f in helpers):
        return None
    if any(name in f.read_text() for f in RUST_SOURCE.rglob("*.rs")):
        return None
    return modules, {t for t in test_files if names_file(t, name)}


def main() -> int:  # noqa: C901
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--base", help="compare against this ref instead of the merge-base with main/origin-main"
    )
    args = parser.parse_args()

    app_files = sorted(f for f in APP_DIR.rglob("*.py") if "__pycache__" not in f.parts)
    app_module_names = {m for f in app_files if (m := module_name(f))}
    test_files = sorted(TESTS_DIR.glob("test_*.py"))

    base = args.base or merge_base_with_main()
    changed = changed_backend_files(base)
    if not changed:
        print("# no changes under backend/app or backend/unit_tests", file=sys.stderr)
        return 0

    full_suite_triggers = changed & FULL_SUITE_FILES
    if full_suite_triggers:
        names = ", ".join(str(f.relative_to(REPO_ROOT)) for f in sorted(full_suite_triggers))
        print(f"# {names} changed, falling back to full suite", file=sys.stderr)
        for t in test_files:
            print(t.relative_to(BACKEND))
        return 0

    # deleted modules stay resolvable, so their stale importers still count as affected
    known_modules = app_module_names | {
        m for f in changed if APP_DIR in f.parents and (m := module_name(f))
    }

    # app-internal dependency graph: module name -> module names it imports
    depends_on: dict[str, set[str]] = {}
    for f in app_files:
        mod = module_name(f)
        if mod is None:
            continue
        deps = imported_app_modules(f, known_modules)
        if deps is None:
            print(f"# could not parse {f.relative_to(REPO_ROOT)}, falling back to full suite", file=sys.stderr)
            for t in test_files:
                print(t.relative_to(BACKEND))
            return 0
        depends_on[mod] = deps

    # Walk every changed path against both directories recursively: anything this can't resolve
    # to app modules or unit_tests/test_*.py files must fall into `unresolved` below, not vanish
    # silently.
    changed_modules: set[str] = set()
    unresolved: set[Path] = set()
    extra_tests: set[Path] = set()
    rust_changed = {f for f in changed if RUST_DIR in f.parents and (RUST_DIR / "target") not in f.parents}
    if rust_changed:
        for f in rust_dependents(rust_changed, app_files + test_files):
            if APP_DIR not in f.parents:
                extra_tests.add(f)
            elif mod := module_name(f):
                changed_modules.add(mod)
    for f in changed:
        if test := EXTRA_TEST_DEPENDENCIES.get(f) or EXTRA_TEST_DEPENDENCIES.get(f.parent):
            extra_tests.update(test if isinstance(test, tuple) else (test,))
        elif APP_DIR in f.parents:
            if mod := module_name(f):
                changed_modules.add(mod)
            elif f.suffix != ".py" and (readers := data_readers(f, app_files, test_files)):
                changed_modules |= readers[0]
                extra_tests |= readers[1]
            else:
                unresolved.add(f)
        elif TESTS_DIR in f.parents:
            # matched by name, not by current existence -- a *deleted* test_*.py has nothing
            # left to run and isn't unresolved, it just drops out of test_files on its own
            if not (f.parent == TESTS_DIR and fnmatch(f.name, "test_*.py")):
                unresolved.add(f)

    if unresolved:
        names = ", ".join(str(f.relative_to(REPO_ROOT)) for f in sorted(unresolved))
        print(f"# {names} can't be mapped to tests (e.g. __init__.py, a data file no module names), falling back to full suite", file=sys.stderr)
        for t in test_files:
            print(t.relative_to(BACKEND))
        return 0

    # reverse-reachability: every module that (transitively) depends on a changed module is
    # itself considered changed, since its behavior can shift too
    reverse_deps: dict[str, set[str]] = {m: set() for m in app_module_names}
    for mod, deps in depends_on.items():
        for dep in deps:
            reverse_deps.setdefault(dep, set()).add(mod)

    affected_modules: set[str] = set()
    frontier = list(changed_modules)
    while frontier:
        mod = frontier.pop()
        if mod in affected_modules:
            continue
        affected_modules.add(mod)
        frontier.extend(reverse_deps.get(mod, ()))

    affected_tests: set[Path] = {t for t in extra_tests if t.exists()}
    for t in test_files:
        if t in changed:
            affected_tests.add(t)
            continue
        deps = imported_app_modules(t, known_modules)
        if deps is None:
            affected_tests.add(t)  # unparseable test file -- always include it, it's cheap
            continue
        if deps & affected_modules:
            affected_tests.add(t)

    for t in sorted(affected_tests):
        print(t.relative_to(BACKEND))
    print(
        f"# {len(affected_tests)}/{len(test_files)} test files affected by "
        f"{len(changed_modules)} changed app module(s)",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
