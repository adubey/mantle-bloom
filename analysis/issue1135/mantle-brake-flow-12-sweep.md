# Early mantle-flow and constant-brake sweep

## Setup

This 2×2×3 grid has 12 settings: initial mantle flow 8× or 4× for the first 5 Myr, later flow 1× or 2× for the next 15 Myr, and a constant brake of 0.5, 0.25 or 0.125 across both phases. Each setting uses seeds 7, 11 and 2024. The two 0.25-brake settings ending at 2× match prior runs and were reused; ten settings were run for this grid. Each late-flow branch starts from an exact 5 Myr checkpoint. Climate and biome stepping were disabled.

At the switch, flow changes but the brake does not. The 5 Myr post-switch speed is a diagnostic of the new flow on the saved state before another simulation step.

Reproduction uses generated worlds (no input save), seeds 7, 11 and 2024, ten 0.5 Myr steps then six 2.5 Myr steps, on the production-code baseline `f499c56d`. For each early flow, brake and late-flow value, run:

```sh
backend/.venv/bin/python bin/debug/probe_mantle_warmup.py \
  --warmup-flow <4-or-8> --early-brake <brake> --late-brake <same-brake> \
  --late-flows <1-or-2> --out <output.json>
```

Raw per-seed JSON outputs are preserved with `SHA256SUMS`; filenames and hashes are recorded by condition in the JSON summary.

## Results

Table entries are medians across the three seeds. “Slab gain” is the same-snapshot change in relative boundary speed when restoring slab pull while retaining slab resistance. “Low-pull plates” is the share of plates with positive pull on less than 5% of their boundary.

| Early flow | Late flow | Brake | Relative speed at 20 Myr (cm/yr) | Global RMS at 20 Myr (cm/yr) | Slab gain (cm/yr) | Positive-pull boundary | Low-pull plates | 5 Myr before → after switch (cm/yr) |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 8× | 1× | 0.500 | 0.66 | 1.56 | +0.05 | 11% | 47% | 4.22 → 0.73 |
| 8× | 1× | 0.250 | 1.40 | 1.92 | +0.63 | 17% | 33% | 5.30 → 1.10 |
| 8× | 1× | 0.125 | 2.17 | 2.21 | +1.21 | 23% | 17% | 6.56 → 1.25 |
| 8× | 2× | 0.500 | 1.24 | 2.85 | +0.09 | 17% | 39% | 4.22 → 1.22 |
| 8× | 2× | 0.250 | 2.03 | 3.32 | +0.68 | 20% | 21% | 5.30 → 1.81 |
| 8× | 2× | 0.125 | 2.56 | 3.45 | +1.12 | 24% | 10% | 6.56 → 2.00 |
| 4× | 1× | 0.500 | 1.00 | 1.68 | +0.38 | 13% | 45% | 2.67 → 0.87 |
| 4× | 1× | 0.250 | 1.46 | 2.01 | +0.60 | 17% | 32% | 3.19 → 1.16 |
| 4× | 1× | 0.125 | 1.88 | 2.36 | +0.92 | 21% | 23% | 4.00 → 1.43 |
| 4× | 2× | 0.500 | 1.49 | 2.68 | +0.25 | 18% | 35% | 2.67 → 1.44 |
| 4× | 2× | 0.250 | 1.75 | 3.37 | +0.42 | 19% | 24% | 3.19 → 1.84 |
| 4× | 2× | 0.125 | 2.42 | 3.63 | +0.89 | 21% | 16% | 4.00 → 2.31 |

Earth reference values used in the earlier analysis are 2.99 cm/yr median relative boundary speed, 4.39 cm/yr global RMS, and 35/52 (67%) of plates under 5% positive pull. For all six matched early-flow/brake pairs, 2× late flow produced higher 20 Myr relative boundary speed than 1×. Reducing the brake from 0.5 generally raised speed; the difference between 0.25 and 0.125 was mixed across schedules. The fastest endpoint was 2.56 cm/yr relative boundary speed. Global RMS remained below Earth’s 4.39 cm/yr reference for all schedules.

All 1296 paired solves converged, with maximum relative torque residual 2.22e-14. Initial layout fingerprints matched across settings by seed, and active slab geometry matched across each 5 Myr switch.

[Per-seed results and verification data](mantle-brake-flow-12-sweep.json).
