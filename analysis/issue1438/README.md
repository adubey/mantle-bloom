# Where water goes when cold ice has no route to a margin

**All 25 sources lead to five cold surface depressions. Each basin has a
spill outlet.** The ground rule withholds those edges during the ice search
because it sees zero water height above an ice-covered sink. Later in the same
interval the lake solver exports overflow through those outlets.

This is a mismatch between two routing rules. [RFC 0015 D8](../../rfc/0015-frozen-water-in-physical-units.md#d8-meltwater-rivers)
expects margin delivery and specifies filling warm hydraulic lows. It leaves
cold surface lows unspecified. The search correctly follows the edges it gets.
The implementation falls short of D8's delivery goal because it uses a
water-height test that the covered sink cannot satisfy here. Grid resolution
changes which pits occur. Both grids exhibit the limitation.

**Keep [#1436](https://github.com/adubey/mantle-bloom/issues/1436) on hold.**
Ordinary routing already sends nearly all the extra first-interval supply
to the ocean. Sending it there directly mostly removes a short delay.
The gap measures sensitivity to that small perturbation. A change to
the cold-ice rule could send water somewhere else entirely. The
largest year-1,000 gap change was 0.631 mm in these runs, with a larger
temporary shift. This comparison cannot bound retention or refreezing.

In a separate RFC experiment, compare the existing basin spill edges with
spill levels computed on the cold ice surface itself. Distinguish fully ice-covered pass-through basins
from exposed basins that could retain water. Simply bypassing their storage
test risks draining a lake before it fills. Require acyclic margin delivery or
explicit accounting for retention. The lesson still needs a freshly prepared
pair passing every gate, including zero unresolved water at both intervals.
This investigation leaves the simulator and lesson unchanged.

| Density | Pit node | Sources at both ppm | Lowest neighbour above pit at 400 / 800 ppm (m) |
|---|---:|---:|---:|
| 4 | 92913 | 10 | 80.58 / 80.80 |
| 4 | 93426 | 4 | 15.18 / 15.26 |
| 4 | 93583 | 5 | 160.08 / 160.09 |
| 2 | 37478 | 1 | 31.96 / 32.03 |
| 2 | 46095 | 5 | 92.84 / 92.83 |

These are first-100-year measurements. Only 37478 is in the Arctic. It has one
ice-free neighbour, but even the lowest neighbour is uphill. The other 24 sources
are in Antarctica. Across all 112 intervals in 16 runs, the same source indices
per grid led to the same set of strict pits. No attempted path encountered a
flat, a cycle or a thawed bed. This distinguishes the flow rule (principle 8)
from a disconnected search for warm outlets. The grids have different settled
states, so their difference cannot isolate a resolution effect.

## Two different routes

The [ice solver](../../backend/app/hydroclimate/hydrology.py) searches backwards
from valid exits. On ice frozen to its bed, `_ice_surface_flow_target` picks the
lowest strictly lower neighbour on bed elevation plus local ice thickness. When
there is none, the solver tries the ground target. That target comes from a
different surface, bed plus cell-mean depth on visible ice, with channel
preference and possible spill redirection. A depression is only one event in a
path. Its fallback can escape, be absent or point back into the path.

On thawed beds, `_glacier_water_targets` can search several neighbours and fill
lows in hydraulic potential. A cold cell contributes only its chosen edge. If
the search never reaches it, its head stays infinite and its final target stays
−1. This applies to every upstream source too. The failed path describes what
the search tried. The water itself enters ordinary routing **at each source**.

For instance, in the density 4, 400 ppm control, node 92849 at 595.60 m points
to 92913 at 515.02 m. Every neighbour of 92913 is at least 595.60 m high and its
ground target is −1. The [two-cell test](../../backend/unit_tests/test_probe_cold_drainage.py)
keeps the measured surfaces and fallback edges. Both cells remain unresolved.
A unit of input at 92849 stays there until ground routing takes it. Another
source, 93527, tries 93583 on ice but follows 93469, 93411, 93353 and 93293 to
93232 on the ground. The ground pass uses floor-drain targets before the lake
solve. A final spill map would give a different account.

### Why the fallback is missing

At all five sinks the lowest ground neighbour is higher than the sink. The
[ground flow rule](../../backend/rust/src/hydrology.rs) can redirect a sink
when its elevation plus water offset reaches the filled elevation.
Covered cells have no lake column by construction. `CellHypsometry.mean_depth`
gives them zero depth and `level_from_depth` returns their own elevation.
`compute_hydrology` also excludes them from the opening water offset.
Removing that exclusion alone would still leave **0 m** at each pit
at both concentrations. The table shows
the resulting first-interval test in metres (400 / 800 ppm), before lake
routing can replace the targets.

| Pit | Ground elevation | Filled elevation | Spill target | Target during ice search |
|---|---:|---:|---:|---|
| 92913 | 89.52 / 89.57 | 1350.33 / 1352.43 | 93475 | Ice, finite route |
| 93426 | 364.50 / 365.10 | 1630.38 / 1634.18 | 93424 | Ice, finite route |
| 93583 | 395.15 / 395.57 | 1350.33 / 1352.43 | 93475 | Ice, finite route |
| 37478 | 43.19 / 43.21 | 74.17 / 74.17 | 37427 | Off ice |
| 46095 | 355.69 / 351.45 | 1138.54 / 1138.38 | 46135 | Ice, finite route |

Thus every candidate leads off ice or to an already resolved node in the
observed graph. A basin outlet can be nonlocal and uphill from the sink.
At 400 ppm the four Antarctic rims stand 783–1,266 m above their sinks on
the ground graph and above the corresponding ice surfaces. The Arctic rim
is 31 m above the ground sink. The model passes water through ice-only
basins without filling them to these heights. This accounting convention
alone cannot justify a physical surface route.
The direct-export experiment below never activates these edges.

The partly exposed density 4 basin illustrates the difference between a
cell and a basin. Its wet exposed cells opened at 1,353.45 m, using the
persisted water column and the terrain supplied to the lake solve. The
first 100-year rims were 1,350.33 m at 400 ppm and 1,352.43 m at 800 ppm.
The exposed water was already above both rims, yet the covered sinks
could not activate their spill edges. With 250-year intervals the opening
level was the same but the rims were 1,354.01 and 1,350.31 m respectively.
The 400 ppm case therefore opened below its rim. A test based on the
whole basin's opening level would distinguish these cases and still
leave the ice-only basins without a water level to compare.

## Water accounting

The first 100 years give the following [source ledger](../../backend/app/hydroclimate/hydrology_routing.py)
in km³ of water. Rain on ice plus ice release enters once. Ice release includes
surface and basal melt in water equivalent. Bare-ground snowmelt and calving
are outside this ledger. The last four columns partition the input at the
first river pass. Non-lake land settlement was zero.

| Density | ppm | Rain | Release | Lake supply | New river storage | Transit loss | Ocean export |
|---|---:|---:|---:|---:|---:|---:|---:|
| 4 | 400 | 111370.674 | 1457154.646 | 196692.688 | 33.882 | 67962.437 | 1303836.313 |
| 4 | 800 | 131078.053 | 1602359.646 | 230860.555 | 35.819 | 72709.286 | 1429832.039 |
| 2 | 400 | 96750.025 | 1423555.296 | 331277.953 | 19.220 | 37569.353 | 1151438.795 |
| 2 | 800 | 114233.475 | 1545345.653 | 389317.291 | 20.142 | 42450.358 | 1227791.337 |

The next table isolates a **subset** of those inputs. Replaying the two
disjoint parts at the control discharge preserves each reach's residence time.
Their sum reproduces every destination (principle 6). No tagged water went
directly to sea, settled on unowned land, stalled in a river cycle or incurred
transit loss on this pass. Values below are rounded independently in km³.

| Density | ppm | Tagged rain | Tagged release | Unresolved | Held in rivers | Into ice-only basins | Into exposed basin |
|---|---:|---:|---:|---:|---:|---:|---:|
| 4 | 400 | 462.255 | 2383.210 | 2845.465 | 0.112 | 714.188 | 2131.165 |
| 4 | 800 | 581.337 | 4261.921 | 4843.258 | 0.171 | 1412.686 | 3430.401 |
| 2 | 400 | 224.832 | 962.495 | 1187.328 | 0.033 | 1187.295 | 0 |
| 2 | 800 | 288.354 | 1979.244 | 2267.598 | 0.060 | 2267.538 | 0 |

[Lake transfers](../../backend/app/hydroclimate/lakes.py) show that each fully
ice-covered receiver exported its whole supply once. At density 4 the basin
at 93426 exported at 93424. At density 2 the basins at 46095 and 37478 exported
at 46135 and 37427. Replaying these tags on the control overflow network gave
714.149 / 1412.623 km³ to the ocean at density 4 and 1187.249 / 2267.463 km³
at density 2 (400 / 800 ppm). Rivers held the remainder, with zero transit loss
and zero ocean credit lacking a located outlet.

At density 4 the basin receiving water at 92913, 93232 and 93583 also had
exposed area. It spilled through 93475. Once the water mixes there or carries
over in a river, the model loses its source identity. A paired difference
measures the **change in total flow** through this system.

| Density | ppm | Extra lake overflow in control (km³) | Extra overflow reaching ocean (km³) |
|---|---:|---:|---:|
| 4 | 400 | 2845.371 | 2845.313 |
| 4 | 800 | 4843.111 | 4843.018 |
| 2 | 400 | 1187.301 | 1187.263 |
| 2 | 800 | 2267.547 | 2267.482 |

In each first interval at both step sizes the entire change in lake supply
appeared as overflow. Lake storage, ice transfer, evaporation and sublimation
showed no measurable change. No outlet's overflow decreased. The lake supply
difference includes up to 0.024 km³ of other flows because changing discharge
changes river travel time. This also explains why replaying the extra overflow
at fixed discharge gives a slightly different export from subtracting the two
solved exports. These downstream flows must never be added to the inputs.

## Paired sea levels

The ocean arm removes only unresolved deposits before ground routing and
records them once as external ocean export. It never edits a water store or
sea level directly. The [sea-level solver](../../backend/app/hydroclimate/eustasy.py)
subtracts counted stores from fixed total water. A change in storage or later
feedback can move the shoreline. Gross throughput alone cannot predict it.

| Density | Interval (yr) | 400 ppm control drift (m) | Control gap (m) | Ocean gap (m) | Gap change (mm) |
|---|---:|---:|---:|---:|---:|
| 4 | 100 | −0.080158 | +0.664984 | +0.665615 | +0.631 |
| 4 | 250 | −0.124420 | +0.570855 | +0.570855 | <0.001 absolute |
| 2 | 100 | +0.283260 | +0.550956 | +0.550956 | <0.001 absolute |
| 2 | 250 | +0.030270 | +0.891000 | +0.891000 | <0.001 absolute |

Each gap is 800 minus 400 ppm at year 1,000. Each change is ocean minus
control, calculated before rounding. At density 4 with 100-year intervals,
the gap change stayed below 0.001 mm through year 700 and reached +7.094 mm at year 800, then −0.092 mm at 900.
At 800 the diverted warm arm had 2,631.7 km³ less net lake liquid storage
change that interval. Most of this reversed in the next interval. At 1,000
it had 236.1 km³ less glacier water and 1.3 km³ more in other counted stores
than its control. The paired run does not identify the particular lake threshold
or establish whether the feedback is numerically stable. The abrupt jump is
consistent with threshold amplification. The 0.631 mm endpoint is specific
to this trajectory. A similarly small unrelated perturbation could test how
much amplification occurs independently of the drainage choice.

The other three final changes fall below numerical resolution (principle 9).
The solver's per-level volume tolerance expressed over 360 million km² is
0.0114 mm at density 4 and 0.0230 mm at density 2. Four such tolerances give
comparison scales of 0.046 and 0.092 mm. They describe numerical scale only.
A shoreline discontinuity or feedback can amplify small changes. The extra
unresolved throughput at 800 ppm divided by that area is about 55 mm and
30 mm respectively. Treating it all as additional retained water ignores
repeated flow, timing and displaced storage. Neither that scale nor the
direct-export experiment bounds a different margin route.

## Checks and data

All 56 control checkpoints matched the archived levels to five decimal
places in metres, stored volumes to 0.01 km³ and unresolved volume to
0.001 km³. All four first-100-year source lists and volumes matched.
Each pair had identical climate field hashes, first-step resolved deposits
and opening inventory. No glacier depth guard fired. The lake depth cap
did bind on the denser grid and routed the overflow. Maximum absolute
inventory residual including openings was below 0.023 mm equivalent.
Each ice residual was within 10⁻⁶ of opening plus accumulation. The raw
glacier-source and land residuals matched the external diversion within
10⁻⁹ of input, with less than 8 m³ left in either account.

[Results](results.json) uses density–interval keys. Each checkpoint, cumulative array and list of maximum absolute ledger residuals
uses the order 400 control, 400 ocean, 800 control, 800 ocean.
`max_errors_m3` reports cubic metres after crediting direct export, with ice
in physical ice volume. `reference_engine` names the simulation baseline for
this experiment. Lengths and signed inventory residuals are in metres, other volumes in km³,
coordinates in degrees. `lake_liquid_change` is the interval change in lake liquid
storage for each arm. Source rows give the attempted ice path, actual
ground path, thermal state (`warm`), both elevations, attempted edge and
final target. At pits, `filled`, `offset` and `spill` record the opening spill test.
Transfers list receiving lake ID (null for export), target node
and volume. Handoff differences use control minus ocean. The `ice_only`
budget follows the identified tag, while `overflow` replays the signed
difference at fixed control discharge. `unlocated` is included in ocean export.

## Reproduction

The [plan](https://github.com/adubey/mantle-bloom/issues/1438#issuecomment-8169904846)
specified one intervention before the runs. The [probe](../../bin/debug/probe_cold_drainage.py)
uses the original [settled ETOPO 2022 inputs](https://github.com/adubey/mantle-bloom/blob/a539e366430a9ead034ef4776e5d6fcdefcc5454/analysis/issue1436/README.md).
The backend at `a6e19703` matches `7efa8734`. The saves use seed 1, climate density 4
and fixed-bed settlement. The probe accepts only these SHA-256 hashes.

| Node density | Settled save |
|---|---|
| 4 | `ff75a303ae9484dcc8b2e4659da56f0f64c2e9e17ca33f238a7c760ad8546bba` |
| 2 | `b5d62db4676768e8ae3aae92021042356892771b8e168e447a9975d8b2bedcb0` |

Set `SAVE_D4` and `SAVE_D2` to those files and `OUT` to a fresh private capture
directory. Run serially from the worktree root. Each arm restores the save,
sets composition with Earth background pressure, solves the opening sea level,
and holds one climate without a moisture warm start. Glacier march is on and
ice-age forcing is off. Each interval commits the water stores, carries the
hydrology cache for basal heat and solves sea level with partial fill enabled.

```sh
set -e
probe=bin/debug/probe_cold_drainage.py
for save in "$SAVE_D4" "$SAVE_D2"; do
  for ppm in 400 800; do
    for years in 100 250; do
      for arm in control ocean; do
        python3 bin/compute_budget.py check --run sim --gb 1.6
        backend/.venv/bin/python "$probe" run "$save" --ppm "$ppm" \
          --years "$years" --arm "$arm" --out "$OUT"
      done
    done
  done
done
backend/.venv/bin/python "$probe" compare "$OUT" --reference "$REFERENCE" --compact > "$OUT/comparison.json"
(cd "$OUT" && shasum -a 256 *.npz *.json > SHA256SUMS)
```

`REFERENCE` is the original #1436 capture directory with `run-<years>-<ppm>.json`
and `diagnostic-<ppm>.json` at its root and in `d2/`. Omit the optional
`--reference "$REFERENCE"` to compare the arms without checking the old captures.
Rebuilding from the ETOPO rasters creates a different archive. Treat it as
a separate experiment.
