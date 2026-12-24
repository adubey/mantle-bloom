# Independent review checkpoint: M1–M4

## Questions for the reviewer

Please independently inspect the current implementation, issue #1303, plan-v2, the evidence links
below, and the current review findings. Assess:

1. Could the M2–M4 implementation have correctness, numerical, lifetime, concurrency, or
   performance-accounting problems that current tests miss?
2. Were the comparisons run on the right registered openings with comparable controls and
   intervals? Which existing results are valid, invalid, or need to be rerun?
3. Given the measured results, should the optimization ladder continue as planned, should M1–M4
   be amended after M5/M6 evidence is complete, should particular arms be abandoned, or should
   specific experiments be repeated? Please distinguish a recommendation from evidence already
   established; do not assume the plan must be revised immediately.

Use the issue plan at <https://github.com/adubey/mantle-bloom/issues/1303#issuecomment-7983916784>
and the M3 amendment at
<https://github.com/adubey/mantle-bloom/issues/1303#issuecomment-8043759898> as the contract.
Review code at PR #1308 head `843e7f0c` plus subsequent evidence-only commits, and read the
implementation with its frozen Rust oracle. The worktree branch is `codex/issue-1303-glacier-march-optimizations`.

## Cache lifetime and timing protocol

The shape/scalar cache is not chained across ice solves. `solve_plastic_body_with_sparse` creates
a fresh `ShapeCache` for one plastic body solve. That cache is reused for the scalar extent trials,
geometry and rate/budget evaluations inside that body solve, then is dropped when the function
returns. `solve_one_plastic_body` invokes it during one `step_ice` call. A later body or later
`step_ice` call creates another cache. The march graph can persist across sea-level re-solves, but
that is a separate graph/ocean-mask cache; it does not retain `ShapeCache` geometry. Therefore no
cross-step cache warming is assumed in the comparisons.

Each timing-only process calls `step_world` once. That is one model/world step, and its one
`_march_glacier` call can contain hundreds of internal `step_ice` calls and sea-level re-solves.
The M4 `march_timings` interval measures `_march_glacier`, excluding process startup and final
world-state hashing. It is not an average over several consecutive world steps. Multi-step
performance is unmeasured and must not be inferred from this protocol.

## Evidence to review

- M1 established the reference, workload admission, harness and ceilings. The exact 67.9 Myr
  mature save is unavailable; a separately labelled 67.4 Myr replacement was admitted. The
  held-out opening was used for reference/R parity only before optimization.
- M2 C (`R→C`) preserved exact outputs. The reported clean whole-march comparisons were slower
  for C by approximately 3.0–3.7% on all four workloads. M2 CL (`C→CL`) was mixed and inconclusive:
  young +3.51%, mature −0.11%, historical −1.05%, seed-30 D4 +0.12% (positive means treatment
  faster). These were separate timing campaigns and their raw seconds are not all directly
  comparable to later campaigns.
- M3 CLS exactness matched CL on the four registered workloads. Final-head paired whole-march
  speedups were young −4.36%, mature −3.60%, historical −5.54%, D4 −0.10%. Isolated R+S kernel
  comparisons were slower in all 12 pairs (−2.82% to −5.82%); no repeatable density crossover was
  found. The owner-approved amendment records M3 as an evaluated negative path, with CL as M4's
  baseline and CLS only as an ablation.
- M4 added CLR (CL plus local repair) and CLSR (repair plus sparse). Rust debug/release suites
  passed 84 tests each; focused Python glacier, ice-sheet and march-parity suites passed 84 tests.
  Fixtures include a successful localized repair, asymmetric graph fallback, outside-improvement
  fallback, region-size crossover, and 24 deterministic weighted-line cases versus the frozen
  reference. The full plan-v2 adversarial fixture list and CLSR gates are still incomplete.
- A serious M4 workload identity mismatch was found in review. The first young timing used the
  un-warmed `young-d4.bloom` (228 ice solves/685 ordered calls), while the registered young
  workload is `young-d4-warm.bloom` (183 solves/550 calls). The first young timing result must be
  discarded. The corrected CL/CLR exact-digest run on the warmed opening matches 550 calls and
  final world. Its three paired timings were collected under high load (one-minute load average
  19.72–22.43): median wall speedup +0.52%, CPU −1.27%. These timings are unusable for selecting
  an arm and must be rerun after removing CL tracking overhead. A current-source rerun now exists
  in `analysis/issue1303/m4-young-warm-postfix-summary.json`: three warmed-opening pairs match
  exact digest controls and 183 ordered calls, but load averages 19.4–22.1 make the timing
  diagnostic only. CLR is slower in every pair (wall median −2.83%, CPU median −5.44%).
- Historical seed-30 CL/CLR exactness matched 1,000 ordered calls; the pre-fix three-pair median
  speedup was −0.97% (range −1.25% to +1.15%), CPU −1.36%.
- Seed-30 D4 CL/CLR exactness matched 1,201 ordered calls; the pre-fix three-pair median speedup
  was −0.54% (range −3.15% to +2.70%), CPU −1.45%.
- Audit-off young CLR profile on the wrong/cold opening counted 12,501 repair attempts, 4,742
  accepted local repairs and 7,759 full-sweep fallbacks. Treat its counts as diagnostic for that
  run only; do not transfer them to the registered warmed opening.
- Compact M4 timing/build data is in `analysis/issue1303/m4-registered-cl-vs-clr-summary.json`;
  its young entry is stale and must be replaced with the corrected warmed-opening result. The
  M4 implementation and report are in the PR.

## Astra 6.3 independent review (high reasoning)

Astra reviewed the implementation, plan-v2, and the checkpoint evidence. Its disposition is
**continue the investigation, withhold promotion, and do not abandon the entire strategy yet**.
It recommends correcting only affected gates rather than wholesale reruns, keeping held-out sealed
until selection, and comparing direct R with the best compatible subset after M5/M6. If no
repeatable win survives, retain R/diagnostics and remove losing paths; revise scope based on that
evidence.

Specific findings to resolve or explicitly bound:

- M2 C→CL whole-march timing and CL profiles for historical and D4 used 100 kyr, while the
  registered interval is 250 kyr. These are shorter-horizon diagnostics, not registered gate
  evidence. M2 C kernel captures and M3 final CL/CLS at 250 kyr are unaffected. Repeat at 250 kyr
  if L is selected or a registered gate claim is needed. Raw private captures are in
  `m2-cl-g3-c-vs-cl-20261224-final9b/seed30-{historical,d4}-r{1,2,3}-{C,CL}.json`.
- The old M4 CL control paid repair-tracking overhead. Rerun stripped CL against CLR before
  interpreting local repair's incremental cost.
- Repair safety may miss incoming causal/reachability guards. Check fallback for noncausal margin
  or outside seeds, causality before settled-node shortcuts, and that outside sources are reachable
  and finite. Add irregular-graph per-pass oracle differential tests with repair actually enabled.
- M3 sparse budget loops still scan every node and R+S used one order and one repeat per call,
  below plan-v2's seven-repeat gate. Since sparse measured slower, repeat only if a formal gate or
  renewed selection need remains. Profile repeated reverse scans in `repair_graph_supported`.
- Cache lifetime is sound: ShapeCache is fresh per plastic-body solve and never chained between
  `step_ice` calls or world steps. MarchGraph can persist across sea-level resolves; that is a
  separate cache.

## Current review findings

Codex's advanced M4 eval review found two blockers:

1. The young M4 timing/evidence used the wrong opening and omitted the registered warmed opening
   checksum and effective controls. This is being corrected against the warmed save and detached
   reference.
2. The PR leaves M4 adversarial fixtures, CLSR V4, remaining experiments and the held-out gate
   open; M3/M4 have no repeatable march win, while the selector still defaults to C and exposes
   experimental sparse arms. The full remaining ladder and held-out validation must be completed
   before issue closure; keep held-out results isolated until the production subset is frozen.

Claude's M4 review was still claimed/in progress at the last status check. Muse has not yet reviewed the M4 checkpoint.
The user requested reviews from Claude, Muse and Codex, and an additional high-reasoning review by
Codex Astra 6.3, Claude Opus 5.6 or Gemini Neon. The Astra 6.3 review should specifically assess
the implementation, evaluation setup, and whether to update/abandon/rerun M1–M4 after M5/M6 data.

## Not complete

M4 remains in progress. M5 speculation and band experiments, M6 selection/production cleanup,
held-out evaluation, final all-six/leave-one-out matrix, final production verification, final
whole-change review and PR readiness remain open. This checkpoint is a request for independent
direction, not a completion claim.

## Current implementation follow-up (uncommitted)

The code now allocates repair-only vectors only when CLR/CLSR enables repair. CL no longer
allocates or writes repair parents, region state, repair queues or dropped-node tracking. Repair
candidate checks also reject non-finite or non-causal values before outside-region and settled-node
shortcuts, and validate outside seed sources as settled and finite. Added regression coverage for
repair storage staying empty in CL and a floating-point non-causal candidate with `c == 0` and tiny
positive coefficients. The targeted release Rust plastic suite passes 32/32, including the frozen
reference test and local repair fixtures. A prior first attempt caught an old fixture that wrote
into a now-lazy vector; the fixture was updated to enable repair explicitly and the rerun passed.

Astra's follow-up says the first fixes closed disabled-arm allocations/writes and the immediate
local incoming-seed checks, but found two more items. **High:** in a repair-enabled full sweep,
causality must still be recorded before the settled-node shortcut so later repair is disabled if a
noncausal edge occurs. **Medium:** keep the disabled CL settled-neighbor shortcut before `upwind`,
and assert zero capacity (not just empty length) for all repair vectors. These were addressed in
the current uncommitted source: full sweeps mark repair unsafe on noncausal candidates or settled
improvements while preserving full-sweep behavior, and CL skips settled neighbors before computing
`upwind`; the capacity assertions are in the regression. The targeted release Rust plastic suite
passes 32/32 after these changes.

Astra's remaining concrete test request is an irregular-graph fixture that drives a full pass with
a noncausal edge into an already-settled node, then a flotation drop; assert repair is refused and
passes match the frozen oracle bitwise, alongside a causal fixture that actually accepts repair,
for dense and sparse configurations. That fixture has not yet been added. The M4 gate remains open;
no performance selection can be made from current timing evidence.


## Verification update

- Full Rust release suite on current uncommitted source: 88/88 passed. Focused release tests for the helper-level settled-edge certificate and irregular-graph dense/sparse parity each pass. `git diff --check` passed. `cargo fmt --check` reports extensive diffs across the Rust tree, so no formatter-wide rewrite was applied.
- Current test limitations: the helper-level test exercises certification but not the production sweep branch; the irregular graph proves successful repair parity, not unsafe fallback. No M4 timing rerun has yet been performed with stripped CL control.
