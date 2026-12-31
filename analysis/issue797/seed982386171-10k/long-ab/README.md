# Plate turnover and exposed land over 20 Myr at 10 kyr

## Result

The candidate kept plate births and losses within one of each other on
this save. Its three rifts all came from one lineage. Exposed land fell
in both arms, and the candidate exceeded the 1 percentage point (pp)
limit on both measures despite smaller single-step grid jumps.

| Metric | Control @ 804939c8 | Candidate @ fe44d63d | Δ B − A | Variability / noise | Target | B status |
|---|---:|---:|---:|---|---|---|
| Rift splits | 0 | 3 | +3 | One lineage | ≥1 | PASS |
| Births / losses | 2 / 4 | 5 / 4 | +3 / 0 | Few events | ≥2 of each | PASS |
| Net plate change | −2 | +1 | +3 | 1–2 events plausible | Within ±1 | PASS |
| Live plate range | 10–13 | 12–14 | +2 / +1 | Every step | 10–40 | PASS |
| Grid drift (pp) | −0.935 | −1.252 | −0.316 | 0.22 pp screen | Within ±1 | FAIL |
| Corrected area drift (pp) | −0.827 | −1.084 | −0.257 | 0.22 pp screen | Within ±1 | FAIL |
| Max absolute 1 Myr excursion, grid / area (pp) | 0.935 / 0.827 | 1.252 / 1.115 | +0.316 / +0.288 | 0.22 pp screen | ≤2 each | PASS |
| Largest absolute grid jump (pp) | 0.328 | 0.231 | −0.097 | 0.22 pp screen | Detectable reduction | INCONCLUSIVE |
| Additional marine discard (km³) | 0 | 0 | 0 | Ledger | 0 | PASS |

Deltas use unrounded values. [Comparison JSON](comparison.json) contains
every turnover event, both trajectories at 1 Myr intervals, slopes, peaks
and end-state hashes. The endpoint ages are 85.06 and 105.06 Myr.
The [plan](#pre-registration) was committed as `09a9cf1c` before stepping.

### Where the difference came from

* The control finished at 10 plates and the candidate at 13. Both had
  two fragment births and four oceanic plate losses when the remaining
  territory vanished. There were no mergers or losses classified as
  full subduction. Births and deaths matched ID additions and removals
  on every step. The rift recorder independently confirmed each split.
* Plate 4 split at 90.31 and 96.19 Myr. Its first daughter, plate 24,
  split at 99.07 Myr. All three new IDs survived to 105.06 Myr. The
  candidate ended with eight large plates versus six in the control.
  The top seven held 93.43% versus 99.14% of summed plate area.
* First and last 1 Myr means of grid land were 40.055% and 39.120%
  in A, 40.040% and 38.788% in B. Relative to the preceding 1 Myr
  (40.225%), both fell by more than 1 pp (1.105 and 1.437 pp).
  Corrected exposure fell by 4.22 and 5.53 million km² between the
  first and last blocks. The corresponding sea-level increases were
  133 and 157 m. These observations cannot isolate a shoreline mechanism.
* Fitted grid slopes were −0.044 and −0.063 pp/Myr. Corrected slopes
  were −0.043 and −0.062. In the last 5 Myr alone the corrected slopes
  were −0.016 and −0.003, an exploratory indication of slowing decline.
  The largest grid steps were −0.328 pp at 100.49 Myr and −0.231 pp
  at 87.00 Myr. Absolute p95 was 0.188 and 0.145 pp. Neither largest
  jump coincided with a rift. The largest corrected steps were +0.267
  and −0.191 pp. Final snapshots can therefore misrepresent the trend.
* The plate maps show a pronounced difference in the southwest.
  Precipitation changes cluster near coasts and the southern ocean.
  The wind maps retain the broad circulation pattern. Changed pixels
  (23.0%, 14.5%, 11.8%) describe rendered images, not physical area.

The control narrowly passed the land criterion and failed turnover.
The candidate did the reverse. The between-arm drift differences exceed
the screening threshold by just 0.096 and 0.037 pp. That threshold comes
from short-term fluctuations. There is no estimate of seed-to-seed spread.
Both exact 12-step repeats matched on every shared field, which checks
reproducibility only. This seed was used for tuning.

Hold rift settings fixed for a follow-up with sea-level and shoreline
budgets. Measure changes in exposed area at both fixed and moving sea
level, alongside sediment delivery, settling and discard. A paired
continuation could test whether the late flattening persists. A separate
multi-seed comparison is needed to see whether the turnover result extends
beyond plate 4's lineage. No [RFC gate](../README.md#gate-implications)
closes here. This pair covers neither the D1 timestep and split-method
matrix nor trench episode continuity.

### Reproduction and checks

Use the save and settings specified below. Set DRIVER to the absolute
location of [rift_balance_982.py](../../../../bin/debug/rift_balance_982.py)
in the candidate tree. Use the same absolute SAVE and OUT in both shells.
TRIALS contains the earlier unity-12 and rift-12 files. Run in order.

```sh
# Detached control at 0ac57316 with backend identical to 804939c8
PYTHONPATH=backend backend/.venv/bin/python "$DRIVER" "$SAVE" "$OUT" control
# Candidate tree, backend identical to fe44d63d
PYTHONPATH=backend backend/.venv/bin/python "$DRIVER" "$SAVE" "$OUT" experiment
backend/.venv/bin/python bin/debug/score_rift_balance_982.py "$OUT" "$TRIALS" > comparison.json
PYTHONPATH=backend backend/.venv/bin/python bin/debug/render_ab_maps.py \
  --control "$OUT/control.bloom" --experiment "$OUT/experiment.bloom" \
  --view plates --view precipitation --view wind --width 800 --out "$OUT/ab_maps.png"
```

A ran for 15,110 s (peak RSS 2.11 GB), B for 14,624 s (2.41 GB).
No other jobs were detected at either successful launch. Another queue
was present at the end of A. B waited for capacity and used a 3 GB
budget based on A's measured peak. Treat runtimes as costs only.
Neither run restarted. All 40 exact checkpoints and both endpoint
copies matched their recorded hashes. No stale climate rows occurred.
Maximum continental, slab and rift residuals across both runs were
4.56e−15, 3.13e−15 and 4.94e−16. The logs contain lake depth-cap
and glacier routing warnings. The material checks do not validate
these local water-routing decisions.

## Pre-registration

Start both arms from the same density-4 seed 982386171 at 85.06 Myr,
SHA-256 `2826283850b1be9288c13eb7aaba49ab22454fd75c71e12410c1f24ed4114409`.
Run 2,000 full 10,000-year steps per arm to 105.06 Myr. A uses the detached
baseline with model 804939c8 (0ac57316 adds diagnostics only), B uses
the generation change at fe44d63d. As the PR preserves previous save
settings, explicitly apply [control and candidate](../candidates.json).
Keep the same shoreline controls at 1, ocean and glacier erosion at 2,
climate, glaciers, Stage 3 slab forces and rift lines. No tuning during
the comparison. The question is whether the rift settings help under
full settling. The effect of changing settling itself is outside this pair.

* Plate balance. Start at 12. Count rift splits and fragment births versus
  mergers, subduction and negligible-territory losses. Reconcile net change
  with plate IDs every step. Check the large population (≥0.25 sr) and top
  seven share as diagnostics. Expect B to produce roughly 1–3 additional
  splits. The last 34.95 Myr had two upward and two downward steps, so
  noise of one or two events is plausible. Call balance provisional only
  with at least two births, two losses, a rift split, net change within
  one plate and counts in 10–40 throughout. Too few events cannot confirm
  balance. Flag drift of two or more plates or excursions outside the band.
  Report absolute net drift and total turnover for both arms. One seed
  does not establish a population effect.
* Land stability. Compare the first and final 1 Myr means of grid land
  fraction and independent overlap-corrected area as a percentage of the
  planet. Also compare to the pre-fork 1 Myr mean, report fitted slopes,
  largest jumps and 1 Myr excursions. Expect less than 1 percentage point
  (pp) net change but possible growth with restored settling. Require both
  first-to-last changes within 1 pp and every 1 Myr mean within 2 pp of
  its first block. Single-step p95 absolute grid jump was 0.216 pp over
  the last 10 Myr. Treat between-arm differences smaller than 0.22 pp as
  unresolved. Use the previous 12-step matched runs as exact repeat checks.
* Require relative continental residual ≤1e-10, slab and rift residuals
  ≤1e-9, zero new discard, finite area and current climate rows. Keep
  individual event records. Reconcile splits against the rift recorder.
  This is a single-world assessment under principles 3, 6, 9 and 10,
  separate from the RFC 0018 development and held-out gates.
