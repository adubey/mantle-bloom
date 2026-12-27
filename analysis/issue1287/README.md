# Issue #1287: hydrostatic wind forcing and moist thermodynamics

Follow-up to RFC 0025 §2. Plan: the `## Implementation plan (v2)` comment on issue #1287.

## Compatibility evidence

Captured with `bin/debug/planet_earth_parity.py` (cohort `smoke`: seed 11, 6 plates,
densities 0.5, two 1 Myr steps) on `origin/main` at `a186b7bc`, then compared against this
branch. Fixtures and full reports stay outside Git with a `SHA256SUMS` file.

On clean `a186b7bc` the step-2 moisture ledger residual of this generated world is
`1.40723e-12`, identical in all three continuations. It is above the `1e-12` bound the small
Earth unit cases use, so parity here means equal bits, not that bound.
