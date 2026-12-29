# Issue #1421: reusing ocean circulation between full solves (first prototype)

Status: exploratory, offline. No model code has changed.

## Method

`bin/debug/capture_ocean_inputs.py` records the inputs of every ocean solve while stepping a
save. `bin/debug/compare_ocean_reuse.py` then starts a step's solve from an older full solution
and compares it with the 180-day solve from rest on the same inputs. Two saves, ocean nside 16:
`earth-etopo2022-settled.bloom` and `mantle-bloom-seed443034896-67400000y.bloom` ("mature").
Capture checksums are in `SHA256SUMS`; the captures are in
`~/Documents/Mantle-Bloom Saves/issue1421/`. Long gaps were opened by stepping plates only.

Methods:

- `rest`: no reuse, a short solve from rest.
- `id`: cells keep their values by global HEALPix ID; newly wet cells take the neighbor mean.
- `band0`, `band20`, `band40` (`bin/debug/ocean_splice.py`): latitude bands cut at continents,
  each run of water squished in longitude to its new coasts. The coast shift is the median over
  a band piece (`band0`: each ring on its own).

All reuse methods carry SST as its anomaly from the radiative equilibrium SST.

## Results

`current` is the area-weighted surface-current RMSE as a percentage of the full solve's RMS
current. SST columns are RMSE in °C against the full solve. `days` is the corrective solve.

Gaps of 5 to 20 Myr (mean of four pairs per world):

| method | days | Earth current | Earth SST | Earth coast SST | mature current | mature SST | mature coast SST |
|---|---|---|---|---|---|---|---|
| rest | 30 | 15.4% | 0.50 | 0.55 | 15.3% | 0.43 | 0.54 |
| id | 0 | 11.4% | 0.15 | 0.32 | 13.5% | 0.32 | 0.61 |
| id | 10 | 8.1% | 0.14 | 0.28 | 10.8% | 0.29 | 0.53 |
| band0 | 10 | 10.1% | 0.16 | 0.30 | 10.5% | 0.22 | 0.48 |
| band20 | 10 | 8.3% | 0.14 | 0.28 | 10.2% | 0.23 | 0.50 |
| band40 | 10 | 8.2% | 0.14 | 0.28 | 10.5% | 0.22 | 0.48 |

Five consecutive 10,000-year steps after one full solve, each reusing the previous reused state
(10 corrective days, mean over the five):

| method | Earth current | Earth SST | mature current | mature SST |
|---|---|---|---|---|
| id | 4.9% | 0.09 | 2.4% | 0.06 |
| band0 | 5.0% | 0.11 | 2.9% | 0.06 |
| band20 | 5.1% | 0.10 | 2.6% | 0.06 |

## Findings

1. Reuse is far closer to the full solve than a short solve from rest.
2. Coastlines barely move at this resolution. The mature world's wet mask changed by at most a
   few cells per 10,000-year step (one exception below) and not at all over one 1 Myr step. A
   refresh every 50,000 years therefore leaves the squish nothing to do.
3. The 20° squish does not beat copying by cell ID on short gaps. On long gaps it helps the
   mature world's mean SST (0.29 to 0.23 °C) and does not help Earth. Band width (20° or 40°)
   makes little difference; squishing ring by ring is slightly worse on Earth.
4. Squishing needs the same continents on both sides. One cell changing moved a continent's
   "coast" by about 30° twice: an island crossing the size threshold, and an isthmus joining an
   island to a continent. `paired_coasts` handles both; other topology changes may remain.
5. Carrying SST as an anomaly matters more than the geometry. When 573 cells flooded in one
   step, it cut `id`'s coastal SST error from 2.2 to 0.86 °C.
6. The reference is not a steady state (180 days against a 120-day SST relaxation), so long
   corrective solves drift away from it. With an unchanged coast, 0 days is closest.

Transfer took 5 to 9 ms for `id` and `band20`, a 10-day solve 50 to 75 ms, and a full solve
about 1 to 1.3 s. A full solve every fifth step would then average about 0.3 s per step. That
is a projection, not a measured step time.

## Not yet tested

A gateway opening or closing, save/reload, rainfall and biome effects, basin water and heat
residuals, early-refresh triggers, and nside 32. No accuracy tolerances have been set.

## Replay A/B of the model change (preregistration)

Written before the runs. Control is `origin/main` at `e65899cc`; experiment is this branch. Saves:
`earth-etopo2022-settled.bloom` and `mantle-bloom-seed443034896-67400000y.bloom`, 30 steps of
10,000 years each (`bin/debug/replay_ocean_reuse.py`), arms run one after the other.

- Primary: median step time falls by at least 0.6 s (projection 0.8 s).
- Accuracy, mean over steps: SST RMSE over shared ocean cells at most 0.3 °C, current RMSE at
  most 10% of RMS current.
- Reported without a threshold: land air temperature and rainfall differences.
- Expected full solves: about one step in five.

No accuracy tolerance was given by the project owner; these limits are the author's proposal.

### Results: Earth

Branch `claude/issue-1421-ocean-reuse` against `origin/main` at `e65899cc`, `ab-earth.json`. Every
ocean and climate limit was met.

| measure | control | branch | limit |
|---|---:|---:|---|
| median step time (s) | 11.31 | 10.43 | at least 0.6 s faster |
| full ocean solves in 30 steps | 30 | 6 | about 1 in 5 |
| SST RMSE, mean over steps (°C) | | 0.05 | at most 0.3 |
| current RMSE, mean over steps (share of RMS) | | 2.7% | at most 10% |
| land air temperature RMSE (°C) | | 0.14 | none |
| mean land rain (mm/yr) | 829 | 828 | none |
| land rain RMSE by cell (mm/yr) | | 32 | none |

The two runs drift apart over the 30 steps: land rain RMSE grows from 0 to 64 mm/yr, and the number
of climate cells that are ocean in one run and not in the other grows to about 2,500 of 259,200.
Each arm ran once, so this says nothing about how much of that drift any small perturbation would
cause. Timing is from one run per arm with no other heavy run of this agent's.

### Results: mature world

`ab-mature.json`, same commits.

| measure | control | branch | limit |
|---|---:|---:|---|
| median step time (s) | 12.07 | 12.10 | at least 0.6 s faster |
| full ocean solves in 30 steps | 30 | 7 | about 1 in 5 |
| SST RMSE, mean over steps (°C) | | 0.03 | at most 0.3 |
| current RMSE, mean over steps (share of RMS) | | 1.3% | at most 10% |
| land air temperature RMSE (°C) | | 0.05 | none |
| mean land rain (mm/yr) | 1905 | 1902 | none |
| land rain RMSE by cell (mm/yr) | | 13 | none |

The accuracy limits were met. The speed limit was not shown: step times in these two arms ran from
8.5 to 20 s, far more than the roughly 1 s being measured, with the machine under memory pressure
at the end. The cause of the spread was not established. In the offline scoring a full solve took
1 to 1.3 s and a 10-day solve 50 to 75 ms. At most 38 climate cells differ in land or ocean.

## Refresh after 1 Myr (preregistration)

The project owner raised the schedule to 1 Myr, and the 5-step limit went with it. Written before
the re-run: the same two saves and control commit, all four arms run again, 110 steps of 10,000
years so that one scheduled full solve falls inside the run. Limits are unchanged: median step at
least 0.6 s faster, mean SST RMSE at most 0.3 °C, mean current RMSE at most 10%. The earlier
results above are for the 5-step / 50,000-year schedule.

### Results: 1 Myr refresh

`ab-1myr-earth.json`, `ab-1myr-mature.json`.

| measure | Earth control | Earth branch | mature control | mature branch | limit |
|---|---:|---:|---:|---:|---|
| median step time (s) | 11.49 | 10.06 | 13.46 | 12.06 | at least 0.6 s faster |
| full ocean solves in 110 steps | 110 | 2 | 110 | 3 | |
| SST RMSE, mean (°C) | | 0.18 | | 0.15 | at most 0.3 |
| current RMSE, mean (share of RMS) | | 12.4% | | 14.3% | at most 10% |
| land air temperature RMSE (°C) | | 0.25 | | 0.07 | none |
| mean land rain (mm/yr) | 810 | 804 | 1949 | 1932 | none |
| land rain RMSE by cell (mm/yr) | | 76 | | 67 | none |

Speed and SST pass. **The current limit fails on both worlds.** The error climbs along each chain of
reused steps (about 5% at 100 kyr, 9% at 200 kyr, 12% at 300 kyr, 18 to 23% just before 1 Myr) and
drops at each full solve. The mature world's extra full solve is the early trigger at step 3.

Checked after seeing that failure, so it does not change the result above
(`bin/debug/ocean_spinup_length.py`, inputs of one captured step held fixed). Against a 20-year
spin-up, the 180-day full solve is 23% (Earth) and 27% (mature) off in current; 1,180 days, which
100 reused steps amount to, is 14% and 13% off. So the reference is the less settled of the two,
and each scheduled full solve steps back from the settled ocean. The test holds winds and coasts
fixed, so it does not show that a real chain tracks a changing ocean.

## Longer full solves (offline)

`bin/debug/ocean_full_solve_length.py` replays the production reuse chain over 110 captured steps
of 10,000 years per world, so winds and coasts change as they do in a run. `full-length-earth.json`
and `full-length-mature.json`. Each variant changes every full solve's length, except the two
"continuing" rows, which keep the 180-day first solve and replace the scheduled refresh only.

| scheduled refresh | cost (s) | Earth: from settled | Earth: jump | mature: from settled | mature: jump |
|---|---:|---:|---:|---:|---:|
| 180 days from rest (current) | 1.0 | 19.1% | 20.2% | 19.1% | 24.0% |
| 720 days from rest | 4 | 15.0% | 12.2% | 13.4% | 13.3% |
| 1,440 days from rest | 8 | 11.9% | 10.7% | 9.5% | 7.1% |
| 3,600 days from rest | 20 to 24 | 5.9% | 10.0% | 4.8% | 3.4% |
| 180 days continuing from the previous step | 1.0 | 16.4% | 8.3% | 17.7% | 3.2% |
| 720 days continuing from the previous step | 4 to 6 | 15.8% | 9.8% | 17.5% | 7.3% |
| ordinary step, for scale | | | 5.1% | | 0.9% |

"From settled" is the current difference from a 7,200-day spin-up on the same inputs, averaged over
the sampled steps. "Jump" is the change in current over the one step that does the scheduled
refresh. Both are shares of the RMS current.

- A longer full solve lands closer to settled and jumps less. The 3,600-day solve is near the limit
  of what a 7,200-day reference can resolve (those two differed by about 5% on a single step).
- Continuing from the previous step costs nothing extra and jumps far less than today, but stays as
  far from settled as the chain it continues.
- Longer solves are also paid by every step of 1 Myr or more, every early refresh and every
  non-step solve, which all use the full length.
- One scheduled refresh per run was observed, so error building over several refreshes is untested.

## Continuing over several refreshes (offline)

`ocean_full_solve_length.py --variants rest180,180` on captured steps, `refreshes-earth.json` and
`refreshes-mature.json`. "From rest" is the refresh #1429 merged. Differences are shares of the RMS
current.

| 50 steps of 100,000 years, four refreshes | Earth: from rest | Earth: continuing | 67 Myr world: from rest | 67 Myr world: continuing |
|---|---:|---:|---:|---:|
| From a 7,200-day solve, step 1 | 23% | 23% | 27% | 27% |
| From a 7,200-day solve, step 50 | 21% | 14% | 26% | 14% |
| SST from a 7,200-day solve, mean (°C) | 0.23 | 0.17 | 0.23 | 0.21 |
| Current change on an ordinary step | 5.3% | 5.7% | 2.3% | 2.7% |
| Current change at the refreshes | 7.4 to 8.1% | 6.1 to 8.2% | 5.8 to 7.8% | 4.6 to 7.5% |

Continuing moves steadily toward the settled solve and showed no build-up of error over 5 Myr.
At 100,000-year steps the jump at a refresh is close to the old one; the large difference in jumps
above was at 10,000-year steps, where a chain is long.
