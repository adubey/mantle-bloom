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
