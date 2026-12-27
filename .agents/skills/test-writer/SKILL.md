---
name: test-writer
description: Write or change Mantle-Bloom backend and frontend tests, regression cases, fixtures and test doubles. Use when adding coverage or reducing test cost to preserve correctness, isolate state and avoid repeated simulation work.
---

# Write Mantle-Bloom tests

## Define what must fail

Name the observable behavior and a plausible defect the test would catch. Check nearby
tests for the same claim. Add a case for a distinct boundary, failure mode or invariant.
For a bug fix, verify the regression fails on the broken behavior for the expected reason.
For simulation changes, derive an expectation from the model invariant or an independent
example. Avoid recomputing expected values with the implementation under test.

## Choose the smallest input that exercises that behavior

Trace the path from setup to assertion, including fixtures and helpers. For each world
build, step, climate solve, render or save round trip, ask what assertion needs its output.
Generating a planet can solve climate to initialize rivers even with climate stepping off.
Parameterization multiplies this cost.

| What the test needs | Start with |
|---|---|
| A calculation or invariant | Explicit values, small arrays or a tiny plate patch. Keep real units, geometry and conservation constraints. |
| A route with no world | The fresh `client` session in [test_main.py](../../../backend/unit_tests/test_main.py). Keep the missing-world branch reachable. |
| A live world for validation, control edits, errors or bookkeeping | Reuse `validation_world` where available. It installs a fresh `World(seed=0, plates=[])` via `main._set_world` under the session lock. If the test spans both states, install it only after checking the empty session. |
| Progress, cancellation, publication or failure handling | Supply events or an exception at the producer boundary. Exercise the real consumer, session, lock and cleanup. Check event order, final state and forbidden effects. |
| Generated defaults, actual terrain, physics, persistence or rendering | Build a representative input and run the operation being tested. A bare `World` has different force and tuning defaults. Preserve independent builds for determinism and enough steps for the claimed behavior. |
| A frontend interaction | Follow [frontend test conventions](../../../frontend/tests/README.md). Stub network responses at `fetch`, exercise the UI and reset DOM, timers and pending work. |

Check that a reduced fixture still reaches the intended branch. A 400 from a different
validator or an empty loop over plates can make a broken test pass. Assert the specific
error or output and relevant state changes. For rejected edits, verify state that could
have changed, including deferred work or persisted data where relevant.

## Keep dependencies and state narrow

- Use the existing interface closest to the expensive collaborator. For example, feed
  progress tuples to the real stream serializer. Match the producer's signature and
  failure behavior. Keep a real producer-to-consumer test. Avoid mocking the outcome
  being asserted or replacing cheap, shared math just because many tests reach it.
- When several tests need identical generated inputs, consider a private module-scoped
  template and a fresh deep copy per consumer. Pin all relevant inputs, including climate
  mode, before test-specific patches. Check copy cost and isolation. Never share mutable
  worlds, arrays, sessions, runners or caches across tests. Each xdist worker may build
  its own template. See [the erosion fixtures](../../../backend/unit_tests/test_erosion.py).
- Keep expensive fixtures opt-in and near their consumers. Use narrow imports for pure
  tests. [Affected-test selection](../../../bin/list_affected_tests.py) follows transitive
  imports at file granularity, so a runtime mock alone cannot narrow it. Avoid pulling
  app assembly into a kernel test or moving a one-file helper into shared configuration.

## Verify correctness and cost

Follow [AGENTS.md](../../../AGENTS.md) and the [compute budget](../compute-budget/SKILL.md).
Run the focused cases and the relevant repository checks. For Python, inspect setup,
call and teardown together. From the repository root, adapt this example to the case.

```sh
(cd backend && .venv/bin/python -m pytest -q -n 0 --durations=10 --durations-min=0 \
  unit_tests/test_main.py::test_step_rejects_invalid_years)
```

Keep routine unit cases well under a second. If a case is slow, isolate the expensive
step first. Keep genuinely long full-simulation checks in `backend/stress_tests/`.

For a fixture refactor, preserve case IDs and assertions. Compare the same cases and
worker count before and after. Check standalone and reversed order for shared state,
including template integrity. Compare relevant responses, invariants and side effects.
If tracing overlap, count distinct cases per line, separate setup from calls and inspect
lost paths. Line counts alone cannot prove redundancy or correctness. Time separately
with tracing off.

When cost matters, report what stayed real, what was substituted, the measured expensive
operation counts or timings, and any remaining coverage risk. Distinguish focused serial
timings from parallel suite results.
