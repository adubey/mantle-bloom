# Why the trench-age gate failed (#1172)

**Run on:** 2026-12-30 and 2026-12-31. **Code:** commit `5c2e9cb5` (frozen Candidate 2). **Seeds:** three development
seeds (106533960, 146046339, 487506346). **Steps:** 1 Myr, plates only, sampled at 50, 100 and 150 Myr. No 200 Myr
sample and no 2 Myr step check. **Arms:** Candidate 2, and the A0 control (`flow4-brake0.5`).

Data: [`trench-age-diagnosis-1172.json`](trench-age-diagnosis-1172.json). Scripts:
[`trench_age_diagnostic.py`](trench_age_diagnostic.py) and [`trench_age_endings.py`](trench_age_endings.py).

## What the gate was for

"Fresh-only trench age ≥ 30 Myr" checks that slabs the model starts itself last. "Fresh" leaves out the seeded initial
slabs, so that seeding can't pass the gate on its own. The 30 Myr line came from #1170's per-site age. The scorer
measures something else: the age of an offline-rebuilt front's consumption episode, which restarts after 3 Myr without
consumption and whenever the model detaches or flips the front's slab.

## Measures compared

Median over the three seeds of the length-weighted median age, Myr, at 50 / 100 / 150 Myr.

| Measure | A0 control | Candidate 2 |
|---|---|---|
| Scorer episode age (the gate) | 10 / 8 / 8 | 5 / 4 / 4 |
| Episode age, 10 Myr silence reset | 18 / 13 / 12 | 11 / 8 / 8 |
| Episode age, 10 Myr, no model reset | 18 / 13 / 12 | 22 / 24 / 17 |
| P1 per-site age | 23.5 / 24 / 25 | 24 / 27 / 30 |
| Model fresh slabs, all attached, since first consumption | 19 / 22 / 19 | 21 / 20 / 20 |
| Model fresh slabs with ≥ 50 km consumed, same | 26 / 35 / 28 | 31 / 36 / 37 |
| Model fresh slabs with ≥ 100 km consumed, same | 31 / 38 / 32 | 47 / 46 / 50 |
| **Model fresh slabs with ≥ 150 km consumed, same** | **38 / 39 / 34** | **48 / 47 / 51** |
| Same slabs, dated from reaching 150 km | 19 / 19 / 18 | 17 / 13 / 22 |
| Share of fresh attached length with ≥ 150 km | 0.47 / 0.51 / 0.55 | 0.48 / 0.49 / 0.49 |

- At the 150 km cut every control seed is at least 31 Myr, and every Candidate 2 seed at least 33 Myr, at every sample.
- Seed by seed, Candidate 2 is older than the control in 6 of 9 readings, equal in 1 and younger in 2. Three seeds don't
  establish that difference.
- With no size cut the two arms are alike, so slab pull and slab-driven flow haven't made slabs last longer or shorter.

## How Candidate 2's slabs end

Two seeds (106533960, 146046339), leaving out front-id changes that carry the slab on. Silent for 10 Myr
(`T_DEAD_YEARS`): 56–58% of ended length (median age 12–14 Myr). Jam break: 26%. Boundary removed: 16–18%.

On seed 106533960, the slabs that went silent had consumed a median of 23 km (quartiles 11, 23 and 58 km), 88% had
consumed less than 150 km, and 2% were seeded. So most of them never reached the length at which incipient subduction
is thought to sustain itself.

## Reading

- The scorer's episode age (4–5 Myr) is far below the age of the model's own slabs (20–21 Myr), and ranks Candidate 2
  below the control.
- A floor on all attached slabs is pulled down by short contacts that never became established subduction.
- The 150 km measure was **chosen after seeing these results**, and the control passes its 30 Myr floor. It is a guard
  that long-lived trenches survive. It is not evidence that slabs added anything; S1, S2 and two-sided share test that.

## 20 development seeds

Run on 2026-12-31 with the same script and code, 200 Myr at 1 Myr steps. Established-slab age in Myr, median over the
seeds. No seed lacked a qualifying slab.

| Arm | 150 Myr | 200 Myr |
|---|---|---|
| A0 control | 41.5 (lowest 31) | 41.5 (lowest 28) |
| Candidate 2 | 53.5 (lowest 37) | 48.5 (lowest 32) |

## 20 held-out seeds

Run on 2027-01-01, scored once: 200 Myr at 1 Myr steps, plates-only, frozen model code (`5c2e9cb5`) with the merged
scorer's established-slab measure. Per-seed values are in
[`heldout-established-age-1172.json`](heldout-established-age-1172.json). No seed in either arm lacked a qualifying
slab. Established-slab age in Myr, median over the seeds.

| Myr | Candidate 2 | A0 control | Seeds where Candidate 2 ≥ A0 | Gate |
|---|---|---|---|---|
| 50 (reported) | 35.0 | 38.0 | 8 of 20 | not gated |
| 100 (reported) | 54.0 | 45.0 | 18 of 20 | not gated |
| 150 | 51.0 (lowest 30) | 43.0 (lowest 27) | 15 of 20 | pass |
| 200 | 50.5 (lowest 24) | 39.0 (lowest 32) | 15 of 20 | pass |

Nothing was tuned from this result.
