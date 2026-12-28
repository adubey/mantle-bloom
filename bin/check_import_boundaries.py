#!/usr/bin/env python3
"""Keep the two import boundaries that narrow affected-test selection (#1184).

bin/list_affected_tests.py selects a whole test file as soon as anything in it can reach a
changed module, so one convenient import quietly undoes the narrowing. This checks imports, not
file counts (those grow with the test inventory):

  - only the listed `app/` modules may import `render_image` or its `_render_rust` bridge, and
    no other module may reach the renderer through them;
  - only the listed test files may import `app.main` or `app.hosted`, directly, through an app
    module that imports it, or in the Python source of a subprocess's `-c` argument.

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


SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)
Env = dict[str, list[ast.expr]]
# the `subprocess` functions that take the whole command as their first argument
RUNNERS = {"run", "Popen", "call", "check_call", "check_output"}


def _scope_nodes(scope: ast.AST) -> list[ast.AST]:
    """The nodes of one scope in source order, leaving nested functions and classes to their own."""
    found: list[ast.AST] = []
    pending = list(ast.iter_child_nodes(scope))
    while pending:
        node = pending.pop()
        found.append(node)
        if not isinstance(node, SCOPES):
            pending += ast.iter_child_nodes(node)
    return sorted(found, key=lambda n: (getattr(n, "lineno", 0), getattr(n, "col_offset", 0)))


def _assignments(nodes: list[ast.AST], outer: Env) -> Env:
    """What each plain name can hold in a scope: every value assigned to it, `+=` appended to each."""
    local: Env = {}
    for node in nodes:
        if isinstance(node, ast.AugAssign) and isinstance(node.target, ast.Name):
            before = local.get(node.target.id) or outer.get(node.target.id, [])
            local[node.target.id] = [ast.BinOp(value, node.op, node.value) for value in before] or [node.value]
        elif isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
            for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                if isinstance(target, ast.Name):
                    local.setdefault(target.id, []).append(node.value)
    return {**outer, **local}


def _texts(node: ast.expr, env: Env, seen: frozenset[str] = frozenset()) -> list[str]:
    """What a string expression can be, as far as the file says; "x" stands for the rest."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    if isinstance(node, ast.JoinedStr):
        found = [""]
        for value in node.values:
            if isinstance(value, ast.Constant):
                texts = [value.value]
            else:
                texts = _texts(value.value, env, seen)
                # `{path!r}` supplies its own quotes; without them the rebuilt source doesn't parse
                texts = [repr(t) for t in texts] if value.conversion == ord("r") else texts
            found = [a + b for a in found for b in texts]
        return found
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return [a + b for a in _texts(node.left, env, seen) for b in _texts(node.right, env, seen)]
    if isinstance(node, ast.Name) and node.id not in seen:
        values = [t for v in env.get(node.id, []) for t in _texts(v, env, seen | {node.id})]
        if values:
            return values
    return ["x"]


def _argvs(node: ast.expr, env: Env, seen: frozenset[str] = frozenset()) -> list[list[ast.expr]]:
    """The argument lists a command expression can be."""
    if isinstance(node, (ast.List, ast.Tuple)):
        return [list(node.elts)]
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return [a + b for a in _argvs(node.left, env, seen) for b in _argvs(node.right, env, seen)]
    if isinstance(node, ast.Name) and node.id not in seen:
        return [argv for v in env.get(node.id, []) for argv in _argvs(v, env, seen | {node.id})]
    return []


def _commands(call: ast.Call, imported: set[str], env: Env) -> list[list[ast.expr]]:
    """The argument lists `call` starts a process with; none if it doesn't start one."""
    func = call.func
    if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
        owner, name = func.value.id, func.attr
    else:
        owner, name = None, func.id if isinstance(func, ast.Name) else None
    if name == "create_subprocess_exec":
        return [list(call.args)]
    if name not in RUNNERS or not (owner == "subprocess" or (owner is None and name in imported)):
        return []
    args = call.args[:1] or [k.value for k in call.keywords if k.arg == "args"]
    return [argv for arg in args for argv in _argvs(arg, env)]


def _command_sources(tree: ast.AST) -> list[str]:
    """The Python source each subprocess command with a `-c` argument in the file would run."""
    imported = {
        alias.asname or alias.name
        for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module == "subprocess"
        for alias in node.names
    }
    found: list[str] = []
    pending: list[tuple[ast.AST, Env]] = [(tree, {})]
    while pending:
        scope, outer = pending.pop()
        nodes = _scope_nodes(scope)
        env = _assignments(nodes, outer)
        pending += [(node, env) for node in nodes if isinstance(node, SCOPES)]
        for node in nodes:
            if not isinstance(node, ast.Call):
                continue
            for argv in _commands(node, imported, env):
                for flag, source in zip(argv, argv[1:]):
                    if isinstance(flag, ast.Constant) and flag.value == "-c":
                        found += _texts(source, env)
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
            sources = _command_sources(ast.parse(path.read_text()))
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
