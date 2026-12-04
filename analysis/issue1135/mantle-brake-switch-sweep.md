# Early mantle-flow and brake switch sweep

## Setup

The requested values make 8 factorial settings (2 early flows × 2 late flows × 2 early brakes, with late brake fixed at 0.25). The 4×→2× setting with early and late brake 0.25 matches the previous warm-up sweep, so this adds 7 settings. Ran all 8 settings across seeds 7, 11 and 2024, reusing that matching control. Every arm starts from the same generated layout for a given seed and branches from an exact 5 Myr save. Climate and biome stepping were disabled. The late flow and brake are changed together at 5 Myr.

The prior 4×→2×, 0.25-brake samples served as the control. The late-flow value and brake at the switch match. This is not 12 settings; four additional settings would require combinations beyond the listed values.

## Results

Entries are medians across the three seeds at 20 Myr, except the two switch columns, which report median relative boundary speed immediately before and after changing parameters at 5 Myr. “Pull gain” is the paired increase in relative speed when the slab pull term is restored on the same state, retaining slab resistance.

| Early flow | Late flow | Early brake | Relative speed at 20 Myr (cm/yr) | Global RMS at 20 Myr (cm/yr) | Paired pull gain (cm/yr) | Pulled boundary share | Plates under 5% pull | 5 Myr before → after (cm/yr) |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 8× | 4× | 0.125 | 2.52 | 5.17 | +0.44 | 22% | 17% | 6.56 → 2.86 |
| 8× | 4× | 0.250 | 2.75 | 5.16 | +0.45 | 24% | 18% | 5.30 → 2.94 |
| 8× | 2× | 0.125 | 1.93 | 3.21 | +0.55 | 19% | 17% | 6.56 → 1.62 |
| 8× | 2× | 0.250 | 2.03 | 3.32 | +0.68 | 20% | 21% | 5.30 → 1.81 |
| 4× | 4× | 0.125 | 2.94 | 5.61 | +0.48 | 25% | 12% | 4.00 → 3.26 |
| 4× | 4× | 0.250 | 2.68 | 5.12 | +0.50 | 25% | 11% | 3.19 → 3.19 |
| 4× | 2× | 0.125 | 1.75 | 3.02 | +0.43 | 20% | 18% | 4.00 → 1.88 |
| 4× | 2× | 0.250 | 1.75 | 3.37 | +0.42 | 19% | 24% | 3.19 → 1.84 |

Earth comparison values used previously are 2.99 cm/yr relative boundary median, 4.39 cm/yr global RMS and 35/52 (67%) of plates below 5% positive pull. The late 4× cases produced 2.52–2.94 cm/yr relative medians at 20 Myr, near Earth’s boundary median, while global RMS ranged 5.12–5.61 cm/yr. Late 2× cases ended at 1.75–2.03 cm/yr and 3.02–3.37 cm/yr global RMS. The late flow setting was the clearer speed lever; early brake differences did not yield a uniform benefit across seeds.

At the 5 Myr switch, the 8× warm-up reached 5.30–6.56 cm/yr across brake settings and late-flow branches, but the immediate diagnostic speed fell to 1.62–2.94 cm/yr when flow dropped to 2× or 4×. The active slab geometry was identical on both sides of every switch. All 864 paired solves converged; maximum relative torque residual was 6.48e-15. Initial layout fingerprints matched by seed, and exact switch snapshots were used.

[Per-seed results and verification data](mantle-brake-switch-sweep.json).
