# #1292: continental-material ledger leak in climate/erosion steps

## Cause

`erosion.apply_erosion` splits glacial abrasion into till (settles in place) and a carried
share routed along the ice flow with `route_downstream`. That router only moves a source that
starts on a *land* node. With the glacier march on, abrasion is masked per march interval
against that interval's ocean state, but the carried share is routed against the *closing*
`hydro.is_ocean`. A node abraded while land and under water at the step's end therefore had
its carried share removed from the column and never deposited: both volume and the
continental tracer vanished with no ledger account.

Evidence (seed 1868429209, `node_density=4`, `climate_density=1`, `fluid_density=1`, one
1 Myr step, plates frozen): `route_downstream` at the glacier-carried call was handed
3.37908e16 m3 but only 3.3775e16 m3 sat on land; the 1.58e13 m3 difference equals the
unbooked tracer loss (1.5408e13 m3, residual -1.3516e-6 of initial).

## Fix

Carried load sourced on an ocean node settles in place as till (`erosion.py`), so volume and
tracer stay in the deposit pool that the ledger already tracks.

## Result (same seed, 1 Myr steps)

| Arm | residual / initial, before | after |
|---|---|---|
| climate_only, step 1 | -1.3516e-06 | 0.0 |
| climate_only, steps 2-3 | -1.3516e-06 | 0.0 |
| full default, step 1 | -1.7359e-06 (issue) | 0.0 |
| full default, step 2 | n/a | -3.6e-16 |

`tectonics_only` was already 0.0. Density 1 already closed (no node ended the step in the
sea under ice there).

Note: the full-default second step books 1.5e13 m3 to `numerical_unplaced_m3` (declared, not
a leak); it is outside this issue.

## Parity

The change only moves glacier-abraded material on nodes that end a step under water, from
vanishing to settling. Earth-default outputs for worlds with such nodes shift slightly
(they gain that volume as ocean-floor deposit). RFC 0025 G0/parity cohorts that include
glaciated coasts need re-baselining; that is not run here.
