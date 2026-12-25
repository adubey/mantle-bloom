# Issue #1303: exact glacier-march optimization

The current reference is commit `583406081527b45a9817021ce9f72273b005be42`.
The performance objective serves design principle 2, keeping the planet moving at a useful
pace; the numerical invariant is bit-identical Rust outputs, decisions and material ledgers.
The registered optimization ladder, workload admission rules and promotion criteria are in
[implementation plan v2](https://github.com/adubey/mantle-bloom/issues/1303#issuecomment-7983916784).
This report is incomplete until all six experiments and the held-out gate are evaluated.

## Reference setup in progress

The young Density-4 opening was generated with seed 0 and densities 4/4/2 from the detached
reference, then warmed for one 100 kyr step with `trend-1k`. Its initial SHA-256 is
`b530914aaf1e18f8dc5f092c2149ff65d052f86067f56df4721124bb5ffbf931`; the warmed opening's
SHA-256 is `b255f8af73f45f186413fa530d95f2d8eb9adfdb1b72b603a325364e14ec59e2`.
The following 100 kyr correctness step used 183 glacier substeps, marched all 100 kyr,
held zero years and did not settle. The opening ice volume was 28,251,387 km³; the step
reported depth-cap binding. This is workload evidence, not a validation of its climate or ice.

The detached reference and development `R` build produced identical world and ordered call
digests for that step: 183 ice solves, 183 ocean masks, 182 sea-level re-solves, one integrated
march and one hydrology-ledger result. Captured calls 0–7, 87–94 and 175–182 also matched on
replay, as did the 182-call mask sequence. The detached extension SHA-256 was
`fb025181d000699cc4e3e44c11583dada38bff1202989d2917313c83d848eae6`; the development
extension SHA-256 was `790ca3e101029c554f5d0e79a9f5631621d37ddd7a3cc9d43525ec3eddbc34ce`.
Both extensions were built with the repository's `bin/build_rust.py --locked` release build.
Other simulations were running, so the observed durations are not comparative timing evidence.

The originally named 67.9 Myr mature save was unavailable in the private save store. Before
examining optimization results, the 67.4 Myr seed 443034896 save was identified as a candidate
replacement: it has densities 4/4/2 and 127,936 nodes. Its ice state and workload admission
remain to be checked. The registered held-out save is available; its optimization results
remain unexamined.

## Seed-30 workload admission

The historical eight-plate seed-30 recipe produced a 32,126-node opening with `2.648173738838238e15 m3` of ice, `4.509236572751219e12 m2` of positive-ice area and `3.932208058737653e12 m2` of visible-ice area. A baseline 250 kyr admission step used 333 substeps, marched all years, held none and did not reach the user substep cap. It bound the 5 km depth guard at 12,463 nodes.

The explicitly requested Density-4 variant produced a distinct 131,205-node opening with `2.892790186173171e14 m3` of ice, `6.59354646674292e11 m2` positive-ice area and `5.861714977526194e11 m2` visible-ice area. Its baseline 250 kyr admission step used 400 substeps, marched all years, held none and settled. It bound the 5 km depth guard at 76,344 nodes. The two variants are separate workloads; neither opening is substituted for the other. Admission runs overlapped unrelated simulations, so their elapsed times are excluded from comparisons.

## Young R partial capture-window profile

The instrumented `R` implementation was run on a selected 24-call capture from the warmed
young opening, not a full-step profile. Its captured ordered call digests matched the
detached baseline. This run was deliberately profiled and ran while unrelated simulations
were active, so its recorded timing is not a performance comparison.

Across plastic bodies, the diagnostic pass counted 185 requests, 61 cache hits and 124 shape
builds over 3,746,621 logical node visits; 1,823,499 nodes were active across flotation passes.
It counted 297 flotation passes and 16,902 floating nodes. Summed body effort was 551.15 ms
in shape builds, 92.61 ms in edge integration, 67.61 ms in first-pass seed and heap work and
319.66 ms in later-pass seed and heap work; rate loops accounted for 10.18 ms. There were zero non-causal or non-finite
candidate relaxations in this workload, and 22,751 equal-valued updates. These are summed
worker times and counters, not wall-clock stage shares. The current profile also records 6
real `d_max` builds and 2,361 shadow wall checks in the outer step. This diagnostic scan exits at the first negative neighbor, so it does not measure the cost of a complete edge scan.

These early capture-window counters are not whole-step totals. The full-step profile matrix
and ceiling checkpoint are recorded below.

## Mature replacement admission and held-out compatibility

The registered 67.9 Myr save is absent from the private bucket. The previously identified
replacement, `mantle-bloom-seed443034896-67400000y.bloom`, was admitted on the detached
reference at 100 kyr with `trend-1k`. Its full file SHA-256 is
`f0159205445a9a550bb04b45dac97ab11bbfb1b26245b29253f32c86a290f20a`. The baseline step
completed 183 substeps and 100 kyr, held no years, settled under the trend criterion, and did
not hit the substep cap. Opening ice was 916,347,610 km³; closing ice was 228,076,071 km³;
peak RSS was 1.09 GB. The step had large cumulative fluxes but closed the ice ledger at a
relative residual of `2.97e-16`. Admission elapsed time (61.75 s whole step, 44.61 s march)
is excluded from comparisons because other simulations were running. The exact 67.9 Myr
save remains unavailable, so this is a labeled replacement workload, not a reproduction.

The registered held-out save resolves locally and its SHA-256 is
`e5acdb30a642b1c6d3cccc1480874acf807a16ff0b5258ef9958ee6e89af2303`.
Its manifest omits the `planet_radius_km` field from `Fault` and `FaultSystem`, which the
reference loader requires. A process-local adapter backfilled only those two missing fields;
both received the dataclass default 6371 km, equal to `planet.radius_km(world)` because the
saved world has no radius override. The baseline was left untouched and the save bytes were
not changed. The held-out opening then passed a 100 kyr `trend-1k` admission step: 213
substeps, 100 kyr marched, no held years, not settled, no cap, 1.31 GB peak RSS. Opening ice
was 18,818,886 km³, closing ice 70,662,847 km³, and post-step ice area 78,093,392 km². Ice
closure was `2.69e-16`. The contended 59.11 s wall and 45.59 s march times are excluded from
comparisons.

The instrumented candidate's `R` arm then ran the same held-out admission. After excluding
elapsed times, its step diagnostics matched detached `R` exactly. This verifies workload
admission and `R` parity only. Held-out operation counts and timings are intentionally omitted;
they are not used to choose cache, sparse or repair crossover parameters. No optimized
held-out result was examined.

## M1 profiler verification

The opt-in Rust profile now also reports whole phase elapsed time (hint, extent, `d0`, bracket,
Illinois and final selection), bound-only `d_max` answers, saturation count, bare and covered
rate terms, volume-reduction time, seed and heap-propagation time, scratch-reset time, clipping,
flotation-check and audit-shadow time. The outer profile splits solve from scatter and records
Rayon worker count, largest body size and largest-body share. An oracle-backed Rust test checks
phase accounting, rate-term totals and profile-on/off numerical identity.

After rebuilding the release extension, the 24 captured young `R` kernel calls matched the
detached baseline exactly. The new fields appeared in the opt-in profile output. This capture
check does not replace the whole-march profiling matrix. At this point the repeated-reference set and calibrated whole-march ceilings were still
outstanding; both are supplied in the later M1 checkpoint below, with the timing caveat
required by the owner-authorized contention-conditioned run.

## Historical seed-30 R parity

The historical seed-30 opening was stepped for 250 kyr once in detached baseline and once in
candidate `R`. Both used 333 ice calls, 333 ocean-mask calls, 332 sea-level re-solves, and the
same march diagnostics. Schema-aware comparison found identical 1,000 ordered call digests
and the final world digest. Both runs bound the 5 km ice-depth guard at 12,463 nodes. The
contended wall and CPU timings are excluded from performance comparisons.

## Mature replacement R parity

The 67.4 Myr mature replacement was also stepped for 100 kyr in detached baseline and
candidate `R`. Schema-aware digest comparison found all 550 ordered call digests and the final
world digest identical: 183 ice calls, 183 masks, 182 sea-level re-solves, one march and one
ledger. Both versions bound the 5 km ice-depth guard at 13,591 nodes. The original 67.9 Myr
save remains unavailable; the contended timing is excluded from comparisons.

## Held-out R parity

Using the same process-local default backfill for both runs, the held-out opening was stepped
for 100 kyr in detached baseline and candidate `R`. The schema-aware comparison found all 640
ordered calls and the final world digest identical: 213 ice calls, 213 masks, 212 sea-level
re-solves, one march and one ledger. Both runs had the same march diagnostics, including five
nodes at the 5 km depth cap. This verifies reference parity only; held-out optimized-arm
results remain unexamined until candidate freeze. Contended timings are excluded.

## Historical seed-30 R operation profile

An opt-in profile of candidate `R` covered the historical eight-plate opening's 333 plastic
body batches (profile timings are summed across bodies and worker threads). It counted 25,565
trial requests, 7,825 cache hits, 17,740 shape builds, 360,182,809 logical node visits and
199,605,390 active-node visits across 40,686 flotation passes. The request hit fraction was
30.6%; 169 requests built `d_max` and 1,392 were answered from bounds. There were 1,447
volume-only profiles (8.2% of builds), with 134.1 ms of rate-loop work attributable to those
unupgraded profiles. Across all builds, rate loops summed to 909.5 ms; this is the directly
measured lazy-rate opportunity before accounting for its added bookkeeping.

The active-node visits were 55.4% of logical visits across all flotation passes, leaving
160,577,419 logical visits inactive in this workload. This is a sparse-work upper bound before
indexing, reset and reduction costs. First-pass seed and heap time summed to 5.40 s and later-pass seed and heap
time to 25.31 s; only the latter is eligible for the repair arm's stated upper bound. Seed work
was 2.98 s, propagation 27.72 s, clipping 0.54 s, flotation checks 0.55 s and edge integration
8.55 s. There were zero non-causal or non-finite candidates, 152 equal-valued pops and
1,745,169 equal-valued updates. Profile timing is diagnostic worker effort and includes
instrumentation overhead; concurrent runs were active, so it is not wall-time evidence.

The profile documents workload opportunities but does not close the mandatory ceiling
checkpoint. At this earlier point it did not measure allocation, copying, retained-shape costs, full march
stage costs, or repeated-reference variability. The subsequent full profile matrix and
contention-conditioned reference campaign below address those M1 requirements; their measured
load conditions remain part of the evidence.

## Seed-30 domain-build counters

The follow-up profiled seed-30 `R` march includes domain ownership and gather counters. Across
333 `step_ice` calls it scanned 7,591,217 gathered domain nodes and 61,031,935 logical edge
payloads. Ownership scans took 45.2 ms total; local domain construction/gather took 701.6 ms.
The persistent `LocalDomain` vectors accounted for 29,754 vector fields and 2,109,119,552
reserved-capacity bytes summed across calls (6.33 MB/call mean). This is repeated per-call
capacity, not peak live memory or allocator event count; temporary builder allocations and
allocator overhead are excluded. Outer stage counters summed to 760.6 ms setup, 189.1 ms
components, 1.333 s signed distance, 793.6 ms domain stage, 47.65 s solve and 141.2 ms scatter.
Solve and body profile times overlap across Rayon workers and must not be added as a wall-time
budget. The run's contended 53.59 s march wall time is excluded from performance comparisons.

The profiled candidate `R` result still matched detached baseline exactly: 1,000 ordered calls
and final world digest. This confirms instrumentation did not change the reference output for
this workload.

## Mature replacement domain and solver profile

The 67.4 Myr replacement's candidate `R` profile covered 183 plastic body batches and again
matched detached baseline exactly for all 550 ordered calls and final world digest. Across
those calls the profile counted 81,781 requests, 21,759 cache hits, 60,022 builds, 385,184,155
logical node visits and 194,089,587 active visits over 150,072 flotation passes. It recorded
zero non-causal/non-finite candidates, 1,739 `d_max` builds and 4,810 bound-only answers.
Rate-loop worker effort was 1.548 s, including 183.7 ms from unupgraded volume-only profiles;
first-pass seed and heap work took 10.11 s and later-pass seed and heap work 29.32 s.

Domain construction gathered 9,559,153 nodes and 78,436,726 edge payloads. Ownership scans
summed to 80.2 ms and local domain gathers to 962.4 ms. Persistent domain vectors totaled
92,169 vector fields and 2,689,138,327 reserved-capacity bytes across calls (14.69 MB/call
mean), with temporary builder allocations and allocator overhead excluded. Outer stage totals
were 739.0 ms setup, 346.6 ms components, 1.920 s signed distance, 1.113 s domain stage,
40.82 s solve and 170.3 ms scatter. These sums overlap with body work and are not additive wall
shares. The profile's contended 48.63 s march wall time is excluded from comparisons.

## Seed-30 Density-4 domain and solver profile

The explicitly generated Density-4 seed-30 opening's candidate `R` profile covered 400
plastic-body batches and matched detached baseline exactly for 1,201 ordered calls and the
final world digest. The baseline step hit the 5 km ice-depth guard at 76,344 nodes, consistent
with admission. The contended 327.59 s candidate march and 292.29 s baseline march timings are
excluded from comparisons.

Across the candidate's 400 calls, the body profile counted 491,723 requests, 112,041 hits,
379,682 builds, 1,608,221,435 logical node visits and 1,141,907,776 active visits over
698,893 flotation passes. It recorded 18,387 `d_max` builds, 4,341 bound-only answers, zero
non-causal/non-finite candidates, 4.414 s of rate-loop work and 814.7 ms from unupgraded
volume-only profiles. First-pass seed and heap effort was 33.17 s and later-pass seed and heap effort 180.73 s.

Domain gathering covered 32,042,583 nodes and 256,875,582 edge payloads. Ownership scans
summed to 186.4 ms; local domain construction/gather summed to 2.334 s. Persistent domain
vectors totaled 426,911 vector fields and 8,887,118,645 reserved-capacity bytes across calls
(22.22 MB/call mean), excluding builder temporaries and allocator overhead. Outer stage sums
were 1.948 s setup, 871.4 ms components, 5.515 s signed distance, 2.732 s domain stage,
303.61 s solve and 552.5 ms scatter. These profiled totals are diagnostic and include
instrumentation overhead; they are not clean timing evidence.

## Young Density-4 domain and solver profile

A fresh profile with the completed counters on the warmed young Density-4 opening matched the
detached baseline exactly: 550 ordered calls and final world digest. Across 183 plastic body
batches it counted 21,987 requests, 7,432 hits, 14,555 builds, 347,397,294 logical node
visits and 134,213,729 active visits over 34,470 flotation passes. There were 195 `d_max`
builds, 1,329 bound-only answers and zero non-causal/non-finite candidates. Rate-loop effort
was 983.5 ms, with 125.6 ms attributable to unupgraded volume-only profiles; first-pass seed and heap work
took 4.213 s and later-pass seed and heap work 19.366 s.

Domain gathering covered 8,085,887 nodes and 64,888,323 edge payloads; ownership scans took
65.4 ms and domain gathers 761.1 ms. Persistent vectors totaled 28,766 vector fields and
2,244,022,522 reserved-capacity bytes (12.26 MB/call mean), excluding builder temporaries and
allocator overhead. Outer profile stage sums were 702.2 ms setup, 193.5 ms components,
1.456 s signed distance, 871.3 ms domain, 35.13 s solve and 140.3 ms scatter. Profile march
wall time (42.44 s) was contended and is excluded from comparisons.

## Young capture-window operation ceilings

Using the already registered young capture windows (calls 0–7, 87–94 and 175–182), the
rebuilt instrumented `R` kernel matched the detached reference on all 24 captured calls. The
profile counted 3,232,378 seed-ring nodes, 7,910,431 boundary receiver edges, and 180,621,801
edge visits in each of seed, propagation and integration loops. Integration wrote 1,328,944
receiver updates. The largest body cache retained 29 shapes and 33.65 MB of geometry-array
capacity; the maximum heap scratch growth over its initial reservation was 320 bytes. These
are capture-window operation counts, not whole-step totals. Timing was profiled/contended and is
not comparative evidence.

A follow-up capture replay after adding the aggregate cache-capacity counter also matched all
24 detached-reference calls exactly. The 24 calls had a maximum largest-body cache capacity of
33.65 MB and a maximum summed-body peak capacity of 40.72 MB. Summing each body's peak across
all calls gives 537.41 MB, but that is a conservative repeated-call total, not peak live memory:
body peaks can occur at different times and across parallel workers. It is a capacity estimate,
not allocator traffic or a whole-step memory peak.

## Full-step young profile with expanded sweep counters

With the expanded ring, edge and cache counters enabled, a full young `R` step again matched
the detached baseline exactly: 550 ordered calls and the final world digest. Across 183 body
batches the profile counted 20,800,628 seed-ring nodes, 51,041,921 boundary receiver edges,
1,076,817,829 edge visits in each seed, propagation and integration phase, and 10,864,861
integration receiver updates. Maximum per-body retained cache capacity was 33.65 MB across 46
shapes; maximum heap scratch growth was 384 bytes. The timing harness also recorded whole
`step_world`, `compute_hydrology`, and nested glacier-march wall/CPU intervals. These intervals
were captured under contention and are only instrumentation checks, not timing-comparison
inputs.

## Full-step high-ice seed-30 profile with expanded sweep counters

The historical high-ice seed-30 `R` profile matched detached baseline exactly for 1,000
ordered calls and the final world digest. Across 333 body batches it counted 20,868,225
seed-ring nodes, 50,764,506 boundary receiver edges, 1,605,941,296 seed, propagation and
integration edge visits per phase, and 12,757,302 integration receiver updates. The largest
per-body retained cache had 36 shapes and 18.61 MB of geometry-array capacity; maximum heap
scratch growth was 1,160 bytes. Whole-step, hydrology and march stage timers were recorded by
the enhanced harness, but the run was contended and is excluded from comparative timing.

## Full-step mature replacement profile with expanded sweep counters

The mature replacement's expanded-counter `R` run again matched detached baseline exactly for
all 550 ordered calls and the final world digest. Across 183 body batches it counted 70,303,952
seed-ring nodes, 158,438,529 boundary receiver edges, 1,608,538,789 edge visits per seed,
propagation and integration phase, and 74,041,370 integration receiver updates. Maximum
per-body cached geometry capacity was 70.00 MB across 44 shapes; maximum heap scratch growth
was 31,196 bytes. The run's whole-step, hydrology and glacier-march times were recorded under
contention and are excluded from performance comparisons.

## Full-step seed-30 Density-4 profile with expanded sweep counters

The supplemental Density-4 candidate `R` profile matched detached baseline exactly for 1,201
ordered calls and final world digest. Across 400 batches it counted 77,825,575 seed-ring
nodes, 205,523,341 boundary receiver edges, 9,159,594,531 edge visits in each of seed,
propagation and integration, and 17,968,954 integration receiver updates. Maximum per-body
cache capacity was 65.65 MB across 44 shapes; maximum heap scratch growth was 1,392 bytes.
The 355.32 s world-step and 346.23 s hydrology timings were contended and are excluded from
comparative use.

## Revised sequential compute allowance

The measured end-to-end baseline digest durations so far were 47.44 s (young 100 kyr), 58.04 s
(mature replacement 100 kyr), 58.40 s (high-ice seed 30, 250 kyr), and 302.26 s (seed-30
Density-4, 250 kyr). All ran with unrelated simulations active, so these values are machine-time
planning inputs only, not speed comparisons. The four tuning workloads sum to about 7.75 min
per one-pass configuration evaluation, with seed-30 Density-4 taking most of that time.

Using the plan's minimum three paired rounds per performance configuration, nine candidate
comparisons across those four tuning worlds require about 7.0 hours at these observed durations
(9 configurations × 3 rounds × baseline/candidate × 7.75 min). Add approximately 25–40 min for
one-time ladder correctness digests, kernel captures/repetitions and the held-out final gate,
plus 1–2 h for builds, focused tests, review fixes and repository gates. Revised sequential
allowance: roughly **8.5–10 hours**, with additional time if timing variance requires five or
seven rounds. This replaces the preliminary 2.75–8.5 h planning estimate. The M1 ceiling/noise
checkpoint is now documented below using the owner-authorized contention-conditioned reference runs; it is not an idle-machine noise estimate.

## Cross-workload M1 opportunity summary

The following counters are candidate-`R` diagnostic worker effort from the final audit-off
profile matrix. They show opportunity distribution before optimization. These operation totals
are not wall-time ceilings; the worker-aware table below supplies those estimates.

| Workload | Cache hits / requests | Active / logical visits | Unupgraded volume-only rate effort | Pass-1+ seed and heap effort | Domain gather effort | Edge payloads |
|---|---:|---:|---:|---:|---:|---:|
| Young Density-4 | 33.8% | 38.6% | 121.7 ms | 18.40 s | 814 ms | 64.89 M |
| Mature replacement | 26.6% | 50.4% | 184.8 ms | 28.88 s | 826 ms | 78.44 M |
| Seed-30 historical | 30.6% | 55.4% | 138.6 ms | 25.04 s | 540 ms | 61.03 M |
| Seed-30 Density-4 | 22.8% | 71.0% | 762.2 ms | 178.31 s | 1.875 s | 256.88 M |

The lazy column is the measured `rate_loop_ns` for profiles that never received a budget
upgrade; it is a direct upper bound on that specific avoidable rate work, before adding the
lazy bookkeeping cost. Pass-1+ seed and heap effort is the repair arm's relevant solver-local
upper bound; first-pass seed and heap work and edge integration remain required. Domain gather
time and edge payload counts bound the band arm only before mandatory wall scans, membership
coverage, and real
`d_max` materializations. Cache hit rate does not itself imply avoidable work: the existing
reference already reuses these hits. The later M1 table converts measured opportunities to
worker-aware whole-march operation ceilings, while the reference spread remains
contention-conditioned.

## User-authorized reference repeatability under contention

Following the owner's explicit override, the detached `origin/main` Rust extension was measured
three times on the warmed young Density-4 opening (`young-d4-warm.bloom`), for one 100 kyr step
per fresh process. All three runs loaded the same extension SHA-256
`fb025181d000699cc4e3e44c11583dada38bff1202989d2917313c83d848eae6` and source revision
`583406081527b45a9817021ce9f72273b005be42`. Timing JSON files are checked in beside this report.

| Round | March wall (s) | March process CPU (s) | Host available (GB) | Load average | Other simulations |
|---|---:|---:|---:|---:|---:|
| 1 | 39.329 | 40.443 | 8.0 | 16.2 | 10 |
| 2 | 39.268 | 40.176 | 8.0 | 16.3 | 10 |
| 3 | 38.390 | 40.128 | 7.5 | 20.5 | 10 |

The median march wall time was 39.268 s, with a 38.390–39.329 s range (2.39% of median).
Median process CPU was 40.176 s, with a 40.128–40.443 s range (0.79% of median). The owner
said contention would be approximately consistent and authorized this run. The recorded load
was similar for rounds 1 and 2, then higher for round 3. Treat these values as a
contention-conditioned repeatability estimate, not an idle-machine noise floor or an
optimization comparison. The extra `/usr/bin/time -l` wrapper could not read a macOS sysctl and
returned nonzero after each harness run; the harness timing JSON was written successfully and
is the source of the table. A first attempt with an output path outside the sandbox was discarded
and is not included.

A corresponding three-run reference set covers the 67.4 Myr mature replacement at 100 kyr.
It used the same baseline extension fingerprint. Ten unrelated simulations were active for all
three rounds; available memory ranged from 7.4–8.0 GB, and load averages were 15.4, 16.6 and
16.7. March wall measurements were 43.734, 43.714 and 43.637 s (median 43.714 s, 0.22% range
relative to median). Process CPU measurements were 63.100, 62.952 and 63.011 s (median 63.011 s,
0.23% range). Its compact timing JSONs are checked in beside this report. These are likewise
contention-conditioned repeatability results.

The same three-run baseline protocol was then run on both registered seed-30 openings at
250 kyr. All twelve valid runs loaded the same baseline extension fingerprint. Ten unrelated
simulations remained active. Pre-run load averages ranged 14.5–15.8 for historical seed-30 and
13.6–16.5 for Density-4; available memory ranged 8.5–9.1 GB and 8.5–9.3 GB, respectively.

| Workload | Horizon | March wall samples (s) | Wall median (s) | Wall range / median | Process CPU samples (s) | CPU median (s) | CPU range / median |
|---|---:|---|---:|---:|---|---:|---:|
| Young Density-4 | 100 kyr | 39.329, 39.268, 38.390 | 39.268 | 2.39% | 40.443, 40.176, 40.128 | 40.176 | 0.79% |
| Mature replacement | 100 kyr | 43.734, 43.714, 43.637 | 43.714 | 0.22% | 63.100, 62.952, 63.011 | 63.011 | 0.23% |
| Seed-30 historical | 250 kyr | 46.898, 46.279, 46.447 | 46.447 | 1.33% | 47.209, 46.567, 46.776 | 46.776 | 1.37% |
| Seed-30 Density-4 | 250 kyr | 301.494, 299.226, 298.202 | 299.226 | 1.10% | 303.146, 301.474, 300.999 | 301.474 | 0.71% |

Each round has its own compact timing JSON beside this report. These four spreads are
contention-conditioned repeatability estimates, not idle-machine noise floors. They provide a
provisional threshold for whole-march comparisons made under comparable load; repeat any
comparison if its observed load differs materially or its result falls within the relevant
spread. The owner explicitly authorized this measurement with the stated expectation that
contention would remain approximately consistent.

## Profile-off reference versus instrumented R

To address the production-path overhead question, the current harness ran three alternating
profile-off `R` versus detached `origin/main` pairs on the young and mature workloads. The
baseline loaded revision `7045869b`; `R` loaded the candidate revision and both builds used
profile and audit disabled. Per-round wall changes (R relative to baseline) were +0.26%,
−3.03% and −1.28% for young, and +0.81%, −0.82% and +2.93% for mature. CPU changes were
+0.56%, −2.01% and −0.59% for young, and +1.06%, −0.34% and +2.14% for mature. The paired
medians are −1.28% wall / −0.59% CPU for young and +0.81% wall / +1.06% CPU for mature.

These do not establish a reliable speedup or regression: the pairs ran under substantial
contention, and the young round-2 pre-run load differed (16.3 for R, 18.3 for baseline). The
three-run baseline spread was 4.70% young and 0.63% mature; candidate R spread was 1.35% young
and 3.09% mature. All 12 compact JSONs are included as
`r_vs_baseline-<workload>-round<1..3>-<base|r>.json`. At collection time, the JSON schema did
not persist profile, audit, worker or load settings; the paired command used timing-only with
profile and audit disabled. New harness output records those runtime settings and pre-run load.
The `R` comparison answers the instrumentation-overhead question provisionally; optimized arms
still require interleaved timing after implementation.

## M1 ceiling checkpoint — evidence for the owner

The ceiling evidence uses audit-off profiling, which excludes the optional settled-edge audit
traversal from speculation timing. Per-call body fields are extracted with
`backend/.venv/bin/python bin/debug/extract_issue1303_profile.py ...`; the exact field formulas
are in that script's docstring and each source log checksum and per-call component is retained
in `profile-call-summary.json`. Each numerator carries the `R` source revision, extension hash,
controls, and profile-run checksum. Recompute the table with
`backend/.venv/bin/python bin/debug/reduce_issue1303_profile.py analysis/issue1303/profile-call-summary.json`.
For body-work rows, the reducer sums all body effort per call and caps it at measured solve wall,
then sums calls. This deliberately broad operation ceiling covers sequential worker waves; it is
not a predicted saving. The speculation row uses the dominant body's hint, extent and bracket
effort, capped by measured solve wall, so it includes work that can become critical after shorter
bodies finish. Domain gather is outside solve and is summed directly.
Cache rows separate repeated budget requests, allocation/copy/setup, and retention insertion.
Rows overlap and must not be added together.

Registered full-march baseline timing files predate the runtime/capture-identity fields. Their
exact file SHA-256 values are pinned in `profile-call-summary.json`; the reducer accepts these
legacy files only when each contains exactly one timing-only world step and no profile calls.
New denominator files must include a producer-generated capture identity matching the digest
profile and explicitly report `profile_enabled=false`. The registered M1 profile summary also
predates capture identities; it is accepted only with its complete set of pinned legacy files.
Fresh profile summaries without an identity are rejected, and additional repeat groups use the
same denominator checks. The reducer tests exercise the registered legacy checksum path and an
independently produced seeded digest timing path, including seed mismatch and profile-on
rejection.

The noise-floor denominator and all four full-march parity baselines use reference
`583406081527`. Captured-kernel replay uses the detached `7045869b` interpreter and extension
`8d8313de…`; both baseline builds record Rust source tree `a56016ae…`. The capture replay feeds
the same saved Rust inputs to each extension. The final candidate profile source is `f737ee9b`,
Rust source tree `66296bb5…`, extension `e5f1a1aa…`.

| Optimization work | Young D4 | Mature replacement | Seed-30 historical | Seed-30 D4 | Basis |
|---|---:|---:|---:|---:|---|
| Repeated budget requests | 0.045 s (0.12%) | 0.067 s (0.15%) | 0.034 s (0.07%) | 0.139 s (0.05%) | Duplicate bit-key budget evaluations only; first necessary evaluations are excluded. |
| Allocation, copy and cache setup | 0.247 s (0.63%) | 0.319 s (0.73%) | 0.219 s (0.47%) | 1.068 s (0.36%) | Timed vector allocation/zero-fill, tracked geometry copies, and scratch/cache setup. |
| Retention insertion | 0.001 s (<0.01%) | 0.004 s (0.01%) | 0.002 s (<0.01%) | 0.021 s (0.01%) | Shape-vector and key-map insertion time. |
| Lazy rates | 0.122 s (0.31%) | 0.185 s (0.42%) | 0.139 s (0.30%) | 0.762 s (0.25%) | Unupgraded rate-loop work before lazy bookkeeping. |
| Sparse geometry | 1.069 s (2.72%) | 1.572 s (3.60%) | 1.276 s (2.75%) | 5.935 s (1.98%) | Reset, clipping, flotation checks and volume reduction; no inactive-fraction scaling of other sweep work. |
| Flotation repair | 18.404 s (46.87%) | 28.314 s (64.77%) | 25.041 s (53.91%) | 178.312 s (59.59%) | Pass-1+ seed and heap effort; certification and rebuilt heaps reduce actual savings. |
| Speculation critical path | 11.386 s (28.99%) | 13.722 s (31.39%) | 16.701 s (35.96%) | 114.569 s (38.29%) | Dominant-body audit-off probe effort capped by solve wall, including probes after short bodies finish. |
| Domain gather | 0.814 s (2.07%) | 0.826 s (1.89%) | 0.540 s (1.16%) | 1.875 s (0.63%) | Direct domain-gather time; savings must subtract ownership scans, wall checks, coverage and full-domain probes. |

The profile's maximum summed-body cache capacity per call was 40.7 MB young, 111.1 MB mature,
19.6 MB historical, and 80.0 MB Density-4. These are reserved-capacity estimates, not peak
resident memory. The timing denominators are the same three-run baseline groups recorded above;
their contention-conditioned spreads are 2.39%, 0.22%, 1.33%, and 1.10%. The young, mature,
historical, and Density-4 profile logs contain 183, 183, 333, and 400 step calls respectively.
No row is a realized speedup, and overlapping rows are not additive.

## Registered tuning capture/replay gate

The detached `7045869b` baseline interpreter captured three nonoverlapping eight-call windows
for each registered tuning workload: early, midpoint and late. Young and mature use 100 kyr
steps; both seed-30 workloads use the required 250 kyr steps. Baseline and candidate R replayed
the same files with distinct required extension fingerprints (`8d8313de…` and `e5f1a1aa…`).
The capture identity includes graph and call-file SHA-256s, windows, controls and warm-up count.
All 24 selected kernel calls matched exactly for every workload. Earlier records are invalid
because both purported arms loaded candidate R; they have been replaced with baseline and
candidate fingerprints checked independently. A full 250 kyr historical seed-30 digest also
matched all 1,000 ordered calls and the closing world digest.

| Workload | Window starts | `step_ice` / mask calls | Capture identity (prefix) | Replay |
|---|---|---:|---|---|
| Young Density-4 | 0, 87, 175 | 183 / 182 | `f8bd178b21f2` | Exact |
| Mature replacement | 0, 87, 175 | 183 / 182 | `7ba70e95f72f` | Exact |
| Seed-30 historical | 0, 162, 325 | 333 / 332 | `9f7494ef922e` | Exact |
| Seed-30 Density-4 | 0, 196, 392 | 400 / 399 | `5f372d5fc9b1` | Exact |

Manifest hashes, graph fingerprints and build identities are in
`capture-replay-summary.json`; private capture files remain outside the repo. The candidate
records now identify committed revision `f737ee9b` and Rust source tree
`66296bb5…`; every selected kernel call was repeated seven times before comparison.

The refreshed complete-march comparisons also record both extension hashes and numerical-result
SHA-256 values in `full-step-parity-summary.json`. The young and mature worlds matched 550 calls
each, historical seed-30 matched 1,000, and seed-30 Density-4 matched 1,201, including each
closing world digest. All four candidate runs used committed revision `f737ee9b`, a clean
backend source tree and extension `e5f1a1aa…`.

## Domain allocation-site check

The rebuilt release extension replayed the 24 young capture calls and matched the detached
baseline exactly. The domain builder reported 9,640 declared `Vec` allocation sites (401.7/call
mean; each optional climate vector contributes two sites), separate from 4,579 retained vector
fields. Retained capacity summed to 326,756,758 bytes across these calls. The site count covers
the known vectors created by `build_local_domain_impl` and its block splitting; it is not a
process allocator trace. This validates the new counter on the registered serial/parallel window
mix without changing the kernel outputs.

## M2 scalar cache (C) checkpoint

The first M2 rung replaces full geometry retention for every scalar trial with bit-keyed
scalar volume/budget records, two committed endpoint shapes and one working shape. It keeps
the eager rate construction and budget request order from R so the cache measurement does
not include lazy-rate savings. Four seven-repeat R/C capture pairs were run on the registered
windows. The selected kernel outputs matched exactly for 24/24 calls in young, mature,
seed-30 historical and seed-30 Density-4. Full-step C digests also matched their recorded R
candidate digests for 550, 550, 1,000 and 1,201 ordered calls respectively. The refreshed
`full-step-parity-summary.json` records the clean C source `b38ac6e1`, Rust source tree
`f3374819…`, extension `ae39de9a…`, both R/C build identities and the final numerical
checksums. The four current-source G2 digests were rerun after the endpoint-buffer handoff,
Illinois NaN-side and explicit setup-record changes; every ordered call and final world remains
bit-identical to the registered R digest. The fresh detached baseline comparison on young also
matched all 24 selected calls.

The checked-in R/C comparison is `m2-r-vs-c-capture-summary.json`. Across the selected 24
`step_ice` calls, the sums of per-call medians were:

| Workload | Wall change | CPU change |
|---|---:|---:|
| Young Density-4 | −4.61% | −0.96% |
| Mature replacement | −0.01% | +2.51% |
| Seed-30 historical | −0.17% | +2.84% |
| Seed-30 Density-4 | −0.32% | +2.14% |

All four pairs used seven repeats, identical capture manifests and exact call digests. The
seven-repeat timing pairs use clean source `d494bc84` and were refreshed after the endpoint
buffer fix. A separate three-repeat parity replay on the final C source `0b1e181d` also matches
all four registered R captures exactly for 24/24 calls each; it makes no timing claim. The
seven-repeat timings were collected while other simulations were active, so these small changes
are contention-conditioned measurements, not clean idle-machine speedups. They do not show a
consistent CPU reduction. The comparison JSON records both timing and current-source parity
identities and checksums.

The checked-in audit-off profile summary is `m2-c-cache-profile-summary.json`. All four
workloads cover 72 samples from 24 captured calls repeated three times. Its reducer reports
mean and maximum profiled work per captured call; repeats do not inflate a whole-march ceiling.
The M1 full-march operation ceilings remain based on complete march digest profiles. The maximum
summed endpoint capacity across bodies in a
call was 7.54 MB young, 12.70 MB mature, 2.93 MB historical and 12.69 MB Density-4. Separate
working-shape capacity peaked at 3.12, 3.68, 1.44 and 5.78 MB. Sweep scratch heap growth
beyond its initial reservation peaked at 320 B, 31.2 KB, 1.16 KB and 692 B. These are
reserved capacities, not process RSS. The 183/250 CL profile call counts for seed-30 are
100 kyr diagnostic horizons, not the registered 250 kyr horizons. With reusable working and displaced-endpoint buffers,
all four workloads had zero scalar geometry rebuilds. The profile counted 723, 1,890,
501 and 3,792 final-budget cache hits, respectively, and zero final-budget reductions.

The original C profile pass used source `85216ad1`, Rust source tree `8db731a2…`, extension
`c3fc9b46…`, and had zero audit shadow work. It is superseded by the clean review follow-up
profiles below.

Codex's C review found one more endpoint-transfer case where moving a cached endpoint into
an empty slot dropped the in-flight trial buffer. `d494bc84` preserves that buffer and adds a
pointer-reuse regression for the downward bracket handoff. The profile extractor now also
requires one stderr run marker tied to the benchmark's source revision, Rust source hash,
extension hash, selected arm and capture identity. Benchmark and full-step digest JSON record
profile/audit mode and expected Rust call counts; both producers emit matching run and per-call
markers. The extractor rejects truncated streams and accepts completed calls with no plastic
bodies. C/CL extraction fails when C-specific counters are absent. Regressions cover mismatched
R/C logs, missing calls, and the full-step digest producer/consumer path. All four refreshed C
profiles contain 72 calls, zero scalar geometry rebuilds and zero final-budget reductions; their
build identity is source `0b1e181d`, Rust source tree `8d3abeee…`, extension `3ae7c769…`, with
`backend_dirty=false`. The checked-in summary includes each verified run ID, capture identity,
and explicit Rust completion body count. It rejects missing completion summaries and body-count
mismatches, including a missing body/setup record paired with a positive Rust plastic-body
count.

## Clean whole-march G3 timing: detached baseline versus C

After the paused simulation processes were confirmed stopped, the four registered workloads
were timed in three fresh-process, interleaved R/C rounds. Profiling and audit were disabled,
both arms used ten Rayon workers, and order alternated R/C, C/R, R/C. The protocol records the
matching opening SHA-256, loaded extension identity, CPU time, process RSS and `/usr/bin/time -l`
swap count for each march in `m2-c-whole-march-timing-summary.json`. All 24 runs used clean
backends, matched their expected arm and extension, and reported zero swaps. The other listed
simulation processes remained stopped during the timing batch. The recorded load-average maximum of 5.94
was the 15-minute average, which retained load from earlier work even though those processes were stopped.

| Workload | Baseline wall median (range), s | C wall median (range), s | Paired wall change | Paired CPU change |
|---|---:|---:|---:|---:|
| Young Density-4 | 22.748 (22.403–22.751) | 23.566 (23.387–23.590) | +3.69% | +3.29% |
| Mature replacement | 25.337 (25.167–25.344) | 26.152 (26.085–26.364) | +3.65% | +3.40% |
| Seed-30 historical | 30.068 (30.050–30.375) | 31.026 (30.951–31.095) | +3.00% | +2.84% |
| Seed-30 Density-4 | 174.936 (174.775–175.252) | 180.328 (180.231–180.554) | +3.03% | +2.84% |

Positive changes mean C took longer. All 12 paired comparisons were slower on C, so this gate
does not establish a whole-march speedup. The arm labeled R in the paired rows is the detached
origin/main baseline, not the branch R rung; this comparison does not isolate C's incremental cost. The earlier seven-repeat captured-kernel table had
small wall wins under contention and inconsistent CPU changes. Per the owner's explicit
instruction, those treatment-group wins allow the R→C checkpoint to proceed despite the clean
whole-march result; they do not support a clean whole-march speedup claim. The combined
candidate still needs its own G3 and held-out evaluation in M6.

C's `requests` and `hits` profile counters count volume lookups only; budget lookups have a
separate `budget_cache_hits` counter, and final shape retrieval is not counted as a request.
Do not compare C request or hit totals directly with R's M1 profile counters.
The C follow-up recycles uncached working-shape and displaced endpoint buffers. It retrieves
the selected unscaled budget tuple through the scalar cache; normal and saturated solve tests
assert one final cache hit and zero final budget reductions.

Validation for the C-only checkpoint: debug and release Rust suites 61/61 each passed;
focused Python glacier/profile/parity tests passed 41/41; full Ruff and `quality_check.sh`
passed. The `C→CL` lazy-rate rung is implemented in this PR. CL keeps C's eager path
unchanged, defers node-rate evaluation on volume-only trials, and fuses the first requested
rate evaluation with the ordered compensated budget sums. Claude and Codex reviewed commit
`63d0571d` and approved
with notes, without blocking findings. Follow-up hardening covers cached-budget geometry
rebuilds, release upgrades without an accumulation-rate vector, bit-exact C-versus-CL Python
outputs, saturated roots and flotation retries. `scatter_rates_ready` and `acc_rates_ready`
now distinguish the melt vectors needed by scatter from the test-only accumulation vector.
The updated full debug and release Rust suites both pass 65 tests; focused glacier/parity
tests pass 29 tests. The `keep_acc` mode is explicit and full-solver oracle tests cover both
settings. CL's `rate_loop_ns` includes the fused first budget reduction, while C's rate-loop
timer covers node-rate evaluation only; these profile fields must not be compared directly as
equivalent rate-loop costs. Shared extension hashes are accepted by the parity harness only
when both selected arms are listed in the binary's supported capabilities. Scatter-rate
readiness is enforced in debug and release builds.

## M2 CL final-head kernel and profile evidence

The final clean source is `9b37026f` (Rust source tree
`2108c31f635f0fa481081a70f7b4c8bf54c7ead29ff28a29db7be1c2e27e0cf5`, release extension
`3c9da37282f8549bbca05d081f7b6abcbf8b25ff4900f29f7dfbf49d67389a90`). Across captures from the four
registered openings, seven-repeat captured C/CL runs matched every selected kernel digest:
24/24 calls per workload. Median per-call wall ratios `C / CL` were 1.037× for young Density-4,
1.009× for the mature replacement, 0.972× for historical seed-30, and 0.991× for seed-30
Density-4; values above 1 mean CL was faster. The checked-in `m2-c-vs-cl-capture-summary.json`
records all 24 matched call digests per workload, both build identities, and per-call wall and
CPU medians. These small mixed deltas are not whole-march speedup evidence.

Four audit-off CL full-step profiles covered 799 calls. The young and mature arms used their
registered 100 kyr horizon. **The historical and Density-4 seed-30 CL profiles used 100 kyr,
not the registered 250 kyr horizon, so those two profile rows are diagnostic only and must be
rerun before they support registered-workload conclusions.** Every run used the CL arm and
expected extension. No scalar geometry rebuilds occurred, and the unupgraded volume-only rate
counter was zero throughout. Maximum retained cache capacity, working shape capacity and scratch
growth were:

| Workload | Profile calls | Retained cache max, MB | Working shape max, MB | Scratch growth max, bytes |
|---|---:|---:|---:|---:|
| Young Density-4 | 183 | 5.23 | 2.61 | 384 |
| Mature replacement | 183 | 6.17 | 3.08 | 31,196 |
| Seed-30 historical — 100 kyr diagnostic only | 183 | 2.34 | 1.17 | 416 |
| Seed-30 Density-4 — 100 kyr diagnostic only | 250 | 9.50 | 4.75 | 944 |

The compact per-call evidence is `m2-cl-profile-call-summary.json`. Its `lazy_rate` counter
measures rate work attributable to volume-only profiles that were never upgraded; it is zero
for all four CL runs. C and CL rate-loop timers have different scope because CL fuses the first
budget reduction, so they are not compared as equivalent stages.

## Clean whole-march G3 timing: C versus CL

The owner reported other simulations paused during this timing window. The recorded host
load averages were nevertheless high, so this is not labeled contention-free. On final clean source
`9b37026f`, each workload was timed in three fresh-process paired rounds, with arm order
C/CL, CL/C, C/CL. Profiling and audit were off; both arms used ten Rayon workers. All 24
processes matched their selected arm, source, opening and extension fingerprints and used zero
swaps. Observed load averages recorded before the marches ranged from 16.54 to 31.66. Treat the
wall times as load-conditioned evidence; CPU times are less sensitive to wall contention. The
detailed timings and run identities are in
`m2-cl-whole-march-timing-summary.json`.

| Workload and actual horizon | C wall median, s | CL wall median, s | Paired wall speedup | Paired CPU speedup |
|---|---:|---:|---:|---:|
| Young Density-4 — 100 kyr | 38.713 | 37.450 | +3.51% | +2.49% |
| Mature replacement — 100 kyr | 43.119 | 43.316 | −0.11% | −0.18% |
| Seed-30 historical — 100 kyr (should be 250 kyr) | 17.187 | 16.876 | −1.05% | +0.61% |
| Seed-30 Density-4 — 100 kyr (should be 250 kyr) | 83.486 | 83.213 | +0.12% | +0.51% |

Positive values mean CL was faster. The young workload had the largest median gain and won in
two of three pairs; both wins occurred when C ran first, and the third pair was slightly slower
on CL. Every workload's paired range crosses zero, so the comparison does not establish a broad
whole-march speedup. Peak RSS ranged from 0.797–1.390 GB for C and 1.018–1.435 GB for CL; CL
was higher in 9 of 12 pairs. Process RSS includes allocator effects and is noisy; the retained
cache capacities measured by the solver profiles are only 2.34–9.50 MB. Swap count was zero.

## M3 sparse geometry gate: CLS versus CL
## M3 sparse geometry gate: CLS versus CL

M3 keeps `C` and `CL` on dense geometry loops. `CLS` adds sorted active-index selection,
touched-node cleanup, sparse flotation checks, and certified exact-zero volume and budget
reductions. The dense Rust implementation remains the frozen oracle. This serves design
principle 2, keeping the planet moving at a useful pace; the invariant is bit-identical geometry
and reductions, and the performance metric is interleaved whole-march time.

Final-head source `253b345a` passed Rust debug and release suites 80/80 each; the final debug-only
assertion at `20d8d320` passed its focused regression test 1/1. The final release extension
SHA-256 is `9169d63711bf06d8ec8fe8122944985e9d437c1be2f83092972afa9ca5647b31`. Full-step CLS
digests match the registered CL outputs for all four workloads, including final world state:
550 ordered calls each for young and mature, 1,000 for historical seed-30, and 1,201 for
Density-4 seed-30. The new compact parity and whole-march timing record is
`m3-final-head-whole-march-summary.json`; it supersedes the older `m3-cls-sparse-summary.json`
timing rows.

The final-head timing refresh uses three fresh-process pairs per workload, ten Rayon workers,
profile and audit off, and arm order CL/CLS, CLS/CL, CL/CLS. The harness verifies arm, extension,
opening and controls on every run. The timed interval is wall and process CPU around
`_march_glacier`; young and mature steps cover 100,000 years each, while historical seed-30 and
Density-4 steps cover 250,000 years each. Positive speedup means CLS was faster. One-minute
pre-run load averages ranged from 1.50 to 2.87 while the other workers' processes remained
present; these are quiet-window results, not process-free measurements.

| Workload | CL wall median, s | CLS wall median, s | Paired wall speedup median | Paired wall range | Paired CPU speedup median |
|---|---:|---:|---:|---:|---:|
| Young Density-4 | 22.990 | 23.989 | −4.36% | −5.48% to −4.16% | −3.85% |
| Mature replacement | 25.577 | 26.521 | −3.60% | −4.36% to −3.56% | −3.19% |
| Seed-30 historical | 30.838 | 32.392 | −5.54% | −5.75% to −4.80% | −5.03% |
| Seed-30 Density-4 | 179.557 | 179.700 | −0.10% | −0.98% to −0.08% | +0.07% |

CLS was slower in all 12 wall-time pairs. The recent removal of redundant dense initialization
substantially reduced both arms' elapsed times; it did not produce a sparse whole-march win.
These measurements supersede the earlier CL/CLS timing table from `8bc8b98f`.

Interleaved same-capture threshold comparisons preserve all ordered digests. At thresholds 0.25,
0.50, 0.75 and 0.90, median summed per-call times across three interleaved runs were 8.324,
8.553, 8.741 and 8.836 seconds, respectively. Three paired runs against dense `CL` at low
thresholds found the following captured-kernel wall changes (positive means CLS faster):

| CLS threshold | Sparse selections / 9,416 | Sparse active nodes | Index build sum, ms | Median paired speedup vs CL | Paired range |
|---:|---:|---:|---:|---:|---:|
| 0.00 | 0 | 0 | 9.62 | +1.11% | +0.16% to +1.66% |
| 0.10 | 2,467 | 59,908 | 13.21 | −0.25% | −0.65% to +2.93% |
| 0.25 | 4,190 | 240,489 | 18.15 | +0.95% | −0.02% to +4.81% |

Threshold 0.00 selects dense geometry for every profiled request, so its small win does not
measure sparse traversal. The 0.10 and 0.25 paired ranges cross zero. Higher thresholds select
sparse more often and take more time in this workload. No repeatable density crossover was found
in the tested range on the registered mature capture. The threshold sweep and per-threshold
profile counters are in `m3-density-threshold-exploration.json` and `m3-cls-profile-summary.json`.

Across 685 body profile records from 24 captured calls, raising the threshold from 0.00 to 0.90
increased sparse active-index selections from 0 to 9,131 and sparse active nodes from 0 to
6,173,527. At threshold 0.25 it skipped 9,825,826 exact-zero budget terms and 3,438 volume terms,
with zero sparse-reduction fallbacks and 8.33 ms summed touched scratch reset time. These are
body-summed diagnostic counters, not march savings.

The plan-v2 targeted sparse-only comparison against `R` is now measured in
`m3-rs-sparse-only-summary.json`. A temporary exact-reference `R+S` build retained the original
rate/cache paths and enabled sparse geometry/reductions. Three paired captured-kernel rounds per
workload were bit-identical, but R+S was slower in all 12 pairs: median changes ranged from
−2.82% to −5.82%. The standalone and cumulative measurements therefore show no sparse speedup or
measured density crossover. M3's sparse path is not promoted. The [M3 plan amendment](https://github.com/adubey/mantle-bloom/issues/1303#issuecomment-8043759898)
uses `CL` as M4's production comparison baseline and treats `CLS` as an evaluated negative
ablation. Keep `CLS` in M4's leave-one-out evidence only if the changed repair combination is
measured.

## M4 initial certified-repair evidence

The first local repair implementation adds `CLR` (M2 `CL` plus repair) and `CLSR` (the same
repair combined with M3 sparse geometry). Rust differential fixtures cover a localized successful
repair, asymmetric-graph fallback, an exterior-improvement fallback and the region-size crossover.
A deterministic 24-case weighted-line differential test matches the frozen dense reference in
active geometry, depth, cover, thickness and volume. Python integration checks compare `CL`,
`CLR` and `CLSR` fields and ledgers.

The weighted-line fixture currently proves accepted repair within each tested invocation, but
does not prove two accepted repair passes within one `build_shape` invocation. A per-invocation
probe over 512 weighted builds found 510 accepted repairs in total and none with two successes;
the earlier aggregate assertion pooled two separate `d` builds and was not evidence for the
single-shape case. A separate deterministic irregular-graph fixture now proves two successful
repairs within one `build_shape` call and compares every pass with the dense oracle in both dense
and sparse geometry modes.

On the registered warmed Young Density-4 opening, the measured CL/CLR build at revision
`843e7f0c` matched exactly for 183 `step_ice` calls, 182 sea-level resolves, the integrated
march and final world-step records. These artifacts predate the latest source safety changes; see
the source-hash note below. The source tree and extension identities are recorded in
`m4-young-warm-postfix-summary.json`. Three profile-off timing pairs used this same warmed opening
and current source, but one-minute pre-run load averages were 22.11–26.34 (the 15-minute values
were 19.4–21.9). Their wall speedups (positive means
CLR faster) were −2.83%, −2.85% and −2.20%; median −2.83%. CPU speedups were −5.44%, −5.50% and
−4.67%; median −5.44%. These are contended diagnostics, not selection-quality measurements. The
digest/timing artifacts used Rust source tree `180ceb73…`; the profile run used `347e3831…`;
neither matches the current worktree after the latest safety changes (`1d25deaa…`). Rebuild and
rerun correctness before treating this as current-source evidence.

The earlier M4 timing table in `m4-registered-cl-vs-clr-summary.json` is stale for the young arm:
it used the cold opening and CL still paid repair-tracking overhead. Historical and D4 entries
also predate the stripped CL control. Keep those prior numbers exploratory only; rerun affected
registered comparisons before selecting or rejecting CLR. The current warmed-opening audit-off
CLR profile emitted 1,697 total records (1,514 per-body records plus 183 per-call aggregates).
Counting only per-body records gives 19,915 repair attempts, 5,682 accepted repairs, 14,233
full-sweep fallbacks, 205,113 invalidated-node visits and 290,174 boundary checks. The compact
JSON now records the corrected totals and the aggregation rule. The separate cold-opening profile is
not transferred to this workload. M4 remains incomplete pending clean timing, full-sweep safety
coverage, held-out data, CLSR spread and reviews.

## Interim synthesis and cache lifetime clarification

The current data do not show a broad, repeatable whole-march speedup from the M2–M3 rungs. C is slower than detached R on all four clean G3 whole-march comparisons (+3.00% to +3.69% wall; +2.84% to +3.40% CPU). CL versus C is mixed at the recorded horizons: young and mature were 100 kyr and show +3.51% / −0.11% wall; historical and Density-4 were also only 100 kyr (their registered horizons are 250 kyr) and show −1.05% / +0.12%. All paired ranges cross zero. The two seed-30 rows do not establish registered-horizon results and need reruns. CLS is slower in every registered whole-march pair (−0.10% to −5.54% wall), and the standalone R+S captured-kernel build is slower in all 12 pairs (−2.82% to −5.82%). The owner's explicit override allowed M2 C to proceed despite a failed whole-march gate when some treatment-group comparisons showed wins; those results should remain labeled as owner-authorized evidence, not as proof that C is a whole-march win.

M4's repair implementation matches the frozen reference in the exercised paths and does perform accepted local repairs, but its older warmed-young timing comparison was contended and slower (CLR vs CL: −2.20% to −2.85% wall; −4.67% to −5.50% CPU). The earlier cause profile (`m4-cause-accounting-profile.json`) has a pre-fix source fingerprint and is retained only as historical diagnostic evidence. A current-source profile and exact registered CL/CLR/CLSR parity refresh are now recorded below. Neither profiling time nor these loaded correctness runs are timing evidence. A deterministic regression exercises a zero-length margin step inside a successful repair region and compares every flotation pass to the frozen oracle. M4 is still not promoted: fair CL/CLR/CLSR timing, the remaining adversarial fixtures and held-out M6 evidence remain open. The original registered M4 timing table is stale and must not be used for a decision.

**Cache lifetime:** the scalar/shape `ShapeCache` is created inside each `solve_plastic_body_with_sparse` invocation. It is local to that plastic-body solve and is dropped when the solve returns. It is not chained across separate ice solves, glacier substeps, sea-level re-solves, or `step_ice` calls. A cache hit only reuses a trial within that one body solve. The separate MarchGraph / domain data have a different lifetime and must not be confused with this solver cache.

The M2 detached-baseline-to-C whole-march campaign timed `_march_glacier`, not an isolated `step_ice`: it used three paired fresh-process rounds on each of four workloads (24 marches), with the registered 100 kyr horizons for young/mature and 250 kyr horizons for the two seed-30 workloads. The separate C/CL campaign also timed whole marches, but its seed-30 records and CL profiles used shortened 100 kyr steps; those are diagnostics and are not substitutes for the registered 250 kyr comparison. A march comprises many ice calls and can include sea-level re-solves; a single ice call is therefore not the timing unit in either campaign.

Current recommendation for review: keep the project in investigation, do not promote a losing optimization based on kernel-only wins, and do not abandon the overall issue yet. M5/M6 may show whether the combined compatible subset has a net gain or whether the implementation should be reduced back to R/CL. The plan can then be revised or closed out based on the held-out and final gate, with any re-runs targeted to invalid or underpowered evidence.


## Independent higher-model review (M1–M4)

The independent [Astra 6.3 review](astra-review-m1-m4.md) recommends continuing the investigation,
withholding promotion, and retaining R as the fallback. It found that M3's negative result is
strong enough to deprioritize sparse geometry, while M2 needs direct R/C/CL comparisons at the
registered horizons and M4 needed per-attempt differential coverage and cost attribution. The
profile totals were corrected to count per-body records once. Since that review, the irregular
graph oracle test now compares the listed state after each flotation attempt, and timing counters
separate preparation, successful/aborted local sweep and fallback sweep work. These targeted tests
pass, but registered current-source M4 exactness/performance, mature and held-out evidence, and
M5/M6 remain open. Request an updated independent review before making the deferred post-M6 plan
amendment; no plan rewrite is being made now.

The follow-up [Astra 6.3 review](astra-review-followup.md) confirms the lifetime and timing boundary,
and verifies the M2 horizon/source qualifications and corrected repair totals. It found the new
reference snapshot was deriving drops from active-to-inactive transitions, while repair mode records
all flotation-predicate hits, including inactive spill receivers. The reference now records the
predicate hits directly. The irregular-graph fixture includes an inactive marine spill receiver and
asserts it is logged as floating, remains inactive, changes `phi` to negative infinity, and triggers
another flotation pass; the focused release test passes 1/1 after that change. The review also
now includes an enclosed active component with no seed and checks unreachable/raw-infinity versus
clipped-bed state on every pass; the focused release test still passes 1/1. At review time, a
true two-repair single-shape case, broader adversarial repair coverage, current-source registered
M4 evidence, direct R/C/CL comparisons and denominator fixes remained open. The review does not approve M4
promotion or close the issue. Its reported source-tree hash (`76d73c92…`) predates the
oracle/fixture changes above. The four-workload exactness runs used Rust tree
`cbf71c826a8cc1049a413c40c8f12183426c6bb2db1be768e15df9e990184c76` and extension
`2e9fb119…`. After adding the deterministic two-repair test, the Rust tree is now
`667c924e0b7d61fc55dfa76e8ac415da9e65fbb99db7d31b6d9fce1022848551`; rebuilding produced the
same extension SHA-256 because the intervening Rust edits are test-only. Current-source exactness
evidence follows.

### Current-source young CL/CLR exactness

After rebuilding the release extension from the current Rust tree, one 100 kyr march from the
registered warmed young Density-4 opening was run serially with `CL` and `CLR`. The two arms
match exactly across 550 ordered call digests and the final world-step digest (183 ice solves,
183 ocean masks, 182 sea-level re-solves, one integrated march and one hydrology ledger).
Both runs used Rust source tree `cbf71c82…` and extension `2e9fb119…`; timing was not compared.
The compact record `m4-current-source-registered-cl-clr-parity.json` covers all four registered
workloads: young and mature at 100 kyr, plus historical and Density-4 seed-30 at 250 kyr. CL and
CLR match exactly across 550, 550, 1,000 and 1,201 ordered calls, respectively, including each
final world-step digest. Held-out and CLSR parity and the registered performance gates remain
open. The profile extractor now accepts CLR/CLSR and retains maximum and total domain nodes per
call, so later repair attribution can be separated by workload size instead of mixing the small
diagnostic worlds with mature domains.

The new `local_flotation_repair_accepts_two_cascading_repairs_in_one_shape` fixture uses a
deterministic irregular graph and checks the exact drop sets (`[0, 8]`, then `[6]`, then empty),
two repair attempts, two accepted local sweeps, no fallback and three pass snapshots against the
dense oracle in dense and sparse geometry modes. The full release Rust suite passes 90/90.

## M4 repair profile accounting correction

Astra 6.3's current-source review found that the profile reducer retained only a subset of the new repair counters and that the witness counter counted any settled exterior edge after the improvement check, including a strictly worse candidate. The repair accounting now has these semantics:

- `repair_alternative_witnesses` increments only when the candidate is finite and bit-identical to the retained settled surface. A direct unit test rejects strictly worse values, infinities and signed-zero mismatches; the deterministic two-repair fixture observes at least one exact alternative.
- `repair_outside_improvements` counts a local boundary candidate that strictly improves an exterior retained value. The implementation adds that node to the growing repair region, clears its settled state, updates its surface and parent, and propagates it through the heap. If the region crosses the 75% crossover, it falls back to a full current-state sweep.
- `repair_invalidated_settled_nodes` counts already-settled nodes reset inside the initial local invalidation region. `repair_exterior_reopened_nodes` separately counts exterior settled nodes reopened by a strict improvement.
- `repair_causal_failures` records finite candidates below their upstream surface at the instrumented local-repair checks.

The profile extractor now keeps all repair counts, fallback reasons and repair timers per body. It emits per-call totals, the largest-domain body, and totals for the remaining bodies. It rejects a body profile unless attempts equal successes plus full fallbacks and fallback reasons sum to the full-fallback count. A two-body unequal-domain regression checks those reconciliations and preserves largest-body and remaining-body timing/count attribution.

Verification after these changes: `cargo test --release --locked -j1` passed 91/91 Rust tests; the profile-reducer and march-parity Python files passed 43/43; Ruff on the edited Python files and `git diff --check` passed. The release extension was rebuilt from current Rust source tree `ea87ad1ee5ef150ff72ce1f9e568536c2197ec66be76596c7ac23b2871e63645`; installed extension SHA-256 is `ab1ef727e338804a23988c0496a6f524396b930e837e3bb99b44b2ae65cd21f2`, and CL/CLR capability selection was verified.

### Current-source registered CL/CLR parity refresh

One full step for each registered workload was rerun with both CL and CLR on the rebuilt extension. All 24 paired runs matched the harness's ordered call records, march logs, final world-step records, controls and call counts exactly: 550 records each for young and mature at 100 kyr, 1,000 for historical seed-30 at 250 kyr, and 1,201 for Density-4 seed-30 at 250 kyr. Opening checksums, source and extension hashes, controls and compact paired-record hashes are in `m4-current-source-instrumentation-parity.json`; the eight private run files have a neighboring `SHA256SUMS`. These are correctness runs only. Their elapsed times were not gathered as interleaved comparisons and are excluded from speedup claims.

That earlier audit is superseded by the latest adversarial coverage and current-source parity, profile and timing sections below. M4 is still awaiting clean independent review of the review fixes. The natural attempt-six fixture and its pre-drop ice assertion are documented below. Held-out optimization results remain sealed until the M6 candidate freeze; M5/M6 comparisons must use registered-horizon and frozen-candidate controls.

### Current-source CLSR parity

The rebuilt extension also passed one-step CL/CLSR full-march parity on all four registered
openings. The young and mature replacement runs used 100 kyr; seed-30 historical and Density-4
used 250 kyr. All ordered `step_ice`, ocean-mask, sea-level, march and hydrology records plus the
final world-step record match exactly: 550, 550, 1,000 and 1,201 records. The compact record is
`m4-current-source-cl-clsr-parity.json`, with per-workload full digest hashes; raw full-digest
JSONs are kept in the private capture with its `SHA256SUMS`. These
single runs establish correctness only. They were sequential under unrelated simulations, so
their elapsed times are excluded from performance conclusions. The source and extension hashes
match the current CLR profile record; the mature opening checksum matches the documented 67.4
Myr replacement (the original 67.9 Myr save remains unavailable).

### M4 review corrections

The Codex Astra review identified a NaN wall-edge certification hole, insufficient evidence that
unsafe fallback preserves later flotation passes, missing fallback-reason/cost attribution, and
omitted sparse-threshold metadata for CLSR. The current worktree addresses these findings:

- `repair_graph_supported` validates every edge length before skipping wall edges. The NaN-wall
  regression checks rejection, fallback accounting, and every pass against the frozen oracle in
  dense and sparse traversal.
- The causal settled-edge fixture now checks the actual repair path and compares every pass after
  the unsafe abort/full-sweep fallback. The successful two-repair fixture asserts its two repairs
  within one shape and its per-pass snapshots.
- Repair profiles record reason-specific full-fallback counts, unsafe-candidate counts and failed
  sweep time outside audit mode. The reducer checks attempts = successes + fallbacks and that
  reason counts sum to fallbacks, including a distinct audit-forced bucket. Audit-forced runs are
  excluded from the parity and timing claims.
- `march_parity.py` records the sparse threshold for both CLS and CLSR; unit coverage includes
  CLSR at threshold 0 and 0.75. The Python CLR integration test captures the Rust body profile
  and requires a positive repair-attempt count, so arm parity cannot pass without exercising CLR.

Verification after these corrections: release Rust suite 94/94; focused Python glacier, ice-sheet,
profile-reducer and march-parity tests 103/103 (one existing Astropy warning); Ruff and
`quality_check.sh` pass. Current-source registered CL/CLSR parity is exact as recorded above.
M4 still needs quiet interleaved CL/CLR/CLSR timing, the remaining plan-v2 adversarial cases, and independent review. Held-out optimization results remain reserved for M6 after candidate freeze. M5 and M6 remain open.

## M4 current-source exterior-reopen parity

The local-repair sweep now reopens a settled exterior node when a causal candidate strictly improves its retained surface, records the node in the growing repair region, and continues heap propagation. Expansion beyond the existing 75% region crossover aborts to a full current-state sweep. The plan regression `local_flotation_repair_reopens_exterior_improvements_and_propagates` checks the final local-repair result against the dense reference and requires observed outside improvement and exterior reopen counters.

After rebuilding, current source tree `38c83c80cf5a5f0814b82b692ab7223ba0a15b8e5df1097a765ed236a726dd06` and extension `120c22b0f16d4cab3937c2537b72c7330617bd6e996fe06b3cf94dea160f0085` were used for paired CL/CLR full-step correctness runs on all four registered openings. Each pair matched controls, ordered call records, march logs and final world-step records exactly: 550 calls for young and mature at 100 kyr, 1,000 calls for historical seed-30 at 250 kyr, and 1,201 calls for Density-4 seed-30 at 250 kyr. Opening and paired artifact hashes are recorded in `m4-current-source-exterior-reopen-parity.json`; raw run JSON and a `SHA256SUMS` file are in the private capture directory. Timing fields are excluded from this correctness comparison.

### Exterior-reopen CLR profile accounting

Audit-off whole-step CLR profiles were collected for the four registered openings using
the review-fix extension `4984184a…`. These are instrumentation runs, not timing evidence. The compact
per-body accounting is in `m4-exterior-reopen-profile-accounting.json`; aggregate per-call
records are excluded from sums to avoid double counting. Captures contain 183 young calls, 183
mature calls, 333 historical calls and 400 Density-4 calls.

| Workload | Repair attempts | Accepted | Full fallback | Largest-domain accepted / attempts | Outside improvements and exterior reopens |
|---|---:|---:|---:|---:|---:|
| Young Density-4 | 19,915 | 9,730 | 10,185 | 122 / 9,028 | 33,189 |
| Mature replacement | 90,050 | 60,558 | 29,492 | 0 / 4,407 | 9,680 |
| Seed-30 historical | 22,946 | 8,286 | 14,660 | 5 / 13,047 | 227 |
| Seed-30 Density-4 | 319,211 | 245,402 | 73,809 | 679 / 15,285 | 36,397 |

Every full fallback in these captures was classified unsafe; the registered profiles recorded
zero causal failures. These counts show where repair
certification is rejecting work, but do not establish net savings; the largest-domain rates
remain low in three workloads and end-to-end timing has not been rerun on this implementation.
The current profile run metadata records source tree `4c7cd2bd…` and extension `4984184a…`.
Current release Rust tests pass
91/91 and the focused Python glacier/Rust plus ice-sheet tests pass 60/60 (one existing Astropy
warning). Current-source CLSR timing, remaining M4 adversarial cases and independent review are still open. Held-out optimization results remain reserved for M6 after candidate freeze.

## M4 final-source arm parity and review-fix verification

After correcting causal-failure counters, the release extension was rebuilt from source tree
`4c7cd2bd…` (extension `4984184a…`). Full one-step digests match CL, CLR and CLSR on all four
registered openings: young and mature replacement at 100 kyr, and both seed-30 worlds at 250
kyr. The ordered call counts are 550, 550, 1,000 and 1,201; the final world-step digests also
match. The compact manifest and run hashes are in `m4-final-source-arm-parity.json`; raw full
digests are kept in the private capture with `SHA256SUMS`. These runs were collected serially
while unrelated issue-1283 simulations were active; elapsed times are
correctness-run diagnostics only and do not qualify as fair comparisons.

The final-source CLR audit-off profile refresh uses the same source and extension fingerprints.
It records 19,915 / 90,050 / 22,946 / 319,211 repair attempts for young, mature, historical and
Density-4 respectively, with fallback counts reconciled by reason and no causal failures in the
registered worlds. The current branch also has a dense/sparse regression for an unsafe settled
edge that compares every pass after full-sweep fallback, and a Python integration assertion that
CLR actually attempted repair. The current-source tests pass: release Rust 91/91, focused Python
103/103, Ruff and `quality_check.sh` pass. Quiet interleaved CL/CLR/CLSR timing, the remaining plan-v2 adversarial scenarios and independent Claude/Muse reviews remain open. Held-out optimization results remain reserved for M6 after candidate freeze.

### M4 seeded random-graph differential coverage

Added `local_flotation_repair_matches_reference_on_seeded_random_graphs` after the latest review
fixes. It generates 12 reproducible symmetric weighted graphs, runs two candidate extents with
dense and sparse geometry, and compares active membership, depth, cover, thickness, volume, and
every captured flotation-pass snapshot to the frozen dense oracle. The focused release test passes
1/1, and the full release Rust suite now passes 92/92. This closes randomized small-graph
differential coverage; the other listed M4 adversarial scenarios and timing gates remain open. Held-out optimization results remain reserved for M6 after candidate freeze.

### M4 zero-step certificate and current-source registered parity

The zero-step margin path is exercised by `local_flotation_repair_matches_reference_and_uses_a_small_region`: an active repair-region node sits at `phi == d` beside an inactive higher-margin node, producing `step_m == 0`. The fixture observes local zero-step cases and successful repairs, then compares every pass and final geometry against the frozen oracle. It runs both dense and sparse geometry modes through the shared fixture.

### M4 signed-zero and prospective crossover review fixes

Codex's follow-up found two additional edge cases. Local repair now aborts to the full current-
state sweep when finite candidate values compare equal but have different IEEE bits, which
protects the oracle's signed-zero tie order. The prospective size of an exterior reopen is
checked before adding the node or counting it as a repair, so the growing region cannot cross
the 75% cutoff and still be reported as a successful local repair.

Two deterministic fixtures use the supplied reproducer geometry. The signed-zero case checks
dense and sparse repair against every frozen-oracle pass and requires the dedicated fallback
cause. The seven-node case checks exact pass/final parity and requires a mid-sweep fallback
before the prospective fourth member would take a five-node region above the 75% limit. The
cascading repair fixture additionally asserts sweep-time reachability/surface for a node that
floats out during a local-repair pass. Focused release tests pass 9/9. Profile extraction now
includes and reconciles the signed-zero fallback cause. Current registered exact parity is in
`m4-post-review-current-source-parity.json`, built from committed source `d6cc13e2`, Rust tree
`499de9e0…`, and extension `d5b1b558…`.

The M4 CLR profile refresh recorded above predates these two fixes and was generated from
clean source commit `8b4bd214`; it is retained as a diagnostic profile, not current-source
profile evidence. Current-source registered CL/CLR/CLSR parity was rerun after this
repair-path change. Its wall and CPU times remain correctness-run diagnostics under high
contention. M4 still has the other plan-v2 adversarial and Python scenario gates, plus a fair
interleaved whole-march timing matrix; M5 and M6 remain open.

The follow-up review's diagnostic notes are also addressed: a prospective over-cap reopen is
classified as `repair_fallback_oversized_region`; an actual certificate abort is attributed to
its specific unsafe cause; and boundary checks include the edge that reveals a signed-zero tie.
The profile extractor treats the new signed-zero counter as zero when reading an older raw
profile that predates the field, so the historical profile captures remain re-reducible.

The registered one-step CL/CLR/CLSR parity matrix was produced from Rust tree `3d11bd60…` and release extension `44998249…`. All ordered calls and final world-step records matched exactly: 550 calls each for the young and mature 100 kyr openings, 1,000 calls for historical seed-30 at 250 kyr, and 1,201 calls for Density-4 seed-30 at 250 kyr. The compact manifest is `m4-4d-current-source-parity.json`; raw digest JSONs/logs and `SHA256SUMS` are in the private capture. Load averages ranged from 13.68 to 28.71, so elapsed times are explicitly excluded. This is an earlier parity matrix, not the binary at later source revisions. The profile refresh manifest records that the CLR refresh from `0b17c9c4` has Rust tree `beaacf0f…` and extension `0e3d4aa3…`, which match clean commit `8b4bd214`.

Current-source audit-off CLR profile aggregates are in `m4-4d-current-source-cause-profile.json`. Per-body totals, excluding call aggregate rows, are:

| Workload | Attempts | Accepted | Full fallback | Unsafe fallback | Depth-clip cause | Local zero-step observations | Causal failures |
|---|---:|---:|---:|---:|---:|---:|---:|
| Young Density-4 | 19,915 | 9,889 | 10,026 | 10,026 | 10,026 | 64 | 0 |
| Mature replacement | 90,050 | 61,939 | 28,111 | 28,111 | 28,111 | 6 | 0 |
| Seed-30 historical | 22,946 | 8,435 | 14,511 | 14,511 | 14,511 | 0 | 0 |
| Seed-30 Density-4 | 319,211 | 254,967 | 64,244 | 64,244 | 64,244 | 265 | 0 |

Attempts reconcile to accepted plus fallback; each fallback category reconciles to all fallbacks. Depth-clipped-node events are separately counted and can exceed one per failed attempt. These profiles identify rejection causes and pass-zero overhead, but do not establish net savings.

### M4 profile timer correction and zero-step certificate follow-up

The review follow-up adds an explicit sparse-active traversal assertion to the zero-step
repair fixture. Pass snapshots now retain the active membership at the start of each
flotation sweep, so clipped surfaces and reachability for nodes that float during that pass
remain visible to the oracle comparison. Lazy graph validation is timed only by the enclosing
repair-preparation timer; the earlier inner timer double-counted that work.

The refreshed current-source CLR profile is `m4-0b-current-source-cause-profile.json`, with
run identities and exact output-digest parity against the preceding CLR profiles recorded in
`m4-0b-profile-refresh.json`. Its diagnostic whole-march timings and corrected repair
preparation totals are:

| Workload | Horizon | Wall (s) | CPU (s) | Repair preparation (s) | Local sweeps (s) | Fallback sweeps (s) |
|---|---:|---:|---:|---:|---:|---:|
| Young Density-4 | 100 kyr | 44.513 | 43.097 | 0.225 | 0.313 | 25.682 |
| Mature replacement | 100 kyr | 55.273 | 69.399 | 0.102 | 0.148 | 40.425 |
| Seed-30 historical | 250 kyr | 58.107 | 53.526 | 0.049 | 0.100 | 35.987 |
| Seed-30 Density-4 | 250 kyr | 356.100 | 343.511 | 0.473 | 0.855 | 250.423 |

Each is one profile-enabled CLR run, not a paired timing round. The march wall/CPU fields
include profiling overhead, and the profile aggregate fields are worker effort summed across
bodies; none of these values is comparative performance evidence. All four refreshed runs
match the previous CLR output payload exactly.

The zero-step test now runs both dense and sparse geometry configurations, requires the sparse
active-index path in the sparse case, and checks that the dropped node was active, reachable,
and had a finite clipped surface during the sweep before becoming inactive. This closes the
three latest Codex review blockers in the local diff. M4 still lacks the remaining plan-v2
adversarial cases and fair interleaved timing; M5/M6 and the final whole-change review remain
open.

### M4 current-source registered CL/CLR/CLSR whole-march timing

After commit `aa6ab3ac` and rebuilding the release extension, all four registered openings were
timed in three fresh-process rounds. Orders were CL/CLR/CLSR, CLR/CLSR/CL and CLSR/CL/CLR.
Each run timed `_march_glacier` wall and process CPU with the harness's timing-only mode, ten
Rayon workers, profile and audit disabled. Every run matched the expected selected arm and
extension SHA; controls and horizons matched within each workload. All 36 `/usr/bin/time -l`
records report zero swaps. Other simulation jobs remained active: one-minute pre-run load
averages ranged from 14.55 to 37.60. The owner authorized continuing comparisons on this host;
these results are load-conditioned, not clean-machine evidence.

These timings precede the later M4 review corrections recorded below. The correction changes
repair fallback decisions, so this matrix is historical and must be repeated against the final
M4 source before promotion or rejection.

| Workload | CL wall / CPU median, s | CLR wall / CPU median, s | CLSR wall / CPU median, s | CLR paired speedup wall / CPU | CLSR paired speedup wall / CPU |
|---|---:|---:|---:|---:|---:|
| Young Density-4, 100 kyr | 41.534 / 40.915 | 42.461 / 41.855 | 44.379 / 44.009 | −2.05% / −2.24% | −6.85% / −8.58% |
| Mature replacement, 100 kyr | 47.504 / 63.521 | 49.805 / 64.957 | 51.135 / 68.085 | −4.84% / −2.39% | −6.61% / −9.11% |
| Seed-30 historical, 250 kyr | 55.168 / 52.080 | 56.200 / 53.449 | 59.977 / 56.480 | −0.75% / −2.31% | −8.72% / −7.60% |
| Seed-30 Density-4, 250 kyr | 338.516 / 327.069 | 337.780 / 330.172 | 339.698 / 331.681 | −2.18% / −2.15% | −4.02% / −3.84% |

Positive paired speedup means the treatment was faster. Each paired value is the median of its
three same-round percentage changes; arm medians are likewise over three runs. Neither repair
arm shows a repeatable whole-march win over CL. The matrix is exactness/timing evidence, not a
promotion result. Compact per-run records, arm identities, opening checksums, controls, ranges
and private raw-file hashes are in `m4-current-source-whole-march-timing-summary.json`; the
private run JSONs, `/usr/bin/time -l` logs and compute-budget snapshots have a verified
`SHA256SUMS` file beside them. Each timing JSON includes `controls.opening_sha256`; timing-only
records intentionally have empty call and step digest lists. Use the separate registered
parity manifest for exactness evidence.

The plan's four Python parity scenarios now have Rust-dispatch companions in
`test_glacier_rust.py`: marine shelf, legacy floating ice, saturated marine body and an enclosed
below-sea-level basin. The test verifies the selected extension arm before each call, compares
CL/CLR/CLSR outputs bit-for-bit, and checks each case against Python with the existing tolerance.
The four new parameter cases pass; the complete Rust-dispatch test file passes 12/12 (one
pre-existing Astropy warning). The focused frozen-reference Rust oracle test also passes 1/1.

### M4 follow-up review corrections

The fresh M4 review of `8b193ce4` returned four Codex blockers and Claude approval with notes.
The working-tree corrections now (1) reject a zero-cost exterior witness that could change
downstream signed-zero heap order, (2) classify nonfinite propagation candidates separately
from finite noncausal candidates, (3) compare Python overflow and saturation fields and assert
retained shelf ice is grounded, and (4) run the whole-solver differential with local repair
enabled while comparing final rates, budgets and saturation to the frozen oracle. A targeted
release test for the exact zero-cost tie and nonfinite candidate cases passes; the complete
release Rust suite passes 97/97 and `test_glacier_rust.py` passes 12/12. Ruff and
`quality_check.sh` pass.

M4 remains incomplete. The plan-v2 attempt-six cascade now has an exact pass-by-pass fixture;
the remaining deterministic adversarial cases still need a coverage audit. Current-source
registered CL/CLR/CLSR timing must be repeated after the fallback corrections and the new oracle
test, followed by a fresh independent review. The 36-run timing matrix above predates those
corrections and is not promotion evidence for the current source. Muse review requests have
failed with provider HTTP 402; no third retry was made.

### M4 attempt-six and profiling follow-up

Added a deterministic flotation cascade that drops nodes 82 and 194 on attempt one, followed
by nodes 188, 190, 191 and 192 on attempts two through five. The test compares every captured
pass (raw and clipped surface, reachability, active set, mutable `phi`, depth, cover and dropped
nodes) to the frozen dense oracle in both dense and sparse geometry modes; the last sweep is
reached with no newly floating node in this fixture. A separate transition test exercises a
node first floating on the final attempt and asserts it is dropped, remains finite in `phi`, and
has depth and cover cleared. The cascade also asserts sparse traversal and accepted local
repairs. The updated focused attempt-six test and all 47 `plastic::tests` pass.

The profiler now separates first-pass trial count and elapsed time for trials that do and do not
float. The extractor requires all four counters for repair arms, sums them across bodies, and
checks that the trial total equals shape builds; regression coverage rejects partial legacy
records and inconsistent totals. The focused profile reducer tests pass 20/20 and the Rust
plastic tests pass 47/47. Current-source parity and profile attribution are recorded below;
timing, remaining adversarial-case audit, and fresh independent review remain before M4 can
close.

The interrupted affected-test run mapped 142 files and completed with 3,607 passing and three
water-lesson fingerprint failures. Both pinned source saves were subsequently recovered from B2.
The Earth lesson was regenerated from `earth-etopo2022-settled.bloom` (SHA-256
`52e4c0c473c6d2a6aaa421fa87677c2e476fb628d17ac68fb1e99ad74cb6377a`) and the made-up lesson
from `made-up-seed2095303944-d4-settled.bloom` (SHA-256
`53869a4234a09268a3b663dd8de05e624671b6b1f818da82475376636fdd39ae`). Each generated file was
then independently verified with `build_water_lesson.py --verify` against its same pinned save;
both reported `engine inputs match the committed fingerprint` and `reproduced`. The generated
changes update revision/content fingerprints and preparation dates; the scenario numbers were
reproduced. Commits `c82d851a` and `8da35b7a` contain the generated datasets. The focused
`test_glacier_rust.py` and `test_lesson_water.py` group passes 139/139.

The new whole-solver oracle uses a symmetric localized fixture, explicitly disables the audit
path, requires `repair_successes > 0`, and compares final geometry, rates, all four budgets and
saturation to the frozen reference. Its focused test passes, and the full release Rust suite
passes 98/98. M5 and M6 remain unimplemented; held-out optimization results remain reserved for
M6 after candidate freeze.

### M4 current committed-source parity and pass-zero profile

The CL/CLR/CLSR registered one-step parity matrix was refreshed on committed source
`a4dc73a4`, Rust source tree `1681d248…`, and extension `e62949c2…`. Each arm used identical
registered openings and controls. All ordered records and final world-step payloads matched
exactly: 550 calls for young and mature (100 kyr), 1,000 for historical seed-30 (250 kyr), and
1,201 for seed-30 Density-4 (250 kyr). The compact summary is
`m4-5d-current-source-parity.json`; the private run JSONs and their checksums are under the
task capture directory. These runs include elapsed diagnostics, but are correctness evidence
only.

Current-source first-pass profiles were collected for young CL and CLR with audit disabled.
Across 183 calls, both arms counted 10,740 floating and 3,815 nonfloating first-pass trials.
Body-summed nonfloating pass time was 173.96 ms for CL (45.6 μs/trial) and 206.00 ms for CLR
(54.0 μs/trial); floating-trial time was 5.616 s and 5.921 s, respectively. These sums include
per-body pass work and profiling instrumentation, so they attribute work but are not wall-time
savings. Exact run and log hashes are in `m4-5d-profile-summary.json`; private raw files are
covered by the neighboring `SHA256SUMS`.

### M4 current-source three-round whole-march timing

After the M4 repair and oracle corrections, a fresh timing-only matrix completed on the same
committed source and release extension as the parity evidence above: source `a4dc73a4`, Rust tree
`1681d248…`, extension `e62949c2…`. It contains three interleaved fresh-process rounds of CL,
CLR and CLSR for each of the four registered workloads (36 runs total). Every run had matching
controls and opening identity. The table reports median march wall/CPU seconds; paired speedup
is the median of the three same-round percentage changes, with positive meaning faster.

| Workload | CL wall / CPU, s | CLR wall / CPU, s | CLR paired speedup wall / CPU | CLSR wall / CPU, s | CLSR paired speedup wall / CPU |
|---|---:|---:|---:|---:|---:|
| Young Density-4, 100 kyr | 40.838 / 41.570 | 41.811 / 42.115 | −3.18% / −0.90% | 42.712 / 43.564 | −3.98% / −4.80% |
| Mature replacement, 100 kyr | 46.331 / 64.701 | 46.811 / 65.911 | −2.43% / −2.13% | 48.678 / 68.310 | −5.07% / −5.85% |
| Seed-30 historical, 250 kyr | 53.742 / 52.033 | 54.808 / 53.267 | −2.60% / −2.42% | 57.249 / 55.811 | −8.50% / −8.58% |
| Seed-30 Density-4, 250 kyr | 322.681 / 319.944 | 333.227 / 330.825 | −3.41% / −3.58% | 335.832 / 333.712 | −4.41% / −4.42% |

Neither treatment has a repeatable whole-march win over CL. One young CLR wall-time pair was
1.19% faster; its other two were slower. Load averages before runs ranged from 14.00 to 28.52,
so these are owner-authorized load-conditioned results, not evidence from an idle machine. The
35 available `/usr/bin/time -l` logs report zero swaps and maximum RSS from 0.87 to 1.37 GB; the
first young CL run has no resource log. Per-run records and controls are in
`m4-5d-current-source-timing-summary.json`; raw captures and the verified checksum list are in
the private `m4-5d-current-timing` capture directory. This timing result closes only the M4
whole-march measurement request; M4's remaining adversarial tests and review are still open.

### M4 review follow-up after the current-source matrix

Fresh Claude Opus and Codex Astra reviews on `c999063d` found that the randomized differential
test rebuilt its expected rates, so it could not independently catch a shared rate-input bug.
That test now compares directly to the frozen oracle's rate vectors and budget totals. The
attempt-six cascade also compares thickness, all rate vectors and all budgets. It uses a natural
13-node active chain with private inactive leaves. The frozen-reference drops are `[0,12]`,
`[1,11]`, `[2,10]`, `[3,9]`, `[4,8]`, `[5,7]`, then `[6]` on attempt six. A test-only
pre-flotation depth snapshot verifies node 6 is active and has positive ice immediately before
the final drop; post-pass depth and cover are zero. This covers the real final clearing branch in
both dense and sparse geometry modes without a forced flotation seam.

Pass-parent snapshots prove that nodes 1 and 2 initially depend on dropped node 0 and become
newly exposed margin seeds. A symmetric three-node region fixture proves that simultaneous drops
deduplicate a shared repair node. The fixed-seed randomized differential now counts and requires
at least one invalidated child to switch to a higher-cost surviving parent; for every captured
pass it also checks that each parent hop remains reachable and the chain is acyclic. The focused
release `plastic::tests` selection passes 48/48, including the natural attempt-six fixture.

Two proposed transitions are excluded by the accepted-graph invariant. In a symmetric graph
with finite positive edges and finite margin inputs, every surviving active neighbor of a dropped
node gains a finite half-edge margin seed because the drop sets its mutable `phi` to negative
infinity. A component that had no seed cannot contain a reachable node that later drops; its
surface remains at the bed with zero depth, so flotation cannot make that component gain or lose
its only seed. When symmetry or finiteness is unsupported, the implementation rejects local
repair and runs the current-state dense sweep; the asymmetric/NaN-wall fallback fixture compares
every pass to the oracle. The irregular fixture also verifies a permanently unseeded component
stays unreachable. This is the plan-v2 fallback disposition for seed-loss and unseeded-cycle
cases; M4 still needs fresh review on the fixes.

The profile extractor accepts historical repair profiles where all four newer first-pass
counters are absent, returns `first_pass: null` for those records, rejects partial counter sets,
and requires the `profiles` count used for current-source reconciliation. When all bodies provide
the counters, it also preserves per-body, largest-body, other-body and call-total first-pass
fields. The M4-era reducer suite passed 20/20; the M5 profile fields and reconciliation tests
bring it to 21/21. The M4 review fixes remove the test-only forcing seam, record pre-flotation
depth, and verify positive ice exists before the natural final-attempt clear. Codex's parent
assertion note is narrowed to reachable acyclic chains. The follow-up review then found
noncontiguous Rust body IDs were replaced by profile-row indices. The extractor now preserves
logged IDs, with a body-1/body-3 fixture proving largest-body attribution and per-body first-pass
timing survive skipped uniform bodies. The cascade asserts all six repair passes succeed without
full-sweep fallback. Its final volume is zero because all active chain nodes are cleared and the
private leaves remain inactive. Claude and Codex later approved the fixes at `ff09a65d`; Muse
review remains unavailable after repeated provider HTTP 402/429 failures.

## M5.1 speculative-probe captured-kernel parity

Added the temporary `CLE` selector for CL plus exact speculative probes. Using the existing
registered three-window captures, one correctness-only pass compared 24 captured `step_ice`
calls and the full ocean-mask sequence per workload. CL and CLE match exactly for the warmed
young opening, mature replacement, historical seed-30 and Density-4 seed-30. The compact result
is `m5-cle-kernel-parity.json`; raw run records and verified `SHA256SUMS` are in the private
issue-capture directory `m5-cle-kernel`. The current source-tree and extension
fingerprints are recorded in the manifest. The benchmark emitted elapsed values, but this single
pass is parity evidence only and is excluded from performance comparisons. The separate
whole-march W vs W+E timing gate is still pending.

### M5.1 speculative-probe profile attribution

Profile-only CL and CLE captures were collected from the same four registered workload
windows (24 calls each, one repeat, ten Rayon workers, audit off). These counters describe
where CLE spent speculative work; they are not timing comparisons and must not be read as
whole-march savings. CL recorded zero speculative operations. CLE recorded:

| Workload | Batches | Predictions | Consumed | Wasted | Speculative worker time, ms |
|---|---:|---:|---:|---:|---:|
| Young Density-4 | 11 | 18 | 11 | 7 | 255.1 |
| Mature replacement | 79 | 136 | 83 | 53 | 228.9 |
| Seed-30 historical | 11 | 21 | 11 | 10 | 188.3 |
| Seed-30 Density-4 | 44 | 52 | 44 | 8 | 760.3 |

All four used ten workers; cache and single-worker suppressions were zero in these captures.
The per-call profile summaries are `m5-CL-profile-summary.json` and
`m5-CLE-profile-summary.json`. Registered whole-march W vs W+E timing is still required
before judging the CPU cost against wall-time savings.

### M5.1 current-source whole-march W versus W+E

The refreshed CL/CLE timing-only matrix uses current source tree `4478e15c…` and release
extension `a3dc2f97…`. It contains three interleaved fresh-process pairs per registered
workload, ten Rayon workers, one whole march per process, profile and audit off, and matched
opening checksums and controls. The arm order was CL/CLE, CLE/CL, CL/CLE. Other simulations
were active throughout: pre-run one-minute load averaged from 8.53 to 22.07. All runs recorded
zero swaps; maximum RSS ranged from 0.845 to 1.507 GB. Treat these as owner-authorized,
load-conditioned diagnostics, not a clean-machine promotion gate.

| Workload and horizon | CL wall / CPU median, s | CLE wall / CPU median, s | Paired wall speedup, median (range) | Paired CPU speedup, median |
|---|---:|---:|---:|---:|
| Young Density-4, 100 kyr | 38.03 / 40.26 | 37.73 / 41.53 | +0.78% (−0.39% to +1.28%) | −2.49% |
| Mature replacement, 100 kyr | 43.37 / 63.02 | 42.97 / 62.87 | +0.94% (+0.42% to +2.24%) | +0.83% |
| Seed-30 historical, 250 kyr | 49.33 / 50.72 | 50.03 / 51.61 | −1.02% (−1.65% to −0.40%) | −1.76% |
| Seed-30 Density-4, 250 kyr | 301.94 / 304.97 | 300.52 / 319.35 | +0.47% (+0.15% to +0.57%) | −4.31% |

Positive speedup means CLE was faster. CLE was wall-faster in all pairs on mature and D4,
mixed on young, and slower in all historical pairs. The wall gains were small; CPU increased
on young and D4, especially D4. Given the changing high load and CPU amplification, this is
not sufficient to promote E. The compact run summary is
`m5-cle-current-whole-march-timing-summary.json`; private raw runs and resource logs have a
verified checksum list.

Current-source captured-kernel parity was also refreshed after the owner-qualified lookup
change. All 24 ordered `step_ice` digests and each workload's complete ocean-mask sequence
match between CL and CLE. See `m5-cle-current-source-parity.json`; timings from those parity
passes are excluded.

## M5.2 adaptive margin-band implementation in progress

`step_ice` now builds one durable owner-label and local-index lookup for all logical domains
before the per-body builds. `DomainBlock::fill` treats a neighbor as local only when its owner
matches the body being built; a node owned by an adjacent body remains a wall even though its
local index is present in the shared map. The two-body line-graph regression checks both local
indices and cross-owner wall edges. The builder now preserves the full logical CSR offsets,
complete node and ghost-receiver fields, and exact full-domain wall detection while deferring
edge payload writes (`neighbor`, edge length, neighbor bed and ocean flag) outside a finite
working extent. The payload vectors still use full logical CSR-sized allocations and are
zero-initialized at build time, so this version reduces edge gathering and later payload traffic,
not edge-array capacity or allocation/zeroing cost. Compact payload storage would require changing
the shared CSR indexing used by sweep, margin, integration, repair and oracle paths, and is not
claimed by this implementation. Repeated expansion requests at or below the guaranteed extent
now return without rescanning rows. A committed shape request expands all newly active rows before
geometry reads them;
speculative requests outside the materialized extent are suppressed. A `d_max` request and
local-repair execution force full materialization, while an envelope answer at `d_max` avoids
materialization. New Rust regressions compare expanded edges and whole-solver geometry/rates/
budgets with the fully gathered path, cover an exact expansion boundary and both full fallback
cases. Python Rust-dispatch checks exercise CLF and CLEF with a finite hint, including a
nonzero initial deferred-edge count.

This remains experimental and is not yet performance evidence. The focused band regression now
also checks bit-identical node and ghost-receiver fields, full logical degrees, exact `phi`
extrema and wall detection while rows are deferred. Repeated finite expansion requests no higher
than the guaranteed extent return immediately. Release Rust passed 107/107, the issue-1303
profile reducer and Rust-dispatch tests passed 34/34, Ruff and `quality_check.sh` passed, and
the extension was rebuilt from the current tree.

Current-source full-world one-step digest parity compares CL, CLE, CLF and CLEF on four inputs.
The three non-young inputs are the registered mature replacement, historical seed-30 and
Density-4 seed-30 workloads. The young parity input is the initial save, not the registered
warmed young opening, so it is supplemental and does not satisfy young workload parity. The
three registered-input comparisons against CL are identical, including ordered call records
and final world-step records (550, 1,000 and 1,201 calls respectively). The compact manifest
is `m5-ef-current-source-parity.json`; the 16 private raw files had verified checksums. The
Rust source-tree hash is `abbf7190…`, extension hash `7a8c9053…`, and pre-run load averages were
17.63–22.86. These are correctness-only runs; their elapsed times are excluded from speedup
claims. The earlier E timing matrix predates the new review fixes and remains stale.

M5's registered W+F and W+EF whole-march timing comparisons, the remaining band distance and
ownership edge matrix, and fresh independent review are still open.

The E path now speculates over hint walks and the next extent-bisection children. It preserves
the serial branch decisions, filters extent requests to the open shortfall interval, and only
allows nested work for a dominant plastic body when the Rayon pool has spare workers. Profiles
separate predicted builds, consumed values that later needed geometry rebuilds, discarded
values, and schedule/band/one-worker suppressions. `speculative_ns` is elapsed time around a
nested Rayon join and may include work-stealing time from other body tasks; it is not a
per-body CPU cost. The existing CLE timings predate these review fixes and cannot be used as
the final E scorecard.

## Final outcome — unsuccessful experiment

The owner ended the optimization effort before M5 timing and M6 completed. No optimization is
selected for production, no held-out run was made, and the experimental selector remains only in
this closed PR for reproducibility. The owner assessed the overall reduction at about 2%; the
available evidence does not establish that as a complete or repeatable whole-march result.

The refreshed CLF (F) evidence consists of one paired round for two registered workloads and
one supplemental young input. Positive percentages mean CLF used less time than CL:

| Workload | CL wall / CPU, s | CLF wall / CPU, s | Wall reduction | CPU reduction |
|---|---:|---:|---:|---:|
| Young initial save, 100 kyr (supplemental; not warmed registered opening) | 13.49 / 15.01 | 13.33 / 14.66 | +1.17% | +2.32% |
| Mature replacement, 100 kyr | 44.43 / 63.37 | 44.33 / 62.39 | +0.21% | +1.55% |
| Historical seed-30, 250 kyr | 57.04 / 52.90 | 56.32 / 53.16 | +1.27% | −0.49% |
| Seed-30 Density-4, 250 kyr | 341.98 / 335.96 | incomplete | incomplete | incomplete |

Across the two completed registered pairs, the simple sum of wall times is 0.81% lower and
process CPU is 0.62% lower for CLF. This is a partial descriptive calculation, not a registered
aggregate gate: the warmed young and D4 pairs are missing, only one of three rounds ran, and
the observed load averages were 15.8–23.6. The raw partial record is
`m5-ef-current-timing-partial.json`.

The separate CLEF samples were also incomplete and under the same high load. They are retained
in the partial JSON but do not support an interaction or production claim. M5 did not finish its
three-round matrix or the full distance/ownership case matrix. M6's all-six/ablation selection,
candidate freeze, held-out validation, cleanup and production verification were not run. M1–M4
had already shown mixed or negative march-level results in their recorded comparisons. Taken
together, the work did not demonstrate a reliable, broad speedup and is closed as unsuccessful.

### Review disposition and closure

The final published head received a Claude Opus 5.5 review (approve with notes) and a Codex
Astra 6.3 review (request changes). The branch is retained for audit and is not suitable to
merge. Codex identified unresolved blockers: stale water-lesson dataset fingerprints; use of
the wrong, unwarmed young opening for registered M5 evidence; an adaptive-band test that does
not use the solver's exact no-wall `d_max` and lacks a true saturated materialization case;
profile counters that overstate gathered edge payloads and undercount builder vector allocation
sites; and E speculation that does not include mass-balance bracket probes. The experimental
default also selects C, which is acceptable only because this PR is being closed without merge.
These issues were not corrected because the owner ended the optimization effort; they are
recorded here to prevent interpretation of the closed PR as production-ready or fully gated.

Claude's non-blocking notes also observed that refreshed E samples were roughly 8–11% slower in
completed cases, the young result is not registered-workload evidence, and `let _ = source;`
could be simplified. Muse could not complete review due provider quota/rate limits. The user's
approximately 2% overall reduction remains an owner assessment; the incomplete, contention-
conditioned evidence does not independently verify it.
