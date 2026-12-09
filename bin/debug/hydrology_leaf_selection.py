#!/usr/bin/env python3
"""Record the #1193 hydrology extraction's test-selection evidence as compact JSON.

Uses affected_test_graph.Graph and the selector's own import parser. The baseline must
be a separate checkout of the pinned main commit, with its pytest collection captured
before extraction. Run from the issue worktree root:

    backend/.venv/bin/python bin/debug/hydrology_leaf_selection.py \\
        --baseline <baseline-tree> --baseline-collected <baseline-collection.txt> \\
        --collected <branch-collection.txt> --out analysis/issue1193/selection.json

Capture each collection with `backend/.venv/bin/python -m pytest --collect-only -q
backend/unit_tests`. No tests or simulations run here. The report includes the largest
import group, selected file names and cases for each leaf, and the fixed #1184 PR cohort.
"""

from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path

from affected_test_graph import Graph, collected_counts

ROOT = Path(__file__).resolve().parents[2]
LEAVES = ("hydrology_routing", "hydrology_ocean", "hydrology_seasonal")


def _selection(graph: Graph, paths: list[str], cases: dict[str, int]) -> dict:
    selected, full = graph.selected_files(paths)
    return {
        "files": len(selected),
        "cases": sum(cases.get(name, 0) for name in selected),
        "full_suite_fallback": full,
        "selected_files": {name: cases.get(name, 0) for name in sorted(selected)},
    }


def _check_boundaries(graph: Graph, edits: dict, cycle: list[str]) -> None:
    """Fail rather than record a leaf that reached orchestration or lost coupled tests."""
    for leaf in LEAVES:
        module = f"hydroclimate.{leaf}"
        pending, seen = [module], set()
        while pending:
            node = pending.pop()
            if node not in seen:
                seen.add(node)
                pending.extend(graph.deps[node])
        assert not seen.intersection(cycle), module
        selected = edits[module]["selected_files"]
        assert {"test_hydrology_world.py", "test_world_stepping.py", "test_world_smoke.py"} <= selected.keys()
        assert f"test_{leaf}.py" in selected
    for test in ("test_routing_rust.py", "test_hydrology_imports.py", *(f"test_{m}.py" for m in LEAVES)):
        assert not graph.tests[test].intersection(cycle), test


def _measure(tree: Path, collection: Path, cohort: list[dict], *, check: bool) -> dict:
    graph = Graph(tree)
    cases = collected_counts(collection)
    assert cases.keys() == graph.tests.keys(), "collection does not cover this tree's test files"
    cycle = graph.largest_cycle()
    edits = {
        module: _selection(graph, [f"app/{module.replace('.', '/')}.py"], cases)
        for name in ("hydrology", *LEAVES) if (module := f"hydroclimate.{name}") in graph.modules
    }
    if check:
        _check_boundaries(graph, edits, cycle)
    cohorts = {}
    for pr in cohort:
        selection = _selection(graph, pr["files"], cases)
        cohorts[str(pr["pr"])] = {key: value for key, value in selection.items() if key != "selected_files"}
    return {
        "app_modules": len(graph.modules), "test_files": len(graph.tests), "test_cases": sum(cases.values()),
        "largest_cycle": cycle, "edits": edits, "cohort": cohorts,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--baseline-collected", type=Path, required=True)
    parser.add_argument("--collected", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    cohort = json.loads((ROOT / "analysis/issue1184/cohort.json").read_text())["prs"]
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=args.baseline, text=True).strip()
    result = {
        "baseline_commit": commit,
        "method": "affected_test_graph.Graph.selected_files; pytest --collect-only -q backend/unit_tests",
        "trees": {
            "baseline": _measure(args.baseline, args.baseline_collected, cohort, check=False),
            "branch": _measure(ROOT, args.collected, cohort, check=True),
        },
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2) + "\n")
    for label, tree in result["trees"].items():
        print(f"{label}: {len(tree['largest_cycle'])} modules in largest group; {tree['test_cases']} cases")
        for name, selection in tree["edits"].items():
            print(f"  {name}: {selection['files']} files, {selection['cases']} cases")


if __name__ == "__main__":
    main()
