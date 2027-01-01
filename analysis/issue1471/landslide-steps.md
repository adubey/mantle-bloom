# Landslide removal across step lengths (#1471)

## Method

`bin/debug/measure_landslide_steps.py SAVE --kyr K --span-kyr S`, plate movement off and lake
capture on (the #304 controls), one run at a time. "Before" is main at f631d80a or later (with
#1490, which splits steps over 200 kyr into several solves) plus the budget keys this branch
adds; "after" is this branch. Volumes are million km³. Substrate is gross removal less loose
cover. Net oceanic is continental debris deposited on oceanic hosts less what failed there.

Saves: `mantle-bloom-seed635056485-452800000y.bloom` (sha256 57860411db4e…) and
`mantle-bloom-seed910211954-220200000y.bloom` (sha256 8a51374c6b95…).

## Seed 635056485, 1 Myr

| Step (kyr) | Continental | Gross | Loose cover | Substrate | Net oceanic |
|---:|---:|---:|---:|---:|---:|
| 1000 | 32.31 → 46.05 | 37.77 → 52.74 | 3.02 → 8.35 | 34.74 → 44.39 | 26.57 → 32.57 |
| 500 | 34.92 → 48.91 | 40.86 → 56.17 | 3.50 → 9.38 | 37.36 → 46.80 | 28.71 → 34.70 |
| 200 | 34.69 → 53.25 | 40.86 → 62.49 | 3.31 → 11.40 | 37.54 → 51.09 | 28.17 → 36.15 |
| 100 | 40.50 → 53.68 | 48.05 → 62.51 | 5.04 → 13.08 | 43.01 → 49.43 | 32.62 → 36.31 |
| 50 | 44.78 → 53.78 | 53.38 → 62.65 | 6.43 → 12.81 | 46.95 → 49.84 | 36.49 → 37.42 |
| 20 | 47.82 → 51.16 | 57.33 → 61.15 | 7.33 → 10.52 | 50.01 → 50.62 | 39.46 → 38.71 |
| 10 | 50.18 → 52.37 | 60.75 → 62.95 | 7.92 → 9.29 | 52.83 → 53.66 | 41.55 → 41.24 |

Against the 10 kyr run, one 1 Myr step removed 36% less continental rock before and 12% less
after. From 200 kyr down, every step length is now within 3% of the 10 kyr value (31% before
at 200 kyr). At 500 kyr it is 7% less (30% before). Substrate at 1 Myr goes from 34% less to
17% less.

## Matched opening 100 kyr, continental

| Save | Step (kyr) | Before | After |
|---|---:|---:|---:|
| 635056485 | 100 | 6.47 | 13.44 |
| 635056485 | 50 | 9.38 | 12.55 |
| 635056485 | 20 | 12.06 | 12.10 |
| 635056485 | 10 | 12.47 | 12.34 |
| 910211954 | 100 | 8.28 | 14.46 |
| 910211954 | 10 | 18.14 | 21.11 |

**Residual on seed 910211954:** one 100 kyr step removes 32% less continental rock than ten
10 kyr steps (54% before). Substrate alone is 12% less (43% before): 8.06 against 9.21, from
5.06 against 8.94. Debris dropped in one short step is five times as erodible and slides again,
which a single long solve does not follow.

## The default step also changes

At 10 kyr, 1 Myr continental removal on 635056485 rises 4%, and the opening 100 kyr on
910211954 rises 16%. The old limit compared metres of column with metres of surface drop. A
column metre lowers the surface only about 0.17 m, so the new limit lets a steep slope shed
more column before it reaches its receiver.

## Runtime and peak memory, seed 635056485, 1 Myr

| Step (kyr) | Seconds | Peak RSS (MB) |
|---:|---:|---:|
| 1000 | 74 → 80 | 1665 → 1519 |
| 500 | 83 → 81 | 1351 → 1406 |
| 200 | 82 → 80 | 1504 → 1668 |
| 100 | 101 → 95 | 1612 → 1720 |
| 50 | 135 → 143 | 1725 → 1701 |
| 20 | 228 → 231 | 1715 → 1668 |
| 10 | 336 → 340 | 1676 → 1675 |

On seed 910211954 peak memory rose from 1312 to 1467 MB (100 kyr step) and from 1391 to
1704 MB (10 kyr). Earlier runs of the same pair gave 861/851 and 1282/1188 MB, so single
readings vary by this much. Other agents' runs shared the machine.

## Synthetic cases

The acceptance test (identical columns and receivers, two equidistant pits, five times the
shaking) differs by 3.8% between 1 step and 100; main differs by 30%. A case with four steep
pits that themselves erode into one another still differs by 14% (32% on main): debris that
slides a second time within a step is not followed.
