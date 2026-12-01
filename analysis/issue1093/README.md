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

## Expanded G3 tuning

**Gate decision.** G3 remains open. Across 78 calibration cases and 24 follow-up controls
on the three registered seeds, no P1 candidate cleared the rain-shadow fallback on all
three worlds at both densities. Smoothed P1 met the rain-band target, including in the
control with both convergence and marine-stability beta modulation disabled. The RFC
triggers P2 when P1 misses the band target. The held-out evaluation requires a frozen
candidate, and the tuning screen did not produce one.

### Scorecard and controls

- Place potential transects on the same equal-area nside 32 anchors at both densities,
  roughly 200 km apart. Project the annual mean wind onto each anchor's tangent plane.
  Require a rise above 1,000 m from 900 km upwind and a drop above 200 m toward the
  downwind endpoint. Compare native rainfall at 225, 450, and 675 km on each side.
  Broad plateaus can qualify if both shoulders fall within the 900 km window.
- Check the sampler on G2's zonal and finite ridges and matched flat terrain, with
  identical winds, evaporation, and season sampling. The terrain-free fixture yields
  zero eligible crests. At the ridge coordinates, median windward-minus-lee contrast
  is 423–535 mm/yr with the ridge and 320–419 mm/yr on the flat runs. Ordinary inland
  drying accounts for much of the absolute contrast. The ridge adds a further
  97–148 mm/yr across these fixtures. The zonal wake deficit falls from 0.60–0.68 at
  900 km to 0.07–0.24 at 2,250 km. The finite ridge retains a large deficit over these
  windows. See [fixture measurements](scorecard.json).
- On worlds, compare the lee rain at 900, 1,350, 1,800, and 2,250 km with a run that caps
  condensation terrain at 700 m, preserving winds, sources, seasons, and topographic
  blocking. This isolates the condensation response. Report both rates and omit the
  relative deficit when the reference is under 1 mm/yr.
- Match coastal samples within 500 km of land by hemisphere and 5° latitude band
  between 20° and 60°. Western basin boundaries require land to the west, poleward
  flow above 0.05 m/s, and SST at least 0.5 °C warmer than the no-advection baseline.
  Eastern boundaries mirror those tests. Weight each matched band's warm-minus-cold
  rain difference by the smaller of the two sampled areas.
- Missing qualifying mountain, deep interior, polar land, or current-pair coverage
  is unscored. Report it separately from a pass or fail and include the number of
  cases scored at each density. A gate with no applicable evidence at a density
  cannot be certified on that metric.

### What changed the rain distribution

| Tuning result | Evidence |
|---|---|
| Inland freshwater supplies nearly all of the recovered interior rain | With the broad-thermal W1 configuration, vegetation alone gives 0.05–1.01 mm/yr beyond 1,500 km. Inland water alone gives 5.0–137.2 mm/yr. The combined variant gives 5.6–136.9 mm/yr. This H2 sensitivity uses persisted lake and channel depths for fractional water cover, zero evaporation on frozen land, and Köppen-dependent recycling capped at 0.30 from an explicit preceding rainfall solve. The comparison closes the atmospheric ledger. |
| Ocean striping originates upstream of the compatibility remap | Broad sea-level thermal forcing lowers density-4 peak winds from 128–178 to 17–44 m/s and reduces the most extreme peaks. In matched 2° bands, broad-W1 density-4 native roughness is 0.87–1.01 and remapped roughness is 0.83–0.96. Mapping a constant field gives about 0.0021. Turning off convergence and SST beta modulation reduces native roughness to 0.38–0.47 with the ≥1.8 band ratio intact, so that modulation explains part of the remaining banding. |
| Cold beta sensitivity changes polar rain modestly | For broad W1 with H2, applying the cold beta factor moves polar rain from 60/80 to 61/84 mm/yr at densities 1/4 on seed 507012855, and 107/163 to 109/168 on seed 910211954. Seed 762517225 has no polar land. |
| Terrain response does not transfer to two of three seeds | The steeper terrain-beta variant gives a detectable shadow on 507012855 at both densities. On 762517225 and 910211954 it still has only 46–55% windward-wetter transects and median contrast from about −3 to 0 mm/yr. Changing condensation and fallout times, reducing the dispersion length, increasing inland transport, and turning off wind blocking also leave the second and third worlds short. |
| Warm western boundaries are not consistently wetter | For the steeper terrain-beta variant, matched warm-minus-cold differences range from −344 to +479 mm/yr. The contrast is positive on one of the three seeds and negative on the other two at both densities. |
| Conservation holds across the screen | The worst atmospheric discrepancy across the MVP, four-season and flattened controls is 3.17e-14. The worst rain transfer discrepancy is 7.05e-16. |

The scorecard measures distribution and conservation separately. Restoring inland sources
helps Principle 6's water accounting and the continental map, but the measurable
rain-shadow invariant still fails on two seeds. The result does not establish that
all single-layer moisture models fail.

### Runtime and remaining decision

The current production `compute_climate` was timed directly at density 4. The candidate
was timed as a standalone full snapshot returning `ClimateFields`. That path includes
terrain resampling, wind, currents, LFPM, vapor and rain transfers, classification, and
swells, with static grid and remap geometry reused. RFC 0022 reserves changing the
production path for implementation after the diagnosis gates.

The steeper terrain-beta snapshot took 282.4–286.4 ms at the median. Its maximum was
297.8 ms against the strict 297.65 ms budget. The current diagnostic `compute_climate`
took 160.8–174.2 ms at the median on the same worlds in that run. The H2 snapshot
took 232.7–247.5 ms at the median and peaked at 250.5 ms. The steeper candidate is
close to the timing limit, while H2 shows that the main blocker is rainfall fidelity.
See [steeper terrain-beta timing](full-snapshot-timing.json) and [H2 timing](full-snapshot-h2-timing.json).

G3 cannot be signed off on this evidence. The remaining direction is whether to revise
RFC 0022 to test vertically stratified moisture, as its falsification section proposes,
or put the workstream on hold. Spending the held-out set now would evaluate a candidate
that already fails known cases.

### Reproduce the expanded screen

These are static generation snapshots. There are no tectonic step sizes. The sweeps
measure one warmup and three repeated MVP calls per case. The full snapshot command
uses one warmup and five samples. The host compute checks reported no competing heavy runs.

```bash
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
backend/.venv/bin/python bin/debug/rfc0022_g3_scorecard.py \
  --out analysis/issue1093/scorecard.json
for batch in stage2 stage3 ablations; do
  backend/.venv/bin/python bin/debug/rfc0022_g3_tune.py \
    --candidates "analysis/issue1093/tuning-$batch-inputs.json" --out "tuning-$batch.json"
done
for name in full-snapshot full-snapshot-h2; do
  backend/.venv/bin/python bin/debug/rfc0022_g3_full_snapshot.py \
    --params "analysis/issue1093/$name-params.json" --out "analysis/issue1093/$name-timing.json"
done
```

See the [compact per-case sweep](expanded-tuning.json) and the
[steeper terrain-beta candidate details](strong-topographic-evidence.json) for per-band
current results, matched seasonal and wake controls, residence times, and Köppen and
ocean water shares.

## Two-layer rain-shadow diagnostic

This static control tests whether layering improves the rain shadow over the G2
zonal and finite-width ridges at densities 1 and 4. Each ridge is paired with flat
terrain on the same coast. For each fixture the single-layer flat solve supplies the
prescribed ocean evaporation map for every comparison. This keeps the total water
input and its location fixed. The run uses no world seeds.

The two-layer sensitivity puts surface evaporation into the lower layer. It tests
7 and 16 m/s equatorial wind speeds in the lower and upper layers, respectively,
against 10 m/s in the original layer. It represents cooler upper-layer conditions
by reducing the cloud-to-vapor equilibrium factor beta to 0.5 or 0.25 of the lower
layer value. The background upward exchange has a 24-hour timescale, with twice
that rate downward. Directed ridge exchange adds the along-wind terrain slope
times the lower-layer wind speed, divided by a 2,000 m layer depth. The doubled
exchange variant tests sensitivity to that coefficient. All transfers debit one
layer and credit the other. Horizontal transport, condensation and fallout use
the G2 solver. Precipitation from both layers reaches the surface.

| Fixture | Density | One layer (mm/yr) | Two layers without lift (mm/yr) | Two layers with lift (mm/yr) | Ridge contribution, one → two with lift (mm/yr) |
|---|---:|---:|---:|---:|---:|
| Zonal | 1 | 562.3 | 292.9 | 295.6 | 134.5 → 48.4 |
| Finite width | 1 | 460.3 | 219.4 | 223.7 | 101.4 → 20.8 |
| Zonal | 4 | 464.4 | 205.3 | 208.7 | 110.6 → 18.0 |
| Finite width | 4 | 419.5 | 192.5 | 195.7 | 85.0 → 19.0 |

The table gives the median windward-minus-lee contrast across eligible transects.
The ridge contribution subtracts the matched flat median from the ridge median.
Upslope exchange adds 2.7–4.2 mm/yr to the absolute contrast relative to the same
two layers without lift. The ridge contribution nevertheless shrinks in all four
comparisons. Windward enhancement relative to the flat control drops from
137–154 to 50–62 mm/yr, and lee drying drops from 27–41 to 7–12 mm/yr.

The identical-layer control reproduces the single-layer rain field. Putting all
the evaporation in the lower layer also leaves total rainfall unchanged when
winds and reactions are identical. Shear by itself changes the ridge contribution
by about −5 to +9 mm/yr. The cooler-upper-layer control reduces the moisture
available offshore from 8.65–8.67 to 7.56–7.58 kg/m² before terrain lift occurs.
Cooling aloft is the main contributor to the weaker shadows in this configuration.

All 72 reported ridge and flat solves converged in S1. The worst atmospheric
ledger residual is 5.28e-13, and the worst independent residual after rainfall
transfer is 1.75e-15. The prototype tests an empirical cooler-layer reaction and
prescribed exchange. It does not resolve parcel thermodynamics or vertical wind.
It provides evidence against this specific two-layer closure as a G3 rain-shadow
fix. The accepted model and G3 gate remain in place.

```bash
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 backend/.venv/bin/python \
  bin/debug/rfc0022_stratified_ridge.py --out analysis/issue1093/stratified-ridge.json
```

[Per-fixture controls, moisture and wake profiles](stratified-ridge.json)

## Twenty-world single-layer evaluation

The frozen steeper terrain candidate was evaluated on 20 additional generated worlds at both densities. At both densities, 6/20 worlds met the rain-shadow fallback, 3/20 had the expected coastal current contrast, and 1/20 met both. The [evaluation report](eval20-report.md) gives the per-world scores, cross-world spread, runtime, and reproduction protocol.

## Inverse rain-shadow calibration

The target is one shared parameter set that clears both rain-shadow fallback thresholds
on all six tuning cases. The search used seeds 507012855, 762517225, and 910211954 at
densities 1 and 4. It did not draw on the 20-world evaluation.

The search varied nine existing parameters: the condensation and fallout times,
the sea-level equilibrium factor, its elevation scale and floor, the dispersion
length, the mixing depth, the advection multiplier, and the bulk transfer coefficient.
All wind, recycling and rain-band choices were held at the frozen evaluation settings.
The diagnostic bounds are saved with the results. Each candidate's loss is the worst
case plus the mean case of the sum of the two normalized threshold shortfalls.
The contrast shortfall is capped at two units to limit the effect of large negatives.
A score of zero reaches both numeric targets, with the reported pass flag enforcing
the strict contrast inequality.

A deterministic Sobol sequence produced 32 initial proposals and 16 proposals at each
of two progressively tighter radii around the best result. Across 65 settings including
the baseline, 30 passed two cases, 23 passed one, and 12 passed zero. The best setting
by either shortfall or pass count retained only the original two passes. The four
remaining median contrasts stayed below 1 mm/yr. The best full scorecard closes the
water ledger and meets the ocean-band and interior criteria in all six cases. It
gives the expected coastal current contrast in two cases.

| Seed | Density | Original windward wetter / contrast (mm/yr) | Best fit windward wetter / contrast (mm/yr) |
|---|---:|---:|---:|
| 507012855 | 1 | 66.5% / +119.45 | 67.0% / +104.40 |
| 507012855 | 4 | 68.9% / +145.84 | 67.5% / +137.81 |
| 762517225 | 1 | 45.7% / −2.67 | 47.6% / −1.17 |
| 762517225 | 4 | 54.8% / +0.04 | 56.7% / +0.59 |
| 910211954 | 1 | 54.3% / +0.01 | 55.1% / +0.02 |
| 910211954 | 4 | 52.7% / ≈0 | 52.4% / ≈0 |

The finite search supplies a diagnostic limit for the tested ranges and forcing.
It does not rule out every setting, and calibrating to aggregate target values
does not uniquely identify a set of physical coefficients.

```bash
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 backend/.venv/bin/python \
  bin/debug/rfc0022_inverse_rain_shadow.py --out analysis/issue1093/inverse-rain-shadow.json
```

[Parameter bounds and per-candidate results](inverse-rain-shadow.json)

## Wind bug audit and remaining rain-shadow failure

Two G3 diagnostic defects were isolated. The thermal forcing subtracted a 5° bucket
mean instead of the value on the true HEALPix latitude ring. That introduced jumps
into temperature anomalies and artificial pressure gradients. The wind wrapper
also passed the opposite sine convention to the native rotation near the poles.
The Rust force balance and transport equations retain their existing conventions.

A manufactured, perfectly zonal temperature field should have zero thermal anomaly
everywhere. The old calculation introduced up to 1.69 °C of anomaly. The resulting
peak spurious pressure gradient was 0.50 Pa/km at nside 32, 1.30 Pa/km at nside 64,
and 2.89 Pa/km at nside 128. True ring averaging reduces those gradients to
roundoff. SST conditioning also uses ring means, interpolating across fully dry rings.
The rotation regression compares the geographic output directly with a Cartesian
projection. The old sine differs for 8, 48, and 224 polar cells at those resolutions.

The rerun uses the same steeper terrain parameters and the same three tuning seeds as
the earlier results. Values below are windward-wetter fraction and median contrast.

| Seed | Density | Before fixes (%, mm/yr) | After fixes (%, mm/yr) |
|---|---:|---:|---:|
| 507012855 | 1 | 66.5 / +119.4 | 65.9 / +185.4 |
| 507012855 | 4 | 68.9 / +145.8 | 69.4 / +195.3 |
| 762517225 | 1 | 45.7 / −2.7 | 44.6 / −17.6 |
| 762517225 | 4 | 54.8 / ≈0 | 50.4 / ≈0 |
| 910211954 | 1 | 54.3 / +0.01 | 55.2 / +0.6 |
| 910211954 | 4 | 52.7 / ≈0 | 58.0 / +2.0 |

At density 4, ocean row roughness falls from 0.30–0.35 to 0.022–0.025. Peak winds
on the two worlds that previously reached 33 and 44 m/s fall to 15–16 m/s.
The rain-shadow fallback still passes on two of the six cases. Recomputing each
transect using the wind of the same solstice and its matching rain field leaves
both failing worlds well below the fallback in both seasons. A bad annual mean
wind direction by itself cannot account for these failures.

The paired terrain control holds the winds, evaporation treatment, and lagged
recycling fixed and caps the terrain seen by condensation at 700 m. The trace
measures the windward-minus-lee contrast of the ridge minus control rain at each
transect. Among transects with at least 1 kg/m² of upwind vapor in that control,
the median ridge contribution is 619–768 mm/yr for 507012855, 312–333 mm/yr for
910211954, and only about 12 mm/yr for 762517225. The drier group has median
contributions near zero or up to 11.5 mm/yr. The vapor split is an explanatory
diagnostic. It does not affect eligibility or the gate criteria.

The audit establishes why some ocean striping appeared and where the corrected
rain-shadow signal remains weak. These runs satisfy the Principle 6 water ledger,
with maximum discrepancy 2.40e-14. The earlier inverse fit and 20-world results
use the pre-fix code. The three-world rerun does not update their pass-rate estimates.

```bash
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 backend/.venv/bin/python \
  bin/debug/rfc0022_g3_ridge_audit.py --out analysis/issue1093/rain-shadow-bug-audit.json
```

[Corrected scorecards, terrain controls, and solstice audit](rain-shadow-bug-audit.json)

## Mountain precipitation terms

The [mechanism audit](mountain-mechanism.md) derives the rainfall equation and
separates conversion, vapor, cloud transport, and terrain-dependent remapping
on the original tuning worlds. It also includes isolated lee ocean evaporation
and a full wind-grid moisture control on the weakest world.

## Mountain categories by land and elevation

The [category tables](mountain-categories.md) rerun the corrected single-layer solver on the 20-world cohort. They separate wet and dry windward land cases from transects that sample ocean, then split the mean land elevation at 2,000 m.

## Revised-scorecard held-out evaluation

**G3 remains open.** Six fresh worlds at densities 1 and 4 pass the revised
rain-shadow criterion in both wet-land elevation bands, the open-ocean rainfall
ratio, and the continental-interior ratio. The expected warm-western minus
cold-eastern coastal rain contrast is negative on average at both densities;
one world is below the 20 mm/year polar-land floor at both densities. The water
ledger and density-4 full-snapshot runtime pass.

See the [held-out report](g3-heldout-report.md), [seed and parameter manifest](g3-heldout-manifest.json),
[per-world results](g3-heldout-results.json), and [full-snapshot timing](g3-heldout-full-snapshot-timing.json).
The twelve annual maps are retained in the local run capture archive, outside the repository.

## Coastal current contrast after the held-out result

This section uses only the registered tuning seeds (`910211954`, `507012855`, `762517225`) for runs and parameter choices. The held-out JSON was read for diagnosis only; no held-out seed was rerun.

**The sign of the contrast follows the onshore wind, not the SST.** The scorecard matches warm western-boundary and cold eastern-boundary coastal ocean in 5° bands from 20° to 60°. On the tuning seeds with the frozen candidate, the warm side is 2.1–3.3 °C warmer than the cold side in every band. At 25–30° the easterlies blow onshore at the warm coast (+2.5 m/s vs ≈0) and the warm side is wetter. From 30° to 55° the westerlies blow onshore at the cold coast (+1.5 to +3.8 m/s vs +0.5 to +0.7 at the warm coast) and the cold side is wetter. The exposed held-out cohort shows the same split: 10 of 11 matched bands positive at 25–30°, but 2 of 36 positive at 45–60°. The marine-stability factor is too weak to offset the onshore supply. At γ_sst = 0.25 and ΔT_ref = 5 °C, a +2.5 °C anomaly lowers β by about 12%.

| γ_sst (other parameters frozen) | 25–30° bands positive | 45–60° bands positive | Density-1 per-world contrast (mm/yr) | Density-4 per-world contrast (mm/yr) |
|---:|---:|---:|---|---|
| 0.25 (frozen) | 6/8 | 4/14 | −250, +596, −652 | +263, +297, −125 |
| 1.0 | 8/8 | 6/14 | −58, +757, −468 | +539, +485, +122 |
| 2.5 | 8/8 | 10/14 | +260, +1064, −193 | +855, +833, +420 |
| 6.0 (clip at m_sst = 2 saturates) | 8/8 | 9/14 | +411, +1308, −83 | +1011, +1180, +358 |

Per-world values are listed for seeds 507012855, 762517225 and 910211954, in that order. The 0.25 row reproduces the corrected audit's band values exactly. See [band diagnostic](current-bands.json).

**Full scorecard at γ_sst = 2.5** ([parameters](candidate-gsst25-params.json), [results](tuning-gsst25.json)). Compared with the frozen candidate on the same seeds:

- The contrast is positive in 5 of 6 cases (was 3 of 6). Seed 910211954 at density 1 stays negative (−652 → −193 mm/yr), and even the saturated clip does not flip it.
- The open-ocean equatorial/subtropical ratio (3.90–3.95), interior ratio, global mean rain and area above 6,000 mm/yr are unchanged to within 1%.
- The wet-windward land categories remain 92–100% windward-wetter, with terrain-added contrasts of +293 to +2,100 mm/yr.
- Polar land rain falls 5–11 mm/yr (e.g. 102 → 91 mm/yr on 910211954 at density 4).
- The water ledger, positivity and rain transfers pass.

**Runtime is not measurable on this host.** The harness reported a density-4 runtime failure. This host has 6 cores and 8 GB of memory, and the load average reached 17.8 during the run. On it, even the legacy `compute_climate` takes 262 ms median on 507012855, against 149–178 ms on the held-out host. Paired back-to-back full snapshots on that seed give a candidate median of 428 ms for the frozen parameters and 437 ms for γ_sst = 2.5, so the parameter change itself costs no meaningful time. The strict 297.65 ms gate must be re-measured on the reference host before freezing.

**Polar low tail.** The held-out world below 20 mm/yr (1552694311) has a large polar landmass (6.7% of the globe) with normal near-coast land rain (1,280 mm/yr). That is consistent with the short continental moisture reach recorded above, not a polar-specific defect. The existing cold-beta knob changed polar rain by only 1–5 mm/yr in the expanded screen.

```bash
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 backend/.venv/bin/python \
  bin/debug/rfc0022_g3_current_bands.py \
  --params analysis/issue1093/eval20-single-layer-params.json --out analysis/issue1093/current-bands.json
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 backend/.venv/bin/python bin/debug/rfc0022_g3_worlds.py \
  --phase tuning --seeds 910211954,507012855,762517225 --timing-samples 3 \
  --params analysis/issue1093/candidate-gsst25-params.json --out analysis/issue1093/tuning-gsst25.json
```

## G3b held-out evaluation

**G3 accepted for the MVP by the project owner** (density-1 current-contrast miss recorded as an exception). With γ_sst = 2.5 and the polar cohort revision, five fresh worlds pass every G3 item at density 4. At density 1 they pass every item except the coastal current contrast (equal-world mean −127.9 mm/yr). See the [G3b report](g3b-heldout-report.md), [manifest](g3b-heldout-manifest.json), [per-world results](g3b-heldout-results.json) and [cohort score](g3b-cohort-score.json).
