# RFC 0022 G4 follow-up: ocean rain-out and inland delivery

Issue: [#1107](https://github.com/adubey/mantle-bloom/issues/1107)

## Question

Which accepted LFPM terms control ocean rain-out, and which control moisture delivery
to land and inland regions? Diagnose them on RFC 0022's registered tuning worlds before
proposing a retuned candidate or structural change. Use the ETOPO2022 Earth save as an
additional real-topography plausibility case, not as a substitute for the registered
tuning set or a held-out cohort.

**Design principle at stake:** Principle 3, *model fast processes in aggregate over long
steps*. The seasonal LFPM equilibrium must partition precipitation plausibly while its
effective rainfall remains suitable for the geological-step hydrology and ice budgets.

## Starting evidence

The accepted G4 candidate uses the G3b settings in `analysis/issue1093/g3b-params.json`:

| Term | G3b value |
|---|---:|
| `tau_c_s`, `tau_f_s` | 2,200 s, 2,500 s |
| `beta0`, `h0_m`, `beta_min` | 45, 700 m, 0.5 |
| `gamma_sst`, `gamma_conv` | 2.5, 0.5 |
| `c_adv`, `ld_m`, `d_bg` | 1.3, 10 km, 100,000 m²/s |
| `ce`, `hmix_m`, vegetation recycling | 0.001, 2,000 m, enabled |

In G4's late window (30–50 Myr), the candidate produced 2,693–3,362 mm/yr over ocean
and 240–275 mm/yr over land, versus 1,408–1,520 and 419–512 mm/yr for the current
model. Candidate global mean precipitation was 1,563–1,882 mm/yr. The two G4 worlds
had 47–48% land, so the Earth partition is informative but not directly transferable.
G4 accepted this candidate for the MVP; the open follow-up is non-blocking.

## Earth topography case

Local input: `earth-etopo2022.bloom` (`~/Documents/Mantle-Bloom Saves/`), SHA-256
`a707bbd6ab0f07d61fede1350f67f6723fffd6af18d2e5bf8b4b1dd8c49a25b7`. Its v5 manifest
identifies `Earth (ETOPO 2022)`, age 0, seed 1, node and climate density 4, 66 plates,
and 23.5° axial tilt.

The Earth case reports the land fraction alongside global, ocean, and land mean rain.
Its real hypsometry and coastlines test whether a candidate that improves the registered
worlds also behaves plausibly on Earth's 29%-land geometry. Do not use this single save
to tune coefficients or claim held-out validation.

### Baseline snapshot (2026-12-07)

Ran `bin/debug/measure_climate_fields.py --myr 0` with the accepted production LFPM at
commit `504fac86fa4eca146dc4ecfdb4fbe990ac595bd1`:

| Metric | Earth ETOPO2022 save |
|---|---:|
| Land fraction (hydrology grid) | 28.087% |
| Land fraction (rainfall reporting grid) | 28.180% |
| Land precipitation | 693.155 mm/yr |
| Ocean precipitation | 2,889.169 mm/yr |
| Global precipitation | 2,270.327 mm/yr |
| Ocean / land precipitation | 4.168 |
| Land share of total precipitation | 8.6% |
| Near-coast / deep-interior land precipitation | 1,184.8 / 42.0 mm/yr |
| Polar-land precipitation | 339.1 mm/yr |

The land mean is near the roughly 750 mm/yr Earth reference in #1107, while ocean rain
(roughly 1,100 mm/yr reference) and the global mean (roughly 1,000 mm/yr energy-limited
reference) are high. The ocean/land ratio is also high. This puts the issue's ocean
rain-out and inland-reach concerns on realistic land fraction and topography; the saved
world supplies ETOPO2022 terrain, not observed precipitation forcing.

Both seasonal LFPM ledgers close (maximum atmospheric residual `9.15e-15`); the interface
residual is zero and maximum parent-transfer residual is `1.27e-16`. Ocean supplies
98.3% of evaporation and receives 92.3–92.5% of effective precipitation. Atmospheric
residence time is 1.14 days in both solstice solves. The deep-interior mean (42 mm/yr)
shows that the inland-delivery follow-up remains relevant on this geometry.

Private capture `earth-g3b-baseline.json` has SHA-256
`0d0bcaa6aec3e497d8c7fce1f4bbba8d9e9f8055fe2e6f59ce84cd8b401732fa` (recorded in its
private `SHA256SUMS`). The accepted-candidate baseline precedes the sensitivity below;
no legacy-control comparison has run yet.

### 2.7× evaporation coefficient sensitivity (2026-12-07)

Ran `bin/debug/issue1107_evaporation_sensitivity.py` on the same save and commit, scaling
only `MoistureParams.ce` from `0.001` to `0.0027`. All other forcings and LFPM parameters
were held fixed. This is an out-of-range stress test: the G3 sensitivity interval was
`[0.001, 0.0018]`.

| Metric | Baseline | 2.7× `ce` | Change |
|---|---:|---:|---:|
| Land precipitation | 693.2 mm/yr | 1,398.3 mm/yr | 2.02× |
| Ocean precipitation | 2,889.2 mm/yr | 5,528.7 mm/yr | 1.91× |
| Global precipitation | 2,270.3 mm/yr | 4,364.8 mm/yr | 1.92× |
| Ocean / land ratio | 4.17 | 3.95 | −5.1% |
| Land share of rain | 8.6% | 9.03% | +0.43 percentage points |

The evaporation response itself is sublinear: both solstice solves produce about 1.92×
the baseline effective evaporation, despite a 2.7× transfer coefficient. This reflects
the LFPM's saturation-limited evaporation. More evaporation raises land rainfall to about
1.6–1.8× Earth's land mean, while ocean rain rises to about 5× Earth's ocean mean and the global
mean to about 4.4× Earth's. The ocean/land partition improves only slightly. This points
to evaporation supply affecting the absolute rain amount, while the excessive ocean share
and short inland reach need separate transport/condensation diagnosis; it does not support
adopting `ce=0.0027`.

Private capture `earth-ce-2p7.json` has SHA-256
`1517c696fb626ed9b435c0866a3f68f2067fc833c1e09516c4e5b566ae2384c1`
(recorded in the private `SHA256SUMS`).

## Fixed evaporation experiment

Longer marine retention increased rainfall near the coast substantially, while doubled
advection delivered more moisture into continental interiors. Combining the changes
raised the land mean from 693 to 1,022 mm/yr and the deep-interior mean from 42 to
82 mm/yr. All four arms retained the prescribed global mean of 2,270.33 mm/yr.

The [preregistered plan](experiment1-plan.md) was committed at `3bddd90d` and
[published on the issue](https://github.com/adubey/mantle-bloom/issues/1107#issuecomment-7506733163)
before execution. The run used the same ETOPO2022 save described above, two solstices,
age zero, climate density 4 and model base `504fac86`. Larger marine beta
approximately doubles the isolated marine vapor/rain timescale. Advection doubles
along all existing directions, including onshore and offshore transport. Diffusion,
convergence-dependent beta, SST, land reaction terms and seasonal evaporation maps
stay at their captured production values.

| Metric | Control | 2× marine beta | 2× advection | Both |
|---|---:|---:|---:|---:|
| Land rain (mm/yr) | 693.16 | 928.91 | 792.92 | 1,021.66 |
| Coastal land rain, within 500 km (mm/yr) | 1,184.81 | 1,602.55 | 1,289.21 | 1,679.71 |
| Deep-interior land rain, beyond 1,500 km (mm/yr) | 42.04 | 43.26 | 76.35 | 81.92 |
| Ocean rain (mm/yr) | 2,889.17 | 2,796.67 | 2,850.02 | 2,760.27 |
| Reporting-grid land share of rain (%) | 8.60 | 11.53 | 9.84 | 12.68 |
| Ocean-source rain reaching native land (% of ocean evaporation) | 6.52 | 9.85 | 7.94 | 11.19 |
| Ocean-source deep-interior rain (mm/yr) | 8.14 | 9.35 | 31.38 | 36.92 |
| Atmospheric turnover time, two-season mean (days) | 1.146 | 1.962 | 1.040 | 1.764 |

Both marine retention and advection meet the preregistered threshold of one percentage
point more ocean evaporation raining on native land. The marine-only change adds
3.33 percentage points, but it adds just 1.22 mm/yr in deep interiors. The advection
change adds 1.42 percentage points and 34.31 mm/yr in the interior. Extra marine
moisture mostly rains near coasts under the existing land reactions and transport.
Faster advection improves inland reach. The combined interior increase is 39.87 mm/yr,
about 95%. The ocean-source portion of interior rain rises from 8.14 to 36.92 mm/yr.
The interactions are small relative to the main effects for these perturbations.

| Primary screening metric | Control | Experiment | Δ | Variability / allowance | Target | Status |
|---|---:|---:|---:|---|---|---|
| Ocean-source fraction raining on native land, marine beta (%) | 6.516 | 9.850 | +3.334 pp | Single deterministic snapshot | ≥ +1 pp | PASS |
| Ocean-source fraction raining on native land, advection (%) | 6.516 | 7.936 | +1.420 pp | Single deterministic snapshot | ≥ +1 pp | PASS |
| Interior rain, marine beta (mm/yr) | 42.042 | 43.259 | +1.217 | Numerical allowance 0.01 | ≥ +20 | FAIL |
| Interior rain, advection (mm/yr) | 42.042 | 76.348 | +34.306 | Numerical allowance 0.01 | ≥ +20 | PASS |
| Interior rain, combined (mm/yr) | 42.042 | 81.917 | +39.875 | Numerical allowance 0.01 | ≥ +20 | PASS |

These screening results establish causal responses for this snapshot. Global rain stays
high because the experiment prescribes the captured evaporation. It therefore leaves
the effect on interactive evaporation unresolved. Continental rain remains concentrated
near the coast in every arm, including the combined case. The maps show broader wet
coastal fringes for stronger marine retention and a shallower inland rainfall decline
under faster advection. The dry regions across continental interiors and preexisting
ocean texture persist.

### Validity and reproduction

The fixed-source control reproduces production rain to `5.96e-10 mm/yr` maximum
cell error. All columns are finite and nonnegative. The largest atmosphere ledger
residual is `1.77e-11`, source-superposition error `1.90e-11`, native coastal
budget residual `3.07e-13`, and rainfall transfer residual `1.89e-16`. Global input
closure is within `1.70e-11` relative. Marine-retention and combined total solves used
the S3 fallback within the preregistered tolerance. The other total solves used S1.
Source attribution independently solves ocean and land evaporation and reconstructs
both vapor and cloud columns.

The run emitted the existing `astropy-healpix` neighbor warning and completed every
validity check. It took 10.48 seconds with peak RSS 0.752 GB. The owner authorized the
compute override while the RFC 0023 queue and simulation were running. Its wall time
is recorded as execution cost.

Run the four arms serially with

```bash
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 backend/.venv/bin/python \
  bin/debug/issue1107_fixed_evaporation.py "<earth-save>" --out "<private-captures>"
```

The [compact result](experiment1-results.json) records all four arms and exact
diagnostics. The run used diagnostic script SHA-256
`74133695b4e713684235af127ee813aa062d82c36fdd8198b869c4d294164950`.
Private captures include `prepared-forcings.npz`, per-arm precipitation and ocean-source
maps, per-arm JSON, `summary.json` and `rainfall-comparison.png`. Checksums are in the
adjacent private `SHA256SUMS`.

## Diagnostic plan

### What the existing budget can tell us

Combining the two equal-duration solstice budgets on the native moisture grid gives
7.61% of effective precipitation and 1.64% of external evaporation over land. Their
difference is net atmospheric import onto land at steady state, about 135.5 mm/yr
expressed as a depth over the whole globe, or 69,000 km³/yr. That is about 6% of
ocean evaporation by volume, compared with roughly 10% on Earth. Absolute model
import already exceeds the Earth reference of roughly 40,000–46,000 km³/yr. Excess
ocean cycling, the distribution of rain after landfall and weak local moisture sources
can therefore coexist with substantial net import.
([Trenberth et al.](https://doi.org/10.1175/2011JCLI4171.1),
[Rodell et al.](https://doi.org/10.1175/JCLI-D-14-00555.1))

The land share on the reporting grid is 8.6%, about one percentage point higher than on
the native grid. An area-weighted coastline audit can quantify that difference. At the
reporting-grid land fraction, uniformly scaling global rain to 1,000 mm/yr would leave
about 305 mm/yr over land. A 760–850 mm/yr land mean at that total would require roughly
21–24% of the rain to fall on land. These are arithmetic comparisons of the captured
snapshot and Earth benchmarks.

The native seasonal column holds about 7.1 kg/m² of vapor plus cloud and turns over in
1.14 days. The [earlier ERA5 sample](../rfc0017/README.md#g1-era5-sample-and-calibration-screen)
gave 23.7 kg/m² of vapor and a column-to-rain ratio of 8.1 days. The production LFPM
uses an effective layer, so compare the difference in scale without treating the
full-atmosphere value as a direct target for a single parameter.

### Proposed controlled snapshots

| Order | Mechanism | Comparison and discriminating result |
|---|---|---|
| 1 | Fast ocean rainout versus weak transport | Freeze each season’s realized evaporation map and reproduce the baseline. Cross slower marine rainout with stronger onshore transport in a 2×2 comparison. Freeze convergence-dependent condensation when changing transport. Measure how much ocean-source rain reaches land and how far inland it falls. A rise in coastal rain alone distinguishes crossing the coast from reaching the interior. |
| 2 | Excess ocean evaporation or warm SST | Compare seasonal SST, the bulk saturation deficit, effective surface wind and latent heat flux with Earth. Run separate SST substitutions in the saturation calculation and the marine stability factor. Hold other inputs fixed, then re-enable interactive evaporation after the fixed-source rainout probe to measure the feedback. |
| 3 | Weak land moisture recycling or missing ascent | At equal total water input, redistribute some prescribed evaporation from ocean to land, using a reference land flux pattern on Earth. Separately test moist ascent over windward slopes and convergent warm land, holding moisture transport and evaporation fixed. Track extra rain by coast distance and source. A physical land source would need to debit the soil or surface water budget. |
| 4 | Vertical structure or missing weather variability | Compare seasonal onshore water vapor flux with reanalysis and estimate the flux missed when winds and humidity are averaged separately. Test observed transport with the single-layer reactions held fixed before a two-layer sensitivity. Compare cyclone rain and other transient contributions by region against the residual bias. |

The marine rainout probe can use `beta` and the condensation and fallout times
(`tau_c_s`, `tau_f_s`). Larger `beta` favors return from cloud to vapor. In an
isolated steady cell without recycling or transport, vapor mass divided by gross rain
equals `tau_c_s + beta * tau_f_s`. Fast rainout can keep the vapor column dry and
increase the saturation deficit that drives evaporation. Diagnose both the water
column and the saturation deficit before interpreting high rain as high humidity.
Use `c_adv` and the dispersion terms (`ld_m`,
`d_bg`) separately for advection and mixing. A change to `c_adv` alone also changes
speed-dependent diffusion and convergence in production, so separate those effects
in the experiment.

Reuse the [source attribution method](../issue1093/mountain-mechanism.md) and
[coastal import snapshot](../issue1119/README.md). Issue #1119’s wind correction
increased coastal rain by 24.6 mm/yr and deep-interior rain by 0.04 mm/yr on one tuning
world. In G3, changing the marine SST anomaly gain from 0.25 to 2.5 strongly changed
local current contrasts while moving global rain and the interior/coast ratio by less
than 1%. The earlier two-layer ridge experiment weakened the ridge contribution with
its tested upper-layer reaction terms. These results distinguish a few specific
mechanisms from the broader hypotheses. ([G3 experiments](../issue1093/README.md))

Use registered tuning seeds 910211954, 507012855 and 762517225 for parameter probes.
Use ETOPO2022 for the Earth reference comparison. Log global rain, land share on both
grids, rainfall by coast distance, water residence time and gross onshore and net
moisture flux. Check atmospheric closure, nonnegative water and conservative rainfall
transfers. Any fixed-source comparison must recover its prescribed global water input.
Record gross and effective rain separately where recycling is active. If proposed G3
or G4 criteria change, route the revision through `edit-rfc`.
## Water budget audit and observed SST comparison

The unmodified Earth snapshot's excessive global rainfall is supplied by excessive
evaporation. Recomputing the mean from the preserved native seasonal source maps
gives 2270.326582750034 mm/year, matching interface rainfall
2270.3265827500322 mm/year to 8.0e-16 relative error. Ocean evaporation is
3069.859 mm/year and land evaporation 136.470 mm/year on the native masks;
98.362% of evaporation originates over ocean. Native and interface coastlines
differ, so regional means should not be mixed across those masks.

Code inspection confirms the intended conversions: 1 kg/m² is 1 mm of water,
the year is 31,557,600 seconds, and two solstice rain rates are averaged before
multiplication by seconds/year. Equal-area native cells feed conservative parent
and interface transfers. There is no identified factor-of-two seasonal summation
or mm/metre error. This verifies the implemented two-season approximation; it
does not validate that approximation as an annual climate. Existing per-season
water and remap checks are reported above. No fresh cell-level audit was run.

At latent heat 2.45 MJ/kg, the global evaporation implies 176.26 W/m². Earth's
latent heat flux is approximately 88 W/m² in the
[NASA energy budget](https://ceres.larc.nasa.gov/documents/STM/2018-09/gettelman_erb18.pdf).
[CERES](https://ceres.larc.nasa.gov/science/) explains that surface radiation
constrains the hydrological cycle. The current bulk evaporation rule contains
wind and humidity deficit but no surface energy balance. Its temperature field
also has no evaporative cooling feedback. Missing energetics is a hypothesis
supported by this discrepancy, not proof that adding a simple local cap is the
correct implementation. Governing design principles are conservation/accounting
and principle 9, verification versus physical validation.

NOAA OISST v2.1 monthly 1991–2020 climatology, supplied by NOAA PSL, Boulder,
Colorado, USA, was downloaded from the
[NOAA catalog](https://psl.noaa.gov/thredds/catalog/Datasets/noaa.oisst.v2.highres/catalog.html).
Month-length weights and cosine-latitude area weights give these annual SSTs.
Model bands come from the existing Earth baseline. Both hemispheres are folded
together, and each dataset uses its own ocean mask.

| Absolute latitude | Model SST °C | NOAA SST °C | Model minus NOAA °C |
|---|---:|---:|---:|
| 0–15° | 26.63 | 27.54 | −0.91 |
| 15–30° | 24.95 | 24.52 | +0.43 |
| 30–45° | 20.61 | 16.79 | +3.82 |
| 45–60° | 15.08 | 6.10 | +8.98 |
| 60–75° | 9.57 | 0.36 | +9.21 |
| 75–90° | 4.65 | −1.11 | +5.76 |

The warm high-latitude bias is substantial. The SST baseline is −2 + 30 times
the annual heating index; currents sample this baseline up to six degrees
upstream. This is a prescribed temperature relationship, not a solved ocean heat
budget. Polar SSTs remain far above freezing. Sea-ice-influenced OISST estimates
and differing coastlines limit precise polar comparisons, but should not be
ignored when validating evaporation forcing. The moisture solve adds opposing
solstice offsets with amplitude 8 sin(23.5°) sin(latitude) ≈ 3.19 sin(latitude) °C.

Tropical SST is slightly cool despite tropical ocean rain of 5678 mm/year in
the baseline. Therefore the spatial pattern does not support treating uniform
ocean cooling as a complete explanation. The other leading mechanism is rapid
vapor depletion by the LFPM reactions, sustaining a large surface humidity
deficit and allowing repeated evaporation without energy feedback. The previous
fixed-source experiment cannot measure that interactive feedback.

Recommended next causal comparisons: replace only evaporation's seasonal SST
forcing with observed SST while holding wind, transport and beta fixed; separately
change marine retention with interactive evaporation. Preregister each before
running. Report global and ocean evaporation, latitude budgets, humidity deficit,
stock, turnover and coastal delivery. These are future experiments, not performed
here, and no production coefficients were changed.

Reproduction: `bin/debug/issue1107_cached_audit.py --baseline <baseline.json>
--forcings <prepared-forcings.npz> --oisst <sst.mon.ltm.1991-2020.nc> --out <capture>`.
The observation reader and plotter ran in an isolated environment with numpy,
matplotlib and netCDF4; backend dependencies were unchanged. Compact values and
input checksums are in `audit-results.json`; raw data and the inspected figure
are in the private capture directory. A fresh snapshot was initially queued
under compute-budget WAIT, then cancelled because existing captures sufficed.
This analysis did not launch another heavy simulation.


## Observed SST substitution in interactive evaporation

The [preregistered experiment](https://github.com/adubey/mantle-bloom/issues/1107#issuecomment-7508008917)
replaced only ocean evaporation's saturation column with NOAA December/June
climatology. All wind, transport, reaction coefficients, land forcing, ocean masks,
and remapping stayed at baseline. No extra model seasonal offset was added to
observations. Baseline interactive solves were replayed before substitution.

| Rain, mm/year | Baseline | Observed SST | Change | Earth reference |
|---|---:|---:|---:|---:|
| Global | 2270.33 | 2101.02 | −7.46% | 953 |
| Ocean | 2889.17 | 2660.11 | −7.93% | 1037 |
| Land | 693.16 | 676.12 | −2.46% | 763 |
| Coast <500 km | 1184.81 | 1149.62 | −2.97% | not measured |
| Interior >1500 km | 42.04 | 43.11 | +2.55% | not measured |
| Polar land | 339.09 | 200.79 | −40.78% | not measured |

Earth reference values use the GPCP benchmark cited above. Correcting SST explains
12.85% of the global excess above 953 mm/year. Ocean rain remains 2.565 times the
1037 mm/year reference. The primary >=10% global reduction threshold was not met;
the >=50% excess-explained threshold was not met. SST contributes but is not the
dominant global explanation under this intervention. This is an attribution of
SST's evaporation pathway, not of a coupled climate response to changed ocean heat.

| Absolute latitude | Baseline ocean E, mm/year | Observed SST ocean E | Change |
|---|---:|---:|---:|
| 0–15° | 4117.02 | 4408.59 | +7.08% |
| 15–30° | 4180.32 | 4182.96 | +0.06% |
| 30–45° | 2360.93 | 1801.06 | −23.71% |
| 45–60° | 1869.84 | 1009.31 | −46.02% |
| 60–75° | 1242.62 | 632.06 | −49.13% |
| 75–90° | 998.74 | 637.67 | −36.16% |

The predicted strong high-latitude response occurred. Tropical evaporation rose
because observed SST is warmer there, and ocean rain at 0–15° increased from
5712.53 to 6006.22 mm/year on the native grid. This partly offsets extratropical
reductions. Global mean evaporation drops from 2270.33 to 2101.02 mm/year;
ocean E from 3069.86 to 2837.79 mm/year. Latent heat demand remains about
163.11 W/m² globally. Atmospheric stock drops from 7.12 to 6.47 kg/m² and turnover
from 1.146 to 1.124 days. The ocean slab's mean vapor/saturation ratio by band
remains approximately 0.17–0.29. This is an effective layer metric, not an observed
near-surface relative humidity; it nevertheless confirms a large modeled
saturation deficit after the SST correction.

Baseline reproduction error was zero at interface cells. All four serial replay
solves were S1; maximum atmospheric residual 1.0341e-14, parent transfer residual
1.27e-16, interface residual zero, global E/P discrepancy <=6.01e-16. Columns
were finite and nonnegative. Observation projection needed nearest-valid ocean
fill for 2.84% of native ocean cells. Mean sampling distance was 16.93 km,
p99 306.99 km, maximum 1344.01 km. Different coastlines and inland-water masks
make that long tail a limitation; the experiment does not establish exact regional
observational agreement. Ice-influenced NOAA SST was retained, with no new sea-ice
suppression of evaporation. Monthly means approximate solstice states, and two
solstices still approximate an annual cycle.

Run metadata and full seasonal metrics are in `observed-sst-results.json`; the
complete controls are in `observed-sst-plan.md`. Run HEAD was 2ea6bbc8, model base
504fac86, seed 1, age 0, density 4, same Earth save and observation checksums as
the plan. Runtime 6.17 seconds, peak RSS 0.803 GB, with two RFC0023 simulations
and a unit-test process present; owner authorized the compute override. Runtime
is not a comparable performance benchmark. Native inputs, per-arm maps, original
observation fields, plot source, inspected figure and SHA256SUMS are in the private
capture directory. Production defaults were not changed. The diagnostic ran
successfully; full ruff and quality checks passed, with no production module tests
needed for these diagnostic-only changes.

Reproduce by extracting December/June SST with `issue1107_prepare_sst.py` in an
isolated netCDF4 environment, then running `issue1107_observed_sst.py <save>
--observations <seasons.npz> --out <capture>` with the backend environment.
The next discriminating experiment is marine retention with interactive evaporation:
it tests whether rapid rainout maintains the humidity deficit that draws too much
water from the ocean. Energy closure remains an independent structural concern.

## Marine retention with interactive evaporation

The [preregistered follow-up](https://github.com/adubey/mantle-bloom/issues/1107#issuecomment-7508163256)
doubled final marine beta exactly as in the fixed-source experiment, with
interactive evaporation and original model SST. Land beta, saturation fields,
evaporation coefficients, transport, timescales, masks and remapping were fixed.

| Rain, mm/year | Baseline | Doubled marine retention | Change | Earth reference |
|---|---:|---:|---:|---:|
| Global | 2270.33 | 1985.42 | −12.55% | 953 |
| Ocean | 2889.17 | 2432.72 | −15.80% | 1037 |
| Land | 693.16 | 845.46 | +21.97% | 763 |
| Coast <500 km | 1184.81 | 1453.32 | +22.66% | not measured |
| Interior >1500 km | 42.04 | 43.04 | +2.37% | not measured |

The predicted feedback occurred. Ocean vapor increases from 9.112 to 13.950
kg/m² (+53.1%), its saturation deficit falls from 30.118 to 25.558 kg/m²
(−15.1%), and ocean evaporation falls from 3069.86 to 2682.28 mm/year (−12.6%).
The mean native ocean vapor/saturation fraction increases from 0.232 to 0.356.
Global vapor plus cloud stock rises from 7.122 to 10.716 kg/m², with turnover
increasing from 1.146 to 1.971 days. These are effective-layer diagnostics, not
surface relative humidity measurements.

This passes the preregistered >=10% global reduction threshold and the expected
vapor/deficit directions. It explains 21.63% of the global excess above 953 mm/year,
failing the >=50% dominance threshold. Ocean rain remains 2.346 times the Earth
reference. The experiment supports rapid rainout maintaining excessive uptake as
one material contributor. It does not identify a physically correct value of beta.
Latent heat demand remains about 154.1 W/m² globally, leaving the energy concern.

With prescribed evaporation, the same marine beta change produced 928.91 mm/year
on land and 1602.55 near coasts. Interactive evaporation yields 845.46 and 1453.32,
respectively, as predicted when source strength is allowed to weaken. Deep inland
rain remains effectively unchanged (+1.00 mm/year). The improved land average
therefore does not resolve weak interior delivery. Common-scale maps show some
narrow equatorial rain bands intensifying despite reduced tropical-band mean rain;
this redistribution warrants scrutiny before treating the perturbation as an
improvement in spatial realism.

| Absolute latitude | Baseline ocean E, mm/year | Doubled retention ocean E |
|---|---:|---:|
| 0–15° | 4117.02 | 3460.93 |
| 15–30° | 4180.32 | 3955.26 |
| 30–45° | 2360.93 | 2067.48 |
| 45–60° | 1869.84 | 1404.02 |
| 60–75° | 1242.62 | 1045.87 |
| 75–90° | 998.74 | 875.18 |

All validity checks passed: baseline reproduction error zero, finite nonnegative
columns, maximum atmospheric residual 2.6083e-12 (the treatment used one S3 and
one S1 solve), parent/interface residuals <=2.155e-16, global E/P discrepancy
<=1.323e-12. Post-run array checks confirmed beta exactly doubled only over ocean,
identical saturation fields between arms, and evaporation reconstructed exactly
from the preserved coefficients, saturation and solved vapor.

The diagnostic ran at preregistration commit 0121a98a, unchanged production model
504fac86, Earth seed 1, age 0, density 4. Runtime 5.19 seconds, peak RSS 0.827 GB,
with two RFC0023 simulations present and an owner-approved compute override;
runtime is not comparable. Compact seasonal results, input/source checksums and
post-run checks are in `interactive-retention-results.json`. Native forcing,
per-arm maps, inspected plot, exact run sources and SHA256SUMS are private captures.
The snapshot, two-season approximation and effective atmospheric layer limit
physical generalization; no production coefficients were changed.

Reproduction: `backend/.venv/bin/python bin/debug/issue1107_interactive_retention.py
<save> --out <capture>`. The shared diagnostic solver now accepts a marine beta
multiplier and records ocean vapor/deficit statistics. After this run, duplicate
output-writing code was factored into a shared helper; its JSON and checksums
were checked separately, without repeating the physical probe. Exact run sources
were archived before that refactor. Ruff, dead-code and duplicate-code checks
passed. No production modules or their unit tests changed.

## Stronger retention response and saturation excursions

The owner requested larger marine retention. The
[preregistered 4×/8× experiment](https://github.com/adubey/mantle-bloom/issues/1107#issuecomment-7508412284)
used the same initial Earth snapshot, original SST and interactive evaporation,
with all other forcing fixed. Factors are relative to production, not to the
prior 2× setting. The prior 2× result is reused below.

| Rain, mm/year | Baseline | 2× | 4× | 8× | Earth reference |
|---|---:|---:|---:|---:|---:|
| Global | 2270.33 | 1985.42 | 1737.68 | 1559.05 | 953 |
| Ocean | 2889.17 | 2432.72 | 2030.07 | 1730.65 | 1037 |
| Land | 693.16 | 845.46 | 992.52 | 1121.70 | 763 |
| Coast <500 km | 1184.81 | 1453.32 | 1715.37 | 1948.19 | not measured |
| Interior >1500 km | 42.04 | 43.04 | 43.78 | 44.27 | not measured |

Global rain drops 23.46% at 4× and 31.33% at 8×. The 4× prediction of 20–35%
was met; the 8× prediction of 35–50% was missed, although the primary >=30%
response threshold passed. Response diminishes with each doubling. At 8×,
53.99% of the global excess above 953 mm/year is removed, but ocean rainfall is
still 1.669 times the Earth reference, land is wetter on average and the interior
remains very dry. Both treatments satisfy the predicted interior <60 mm/year.
This supports the mechanism's large response range but does not select a
physically valid production coefficient.

| Atmospheric diagnostic | Baseline | 2× | 4× | 8× |
|---|---:|---:|---:|---:|
| Ocean vapor, kg/m² | 9.11 | 13.95 | 20.79 | 31.42 |
| Ocean saturation deficit, kg/m² | 30.12 | 25.56 | 21.94 | 19.41 |
| Ocean mean vapor/saturation ratio | 0.232 | 0.356 | 0.521 | 0.758 |
| Global vapor + cloud stock, kg/m² | 7.12 | 10.72 | 15.76 | 23.57 |
| Global stock/rain turnover, days | 1.146 | 1.971 | 3.313 | 5.521 |
| Ocean evaporation, mm/year | 3069.86 | 2682.28 | 2345.08 | 2101.70 |

The preregistered inspection of saturation excursions found a physical concern
hidden by means. Baseline ocean cells never exceed the saturation column used in
their evaporation forcing. At 4×, 4.31–4.52% do, with maximum vapor/saturation
6.89–8.03; at 8×, 10.98–12.08% do, with maximum 20.31–25.00. A post-hoc check of
the archived 2× run finds 1.72–1.75%, maximum 2.30–2.39. These ratios compare the
effective slab vapor with its evaporation saturation column, not a measured
near-surface relative humidity. Nevertheless, the rapidly growing inconsistency
prevents treating the lower mean rain as sufficient physical validation.

Code inspection of `lfpm_reference.solve_lfpm_matrix` shows vapor-to-cloud and
cloud-to-vapor conversion terms controlled by timescales and beta. Saturation
enters the evaporation active set, not an explicit condensation-to-saturation
adjustment. Transport can accumulate vapor above that threshold while local
bulk evaporation switches off. This is a mechanistic explanation for the observed
excursions. A humidity-dependent condensation closure is a narrower hypothesis
to investigate before committing to additional vertical layers.

The broader terms in the discussion mean the following. **Energy treatment:**
the model's bulk evaporation responds to wind and humidity deficit, while its SST
is prescribed without an evaporative cooling feedback or a solved surface heat
budget. Evaporation transfers latent heat; surface energy availability constrains
Earth's water cycle ([NASA/CERES](https://ceres.larc.nasa.gov/science/)). At 8×,
latent heat demand is still about 121 W/m² globally. **Atmospheric structure:**
the effective layer has vapor/cloud species but no separately resolved surface
boundary layer and cloud-forming altitude, vertical heat/moisture exchange, or
winds at multiple heights. Real ascent expands and cools air toward condensation
([NWS cloud development](https://www.weather.gov/source/zhu/ZHU_Training_Page/clouds/cloud_development/clouds.htm)).
The experiments establish neither the required number of layers nor a particular
energy implementation. They motivate testing thermodynamic reaction behavior
and energy consistency as distinct hypotheses.

All numerical validity checks passed: baseline interface reproduction error zero,
finite nonnegative columns, treatment S3 residuals <=1.481e-11, parent/interface
residuals <=1.85e-16, global E/P discrepancy <=1.436e-11. Saved arrays confirm
exact beta multipliers only on ocean cells, unchanged saturation fields, and
exact evaporation reconstruction from coefficient times positive saturation
deficit. Saturation excursions are model-validation failures under a uniform
slab interpretation, not failures of the solver's water-accounting invariant.

Run HEAD 8b80153d, production model 504fac86, seed 1, age 0, density 4, same
save SHA as the plan. Runtime 7.22 seconds, peak RSS 0.750 GB, with two RFC0023
simulations and owner-approved serial-batch override; runtime is not comparable.
All three arms ran serially in one process. Compact seasonal metrics and post-run
checks are in `strong-retention-results.json`. Private captures retain native
forcings, maps, inspected plot and exact sources with SHA256SUMS. Ruff and quality
checks passed. No production defaults changed.

Reproduce with `issue1107_interactive_retention.py <save> --factors 4 8
--preregistration-url <plan-comment-url> --out <capture>`. The driver now accepts
explicit factor lists and records invalid arms separately. The completed run
exercised the new factor-list path; no additional simulation was needed for checks.

## Condensation-rule investigation

This investigation traces the production equations and audits archived baseline,
2×, 4× and 8× captures. No new climate solve or candidate condensation model was
run. `issue1107_condensation_audit.py` reconstructs vapor and cloud transport,
phase exchange and precipitation separately from saved arrays; compact results
and input checksums are in `condensation-audit.json`.

### The implemented rule and its meaning

Both native Rust `lfpm.rs::Block::new` and Python `lfpm_reference.solve_lfpm_matrix`
implement net vapor-to-cloud transfer R = (V − beta*C)/tau_c, precipitation
P = C/tau_f, and bulk evaporation E = k*max(S_surface − V, 0), with tau_c=2200 s
and tau_f=2500 s. The same R is subtracted from vapor and added to cloud, preserving
water. The evaporation active set uses saturation; R does not. Temperature and
convergence affect beta upstream, rather than providing a saturation adjustment.

This agrees with the accepted RFC and the parent
[LFPM paper's equations 6–11](https://gmd.copernicus.org/articles/15/2063/2022/).
The paper deliberately uses a linear vapor/cloud equilibrium rather than prescribing
an equilibrium vapor content, to represent orographic and continental precipitation
in a simple integrated model. The issue is the physical adequacy of coupling this
approximation to thermodynamic bulk evaporation and convergent global winds, not an
identified transcription error. Relevant design principles are 1 (model boundary),
5 (quantity interpretation) and 9 (verification versus validation).

### Findings from the existing Earth cases

| Rain, mm/year | Baseline | 2× retention | 4× | 8× | Earth reference |
|---|---:|---:|---:|---:|---:|
| Global | 2270 | 1985 | 1738 | 1559 | 953 |
| Ocean | 2889 | 2433 | 2030 | 1731 | 1037 |
| Land | 693 | 845 | 993 | 1122 | 763 |
| Coast <500 km | 1185 | 1453 | 1715 | 1948 | not measured |
| Interior >1500 km | 42 | 43 | 44 | 44 | not measured |

These rainfall values are from the prior runs, not new condensation-rule results.
Earth uses the GPCP benchmark cited above. The reaction audit adds these facts:

- No baseline ocean cell exceeds its evaporation saturation column. Approximately
  99.87% of native ocean rain occurs in cells below half that column. A correction
  acting only above this threshold would initially be inactive throughout the
  baseline ocean. The small baseline land exceedance (0.10–0.21% of native land)
  means this does not prove an exactly unchanged whole-globe coupled solution.
- At 8×, only 10.98–12.08% of native ocean area exceeds the threshold, but those
  cells supply 64.30–65.81% of ocean rainfall. This is concentrated transport and
  rain, not just a small stock anomaly. The corresponding fraction of ocean rain
  is 14.41–14.94% at 2× and 41.34–42.14% at 4×.
- At the most excessive 8× cells, evaporation is exactly zero. Net horizontal
  vapor import equals net cloud production to numerical precision. For example,
  the positive-declination cell at 2.388°N, 56.953°E has vapor 1333.28 kg/m²,
  surface-saturation column 53.32 kg/m² and import/cloud production 0.00366745
  kg/m²/s. Thus local evaporation is already shut off; imported vapor sustains
  the high stock. Raising beta reduces the ability of cloud conversion to remove
  this accumulated vapor without increasing its stock.
- The two gross linear conversion terms nearly cancel: the globally integrated
  forward conversion is about 44 times surface rainfall at baseline and 216 times
  rainfall at 8×. These are effective-model exchange rates, not observations of
  physical microphysics. The conservative net is numerically resolved: both
  component budgets have normalized residual <=2.33e-12 across all cases.

The column/surface-saturation ratio is not literal observed surface RH. A vertically
integrated column can contain dry near-surface air and saturated clouds aloft, and
seasonal snapshots omit weather variability. Therefore the below-half association
alone does not prove Earth cannot rain in those columns. It does demonstrate that
this reaction law is insensitive to the thermodynamic deficit driving evaporation.
The extreme 20–25× ratios expose an untenable uniform-temperature slab interpretation.

### Equation-level checks and a misleading shortcut

In an isolated uniform steady ocean box under the existing rule, E=P and
V=(tau_c+beta*tau_f)*P. With k fixed and saturation S, this gives
P=k*S/(1+k*(tau_c+beta*tau_f)). This can sustain rain while vapor is far below S.
At 20°C, wind 5 m/s, beta=45 and the production coefficient/depth, it yields
2126.32 mm/year with V/S=0.22285. These are exact algebraic identities, verified
by substituting back into both balances. They are not a global Earth prediction
or a comparison with an observed isolated box.

Simply replacing the exchange with excess-only condensation above the same S
used for surface evaporation has an opposite problem. Positive steady E requires
V<S; positive net condensation then requires V>S. Without transport or another
source they cannot both be positive: V=S and C=0 gives E=P=0. Hence this shortcut
would suppress a uniform box's water cycle rather than provide physically grounded
cloud formation. This is an analytical counterexample, not an implemented perturbation.

A thermodynamic treatment needs to distinguish surface saturation from saturation
at cloud-forming air temperature, or represent unresolved lifting and cloud fraction.
[NWS cloud development](https://www.weather.gov/source/zhu/ZHU_Training_Page/clouds/cloud_development/clouds.htm)
describes ascent/expansion cooling toward condensation. This distinction can be
examined with an effective cloud temperature before choosing additional resolved
layers. A full vertical model is not established as necessary by these results.

### Discriminating follow-up

Separate two hypotheses: (1) add conservative removal of above-threshold vapor to
identify how much it changes the high-retention equatorial accumulation, expecting
little direct action over the baseline ocean; (2) examine humidity-aware exchange
with cloud-level temperature or an explicit lifting approximation, testing whether
it permits a moist ocean boundary layer while precipitating under ascent. Before
any such probe, specify the thermal reference, conserve vapor-to-cloud transfers,
verify dry/no-lift and moist/lifting column limits, preregister its prediction and
compare Earth totals plus coastal/interior delivery. Do not select a humidity
threshold by fitting the Earth global rain alone. Energy closure remains independent.

Reproduction: `backend/.venv/bin/python bin/debug/issue1107_condensation_audit.py
--captures <issue1107-capture-root> --out <compact-json>`. Source arrays are the
archived Earth seed 1, age 0, density 4, production base 504fac86 captures, all with
the same save checksum recorded in earlier plans. The audit performs no solve,
uses no compute override and changes no production code. The private plot groups
ocean rainfall by its cell's saturation ratio; it is a diagnostic association, with
no directly comparable Earth observation supplied. Ruff and quality checks passed.

## Humidity-aware exchange with a cooler cloud reference

The owner authorized the recommended diagnostic. The
[preregistered plan](https://github.com/adubey/mantle-bloom/issues/1107#issuecomment-7509855593)
substituted only effective vapor/cloud exchange, with surface temperatures,
evaporation coefficients, winds, transport, baseline beta, timescales and masks
held fixed. All archived native forcing arrays exactly match the prior baseline.

Let S_s be the production saturation column for evaporation and S_c the column
computed at an effective cloud temperature, T_c=T_surface−6.5*h °C, with h in km.
The primary h=1 km was bracketed by prespecified 0.5/2 km cases, not fitted to Earth
rain. The diagnostic uses:

- R = max(V−S_c,0)/tau_c − beta*C*max(1−V/S_c,0)/tau_c;
- E = k*max(S_s−V,0), unchanged;
- P = C/tau_f, unchanged; identical signed R is transferred between species.

Existing cloud evaporates below S_c and vapor condenses above it. The substitution
changes both forward condensation and humidity dependence of cloud return, so this
experiment does not attribute the outcome to either change individually. Surface
SST/land temperatures and their seasonal offsets remain production values, with
no observed-SST substitution or marine beta multiplier. Air pressure, mixing depth
and density retain their effective-layer convention; cloud height is a diagnostic
thermal offset, not resolved cloud base or a measured height distribution.

### Column checks and numerical method

The diagnostic uses positive conservative explicit upwind/diffusive transport
under dt=0.85/max(outgoing rate), followed by an exact positive backward-Euler
local reaction step. The below-cloud-threshold reaction reduces to a stable
quadratic; the above-threshold branch is linear. The evaporation active branch is
chosen consistently. There is no clipping of water. At a steady fixed point,
this IMEX step obeys the intended steady transport/reaction balances; the measured
component residual checks the actual steady equations rather than step size alone.

Column checks passed: dry/no-cloud/no-source state unchanged; existing cloud
returns to vapor below threshold; excess vapor forms cloud; local water error
1.03e-16 of represented surface saturation stock. The warm ocean at 20°C and
cloud reference 13.5°C with wind 5 m/s has steady E=P=925.278223 mm/year, matching
the exact relation P=k*(S_s−S_c)/(1+k*tau_c). The identical-threshold column gives
zero rain and evaporation below 6e-12 mm/year. These isolated-column identities
are implementation checks, with no Earth observational counterpart.

### Rainfall results, including Earth references

| Rain, mm/year | Baseline | Cloud reference 0.5 km | **1 km primary** | 2 km | Earth reference |
|---|---:|---:|---:|---:|---:|
| Global | 2270.33 | 1451.78 | **1569.15** | 1844.80 | 953 |
| Ocean | 2889.17 | 1705.29 | **1858.21** | 2248.27 | 1037 |
| Land | 693.16 | 805.69 | **832.47** | 816.53 | 763 |
| Coast <500 km | 1184.81 | 1249.52 | **1317.21** | 1339.24 | not measured |
| Interior >1500 km | 42.04 | 247.28 | **223.34** | 180.67 | not measured |
| Polar land | 339.09 | 615.59 | **600.53** | 546.36 | not measured |

The primary global reduction is 30.88%, with ocean reduction 35.68%, satisfying
both the preregistered rough 30–60% prediction and the >=20% primary contribution
threshold. It explains 53.23% of global excess above 953 mm/year. Global rain
remains 1.647 times Earth and ocean rain 1.792 times Earth. Land rain rises 20.10%,
while deep interior rises 5.31-fold. Earth coast-distance references remain
unmeasured, so the larger inland amount cannot by itself establish realism.

As predicted, colder effective cloud references (larger h) increase total rain:
0.5,1,2 km give global reductions 36.05%,30.88%,18.74%. The 2 km bracket is below
the primary 20% screening threshold, which was specified for 1 km. No case was
retuned after inspecting results. This sensitivity underscores the need for an
observationally supported temperature/cloud/lifting interpretation.

At 1 km, mean ocean vapor/surface-saturation fraction rises from 0.232 to 0.499,
global vapor/cloud stock from 7.122 to 15.411 kg/m², and turnover from 1.146 to
3.587 days. Global evaporation falls to 1569.15 mm/year (latent heat demand about
121.8 W/m²), with ocean evaporation 2127.86 mm/year. None of the six substituted
seasonal solves has any ocean cell exceeding the surface evaporation saturation
column. Their maximum ratios span 0.503–0.926 (primary <=0.7592). Thus the extreme
surface-threshold excursions in high-beta runs are absent in this diagnostic.
This does not validate cloud microphysics or the effective humidity as surface RH.

### Spatial defect hidden by improved means

Inspected common-scale maps show large nearly rain-free subtropical ocean belts
and sharp latitude transitions, with rain concentrated in equatorial and
extratropical bands. Post-run native-grid diagnostics quantify this:

| Ocean area metric | Baseline | 0.5 km | 1 km | 2 km | Earth reference |
|---|---:|---:|---:|---:|---|
| Rain <1 mm/year, % | 0.00 | 58.61 | 50.16 | 31.23 | not measured |
| Rain <100 mm/year, % | 0.00 | 67.24 | 58.62 | 39.43 | not measured |
| Rain >6000 mm/year, % | 11.14 | 10.38 | 10.38 | 12.60 | not measured |

The 1 km native ocean band at 15–30° averages only 1.08 mm/year (baseline 1883.46),
while 0–15° remains 5277.62 mm/year (baseline 5712.53). Better global/land means
therefore coexist with an unacceptable diagnostic spatial regime. This is a
physical-validation concern, not a mass-conservation failure. A hard threshold
applied to two seasonal mean states omits subgrid/temporal cloud and lifting
variability. Its role in the dry belts is a hypothesis requiring a controlled
follow-up, not an established unique cause. The current experiment is not suitable
for adoption as tested, and choosing a height to fit the total would hide this defect.

### Validity, provenance and interpretation

All preregistered numerical gates passed. Each substituted season converged in
2500–2750 steps. Max local reaction water error <=4.14e-16 of stock; max seasonal
E/P residual 1.342e-10; normalized component residual <=9.782e-8; annual E/P
mismatch <=9.614e-11; parent/interface residual <=1.483e-16. Baseline remap matches
production. Saved-array checks confirm original beta/rates/surface saturation and
source coefficient fields unchanged, exact interactive evaporation reconstruction,
finite nonnegative water, and exact archived run-source hash.

The six substituted seasons ran serially; baseline capture uses existing
production seasonal scheduling. Run HEAD 84475c47, production model 504fac86,
Earth seed1 age0 density4, same save checksum as the plan. Wall time55.85 s,
peak RSS0.788 GB, with two RFC0023 runs present and owner-approved compute override;
runtime is not comparable. This numpy integrator is a diagnostic rather than a
production solver. A shared forcing-capture helper was factored after archiving
the exact run source; helper-array preservation and column checks passed afterward.
Ruff/dead-code/duplicate-code checks passed. No production model was changed.

Compact data and post-run checks: `humidity-exchange-results.json`. Raw forcings,
per-season checkpoints/results, maps, inspected figure, exact run sources and
SHA256SUMS remain in the private capture directory. Reproduce with
`issue1107_humidity_exchange.py <save> --out <capture>`; `--columns-only` runs the
limiting checks without a climate solve.

The experiment supported a material role for humidity-aware phase exchange and
separate surface/cloud thermal references, with a larger inland response than
retention alone. It also exposed how thresholding averaged states can create
unrealistic dry zones. The cloud-fraction follow-up below tests one variability
closure but does not identify the physical cause. Energy closure, observed SST,
initial zero recycling and additional worlds remain independent controls or
validation tasks.

## Cloud-fraction variation and the #1192 Earth-classification score

This varies subgrid vapor spread alone around the prior 1 km cloud-temperature
hard-threshold diagnostic. It therefore **inherits that diagnostic**; it is not
a production-model-only intervention. It does not stack observed SST, marine
retention, wind or evaporation changes. The hard-threshold arm reproduces the
earlier 1 km map exactly. The run uses the same Earth save and model base
`504fac86`; no production code changed.

| Arm | Global rain | Ocean rain | Land rain | Coast <500 km | Deep inland >1500 km |
|---|---:|---:|---:|---:|---:|
| Earth reference | 953 | 1,037 | 763 | not measured | not measured |
| Production baseline | 2,270.3 | 2,889.2 | 693.2 | 1,184.8 | 42.0 |
| 1 km hard-threshold control | 1,569.2 | 1,858.2 | 832.5 | 1,317.2 | 223.3 |
| Vapor-PDF half-width 0.05 | 1,574.4 | 1,866.2 | 830.7 | 1,314.5 | 222.4 |
| **Vapor-PDF half-width 0.10 (primary)** | **1,582.1** | **1,877.9** | **828.4** | **1,311.3** | **220.7** |
| Vapor-PDF half-width 0.15 | 1,590.4 | 1,890.4 | 825.9 | 1,308.3 | 218.7 |

Rain values are mm/year. Earth global/ocean/land references are 953/1,037/763
mm/year from the [GPCP climatology](https://www.dwd.de/EN/ourservices/gpcc/reports_publications/Global_Precipitation_LB.pdf?__blob=publicationFile&v=2#page=18);
Earth coast-distance and deep-interior references are unavailable. At the
primary width, global rain rises 0.83% and ocean rain rises 1.06% versus the hard
control, while land and deep-interior rain fall slightly. Ocean rain remains
1.81 times Earth's mean. Wider PDFs move rain into some previously dry cells but
do not solve the excess ocean mean.

| Native ocean coverage | Production | Hard control | PDF 0.05 | PDF 0.10 | PDF 0.15 | Earth |
|---|---:|---:|---:|---:|---:|---|
| Area below 1 mm/year | 0.00% | 50.16% | 48.98% | 47.39% | 45.35% | not measured |
| Area below 100 mm/year | 0.00% | 58.62% | 56.73% | 54.60% | 52.37% | not measured |
| Area above 6,000 mm/year | 11.14% | 10.38% | 10.33% | 10.16% | 9.96% | not measured |

The primary width clears the preregistered partial-response screen: it cuts the
<1 mm/year ocean area by 2.77 percentage points, retains a 30.3% global rain
reduction versus production, and produces 220.7 mm/year deep-interior rain. It
misses the stronger dry-area resolution target of 25%. The primary screen hides
the adverse rise in mean ocean rain, so this is not a net fix for #1107.

### Exploratory Köppen check from #1192

After the rain maps were available, [#1192](https://github.com/adubey/mantle-bloom/pull/1192)
merged a present-day Earth Köppen scorer. We applied its
`classifier_on_1deg_fields/modelled_t_modelled_p` method
to each arm: model temperature was held fixed and only the saved rain map changed.
This is a **post-run exploratory score**, not a preregistered gate. It tests the
same classifier path, not #1192's rendered Biome view.

| Arm | Exact class | Major group | Near match |
|---|---:|---:|---:|
| Earth observed T and P through classifier | 55.82% | 77.78% | 89.00% |
| #1192 model T and P reference | 18.19% | 43.91% | 56.88% |
| This run: production baseline | 18.03% | 43.55% | 56.30% |
| Hard-threshold control | 19.02% | 44.84% | 54.30% |
| PDF 0.05 | 19.20% | 45.18% | 54.76% |
| **PDF 0.10 (primary)** | **19.35%** | **45.40%** | **55.15%** |
| PDF 0.15 | 19.42% | 45.63% | 55.53% |

Versus hard control, the primary PDF arm gains 0.33 percentage points in exact
class, 0.56 in major group and 0.85 in near match. Exact/major scores rise with
PDF width, while all PDF arms stay below the production baseline on the near
metric. Even with observed climate inputs, the classifier reaches only 55.82%
exact match, so its own error is substantial.

The production baseline here is below #1192's modelled-field reference by 0.15
exact, 0.36 major and 0.57 near percentage points. #1192 used a later model
revision (`1382559d`); within-run arm deltas are comparable because all arms use
the same held-fixed temperature and scoring method, but cross-run baseline values
are not an exact reproduction. Scoring implementation came from merged commit
`7ca1402e`.

### Validity and outcome

The hard control's maximum rain-map error versus the previous 1 km run was 0.0
mm/year. Column expectations match independent quadrature, implicit roots match
independent bracketing, and the zero-width limit exactly reproduces the hard rule.
Local water steps and seasonal/global ledgers close within the registered
tolerances. Arms ran serially in 124.5 seconds with 0.852 GB peak RSS.

This gives a small spatial and classifier-based improvement, but slightly
worsens mean ocean rain and leaves the dry subtropical belts unresolved. The
larger rain-partition change came from the inherited hard-threshold
cloud-temperature diagnostic, whose dry-belt artifact remains. Do not keep
increasing PDF width to tune the Earth score. A next experiment should test a
physical cause of ascent/cloud formation or multi-layer moisture transport, then
check both observed precipitation fields and the #1192 classification score.

Reproduce the saved-rain score with
[`issue1107_koppen_score.py`](../../bin/debug/issue1107_koppen_score.py); compact
metrics are in [`cloud-fraction-results.json`](cloud-fraction-results.json). The
vapor-PDF preregistration is [on issue #1107](https://github.com/adubey/mantle-bloom/issues/1107#issuecomment-7512620615).

## Earth run with vertical moisture transport from balanced ERA5 winds

The [registered comparison](two-layer-plan.md) uses ERA5 winds for two equal air
masses on the native HEALPix mesh. The two-layer arms share the same horizontal
wind and diffusion, production rainout and remap. Each pair changes the vertical
moisture exchange alone. Its off control leaves the upper layer dry and is an
intentional knockout. The experiments do not use the earlier condensation,
cloud-fraction, temperature or retention changes.

### Rainfall compared with Earth

| Run | Global | Ocean | Land | Coast <500 km | Inland >1,500 km |
|---|---:|---:|---:|---:|---:|
| Earth observations | 953 | 1,037 | 763 | — | — |
| Production baseline | 2,270.3 | 2,889.2 | 693.2 | 1,184.8 | 42.0 |
| ERA5, interactive evaporation, exchange off | 1,717.9 | 2,160.8 | 589.3 | 1,009.2 | 16.70 |
| ERA5, interactive evaporation, exchange on | 1,743.6 | 2,193.2 | 597.9 | 1,025.5 | 16.84 |
| ERA5, fixed evaporation, exchange off | 2,270.3 | 2,861.2 | 764.4 | 1,308.2 | 18.34 |
| ERA5, fixed evaporation, exchange on | 2,270.3 | 2,862.4 | 761.3 | 1,305.2 | 18.41 |

Rainfall is in mm/year. Earth means are from the [GPCP benchmark](https://www.dwd.de/EN/ourservices/gpcc/reports_publications/Global_Precipitation_LB.pdf?__blob=publicationFile&v=2#page=18).
The benchmark does not provide the coast or inland means used here.

The interactive exchange missed the registered improvement screen. Relative to
the matched control, inland rain increased 0.13 mm/year (+0.8%), ocean rain
increased 32.42 mm/year (+1.5%), and global rain increased 25.70 mm/year
(+1.5%). The winds and effective lower-layer evaporation treatment are already
different in the off control, so the lower ocean mean versus production cannot
be attributed to vertical exchange. Compared with Earth, the exchange-on ocean
mean is 2.12 times the reference and the land mean is 22% low. Compared with
production, deep inland rain falls 60%.

At fixed evaporation, the gain deep inland was 0.07 mm/year (+0.4%).
Exchange increased ocean rain by 1.23 mm/year, reduced land rain by 3.13, and
reduced net coast-crossing moisture delivery by 0.76 mm/year expressed over
the globe. This isolates a small net effect on land delivery from vertical
transport itself. Maps show larger local changes, centered on tropical ocean
rain bands and some coasts. Broad interiors barely respond. Only 3.5–4.3% of
rain fell from the upper layer across either pair's two seasons.

### Köppen compared with Earth

Uses the annual-input classification method from [#1192](https://github.com/adubey/mantle-bloom/pull/1192)
and the [Beck 1991–2020 reference map](https://doi.org/10.6084/m9.figshare.21789074).
All simulation rows use the same unmodified model temperature, observation
mask and sample locations. The observed-input row from #1192 shows classifier
agreement when given Earth's observed annual temperature and rain. The scores
are for its 1° classification method.

| Run | Exact class | Major group | Near match |
|---|---:|---:|---:|
| Earth observed temperature and rain through classifier | 55.82% | 77.78% | 89.00% |
| Production baseline | 18.03% | 43.55% | 56.30% |
| ERA5, interactive evaporation, exchange off | 18.74% | 42.99% | 57.66% |
| ERA5, interactive evaporation, exchange on | 18.78% | 43.01% | 57.68% |
| ERA5, fixed evaporation, exchange off | 18.57% | 43.03% | 57.87% |
| ERA5, fixed evaporation, exchange on | 18.67% | 43.04% | 57.87% |

Vertical exchange moved exact class agreement by +0.0315 percentage points
with interactive evaporation and +0.0987 with fixed evaporation. Changes to
major and near match stayed below 0.02 percentage points in both pairs.

### Validity and limits

The maximum relative air balance residual was 2.52e−11, the atmospheric water
ledger residual 2.21e−11, the independent local water residual 9.79e−10
relative to mean evaporation, and the rain transfer residual 4.20e−16.
All states were finite and nonnegative. The corrections to the total
horizontal air rates were 24–26% of the uncorrected rates in RMS, so this
is a substantial projection of prescribed wind fields. The experiment tests
the seasonal mean transport in the lower part of the atmosphere. The
prescribed June and December winds neither respond to condensation heating nor
represent convective plumes and transient transport.

Run took 13.5 seconds and peaked at 0.629 GB RSS for the five serial arms.
The [compact results](two-layer-results.json) record save and wind input hashes,
per-arm diagnostics, and scoring method. Use
`bin/debug/issue1107_prepare_layer_winds.py`, `bin/debug/issue1107_two_layer.py`,
and `bin/debug/issue1107_koppen_score.py --arms` to reproduce the comparison.

A subsequent [exchange audit](two-layer-exchange-audit.md) compares the rule with
PlaSim and other models and checks the diagnosed air flux against ERA5.

The [QTCM2-inspired two-region run](qtcm2-inspired-results.md) substantially
improved the resolved air flux and isolated the separate effect of shallow
vapor mixing on annual rainfall and Köppen agreement.

The [latitude-band moisture budget](latitude-budget.md) compares vapor inventory,
effective transport speed, characteristic rainout distance and open-ocean
evaporation with ERA5 for production and both interactive two-region arms.

The [longer-rainout baseline](longer-rainout-results.md) extends global rainout
distance and improves inland rainfall on ETOPO2022. Independent follow-on tests
isolate the additional effects of lower ocean evaporation and
convergence-dependent cloud cooling.

The [follow-up with a free troposphere](two-layer-longer-rainout-results.md)
brings the global rain total close to the matched ERA5 value, but that total is
constrained by the water ledger. Shallow mixing still over-rains coasts, under-rains
deep inland, leaves too much dry ocean area, and lowers major-group Köppen
agreement. The report includes the committed [Köppen output](two-layer-longer-rainout-koppen.json)
and a reproducible scorer command; these are exploratory diagnostics, not a
production model change.
