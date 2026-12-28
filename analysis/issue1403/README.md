# Parallel work inside a world step

Keep automatic worker selection by default and let users set a positive thread budget on every simulation entry point. A single worker took about 24% longer on both worlds. For speeding up one step, the best next experiment is a batch of independent lake components with four workers. The middle estimate is a 6–7% whole-step saving, with enough uncertainty to justify measuring the overhead before implementing a full solver.

## Scorecard

Times are seconds per 10,000 years, averaged over two full runs. Both arms use `2439bad0`. The target is a faster step, so positive changes below are slowdowns. Relative range is the difference between runs divided by their mean.

| Metric | Automatic | Requested | Δ | Range automatic / requested | Target | Status |
| --- | ---: | ---: | ---: | ---: | --- | --- |
| Generated, 1 worker | 8.94 | 11.04 | +23.5% | 2.6% / 5.0% | >5% faster beyond range | FAIL |
| Earth, 1 worker | 15.37 | 19.01 | +23.6% | 0.6% / 14.3% | >5% faster beyond range | FAIL |
| Generated, 4 workers | 8.94 | 9.32 | +4.2% | 2.6% / 0.8% | >5% faster beyond range | FAIL |
| Earth, 4 workers | 15.37 | 17.19 | +11.8% | 0.6% / 8.0% | >5% faster beyond range | FAIL |
| Different checkpoints, 1 + 4 | 0 | 0 of 24 | 0 | None | Zero | PASS |

The following are **full runs** of four generated steps or two Earth steps. [Measurements](profiles.json) include each step duration, total and phase tuples (wall, process CPU, calling-thread CPU in seconds, then call count for phases) and peak RSS. The automatic pair is `reference` and `auto2`. The extra generated `auto1` historical check took 35.11 s and peaked at 2.19 GiB.

| World | Workers | Wall s, first / second | Average cores | Max RSS GiB |
| --- | --- | ---: | ---: | ---: |
| Generated | Auto | 35.29 / 36.22 | 1.35 | 2.22 |
| Generated | 1 | 45.26 / 43.06 | 1.00 | 2.25 |
| Generated | 4 | 37.41 / 37.12 | 1.20 | 2.25 |
| Earth | Auto | 30.65 / 30.83 | 1.30 | 1.81 |
| Earth | 1 | 40.72 / 35.30 | 0.98 | 1.80 |
| Earth | 4 | 35.75 / 32.99 | 1.13 | 1.82 |

No other agent runs were listed before any timing arm. System load reached 10.2 with Spotlight indexing observed during the four-worker runs. In the two Earth four-worker runs, serial lakes alone accounted for 2.61 s of the 2.76 s spread. The automatic runs bracketed this activity. Cutting workers consistently cost time here, but the percentages mix scheduling and background load. Two repeats cannot establish an optimal count or a confidence interval.

### Where time went with automatic settings

Wall seconds and average cores are inclusive. Wind and moisture are inside climate. Spill ordering is inside lakes. Mean process/calling-thread CPU was 48.19/31.75 s on generated and 40.12/28.67 s on Earth.

| Phase | Generated s | Cores | Earth s | Cores |
| --- | ---: | ---: | ---: | ---: |
| Staged steps | 35.76 | 1.35 | 30.74 | 1.30 |
| Prognostic lakes | 12.50 | 1.00 | 11.56 | 1.00 |
| Spill order | 0.68 | 1.00 | 1.27 | 1.00 |
| Climate | 9.23 | 1.60 | 6.72 | 1.66 |
| Seasonal wind | 0.12 | 3.30 | 0.06 | 3.32 |
| Seasonal moisture | 1.04 | 1.85 | 0.43 | 1.96 |
| Ice | 2.28 | 1.89 | 0.96 | 2.15 |
| Coupled plates | 2.09 | 1.50 | 2.03 | 1.43 |

Climate is the largest alternative. One worker took 12.45 / 9.37 s, four took 9.79 / 7.21 s, and automatic took 9.23 / 6.72 s. Wind and moisture together account for just 3.3% / 1.6% of a step. Even doubling both saves only 1.6% / 0.8%. Doubling all ice work saves 3.2% / 1.6%. Look next at the remaining climate work if lakes stall. Older profiles [#147](../issue147/README.md), [#801](../issue801/README.md) and [#1041](../issue1041/README.md) use different inputs or step sizes.

## Lake dependencies and potential savings

All 24 generated and 12 Earth solves ran, six per step. The serial lake phase takes 35.0% and 37.6% of total time. Advancing individual bodies accounted for roughly 7.37 and 6.51 s in separate traces, or about 21% of either full run. The integration calls alone took 0.81 and 0.44 s. Even removing those calls entirely would only save about 2.3% and 1.4%.

| Trace | Generated | Earth |
| --- | ---: | ---: |
| Slices / passes / maximum passes in one slice | 847 / 4,289 / 12 | 234 / 1,753 / 9 |
| Active body visits / advances / flush advances | 951,161 / 213,837 / 25,978 | 1,609,579 / 229,504 / 14,888 |
| Working components per pass, median / p90 / maximum | 3 / 69 / 78 | 3 / 264 / 271 |
| Time per working component, median / p90 / p99 (µs) | 64 / 229 / 1,508 | 36 / 194 / 1,136 |
| Largest component share per pass, median / p90 | 49.7% / 100% | 50.8% / 100% |
| Longest forward chain, potential / delivered (edges) | 9 / 8 | 11 / 11 |
| Internal hops / forward deliveries | 99,819 / 76,216 | 107,205 / 97,668 |
| Potential cycles / maximum cycle size | 104,853 / 2 | 84,669 / 2 |
| Cost in components containing cycles | 68.3% | 46.6% |
| Deferred leaf entries after body loop / released from broken cycles | 7,792 / 0 | 2,436 / 6 |
| Held entries presented for rerouting / owner leaves deferred | 4,898 / 4,898 | 3,379 / 3,111 |
| Passes with changed membership / parent entries / exits | 82 / 127 / 103 | 65 / 137 / 113 |

| Bodies per component | Generated body visits | Generated cost | Earth body visits | Earth cost |
| --- | ---: | ---: | ---: | ---: |
| 1 | 11.8% | 7.5% | 15.2% | 11.8% |
| 2 | 15.6% | 15.0% | 8.4% | 8.4% |
| 3–4 | 19.7% | 18.9% | 13.4% | 13.8% |
| 5–8 | 23.3% | 27.1% | 22.4% | 21.5% |
| 9–16 | 10.3% | 11.8% | 12.5% | 14.1% |
| 17–32 | 0% | 0% | 6.6% | 5.4% |
| 33+ | 19.2% | 19.8% | 21.4% | 25.0% |

Half of all passes have at most three working components. The time-weighted results below show that wider passes still dominate the cost. A component with a cycle includes all of its feeders. Keeping that component internally serial still allows it to run concurrently with disconnected components. Skipping every component with a cycle would rule out 68% of the generated body time.

### Scheduling estimate

These are **estimates for a future lake change** on top of automatic settings elsewhere. No parallel lake implementation was timed. Hold work outside body calls fixed. Let B be summed body seconds and L the sum across passes of the busiest worker’s load in each pass. The optimistic saving is (B − L) divided by automatic step time. For a sensitivity test, count only half of B − L as movable, reserve the rest for ordered bookkeeping and serial dependencies, then charge 15 µs per working pass for dispatch and 1 µs per advance for packing and applying results. The low and high cases use 25% / 30 µs / 2 µs and 75% / 5 µs / 0.25 µs respectively. These costs are assumptions, not measurements or a confidence interval. One worker bypasses scheduling.

| Workers | Scheduled body s, generated / Earth | Optimistic whole-step saving | Middle estimate | Low to high, generated / Earth |
| --- | ---: | ---: | ---: | ---: |
| 1 | 7.37 / 6.51 | 0 / 0% | 0 / 0% | 0 / 0% |
| 2 | 3.77 / 3.31 | 10.1 / 10.4% | 4.3 / 4.4% | 1.0–7.3 / 0.9–7.6% |
| 4 | 2.05 / 1.76 | 14.9 / 15.5% | 6.7 / 6.9% | 2.2–11.0 / 2.2–11.4% |
| 8 | 1.75 / 0.99 | 15.7 / 18.0% | 7.1 / 8.1% | 2.4–11.6 / 2.8–13.3% |

At four workers the middle estimate saves 0.60 / 1.06 s per step. It clears the 5% bar and the automatic ranges, but the low case misses. With the middle overhead, the movable fraction must exceed 38.8% / 37.7% to save 5%. Recomputing components in Python or copying the grid per task could erase that margin. The pass-local schedule assumes equal cores and free knowledge of cost. Compiling a serial loop could remove enough Python work that threading adds very little. Measure against that serial native control too.

### Ranked follow-up

1. **Make the worker budget explicit first.** Offer a positive `--threads N` on launchers and profiling commands with precedence over a shared `MANTLE_BLOOM_THREADS` environment setting, then automatic sizing. Reject invalid explicit values, report requested and effective limits, and apply the choice before native initialization in desktop, server and offline entry points. Use one budget for concurrent simulation work, including overlapping worlds and nested libraries. Divide it between seasons or run them in sequence. Keep one step coordinator per trajectory. At one, use serial paths. Keep rendering's existing `MANTLE_BLOOM_RENDER_THREADS` separate and visible. This is an execution setting, outside the saved model. The profiler provides the per-process experiment today. The application has no unified option yet.
2. **Measure one batch of independent components with four workers.** First capture a representative wide pass and a sparse flush from each input. Replay their frozen inputs in a serial native harness, then with the same arithmetic and ordered outputs on a bounded Rayon pool. Include cycles inside each component. Measure packing, synchronization and ledger application. Fall back to serial on small passes. Avoid a task per lake. Continue to a full replay only if those measurements still imply >5% total benefit on both saves. Stop if only the small integration kernel can move, or if the benefit falls inside repeat spread or fails exactness.
3. **Profile remaining climate work next.** Preserve seasonal parallelism. Defer more wind workers, parallel stepping of consecutive states and changes to the temperature iteration.

For an exact design, freeze active ownership and ordered ranks for one pass. Check for overlapping mutable members or unmodelled cross-component access and fall back to serial. Run each component in its original relative order using private pending volumes, processed flags, cap states and disjoint cell outputs. Emit each source, loss, transfer, silt entry and outlet credit tagged by original body ordinal and intra-body sequence. Apply those entries globally in that order with unchanged per-cell reductions and scalar rounding. Never sum per-worker subtotals. Finish the pass before releasing held water, resolving ownership handoffs, checking merge/split transitions and recomputing ownership. Do not advance a new slice or temperature guess early. Join workers before commit or cancellation. Repeat at 1, 2, 4, 8 and automatic with exact checkpoints and decoded frames, plus targeted cases for shared outlets, deferred returns, ice caps, changing ownership and cancellation. Reject any difference.

## Reproduction

The two [mapping-cache inputs](../exploration-lake-mapping-cache/README.md) matched their published SHA-256 values. The generated world has 123,403 nodes, 23 plates and densities 4/4/1. Earth has 124,564 nodes, 66 plates and densities 4/4/2. Both start at year zero. The [profiler](../../bin/debug/profile_step_scaling.py) checks the inputs and controls and runs the same staged, cancellable step that animation uses. Each invocation starts a new process. The timing starts before the working copy and ends after commit. Loading, hashing, rendering and encoding are outside this interval. Peak process RSS includes verification.

The backend was detached main `2439bad0`, release build, Python 3.15.3 on 10-core Apple Silicon with 16 GB. It has #1395's mapping cache and #1401's Rust column wind projection. It rebuilds the spill order each pass and still calls the full surface loss routine for the convergence test. Neither of the last two shortcuts on `67192c96` is on this main. We kept all temperature guesses and all time slices.

Run from the investigation checkout. Set TREE to the detached checkout at that revision after setup and CAP to an empty private capture directory. The compute check should say RUN with no other runs before **each** invocation.

```sh
export PYTHONHASHSEED=0 PYTHONPATH="$TREE/backend"
generated="$(bin/b2_saves.py resolve made-up-seed2095303944-d4-settled.bloom)"
earth="$(bin/b2_saves.py resolve earth-etopo2022-settled.bloom)"
profile_world() {
  python3 bin/compute_budget.py check --run sim --gb 3 || return
  "$TREE/backend/.venv/bin/python" bin/debug/profile_step_scaling.py "$@"
}
profile_world generated "$generated" --out "$CAP/generated-auto.json"
profile_world generated "$generated" --threads 1 --out "$CAP/generated-one.json"
profile_world generated "$generated" --threads 4 --out "$CAP/generated-four.json"
profile_world generated "$generated" --components --out "$CAP/generated-trace.json"
```

Repeat with `earth "$earth"` and distinct output names. The timed order was generated then Earth at automatic, one and four workers followed by the reverse sequence, with the traces separate. [Current hashes](checkpoints.json) come from the first complete automatic reference per input. Use `--historical` to reproduce the older hash failure or `--reference FILE` to supply a fresh automatic profile. A mismatch writes the measurements then exits nonzero. The initial generated run compared only against historical hashes and did not retain new hashes. It is reported separately from the paired measurements.

The explicit setting is a diagnostic per-region limit. Before importing the application it sets Rayon and numeric library environment variables, caps climate's large SciPy queries and uses one moisture worker at one thread. Two solstices can use at most two workers. The native spatial index ignores Python's compatibility `workers` argument and uses Rayon. Application defaults stay untouched in the automatic process. Process CPU divided by elapsed time gives average busy cores. Calling-thread CPU excludes pool work. Neither quantity counts live threads.

## Verification and prior references

Both repeats of each explicit setting matched every same-revision automatic checkpoint (24 comparisons). The two automatic repeats and two separate component traces also matched (12 more comparisons). The [exact verifier](../../bin/debug/animation_exact.py) hashes the full manifest with only `collision_polarity_stats.prepass_seconds` zeroed, every named array payload and the count. ZIP metadata is outside that comparison. This covers water ledgers, spill state and packed arrays. Matching a baseline does not validate the underlying physics. Both arms logged existing glacier and lake cap warnings.

For separate end-to-end verification, automatic and one-worker recordings agreed on every step and all eight decoded RGB frames including initial frames across the two inputs. These recordings overlapped a test worker and contribute no timing data. Build once with the command in [profile_combined.py](../../bin/debug/profile_combined.py) on macOS with Chrome installed. Run the following for generated, then repeat for Earth with the matching name and save.

```sh
profile_world generated "$generated" --record --out "$CAP/generated-default"
profile_world generated "$generated" --record --threads 1 --out "$CAP/generated-one"
"$TREE/backend/.venv/bin/python" bin/debug/compare_animation_exact.py \
  "$CAP/generated-default" "$CAP/generated-one"
```

**Historical comparison failed.** On unmodified main both manifest and payload hashes differed from the older mapping-cache reference at all six steps. The archive member counts matched. [PR #1401](https://github.com/adubey/mantle-bloom/pull/1401) reports a small change in moisture values after replacing the column solver. Old frame hashes also differed, including the unstepped image. The display rainfall and biome shading code in `globe_mesh.py` changed under #1392. These are plausible contributors, without an isolated attribution. We retained the historical failure and used fresh same-revision automatic controls for all thread comparisons. No fields or tolerances were added to accommodate differences.

## How the lake trace works

The [observer](../../bin/debug/lake_components.py) reconstructs each active body's one possible receiver from that pass's ownership map. A terminal body or a directed cycle identifies a weakly connected component. It includes all feeders, including dry ones. Different outlets can still book to the same destination, so the components describe independent **calculations** given frozen ownership and separate outputs. The writes to shared state still need ordering.

Potential chain length counts forward edges in the existing order. Real chain length follows deliveries into unprocessed bodies' pending volumes. These are edges, so a chain of three deliveries involves four calls. A traversal through a previously capped receiver within a single call is a hop, not another scheduled call. Backward edges can defer or hold water. The counters distinguish ordinary deferred leaf entries at pass end, held entries released on ownership changes, and deferred owner leaves after surplus rerouting. Counts are visits, not unique geographic lakes. Parent arrivals and departures count topology changes before event deduplication.

Only bodies actually advanced carry cost. Each pass's nonempty components are sorted by summed nanoseconds inside the original body calls, then assigned largest first to the least loaded worker. Every pass has a barrier, including zero-duration flushes. Empty components cost zero. This optimistic schedule knows the costs in advance. Caller overhead, the graph walk, timers and instrumentation make traced wall time unsuitable as a production timing. A timer around volume integration measures the narrower kernel, including native calls. Per-call observer work inside a body can inflate its measured duration.

## Measurement plan for #1403

Profile unchanged main `2439bad0` on the two [mapping cache inputs and exact references](../exploration-lake-mapping-cache/README.md). Use generated seed 2095303944 for four steps and Earth seed 1 for two. Reload in a fresh process per run. Preserve saved densities, diagnostic wind, zero groundwater share, resolve modes, 50-year lake and 250-year glacier slices, 10 kyr steps, hash seed zero and release Rust. Time the cancellable step including staging, excluding rendering and exact verification. Report process and caller CPU, elapsed time and peak RSS. Require zero checkpoint differences in canonical manifest except the prepass timer and in all array payloads including budgets and routing. Check decoded RGB separately.

Expect 8–10 and 14–17 seconds per step respectively, with about 3–5% variation and about one third in lakes. Compare automatic settings to requested 1 and 4 workers per parallel region in forward then reverse order, one run at a time. Expect one worker to cost at least 10% over automatic, four to be within 10%. Differences within the larger relative range are inconclusive. No model changes.

In a separate instrumented replay per save, build the potential receiver graph per pass, count real transfers, cycles, deferrals and active-set changes, and schedule connected components by measured body time at 1, 2, 4 and 8 workers. Expect components small enough for at least 2× scaling of body work at four workers before overhead. Estimate sensitivity to ordered serial bookkeeping, dispatch and data movement. Recommend a bounded performance experiment only if a plausible scenario saves over 5% of total step time on both inputs beyond measured spread. Preserve pass boundaries and exact accounting regardless of speed.
