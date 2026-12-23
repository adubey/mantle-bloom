---
name: issue-to-pr
description: Take a Mantle-Bloom issue all the way to an open PR that closes it. A powerful model writes and a peer rewrites a milestone plan, then the implementing agent builds each milestone and loops peer reviews (at most two reviewers at a time, at most four rounds) before the PR is marked ready. Use when asked to implement, fix or resolve an issue end to end, or to "set a goal" of a PR for an issue. Works for Antigravity, Claude Code and Codex as the implementor.
---

# Issue to PR

**Goal (state it back to the user, and register it with your harness's goal or task list if it has
one):** *open a PR whose body says `Closes #<N>`, with every plan milestone implemented and
reviewed, and the pre-push checks passing.* You are done when that PR is ready for review.
Never run `gh pr merge`: merging is the user's job.

You are the **implementor**: the agent running this skill. Use your own identifier for
`<agent>` (`claude`, `codex` or `gemini`; the `peer_review.py` name for Gemini is
`antigravity`). This skill composes other skills instead of repeating them:
[`start-issue`](../start-issue/SKILL.md), [`worktree`](../worktree/SKILL.md),
[`peer-review`](../peer-review/SKILL.md), [`pre-push-check`](../pre-push-check/SKILL.md),
[`compute-budget`](../compute-budget/SKILL.md) and
[`project-management`](../project-management/SKILL.md).

## Models

Pass these exact IDs (`bin/peer_review.py` tiers lag them):

| Name | Planner or reviewer | Reviewer spec for `request` | Headless command for step 2 |
|---|---|---|---|
| Gemini Neon | both | `antigravity:gemini-4-neon-high` | `agy --model gemini-4-neon-high --effort high --mode plan -p "<prompt>"` |
| Codex Astra 6.3 | both | `codex:gpt-6.3-astra:high` | `codex exec --cd <tree> -m gpt-6.3-astra -c model_reasoning_effort=high -s read-only -o <plan.md> "<prompt>"` |
| Claude Opus 5.5 | both | `claude:claude-opus-5-5:high` | `claude -p --model claude-opus-5-5 --effort high --permission-mode plan "<prompt>"` |
| Muse Wonder | reviewer only | `muse:muse-wonder-1.0` | not used |

If a model ID is rejected, list the CLI's models (`agy models`, `~/.codex/models_cache.json`,
`claude --help`), pick the nearest same-family model, and tell the user which you used.
Run `python3 bin/peer_review.py doctor` once; drop any model whose CLI is missing.

## 1. Set up

1. Follow [`start-issue`](../start-issue/SKILL.md): read the issue and its comments, check RFC
   context (stop and raise it if the RFC isn't accepted), create the worktree and branch
   `<agent>/issue-<N>-<slug>`, run `./bin/setup.sh`, and set the project status to In Progress.
2. Keep a progress ledger so a compacted or restarted session can resume. Create it in the
   handoff directory (never commit it; see AGENTS.md "Private local evidence handoffs"):

   ```bash
   handoff="$(cd "$(git rev-parse --git-common-dir)" && pwd)/mantle-bloom-handoff"
   ledger="$handoff/issue-to-pr/issue-<N>"; mkdir -p "$ledger"
   ```

   `$ledger/state.md` records: plan version and file, current milestone, review round, the PR
   number, and each milestone's commit range. Update it after every step below.

## 2. Plan (a powerful model writes it, a peer critiques it, the author rewrites it)

1. **Pick the planner.** Choose one of Gemini Neon, Codex Astra 6.3 or Claude Opus 5.5 (any, even
   your own family, because it runs as a separate headless process). Call the other two the
   plan reviewers.
2. **Write the planner's prompt** to `$ledger/plan-prompt.md`, with the issue body, its comments
   and any RFC section it cites pasted in (the planner only needs read access, not `gh`). Ask for:
   - **Approach:** root cause or design, the principle in `docs/design-principles.md` it serves,
     the invariant or metric that will show it works, and alternatives rejected.
   - **Milestones**, ordered, each independently committable and reviewable (aim for 2 to 6;
     one is fine for a small issue). Per milestone: goal; files and symbols touched (verified by
     reading the repo, not guessed); tests to add (a bug fix needs one that fails without it);
     the exact verification commands; acceptance criteria; and risks, including save
     compatibility, docs to update and quality-gate ratchets.
   - **Out of scope**, **open questions**, and **re-plan triggers**.
   - A hard rule: *read only; do not edit the repo; reply with the plan in Markdown.*
3. **Run it headless from the worktree**, writing `$ledger/plan-v1.md` (the `codex` form writes
   it with `-o`; redirect stdout for the others). Run it in the background if it will exceed
   your harness's command timeout. Read the plan and reject it, and rerun with a sharper prompt,
   if it names files or symbols that don't exist.
4. **Post the plan on the issue**, because reviewers only see the issue and the repo:
   `gh issue comment <N> --body-file $ledger/plan-v1.md`, with `## Implementation plan (v1)` as
   its first line.
5. **Peer-review the plan.** Request at least one reviewer (default both of the other two) with
   `--issue <N> --focus plan --force`, e.g.

   ```bash
   python3 bin/peer_review.py request --issue <N> --author <agent> --focus plan --force \
     --reviewer <spec-1> --reviewer <spec-2>
   python3 bin/peer_review.py wait --issue <N>      # in the background; follow peer-review section 4
   ```

   Handle `posted_locally` and `failed` slots as [`peer-review`](../peer-review/SKILL.md#4-respond-to-completed-reviews-author-agent)
   says, then read the plan reviews on the issue. A headless Antigravity reviewer can finish a
   full review and then be denied `gh issue comment` or `gh pr comment`, which marks its slot
   `failed`. Its log tail then names the file it wrote (under `~/.gemini/antigravity-cli/brain/*/scratch/`).
   If that file has the two `## Peer Review` header lines, post it unmodified yourself with
   `gh issue comment <N> --body-file <file>` (or `gh pr comment`), and say so in the ledger;
   don't rerun the reviewer.
6. **The planner revises.** Give the *same* planner model its plan plus the reviews, and have it
   update or rewrite the plan (milestone changes, rationale for each accepted or rejected
   critique). Save it as `$ledger/plan-v2.md` and post it as `## Implementation plan (v2)`. Do one
   revision pass; if a reviewer found a fatal flaw, re-review v2 once before continuing.
7. Run `python3 bin/peer_review.py cleanup --issue <N>`. If the plan still has open questions
   that only the user can answer, ask them now. Otherwise don't stop.

## 3. Implement, milestone by milestone

Read the final plan yourself, in full, before writing code. It is the contract: if you find it
wrong, follow its re-plan triggers (amend the plan, post the amendment on the issue and note
why) rather than silently drifting.

For each milestone in order:

1. **Implement it as planned.** Follow the repo conventions (AGENTS.md: tests mirror modules,
   comments say why and cite the issue, update `docs/` for new behaviour, no ratchet additions,
   complexity cap). Check [`compute-budget`](../compute-budget/SKILL.md) before any heavy run.
2. **Check it** with [`pre-push-check`](../pre-push-check/SKILL.md), then commit with an imperative
   subject, and push (`git push -u origin <branch>`: the worktree's branch tracks `origin/main`
   until you do). Run test groups longer than your harness's command timeout in the background
   and wait for them, one heavy run at a time; a `test_main.py` group takes about ten minutes.
   `bin/unit_test.sh` always appends the full suite and `bin/list_affected_tests.py` selects the
   whole suite when `conftest.py` or a shared fixture module changed, so in that case run the
   test files for the touched modules directly (`python -m pytest -q -p no:cacheprovider <files>`),
   in groups, and say in the PR's `## Verification` that CI runs the rest.
3. **Make sure a PR exists.** `peer_review.py` reviews pushed code through a PR number, so after
   milestone 1 open a **draft** PR (`gh pr create --draft`) with a `## Summary` and
   `Closes #<N>`, and reuse it for every later milestone. Do not mark it ready until step 4.
4. **Scope the review.** Edit the PR body's `## Review scope` section to name the milestone
   (`k of M`), its commit range, the plan comment's URL, and what the reviewers should not
   re-litigate (earlier milestones that passed review). Reviewers read the PR description.
5. **Review rounds** (round `r` = 1, 2, 3, 4). Request **at most two** reviewers at a time from
   Gemini Neon, Codex Astra 6.3, Claude Opus 5.5 and Muse Wonder. Prefer families other than
   your own, and vary the pair between rounds so the same blind spot isn't checked twice:

   ```bash
   python3 bin/peer_review.py request --pr <PR> --author <agent> --focus code --force \
     --reviewer <spec-1> --reviewer <spec-2>
   python3 bin/peer_review.py wait --pr <PR>        # in the background
   ```

   Use `--focus eval` when the milestone is a diagnostic or A/B script. Handle
   `posted_locally` and `failed` slots first; a failed slot gets re-requested (it doesn't count
   as a clean review), and a round counts only if at least one review completed. Then read every
   review on the PR.

   What goes wrong in practice:
   - A headless reviewer often dies at launch (`exited without completing`). Check
     `peer_review.py status --pr <PR>` once the wait returns, and re-request the failed slot
     once. After a second failure from the same family, swap in another family instead of
     retrying a third time.
   - `request --force` replaces the request on the PR, including a slot still running. Wait for
     in-flight slots (`status` shows `claimed`) before you re-request a failed one.
   - Gemini usually ends `posted_locally`: run `peer_review.py post-local --pr <PR> --slot antigravity`
     to publish it, then read `~/.local/state/mantle-bloom/review-out/pr-<PR>-antigravity-review.md`.
     Only that file has the full text; the status summary is one line.
   - A review takes 5 to 25 minutes. Run `wait` in the background and don't poll it.
6. **Read each reviewer's classification.** The brief makes every code reviewer open with a
   verdict (`Approve`, `Approve with notes`, `Request changes`) and label each finding
   `[blocking]` or `[non-blocking]` (see [`peer-review`](../peer-review/SKILL.md) section 3), so
   you don't classify them yourself. Treat the reviewer's label as authoritative. If a review
   comes back without labels, re-request that reviewer rather than guessing. You may reject a
   `[blocking]` finding only with evidence (a quoted line, a test, a command's output) that it
   is a false positive, and you record that evidence in the PR. Fix `[non-blocking]` findings
   when cheap, and treat one you judge a real defect as blocking. A round is **clean** if no completed review in it has an unresolved
   `[blocking]` finding.
7. **Address the round**, rerun `pre-push-check`, commit, push, and add an entry to the PR body's
   `## Review fixes` section (round, reviewers, what was fixed, what was rejected and why).
8. **Decide whether to go again.** Stop reviewing this milestone when the round just
   reviewed was clean, **or** when round 4 has been reviewed (fix its findings but request no
   round 5). Otherwise request round `r+1` on the new head. If blocking findings remain after
   round 4, carry them into the PR body under `## Unresolved review findings` and tell the user.
9. Run `python3 bin/peer_review.py cleanup --pr <PR>`, record the milestone in the ledger, and
   continue with the next one.

## 4. Finish

0. **Review the whole change once, as the last milestone.** Per-milestone reviews can't see
   seams between milestones, and a late milestone (a semantics change, a refactor of a shared
   helper) can invalidate an earlier one. Add the whole change as the final milestone of the
   ledger, scope the review to "the whole change at its head, read as one piece; look for seams
   and for claims in the PR the code doesn't back", and run the usual rounds. On issue #1295 this
   round found real bugs the milestone rounds had not.
1. Re-run [`pre-push-check`](../pre-push-check/SKILL.md) on the final head, with the whole branch
   current against `origin/main`. Anything it flags and you can't fix goes in the PR body.
   `origin/main` moves while you work: run `git fetch origin` and
   `git merge-base --is-ancestor origin/main HEAD`, and if it fails, merge `origin/main` into the
   branch (no rebase, no force-push) and re-check before pushing.
2. Finalize the PR body: `## Summary` rewritten for the whole PR (drop the "draft" and
   "milestone 1" wording left from the first push; reviewers flag it) with what changed and why, plus a
   [`replay-ab` Scorecard Table](../replay-ab/SKILL.md#scorecard-table) if the model moved),
   the plan link, `## Review fixes` across all milestones, any `## Unresolved review findings`,
   and `Closes #<N>`, then the attribution footer the harness asks for. Remove the
   `## Review scope` section, which was for the reviewers. Keep `## Verification` honest: say
   what was not run (full suite, browser, an original save that wasn't available, in which case
   name the stand-in you used and that it isn't the original evidence), and list the trade-offs
   you accepted.
3. Mark the PR ready: `gh pr ready <PR>`. Do not merge it.
4. **Clean up temporary data.** Run `python3 bin/peer_review.py cleanup --pr <PR>` and
   `cleanup --issue <N>` (add `--force` only for review trees you created), then confirm with
   `git worktree list` that no `review-*` tree for this PR or issue remains. `cleanup` can leave
   one behind (a slot that failed, or `muse`): remove it yourself with
   `git worktree remove <path>` (no `--force`; it is your review tree) and `git worktree prune`. Delete the ledger
   directory `$ledger` and any prompt or plan scratch files, and the local review output under
   `~/.local/state/mantle-bloom/review-out/` for this PR and issue (`pr-<PR>-*`, `pr-<N>-*`).
   Keep your own issue worktree until the user has seen the PR, and never remove another task's
   tree. The plan and reviews are already on GitHub.
5. Report to the user with the PR's link, the milestones done, rounds and reviewers per
   milestone, rejected findings, and anything unresolved. The goal is reached.

## Rules that are easy to forget

- Every review request is a new `request --force` on the same PR; GitHub keeps the earlier
  reviews, and the cap is two reviewers per request.
- Don't ask a reviewer to confirm that its own earlier finding was fixed: a new round is an
  independent review of the whole diff.
- Never skip the plan reviews or the milestone reviews because the change looks small; a
  one-milestone plan still gets one planner, one plan reviewer and at least one code round.
- The plan can be wrong about scale. If a milestone's review shows the design needs another
  milestone (on #1295 a "small" bug became five), amend the plan on the issue, tell the user in
  the final report, and keep each milestone independently reviewable.
- Stage only the paths you changed (`git add <paths>`); never `git add -A` in a tree that holds
  other people's or the ledger's files.
- Edit this skill (or any other tracked file) in a worktree, not in the primary checkout:
  leftover uncommitted copies there can't be cleaned up by an agent that may not restore or clean.
- If the user asks for a demo, start the PR's worktree with `./bin/restart.sh --port <free port>`
  (never 8000 or 5173), give the `http://127.0.0.1:<port>` link, and stop it later with
  `./bin/stop.sh --port <port>`.
- Branch and ownership rules are AGENTS.md's: push only your own agent branch, never
  force-push another's, never `git stash`, never merge.
