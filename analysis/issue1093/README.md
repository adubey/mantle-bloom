# RFC 0022 G3 tuning screen

G3 remains open. The corrected screen finds some strong density-4 rain shadows, but all
density-1 cases miss the rain-shadow fallback. Deep land is nearly rainless, and the maps
still show ocean striping and very wet peaks. The runs use only the three previously exposed
tuning seeds. The held-out set is unopened.

## Corrected results

| Candidate | Seed | Density | Eligible transects | Windward wetter / median contrast (mm/yr) | Open-ocean equatorial/subtropical | Warm/cold coastal SST proxy | Polar land (mm/yr) | Warmed runtime median / max (ms) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| G2 parameters | 910211954 | 1 | 56 | 50.0% / +0.0 | 2.77 | 1.45 | 209.1 | 15.0 / 16.0 |
| G2 parameters | 910211954 | 4 | 1689 | 73.0% / +140.4 | 2.38 | 1.37 | 173.4 | 207.7 / 217.5 |
| G2 parameters | 507012855 | 1 | 26 | 53.8% / +18.8 | 2.63 | 1.40 | 120.9 | 14.5 / 14.8 |
| G2 parameters | 507012855 | 4 | 985 | 84.8% / +1943.4 | 1.88 | 1.67 | 85.6 | 172.8 / 173.6 |
| G2 parameters | 762517225 | 1 | 68 | 36.8% / -132.3 | 2.17 | 1.26 | — | 13.7 / 14.0 |
| G2 parameters | 762517225 | 4 | 1632 | 62.4% / +144.7 | 1.63 | 1.42 | — | 172.4 / 218.3 |
| A | 507012855 | 1 | 26 | 53.8% / +32.8 | 3.22 | 1.42 | 175.6 | 17.8 / 18.0 |
| A | 507012855 | 4 | 985 | 78.3% / +2505.8 | 2.16 | 1.65 | 136.8 | 229.3 / 246.9 |
| A | 762517225 | 1 | 68 | 35.3% / -170.4 | 2.50 | 1.26 | — | 15.6 / 15.8 |
| A | 762517225 | 4 | 1632 | 56.1% / +9.0 | 1.81 | 1.40 | — | 207.8 / 215.6 |
| B | 507012855 | 1 | 26 | 53.8% / +1.8 | 2.94 | 1.48 | 70.2 | 23.3 / 23.7 |
| B | 507012855 | 4 | 985 | 80.4% / +704.5 | 2.19 | 1.75 | 34.3 | 277.8 / 303.0 |
| B | 762517225 | 1 | 68 | 32.4% / -26.6 | 2.41 | 1.21 | — | 18.7 / 19.3 |
| B | 762517225 | 4 | 1632 | 57.7% / +6.4 | 1.77 | 1.44 | — | 244.9 / 265.3 |

- With G2 parameters, density 4 clears the primary rain-shadow thresholds on
  `507012855` and the fallback on `910211954`. The same seed can produce only a few
  dozen eligible crests at density 1 and hundreds at density 4. The script counts crest
  cells independently, so nearby transects can overlap. Fix the sampling scale and
  confirm the signal against the G2 ridge and flat controls before using it for sign-off.
- The baseline misses the 1.8 open-ocean ratio on `762517225` at density 4. Candidate A
  reaches 1.81 on that seed, but the same case falls to 56.1% / +9 mm/yr for rain shadows.
  The reported warm/cold ratios group cells by current-advected SST departures from a
  no-advection baseline. They are a proxy until the evaluation identifies western and
  eastern boundary currents and matches their latitude bands.
- Near-coast land means are 248–1,587 mm/yr across the screen. Beyond 1,500 km, means
  are 0.0008–1.75 mm/yr. Diagnose this severe attenuation using the distance profiles
  before classifying continental interiors as realistic. `762517225` has no polar land,
  so its polar mean is missing. Candidate B reaches the target polar snowfall range on
  `507012855` at both densities.
- Corrected density-4 diagnostic samples are below 297.65 ms for the baseline and A.
  B reaches 303.0 ms on `507012855`. All water columns are nonnegative. The worst
  atmospheric ledger discrepancy is `2.33e-14` and the worst measured rain transfer
  discrepancy is `6.01e-16` across the MVP and matched controls.
- The area-weighted annual RMSE against four seasons is 72–207 mm/yr. The corresponding
  solstice-contrast RMSE is 0.41–1.31 mm/yr. JSON reports annual, each matched solstice,
  and the contrast separately. Annual cell maxima reach 30,000–120,000 mm/yr and
  2.9–21.6% of the globe exceeds 6,000 mm/yr across the screen. This is a map fidelity
  concern even though the RFC peak range is open-ended.

The regenerated baseline maps show the remaining ocean striping and largely dry land on
`910211954`. The equirectangular maps are north up and clip the color ramp at
6,000 mm/yr. [Density 1](tuning-maps/seed-910211954-density-1.png) ·
[Density 4](tuning-maps/seed-910211954-density-4.png)

## Changes after peer review

- Measure crest eligibility and rainfall from the same great-circle sampler using native
  HEALPix values. The downwind bins measure mean precipitation behind the crest.
  Estimating wake healing would also need a background or matched-flat reference.
- Project SST once per run using wet overlap weights. Use the nearest wet target cell
  when a HEALPix cell has no wet overlap. The mixing depth sets both the saturation
  mass and the bulk exchange rate. This restores the consistent units of Principle 5.
- Use local height above a regional reference in the blocking kernel. The reference
  approximates the 500 km neighborhood with a ring and its center. The wind and
  two-way land fluxes are still diagnostic approximations, and the forcing here
  only supplies ocean evaporation with zero vegetation recycling.
- Precompute fixed geometry and terrain lookups. The timer includes seasonal wind
  inputs, ocean currents, SST transfers, parallel seasonal LFPM solves, conservative
  prolongation and annual remapping. Geometry preparation, generation, evidence capture,
  and the four-season control are outside the timed boundary.
- Report interface and parent mass closure under Principle 6. The accepted G2 child
  prolongation still uses terrain-only inverse beta weights. The dynamic SST and
  convergence factors enter on the moisture solve grid. The G2 transport kernels
  remain standalone, so the prototype times leave the final `compute_climate` budget
  unverified.

## Reproduction

Run after `./bin/setup.sh --backend-only`. These are generation snapshots with no tectonic
step size. The warmed benchmark uses five samples per case, one warmup, four seasonal
pool workers, and one BLAS and OpenMP thread. The host check reported no competing heavy
runs. The corrected outputs supersede the preliminary screen on the original PR commit.

```bash
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
backend/.venv/bin/python bin/debug/rfc0022_g3_worlds.py --phase tuning \
  --seeds 910211954,507012855,762517225 --timing-samples 5 \
  --out analysis/issue1093/tuning-base.json --maps-dir analysis/issue1093/tuning-maps
for candidate in a b; do
  backend/.venv/bin/python bin/debug/rfc0022_g3_worlds.py --phase tuning \
    --seeds 507012855,762517225 --timing-samples 5 \
    --params "analysis/issue1093/candidate-$candidate-params.json" \
    --out "analysis/issue1093/tuning-candidate-$candidate.json"
done
```

## Work needed to pass G3

1. Validate the scorecard on the matched synthetic ridge and flat fixtures, then on
   representative tuning maps. Use comparable transect spacing at both densities
   and measure the wake deficit relative to a control. Match coastal current
   comparisons by hemisphere and latitude band. Define coverage rules for absent
   polar land, interior land and qualifying ridges before locking the scorecard.
2. Diagnose the short continental moisture reach and excessive ocean peaks. Compare
   wind blocking, transport and terrain sampling against fixed controls. Evaluate
   the RFC's bounded evaporation and vegetation recycling with an explicit water
   ledger, and compare elevation-only beta with temperature-modulated polar beta.
   Inspect native and remapped fields to locate the source of the remaining striping.
3. Finish a bounded P1 calibration across the full tuning set at both densities.
   Use P2 only if P1 still misses the rain-band target. Measure the complete path
   that would feed `compute_climate`, including the interface costs, with warmed
   repetitions at density 4. Freeze one candidate, its timing protocol and the
   scorecard before selecting any fresh seeds.
4. Evaluate the frozen candidate once on at least five fresh seeds at densities 1
   and 4. Apply the thresholds in [RFC 0022](../../rfc/0022-annual-climate-wind-and-lfpm.md#diagnosis-gates)
   and report each world and density. Include annual maps, the matched four-season
   control, wake profiles, residence time, ocean evaporation and precipitation
   shares, Köppen biome shares, atmospheric and transfer ledgers, and runtime.
   Record G3 as passed only if the held-out evidence meets the accepted criteria.
