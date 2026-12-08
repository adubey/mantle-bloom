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
file or a test helper selects every test file (marked *), and backend/rust changes map to
RUST_AFFECTED_MODULES.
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
        self.rust_modules = {m for m in lat.RUST_AFFECTED_MODULES if m in known}
        self.full_suite_names = {p.relative_to(lat.BACKEND).as_posix() for p in lat.FULL_SUITE_FILES}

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
        modules: set[str] = set()
        tests: set[str] = set()
        for path in changed:
            if path in self.full_suite_names:
                return len(self.tests), True
            if path.startswith("rust/"):
                if not path.startswith("rust/target/"):
                    modules |= self.rust_modules
            elif path.startswith("app/"):
                mod = self.lat.module_name(self.lat.BACKEND / path)
                if mod is None:
                    return len(self.tests), True
                modules.add(mod)
            elif path.startswith("unit_tests/"):
                name = path.removeprefix("unit_tests/")
                if "/" in name or not fnmatch(name, "test_*.py"):
                    return len(self.tests), True
                tests.add(name)
        affected: set[str] = set()
        frontier = list(modules)
        while frontier:
            mod = frontier.pop()
            if mod not in affected:
                affected.add(mod)
                frontier.extend(self.importers.get(mod, ()))
        return sum(1 for name, deps in self.tests.items() if name in tests or deps & affected), False


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--tree", action="append", type=Path, help="checkout root (repeatable; default: this repo)")
    parser.add_argument("--modules", nargs="*", default=list(DEFAULT_MODULES), help="app modules to report edits of")
    parser.add_argument("--cohort", type=Path, help="JSON list of PR changed files to replay")
    parser.add_argument("--quiet-cycle", action="store_true", help="omit the cycle's member list")
    args = parser.parse_args()

    trees = [t.resolve() for t in (args.tree or [REPO_ROOT])]
    graphs = [Graph(t) for t in trees]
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
        for mod in args.modules:
            count = graph.select([f"app/{mod.replace('.', '/')}.py"])[0] if mod in graph.modules else None
            print(f"  edit {mod}: {'absent' if count is None else f'{count} test files'}")

    if args.cohort:
        prs = json.loads(args.cohort.read_text())["prs"]
        print("\nPR | " + " | ".join(t.name for t in trees))
        totals: list[list[int]] = [[] for _ in graphs]
        for pr in prs:
            cells = []
            for i, graph in enumerate(graphs):
                count, full = graph.select(pr["files"])
                totals[i].append(count)
                cells.append(f"{count}{'*' if full else ''}")
            print(f"#{pr['pr']} | " + " | ".join(cells))
        for tree, graph, counts in zip(trees, graphs, totals):
            print(
                f"{tree.name}: median {statistics.median(counts)} of {len(graph.tests)}, "
                f"{sum(c >= 90 for c in counts)} PRs at >= 90"
            )
    return 0


if __name__ == "__main__":
    sys.exit(main())
