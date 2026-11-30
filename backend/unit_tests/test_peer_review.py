"""Tests for bin/peer_review.py (#829): multi-agent review slot assignment, atomic
standby claiming, GitHub comment reconciliation, and headless CLI command builders."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "bin" / "peer_review.py"
spec = importlib.util.spec_from_file_location("peer_review", SCRIPT)
assert spec is not None and spec.loader is not None
pr_mod = importlib.util.module_from_spec(spec)
sys.modules["peer_review"] = pr_mod
spec.loader.exec_module(pr_mod)


def test_parse_reviewer_spec_and_aliases():
    assert pr_mod.parse_reviewer_spec("muse:opus:high") == (
        "muse",
        "opus",
        "high",
        "window",
    )
    assert pr_mod.parse_reviewer_spec("agy:pro") == (
        "antigravity",
        "pro",
        "default",
        "window",
    )
    assert pr_mod.parse_reviewer_spec("claude-code", mode="cli") == (
        "claude",
        "default",
        "default",
        "cli",
    )
    with pytest.raises(ValueError, match="Invalid reviewer"):
        pr_mod.parse_reviewer_spec("")
    with pytest.raises(ValueError, match="too many colons"):
        pr_mod.parse_reviewer_spec("codex:m:r:extra")


def test_assign_slots_numbers_duplicate_agents_only():
    distinct = pr_mod.assign_slots(
        [
            pr_mod.parse_reviewer_spec("muse:opus:high"),
            pr_mod.parse_reviewer_spec("codex:gpt-5.4:xhigh"),
        ]
    )
    assert [s.slot for s in distinct] == ["muse", "codex"]

    repeated = pr_mod.assign_slots(
        [
            pr_mod.parse_reviewer_spec("codex:gpt-5.4:high"),
            pr_mod.parse_reviewer_spec("codex:o3:medium"),
        ]
    )
    assert [s.slot for s in repeated] == ["codex-1", "codex-2"]


def test_standby_listeners_claim_distinct_slots(tmp_path):
    pr_mod.create_review_request(
        tmp_path,
        pr=812,
        reviewer_specs=["codex:gpt-5.4:high", "codex:o3:medium"],
        author="claude",
        branch="claude/issue-812-example",
        head_sha="deadbeef1234",
    )

    first = pr_mod.listen_for_slot(tmp_path, agent="codex", timeout=0.1, poll_interval=0.01)
    second = pr_mod.listen_for_slot(tmp_path, agent="codex", timeout=0.1, poll_interval=0.01)
    assert first[1].slot == "codex-1"
    assert second[1].slot == "codex-2"

    with pytest.raises(TimeoutError):
        pr_mod.listen_for_slot(tmp_path, agent="codex", timeout=0.01, poll_interval=0.01)


def test_local_complete_unblocks_wait(tmp_path):
    pr_mod.create_review_request(
        tmp_path,
        pr=815,
        reviewer_specs=["muse:opus:high", "codex:gpt-5.4:high"],
        author="antigravity",
    )
    pr_mod.claim_slot(tmp_path, pr=815, target="muse", model="opus-4.7", reasoning="high")
    pr_mod.complete_slot(
        tmp_path,
        pr=815,
        target="muse",
        url="https://github.com/adubey/mantle-bloom/pull/815#issuecomment-1",
        summary="Checked conservation and save compatibility; looks sound.",
    )
    with pytest.raises(TimeoutError):
        pr_mod.wait_for_reviews(
            tmp_path,
            pr=815,
            timeout=0.01,
            poll_interval=0.01,
            gh_fetcher=None,
        )

    pr_mod.complete_slot(
        tmp_path,
        pr=815,
        target="codex",
        url="https://github.com/adubey/mantle-bloom/pull/815#issuecomment-2",
        summary="Found one edge case in boundary flux.",
    )
    done = pr_mod.wait_for_reviews(
        tmp_path,
        pr=815,
        timeout=0.1,
        poll_interval=0.01,
        gh_fetcher=None,
    )
    assert done.all_completed()
    assert [s.review_url.endswith(("#issuecomment-1", "#issuecomment-2")) for s in done.slots] == [
        True,
        True,
    ]


def test_github_payload_reconciles_reviews_and_ignores_stale_comments(tmp_path):
    pr_mod.create_review_request(
        tmp_path,
        pr=820,
        reviewer_specs=["muse:opus:high", "codex:gpt-5.4:high"],
        requested_at="2026-11-07T19:00:00Z",
    )

    stale_and_partial_payload = {
        "reviews": [
            {
                "body": "## Peer Review — muse (model: opus, reasoning: high)\nOld pass before push.",
                "submittedAt": "2026-11-07T18:30:00Z",
                "url": "https://github.com/adubey/mantle-bloom/pull/820#pullrequestreview-10",
            },
            {
                "body": (
                    "## Peer Review — muse (model: opus, reasoning: high)\n"
                    "<!-- mantle-bloom-peer-review: pr=999 slot=muse agent=muse -->\n"
                    "Copied comment from another PR."
                ),
                "submittedAt": "2026-11-07T19:02:00Z",
                "url": "https://github.com/adubey/mantle-bloom/pull/820#pullrequestreview-other-pr",
            },
            {
                "body": (
                    "## Peer Review — muse (model: opus, reasoning: high)\n"
                    "<!-- mantle-bloom-peer-review: pr=820 slot=muse agent=muse -->\n"
                    "No conservation issues found on the new commit."
                ),
                "submittedAt": "2026-11-07T19:05:00Z",
                "url": "https://github.com/adubey/mantle-bloom/pull/820#pullrequestreview-11",
            },
        ],
        "comments": [
            {
                "body": (
                    "## Peer Review — codex (model: gpt-5.4, reasoning: high)\n"
                    "Checked timestep invariance and bounds; one minor nit."
                ),
                "createdAt": "2026-11-07T19:06:00Z",
                "url": "https://github.com/adubey/mantle-bloom/pull/820#issuecomment-99",
            }
        ],
    }

    done = pr_mod.wait_for_reviews(
        tmp_path,
        pr=820,
        timeout=0.1,
        poll_interval=0.01,
        gh_fetcher=lambda _pr: stale_and_partial_payload,
    )
    assert done.all_completed()
    by_slot = {s.slot: s for s in done.slots}
    assert by_slot["muse"].review_url.endswith("#pullrequestreview-11")
    assert by_slot["muse"].summary == "No conservation issues found on the new commit."
    assert by_slot["codex"].review_url.endswith("#issuecomment-99")
    assert by_slot["codex"].summary == "Checked timestep invariance and bounds; one minor nit."


def test_build_cli_command_passes_model_and_reasoning(tmp_path):
    req = pr_mod.ReviewRequest(
        pr=825,
        requested_at="2026-11-07T19:00:00Z",
        author="antigravity",
        branch="antigravity/issue-825-test",
        head_sha="abcdef123456",
        slots=[],
    )
    codex_slot = pr_mod.ReviewSlot("codex", "codex", "gpt-5.4", "xhigh", "cli")
    codex_cmd = pr_mod.build_cli_command(req, codex_slot, tmp_path)
    assert codex_cmd[1:6] == [
        "exec",
        "--cd",
        str(tmp_path),
        "-m",
        "gpt-5.4",
    ]
    assert codex_cmd[6] == "-c"
    assert codex_cmd[7] == "model_reasoning_effort=xhigh"
    # Sandboxed, but able to write its tree and the given dirs and to reach GitHub; the prompt stays last.
    assert codex_cmd[8:12] == ["-s", "workspace-write", "-c", "sandbox_workspace_write.network_access=true"]
    assert "PR #825" in codex_cmd[12] and "--add-dir" not in codex_cmd
    state, common = tmp_path / "state", tmp_path / "common"
    with_dirs = pr_mod.build_cli_command(req, codex_slot, tmp_path, (common, state))
    assert with_dirs[12:16] == ["--add-dir", str(common), "--add-dir", str(state)] and "PR #825" in with_dirs[16]

    claude_slot = pr_mod.ReviewSlot("claude", "claude", "opus", "high", "cli")
    claude_cmd = pr_mod.build_cli_command(req, claude_slot, tmp_path)
    assert claude_cmd[1:6] == ["-p", "--model", "opus", "--effort", "high"]
    # A headless reviewer has no one to approve its commands, so it is pre-allowed what the brief asks of it, in
    # one JSON argument that leaves the prompt last.
    assert claude_cmd[6] == "--settings" and "PR #825" in claude_cmd[8]
    permissions = json.loads(claude_cmd[7])["permissions"]
    allow, deny = permissions["allow"], permissions["deny"]
    assert {"Bash(gh pr comment *)", "Bash(python3 bin/peer_review.py complete *)"} <= set(allow)
    # Nothing that approves, merges or starts more reviews runs unprompted (PR #951 review).
    assert not any(word in rule for rule in allow for word in ("gh pr review", "merge", "gh api", "approve"))
    assert not any(rule.startswith("Bash(python3 bin/peer_review.py") and "complete" not in rule for rule in allow)
    assert {"Bash(gh pr review *)", "Bash(gh pr merge *)", "Bash(gh api *)"} <= set(deny)

    muse_slot = pr_mod.ReviewSlot("muse", "muse", "opus", "high", "cli")
    muse_cmd = pr_mod.build_cli_command(req, muse_slot, tmp_path)
    assert muse_cmd[1:7] == [
        "exec",
        "--workspace",
        str(tmp_path),
        "--model",
        "opus",
        "--reasoning-effort",
    ]
    assert muse_cmd[7] == "high"
    assert muse_cmd[8] == "--trust-workspace" and "PR #825" in muse_cmd[9]  # loads AGENTS.md and the skills

    agy_slot = pr_mod.ReviewSlot("antigravity", "antigravity", "pro", "high", "cli")
    agy_cmd = pr_mod.build_cli_command(req, agy_slot, tmp_path)
    assert agy_cmd[1:6] == ["--model", "pro", "--effort", "high", "-p"]
    assert "PR #825" in agy_cmd[6]

    unknown_slot = pr_mod.ReviewSlot("other", "other", "default", "default", "cli")
    with pytest.raises(ValueError, match="does not have a headless CLI builder"):
        pr_mod.build_cli_command(req, unknown_slot, tmp_path)


def test_review_worktree_goes_beside_the_primary_not_inside_git(tmp_path):
    state = tmp_path / "mantle-bloom" / ".git" / "mantle-bloom-handoff" / "reviews"
    sibling = pr_mod.review_worktree_path(state, 830, "codex")
    assert sibling == tmp_path / "mantle-bloom-review-830-codex"

    scoped = pr_mod.review_worktree_path(state, 830, "muse", tmp_path / "wt")
    assert scoped == tmp_path / "wt" / "review-830-muse"


def test_shallow_state_dir_computes_worktree_path_safely(tmp_path):
    shallow_state = tmp_path / "reviews"
    wt_path = pr_mod.review_worktree_path(shallow_state, 830, "codex")
    assert wt_path.name == "mantle-bloom-review-830-codex" or "review-830-codex" in wt_path.name


def test_duplicate_agent_slots_disambiguate_claim(tmp_path):
    pr_mod.create_review_request(
        tmp_path,
        pr=840,
        reviewer_specs=["codex:gpt-5.4:high", "codex:o3:medium"],
    )
    req = pr_mod.load_request(tmp_path, 840)
    # Searching by agent when multiple slots exist picks next pending slot
    s1 = pr_mod.find_matching_slot(req, "codex", require_pending=True)
    assert s1.slot == "codex-1"
    s1.status = "claimed"
    s2 = pr_mod.find_matching_slot(req, "codex", require_pending=True)
    assert s2.slot == "codex-2"


def test_iso_timestamp_comparison_with_fractional_seconds(tmp_path):
    pr_mod.create_review_request(
        tmp_path,
        pr=845,
        reviewer_specs=["muse:opus:high"],
        requested_at="2026-11-08T02:00:00Z",
    )
    payload = {
        "comments": [
            {
                "body": "## Code review — muse (model: opus, reasoning: high)\nLGTM with subsecond ts",
                "createdAt": "2026-11-08T02:00:00.123Z",
                "url": "https://github.com/adubey/mantle-bloom/pull/845#comment-1",
            }
        ]
    }
    done = pr_mod.wait_for_reviews(
        tmp_path,
        pr=845,
        timeout=0.1,
        poll_interval=0.01,
        gh_fetcher=lambda _pr: payload,
    )
    assert done.all_completed()
    assert done.slots[0].review_url == "https://github.com/adubey/mantle-bloom/pull/845#comment-1"


def test_request_guard_prevents_accidental_overwrite(tmp_path):
    pr_mod.create_review_request(tmp_path, pr=850, reviewer_specs=["codex:gpt-5.4:high"])
    pr_mod.claim_slot(tmp_path, pr=850, target="codex")
    with pytest.raises(RuntimeError, match="already exists"):
        pr_mod.create_review_request(tmp_path, pr=850, reviewer_specs=["muse:opus:high"])
    # With force=True it succeeds
    req = pr_mod.create_review_request(
        tmp_path, pr=850, reviewer_specs=["muse:opus:high"], force=True
    )
    assert req.slots[0].agent == "muse"


def test_request_records_the_prs_own_head_not_the_current_checkouts(monkeypatch):
    calls = []

    class Done:
        returncode, stdout = 0, '{"headRefName": "claude/start-issue-lighter-reads", "headRefOid": "159e1bc"}'

    def fake_run(cmd, **_kwargs):
        calls.append(cmd)
        return Done()

    monkeypatch.setattr(pr_mod.subprocess, "run", fake_run)
    assert pr_mod.detect_pr_metadata(948) == ("claude/start-issue-lighter-reads", "159e1bc")
    assert calls == [["gh", "pr", "view", "948", "--json", "headRefName,headRefOid"]]

    class Failed:
        returncode, stdout = 1, ""

    monkeypatch.setattr(pr_mod.subprocess, "run", lambda *a, **k: Failed())
    assert pr_mod.detect_pr_metadata(948) == ("", "")  # the brief then says "(see PR)", never a wrong commit


def test_cli_end_to_end_workflow(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(pr_mod, "detect_pr_metadata", lambda pr: ("antigravity/issue-829-test", "abc829"))
    base = ["--state-dir", str(tmp_path)]
    assert (
        pr_mod.main(
            [
                *base,
                "request",
                "--pr",
                "829",
                "--author",
                "antigravity",
                "--reviewer",
                "muse:opus:high",
                "--reviewer",
                "codex:gpt-5.4:high",
                "--no-spawn",
                "--claim-wait",
                "0",
            ]
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "Use the peer-review skill to review PR #829" in out

    assert pr_mod.main([*base, "claim", "--pr", "829", "--slot", "muse"]) == 0
    assert "## Peer Review — muse" in capsys.readouterr().out

    assert (
        pr_mod.main(
            [
                *base,
                "complete",
                "--pr",
                "829",
                "--slot",
                "muse",
                "--summary",
                "LGTM from muse",
            ]
        )
        == 0
    )
    assert (
        pr_mod.main(
            [
                *base,
                "complete",
                "--pr",
                "829",
                "--slot",
                "codex",
                "--summary",
                "LGTM from codex",
            ]
        )
        == 0
    )
    capsys.readouterr()

    assert pr_mod.main([*base, "wait", "--pr", "829", "--no-gh", "--timeout", "1"]) == 0
    wait_out = capsys.readouterr().out
    assert "All 2 peer review(s) completed for PR #829" in wait_out

    assert pr_mod.main([*base, "status", "--pr", "829", "--json"]) == 0
    status_json = json.loads(capsys.readouterr().out)
    assert status_json["pr"] == 829
    assert [s["status"] for s in status_json["slots"]] == ["completed", "completed"]


def test_reviewer_writable_dirs_cover_the_state_and_the_git_common_dir(tmp_path, monkeypatch):
    common = (tmp_path / "repo" / ".git").resolve()
    inside = common / "mantle-bloom-handoff" / "reviews"
    outside = tmp_path / "elsewhere"

    class Done:
        returncode, stdout = 0, f"{common}\n"

    monkeypatch.setattr(pr_mod.subprocess, "run", lambda *a, **k: Done())
    assert pr_mod.reviewer_writable_dirs(inside) == (common,)  # the state dir sits in the common dir
    assert pr_mod.reviewer_writable_dirs(outside) == (common, outside.resolve())  # MANTLE_BLOOM_REVIEWS_DIR moved it

    class Failed:
        returncode, stdout = 128, ""

    monkeypatch.setattr(pr_mod.subprocess, "run", lambda *a, **k: Failed())
    assert pr_mod.reviewer_writable_dirs(outside) == (outside.resolve(),)


def _fake_git(monkeypatch, dirty: bool = False, heads=("6bda6906",)):
    """Stub git: `status` reports a change when `dirty`; `rev-parse` of the fetched ref returns `heads` in turn,
    the last one repeating, as GitHub's pull ref does while it catches up with a push."""
    calls, heads = [], list(heads)

    class Result:
        def __init__(self, stdout=""):
            self.returncode, self.stdout = 0, stdout

    def run(cmd, **_kwargs):
        calls.append(cmd)
        if "status" in cmd:
            return Result(" M backend/app/world.py\n" if dirty else "")
        if cmd[:2] == ["git", "rev-parse"]:
            return Result((heads.pop(0) if len(heads) > 1 else heads[0]) + "\n")
        return Result()

    monkeypatch.setattr(pr_mod.subprocess, "run", run)
    return calls


def test_a_new_review_tree_is_made_at_the_prs_fetched_head(tmp_path, monkeypatch):
    calls = _fake_git(monkeypatch)
    wt = tmp_path / "mantle-bloom-review-950-muse"
    assert pr_mod.prepare_review_tree(950, wt) is True
    assert calls == [
        ["git", "fetch", "origin", "+pull/950/head:refs/remotes/origin/pr/950"],
        ["git", "rev-parse", "refs/remotes/origin/pr/950"],
        ["git", "worktree", "add", "--detach", str(wt), "refs/remotes/origin/pr/950"],
    ]


def test_an_existing_review_tree_moves_to_the_new_head_and_a_changed_one_is_refused(tmp_path, monkeypatch):
    wt = tmp_path / "mantle-bloom-review-950-muse"
    wt.mkdir()
    calls = _fake_git(monkeypatch)
    assert pr_mod.prepare_review_tree(950, wt) is False  # a second round: not handed over at the old commit
    assert calls[-1] == ["git", "-C", str(wt), "checkout", "--detach", "refs/remotes/origin/pr/950"]
    calls = _fake_git(monkeypatch, dirty=True)
    with pytest.raises(RuntimeError, match="has changes"):
        pr_mod.prepare_review_tree(950, wt)
    assert not any("checkout" in cmd for cmd in calls)


def test_the_fetch_waits_for_githubs_pull_ref_to_reach_the_pr_head(tmp_path, monkeypatch):
    wt = tmp_path / "mantle-bloom-review-950-codex"
    wt.mkdir()
    monkeypatch.setattr(pr_mod.time, "sleep", lambda _s: None)
    calls = _fake_git(monkeypatch, heads=("1fae9ce7", "1fae9ce7", "6bda6906"))  # lags two fetches behind the push
    assert pr_mod.prepare_review_tree(950, wt, "6bda69063541ea84803a86fc20e5462e7dc038d1") is False
    assert sum(cmd[:2] == ["git", "fetch"] for cmd in calls) == 3 and calls[-1][-1] == "refs/remotes/origin/pr/950"
    _fake_git(monkeypatch, heads=("1fae9ce7",))  # never catches up: refuse rather than review the old commit
    with pytest.raises(RuntimeError, match="still 1fae9ce7"):
        pr_mod.prepare_review_tree(950, wt, "6bda6906", tries=3)


def test_model_tier_resolution_and_review_brief_comment_only(tmp_path):
    std_req = pr_mod.create_review_request(
        tmp_path,
        pr=960,
        reviewer_specs=["gemini", "codex", "claude", "muse"],
        default_model="standard",
    )
    assert {s.agent: s.model for s in std_req.slots} == {
        "antigravity": "gemini-4-hydrogen-medium",
        "codex": "gpt-6-luna",
        "claude": "sonnet",
        "muse": "muse-wonder-1.0",
    }

    adv_req = pr_mod.create_review_request(
        tmp_path,
        pr=961,
        reviewer_specs=["gemini:advanced", "codex:advanced", "claude:advanced", "muse:advanced"],
    )
    assert {s.agent: s.model for s in adv_req.slots} == {
        "antigravity": "gemini-4-neon-high",
        "codex": "gpt-6.2-sol",
        "claude": "opus",
        "muse": "muse-wonder-1.0",
    }

    brief = pr_mod.format_review_brief(std_req, std_req.slots[0])
    assert "gh pr comment 960" in brief
    assert "do NOT use `gh pr review`" in brief
