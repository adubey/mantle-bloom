# What the original save records

The world takes 8,506 equal 10,000-year steps. It loses nine plates on net,
from 21 to 12. The decline is concentrated in the first 50.11 Myr. Over
the final 34.95 Myr the count stays at 12 or 13, with two rises and two
falls. This is compatible with a low-count equilibrium in that interval,
although too few events occurred to establish one.

| Change | Age (Myr) |
|---|---|
| +1 | 26.45, 56.44, 70.32 |
| −1 | 4.68, 14.70, 23.04, 36.27, 38.50, 45.75, 46.06, 47.81, 49.81, 50.11, 63.08, 78.75 |

Count changes cannot identify the mechanisms. In particular, a positive
change could reflect a fragment. Using the [slab scorer](../../../bin/debug/slab_scorer.py)
definition of at least 0.25 steradians, six plates are large and six are
small at 85.06 Myr. The largest has 43.86% of the sum of plate areas and
the top seven have 98.26%. All 12 meet the 2 Myr minimum age. Only plates
0, 2, 3, 4, 10 and 11 meet the [split size minimum](../../../backend/app/merge_split.py)
of 700 times density, or 2,800 cells here. The two rules are distinct even
though they identify the same six plates on this save.

| Time | Grid land | Overlap-corrected exposed area (million km²) | Sea level (m) |
|---|---:|---:|---:|
| Initial | 28.049% | 142.60 | 0 |
| 50.11 Myr | 36.911% | 187.63 | −1,549 |
| 75.06 Myr | 40.851% | 206.33 | −2,101 |
| 85.06 Myr | 40.246% | 203.99 | −2,276 |

The whole-history land increase is 12.20 percentage points (pp). During
the last 10 Myr the fitted slope is −0.057 pp/Myr. The largest one-step
grid jump is +1.802 pp at 44.93 Myr, immediately followed by −1.603 pp.
Exposure rises by 8.43 million km² as sea level drops 16.0 m and falls by
8.24 million km² on the rebound. Plate count does not change in those
steps. The grid excludes visible inland water whereas the direct plate
metric uses elevation relative to sea level. They need not move together.

The last 10 Myr show a four-step pattern. First differences in grid land
have a Pearson correlation of 0.848 with the change four steps later.
Both magma transport and gap filling use four-step schedules. That supplies
a timing hypothesis, not a causal attribution. A targeted follow-up could
measure land before and after each of these phases, erosion, lake routing
and sea-level adjustment around a jump. A late snapshot cannot reconstruct
the state just before the historical jumps.

The recorded marine sediment discard counter increases every step from
zero to 3.17825 billion km³ of continental material, equivalent to 28.30%
of initial continental stock. The [erosion code](../../../backend/app/hydroclimate/erosion.py)
books the continental fraction withheld from marine settling to this sink.
Live continental material falls from 11.232 to 8.228 billion km³. Other
sources and sinks act too. The save has no historical no-discard interval
for a controlled comparison. Its present erosion multipliers are ocean 2
and glacier 2. There is no complete historical slider log.

To reproduce, read `world.stats_history` in order. Use first differences
of `plate_count` and 100 times `land_fraction`, fit a line over the last
1,001 samples versus `elapsed_years / 1e6`, and compare
`total_land_area_dedup_km2` and `sea_level_m`. Divide the last continental
ledger's `discarded_marine_sediment_m3` by `initial_continental_m3`.
For the size distribution sum each plate's `node_areas_m2()` and divide
by squared planetary radius in metres.
