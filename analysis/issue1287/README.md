# Issue #1287: hydrostatic wind forcing and moist thermodynamics

Follow-up to RFC 0025 §2. Plan: the `## Implementation plan (v2)` comment on issue #1287.

## Compatibility evidence

Captured with `bin/debug/planet_earth_parity.py` (cohort `smoke`: seed 11, 6 plates,
densities 0.5, two 1 Myr steps) on `origin/main` at `a186b7bc`, then compared against this
branch. Fixtures and full reports stay outside Git, with a `SHA256SUMS` file, in
`~/mantle-bloom-captures/issue-1287/` on the capturing machine; the harness docstring gives
the commands that regenerate them from `a186b7bc`.

On clean `a186b7bc` the step-2 residuals of this generated world are, identically in all
three continuations: `atmospheric_residual` (moisture ledger) `1.40723e-12` and
`interface_residual` (remap) `1.49e-16`. The ledger value is above the `1e-12` bound the small
Earth unit cases use, so parity here means equal bits, not that bound.

After merging `main` (#1288, #1291), a fresh baseline from `232c0ca7` matched the branch at
`b3b34638` at all stages, and that baseline's legacy fixtures passed the migration check.

## Pressure and gravity probe

`bin/debug/planet_parameters_probe.py --pressure-only --seed 11` at climate densities 0.5 and
2, measured at `cc7104ca` ([pressure-probe.json](pressure-probe.json) keeps the gated fields of
both runs and the baseline's stepped rows, with commit ids). The baseline stepped rows run the same worlds on
`232c0ca7` through `bin/debug/planet_pressure_checks.py` (its docstring gives the command).
The dry cold rows test the zero-water closure across atmospheres, not the wind: with no ocean
there is no thermal anomaly for gravity to act on, and the pressure belts cancel.

It covers analytic anchors and pressure-field ratios; the equation matrix over 0.05–10 bar,
0.2–3 g and −260 to 500 °C; coupled solves at the air-only, hot, cold and dry cold corners and
one composition world against its manual equivalent; Earth → thin → thick → Earth
repeatability from cold starts (the warm-start gate is covered by unit tests); stepped Earth and 10 bar worlds; and climate timing against Earth. All sections
pass. Every solve, including those inside the stepped worlds, has no strict retries or seed
failures; every stepped solve also has finite winds and finite, nonnegative water, and each
step's published fields are finite and in range. Ledger residuals are at most `8e-11` and wind force
residuals below `1e-15`. The mapped humidity, read back as a column over the atmosphere's air
mass, matches the solved vapour to rounding. A plain probe run without `--pressure-only` does
not include these checks.

Findings to read before trusting an extreme world (area-weighted means):

- **Hot high-pressure rain is very large.** The column is no longer capped near 1 atm, so a
  hot (`solar 2, τ 2`) 10 bar world averages about 116,000 mm/yr after two 1 Myr steps,
  against about 39,000–40,000 mm/yr for the same world on `232c0ca7`. Both step with finite
  results. The coupled hot 10 bar corners are higher still, up to about 175,000 mm/yr, with no
  boiling warning, because 158–159 °C is below the boiling point at 10 bar. The near-steam regime is outside what Magnus plus a `0.9 p` ceiling can represent.
- **Runtime.** A climate solve at 10 bar, 0.2 g costs about the same as Earth's (ratio
  0.97–1.03). The time to step such a world depends on how its history unfolds: two steps
  take about 32 s against 27 s on `232c0ca7` at climate density 2, and 13 s against 44 s at
  density 0.5. One seed, so neither direction is a general result.
- **Wind speed** barely moves with pressure at fixed gravity (99th percentile about 10 m/s
  at 0.05 and 10 bar, 0.2 g), as the RFC predicts.
- **Earth** stepped rain is identical to `232c0ca7` at both densities.
