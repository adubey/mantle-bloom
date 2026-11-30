---
name: pre-push-check
description: Run mantle-bloom's pre-push verification (ruff, dead/duplicate-code checks, affected backend unit tests, frontend lint and build when touched) and report the results. Use before pushing a branch, opening or updating a PR, or saying a task is done.
---

# Pre-push check

Run these from the worktree root, in order, and stop to fix anything that fails.

1. **Is the branch current?** Run `git fetch origin` and
   `git merge-base --is-ancestor origin/main HEAD`. If it's behind and touches the same
   files as recent merges, merge `origin/main` first. Ask before rewriting history that's
   already pushed, unless you are rebasing this task's own agent branch.

2. **Lint:** `backend/.venv/bin/ruff check`. `--fix` is safe for unused imports. Delete a
   dead local only after checking that it isn't a sign of a missing step. A C901 finding
   means split the function, not add a `noqa`.

3. **Dead and duplicate code:** `./bin/quality_check.sh` (vulture, knip, jscpd; seconds).
   Fix findings rather than adding them to `vulture_whitelist.py` or the jscpd baseline;
   see the ratchet note in AGENTS.md.

4. **Targeted unit tests:** Run the unit test file(s) for the module(s) you changed
   (`backend/.venv/bin/python -m pytest -n 0 backend/unit_tests/test_<module>.py`). GitHub
   CI (`.github/workflows/test.yml`) runs `./bin/affected_test.sh` on every PR and
   `full-suite.yml` runs the full unit suite on a schedule, so do not run the full unit
   suite locally, and do not run `./bin/affected_test.sh --base origin/main` when it falls
   back to the full suite or maps to many test files — let GitHub CI run that online. If
   you do run a multi-worker test command, check [`compute-budget`](../compute-budget/SKILL.md)
   first. You can skip this if this exact HEAD already passed in this session.

5. **Frontend**, only if `git diff --name-only origin/main...HEAD -- frontend` is non-empty:
   `cd frontend && npm run lint && npm run build`. The build runs `tsc`, which is the
   typecheck.

6. **Stress tests:** Do not run `./bin/stress_test.sh` locally before pushing; GitHub CI
   runs stress tests nightly (`full-suite.yml`). Only run a specific stress test locally
   when explicitly asked or when directly debugging a stress-test failure (and check
   `compute-budget` first). Otherwise just say it wasn't run.

7. **Report** each check: pass or fail, the test counts, and failing output verbatim. Only
   call a failure pre-existing after reproducing it on the `origin/main` baseline worktree.
