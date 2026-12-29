# Routing water out of cold ice depressions

Water from all 25 previously stranded sources reached a valid outlet.
All 56 checkpoints passed the delivery and conservation checks. The largest
change in the same-year sea-level gap was smaller than the numerical
comparison scale.

| Metric | Control (D8 @ `dfdaf965`) | Surface spill (@ `0a8d848d`) | Δ | Variability / noise | Target | Status |
|---|---:|---:|---:|---|---|---|
| Unresolved sources per checkpoint, density 4 | 19 | 0 | −19 | Exact count | 0 | PASS |
| Unresolved sources per checkpoint, density 2 | 6 | 0 | −6 | Exact count | 0 | PASS |
| Checkpoints with unresolved water | 56/56 | 0/56 | −56 | Exact count | 0 | PASS |
| Unresolved water per interval (km³, range) | 1,155.15–12,107.89 | 0 | −12,107.89 to −1,155.15 | Zero required | 0 | PASS |
| Year 900 gap, density 4, 100 yr (mm) | 701.981 | 701.998 | +0.017 | 0.046 mm | Detectable change | INCONCLUSIVE |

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

## Which routes work?

The [unchanged probe](../../bin/debug/probe_cold_drainage.py) reproduced
the [archived comparison](../issue1438/results.json) byte for byte, including
the diversion arm. The [companion probe](../../bin/debug/probe_cold_fallback.py)
then evaluated both candidates without changing the advancing control.
It copied changing ice fields at routing time and matched the opening,
climate hash, first interval sources, resolved deposits, level and glacier
and lake budgets against that control.

The table shows 400 ppm over the first 100 years. Each path starts at the
listed pit and ends at the actual delivery node. Basin rises measure from
the ground sink to the governing rim. Surface rises measure from the ice
surface to the highest point en route to the margin or first draining
thawed bed. They use different starting elevations. Both are geometric
measures in metres, independent of the volume supplied.

| Pit | Basin rise | Basin path after pit | Surface rise | Surface path after pit |
|---|---:|---|---:|---|
| 92913 | 1,260.81 | 93475 → 93535 | 278.96 | 92976 → 93041 → 93105 → 93170 |
| 93426 | 1,265.89 | 93424 → 93423 → 93481 | 847.08 | 93486 → 93545 → 93485 → 93425 → 93424 → 93423 → 93481 |
| 93583 | 955.18 | 93475 → 93535 | 160.08 | 93527 → 93469 → 93411 |
| 37478 | 30.98 | 37427 | 31.96 | 37427 |
| 46095 | 782.85 | 46135 → 46175 | 555.79 | 46052 → 46094 → 46135 → 46175 |

The basin candidate follows each control source to its pit, then takes
the existing outlet if it drains and storage permits. Three fully covered
basins pass water through. Pits 92913 and 93583 share an exposed basin.
The opening level at its lowest exposed floor (1,353.45 m) exceeds the
100-year rims (1,350.33 and 1,352.43 m at 400 and 800 ppm). At 250 years
the rims are 1,354.01 and 1,350.31 m. At 400 ppm the outlet must stay
closed at opening. This rules out the shortcut for 15 sources even
though later inflow can fill the lake. Only 85 of 100 source cases qualify.

**Choose surface routing.** All 100 cases drain. No new state or exception
to the lake storage rule is needed. A reverse search starts at neighbouring
exits and works back across stranded cold cells. It minimizes the highest
bed-plus-local-thickness elevation, counting any remaining climb along a
fixed cold route. On ties, cell indices order the queue. Each new edge
points to an earlier settlement or a proven exit, so even flats drain
without cycles. An upstream source can now take a lower pass directly
instead of visiting its old pit. Existing good routes, including ground
shortcuts, keep their targets. Warm hydraulic heads and till routing stay
unchanged. The model assumes passage within the step even for an 849 m
rise. It predicts neither filling time nor refreezing.

[Results](results.json) gives all eight candidate comparisons. Each
`basin.path` shows the potential route even when `allowed` is false.
`surface` maps each original source to its new path, including the pit
itself as a source. For the control prefix to the pit see the
[#1438 paths](../issue1438/results.json).

## Delivery and water balance

The independent audit traced 125,127 positive source paths across the 56
fixed intervals. It follows the returned targets through thawed beds,
rejects cycles and invalid terminals, and compares source sums at each
destination with the actual deposits (10⁻¹² relative). It includes off-ice
inputs in place. A finite two-cell cycle fails this audit even when both
inputs are deposited and the total balances. Before each repair the probe
copies the initial route arrays and checks every previously finite target
and level and every warm entry afterwards, on the same geometry.

For example, at density 4 and 400 ppm in the first 100 years, rain on
ice and release together supplied 1,568,525.320 km³. The fixed first
river pass sent 1,304,550.524 km³ to sea and 195,978.589 km³ to lakes.
Rivers retained 33.770 km³ and lost 67,962.437 km³ in transit. The
source ledger debits the lake supply once. The subsequent lake and
overflow passes mix sources. The 714.099 km³ decrease in glacier supply
to lakes coincided with 714.117 km³ less total overflow and unchanged
lake storage change. Counting that overflow again as a glacier source
or a second ocean credit would break closure.

Across both arms, the largest absolute residuals were 1.22 m³ or less
for the glacier source, 2.5 m³ for rivers, 7.30 m³ or less for lakes,
7.33 m³ or less for land, and 6 m³ of physical ice. The frozen-water
audit also passed. The inventory error was below 0.021 mm equivalent.
No glacier clipping guard fired. The lake depth cap routed overflow on
density 4. The water ledger cannot tell which molecules left a mixed lake.

## Sea-level sensitivity

Year 1,000 values are in metres. Drift is the 400 ppm level minus its
opening value. Gap is the 800 ppm level minus the 400 ppm level in
the same year. The last column covers **all years**, in millimetres.

| Density | Interval (yr) | Control drift | Fixed drift | Control gap | Fixed gap | Largest absolute gap change (mm) |
|---|---:|---:|---:|---:|---:|---:|
| 4 | 100 | −0.080158 | −0.080158 | 0.664984 | 0.664984 | 0.016964 |
| 4 | 250 | −0.124420 | −0.124420 | 0.570855 | 0.570855 | 0.000080 |
| 2 | 100 | +0.283260 | +0.283260 | 0.550956 | 0.550956 | 0.000063 |
| 2 | 250 | +0.030270 | +0.030270 | 0.891000 | 0.891000 | 0.000060 |

The largest individual level shift was +0.01710 mm at year 900,
density 4, 100 years, 800 ppm. All year-1,000 gap changes were under
0.0001 mm. Interval sensitivity remains much larger. In particular,
the density 2 gap changes by 0.340 m between step sizes. The original
settled grids differ, so that comparison cannot isolate resolution.

The eight control runs took 117.86 s in total (peak RSS 1.08 GB) and
the eight audited fixed runs 106.39 s (1.29 GB). The historical ocean
arm took 110.06 s (1.11 GB), and the eight opening comparisons 82.09 s
(0.99 GB). Runs were serial with no other heavy runs reported. Startup,
compilation caches and probe overhead are included. No individual fixed run
was 20% slower than its control. These timings do not establish a speedup.

The archived #1438 controls and the detached reruns have identical climate
hashes and zero spread in checkpoint sea levels. A second full fixed run
(105.90 s, peak RSS 1.51 GB) reproduced all eight raw JSON files byte for
byte. Exact repeatability cannot resolve differences below the solver scale.

### Integration check

After the glacier hold change landed, all eight controls on the new
detached base `5dd255a2` and all eight fixed runs on the merged branch
`d995074f` produced byte-for-byte identical JSON to their respective
original runs. The new control matrix took 107.57 s (peak RSS 1.27 GB)
and the fixed matrix took 108.68 s (1.26 GB), about 1% longer including
the independent deposit audit. These totals exclude waits between runs.

## Reproduction

Use the two SHA-verified inputs as `SAVE_D4` and `SAVE_D2`, the #1436 archive
as `REFERENCE` (density 2 in its `d2/` subdirectory), and separate private
directories `CONTROL` and `OUT`. In the detached control tree, run the
[original commands](../issue1438/README.md#reproduction) with `OUT` set
to the control directory and the archive check enabled. Use the same
pinned setup in each tree. Back in the issue tree, run the following
with Bash, first at `fea4aa02` with `phase=candidates`, then at
`0a8d848d` with `phase=fixed` after selection. Both commands also work
on the finished branch. The candidate replay suppresses the second flood
during the live solve and evaluates it on copies.

```bash
set -e
probe=bin/debug/probe_cold_fallback.py
for save in "$SAVE_D4" "$SAVE_D2"; do
  for ppm in 400 800; do
    for years in 100 250; do
      python3 bin/compute_budget.py check --run sim --gb 2
      /usr/bin/time -l backend/.venv/bin/python "$probe" "$phase" "$save" \
        --ppm "$ppm" --years "$years" --control "$CONTROL" --out "$OUT"
    done
  done
done
# After both phases
backend/.venv/bin/python "$probe" compare "$OUT" --control "$CONTROL" \
  --reference "$REFERENCE" > "$OUT/report.json"
(cd "$OUT" && shasum -a 256 *.json *.npz > SHA256SUMS)
```

The report keys are density–interval. Four-entry arrays use 400 control,
400 fixed, 800 control, 800 fixed. Paired drift and gap use control then
fixed. Level changes and audited source counts use 400 then 800 ppm.
All changes use fixed minus control. Volumes are water equivalent, except
the ice residual in physical ice m³. The JSON records each checkpoint
before rounding for the tables.
