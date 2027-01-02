# Following GPlates from Pangaea to the present

## Results through 0 Ma

The winning sequence was `CCCCCAAACACCCCACCCAC`. At 150 Ma its prefix
was the earlier winner `CCCCC`. From then on it used six A intervals and
nine C intervals. The background field changed each interval. A returned
rift capacity and slab pull to the starting values. C multiplied capacity
by four and set the pull fraction to 0.18. The only random mergers
deferred on this path were the two previously recorded choices for
plates 2 and 4 after 24 and 26 Myr. Neither B nor any additional merger
veto appears on the final path. We have not isolated the effect of each
intervention on this 200 Myr outcome.

At 130, 80 and 10 Ma the final winner's ancestor ranked second. Keeping
two histories made these continuations available. The best final path
had cumulative loss 9.415, compared with 9.436 for the runner-up.
The earlier [50 Myr result](beam.md) alone gave no evidence for retaining
a second path. The full experiment shows how a decision that improves
the current checkpoint can eliminate a promising continuation.

| Run | Loss over 20 intervals ↓ | Final land overlap | Final mean site error | Last vector error | Final boundary F1 |
|---|---:|---:|---:|---:|---:|
| Matched control | 33.619 | 22.5% | 5,986 km | 5.69 cm/yr | 35.9% |
| Archived original control | 35.178 | 18.2% | 6,669 km | 5.63 cm/yr | 30.9% |
| Archived fixed Atlantic flow | 30.923 | 17.9% | 5,025 km | 5.23 cm/yr | 30.5% |
| Guided search | 9.415 | 42.9% | 990 km | 2.88 cm/yr | 39.1% |

The matched control uses the same checkpoint reloads and simulator
revisions as the search. The two archived experiments stepped without
those reloads on an earlier build. The 0 Ma GPlates overlap of stationary
200 Ma outlines was 19.5%. The separate PaleoDEM dry-land target gave
42.0% overlap for the guided simulation and 21.4% for the matched control.

### The selected trajectory

Each row compares the winning history to Earth at the same age. The
control column gives the GPlates land overlap of the matched control.
The northern and southern columns show **simulated / reconstructed**
distance between inland sites. The final column measures submerged
oceanic crust along the southern transect in the simulation.

| Age (Ma) | Choice | Control | Guided | Mean error (km) | North (km) | South (km) | Southern oceanic crust (km) |
|---:|:---:|---:|---:|---:|---:|---:|---:|
| 190 | C | 69.6% | 80.8% | 39 | 3,325 / 3,270 | 1,437 / 1,437 | 0 |
| 180 | C | 56.7% | 77.3% | 31 | 3,314 / 3,297 | 1,437 / 1,437 | 0 |
| 170 | C | 47.1% | 74.2% | 91 | 3,474 / 3,324 | 1,437 / 1,437 | 0 |
| 160 | C | 40.6% | 72.5% | 134 | 3,478 / 3,351 | 1,437 / 1,437 | 0 |
| 150 | C | 33.6% | 68.4% | 234 | 3,527 / 3,378 | 1,437 / 1,437 | 0 |
| 140 | A | 30.2% | 68.0% | 267 | 3,754 / 3,467 | 1,437 / 1,465 | 0 |
| 130 | A | 26.8% | 66.1% | 344 | 3,880 / 3,629 | 1,437 / 1,522 | 0 |
| 120 | A | 23.9% | 61.4% | 426 | 4,221 / 3,795 | 1,437 / 1,588 | 0 |
| 110 | C | 22.2% | 55.8% | 471 | 4,072 / 3,962 | 1,363 / 1,851 | 0 |
| 100 | A | 21.6% | 55.1% | 476 | 4,283 / 4,131 | 1,329 / 2,194 | 0 |
| 90 | C | 19.8% | 51.3% | 535 | 4,682 / 4,300 | 1,207 / 2,578 | 0 |
| 80 | C | 17.6% | 49.5% | 607 | 4,622 / 4,479 | 1,307 / 3,016 | 99 |
| 70 | C | 15.8% | 46.7% | 621 | 4,533 / 4,681 | 1,350 / 3,525 | 75 |
| 60 | C | 15.5% | 44.6% | 681 | 5,110 / 4,926 | 1,304 / 3,874 | 0 |
| 50 | A | 17.3% | 44.2% | 767 | 5,259 / 5,226 | 1,363 / 4,229 | 99 |
| 40 | C | 18.8% | 44.0% | 767 | 5,763 / 5,471 | 1,228 / 4,643 | 123 |
| 30 | C | 20.3% | 44.1% | 879 | 6,412 / 5,690 | 942 / 5,116 | 0 |
| 20 | C | 20.7% | 42.2% | 923 | 6,648 / 5,901 | 858 / 5,569 | 0 |
| 10 | A | 21.5% | 40.6% | 922 | 6,514 / 6,172 | 734 / 5,988 | 0 |
| 0 | C | 22.5% | 42.9% | 990 | 7,242 / 6,412 | 531 / 6,342 | 0 |

### Regional position errors

Thirty-eight of the 52 sites finished within 1,000 km of their modern
positions. Fifty finished on dry land. The median error across all
sites was 532 km. Two regions met the sustained divergence criterion.
India briefly exceeded the threshold at 100 Ma, dropped below it at
90 Ma and first met the two-sample rule at 60 Ma.

| Region | Median error at 0 Ma | First sustained error ≥1,000 km |
|---|---:|---:|
| North America | 203.1 km | — |
| South America | 516.3 km | — |
| Africa | 1,694.1 km | 100 Ma |
| Europe | 320.3 km | — |
| Asia excluding India | 719.5 km | — |
| India | 2,355.3 km | 60 Ma |
| Australia | 155.4 km | — |
| Antarctica | 743.5 km | — |

The global score hides a large error in the South Atlantic. The South
American and African landmarks ended 2,363 and 5,090 km from their
individual targets. Both ended near 26° S, 28° W. No sampled southern
transect crossed more than 123 km of submerged oceanic crust. At the
last four checkpoints it crossed none. The northern transect crossed
3,621 km at 0 Ma. The [map](../../docs/data/pangaea-beam200.png) marks
the southern pair in yellow. The [time series](../../docs/data/pangaea-beam200-history.png)
shows how these distances compare with the earlier runs.

### Numerical exception and verification

The transition from 20 Ma to 10 Ma failed on path
`CCCCCAAACACCCCACCBB` when NumPy's least-squares SVD failed to converge
in the coupled plate-motion solver. Retrying the round from the same
checkpoints produced the same failure. The harness now records the
failed branch and its stack without a loss value. Five siblings scored
at that age and the two lowest cumulative losses continued. Across
the whole experiment, 116 of 117 candidates scored. We do not know how
the omitted branch would have ranked. The solver and the scoring rule
were unchanged. A failed control or replay still stops the run.

All 20 winning checkpoints and their matched controls reloaded with
closed slab ledgers and reproduced their component scores. We also
verified all 40 archived masks. Replaying the winner from 200 Ma with
the recorded flow weights reproduced all 52 site coordinates exactly
at every checkpoint. An independent great-circle calculation confirmed
all 1,040 site errors and 160 regional medians to the reported precision.

Fitted background speeds reached
38.6 cm/year on the sampling grid. The search selected using future
targets and we did not test an unguided forecast from a fitted state.

## Continuation protocol

Extend the [first 50 Myr](beam.md) with no change to the candidates,
their scoring rule, the number of survivors or the 1 Myr simulation
step. The two survivors at 150 Ma were `CCCCC` and `CCCCA`. Resume both
and the matched control `FFFFF`, retaining their saved site coordinates
and cumulative scores. This adds 90 candidate intervals and 15 control
intervals. The full search considers 117 candidate intervals. It uses
the 200 Ma seed 6 start and 52 inland sites.

At each stage, A, B and C set different rift capacities, slab pull
fractions, fitted flow gains and merger treatments. The beam keeps the
two histories with lowest cumulative loss. Within an interval there is
no update to fitted flow, no pinned plate velocity and no correction to
the positions themselves. The next ten-million-year target is known
when fitting the field. The [metrics](beam.md#measurements) use the same
target for scoring. Results measure calibration on one seed.

We keep the original 50 Myr winner in the earlier report. For this one,
trace the single final winner through all 20 intervals. At any earlier
age the best path so far can differ from the ancestor of the eventual
winner. Check both Atlantic site pairs against their contemporary
separations and use the [regional divergence rule](ages.md) of two
successive median errors of at least 1,000 km. Keep the separate
PaleoDEM dry-land comparison outside selection. An additional diagnostic
measures submerged oceanic crust along the shorter great-circle arc
between each pair. Site separation alone cannot show that a new ocean
formed. The transects cannot determine the origin of the crust.

The [Merdith et al. (2021) v1.2.4](https://zenodo.org/records/13635864)
1° plate grids have five unassigned samples at 160 Ma, three at 120 Ma,
one at 100 Ma and two at 30 Ma. The other 17 grids have none. Boundary
scoring excludes edges incident to an unassigned sample from both maps.
The reference coastline and plate grids are adaptations under
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).

## Reproduce

Prepare `CONTROL`, `ATLANTIC`, `DATA` and `REFERENCES` as in the
[50 Myr experiment](beam.md#reproduce). For a continuation use a copy
of that run's output directory in `OUT` including the original manifest,
five stage records, worlds and matching marker files. The boundary
extractor now writes all 21 ages. The harness checks that the input
hashes for earlier stages still match before extending the manifest.
For a fresh search, start from an empty directory instead.

Use the [compute budget](../../.agents/skills/compute-budget/SKILL.md)
before each command. Run one simulation at a time. Keep archives, saves,
full grids and animations outside Git. The starting trajectories used
simulator revision `844ed38a` and the continuation used `dc8190d1`.
To resume an interrupted search, repeat the search command. It skips
finished stages and repeats any unfinished stage.

```sh
.venv-plates/bin/python bin/debug/pangaea_boundaries.py "$DATA/Merdith.zip" "$OUT"
export PYTHONPATH=backend
backend/.venv/bin/python bin/debug/pangaea_beam.py "$CONTROL" "$REFERENCES" "$OUT" --through 200
backend/.venv/bin/python bin/debug/pangaea_beam_report.py \
  "$CONTROL" "$ATLANTIC" "$REFERENCES" "$OUT" --through 200 \
  --scores analysis/issue1191/beam200.json --png docs/data/pangaea-beam200.png
```

The [report](beam200.json) includes both survivors at each stage, all
rejected paths, fitted centre weights, control scores and the winning
path's regional errors and transects. To replay the selected trajectory
with frozen centre weights and no refitting, run the following after
extracting the boundary grids. This only needs the starting save, its
marker sample, the reference sites and the map grids.

```sh
PYTHONPATH=backend backend/.venv/bin/python bin/debug/pangaea_beam.py \
  "$CONTROL" "$REFERENCES" "$OUT" --through 200 --replay analysis/issue1191/beam200.json
```
