# Glacier ledger closure on long steps

[Issue #852](https://github.com/adubey/mantle-bloom/issues/852) describes a real
conservation error in the original D2 hold. [PR #1000](https://github.com/adubey/mantle-bloom/pull/1000)
changed the accounting in [d80b8abb](https://github.com/adubey/mantle-bloom/commit/d80b8abb2f57fc965b67ab86a4419fc62d903e9c).
On `a6e19703`, all six production steps at 100 kyr and both forced holds passed
the [preregistered](https://github.com/adubey/mantle-bloom/issues/852#issuecomment-8169894107)
0.1% limits. A direct test exposed a different problem. When a window gained
ice but lost none, the hold dropped the projected accumulation while still
counting its snowfall as retained.

## Fix and verification against `dfdaf965`

Under [the amended plan](https://github.com/adubey/mantle-bloom/issues/852#issuecomment-8173941309),
the march checks the selected window before it freezes the ice depth. If
snow accumulates without a loss to balance it, the ice keeps moving. The
same check protects bed-budget jumps and rejects nonfinite loss scaling.
Bare snowmelt stays separate. Small positive losses can still receive a
large finite multiplier, particularly at the first melt after a refusal.
The march log records `refused_holds` and the multiplier for a hold that
ends the march (`final_hold_loss_factor`). This multiplier excludes experimental
bed-budget jumps, even if a jump fills the remaining time. Changing that policy
would require an accuracy criterion beyond the conservation check here.

The direct test now rejects the 10 m³ ice / 9.17 m³ water projection before
either account changes. In a cold 12-node world with matched precipitation,
the old code held 2,500, 2,000 or 750 years depending on the stop condition.
The fix advances all eleven 250-year intervals. Retained water matches
the water equivalent of ice accumulation within 1e-10 relative, and the
land-water and glacier-meltwater accounts close to that tolerance. Over
100 kyr with lighter snowfall, limits of 1 and 40 produce exactly the same
depth, ice ledger, frozen precipitation and solve count as Exhaust. Both
Resolve and Max can cost as much as a full march on a persistently cold
sheet. The solver warns when it continues past the user limit in Max.

The two production comparisons below each start from the warmed bytes
identified in [results.json](results.json). Run the current driver with the
`parity` arm once per opening in each worktree, using its own interpreter
and backend. Compare `depth` and `areas` in the two `parity.npz` files by
bytes and compare `ledger`, `frozen`, `sea_m` and `substeps` in the corresponding
`parity.json` steps by value. All matched exactly. Neither world requested
an unsafe hold. The [paired records](parity.json) include SHA-256 hashes
of the depth and area bytes. To reproduce them, put each arm's captures
under `fix/{baseline,candidate}/{997,910}/` and run
`backend/.venv/bin/python bin/debug/score_852_ice.py "$out/fix" --parity`.
These comparisons check for unintended changes elsewhere.
The synthetic tests above exercise the fix.

| Seed | Substeps in both | Held years in both | Ice residual in both (m³) | Time (s), main → fix | Peak RSS (GB), main → fix |
|---|---:|---:|---:|---:|---:|
| 997271774 | 228 | 0 | +1,536 | 34.77 → 35.09 | 1.53 → 1.59 |
| 910211954 | 213 | 0 | −2,592 | 35.71 → 37.18 | 1.85 → 1.30 |

Times are single samples from the repeat after review. The driver checked
every element of the ice depth, release, surface melt, bare melt and calving
fields in these four runs. The rest of this report and the checked-in
`results.json` describe the earlier investigation on `a6e19703`, before this fix.

## Pre-fix results at 100 kyr

Both presets use the same corrected hold. No standard 100 kyr step held time,
so a comparison of presets alone would have missed the accounting path.
Each scorecard row compares the first step from identical warmed bytes.
Fractions are absolute residuals divided by the named quantity.

| Metric | Control (d2 @ a6e19703) | Experiment (production @ a6e19703) | Δ | Variability / Noise | Gate / Target | Status |
|---|---:|---:|---:|---|---|---|
| 997271774, residual / closing ice | 2.62e-15 | 4.51e-15 | +1.89e-15 | rounding scale | <0.001 each | PASS |
| 997271774, residual / accumulation | 1.87e-16 | 2.50e-16 | +6.3e-17 | rounding scale | <0.001 each | PASS |
| 910211954, residual / closing ice | 2.45e-14 | 5.50e-14 | +3.06e-14 | rounding scale | <0.001 each | PASS |
| 910211954, residual / accumulation | 1.79e-16 | 3.97e-16 | +2.18e-16 | rounding scale | <0.001 each | PASS |

The maximum production errors across three steps were 2.03e-14 of closing ice
and 8.54e-16 of accumulation on 997271774, and 6.24e-14 and 3.97e-16 on
910211954. Maximum absolute errors were 12,544 and 2,592 m³ of ice. The three
steps took 190.53 and 93.78 seconds respectively. This bounds the observed
steps only. The original sweep covered 200 per save.

### All schedules

All 20 measured world steps and the 20 daily warm-ups passed both limits.
Only the two forced caps invoked the hold. The pair or trend diagnostic
reported settlement once on 997 production and once on 910 d2 without
stopping either march. We observed no natural zero-loss holds, so the
direct failure below establishes a reachable function branch with synthetic
inputs only. It does not estimate how often a world can enter it.

The table gives maxima per schedule. Each ratio uses the absolute residual.
Time is total stepping time in seconds for the row. Peak RSS is in decimal GB.
See [per-step records](results.json) for the individual values and controls.

| Seed prefix | Schedule | Passed | / closing | / accumulation | Time (s) | Peak (GB) |
|---|---|---:|---:|---:|---:|---:|
| 997 | daily warm-up | 10/10 | 3.59e-16 | 4.48e-11 | 55.25 | 1.41 |
| 997 | 1 yr | 1/1 | 1.18e-16 | 3.22e-14 | 10.75 | 1.17 |
| 997 | 100 yr | 1/1 | 1.24e-16 | 3.19e-16 | 10.89 | 1.21 |
| 997 | 250 yr | 1/1 | 3.36e-16 | 3.68e-16 | 10.65 | 1.53 |
| 997 | 100 kyr | 3/3 | 2.03e-14 | 8.54e-16 | 190.53 | 1.19 |
| 997 | 100 kyr d2 | 1/1 | 2.62e-15 | 1.87e-16 | 95.71 | 1.27 |
| 997 | 100 kyr forced | 1/1 | 2.01e-14 | 5.59e-17 | 12.02 | 1.05 |
| 997 | 250 kyr | 1/1 | 2.24e-14 | 5.86e-16 | 79.75 | 1.55 |
| 997 | 1 Myr | 1/1 | 2.27e-13 | 9.08e-16 | 215.32 | 1.52 |
| 910 | daily warm-up | 10/10 | 2.16e-16 | 8.46e-11 | 74.45 | 1.87 |
| 910 | 1 yr | 1/1 | 0 | 0 | 13.44 | 1.69 |
| 910 | 100 yr | 1/1 | 5.24e-16 | 1.95e-15 | 12.98 | 1.29 |
| 910 | 250 yr | 1/1 | 5.61e-16 | 7.82e-16 | 12.62 | 1.29 |
| 910 | 100 kyr | 3/3 | 6.24e-14 | 3.97e-16 | 93.78 | 1.87 |
| 910 | 100 kyr d2 | 1/1 | 2.45e-14 | 1.79e-16 | 65.52 | 1.31 |
| 910 | 100 kyr forced | 1/1 | 2.72e-14 | 9.57e-17 | 22.49 | 1.56 |
| 910 | 250 kyr | 1/1 | 2.36e-13 | 6.36e-16 | 46.27 | 1.65 |
| 910 | 1 Myr | 1/1 | 2.81e-13 | 2.05e-16 | 131.09 | 1.80 |

The recorded ledger values and field minima were finite and nonnegative.
These historical captures did not check each element before reducing the
arrays. A finite minimum can hide an infinity or a NaN in another field.
The updated driver rejects invalid elements before reducing the depth,
release, melt and calving fields, including the held flows. The
`fields_checked` flag distinguishes the new captures. Area-integrated
depth matched closing ice within 3.60e-16 relative. Daily accumulation is a
small denominator, which pushed the daily ratio above the forecast despite
at most 16 m³ absolute error. No result approached the replication threshold.
The 910 one-million-year run overlapped another simulation.

### Field sensitivity

| Quantity at first 100 kyr step | 997271774 d2 | 997271774 production | 910211954 d2 | 910211954 production |
|---|---:|---:|---:|---:|
| Closing ice (million km³) | 512.20 | 340.29 | 47.75 | 47.11 |
| Change from d2 | — | −33.56% | — | −1.34% |
| Area-weighted absolute depth difference / d2 volume | — | 38.56% | — | 9.93% |
| Sea level (m) | −506.62 | −482.44 | −778.97 | −777.58 |
| Elapsed (s) | 95.71 | 38.27 | 65.52 | 36.83 |
| Substeps | 400 | 228 | 400 | 213 |
| Held years | 0 | 0 | 0 | 0 |

Both presets grew a large sheet from 5.47 million km³ on 997271774. Production
reached 594.86 and 618.34 million km³ on steps two and three. Its first-step
sea level was 24.18 m above d2's, compared with 1.39 m on 910211954.
The positions and areas of all nodes matched within each pair. Of the
area-weighted absolute difference in depth, **98.75%** on 997271774 was over
cells both hydrology snapshots classify as ocean, compared with 4.49% on
910211954. The first map shows the largest contiguous divergence in the
northern ocean. The mask alone does not establish whether that ice floats.
The [marine ice investigation](https://github.com/adubey/mantle-bloom/issues/1441)
tracks this sensitivity separately.
Neither run held time, so the hold cannot explain this difference. Several
solver options differ between presets and the comparison does not identify
which caused it. Timings are single samples on a shared host.

### Held intervals and the zero-loss case

The forced cap stopped both marches after one 250 yr interval, leaving 99,750 yr.
The last bed cuts were 11.83 and 21.34 m, far over the 0.01 m settlement limit.
This exercises accounting under a deliberately unsettled hold.

| Seed | Projected accumulation (m³ ice) | Projected losses (m³ ice) | Booked losses (m³ ice) | Residual before → after hold (m³) | Final residual / closing | Final residual / accumulation |
|---|---:|---:|---:|---:|---:|---:|
| 997271774 | 1.625e18 | 2.003e18 | 1.625e18 | 0 → −80 | 2.01e-14 | 5.59e-17 |
| 910211954 | 6.129e18 | 2.676e19 | 6.129e18 | −40 → −652 | 2.72e-14 | 9.57e-17 |

Held release, calving, surface melt and bare snowmelt agreed with their
respective ledger movements within 2.09e-16 relative. In both forced holds,
the projection of retained precipitation already differed from the water
equivalent of projected accumulation (−6.215e16 and +4.594e16 m³ of water).
The hold added zero discrepancy. The [retention diagnostic](../../backend/rust/src/ice_step.rs#L1151-L1166)
uses the supplied snowfall partition, while [ice accumulation](../../backend/rust/src/climate.rs#L204-L222)
recomputes the snow fraction at the trial surface temperature. The difference
between those quantities alone does not identify a loss due to the hold.

| Matched 250 yr input, held for 2,500 yr | Projected → booked accumulation (m³ ice) | Retained water (m³) | Water mismatch (m³) | Ice residual (m³) | Source check |
|---|---:|---:|---:|---:|---|
| 1 m³ accumulation, zero loss | 10 → 0 | 9.17 | 9.17 | 0 | FAIL |
| 1 m³ accumulation, 2 m³ melt | 10 → 10 | 9.17 | 0 | 0 | PASS |
| No accumulation or loss | 0 → 0 | 0 | 0 | 0 | PASS |

The direct test isolates the branch by matching snowfall to the input ice by
mass. In the first row the two accounts disagree by the entire projected
input. A zero ice residual cannot detect it.

## How the error grew

The [old hold](https://github.com/adubey/mantle-bloom/blob/631fa83e403c19a17ab25e36d567d56f42e12ba3/backend/app/hydroclimate/hydrology.py#L2024-L2061)
extended the last window's accumulation and losses over the remaining years.
The [closing ice](https://github.com/adubey/mantle-bloom/blob/631fa83e403c19a17ab25e36d567d56f42e12ba3/backend/app/hydroclimate/hydrology.py#L2403-L2410)
stayed at the last solved depth. The clamp prevented negative inventory but
allowed a mismatch with that fixed volume. For a window of duration W and a hold
of H years, before any clamp, the hold added this signed residual in m³ of ice.

    R_hold = (H / W) × (window accumulation − window losses)

Losses include surface and basal melt, calving, overflow and ice shed at the depth
guard. Bare-ground snowmelt never entered the ice. If solved intervals conserve
ice, the parenthesized term is the change in ice volume across the window.
Small changes between consecutive pair means do not require this change to be zero.
This violates [principle 6](../../docs/design-principles.md#6-account-for-material-through-every-process).

For the [two one-step D2 examples](../issue811/README.md#ice-with-the-d2-march-trend-adapt-pr-839-preset),
six 250-year substeps give W = 1,500 years. The reported holds of 87,000 and
241,500 years multiply window drift by 58 and 161. The reported residual
magnitudes of 910,545 and 3,189,356 km³ imply about 15,699 and 19,810 km³ of
window drift if the clamp was inactive. These are inferences from the published
totals. The compact data do not include the raw six-substep windows.

## What changed

The [pre-fix hold](https://github.com/adubey/mantle-bloom/blob/a6e1970341a531a999729157b77635303e7490d2/backend/app/hydroclimate/hydrology.py#L1630-L1675)
multiplies the five held loss terms and corresponding release fields by
held accumulation divided by held loss when loss is positive. This makes the
net held change zero to rounding. Bare-ground snowmelt scales with time alone.
Changing only those flows leaves the held ice depth unchanged, though downstream
routing can respond to changed meltwater.

The [default stop mode](../../backend/app/world.py#L682) is `resolve`.
It could [stop on settlement](https://github.com/adubey/mantle-bloom/blob/a6e1970341a531a999729157b77635303e7490d2/backend/app/hydroclimate/hydrology.py#L1590-L1604)
when the maximum bed cut in the last interval is at most 0.01 m. The user cap
in `max` could also trigger a hold. Check `held_years` directly.

## Evidence and proposed gate

The [original sweep](../issue811/ice-trend-adapt.json) used diagnostic wind,
ice ages off, ten daily warm-up steps and `trend-adapt`. These are historical
counts exceeding 0.1% of closing ice.

| Seed and opening age | 250 yr | 100 kyr | 250 kyr | 1 Myr |
| --- | ---: | ---: | ---: | ---: |
| 997271774 at 87.4 Myr | 0/200 | 183/200 | 75/80 | 19/20 |
| 910211954 at 220.2 Myr | 0/200 | 137/200 | 75/80 | 19/20 |

The [later benchmark](../issue1263/final_summary.json) recorded a residual of
7.18 × 10⁻¹⁶ of accumulation for the current default preset `approx-pred-tight`
on seed 997271774 at 250 kyr. It held zero years. Two experimental
`approx-combined-v2` runs did hold time on other worlds (30,000 years on
`gen30-250k` and 2,459 years on `s649`). Their maximum residuals were
2.80 × 10⁻¹⁶ and 6.26 × 10⁻¹⁶ of accumulation. These runs do not cover the
requested pair of 100 kyr reference cases.

For #852 I recommend requiring **both ratios below 0.001 on every step**
where both denominators are positive. Report the absolute residual in m³ too.
The [sweep](../../bin/debug/replay_timescale_sweep.py#L147) divides by closing
ice, which exposes large inventory errors on long steps. The
[cost probe](../../bin/debug/probe_822_march_cost.py#L123) divides by accumulation,
the quantity called throughput in #852. For a zero denominator, report that
ratio as undefined and require absolute closure within floating-point summation
error relative to the total unsigned ledger terms. Keep the RFC's ensemble
average separate from this proposed per-step criterion.

## Local checks at a6e19703

All 76 selected tests passed. The world tests emitted one HEALPix neighbour
warning. The direct hold test checks 2,500 held years, 10 m³ of held ice release
and 50 m³ of bare snowmelt. The world tests include a 100 kyr step with a
positive held duration using an experimental bed-budget jump.

```sh
export PYTHONPATH=backend
backend/.venv/bin/python -m pytest -n 0 -q backend/unit_tests/test_hydrology_world.py \
  -k 'march or glacier_step_years or settle_presets or approx_presets or bed_budget_jump'
backend/.venv/bin/python -m pytest -n 0 -q backend/unit_tests/test_hydrology.py::test_hold_remainder_closes_ice_stock_and_preserves_bare_snowmelt
backend/.venv/bin/python -m pytest -n 0 -q backend/unit_tests/test_ice_sheet.py
```

## Verification preregistration for #852

I will test the existing hold accounting on `a6e1970341a531a999729157b77635303e7490d2`. No model change. The old hold extrapolated net growth or loss while keeping the closing stock fixed. [PR #1000](https://github.com/adubey/mantle-bloom/pull/1000) rescaled losses to balance accumulation, but the zero-loss branch can drop accumulation while still booking retained snow.

| Opening save | Converted .bloom SHA-256 |
| --- | --- |
| 997271774 at 87.4 Myr | `07971ee25cdbc364cd887ea8f4fffc69ceed49b1933d09ea38e3864ea95328b8` |
| 910211954 at 220.2 Myr | `8a51374c6b95335db7642be356b064d8237b2262909c3b4771fffa5cb8de43ed` |

**Schedule.** Use diagnostic wind, ice ages off, glacier march on, 250 yr base interval, default resolve mode and original save resolution. Warm each save for ten daily steps as in #811, then restart each arm from the same exact warmed bytes. Run serially with a memory check before each arm.

- Measure three consecutive 100 kyr production steps (`approx-pred-tight`) on each save. Compare the first against one fixed-interval `d2` step on detached main. Report closing ice, area-weighted absolute depth difference divided by reference ice volume, sea level, held years, elapsed time and peak RSS. Both presets contain the accounting fix. This comparison measures preset sensitivity.
- From each warmed opening, take one independent production step at 1, 100, 250, 250,000 and 1,000,000 yr. Also force an early hold with max mode and one substep at 100 kyr on each save, separately from normal operation. This is a bounded verification, not a rerun of the 200-step sweep.
- Instrument each hold without changing results. Record projected and booked accumulation and losses, residual before and after, held time and retained precipitation. Count every positive-accumulation, zero-loss window, including during warm-up. Distinguish a settled diagnostic from a hold.

**Primary gate.** On every measured step, require absolute ice residual below 0.001 of both closing ice and accumulation (the #822 denominator). For a zero denominator, require absolute error ≤ 1e-10 times the sum of unsigned ledger volumes, floored at 1 m³. Report maxima and counts separately by save and schedule. Check the physical closing volume against area-integrated depth, check held liquid release and calving against ledger losses, and flag any negative or nonfinite stocks or fluxes. Expect errors around 1e-15 to 1e-11 relative on positive-stock steps versus historical 100 kyr failures on 183/200 and 137/200 steps. Expect no holds at ≤250 yr. Preset field differences and timing are descriptive. There is no estimated timing spread. If closure is within a factor of two of its limit, repeat the affected comparison from the identical opening to bound numerical variability.

**Separate conservation check (principle 6).** Expect zero or rare natural zero-loss holds. Independently feed the actual hold function one 250 yr interval with 1 m³ ice accumulation, no losses, and its mass-equivalent retained snowfall, then hold 2,500 yr. Predict 10 m³ ice equivalent of retained snowfall omitted from held accumulation even though the ice residual is zero. Use a positive-loss control and a zero-input control. Flag a cross-account mismatch above 1e-10 of the larger water volume, floored at 1 m³, for these matched inputs. On real windows distinguish raw precipitation partition differences from the extra mismatch caused by dropping projected accumulation. Report edge-case failures separately from the stock gate, including null results.

## Reproduction and scope

The [published plan](https://github.com/adubey/mantle-bloom/issues/852#issuecomment-8169894107)
and the local preregistration preceded the experiments. The two
interpreters used separate backend-only setups at `a6e19703` with the same
model source. The d2 control used a detached baseline. The
[driver](../../bin/debug/verify_852_ice.py) adds observers outside the model
and saves the exact warmed opening once per seed. Each measured arm loads
that opening in a fresh process. Both saves have node and climate densities
of 4 and fluid density of 2. "997" and "910" below abbreviate the two seeds.

The first load attempt stopped before stepping. The default loader rejected a
legacy fault table without `planet_radius_km`. The existing #1263 compatibility
loader backfills that field with its Earth default. The save labelled 220.2 Myr
contains 220.4 Myr on its internal clock. Its legacy SHA-256 starts with
`bd487409`, matching the #811 input. Both converted file hashes match the plan.
No source save was modified. The first warm-up used the approved memory
override with another simulation present. An override was also approved
for a 910 replay at 100 kyr. No elapsed comparison includes queuing, loading or output serialization.
The two daily warm-ups took 55.25 and 74.45 s respectively for ten steps each.
The runs emitted HEALPix neighbour, ice depth, glacier drainage and lake cap
warnings. Passing the stock gate gives no assurance about downstream routing.

To reproduce the **historical** comparison, set `historical` and `baseline`
to separate worktrees at `a6e19703`. The current backend refuses the
zero-loss case, so using it for `edge` would erase the original failure
from the comparison. Use the current driver and scorer from the issue
worktree. New captures also include elementwise validation, and timings
vary, so keep the regenerated JSON separate from the historical data.
Substitute the two save paths and private output root. Run each invocation
separately after checking the available simulation memory. The original order
was 910 warm-up, synthetic cases, 910 forced hold, 997 warm-up and forced hold,
production 997 then 910, d2 997 then 910, short steps by seed, and long steps
by duration. The first 100 kyr fields use the original hydrology nodes, before
any map projection. The standard map views do not include glacier depth.
The [map script](../../bin/debug/map_852_ice.py) checks coordinates and areas
for exact equality, then projects both fields and their signed difference
onto the same longitude and latitude grid for visual inspection.

```sh
driver="$PWD/bin/debug/verify_852_ice.py"
(cd "$historical" && PYTHONPATH=backend backend/.venv/bin/python "$driver" - "$out/checks" edge)
# For each seed set dir="$out/997" or dir="$out/910" and save to the corresponding input path.
(cd "$historical" && PYTHONPATH=backend backend/.venv/bin/python "$driver" "$save" "$dir" warm)
# Run separately with arm set to max, production, 1, 100, 250, 250000 and 1000000.
(cd "$historical" && PYTHONPATH=backend backend/.venv/bin/python "$driver" "$dir/warm.bloom" "$dir" "$arm")
(cd "$baseline" && PYTHONPATH=backend backend/.venv/bin/python "$driver" "$dir/warm.bloom" "$dir" d2)
backend/.venv/bin/python bin/debug/map_852_ice.py "$out"
backend/.venv/bin/python bin/debug/score_852_ice.py "$out" > "$out/regenerated.json"
```
