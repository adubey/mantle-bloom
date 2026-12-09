# Production two-layer moisture follow-up

This follow-up makes the two-layer moisture solve the production default, with the earlier
one-column solver retained for controlled comparison. It follows completed RFC 0022 and
builds on the Earth diagnostics in [#1107](https://github.com/adubey/mantle-bloom/issues/1107).
The two-layer experiment is a partial rainfall-partition improvement, not a complete Earth
climate solution.

The #1107 experiment used a different, humidity-aware condensation law with a 1% linear
background-exchange branch. This production change retains the existing linear LFPM
condensation rule. Porting that nonlinear law requires a solver change and is outside this
follow-up; therefore these production numbers must not be described as a reproduction of the
two-layer-plus-shallow-mixing diagnostic on the longer-rainout baseline.

## Earth snapshot comparison

Both model arms use the same `earth-etopo2022.bloom` state at 0 Myr, climate density 4,
and the two production solstice wind snapshots. `single-layer` explicitly selects
`SINGLE_LAYER_MOISTURE`; `two-layer` selects the production default. Earth rainfall references
are the 1990–2019 ERA5 June/December mean, equally weighted and annualized by 365.25 days.
Rainfall units are mm/year.

| Run | Global | Ocean | Land | Near-coast land | Deep inland |
|---|---:|---:|---:|---:|---:|
| Earth (ERA5) | 1,078 | 1,168 | 849 | 898 | 464 |
| Production, one layer | 2,270 | 2,889 | 693 | 1,185 | 42 |
| Production, two layers + shallow mixing | 1,947 | 2,395 | 804 | 1,335 | 30 |

The single age-zero snapshot moves global, ocean and land rain closer to the ERA5 reference,
while near-coast rain moves farther away and deep-inland rain remains severely low. This is
one deterministic snapshot, so run-to-run noise and held-out-world performance are not
measured.

| Metric (mm/year unless stated) | Control (one layer @ `e962d1e8`) | Experiment (two layers @ `7770df73`) | Δ | Variability / Noise | Gate / Target | Earth / Paper Ref | Status |
|---|---:|---:|---:|---|---|---:|---|
| Global rainfall error to Earth | 1,192 | 869 | -323 | Single snapshot; unmeasured | Lower error | 1,078 rainfall | `PASS` |
| Ocean rainfall error to Earth | 1,721 | 1,227 | -494 | Single snapshot; unmeasured | Lower error | 1,168 rainfall | `PASS` |
| Land rainfall error to Earth | 156 | 45 | -111 | Single snapshot; unmeasured | Lower error | 849 rainfall | `PASS` |
| Near-coast land rainfall error to Earth | 287 | 437 | +150 | Single snapshot; unmeasured | Lower error | 898 rainfall | `FAIL` |
| Deep-inland rainfall error to Earth | 422 | 434 | +12 | Single snapshot; unmeasured | Lower error | 464 rainfall | `FAIL` |
| Köppen major-group agreement (%) | 43.55 | 41.83 | -1.72 pp | One scoring sample; unmeasured | Higher agreement | 77.78 Earth observed | `FAIL` |

The two-layer solve moves rainfall toward land: the land mean rises 16%, ocean mean falls
17%, and global mean falls 14% relative to the one-layer run. The ocean mean is still
about 2.05 times Earth's value. Coastal rainfall moves farther above Earth, from 1,185 to
1,335 mm/year; deep-inland rainfall remains much too low and falls from 42 to 30 mm/year.

## Köppen agreement

The same #1192 classifier and Beck reference method samples 160,000 points. Earth observed
temperature and rainfall passed through the classifier score 55.82% exact, 77.78% major
group, and 89.00% near match.

| Run | Exact | Major group | Near match |
|---|---:|---:|---:|
| Production, one layer | 18.03% | 43.55% | 56.30% |
| Production, two layers + shallow mixing | 18.27% | 41.83% | 57.54% |

The two-layer variant adds 0.23 percentage points exact and 1.24 near match, while major
group agreement falls 1.72 points. The precipitation partition improves, but the overall
climate-class result is mixed.

## Conservation and implementation limits

The post-review Earth snapshot ran at commit `7770df73` on the same save
(`a707bbd6ab0f07d61fede1350f67f6723fffd6af18d2e5bf8b4b1dd8c49a25b7`). Its maximum
seasonal atmospheric water-ledger residual was `6.20e-15`; the interface remap residual was
zero. After removing inactive graph slots, the rain field matched the earlier two-layer
capture within `1.82e-11 mm/year`. The solve now uses `2N` active states (twice the one-layer
state count) plus one column-wind projection per season; it used 56 and 53 Krylov iterations
for the two solstices, compared with 31 for each one-layer solve. A wall-clock before/after
benchmark was not recorded.

Production currently computes a single seasonal surface wind field. The added lower and
upper transport velocities therefore use explicit `0.7×` and `1.6×` scales of that field,
not independently resolved vertical winds. The lower air-mass share is fixed at `0.425` of
the existing `2,400 kg/m²` column. These are declared approximations carried from the
diagnostic direction; the observed-rainfall run does not validate them on held-out worlds.
All four layer settings were selected on the same Earth snapshot; none is an independent
physical constraint. Both layers inherit the existing column-level terrain, convergence and
marine condensation modifier. The reported water ledger sums both layer reservoirs and
exchange terms before comparing total evaporation with effective precipitation.
Groundwater remains separate under RFC 0016.

## Reproduction

Run the snapshot script from the repository root, substituting the local save and output
locations:

```sh
backend/.venv/bin/python bin/debug/measure_climate_fields.py <earth-etopo2022.bloom> \
  --myr 0 --moisture-layers single --field-capture <single-rain.npz> --out <single.json>
backend/.venv/bin/python bin/debug/measure_climate_fields.py <earth-etopo2022.bloom> \
  --myr 0 --moisture-layers two --field-capture <two-rain.npz> --out <two.json>
```

Köppen scoring uses `bin/debug/issue1107_koppen_score.py` from the #1107 diagnostic work,
the #1192 classifier commit `7ca1402e0f339c54c86984e0e35e918894f4ef5a`, and the same Beck
reference artifacts used by #1107. Full maps and capture files stay outside the repository.
