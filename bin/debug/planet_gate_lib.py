"""Shared cohort/commit/report helpers for the RFC 0025 gate probe scripts."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

DEBUG_DIR = Path(__file__).resolve().parent
REPO_ROOT = DEBUG_DIR.parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


def commit() -> str:
    try:
        return subprocess.run(
            ["git", "-C", str(REPO_ROOT), "rev-parse", "HEAD"],
            check=True, capture_output=True, text=True,
        ).stdout.strip()
    except Exception:  # noqa: BLE001
        return ""


def cohort_entries(cohort: str, max_worlds: int | None = None) -> list[dict]:
    manifest = REPO_ROOT / "analysis" / "eval-corpus" / "v1.json"
    if manifest.is_file():
        data = json.loads(manifest.read_text(encoding="utf-8"))
        entries = [e for e in data.get("worlds", []) if cohort in e.get("cohorts", [])]
        if entries:
            return entries[:max_worlds] if max_worlds else entries
    from build_save_corpus import build_corpus_plan

    entries = [e for e in build_corpus_plan() if cohort in e["cohorts"]]
    unique = []
    seen = set()
    for entry in entries:
        seed = int(entry["seed"])
        if seed in seen:
            continue
        seen.add(seed)
        unique.append(entry)
    return unique[:max_worlds] if max_worlds else unique


def write_report(path: Path, report: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
