# Sea level and land exposure on seed 982386171

## What the higher sea level covered

The tuned run lost 5.53 million km² of overlap-corrected exposed land.
Changing the waterline on the same terrain explains **3.58 million km²
(64.8%)**. Changes in the surface at fixed water level explain the other
1.95 million km². The original settings show a similar split.

| First to last 1 Myr mean | Original rifts | Tuned rifts | Tuned − original |
|---|---:|---:|---:|
| Sea-level rise (m) | 133.0 | 157.1 | +24.1 |
| Exposed area change (million km²) | −4.219 | −5.530 | −1.311 |
| Waterline contribution (million km²) | −2.847 | −3.582 | −0.735 |
| Fixed-level contribution (million km²) | −1.372 | −1.948 | −0.576 |
| Waterline share of net loss | 67.5% | 64.8% | −2.7 pp |

The waterline accounts for 56% of the *additional* loss in the tuned run.
That comparison includes the sensitivity of each coast to inundation.
The 24.1 m difference in rise alone does not identify the effect of rifting.

For each early and late pair, raise the level on the early terrain, then
separately lower it on the late terrain. On the tuned run the difference
between waterlines covers 3.76 million km² of early terrain or 3.41 million
km² of late terrain (67.9% or 61.6% of the loss). Averaging the two orders
shares the interaction equally. These are choices of reference surface,
not confidence limits. Both orders reconstruct the recorded change. The
fixed-level term includes changing elevations, plate footprints and overlap
weights. Neither term models the feedback of a fixed sea level over 20 Myr.

### Why the level rose

The [water solver](../../../../../backend/app/hydroclimate/eustasy.py)
holds the surface water inventory fixed and adjusts the level to fit the
liquid ocean into connected basins after accounting for ice and inland
water. The total stayed at 988.53 million km³ across the measured windows.

| Volume change (million km³) | Original | Tuned |
|---|---:|---:|
| Capacity lost at the early waterline | 43.861 | 49.162 |
| Water stored in additional glacier ice | 3.152 | 0.976 |
| Water released from other inland stores | 0.089 | 0.160 |
| Additional capacity filled by raising the waterline | 40.798 | 48.346 |

The later ocean could hold much less water at the old level. Net ice
and inland storage increased, offsetting part of the rise. No partial
fills occurred in the samples. The largest absolute solver residual was
under 4 km³. The tuned world's lost capacity is still 48.58 million km³
at the later reference level. Ignoring connectivity and ice displacement
gives 49.67 million km³ of lost geometric capacity at the early level.

At [ocean deposition 1](../../../../../backend/app/hydroclimate/erosion.py)
the model keeps the full calculated beach and marine deposit. Both arms
recorded zero new marine discard. Material on the seabed can reduce the
space available to water while still lying entirely below the shoreline.
The two arms hold deposition equal, so they cannot tell us how much basin
change deposition caused relative to tectonics, erosion or isostatic response.

### Why the displayed land series differs

[Grid land](../../../../../backend/app/stats.py) excludes visible lakes
and uses the existing ocean mask, including rules for closed basins.
Changing just the level in that classifier while freezing its water masks
attributes −0.267 of −0.935 pp in the control and −0.358 of −1.252 pp
in the candidate (both about 29%). This is sensitive to which mask is
frozen. In the candidate, the two orders give −0.144 and −0.573 pp.
A higher level cannot connect a new bay in a frozen mask. Use the corrected
physical area for the inundation estimate. The grid calculation does not
attribute changes in drainage, connectivity or lake cover.

### Where the capacity went

A separate [check of the saved terrain](basins.json) holds the waterline
at the fork's −2,276.03 m. It counts all depressions geometrically,
including disconnected ones, without adding ice. Capacity fell at every
1 Myr checkpoint in both arms. The following compares two snapshots
(86.06 and 105.06 Myr), independent of the window averages above.

| Change at fixed level | Original | Tuned |
|---|---:|---:|
| Submerged area (million km²) | +1.08 | +1.38 |
| Area-weighted mean water depth (m) | −153 | −174 |
| Geometric capacity (million km³) | −43.33 | −48.82 |
| Capacity below the first kilometre of water (million km³) | −44.87 | −50.76 |
| Remaining capacity in the upper kilometre (million km³) | +1.55 | +1.93 |
| Geometric capacity counting overlap once (million km³) | −42.97 | −48.43 |

The basins became shallower despite a growing submerged footprint.
The tuned arm lost 52.47 million km³ of capacity above nodes classified as
continental, offset by a 3.65 million km³ gain above oceanic nodes.
Oceanic submerged area grew by 9.68 million km². Node classes and
footprints change over time, so these are changing populations. The
breakdown cannot show that the same continental floor rose, or that
sediment alone filled it. The next diagnostic should measure capacity at
one fixed level before and after tectonic remapping, column updates,
erosion and deposition, recording conversions between crust classes.

### Reproduction

The [window results](attribution.json) use steps 1–100 and 1901–2000.
Both 100-step restarts matched the original endpoint windows without a
continuous fallback. All 400 observations matched the recorded age,
plate count and sea level exactly, corrected area within 0.01 km² and
grid fraction within 1e−8 pp. Runtime was 1,607 s for the control and
1,629 s for the candidate. Peak RSS was 1.84 and 1.88 GB. Neither launch
detected another run. The later depth diagnostic overlapped a corpus build.

Use the original SAVE, the [paired trial](../README.md) output AB and a
new OUT directory. DRIVER points to the absolute path of
[the window probe](../../../../../bin/debug/attribute_sea_level_982.py).
Use the corresponding trial model trees in sequence.

```sh
# Candidate tree
PYTHONPATH=backend backend/.venv/bin/python "$DRIVER" "$SAVE" "$AB" "$OUT" experiment
# Baseline tree
PYTHONPATH=backend backend/.venv/bin/python "$DRIVER" "$SAVE" "$AB" "$OUT" control
# Candidate tree
backend/.venv/bin/python bin/debug/score_sea_level_982.py "$OUT" > attribution.json
PYTHONPATH=backend backend/.venv/bin/python bin/debug/profile_basins_982.py "$SAVE" "$AB" > "$OUT/profiles.json"
```

## Plan before replay

Use the [paired trial](../README.md) and the same 100 equally weighted
10 kyr steps per first and last window (steps 1–100 and 1901–2000).
Replay each window from the original or its exact step-1900 checkpoint.
Require agreement with the recorded year, plate count, level, grid fraction
and corrected land area. If reloading changes the path, rerun continuously
from the fork to recover that window.

For each matched pair, measure overlap-corrected area on both terrains
at both water levels. Average the effects of changing level on the two
terrains, then assign the remaining difference to surface change at fixed
level. Report both orders to reveal shoreline sensitivity. Expect a
negative contribution exceeding half of net loss. Require reconstruction
within 0.01 km². Compare this result with grid classification using each
snapshot's frozen lake and connectivity masks. This is an instantaneous
exposure calculation. It cannot predict how erosion, climate and deposition
would evolve in a simulation with a fixed ocean level.

Check whether the recorded rise accompanies a decrease in connected
liquid capacity at the earlier level, or a release of stored water from
glaciers, lakes and rivers. Compare the two volume changes at the earlier
level with their sum, the volume needed to reach the later level on the
later terrain. Check for inventory changes, residuals and partial fills.
Expect capacity change to dominate. Treat the two time windows as paired
measurements on a single world, with no independent seed replication.
