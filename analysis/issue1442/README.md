# Routing water out of cold ice depressions

## Before the runs

The failure is a change of driving surface (principle 8). Cold ice sheds
water over bed elevation plus local ice thickness. In a pit it tries a
ground edge whose spill test depends on a water column that covered cells
cannot hold. A missed edge also strands the upstream sources. The model
then passes each input to ground routing at its source.

Use the two seed 1 settled ETOPO 2022 archives from [#1438](../issue1438/README.md)
with fixed bed and climate density 4. Restore each independently for 400
and 800 ppm, hold the climate fixed within each run, march glaciers, commit
hydrology and solve sea level every 100 or 250 years to year 1,000. Use the
same opening inventory, no ice-age forcing and no moisture warm start.
Run the unchanged #1438 control and ocean diversion on a detached
`dfdaf965291a297d5f3c37e4cbcb44d89198867d`. The latter checks reproduction
only. Verify the controls against the #1436 archive at its recorded precision
and retain the source, pit and path checks throughout.

| Density | Settled input SHA-256 |
|---|---|
| 4 | `ff75a303ae9484dcc8b2e4659da56f0f64c2e9e17ca33f238a7c760ad8546bba` |
| 2 | `b5d62db4676768e8ae3aae92021042356892771b8e168e447a9975d8b2bedcb0` |

| Pit | Expected positive input nodes |
|---|---|
| 92913 | 92849, 92850, 92912, 92913, 92914, 92974, 92975, 92976, 92977, 93039 |
| 93426 | 93306, 93367, 93426, 93486 |
| 93583 | 93527, 93583, 93584, 93640, 93641 |
| 37478 | 37478 |
| 46095 | 46052, 46094, 46095, 46136, 46137 |

Compare both rules on the first interval of all eight configurations.
Trace the governing basin's outlet to its destination. Allow fully covered
pass-through basins, but require exposed water at the rim for other basins.
Measure the ground rise to the rim. Compare with the rise to the lowest
pass along neighbouring cells on the ice surface. Require a finite acyclic
route to the margin, a grounded marine terminal or a thawed bed that drains.
Keep existing finite routes. Prefer the simplest rule passing these tests.
Expect the exposed basin to block the ground shortcut at 400 ppm over 250
years, and the surface rule to connect all five pits. If neither works,
report what remains unresolved and revisit the design.

**Primary test.** Expect 19 and 6 unresolved positive sources to fall to
zero on densities 4 and 2 at every checkpoint (56 total), with zero
unresolved km³, down from roughly 1,200–4,800 km³ in the first 100 years.
These are deterministic graph and volume checks. Any remaining water must
stay visible in diagnostics. Require the #1438 ledger checks (principle 6)
within 10⁻⁹ relative, 10⁻⁶ for physical ice, the inventory check and no
glacier clipping. Count overflow as a transfer. Check conservation and
storage before interpreting sea level.

**Sensitivity.** Measure 400 ppm drift from opening and the 800 minus
400 ppm difference at each common year in both arms. Expect mostly small
changes to the gap because much of the supply already reaches the ocean,
possibly millimetres where lake thresholds amplify the difference.
Use four solver tolerances over 360 million km² (~0.046 and 0.092 mm)
as a numerical scale. Check repeatability in both arms for borderline
effects. This single pair per grid tests the implementation (principle 9).
It cannot establish physical accuracy or qualify the lesson. Keep
[#1436](https://github.com/adubey/mantle-bloom/issues/1436) on hold.

For every fixed checkpoint, independently follow returned targets for
all finite ice sources, through any thawed handoff. Reject cycles, inland
dead ends and unresolved successors. Add the rain and release at each
predicted destination, allowing off-ice inputs and unresolved local
deposits separately. Compare this array against actual deposits and check
that rerouting preserves the finite edges and levels on the same graph.
Use the lowest exposed floor for a covered basin sink so that a perched
pool cannot open an outlet.

Investigate a control-to-fix level or gap shift above 5 mm at any
checkpoint or above 1 mm at year 1,000. Investigate a runtime increase
over 20%. Revisit the plan on a control mismatch, failed audit or
unexplained change.
