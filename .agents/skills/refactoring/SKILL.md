---
name: refactoring
description: Find, evaluate or extract a behavior-preserving seam in Mantle-Bloom. Use for reducing coupling, narrowing an interface, breaking an import cycle or making a dependency replaceable in tests.
---

# Refactor one seam

Read the relevant example in [Refactoring at seams](../../../docs/refactoring.md).
Check the current code and [architecture map](../../../docs/architecture.md) before
choosing an extraction. A proposal in an issue may already have an implementation.

## Find the choice

Trace one real caller through the operation to the state it reads or writes. Look
for a repeated backend choice, a private call back into the caller, a cache that
must have been populated earlier, or a test that generates a world to supply a
few values. Identify where production could supply an alternative.

For a survey, rank candidates by the change each would localize, evidence from
callers or tests, and migration risk. Give the proposed contract, binding point
and one check for each. Stop at recommendations when the request is for analysis.
A candidate list does not authorize implementation or opening issues.

## Bound the change

For implementation, use the existing issue workflow in [AGENTS.md](../../../AGENTS.md)
and [start-issue](../start-issue/SKILL.md) when starting a new issue. Keep the
work to one independently verifiable change. State the following before editing.

- **Choice.** What can change, which consumer should stay unchanged, and where
  will production select the behavior?
- **Contract.** Which values, operations and side effects does that consumer need?
  Include applicable units, array shapes and ordering, mutation rights, cache
  lifetime, failure behavior and lock ownership.
- **Evidence.** What observable result must stay the same, and what dependency,
  repeated decision or test setup should disappear?

If the goal concerns imports, capture the [graph diagnostic](../../../docs/refactoring.md#check-what-improved)
for the relevant modules on the task's [baseline](../worktree/SKILL.md).
For a simulation comparison, follow [replay-ab](../replay-ab/SKILL.md) and
[compute-budget](../compute-budget/SKILL.md). Choose evidence proportional to
the risk. A callback extraction can often be verified with a focused test.

## Extract and verify

1. Use [test-writer](../test-writer/SKILL.md) to find or add a test of the
   observable behavior. Choose inputs that expose a wrong binding, such as
   non-Earth values, rotated coordinates or different index orders of equal length.
2. Choose a shared function for repeated calculations, a callable for one action,
   a value object for aligned data or a consumer-owned protocol for a capability.
   Reuse an existing contract when it fits. Avoid a mirror of `World`, a new global
   registry or a dispatch inside a per-node loop.
3. Bind the current implementation at the caller. Migrate the consumer and remove
   the old dependency where possible. Preserve the default path, solver order,
   random draws, material accounting and [save compatibility](../../../docs/save-compatibility.md).
   If behavior must change, separate that decision from the refactor and follow
   the model-change guidance in AGENTS.md.
4. Exercise the real consumer with a substitute and check the production binding.
   Keep integration coverage for responsibilities outside the seam, such as
   session cleanup or cache invalidation. If outputs diverge, isolate the first
   difference before widening a tolerance or updating expected values.
5. Recheck the original evidence. For graph comparisons, report both revisions,
   the same module list and the test inventory. Distinguish type-only dependencies,
   selected files and measured runtime. Leave the selector and quality baselines
   intact.

Use [documentation](../documentation/SKILL.md) for changed boundaries and
[pre-push-check](../pre-push-check/SKILL.md) for delivery. Report the choice that
moved, the production binding, checks run and any coupling that remains. Leave
unrelated candidates for separate work.
