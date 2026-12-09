# Two-layer Earth diagnostic with longer rainout

The shallow-mixing case matches the ERA5 global annualized rain total, but its
rainfall partition remains poor: coastal rain is 92% high, deep-inland rain is
58% low, and 7.20% of ocean cells receive under 100 mm/year versus 2.88% in
ERA5. The global total is constrained by the water ledger and is not evidence
that the land/ocean distribution is correct. Shallow mixing also lowers
major-group Köppen agreement relative to the one-column control and
resolved-only exchange. These are exploratory diagnostics, not a production
climate candidate.

The [experiment plan](two-layer-longer-rainout-plan.md) applies the selected
one-column humidity-aware condensation rule to the previously tested
QTCM2-inspired boundary layer and free troposphere. It uses the same 100 hPa
surface layer, 150 hPa tropopause, ERA5 winds and vertical transport rates as
the earlier two-region study. A prescribed share of the one-column saturation
stock is allocated to each region. Resolved exchange transports vapor and
cloud; shallow mixing adds vapor exchange. The prescribed temperature field
and ocean-atmosphere energy coupling do not evolve with the water reservoirs.

The selected one-column control and the 0.425/0.575 saturation allocation were
chosen or prescribed using this same ETOPO Earth save and ERA5 reference. The
86% upper-region rain share with shallow mixing is therefore a sensitivity to
that partition, not independent evidence for the physical vertical rain
profile. No alternate saturation split or held-out world/season was tested.

## Rainfall and moisture budget

Rainfall and evaporation are mm/year. The Earth row is the 1990–2019 ERA5
June-and-December mean, equally weighted and annualized by 365.25 days; model
June and December seasonal rates use the same equal weighting and annualization.
Both are scored on the same 0.5° model reporting mask. Earlier scorecards use
annual GPCP values (953/1,037/763 mm/year globally/ocean/land), so those values
must not be subtracted from the ERA5 rows below. Coastal land is within 500 km
of ocean; deep inland is beyond 1,500 km. Earth and model regions use the same
land/coast-distance masks. Ocean-below-100 coverage is a fraction of ocean
area.

| Run | Global rain | Ocean rain | Land rain | Coastal land | Deep inland | Ocean below 100 mm/year |
|:--|--:|--:|--:|--:|--:|--:|
| Earth (ERA5, June/December) | 1,078 | 1,168 | 849 | 898 | 464 | 2.88% |
| One-column longer-rainout control | 1,499 | 1,773 | 800 | 1,236 | 236 | 38.05% |
| Two layers, resolved exchange | 752 | 781 | 679 | 1,017 | 174 | 6.13% |
| Two layers + shallow mixing | 1,080 | 1,082 | 1,074 | 1,720 | 196 | 7.20% |
| Resolved, fixed evaporation | 1,499 | 1,762 | 827 | 1,282 | 183 | 3.55% |
| Shallow, fixed evaporation | 1,499 | 1,614 | 1,205 | 1,954 | 198 | 6.75% |

The two fixed-source arms use the one-column control's exact evaporation maps.
Their absolute global rainfall is fixed at 1,499 mm/year by that source, above
the ERA5 total of 1,078 mm/year; open-ocean evaporation is 2,071 versus
1,395 mm/year in ERA5. Interpret those rows as controlled redistribution
contrasts, not as Earth-matching rainfall predictions.

| Run | Vapor (kg/m²) | Vapor flux (kg/(m·s)) | Rainout (km, mean ± SD) | Depletion (days) | Open-ocean evaporation (mm/year) |
|:--|--:|--:|--:|--:|--:|
| Earth (ERA5, June/December) | 24.2 | 122 | 3,564 ± 4,371 | 8.19 | 1,395 |
| One-column longer-rainout control | 16.3 | 104 | 2,193 ± 8,396 | 3.96 | 2,071 |
| Two layers, resolved exchange | 19.3 | 96 | 4,032 ± 4,306 | 9.36 | 1,012 |
| Two layers + shallow mixing | 22.8 | 129 | 3,782 ± 5,609 | 7.72 | 1,482 |
| Resolved, fixed evaporation | 19.9 | 99 | 2,081 ± 2,843 | 4.85 | 2,071 |
| Shallow, fixed evaporation | 23.5 | 132 | 2,777 ± 4,720 | 5.73 | 2,071 |

Distance and depletion are precipitation-weighted means of local flux/rain and
vapor/rain ratios. These distributions are strongly right-skewed; the SD is
not a confidence interval, and the global mean can hide very long distances
in nearly dry cells. The table below gives the rain-weighted distance by
latitude band. The flux comparison is not an independent wind validation:
the model uses ERA5 winds and projects layer vapor through an ERA5-fit vector
field (`scoring.fit`). Model flux values should be read as diagnosed moisture
transport under prescribed ERA5 flow, not as a free prediction of transport.

| Latitude band | Earth ERA5 | Resolved exchange | Shallow mixing |
|:--|--:|--:|--:|
| 90–75°S | 1,398 | 908 | 850 |
| 75–60°S | 1,530 | 3,663 | 3,135 |
| 60–45°S | 4,002 | 9,179 | 8,152 |
| 45–30°S | 4,299 | 9,218 | 9,617 |
| 30–15°S | 3,267 | 3,266 | 3,422 |
| 15°S–0° | 3,613 | 2,726 | 1,864 |
| 0–15°N | 3,463 | 2,429 | 1,870 |
| 15–30°N | 5,071 | 4,070 | 3,339 |
| 30–45°N | 3,765 | 6,751 | 7,613 |
| 45–60°N | 2,250 | 3,712 | 3,726 |
| 60–75°N | 1,431 | 1,297 | 1,189 |
| 75–90°N | 1,580 | 986 | 1,366 |

Distance in km. Each value is the precipitation-weighted mean within that
latitude band; bands with little rain remain sensitive to the local denominator.

## Köppen agreement

Scores use the [annual-input method from #1192](https://github.com/adubey/mantle-bloom/pull/1192)
and Beck's 1991–2020 reference map. Model temperature and sample points are
common across simulation rows; only the annual rain field changes. “Earth
observed input” instead classifies observed temperature and rainfall, then
compares those classes to Beck. This is a post-run spatial score, not a
preregistered gate. The 160,000 Fibonacci samples are spatially autocorrelated;
no confidence intervals are estimated, so small differences are descriptive
and arms within about one percentage point should not be ranked.

| Run | Exact | Major group | Near match |
|:--|--:|--:|--:|
| Earth observed input | 55.82% | 77.78% | 89.00% |
| Production | 18.03% | 43.55% | 56.30% |
| One-column longer-rainout control | 20.28% | 46.69% | 58.25% |
| Two layers, resolved exchange | 20.68% | 45.16% | 61.69% |
| Two layers + shallow mixing | 18.88% | 40.66% | 57.69% |
| Resolved, fixed evaporation | 20.15% | 44.91% | 61.76% |
| Shallow, fixed evaporation | 18.41% | 40.38% | 57.75% |

Shallow mixing improves the global mean but has lower major-group agreement
than the one-column control (40.66% vs 46.69%) and resolved exchange (45.16%).
The comparison does not establish a preferred production configuration.

## Interpretation

- Interactive shallow mixing raises deep-inland rain by 12.3% relative to the
  resolved-only arm, but the result is still 58% below ERA5. Coastal rain is
  1,720 versus 898 mm/year, so the remaining land-delivery error is not a
  small adjustment.
- Ocean area below 100 mm/year is 7.20%, 1.08 percentage points above the
  resolved-only arm and just over the preregistered 1-point allowance. The
  shallow arm misses that secondary criterion and its major-group
  Köppen score is below both controls.
- With fixed evaporation, shallow mixing shifts rain from ocean to land:
  coastal land gains 672 mm/year and deep inland gains 15 mm/year. This
  isolates redistribution under a common source; it does not validate the
  absolute rainfall totals.
- The old shallow-mixing case had a 571 km distance and 27 mm/year deep-inland
  rain. With the new condensation treatment and same pressure geometry and
  transport, these are 3,782 km and 196 mm/year, still below the one-column
  control's 236 mm/year. Rainout distance alone is not a success metric.
- The selected 1% background-exchange control is in-sample: it passed a screen
  on the same ETOPO save used for these comparisons. Its apparent gains over
  production are exploratory and are not held-out validation.

## Verification and reproduction

The serial solve used commit `58be3cba` and the same age-zero ETOPO2022 save
as the longer-rainout experiment. All mass and finite-state checks passed.
Maximum air residual was 6.9e-13, maximum local reaction residual 3.3e-16,
maximum independent water residual 8.7e-8 and maximum global water ledger
residual 6.3e-9. Fixed evaporation matched the archived seasonal maps exactly,
and both runs reproduced the same annualized water input within 0.00001 mm/year.
Peak RSS was 1.07 GB; the serial diagnostic took 639 seconds alongside other
work under the approved compute override. The run's pressure-level clipping
fraction is reported in the updated script diagnostics; the committed capture
predates that counter.

Reproduce the moisture experiment with `bin/debug/issue1107_two_layer_rainout.py`
and the inputs defined in the plan. To regenerate the Köppen JSON, set
`ISSUE1107_CAPTURE`, `KOPPEN_TIF`, and `OBSERVED_NPZ`, then run:

```sh
backend/.venv/bin/python bin/debug/issue1107_koppen_score.py \
  --save "$HOME/Documents/Mantle-Bloom Saves/earth-etopo2022.bloom" \
  --captures "$ISSUE1107_CAPTURE" \
  --koppen "$KOPPEN_TIF" --observed "$OBSERVED_NPZ" \
  --out analysis/issue1107/two-layer-longer-rainout-koppen.json \
  --arms production_baseline=cloud-fraction/production_baseline.npz \
        one_column_longer_rainout=longer-rainout/background_0.01.npz \
        resolved=two-layer-longer-rainout/resolved.npz \
        shallow=two-layer-longer-rainout/shallow.npz \
        fixed_resolved=two-layer-longer-rainout/fixed_resolved.npz \
        fixed_shallow=two-layer-longer-rainout/fixed_shallow.npz
```

The committed [Köppen output](two-layer-longer-rainout-koppen.json) records
the scores and classifier commit. A fresh clone needs the pinned #1192 commit
`7ca1402e0f339c54c86984e0e35e918894f4ef5a` available for the scorer's
`git show` lookup. The full rain maps and intermediate captures remain outside
the repository.
