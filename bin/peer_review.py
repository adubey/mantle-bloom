#!/usr/bin/env python3
"""Coordinate independent multi-agent PR reviews across open windows or CLIs (#829, #1140).

An author agent requests two (or more) independent reviews on a PR, specifying each
reviewer's agent (`antigravity`, `claude`, `codex`, `deepseek`, `muse`), model, and reasoning level.
`deepseek` runs DeepSeek through the OpenCode CLI (`opencode run`).
Headless CLI spawning in detached worktrees is the default; pass `--no-spawn` to use
already-open windows (`listen` or `claim`) instead.

Each reviewer inspects the PR independently, posts its findings on GitHub with a standard
`## Peer Review` header, and marks its slot complete (`complete`). If sandbox or auth
limits block GitHub posting, a headless reviewer writes its review to a local state-dir file
and exits cleanly so `wait` wakes immediately (`posted_locally`) and the author can run
`post-local` in host context. Meanwhile, `wait` monitors spawned reviewer processes and
reports failures or stalls instead of hanging silently.
See .agents/skills/peer-review/SKILL.md for the full procedure.

    bin/peer_review.py doctor
    bin/peer_review.py request (--pr N | --issue N) --reviewer AGENT[:MODEL[:REASONING]] [--focus ...] [...]
    bin/peer_review.py listen --agent AGENT [--model M] [--reasoning R]
    bin/peer_review.py claim (--pr N | --issue N) --slot SLOT_OR_AGENT [--model M] [--reasoning R]
    bin/peer_review.py complete (--pr N | --issue N) --slot SLOT_OR_AGENT [--url URL] [--summary TEXT]
    bin/peer_review.py post-local (--pr N | --issue N) --slot SLOT_OR_AGENT
    bin/peer_review.py cancel (--pr N | --issue N) --slot SLOT_OR_AGENT
    bin/peer_review.py wait (--pr N | --issue N) [--timeout SEC] [--stall-timeout SEC] [--stall-fail]
    bin/peer_review.py cleanup (--pr N | --issue N) [--force]
    bin/peer_review.py status [--pr N | --issue N] [--json]

Standard library only, so any agent can run it without activating a worktree venv.
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator

AGENT_ALIASES = {
    "agy": "antigravity",
    "antigravity": "antigravity",
    "gemini": "antigravity",
    "claude": "claude",
    "claude-code": "claude",
    "codex": "codex",
    "deepseek": "deepseek",
    "deepinfra": "deepseek",
    "opencode": "deepseek",
    "muse": "muse",
    "muse-code": "muse",
}

MODEL_TIERS: dict[str, dict[str, str]] = {
    "standard": {
        "antigravity": "gemini-4-hydrogen-medium",
        "codex": "gpt-6-luna",
        "claude": "claude-sonnet-5-6",
        "deepseek": "deepinfra/deepseek-ai/DeepSeek-V4.1-Flash-1214",
        "muse": "muse-wonder-1.0",
    },
    "advanced": {
        "antigravity": "gemini-4-neon-high",
        "codex": "gpt-6.3-astra",
        "claude": "claude-opus-5-6",
        "deepseek": "deepinfra/deepseek-ai/DeepSeek-V4-Pro-0813",
        "muse": "muse-wonder-1.0",
    },
}

DEEPSEEK_TIER_MODELS = tuple(
    dict.fromkeys(MODEL_TIERS[tier]["deepseek"] for tier in MODEL_TIERS)
)

HEADER_RE = re.compile(
    r"^##\s+(?:Peer\s+Review|Code\s+review)\s*(?:—|--|-|:|\()\s*([a-zA-Z0-9_-]+)",
    re.IGNORECASE | re.MULTILINE,
)
MARKER_RE = re.compile(
    r"<!--\s*mantle-bloom-peer-review:\s*pr=(\d+)\s+slot=([^\s>]+)\s+agent=([^\s>]+)\s*-->"
)
LOCAL_FALLBACK_RE = re.compile(
    r"^MANTLE-BLOOM-PEER-REVIEW-LOCAL\s+path=(.+?)\s+reason=(.+)$",
    re.MULTILINE,
)
VALID_FOCUS = ("code", "eval", "rfc", "issue", "plan")
SETTLED_STATUSES = ("completed", "posted_locally", "failed")


@dataclass
class ReviewSlot:
    slot: str
    agent: str
    model: str
    reasoning: str
    mode: str
    status: str = "pending"
    claimed_at: str = ""
    completed_at: str = ""
    review_url: str = ""
    summary: str = ""
    pid: int | None = None
    pid_started_at: str = ""
    log_path: str = ""
    output_path: str = ""
    worktree_path: str = ""
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "slot": self.slot,
            "agent": self.agent,
            "model": self.model,
            "reasoning": self.reasoning,
            "mode": self.mode,
            "status": self.status,
            "claimed_at": self.claimed_at,
            "completed_at": self.completed_at,
            "review_url": self.review_url,
            "summary": self.summary,
            "pid": self.pid,
            "pid_started_at": self.pid_started_at,
            "log_path": self.log_path,
            "output_path": self.output_path,
            "worktree_path": self.worktree_path,
            "error": self.error,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ReviewSlot:
        raw_pid = data.get("pid")
        return cls(
            slot=str(data["slot"]),
            agent=str(data["agent"]),
            model=str(data.get("model", "default")),
            reasoning=str(data.get("reasoning", "default")),
            mode=str(data.get("mode", "window")),
            status=str(data.get("status", "pending")),
            claimed_at=str(data.get("claimed_at", "")),
            completed_at=str(data.get("completed_at", "")),
            review_url=str(data.get("review_url", "")),
            summary=str(data.get("summary", "")),
            pid=int(raw_pid) if raw_pid is not None else None,
            pid_started_at=str(data.get("pid_started_at", "")),
            log_path=str(data.get("log_path", "")),
            output_path=str(data.get("output_path", "")),
            worktree_path=str(data.get("worktree_path", "")),
            error=str(data.get("error", "")),
        )


@dataclass
class ReviewRequest:
    pr: int
    requested_at: str
    author: str
    branch: str
    head_sha: str
    slots: list[ReviewSlot]
    focus: str = "code"
    target_kind: str = "pr"

    def to_dict(self) -> dict[str, Any]:
        return {
            "pr": self.pr,
            "requested_at": self.requested_at,
            "author": self.author,
            "branch": self.branch,
            "head_sha": self.head_sha,
            "focus": self.focus,
            "target_kind": self.target_kind,
            "slots": [s.to_dict() for s in self.slots],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ReviewRequest:
        return cls(
            pr=int(data["pr"]),
            requested_at=str(data["requested_at"]),
            author=str(data.get("author", "")),
            branch=str(data.get("branch", "")),
            head_sha=str(data.get("head_sha", "")),
            focus=str(data.get("focus", "code") or "code"),
            target_kind=str(data.get("target_kind", "pr") or "pr"),
            slots=[ReviewSlot.from_dict(item) for item in data.get("slots", [])],
        )

    def all_completed(self) -> bool:
        return bool(self.slots) and all(s.status == "completed" for s in self.slots)

    def all_settled(self) -> bool:
        return bool(self.slots) and all(s.status in SETTLED_STATUSES for s in self.slots)

    def has_failures(self) -> bool:
        return any(s.status == "failed" for s in self.slots)

    def has_local_posts(self) -> bool:
        return any(s.status == "posted_locally" for s in self.slots)


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(ts: str) -> datetime | None:
    if not ts:
        return None
    cleaned = ts.strip()
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(cleaned)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None


def canonical_agent(name: str) -> str:
    cleaned = name.strip().lower()
    if not cleaned:
        raise ValueError("Agent name cannot be empty")
    return AGENT_ALIASES.get(cleaned, cleaned)


def resolve_model(agent: str, model: str) -> str:
    """Resolve a tier alias ('standard' or 'advanced') to the agent's model ID."""
    tier = MODEL_TIERS.get(model.strip().lower())
    if tier is not None:
        return tier.get(agent, model)
    return model


def parse_reviewer_spec(spec: str, mode: str = "window") -> tuple[str, str, str, str]:
    """Parse 'agent[:model[:reasoning]]' into (agent, model, reasoning, mode)."""
    parts = [p.strip() for p in spec.split(":")]
    if not parts or not parts[0]:
        raise ValueError(f"Invalid reviewer specification: {spec!r}")
    if len(parts) > 3:
        raise ValueError(
            f"Reviewer specification {spec!r} has too many colons; expected AGENT[:MODEL[:REASONING]]"
        )
    agent = canonical_agent(parts[0])
    model = parts[1] if len(parts) >= 2 and parts[1] else "default"
    reasoning = parts[2] if len(parts) == 3 and parts[2] else "default"
    return agent, model, reasoning, mode


def assign_slots(specs: list[tuple[str, str, str, str]]) -> list[ReviewSlot]:
    counts: dict[str, int] = {}
    for agent, _, _, _ in specs:
        counts[agent] = counts.get(agent, 0) + 1
    seen: dict[str, int] = {}
    slots: list[ReviewSlot] = []
    for agent, model, reasoning, mode in specs:
        seen[agent] = seen.get(agent, 0) + 1
        slot_name = agent if counts[agent] == 1 else f"{agent}-{seen[agent]}"
        slots.append(
            ReviewSlot(
                slot=slot_name,
                agent=agent,
                model=model,
                reasoning=reasoning,
                mode=mode,
            )
        )
    return slots


def default_state_dir(cwd: Path | None = None) -> Path:
    env_dir = os.environ.get("MANTLE_BLOOM_REVIEWS_DIR")
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    proc = subprocess.run(
        ["git", "rev-parse", "--git-common-dir"],
        cwd=str(cwd) if cwd else None,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            "Could not resolve git common dir; run inside a git checkout or pass --state-dir"
        )
    common = Path(proc.stdout.strip())
    if not common.is_absolute():
        base = cwd if cwd is not None else Path.cwd()
        common = (base / common).resolve()
    return common / "mantle-bloom-handoff" / "reviews"


def pr_file(state_dir: Path, pr: int) -> Path:
    return state_dir / f"pr-{pr}.json"


def lock_file(state_dir: Path, pr: int) -> Path:
    return state_dir / f"pr-{pr}.lock"


@contextmanager
def locked_pr(state_dir: Path, pr: int) -> Iterator[None]:
    state_dir.mkdir(parents=True, exist_ok=True)
    lpath = lock_file(state_dir, pr)
    with lpath.open("a+", encoding="utf-8") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def load_request(state_dir: Path, pr: int) -> ReviewRequest:
    path = pr_file(state_dir, pr)
    if not path.exists():
        raise FileNotFoundError(f"No review request found for PR #{pr} at {path.name}")
    data = json.loads(path.read_text(encoding="utf-8"))
    return ReviewRequest.from_dict(data)


def save_request(state_dir: Path, req: ReviewRequest) -> Path:
    state_dir.mkdir(parents=True, exist_ok=True)
    target = pr_file(state_dir, req.pr)
    fd, tmp_name = tempfile.mkstemp(prefix=f".pr-{req.pr}-", suffix=".tmp", dir=str(state_dir))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(req.to_dict(), handle, indent=2, sort_keys=True)
            handle.write("\n")
        os.replace(tmp_name, target)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise
    return target


def find_matching_slot(
    req: ReviewRequest,
    target: str,
    require_pending: bool = False,
) -> ReviewSlot | None:
    norm = canonical_agent(target)
    # 1. Exact match on slot name
    for slot in req.slots:
        if slot.slot.lower() == target.lower():
            if not require_pending or slot.status == "pending":
                return slot

    # 2. Match by agent name
    matching_slots = [s for s in req.slots if s.agent == norm]
    if len(matching_slots) == 1:
        s = matching_slots[0]
        if not require_pending or s.status == "pending":
            return s
    elif len(matching_slots) > 1:
        # If multiple slots belong to the same agent, pick the first pending slot
        for s in matching_slots:
            if s.status == "pending":
                return s
        if not require_pending:
            # If not requiring pending, exact slot name was needed above
            return None
    return None


def review_header(slot: ReviewSlot) -> str:
    return (
        f"## Peer Review — {slot.agent} (model: {slot.model}, reasoning: {slot.reasoning})\n"
        f"<!-- mantle-bloom-peer-review: pr={{pr}} slot={slot.slot} agent={slot.agent} -->"
    )


def target_label(target_kind: str) -> str:
    return "Issue" if target_kind == "issue" else "PR"


def target_flag(target_kind: str) -> str:
    return "--issue" if target_kind == "issue" else "--pr"


def review_output_dir(state_dir: Path) -> Path:
    """Local fallback output dir outside `.git/` so sandboxed tools (e.g. Claude Write) can write to it."""
    resolved = state_dir.resolve()
    if ".git" not in resolved.parts:
        return resolved
    xdg = os.environ.get("XDG_STATE_HOME")
    base = Path(xdg).expanduser() if xdg else Path.home() / ".local" / "state"
    return (base / "mantle-bloom" / "review-out").resolve()


def review_output_path(state_dir: Path, pr: int, slot: str) -> Path:
    """Dedicated local review output path (never inside the review worktree or `.git/`)."""
    return review_output_dir(state_dir) / f"pr-{pr}-{slot}-review.md"


_FOCUS_CHECKLISTS: dict[str, tuple[str, ...]] = {
    "code": (
        "2. When the author reports tests passing, do not rerun the full suite; focus on",
        "   model invariants, conservation, units, save compatibility, and targeted checks.",
    ),
    "eval": (
        "2. Focus on diagnostic and evaluation soundness rather than cosmetic code style:",
        "   check physical units and signs, indexing/grid boundaries, metric validity against",
        "   the gate or hypothesis, baseline/commit/step-size comparability, held-out seed",
        "   isolation, and any silent clipping, NaNs, or stale worktree imports.",
    ),
    "rfc": (
        "2. Focus on scientific and architectural soundness (and `.agents/skills/rfc-review/SKILL.md`):",
        "   check conservation/physical principles, falsifiable gates and quantitative targets,",
        "   competing hypotheses, cross-module couplings, and unresolved open questions.",
    ),
    "issue": (
        "2. Focus on issue clarity and readiness for implementation:",
        "   verify problem framing, stated root cause against current code, scope boundaries,",
        "   acceptance criteria, and alignment with project principles and metrics.",
    ),
    "plan": (
        "2. Focus on execution-plan soundness:",
        "   verify step ordering and dependencies, unstated assumptions or failure modes,",
        "   re-plan/rollback triggers, referenced file/symbol paths, and verification rigor.",
    ),
}


_BLOCKING_CLASSIFICATION: tuple[str, ...] = (
    "   Classify every finding yourself, so the author need not guess. Start the review with",
    "   `**Verdict: Approve**`, `**Verdict: Approve with notes**` or `**Verdict: Request changes**`,",
    "   and label each finding `[blocking]` or `[non-blocking]`. A finding is blocking if it is a",
    "   correctness, conservation, units or save-compatibility bug; a deviation from the issue's",
    "   acceptance criteria or the plan; missing tests for new behaviour (or tests that pass without",
    "   the fix); a broken quality gate; or something you believe must be fixed before merge.",
    "   Style, naming, optional suggestions and speculation are non-blocking. Give each blocking",
    "   finding a file and line (or command) and a concrete failure scenario. Say \"Request",
    "   changes\" if and only if at least one finding is blocking.",
)
# The classification is for reviews of code and diagnostics; plan, issue and RFC reviews judge
# soundness and readiness, which their own checklists describe.
_CLASSIFIED_FOCUSES = ("code", "eval")


def format_review_brief(
    req: ReviewRequest, slot: ReviewSlot, output_path: Path | None = None
) -> str:
    header = review_header(slot).format(pr=req.pr)
    out = output_path or (Path(slot.output_path) if slot.output_path else None)
    label = target_label(req.target_kind)
    flag = target_flag(req.target_kind)
    step2 = _FOCUS_CHECKLISTS.get(req.focus, _FOCUS_CHECKLISTS["code"])
    if req.target_kind == "issue":
        step1 = [
            f"1. Review {label} #{req.pr} independently via `gh issue view {req.pr}` and inspect",
            "   referenced files, RFCs, or plans in your detached worktree.",
        ]
        comment_inst = (
            f"3. Post your review as an issue comment (`gh issue comment {req.pr} --body-file <file>`)"
        )
    else:
        step1 = [
            "1. Review the PR independently in a detached read-only worktree or via `gh pr diff`.",
        ]
        comment_inst = (
            f"3. Post your review as a PR comment on GitHub (`gh pr comment {req.pr} --body-file <file>`;\n"
            "   do NOT use `gh pr review`)"
        )
    lines = [
        f"=== Peer Review Ticket: {label} #{req.pr} (slot: {slot.slot}) ===",
        f"Agent:     {slot.agent}",
        f"Model:     {slot.model}",
        f"Reasoning: {slot.reasoning}",
        f"Focus:     {req.focus}",
        f"Branch:    {req.branch or f'(see {label})'}",
        f"Head SHA:  {req.head_sha or f'(see {label})'}",
        "",
        "Instructions:",
        *step1,
        "   Do not read or rely on other peer review comments posted after this request.",
        *step2,
        *(_BLOCKING_CLASSIFICATION if req.focus in _CLASSIFIED_FOCUSES else ()),
        f"{comment_inst} beginning with these exact two lines:",
        f"   {header.splitlines()[0]}",
        f"   {header.splitlines()[1]}",
        "4. Notify the author agent by marking your slot complete:",
        f"   python3 bin/peer_review.py complete {flag} {req.pr} --slot {slot.slot} "
        '--url "<comment-url>" --summary "<verdict and the number of blocking findings>"',
    ]
    if out is not None:
        fallback_cmd = "gh issue comment" if req.target_kind == "issue" else "gh pr comment"
        lines.extend(
            [
                f"5. Local fallback if `{fallback_cmd}` or `complete` fails (sandbox/auth/network):",
                f"   Write your complete review (including the two exact header lines above) to `{out}`,",
                f"   print `MANTLE-BLOOM-PEER-REVIEW-LOCAL path={out} reason=<short-reason>` to stdout,",
                "   and exit cleanly so the calling agent can post it from host context.",
            ]
        )
    return "\n".join(lines)


def format_open_window_prompt(req: ReviewRequest, slot: ReviewSlot) -> str:
    label = target_label(req.target_kind)
    return (
        f"Use the peer-review skill to review {label} #{req.pr} as slot '{slot.slot}' "
        f"(agent: {slot.agent}, model: {slot.model}, reasoning: {slot.reasoning})."
    )


def create_review_request(
    state_dir: Path,
    pr: int,
    reviewer_specs: list[str],
    author: str = "",
    branch: str = "",
    head_sha: str = "",
    spawn: bool = False,
    force: bool = False,
    requested_at: str | None = None,
    default_model: str = "",
    focus: str = "code",
    target_kind: str = "pr",
) -> ReviewRequest:
    if not reviewer_specs:
        raise ValueError("At least one --reviewer is required")
    if focus not in VALID_FOCUS:
        raise ValueError(f"Invalid review focus {focus!r}; expected one of {VALID_FOCUS}")
    if target_kind not in ("pr", "issue"):
        raise ValueError(f"Invalid target kind {target_kind!r}; expected 'pr' or 'issue'")
    mode = "cli" if spawn else "window"
    parsed: list[tuple[str, str, str, str]] = []
    for spec in reviewer_specs:
        agent, model, reasoning, slot_mode = parse_reviewer_spec(spec, mode=mode)
        if model == "default" and default_model:
            model = default_model
        parsed.append((agent, resolve_model(agent, model), reasoning, slot_mode))
    slots = assign_slots(parsed)
    req = ReviewRequest(
        pr=pr,
        requested_at=requested_at or now_iso(),
        author=canonical_agent(author) if author else "",
        branch=branch,
        head_sha=head_sha,
        slots=slots,
        focus=focus,
        target_kind=target_kind,
    )
    with locked_pr(state_dir, pr):
        path = pr_file(state_dir, pr)
        if path.exists() and not force:
            existing = load_request(state_dir, pr)
            has_active = any(
                s.status in ("claimed", "completed", "posted_locally")
                for s in existing.slots
            )
            if has_active:
                raise RuntimeError(
                    f"Review request for PR #{pr} already exists with active/completed reviews. "
                    "Use --force to overwrite."
                )
        save_request(state_dir, req)
    return req


def claim_slot(
    state_dir: Path,
    pr: int,
    target: str,
    model: str = "",
    reasoning: str = "",
    require_pending: bool = False,
) -> tuple[ReviewRequest, ReviewSlot] | None:
    with locked_pr(state_dir, pr):
        req = load_request(state_dir, pr)
        slot = find_matching_slot(req, target, require_pending=require_pending)
        if slot is None:
            return None
        if slot.status == "completed":
            # Reopen or update model/reasoning if requested
            if model:
                slot.model = model
            if reasoning:
                slot.reasoning = reasoning
            save_request(state_dir, req)
            return req, slot
        slot.status = "claimed"
        slot.claimed_at = now_iso()
        slot.error = ""
        if model:
            slot.model = model
        if reasoning:
            slot.reasoning = reasoning
        save_request(state_dir, req)
        return req, slot


def claim_next_pending_for_agent(
    state_dir: Path,
    agent: str,
    model: str = "",
    reasoning: str = "",
) -> tuple[ReviewRequest, ReviewSlot] | None:
    if not state_dir.exists():
        return None
    candidates = sorted(state_dir.glob("pr-*.json"))
    for path in candidates:
        match = re.match(r"^pr-(\d+)\.json$", path.name)
        if not match:
            continue
        pr_num = int(match.group(1))
        claimed = claim_slot(
            state_dir,
            pr_num,
            agent,
            model=model,
            reasoning=reasoning,
            require_pending=True,
        )
        if claimed is not None:
            return claimed
    return None


def listen_for_slot(
    state_dir: Path,
    agent: str,
    model: str = "",
    reasoning: str = "",
    timeout: float = 3600.0,
    poll_interval: float = 1.0,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> tuple[ReviewRequest, ReviewSlot]:
    deadline = time.monotonic() + timeout
    while True:
        claimed = claim_next_pending_for_agent(
            state_dir, agent, model=model, reasoning=reasoning
        )
        if claimed is not None:
            return claimed
        if time.monotonic() >= deadline:
            raise TimeoutError(f"Timed out after {timeout:.0f}s waiting for a {agent} review slot")
        sleep_fn(poll_interval)


def complete_slot(
    state_dir: Path,
    pr: int,
    target: str,
    url: str = "",
    summary: str = "",
) -> tuple[ReviewRequest, ReviewSlot]:
    with locked_pr(state_dir, pr):
        req = load_request(state_dir, pr)
        slot = find_matching_slot(req, target, require_pending=False)
        if slot is None:
            raise ValueError(f"No review slot matching {target!r} on PR #{pr}")
        slot.status = "completed"
        slot.completed_at = now_iso()
        slot.error = ""
        if url:
            slot.review_url = url
        if summary:
            slot.summary = summary
        save_request(state_dir, req)
        return req, slot


def match_gh_entry_to_slot(
    req: ReviewRequest, body: str, created_at: str, allow_completed: bool = False
) -> ReviewSlot | None:
    dt_created = parse_iso(created_at)
    dt_requested = parse_iso(req.requested_at)
    if dt_created and dt_requested and dt_created < dt_requested:
        return None
    marker = MARKER_RE.search(body)
    if marker:
        marker_pr = int(marker.group(1))
        if marker_pr != req.pr:
            return None
        slot_name = marker.group(2)
        agent_name = marker.group(3)
        slot = find_matching_slot(req, slot_name, require_pending=False)
        if slot is not None and (allow_completed or slot.status != "completed"):
            return slot
        slot = find_matching_slot(req, agent_name, require_pending=False)
        if slot is not None and (allow_completed or slot.status != "completed"):
            return slot
    header = HEADER_RE.search(body)
    if header:
        agent_token = header.group(1)
        for slot in req.slots:
            if (allow_completed or slot.status != "completed") and (
                slot.slot.lower() == agent_token.lower()
                or slot.agent == canonical_agent(agent_token)
            ):
                return slot
    return None


def extract_first_summary_line(body: str) -> str:
    return next(
        (
            line.strip()
            for line in body.splitlines()
            if line.strip()
            and not line.strip().startswith("## Peer Review")
            and not line.strip().startswith("## Code review")
            and not line.strip().startswith("<!--")
        ),
        "Posted peer review on GitHub",
    )[:240]


def sync_from_github_payload(
    state_dir: Path,
    pr: int,
    payload: dict[str, Any],
) -> ReviewRequest:
    """Reconcile PR reviews and comments from `gh pr view --json reviews,comments`."""
    entries: list[tuple[str, str, str]] = []
    for item in payload.get("reviews", []) or []:
        body = str(item.get("body") or "").strip()
        if body:
            entries.append(
                (body, str(item.get("submittedAt") or ""), str(item.get("url") or ""))
            )
    for item in payload.get("comments", []) or []:
        body = str(item.get("body") or "").strip()
        if body:
            entries.append(
                (body, str(item.get("createdAt") or ""), str(item.get("url") or ""))
            )

    with locked_pr(state_dir, pr):
        req = load_request(state_dir, pr)
        changed = False
        for body, timestamp, url in entries:
            slot = match_gh_entry_to_slot(req, body, timestamp, allow_completed=False)
            if slot is None:
                # Check if it matches an already completed slot needing backfill
                slot = match_gh_entry_to_slot(req, body, timestamp, allow_completed=True)
                if slot is not None:
                    if url and not slot.review_url:
                        slot.review_url = url
                        changed = True
                    if not slot.summary:
                        slot.summary = extract_first_summary_line(body)
                        changed = True
                continue

            slot.status = "completed"
            slot.completed_at = timestamp or now_iso()
            if url and not slot.review_url:
                slot.review_url = url
            if not slot.summary:
                slot.summary = extract_first_summary_line(body)
            changed = True
        if changed:
            save_request(state_dir, req)
        return req


def gh_pr_json(pr: int, fields: str, target_kind: str = "pr") -> dict[str, Any] | None:
    """`gh pr|issue view <target> --json <fields>`, or None when gh fails or prints nothing usable."""
    subcmd = "issue" if target_kind == "issue" else "pr"
    proc = subprocess.run(
        ["gh", subcmd, "view", str(pr), "--json", fields],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        return None
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError:
        return None


def fetch_github_pr_payload(pr: int, target_kind: str = "pr") -> dict[str, Any] | None:
    fields = "comments" if target_kind == "issue" else "reviews,comments"
    return gh_pr_json(pr, fields, target_kind=target_kind)


def validate_local_review(path: Path, pr: int, slot: ReviewSlot) -> tuple[bool, str]:
    """Verify a local fallback review file exists, is non-empty, and carries matching PR/slot markers."""
    if not path.is_file():
        return False, f"local review file not found at {path}"
    body = path.read_text(encoding="utf-8").strip()
    if not body:
        return False, f"local review file {path} is empty"
    if not HEADER_RE.search(body):
        return False, f"local review file {path} is missing the `## Peer Review` header"
    marker = MARKER_RE.search(body)
    if not marker:
        return False, f"local review file {path} is missing the `mantle-bloom-peer-review` marker"
    marker_pr = int(marker.group(1))
    marker_slot = marker.group(2)
    if marker_pr != pr:
        return False, f"local review file {path} targets PR #{marker_pr}, expected #{pr}"
    if marker_slot.lower() != slot.slot.lower():
        return (
            False,
            f"local review file {path} targets slot {marker_slot!r}, expected {slot.slot!r}",
        )
    return True, body


def read_log_tail(path: str | Path, lines: int = 30) -> str:
    if not path:
        return ""
    log_file_path = Path(path)
    if not log_file_path.is_file():
        return ""
    try:
        content = log_file_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    return "\n".join(content[-lines:])


def pid_start_time(pid: int) -> str:
    proc = subprocess.run(
        ["ps", "-o", "lstart=", "-p", str(pid)],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return ""
    return proc.stdout.strip()


def check_pid_state(pid: int | None, expected_started_at: str = "") -> str:
    """Return 'alive', 'dead', or 'unknown'. Never treats EPERM as dead."""
    if pid is None:
        return "unknown"
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return "dead"
    except PermissionError:
        return "unknown"
    if expected_started_at:
        current = pid_start_time(pid)
        if current and current != expected_started_at:
            return "dead"
    return "alive"


def _last_activity_epoch(slot: ReviewSlot) -> float | None:
    mtimes: list[float] = []
    for raw in (slot.log_path, slot.output_path):
        if raw:
            p = Path(raw)
            if p.exists():
                mtimes.append(p.stat().st_mtime)
    if mtimes:
        return max(mtimes)
    dt = parse_iso(slot.claimed_at)
    return dt.timestamp() if dt is not None else None


def _extract_log_line_text(line: str) -> str:
    """Decode text from stream-json assistant/result events, ignoring echoed prompt events."""
    stripped = line.strip()
    if not stripped.startswith("{"):
        return line
    try:
        data = json.loads(stripped)
    except json.JSONDecodeError:
        return line
    if not isinstance(data, dict):
        return line
    kind = data.get("type")
    if kind == "assistant":
        content = (data.get("message") or {}).get("content") or []
        parts = [str(b.get("text") or "") for b in content if isinstance(b, dict) and b.get("type") == "text"]
        return "\n".join(p for p in parts if p)
    if kind == "result":
        return str(data.get("result") or "")
    if kind == "item.completed":
        item = data.get("item") or {}
        if isinstance(item, dict) and item.get("type") == "agent_message":
            return str(item.get("text") or "")
    return ""


def _has_local_fallback_marker(log_path: str) -> bool:
    if not log_path:
        return False
    p = Path(log_path)
    if not p.is_file():
        return False
    try:
        raw = p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    decoded = "\n".join(text for line in raw.splitlines() if (text := _extract_log_line_text(line)))
    return bool(LOCAL_FALLBACK_RE.search(decoded))


def _terminate_slot_process(
    pid: int | None,
    pid_started_at: str,
    pid_checker: Callable[[int | None, str], str] = check_pid_state,
    kill_fn: Callable[[int, int], None] = os.kill,
    killpg_fn: Callable[[int, int], None] | None = None,
) -> None:
    """Terminate a spawned reviewer session (process group first, fallback to PID)."""
    if pid is None or pid_checker(pid, pid_started_at) != "alive":
        return
    if killpg_fn is None and kill_fn is os.kill:
        pg_killer: Callable[[int, int], None] | None = os.killpg
    else:
        pg_killer = killpg_fn
    if pg_killer is not None:
        try:
            pg_killer(pid, signal.SIGTERM)
            return
        except ProcessLookupError:
            return
        except PermissionError:
            pass
    try:
        kill_fn(pid, signal.SIGTERM)
    except ProcessLookupError:
        pass


def slot_health(
    slot: ReviewSlot,
    pr: int,
    now: float,
    stall_timeout: float,
    pid_checker: Callable[[int | None, str], str] = check_pid_state,
) -> tuple[str, str]:
    """Evaluate health of an active CLI review slot: ('ok'|'posted_locally'|'failed'|'stalled', detail)."""
    if slot.mode != "cli" or slot.status in SETTLED_STATUSES:
        return "ok", ""
    pid_state = pid_checker(slot.pid, slot.pid_started_at)
    if slot.output_path:
        valid, _ = validate_local_review(Path(slot.output_path), pr, slot)
        if valid and (pid_state == "dead" or _has_local_fallback_marker(slot.log_path)):
            return "posted_locally", slot.output_path
    if pid_state == "dead":
        tail = read_log_tail(slot.log_path)
        detail = f"Reviewer process (pid={slot.pid}) exited without completing PR #{pr} review."
        return "failed", f"{detail}\n{tail}".strip() if tail else detail
    if stall_timeout > 0:
        last_seen = _last_activity_epoch(slot)
        if last_seen is not None and (now - last_seen) >= stall_timeout:
            idle_s = int(now - last_seen)
            return "stalled", f"Slot '{slot.slot}' had no log/output activity for {idle_s}s."
    return "ok", ""


def _reconcile_cli_slots(
    state_dir: Path,
    pr: int,
    now: float,
    stall_timeout: float,
    stall_fail: bool,
    pid_checker: Callable[[int | None, str], str],
    warned: set[str],
    warn_fn: Callable[[str], None] | None,
    kill_fn: Callable[[int, int], None] = os.kill,
    killpg_fn: Callable[[int, int], None] | None = None,
) -> ReviewRequest:
    with locked_pr(state_dir, pr):
        req = load_request(state_dir, pr)
        changed = False
        for slot in req.slots:
            health, detail = slot_health(slot, pr, now, stall_timeout, pid_checker=pid_checker)
            if health == "posted_locally":
                slot.status = "posted_locally"
                slot.summary = extract_first_summary_line(
                    Path(slot.output_path).read_text(encoding="utf-8")
                )
                changed = True
            elif health == "failed":
                slot.status = "failed"
                slot.error = detail
                changed = True
            elif health == "stalled":
                if stall_fail:
                    _terminate_slot_process(
                        slot.pid,
                        slot.pid_started_at,
                        pid_checker=pid_checker,
                        kill_fn=kill_fn,
                        killpg_fn=killpg_fn,
                    )
                    tail = read_log_tail(slot.log_path)
                    slot.status = "failed"
                    slot.error = f"{detail}\n{tail}".strip() if tail else detail
                    changed = True
                elif slot.slot not in warned:
                    warned.add(slot.slot)
                    if warn_fn is not None:
                        warn_fn(detail)
        if changed:
            save_request(state_dir, req)
        return req


def wait_for_reviews(
    state_dir: Path,
    pr: int,
    timeout: float = 3600.0,
    poll_interval: float = 5.0,
    gh_fetcher: Callable[[int], dict[str, Any] | None] | None = fetch_github_pr_payload,
    sleep_fn: Callable[[float], None] = time.sleep,
    stall_timeout: float = 600.0,
    stall_fail: bool = False,
    pid_checker: Callable[[int | None, str], str] = check_pid_state,
    clock: Callable[[], float] = time.time,
    warn_fn: Callable[[str], None] | None = None,
    kill_fn: Callable[[int, int], None] = os.kill,
    killpg_fn: Callable[[int, int], None] | None = None,
) -> ReviewRequest:
    deadline = time.monotonic() + timeout
    warned: set[str] = set()
    while True:
        req = load_request(state_dir, pr)
        if req.all_completed():
            return req
        if gh_fetcher is not None:
            payload = (
                gh_fetcher(pr, req.target_kind)
                if gh_fetcher is fetch_github_pr_payload
                else gh_fetcher(pr)
            )
            if payload is not None:
                req = sync_from_github_payload(state_dir, pr, payload)
                if req.all_completed():
                    return req
        req = _reconcile_cli_slots(
            state_dir,
            pr,
            clock(),
            stall_timeout,
            stall_fail,
            pid_checker,
            warned,
            warn_fn,
            kill_fn=kill_fn,
            killpg_fn=killpg_fn,
        )
        if req.all_settled():
            return req
        if time.monotonic() >= deadline:
            pending = ", ".join(s.slot for s in req.slots if s.status not in SETTLED_STATUSES)
            raise TimeoutError(
                f"Timed out after {timeout:.0f}s waiting for PR #{pr} reviews (pending: {pending})"
            )
        sleep_fn(poll_interval)


def resolve_binary(name: str) -> str:
    """Find the full executable path for an agent CLI, checking standard search locations."""
    # Check PATH first
    found = shutil.which(name)
    if found:
        return found
    # Common user locations on macOS / Linux
    home = Path.home()
    candidates = [
        home / ".local" / "bin" / name,
        home / "bin" / name,
        Path("/opt/homebrew/bin") / name,
        Path("/usr/local/bin") / name,
    ]
    if name == "codex":
        candidates.append(
            Path("/Applications/Codex.app/Contents/Resources/codex-cli/bin/codex")
        )
    elif name == "agy":
        candidates.append(home / ".gemini" / "bin" / "agy")
    for c in candidates:
        if c.is_file() and os.access(c, os.X_OK):
            return str(c)
    return name


# What a headless `claude -p` reviewer may run without a prompt. With no one to approve, every other command fails,
# and the PR #950 reviewer wrote its review but could neither post it nor mark its slot complete. The list covers the
# brief: read the diff, inspect it in a detached worktree, run targeted tests, post a comment, notify the author.
# With no prompt, an allowed command runs whatever asked for it, so the list is only what a review needs (PR #951
# review): reviews are posted as comments, and of this script only `complete` is allowed.
CLAUDE_REVIEW_ALLOW = (
    "Read", "Grep", "Glob",
    "Bash(gh pr view *)", "Bash(gh pr diff *)", "Bash(gh pr checks *)", "Bash(gh issue view *)",
    "Bash(gh pr comment *)", "Bash(gh issue comment *)",
    "Bash(git fetch *)", "Bash(git worktree add *)", "Bash(git worktree remove *)", "Bash(git log *)",
    "Bash(git show *)", "Bash(git diff *)", "Bash(git grep *)", "Bash(git rev-parse *)",
    "Bash(git status *)",
    "Bash(python3 .agents/skills/rfc-authoring/check_citations.py *)",
    "Bash(python3 bin/peer_review.py complete *)", "Bash(python3 bin/compute_budget.py check *)",
    "Bash(./bin/setup.sh)", "Bash(./bin/unit_test.sh *)", "Bash(backend/.venv/bin/python -m pytest *)",
)
# Denied even if another rule would allow them: a reviewer never approves (`gh pr review` can) or merges.
CLAUDE_REVIEW_DENY = ("Bash(gh pr review *)", "Bash(gh pr merge *)", "Bash(gh api *)")


def _build_codex_command(
    slot: ReviewSlot, worktree: Path, writable: tuple[Path, ...], prompt: str
) -> list[str]:
    cmd = [resolve_binary("codex"), "exec", "--cd", str(worktree)]
    if slot.model != "default":
        cmd.extend(["-m", slot.model])
    if slot.reasoning != "default":
        cmd.extend(["-c", f"model_reasoning_effort={slot.reasoning}"])
    # `codex exec` defaults to a read-only sandbox with no network and no approvals, so the PR #948 reviewer could
    # not post or complete its slot. Keep the sandbox, but let it write the review tree and the dirs it must, and
    # reach GitHub for `gh`.
    cmd.extend(["-s", "workspace-write", "-c", "sandbox_workspace_write.network_access=true"])
    for path in writable:
        cmd.extend(["--add-dir", str(path)])
    cmd.append(prompt)
    return cmd


def _build_claude_command(
    slot: ReviewSlot,
    writable: tuple[Path, ...],
    output_path: Path | None,
    prompt: str,
) -> list[str]:
    cmd = [resolve_binary("claude"), "-p"]
    if slot.model != "default":
        cmd.extend(["--model", slot.model])
    if slot.reasoning != "default":
        cmd.extend(["--effort", slot.reasoning])
    cmd.extend(["--output-format", "stream-json", "--verbose"])
    for path in writable:
        cmd.extend(["--add-dir", str(path)])
    allow = list(CLAUDE_REVIEW_ALLOW)
    if output_path is not None:
        resolved_out = str(output_path.resolve())
        # Claude Code requires double-slash `//abs/path` for absolute paths outside the project root.
        rule_path = f"/{resolved_out}" if resolved_out.startswith("/") else resolved_out
        allow.extend([f"Write({rule_path})", f"Edit({rule_path})"])
    # One JSON argument, not `--allowedTools`, whose variadic values would swallow the prompt after them.
    permissions = {"allow": allow, "deny": list(CLAUDE_REVIEW_DENY)}
    cmd.extend(["--settings", json.dumps({"permissions": permissions})])
    cmd.append(prompt)
    return cmd


def _build_muse_command(slot: ReviewSlot, worktree: Path, prompt: str) -> list[str]:
    cmd = [resolve_binary("muse"), "exec", "--workspace", str(worktree)]
    if slot.model != "default":
        cmd.extend(["--model", slot.model])
    if slot.reasoning != "default":
        cmd.extend(["--reasoning-effort", slot.reasoning])
    # Load AGENTS.md/skills and run non-interactively without blocking on approval/user-input prompts (#1140).
    cmd.extend(["--trust-workspace", "--approval-mode", "never", "--disable-request-user-input", "--json"])
    cmd.append(prompt)
    return cmd


def _build_deepseek_command(slot: ReviewSlot, prompt: str) -> list[str]:
    # DeepSeek models are served through DeepInfra via OpenCode. `--auto` lets a headless reviewer run the
    # brief's git/gh commands without an approval prompt, but unlike Codex's sandbox it can also act outside
    # the review tree; the skill warns to use it only on trusted PRs. `--archived` keeps sessions out of the list.
    model = MODEL_TIERS["standard"]["deepseek"] if slot.model == "default" else slot.model
    if slot.reasoning != "default" and "#" not in model:
        model = f"{model}#{slot.reasoning}"
    cmd = [
        resolve_binary("opencode"),
        "run",
        "--model",
        model,
        "--agent",
        "build",
        "--format",
        "json",
        "--auto",
        "--archived",
    ]
    cmd.append(prompt)
    return cmd


def _build_agy_command(
    slot: ReviewSlot, writable: tuple[Path, ...], prompt: str
) -> list[str]:
    cmd = [resolve_binary("agy")]
    if slot.model != "default":
        cmd.extend(["--model", slot.model])
    if slot.reasoning != "default":
        cmd.extend(["--effort", slot.reasoning])
    cmd.extend(["--output-format", "stream-json"])
    for path in writable:
        cmd.extend(["--add-dir", str(path)])
    cmd.extend(["-p", prompt])
    return cmd


def build_cli_command(
    req: ReviewRequest,
    slot: ReviewSlot,
    worktree: Path,
    writable: tuple[Path, ...] = (),
    output_path: Path | None = None,
) -> list[str]:
    """The headless reviewer's command line. `writable` lists directories outside `worktree` the reviewer must
    write to: the review state (to mark its slot complete or write local fallback) and the git common dir."""
    prompt = format_review_brief(req, slot, output_path=output_path)
    if slot.agent == "codex":
        return _build_codex_command(slot, worktree, writable, prompt)
    if slot.agent == "claude":
        return _build_claude_command(slot, writable, output_path, prompt)
    if slot.agent == "muse":
        return _build_muse_command(slot, worktree, prompt)
    if slot.agent == "deepseek":
        return _build_deepseek_command(slot, prompt)
    if slot.agent == "antigravity":
        return _build_agy_command(slot, writable, prompt)
    raise ValueError(
        f"Agent {slot.agent!r} does not have a headless CLI builder; use open-window mode instead"
    )


def detect_pr_metadata(pr: int, target_kind: str = "pr") -> tuple[str, str]:
    """The PR's own head branch and commit, from GitHub (empty for issues)."""
    if target_kind == "issue":
        return "", ""
    data = gh_pr_json(pr, "headRefName,headRefOid") or {}
    return str(data.get("headRefName", "")), str(data.get("headRefOid", ""))


def resolve_primary_checkout(state_dir: Path | None = None) -> Path:
    if state_dir is not None and ".git" in state_dir.parts:
        idx = state_dir.parts.index(".git")
        return Path(*state_dir.parts[:idx])
    proc = subprocess.run(
        ["git", "rev-parse", "--git-common-dir"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode == 0 and proc.stdout.strip():
        common = Path(proc.stdout.strip()).resolve()
        if common.name == ".git":
            return common.parent
        if ".git" in common.parts:
            idx = common.parts.index(".git")
            return Path(*common.parts[:idx])
    if state_dir is not None and len(state_dir.parents) >= 3:
        return state_dir.parents[2]
    return Path.cwd().resolve()


def review_worktree_path(
    state_dir: Path, pr: int, slot: str, worktree_root: Path | None = None
) -> Path:
    """Where a spawned reviewer's detached tree goes, per the worktree skill: a sibling of
    the primary checkout, or `<worktree_root>/review-<pr>-<slot>` when the caller's sandbox
    is scoped to the workspace root. The state dir sits in .git, never a place for a tree."""
    name = f"review-{pr}-{slot}"
    if worktree_root is not None:
        return worktree_root / name
    primary = resolve_primary_checkout(state_dir)
    return primary.parent / f"{primary.name}-{name}"


def reviewer_writable_dirs(state_dir: Path) -> tuple[Path, ...]:
    """The review state dir and the git common dir, which a sandboxed reviewer writes to outside its own tree."""
    state = state_dir.resolve()
    proc = subprocess.run(["git", "rev-parse", "--git-common-dir"], capture_output=True, text=True, check=False)
    if proc.returncode != 0 or not proc.stdout.strip():
        return (state,)
    common = Path(proc.stdout.strip()).resolve()
    # The state dir normally sits inside the common dir; MANTLE_BLOOM_REVIEWS_DIR can move it elsewhere.
    return (common,) if common == state or common in state.parents else (common, state)


def _merge_writable_dirs(dirs: tuple[Path, ...], extra: Path) -> tuple[Path, ...]:
    resolved_extra = extra.resolve()
    if any(d == resolved_extra or d in resolved_extra.parents for d in dirs):
        return dirs
    return (*dirs, resolved_extra)


def prepare_review_tree(
    pr: int,
    wt_dir: Path,
    expect_sha: str = "",
    tries: int = 10,
    wait_s: float = 2.0,
    target_kind: str = "pr",
) -> bool:
    """Put `wt_dir` at the target ref's head (`pull/<N>/head` or `origin/main` for issues)."""
    if target_kind == "issue":
        ref = "refs/remotes/origin/main"
        subprocess.run(
            ["git", "fetch", "origin", "main"],
            check=True,
            capture_output=True,
            text=True,
        )
    else:
        ref = f"refs/remotes/origin/pr/{pr}"
        for attempt in range(tries):
            subprocess.run(["git", "fetch", "origin", f"+pull/{pr}/head:{ref}"], check=True, capture_output=True, text=True)
            got = subprocess.run(["git", "rev-parse", ref], capture_output=True, text=True, check=False).stdout.strip()
            if not expect_sha or got.startswith(expect_sha) or expect_sha.startswith(got or "-"):
                break
            if attempt == tries - 1:
                raise RuntimeError(f"GitHub's pull/{pr}/head is still {got[:8]}, not the PR head {expect_sha[:8]}; retry shortly")
            time.sleep(wait_s)
    if not wt_dir.exists():
        subprocess.run(["git", "worktree", "add", "--detach", str(wt_dir), ref], check=True, capture_output=True, text=True)
        return True
    status = subprocess.run(["git", "-C", str(wt_dir), "status", "--porcelain"], capture_output=True, text=True, check=False)
    if status.returncode != 0 or status.stdout.strip():
        raise RuntimeError(
            f"review tree {wt_dir} has changes or is not a git worktree; finish or remove it "
            "(`git worktree remove <path>`) before requesting another review"
        )
    subprocess.run(["git", "-C", str(wt_dir), "checkout", "--detach", ref], check=True, capture_output=True, text=True)
    return False


def spawn_cli_reviewer(
    state_dir: Path,
    req: ReviewRequest,
    slot: ReviewSlot,
    worktree_root: Path | None = None,
) -> subprocess.Popen[bytes]:
    wt_dir = review_worktree_path(state_dir, req.pr, slot.slot, worktree_root)
    out_path = review_output_path(state_dir, req.pr, slot.slot)
    writable = _merge_writable_dirs(reviewer_writable_dirs(state_dir), out_path.parent)
    # 1. Build command upfront to catch unsupported CLI builders before any side-effects
    cmd = build_cli_command(req, slot, wt_dir, writable, output_path=out_path)

    created_wt = False
    log_handle = None
    try:
        created_wt = prepare_review_tree(
            req.pr, wt_dir, req.head_sha, target_kind=req.target_kind
        )
        state_dir.mkdir(parents=True, exist_ok=True)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        if out_path.exists():
            out_path.unlink()

        claim_slot(state_dir, req.pr, slot.slot)
        log_path = state_dir / f"pr-{req.pr}-{slot.slot}.log"
        log_handle = log_path.open("ab")
        proc = subprocess.Popen(
            cmd,
            cwd=str(wt_dir),
            stdin=subprocess.DEVNULL,  # a detached reviewer never reads the author's terminal
            stdout=log_handle,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        log_handle.close()
        log_handle = None
        started_at = pid_start_time(proc.pid)
        with locked_pr(state_dir, req.pr):
            cur_req = load_request(state_dir, req.pr)
            cur_slot = find_matching_slot(cur_req, slot.slot)
            if cur_slot is not None:
                cur_slot.pid = proc.pid
                cur_slot.pid_started_at = started_at
                cur_slot.log_path = str(log_path)
                cur_slot.output_path = str(out_path)
                cur_slot.worktree_path = str(wt_dir)
                cur_slot.error = ""
                save_request(state_dir, cur_req)
        return proc
    except Exception:
        if log_handle is not None:
            try:
                log_handle.close()
            except Exception:
                pass
        if created_wt and wt_dir.exists():
            subprocess.run(["git", "worktree", "remove", "--force", str(wt_dir)], check=False)
        # Release slot back to pending
        with locked_pr(state_dir, req.pr):
            cur_req = load_request(state_dir, req.pr)
            s = find_matching_slot(cur_req, slot.slot)
            if s and s.status == "claimed":
                s.status = "pending"
                s.claimed_at = ""
                save_request(state_dir, cur_req)
        raise


def _default_gh_comment(pr: int, body_file: Path, target_kind: str = "pr") -> str:
    subcmd = "issue" if target_kind == "issue" else "pr"
    proc = subprocess.run(
        ["gh", subcmd, "comment", str(pr), "--body-file", str(body_file)],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"gh {subcmd} comment failed (exit {proc.returncode}): {(proc.stderr or proc.stdout).strip()}"
        )
    return proc.stdout.strip().splitlines()[-1].strip() if proc.stdout.strip() else ""


def post_local_review(
    state_dir: Path,
    pr: int,
    target: str,
    gh_fetcher: Callable[[int], dict[str, Any] | None] | None = fetch_github_pr_payload,
    gh_commenter: Callable[[int, Path], str] = _default_gh_comment,
) -> tuple[ReviewRequest, ReviewSlot]:
    """Post a `posted_locally` review file to GitHub idempotently and mark the slot completed."""
    req = load_request(state_dir, pr)
    slot = find_matching_slot(req, target, require_pending=False)
    if slot is None:
        raise ValueError(f"No review slot matching {target!r} on {target_label(req.target_kind)} #{pr}")
    out_path = Path(slot.output_path) if slot.output_path else review_output_path(state_dir, pr, slot.slot)
    valid, body_or_reason = validate_local_review(out_path, pr, slot)
    if not valid:
        raise ValueError(body_or_reason)

    if gh_fetcher is not None:
        payload = (
            gh_fetcher(pr, req.target_kind)
            if gh_fetcher is fetch_github_pr_payload
            else gh_fetcher(pr)
        )
        if payload is not None:
            synced = sync_from_github_payload(state_dir, pr, payload)
            synced_slot = find_matching_slot(synced, slot.slot, require_pending=False)
            if synced_slot is not None and synced_slot.status == "completed":
                return synced, synced_slot

    url = (
        gh_commenter(pr, out_path, req.target_kind)
        if gh_commenter is _default_gh_comment
        else gh_commenter(pr, out_path)
    )
    summary = extract_first_summary_line(body_or_reason)
    return complete_slot(state_dir, pr, slot.slot, url=url, summary=summary)


def fail_slot(
    state_dir: Path,
    pr: int,
    target: str,
    error: str,
) -> tuple[ReviewRequest, ReviewSlot]:
    with locked_pr(state_dir, pr):
        req = load_request(state_dir, pr)
        slot = find_matching_slot(req, target, require_pending=False)
        if slot is None:
            raise ValueError(f"No review slot matching {target!r} on {target_label(req.target_kind)} #{pr}")
        slot.status = "failed"
        slot.error = error
        save_request(state_dir, req)
        return req, slot


def cancel_slot(
    state_dir: Path,
    pr: int,
    target: str,
    pid_checker: Callable[[int | None, str], str] = check_pid_state,
    kill_fn: Callable[[int, int], None] = os.kill,
    killpg_fn: Callable[[int, int], None] | None = None,
) -> tuple[ReviewRequest, ReviewSlot]:
    with locked_pr(state_dir, pr):
        req = load_request(state_dir, pr)
        slot = find_matching_slot(req, target, require_pending=False)
        if slot is None:
            raise ValueError(f"No review slot matching {target!r} on {target_label(req.target_kind)} #{pr}")
        if slot.status in ("completed", "posted_locally"):
            raise ValueError(
                f"Cannot cancel settled slot '{slot.slot}' on {target_label(req.target_kind)} #{pr} "
                f"(status={slot.status})"
            )
        if slot.mode == "cli":
            _terminate_slot_process(
                slot.pid,
                slot.pid_started_at,
                pid_checker=pid_checker,
                kill_fn=kill_fn,
                killpg_fn=killpg_fn,
            )
        slot.status = "failed"
        slot.error = "Cancelled by user"
        save_request(state_dir, req)
        return req, slot


def cleanup_worktrees(
    state_dir: Path,
    pr: int,
    force: bool = False,
    run_fn: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
) -> list[Path]:
    """Remove detached review worktrees created for `pr`, refusing dirty trees unless `force=True`."""
    primary = resolve_primary_checkout(state_dir)
    removed: list[Path] = []
    with locked_pr(state_dir, pr):
        req = load_request(state_dir, pr)
        seen: set[Path] = set()
        for slot in req.slots:
            candidates = []
            if slot.worktree_path:
                candidates.append(Path(slot.worktree_path))
            candidates.append(review_worktree_path(state_dir, req.pr, slot.slot))
            candidates.append(primary / "worktrees" / f"review-{req.pr}-{slot.slot}")
            for candidate in candidates:
                resolved = candidate.resolve()
                if resolved in seen or not candidate.exists():
                    continue
                seen.add(resolved)
                if not force:
                    st = run_fn(
                        ["git", "-C", str(candidate), "status", "--porcelain"],
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    if st.returncode != 0 or st.stdout.strip():
                        raise RuntimeError(
                            f"Review worktree {candidate} has uncommitted changes or is invalid; "
                            "pass --force to remove anyway."
                        )
                cmd = ["git", "worktree", "remove"]
                if force:
                    cmd.append("--force")
                cmd.append(str(candidate))
                rm = run_fn(cmd, capture_output=True, text=True, check=False)
                if rm.returncode != 0:
                    raise RuntimeError(
                        f"Failed to remove worktree {candidate}: {(rm.stderr or rm.stdout).strip()}"
                    )
                removed.append(candidate)
            if slot.worktree_path and not Path(slot.worktree_path).exists():
                slot.worktree_path = ""
        if removed:
            save_request(state_dir, req)
    return removed


def run_doctor(
    state_dir: Path,
    which_fn: Callable[[str], str] = resolve_binary,
    run_fn: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
) -> tuple[bool, list[str]]:
    lines: list[str] = []
    ok = True
    lines.append("Reviewer CLI binaries:")
    resolved_binaries: dict[str, str] = {}
    for agent, binary in (
        ("claude", "claude"),
        ("codex", "codex"),
        ("deepseek", "opencode"),
        ("muse", "muse"),
        ("antigravity", "agy"),
    ):
        resolved = which_fn(binary)
        found = resolved != binary or shutil.which(binary) is not None
        resolved_binaries[binary] = resolved if found else ""
        status = f"ok ({resolved})" if found else "missing"
        lines.append(f"  - {agent}: {status}")

    opencode_bin = resolved_binaries.get("opencode")
    if opencode_bin:
        models_proc = run_fn([opencode_bin, "models"], capture_output=True, text=True, check=False)
        if models_proc.returncode == 0:
            available = {line.strip() for line in models_proc.stdout.splitlines() if line.strip()}
            missing = [model for model in DEEPSEEK_TIER_MODELS if model not in available]
            if missing:
                ok = False
                lines.append(f"DeepSeek/DeepInfra models: FAILED (missing {', '.join(missing)})")
            else:
                lines.append(
                    f"DeepSeek/DeepInfra models: ok "
                    f"({len(DEEPSEEK_TIER_MODELS)} configured models available)"
                )
        else:
            ok = False
            detail = (models_proc.stderr or models_proc.stdout).strip().splitlines()
            msg = detail[0] if detail else "opencode models failed"
            lines.append(f"DeepSeek/DeepInfra models: FAILED ({msg})")
    else:
        lines.append("DeepSeek/DeepInfra models: skipped (opencode binary missing)")

    gh_proc = run_fn(["gh", "auth", "status"], capture_output=True, text=True, check=False)
    if gh_proc.returncode == 0:
        lines.append("GitHub CLI (host context): ok")
    else:
        ok = False
        detail = (gh_proc.stderr or gh_proc.stdout).strip().splitlines()
        msg = detail[0] if detail else "not authenticated"
        lines.append(f"GitHub CLI (host context): FAILED ({msg})")

    try:
        state_dir.mkdir(parents=True, exist_ok=True)
        probe = state_dir / f".doctor-{os.getpid()}.tmp"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        lines.append(f"Review state dir ({state_dir}): writable")
    except OSError as err:
        ok = False
        lines.append(f"Review state dir ({state_dir}): NOT writable ({err})")

    lines.append(
        "Headless CLI sandbox gh/Keychain access: untested (doctor checks host context only; "
        "local fallback writes pr-<N>-<slot>-review.md in state dir when gh is blocked)."
    )
    return ok, lines


def format_status_report(req: ReviewRequest) -> str:
    label = target_label(req.target_kind)
    lines = [
        f"{label} #{req.pr} (focus {req.focus}, requested {req.requested_at}, "
        f"head {req.head_sha[:8] if req.head_sha else 'unknown'}):"
    ]
    for slot in req.slots:
        detail = f"  - {slot.slot}: agent={slot.agent} model={slot.model} reasoning={slot.reasoning} status={slot.status}"
        if slot.review_url:
            detail += f" url={slot.review_url}"
        if slot.output_path and slot.status == "posted_locally":
            detail += f" local_file={slot.output_path}"
        lines.append(detail)
        if slot.summary:
            lines.append(f"    summary: {slot.summary}")
        if slot.error:
            lines.append(f"    error: {slot.error.splitlines()[0]}")
    return "\n".join(lines)


def _resolve_target(args: argparse.Namespace) -> tuple[int, str]:
    if getattr(args, "issue", None) is not None:
        return int(args.issue), "issue"
    return int(args.pr), "pr"


def cmd_request(args: argparse.Namespace, state_dir: Path) -> int:
    target_num, target_kind = _resolve_target(args)
    label = target_label(target_kind)
    if target_kind == "issue":
        branch, sha = args.branch, args.head_sha
    elif args.branch and args.head_sha:
        branch, sha = args.branch, args.head_sha
    else:
        branch, sha = detect_pr_metadata(target_num)
    spawn = not args.no_spawn
    req = create_review_request(
        state_dir=state_dir,
        pr=target_num,
        reviewer_specs=args.reviewer,
        author=args.author,
        branch=args.branch or branch,
        head_sha=args.head_sha or sha,
        spawn=spawn,
        force=args.force,
        default_model=args.model,
        focus=args.focus,
        target_kind=target_kind,
    )
    if spawn:
        for idx, slot in enumerate(req.slots):
            try:
                spawn_cli_reviewer(state_dir, req, slot, args.worktree_root)
            except Exception as err:
                for remaining in req.slots[idx:]:
                    msg = str(err) if remaining is slot else f"Spawn aborted after '{slot.slot}': {err}"
                    fail_slot(state_dir, req.pr, remaining.slot, msg)
                print(
                    f"Error spawning CLI reviewer for slot '{slot.slot}': {err}",
                    file=sys.stderr,
                )
                return 1
            print(
                f"Spawned headless CLI reviewer for slot '{slot.slot}' "
                f"({slot.agent}, model={slot.model}, reasoning={slot.reasoning})."
            )
        return 0

    if args.claim_wait > 0:
        deadline = time.monotonic() + args.claim_wait
        while time.monotonic() < deadline:
            req = load_request(state_dir, target_num)
            if all(s.status != "pending" for s in req.slots):
                break
            time.sleep(0.25)
        req = load_request(state_dir, target_num)

    print(f"Created review request for {label} #{req.pr} with {len(req.slots)} slot(s):")
    for slot in req.slots:
        if slot.status != "pending":
            print(
                f"- [{slot.slot}] Claimed automatically by standby {slot.agent} window "
                f"(model={slot.model}, reasoning={slot.reasoning})."
            )
        else:
            print(
                f"- [{slot.slot}] In your open '{slot.agent}' window, select model "
                f"'{slot.model}' and reasoning '{slot.reasoning}', then paste:"
            )
            print(f"    {format_open_window_prompt(req, slot)}")
    return 0


def cmd_listen(args: argparse.Namespace, state_dir: Path) -> int:
    req, slot = listen_for_slot(
        state_dir=state_dir,
        agent=args.agent,
        model=args.model,
        reasoning=args.reasoning,
        timeout=args.timeout,
        poll_interval=args.poll_interval,
    )
    print(format_review_brief(req, slot))
    return 0


def cmd_claim(args: argparse.Namespace, state_dir: Path) -> int:
    target_num, _ = _resolve_target(args)
    claimed = claim_slot(
        state_dir=state_dir,
        pr=target_num,
        target=args.slot,
        model=args.model,
        reasoning=args.reasoning,
        require_pending=False,
    )
    if claimed is None:
        print(f"No matching slot {args.slot!r} on #{target_num}", file=sys.stderr)
        return 1
    req, slot = claimed
    print(format_review_brief(req, slot))
    return 0


def cmd_complete(args: argparse.Namespace, state_dir: Path) -> int:
    target_num, _ = _resolve_target(args)
    req, slot = complete_slot(
        state_dir=state_dir,
        pr=target_num,
        target=args.slot,
        url=args.url,
        summary=args.summary,
    )
    remaining = sum(1 for s in req.slots if s.status != "completed")
    print(
        f"Marked slot '{slot.slot}' completed on {target_label(req.target_kind)} #{req.pr} "
        f"({remaining} slot(s) remaining)."
    )
    return 0


def cmd_post_local(args: argparse.Namespace, state_dir: Path) -> int:
    target_num, _ = _resolve_target(args)
    req, slot = post_local_review(state_dir, target_num, args.slot)
    remaining = sum(1 for s in req.slots if s.status != "completed")
    print(
        f"Posted local review for slot '{slot.slot}' on {target_label(req.target_kind)} #{req.pr} "
        f"({slot.review_url or 'no URL'}; {remaining} slot(s) remaining)."
    )
    return 0


def cmd_cancel(args: argparse.Namespace, state_dir: Path) -> int:
    target_num, _ = _resolve_target(args)
    req, slot = cancel_slot(state_dir, target_num, args.slot)
    print(f"Cancelled slot '{slot.slot}' on {target_label(req.target_kind)} #{req.pr}.")
    return 0


def cmd_cleanup(args: argparse.Namespace, state_dir: Path) -> int:
    target_num, _ = _resolve_target(args)
    removed = cleanup_worktrees(state_dir, target_num, force=args.force)
    if not removed:
        print(f"No review worktrees to clean up for #{target_num}.")
    else:
        for path in removed:
            print(f"Removed review worktree: {path}")
    return 0


def cmd_doctor(_args: argparse.Namespace, state_dir: Path) -> int:
    ok, lines = run_doctor(state_dir)
    print("\n".join(lines))
    return 0 if ok else 1


def cmd_wait(args: argparse.Namespace, state_dir: Path) -> int:
    target_num, _ = _resolve_target(args)
    fetcher = None if args.no_gh else fetch_github_pr_payload
    try:
        req = wait_for_reviews(
            state_dir=state_dir,
            pr=target_num,
            timeout=args.timeout,
            poll_interval=args.poll_interval,
            gh_fetcher=fetcher,
            stall_timeout=args.stall_timeout,
            stall_fail=args.stall_fail,
            warn_fn=lambda msg: print(f"WARNING: {msg}", file=sys.stderr),
        )
    except TimeoutError as err:
        print(str(err), file=sys.stderr)
        return 1
    label = target_label(req.target_kind)
    flag = target_flag(req.target_kind)
    if req.all_completed():
        print(f"All {len(req.slots)} peer review(s) completed for {label} #{req.pr}:")
        print(format_status_report(req))
        return 0
    print(format_status_report(req))
    for slot in req.slots:
        if slot.status == "failed":
            print(f"\n--- Failure details for '{slot.slot}' ---\n{slot.error}", file=sys.stderr)
        elif slot.status == "posted_locally":
            print(
                f"\nLocal review ready for '{slot.slot}'. Run in host context:\n"
                f"  python3 bin/peer_review.py post-local {flag} {req.pr} --slot {slot.slot}",
                file=sys.stderr,
            )
    if req.has_failures():
        return 2
    if req.has_local_posts():
        return 3
    return 0


def cmd_status(args: argparse.Namespace, state_dir: Path) -> int:
    if args.pr is not None or args.issue is not None:
        target_num, _ = _resolve_target(args)
        req = load_request(state_dir, target_num)
        if args.json:
            print(json.dumps(req.to_dict(), indent=2, sort_keys=True))
        else:
            print(format_status_report(req))
        return 0

    requests: list[ReviewRequest] = []
    if state_dir.exists():
        for path in sorted(state_dir.glob("pr-*.json")):
            if re.match(r"^pr-\d+\.json$", path.name):
                requests.append(ReviewRequest.from_dict(json.loads(path.read_text("utf-8"))))
    if args.json:
        print(json.dumps([r.to_dict() for r in requests], indent=2, sort_keys=True))
    elif not requests:
        print("No active peer review requests.")
    else:
        for req in requests:
            print(format_status_report(req))
    return 0


def _add_target_args(parser: argparse.ArgumentParser, required: bool = True) -> None:
    group = parser.add_mutually_exclusive_group(required=required)
    group.add_argument("--pr", type=int, default=None, help="Pull request number")
    group.add_argument("--issue", type=int, default=None, help="GitHub issue number")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--state-dir",
        type=Path,
        default=None,
        help="Override the shared handoff reviews directory",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_req = sub.add_parser("request", help="Create a peer review request for a PR or Issue")
    _add_target_args(p_req, required=True)
    p_req.add_argument(
        "--reviewer",
        action="append",
        required=True,
        help="Reviewer spec AGENT[:MODEL[:REASONING]] (repeatable)",
    )
    p_req.add_argument(
        "--model",
        default="",
        help="Model tier (standard, advanced) or model ID applied to reviewers without :MODEL",
    )
    p_req.add_argument("--author", default="", help="Author agent identifier")
    p_req.add_argument("--branch", default="", help="PR branch name (default: the PR's, from GitHub)")
    p_req.add_argument("--head-sha", default="", help="PR head commit SHA (default: the PR's, from GitHub)")
    p_req.add_argument(
        "--no-spawn",
        action="store_true",
        help="Use open-window mode instead of spawning headless CLI reviewers",
    )
    p_req.add_argument(
        "--force",
        action="store_true",
        help="Overwrite existing review request even if slots are claimed or completed",
    )
    p_req.add_argument(
        "--worktree-root",
        type=Path,
        default=None,
        help="With --spawn, put review worktrees here instead of beside the primary checkout",
    )
    p_req.add_argument(
        "--claim-wait",
        type=float,
        default=2.0,
        help="Seconds to wait for standby open windows to auto-claim slots (default: 2.0)",
    )
    p_req.add_argument(
        "--focus",
        choices=VALID_FOCUS,
        default="code",
        help="Review checklist focus: 'code' (default), 'eval', 'rfc', 'issue', or 'plan'",
    )

    p_listen = sub.add_parser("listen", help="Wait in standby for a review slot for an agent")
    p_listen.add_argument(
        "--agent", required=True, help="Agent name (antigravity, claude, codex, deepseek, muse)"
    )
    p_listen.add_argument("--model", default="", help="Override model active in this window")
    p_listen.add_argument("--reasoning", default="", help="Override reasoning level active in this window")
    p_listen.add_argument("--timeout", type=float, default=3600.0, help="Seconds to wait")
    p_listen.add_argument("--poll-interval", type=float, default=1.0, help="Poll interval in seconds")

    p_claim = sub.add_parser("claim", help="Claim a specific review slot in an open window")
    _add_target_args(p_claim, required=True)
    p_claim.add_argument("--slot", required=True, help="Slot name or agent name")
    p_claim.add_argument("--model", default="", help="Record model used by this window")
    p_claim.add_argument("--reasoning", default="", help="Record reasoning level used by this window")

    p_done = sub.add_parser("complete", help="Mark a review slot completed after posting to GitHub")
    _add_target_args(p_done, required=True)
    p_done.add_argument("--slot", required=True, help="Slot name or agent name")
    p_done.add_argument("--url", default="", help="GitHub comment or review URL")
    p_done.add_argument("--summary", default="", help="One-line review summary or verdict")

    p_post = sub.add_parser("post-local", help="Post a local fallback review file to GitHub")
    _add_target_args(p_post, required=True)
    p_post.add_argument("--slot", required=True, help="Slot name or agent name")

    p_cancel = sub.add_parser("cancel", help="Terminate a running CLI reviewer and mark its slot failed")
    _add_target_args(p_cancel, required=True)
    p_cancel.add_argument("--slot", required=True, help="Slot name or agent name")

    p_cleanup = sub.add_parser("cleanup", help="Remove detached review worktrees created for a PR or Issue")
    _add_target_args(p_cleanup, required=True)
    p_cleanup.add_argument(
        "--force",
        action="store_true",
        help="Remove review worktrees even if they contain uncommitted changes",
    )

    sub.add_parser("doctor", help="Check reviewer CLI binaries, gh auth, and review state dir")

    p_wait = sub.add_parser("wait", help="Wait until all requested reviews complete or settle")
    _add_target_args(p_wait, required=True)
    p_wait.add_argument("--timeout", type=float, default=3600.0, help="Seconds to wait")
    p_wait.add_argument("--poll-interval", type=float, default=5.0, help="Poll interval in seconds")
    p_wait.add_argument(
        "--stall-timeout",
        type=float,
        default=600.0,
        help="Seconds of log/output inactivity before warning (or failing with --stall-fail); 0 disables",
    )
    p_wait.add_argument(
        "--stall-fail",
        action="store_true",
        help="Mark stalled CLI slots as failed instead of warning",
    )
    p_wait.add_argument(
        "--no-gh",
        action="store_true",
        help="Wait on local handoff state only without polling GitHub comments",
    )

    p_status = sub.add_parser("status", help="Show review slot statuses")
    _add_target_args(p_status, required=False)
    p_status.add_argument("--json", action="store_true", help="Emit JSON output")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    state_dir = args.state_dir.resolve() if args.state_dir else default_state_dir()
    dispatch = {
        "request": cmd_request,
        "listen": cmd_listen,
        "claim": cmd_claim,
        "complete": cmd_complete,
        "post-local": cmd_post_local,
        "cancel": cmd_cancel,
        "cleanup": cmd_cleanup,
        "doctor": cmd_doctor,
        "wait": cmd_wait,
        "status": cmd_status,
    }
    return dispatch[args.command](args, state_dir)


if __name__ == "__main__":
    sys.exit(main())
