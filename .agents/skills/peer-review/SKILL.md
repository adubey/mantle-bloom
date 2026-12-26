---
name: peer-review
description: Coordinate independent multi-agent reviews on a pull request, RFC, issue, diagnostic setup, or implementation plan across Antigravity, Claude Code, Codex, DeepSeek (DeepInfra via OpenCode), and Muse Code, preferring headless CLI reviewers with open-window fallback and workspace cleanup.
---

# Multi-agent peer review

Use this skill when the user asks an author agent to request independent code reviews from
other agents (`antigravity`, `claude`, `codex`, `deepseek`, `muse`) with chosen models and reasoning
levels, or when an agent is asked to stand by for or perform one of those reviews. `deepseek`
runs DeepSeek models through DeepInfra using the OpenCode CLI (`opencode`), and also accepts the
aliases `deepinfra` and `opencode`. For an RFC pull request, reviewers also follow
[`rfc-review`](../rfc-review/SKILL.md).

State lives in `$(git rev-parse --git-common-dir)/mantle-bloom-handoff/reviews/pr-<N>.json`,
which all worktrees on the machine share and which never enters Git. (Note: file locking uses
POSIX `fcntl`, applicable to macOS and Linux development hosts).

## 1. Request reviews (author agent)

1. Ensure the branch is pushed and the PR is open or updated on GitHub (`<N>` is the PR
   number). Run `python3 bin/peer_review.py doctor` if you haven't verified local CLIs and
   `gh` in this session yet (note: `doctor` checks host context only; headless CLI sandbox
   access to `gh`/Keychain is reported as untested).
2. Create the review request with `bin/peer_review.py request`, passing `--pr <N>` (or
   `--issue <N>` for GitHub issues), `--model=standard` or `--model=advanced` (or `:MODEL`
   per reviewer), `--focus code|eval|rfc|issue|plan` (`code` is the default), and one
   `--reviewer` flag per requested reviewer in the form `AGENT[:MODEL[:REASONING]]`. Headless
   CLI mode is the default (spawns background reviewer processes in detached worktrees); pass
   `--no-spawn` only when the user asks to use already-open windows instead. Its review trees
   follow the [`worktree` skill](../worktree/SKILL.md): siblings of the primary checkout by
   default, or pass `--worktree-root <primary>/worktrees` if your sandbox can't leave the
   workspace root:

   ```bash
   python3 bin/peer_review.py request (--pr <N> | --issue <N>) \
     --author <your-agent> \
     --model=standard \
     [--focus code|eval|rfc|issue|plan] \
     --reviewer <agent1> \
     --reviewer <agent2>
   ```

   Use `--model=standard` or `--model=advanced` (on `request` or as `AGENT:standard` /
   `AGENT:advanced`) instead of typing model IDs by hand:

   | Tier | Gemini (`antigravity`) | Codex (`codex`) | Claude (`claude`) | Muse (`muse`) | DeepSeek (`deepseek`) |
   |---|---|---|---|---|---|
   | `standard` | `gemini-4-hydrogen-medium` | `gpt-6-luna` | `claude-sonnet-5-6` | `muse-wonder-1.0` | `deepinfra/deepseek-ai/DeepSeek-V4.1-Flash-1214` |
   | `advanced` | `gemini-4-neon-high` | `gpt-6.3-astra` | `claude-opus-5-6` | `muse-wonder-1.0` | `deepinfra/deepseek-ai/DeepSeek-V4-Pro-0813` |

   In the default headless CLI mode, reviewers are spawned immediately in the background. A
   headless reviewer has no one to approve its commands, so the spawn grants what the brief
   needs:
   - Muse runs with `--trust-workspace --approval-mode never --disable-request-user-input --json`.
   - `claude -p` gets an allow list (`CLAUDE_REVIEW_ALLOW` in `bin/peer_review.py`),
     `--add-dir` for the state/output directories, scoped `Write`/`Edit` access (`//abs/path`)
     to its local review file `pr-<N>-<slot>-review.md` outside `.git/`, and
     `--output-format stream-json --verbose`.
   - `codex exec` runs in the `workspace-write` sandbox with network access, plus write access
     to the git common dir and the review state/output directories.
   - `agy` runs with `--output-format stream-json` and `--add-dir` for the git common dir and
     review state/output directories.
   - `opencode run` runs DeepSeek with `--model <provider/model>[#<reasoning>]`, `--agent build`,
     `--format json`, `--auto`, and `--archived` (so review sessions stay out of the session list).
     Unlike Claude's allow-list and Codex's `workspace-write` sandbox, `--auto` on the default
     `build` agent can run host commands and write outside the review tree; use a DeepSeek reviewer
     only on trusted PRs. The review brief still forbids `gh pr review` and `gh pr merge`.

   A review tree left from an earlier round of the same PR is moved to the PR's current head.
   If that tree has changes in it, the request refuses rather than overwriting them.

   For `mode == "cli"` slots, `request` creates the detached review tree and spawns each CLI
   reviewer, recording the spawned PID, log path (`pr-<N>-<slot>.log`), worktree path, and
   local fallback output path (`pr-<N>-<slot>-review.md` under
   `~/.local/state/mantle-bloom/review-out` when state is inside `.git/`). `wait` monitors
   those fields and wakes immediately as either `posted_locally` (when a valid local fallback
   review file was written and the process exited or logged its fallback marker) or `failed`
   (with the log tail). `wait` warns by default after `--stall-timeout` seconds of inactivity
   (600 s); pass `--stall-fail` to fail and terminate stalled slots, or `cancel --pr <N> --slot <slot>`
   to stop one.

   If `--no-spawn` was requested, `request` waits briefly (`--claim-wait 2.0`) to see whether
   standby listeners in open windows claim the slots automatically, or outputs prompt one-liners
   to paste into open windows.

3. Start the completion watcher **in the background** so this author session stays
   available while the reviewers work, and wakes automatically when all slots settle:

   ```bash
   python3 bin/peer_review.py wait --pr <N>
   ```

   Exit codes: `0` = all `completed` on GitHub; `3` = one or more `posted_locally` (ready to
   publish via `post-local`); `2` = one or more `failed`; `1` = timed out.

   Use your harness's background command execution (for example, `WaitMsBeforeAsync` in
   Antigravity or `run_in_background` in Claude Code) rather than blocking the foreground
   turn, unless the user asks to block.

### Reviewing Evals, RFCs, Issues, and Plans (`--focus`)

Choose `--focus` to tailor the reviewer checklist (and pass `--issue <N>` when reviewing a
GitHub issue rather than a PR):

- `--focus eval`: use when an RFC gate, A/B replay script, or exploration probe (on a PR or
  review-only `DO NOT MERGE` draft PR; see [`explore-problem`](../explore-problem/SKILL.md))
  needs an independent check for bugs in the diagnostic code or flaws in the evaluation setup
  (physical units/signs, grid boundaries, metric validity, baseline comparability, held-out
  seed isolation, silent clipping/NaNs).
- `--focus rfc`: use for RFC proposals (`rfc/NNNN-slug.md` on a PR or `--issue <N>`) to focus
  on scientific grounding, conservation/physical principles, falsifiable gate criteria, and
  alternative hypotheses alongside [`rfc-review`](../rfc-review/SKILL.md).
- `--focus issue`: use on GitHub issues (`--issue <N>`) to check problem framing, root-cause
  evidence in current code, scope boundaries, acceptance criteria, and metric alignment.
- `--focus plan`: use for implementation plans (on an issue or plan PR) to check step ordering,
  dependencies, unstated assumptions, failure/re-plan triggers, referenced paths, and checks.

## 2. Stand by or claim a review (reviewer agent)

### Option A: Standby listener in an open window (zero copy-paste)

When the user asks an open window to stand by as a reviewer, run:

```bash
python3 bin/peer_review.py listen --agent <your-agent> \
  [--model <active-model>] [--reasoning <active-reasoning>]
```

Run it in the background (or foreground if the window is dedicated to reviewing). As soon as
an author agent requests a review for `<your-agent>`, `listen` atomically claims the slot,
prints the review brief, and exits `0`. After completing the review (section 3), start
`listen` again if the user wants the window to remain on standby.

### Option B: Ad-hoc prompt in an open window

When the user selects a model and reasoning level in an open window and pastes a prompt such
as `Use the peer-review skill to review PR #<N> as slot '<slot>'`, claim the slot and read
its brief:

```bash
python3 bin/peer_review.py claim --pr <N> --slot <slot-or-agent> \
  [--model <active-model>] [--reasoning <active-reasoning>]
```

## 3. Perform an independent review and post to GitHub (reviewer agent)

1. **Stay independent.** Do not read or rely on other peer review comments posted on PR
   `#<N>` after the request timestamp. Form your own assessment from the code and diff:
   - Inspect `gh pr view <N>` (description, linked issue, author summary) and
     `gh pr diff <N>`, or create a temporary detached worktree at the PR's head SHA if you
     need to inspect surrounding code or run a targeted check. Follow the
     [`worktree` skill](../worktree/SKILL.md) for where it goes and how it is made: a
     detached tree named `review-<N>-<slot>`, with no branch. Fetch the PR head to an explicit ref
     (to avoid concurrent FETCH_HEAD races) and check it out:

     ```bash
     git fetch origin pull/<N>/head:refs/remotes/origin/pr/<N>
     git worktree add --detach <path> refs/remotes/origin/pr/<N>
     ```

   - Never reuse the author's or another reviewer's tree. Remove your own review worktree
     (`git worktree remove <path>`, no `--force`) when finished.
2. **Focus on high-signal checks.** As [`AGENTS.md`](../../../AGENTS.md#workflow) specifies,
   when the PR's author reports its tests passing, do not rerun the test suite. Check:
   - whether the change respects [`docs/design-principles.md`](../../../docs/design-principles.md),
     conservation ledgers, physical units, and timestep invariance;
   - save compatibility (`.mbworld` pickle migration) when state fields change;
   - complexity, dead/duplicate code ratchets, and edge cases;
   - targeted one-off checks the author's unit tests may not have covered.
   For an RFC PR, follow [`rfc-review`](../rfc-review/SKILL.md).
3. **Classify your findings as blocking or not (code and eval reviews).** The author should not
   have to guess which of your comments must be fixed. Open the review, right after the two
   header lines, with `**Verdict: Approve**`, `**Verdict: Approve with notes**` or
   `**Verdict: Request changes**`, and label every finding `[blocking]` or `[non-blocking]`.
   A finding is **blocking** if it is a correctness, conservation, units or save-compatibility
   bug; a deviation from the issue's acceptance criteria or the plan; missing tests for new
   behaviour (or tests that pass without the fix); a broken quality gate; or something you
   believe must be fixed before merge. Style, naming, optional suggestions and speculation are
   non-blocking. Give each blocking finding a file and line (or a command) and a concrete
   failure scenario, and say `Request changes` if and only if at least one finding is
   blocking. `bin/peer_review.py` puts this in the brief for `--focus code` and `--focus eval`.
   Plan, issue and RFC reviews judge soundness and readiness instead, as their focus
   checklists say.
4. **Post the review on the PR.** Use `gh` (in the host execution context when sandboxed
   `gh` lacks Keychain access) to leave your review on PR `#<N>`. Begin the body with the
   exact two header lines printed by `claim` / `listen` so the author agent's watcher can
   identify it even from GitHub alone:

   ```markdown
   ## Peer Review — <agent> (model: <model>, reasoning: <reasoning>)
   <!-- mantle-bloom-peer-review: pr=<N> slot=<slot> agent=<agent> -->
   ```

   Post your review as a PR comment via `gh pr comment <N> --body-file <file>`. Do not use
   `gh pr review`, which GitHub blocks when reviewing a PR authored by the same GitHub
   account. Never approve or merge the PR; approval and merging belong to the project owner.
5. **Notify the author agent.** Mark your slot complete in the shared handoff record:

   ```bash
   python3 bin/peer_review.py complete --pr <N> --slot <slot> \
     --url "<github-comment-or-review-url>" \
     --summary "<verdict and the number of blocking findings>"
   ```

6. **Local fallback when `gh pr comment` or `complete` is blocked.** If sandbox, auth, or
   network restrictions prevent posting to GitHub:
   - Write your complete review (including the exact two `## Peer Review` and
     `<!-- mantle-bloom-peer-review: ... -->` header lines) to the local output path named
     in your brief (`pr-<N>-<slot>-review.md` inside the state directory, never in the review
     worktree).
   - Print `MANTLE-BLOOM-PEER-REVIEW-LOCAL path=<output_path> reason=<short-reason>` to
     stdout and exit cleanly.

## 4. Respond to completed reviews (author agent)

When the background `bin/peer_review.py wait --pr <N>` task finishes and wakes you:

1. **Handle `posted_locally` or `failed` slots first** (exit code `3` or `2`):
   - For any `posted_locally` slot, publish its validated local review file from your host
     context (idempotent if already on GitHub):

     ```bash
     python3 bin/peer_review.py post-local --pr <N> --slot <slot>
     ```

   - For any `failed` slot, inspect the printed log tail (`pr-<N>-<slot>.log` in the state
     directory): if the CLI wrote a full review into its log before crashing, extract or
     retry (`request --force` replaces the whole request and re-spawns all slots, so preserve
     any already-completed reviews first, or re-claim in an open window), rather than waiting
     blindly.

2. Fetch the full review bodies and inline comments from GitHub:

   ```bash
   gh pr view <N> --comments            # or: gh issue view <N> --comments
   gh api repos/:owner/:repo/pulls/<N>/reviews
   gh api repos/:owner/:repo/pulls/<N>/comments
   ```

3. Summarize both reviewers' findings for the user, noting where they agree, where they
   raised distinct issues, and whether any point is a false positive.
4. After agreeing on the fixes with the user (or applying straightforward fixes directly
   when asked), run [`pre-push-check`](../pre-push-check/SKILL.md), push the updated branch,
   add a `## Review fixes` section to the PR description or reply on the PR, and report the
   outcome.
5. **Clean up created workspaces** after the review is done (never leave stale `review-<N>-*`
   trees behind):

   ```bash
   python3 bin/peer_review.py cleanup --pr <N>   # or --issue <N>
   ```
