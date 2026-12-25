# Issue #1303 — Independent follow-up review

**Verdict: Request changes before production promotion. Continue the investigation, retain R as the fallback, and selectively rerun affected experiments.**

I reviewed the uncommitted worktree over `8403180d`, the analysis report, compact summaries, previous Astra review, private plan-v2 and supporting raw artifacts. I independently recalculated timing comparisons, reconciled profile counters and reproduced Rust source fingerprints.

The reported 35/35 focused release tests are encouraging. I did not rerun them or execute any builds, simulations or timings.

**Saving limitation:** The read-only workspace rejected attempts to save this review in the private handoff directory, so the complete report is stored here in the issue analysis directory. The review itself made no source or plan changes; the author later corrected the test-oracle issue described in finding A.1 and reran its focused test.

## A. Implementation correctness and design

### 1. Blocking — The new snapshot oracle mishandles inactive spill receivers

**Confirmed defect in test instrumentation.**

- `backend/rust/src/plastic_reference.rs:271–304`
- `backend/rust/src/plastic.rs:1116–1138,1456–1490`

The reference reconstructs dropped nodes by comparing active membership before and after flotation. The optimized implementation records every node satisfying the flotation predicate.

An already-inactive neighbor can receive positive ice through edge integration, float and acquire `phi = -∞` without undergoing an active-to-inactive transition. The optimized snapshot includes that receiver while the reference snapshot omits it.

This can produce a false differential failure despite equivalent solver behavior. It also compromises verification of an explicitly required M4 case.

**Action:** Record flotation predicate hits directly inside the reference loop. Add an inactive marine spill receiver fixture and verify its changed margin seed on the following pass.

A related trace risk concerns retained unreachable active components. The optimized local sweep can retain the previous bed fallback outside the repair region, while the reference initializes raw surfaces to infinity on every pass. Exercise a disconnected, unseeded component alongside a successful repair and distinguish raw unreachable state from post-clipping bed fallback.

Neither finding establishes a committed numerical divergence.

### 2. Blocking — M4 intermediate-state coverage remains incomplete

The latest changes materially improve the previous review's findings.

The irregular graph fixture now compares raw and clipped surfaces, reachability, active membership, mutable `phi`, depth, cover and dropped nodes for each flotation attempt in dense and sparse modes.

However:

- `plastic.rs:3642–3696` exercises one deterministic successful irregular configuration.
- `plastic.rs:3556–3578` still accumulates successful repairs across two independent extents. Its multi-repair assertion does not establish two successful repairs within one shape.
- `plastic.rs:3201–3224` disables repair in the full-solver oracle comparison.
- `backend/unit_tests/test_glacier_rust.py:81–149` compares meaningful output fields and selected ledger values without proving that local repair occurred.

**Action:** Require a genuine multi-repair shape, randomized symmetric weighted graphs, overlapping drops, alternate and lost witnesses, clipping, forced abort with full fallback, and final-attempt clearing. Compare final rates and budgets as required by plan-v2 lines 929–972.

### 3. Blocking — Production default and final comparison harness

Two previous findings remain valid.

`backend/rust/src/ice_step.rs:367–383` defaults to C and exposes no R arm. This conflicts with plan-v2 §3.2 and prevents a straightforward matched development-reference comparison.

`bin/debug/march_parity.py:72–89,448,470,479–492` assigns selector-free extensions the same `baseline` label and rejects comparisons between identical labels.

Consequently, a legitimate selector-free production build and detached baseline cannot pass the current comparison harness.

**Action:** Preserve an ordinary reference execution path until selection. Support explicitly registered, distinct baseline and production fingerprints for both world and kernel comparisons while retaining accidental self-comparison protection.

### 4. Repair safeguards and accounting

The revised certification logic is substantially stronger.

| Safeguard | Assessment |
|---|---|
| Finite, settled exterior seed requirement | Confirmed |
| Noncausal candidate checks before settled-node shortcuts | Confirmed |
| Invalid margin and wall-length rejection | Confirmed |
| Exterior improvement triggers full fallback | Conservative and appropriate |
| Inactive NaN restoration in repair mode | Previous representation concern addressed |
| Separate preparation, local, aborted and fallback timers | Implemented |

Evidence is in `plastic.rs:831–889,939–966,1055–1066,1144–1185,1346–1454`.

Remaining limitations include:

- Graph validation searches reverse adjacency on every eligible retry.
- Repair-mode inactive cleanup scans the complete domain on every pass.
- Invalidated-node counts cover successful repairs only.
- Unsafe certificate and mid-sweep abort categories still combine different causes.
- Audit mode disables local repair.
- The exterior-improvement test manually invokes sweeps, bypassing the new abort-accounting path.

The new timers overlap internal stage timers. They should never be added to those stage totals.

The existing extractor also discards body identity and domain size and restricts its CLI to R/C/CL (`bin/debug/extract_issue1303_profile.py:43,196–201,316`). The new regression verifies row count, but does not independently reconcile nonzero repair totals.

**Action:** Extend the reducer to preserve domain size, reconcile aggregates and distinguish successful from discarded work. Measure pass-zero bookkeeping on nonfloating trials.

### 5. Cache lifetime and timing boundary — Confirmed correct

The latest writeup accurately describes both.

`ShapeCache` is created inside `solve_plastic_body_with_sparse` at `plastic.rs:2165`. Serial and parallel body dispatch independently invoke that solver (`ice_step.rs:801–844`).

The cache uses bit-keyed scalar records, two retained endpoint geometries and working storage. I found no reuse across separate bodies, ice solves, glacier substeps, sea-level re-solves or marches.

`march_parity.py:348–377` measures wall and process CPU around `_march_glacier`. The march performs repeated ice solves and applicable sea-level updates (`hydrology.py:1849–1856,2007–2064`).

The measured operation is therefore a whole march containing many independent solver caches. Cross-step shape-cache warming cannot explain the results.

## B. Experimental validity

### 1. Independently verified timing campaigns

| Campaign | Evidence | Verdict |
|---|---|---|
| M1 reference | Registered openings and exact digests, contended calibration | Retain numerical evidence. Refresh variability. |
| M2 detached baseline → C | Correct horizons, alternating order, ten workers, 24 runs | Credible negative build-level result |
| M2 C → CL | All 24 timing runs used 100 kyr, high recorded load | Diagnostic only for selection |
| M3 CL → CLS | Correct horizons, alternating order, ten workers, quiet window | Strong negative result |
| M3 R+S | Fixed order, one repetition per call | Supporting evidence only |
| M4 warmed CL → CLR | Correct opening, stale build, substantial load | Diagnostic only |
| M4 historical/D4 | Correct horizons, pre-fix control | Historical evidence only |

I also compared existing ordered calls, controls, march logs and final world records against registered R artifacts. Historical C, CL and CLS agree across all four tuning workloads. Warmed M4 and the earlier seed-30 CL/CLR digest pairs agree on their respective builds.

These results establish recorded output parity for those builds. Internal decision equivalence still requires the differential fixtures.

### 2. M2 detached baseline versus C

I verified all 24 result and timing-log checksums against the manifest.

Every recorded process snapshot showed the ten known unrelated simulation processes stopped. One-minute load ranged from 1.54 to 3.44. All runs used ten Rayon workers with profiling and audit disabled.

| Workload | C wall-time increase | C CPU increase |
|---|---:|---:|
| Young | 3.69% | 3.29% |
| Mature | 3.65% | 3.40% |
| Historical | 3.00% | 2.84% |
| Density-4 | 3.03% | 2.84% |

All twelve wall and CPU pairs favored the detached baseline.

Evidence: `m2-c-whole-march-timing-summary.json:3–30,290–329`.

**Important qualification:** The arm labeled R is actually detached `7045869b`. The earlier captured R/C measurements also use that detached baseline (`m2-r-vs-c-capture-summary.json:13–47`).

The incremental cost of C against matched branch R remains unresolved. The owner's override authorizes continuation. It does not establish a production performance win.

### 3. M2 C versus CL — Horizon mismatch confirmed

I inspected the underlying 24 timing records and four full-step profiles.

| Workload | Actual horizon | Required horizon | Actual / registered substeps |
|---|---:|---:|---:|
| Young | 100 kyr | 100 kyr | 183 / 183 |
| Mature | 100 kyr | 100 kyr | 183 / 183 |
| Historical | 100 kyr | 250 kyr | 183 / 333 |
| Density-4 | 100 kyr | 250 kyr | 250 / 400 |

The updated report correctly acknowledges this mismatch.

One-minute load averaged 16.54–31.66 across the timing campaign. Every workload's paired wall range crosses zero. Both young wins occurred with C running first.

The separate registered C/CL kernel campaign remains valid for historical parity. I verified matching capture identities and 24 exact calls with seven repetitions per arm per workload.

**Additional finding:** `m2-cl-profile-call-summary.json` references legacy timing denominators without the pinned checksums required by `reduce_issue1303_profile.py:77–102`. Its seed-30 denominators also have different horizons. Obtain matching profile-off denominators before calculating whole-march shares.

The C cache profiles use one-worker captured calls, while CL profiles use ten-worker marches. Their reported memory statistics also differ between summed-body and largest-body capacity. Avoid direct attribution across these summaries.

### 4. M3 — Retain the negative decision

The final CL/CLS comparison remains the strongest evidence for deprioritizing sparse execution.

- All twelve wall-time pairs favor CL.
- Registered horizons are correct.
- One-minute load ranged from 1.50 to 2.87.
- The digest and timing revisions differ by a debug assertion and share release extension `9169d637`.

The Density-4 result of approximately −0.10% remains effectively unresolved. The other three workloads provide substantially stronger negative evidence.

The R+S ablation always ran R first and used one replay per call. Repeat it only for formal protocol completion or renewed selection relevance.

Evidence: `m3-final-head-whole-march-summary.json:3–19`, `m3-rs-sparse-only-summary.json:3–15`, and `README.md:690–740`.

### 5. M4 — Source fingerprints and stale evidence

I reproduced the harness's Rust source-tree hashing algorithm.

| Evidence | Rust tree SHA-256 prefix |
|---|---|
| Original cold and pre-fix measurements | `0ca96095` |
| Warmed digest and timings | `180ceb73` |
| Warmed profile | `347e3831` |
| Current reviewed worktree | `76d73c92` |

**Qualification to the previous Astra finding:** `180ceb73` matches commit `197ac9bd`, and `347e3831` matches `8403180d`. Their difference is confined to tests. Sharing extension `c9fa0945` is therefore consistent with unchanged release behavior between those two source revisions.

The current worktree contains additional release-affecting margin validation, wall checks and inactive cleanup. Its complete Rust fingerprint is:

`76d73c9236c2ad79b5c774e0ef881b757eb3b6490f1dccc31f5ecd7bb7b9b57a`

The `1d25deaa` fingerprint in `README.md:761` is already stale.

The warmed digest matches all 550 ordered records. The reported paired medians of −2.83% wall and −5.44% CPU are consistent with the raw measurements. One-minute load ranged from 22.11 to 26.34, and the timing runs left the worker override unset.

Retain these results as historical diagnostics. Rebuild from frozen source before claiming current exactness or performance.

### 6. M4 — Corrected repair totals independently confirmed

I independently reduced run `f5892f4dddb148fa8ec26bd44c330de8`. All 183 per-call aggregates reconcile with the 1,514 individual body records.

| Metric | Verified total |
|---|---:|
| Repair attempts | 19,915 |
| Successful repairs | 5,682 |
| Full fallbacks | 14,233 |
| Successful invalidated-node visits | 205,113 |
| Boundary checks | 290,174 |

The previous double counting has been corrected in the compact summary.

The distribution remains unfavorable.

| Metric | Largest domain per call | Other domains |
|---|---:|---:|
| Attempts | 9,028 | 10,887 |
| Successes | 16 | 5,666 |
| Acceptance | 0.18% | 52.04% |
| Recorded later heap effort | 17.544 s | 0.292 s |

Only five largest-domain solves accepted any repair. Those domains accounted for **98.36% of recorded later-pass heap effort**.

The profile reports ten workers and predates the new repair timers.

**Inference:** The current repair strategy appears unlikely to produce a substantial young-world gain. Recorded remaining effort cannot establish the exact counterfactual savings or a speedup ceiling.

This independently confirms the distribution reported in `astra-review-m1-m4.md:22–54`.

## C. Recommendation for the deferred plan decision

**Leave plan-v2 unchanged until M5/M6 and later milestones are complete.** The following recommendations apply to that future decision.

| Milestone | Recommended disposition |
|---|---|
| M1 | Retain workload admission, oracle and captures. Refresh performance calibration. |
| M2 | Retain experimentally. Selectively rerun matched R/C/CL comparisons and invalid horizon profiles. |
| M3 | Retain as an evaluated negative optimization under the existing amendment. |
| M4 | Withhold promotion. Complete correctness, attribution and current-source comparisons. |

### Required next actions

1. Correct the snapshot drop definition and complete adversarial repair coverage.
2. Freeze source and extension identities. Run current CLR/CLSR and matched controls against all registered captures with seven repetitions, followed by complete march parity on all four tuning worlds.
3. Directly compare matched R/C/CL, particularly R versus CL, and stripped CL versus CLR. Repeat both shortened seed-30 profiles at 250 kyr.
4. Profile warmed young and Density-4 by domain size, measuring preparation, pass-zero overhead, aborted work and full fallbacks.
5. Use at least three alternating fresh-process timing pairs with explicit workers, CPU, RSS, swap and concurrent-process records. Replace contended rounds and extend close comparisons to five or seven.
6. Freeze W before the M5 interaction measurements. Evaluate speculation, adaptive materialization, their combination, correctness-qualified all-six and compatible leave-one-out configurations.
7. Freeze thresholds before optimized held-out evaluation. Repeat exactness and timing on the cleaned production build across the entire registered matrix.

Use one percentage convention throughout. The existing M2 and M3/M4 campaigns use different denominators.

## Final assessment

The investigation remains worthwhile. M3 has sufficient evidence to deprioritize. M2 requires direct reference comparisons. M4 has improved substantially in safety and observability, but its economic case remains weak and its correctness evidence incomplete.

After the remaining milestones, select the smallest implementation demonstrating repeatable whole-march gains above measured variability, supported by held-out results and acceptable CPU/RSS.

If none qualifies, retain R and preserve the negative experimental evidence. Closing the original speedup objective without a demonstrated win would require an explicit owner-approved scope decision under plan-v2 lines 1730–1742.
