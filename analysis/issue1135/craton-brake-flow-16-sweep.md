# Craton-only brake and mantle-flow schedule sweep

## Setup

This 4×4 grid has 16 settings: mantle flow 8×, 4×, 2× or 1× for the first 5 Myr, then 8×, 4×, 2× or 1× from 5 to 20 Myr. The contact brake keeps only its craton term, at 0.5, in both phases. Its relief and jam terms are off. Each setting uses seeds 7, 11 and 2024. Climate and biome stepping were disabled.

"Craton only" means the per-node brake is `0.5 × strength(craton_m)` at contested continental nodes, and zero elsewhere. The probe sets `contact_drag_multiplier = 1` and `craton_drag_multiplier = 0.5`. It then removes the relief term (infinite relief scale) and the jam factor inside the probe process only. Production code is unchanged. With the craton gain at 0, the patched brake gives exactly the same plate motion as `contact_drag_multiplier = 0`. The craton term is inert until about 5 Myr, when cratons first meet at contested contacts. By 20 Myr it changes the solved plate rotations by 2–22%, depending on seed.

The protocol otherwise matches the [12-setting sweep](mantle-brake-flow-12-sweep.md): generated worlds with the margin microplate trial, ten 0.5 Myr steps then six 2.5 Myr steps, and the same metrics. Each early-flow run branches to all four late flows from its exact 5 Myr state. The production code was origin/main `2f85fdf5`, which differs from that sweep's `f499c56d` only in climate code.

```sh
backend/.venv/bin/python bin/debug/probe_mantle_warmup.py \
  --warmup-flow <8|4|2|1> --early-brake 1 --late-brake 1 \
  --craton-brake 0.5 --craton-only --late-flows 8 4 2 1 --out early-<flow>.json
python3 bin/debug/summarize_mantle_warmup.py early-{8,4,2,1}.json --out craton-brake-flow-16-sweep.json
```

The 8× arm used `--deepcopy-branches`. Branching through a save failed on seed 11: the plates-only world's hydrology cache still named a plate that had died, and the save could not be loaded. Seed 7's 8× results are bit-identical under both branching methods.

## Results

Table entries are medians across the three seeds. Column definitions follow the 12-setting sweep.

| Early flow | Late flow | Relative speed at 20 Myr (cm/yr) | Global RMS at 20 Myr (cm/yr) | Slab gain (cm/yr) | Positive-pull boundary | Low-pull plates | 5 Myr before → after switch (cm/yr) |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 8× | 8× | 5.48 | 10.76 | +0.72 | 22% | 10% | 8.73 → 8.73 |
| 8× | 4× | 4.36 | 6.16 | +1.13 | 23% | 10% | 8.73 → 4.68 |
| 8× | 2× | 3.70 | 4.16 | +1.62 | 25% | 11% | 8.73 → 2.58 |
| 8× | 1× | 2.88 | 2.73 | +1.54 | 22% | 9% | 8.73 → 1.61 |
| 4× | 8× | 6.25 | 11.60 | +0.59 | 22% | 14% | 5.08 → 9.60 |
| 4× | 4× | 4.20 | 6.16 | +0.79 | 22% | 14% | 5.08 → 5.08 |
| 4× | 2× | 3.27 | 3.92 | +1.01 | 20% | 12% | 5.08 → 2.76 |
| 4× | 1× | 3.01 | 2.72 | +1.87 | 23% | 4% | 5.08 → 1.83 |
| 2× | 8× | 7.69 | 11.02 | +0.77 | 22% | 9% | 3.24 → 10.20 |
| 2× | 4× | 4.49 | 6.23 | +1.13 | 24% | 9% | 3.24 → 5.42 |
| 2× | 2× | 3.46 | 4.15 | +1.20 | 23% | 8% | 3.24 → 3.24 |
| 2× | 1× | 2.78 | 2.65 | +1.64 | 22% | 9% | 3.24 → 2.27 |
| 1× | 8× | 8.01 | 11.14 | +0.82 | 24% | 10% | 2.48 → 11.73 |
| 1× | 4× | 5.09 | 6.97 | +0.82 | 21% | 3% | 2.48 → 6.33 |
| 1× | 2× | 3.77 | 4.29 | +1.18 | 23% | 3% | 2.48 → 3.74 |
| 1× | 1× | 2.84 | 2.65 | +1.70 | 24% | 5% | 2.48 → 2.48 |

Earth references: 2.99 cm/yr median relative boundary speed, 4.39 cm/yr global RMS, and 67% of plates with less than 5% positive pull.

Findings:

- **Late flow sets the 20 Myr speed, and early flow has little lasting effect.** For each late flow, the four early flows give medians of 2.78–3.01 (1×), 3.27–3.77 (2×), 4.20–5.09 (4×) and 5.48–8.01 (8×). The early-flow differences are largest at late 8×, but they do not rank consistently.
- **Without the relief and jam terms, the model reaches Earth's median boundary speed at 1× flow.** Every late-1× setting gives 2.78–3.01 cm/yr, against Earth's 2.99. The best setting in the 12-setting sweep (8×→2× with constant brake 0.125) gave 2.56. Late 2× gives 3.27–3.77, above Earth.
- **No setting matches both of Earth's speed measures.** At late 1× the global RMS is 2.65–2.73 cm/yr, below Earth's 4.39. At late 2× it is 3.92–4.29, close to Earth, but the median boundary speed overshoots. Earth's RMS is 1.47 times its median boundary speed. In this sweep the ratio is about 0.9–1.0 at late 1× and 1.1–1.2 at late 2×. Model plate speeds are more uniform than Earth's, which has a few fast oceanic plates.
- **At low late flow, slab pull drives most of the motion.** The paired slab-pull gain is +1.5 to +1.9 cm/yr at late 1×, about 53–62% of the relative speed. At late 8× it is +0.6 to +0.8 cm/yr.
- **The slab-pull distribution still does not match Earth.** Positive-pull boundary share is 20–25%, close to Earth's roughly 20%. But only 3–14% of plates have nearly no pull, against Earth's 67%. Removing the relief and jam terms made this worse than the 12-setting sweep, where low-pull shares reached 47%. Pull is spread across too many plates.

All 936 force solves (468 sampled states, each solved with and without slab pull) converged, with maximum relative torque residual 2.38e-14. Initial layout fingerprints matched across settings by seed.

[Per-seed results and verification data](craton-brake-flow-16-sweep.json). Raw probe outputs and `SHA256SUMS` are in `~/mantle-bloom-captures/issue1135/craton-brake-16/` on the run machine.
