# RFC 0029 (withdrawn) — Polar ice on a seasonal ocean and on land

- **Status** Withdrawn (2026-12-30)
- **Date** Proposed and withdrawn on 2026-12-30
- **Related** [0015](0015-frozen-water-in-physical-units.md) D1, D6 and D7,
  [0022](0022-annual-climate-wind-and-lfpm.md), [0025](0025-planet-parameters.md),
  [0028](0028-resolution-aware-processes.md), [#548](https://github.com/adubey/mantle-bloom/issues/548),
  [#1436](https://github.com/adubey/mantle-bloom/issues/1436) and [#1451](https://github.com/adubey/mantle-bloom/issues/1451).

## Outcome

The owner chose to address sea ice and land ice together in
[#1485](https://github.com/adubey/mantle-bloom/issues/1485). The issue carries
forward the [Earth evidence](#earth-evidence) and the need to check both forms
of ice on the same settled Earth. It leaves the mechanism open while the
existing calculations are checked. The proposed solver and diagnosis gates
were never adopted. [The proposal](https://github.com/adubey/mantle-bloom/pull/1484)
was withdrawn before implementation. No simulation changes landed.

## Problem

A northern coastline in seed 535129001 at 12.71 Myr has tundra beside a broad strip
of perennial sea ice. That combination can occur naturally. The question is whether
the ocean could freeze and stay frozen there, and whether the land model can sustain
the ice sheets we actually observe on Earth.

At 71.15° N, 50.98° W, the last 10 kyr step supplied about 439 mm of snow water
equivalent per year and melted essentially all of it. The reconstructed seasonal peak
was +4.0 °C. At 71.75° N, 50.75° W the ocean calculation gave +6.64 °C. The ice
calculation used a mean surface temperature of −11.53 °C and a peak near 0 °C.
It estimated 2.07 m of possible winter growth and 0.21 m of loss. These are annual
diagnostics. No ocean ice thickness was saved. The local save is unavailable for
download (SHA-256 `7e439c3d343b82cc48379fe0bd0db7a625f1ef24e679a54b9aa13a8be7548fe6`).
The seed alone cannot recreate that history. This example motivates the work and
sets no target for where ice must appear.

The ocean solver already transports heat. After that solve, the ice calculation adds
the ocean temperature's departure from its latitude baseline to a cold air estimate.
It uses the temperature expected **over existing ice** to decide whether ice forms.
It never charges the heat needed to cool open water first. This misses the seasonal
threshold in [principle 3](../docs/design-principles.md) and the exchange between
processes in principle 8. An annual mean above freezing by itself cannot rule out
winter ice. A different air and water temperature is also physically possible.

### Earth evidence

The archived settled ETOPO Earth has excessive perennial coverage in **both**
hemispheres. Here are snapshot areas in million km², with the two coastal treatments
from [the 1990–2019 ERA5 comparison](../analysis/issue548/README.md#observed-reference).
The range measures a mask sensitivity, not observational confidence.

| Area | Arctic model | Arctic ERA5 | Antarctic model | Antarctic ERA5 |
|---|---:|---:|---:|---:|
| Ice all year | 12.73 | 5.84–6.98 | 10.72 | 3.03–3.80 |
| Ice at least half the year | 15.41 | 8.94–12.15 | 21.99 | 12.79–14.50 |
| Ice at any point in the year | 23.53 | 10.92–15.28 | 42.37 | 18.54–20.32 |

To reproduce, use [#1220's settled save](../analysis/issue1220/README.md)
(SHA-256 `52e4c0c473c6d2a6aaa421fa87677c2e476fb628d17ac68fb1e99ad74cb6377a`),
seed 1, density 4, with reader `804939c8`. Load via `persistence.load_world_bytes`.
Pass the saved climate's latitude, SST, ocean mask and forcing to
`sea_ice.climate_grid_balance`. Sum [cell areas](../bin/debug/sea_ice_extent_stats.py)
within each hemisphere's ocean over `perennial`, `fraction >= 0.5` and
`perennial | seasonal` respectively. This measures the climate classification before
the renderer gives grounded ice precedence. It uses an older cached climate.
[ERA5 totals](../analysis/issue548/era5_sea_ice_climatology.json) use the intersection
and union over days, which can differ from the smallest and largest daily extents.

On land, [#1220](../analysis/issue1220/README.md) records a drop from about 21.7
to 12.2 million km³ of glacier water equivalent after 6,100 years. A separate
[Earth build](../analysis/issue1436/README.md) settled about 21 m above the initial
sea level. Neither number isolates a cause. ETOPO initialization imports surface
minus bed only where the difference exceeds 5 m and the bed exceeds −500 m. This
can omit deep grounded basins. The glacier solver also limits marine grounding.
The initial map therefore cannot be the validation target. Principles 4, 6 and 9
require area weighting, attribution of the missing ice and independent observations.

## Proposed solutions

Winter cooling must remove stored ocean heat before seawater freezes. Once ice
exists it insulates the ocean, and heat supplied below the ice can melt its base
[[NSIDC, Sea ice]](#ref-sea). Ocean models can pass the energy available for freezing
or melting to an ice model [[CICE Consortium]](#ref-icepack). Glaciers depend on
accumulation, melt, ice movement and calving [[NSIDC, Glaciers]](#ref-land).
A cold dry coast can lose its entire snowpack.

1. Changing the melt factor or imposing a latitude or annual SST cutoff would be
   cheap. A cutoff misses cold winters and gives no heat budget. A shared melt
   adjustment would also move glaciers and lakes without evidence.
2. **Recommended.** Diagnose a repeating seasonal heat budget on the existing
   ocean climate, then correct measured land-ice errors at their source. Evaluate
   both with the same fixed Earth geography and simultaneous acceptance checks.
3. A moving ice pack with coupled ocean, atmosphere, albedo and salinity could
   resolve drift and feedbacks. It adds persistent state and transport. Revisit
   it if local thermodynamics cannot explain important regional errors.

## Design

### Phase 1: Minimum Viable Solution (MVS)

Keep one pure seasonal calculation per climate cell. It returns ice duration,
minimum and maximum thickness, representative ice surface temperature and a heat
ledger. Share these results across maps, biome classification, inspector and globe.
Solve once per climate snapshot. Smooth the display only after classification.
Keep the current distinction between perennial cover, seasonal duration and the
half-year biome. During smoothing, respect the ocean mask and existing precedence
for grounded glaciers and frozen lakes.

**Ocean heat.** Use a local mixed layer with heat capacity per area
`C = ρw cp H` in J m⁻² K⁻¹. In a single column let
`E = C (T − Tf)` for open water and `E = −ρi L h` for ice above water at
`Tf = −1.8 °C` (the existing polar salinity approximation [[NSIDC, Sea ice]](#ref-sea)).
Here `h` is thickness in m. Positive flux heats the column. At zero energy split
the interval and carry the remaining energy through the phase transition. No
negative thickness, supercooled liquid store or simultaneous warm layer and local ice.

Use the following development hypothesis, subject to the ocean diagnosis below.

- In open water use `dE/dt = λa (Ta(t) − T) + λo (Tb − T)` in W m⁻².
  Use the existing sea-level air baseline with cooling and maritime seasonal
  amplitude for `Ta`. Use the existing ocean solution bounded below by `Tf` for
  `Tb`, a proxy for water below the surface layer. Apply its current anomaly only
  here. Do not
  add a second anomaly to air or replay the Rust solver's advection as an extra
  flux. Evaluate against observed seasonal SST since the bulk reference is a proxy.
- Under ice keep the ocean term at `T = Tf`. Limit heat loss through the lid by
  solving `λa (Ta − Ts) = k (Ts − Tf) / h` for the ice surface `Ts`, capped at
  0 °C. Apply the atmospheric flux `λa (Ta − Ts)` once to the column, including
  surface melt when capped. Conduction is internal. Use the open limit as
  thickness tends to zero. Replace the fixed bottom flux in this branch. Full
  ocean and air responses remain outside this one-way diagnostic.
- Use model orbital seconds and opposite summer phases by hemisphere. Integrate
  the periodic solution with 48 intervals per orbit, implicit heat exchange,
  interpolated crossing times and a bracketed annual energy residual. Double to
  96 for verification. Record time spent frozen divided by orbit duration in
  [0,1]. Perennial requires positive minimum thickness over the continuous cycle.
  If the whole liquid column could freeze before a periodic cycle exists,
  flag the column as outside the floating-ice approximation. Report its area
  separately, retain an always-frozen flag for a continuously freezing surface
  and make no equilibrium thickness claim. Require zero such cells for the
  Earth evaluation. Any other failed bracket or unresolved crossing fails
  qualification. Never force a winter reset. Include zero tilt, atmosphere-free
  limits, non-Earth years and seasonal forcing gains from RFC 0025 in the tests.
- No geological-step multiplier, persistent sea-ice water debit or sea-level
  correction. Floating ice remains part of the ocean inventory. The ledger
  audits the **diagnostic column** against its two external reservoirs. It does
  not claim a closed global ocean heat budget. Keep the existing ocean solution
  immutable. Invalidate obsolete derived classifications on load without
  changing the saved water inventory or advancing the simulation.

**Scales and choices.** Start with the production ocean density 1,025 kg/m³,
`H = 60 m` limited by local wet depth, `cp = 4,000 J kg⁻¹ K⁻¹` (rounded design
value), and existing ice density 917 kg/m³, latent heat 334,000 J/kg and
conductivity 2.1 W m⁻¹ K⁻¹. Cooling a 60 m layer by 8.4 K costs about 2.07 GJ/m²,
equal in energy to freezing 6.7 m of ice. This illustrates why a warm mixed
layer matters. The actual winter starting temperature must come from the cycle.
Start `λa = 15` and `λo = 1` W m⁻² K⁻¹ as design choices. The latter delivers
2 W/m² for 2 K of excess warmth, matching the old constant only at that contrast.
On development Earth compare one at a time with half and twice each coefficient
and 30 m depth under the iteration limits below. Keep physical constants fixed.
Check annual and seasonal polar temperature bias before interpreting ice improvements.

**Grounded ice.** Keep land ice, including ice grounded below sea level, in the
existing glacier ledger. Give every glacier cell one owner. Trace observed ice
through remapping, initialization, the first glacier march and settlement.
Separate surface snowfall and melt, basal melt, flow across the region boundary,
calving, grounding rejection, caps and remapping in physical m³. Compare stored
ice with observed ice thickness. Convert ice to water equivalent using the
glacier ledger's existing density ratio once. Use the existing ocean displacement
calculation for sea level. Lake ice and floating shelves are separate.

Select the first evidenced cause in each failing region. Publish a comparison
with each term before selecting an implementation issue.

| Evidence on the same footprint | First intervention to test |
|---|---|
| Most missing volume is already absent at import | Conservatively integrate valid surface and bed differences over terrain cells. Separate grounded from floating ice using flotation and ocean connectivity. Audit the initial load and water level. |
| Initial volume exists but the marine rule immediately removes observed grounded ice | Compare unloaded depth, buoyancy and connection to the grounded interior. Test connected, buoyancy-supported grounding beyond the 500 m shortcut while retaining deep-ocean calving for detached ice. Repeat the [#1451](https://github.com/adubey/mantle-bloom/issues/1451) regression cases before changing eligibility. |
| A land node reads ocean climate or receives the wrong lapse correction | Sample land air from nearby land support and adjust from its source elevation to bed once. Keep the ice surface lapse in the march. Measure unmatched coast area explicitly. |
| Prescribed observed air and snowfall improve the budget but the above defects do not explain it | Isolate precipitation, seasonal amplitude and mean temperature separately. Correct the forcing that changes the sign of the regional balance. Seek a revision if this requires new climate physics. |
| Accumulation is adequate and export dominates | Check ice fluxes, calving and timestep sensitivity against the same opening ice. Require a separate flow design if the underlying constitutive law must change. |

Use the largest measured contribution to the regional shortfall first, breaking ties
in table order. Retest the remaining deficit after each change. Never pin an Earth
ice mask, use regional tuning or require glaciation wherever the adjacent sea freezes.

### Diagnosis gates

Proposed new driver `bin/debug/score_polar_ice.py` and compact records in
`analysis/rfc0029/`. After acceptance freeze all inputs, masks, versions,
checksums, settings and predictions before experimentation. Keep raw files out of
Git. Use [the replay scorecard](../.agents/skills/replay-ab/SKILL.md#scorecard-table)
with paired maps and difference maps for each hemisphere. Run one heavy job at a time.

**G0 — establish the control.** Build seed 1 with
[the Earth builder](../bin/debug/build_earth_save.py), pinned to [these ETOPO 2022
source hashes](../analysis/issue1436/README.md#reproduction), node and climate
densities 4, default ocean nside 16, 400 ppm CO₂, Earth orbit and no ice-age
cooling. Record overrides and refresh climate consistently before either arm.
Keep the original grids as the common starting point if the importer changes.
Hold bed and plates fixed and allow the normal water and sea-level updates.
Use [settlement](../bin/debug/settle_water_world.py) at 100 and 250 years per
chunk with a 1,000-year climate refresh and window. Record import, year 1,000,
settlement and a further 1,000 years. Require both lake and glacier stocks to
satisfy the existing 1% window test by 30 kyr and report each sheet separately.
If the control cannot settle, retain time-matched results and diagnose the drift
before interpreting a steady comparison. Repeat at node density 2 with climate
density fixed, then change climate density alone to 2. Keep failed runs visible.

- Score native winter and summer areas separately. Compare the time union,
  intersection and half-year masks with the same ERA5 definitions as above.
  For spatial comparisons remap model and reference conservatively to the
  coarser common grid. Report area lost to coastline mismatch, grounded ice and
  missing observations separately. Reproduce both coastal treatments. For the
  satellite check use solstice-centred seasons and interpolate phase boundaries
  to daily presence. Compare monthly means of daily model extent with the
  [#548 monthly means](../analysis/issue548/README.md#observed-reference) from
  the Sea Ice Index, which counts cells at ≥15% concentration
  [[NSIDC, Index]](#ref-index). Model ice presence is a binary approximation.
  Keep duration separate from concentration.
- Use grounded mask code 2 and ice thickness from the BedMachine guides
  [[NSIDC, Greenland]](#ref-greenland) [[NSIDC, Antarctica]](#ref-antarctica).
  Score the two domains independently, retaining grounded cells below −500 m.
  Exclude floating shelves and flag unknown regions. Score remaining glaciers
  with RGI 7.0 outlines [[GLIMS]](#ref-rgi), removing overlap with the first two
  domains. For each terrain cell integrate the observed area fraction and,
  where thickness exists, volume. For model area use the 10 m threshold and report
  sensitivity to counting any positive ice. Sum volume over all grounded ice.
  Report area-weighted overlap as sum of minima divided by sum of maxima.
  Publish unmatched ice outside reference polygons, including Arctic lowlands.
  No substitution of the initialized save for missing reference data.

**G1 — ocean.** On fixed G0 climates compare the present rule with the seasonal
column. These diagnostic calls have no geological timestep. Check 48 and 96
intervals on both settlement schedules. Diagnose temperature errors with
[the existing ocean evaluation](../analysis/issue234/README.md) and seasonal
ERA5 open-water temperatures, stratified by hemisphere, ocean basin and ice edge.
If excessive warmth prevents freeze-up where observed, test the SST forcing
separately before lowering heat capacity. Distinguish air, bulk water and ice
surface in every report.

**G2 — land.** Use both G0 schedules and the attribution table. For forcing
substitutions use the same 1990–2019 ERA5 reference interval. Use monthly 2 m
air, reference elevation and snowfall water equivalent with documented conversions
to the model season and units. These are diagnostic substitutions only. Require
a matched run isolating the proposed cause and a second run with the selected
physics and ordinary production inputs. Recheck sea ice on the resulting geography.

**G3 — combined.** Repeat G0 at both chunk lengths and both resolution variations
with the selected changes together. For non-Earth regression checks use the
three [#548](../analysis/issue548/README.md) development snapshots, the user
snapshot if available, and the development `smoke` cohort. Compare one 100 kyr
step with two 50 kyr steps on each matched starting save. Check the full
`heldout` cohort once with frozen settings at acceptance. Synthetic worlds
test conservation, response and cost, with no Earth area requirement.

**Budget and fallback ladder.** Each gate permits at most three change-and-evaluate
iterations. Log iteration counts, including null results. Within G1, predeclare
the sensitivity matrix before the first paired evaluation. No parameter search on
held-out results. If the column passes physics and coverage but exceeds runtime,
first restrict the solve to cells whose open equilibrium can reach freezing
(prove equivalence with an unrestricted pass), then tabulate the same column
over its inputs with bounded interpolation error. Each fallback must meet the
same tests. On land, ship independently demonstrated import or sampling repairs
first if a larger change blocks the next step. Keep G2 and G3 open until the
remaining error meets the targets. Stop on unexplained failure, exhaustion or
the need to change a criterion and return the evidence to the owner.

### Detailed design (provisional touchpoints)

- In `backend/app/hydroclimate/`, `ocean.py` and Rust
  [step_sst](../backend/rust/src/ocean.rs) already supply transport, mixing and
  relaxation. Pass aligned wet depth and the bulk reference through
  `climate.solve_ocean_climate`. Provide a documented default layer on the
  no-solver path. Retain the air baseline and warming/cooling exactly once.
- Replace the decision in [sea_ice.py](../backend/app/hydroclimate/sea_ice.py)
  used by `climate_grid_balance` and `balance_at`. Have
  `climate.classify_surface_biomes`, `render_image.py`, `globe_mesh.py`,
  `map_overlays.py` and [Rust rendering](../backend/rust/src/render/biomes.rs)
  sample the same result. Retire the duplicate scalar balance only after parity
  checks. Preserve smooth and hard edge options. Recompute derived fields for
  old climate snapshots and test load before the first new step.
- Land candidates include `build_earth_world`, `erosion.sample_climate_at_nodes`,
  `hydrology.solve_with_forcing`, `ice_sheet.SurfaceClimate.rates` and
  [Rust grounding](../backend/rust/src/climate.rs). Retain pressure, year
  length and spectral forcing. Update the relevant simulation-model pages,
  architecture, diagnostic index and any affected lesson evidence together.
- Add cases in `backend/unit_tests/` for sea ice, ice sheets, erosion, climate,
  persistence, settlement, Rust rendering and globe mesh. Keep multi-year
  qualification offline. Estimate 12.4 million cell intervals per annual pass
  on a 360 × 720 grid before pruning, multiplied by the root iterations.
  Budget 0.5 s added per climate solve on the development Mac and measure it.
  No persistent prognostic state or new mandatory save field.

## Assumptions and uncertainty

Annual SST is an imperfect estimate of the warm reservoir below an ice lid.
Diagnosing ice after the ocean solve omits drift, evolving stratification and
two-way feedback. ERA5 has coarse coasts. BedMachine and ETOPO may share
underlying surveys and RGI outlines have different dates. Modern ice sheets
also carry a long climate history. A steady run under modern forcing tests the
model's ability to sustain roughly the observed geography, not an exact
reconstruction. Compare the initial, transient and settled errors explicitly.

## Acceptance criteria

The following tolerances are proposed engineering choices. Passing a first
implementation gate does not complete the Earth request.

### Required MVS gates

- [ ] G0 reproduces the archived table within 0.02 million km² per entry on
  the named snapshot, then publishes fresh controls, reference masks and
  covered areas. Both 100 and 250 year schedules are recorded for G0–G3.
- [ ] G1 reduces the distance to the ERA5 perennial and any-ice intervals by
  ≥30% each in both hemispheres, preserving values already inside. No increase
  in distance for the half-year measure. No local ice before open water reaches
  freezing. Added ocean heat cannot increase ice under identical air forcing.
  Column residual ≤10⁻⁶ of absolute integrated fluxes with a 1 J/m² floor.
  Doubling time resolution changes each hemispheric extent by ≤5%.
- [ ] G2 reduces each deficient sheet's relative volume error by ≥25% and
  improves its area overlap or retains overlap ≥0.8. Preserve sheets already
  meeting the Earth targets. No increase in absolute area error elsewhere.
  All new marine eligibility must pass grounding, flotation and calving tests.
- [ ] G3 preserves both gains together. No new stranded melt or cap loss.
  Glacier ledger residual ≤10⁻⁸ of throughput plus opening stock with a 1 m³
  floor. Water inventory residual ≤0.001 m over 360 million km². No double
  booking of sea ice. Both step schedules must pass. Publish resolution effects
  and require the direction of improvement to survive each change.
- [ ] Old saves load, dry worlds stay ice-free, and map and inspector identities
  agree at cell centres across Python and Rust. No extra annual solves per
  rendered pixel. Median paired step cost increase ≤10%, climate overhead
  ≤0.5 s and save growth ≤1% on development and held-out suites. Report median,
  p10–p90, pass counts and all conservation failures.

### Earth targets required for completion

- [ ] On both default-density settlement schedules at settlement and 1,000 years
  later, all six sea areas lie within 15% of the nearer ERA5 bound or inside
  the range. Each September/March Arctic and February/September Antarctic
  monthly extent lies within 25% of 5.66/15.07 and 3.09/18.59 million km²,
  respectively. Perennial spatial overlap ≥0.50 per hemisphere on the common
  valid ocean, with no increase in false perennial area on the Norwegian coast
  (65–72° N, 5–30° E).
- [ ] On the same endpoints, Greenland and Antarctica each have grounded
  area within 20%, ice volume within 25% and spatial overlap ≥0.70 against
  their own reference. Outside those domains require total glacier area within
  35% of RGI and report overlap by inventory region. Report excess cells on
  Arctic land below 500 m separately. No pooled score can hide a missing sheet.
- [ ] Track refinements after MVS delivery until both targets pass. Further
  reductions in edge error, moving pack ice and subgrid mountain glaciers are
  follow-up research.

## Falsification criteria

- If the current model already meets a target on a fresh matched Earth, keep
  that outcome as a regression check and drop the claimed deficiency.
- If adding a heat budget removes Arctic or Southern Ocean ice where the seasonal
  water observations support freezing, separate bulk temperature bias from
  surface exchange. Reject the bulk proxy if it fails even with measured forcing.
- If replacing land forcing leaves the same volume loss and the ledger locates
  it at initialization or calving, reject melt tuning. If the loss survives
  corrected geometry as well, reassess flow and long-term climate history.
- If total areas improve while ice moves to the wrong basins, the spatial
  comparison fails. Revisit circulation or ice drift before tuning global fluxes.

## References

- <a id="ref-sea"></a> NSIDC. [Science of Sea Ice](https://nsidc.org/learn/parts-cryosphere/sea-ice/science-sea-ice).
- <a id="ref-icepack"></a> CICE Consortium. [Icepack science guide, atmosphere and ocean boundary forcing](https://icepack.readthedocs.io/en/latest/science_guide/sg_boundary_forcing.html).
- <a id="ref-land"></a> NSIDC. [Science of Glaciers](https://nsidc.org/learn/parts-cryosphere/glaciers/science-glaciers).
- <a id="ref-index"></a> NSIDC. [About the Sea Ice Index data](https://nsidc.org/sea-ice-today/about-data).
- <a id="ref-greenland"></a> NSIDC. [IceBridge BedMachine Greenland v5 user guide](https://nsidc.org/sites/default/files/documents/user-guide/idbmg4-v005-userguide.pdf).
- <a id="ref-antarctica"></a> NSIDC. [MEaSUREs BedMachine Antarctica v4 user guide](https://nsidc.org/sites/default/files/documents/user-guide/nsidc-0756-v004-userguide.pdf).
- <a id="ref-rgi"></a> GLIMS. [Randolph Glacier Inventory](https://www.glims.org/RGI/).
