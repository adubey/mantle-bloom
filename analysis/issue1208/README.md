# Issue 1208: do spurious Earth-map lakes come from missing land water storage?

Exploration tracker: [#1208](https://github.com/adubey/mantle-bloom/issues/1208). Evidence for the
2026-12-09 revision of [RFC 0016](../../rfc/0016-effective-land-water-store.md). Every run starts from one
ETOPO-2022 world, `earth-etopo2022` (SHA-256 `a707bbd6ab0f07d61fede1350f67f6723fffd6af18d2e5bf8b4b1dd8c49a25b7`),
on origin/main `022ac4dc`, with production defaults, and is deterministic (the control was run twice and
reproduced exactly). The save is not in the repository. All lake and land-water ledger residuals are
under 3e-14 of their input.

Regenerate one arm (arms: `control`, `single20k`, `runoff-half`, `leak`, `fine`, `lake-fine`, `step5k`,
`step2k`, `outlet`, `outlet-all`, `outlet-fine`):

```bash
backend/.venv/bin/python -I analysis/issue1208/probe_arms.py <earth-etopo2022.bloom> --arm <arm> --out <dir>
```

The arms are monkeypatches of the running process (`runoff-half`, `leak`) or existing knobs
(`outlet*` use `river_substeps`, `lake-fine` sets `lake_step_years` and `lake_stop_mode`). They are
causal probes of a mechanism, not candidate fixes. `leak` adds 0.3 m/yr to lake evaporation, so its
water is lost, not returned downstream. The reference stepped save used for the first look was made with
two 10,000-year steps; the control does not reproduce its counts (316 bodies and 4.36 Mkm² against 282
and 3.5 Mkm²), cause unknown, so comparisons are between arms.

`lake_budget_decomposition.py` and `step0_pits_and_runoff.py` are the read-only first-look scripts
(they take two save paths and were run on the reference stepped save, which is not in the repository).

## Results (final step of each arm)

| Arm | Schedule | Bodies | Land lake area, Mkm² | Ocean discharge, 10⁶ m³/s | JSON |
|---|---|---|---|---|---|
| single20k | 1 × 20 kyr | 309 | 4.33 | 1.52 | `single20k.json` |
| control | 2 × 10 kyr | 316 | 4.36 | 1.47 | `step3/control.json` |
| runoff × 0.5 | 2 × 10 kyr | 306 | 3.93 | 0.88 | `runoff-half.json` |
| lake loss 0.3 m/yr | 2 × 10 kyr | 285 | 3.63 | 1.45 | `leak.json` |
| lake solve at 100-year slices, no early stop | 2 × 10 kyr | 316 | 4.36 | | `step3/lake-fine.json` |
| 4 × 5 kyr | 4 × 5 kyr | 371 | 6.04 | | `step3/step5k.json` |
| 10 × 2 kyr | 10 × 2 kyr | 376 | 5.76 | | `step3/step2k.json` |
| 20 × 1 kyr | 20 × 1 kyr | 394 | 6.11 | 1.71 | `step3/fine.json` |
| outlet bound, threatened pits | 2 × 10 kyr | 284 | 3.54 | 1.48 | `step4/outlet.json` |
| outlet bound, every pit | 2 × 10 kyr | 250 | 2.87 | 1.46 | `step4/outlet-all.json` |
| outlet bound, threatened pits | 20 × 1 kyr | 339 | 4.47 | 1.66 | `step4/outlet-fine.json` |

Named-basin lake area (within 6° of the point, km²), control against outlet and outlet-all: Pannonian
325,000, 282,000 and 275,000; Columbia 240,000, 67,000 and 67,000; Amazon East 155,000, 155,000 and
84,000; Amazon West 201,000, 163,000 and 75,000; Lower Egypt 150,000, 13,000 and 13,000.

Depth structure of the control: 25% of lake area is under 5 m deep, 39% under 10 m and 13.5% over 100 m;
19% of lake volume is in bodies deeper than 1,000 m. The lake-tier depth cap (1,800 m) binds on 4–7
bodies per step.

First look at the reference stepped save: 85% of lake-node supply is dry-area Fu–Budyko runoff, 13%
rain on the lake and 1.4% meltwater; mean precipitation over lake nodes is 276 mm/yr; 43% of bodies
(1.5 Mkm², mostly one to three nodes) have supply below open-water evaporation at their current area.
The pit census at step 0 was uninformative because the depression hierarchy counts every local minimum as
a closed pit (1,198 of 1,208 land leaves).
