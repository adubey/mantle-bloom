# When does each continent depart from the reconstruction?

## Test fixed before scoring

Compare the reconstructed control and the full-strength Atlantic run to
Earth at 200 minus elapsed Myr, every 10 Myr including both endpoints.
Exclude the incomplete half-strength run. Count land intersection over
union on the existing half-degree maps with spherical area weights and no
post-hoc rotation. Use Merdith coastlines for the outline comparison and
the positive elevations in the separate Scotese and Wright reconstruction
for a dry-land sensitivity check. Compare the two references to one another.
These models may differ in reference frame as well as shoreline placement.

Treat a continent as diverging at the first of two consecutive checkpoints
with a median site error of at least 1,000 km. This is a descriptive flag
for a continent-scale positional error. Also test 500 km and 1,500 km.
Measure distance along the shorter great circle to the corresponding
Merdith position. Track seven inland sites per continent, with three
additional Indian sites reported separately because of India's long
independent motion. Use the same site groups and the same thresholds in
both runs. A crossing dates the first sustained large mismatch at this
sampling interval, not the first difference in velocity.

The previous tests used modern destinations throughout. The new test
asks how long the model follows the reconstructed route. We expect
the early advantage of the shared initial map to erode, and the fitted
Atlantic opening to risk overshoot. The starting reconstruction, younger
rift information and fitted modern distances limit independence.

## Results

At 180 Ma the control already puts Australia 1,255 km and Antarctica
1,067 km from their reconstructed positions by the median site measure.
In the tuned run those errors fall to 948 and 924 km, but North America's
rises from 785 to 1,310 km. By 150 Ma all regions in both runs have
crossed the 1,000 km threshold. Both simulations make errors early,
well before their closest matches to today's map.

Across the 52 sites the mean error at 0 Ma falls from 6,669 km to
5,025 km with tuning. South America accounts for much of the improvement.
The tuned run ends farther from the reconstructed positions in Europe,
Asia, India and Australia by the regional median. Global overlap gives
credit for any land in the right place, regardless of where it began.

### How sensitive are the dates?

Ages are millions of years before today. A larger age means earlier
divergence. Each column applies the same two-sample rule. Commit
`33a52bc7` records the thresholds before scoring.

| Region | Control 500 km | Tuned 500 km | Control 1,000 km | Tuned 1,000 km | Control 1,500 km | Tuned 1,500 km |
|---|---:|---:|---:|---:|---:|---:|
| North America | 180 Ma | 190 Ma | 170 Ma | 180 Ma | 160 Ma | 170 Ma |
| South America | 180 Ma | 180 Ma | 170 Ma | 170 Ma | 160 Ma | 160 Ma |
| Africa | 180 Ma | 170 Ma | 150 Ma | 160 Ma | 140 Ma | 150 Ma |
| Europe | 180 Ma | 180 Ma | 170 Ma | 170 Ma | 170 Ma | 160 Ma |
| Asia | 180 Ma | 180 Ma | 170 Ma | 170 Ma | 170 Ma | 160 Ma |
| India | 180 Ma | 180 Ma | 180 Ma | 170 Ma | 160 Ma | 170 Ma |
| Australia | 180 Ma | 180 Ma | 180 Ma | 170 Ma | 170 Ma | 170 Ma |
| Antarctica | 180 Ma | 180 Ma | 180 Ma | 170 Ma | 170 Ma | 170 Ma |

Africa crosses last at 1,000 km in both simulations. The ranking depends
on the threshold. At 500 km all control regions cross together at 180 Ma.
At 1,500 km India crosses earlier in the tuned run, reversing the small
delay seen at 1,000 km. Excluding sites underwater at each sample in an
additional check leaves all the 1,000 km crossing dates unchanged.

### How far did the sites move from their targets?

Median great-circle errors in km, shown as **control / tuned**. The
reference age runs from the start down to the present. Asia excludes
the three Indian sites.

| Age (Ma) | N. America | S. America | Africa | Europe | Asia | India | Australia | Antarctica |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 200 | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 |
| 190 | 334 / 568 | 357 / 291 | 376 / 283 | 267 / 191 | 298 / 160 | 460 / 259 | 434 / 268 | 472 / 304 |
| 180 | 785 / 1310 | 740 / 662 | 579 / 370 | 807 / 516 | 921 / 578 | 1033 / 931 | 1255 / 948 | 1067 / 924 |
| 170 | 1312 / 2062 | 1328 / 1264 | 667 / 625 | 1626 / 1002 | 1780 / 1288 | 1423 / 1617 | 1891 / 1607 | 1551 / 1535 |
| 160 | 1777 / 2677 | 1769 / 1860 | 961 / 1126 | 2471 / 1600 | 2689 / 2067 | 1994 / 2252 | 2411 / 2193 | 2108 / 2064 |
| 150 | 2577 / 3650 | 2349 / 2467 | 1187 / 2088 | 3448 / 2319 | 3829 / 3228 | 2617 / 2781 | 2864 / 2616 | 2688 / 2587 |
| 140 | 2502 / 3916 | 2978 / 3018 | 2111 / 2425 | 3694 / 2560 | 3795 / 3196 | 3592 / 3324 | 3368 / 3097 | 3501 / 2986 |
| 130 | 2222 / 3964 | 3378 / 3701 | 3077 / 2759 | 4127 / 2978 | 3715 / 3233 | 4480 / 3997 | 3691 / 3658 | 4198 / 3414 |
| 120 | 2227 / 3979 | 3843 / 4139 | 3844 / 3125 | 4629 / 3370 | 3482 / 3455 | 5359 / 4839 | 4166 / 4173 | 4613 / 3793 |
| 110 | 2323 / 3919 | 3915 / 3916 | 4782 / 3548 | 5206 / 4026 | 4017 / 3953 | 6132 / 5303 | 4631 / 4251 | 5129 / 4027 |
| 100 | 2478 / 3666 | 4016 / 3670 | 5671 / 3903 | 5694 / 4783 | 4495 / 4401 | 6849 / 5544 | 5109 / 4180 | 5772 / 4074 |
| 90 | 2816 / 3467 | 4097 / 3329 | 6330 / 4346 | 6234 / 5536 | 5036 / 5018 | 7039 / 5727 | 5133 / 4452 | 6096 / 4035 |
| 80 | 3320 / 3489 | 4176 / 2999 | 6618 / 4994 | 6807 / 6345 | 5558 / 5591 | 6997 / 5981 | 5161 / 4843 | 6186 / 3844 |
| 70 | 3799 / 3624 | 4544 / 2718 | 7135 / 5621 | 7183 / 6935 | 5856 / 5924 | 6838 / 6315 | 5007 / 5045 | 6625 / 3989 |
| 60 | 4400 / 3800 | 4913 / 2461 | 7738 / 6128 | 7428 / 7164 | 6066 / 6099 | 6348 / 5991 | 4884 / 4880 | 6833 / 4021 |
| 50 | 4822 / 4080 | 5499 / 2201 | 8435 / 6650 | 7588 / 7615 | 6170 / 6193 | 6168 / 5977 | 4709 / 4609 | 7126 / 4148 |
| 40 | 5195 / 4400 | 6147 / 2049 | 8980 / 7392 | 7680 / 7958 | 6201 / 6355 | 5981 / 5855 | 4518 / 4154 | 7370 / 4337 |
| 30 | 5471 / 4368 | 6912 / 2029 | 9928 / 7572 | 7446 / 7858 | 6014 / 6275 | 5792 / 5811 | 3971 / 3799 | 7591 / 4939 |
| 20 | 5691 / 4316 | 7546 / 2074 | 10437 / 7464 | 7423 / 7862 | 5850 / 6333 | 5787 / 6002 | 3265 / 3404 | 7483 / 4990 |
| 10 | 5756 / 4107 | 8234 / 2103 | 10495 / 7754 | 7263 / 7676 | 5571 / 6260 | 5548 / 5904 | 2837 / 3279 | 7688 / 5182 |
| 0 | 5670 / 3840 | 9065 / 1929 | 10860 / 7596 | 6795 / 7148 | 5148 / 5927 | 5546 / 5860 | 2504 / 3349 | 7906 / 5784 |

## What the maps and sites measure

We used the [reconstructed control](pangaea200.md) and the
[full-strength Atlantic calibration](atlantic.md). Both start at 200 Ma
with seed 6, node density 1, climate updates off and 1 Myr steps. Neither
uses the intermediate reference maps as motion targets. The tuned run
uses a 145 Ma margin projected onto the starting map and a fixed flow
calibrated using the control and modern distances. The 80 Myr half-strength
experiment remains unfinished.

We replayed the saved starts using the simulator from `05dcce97`. The
control took 739 seconds and the tuned run 846 seconds. At all 42 samples
we matched every pixel of the archived land mask and all coordinates of
the original 15 markers exactly. The control had at least 51 of the 52
sites on dry land throughout the sampled history, the tuned run at least
49. The new sites affect only the measurements. Use that simulator revision
when reproducing the archived trajectories. A later solver may give a
different run, which the replay check will reject.

* **GPlates.** We used pyGPlates 1.1.0 to rotate and rasterise the filled
  modern coastline polygons in [Merdith et al. (2021) v1.2.4](https://zenodo.org/records/13635864).
  Each site follows the finite rotation for its modern static polygon
  in the model's default frame. All 52 sites fall inside those outlines
  at all 21 ages. The 200 Ma raster matches the preset cell for cell.
  The simulated land mask samples the nearest terrain node above or below
  sea level on a coarser mesh, which loses coastline detail even at the start.
* **Dry land.** We used the matching ages from [Scotese and Wright
  (2018)](https://www.earthbyte.org/paleodem-resource-scotese-and-wright-2018/).
  We classified elevations above zero as land at the nearest one-degree
  node. At the date line we used the −180° column. Where the south pole
  is missing we used the last available latitude. We used each source's
  own geographic frame. Differences include sea level, coastlines,
  resolution and plate positions. Neither map is an observation of ancient
  Earth. Both sets of maps are adaptations under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
* **Overlap.** The [21 map comparisons](../../docs/model-comparisons.md#when-did-the-continents-diverge)
  use a 720 × 360 equirectangular grid, north at the top and 0° longitude
  at the centre. Each cell contributes its area, proportional to the
  cosine of its centre latitude. The score divides the area of shared
  land by the area that either map shows as land. It cannot distinguish
  two continents that trade places. The [modern-only comparison](pangaea200.md) uses Natural Earth
  and 100,000 equal-area samples.
* **Sites.** We retained the original 15 sites, split Eurasia into Europe
  and Asia and added 37 sites. Before scoring, three candidates that
  started in water moved inland in South America and Europe. All sites
  started dry in both worlds. Each site rides its nearest plate through
  one step, then takes the nearest carrier again. A site can change
  carrier or end up underwater. We keep it in the sample either way.
  This measures local transport and includes any common drift of the
  whole globe. The sites sample interiors unevenly and do not estimate
  a continent's area or rigid rotation.

## Reproduce

Use the [separate pyGPlates environment and Merdith archive](plates.md#reproduce).
Generate the two [completed runs](atlantic.md#reproduce) or reuse their
archived starting saves and 10 Myr samples. Set `CONTROL` and `ATLANTIC`
to the `reconstructed` and `atlantic` subdirectories. Use a fresh directory
in `OUT` for these comparisons. Keep full rasters, archives, trajectories
and the GIF outside Git. Check the [compute budget](../../.agents/skills/compute-budget/SKILL.md)
before each run and run them sequentially.

```sh
.venv-plates/bin/python bin/debug/pangaea_ages.py "$DATA/Merdith.zip" "$OUT"
curl -fL 'https://www.earthbyte.org/webdav/ftp/Data_Collections/Scotese_Wright_2018_PaleoDEM/PaleoDEMS_long_lat_elev_csv_v2.zip' -o "$OUT/PaleoDEM.zip"
export PYTHONPATH=backend
backend/.venv/bin/python bin/debug/pangaea_tracks.py "$CONTROL" "$OUT"
backend/.venv/bin/python bin/debug/pangaea_tracks.py "$ATLANTIC" "$OUT"
backend/.venv/bin/python bin/debug/pangaea_history.py "$OUT" "$CONTROL" "$ATLANTIC" \
  --scores analysis/issue1191/ages.json
backend/.venv/bin/python bin/debug/pangaea_atlas.py "$OUT" "$CONTROL" "$ATLANTIC" \
  docs/data/pangaea-ages --scores analysis/issue1191/ages.json --gif "$OUT/ages.gif"
```

The extractors check both archive hashes. The [Merdith hash](../../bin/debug/pangaea_extract.py)
also pins the preset. The [PaleoDEM archive](https://www.earthbyte.org/webdav/ftp/Data_Collections/Scotese_Wright_2018_PaleoDEM/)
has SHA-256 `db43e6261411ff468c9030ca240778a73f224bf34bf8186c735477e41454c873`.
The [scores](ages.json) contain modern longitude and latitude, rotation IDs,
individual errors in site order, dry counts, zero-based submerged site
indices, all three thresholds and all
map scores. Site errors use a 6,371 km radius. Distances and medians round
to kilometres. The test uses unrounded distances.
