# Landslide removal across step lengths (#1471)

## Method

`bin/debug/measure_landslide_steps.py SAVE --kyr K --span-kyr S`, plate movement off and lake
capture on (the #304 controls), one run at a time. "Before" is main (2811a736) plus the budget
keys this branch adds; "after" is this branch. Volumes are million km³. Substrate is gross
removal less loose cover. Net oceanic is continental debris deposited on oceanic hosts less
what failed there.

Saves: `mantle-bloom-seed635056485-452800000y.bloom` (sha256 57860411db4e…) and
`mantle-bloom-seed910211954-220200000y.bloom` (sha256 8a51374c6b95…).

## Seed 635056485, 1 Myr

| Step (kyr) | Continental | Gross | Loose cover | Substrate | Net oceanic |
|---:|---:|---:|---:|---:|---:|
| 1000 | 19.33 → 44.22 | 22.83 → 51.29 | 0.00 → 0.00 | 22.83 → 51.29 | 16.08 → 38.17 |
| 500 | 26.64 → 49.93 | 31.35 → 57.99 | 1.99 → 4.95 | 29.36 → 53.04 | 21.64 → 37.10 |
| 200 | 36.61 → 58.71 | 43.11 → 69.24 | 5.60 → 16.78 | 37.51 → 52.46 | 29.08 → 38.97 |
| 100 | 42.44 → 62.83 | 50.04 → 74.53 | 7.65 → 23.41 | 42.39 → 51.12 | 32.31 → 37.13 |
| 50 | 46.04 → 61.59 | 54.67 → 72.60 | 8.99 → 23.41 | 45.68 → 49.19 | 35.14 → 36.79 |
| 20 | 49.79 → 58.72 | 60.17 → 70.21 | 10.55 → 19.23 | 49.62 → 50.98 | 38.86 → 38.95 |
| 10 | 53.37 → 57.40 | 64.39 → 68.77 | 11.89 → 15.71 | 52.50 → 53.06 | 42.09 → 42.00 |

Against the 10 kyr run, one 1 Myr step removed 64% less continental rock before and 23% less
after. Substrate removal went from 57% less to 3% less, and lies within 7% of the 10 kyr value
at every step length. The remaining spread is loose cover: debris dropped in an earlier step
is five times as erodible and slides again, which a single long step does not follow. 50 and
100 kyr steps now exceed the 10 kyr total by 7% and 9%.

## Matched opening 100 kyr, continental

| Save | Step (kyr) | Before | After |
|---|---:|---:|---:|
| 635056485 | 100 | 6.43 | 13.51 |
| 635056485 | 50 | 9.35 | 12.66 |
| 635056485 | 20 | 12.06 | 12.19 |
| 635056485 | 10 | 12.48 | 12.34 |
| 910211954 | 100 | 8.15 | 14.48 |
| 910211954 | 10 | 18.50 | 21.98 |

**Residual on seed 910211954:** one 100 kyr step removes 34% less continental rock than ten
10 kyr steps (56% before). Substrate alone is 12% less (44% before): 8.12 against 9.18, from
4.99 against 8.94.

## The default step also changes

At 10 kyr, 1 Myr continental removal on 635056485 rises 8%, and the opening 100 kyr on
910211954 rises 19%. The old limit compared metres of column with metres of surface drop. A
column metre lowers the surface only about 0.17 m, so the new limit lets a steep slope shed
more column before it reaches its receiver.

## Runtime and peak memory, seed 635056485, 1 Myr

| Step (kyr) | Seconds | Peak RSS (MB) |
|---:|---:|---:|
| 1000 | 47 → 57 | 1160 → 1372 |
| 500 | 52 → 54 | 1142 → 1274 |
| 200 | 69 → 68 | 1313 → 1334 |
| 100 | 95 → 119 | 1330 → 1189 |
| 50 | 156 → 144 | 1229 → 1282 |
| 20 | 260 → 245 | 1671 → 1553 |
| 10 | 362 → 372 | 1650 → 1404 |

Other agents' runs shared the machine, so differences of this size are noise.

## Synthetic cases

The acceptance test (identical columns and receivers, two equidistant pits, five times the
shaking) differs by 3.8% between 1 step and 100; main differs by 30%. A case with four steep
pits that themselves erode into one another still differs by 14% (32% on main): debris that
slides a second time within a step is not followed.
