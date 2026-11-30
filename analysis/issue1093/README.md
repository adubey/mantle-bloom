# RFC 0022 G3 tuning screen

## Status

G3 has **not passed**. No held-out seeds have been generated or evaluated. The accepted G2 MVP settings remain the leading candidate, but the tuning-stage rain-shadow criterion is not met, equatorial band contrast is inconsistent across seeds and densities, and one bounded parameter variant exceeds the density-4 runtime ceiling. The held-out gate stays sealed until a candidate passes the tuning screen and is frozen.

This screen uses only previously exposed RFC 0019 tuning seeds: `910211954`, `507012855`, and `762517225`. Run outputs are compact JSON in this directory. All runs used the two-solstice MVP and a matched four-season control, with climate densities 1 and 4. Water ledger residuals were below `1e-10` and vapor/cloud minima were nonnegative in each recorded run.

## Tuning candidates

| Candidate | Seed | Density | Equatorial/subtropical ratio | Windward wetter / median contrast (mm/yr) | Interior/coast ratio | Polar land mean (mm/yr) | Runtime (s) |
|---|---:|---:|---:|---:|---:|---:|---:|
| G2 MVP | 910211954 | 1 | 2.34 | 0.42 / -0.0001 | 0.00018 | 206.3 | 0.027 |
| G2 MVP | 910211954 | 4 | 1.93 | 0.50 / 0.0000 | 0.00007 | 171.9 | 0.267 |
| G2 MVP | 507012855 | 1 | 2.30 | 0.67 / 25.6 | 0.00000 | 118.8 | 0.028 |
| G2 MVP | 507012855 | 4 | 1.69 | 0.54 / 0.0000 | 0.00000 | 85.0 | 0.272 |
| G2 MVP | 762517225 | 1 | 2.16 | 0.54 / 0.7 | 0.00000 | 0.0 | 0.025 |
| G2 MVP | 762517225 | 4 | 1.34 | 0.47 / -1.3 | 0.00000 | 0.0 | 0.247 |
| Candidate A | 507012855 | 1 | 2.69 | 0.59 / 6.5 | 0.00000 | 114.9 | 0.032 |
| Candidate A | 507012855 | 4 | 1.89 | 0.53 / 0.0 | 0.00000 | 90.4 | 0.303 |
| Candidate A | 762517225 | 1 | 2.36 | 0.57 / 3.7 | 0.00000 | 0.0 | 0.030 |
| Candidate A | 762517225 | 4 | 1.42 | 0.48 / -0.5 | 0.00000 | 0.0 | 0.281 |
| Candidate B | 507012855 | 1 | 2.64 | 0.52 / 0.0 | 0.00000 | 91.7 | 0.035 |
| Candidate B | 507012855 | 4 | 1.93 | 0.53 / 0.0 | 0.00000 | 45.3 | 0.357 |
| Candidate B | 762517225 | 1 | 2.39 | 0.54 / 0.6 | 0.00000 | 0.0 | 0.038 |
| Candidate B | 762517225 | 4 | 1.39 | 0.48 / -0.3 | 0.00000 | 0.0 | 0.315 |

The fallback rain-shadow floor is `>=65%` and `>100 mm/yr`. No sampled candidate reaches either threshold. Candidate A uses the upper allowed transfer/advection settings and longer mixing depth; Candidate B uses the lower transfer/advection settings with faster condensation and a higher terrain scale. Both still miss the rain-shadow contrast and Candidate B also exceeds the runtime ceiling. Their exact parameters are in each JSON file's `frozen_parameters` field.

The equatorial ratio meets `1.8` on some cases, but the G2 settings fall below it at density 4 on seeds `507012855` and `762517225`. The deep-interior ratio is low in all runs, while high-latitude land coverage is absent on seed `762517225`; the polar criterion is therefore not met consistently. Peak rainfall reaches roughly 29,000–106,000 mm/yr in these runs, so the precipitation dynamic range also needs review against the RFC's intended map scale.

The baseline tuning map for `910211954` shows strongly zonal ocean bands with weak land precipitation at the requested `0–6000+ mm/yr` display scale: [density 1](tuning-maps/seed-910211954-density-1.png), [density 4](tuning-maps/seed-910211954-density-4.png). This matches the failed windward/lee contrasts and makes a visual check necessary before interpreting a numerical ratio as evidence of map fidelity.

## Reproduction

From the issue worktree, after `./bin/setup.sh --backend-only`:

```bash
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 backend/.venv/bin/python \
  bin/debug/rfc0022_g3_worlds.py --phase tuning \
  --seeds 507012855,762517225 \
  --out analysis/issue1093/tuning-base.json --timing-samples 1
```

The baseline pilot on seed `910211954` is in `pilot.json`. Candidate A and B results are in `tuning-candidate-a.json` and `tuning-candidate-b.json`.

## Limits and next step

This is a static diagnostic built around the accepted G2 kernels, generated terrain, a diagnostic W1 wind input, and an ocean-only H2 moisture source with zero vegetation recycling. It is not yet the production `compute_climate` pipeline; its density-4 timing is a prototype pipeline timing, not final G3 runtime evidence. The current wind-aligned transect metric is a screening diagnostic and should be cross-checked against rendered rainfall maps before any gate decision. The large peak values and frequent near-zero interior ratios also warrant a precipitation-map audit.

Next, validate the transect and remapping diagnostics against the RFC 0022 synthetic ridge fixtures and rainfall maps, then continue bounded tuning on the registered tuning set. Do not create or inspect held-out seeds until the candidate is frozen and the diagnostic metrics are accepted.
