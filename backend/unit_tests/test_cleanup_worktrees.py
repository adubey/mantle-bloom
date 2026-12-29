"""Unit tests for bin/debug/cleanup_worktrees.py."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOL_SCRIPT = REPO_ROOT / "bin" / "debug" / "cleanup_worktrees.py"


def _load_tool():
    spec = importlib.util.spec_from_file_location("cleanup_worktrees", TOOL_SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(cwd), *args],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def test_apply_removes_only_clean_settled_reviews_and_merged_branches(tmp_path, monkeypatch):
    tool = _load_tool()
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test")
    (repo / "README.md").write_text("base\n")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-qm", "base")
    _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")

    merged = tmp_path / "wt-merged"
    _git(repo, "worktree", "add", "-q", "-b", "feature/merged", str(merged), "origin/main")
    _git(merged, "commit", "--allow-empty", "-qm", "merged work")
    _git(repo, "merge", "-q", "--no-ff", "feature/merged", "-m", "merge feature")
    _git(repo, "branch", "--set-upstream-to=main", "feature/merged")
    _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")

    fresh = tmp_path / "wt-fresh"
    _git(repo, "worktree", "add", "-q", "-b", "feature/fresh", str(fresh), "origin/main")

    dirty = tmp_path / "wt-dirty"
    _git(repo, "worktree", "add", "-q", "-b", "feature/dirty", str(dirty), "origin/main")
    _git(dirty, "commit", "--allow-empty", "-qm", "merged then dirtied")
    _git(repo, "merge", "-q", "--no-ff", "feature/dirty", "-m", "merge dirty feature")
    _git(repo, "branch", "--set-upstream-to=main", "feature/dirty")
    _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    (dirty / "untracked.txt").write_text("keep me\n")

    settled = tmp_path / "repo-review-12-claude"
    _git(repo, "worktree", "add", "-q", "--detach", str(settled), "origin/main")
    active = tmp_path / "repo-review-13-claude"
    _git(repo, "worktree", "add", "-q", "--detach", str(active), "origin/main")
    stale = tmp_path / "repo-review-14-claude"
    _git(repo, "worktree", "add", "-q", "--detach", str(stale), "origin/main")

    reviews = tmp_path / "reviews"
    reviews.mkdir()
    (reviews / "pr-13.json").write_text(json.dumps({
        "pr": 13,
        "slots": [{"slot": "claude", "status": "claimed", "pid": os.getpid(), "worktree_path": str(active)}],
    }))
    (reviews / "pr-14.json").write_text(json.dumps({
        "pr": 14,
        "slots": [{"slot": "claude", "status": "claimed", "pid": 999999, "worktree_path": str(stale)}],
    }))

    monkeypatch.chdir(repo)
    monkeypatch.setenv("MANTLE_BLOOM_REVIEWS_DIR", str(reviews))
    monkeypatch.setattr(tool, "merged_pr_branches", lambda _cwd: None)
    monkeypatch.setattr(tool, "process_cwds", lambda: set())

    assert tool.main([]) == 0
    for path in (merged, settled, stale):
        assert path.exists(), "dry run must not remove anything"

    assert tool.main(["--apply"]) == 0
    for path in (merged, settled, stale):
        assert not path.exists()
    for path in (fresh, dirty, active):
        assert path.exists()
