# Starting continents, cratons and plate motion

This first trial for [#1135](https://github.com/adubey/mantle-bloom/issues/1135) follows design principle 8. Plate geometry determines the contacts that can pull, so the trial measures the plate-area distribution, plate speeds, and how much of each plate’s boundary is classified as subducting. The probe wraps the existing generator and uses the normal stepper. Its overrides apply only inside the offline probe.

## Earth references

- **Continental crust.** Cogley’s continental-margin inventory gives 210.4 million km², or 41% of the surface. Mantle-Bloom’s default continental-crust target is 50%. The probe uses the usual 29% dry-land target in both cases. [Cogley (1984)](https://doi.org/10.1029/RG022i002p00101)
- **Cratons.** Sum the `area` field in Hasterok’s 114 Archean-basement polygons, including the reworked areas, and group by `prov_group` (or `id` when empty). The result is 40.87 million km² across 59 groups. The largest group is 5.18 million km², and the three largest contain 28.3% of the mapped area. The inventory is about 19% of Cogley’s continental area. It maps known Archean basement. Mantle-Bloom’s craton tracer represents strong lithospheric blocks and can include younger material. [Hasterok et al. (2022)](https://doi.org/10.1016/j.earscirev.2022.104069) · [Polygon revision](https://github.com/dhasterok/global_tectonics/tree/6cdcbf021178e9adf65e7f9c3d77c5497a976bf4/plates%26provinces/shp)
- **Plate area and boundary motion.** The PB2002 comparison in #995 finds 7 major plates (at least 20 million km²), 13 minor plates (1–20 million km²), and 32 microplates (under 1 million km²). It puts 35 of 52 plates below 5% of their perimeter pulled and the median relative boundary speed at 2.99 cm/yr. The model measures its own boundary band with the existing force classifier. Length shares are comparable as trends because PB2002 traces individual boundaries. [Bird (2003)](https://doi.org/10.1029/2001GC000252) · [#995 comparison](../issue995/earth-boundary-shares.json)
- **Absolute motion.** NNR-MORVEL56 gives a global area-weighted surface RMS of 4.39 cm/yr. Across plates, the unweighted 10th, 50th and 90th percentiles of the plate RMS speeds in Table 1 are 1.45, 4.30 and 7.23 cm/yr. A plate’s surface RMS depends on the distribution of its area around its Euler pole. [Argus, Gordon and DeMets (2011), Table 1](https://doi.org/10.1029/2011GC003751)

## Trial and measurements

The geography trial reduces continent-size Dirichlet concentration from 32 to 12 and craton cluster concentration from 8 to 2. The existing cratons-first assembly then joins more nuclei into composite cores. The microplate trial cuts six oceanic patches of 0.65–0.90 million km² from existing plate margins, roughly a fifth of PB2002’s microplate count. Each cut leaves the host above its usual cell floor and keeps both footprints connected on the generation lattice. The patches use their own floor of 24 lattice cells at density 1. The normal 700-cell floor for the large-plate partition is too large to resolve a sub-million-km² plate at this density.

The motion estimate starts with the coupled torque solution. For each plate the probe uses its cell areas and positions to sum the tensor `area × (I − r rᵀ)`, then removes the single common rotation that minimizes the global area-weighted squared velocity. The common rotation cancels from relative boundary motion. Multiplying all remaining Euler vectors by one factor sets global RMS speed to 4.39 cm/yr. Plate percentiles, relative boundary speed and pulled shares are comparisons against observations, with only the global RMS used for the fit. The resulting rad/yr vectors are recorded per plate. The production stepper continues to solve its own motions.

### Generation and the first 500,000 years

Seeds 7, 11 and 2024 at density 1 use the same 50% continental-crust target in both arms. The full stepper advances each world once. Plate counts below are major / minor / microplate at age zero. The near-zero group counts plates with under 5% of their own band pulled after that first step, evaluated under the Earth-scaled estimate.

| Seed | Starting plate counts, current → trial | Cratons, current → trial | Top three craton area, current → trial | Near-zero group at 0.5 Myr, current → trial | First step, current → trial |
| --- | --- | --- | --- | --- | --- |
| 7 | 16 / 2 / 0 → 12 / 8 / 6 | 54 → 35 | 14% → 22% | 4/18 → 12/26 | 6.8 s → 8.2 s |
| 11 | 9 / 0 / 0 → 8 / 1 / 6 | 30 → 13 | 36% → 48% | 0/9 → 0/15 | 7.6 s → 11.1 s |
| 2024 | 11 / 0 / 0 → 10 / 1 / 6 | 48 → 30 | 25% → 30% | 2/11 → 3/17 | 8.2 s → 10.0 s |

All 18 trial microplates remained under 1 million km² through the first step. At generation, the measured plates classified as microplates had 32–51 cells. The first-step median elapsed time increased from 7.6 to 10.0 seconds in these single runs. Geography and plate count both changed, so the timings measure the whole prototype. In seed 11, belts covered 6.7% of continental area, below RFC 0009’s 10–30% layout band. The 50% target trial left about 39–40% of continental area assigned to cratons.

The trial’s unscaled starting global RMS speed was 0.50–1.22 cm/yr. After scaling, the median plate RMS across the three runs was 3.64–4.34 cm/yr and the median relative boundary speed was 2.20–3.19 cm/yr. The slow tail remained too fast at 2.04–2.32 cm/yr at the 10th percentile. The initial estimates gave a near-zero pulled group of 10/26, 0/15 and 2/17 against Earth’s 35/52. The raw classifier called many more plates nearly pull-free at generation because their unscaled convergence was weak. Report both readings when judging the geometry.

With the new geography held fixed, adding the margin plates changed the estimated median pulled share at 0.5 Myr from 29.8% to 7.7% for seed 7, from 45.2% to 40.8% for seed 11, and from 43.4% to 34.5% for seed 2024. The near-zero group grew from 8 to 12 for seed 7, stayed at zero for seed 11, and went from 2 to 3 for seed 2024. Seed 11 shows that adding a small-plate tail alone need not create a slab-free group.

### Survival at 100.5 million years

For seed 7, each arm used one 0.5 Myr step and twenty 5 Myr steps with climate and biomes disabled, as in the #995 plates-only probe. At 100.5 Myr, the current generator had 26 plates (13 major, 13 minor, zero micro). The trial had 32 (10 major, 17 minor, 5 micro). All six seeded plate IDs survived. Five measured 0.13–0.71 million km², and the sixth grew to 1.07 million km².

| Measurement at 100.5 Myr | Current generation | Margin trial |
| --- | --- | --- |
| Near-zero pulled group, raw solve | 21/26 | 24/32 |
| Near-zero pulled group, Earth-scaled estimate | 2/26 | 8/32 |
| Median pulled share, Earth-scaled estimate | 29.5% | 28.1% |
| Median relative boundary speed, Earth-scaled estimate | 2.20 cm/yr | 1.63 cm/yr |
| Median wall time per 5 Myr step, plates-only | 1.21 s | 1.35 s |

One mature world supports microplate persistence, and its estimated pulled distribution still falls short of Earth’s concentration. The 21-step comparison measures tectonics with climate and biomes disabled. The full surface-process comparison above covers the first step. Promotion to the default generator would need the RFC 0009 layout and survival checks, #770 pseudo-suture regeneration, the RFC 0018 calibration cohort, and a coupled-model timing and survival comparison across more seeds. The prototype provides no change to load or step code for existing saves.

### Earth-reference crust and craton coverage at generation

The 41% continental target produced 209.2 million km² of continental crust on each of the three seeds. Keeping the usual 40% craton share yielded 83.4–83.7 million km² of craton. Reducing that share to 20% yielded 41.6–41.9 million km², with the largest craton per world at 5.5–7.7 million km². The latter case gave 18–25 cratons with 29–41% of their area in the three largest. The mapped Archean reference has more named patches at a similar total area. All three smaller-coverage worlds fell below the existing belt target at 6.6–8.0%.

At the app’s default point density of 4, seed 7 with the 41% and 20% targets generated 25 plates (12 major, 7 minor, 6 micro). The microplates measured 0.64–0.88 million km² and contained 140–194 surface cells. This world assigned 41.8 million km² to 22 cratons. Its Earth-scaled plate RMS percentiles were 3.01, 4.47 and 6.88 cm/yr. That resolution check also shows the deficit of very slow plates.

### Transform-like motion

The follow-up uses the 50% crust target at density 1. Both arms step without climate and biomes and sample seeds 7, 11 and 2024 at 0.5 Myr, plus seed 7 at 100.5 Myr. The probe weights each boundary-band sample by the front length it represents. It measures the share with less than 1 cm/yr of opening or closing, and separately the share where sideways motion exceeds opening or closing. Slow convergence or divergence can meet the first criterion, so the second check helps interpret it. Earth’s comparison uses PB2002 segments counted once. See [Earth boundary shares](../issue995/earth-boundary-shares.json) and [earlier comparisons](../issue995/README.md#7-earths-plate-boundary-geometry-pb2002-against-the-model).

| At 0.5 Myr | Boundary with normal speed under 1 cm/yr | Boundary with more sideways than normal motion | Median relative speed |
| --- | --- | --- | --- |
| Earth | 45.3% | 44.0% | 2.99 cm/yr |
| Current generation, raw solve | 76.9–94.1% | 41.8–43.5% | 0.52–0.77 cm/yr |
| Margin trial, raw solve | 77.4–96.2% | 39.9–48.1% | 0.34–0.63 cm/yr |
| Current generation, Earth-scaled estimate | 26.5–39.7% | 41.8–43.5% | 2.45–3.31 cm/yr |
| Margin trial, Earth-scaled estimate | 29.5–38.9% | 39.9–48.1% | 2.21–3.32 cm/yr |

The raw solve gave the margin trial a global RMS speed of 0.45–1.24 cm/yr at 0.5 Myr. A large majority of plates then had under 5% of their band classified as pulled, because the slab gate requires closing faster than 1 cm/yr. At Earth-scaled speeds, only 12/26, 0/15 and 3/17 passed the under-5% test, against 35/52 on Earth. For seed 7 at 100.5 Myr the trial’s Earth-scaled estimate reached 47.5% low-normal-motion boundary and 45.4% sideways-dominant boundary. The slab-poor group rose from 2/26 in the baseline to 8/32 in the trial, while the trial’s relative boundary speed was 1.64 cm/yr. [Per-world boundary results](boundary-motion.json)

The [contact-brake sweep](contact-brake-sweep.md) follows the raw solve at three contact-resistance settings. The [mantle-flow sweep](mantle-flow-sweep.md) holds the brake at 0.25 and varies the strength of the prescribed flow. The [warm-up sweep](mantle-warmup-sweep.md) crosses four initial and three later flow settings. Paired solves with slab pull disabled measure its immediate contribution at each world state.

The [early-flow and brake switch sweep](mantle-brake-switch-sweep.md) varies the brake during a fast initial-flow phase, then returns it to 0.25 when flow drops at 5 Myr. The listed parameter grid has eight settings, including one reused from the warm-up sweep.

The [12-setting warm-up and constant-brake sweep](mantle-brake-flow-12-sweep.md) holds each brake value constant across the 5 Myr flow switch, for early flows 8× and 4× and late flows 1× and 2×.

## Reproduction

The baseline was detached at `f499c56d`. Both worktrees used pinned dependencies and the native extension. [Results](results.json) contains the sampled areas, Euler vectors, step timings and per-plate boundary fractions. From the relevant worktree, run the [probe](../../bin/debug/probe_earthlike_generation.py) for each arm after checking the compute budget. Copy the probe into the baseline worktree’s `bin/debug` first. Use `--variant cratons` for the geography-only control.

```sh
backend/.venv/bin/python bin/debug/probe_earthlike_generation.py \
  --variant baseline --seeds 7 11 2024 --step-years 500000 --out /tmp/mb-1135-baseline.json
backend/.venv/bin/python bin/debug/probe_earthlike_generation.py \
  --variant margins --seeds 7 11 2024 --step-years 500000 --out /tmp/mb-1135-margins.json
```

For the tectonics continuation, use seed 7 and replace the step options in each command with `--plates-only --step-years 500000` followed by twenty `5000000` values.

For the lower continental coverage cases, add `--continental-fraction 0.41` to the margin command and omit `--step-years`. Add `--craton-share 0.20` for the Archean-area trial. Add `--density 4` to repeat the resolution check on seed 7. Use `--maps <directory>` to render the starting maps.

## Full generation with synthetic relief

The first end-to-end follow-up explicitly passed `cratons_first=True` and
`synthetic_relief=True` to `generate_world`, then advanced each world by 0.5 Myr with the
normal coupled stepper. Both arms used the 50% continental-crust target, 29% land target,
default node density 4, and seeds 7, 11 and 2024. The candidate is the `margins` variant
above; baseline and candidate used the same seed and settings. Two more paired seeds,
314159 and 271828, bring the candidate cohort to five worlds. Results are in
`full-generation-density4-seed7-{baseline,candidate}.json` and
`full-generation-density4-seeds11-2024-{baseline,candidate}.json`, plus
`full-generation-density4-seeds314159-271828-{baseline,candidate}.json`.

| Seed | Plates, baseline → candidate | Candidate microplate area (million km²) | Weak-belt share of continental area, baseline → candidate | Land fraction, baseline → candidate | First 0.5 Myr step, baseline → candidate |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 7 | 17 → 24 | 0.625–0.869 | 16.9% → 11.1% | 29.15% → 28.59% | 14.57 s → 15.17 s |
| 11 | 9 → 15 | 0.634–0.884 | 16.9% → 8.8% | 29.27% → 29.63% | 13.98 s → 11.58 s |
| 2024 | 11 → 17 | 0.630–0.889 | 22.6% → 9.3% | 28.66% → 28.87% | 12.94 s → 12.59 s |
| 314159 | 19 → 23 | 0.628–0.902 | 19.5% → 10.5% | 28.88% → 28.94% | 13.49 s → 8.45 s |
| 271828 | 17 → 25 | 0.643–0.897 | 21.5% → 10.1% | 28.66% → 28.43% | 8.84 s → 11.72 s |

All 30 candidate microplates survived the first step across the five seeds. At generation,
land was on continental crust in both arms. After the first step, five of ten worlds had
4,097–25,231 km² of dry land over oceanic crust. The measured continental share stayed near
50%, and global land stayed within 0.7 percentage points of the 29% target. Candidate weak-belt coverage meets
RFC 0009's 10% lower bound in three of five seeds, and misses it in seeds 11 and 2024. This
craton/layout variant does not pass that criterion consistently. The single-run timings are
noisy and do not establish a runtime change.

Across the first steps, the absolute land-water ledger residual stayed below 13,248 m³ in
both arms, and the glacier-ledger residual stayed at or below 128 m³. These are negligible
next to each world's ~1.2×10¹⁸ m³ water budget. The generation-time eustasy reconstruction
delta is recorded separately in the JSON because the water budget is initialized before the
hydrology bootstrap establishes ocean-connected basins and seeds ice. This is distinct from
the per-step water ledger residual. The historical JSONs also record sea level and the
reconstruction delta, but their trapped-water summary predates the corrected water-equivalent
accounting in the probe.

The bootstrap emitted glacier drainage, depth-cap, and lake-cap/overflow diagnostics in
some worlds in both arms. All ten worlds completed generation and their first coupled step;
the warnings did not prevent water-ledger closure. They remain a follow-up to track if later
seed cohorts show a systematic difference.

The ten baseline/candidate maps are retained in the local issue capture with a neighboring
`SHA256SUMS`; raw world saves are not checked in. Reproduction, one arm at a time:

```sh
backend/.venv/bin/python bin/debug/probe_earthlike_generation.py \
  --variant baseline --seeds 7 11 2024 314159 271828 --density 4 --step-years 500000 \
  --maps <capture-dir> --out analysis/issue1135/full-generation-density4-baseline.json
backend/.venv/bin/python bin/debug/probe_earthlike_generation.py \
  --variant margins --seeds 7 11 2024 314159 271828 --density 4 --step-years 500000 \
  --maps <capture-dir> --out analysis/issue1135/full-generation-density4-candidate.json
```

## Continental block count diagnostics (A, B, C)

The `margins` probe now accepts three independent experimental controls. Omit them to run
the current baseline settings; combine any subset to test interactions:

- **A — ocean gaps:** `--ocean-gap-km N` reserves the protected cores and belts, then
  restricts connected margin growth to cells at least `N` km from another block. This is a
  margin-clearance control; protected cores and belts can still be closer than `N` km. The
  output reports actual minimum distances between all crust blocks and counts any resulting
  disconnected crust or land components.
- **B — more starting blocks:** `--continent-count-range MIN MAX` changes the number of
  requested continent centres in the cratons-first layout.
- **C — emergent land floor:** `--min-emergent-share FRACTION` reserves at least that
  fraction of dry-land nodes on each continental block of at least 5 million km², while
  keeping the global land budget fixed. Floors are node-count based; if their sum exceeds
  the global land budget they are scaled proportionally. Per-block achieved dry-land shares
  at generation are reported. The floor is applied after plate partitioning, so its
  plate-boundary length over land is a descriptive diagnostic, not a partition-aware result.
  That boundary metric counts edges with dry land on both sides; one-sided coastal edges are
  reported separately. Blocks below the threshold retain baseline ranking behavior.

For example, this runs A, B and C together for five seeds and samples the initial world
and the world after 0.5 Myr:

```sh
backend/.venv/bin/python bin/debug/probe_earthlike_generation.py \
  --variant margins --seeds 7 11 2024 314159 271828 --density 4 \
  --ocean-gap-km 300 --continent-count-range 6 10 --min-emergent-share 0.45 \
  --step-years 500000 --out analysis/issue1135/landmass-abc.json
```

The JSON records the current Git SHA and dirty-worktree status, requested and placed centre counts, represented
blocks, requested and actual crust area per block, area shortfall, inter-block distances,
crust and preliminary-land connected components, and dry-land components sampled from the
upper live plate surface at each simulation lattice point. Trapped-water components use the
same thresholds and ice conversion as the model, with a reported breakdown residual. Per-block
land shares are reported at generation only because plate motion changes coordinate frames.
The probe also reports how many
components meet 1 and 5 million km². These are diagnostic starting values, not tuned
recommendations; vary one flag at a time before testing combinations.

The five-seed generation comparison above is historical: its baseline used `f499c56d`,
before later bootstrap and step changes reached `origin/main`. Do not use that table to
attribute post-step water, sea-level, or exposed-shelf differences to the layout alone.
Run a fresh paired baseline and candidate at the same code SHA before drawing those
comparisons. Seeds 7, 11 and 2024 informed the original margin settings; 314159 and 271828
were added later and are not a held-out validation cohort.
