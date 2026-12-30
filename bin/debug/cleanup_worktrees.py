#!/usr/bin/env python3
"""Remove clean, unused git worktrees: settled review trees and trees for merged branches.

Run from any checkout of the repository:

    python3 bin/debug/cleanup_worktrees.py            # dry run: list what would be removed
    python3 bin/debug/cleanup_worktrees.py --apply    # remove the listed worktrees
    python3 bin/debug/cleanup_worktrees.py --apply --verbose

A linked worktree is removed only when all of these hold:

  - its directory is present (missing directories are only reported for `--prune`),
  - it is not the primary checkout and not locked,
  - `git status --porcelain` is empty, so modified, staged and untracked files all block it,
  - no visible process has its working directory in the tree or any subdirectory,
  - review trees (`<...>review-<pr>-<slot>`) have no live, unsettled peer-review slot,
  - detached trees are eligible only for reviews. A branch needs an upstream and a HEAD
    reachable from the selected base, or its exact branch and HEAD must match a PR merged
    into that base (including squash merges).

The base defaults to `origin/main`, falling back to `main`. Ignored files do not block
removal and will be lost with the worktree. Inspect the dry run before using `--apply`.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

REVIEW_RE = re.compile(r"(?:^|-)review-\d+-[A-Za-z0-9_.-]+$")
SETTLED_REVIEW_STATUSES = frozenset({"completed", "posted_locally", "failed", "cancelled"})


@dataclass(frozen=True)
class Worktree:
    path: Path
    head: str
    branch: str
    locked: bool
    prunable: bool


@dataclass(frozen=True)
class Base:
    commit: str
    pr_branch: str | None


MergedHeads = set[tuple[str, str, str]]  # base branch, head branch, head commit


def git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        check=False,
    )


def parse_worktrees(text: str) -> list[Worktree]:
    records: list[dict[str, str]] = []
    current: dict[str, str] = {}
    for line in text.splitlines():
        if not line.strip():
            if current:
                records.append(current)
                current = {}
            continue
        key, _, value = line.partition(" ")
        current[key] = value
    if current:
        records.append(current)
    return [
        Worktree(
            path=Path(record["worktree"]),
            head=record.get("HEAD", ""),
            branch=record.get("branch", "").removeprefix("refs/heads/"),
            locked="locked" in record,
            prunable="prunable" in record,
        )
        for record in records
        if "worktree" in record
    ]


def resolve_common_dir(cwd: Path) -> Path:
    result = git(cwd, "rev-parse", "--git-common-dir")
    if result.returncode != 0:
        raise RuntimeError((result.stderr or result.stdout).strip() or "not inside a git checkout")
    common = Path(result.stdout.strip())
    if not common.is_absolute():
        common = cwd / common
    return common.resolve()


def resolve_base(cwd: Path, requested: str | None) -> Base | None:
    # Shorthand can resolve to a same-named tag before the intended branch (#1461).
    candidates = [requested] if requested is not None else ["refs/remotes/origin/main", "refs/heads/main"]
    for ref in candidates:
        commit = git(cwd, "rev-parse", "--verify", "--quiet", "--end-of-options", f"{ref}^{{commit}}")
        if commit.returncode != 0:
            continue
        # Resolve once in the invoking checkout. A tag or raw revision has no PR target.
        name = git(cwd, "rev-parse", "--symbolic-full-name", "--verify", "--end-of-options", ref)
        if name.returncode != 0 or name.stderr:
            return None
        full_ref = name.stdout.strip()
        for prefix in ("refs/remotes/origin/", "refs/heads/"):
            if full_ref.startswith(prefix):
                return Base(commit.stdout.strip(), full_ref.removeprefix(prefix))
        return Base(commit.stdout.strip(), None)
    return None


def merged_pr_heads(cwd: Path) -> MergedHeads:
    """Branch names can be reused after merging. Only the merged tip counts (#1461)."""
    if not shutil.which("gh"):
        return set()
    result = subprocess.run(
        [
            "gh", "pr", "list", "--state", "merged", "--limit", "1000",
            "--json", "baseRefName,headRefName,headRefOid",
        ],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        return set()
    try:
        return {
            (item["baseRefName"], item["headRefName"], item["headRefOid"])
            for item in json.loads(result.stdout)
        }
    except (KeyError, TypeError, json.JSONDecodeError):
        return set()


def pid_alive(pid: object) -> bool:
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def active_review_paths(reviews_dir: Path, primary: Path) -> set[Path]:
    """Review-tree paths whose peer-review slot is still running (settled/dead slots are stale)."""
    active: set[Path] = set()
    if not reviews_dir.is_dir():
        return active
    for state_file in sorted(reviews_dir.glob("pr-*.json")):
        try:
            state = json.loads(state_file.read_text())
        except (OSError, json.JSONDecodeError):
            continue
        pr = state.get("pr")
        for slot in state.get("slots", []) or []:
            if slot.get("status") in SETTLED_REVIEW_STATUSES or not pid_alive(slot.get("pid")):
                continue
            candidates = []
            if slot.get("worktree_path"):
                candidates.append(Path(slot["worktree_path"]))
            if pr is not None and slot.get("slot"):
                candidates.append(primary.parent / f"{primary.name}-review-{pr}-{slot['slot']}")
                candidates.append(primary / "worktrees" / f"review-{pr}-{slot['slot']}")
            for candidate in candidates:
                active.add(candidate.expanduser().resolve(strict=False))
    return active


def process_cwds() -> set[Path]:
    """Working directories of this user's live processes, when the OS lets us see them."""
    cwds: set[Path] = set()
    proc = Path("/proc")
    if proc.is_dir():
        for entry in proc.iterdir():
            if not entry.name.isdigit():
                continue
            try:
                cwds.add(Path(os.readlink(entry / "cwd")).resolve())
            except OSError:
                continue
        return cwds
    lsof = shutil.which("lsof")
    if lsof:
        result = subprocess.run(
            [lsof, "-a", "-d", "cwd", "-u", str(os.getuid()), "-Fn"],
            capture_output=True,
            text=True,
            check=False,
        )
        for line in result.stdout.splitlines():
            if line.startswith("n"):
                try:
                    cwds.add(Path(line[1:]).resolve())
                except OSError:
                    continue
    return cwds


def path_in_use(path: Path, cwds: set[Path]) -> bool:
    resolved = path.resolve(strict=False)
    return any(cwd == resolved or resolved in cwd.parents for cwd in cwds)


def is_review_tree(path: Path) -> bool:
    return bool(REVIEW_RE.search(path.name))


def branch_is_merged(worktree: Worktree, base: Base | None, merged_prs: MergedHeads) -> bool:
    if not worktree.branch or not worktree.head or base is None:
        return False
    if base.pr_branch and (base.pr_branch, worktree.branch, worktree.head) in merged_prs:
        return True
    if git(worktree.path, "merge-base", "--is-ancestor", worktree.head, base.commit).returncode != 0:
        return False
    # A fresh local branch can also sit at an ancestor of the base.
    upstream = git(worktree.path, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}")
    return upstream.returncode == 0 and bool(upstream.stdout.strip())


def checkout_blocker(worktree: Worktree, live_cwds: set[Path]) -> str:
    if not live_cwds:
        return "process working directories unavailable"
    if path_in_use(worktree.path, live_cwds):
        return "process cwd inside tree"
    # The checkout may have moved while fetching PRs or processing other trees (#1461).
    current = git(worktree.path, "rev-parse", "HEAD", "--symbolic-full-name", "HEAD")
    ref = f"refs/heads/{worktree.branch}" if worktree.branch else "HEAD"
    if current.returncode != 0 or current.stdout.splitlines() != [worktree.head, ref]:
        return "checkout changed or unavailable"
    return ""


def classify(
    worktree: Worktree,
    *,
    primary: Path,
    base: Base | None,
    merged_prs: MergedHeads,
    active_reviews: set[Path],
    live_cwds: set[Path],
) -> tuple[str, str]:
    """Return ('remove' | 'prune' | 'keep', reason)."""
    if worktree.path.resolve(strict=False) == primary.resolve():
        return "keep", "primary checkout"
    if worktree.prunable or not worktree.path.exists():
        return "prune", "missing directory"
    if worktree.locked:
        return "keep", "locked"
    blocker = checkout_blocker(worktree, live_cwds)
    if blocker:
        return "keep", blocker
    status = git(worktree.path, "status", "--porcelain")
    if status.returncode != 0:
        return "keep", "git status failed"
    if status.stdout.strip():
        return "keep", "dirty or has untracked files"
    if is_review_tree(worktree.path):
        if worktree.path.resolve(strict=False) in active_reviews:
            return "keep", "live peer-review slot"
        if not worktree.branch:
            return "remove", "review worktree"
    if branch_is_merged(worktree, base, merged_prs):
        return "remove", f"merged branch {worktree.branch}"
    if worktree.branch:
        return "keep", f"branch not merged ({worktree.branch})"
    return "keep", "detached non-review tree"


def build_plan(
    root: Path,
    entries: list[Worktree],
    *,
    primary: Path,
    base: Base | None,
    merged_prs: MergedHeads,
    active_reviews: set[Path],
    live_cwds: set[Path],
) -> tuple[list[tuple[Worktree, str]], list[tuple[Worktree, str]]]:
    removals: list[tuple[Worktree, str]] = []
    kept: list[tuple[Worktree, str]] = []
    for worktree in entries:
        action, reason = classify(
            worktree,
            primary=primary,
            base=base,
            merged_prs=merged_prs,
            active_reviews=active_reviews,
            live_cwds=live_cwds,
        )
        if action == "prune":
            worktree = Worktree(worktree.path, worktree.head, worktree.branch, worktree.locked, True)
            removals.append((worktree, reason))
        elif action == "remove":
            removals.append((worktree, reason))
        else:
            kept.append((worktree, reason))
    return removals, kept


def print_plan(
    removals: list[tuple[Worktree, str]],
    kept: list[tuple[Worktree, str]],
    *,
    apply: bool,
    prune: bool,
    verbose: bool,
) -> None:
    removals_to_run = [
        (wt, reason) for wt, reason in removals if not wt.prunable or prune
    ]
    prunable = [wt for wt, _ in removals if wt.prunable and not prune]
    if removals_to_run:
        verb = "Removing" if apply else "Would remove"
        print(f"{verb} {len(removals_to_run)} worktree(s):")
        for worktree, reason in removals_to_run:
            print(f"  {worktree.path}  [{reason}]")
    else:
        print("Nothing to clean up.")
    if prunable:
        print(f"{len(prunable)} missing worktree record(s) can be pruned with --prune:")
        for worktree in prunable:
            print(f"  {worktree.path}")
    kept_counts: dict[str, int] = {}
    for _, reason in kept:
        kept_counts[reason] = kept_counts.get(reason, 0) + 1
    if kept_counts:
        print(f"Kept {len(kept)} worktree(s):")
        for reason, count in sorted(kept_counts.items()):
            print(f"  {count:3}  {reason}")
    if verbose:
        print("Kept paths:")
        for worktree, reason in kept:
            print(f"  {worktree.path}  [{reason}]")


def apply_plan(root: Path, removals: list[tuple[Worktree, str]], prune: bool) -> list[str]:
    failures: list[str] = []
    prunable_found = False
    for worktree, _ in removals:
        if worktree.prunable:
            prunable_found = True
            continue
        blocker = checkout_blocker(worktree, process_cwds())
        if blocker:
            failures.append(f"{worktree.path}: {blocker}")
            continue
        result = git(root, "worktree", "remove", str(worktree.path))
        if result.returncode != 0:
            failures.append(f"{worktree.path}: {(result.stderr or result.stdout).strip()}")
    if prune and prunable_found:
        result = git(root, "worktree", "prune")
        if result.returncode != 0:
            failures.append(f"git worktree prune: {(result.stderr or result.stdout).strip()}")
    return failures


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="store_true", help="remove eligible worktrees (default: dry run)")
    parser.add_argument("--prune", action="store_true", help="also prune records for missing worktree directories")
    parser.add_argument("--base", help="merged branch base ref (default: origin/main, falling back to main)")
    parser.add_argument("--verbose", action="store_true", help="list every kept worktree and its reason")
    args = parser.parse_args(argv)

    root = Path.cwd().resolve()
    result = git(root, "worktree", "list", "--porcelain")
    if result.returncode != 0:
        print(f"error: {(result.stderr or result.stdout).strip()}", file=sys.stderr)
        return 2
    entries = parse_worktrees(result.stdout)
    if not entries:
        print("error: git worktree list returned nothing", file=sys.stderr)
        return 2
    primary = entries[0].path.resolve()
    base = resolve_base(root, args.base)
    merged_prs = merged_pr_heads(root) if base and base.pr_branch else set()
    common = resolve_common_dir(root)
    env_reviews = os.environ.get("MANTLE_BLOOM_REVIEWS_DIR")
    reviews_dir = (
        Path(env_reviews).expanduser().resolve()
        if env_reviews
        else common / "mantle-bloom-handoff" / "reviews"
    )
    active_reviews = active_review_paths(reviews_dir, primary)
    live_cwds = process_cwds()
    removals, kept = build_plan(
        root,
        entries,
        primary=primary,
        base=base,
        merged_prs=merged_prs,
        active_reviews=active_reviews,
        live_cwds=live_cwds,
    )
    print_plan(removals, kept, apply=args.apply, prune=args.prune, verbose=args.verbose)
    if not args.apply:
        if removals:
            print("Dry run: nothing was changed. Re-run with --apply to remove the listed worktrees.")
        return 0
    failures = apply_plan(root, removals, prune=args.prune)
    for failure in failures:
        print(f"error: {failure}", file=sys.stderr)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
