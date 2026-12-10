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

## Earth snapshot comparison

Both arms use the same `earth-etopo2022.bloom` state at 0 Myr, climate density 4 and the two
production solstice wind snapshots. The one-layer arm explicitly selects
`SINGLE_LAYER_MOISTURE`; the two-layer arm selects the production default. Earth rainfall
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
