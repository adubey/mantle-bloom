# RFC 0022 Phase 3 climate coupling (#1110)

The former moisture sweeps supplied precipitation through separate humidity,
orographic and convergence formulas. The seasonal climate solves the atmosphere as an
annual equilibrium (Principle 3) and accounts for evaporation, recycling and effective
rainfall through the atmosphere and remapping ledgers (Principle 6).

**Status:** The initial reproduction and local save inventory below are historical
snapshots. Later sections record the completed arithmetic fix, exact G4 parity, recovered
compatibility fixtures, and the remaining runtime-gate result. The approved converted v5
payload counts for the 132.6 Myr fixture. Final timing is recorded in
[`runtime-gate.json`](runtime-gate.json).

## Runtime gate comparison preregistration

Before timing, the primary metric is the median of seven warm `compute_climate` calls
at density 4 on the same unstepped G4 world (seed 1789257378, save SHA-256
`928f4987ec98c6911879928b9ef3ff6e193bac71dce7c225321a85a97a56208b`). Each arm gets
three warm-up calls, then seven measured calls; the save is loaded separately in each
worktree. Runs will be sequential, on the same host, without another local compute run.
The RFC 0022 absolute gate is strictly below `0.29765 s`. The same-host `origin/main`
median is a control for hardware scaling, not a replacement threshold. Record the
spread and peak RSS as supporting measures. Baseline commit: `2d7ba79a`; Phase 3
worktree head before this preregistration: `12f32800`.

## Reproduction

The branch is based on `161201473a7ec7b19bbbde80dc2214108d910989`. The frozen G4 archive
`issue1098-g4-runs-2026-12-01.tar.gz` has SHA-256
`c0810012e9c6ce2158791b38b801948678c035d025bbaffe5025fee6b2b0b908`.
The start saves and reference JSON pass the archive's internal SHA-256 manifest.
The runner log differs from its manifest entry.

| Start save | SHA-256 |
| --- | --- |
| `seed-1789257378-0y.bloom` | `928f4987ec98c6911879928b9ef3ff6e193bac71dce7c225321a85a97a56208b` |
| `seed-2095303944-0y.bloom` | `4d7dd42dc78dd1cf9ce58976ae9b96d1e47b4e02a657e784535b3b3eee9b775b` |

Run the production and prototype arms sequentially for each start save. The prototype
runs the frozen G3b parameters on this checkout, while the archived metrics were
produced at `b77422076125bc321c426d7921304e50a8e06676`.

```sh
backend/.venv/bin/python bin/debug/rfc0022_g4_coupled.py run <start-save> \
  --climate production --myr 1.5 --step-years 500000 --checkpoint-myr 0.5 \
  --out <production-output>
backend/.venv/bin/python bin/debug/rfc0022_g4_coupled.py run <start-save> \
  --climate candidate --myr 1.5 --step-years 500000 --checkpoint-myr 0.5 \
  --out <candidate-output>
```

## Same-state climate and runtime

On the unstepped density-4 start save for seed 1789257378, the peak annual rainfall
difference was `1.91e-10 mm/year`, the peak wind difference was `4.69e-13 m/s`, and the
SST and air temperature were identical. The overlap transpose uses the prototype's
accumulation order to preserve classifications at the 50% wet-coverage threshold.

Five alternating warm samples on the 10-core Apple Silicon host gave medians of
`499.3 ms` for production and `521.1 ms` for the G4 prototype. The production median
includes the entire `compute_climate` call. The prototype median wraps the full
`CandidateClimate` call, including its forcing-only climate snapshot. Production
exceeded the `297.65 ms` G0 reference-host ceiling on this host.

To repeat the comparison, load the start save, construct
`CandidateClimate(climate.compute_climate, params, pool)` with the G3b parameter file
and a four-worker thread pool, then warm both callables with the same world and grid
shape. Time five alternating calls with `time.perf_counter` without updating the
world or its climate cache.

## Stepped parity

### Initial reproduction before the arithmetic fix

Both same-checkout prototype replays reproduced the archived precipitation, lake and
glacier metrics. The table shows the production arm's maximum relative difference across
three 0.5 Myr steps. Rain compares global, land, ocean and polar-land means. Lake compares
liquid and frozen volume.

| Seed | Rain | Lake | Glacier | Atmosphere residual | Interface residual |
| --- | ---: | ---: | ---: | ---: | ---: |
| 1789257378 | `2.14e-2` | `9.95e-2` | `2.71e-2` | `2.26e-14` | `1.27e-16` |
| 2095303944 | `1.00e-3` | `2.02e-1` | `7.20e-2` | `1.62e-14` | `1.12e-16` |

In the initial reproduction, the `1e-6` stepped parity requirement failed. On seed 2095303944 at step one,
both arms begin without recycling, and their reported rainfall agrees to round-off.
Lake and glacier metrics diverge in that same step. The saved one-step lag therefore
cannot account for the first divergence. The atmosphere and interface residuals meet
the Phase 3 limits on all six steps.

### Same-state comparison during stepping

On the first two production steps of seed 2095303944, the prototype and production
fields were computed from the same plate state. Elevation, ocean classification, lake
depth, SST and air temperature agreed exactly. Annual rain differed by at most
`1.17e-10` and `8.00e-11 mm/year`, respectively. At step two the saved coarse-grid
lag input differed from the prototype's in-process lag by `1.10e-10 mm/year`.
Peak surface-wind differences were below `6.0e-13 m/s` on both steps.

The first failing stepped result had matching forcing to round-off and occurred before
recycling began. The same-state comparison used the seed 2095303944 start save with
`--climate paired-fields --myr 1 --step-years 500000 --checkpoint-myr 0.5`.

## Initial local save inventory before recovery

The checksum-matched mature v5 save `seed910211954-225.1myr.bloom`
(`c5b1f5d832e83e63f2a90a9f9f7bff03c885e831a0c6e585e22678a718168043`) completed
two production steps of 0.5 Myr with finite precipitation, atmospheric residual
below `7.70e-15` and interface residual below `1.99e-16`. Recycling activated on the
second step. The other three exact G4 compatibility saves were absent from the local
machine and B2 archive. The similarly named 67.4 and 132.6 Myr v5 saves have different
hashes.

All 144 focused tests passed across climate, seasonal moisture and persistence. They
cover default v5 save/load of the lag, same-time recomputation, old pickle loading,
seasonal moisture conservation, and the CFD forcing call. Ruff, the dead- and
duplicate-code checks, and RFC 0022's citation checks passed. The affected test mapper
selected 93 of 125 test files, so the broader suite is left to CI.

## First-step divergence trace

For seed 2095303944, the trace compared separate loads of the checksum-matched G4
start save under production and the frozen candidate, one 0.5 Myr step each. Neither
arm had lagged recycling. The trace compared inputs and outputs of each ice and
sea-level solve in call order and retained the original `1e-6` relative three-step
acceptance criterion for the final replays.

Run `bin/debug/rfc0022_phase3_water_trace.py <start-save> --out <trace-json>`
using the worktree Python.

In the original draft, peak sampled precipitation differed by `1.04e-10 mm/year`
and temperature was identical. The first glacier call initially differed by
`2.14e-11 m` of ice depth. Substep 17 was the first call above the trace threshold,
with `1.62e-6 m` of melt difference. The first sea-level difference above that
threshold came later, at re-solve 29. The closing glacier field differed by
`2.23e3 m` at its most affected node, before comparison of the closing lake
fields. The first 48 calls per stage are retained in the trace.

The fix matches the reference's arithmetic from seasonal thermal forcing through
pressure and condensation. The wind kernel still evaluates gradients and drag in
Rust. Production and G4 return identical wind, SST, rain and humidity arrays on the
unstepped seed 2095303944. Both starts subsequently passed all three 0.5 Myr steps
with exact rain, lake and glacier metric parity. The `1e-6` relative acceptance
criterion and atmosphere and interface limits of `1e-10` (S1) and `1e-12` were retained.

## Final three-step parity

After the arithmetic fix, production matched the archived G4 candidate at all six
checkpoints. The assessed precipitation means, liquid lake volume, lake ice volume,
lake count and glacier volume had zero relative difference on both starts. The
requested `1e-6` tolerance is unchanged.

| Seed | Steps of 0.5 Myr | Largest rain, lake or glacier relative difference | Peak atmosphere residual | Peak interface residual |
| --- | ---: | ---: | ---: | ---: |
| 1789257378 | 3 | 0 | `2.24e-14` | `1.31e-16` |
| 2095303944 | 3 | 0 | `1.56e-14` | `1.12e-16` |

The [compact run record](stepped-parity.json) gives the per-step results and the
input and commit hashes. The `skip_moisture` path retains the seasonal winds,
currents and temperatures while omitting SST projection, recycling and LFPM.
A regression test compares the two call paths on the same surface.

## Compatibility fixture recovery

Recovered the exact `mantle-bloom-seed443034896-67400000y.bloom` from the
losslessly recompressed copy recorded in the #808 legacy hash table. The original
used ZIP_STORED for every member, with the manifest timestamp retained as B2
`src_last_modified_millis` and the default ZIP timestamps on the array members.
Rebuilding that encoding matched both the recorded SHA-1 and the G4 SHA-256
`519767a9e661f06b22188c3494d3c32aca22250b9137161f4a65b3b16be0ba69`.

The recovered save loaded and advanced to 67.9 and 68.4 Myr. Global rainfall was
finite and positive on both steps, the maximum atmosphere residual was
`4.65e-15`, and the interface residual was zero. Both exact v5 fixtures have now
completed the load-and-step check.

The checksum-matched 6.2 Myr v1 pickle was recovered from B2 by its original
`mantle-bloom-seed443034896-6200000y.mbworld` name. Its SHA-256 matched
`43ce1c41e23589eb3be2dc56ce644182bbaa382c7405b5151f5162ca137fb65d`. It loaded on
the current branch and completed two 0.5 Myr production steps to 6.7 and 7.2 Myr.
Rainfall was finite and positive on both steps, peak land-water residual was
`3.57e-16`, peak ice closure was `4.49e-12`, and peak RSS was 1,066 MB.

The original 132.6 Myr envelope pickle is unavailable for a current-branch rerun.
The B2 object `mantle-bloom-seed374464662-132600000y.bloom` resolves to a converted
v5 payload whose metadata records the expected envelope hash. By user approval, the
current-branch production run on this converted payload counts for this fixture's
compatibility check. It advanced to 133.1 and 133.6 Myr with finite positive rainfall,
peak land-water residual `3.37e-16`, peak ice closure `2.69e-13`, and peak RSS of
1,024 MB. Its payload SHA-256 is
`a9eed5dae3b685c3ed0350a1035bf3adbc66afbe958b64e639139583da52801a`. The exact
envelope did complete two legacy and two candidate steps in the earlier #1098
workstream, as recorded in its run JSONs.

Compact outputs for the current production compatibility runs are retained privately.

## Final runtime-gate result

The preregistered same-host benchmark uses the checksum-matched density-4 seed
1789257378 start save, three warmups and seven `compute_climate` samples per arm.
`origin/main` (`2d7ba79a`) initially measured a `0.1924 s` median. Before the SST
projection optimization, the Phase 3 branch measured `0.4587 s`. Restricting
nearest-ocean fills to uncovered fine pixels whose parent moisture cell is ocean
reduced a provisional worktree median to `0.3049 s`. The exact pushed head
`47523fde` measured `0.3403 s` (range `0.3183–0.3618 s`, peak RSS 778 MB). Evaluating
moisture-grid heating once per HEALPix latitude ring is bit-for-bit identical to per-cell
evaluation and reduced the exact `cde8aec0` head to `0.29995 s` (range `0.28694–0.31884 s`,
peak RSS 778 MB). A subsequent same-host `origin/main` control measured `0.2122 s`, so
host timing varied from the initial control. The matched frozen G3b `CandidateClimate`
arm measured `0.5104 s` (range `0.4997–0.5759 s`, four workers), including the forcing-only
production snapshot. Production is faster than that candidate arm, but the optimized
exact-head median remains `2.30 ms` above the preregistered strict `<0.29765 s` gate. That
criterion has not been changed. On 2026-12-02 the project owner accepted the measured
`0.29995 s` median for the Gate 3 MVP as a documented exception; #1124 remains a
non-blocking follow-up for further runtime work. A serial two-season probe was slower
(`0.3422 s` median),
so the parallel solve remains in place. No other local compute runs were active for the
timed arms. Exact samples and hashes are in [`runtime-gate.json`](runtime-gate.json).

The affected suite passed 2,748 tests across 94 backend files before the exact ring
heating optimization; its climate file was rerun on the final code (89 passed). The
35 Rust tests, Ruff, dead-code and duplicate-code checks, and RFC citation check also
passed. One `astropy_healpix` runtime warning family remains non-failing. CI runs on the
pushed PR head.
