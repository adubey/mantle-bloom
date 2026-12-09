#!/usr/bin/env python3
"""Measure the backend import graph the affected-test selector walks (#1184).

Uses bin/list_affected_tests.py's own parser on a checkout's files, so the numbers match what
`bin/affected_test.sh` would select there. Prints the largest mutually reachable group of
app modules (strongly connected component), which modules inside it import the given
modules, how many unit-test files an edit to each given module selects, and, with
--cohort, how many test files each PR's changed-file list selects.

Usage (from the repo root; any checkout works as a tree, e.g. a `git archive` extract):

    backend/.venv/bin/python bin/debug/affected_test_graph.py
    backend/.venv/bin/python bin/debug/affected_test_graph.py --modules render_image _render_rust
    backend/.venv/bin/python bin/debug/affected_test_graph.py \\
        --cohort analysis/issue1184/cohort.json --tree /tmp/base --tree .

The cohort file is JSON: {"prs": [{"pr": 1167, "files": ["app/main.py", ...]}, ...]}, paths
relative to backend/. Counts follow the selector's rules: a dependency pin, a non-module app
file or a test helper selects every test file (marked *), and backend/rust changes follow the
tree's own rule: its `rust_dependents` trace, or in older trees RUST_AFFECTED_MODULES. An
extract to measure a Rust edit therefore needs backend/rust too.

Splitting a test file can raise the selected file count while cutting the tests that run, so
--collected also reports selected test cases. Give one `pytest --collect-only -q unit_tests`
output per --tree, in the same order (#1184 step 3):

    (cd <tree>/backend && .venv/bin/python -m pytest --collect-only -q unit_tests) > <tree>.txt
    backend/.venv/bin/python bin/debug/affected_test_graph.py --cohort analysis/issue1184/cohort.json \
        --tree <base> --collected <base>.txt --tree . --collected branch.txt
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import statistics
import sys
from fnmatch import fnmatch
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MODULES = (
    "render_image",
    "_render_rust",
    "map_overlays",
    "world",
    "hydroclimate.hydrology",
    "hydroclimate.biomes",
    "hydroclimate.climate_wind",
    "main",
)
RENDER_MODULES = ("render_image", "_render_rust", "map_overlays", "flow_arrows")


class Graph:
    """App import graph and test dependencies of one checkout."""

    def __init__(self, root: Path):
        selector = root / "bin" / "list_affected_tests.py"
        spec = importlib.util.spec_from_file_location(f"list_affected_tests_{id(self)}", selector)
        lat = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(lat)
        self.lat = lat
        app_dir = lat.APP_DIR
        self.modules = {
            m: path for path in app_dir.rglob("*.py")
            if "__pycache__" not in path.parts and (m := lat.module_name(path))
        }
        known = set(self.modules)
        self.deps = {m: (lat.imported_app_modules(p, known) or set()) - {m} for m, p in self.modules.items()}
        self.importers: dict[str, set[str]] = {m: set() for m in known}
        for mod, deps in self.deps.items():
            for dep in deps:
                self.importers[dep].add(mod)
        self.tests = {
            t.name: lat.imported_app_modules(t, known) or set() for t in sorted(lat.TESTS_DIR.glob("test_*.py"))
        }
        self.full_suite_names = {p.relative_to(lat.BACKEND).as_posix() for p in lat.FULL_SUITE_FILES}

    def _rust_reach(self, path: str) -> tuple[set[str], set[str]]:
        """(app modules, test file names) a changed backend/rust file counts as changing."""
        if not hasattr(self.lat, "rust_dependents"):
            return {m for m in self.lat.RUST_AFFECTED_MODULES if m in self.modules}, set()
        python_files = [*self.modules.values(), *sorted(self.lat.TESTS_DIR.glob("test_*.py"))]
        reached = self.lat.rust_dependents({self.lat.BACKEND / path}, python_files)
        modules = {m for m, p in self.modules.items() if p in reached}
        return modules, {p.name for p in reached if p.parent == self.lat.TESTS_DIR}

    def largest_cycle(self) -> list[str]:
        """The largest strongly connected component (iterative Tarjan)."""
        index: dict[str, int] = {}
        low: dict[str, int] = {}
        stack: list[str] = []
        on_stack: set[str] = set()
        best: list[str] = []
        counter = 0
        for root in self.deps:
            if root in index:
                continue
            work = [(root, iter(sorted(self.deps[root])))]
            index[root] = low[root] = counter
            counter += 1
            stack.append(root)
            on_stack.add(root)
            while work:
                node, children = work[-1]
                child = next(children, None)
                if child is not None:
                    if child not in index:
                        index[child] = low[child] = counter
                        counter += 1
                        stack.append(child)
                        on_stack.add(child)
                        work.append((child, iter(sorted(self.deps[child]))))
                    elif child in on_stack:
                        low[node] = min(low[node], index[child])
                    continue
                work.pop()
                if work:
                    low[work[-1][0]] = min(low[work[-1][0]], low[node])
                if low[node] == index[node]:
                    component = []
                    while True:
                        member = stack.pop()
                        on_stack.discard(member)
                        component.append(member)
                        if member == node:
                            break
                    if len(component) > len(best):
                        best = component
        return sorted(best)

    def select(self, changed: list[str]) -> tuple[int, bool]:
        """(selected test files, whether the selector's full-suite fallback fired) for
        backend/-relative changed paths."""
        selected, full = self.selected_files(changed)
        return len(selected), full

    def selected_files(self, changed: list[str]) -> tuple[set[str], bool]:
        """The selected test file names, and whether the full-suite fallback fired."""
        modules: set[str] = set()
        tests: set[str] = set()
        for path in changed:
            if path in self.full_suite_names:
                return set(self.tests), True
            if path.startswith("rust/"):
                if not path.startswith("rust/target/"):
                    reached_modules, reached_tests = self._rust_reach(path)
                    modules |= reached_modules
                    tests |= reached_tests
            elif path.startswith("app/"):
                mod = self.lat.module_name(self.lat.BACKEND / path)
                if mod is None:
                    return set(self.tests), True
                modules.add(mod)
            elif path.startswith("unit_tests/"):
                name = path.removeprefix("unit_tests/")
                if "/" in name or not fnmatch(name, "test_*.py"):
                    return set(self.tests), True
                tests.add(name)
        affected: set[str] = set()
        frontier = list(modules)
        while frontier:
            mod = frontier.pop()
            if mod not in affected:
                affected.add(mod)
                frontier.extend(self.importers.get(mod, ()))
        return {name for name, deps in self.tests.items() if name in tests or deps & affected}, False


def collected_counts(path: Path) -> dict[str, int]:
    """Test cases per test file name, from `pytest --collect-only -q` output."""
    counts: dict[str, int] = {}
    for line in path.read_text().splitlines():
        if "::" in line:
            name = Path(line.split("::", 1)[0]).name
            counts[name] = counts.get(name, 0) + 1
    return counts


def _cell(graph: Graph, changed: list[str], cases: dict[str, int] | None) -> tuple[str, int, int | None]:
    selected, full = graph.selected_files(changed)
    n_cases = None if cases is None else sum(cases.get(name, 0) for name in selected)
    text = f"{len(selected)}{'*' if full else ''}" + ("" if n_cases is None else f" ({n_cases})")
    return text, len(selected), n_cases


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--tree", action="append", type=Path, help="checkout root (repeatable; default: this repo)")
    parser.add_argument("--modules", nargs="*", default=list(DEFAULT_MODULES), help="app modules to report edits of")
    parser.add_argument("--cohort", type=Path, help="JSON list of PR changed files to replay")
    parser.add_argument("--quiet-cycle", action="store_true", help="omit the cycle's member list")
    parser.add_argument(
        "--collected", action="append", type=Path,
        help="pytest --collect-only -q output per --tree, in order: also report selected test cases",
    )
    args = parser.parse_args()

    trees = [t.resolve() for t in (args.tree or [REPO_ROOT])]
    graphs = [Graph(t) for t in trees]
    if args.collected and len(args.collected) != len(trees):
        parser.error("give one --collected per --tree")
    cases = [collected_counts(p) for p in args.collected] if args.collected else [None] * len(trees)
    for tree, graph in zip(trees, graphs):
        cycle = graph.largest_cycle()
        print(f"== {tree}: {len(graph.modules)} app modules, {len(graph.tests)} test files")
        print(f"largest mutually reachable group: {len(cycle)} modules")
        if not args.quiet_cycle:
            print("  " + " ".join(cycle))
        for target in RENDER_MODULES:
            if target in graph.modules:
                inside = sorted(m for m in cycle if target in graph.deps[m])
                print(f"  in-group importers of {target}: {', '.join(inside) or '-'}")
    for tree, graph, tree_cases in zip(trees, graphs, cases):
        print(f"== edits in {tree.name}: test files (test cases)")
        for mod in args.modules:
            if mod not in graph.modules:
                print(f"  edit {mod}: absent")
                continue
            path = "app/" + mod.replace(".", "/") + ".py"
            print(f"  edit {mod}: {_cell(graph, [path], tree_cases)[0]}")

    if args.cohort:
        prs = json.loads(args.cohort.read_text())["prs"]
        print("\nPR | " + " | ".join(t.name for t in trees))
        totals: list[list[int]] = [[] for _ in graphs]
        case_totals: list[list[int]] = [[] for _ in graphs]
        for pr in prs:
            cells = []
            for i, graph in enumerate(graphs):
                text, count, n_cases = _cell(graph, pr["files"], cases[i])
                totals[i].append(count)
                if n_cases is not None:
                    case_totals[i].append(n_cases)
                cells.append(text)
            print(f"#{pr['pr']} | " + " | ".join(cells))
        for tree, graph, counts, case_counts, tree_cases in zip(trees, graphs, totals, case_totals, cases):
            line = (
                f"{tree.name}: median {statistics.median(counts)} of {len(graph.tests)} files, "
                f"{sum(c >= 90 for c in counts)} PRs at >= 90"
            )
            if tree_cases is not None:
                line += (
                    f"; cases median {statistics.median(case_counts)} of {sum(tree_cases.values())}, "
                    f"total {sum(case_counts)}"
                )
            print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
