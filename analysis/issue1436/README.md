# Qualifying Earth for the ice and sea level lesson

## Qualified after the drainage fix

After [#1444](https://github.com/adubey/mantle-bloom/pull/1444), a fresh seed-1
ETOPO 2022 build at density 4 (`889a13fe`) settled after 4,200 model years.
The builder checked every measurement in that history. All four experiments
started at the same level of 20.99223 m. The 800 ppm climate was
1.126 °C warmer. This table shows changes from the shared opening at year 1,000.

| Interval (years) | CO₂ (ppm) | Sea (m) | Glacier water (km³) | Other stores (km³) | Liquid ocean (km³) |
|---:|---:|---:|---:|---:|---:|
| 100 | 400 | −0.28273 | +97,498 | +1,976 | −99,467 |
| 100 | 800 | +0.41643 | −168,636 | +2,821 | +165,819 |
| 250 | 400 | −0.44856 | +163,344 | −2,177 | −161,167 |
| 250 | 800 | +0.23755 | −93,865 | −1,906 | +95,773 |

The paired gap was +0.69916 m at 100 years and +0.68611 m at 250 years.
The difference of 0.01305 m between gaps is smaller than the change in
reference drift. Compare the two oceans at the same time. These experiments
support the direction of the difference, not a rate or an Earth forecast.

All 28 advances had zero unresolved drainage and zero ice removed by the
depth guard. No lake overflow was stranded and the absolute land budget
residual stayed below 7 m³ after routing. The maximum absolute
inventory residual was below 0.000012 m over 360 million km² and the
relative ice residual below 3 × 10⁻¹⁶. Preparation checked both source hashes.
A read-only replay verified the settled save hash and reproduced the [checkpoints](../../backend/app/data/ice_sea_lesson.json).
The [map extension](https://github.com/adubey/mantle-bloom/issues/1436#issuecomment-8178748873)
rebuilt Earth at `8163c426`. The maps retain the surface under each highlight
and use the solved sea level at the end of the step for the shoreline.
The same command emitted 22 maps, including
both copies of the opening globe. Every numeric checkpoint matched the
earlier build exactly. A replay from the new settled save reproduced every
map and measurement. See [lesson regeneration](../../docs/lessons.md) for commands.

## Earlier investigation before #1444

### Default ETOPO build

The original seed-1 Earth at node and climate density 4 **failed the drainage gate**.
On engine `7efa8734` the 800 ppm ocean finishes higher by 0.665 m at 100-year
intervals and 0.571 m at 250-year intervals. The reference itself moves −0.080 m
and −0.124 m respectively. Every run includes water with no resolved route from
ice to a margin. The water inventory closes, which alone cannot demonstrate that
the model routed the water (principle 6).

| Interval (model years) | CO₂ (ppm) | Mean (°C) | Final level (m) | Glacier water (km³) | Unresolved drainage over 1,000 years (km³) |
|---:|---:|---:|---:|---:|---:|
| 100 | 400 | 18.76 | 20.86664 | 12,558,281 | 28,476 |
| 100 | 800 | 19.88 | 21.53162 | 12,310,816 | 48,409 |
| 250 | 400 | 18.76 | 20.82238 | 12,579,376 | 28,486 |
| 250 | 800 | 19.88 | 21.39323 | 12,359,786 | 48,386 |

The largest absolute water residual was below 0.000012 m over 360 million km²,
the largest relative ice residual below 4 × 10⁻¹⁶. No glacier depth guard fired.
The [drainage diagnostic](../../backend/app/hydroclimate/hydrology.py) sums source
volume at ice nodes without a finite route. These volumes are not measured losses.

#### Reproduction

Use the [#1227 probe](https://github.com/adubey/mantle-bloom/blob/fc2eeec27f0865ecacaac1763917ceee2de6ccd9/bin/debug/probe_lesson_sea_level.py)
at `fc2eeec27` (same backend). Check compute capacity before each run. Set
`OUT` to a fresh capture directory and `PROBE` to that script.

```sh
backend/.venv/bin/python bin/debug/build_earth_save.py --cache-dir "$OUT/cache" --out "$OUT/earth-etopo2022.bloom"
backend/.venv/bin/python bin/debug/settle_water_world.py --save "$OUT/earth-etopo2022.bloom" \
  --out "$OUT/earth-etopo2022-settled.bloom" --history "$OUT/earth-etopo2022-settled.settle.json"
backend/.venv/bin/python "$PROBE" "$OUT/earth-etopo2022-settled.bloom" --years 100 --ppm 400
```

Repeat the probe at each interval and concentration above. Settlement took 4,200
model years with final-window lake and ice changes of 0.38% and 0.73%. The
opening sea level was 20.94680 m. SHA-256 identifies these particular saves.
The archive includes timestamps, so fresh builds can have different hashes.

| Input | SHA-256 |
|---|---|
| ETOPO 2022 bed, 60 arcseconds | `a2cc72f8a4292dee928f439069457cdefc1fba319876807c626edce40258ba7a` |
| ETOPO 2022 surface, 60 arcseconds | `9d27d4b8ea8e76977e2988bca667d7c8fa68b927355feffcddd6b4875a7fd08e` |
| Raw | `927ba271ec7943acb101afceeeeb763f44c7f85753652cda5145bdf658455a06` |
| Settled | `ff75a303ae9484dcc8b2e4659da56f0f64c2e9e17ca33f238a7c760ad8546bba` |

The earlier #1227 experiment settled an existing raw save (`a707bbd6…`).
Across the 66 plates, the stored elevation arrays have matching ZIP checksums
but 10 glacier depth arrays differ. Initial channel fields and caches also
differ. The ETOPO builder initializes rivers and ice during generation. This
comparison establishes different initial conditions without isolating the cause.

### Separate Earth at node density 2

The [approved second test](https://github.com/adubey/mantle-bloom/issues/1436#issuecomment-8169435197)
also failed drainage. Add `--node-density 2` to the build command above in a
separate directory. Keep climate density 4, seed 1, the same ETOPO grids and
all other settings. The 61,518-node build settled at 10,000 model years.
The last window changed lake water by 0.42% and ice by 0.23%.
The opening sea level was 18.96962 m. The reference moved +0.283 m and
+0.030 m at the two intervals.

| Interval (model years) | CO₂ (ppm) | Mean (°C) | Final level (m) | Glacier water (km³) | Unresolved drainage over 1,000 years (km³) |
|---:|---:|---:|---:|---:|---:|
| 100 | 400 | 18.78 | 19.25288 | 13,181,121 | 11,987 |
| 100 | 800 | 19.90 | 19.80383 | 12,944,685 | 22,788 |
| 250 | 400 | 18.78 | 18.99989 | 13,259,131 | 12,046 |
| 250 | 800 | 19.90 | 19.89089 | 12,919,621 | 22,754 |

The 800 minus 400 ppm difference is +0.551 m at 100 years per interval
and +0.891 m at 250. The size of the response depends on the interval
(principles 3 and 9). The largest absolute water residual including the opening
was below 0.000023 m and relative ice residual below 4 × 10⁻¹⁶. The initial
build logged one glacier depth guard with zero reported meltwater loss.
No glacier guard fired in the four scenario runs.

| Input | SHA-256 |
|---|---|
| Raw | `e55ef728e75be7ae5bbd9605f0c7747b8ea46e88f15148a72b13080b118e632c` |
| Settled | `b5d62db4676768e8ae3aae92021042356892771b8e168e447a9975d8b2bedcb0` |

### What the warning means

The model searches for a path to the ice edge using water pressure and
elevation beneath warm ice, and surface flow over cold ice. A cell with
no path stays a terminal in that search. The solver passes water deposited
there into ordinary ground routing at the same cell. The
[historical no-margin test](https://github.com/adubey/mantle-bloom/blob/a539e366430a9ead034ef4776e5d6fcdefcc5454/backend/unit_tests/test_hydrology.py#L203)
checks that handoff. Rain on ice and water released by ice both count.
Cumulative unresolved volume cannot be subtracted from the ocean or
converted directly into a sea-level error.

Neither grid qualified at that revision. The [investigation](../issue1438/README.md)
traced the 25 sources to five depressions in cold ice. Each had an outlet that
the ice search missed but the lake solver could use. The
[spill routing fix](../issue1442/README.md) cleared all 56 checkpoints on
the original saves. The fresh build above is the one used for the lesson.

For scale, read the last settlement interval from the settled save's
`hydrology_cache`. Divide `glacier_drainage.unresolved_m3` by
`glacier_meltwater_ledger.input_m3`. The default grid has 2,849 km³ out
of 1,527,157 km³ (0.187%) and the coarser grid has 1,192 km³ out of
1,480,154 km³ (0.081%). These are fractions of total throughput **during
that settlement interval**, not estimates of error in the net sea-level
difference. The [earlier routing investigation](../issue1019/README.md)
also distinguished delivery from finding a path to the margin.

### Locating the missing paths

The [first-interval probe](../../bin/debug/probe_ice_sea_drainage.py) observes the
existing diagnostic during the solve. It reproduced all four year-100 unresolved
volumes to the saved precision of 0.001 km³. Within each grid, both concentrations
affected the same source indices. **Every affected source was on ice frozen to
the bed**, with no glacier routing target. On the default grid all 19 were in
Antarctica (73–81° S, 29–91° E), with every neighbour on ice. At density 2
five were in Antarctica and one near 74.5° N, 101.7° E. These are locations
of sources, which may be upstream of the underlying obstruction.

| Node density | CO₂ (ppm) | Glacier source (km³) | Unresolved (km³) | Share |
|---:|---:|---:|---:|---:|
| 4 | 400 | 1,568,525 | 2,845 | 0.181% |
| 4 | 800 | 1,733,438 | 4,843 | 0.279% |
| 2 | 400 | 1,520,305 | 1,187 | 0.078% |
| 2 | 800 | 1,659,579 | 2,268 | 0.137% |

Check out `a539e366` for this historical probe. For each grid and ppm, run the
following on the corresponding settled save.

```sh
python3 bin/compute_budget.py check --run sim --gb 1.1
backend/.venv/bin/python bin/debug/probe_ice_sea_drainage.py "$OUT/earth-etopo2022-settled.bloom" --ppm 400
```

The relative residual in the glacier-source ledger was below 10⁻¹⁶ in each
first interval. This checks total delivery, storage and losses together. It
does not isolate the destinations of just the water without a path through ice.
