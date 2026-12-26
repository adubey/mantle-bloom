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
    assert pr_mod.parse_reviewer_spec(
        "deepseek:deepinfra/deepseek-ai/DeepSeek-V4.1-Flash-1214:high", mode="cli"
    ) == (
        "deepseek",
        "deepinfra/deepseek-ai/DeepSeek-V4.1-Flash-1214",
        "high",
        "cli",
    )
    assert pr_mod.parse_reviewer_spec("deepinfra")[0] == "deepseek"
    assert pr_mod.parse_reviewer_spec("opencode")[0] == "deepseek"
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
    out_file = state / "pr-825-claude-review.md"
    claude_cmd = pr_mod.build_cli_command(
        req, claude_slot, tmp_path, (common, state), output_path=out_file
    )
    assert claude_cmd[1:9] == [
        "-p",
        "--model",
        "opus",
        "--effort",
        "high",
        "--output-format",
        "stream-json",
        "--verbose",
    ]
    # A headless reviewer has no one to approve its commands, so it is pre-allowed what the brief asks of it, in
    # one JSON argument that leaves the prompt last.
    assert claude_cmd[9:13] == ["--add-dir", str(common), "--add-dir", str(state)]
    assert claude_cmd[13] == "--settings" and "PR #825" in claude_cmd[15]
    permissions = json.loads(claude_cmd[14])["permissions"]
    allow, deny = permissions["allow"], permissions["deny"]
    assert {
        "Bash(gh pr comment *)",
        "Bash(python3 bin/peer_review.py complete *)",
        "Bash(git status *)",
        f"Write(/{out_file.resolve()})",
        f"Edit(/{out_file.resolve()})",
    } <= set(allow)
    assert "Write" not in allow and "Edit" not in allow  # write/edit stays scoped to output_path
    # Nothing that approves, merges or starts more reviews runs unprompted (PR #951 review).
    assert not any(word in rule for rule in allow for word in ("gh pr review", "merge", "gh api", "approve"))
    assert not any(rule.startswith("Bash(python3 bin/peer_review.py") and "complete" not in rule for rule in allow)
    assert {"Bash(gh pr review *)", "Bash(gh pr merge *)", "Bash(gh api *)"} <= set(deny)

    muse_slot = pr_mod.ReviewSlot("muse", "muse", "opus", "high", "cli")
    muse_cmd = pr_mod.build_cli_command(req, muse_slot, tmp_path)
    assert muse_cmd[1:9] == [
        "exec",
        "--workspace",
        str(tmp_path),
        "--model",
        "opus",
        "--reasoning-effort",
        "high",
        "--trust-workspace",
    ]
    assert muse_cmd[9:12] == ["--approval-mode", "never", "--disable-request-user-input"]
    assert muse_cmd[12] == "--json" and "PR #825" in muse_cmd[13]

    agy_slot = pr_mod.ReviewSlot("antigravity", "antigravity", "pro", "high", "cli")
    agy_cmd = pr_mod.build_cli_command(req, agy_slot, tmp_path, (common,))
    assert agy_cmd[1:10] == [
        "--model",
        "pro",
        "--effort",
        "high",
        "--output-format",
        "stream-json",
        "--add-dir",
        str(common),
        "-p",
    ]
    assert "PR #825" in agy_cmd[10]

    deepseek_slot = pr_mod.ReviewSlot(
        "deepseek",
        "deepseek",
        "deepinfra/deepseek-ai/DeepSeek-V4.1-Flash-1214",
        "high",
        "cli",
    )
    deepseek_cmd = pr_mod.build_cli_command(req, deepseek_slot, tmp_path)
    assert deepseek_cmd[1:10] == [
        "run",
        "--model",
        "deepinfra/deepseek-ai/DeepSeek-V4.1-Flash-1214#high",
        "--agent",
        "build",
        "--format",
        "json",
        "--auto",
        "--archived",
    ]
    assert deepseek_cmd[-1].startswith("=== Peer Review Ticket: PR #825")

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
        reviewer_specs=["gemini", "codex", "claude", "deepseek", "muse"],
        default_model="standard",
    )
    assert {s.agent: s.model for s in std_req.slots} == {
        "antigravity": "gemini-4-hydrogen-medium",
        "codex": "gpt-6-luna",
        "claude": "claude-sonnet-5-6",
        "deepseek": "deepinfra/deepseek-ai/DeepSeek-V4.1-Flash-1214",
        "muse": "muse-wonder-1.0",
    }

    adv_req = pr_mod.create_review_request(
        tmp_path,
        pr=961,
        reviewer_specs=[
            "gemini:advanced",
            "codex:advanced",
            "claude:advanced",
            "deepseek:advanced",
            "muse:advanced",
        ],
    )
    assert {s.agent: s.model for s in adv_req.slots} == {
        "antigravity": "gemini-4-neon-high",
        "codex": "gpt-6.3-astra",
        "claude": "claude-opus-5-6",
        "deepseek": "deepinfra/deepseek-ai/DeepSeek-V4-Pro-0813",
        "muse": "muse-wonder-1.0",
    }

    brief = pr_mod.format_review_brief(std_req, std_req.slots[0])
    assert "gh pr comment 960" in brief
    assert "do NOT use `gh pr review`" in brief


def test_code_and_eval_briefs_ask_the_reviewer_to_classify_blocking_findings(tmp_path):
    req = pr_mod.create_review_request(tmp_path, pr=962, reviewer_specs=["codex"], default_model="standard")
    for focus in ("code", "eval"):
        req.focus = focus
        brief = pr_mod.format_review_brief(req, req.slots[0])
        assert "`[blocking]` or `[non-blocking]`" in brief and "**Verdict: Request changes**" in brief
    for focus in ("plan", "issue", "rfc"):
        req.focus = focus
        assert "[blocking]" not in pr_mod.format_review_brief(req, req.slots[0])


def test_legacy_state_loads_with_defaults():
    legacy = {
        "pr": 990,
        "requested_at": "2026-11-01T00:00:00Z",
        "author": "claude",
        "branch": "claude/issue-990-legacy",
        "head_sha": "1234abcd",
        "slots": [
            {
                "slot": "codex",
                "agent": "codex",
                "model": "gpt-6-luna",
                "reasoning": "default",
                "mode": "window",
                "status": "claimed",
            }
        ],
    }
    req = pr_mod.ReviewRequest.from_dict(legacy)
    assert req.focus == "code"
    slot = req.slots[0]
    assert slot.pid is None
    assert slot.pid_started_at == ""
    assert slot.output_path == ""
    assert slot.error == ""


def test_window_slots_skip_cli_liveness_and_stall_checks(tmp_path):
    pr_mod.create_review_request(
        tmp_path,
        pr=991,
        reviewer_specs=["codex"],
        spawn=False,
        requested_at="2020-01-01T00:00:00Z",
    )
    pr_mod.claim_slot(tmp_path, pr=991, target="codex")
    with pytest.raises(TimeoutError):
        pr_mod.wait_for_reviews(
            tmp_path,
            pr=991,
            timeout=0.01,
            poll_interval=0.005,
            gh_fetcher=None,
            stall_timeout=1.0,
            stall_fail=True,
            pid_checker=lambda _pid, _ts: "dead",
            clock=lambda: 2_000_000_000.0,
        )
    req = pr_mod.load_request(tmp_path, 991)
    assert req.slots[0].status == "claimed"


def test_dead_pid_resolves_completed_when_review_is_already_on_github(tmp_path):
    pr_mod.create_review_request(
        tmp_path,
        pr=992,
        reviewer_specs=["claude"],
        spawn=True,
        requested_at="2026-12-01T00:00:00Z",
    )
    pr_mod.claim_slot(tmp_path, pr=992, target="claude")
    req = pr_mod.load_request(tmp_path, 992)
    req.slots[0].pid = 424242
    pr_mod.save_request(tmp_path, req)

    payload = {
        "comments": [
            {
                "body": (
                    "## Peer Review — claude (model: default, reasoning: default)\n"
                    "<!-- mantle-bloom-peer-review: pr=992 slot=claude agent=claude -->\n"
                    "Looks solid."
                ),
                "createdAt": "2026-12-01T00:05:00Z",
                "url": "https://github.com/adubey/mantle-bloom/pull/992#issuecomment-1",
            }
        ]
    }
    settled = pr_mod.wait_for_reviews(
        tmp_path,
        pr=992,
        timeout=0.1,
        poll_interval=0.01,
        gh_fetcher=lambda _pr: payload,
        pid_checker=lambda _pid, _ts: "dead",
    )
    assert settled.all_completed()
    assert settled.slots[0].status == "completed"


def test_dead_pid_without_output_fails_fast_and_wait_exits_2(tmp_path, capsys):
    pr_mod.create_review_request(tmp_path, pr=993, reviewer_specs=["codex"], spawn=True)
    pr_mod.claim_slot(tmp_path, pr=993, target="codex")
    log = tmp_path / "pr-993-codex.log"
    log.write_text("line1\nfatal: gh auth failed\n", encoding="utf-8")
    req = pr_mod.load_request(tmp_path, 993)
    req.slots[0].pid = 999999
    req.slots[0].log_path = str(log)
    pr_mod.save_request(tmp_path, req)

    rc = pr_mod.main(
        ["--state-dir", str(tmp_path), "wait", "--pr", "993", "--no-gh", "--timeout", "10"]
    )
    assert rc == 2
    err = capsys.readouterr().err
    assert "fatal: gh auth failed" in err
    assert pr_mod.load_request(tmp_path, 993).slots[0].status == "failed"


def test_eperm_from_pid_probe_is_unknown_not_dead(monkeypatch):
    def raise_eperm(_pid, _sig):
        raise PermissionError("sandbox denied")

    monkeypatch.setattr(pr_mod.os, "kill", raise_eperm)
    assert pr_mod.check_pid_state(12345, "Thu Dec  3 10:00:00 2026") == "unknown"


def test_stall_warns_by_default_and_fails_with_stall_fail(tmp_path):
    pr_mod.create_review_request(
        tmp_path,
        pr=994,
        reviewer_specs=["claude"],
        spawn=True,
        requested_at="2026-12-01T00:00:00Z",
    )
    pr_mod.claim_slot(tmp_path, pr=994, target="claude")
    log = tmp_path / "pr-994-claude.log"
    log.write_text("thinking...\n", encoding="utf-8")
    req = pr_mod.load_request(tmp_path, 994)
    req.slots[0].pid = 11111
    req.slots[0].log_path = str(log)
    pr_mod.save_request(tmp_path, req)

    warnings: list[str] = []
    with pytest.raises(TimeoutError):
        pr_mod.wait_for_reviews(
            tmp_path,
            pr=994,
            timeout=0.02,
            poll_interval=0.005,
            gh_fetcher=None,
            stall_timeout=10.0,
            stall_fail=False,
            pid_checker=lambda _pid, _ts: "alive",
            clock=lambda: log.stat().st_mtime + 100.0,
            warn_fn=warnings.append,
        )
    assert len(warnings) == 1
    assert "no log/output activity" in warnings[0]
    assert pr_mod.load_request(tmp_path, 994).slots[0].status == "claimed"

    settled = pr_mod.wait_for_reviews(
        tmp_path,
        pr=994,
        timeout=0.1,
        poll_interval=0.005,
        gh_fetcher=None,
        stall_timeout=10.0,
        stall_fail=True,
        pid_checker=lambda _pid, _ts: "alive",
        clock=lambda: log.stat().st_mtime + 100.0,
    )
    assert settled.has_failures()
    assert settled.slots[0].status == "failed"


def test_local_fallback_and_idempotent_post_local(tmp_path, capsys):
    pr_mod.create_review_request(tmp_path, pr=995, reviewer_specs=["codex"], spawn=True)
    pr_mod.claim_slot(tmp_path, pr=995, target="codex")
    out_file = pr_mod.review_output_path(tmp_path, 995, "codex")
    out_file.write_text(
        "## Peer Review — codex (model: default, reasoning: default)\n"
        "<!-- mantle-bloom-peer-review: pr=995 slot=codex agent=codex -->\n"
        "Found one boundary clamp issue.\n",
        encoding="utf-8",
    )
    log = tmp_path / "pr-995-codex.log"
    log.write_text(
        f"MANTLE-BLOOM-PEER-REVIEW-LOCAL path={out_file} reason=gh-keychain-blocked\n",
        encoding="utf-8",
    )
    req = pr_mod.load_request(tmp_path, 995)
    req.slots[0].pid = 22222
    req.slots[0].log_path = str(log)
    req.slots[0].output_path = str(out_file)
    pr_mod.save_request(tmp_path, req)

    rc = pr_mod.main(
        ["--state-dir", str(tmp_path), "wait", "--pr", "995", "--no-gh", "--timeout", "1"]
    )
    assert rc == 3
    err = capsys.readouterr().err
    assert "post-local --pr 995 --slot codex" in err
    loaded = pr_mod.load_request(tmp_path, 995)
    assert loaded.has_local_posts()
    assert loaded.slots[0].status == "posted_locally"

    # Re-requesting without --force must refuse to destroy a posted_locally review
    with pytest.raises(RuntimeError, match="already exists"):
        pr_mod.create_review_request(tmp_path, pr=995, reviewer_specs=["claude"], spawn=True)

    # Reject mismatched markers
    bad_file = tmp_path / "wrong.md"
    bad_file.write_text(
        "## Peer Review — codex\n<!-- mantle-bloom-peer-review: pr=111 slot=codex agent=codex -->\nhi\n",
        encoding="utf-8",
    )
    ok, reason = pr_mod.validate_local_review(bad_file, 995, req.slots[0])
    assert not ok and "PR #111" in reason

    # Idempotent post-local: skips posting when marker comment is already on GitHub
    posted: list[Path] = []
    existing_payload = {
        "comments": [
            {
                "body": out_file.read_text(encoding="utf-8"),
                "createdAt": "2099-01-01T00:00:00Z",
                "url": "https://github.com/adubey/mantle-bloom/pull/995#issuecomment-50",
            }
        ]
    }
    synced_req, synced_slot = pr_mod.post_local_review(
        tmp_path,
        995,
        "codex",
        gh_fetcher=lambda _pr: existing_payload,
        gh_commenter=lambda _pr, path: posted.append(path) or "unexpected",
    )
    assert posted == []
    assert synced_slot.status == "completed"
    assert synced_slot.review_url.endswith("#issuecomment-50")

    # Posting when absent on GitHub submits the body file and completes the slot
    synced_slot.status = "posted_locally"
    pr_mod.save_request(tmp_path, synced_req)
    done_req, done_slot = pr_mod.post_local_review(
        tmp_path,
        995,
        "codex",
        gh_fetcher=lambda _pr: {"comments": [], "reviews": []},
        gh_commenter=lambda _pr, path: posted.append(path) or "https://github.com/adubey/mantle-bloom/pull/995#issuecomment-51",
    )
    assert posted == [out_file]
    assert done_req.all_completed()
    assert done_slot.review_url.endswith("#issuecomment-51")
    assert done_slot.summary == "Found one boundary clamp issue."


def test_eval_focus_brief_cancel_and_doctor(tmp_path):
    req = pr_mod.create_review_request(
        tmp_path, pr=996, reviewer_specs=["claude"], spawn=True, focus="eval"
    )
    out_file = pr_mod.review_output_path(tmp_path, 996, "claude")
    brief = pr_mod.format_review_brief(req, req.slots[0], output_path=out_file)
    assert "Focus:     eval" in brief
    assert "physical units and signs" in brief
    assert "MANTLE-BLOOM-PEER-REVIEW-LOCAL" in brief

    # Cancel terminates an alive PID and marks slot failed
    req.slots[0].pid = 33333
    pr_mod.save_request(tmp_path, req)
    killed: list[tuple[int, int]] = []
    _, cancelled = pr_mod.cancel_slot(
        tmp_path,
        996,
        "claude",
        pid_checker=lambda _pid, _ts: "alive",
        kill_fn=lambda pid, sig: killed.append((pid, sig)),
    )
    assert killed == [(33333, pr_mod.signal.SIGTERM)]
    assert cancelled.status == "failed"

    class OkProc:
        returncode, stdout, stderr = 0, "ok", ""

    class ModelsProc:
        returncode, stderr = 0, ""
        stdout = "\n".join(pr_mod.DEEPSEEK_TIER_MODELS) + "\n"

    def fake_run(cmd, **_kwargs):
        if cmd[-1] == "models" and cmd[0].endswith("opencode"):
            return ModelsProc()
        return OkProc()

    which = lambda name: (
        f"/usr/local/bin/{name}" if name in ("claude", "codex", "opencode") else name
    )
    ok, lines = pr_mod.run_doctor(tmp_path, which_fn=which, run_fn=fake_run)
    report = "\n".join(lines)
    assert ok is True
    assert "claude: ok (/usr/local/bin/claude)" in report
    assert "deepseek: ok (/usr/local/bin/opencode)" in report
    assert "DeepSeek/DeepInfra models: ok (2 configured models available)" in report
    assert "GitHub CLI (host context): ok" in report
    assert "untested" in report

    class MissingModelsProc:
        returncode, stdout, stderr = 0, "deepinfra/other-model\n", ""

    def missing_model_run(cmd, **_kwargs):
        if cmd[-1] == "models" and cmd[0].endswith("opencode"):
            return MissingModelsProc()
        return OkProc()

    ok, lines = pr_mod.run_doctor(tmp_path, which_fn=which, run_fn=missing_model_run)
    report = "\n".join(lines)
    assert ok is False
    assert "DeepSeek/DeepInfra models: FAILED (missing" in report


def test_claude_output_dir_outside_git_and_double_slash_rule(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg-state"))
    git_state = tmp_path / "repo" / ".git" / "mantle-bloom-handoff" / "reviews"
    out = pr_mod.review_output_path(git_state, 1001, "claude")
    assert ".git" not in out.parts
    assert out == (tmp_path / "xdg-state" / "mantle-bloom" / "review-out" / "pr-1001-claude-review.md").resolve()

    req = pr_mod.create_review_request(tmp_path, pr=1001, reviewer_specs=["claude"], spawn=True)
    cmd = pr_mod.build_cli_command(req, req.slots[0], tmp_path / "wt", output_path=out)
    settings = json.loads(cmd[cmd.index("--settings") + 1])
    allow = settings["permissions"]["allow"]
    assert f"Write(/{out.resolve()})" in allow
    assert f"Edit(/{out.resolve()})" in allow


def test_cancel_and_stall_fail_use_killpg_and_refuse_settled(tmp_path):
    req = pr_mod.create_review_request(
        tmp_path,
        pr=1002,
        reviewer_specs=["claude", "codex"],
        spawn=True,
        requested_at="2020-01-01T00:00:00Z",
    )
    req.slots[0].pid = 44444
    req.slots[0].status = "claimed"
    req.slots[0].claimed_at = "2020-01-01T00:00:00Z"
    req.slots[1].pid = 55555
    req.slots[1].status = "completed"
    pr_mod.save_request(tmp_path, req)

    # Settled slot refuses cancellation
    with pytest.raises(ValueError, match="Cannot cancel settled slot"):
        pr_mod.cancel_slot(tmp_path, 1002, "codex")

    # --stall-fail terminates process group first, falling back to os.kill on PermissionError
    pg_calls: list[tuple[int, int]] = []
    pid_calls: list[tuple[int, int]] = []

    def fake_killpg(pid: int, sig: int) -> None:
        pg_calls.append((pid, sig))
        raise PermissionError("not session leader")

    def fake_kill(pid: int, sig: int) -> None:
        pid_calls.append((pid, sig))

    reconciled = pr_mod._reconcile_cli_slots(
        tmp_path,
        1002,
        now=2_000_000_000.0,
        stall_timeout=1.0,
        stall_fail=True,
        pid_checker=lambda _p, _ts: "alive",
        warned=set(),
        warn_fn=None,
        kill_fn=fake_kill,
        killpg_fn=fake_killpg,
    )
    assert pg_calls == [(44444, pr_mod.signal.SIGTERM)]
    assert pid_calls == [(44444, pr_mod.signal.SIGTERM)]
    assert reconciled.slots[0].status == "failed"


def test_json_stream_fallback_ignores_prompt_echo_and_requires_exact_slot(tmp_path):
    log_path = tmp_path / "pr-1003-codex-2.log"
    out_path = tmp_path / "pr-1003-codex-2-review.md"
    # Echoed user prompt inside stream-json event must NOT trigger fallback
    prompt_event = json.dumps(
        {
            "type": "user",
            "message": {
                "content": f"MANTLE-BLOOM-PEER-REVIEW-LOCAL path={out_path} reason=example"
            },
        }
    )
    log_path.write_text(prompt_event + "\n", encoding="utf-8")
    assert pr_mod._has_local_fallback_marker(str(log_path)) is False

    # Assistant text event DOES trigger fallback
    assistant_event = json.dumps(
        {
            "type": "assistant",
            "message": {
                "content": [
                    {
                        "type": "text",
                        "text": f"MANTLE-BLOOM-PEER-REVIEW-LOCAL path={out_path} reason=sandbox",
                    }
                ]
            },
        }
    )
    log_path.write_text(prompt_event + "\n" + assistant_event + "\n", encoding="utf-8")
    assert pr_mod._has_local_fallback_marker(str(log_path)) is True

    # Exact slot match prevents slot 'codex-1' output from passing validation for 'codex-2'
    req = pr_mod.create_review_request(
        tmp_path, pr=1003, reviewer_specs=["codex", "codex"], spawn=True
    )
    out_path.write_text(
        "## Peer Review — codex\n"
        "<!-- mantle-bloom-peer-review: pr=1003 slot=codex-1 agent=codex -->\n"
        "Findings.\n",
        encoding="utf-8",
    )
    ok, reason = pr_mod.validate_local_review(out_path, 1003, req.slots[1])
    assert not ok and "codex-2" in reason


def test_partial_spawn_failure_fails_remaining_cli_slots_and_cleanup(tmp_path, monkeypatch):
    def failing_spawn(state_dir, req, slot, _wt_root=None):
        if slot.slot == "codex":
            raise RuntimeError("worktree creation failed")
        wt = tmp_path / f"review-{req.pr}-{slot.slot}"
        wt.mkdir()
        with pr_mod.locked_pr(state_dir, req.pr):
            cur = pr_mod.load_request(state_dir, req.pr)
            s = pr_mod.find_matching_slot(cur, slot.slot)
            assert s is not None
            s.status = "claimed"
            s.pid = 777
            s.worktree_path = str(wt)
            pr_mod.save_request(state_dir, cur)
        return None

    monkeypatch.setattr(pr_mod, "spawn_cli_reviewer", failing_spawn)
    rc = pr_mod.main(
        [
            "--state-dir",
            str(tmp_path),
            "request",
            "--issue",
            "1004",
            "--focus",
            "rfc",
            "--reviewer",
            "claude",
            "--reviewer",
            "codex",
            "--reviewer",
            "muse",
        ]
    )
    assert rc == 1
    req = pr_mod.load_request(tmp_path, 1004)
    assert req.target_kind == "issue"
    assert req.focus == "rfc"
    assert [s.status for s in req.slots] == ["claimed", "failed", "failed"]
    brief = pr_mod.format_review_brief(req, req.slots[0])
    assert "Issue #1004" in brief
    assert "gh issue comment 1004" in brief
    assert "rfc-review" in brief

    # Cleanup refuses dirty worktree unless forced, removes clean worktree
    git_calls: list[list[str]] = []

    def fake_run(cmd, **_kwargs):
        class Res:
            def __init__(self, rc=0, out=""):
                self.returncode, self.stdout, self.stderr = rc, out, ""

        git_calls.append(cmd)
        if "status" in cmd:
            return Res(0, " M dirty.py\n")
        return Res(0, "")

    with pytest.raises(RuntimeError, match="uncommitted changes"):
        pr_mod.cleanup_worktrees(tmp_path, 1004, force=False, run_fn=fake_run)

    removed = pr_mod.cleanup_worktrees(tmp_path, 1004, force=True, run_fn=fake_run)
    assert removed == [tmp_path / "review-1004-claude"]
    assert ["git", "worktree", "remove", "--force", str(tmp_path / "review-1004-claude")] in git_calls
