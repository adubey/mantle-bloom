#!/usr/bin/env python3
"""Keep the two import boundaries that narrow affected-test selection (#1184).

bin/list_affected_tests.py selects a whole test file as soon as anything in it can reach a
changed module, so one convenient import quietly undoes the narrowing. This checks imports, not
file counts (those grow with the test inventory):

  - only the listed `app/` modules may import `render_image` or its `_render_rust` bridge, and
    no other module may reach the renderer through them;
  - only the listed test files may import `app.main` or `app.hosted`, directly, through an app
    module that imports it, or in the Python source of a subprocess's `-c` argument.

The check reads source, so it follows only what a file spells out: not a `-c` source passed to a
helper as a parameter, nor a module name built for `importlib.import_module`.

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
        "_render_rust", "animation_render", "globe_mesh", "main", "map_layer_data", "map_overlays",
        "surface_parity_renders",
    },
    "_render_rust": {"animation_render", "main", "render_image"},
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


# the functions that start a process: these take the command as their first argument ...
RUNNERS = {"subprocess.run", "subprocess.Popen", "subprocess.call", "subprocess.check_call",
           "subprocess.check_output"}
# ... and this one as its arguments
SPREAD_RUNNER = "asyncio.create_subprocess_exec"
UNKNOWN = "x"  # stands for any text the file doesn't spell out
PYTHON = "python"  # what `sys.executable` runs
# A value is a text, or a command: a tuple holding each argument's possible texts.
Value = str | tuple
Env = dict[str, list[Value]]


def _unique(values: list) -> list:
    return list(dict.fromkeys(values))


def _merge(*envs: Env) -> Env:
    """The state after branches: a name can hold whatever any of them left in it."""
    return {name: _unique([v for env in envs for v in env.get(name, [UNKNOWN])]) for name in set().union(*envs)}


def _add(left: list[Value], right: list[Value]) -> list[Value]:
    return _unique([a + b for a in left for b in right if type(a) is type(b)]) or [UNKNOWN]


def _texts(values: list[Value]) -> list[str]:
    return [v for v in values if isinstance(v, str)] or [UNKNOWN]


class _ClassBody(list):
    """The statements of a class, whose names its methods don't see."""


class _Commands:
    """Follow a file's statements in order, noting the `-c` source of each Python command it runs."""

    def __init__(self, tree: ast.Module):
        # local name -> dotted name, for `import subprocess as sp`, `from subprocess import run as launch`
        self.names: dict[str, str] = {}
        self.nested: list[ast.stmt] = []  # functions and classes met in the scope being followed
        self.sources: list[str] = []
        self.follow(tree.body, {}, {})

    def follow(self, body: list[ast.stmt], env: Env, names: dict[str, str]) -> None:
        """One scope, then the scopes inside it, which see its names as it leaves them."""
        self.names, self.nested = dict(names), []
        final = self.run(body, env)
        names, nested = self.names, self.nested
        for scope in nested:
            arguments = getattr(scope, "args", None)
            params = {a.arg for a in ast.walk(arguments) if isinstance(a, ast.arg)} if arguments else set()
            # a class body's names are not visible to its methods
            seen, known = (env, names) if isinstance(body, _ClassBody) else (final, names)
            inner = _ClassBody(scope.body) if isinstance(scope, ast.ClassDef) else scope.body
            self.follow(inner, {k: v for k, v in seen.items() if k not in params}, known)

    def dotted(self, node: ast.expr) -> str:
        if isinstance(node, ast.Attribute):
            return f"{self.dotted(node.value)}.{node.attr}"
        return self.names.get(node.id, node.id) if isinstance(node, ast.Name) else ""

    def value(self, node: ast.expr, env: Env) -> list[Value]:
        """What an expression can be."""
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return [node.value]
        if self.dotted(node) == "sys.executable":
            return [PYTHON]
        if isinstance(node, ast.Name):
            return env.get(node.id, [UNKNOWN])
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            return _add(self.value(node.left, env), self.value(node.right, env))
        if isinstance(node, ast.IfExp):
            return _unique(self.value(node.body, env) + self.value(node.orelse, env))
        if isinstance(node, ast.JoinedStr):
            found = [""]
            for part in node.values:
                if isinstance(part, ast.Constant):
                    found = [a + part.value for a in found]
                    continue
                texts = _texts(self.value(part.value, env))
                # `{path!r}` supplies its own quotes; without them the rebuilt source doesn't parse
                texts = [repr(t) for t in texts] if part.conversion == ord("r") else texts
                found = [a + b for a in found for b in texts]
            return found
        if isinstance(node, (ast.List, ast.Tuple)):
            commands: list[Value] = [()]
            for element in node.elts:
                if isinstance(element, ast.Starred):
                    inner = [v for v in self.value(element.value, env) if isinstance(v, tuple)]
                    commands = _add(commands, inner or [((UNKNOWN,),)])
                else:
                    commands = _add(commands, [(tuple(_texts(self.value(element, env))),)])
            return commands
        return [UNKNOWN]

    def note(self, command: tuple) -> None:
        """Keep the source `command` passes to `-c`, if it is a Python interpreter doing so."""
        if not command or not any(t == UNKNOWN or "python" in Path(t).name for t in command[0]):
            return
        rest = iter(command[1:])
        for argument in rest:
            options = [t for t in argument if t.startswith("-")]
            if any(not t.startswith("--") and t.endswith("c") for t in options):
                self.sources += next(rest, ())
                return
            if not options or "-m" in options:
                return  # a script or module: what follows are its own arguments
            if options[0] in ("-X", "-W"):
                next(rest, None)

    def calls(self, node: ast.AST, env: Env) -> None:
        """Every process `node`'s own expressions start, given the state on reaching it."""
        if isinstance(node, ast.Call):
            name = self.dotted(node.func)
            commands: list[Value] = []
            if name in RUNNERS:
                args = node.args[:1] or [k.value for k in node.keywords if k.arg == "args"]
                commands = [v for arg in args for v in self.value(arg, env)]
            elif name == SPREAD_RUNNER:
                commands = self.value(ast.List(node.args), env)
            for command in commands:
                if isinstance(command, tuple):
                    self.note(command)
        for child in ast.iter_child_nodes(node):
            if not isinstance(child, (ast.stmt, ast.excepthandler, ast.match_case)):
                self.calls(child, env)

    def run(self, statements: list[ast.stmt], env: Env) -> Env:
        for statement in statements:
            env = self.step(statement, env)
        return env

    def step(self, node: ast.stmt, env: Env) -> Env:
        """The state after `node`."""
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            self.nested.append(node)
            return env
        if isinstance(node, ast.Import):
            self.names |= {a.asname or a.name: a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            self.names |= {a.asname or a.name: f"{node.module}.{a.name}" for a in node.names}
        self.calls(node, env)
        if isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)) and node.value is not None:
            value = self.value(node.value, env)
            if isinstance(node, ast.AugAssign):
                value = _add(env.get(getattr(node.target, "id", ""), [UNKNOWN]), value)
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            return env | {t.id: value for t in targets if isinstance(t, ast.Name)}
        if isinstance(node, ast.If):
            return _merge(self.run(node.body, env), self.run(node.orelse, env))
        if isinstance(node, (ast.For, ast.AsyncFor, ast.While)):
            env = _merge(env, self.run(node.body, env))
            return self.run(node.orelse, env)
        if isinstance(node, (ast.With, ast.AsyncWith)):
            return self.run(node.body, env)
        if isinstance(node, ast.Try):
            done = self.run(node.body, env)
            failed = [self.run(h.body, _merge(env, done)) for h in node.handlers]
            return self.run(node.finalbody, _merge(self.run(node.orelse, done), *failed))
        if isinstance(node, ast.Match):
            return _merge(env, *(self.run(case.body, env) for case in node.cases))
        return env


def _command_sources(tree: ast.Module) -> list[str]:
    """The Python source each `python -c` process the file starts would run."""
    return _Commands(tree).sources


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
