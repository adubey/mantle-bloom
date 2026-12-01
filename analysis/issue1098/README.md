# RFC 0022 G4: coupled stepped simulation and save compatibility (#1098)

This page gives the preregistered protocol for [RFC 0022](../../rfc/0022-annual-climate-wind-and-lfpm.md)
gate G4. It was committed before any G4 run and before the fresh seeds were drawn. Results will
be added below the protocol and will not change it. Any deviation will be recorded as a
dated amendment.

## Question

The G3b candidate passed as a static climate diagnostic. G4 asks whether coupling it into
`World.step` for 50 Myr gives plausible erosion, lake levels, RFC 0015 glacier
accumulation, RFC 0016 land-water balance (H2) and Köppen diversity. It also asks whether
the results depend on step length any more than the current model's do, and whether
old saves load and step with it.

Design principle at stake: Principle 3 (*model fast processes in aggregate over long
steps*). The candidate is a steady-state solve of each step's terrain. Its only memory
across steps is the one-step lag in vegetation recycling, so it should add no step-length
sensitivity of its own.

## Coupling prototype

The owner chose a flag-gated diagnostic prototype over waiting for Phases 1–3 (#1098,
2026-11-30), because the RFC lifecycle says gates come before implementation.

- `bin/debug/rfc0022_g4_coupled.py run --climate candidate` replaces
  `climate.compute_climate` inside its own process only. `backend/` is unchanged from
  `origin/main` (`8b25e11b`), so `--climate legacy` from the same tree is the `origin/main`
  control. Each run records its commit.
- The candidate is the frozen G3b parameter set
  ([`g3b-params.json`](../issue1093/g3b-params.json), SHA-256
  `004a455829580b284d2601343f092262edf796d4b2a132fc262697bf216708e5`), solved by the G3
  `WorldExperiment` (HEALPix nside 64 moisture, prolonged to nside 128, two solstices).
- The legacy pipeline still supplies grid sampling, the connectivity-aware ocean mask, lake
  depth, land temperature and ice-age cooling. The candidate supplies wind, ocean currents,
  current-advected SST, humidity and precipitation. Air temperature and display biomes are
  recomputed from these, using the same air-temperature branch as `compute_climate`.
  Where only the legacy mask marks a cell as ocean, it keeps the legacy SST. Each step
  records the area where the two masks disagree.
- **Ice-age cooling:** applied to both the candidate's land temperature and its SST baseline
  (RFC §1.1).
- **Vegetation recycling (H2):** each step uses the rain from the candidate's previous
  solve at an earlier world time. Repeated calls on the same world state don't advance the
  lag. The first call after start or load has no recycling.
- **Hydrology (H2):** surface water ownership is unchanged. `hydrology.py`, `lakes.py` and
  `LandWaterLedger` receive the candidate's `precipitation_mm` as they do today.
- **Other calls:** a `skip_moisture` call (CFD forcing only) or a grid other than density 1
  or 4 falls back to legacy. Every step records the number of fallbacks.

What this does not test: the Rust Phase 1/2 kernels, the Phase 4 removal of the CFD, the
H1 surface-flux seam, and runtime. Runtime isn't gated on this 6-core host (owner, G3).

## Runs

| Item | Setting |
|---|---|
| Seeds | Two fresh seeds, drawn after this commit with `secrets.randbelow(2**31 - 1) + 1`. A draw is rejected if it is a registered tuning seed, appears in any `analysis/issue1093/` file, or is one of the #1098 exposed seeds. All draws, including rejected ones, will be recorded. |
| Start | `rfc0022_g4_coupled.py generate --seed S`, a default `generate_world(S)` (climate density 4, diagnostic wind) saved as v5. Every arm for that seed loads this one file. |
| Arms | `legacy` (control) and `candidate`, each at 0.5 Myr and 2.0 Myr steps for 50 Myr: 8 runs. |
| Order | One heavy run at a time (`compute-budget`): compatibility pairs first, then each seed's 2.0 Myr arms, then its 0.5 Myr arms. |
| Recorded every step | Lake and lake-ice volume, lake count, glacier ice, the `IceLedger` terms and their closure, erosion `removed_m3`, `LandWaterLedger` terms and their residual, area-weighted precipitation (global, land, ocean, polar land), arid land fraction (< 250 mm/yr), land air temperature, Köppen land shares, the candidate's atmosphere ledger and solver tier, step runtime. |

Runner: [`bin/debug/run_1098_g4.sh`](../../bin/debug/run_1098_g4.sh). Scorer:
[`bin/debug/rfc0022_g4_score.py`](../../bin/debug/rfc0022_g4_score.py). Outputs go to
`~/mantle-bloom-captures/issue-1098/`, with a `SHA256SUMS`. Only the compact score JSON is
checked in.

## Criteria

**Windows:** "late" is 30–50 Myr, "first" is 0–10 Myr and "last" is 40–50 Myr. Each value
is the mean of per-step values over the window. Volumes booked per step (erosion, ice
accumulation) are divided by the step length in Myr, so rates can be compared across step
sizes.

G4 passes only if every check below passes on both seeds and every compatibility save
passes. A check is not evaluable (N/A) only where stated. N/A never counts as a pass or a
failure, and is reported.

### T: Step-length consistency (each seed)

For land precipitation, lake volume, glacier volume, erosion rate and the effective number
of Köppen classes, each arm's discrepancy is |late(0.5) − late(2.0)| / *s*. Here *s* is the
mean of the four late-window values (two arms × two step sizes) for that seed.

- **T1:** for each quantity, the candidate's discrepancy is at most the control's + 0.10.
  The control's discrepancy is the measured step-length sensitivity of the current model
  for the same seed.
- **T2 (no period-2 alternation from the recycling lag):** fails if, at either step size,
  the lag-1 autocorrelation of step-to-step change in candidate land precipitation is below
  −0.5 and also below the control's value − 0.1.

### P: Plausibility against the control (each seed and step size)

These are the RFC falsification checks. The thresholds are deliberately broad because they
target catastrophic failure, not calibration. G3 already established that the
candidate's land interiors are drier (#1097), so P1 checks the trend over time, not the
level.

- **P1, desert runaway:** the candidate's arid-land fraction rises from the first window to
  the last by at most the control's rise + 0.10. Its last-window land precipitation is
  also at least 0.5 × its first-window value.
- **P2, glacier starvation:** the candidate's late glacier volume and late ice-accumulation
  rate are each at least 0.25 × the control's. Volume is N/A when the control's is below
  1,000 km³.
- **P3, lake desiccation:** the candidate's late lake volume (N/A below 1,000 km³ in the
  control) and late lake count are each at least 0.25 × the control's.
- **P4, erosion:** the candidate's late erosion rate is 1/3 to 3 × the control's.
- **P5, Köppen diversity:** the candidate's late count of classes covering at least 1% of
  land is at least the control's − 3. Its effective number of classes,
  exp(Shannon entropy), is at least 0.6 × the control's.
- **P6, closure:** on every candidate step, the atmosphere ledger closes (below 1e-10, or
  1e-8 for S3), vapour and cloud stay non-negative, and the candidate climate runs with no
  grid fallback. Max land-water residual and max |ice closure| are each at most
  max(1e-9, 10 × the control's max).

### S: Save compatibility

Each save below is stepped 2 × 0.5 Myr twice: once with the candidate installed before
loading, so load-time climate rebuilds use it, and once with the legacy climate. It passes
if both arms complete the same steps from the same file, precipitation is finite and
positive, and P6 holds against the legacy pair.

| Save | Format | SHA-256 |
|---|---|---|
| `mantle-bloom-seed443034896-6200000y.mbworld` | v1 bare pickled `World` | `43ce1c41e23589eb3be2dc56ce644182bbaa382c7405b5151f5162ca137fb65d` |
| `mantle-bloom-seed374464662-132600000y.mbworld` | pickle envelope (v2–4) | `0f8c50c9788684c0ce28050e42a9eb1289f5092ba7fbe3a834c1809ce6a4279c` |
| `mantle-bloom-seed443034896-67400000y.bloom` | v5 | `519767a9e661f06b22188c3494d3c32aca22250b9137161f4a65b3b16be0ba69` |
| `seed910211954-225.1myr.bloom` | v5, mature | `c5b1f5d832e83e63f2a90a9f9f7bff03c885e831a0c6e585e22678a718168043` |

These saves only test loading and stepping. No climate result from them is scored.

## Expectations (before running)

- **Direction:** from the first step, the candidate should have less land precipitation and
  a larger arid fraction than the control (G3's interior dryness, #1097), so lake volume is
  likely lower. G3 put polar-land precipitation inside 20–250 mm/yr, so glacier
  accumulation should be of similar order. Erosion should be similar or lower.
- **Step length:** both arms re-solve climate each step from that step's terrain, so the
  candidate's step discrepancy should be close to the control's. The main risk is the
  recycling lag. It is bounded by ε ≤ 0.30 and is expected to be small.
- **Smoke test:** this ran on a save outside the scored set (seed 401507941, 0 y, two
  0.5 Myr steps), only to check the plumbing. Candidate land precipitation was 574 and
  545 mm/yr, with an arid fraction of 0.65. Atmosphere ledger ≤ 1e-14 (S1), land-water
  residual ≤ 1e-16 and ice closure ≤ 3e-12. A warm candidate solve took 0.6 s.
- **Cost:** about 45 s per 0.5 Myr step on this host, so the eight runs take several hours.

## Run record

### 2026-11-30: seeds drawn

After commit `675c6d32`, the first two draws were accepted with none rejected:
**1789257378** and **2095303944**.

## Amendments

### 2026-11-30: candidate solves on the consumers' ocean mask (before any scored run)

**Old:** the candidate used its own elevation-based ocean mask (elevation ≤ sea level),
as the G3 static probes did. A cell kept the legacy SST only where the connectivity-aware
mask alone called it ocean.

**New:** the candidate's target grid uses `compute_climate`'s connectivity-aware
`is_ocean`, the mask every consumer reads, as RFC Phase 3 specifies. HEALPix land and
ocean follow each pixel's area overlap with that mask. Sub-sea-level land therefore stays
land, and evaporates only where it holds lakes or rivers. Each step records the area of
such land (`sub_sea_level_land_fraction`), replacing the mask-disagreement figure.

**Why:** the first compatibility pairs showed the two masks disagreeing on 21% (v1 save)
and 18% (v5 67.4 Myr save) of the globe from the second step onwards. In every case it was
land in the consumers' mask but below sea level by elevation. The candidate treated that
land as open ocean, so land rain read 2,055–2,267 mm/yr, against 533–590 in the control. That
artefact belongs to the adapter, not the candidate.

**Effect where the masks agree:** a static check on two unstepped saves moved candidate
land rain by +5.2% (seed 401507941, 0 y: 563 → 593 mm/yr) and +0.2% (seed 443034896,
67.4 Myr). The parameters are unchanged. With the fix, the v5 save's second step gives
302 mm/yr land rain and an arid fraction of 0.71, against the control's 590 mm/yr and 0.52.

**Runs affected:** none of the scored runs had started. The candidate compatibility
outputs from the old adapter are kept for provenance (`superseded-elevation-mask/` in the
capture directory) and will be rerun. The legacy compatibility outputs are unaffected.
Repeating the legacy step on the v5 save reproduced every recorded metric exactly.

**Pre-existing, outside G4:** on `origin/main`, these old saves load at sea level 0 m,
then jump on their first step to +360 m (v1, 6.2 Myr) and +1,900 m (v5, 67.4 Myr). The
water budget stored in each save no longer fits the current ocean basins. The candidate
and control step from that same state, so the compatibility comparison still holds.

### 2026-11-30: ice closure divided by the step's throughput

This change was made after the compatibility results were seen, but before any scored
stepped run had produced output.

**Old (P6/S):** max |ice closure|, where the driver divides the `IceLedger` residual by the
closing ice volume, floored at 1 m³.

**New:** the same residual divided by the step's gross ice throughput, max(closing volume,
accumulation, surface melt, 1 m³). The limit is unchanged: max(1e-9, 10 × the control's
value on the same measure). The score JSON still reports the preregistered ratio, but it
no longer counts toward pass/fail.

**Why:** when every glacier melts in a step, the closing volume is 0 and round-off reads as
a large ratio. The candidate's first step on the v5 67.4 Myr save melted all its ice,
leaving a residual of 155 m³ against about 9 × 10¹⁷ m³ of surface melt that step
(2 × 10⁻¹⁵ by throughput). As preregistered, the ratio was 155, which fails that save. The
control shows the same artefact on the v1 save (17.3, also with no closing ice). That pair
passed only because its limit is set relative to the control.

**Compatibility under the amended measure:** every candidate run closes ice to
≤ 1.2 × 10⁻¹⁴ by throughput. Under the measure as preregistered, the v5 67.4 Myr save fails
S on this point alone.

## Result (2026-12-01): G4 fails as preregistered

All eight 50 Myr runs and all eight compatibility runs completed. None crashed, and none
fell back to the legacy climate. Score:
[`g4-score.json`](g4-score.json), produced by `rfc0022_g4_score.py` at `b7742207`. Start saves:
seed 1789257378 `928f4987ec98c6911879928b9ef3ff6e193bac71dce7c225321a85a97a56208b`, seed
2095303944 `4d7dd42dc78dd1cf9ce58976ae9b96d1e47b4e02a657e784535b3b3eee9b775b`. Every arm of a
seed loaded the same start save.

**Three checks fail; every other check passes.**

| Check | Seed, step | Candidate | Control | Threshold | Result |
|---|---|---|---|---|---|
| P2 ice accumulation (late, km³/Myr) | 2095303944, 0.5 Myr | 6.7 × 10⁸ | 4.4 × 10⁹ | ≥ 0.25× | **0.15×, fail** |
| P2 ice accumulation | 2095303944, 2.0 Myr | 1.0 × 10⁹ | 4.6 × 10⁹ | ≥ 0.25× | **0.22×, fail** |
| P5 Köppen classes ≥ 1% of land | 1789257378, 2.0 Myr | 12.2 | 15.6 | ≥ control − 3 | **fail by 0.4** |

### What passes

- **T, step-length consistency:** passes on both seeds for every quantity. The candidate's
  0.5-vs-2.0 Myr discrepancy is at or below the control's for 8 of 10 seed-quantity pairs,
  and within the +0.10 slack for the other two (lake volume +0.09, Köppen +0.03, both on
  seed 2095303944). No step-to-step alternation appears: the lag-1 autocorrelation of the
  candidate's land-rain change lies between −0.03 and +0.38.
- **P1, desert runaway:** passes. The candidate is drier from the start but doesn't trend
  drier. Its arid fraction changes by −0.003 to +0.036 from the first 10 Myr to the last.
- **P2, glacier stock:** passes at 0.35–0.43× the control.
- **P3, lakes:** passes. Volume is 0.44–0.73× the control and lake count 0.43–0.69×.
- **P4, erosion:** passes at 0.89–0.95× the control.
- **P5, effective Köppen classes:** passes everywhere (0.72–0.88× the control).
- **P6, closure:** passes. The atmosphere ledger is closed on every step. The land-water and
  ice ledgers are within limits.
- **S, save compatibility:** all four saves pass, but only under amendment 2. Under the
  ice-closure measure as preregistered, the v5 67.4 Myr save also fails.

### Why the candidate falls short

The failures share one cause: the candidate gives about half the control's land rain, and
far less over polar land (late window, 30–50 Myr):

| Seed, step | Land rain, candidate / control (mm/yr) | Polar-land rain | Arid land fraction |
|---|---|---|---|
| 1789257378, 0.5 | 250 / 512 | 84 / 350 | 0.79 / 0.60 |
| 1789257378, 2.0 | 275 / 462 | 81 / 342 | 0.79 / 0.62 |
| 2095303944, 0.5 | 242 / 431 | 35 / 235 | 0.83 / 0.63 |
| 2095303944, 2.0 | 240 / 419 | 35 / 227 | 0.83 / 0.63 |

Land air temperature differs by less than 0.2 °C, so the difference is in moisture, not
temperature. Seed 2095303944 is the colder world (land mean about −4 °C). There, the
candidate's polar land gets 35 mm/yr, inside G3's 20–250 mm/yr cohort range but about 1/7
of the control. Snowfall and therefore ice accumulation fall with it. The glacier stock
falls less (0.35–0.41×) because ablation falls too. The Köppen class shortfall is the same
dryness: arid classes cover the drier interiors and take share from humid ones. This
matches #1097's rainless interiors, now carried through 50 Myr.

The runs gave no sign of step-length artefacts or ledger leaks from the coupling. The
failures are in how much rain reaches land, which G3 accepted for the MVP but G4 measures
downstream.

**Runtime:** reported, not gated (this host). Total wall time per run was 15.3–17.3 min at
0.5 Myr and 10.5–12.2 min at 2.0 Myr. The candidate and its control took similar times.

## Owner decision (2026-12-01)

The project owner accepted this candidate for the MVP despite the three failures, judging
the same-world thresholds too strict for two seeds on worlds about 47–48% land. The
exceptions and their cause are recorded in the RFC revision note. The ocean/land rainfall
partition is followed up in #1107.
