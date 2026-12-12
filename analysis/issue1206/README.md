# Production two-layer moisture follow-up

This follow-up makes the tested two-layer moisture solve the production default, with the
one-column solve retained for comparison. It follows completed RFC 0022 and builds on the
selected humidity-aware, longer-rainout baseline from
[#1107](https://github.com/adubey/mantle-bloom/issues/1107). The nonlinear rainout law is
solved by Newton linearizations over the existing sparse transport graph, with a
positivity-preserving line search. Groundwater remains separate under RFC 0016.

The baseline applies the selected humidity-PDF condensation law and its 1% background
exchange in both layers. Each Newton iteration solves a linear correction system; the final
state is accepted only after the original nonlinear residual closes. This demonstrates
convergence on the tested age-zero Earth snapshot; there is no evolved-world robustness
result or wall-clock comparison yet.

## Original Earth snapshot comparison (pre-#1209 defaults)

The following results document the initial two-layer experiment before the constrained
parameter optimization below. They are not the tuned production defaults now in the code.

Both arms use the same `earth-etopo2022.bloom` state at 0 Myr, climate density 4 and the two
production solstice wind snapshots. The one-layer arm explicitly selects
`SINGLE_LAYER_MOISTURE`; the two-layer arm uses the initial two-layer candidate settings. Earth rainfall
references are the 1990–2019 ERA5 June/December mean, equally weighted and annualized by
365.25 days. Rainfall units are mm/year.

| Run | Global | Ocean | Land | Near-coast land | Deep inland |
|---|---:|---:|---:|---:|---:|
| Earth (ERA5) | 1,078 | 1,168 | 849 | 898 | 464 |
| Longer-rainout, one layer | 1,499 | 1,773 | 800 | 1,236 | 236 |
| Longer-rainout, two layers + shallow mixing | 799 | 680 | 1,101 | 1,779 | 190 |

The two-layer solve shifts rain strongly from ocean to land. Ocean rain drops from 1,773 to
680 mm/year and is now 42% below Earth's mean. Land rain rises from 800 to 1,101 mm/year,
30% above Earth. Global rain falls from 1,499 to 799 mm/year, 26% below Earth. Coastal rain
is nearly twice Earth's mean, and deep-inland rain remains 59% low.

| Metric (mm/year unless stated) | One layer | Two layers | Change in error to Earth | Earth reference |
|---|---:|---:|---:|---:|
| Global rainfall | 1,499 | 799 | 420 → 279 (improves) | 1,078 |
| Ocean rainfall | 1,773 | 680 | 605 → 488 (improves) | 1,168 |
| Land rainfall | 800 | 1,101 | 49 → 252 (worsens) | 849 |
| Near-coast land rainfall | 1,236 | 1,779 | 338 → 881 (worsens) | 898 |
| Deep-inland rainfall | 236 | 190 | 228 → 274 (worsens) | 464 |

This is a substantial improvement to the ocean/land partition, not a complete climate fix.
The global water total and the coastal/interior distribution remain inaccurate.

## Köppen agreement

Scores use the #1192 classifier with the Beck 1991–2020 reference map and 160,000 Fibonacci
sample points. Earth observed temperature and rainfall passed through the same classifier
score 55.82% exact, 77.78% major-group and 89.00% near-match agreement. The model arms use
model temperature and the captured annual rain field.

| Run | Exact | Major group | Near match |
|---|---:|---:|---:|
| Earth observed input | 55.82% | 77.78% | 89.00% |
| Longer-rainout, one layer | 20.28% | 46.69% | 58.25% |
| Longer-rainout, two layers + shallow mixing | 18.14% | 40.09% | 56.91% |

Against the one-column control, the two-layer run loses 2.13 percentage points exact,
6.60 points major-group and 1.33 points near-match agreement. The rainfall partition moves
closer to Earth's ocean mean, but Köppen agreement gets worse. These are single-snapshot,
in-sample exploratory scores with spatially autocorrelated points; no confidence intervals
or held-out-world results are available.

## Earth-tuned production defaults

The original two-layer settings missed the Principle 9 validation target: rainfall error was
large in multiple surface regions and near-Köppen agreement was below the observed-input
reference. A constrained parameter search for #1209 minimized the unweighted mean of the
ocean, near-coast and deep-inland relative rainfall errors, subject to near-Köppen agreement
strictly above 70%. The search used the same age-zero Earth save and classifier inputs, so
these scores are calibration evidence, not an independent validation. The selected value is
only 0.00041 percentage points above the Köppen threshold; small implementation or data
changes may make it infeasible.

| Metric | Earth reference | Tuned two-layer default |
|---|---:|---:|
| Global rain (mm/year) | 1,078 | 980.9 |
| Ocean rain (mm/year) | 1,168 | 1,065.6 |
| Land rain (mm/year) | 849 | 764.9 |
| Near-coast land rain (mm/year) | 898 | 832.5 |
| Deep-inland rain (mm/year) | 464 | 565.4 |
| Equal-weight relative rain error (ocean/coast/inland) | — | 12.64% |
| Exact Köppen agreement | 55.82% observed-input reference | 20.84% |
| Major-group Köppen agreement | 77.78% observed-input reference | 48.55% |
| Near-Köppen agreement | 89.00% observed-input reference | 70.00041% |

The production moisture defaults now use `beta0=7.5419`, `beta_min=0.5`, `h0_m=22400`,
`gamma_conv=0.5`, `gamma_sst=2.5`, `c_adv=1.3`, `d_bg=5200000`, `ld_m=10000`,
`ce=0.00018`, `hmix_m=12000`, `tau_c_s=1100`, `tau_f_s=625`, and a moisture wind speed
multiplier of `2`. The two-layer structure remains at lower/upper wind scales `0.7`/`1.6`,
lower air-mass fraction `0.425`, and shallow mixing time `100000 s`. The compact replay
record is [tuned-default-results.json](tuned-default-results.json); the objective and search
method were tracked under [#1209](https://github.com/adubey/mantle-bloom/issues/1209). The
search evaluated 79 candidates (75 converged, 4 solver failures) and its bounded differential
evolution passes reached their iteration limits, so this is the best feasible point observed,
not a global optimum.

## Conservation and solver work

The age-zero Earth snapshot's maximum seasonal atmospheric water-ledger residual is
`8.49e-15`. Interface remap residual is `1.34e-16`, and parent-transfer residual is
`2.04e-16`. The one-layer humidity closure converged in 43 and 44 Newton iterations for the
two solstices; the two-layer closure converged in 10 and 10. The two-layer run used 729 and
754 Krylov steps plus 7,672 and 6,984 positive relaxation sweeps across the two seasons.
The positive relaxation fallback applies to individual Newton correction systems; it is not
a fallback for failure of the nonlinear closure. If line search, the 200-iteration limit,
or the nonlinear ledger check fails, the climate solve returns an error. We have not tested
that failure path or replayed an evolved world. The implementation uses twice the one-layer
moisture state count plus nonlinear iterations and adds solver work; no wall-clock benchmark
was recorded.

## High-resolution solve runtime fix

The 128-nside production wind grid originally drove a 64-nside two-layer moisture solve
(98,304 layer-cells). The nonlinear closure made climate-heavy unit tests take about 80 s
locally, compared with 5.7 s on `origin/main`; the CI ledger test took 804 s. The high
resolution grid was not adding corresponding accuracy to the coarse climate interface.
The solve now uses nested 32-nside parents (24,576 layer-cells), area-averages each set of
16 wind-pixel surface inputs, then redistributes rain to those 16 children with the existing
inverse-beta weighting. SST coverage and vapor remapping use the same parent-child ratio.
Parent rainfall means remain conserved.

On the same local test, `test_stepping_a_world_keeps_the_craton_ledger_closed` fell from
79.6 s before the resolution change to 11.5 s after it (7× faster; `origin/main` is 5.7 s).
The Earth snapshot rainfall remains close to the tuned-resolution result:

| Region | Earth reference | Tuned defaults before grid change | nside 32 solve | Difference vs Earth |
|---|---:|---:|---:|---:|
| Global | 1,078 | 980.9 | 977.1 | −100.9 |
| Ocean | 1,168 | 1,065.6 | 1,065.3 | −102.7 |
| Land | 849 | 764.9 | 752.3 | −96.7 |
| Near-coast land | 898 | 832.5 | 811.5 | −86.5 |
| Deep inland | 464 | 565.4 | 566.9 | +102.9 |

The two seasonal atmospheric ledger residuals are `1.01e-15` and `1.48e-16`; the largest
parent-transfer residual is `1.53e-16`. This addresses the Design Principle 2 runtime
regression while preserving the water-budget invariants. The exact/major/near Köppen scores
were not recomputed because the Beck raster used by the earlier score is not checked into
this worktree; the small rainfall changes above are not a substitute for that score. Full
compact climate metrics are in [nside32-two-layer-results.json](nside32-two-layer-results.json).

Production still derives lower- and upper-layer winds from one seasonal column wind field,
using the tested 0.7× and 1.6× speed scales. The lower air-mass share is fixed at 0.425 of
the 2,400 kg/m² column. These are explicit approximations, and the parameters were selected
or evaluated on the same Earth snapshot rather than on held-out worlds. Both layers inherit
the column-level terrain, convergence and marine condensation modifiers. The global water
ledger sums both layer reservoirs and exchange terms before comparing evaporation with
effective precipitation.

## Reproduction

```sh
backend/.venv/bin/python bin/debug/measure_climate_fields.py <earth-etopo2022.bloom> \
  --myr 0 --moisture-layers single --field-capture <single-rain.npz> --out <single.json>
backend/.venv/bin/python bin/debug/measure_climate_fields.py <earth-etopo2022.bloom> \
  --myr 0 --moisture-layers two --field-capture <two-rain.npz> --out <two.json>
```

The Köppen comparison uses `bin/debug/issue1107_koppen_score.py` from the #1107 diagnostic
work, the #1192 classifier commit `7ca1402e0f339c54c86984e0e35e918894f4ef5a`, and the same
Beck reference artifacts used by #1107. Full maps and capture files stay outside the repo.
