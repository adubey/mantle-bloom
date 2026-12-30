"""Unit tests for bin/debug/cleanup_worktrees.py."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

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


@pytest.fixture
def repo(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test")
    (repo / "README.md").write_text("base\n")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-qm", "base")
    _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    monkeypatch.chdir(repo)
    return repo


@pytest.fixture
def tool(repo, monkeypatch):
    tool = _load_tool()
    monkeypatch.setattr(tool, "process_cwds", lambda: {repo})
    monkeypatch.setattr(tool.shutil, "which", lambda _name: None)
    return tool


def test_apply_removes_only_clean_settled_reviews_and_merged_branches(tool, repo, tmp_path, monkeypatch):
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

    monkeypatch.setenv("MANTLE_BLOOM_REVIEWS_DIR", str(reviews))

    assert tool.main([]) == 0
    for path in (merged, settled, stale):
        assert path.exists(), "dry run must not remove anything"

    assert tool.main(["--apply"]) == 0
    for path in (merged, settled, stale):
        assert not path.exists()
    for path in (fresh, dirty, active):
        assert path.exists()


@pytest.mark.parametrize("change", ["new commit", "rename", "release", "missing", "raw commit"])
def test_squash_merge_requires_exact_tip_and_base(tool, repo, tmp_path, monkeypatch, capsys, change):
    tree = tmp_path / "wt-feature"
    _git(repo, "worktree", "add", "-q", "-b", "feature", str(tree))
    _git(tree, "commit", "--allow-empty", "-qm", "original PR")
    tip = _git(tree, "rev-parse", "HEAD")
    _git(repo, "branch", "release")
    run = subprocess.run

    def fake_gh(args, **kwargs):
        if args[0] != "gh":
            return run(args, **kwargs)
        assert args[args.index("--state") + 1] == "merged"
        row = {"headRefName": "feature", "headRefOid": tip, "baseRefName": "main"}
        fields = args[args.index("--json") + 1].split(",")
        return subprocess.CompletedProcess(args, 0, json.dumps([{key: row[key] for key in fields}]))

    monkeypatch.setattr(tool.shutil, "which", lambda name: name)
    monkeypatch.setattr(tool.subprocess, "run", fake_gh)

    assert tool.main([]) == 0
    assert "Would remove 1 worktree" in capsys.readouterr().out
    args = []
    if change == "new commit":
        _git(tree, "commit", "--allow-empty", "-qm", "unmerged follow-up")
    elif change == "rename":
        _git(tree, "branch", "-m", "other")
    else:
        base = _git(repo, "rev-parse", "HEAD") if change == "raw commit" else change
        args = ["--base", base]
    assert tool.main(args) == 0
    assert "Nothing to clean up" in capsys.readouterr().out


def test_live_cwds_protect_merged_and_review_trees(tool, repo, tmp_path, monkeypatch, capsys):
    merged = tmp_path / "wt-merged"
    review = tmp_path / "repo-review-12-codex"
    _git(repo, "worktree", "add", "-q", "-b", "merged", str(merged))
    _git(repo, "branch", "--set-upstream-to=main", "merged")
    _git(repo, "worktree", "add", "-q", "--detach", str(review))
    nested = merged / "subdir"
    nested.mkdir()
    monkeypatch.setattr(tool, "process_cwds", lambda: {repo, nested.resolve(), review.resolve()})

    assert tool.main(["--verbose"]) == 0
    plan = capsys.readouterr().out
    assert "Nothing to clean up" in plan
    for tree in (merged, review):
        assert f"{tree.resolve()}  [process cwd inside tree]" in plan


@pytest.mark.parametrize("change", ["new commit", "branch switch", "busy", "no process data"])
def test_recheck_before_removal(tool, repo, tmp_path, monkeypatch, change):
    tree = tmp_path / "wt-merged"
    _git(repo, "worktree", "add", "-q", "-b", "merged", str(tree))
    planned = tool.Worktree(tree, _git(tree, "rev-parse", "HEAD"), "merged", False, False)
    if change == "new commit":
        _git(tree, "commit", "--allow-empty", "-qm", "new work")
    elif change == "branch switch":
        _git(tree, "switch", "-qc", "other")
    cwds = {"busy": {tree.resolve()}, "no process data": set()}.get(change, {repo})
    monkeypatch.setattr(tool, "process_cwds", lambda: cwds)
    git = tool.git

    def guard_remove(cwd, *args):
        assert args[:2] != ("worktree", "remove"), "must skip a stale candidate"
        return git(cwd, *args)

    monkeypatch.setattr(tool, "git", guard_remove)
    assert tool.apply_plan(repo, [(planned, "merged branch")], prune=False)


def test_review_name_does_not_exempt_an_unmerged_branch(tool, repo, tmp_path, capsys):
    review = tmp_path / "repo-review-12-codex"
    _git(repo, "worktree", "add", "-q", "-b", "feature", str(review))
    _git(review, "commit", "--allow-empty", "-qm", "unmerged")
    assert tool.main([]) == 0
    assert "branch not merged (feature)" in capsys.readouterr().out


def test_default_base_ignores_a_shadowing_tag(tool, repo, tmp_path, capsys):
    tree = tmp_path / "wt-feature"
    _git(repo, "worktree", "add", "-q", "-b", "feature", str(tree))
    _git(repo, "branch", "--set-upstream-to=main", "feature")
    _git(tree, "commit", "--allow-empty", "-qm", "unmerged")
    _git(tree, "tag", "origin/main")
    assert tool.main([]) == 0
    assert "branch not merged (feature)" in capsys.readouterr().out
