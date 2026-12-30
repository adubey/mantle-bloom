# Reusing lake catchment mappings

Reusing the last active lake mapping cut stepping time by **23.5% on the generated world** and **11.6% on Earth**. Both reductions exceeded the observed timing spread. Exact simulation data matched at every checkpoint after removing the collision prepass timer, and each world's MP4 files were byte-identical.

## Scorecard

| Metric | Control @ e11cd315 | Cache @ a5d68c2b | Δ | Relative range, control / cache | Gate / target | Status |
| --- | ---: | ---: | ---: | ---: | --- | --- |
| Generated stepping (s) | 47.27 | 36.18 | −23.5% | 0.43% / 0.11% | Reduction >5% and spread | PASS |
| Generated lake solves (s) | 23.23 | 12.53 | −46.1% | 0.67% / 0.62% | Lower | PASS |
| Generated mapping builds | 7701 | 106 | −98.6% | 0.00% / 0.00% | Lower | PASS |
| Generated recording (s) | 54.90 | 43.72 | −20.4% | 0.63% / 0.00% | Lower | PASS |
| Earth stepping (s) | 35.26 | 31.18 | −11.6% | 0.91% / 0.98% | Reduction >5% and spread | PASS |
| Earth lake solves (s) | 15.85 | 11.81 | −25.4% | 0.61% / 0.79% | Lower | PASS |
| Earth mapping builds | 3266 | 77 | −97.6% | 0.00% / 0.00% | Lower | PASS |
| Earth recording (s) | 40.21 | 36.15 | −10.1% | 0.90% / 1.07% | Lower | PASS |
| Distinct checkpoint mismatches | 0 | 0 | 0 | None | Zero | PASS |
| Differing frames | 0 | 0 | 0 | None | Zero | PASS |

Means cover two runs per version per world. The relative range is the difference between runs divided by their mean. The four generated steps saved 11.09 seconds and the two Earth steps saved 4.08 seconds. The measured time inside the mapping builder fell from 10.45 to 0.15 seconds and from 4.28 to 0.10 seconds respectively. These builder times exclude the new lookup cost, which is included in the overall step and lake times.

The [generated results](generated.json) and [Earth results](earth.json) contain the per-step timings, raw recording times and verification overhead. Both orders started after the compute check reported no competing runs. These timings describe short local recordings.

| Capture in execution order | Step time (s) | Peak backend RSS (GiB) | Timing use |
| --- | ---: | ---: | --- |
| generated-base1 | 51.11 | 1.95 | Excluded. A test worker started during the run. Kept for equality. |
| generated-base2 | 47.16 | 2.40 | First pair |
| generated-cache1 | 36.16 | 2.32 | First pair |
| generated-cache2 | 36.20 | 2.37 | Reverse pair |
| generated-base3 | 47.37 | 2.20 | Reverse pair |
| earth-base1 | 35.42 | 2.04 | First pair |
| earth-cache1 | 31.33 | 1.99 | First pair |
| earth-cache2 | 31.02 | 2.18 | Reverse pair |
| earth-base2 | 35.10 | 2.18 | Reverse pair |

All 28 recorded step checkpoints across the nine runs matched their respective reference states. The generated checkpoints contained 2,022–2,044 arrays each and Earth had 5,310–5,366. All 37 frames matched by position within each world, including initial frames. MP4 SHA-256 values were `21e68f730a01457cf57e598ef9d36351c5829584d90f147a2b4077da984e2008` (generated) and `7af3d2b9bcb021949e94c5a9c42d6a11e83435ebd84013a0c49a68d480ed4d7d` (Earth).

The stable-basin regression counted 34 builds across two solves on the control and two builds with the cache. The other new test compares fresh and cached ownership after reordering, merging and splitting. All 349 lake and hydrology tests passed, as did Ruff and the repository dead-code and duplicate-code checks.

## What changed

[The cache](../../backend/app/hydroclimate/lakes.py) lives inside one prognostic solve, with one fixed node-to-catchment index. It holds the most recent ordered tuple of active lake identities and the two maps derived from it. The lake forest keeps all those objects alive. A merge, split or reordering triggers a rebuild on the next lookup. The same ownership data can serve normal slices, the lumped remainder, surplus transfers and final silt accounting. Water depths, spill state and budgets are still computed on every pass. No cache enters the saved world.

## How to reproduce

Use the [recording harness](../../bin/debug/profile_combined.py) and [comparison script](../../bin/debug/compare_animation_exact.py) in this branch for both versions. On macOS with Chrome installed, build the bundle once using the command in the recording harness docstring. From this worktree, set `CAP` to a private capture directory, `TREE` to the absolute control or candidate checkout, `SAVE` to the appropriate input, `OUT` to a fresh subdirectory of `CAP` named as in the capture table and `FRAMES` to 5 for generated or 3 for Earth. Check the compute budget before each arm. The harness asserts that the loaded simulator comes from the selected checkout.

```sh
PYTHONHASHSEED=0 PROFILE_EXACT=1 PYTHONPATH="$TREE/backend" \
  "$TREE/backend/.venv/bin/python" bin/debug/profile_combined.py "$SAVE" "$OUT" "$FRAMES" 1 0
backend/.venv/bin/python bin/debug/compare_animation_exact.py "$CAP"/generated-*
backend/.venv/bin/python bin/debug/compare_animation_exact.py "$CAP"/earth-*
```

After each step timer stops, the profiler serializes an exact v5 save in memory. It hashes the sorted JSON manifest with only `collision_polarity_stats.prepass_seconds` set to zero, and separately hashes the list of array paths and SHA-256 digests of all raw NumPy members. This includes shapes, dtypes, packed columns and the statistics history. ZIP dates and compression metadata are outside the comparison. The verifier checks the save checksum, controls, step years, both digests and the array count at each checkpoint, and every decoded RGB frame at full resolution. Raw timings and videos stay outside the repository. The compact JSON records shared fingerprints once after checking all runs.

The benchmark covers the local animation API, browser recorder, WebGL drawing, PNG uploads and H.264 encoding. Scorecard recording times subtract the measured verification work and are approximate because the browser and server can overlap. Peak backend RSS includes the temporary in-memory exact saves. No hosted storage or network latency was simulated. Both short trajectories start at year zero. Different basin geometry, groundwater settings, simulation ages and lake slice sizes can change the speedup.

## Comparison plan, recorded before the runs

Starting at `e11cd315`, compare a detached main worktree with only the mapping optimization in another worktree. Design principle 2 favors sharing unchanged work. Principles 3 and 6 require keeping the same substeps, transitions, transfers and ledgers. No changes to climate, hydrology, controls or rendering are intended.

Use the two settled saves below at the original profiling cadence, reloading each input for each arm.

| Save | Seed | SHA-256 | 10,000-year steps |
| --- | ---: | --- | ---: |
| made-up-seed2095303944-d4-settled.bloom | 2095303944 | `53869a4234a09268a3b663dd8de05e624671b6b1f818da82475376636fdd39ae` | 4 |
| earth-etopo2022-settled.bloom | 1 | `52e4c0c473c6d2a6aaa421fa87677c2e476fb628d17ac68fb1e99ad74cb6377a` | 2 |

Run local tessellated Elevation & Biome recordings using Eckert IV, rivers, 2200 × 1222, one step per frame after the initial frame. Use diagnostic wind, the save's zero groundwater bypass, resolve mode, 50-year lake slices and 250-year glacier slices. Use the same release Rust build settings, Python hash seed 0, and browser bundle. No cProfile or per-body observer. Run serially on an otherwise idle machine, alternating control then cache and cache then control for each input.

Primary metric is the sum of the cancellable step wall times, including the first step and staging, excluding rendering and verification. Expect roughly 15–22% less time on generated and 8–12% less on Earth. Estimate 3–5% timing variability. Target a reduction over 5% on each world, beyond the larger observed relative range within an arm. If near noise, add a pair on the affected world. Record both runs and ranges. Secondary metrics include elapsed recording time, lake time, mapping rebuild counts and peak backend RSS.

Require identical exact-save state at **every** step with zero tolerance, excluding ZIP envelope timestamps and the collision prepass wall timer. Check the manifest and all array payloads including packed fields. Also compare decoded animation frames. Any simulation discrepancy fails acceptance regardless of timing. A differing recorded frame requires diagnosis.
