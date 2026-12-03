---
name: start-rfc
description: "Start or advance a Mantle-Bloom RFC workstream: set up its worktree, confirm owner acceptance, run diagnosis gates, plan implementation issues, and coordinate implementation PRs. Use rfc-authoring to choose the RFC number and write its scientific content."
---

# Start or advance an RFC workstream

Use this skill when RFC work begins or advances, including starting a proposal, accepting
a draft, running its diagnosis gates, or planning accepted implementation work. It owns
workstream setup and lifecycle coordination, not the scientific prose. Use
[`rfc-authoring`](../rfc-authoring/SKILL.md) to choose a new RFC's number and write or
revise its content. When resuming RFC work from an earlier session, first use
[`continue-rfc`](../continue-rfc/SKILL.md) to reconstruct state, then return here for the
next lifecycle action. Use the lifecycle in [`rfc/README.md`](../../../rfc/README.md#lifecycle)
as the canonical source for acceptance, diagnosis gates and implementation-issue timing.

## 1. Establish the RFC workstream

- Read `AGENTS.md`, `rfc/README.md`, the relevant RFC, tracking issue and PR. Verify current
  GitHub and repository state rather than relying on a status line or conversation summary.
- For a new proposal, ask [`rfc-authoring`](../rfc-authoring/SKILL.md) to choose the next
  RFC number. Do not choose or duplicate the number here. Before opening another proposal,
  check for an existing RFC covering the question.
- For project-board status changes, follow the relevant how-to in
  [`project-management`](../project-management/SKILL.md).

## 2. Set up or recover the RFC worktree

- Use `git worktree list --porcelain` and the path-resolution guidance in
  [`continue-rfc`](../continue-rfc/SKILL.md#2-find-rfc-and-evidence-worktrees) to discover
  an accessible RFC worktree and evidence. Never switch branches or overwrite another
  task's work.
- For a new RFC, create its proposal worktree from `origin/main` after `rfc-authoring` has
  selected the number. The primary checkout's local `main` may lag behind `origin`.
- For an existing draft whose worktree is unavailable, follow the isolated continuation
  branch procedure in [`continue-rfc`](../continue-rfc/SKILL.md#2-find-rfc-and-evidence-worktrees).
  For an accepted RFC, use an isolated worktree from `origin/main` when code or RFC files
  must be edited.

  Create the worktree with the [`worktree` skill](../worktree/SKILL.md), which owns the
  path, branch name, creation command and setup. Keep the proposal tree for RFC work. Each
  implementation sub-issue gets its own isolated worktree and branch from `origin/main`
  through [`start-issue`](../start-issue/SKILL.md); never switch the proposal worktree to
  an issue branch.
- Use `rfc-authoring` to write the proposal and open its RFC proposal PR. Pick free,
  non-user ports only if running the app. For before/after replay numbers, follow
  `replay-ab`.

## 3. Advance RFC lifecycle

- **Draft:** follow the [RFC lifecycle](../../../rfc/README.md#lifecycle) to verify owner
  acceptance. Set the RFC status to Accepted and create or update its tracking issue with
  diagnosis gates and planned implementation steps.
- **Accepted with diagnosis gates:** run the specified gate, verify matching prior evidence
  before an expensive rerun, and record the result using the
  [`replay-ab` Scorecard Table](../replay-ab/SKILL.md#scorecard-table) (and
  [Visual Diagnostics](../replay-ab/SKILL.md#visual-diagnostics) for spatial changes). For
  new RFCs and revisions, advance MVS gates first so MVS implementation can begin behind
  clean seams while refinement targets follow later. Track `Gate iterations: k of N`
  (default `N = 3`, where 1 iteration = 1 code or knob change + evaluation-cohort rerun;
  noise-only replicates do not count). Tuning uses the RFC's development seeds (or `smoke` /
  `eval20` when using a shared corpus), while `heldout` acceptance seeds are scored once at
  acceptance. If a gate exhausts its iteration budget or fails unexpectedly, stop rerunning
  fails unexpectedly, stop rerunning and perform the 5-way Gate Failure Triage below. Stepping
  down a fallback rung is pre-authorized only if written in the accepted RFC; only the project
  owner may change or relax a gate (`edit-rfc`).

### Gate Failure Triage

When a diagnosis gate fails, **do not relax the criterion yourself** and **do not start another
tuning rerun** until you post a structured `## Gate Failure Triage` comment on the gate or
tracking issue covering all five items, each with a verdict (`ruled out` | `suspected` |
`confirmed` | `not assessed`) and an evidence link:

- **(a) Eval validity:** Are the diagnostic evals measuring what we expect? Render and inspect
  spatial maps/distributions (`bin/debug/render_ab_maps.py`), and seek owner input or a
  targeted diagnostic `peer-review` (using `--focus eval` via a review-only draft PR when
  supported) of the eval setup. **Mandatory after the 2nd failed iteration.**
- **(b) Diagnostic code bug:** Could the probe or measurement script have a unit, sign,
  indexing, or worktree mismatch bug? Request a targeted `peer-review` (using `--focus eval`
  when supported) on the diagnostic script. **Mandatory after the 2nd failed iteration.**
- **(c) Well-defined mechanistic hypotheses:** State 1–3 concrete, preregistered hypotheses
  that could allow the gate to pass within the remaining iteration budget (no blind
  knob-sweeping).
- **(d) Underlying RFC problem:** The RFC's premise or mechanism fails -> use
  [`edit-rfc`](../edit-rfc/SKILL.md) to revise or step down to a non-pre-authorized rung, or
  recommend withdrawal via [`complete-rfc`](../complete-rfc/SKILL.md).
- **(e) Underlying simulation problem outside the RFC:** Another subsystem's bug or missing
  physics blocks the gate -> file a standalone prerequisite issue via
  [`create-issue`](../create-issue/SKILL.md) and put the gate `On Hold` rather than hacking
  around it inside the RFC.
- **Accepted: implementation planning:** follow the [RFC lifecycle](../../../rfc/README.md#lifecycle)
  for issue timing and implementation eligibility. Create dependency-ordered sub-issues as
  children of the tracking issue using [`create-issue`](../create-issue/SKILL.md). Start each
  issue with [`start-issue`](../start-issue/SKILL.md), then open an
  implementation PR for that issue. An RFC with sub-issues may therefore have multiple
  implementation PRs, generally one per sub-issue. Update the tracking checklist as gates
  and implementation steps finish.
- **RFC content needs revision:** use [`rfc-authoring`](../rfc-authoring/SKILL.md). Use
  [`rfc-review`](../rfc-review/SKILL.md) for review work and
  [`complete-rfc`](../complete-rfc/SKILL.md) to implement or withdraw an RFC.

At each start or resumption, follow
[Starting or resuming an RFC](../project-management/SKILL.md#starting-or-resuming-an-rfc)
to update its project status. `rfc-authoring` opens the RFC proposal PR; this skill
coordinates and can open implementation PRs through the issue workstreams. Do not restate
board-status procedures here.
