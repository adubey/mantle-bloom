# Glacier ledger closure on long steps

[Issue #852](https://github.com/adubey/mantle-bloom/issues/852) describes a real
conservation error in the original D2 hold. [PR #1000](https://github.com/adubey/mantle-bloom/pull/1000)
changed the accounting in [d80b8abb](https://github.com/adubey/mantle-bloom/commit/d80b8abb2f57fc965b67ab86a4419fc62d903e9c).
The fix is still present on `origin/main` at `a6e19703`. The remaining question is
whether the reference replays meet a per-step bound, including on steps that hold
ice fixed. The checks below do not establish that acceptance result.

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

The current [hold](../../backend/app/hydroclimate/hydrology.py#L1630-L1675)
multiplies the five held loss terms and corresponding release fields by
held accumulation divided by held loss when loss is positive. This makes the
net held change zero to rounding. Bare-ground snowmelt scales with time alone.
Changing only those flows leaves the held ice depth unchanged, though downstream
routing can respond to changed meltwater.

The [default stop mode](../../backend/app/world.py#L681) is `resolve`.
It can [stop on settlement](../../backend/app/hydroclimate/hydrology.py#L1590-L1604)
when the maximum bed cut in the last interval is at most 0.01 m. The user cap
in `max` can also trigger a hold. Check `held_years` directly. The march docstring
still describes an earlier implementation that always continued through settlement.

One edge case deserves a separate check. If the window has positive accumulation
and zero loss, the code zeros held accumulation after extrapolating retained
frozen precipitation. An ice residual of zero can then hide inconsistent inputs
between the two accounts. Check whether this branch is reached and report the
discarded volume and retained snowfall in water-equivalent units. Its frequency
on the reference saves is unknown.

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

For verification, use the two original opening ages and controls above. Record
held time and residual before and after the hold. Include a case that enters
the hold if the default marches every interval. Compare ice volume,
area-weighted absolute depth difference relative to reference volume, sea level
and step time at 100 kyr. Today's `d2` and production presets share the corrected
hold. A comparison between them measures preset differences. To isolate the fix,
compare the old and corrected hold rules with all other code and controls identical.
Retain the 1, 100 and 250 year controls and both long bridges.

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
