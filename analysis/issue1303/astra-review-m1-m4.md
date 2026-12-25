# Independent technical review — Issue #1303

**Verdict — Request changes. Continue the investigation, withhold production promotion, and retain R as the fallback outcome.**

I reviewed the current worktree at `8403180d`, including its uncommitted changes, against [plan-v2](https://github.com/adubey/mantle-bloom/issues/1303#issuecomment-7983916784), the [M3 amendment](https://github.com/adubey/mantle-bloom/issues/1303#issuecomment-8043759898), and the evidence supporting [PR #1308](https://github.com/adubey/mantle-bloom/pull/1308).

The most consequential new finding is that **M4’s reported repair counts are doubled, and successful repairs are concentrated in bodies that consume very little of the measured later-pass heap time.** This materially weakens the case for investing further in the present repair algorithm.

## 1. Milestone recommendations

| Milestone | Recommendation | Rationale |
|---|---|---|
| M1 — Reference | **Retain, selectively refresh** | Workload admission and numerical reference are useful. Establish clean timing variability before selection. |
| M2 — Cache and lazy rates | **Retain experimentally, rerun targeted comparisons** | Exactness evidence is encouraging. Neither C nor CL has demonstrated a reliable net production benefit. |
| M3 — Sparse | **Accept the negative result** | The cumulative and isolated measurements support the amendment. Defer further optimization unless a compatible combination changes the economics. |
| M4 — Repair | **Withhold promotion, complete correctness, reassess feasibility** | Intermediate-state equivalence remains unverified. The corrected profile suggests very little successful repair on the dominant bodies. |

No immediate plan rewrite is necessary. Record these conclusions as recommendations for the post-M6 amendment.

## 2. Implementation findings

### [blocking] M4 profile totals are double-counted — confirmed

`backend/rust/src/ice_step.rs:915–923` emits individual `[ice-profile-body]` records followed by an `[ice-profile-bodies-total]` aggregate.

I independently reduced the warmed-young profile identified by run ID `f5892f4dddb148fa8ec26bd44c330de8`. I also verified that the individual body sums equal the aggregate for every one of the 183 calls.

The checked-in summary has counted both.

| Metric | Reported | Corrected |
|---|---:|---:|
| Body records | 1,697 | 1,514 |
| Repair attempts | 39,830 | 19,915 |
| Successful repairs | 11,364 | 5,682 |
| Full fallbacks | 28,466 | 14,233 |
| Invalidated nodes on successful repairs | 410,226 | 205,113 |
| Boundary checks | 580,348 | 290,174 |
| Acceptance rate | 28.53% | 28.53% |

Affected evidence includes `analysis/issue1303/m4-young-warm-postfix-summary.json:128–145` and `README.md:759–770`.

**More importantly, the distribution is highly unfavorable.** I separated the largest domain in each call from the remaining domains.

| Warmed-young CLR | Largest domain per call | Other domains |
|---|---:|---:|
| Attempts | 9,028 | 10,887 |
| Successes | 16 | 5,666 |
| Acceptance | **0.18%** | 52.04% |
| Recorded later-pass heap effort | 17.544 s | 0.292 s |
| Share of that effort | **98.36%** | 1.64% |

Only five of the 183 largest-domain solves accepted any repair.

These are summed diagnostic timings from the existing CLR profile. They do not establish an exact counterfactual speedup ceiling. They do establish that the aggregate acceptance percentage is a poor indicator of useful work eliminated.

**Minimal fix and regression:** extend the existing body-only parser in `bin/debug/extract_issue1303_profile.py:43,196–201`. Test a stream containing two bodies and their aggregate, assert each contribution is counted once, and reconcile the aggregate independently. Preserve domain size for the breakdown.

### [blocking] Per-attempt repair equivalence remains unproved — confirmed coverage gap

Locations:

- `backend/rust/src/plastic.rs:687–1075,1250–1379`
- `backend/rust/src/plastic_reference.rs:125–241,257–280`
- `backend/rust/src/plastic.rs:3403–3458,3522–3680`

The new weighted-line, NaN-wall and settled-edge tests are meaningful improvements. I independently checked the new settled-edge arithmetic. The constructed relaxation produces `0.7582875444051549` from an upstream `0.758287544405155`, so the guard exercises a real floating-point noncausality.

However, the fixtures still compare primarily final geometry. A divergent intermediate pass could converge to identical final output.

The weighted test also accumulates successes across two different extents. Its `multi_repair_cases` assertion can pass with one repair in each independent `build_shape` call.

There is another concrete intermediate-state difference. The frozen sweep assigns NaN to inactive surfaces at `plastic_reference.rs:188`. The optimized sweep resets dense surfaces to infinity and clips active nodes only, while sparse and local sweeps may retain stale inactive entries. I found no demonstrated committed-output divergence from this, but it must be reconciled with plan-v2 D5’s inactive representation requirement.

**Minimal regression:** add test-only snapshots to both implementations after each attempt, covering raw surfaces, reachability, clipped surfaces, active mask, mutable `phi`, depth, coverage and dropped nodes. Compare final rates and budgets too. Require at least one individual shape with two successful repairs, plus forced fallback and final-attempt clearing.

Prioritize overlapping drops, inactive spill receivers, clipped witnesses, lost seed connectivity, equal-cost alternatives and randomized symmetric weighted graphs.

### [blocking] Repair cost and rejection attribution remain incomplete — confirmed

`plastic.rs:1077–1103,1123–1187,1263–1343` performs graph validation and invalidation before entering the timed local sweep. Graph validation scans the domain and searches reverse adjacency on each eligible attempt.

Several early returns at `plastic.rs:780–898` bypass the completed sweep timers at `933–950`. Invalidated-node accounting at `1340–1341` covers successful repairs only.

Consequently:

- Failed preparation and interrupted propagation are incompletely attributed.
- `UnsafeCertificate` combines fundamentally different causes, including clipping and numerical failures.
- `MidSweepAbort` cannot distinguish exterior improvement from other certification failures.
- Audit mode suppresses repair eligibility, so its propagation counts cannot describe normal CLR execution.

The new reason counters improve reconciliation but cannot yet explain the dominant-body rejection rate.

**Minimal regression:** exercise one successful repair, preparation rejection, and mid-sweep abort. Assert attempt and reason conservation, with separate counters for attempted, successful and discarded work. Time preparation, pass-zero bookkeeping, aborted work and full fallback separately.

### [blocking] The production default and final comparison harness conflict with plan-v2 — confirmed

`backend/rust/src/ice_step.rs:368–382` defaults to C and no longer offers R. This conflicts with §3.2’s instruction to preserve ordinary production execution until selection.

Separately, `bin/debug/march_parity.py:78–82,479–492` labels extensions without experimental capabilities `baseline`, then rejects comparisons with identical arm names. After selector removal, a legitimate cleaned production build and detached baseline will both receive that label.

**Minimal regression:** compare two selector-free builds with distinct explicitly verified extension fingerprints. Accept the registered baseline/production pair while continuing to reject accidental self-comparisons. Apply this to both world and kernel comparisons.

### [non-blocking] Dense controls still pay for sparse infrastructure

`plastic.rs:304–334` reserves three domain-sized sparse index vectors and initializes touched marks even for C, CL and CLR. The repair-only vectors have correctly been made lazy.

Additionally, the lazy sparse budget path at `plastic.rs:467–519` still traverses every node, calculates products and conditionally omits zero additions.

This limits the interpretation of sparse savings and contributes shared overhead. Measure a stripped dense production candidate before attributing its cost to cache retention itself.

### [non-blocking] Cache lifetime is sound

`plastic.rs:2049` creates a fresh `ShapeCache` per plastic-body solve. `ice_step.rs:801–844` passes body-local domains to independent solves. I found no cross-body, cross-substep or cross-march cache reuse, and no apparent shared mutable cache race.

The two retained endpoints plus working geometry are consistent with M2’s intended lifetime. Cross-step warming cannot explain the measured differences.

## 3. Experimental evidence

### M1 — Sound reference, limited performance calibration

The mature replacement is an acceptable documented substitution. The held-out adapter is reasonable given the verified default radius and unchanged save bytes. Keep the same adapter on both eventual evaluation paths.

I independently compared available registered R, C, CL and CLS full-step artifacts. Their ordered calls, march logs and final world records match across the four workloads.

The M1 ceilings remain useful for prioritization. They represent broad, overlapping opportunities measured under contention. In particular, the reported 46.87–64.77% later-pass heap opportunity says little about the proportion that repair can actually eliminate.

**Rerun only the clean reference variability and instrumentation controls needed for selection.** There is no reason to regenerate the admitted worlds.

### M2 — Valid negative end-to-end result, incomplete attribution

The detached-baseline versus C campaign is credible evidence of regression on that build. All twelve paired wall and CPU comparisons favor the detached baseline.

The whole-march regression of approximately 3–3.7% cannot be assigned entirely to C because branch R was absent from that comparison.

The owner’s override explicitly authorizes continuing the investigation. It does not satisfy the whole-march promotion criterion.

**[blocking] The registered C→CL seed-30 timing and profile evidence is invalid for its claimed horizon.**

I inspected the raw records referenced by `analysis/issue1303/review-checkpoint-m1-m4.md:91–95`. All 24 C/CL timing runs and all four CL profiles use 100 kyr. The registered historical and D4 seed-30 workloads require 250 kyr.

| Seed-30 workload | CL timing/profile substeps | Registered substeps |
|---|---:|---:|
| Historical | 183 | 333 |
| Density-4 | 250 | 400 |

The shortened runs are useful diagnostics. The separate registered captures and M3 full-step comparisons remain valid.

The young CL median gain is also order-sensitive and measured under high load. The wall ranges cross zero in every workload.

**Rerun:** direct R/C/CL comparisons with matched builds and correct horizons, prioritizing R versus CL. Repeat the missing 250 kyr CL profiles if lazy rates remain under consideration.

### M3 — Sufficient evidence to reject promotion

The final interleaved CL/CLS comparison is the strongest evidence for this decision. I verified the recorded intervals and recomputed the paired changes. All twelve wall comparisons favor CL.

The D4 difference of approximately 0.10% is effectively unresolved at this precision. The remaining workloads show considerably stronger negative evidence.

**[non-blocking]** The R+S isolation experiment used R first in every pair and one replay per call (`m3-rs-sparse-only-summary.json:7`). It falls short of the seven-repeat protocol. The threshold sweep also establishes no repeatable crossover on the tested mature capture alone.

Retain the negative result. Repeat R+S only for formal gate completion or if a later combination makes sparse execution promising.

### M4 — Corrected opening, stale build evidence, adverse economics

**[blocking]** The warmed-young result does not establish exactness of the current uncommitted source.

I reproduced the harness’s Rust source-tree fingerprint calculation.

| Evidence | Rust source hash prefix |
|---|---|
| Warmed digest and timings | `180ceb73` |
| Warmed profile’s raw run marker | `347e3831` |
| Current worktree | `1d25deaa` |

The earlier digest and timing artifacts share their extension fingerprint with the profile. The differing source fingerprints prevent attributing those results to the latest safety changes.

I verified that the warmed CL and CLR digest records match registered R, including all 550 ordered records. The reported −2.83% wall and −5.44% CPU medians are consistent with the raw timings under the report’s speedup convention.

They remain contended measurements with an unset Rayon worker override. Discard the original cold-opening timing. Retain the pre-fix historical and D4 comparisons as diagnostics. Mature M4 and registered CLSR coverage remain outstanding.

The corrected large-domain acceptance evidence makes a broad repair speedup unlikely without a material improvement in certification eligibility or cost.

## 4. What M5 and M6 should decide

**M5 should establish whether either remaining optimization creates a genuinely useful execution path.**

- **Speculation:** measure exact-coordinate consumption, discarded work, CPU amplification, peak memory and committed trial order at one, two and ten workers.
- **Adaptive band:** measure avoided payload gathers after charging ownership lookup, wall detection, ghost receivers, expansion and full materialization.
- **Interaction:** compare W, W+E, W+F and W+EF. Freeze W using direct evidence. R remains a legitimate core if CL cannot justify its inclusion.

**M6 should select the smallest demonstrated winner.** Include the correctness-qualified all-six experiment and compatible leave-one-out comparisons required by plan-v2 unless explicitly descoped by the owner.

Freeze the candidate and thresholds before examining optimized held-out results. Then repeat exactness and performance against the detached baseline after removing selectors, rejected paths and unnecessary diagnostic overhead.

### Proposed post-M6 amendment

1. Preserve M1 workload admission and numerical reference.
2. Record M2’s owner-authorized exception and independently measured incremental costs.
3. Classify M3 as an evaluated negative optimization.
4. Classify M4 according to dominant-body savings and full fallback cost, with corrected counts.
5. Preserve rejected experiments through reproducible commit identities.
6. If no compatible candidate beats reference variability with acceptable CPU and RSS, retain R and document the negative investigation. Closing the original speedup objective on that basis would require an explicit owner-approved scope change.

## 5. Smallest decisive next steps

| Priority | Experiment | Decision |
|---|---|---|
| 1 | Correct the existing M4 profile reduction and add its regression test. No simulation required. | Establish reliable denominators and body-size distribution. |
| 2 | Add per-attempt differential traces, including a genuine multi-repair shape, fallback and adversarial fixtures. | Establish whether repair satisfies the numerical contract. |
| 3 | Rebuild once from frozen source. Run CLR and CLSR against registered captures with seven repetitions and exact per-call comparison. | Eliminate incorrect configurations before timing. |
| 4 | Profile warmed young and seed-30 D4 with detailed rejection reasons and failed-work timing by domain size. | Determine whether dominant-body repair is economically plausible. |
| 5 | Run clean interleaved R/C/CL and CL/CLR comparisons at registered horizons, with explicit workers, CPU, RSS and concurrent-process records. | Select the core and determine incremental costs. |
| 6 | Complete the remaining registered M4 gates and M5/M6 matrix, escalating close comparisons to five or seven rounds. | Make the final production decision. |

Use a consistent percentage convention throughout. M2 and M3/M4 currently use different denominators for reported percentage changes. Preserve raw paired seconds and avoid combining percentages across campaigns.

**Bottom line:** M3 is sufficiently investigated to deprioritize. M2 deserves a direct comparison against R. M4’s corrected profile is the strongest reason to reassess the current strategy before spending heavily on further repair optimization. M5 remains worth investigating, particularly speculation, provided its additional CPU and memory costs are measured.

I made no file changes, ran no builds or simulations, and did not rerun the reported test suites. This review is based on source inspection, independent arithmetic, and read-only verification of existing artifacts. `git diff --check` passed.