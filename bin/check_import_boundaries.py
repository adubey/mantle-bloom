#!/usr/bin/env python3
"""Keep the two import boundaries that narrow affected-test selection (#1184).

bin/list_affected_tests.py selects a whole test file as soon as anything in it can reach a
changed module, so one convenient import quietly undoes the narrowing. This checks imports, not
file counts (those grow with the test inventory):

  - only the listed `app/` modules may import `render_image` or its `_render_rust` bridge, and
    no other module may reach the renderer through them;
  - only the listed test files may import `app.main` or `app.hosted`, directly, through an app
    module that imports it, or in Python source held in a string (a subprocess's `-c`).

A new entry here is a decision that edits to that module or test should follow the renderer (or
the app's wiring). Prefer injecting the dependency, or moving the test case to a file already
listed.
"""

from __future__ import annotations

import ast
import sys
import textwrap
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import list_affected_tests as selector  # noqa: E402

# module -> the app modules that may import it directly
APP_IMPORTERS = {
    "render_image": {
        "_render_rust", "client_animation", "globe_mesh", "main", "map_layer_data", "map_overlays",
        "surface_parity_renders",
    },
    "_render_rust": {"main", "render_image"},
}
# What may reach render_image only through other modules, on top of its direct importers.
RENDER_REACHERS = {"render_image", "desktop"}
# app entry point -> the test files (relative to backend/) that may load it
TEST_IMPORTERS = {
    "main": {
        "stress_tests/test_main.py",
        "unit_tests/test_auth_integration.py",
        "unit_tests/test_climate_revision.py",
        "unit_tests/test_hosted_simulator_integration.py",
        "unit_tests/test_lesson_hosted.py",
        "unit_tests/test_main.py",
        "unit_tests/test_public_view_integration.py",
        "unit_tests/test_render_routes.py",
        "unit_tests/test_review_fixes.py",
        "unit_tests/test_web_assembly.py",
        "unit_tests/test_world_registry_integration.py",
        "unit_tests/test_world_residency.py",
    },
    "hosted": {
        "unit_tests/test_auth_integration.py",
        "unit_tests/test_climate_availability.py",
        "unit_tests/test_hosted.py",
        "unit_tests/test_lesson_hosted.py",
        "unit_tests/test_security_headers.py",
        "unit_tests/test_web_assembly.py",
    },
}
TEST_DIRS = ("unit_tests", "stress_tests")
# This checker's own tests hold such imports as example sources, which nothing runs.
EXAMPLE_STRINGS = {"unit_tests/test_list_affected_tests.py"}


def _python_files(root: Path) -> list[Path]:
    return sorted(p for p in root.rglob("*.py") if "__pycache__" not in p.parts)


def _reaching(deps: dict[str, set[str]], target: str) -> set[str]:
    """Every module that imports `target`, directly or through other modules."""
    found: set[str] = set()
    pending = [target]
    while pending:
        current = pending.pop()
        new = {module for module, imported in deps.items() if current in imported} - found
        found |= new
        pending += new
    return found


def _string_sources(tree: ast.AST) -> list[str]:
    """The string constants and f-strings that could be handed to an interpreter; a bare string
    statement (a docstring) is not one."""
    prose = {id(node.value) for node in ast.walk(tree) if isinstance(node, ast.Expr)}
    found = []
    for node in ast.walk(tree):
        if id(node) in prose:
            continue
        if isinstance(node, ast.JoinedStr):
            found.append("".join(v.value if isinstance(v, ast.Constant) else "x" for v in node.values))
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            found.append(node.value)
    return found


def _imports_in_source(source: str, known: set[str]) -> set[str]:
    """The `app` modules that `source` imports, if it is Python source at all."""
    if "import" not in source:
        return set()
    try:
        tree = ast.parse(textwrap.dedent(source))
    except (SyntaxError, ValueError):
        return set()
    names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            names += [f"{node.module}.{alias.name}" for alias in node.names]
        elif isinstance(node, ast.Import):
            names += [alias.name for alias in node.names]
    found = set()
    for name in names:
        package, *parts = name.split(".")
        # the longest prefix that is a module, as the selector resolves a real import
        prefixes = (".".join(parts[:n]) for n in range(len(parts), 0, -1))
        if package == "app" and (module := next((p for p in prefixes if p in known), None)):
            found.add(module)
    return found


def _app_violations(deps: dict[str, set[str]]) -> list[str]:
    found = []
    for target, allowed in APP_IMPORTERS.items():
        found += [
            f"app module {module} imports {target}"
            for module, imported in deps.items() if target in imported and module not in allowed | {target}
        ]
    permitted = APP_IMPORTERS["render_image"] | RENDER_REACHERS
    reaching = _reaching(deps, "render_image")
    found += [
        f"app module {module} reaches render_image through {', '.join(sorted(deps[module] & reaching))}"
        for module in reaching - permitted if "render_image" not in deps[module]
    ]
    return found


def _test_violations(deps: dict[str, set[str]], known: set[str]) -> list[str]:
    # entry point -> the modules that load it, itself included
    loaders = {target: _reaching(deps, target) | {target} for target in TEST_IMPORTERS}
    found = []
    for folder in TEST_DIRS:
        for path in _python_files(selector.BACKEND / folder):
            relative = path.relative_to(selector.BACKEND).as_posix()
            imported = selector.imported_app_modules(path, known)
            if imported is None:
                found.append(f"{relative} does not parse")
                continue
            sources = [] if relative in EXAMPLE_STRINGS else _string_sources(ast.parse(path.read_text()))
            in_strings = set().union(set(), *(_imports_in_source(source, known) for source in sources))
            for target, allowed in TEST_IMPORTERS.items():
                via = (imported | in_strings) & loaders[target]
                if via and relative not in allowed:
                    found.append(f"{relative} loads app.{target} through {', '.join(sorted(via))}")
    return found


def violations() -> list[str]:
    paths = {path: selector.module_name(path) for path in _python_files(selector.APP_DIR)}
    known = {name for name in paths.values() if name}
    deps: dict[str, set[str]] = {}
    found = []
    for path, name in paths.items():
        imported = selector.imported_app_modules(path, known)
        if imported is None:
            found.append(f"{path.relative_to(selector.BACKEND).as_posix()} does not parse")
            continue
        # a package's __init__.py has no module name, but its imports count all the same
        name = name or path.relative_to(selector.APP_DIR).with_suffix("").as_posix().replace("/", ".")
        deps[name] = imported - {name}
    return sorted(found + _app_violations(deps) + _test_violations(deps, known))


def main() -> int:
    found = violations()
    for line in found:
        print(f"import boundary: {line}", file=sys.stderr)
    if found:
        print("See the allowlists at the top of bin/check_import_boundaries.py.", file=sys.stderr)
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
