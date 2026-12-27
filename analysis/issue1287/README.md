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

## Pressure and gravity probe

`bin/debug/planet_parameters_probe.py --pressure-only --seed 11` at climate densities 0.5 and
2 (compact result: [pressure-probe.json](pressure-probe.json)). Covers the equation matrix
over 0.05–10 bar, 0.2–3 g and −260 to 500 °C; coupled solves at the air-only, hot and cold
corners; Earth → thin → thick → Earth repeatability; stepped wet 10 bar worlds; and climate
timing against Earth. All sections pass, with no strict retries or seed failures, ledger
residuals at most `8e-11` and wind force residuals below `1e-15`.

Findings to read before trusting an extreme world:

- **Hot high-pressure rain is very large.** The column is no longer capped near 1 atm, so a
  hot (`solar 2, τ 2`) 10 bar world averages about 105,000 mm/yr after two 1 Myr steps.
  The same forcing at Earth pressure already averages about 40,000 mm/yr on `origin/main`,
  and 10 bar on `origin/main` stays near 40,000. Both step with finite results. The
  near-steam regime is outside what Magnus plus a `0.9 p` ceiling can represent.
- **Runtime.** A climate solve at 10 bar, 0.2 g costs about the same as Earth's (ratio
  0.98–1.04). Stepping that world at climate density 2 takes 31.8 s for two steps against
  19.7 s for the same world on `origin/main`: the climate calls take 2.0 s against 2.3 s,
  and the extra time is in hydrology (26 s against 15 s), which works on different winds.
- **Wind speed** barely moves with pressure at fixed gravity (99th percentile about 10 m/s
  at 0.05 and 10 bar, 0.2 g), as the RFC predicts.
