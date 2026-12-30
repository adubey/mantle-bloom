# RFC 0025: Non-Earth planet parameters: size, atmosphere, water, star, wobble, moons, day and year

**Status:** Accepted (2026-12-20; revised 2026-12-20 after four peer reviews before acceptance)
**Gate status:** Interim evidence recorded 2026-12-25; all gates remain interim pending the #1321 shoreline-transient fix and rerun on current `main`.
**Date:** 2026-12-20
**Tracking issue:** [#1283](https://github.com/adubey/mantle-bloom/issues/1283)
**Related:** [RFC 0022](0022-annual-climate-wind-and-lfpm.md) (seasonal wind and moisture),
[RFC 0015](0015-frozen-water-in-physical-units.md) and
[RFC 0016](abandoned/0016-effective-land-water-store.md) (withdrawn; water, ice and sea level),
[#1275](https://github.com/adubey/mantle-bloom/pull/1275) (latest main); no tracking issue yet.

## Problem

Mantle-Bloom generates and evolves one kind of planet: an Earth-sized, Earth-gravity,
Earth-rotation, Sun-lit world with a fixed greenhouse calibration and no moon or tidal
physics. The model's Earth constants are spread through module globals and calibrated
formulas rather than stored on `World`, so users cannot ask how the same model behaves on a
smaller, larger, drier, hotter, slower-rotating or redder-star world.

The requested exploration axes are all currently hard-coded or absent:

| Axis | Current state in the codebase |
|---|---|
| (a) Size and gravity | `elevation_lines.PLANET_RADIUS_KM = 6371.0` and `mantle.PLANET_RADIUS_KM` are duplicated module constants imported by 53 files in 250 places; `lithosphere.GRAVITY_M_S2 = 9.81` is another module global. No `World` field carries either. |
| (b) Atmosphere and greenhouse | Temperature is a calibrated linear map of a normalised heating index (`insolation.LAND_TEMP_MIN_C`, `LAND_TEMP_RANGE_C`, `WATER_TEMP_MIN_C`, `WATER_TEMP_RANGE_C`), with `LAPSE_RATE_C_PER_KM = 6.5`. There is no greenhouse, surface-pressure or atmospheric-mass control. Air density is fixed at `1.2 kg/m³` in `climate_wind`, `climate_moisture` and `coupled_climate`. `lfpm.saturation_column` hardcodes `101325 Pa` and has a pole at about 128.4 °C. |
| (c) Water amount | `World.ocean_water_volume_m3` is conserved and the live sea-level slider (`POST /worlds/{world_id}/controls`, `eustasy.set_sea_level_via_water_budget`) adds or removes water, but generation always snapshots the budget from the flat starting sea level. There is no way to choose a dry or ocean-rich planet before generation. |
| (d) Sunlight colour and amount | `World.solar_multiplier` scales `insolation.SOLAR_CONSTANT_W_M2 = 1361.0 W/m²` and the heating index, with a 0.5–1.5× slider in `ControlsModal.tsx`. There is no stellar-temperature or spectral control. |
| (e) Wobble | `World.axial_tilt_deg` is fixed at generation (`DEFAULT_AXIAL_TILT_DEG = 23.5°`) and read everywhere as a scalar. There is no obliquity oscillation or precession. |
| (f) Moons | No moon or tide state exists anywhere. Ocean-current mixing is a fixed `0.5` noise array in `climate.compute_climate` whose neutral value produces zero wake rotation in `_apply_current_wake`; coastal wave erosion uses a fixed `COASTAL_EROSION_WAVE_RATE_M_PER_MYR`. |
| (g) Day length | Earth's rotation rate is hard-coded three times: `climate_wind._CORIOLIS_OMEGA_RAD_S = 7.2921e-5`, `fluid_dynamics.EARTH_ANGULAR_VELOCITY_RAD_S = 7.292e-5` and `backend/rust/src/climate_wind.rs`'s `CORIOLIS_OMEGA_RAD_S` (also a literal in `healpix_wind_probe.rs`). `climate.CORIOLIS_DEFLECTION_DEG = 35.0` is fixed, and `_zonal_surface_pressure` prescribes the pressure belts at fixed latitudes. |
| (h) Year length | `climate_moisture.SECONDS_PER_YEAR = 365.25 * 86400` and the seasonal machinery assume one Earth year; `biomes.seasonal_temp_amplitude` depends on axial tilt but not orbital period. |

This is a feature gap rather than a violated conservation law. It nevertheless engages the
[simulation design principles](../docs/design-principles.md): **Principle 1** (state the
question and model boundary: this RFC asks how first-order planetary parameters change
Myr-scale tectonics, climate and geomorphology, not how a planet forms), **Principle 3**
(model fast cycles in aggregate: obliquity and seasonal cycles are represented by closed-form
or phase-averaged forcing), **Principle 5** (explicit consistent units: planet radius,
gravity, pressure, rotation rate and orbital period are physical quantities), and
**Principle 8** (each process follows its own physics: gravity enters existing body-force
terms, rotation enters Coriolis, stellar colour enters spectral absorption rather than being
folded into an unrelated multiplier).

The requested controls are:

1. (a) size of planet, including gravity's effect on mountains and tectonics;
2. (b) atmosphere, including greenhouse effect;
3. (c) amount of water;
4. (d) colour and amount of sunlight;
5. (e) amount of wobble;
6. (f) number and size of moons;
7. (g) length of day;
8. (h) length of year.

"No need to be perfect immediately": this RFC defines a Minimum Viable Solution (MVS)
staged as **MVS-1** (forcing controls b–h) and **MVS-2** (radius/gravity geometry refactor,
a), with explicit fallback rungs and deferred refinement targets rather than pretending the
model has a full GCM, radiative transfer, tidal model or N-body orbital solution.

## Proposed solutions

### What happens in nature

- **Size and gravity.** A planet's radius sets its surface area and the physical scale of
  every distance-based feature, while surface gravity sets body forces. On a strength-limited
  lithosphere the maximum sustainable mountain height scales roughly inversely with gravity
  (`h ~ strength / (rho g)`), and gravity also scales lithostatic pressure, plate-driving
  buoyancy forces and ice-sheet basal stress [[Scheuer, 1981]](#ref-scheuer1981),
  [[Melosh, 2011]](#ref-melosh2011) and [[Conrad & Lithgow-Bertelloni,
  2002]](#ref-conrad2002). Airy isostasy itself is independent of gravity because the same
  `g` multiplies both the crustal and mantle buoyancy terms, but the model's shortening
  pushback, lithostatic pressure, crustal-thickness cap and yield terms are not.
- **Atmosphere and greenhouse.** A grey atmosphere with effective longwave optical depth
  `tau` has surface temperature `T_s = T_eff (1 + tau)^(1/4)` (in two-stream notation the
  effective `tau` is half the longwave optical depth), and atmospheric mass/surface pressure
  controls air heat capacity and heat transport [[Pierrehumbert,
  2010]](#ref-pierrehumbert2010). Real greenhouse limits depend on composition, clouds and
  spectral absorption [[Kasting, 1988]](#ref-kasting1988), [[Kasting et al.,
  1993]](#ref-kasting1993) and [[Kopparapu et al., 2013]](#ref-kopparapu2013), which this
  model does not resolve.
- **Water amount.** Earth's ocean volume is about `1.3324 × 10^9 km³`
  (`1.3324 × 10^18 m³`) [[Charette & Smith, 2010]](#ref-charette2010). Changing the total
  surface-water inventory moves sea level, land fraction, ocean heat transport and the
  hydrological cycle; `eustasy.py` already conserves a `m³` water budget and solves sea level
  against the current hypsometry.
- **Sunlight colour and amount.** A star's effective temperature sets its blackbody
  spectrum: cooler stars emit more near-infrared relative to visible light, hotter stars more
  visible/ultraviolet. Total bolometric flux (amount) and spectral shape (colour) are
  separate controls; spectral shape matters for surfaces whose albedo varies with wavelength,
  especially snow and ice, whose visible albedo is much higher than near-infrared albedo
  [[Wiscombe & Warren, 1980]](#ref-wiscombe1980), and the resulting ice-albedo feedback on
  M-dwarf planets is a first-order climate effect [[Shields et al.,
  2013]](#ref-shields2013). Stellar temperature also shifts the habitable-zone flux for a
  given atmosphere [[Kasting et al., 1993]](#ref-kasting1993), [[Kopparapu et al.,
  2013]](#ref-kopparapu2013) and [[Selsis et al., 2007]](#ref-selsis2007). The total solar
  irradiance reference used by the model is `1361 W/m²` [[Kopp & Lean,
  2011]](#ref-kopp2011).
- **Wobble.** Earth's obliquity oscillates by roughly ±1.2° around its mean on a ~41 kyr
  cycle, alongside precession and eccentricity-driven insolation changes [[Laskar et al.,
  2004]](#ref-laskar2004); a large moon stabilises Earth's obliquity against chaotic
  variations [[Laskar et al., 1993]](#ref-laskar1993). In an annual-mean climate model the
  resolvable part of "wobble" is the slow change of mean obliquity (and hence seasonal
  amplitude and polar insolation); precession of the seasons relative to perihelion is not
  represented because the model has no eccentric orbit or calendar.
- **Moons.** The tidal potential of a moon of mass `M` at separation `a` scales as
  `M / a³`; tidal dissipation supplies a substantial part of the mechanical energy for deep
  ocean mixing [[Munk & Wunsch, 1998]](#ref-munk1998), [[Egbert & Ray,
  2000]](#ref-egbert2000) and [[Murray & Dermott, 1999]](#ref-murray1999). More or larger
  moons increase tidal forcing (and can also stabilise or destabilise obliquity
  [[Laskar et al., 1993]](#ref-laskar1993)).
- **Day length.** Rotation rate sets the Coriolis parameter `f = 2 Ω sin φ`, which controls
  Rossby radius, Hadley-cell width and jet structure [[Vallis, 2017]](#ref-vallis2017).
  Climate-model experiments with varied rotation rate show wider Hadley cells and different
  eddy heat transport on slower rotators [[Jansen et al., 2019]](#ref-jansen2019),
  [[Guendelman & Kaspi, 2019]](#ref-guendelman2019), [[Held & Hou,
  1980]](#ref-heldhou1980) and [[Kaspi & Showman, 2015]](#ref-kaspishowman2015). The model
  resolves this through the seasonal wind solver, pressure-belt latitude scaling and
  ocean-current deflection, not through a diurnal cycle.
- **Year length.** Orbital period sets the length of seasons relative to atmospheric and
  ocean thermal response times; longer seasons allow larger seasonal temperature swings and
  shorter seasons damp them, saturating once the surface reaches radiative equilibrium
  [[Guendelman & Kaspi, 2019]](#ref-guendelman2019). At fixed bolometric flux on a circular
  orbit, annual-mean insolation is independent of orbital period; year length matters here
  through seasonal amplitude, ice/snow seasonality and thermal lag.

### Alternatives considered

1. **Option A — Per-world physical parameter layer wired into existing mechanisms
   (recommended), staged.** Add plain scalar planet fields to `World` (defaults equal
   today's Earth constants), a small `planet.py` helper module for unit conversions and
   derived quantities, and thread those values into the existing geometry, gravity, climate,
   hydrology and erosion seams. Stage the work:
   - **MVS-1:** forcing controls (b–h) — atmosphere/greenhouse, star, water, wobble, moons,
     day, year. All are cheap scalar seams and do not require the 53-file radius refactor.
   - **MVS-2:** radius and gravity (a), with its own geometry, gravity, Rust/frontend,
     cache and coupled multi-Myr gates.
   Geometry (radius) and gravity are creation-time properties; forcing parameters can also
   be edited live via the controls route. Every default remains bit-identical to
   `origin/main` through exact default short-circuits.
   - *Trade-offs:* MVS-2 touches many modules that currently import module constants (about
     53 files for radius, plus Rust and frontend literals), so it needs dependency-ordered
     issues. The physics of each new control is intentionally a simple calibrated proxy
     (grey greenhouse, spectral gain, bounded heat-capacity pressure damping, tidal wave
     erosion, phase-averaged obliquity), not a full GCM or N-body simulation.
2. **Option B — Reuse the existing dimensionless tuning multipliers as planet knobs.**
   Expose only aliases such as "gravity = erosion multiplier" or "greenhouse = temperature
   offset".
   - *Trade-offs:* very cheap and requires no geometry refactor, but it breaks Principle 5:
     a planet twice Earth's radius would still have Earth's surface area and ocean volume,
     gravity would affect only whichever process the alias was wired to, and the UI would
     misrepresent physical quantities. Rejected as the primary design; kept only as a
     documented fallback rung if a single channel proves unstable.
3. **Option C — Full radiative transfer, N-body moon/orbit dynamics, tidal ocean model and
   diurnal GCM.**
   - *Trade-offs:* scientifically richer but far beyond the current model boundary, would
     duplicate or replace RFC 0022's climate solver, add persistent state and runtime cost,
     and cannot be validated against the model's existing Earth calibration. Rejected for
     this RFC; the clean seams left by Option A are the extension points.

### Recommendation

Adopt **Option A**, staged as MVS-1 and MVS-2. Implement the MVS-1 controls behind
`planet.py` and the existing `GenerateRequest` / `ControlsRequest` / frontend dialogs with
the fallback ladder in §9; implement MVS-2 after MVS-1 passes its gates. The model remains
Earth-calibrated at all defaults; non-Earth worlds are explicit, scientifically labelled
approximations whose qualitative and quantitative responses are tested before any
calibration refinement.

## Design

### 0. Parameter surface, units and ownership

All new per-world properties are plain scalar fields on `World` (so an old pickle falls
through to its class default and a v5 manifest saves it with no new array schema). The
canonical Earth constants live in the new `backend/app/planet.py`; existing module constants
remain as compatibility re-exports for tests and callers that have no `World`.

**Clock and unit conventions (used by every control below):** `elapsed_years`, erosion rates
per Myr, `ice_age_period_years` and `obliquity_wobble_period_years` all use the model's
Earth-year clock (`SECONDS_PER_YEAR = 365.25 * 86400` in several modules).
`year_length_earth_years` is the planet's orbital period measured in those same Earth years.
`day_length_hours` is the **sidereal** rotation period in Earth hours; the UI labels it
"Rotation period (sidereal)" and shows the equivalent solar day near Earth. `solar_multiplier`
is a bolometric flux ratio relative to Earth's `1361 W/m²`. All length/area/volume fields use
SI units with the world's radius from `planet.py` (MVS-2).

| Control | World field | Default (Earth) | Valid range | MVS | Set at | MVS physical channel |
|---|---|---|---|---|---|---|
| Planet radius | `planet_radius_km` | `6371.0` km | `0.4–2.5 R⊕` (2548–15 928 km) | MVS-2 | Generation only | Scales angular→length/area conversions and physical cell size; fixed-elevation liquid volume scales as `R²`; interior reference depths scale proportionally to `R`. |
| Surface gravity | `surface_gravity_m_s2` | `9.81 m/s²` | `0.2–3.0 g` (1.96–29.4 m/s²) | MVS-2 | Generation only | Scales explicit `g` terms in plate driving/buoyancy, shortening pushback, ice yield and isostatic load; scales crustal/mantle thickness caps and the Airy elevation ceiling; implied density is shown with a warning for unphysical combinations. Since #1287 it also sets the atmosphere's scale height, moisture-column mass and thermal wind perturbation (§2 follow-up). |
| Atmosphere pressure | `atmosphere_pressure_bar` | `1.01325` bar | `0.05–10.0` bar | MVS-1 | Generation + live | Bounded atmospheric heat-capacity damping of seasonal temperature amplitude; shows boiling-point/validity warning. Does **not** rescale wind pressure gradients or saturated vapour column in MVS. **Since #1287** it also sets air density, wind-pressure forcing, the moisture column and saturation (§2 follow-up). |
| Greenhouse | `greenhouse_optical_depth` | `0.62` (effective grey optical depth; `τ_lw/2` in two-stream) | `0.0–2.0` | MVS-1 | Generation + live | Single radiative factor `((1+τ)/(1+τ⊕))^(1/4)` applied in Kelvin to the sea-level baseline before lapse subtraction; exact default short-circuit. |
| Water inventory | `water_inventory_multiplier` | `1.0` | `0.0–5.0` | MVS-1 | Generation + live | Sets conserved `ocean_water_volume_m3 = multiplier × reference_water_volume_m3`; 0 is a dry world; rejects live edits below current trapped water; re-solves sea level immediately. |
| Sun colour | `star_temperature_k` | `5772` K | `2500–15000` K | MVS-1 | Generation + live | Full-spectrum blackbody split at 700 nm → RGB swatch, one global `spectral_gain` (normalised to 1 at 5772 K) and one `ice_contrast` applied consistently to all ice surfaces. |
| Sun amount | `solar_multiplier` (existing) | `1.0` | `0.25–2.0` | MVS-1 | Generation + live | Fourth-root radiative scaling `(solar_multiplier · spectral_gain)^(1/4)` inside the shared radiative helper; existing physical `compute_insolation_w_m2` diagnostic still scales linearly by `solar_multiplier`. |
| Wobble amplitude | `obliquity_wobble_deg` | `0.0` (Earth-like preset `1.2`) | `0.0–30.0°` | MVS-1 | Generation + live | Effective axial tilt `base + amplitude·sin(2π t / period)`, clipped to `[0, 90]`, averaged over the step interval with complete-period weighting. |
| Wobble period | `obliquity_wobble_period_years` | `41000` yr (Earth years) | `1000–1 000 000` yr | MVS-1 | Generation + live | Period of the sinusoidal obliquity oscillation on the Earth-year clock, independent of `year_length_earth_years`. |
| Moon count | `moon_count` | `1` | `0–4` | MVS-1 | Generation + live | Tidal forcing index `T = count · size³` (normalised to 1 for Earth's Moon; max 32). |
| Moon size | `moon_size_earth_moons` | `1.0` | `0.0–2.0` (radius relative to Moon) | MVS-1 | Generation + live | Same-density mass scales as `size³`; drives the coastal **wave** erosion factor and tidal-index diagnostic only. |
| Day length | `day_length_hours` | `23.9345` h (sidereal) | `4.0–240.0` h | MVS-1 | Generation + live | Angular velocity `Ω = 2π / (hours·3600)` enters Coriolis in the wind solver (Python + Rust) and `fluid_dynamics.coriolis_parameter`; bounded pressure-belt latitude scaling; validity warning when `Ω²R > g`. |
| Year length | `year_length_earth_years` | `1.0` | `0.1–20.0` | MVS-1 | Generation + live | Saturating single-pole seasonal response `R(P, τ)` with separate land/ocean `τ`; exactly 1 at `P = 1`; annual-mean bolometric insolation unchanged at fixed `solar_multiplier`. |

Additional derived diagnostics are not separate controls: planet mass in Earth masses
(`g R² / (G M⊕)`), implied bulk density (`mass / (R/R⊕)³`), star blackbody RGB,
`spectral_gain`, `ice_contrast`, tidal index, greenhouse factor, season length, boiling
point, water baseline and Earth-ocean equivalent (`volume / 1.3324e18 m³`), and validity
warnings. They are returned by `/controls` and shown in the Planet panel/tooltips.

**Creation vs live.** Radius and gravity are generation-time geometry properties: changing
them live would rescale every stored elevation, area and water volume and invalidate the
existing terrain. `POST /worlds/{world_id}/controls` rejects attempts to change them (the UI
disables them with a tooltip); they are set in the Generate World dialog's Advanced settings.
Water inventory is live-editable because `eustasy` already supports resetting the conserved
budget and re-solving sea level, but a live reduction below the current trapped ice/lake
volume is rejected with HTTP 400 (the world would have more water locked in ice/lakes than
its requested total budget). Atmosphere, greenhouse, star, wobble, moons, day length and year
length are live-editable because they only change future climate/erosion calculations and
the controls route already recomputes `climate_cache`; the sea-level slider remains the
current-level convenience view of the same water budget.

**Validation.** `GenerateRequest` and `ControlsRequest` validate ranges with HTTP 400 on
non-finite/out-of-range input (following `_validate_controls_request`'s existing pattern).
`day_length_hours` has a strictly positive floor; `obliquity_wobble_period_years` is strictly
positive; `atmosphere_pressure_bar` is clamped to a small positive floor (not zero) so air
density and moisture division remain finite; `moon_count` is an integer. A configuration
with `Ω²R > g` (rotational breakup) or implied bulk density outside `[0.3, 3.0] ×` Earth's
is accepted but flagged with a clear validity warning in `/controls` and the UI (MVS-2 makes
the density check meaningful; at MVS-1 Earth radius/gravity the day-length range stays
below breakup).

### 1. (a) Planet size and gravity (MVS-2)

**Radius.** Add `planet.radius_m(world)` / `planet.radius_km(world)` and replace every
`PLANET_RADIUS_KM` / `PLANET_RADIUS_M` read that describes the simulated planet with a
world-aware value: geometry distances (`geometry.angular_distance * radius`), cell areas
and volumes (`plates`, `lithosphere`, `sparse_quad_patch`, `eustasy`, `stats`, `geodesic`,
`layout_lattice`, `faults`, `continent_layout`, `magma_transport`, `erosion`, `cross_section`,
`render_image` scale/export), and Rust calls that take `planet_radius_km` (glacier march,
`eustasy.rs`). The angular grid spacing (`elevation_lines.TARGET_LINE_SPACING_RAD`) stays
fixed so a world of any radius has the same node count at a given `node_density`; physical
cell width becomes `line_spacing_rad · radius_m`. Physical-distance constants (e.g. craton
core radius, fault spacing, neighbour search radii, `CASCADE_MAX_REACH_KM`) stay in km and
convert to radians using the world's radius through `planet.angular_distance(world, km)`
rather than the import-time Earth conversion; `REFERENCE_SPACING_KM` is recomputed from the
world radius. A larger planet therefore has coarser physical cells at fixed node density;
the user can raise `node_density` to refine it, and G7 includes a node-density sensitivity
run. Sampling scales that exist to keep a fixed angular footprint (notably
`climate_wind.relief_ring_km = 500 km`) are defined as fixed angular fractions of the
circumference (`relief_ring_rad`) so a large planet does not shrink the sampling ring below
one HEALPix pixel.

**Interior geometry.** Reference slab/CMB depths (`slabs.Z_660_M`, `slabs.Z_1700_M`,
`slabs.Z_CMB_M` and the frontend cutaway depths) scale proportionally to `R/R⊕` so they
always fit inside the planet, and `MantleCrossSection.tsx` uses the scaled depths. Range is
`0.4–2.5 R⊕`; the smallest world has scaled CMB depth `0.4 × 2890 = 1156 km < 2548 km`.
**Caches.** Every HEALPix/LRU geometry that stores metre offsets, areas or sampling rings
must include radius in its cache key (`healpix_grid.build`, `healpix_faces`,
`fluid_dynamics_healpix`, `climate_wind.cached_wind_grid`/`build_wind_geometry`,
`climate_moisture.build_moisture_geometry`, `lfpm`, `lfpm_transport`, `lfpm_reference`);
G6 interleaves 1R/2R/1R worlds at identical density and verifies repeatability.

**Gravity.** Add `planet.gravity_m_s2(world)` and thread it into the existing explicit `g`
terms rather than inventing new empirical laws:

- plate driving/buoyancy: `torque.column_buoyancy_pa`, `torque.ridge_push_force_vectors_n`,
  `torque.slab_drag_torque`, `torque._column_pressure_integral`,
  `slab_seeding.seed_initial_slabs`, `contact_fronts._SideTally.add`, `quasistatic`,
  `range_tectonics` flexural response, `range_glacier` and Rust `climate.rs`/`range.rs`/
  `range_glacier.rs`/`ice_step.rs` gravity constants;
- lithostatic load and ice: `lithosphere.ice_load_pa`, `ice_sheet`'s basal yield scale
  `yield_stress_pa / (RHO_ICE * g)`;
- mountain strength: `shortening.acceptance_factor`'s relief pushback
  `CASCADE_RELIEF_PUSHBACK * rho_c * g * relief_m`, and `rheology`'s closing-rate/velocity
  conversions use the world's radius/gravity;
- strength caps: `lithosphere.MAX_CRUSTAL_THICKNESS_M` and
  `MAX_MANTLE_LITHOSPHERE_THICKNESS_M` scale by `clip(g_earth / g, 0.5, 2.0)` (higher
  gravity -> thinner maximum crust -> lower Airy mountains; lower gravity -> thicker cap ->
  taller mountains). The elevation bound follows the Airy output of the scaled column
  (`MAX_ELEVATION_M` is only a numeric clip, not the mechanism), and `MIN_ELEVATION_M` stays
  fixed at `-11000 m` so high-gravity abyssal plains and trenches are not artificially
  clipped. Scaling the crustal cap has delamination/conservation implications that must be
  audited in the MVS-2 implementation issue.
- implied bulk density is reported; `0.4 R⊕ / 3 g` and `2.5 R⊕ / 0.2 g` are accepted but
  flagged with a density warning rather than silently rejected.

**MVS-2 response.** Fixed-hypsometry liquid volume scales as `R²` at fixed metre elevations
(not `R³`); areas scale as `R²`; angular-to-km scales linearly with `R`; gravity terms scale
linearly in fixed-stress unit tests; coupled multi-Myr collision runs check the upper tail
of the relief distribution because `g` can partly cancel dynamically between driving and
relief pushback. Defaults (`g = 9.81`, `R = 6371 km`) are bit-identical to today.

**Uncertainty.** Crust/mantle density, heat flow and rock strength remain Earth-like; the
model does not simulate planet formation or differentiation. Erosion coefficients calibrated
at Earth `g` are not rescaled in MVS-2; gravity's effect on mass-wasting/seismic erosion is a
refinement target.

### 2. (b) Atmosphere and greenhouse (MVS-1)

**One radiative helper.** Add `planet.radiative_factor(world, spectral_gain=1.0)`:

```
F_rad = clip((solar_multiplier * spectral_gain)**0.25
             * ((1 + greenhouse_optical_depth) / (1 + GREENHOUSE_OPTICAL_DEPTH_EARTH))**0.25,
             RADIATIVE_FACTOR_MIN, RADIATIVE_FACTOR_MAX)
```

with `GREENHOUSE_OPTICAL_DEPTH_EARTH = 0.62` (effective grey optical depth), and
`RADIATIVE_FACTOR_MIN = 0.35`, `RADIATIVE_FACTOR_MAX = 1.6`. At all defaults (`s = 1`,
`τ = 0.62`, `spectral_gain = 1`) `F_rad` short-circuits to exactly `1.0` and returns the
existing calibrated temperature unchanged. Otherwise the **sea-level** baseline is converted
to Kelvin, multiplied by `F_rad`, and converted back; lapse-rate cooling is subtracted
**after** the radiative scaling (so the lapse rate is not spuriously scaled):

```
T_sea_K = (T_earth_calibrated_C + 273.15) * F_rad
T_surface_C = T_sea_K - 273.15 - lapse_rate(g) * max(elevation_m, 0) / 1000
```

All consumers use this one helper: `climate.compute_land_temperature`,
`climate.compute_ocean_temperature_baseline`, `climate_wind._compute_thermal_anomalies`,
`coupled_climate` (which currently inlines its own land-temperature formula and must be
routed through the helper), and `sea_ice` baselines. `compute_insolation_w_m2` remains the
linear physical flux diagnostic `S0 * solar_multiplier`; `compute_heating_index` remains the
normalised Earth heating index used to build the calibrated baseline. The `τ = 0` world is
therefore an intentionally cold, largely frozen reference (about `0.886 ×` the Earth Kelvin
baseline) rather than a small perturbation; G2 checks ice/biome sanity at both ends of `τ`.

**Surface pressure (bounded heat-capacity channel).** `atmosphere_pressure_bar` is stored and
live-editable, but MVS does **not** rescale wind pressure gradients, air density in the
wind solver, or the saturated vapour column by pressure. Instead it scales seasonal
temperature amplitude through a bounded atmospheric heat-capacity factor:

```
pressure_factor(P) = clip((P / 1.01325)**(-PRESSURE_SEASONAL_DAMPING_EXPONENT), 0.5, 2.0)
```

with `PRESSURE_SEASONAL_DAMPING_EXPONENT = 0.15` (design choice): a thicker atmosphere
damps seasonal swings, a thinner atmosphere amplifies them. The factor multiplies the land
and ocean seasonal amplitudes in `biomes.seasonal_temp_amplitude` and
`climate_wind._compute_thermal_anomalies`, short-circuiting to exactly `1.0` at default
pressure. Pressure does not change mean temperature in MVS. The UI shows the boiling point
at the chosen pressure and warns when sea-level temperature exceeds it (or when pressure is
below the water triple point, though the supported floor is 0.05 bar > 0.006 bar).

**Thermodynamic guard.** `lfpm.saturation_column` currently divides by
`101325 - 0.378 * e_sat`, which becomes singular/negative above about 128.4 °C. Replace it
with the ideal-gas saturated vapour column `e_sat(T) / (R_v T) * mixing_depth_m`, which has
no dry-air-pressure denominator, and cap `e_sat` at `0.9 * surface_pressure_pa` (or a
documented ceiling) so saturation, evaporation and precipitation remain finite and
nonnegative across the supported composed ranges. `coupled_climate`'s vapour-to-specific-
humidity conversion uses the same air-density convention as `climate_moisture`; the RFC no
longer claims pressure increases moisture column mass. A single shared helper is used for
every temperature/evaporation consumer so there is no second bypass path.

**Bounds and model boundary.** Supported ranges are `τ ∈ [0, 2]`, pressure `[0.05, 10]` bar
and `solar_multiplier ∈ [0.25, 2.0]`; `F_rad` is clamped to `[0.35, 1.6]` so composed
radiative extremes are bounded. The model has no composition, clouds, UV/IR radiative
transfer or runaway-greenhouse physics; the UI labels the control "Greenhouse effect
(effective grey optical depth)" and the pressure control as a heat-capacity/seasonal-damping
proxy, not CO₂ concentration. A composition/CO₂ control is a refinement target. (Since #1287
the control is labelled "Surface pressure", shown in bar, and its help text names the seasonal, wind
and moisture effects.)

**Follow-up design ([#1287](https://github.com/adubey/mantle-bloom/issues/1287), amended
2026-12-26): hydrostatic wind forcing and moist thermodynamics.** This replaces the MVS
statements above that pressure does not reach wind forcing, air density or the saturated
vapour column. The text above stays as the record of what MVS shipped.

Controls and forcing metadata stay in bar: `p_bar` is
`planet.effective_atmosphere(world).pressure_bar` (so composition mode counts its CO₂
partial pressure). **Every equation below uses pascals**, `p = 100000 × p_bar`, with exact
Earth taken as the literal `101325 Pa`. Gravity `g` is `planet.gravity_m_s2(world)`. The
atmosphere is a dry ideal gas in hydrostatic balance at one uniform reference temperature
`T_r = p⊕ / (R_d ρ⊕) ≈ 294.156 K`, chosen so that Earth keeps the solvers' `ρ⊕ = 1.2 kg/m³`
(`p⊕ = 101325 Pa`, `R_d = 287.05 J/(kg K)`):

```
rho = p / (R_d T_r)                     air density, kg/m³
H   = R_d T_r / g                       scale height, m;  p(z) = p exp(-z/H)
M   = (p / g) (1 - exp(-D / H))         active moisture-column air mass, kg/m²
D   = -H⊕ ln(1 - h_mix / H⊕)            h_mix = 4059.9 m, H⊕ = 8607.29 m
```

`D ≈ 5492 m` is a calibration: the geometric depth whose Earth air mass is the calibrated
`1.2 × 4059.9 = 4871.88 kg/m²` column. The column is bounded by the whole atmosphere `p/g`.

*Wind.* The W1 belts and thermal anomalies are read as fractional pressure perturbations.
With `s_p = p/p⊕` and `s_g = g/g⊕` the pressure field is
`s_p (101300 + Δp_belts - s_g k ΔT)` (`k` = 70 Pa/K, about a 1.75 km Earth layer) and the
balance divides its gradient by `rho`. Two consequences follow and are intended: doubling
density under a fixed absolute gradient halves the acceleration, but at fixed gravity and
temperature pattern `s_p` and `rho` cancel, so pressure alone does not speed up or slow the
wind. Gravity changes the thermal term, and seasonal damping changes the temperature
pattern.

*Saturation.* `e = min(e_s, 0.9 p)`, `q_s = 0.622 e / (p - 0.378 e)`, `W_s = M q_s`, with the
same Magnus fit and cold mask as before. The cloud-saturation closure is floored at
`1e-12 kg/m²` off Earth so that it stays positive; on Earth only exact zeros are replaced.

*Evaporation.* The bulk law `E = f_w C_E rho U max(q_s - q, 0)` gives the column rate
`f_w C_E rho U / M`; the 0.425 / 0.575 layer split is unchanged. `rho / M` depends on gravity
only, so pressure cancels here too.

Expected values at 15 °C and Earth gravity (equations, not simulation results):

| Pressure | Seasonal factor | Saturated humidity (g/kg) | Saturated column (kg/m²) |
|---:|---:|---:|---:|
| 0.05 bar | 1.5704 | 242.992 | 58.417 |
| 1.01325 bar | 1.0000 | 10.515 | 51.226 |
| 2 bar | 0.9030 | 5.310 | 51.065 |
| 10 bar | 0.7093 | 1.059 | 50.934 |

The saturated *column* barely moves in the dilute regime: saturation vapour pressure depends
on temperature, and the gain in air mass cancels the fall in specific humidity. A thick
atmosphere does not hold proportionally more water vapour.

*Kept as they are, by choice.*
- **Seasonal damping** (`pressure_factor`) stays. An air-only heat-capacity replacement would
  ignore ocean mixed-layer storage and damp the thick, low-gravity corner about 19-fold.
- **Weathering** was calibrated against the vapour column. It reads
  `clip((q / 12.3 g/kg) × (M / M⊕), 0, 1)`, so a change of units alone cannot change
  erosion.
- **Ocean stress** keeps its own reference air density, and surface Ekman drift stays
  proportional to wind speed.
- **Orographic blocking** keeps its fixed buoyancy frequency, although an isothermal
  atmosphere's rises with gravity, so blocking is understated at high gravity and
  overstated at low.

*Compatibility.* Exact Earth pressure and gravity take the original arithmetic, bit for bit.
That includes the seven-step drag solve, whose residual can reach about `1e-10` under
unusual forcing such as no ocean spectral gain; off Earth the solve continues to `1e-12`.
New climate solves write forcing convention 4, which records pressure and gravity; a
humidity warm start is reused only when both match, and a retained non-Earth cache from an
older convention is rebuilt once on load.

### 3. (c) Water amount (MVS-1)

Add `World.water_inventory_multiplier = 1.0` and
`World.reference_water_volume_m3: float | None = None`. At generation,
`finish_generation` snapshots the legacy baseline volume
(`eustasy.water_volume_for_sea_level(world, 0.0) + trapped_water_volume_m3(world)` with the
world radius), stores it in `reference_water_volume_m3`, sets
`ocean_water_volume_m3 = multiplier × reference`, and **immediately calls
`eustasy.update_sea_level(world)` before** `initial_terrain.initialize_river_channels` and
the baseline stats snapshot, so a dry or ocean-rich generated world starts at its solved
sea level. At default 1.0 this is exactly the current `initialize_water_budget` result
(bit-identical).

**Dry worlds and trapped stores.** The water budget is the single owner
(`World.ocean_water_volume_m3`); no new water source/sink is introduced. `eustasy` must treat
`ocean_water_volume_m3 <= 0` as an explicit dry state: `sea_level_m = min(elevations) - 1.0`
so the inclusive `elevation <= sea_level_m` test marks no node ocean, and climate/hydrology
use an explicit empty-ocean mask (no evaporation/precipitation crash; verify zero-evaporation
LFPM path). `update_sea_level` continues to floor the liquid solve at zero but the live
control rejects a requested total budget below the current `trapped_water_volume_m3` with
HTTP 400; generation (trapped stores empty) permits `multiplier = 0`. Changing the budget
invalidates wet masks and the climate/hillshade caches so the next render/step sees the new
ocean mask. The controls/readout reports **liquid ocean volume** and **trapped water**
separately as well as total.

**Old saves.** On load of a save without `reference_water_volume_m3`, backfill it from the
saved total budget so `multiplier = 1.0` preserves the loaded state; document that an old
save's multiplier reference is its load-time budget rather than a generation-time baseline
(new saves keep the generation baseline). Guard a zero/absent reference against division by
zero in the UI/readout. The Earth-ocean equivalent uses `1.3324 × 10^18 m³`
[[Charette & Smith, 2010]](#ref-charette2010) as a labelled diagnostic only; the model's
own baseline is **not** Earth's ocean volume and the UI calls the control "Water (× world
baseline)" with the Earth-ocean equivalent shown separately.

### 4. (d) Sunlight colour and amount (MVS-1)

**Amount.** Keep `World.solar_multiplier` semantics but use fourth-root radiative scaling in
the shared helper (§2), widen the UI range from 0.5–1.5× to `0.25–2.0×`, and add it to the
generation defaults so a world can be born with different sunlight. Default 1.0 is unchanged.

**Colour.** Add `World.star_temperature_k = 5772.0` (Sun effective temperature). A new
`planet.star_spectrum(star_temperature_k)` integrates the Planck blackbody function over the
**full spectrum**, split at 700 nm (`short`: UV + visible `< 700 nm`; `long`: NIR + IR
`>= 700 nm`) so the two fractions sum to 1 over all wavelengths (no unstated out-of-band
loss at 2500 K or 15000 K). Relative to the Sun at 5772 K it returns:

- an sRGB swatch for the UI (red for 2500–3500 K, white near 5772 K, blue-white for
  10 000+ K);
- one **global** `spectral_gain` (clamped to `[0.75, 1.25]`, exactly 1.0 at 5772 K) from a
  single absorbed-fraction model `(short_absorb = 0.70, long_absorb = 0.55)`; this is a
  design choice, not a literature finding, and is applied to **all** surface temperature
  baselines through the shared radiative helper so land and sea-ice do not move in opposite
  directions;
- one `ice_contrast` (clamped to `[0.75, 1.25]`, exactly 1.0 at 5772 K) from
  `(short_absorb = 0.15, long_absorb = 0.45)` for snow/ice spectral contrast
  [[Wiscombe & Warren, 1980]](#ref-wiscombe1980); it is >1 for cooler stars and <1 for
  hotter stars and is applied consistently to **all** ice surfaces — `sea_ice.annual_balance`,
  lake ice and glacier/ice-sheet melt in `hydrology`/`ice_sheet` — never to bare land
  temperature. `sea_ice.climate_grid_balance` uses the same global baseline gain for both
  `ocean_temperature_c` and `ocean_baseline_c` so the anomaly is not partially cancelled.

The directional statements above are consequences of the chosen absorbed fractions and are
labelled as such; the M-dwarf ice-albedo motivation follows [[Shields et al.,
2013]](#ref-shields2013). All gains are exactly 1.0 at 5772 K via a short-circuit. The map
palette is not tinted (biome/elevation legends stay readable); the star swatch is shown in
the Planet panel and Stats. Full wavelength-dependent radiative transfer is out of scope.

### 5. (e) Obliquity wobble (MVS-1)

Add `World.obliquity_wobble_deg = 0.0` and
`World.obliquity_wobble_period_years = 41000.0` (Earth-year clock, independent of
`year_length_earth_years`), plus `World.last_step_years: float = 0.0` (persisted plain
scalar). Define one forcing function of the persisted state:

```
tilt(t) = clip(axial_tilt_deg + obliquity_wobble_deg * sin(2π t / period), 0, 90)
```

`planet.effective_axial_tilt_deg(world, elapsed_years=None, last_step_years=None)` returns:

- if `obliquity_wobble_deg == 0`: exactly `world.axial_tilt_deg`;
- if `last_step_years <= 0`: `tilt(elapsed_years)` (fresh world / no step yet);
- otherwise the weighted mean of `tilt` over `[elapsed - last_step, elapsed]` using
  **complete-period splitting**: `q = floor(dt / P)`, `r = dt - q·P`; integrate one full
  cycle with 16 fixed midpoint nodes weighted by `q`, plus `max(1, ceil(8·r / P))` midpoint
  nodes over the residual. This is well-defined for every `dt > 0`, including
  `P/4 ≤ dt < P`, and does not alias when `dt` spans an integer number of cycles (8 equal
  samples across 8 periods would otherwise all hit the same phase).

This single scalar effective tilt is used by **all** tilt-dependent consumers:
`climate.compute_climate` insolation, `climate_wind.solstice_declinations` and thermal
anomalies, `biomes.seasonal_temp_amplitude`/Köppen/`_seasonal_extremes`, `sea_ice`, erosion's
seasonal amplitude, `_render_rust`, `geodesic`, `initial_terrain` and render caches. The
same function is used by controls edits, renders and load (using persisted
`last_step_years`), so displayed climate matches stepped climate and save→load is
idempotent; `step_world_progress` sets `last_step_years` before computing climate. At Myr
steps the wobble collapses to its mean tilt; a render before any step uses instantaneous
tilt. Precession and eccentricity are not modelled; the UI calls this control "Obliquity
wobble" with an Earth-like preset (1.2° amplitude from [[Laskar et al.,
2004]](#ref-laskar2004), 41 kyr period; moon stabilisation citation [[Laskar et al.,
1993]](#ref-laskar1993)).

### 6. (f) Moons and tides (MVS-1)

Add `World.moon_count = 1` (0–4) and `World.moon_size_earth_moons = 1.0` (0–2 radius
relative to Moon). Define `planet.tidal_index(world) = moon_count *
moon_size_earth_moons**3`, normalised so Earth's single Moon is 1.0 (same-density mass scales
as radius cubed; each moon is assumed at the Earth–Moon separation and tidal potentials add
linearly [[Murray & Dermott, 1999]](#ref-murray1999)). The supported range is `T ∈ [0, 32]`.

**Primary MVS channel: coastal wave erosion only.** Scale only the wave-attack term
`COASTAL_EROSION_WAVE_RATE_M_PER_MYR` in `coastal_erosion_amount` by

```
tidal_erosion_factor(T) = clip(1 + TIDAL_EROSION_GAIN * (log1p(T) / log1p(1) - 1), 0.25, 4.0)
```

with `TIDAL_EROSION_GAIN = 0.5`. At Earth `T = 1` the factor is exactly 1.0; at `T = 0` it
is 0.5; at `T = 2, 4, 8, 32` it is about 1.36, 1.66, 2.08, 3.02 — strictly monotonic and
below the 4.0 clip across the whole supported range (no saturation inside the UI range).
Frost shattering (`COASTAL_FROST_MAX_RATE_M_PER_MYR`) is **not** scaled by lunar tides. The
`mixing_noise` array in `climate.compute_climate` stays exactly `0.5` at every `T`; the
wake-rotation seam is not used for tidal mixing (it is a signed current-turn noise field,
not a diapycnal mixing amplitude). The tidal index is exposed as a diagnostic in
`/controls`/Stats. MVS does not claim an ocean-mixing effect.

**Refinement:** a conservative diapycnal mixing operator in the ocean solver with a tracer
variance-decay gate (no preferred current rotation), tidal range and moon-distance controls,
and optional moon stabilisation of obliquity. MVS leaves wobble independent because the user
can set both controls explicitly, and documents that moons do not orbit or collide.

_Follow-up (#1288):_ the mixing operator now exists for tidal forcing above Earth's
([docs](../docs/simulation-model/oceans.md#tidal-mixing)). This section records the MVS decision.

### 7. (g) Day length (MVS-1)

Add `World.day_length_hours = 23.9345` (sidereal) and
`planet.angular_velocity_rad_s(world, solver)` = `2π / (day_length_hours * 3600)`. Because
the existing constants differ (`7.2921e-5` in wind, `7.292e-5` in `fluid_dynamics`), the
helper takes the solver name and **short-circuits at the exact Earth default** to each
site's legacy constant (`7.2921e-5` for `"wind"`, `7.292e-5` for `"fluid"`), preserving
bit-identical Earth parity; non-default values use the computed `Ω`. Thread it into:

- `climate_wind.compute_seasonal_winds` → `_compute_thermal_anomalies` and
  `_solve_seasonal_winds_numpy`'s `f = 2·Ω·z` (replacing `_CORIOLIS_OMEGA_RAD_S`);
- the Rust kernel `backend/rust/src/climate_wind.rs`'s `solve_seasonal_winds_rs`: replace
  the `CORIOLIS_OMEGA_RAD_S` const with an `omega_rad_s` parameter passed through
  `_climate_rust.solve_seasonal_winds`; update `healpix_wind_probe.rs`'s literal; default
  call value remains each site's Earth constant so kernel parity is exact;
- `fluid_dynamics.coriolis_parameter` (take `omega_rad_s`/world; default Earth) and
  `atmosphere_cfd_solver.coriolis_parameter`/`_rust_atmosphere_context` where the CFD path is
  still reachable.

**Circulation pattern.** `_zonal_surface_pressure` currently prescribes the ITCZ,
subtropical high at 30°, subpolar low at 60° and polar high at 88° at fixed latitudes, so Ω
alone would only change Ekman deflection/speed. Add a bounded belt-latitude scaling based on
the Hadley-edge dependence on rotation (`Ω·R`; [[Held & Hou, 1980]](#ref-heldhou1980),
[[Kaspi & Showman, 2015]](#ref-kaspishowman2015)), normalised so Earth gives exactly
30°/60° and short-circuited at the Earth default:

```
rotation_scale = (Ω * R) / (Ω⊕ * R⊕)
subtropical_lat = clip(30° * rotation_scale**(-1), 15°, 60°)
subpolar_lat    = clip(60° * rotation_scale**(-1), 35°, 80°)
```

The scaling is an explicit bounded empirical proxy, not a full Hadley-cell solve; slower
rotators move the belts poleward and faster rotators equatorward. `CORIOLIS_DEFLECTION_DEG`
in `_ekman_current` stays the calibrated Earth value in MVS (documented gap), and the
diurnal cycle is still averaged out. The supported range is `4–240 h`; configurations with
`Ω²R > g` (rotational breakup, impossible for Earth at 4 h but possible in MVS-2) are
accepted only with a validity warning and are excluded from gate pass criteria. UI label:
"Rotation period (sidereal)" with the equivalent solar day near Earth.

### 8. (h) Year length (MVS-1)

Add `World.year_length_earth_years = 1.0` (displayed as `year_length_earth_years * 365.25`
Earth days). Replace the earlier unbounded `sqrt(P)` with a **saturating single-pole thermal
response**:

```
R(P, tau) = sqrt((1 + tau²) / (1 + (tau / P)²))
```

`R(1, tau) = 1` exactly, `R ~ P` for short years, and `R` saturates at `sqrt(1 + tau²)`
for long years. Use separate design-choice thermal time constants
`YEAR_TAU_LAND_YEARS = 0.05` (~18 days; land is already near radiative equilibrium at Earth)
and `YEAR_TAU_OCEAN_YEARS = 0.5` (~6 months; ocean mixed layer responds more to orbital
period). Apply `year_factor_land = R(P, tau_land)` and `year_factor_ocean = R(P, tau_ocean)`
separately:

- `biomes.seasonal_temp_amplitude` and its Köppen/glacier consumers use the land factor;
- `climate_wind._compute_thermal_anomalies` applies the land factor to
  `land_seasonal_amp_c` and the ocean factor to `ocean_seasonal_amp_c`;
- `climate_moisture`'s seasonal thermal offset `8.0 * sin(dec) * z` is multiplied by the
  ocean factor;
- `sea_ice` seasonal amplitude uses the ocean factor.

The model's degree-day averages (`hydrology_seasonal`) and `sea_ice.annual_balance` day
counts remain **Earth-year normalized** in MVS (365.25 Earth days per Earth year); scaling
per-orbit degree-day integrals with orbital period is deferred and stated explicitly. No
temperature can fall below 0 K because the saturating factors are bounded (`R <= 1.118` for
the ocean, `1.001` for land). At default `P = 1.0` both factors short-circuit to exactly
1.0. The model's annual-mean temperature at fixed `solar_multiplier` is unchanged by
orbital period on a circular orbit; the UI/docs state this explicitly so users do not expect
a longer year to change mean insolation. Refinement: pass `season_length_seconds` into the
moisture/wind thermal-response terms and add eccentricity/precession later.

**Follow-up implemented in [#1290](https://github.com/adubey/mantle-bloom/issues/1290):**
- `sea_ice.annual_balance` (Python and Rust) now scales per-orbit degree-days and basal loss by
  `year_length_earth_years` (Stefan growth ∝ √P, surface and bottom loss ∝ P); glacier and
  lake-ice rates remain on the Earth-year clock.
- Fixed-perihelion orbital eccentricity (`eccentricity ∈ [0, 0.2]`,
  `perihelion_longitude_deg ∈ [0, 360°]`, Earth `0.0167, 282.9°`) multiplies annual-mean
  `solar_multiplier` (semi-major-axis flux) by `1/sqrt(1−e²)` and adds the direct annual
  eccentric seasonal harmonic via `insolation.tilt_cycle_table` and a global-envelope cap.
- Known limits: omitted Keplerian timing term (`~H2/(2Q̄)`), precipitation seasonality remains
  tilt-only, solstice wind/moisture snapshots stay circular, and the precession cycle
  (`precession_period_years`) is deferred after failing the melt-quadrature gate.

### 9. MVS staging and fallback ladder

MVS-1 is controls (b)–(h) with all Earth defaults bit-identical; MVS-2 is (a) radius and
gravity with its own gates. If a primary channel fails its gate or proves unstable, step
down only as written here (owner approval via [`edit-rfc`](../.agents/skills/edit-rfc/SKILL.md)
is required for any other criterion/design change):

| Parameter | Primary MVS channel | Pre-authorized fallback rung | Trigger |
|---|---|---|---|
| Atmosphere pressure | Bounded heat-capacity seasonal damping + boiling/validity warning | If the damping channel fails G2/G3, ship pressure as a stored/diagnostic control with no climate effect until a heat-transport model exists | G2 pressure test or G3 stability failure |
| Greenhouse/star/sun | One shared radiative helper (fourth-root flux + grey optical depth + full-spectrum global/ice gains), saturation guard, bounded ranges | If the thermodynamic guard or composed-extremes gate fails, narrow `solar_multiplier`/`τ` ranges and/or clamp the radiative factor; keep star colour as RGB + global gain only if ice contrast destabilises | G2 joint-extremes or G3 failure |
| Water | Multiplier on reference budget with trapped-water rejection and explicit dry state | If a dry generated world breaks a downstream hydrology/erosion path, fix the path before raising the UI floor; live reduction below trapped water stays rejected | G3 dry-world failure |
| Wobble | Complete-period-split quadrature on persisted `(elapsed_years, last_step_years)`, single effective tilt for all consumers | If the step/render gate fails, restrict the supported period/step regime in the UI and document aliasing; do not silently average only heating | G2/G3 step-size or render-consistency failure |
| Moons | Coastal **wave** erosion factor from tidal index + diagnostic; wake-rotation seam untouched | If wave-erosion response is too weak/noisy, keep the tidal-index diagnostic only (no claimed climate effect) | G2 monotonicity or G3 failure |
| Day length | Per-solver exact-default Ω + bounded belt-latitude scaling (Hadley-edge proxy) | If belt scaling fails Earth calibration or the Hadley-edge gate, relabel MVS day length as "wind deflection only" and keep the legacy fixed belts (under falsification) | G2 circulation-pattern or G0 parity failure |
| Year length | Single-pole saturating response with separate land/ocean τ | If ocean/moisture coupling destabilises the climate, apply the land factor only and keep the ocean factor at 1 | G2/G3 stability failure |
| Size/gravity (MVS-2) | World-aware radius through all geometry/areas/volumes/caches/Rust/frontend + gravity in existing `g` terms, scaled thickness caps and scaled interior depths | Stage radius geometry first, then gravity; if radius threading misses parity/runtime, defer remaining subsystems behind a follow-up issue and keep radius creation-only disabled until complete | G6/G7 failure |

### 10. Knobs, calibration and sensitivity

| Knob | Starting value | Source | Tuning / sensitivity plan |
|---|---|---|---|
| `GREENHOUSE_OPTICAL_DEPTH_EARTH` | `0.62` (effective grey optical depth) | Grey-atmosphere reference `T_s/T_eff = (1+τ)^(1/4)`; two-stream `τ_eff = τ_lw/2` | Fixed so default factor is 1; sensitivity over `τ` 0–2 is the gate test. |
| `RADIATIVE_FACTOR_MIN`/`MAX` | `0.35`/`1.6` | Design bounds on composed flux/greenhouse/star factor | Sensitivity at joint extremes; must keep saturation guard finite. |
| `STAR_SHORT_ABSORB`/`STAR_LONG_ABSORB` (global) | `0.70`/`0.55` | Design choice (not literature-constrained) | Sensitivity on `smoke`; directional consequences documented, not claimed as findings. |
| `ICE_SHORT_ABSORB`/`ICE_LONG_ABSORB` | `0.15`/`0.45` | Snow spectral contrast [[Wiscombe & Warren, 1980]](#ref-wiscombe1980); M-dwarf framing [[Shields et al., 2013]](#ref-shields2013) | Sensitivity on `smoke`; applied to all ice surfaces, not bare land. |
| `PRESSURE_SEASONAL_DAMPING_EXPONENT` | `0.15` | Design choice for bounded heat-capacity damping | Sensitivity at 0.05/1/10 bar; fallback to diagnostic-only if unstable. |
| `DRY_AIR_GAS_CONSTANT_J_KG_K` (#1287) | `287.05 J/(kg K)` | Dry-air gas constant [[MIT, 2011]](#ref-mit2011) | Physical constant; not tuned. |
| `EARTH_AIR_DENSITY_KG_M3` → `T_r` (#1287) | `1.2 kg/m³` → `294.156 K` | The wind and moisture solvers' calibrated density | Fixed by parity. A warmer or cooler `T_r` rescales `rho` and `H` together; the analytic checks are the gate. |
| `M⊕ = 1.2 × hmix_m` → `D` (#1287) | `4871.88 kg/m²` → `5492 m` | Calibrated moisture mixing depth (#1324) | Follows `hmix_m`, which must lie in `(0, H⊕)` (Earth-only diagnostic calls keep any positive depth); `D` itself may exceed `H⊕`. Sensitivity of `M` to gravity 0.2–3 g in the column tests. |
| `thermal_pressure_pa_per_k` (#1287 reading) | `70 Pa/K`, an effective 1.75 km layer | Accepted wind calibration (RFC 0022) | Scales with `p g`; not retuned. |
| Saturation ceiling (#1287) | `0.9 p` | Numerical bound short of a pure-steam column | Hot-corner closure and ledger gates. |
| Cloud-saturation floor (#1287) | `1e-12 kg/m²` off Earth, and for zeros on Earth | Keeps the native closure's divisor positive | Far below Earth polar values; cold-corner gate. |
| `TIDAL_EROSION_GAIN` | `0.5` | Design choice (log1p-bounded wave-erosion proxy) | Sensitivity at `T = 0, 1, 4, 8, 32`; report coastal wave erosion volume; tune on `smoke`, verify `eval20`. |
| `YEAR_TAU_LAND_YEARS` / `YEAR_TAU_OCEAN_YEARS` | `0.05` / `0.5` | Thermal-inertia design choice informed by [[Guendelman & Kaspi, 2019]](#ref-guendelman2019) | Sensitivity `P = 0.1–20` on `smoke`; keep saturating shape. |
| `OBLIQUITY_WOBBLE_PERIOD_DEFAULT_YEARS` | `41000` | Earth obliquity cycle [[Laskar et al., 2004]](#ref-laskar2004) | Default amplitude 0 preserves parity; Earth-like preset uses 1.2° [[Laskar et al., 2004]](#ref-laskar2004). |
| `EARTH_OCEAN_VOLUME_M3` | `1.3324e18` m³ | [[Charette & Smith, 2010]](#ref-charette2010) | Diagnostic display conversion only; baseline is the world's own budget. |
| `EARTH_MOON_RADIUS_RATIO` | `1.0` | Earth's Moon | Normalisation for tidal index. |
| `CRUST_CAP_GRAVITY_RANGE` | `clip(g_earth/g, 0.5, 2.0)` | Strength scaling [[Scheuer, 1981]](#ref-scheuer1981), [[Melosh, 2011]](#ref-melosh2011) | MVS-2 sensitivity; audit delamination/conservation. |
| Day/year/radius/gravity defaults | `23.9345 h` sidereal, `1.0 yr`, `6371 km`, `9.81 m/s²` | Earth values | Parity baseline; no tuning. |

Development/tuning seeds: shared `smoke` / `eval20` cohorts via the new `bin/debug/` scripts.
Held-out acceptance seeds (`heldout`) are scored once at acceptance and not used for
tuning. Every numeric claim in a gate report is tied to a script, seed set, step size and
metric in the PR/issue record. Before any percentage threshold is applied, the control
configuration is run twice on `eval20` to measure the replicate/seed spread; the threshold
must be at least 3× that spread (and the report states the floor). Runtime thresholds use
the median of 5 runs with the IQR reported and require the threshold to exceed 3× the
relative IQR (or 1%, whichever is larger).

### 11. Timestep robustness, conservation and ownership

- **Wobble** is a forcing phase, not a state variable: the forcing is a weighted average of
  `tilt` over the step interval using complete-period splitting and the persisted
  `(elapsed_years, last_step_years)` state (§5). The same effective tilt feeds all
  tilt-dependent consumers, renders and controls edits; a Myr step collapses to the mean
  tilt; save→load is idempotent. Gates use 10 kyr vs 50 kyr and 8 vs 8.25 cycles against a
  fine-phase reference, with and without intervening renders.
- **Radiative/atmosphere/star/day/year/gravity** controls are algebraic per-step scaling of
  existing fields; none adds a time-stepped rate nonlinear in a changing quantity. Existing
  step-size invariance tests continue to apply.
- **Atmospheric mass (#1287):** uniform column mass cancels from the projected horizontal and
  vertical exchange rates, so the moisture ledger is conserved as before at any pressure or gravity.
- **Water** has one owner, `World.ocean_water_volume_m3`; the multiplier and sea-level
  slider both set that same conserved volume through `eustasy`. No new water source/sink is
  introduced. A dry world's zero budget is handled by the explicit dry-state mask; live
  edits below trapped water are rejected; generation sets the budget and solves sea level
  before rivers/stats; cache invalidation is explicit.
- **Radius/gravity** conversions live in one module (`planet.py`) and use physical units;
  cell-area weights remain `Plate.accounting_areas_m2`, so mass/volume conservation is
  unchanged at Earth defaults and scales consistently for other radii. Fixed-elevation
  liquid volume scales `R²`; interior depths scale proportionally; gravity terms preserve
  existing ledger ownership (torque forces, shortening pushback, ice yield are not new
  reservoirs). Crust-cap scaling is audited against delamination/conservation ledgers.
- **No random events** are keyed by the new parameters; existing RNG streams are untouched
  at defaults. `mixing_noise` stays exactly 0.5 at all tidal indices; the tidal channel is
  deterministic wave erosion only.

### 12. Runtime and save compatibility

- **Runtime:** defaults add only scalar lookups/helpers and short-circuits; no new grid or
  sparse solve. The only per-call additions are a few array multiplies in
  temperature/seasonal/star code and one extra scalar argument in the wind kernel. Budget:
  climate wall time at densities 1 and 4 within 1% (or 3× measured timing IQR) of
  `origin/main` when all controls are at Earth defaults; a non-Earth world with all
  controls active within 1.15× Earth baseline on `eval20` (measured in G4). Wobble complete-
  period quadrature uses a fixed 16-node full-cycle integral plus residual samples on a
  latitude vector, not per grid cell.
- **Climate forcing convention 4 (#1287):** new solves record effective pressure and gravity
  in the forcing snapshot. A humidity warm start needs both to match (an unrecorded one seeds
  only an exact Earth solve), and a retained non-Earth cache from an older convention is
  rebuilt once on load from a cold humidity start, keeping its rain for recycling.
- **Save compatibility:** all new fields are plain scalars on `World` with Earth defaults
  (no `default_factory`), so legacy pickles and v5 saves load with defaults via normal
  attribute fallback. `reference_water_volume_m3` defaults to `None` and is backfilled from
  the loaded total budget so `multiplier = 1` preserves old saves; new saves keep the
  generation baseline. `last_step_years` is a plain scalar default `0.0`. `_backfill_added_fields`
  needs no new mutable entries. New v5 saves carry the scalars in the manifest;
  `test_persistence.py` adds round-trip, old-save default and water-backfill tests.

### 13. Detailed design (provisional touchpoints)

New module:

- `backend/app/planet.py` (new): Earth constants (`EARTH_RADIUS_KM`, `EARTH_GRAVITY_M_S2`,
  `EARTH_DAY_HOURS`, `EARTH_YEAR_DAYS`, `EARTH_SOLAR_TEMP_K`,
  `GREENHOUSE_OPTICAL_DEPTH_EARTH`, `EARTH_OCEAN_VOLUME_M3`), `radius_km`/`radius_m`,
  `gravity_m_s2`, `angular_velocity_rad_s(world, solver)`, `radiative_factor`,
  `spectral_gains`/`star_rgb`, `pressure_factor`, `tidal_index`,
  `tidal_erosion_factor`, `effective_axial_tilt_deg` (complete-period quadrature),
  `year_seasonal_factor(surface)`, `mass_earth`, `bulk_density_earth`,
  `validity_warnings` (boiling/triple point, `Ω²R > g`, density).

New debug scripts (marked new; reports under the tracking issue's `analysis/` directory when
created):

- `bin/debug/planet_parameters_probe.py` (new): G2/G6 per-parameter unit/integration probes.
- `bin/debug/planet_stepped_gate.py` (new): G3/G7 stepped worlds, step-size pairs, joint
  extremes, heldout scoring, ledger checks.
- `bin/debug/planet_radius_gravity_probe.py` (new): G6 radius/gravity scaling, cache
  interleaving, Python/Rust parity.
- `bin/debug/planet_runtime_probe.py` (new): G4/G7 runtime medians.
- Existing `bin/debug/render_ab_maps.py` and `bin/debug/ledger_history.py` for visual and
  ledger diagnostics.

Backend touchpoints (provisional; verify names before editing):

- `world.py`: new `World` scalar fields, `last_step_years`, `generate_world_progress`
  parameters/forwarding, `finish_generation` reference-water snapshot + immediate
  `update_sea_level`, `step_world_progress` sets `last_step_years`.
- `persistence.py` / `npz_save.py`: scalar round-trip and legacy default/water-backfill
  coverage.
- `hydroclimate/eustasy.py`: reference-volume helper, explicit dry state, trapped-water
  guard, cache invalidation, water-budget setter for the multiplier.
- `elevation_lines.py`, `lithosphere.py`, `mantle.py`, `plates.py`, `geometry.py`,
  `geodesic.py`, `faults.py`, `layout_lattice.py`, `continent_layout.py`,
  `magma_transport.py`, `cross_section.py`, `render_image.py`, `stats.py`, `cratons.py`,
  `initial_terrain.py`, `painted_world.py`, `sparse_quad_patch.py`, `torque.py`, `slabs.py`,
  `healpix_grid.py`, `healpix_faces.py`, `hydroclimate/fluid_dynamics_healpix.py`,
  `hydroclimate/lfpm.py`, `hydroclimate/lfpm_transport.py`, `hydroclimate/lfpm_reference.py`,
  `hydroclimate/biomes.py` (`grid_slope`), `hydroclimate/hydrology.py`,
  `hydroclimate/hydrology_routing.py`, `hydroclimate/lakes.py`, `volcanism.py`,
  `plumes.py`, `orogeny.py`, `rift_strength.py`, `thin_shell.py`, `quasistatic.py`,
  `range_tectonics.py`, `range_glacier.py`, `map_overlays.py`,
  `hydroclimate/erosion.py`, `hydroclimate/hydrology_ocean.py`,
  `hydroclimate/_glacier_rust.py`: replace module radius/gravity reads with world-aware
  values (or pass radius/gravity explicitly where no `World` exists); scale interior depths
  and `relief_ring_rad`; include radius in LRU cache keys.
- `torque.py`, `shortening.py`, `rheology.py`, `slab_seeding.py`, `contact_fronts.py`,
  `hydroclimate/ice_sheet.py`: gravity parameter in existing `g` terms and scaled thickness
  caps.
- `hydroclimate/insolation.py`, `climate.py`, `climate_wind.py`, `coupled_climate.py`,
  `climate_moisture.py`, `lfpm.py`, `biomes.py`, `sea_ice.py`, `hydrology_seasonal.py`,
  `hydroclimate/erosion.py`: shared radiative helper, thermodynamic saturation guard,
  pressure seasonal damping, Coriolis omega + belt-latitude scaling, wobble effective tilt,
  year factors, tidal wave erosion, `mixing_noise` unchanged.
- `backend/rust/src/climate_wind.rs`, `climate.rs`, `range.rs`, `range_glacier.rs`,
  `ice_step.rs`, `generation.rs`, `render/mod.rs`, `render/biomes.rs`,
  `healpix_wind_probe.rs` and `hydroclimate/_climate_rust.py`: omega/air-density arguments
  where applicable (MVS: no pressure-density scaling; #1287 adds the air-density argument to
  the wind kernel), radius/gravity constants and defaults
  preserving kernel parity.
- `main.py`: `GenerateRequest` and `ControlsRequest` fields/validation,
  `_apply_controls_locked` (water multiplier/trapped rejection, live climate parameters,
  reject creation-only fields), `_controls_state` (new fields + derived diagnostics +
  validity warnings); `docs/api-reference.md`.
- `frontend/src/api.ts`: `GenerateWorldOptions`, `ControlsState`, `updateControls`
  mappings; `App.tsx`: state, defaults, reset-on-generate, controls push/sync;
  `AdvancedSettingsModal.tsx`: "Planet" section (radius, gravity, water, atmosphere, star,
  wobble, moons, day, year; creation-only note for radius/gravity); `ControlsModal.tsx`:
  new "Planet" tab (live controls with units/tooltips, validity warnings, derived
  readouts); `StatsModal.tsx`/stats if derived diagnostics are shown; `rotation.ts`,
  `crossSectionFrames.ts`, `MantleCrossSection.tsx`: world radius/depths.
- Docs: `docs/simulation-model/making-and-tuning.md`, `docs/architecture.md`,
  `docs/api-reference.md`, `docs/save-compatibility.md`, `docs/simulation-model/other.md`.
- Tests: `backend/unit_tests/test_planet.py` (new: conversions, bounds, radiative/spectral/
  pressure/tidal/wobble/year helpers), additions to `test_insolation.py`, `test_climate.py`,
  `test_sea_ice.py`, `test_erosion.py`, `test_eustasy.py`, `test_persistence.py`,
  `test_main.py`; Rust tests for wind kernel omega/radius/gravity parity; frontend
  `npm test` for pure helpers.

### 14. Assumptions and uncertainty

- MVS had no radiative transfer, atmospheric composition, cloud or albedo fields (#1286
  later added a composition mode that sets total pressure and optical depth, and per-surface
  albedo; the atmosphere's gas constant stays dry air's);
  the greenhouse optical depth, global spectral gain, ice contrast and pressure damping are
  calibrated proxies. They are useful for qualitative planetary exploration, not for
  predicting real exoplanet climates. The `τ = 0` end is intentionally an airless-like cold
  reference; gates check finite, nonnegative fields and ice/biome sanity at both ends.
- Star colour uses a full-spectrum two-band (700 nm split) proxy; it ignores UV
  photochemistry, Rayleigh scattering and detailed wavelength dependence of vegetation and
  ocean absorption. The land/ocean absorbed fractions are design choices; only the snow/ice
  contrast is literature-motivated [[Wiscombe & Warren, 1980]](#ref-wiscombe1980),
  [[Shields et al., 2013]](#ref-shields2013).
- Surface pressure enters wind forcing and the moisture column through the §2 follow-up
  (#1287), and seasonal amplitude through a bounded proxy. The atmosphere there is one
  uniform isothermal reference column: no terrain- or temperature-dependent air mass, no
  moist lapse rate, latent-heat feedback, convection, cloud radiation or ice-phase
  saturation, no composition-dependent gas constant, and no vertically resolved vapour
  profile (a real saturated column would scale nearer `1/g`). The Magnus fit is
  extrapolated near boiling and the `0.9 p` ceiling is numerical, not a steam atmosphere.
  Ocean wind stress does not see atmospheric density.
- Moons are a tidal forcing index for coastal **wave** erosion only, not orbiting bodies;
  all moons share a canonical Earth–Moon separation and density, and their gravitational
  influence on obliquity is deferred. Tides are not resolved as waves or range, and no
  diapycnal ocean mixing is claimed. (#1288 later added a mixing proxy above Earth forcing.)
- Wobble is a single sinusoidal obliquity mode averaged with complete-period quadrature;
  precession, eccentricity, nutation and chaotic obliquity are out of scope. The effective
  tilt is an aggregate approximation (Principle 3), not a calendar; at Myr steps it collapses
  to the mean.
- Day length affects Coriolis and bounded belt-latitude scaling only; diurnal temperature
  range, atmospheric tides, centrifugal oblateness and rotational breakup are not modelled
  (breakup is warned on).
- Year length affects seasonal amplitude with a saturating single-pole response and separate
  land/ocean thermal time constants; orbital distance/Kepler coupling, eccentricity and
  per-orbit degree-day scaling are not represented. The Earth-year clock is used for
  `elapsed_years`, periods and erosion rates throughout.
- Planet radius changes geometry/areas/volumes, interior reference depths and gravity
  geometry, but crust/mantle density, heat flow and rock strength remain Earth-like; implied
  bulk density is reported with a warning for unphysical combinations. Gravity's effect on
  erosion coefficients other than the existing explicit `g` terms and scaled thickness caps
  is deferred.
- Calibration assumptions are separated from literature-constrained values in §10; each
  design-choice knob has a sensitivity plan and the held-out seeds are scored once.

### 15. Acceptance criteria

Common protocol for every gate: **Iteration budget: 3** (one iteration = one code/knob change
plus an evaluation-cohort rerun; noise-only replicates do not count). If a gate exhausts its
budget or fails unexpectedly, stop and run the Gate Failure Triage from the `start-rfc`
skill; no criterion is relaxed without owner approval via `edit-rfc`. Tuning uses `smoke` /
`eval20`; `heldout` is scored once at acceptance and never used for tuning. Percentage
thresholds must exceed 3× the measured replicate/seed spread on `eval20`; runtime thresholds
use the median of 5 runs and exceed max(1%, 3× relative IQR). All gate reports state seed
sets, step sizes, scripts and metrics.

**MVS-1 gates**

- **G0 — Earth parity, compatibility, and kernel parity** (Iteration budget: 3).
  - With all MVS-1 fields at defaults, climate fields, step-state checksums and derived
    diagnostics are **bit-identical** (`array_equal`/SHA-256) to `origin/main` on `smoke`
    seeds; default short-circuits are unit-tested for omega (each solver's legacy
    constant), radiative factor, greenhouse, star gains, pressure damping, year factors,
    wobble tilt and tidal factor.
  - Old saves (pickle v1–v4 and v5 without the new fields) load with Earth defaults; new v5
    saves round-trip every new scalar; water-reference backfill preserves the saved budget;
    `test_persistence.py` passes; existing touched-module unit tests, `ruff`,
    `quality_check.sh` and frontend lint/build pass with no new noqa/vulture/jscpd
    baseline additions.
  - Rust/Python wind-kernel parity at the default Earth call is exact.
- **G1 — Control surface, validation, and UI** (Iteration budget: 3).
  - `GenerateRequest` accepts all generation fields and rejects out-of-range/non-finite
    values with HTTP 400; `ControlsRequest` accepts live fields, rejects creation-only
    radius/gravity changes and water edits below trapped water with clear 400 errors, and
    `GET /worlds/{world_id}/controls` returns every new field plus derived diagnostics and
    validity warnings.
  - Frontend Advanced settings "Planet" section and Controls "Planet" tab compile, lint and
    build; a fresh Generate sends the new defaults; a loaded world hydrates from `/controls`;
    labels show units, Earth defaults, sidereal-day/Earth-year-clock conventions, and the
    water baseline vs Earth-ocean diagnostic.
  - Unit tests cover every field's default, bounds, round-trip and persistence; API
    reference updated.
- **G2 — Per-parameter physical response anchors** (Iteration budget: 3; script
  `bin/debug/planet_parameters_probe.py`).
  - **Radiation/star:** at default star/τ, global-mean sea-level temperature over
    `solar_multiplier ∈ {0.25, 0.5, 1, 1.5, 2.0}` matches `T_K(earth) · s^(1/4)` within 5%
    (weighted spatial mean; default exact); at fixed reference field, `τ ∈ {0, 0.62, 1.24,
    2.0}` matches the `(1+τ)^(1/4)` ratio within 5%, is finite, and shows monotonic ice
    cover change with `τ = 0` colder/icier and `τ = 2` warmer/less icy. `T* ∈ {2500, 3000,
    5772, 10000, 15000}`: full-spectrum fractions sum to 1 within `1e-6`; RGB red→white→blue
    monotonic; `spectral_gain` and `ice_contrast` exactly 1 at 5772 K; `ice_contrast` >1
    for cooler and <1 for hotter; a red-dwarf world does not grow continental ice solely
    from colour (ice/glacier diagnostic reported and bounded); `sea_ice` uses the same
    global baseline gain. `coupled_climate` land temperature equals the shared helper.
  - **Joint thermodynamic extremes:** at `s = 2, τ = 2, T* ∈ {2500, 15000}, P ∈ {0.05, 10}`
    bar, `lfpm.saturation_column`, evaporation and precipitation are finite and nonnegative;
    surface temperatures stay in `(0, 800 K]`; validity warning fires when `T_s` exceeds the
    pressure-dependent boiling point.
  - **Pressure:** `pressure_factor` is monotonic over `P ∈ {0.05, 0.5, 1.01325, 10}` bar,
    exactly 1 at default, and seasonal amplitude decreases monotonically with pressure on a
    fixed field; no wind-pressure-gradient or moisture-column scaling is claimed (the MVS
    record; see the #1287 checks below); specific humidity conversion is consistent.
  - **Water:** on fixed hypsometry with no trapped stores, liquid volume and ocean
    fraction/sea level are monotonic over `multiplier ∈ {0, 0.5, 1, 2, 5}`; `multiplier = 0`
    generates and steps with an explicit empty-ocean mask, zero budget, no evaporation/
    precipitation crash; wet→dry live edit with trapped water returns 400; wet→dry
    generation + step + reload works; readout distinguishes liquid vs trapped; conservation
    residual stays within existing tolerance; old-save backfill test passes.
  - **Wobble:** `effective_axial_tilt_deg` matches numerical quadrature over 0.25, 0.5, 1
    and 1.5 cycles within `1e-6`; complete-period split distinguishes 8 vs 8.25 cycles;
    accumulated degree-days/ice/relief over 8 and 8.25 cycles agree with a fine-phase
    reference within 10% or 3× measured noise floor; render and step climate agree with and
    without intervening renders, and save→load is idempotent; default exact.
  - **Moons:** `tidal_index` equals `count · size³`; the wave-erosion factor is strictly
    monotonic over `T ∈ {0, 1, 2, 4, 8, 32}`, exactly 1 at `T = 1`, `0.5` at `T = 0`, and
    below the 4.0 clip across the supported range; only
    `COASTAL_EROSION_WAVE_RATE_M_PER_MYR` changes, frost term unchanged; `mixing_noise` in
    `climate.compute_climate` stays exactly `0.5` at every `T` (no wake rotation change).
  - **Day length:** non-default `Ω` equals `2π/(hours·3600)`; default short-circuits to each
    solver's legacy constant; belt latitudes are exactly 30°/60° at Earth, monotonic and
    clipped across 12/24/48/240 h; a fixed nonzero-latitude + fixed-pressure-gradient test
    isolates monotonic deflection; the diagnosed Hadley-edge metric (zonal-mean meridional
    wind sign change or subtropical precipitation minimum) moves poleward for slower
    rotation and equatorward for faster rotation; `Ω²R > g` validity warning is raised; no
    equatorial-wind metric is used.
  - **Year length:** `R(P, τ)` matches the formula and is exactly 1 at `P = 1`; land and
    ocean factors differ with land near constant; at `P ∈ {0.1, 0.25, 1, 4, 20}` seasonal
    amplitude and snow/ice seasonality are monotonic, temperatures never fall below 0 K,
    annual-mean temperature at fixed `solar_multiplier` is unchanged apart from seasonal
    feedback, and the `climate_moisture` seasonal offset uses the ocean factor; default
    exact.
- **G3 — Stepped non-Earth worlds, joint extremes, and step-size robustness** (Iteration
  budget: 3; script `bin/debug/planet_stepped_gate.py`).
  - **Step-size robustness:** `20 × 10 kyr` vs `4 × 50 kyr` (both 200 kyr) on `eval20`;
    global mean temperature, ice fraction, precipitation and land fraction agree within 10%
    or 3× measured noise floor; for `land_fraction` on near-all-ocean worlds an absolute
    difference ≤0.002 (0.2 percentage points of surface area) is also accepted (owner
    approval on #1283, 2026-12-25, after the largest failing row differed by 0.000455);
    fine-phase wobble reference over 8 and 8.25 cycles (with and without intervening renders)
    is reported and passes the same threshold.
  - **Multi-Myr conservation:** `50 × 1 Myr` vs `10 × 5 Myr` (both 50 Myr) on `eval20` for
    forcing worlds; continental-material/craton/water ledger residuals stay within current
    tolerances; no NaN.
  - **Representative worlds:** generate and step three non-Earth worlds (e.g. high-pressure/
    weak-greenhouse/dry; low-pressure/ocean-rich/red-dwarf/wobble; slow-day/large-moon/
    long-year) plus one **joint-extremes** world combining `s = 2, τ = 2, T* = 2500 K,
    P = 0.05 bar, water = 5, wobble = 30°, moon_count = 4, moon_size = 2, day = 4 h,
    year = 20` (and a cold/dry counterpart); require no crash/NaN, finite nonnegative
    saturation/evaporation/precipitation, temperatures in `(0, 800 K]`, valid biome IDs and
    ice fraction in `[0, 1]`.
  - Render all map views and Stats for each; record qualitative checks (greenhouse reduces
    ice, dry world has no ocean, wobble changes seasonal ice, etc.) with step sizes and
    metrics.
  - **Heldout:** score `heldout` seeds once at acceptance on the G3 script; no tuning
    against heldout.
- **G4 — Runtime budget** (Iteration budget: 3; script `bin/debug/planet_runtime_probe.py`).
  - Defaults: median climate wall time of 5 runs at densities 1 and 4 within 1% or 3×
    relative IQR (whichever larger) of `origin/main` on `eval20`; all-controls-active
    non-Earth world within 1.15× Earth baseline; no new persistent arrays; save-size increase
    from scalars reported and negligible.
- **G5 — Documentation and UI boundaries** (Iteration budget: 3).
  - Docs updated in `docs/simulation-model/making-and-tuning.md`,
    `docs/simulation-model/other.md`, `docs/api-reference.md`, `docs/architecture.md` and
    `docs/save-compatibility.md`; UI labels carry units, Earth defaults, sidereal-day and
    Earth-year-clock conventions, proxy/model-boundary caveats, water baseline vs Earth-ocean
    equivalent, and validity warnings; frontend build/lint pass.

**MVS-2 gates (radius/gravity; also extends G0/G1/G5 to the new fields before shipping)**

- **G6 — Radius/gravity geometry, gravity anchors, and Python/Rust parity** (Iteration
  budget: 3; script `bin/debug/planet_radius_gravity_probe.py`).
  - Earth defaults remain exact. On fixed hypsometry with no trapped stores, liquid volume
    scales as `R²` (not `R³`), areas as `R²`, angular-to-km linearly with `R`; node count is
    constant at fixed `node_density` and physical cell width linear; `relief_ring_rad`
    covers the same angular footprint; interior reference depths scale with `R` and fit
    inside the planet; HEALPix/LRU caches keyed by radius with interleaved 1R/2R/1R
    repeatability; Python/Rust parity at non-Earth `(R, g)` within `1e-12` relative (exact
    where deterministic); fixed-stress gravity unit tests linear; `MAX_CRUSTAL_THICKNESS_M`
    scales `clip(g_earth/g, 0.5, 2.0)` and the Airy elevation ceiling follows it;
    `MIN_ELEVATION_M` stays `-11000 m`; implied density and `Ω²R > g` warnings are raised;
    default outputs unchanged.
- **G7 — Coupled multi-Myr radius/gravity worlds, node-density sensitivity, heldout**
  (Iteration budget: 3; script `bin/debug/planet_stepped_gate.py`).
  - Run `50 × 1 Myr` vs `10 × 5 Myr` (both 50 Myr) on `eval20` for three worlds: small
    high-g (`0.5 R⊕, 2 g`), large low-g (`2.0 R⊕, 0.4 g`) and Earth control. Report plate
    speeds, plate count, split/merge frequency, craton fraction, land fraction and
    upper-tail relief (p95/p99/max); require no crash/NaN, ledger residuals within current
    tolerances, upper-tail relief lower on high-g and higher on low-g than Earth control by
    more than 3× measured noise floor, and plate-dynamics metrics remain within 0.25–4×
    Earth control with any larger shift explained in the gate report.
  - Node-density sensitivity at two densities (`node_density` 1 and 4) reports land
    fraction, relief and ledger changes; runtime within 1.15× Earth control; heldout scored
    once at acceptance; renders inspected.

**Follow-up checks for #1287** (§2 follow-up; separate from the MVS gates above, which
keep their record):

- **Wind:** under a fixed *absolute* pressure gradient, doubling air density halves the
  acceleration; with the fractional pattern fixed, scaling pressure and density together
  leaves it unchanged; gravity scales the thermal perturbation; a flat pressure field gives
  no resolved wind over any terrain; the world's density, not `1.2`, reaches the native
  balance; drag residual below `1e-12`.
- **Hydrostatics:** `p(0) = p_s`, `p(H) = p_s / e`, ideal-gas density, the thin-layer limit
  and `0 < M ≤ p/g`; the four saturation rows in §2 rounding to their printed values
  (absolute `5e-4` in the printed units).
- **Joint extremes** (hot and cold corners of pressure, gravity, `τ`, star and flux): finite
  nonnegative water quantities, closure residual `≤ 1e-8`, atmospheric ledger and
  projection below `1e-8`, interface and parent remaps below `1e-12`.
- **Compatibility:** exact Earth hashes match `origin/main`; a pre-convention-4 cache with no
  pressure or gravity metadata may warm-start only an exact Earth solve; a retained
  non-Earth cache is rebuilt once and records its pressure and gravity.

Refinement targets (not MVS blockers; follow-up issues after MVS ships):

- Per-surface spectral albedo/vegetation productivity and a CO₂/composition atmosphere
  control; physically resolved wind-pressure/hydrostatic scaling and moist thermodynamics
  (#1287, §2 follow-up);
  a conservative diapycnal tidal-mixing operator with tracer variance decay; tidal range
  and moon orbital distance; obliquity stabilisation by moons; precession/eccentricity;
  scaling of erosion coefficients with gravity and planet size; scaling per-orbit degree-day
  integrals with orbital period; live radius/gravity editing with full re-scaling.

### 16. Falsification criteria

- **Default parity or save compatibility fails:** the new fields/threading changed Earth
  behavior or broke old saves. Fix parity before shipping any non-Earth behavior; do not
  relax G0.
- **Radiative/thermodynamic guard or joint extremes fail:** the grey/spectral/pressure proxy
  is inadequate. Narrow the supported ranges or fall back to bounded/global-only channels;
  do not claim radiative-transfer accuracy or ship a channel that produces negative
  saturation/precipitation.
- **The #1287 hydrostatic path fails:** active air mass above `p/g`, resolved wind over a
  static atmosphere, a non-Earth closure or ledger residual above `1e-8` (interface remap
  above `1e-12`), or any Earth hash mismatch. Do not relax a tolerance to pass it.
- **Pressure seasonal damping has no measurable effect or destabilises climate:** demote
  pressure to stored/diagnostic-only under the §9 fallback.
- **Star spectral gains break Earth calibration or produce inconsistent land/ice response:**
  use only the global gain and RGB swatch, or revise the absorbed-fraction proxy; do not
  present design-choice directions as findings.
- **Wobble quadrature fails step-size or render-consistency gates:** restrict the supported
  period/step regime in the UI and document aliasing, or revise the aggregate forcing; do
  not silently average only heating.
- **Moons wave-erosion response is non-monotonic or weak:** keep the tidal-index diagnostic
  only; do not use the wake-rotation seam as a substitute for mixing.
- **Day-length belt scaling fails Earth calibration or the Hadley-edge gate:** relabel MVS
  day length as wind-deflection-only and keep legacy fixed belts.
- **Year single-pole response fails stability:** apply the land factor only or restrict the
  range; do not return to unbounded `sqrt(P)`.
- **Radius/gravity MVS-2 fails geometry, parity, conservation, runtime or coupled-relief
  gates:** step down the §9 fallback (stage radius geometry first, then gravity) and do not
  expose a partial radius control that leaves areas/volumes on Earth's radius.
- **Non-Earth worlds crash, produce NaN or violate conservation ledgers:** constrain the
  range or take the pre-authorized fallback; owner decides any gate change.

## References

- <a id="ref-charette2010"></a>Charette, M. A., & Smith, W. H. F. (2010). The volume of Earth's ocean. *Oceanography*, 23(2), 112–114. [doi](https://doi.org/10.5670/oceanog.2010.51)

- <a id="ref-conrad2002"></a>Conrad, C. P., & Lithgow-Bertelloni, C. (2002). How mantle slabs drive plate tectonics. *Science*, 298(5591), 207–209. [doi](https://doi.org/10.1126/science.1074161)

- <a id="ref-egbert2000"></a>Egbert, G. D., & Ray, R. D. (2000). Significant dissipation of tidal energy in the deep ocean inferred from satellite altimeter data. *Nature*, 405(6788), 775–778. [doi](https://doi.org/10.1038/35015531)

- <a id="ref-guendelman2019"></a>Guendelman, I., & Kaspi, Y. (2019). Atmospheric dynamics on terrestrial planets: The seasonal response to changes in orbital, rotational, and radiative timescales. *The Astrophysical Journal*, 881(1), 67. [doi](https://doi.org/10.3847/1538-4357/ab2a06)

- <a id="ref-heldhou1980"></a>Held, I. M., & Hou, A. Y. (1980). Nonlinear axially symmetric circulations in a nearly inviscid atmosphere. *Journal of the Atmospheric Sciences*, 37(3), 515–533. [doi](https://doi.org/10.1175/1520-0469(1980)037<0515:NASCIA>2.0.CO;2)

- <a id="ref-jansen2019"></a>Jansen, T., Scharf, C., Way, M., & Del Genio, A. (2019). Climates of warm Earth-like planets. II. Rotational “Goldilocks” zones for fractional habitability and silicate weathering. *The Astrophysical Journal*, 877(2), 119. [doi](https://doi.org/10.3847/1538-4357/ab113d)

- <a id="ref-kaspishowman2015"></a>Kaspi, Y., & Showman, A. P. (2015). Atmospheric dynamics of terrestrial exoplanets over a wide range of orbital and atmospheric parameters. *The Astrophysical Journal*, 804(1), 60. [doi](https://doi.org/10.1088/0004-637X/804/1/60)

- <a id="ref-kasting1988"></a>Kasting, J. F. (1988). Runaway and moist greenhouse atmospheres and the evolution of Earth and Venus. *Icarus*, 74(3), 472–494. [doi](https://doi.org/10.1016/0019-1035(88)90116-9)

- <a id="ref-kasting1993"></a>Kasting, J. F., Whitmire, D. P., & Reynolds, R. T. (1993). Habitable zones around main sequence stars. *Icarus*, 101(1), 108–128. [doi](https://doi.org/10.1006/icar.1993.1010)

- <a id="ref-kopp2011"></a>Kopp, G., & Lean, J. L. (2011). A new, lower value of total solar irradiance: Evidence and climate significance. *Geophysical Research Letters*, 38, L01706. [doi](https://doi.org/10.1029/2010GL045777)

- <a id="ref-kopparapu2013"></a>Kopparapu, R. K., Ramirez, R., Kasting, J. F., Eymet, V., Robinson, T. D., Mahadevan, S., Terrien, R. C., Domagal-Goldman, S., Meadows, V., & Deshpande, R. (2013). Habitable zones around main-sequence stars: New estimates. *The Astrophysical Journal*, 765(2), 131. [doi](https://doi.org/10.1088/0004-637X/765/2/131)

- <a id="ref-laskar1993"></a>Laskar, J., Joutel, F., & Robutel, P. (1993). Stabilization of the Earth's obliquity by the Moon. *Nature*, 361(6413), 615–617. [doi](https://doi.org/10.1038/361615a0)

- <a id="ref-laskar2004"></a>Laskar, J., Robutel, P., Joutel, F., Gastineau, M., Correia, A. C. M., & Levrard, B. (2004). A long-term numerical solution for the insolation quantities of the Earth. *Astronomy & Astrophysics*, 428(1), 261–285. [doi](https://doi.org/10.1051/0004-6361:20041335)

- <a id="ref-melosh2011"></a>Melosh, H. J. (2011). *Planetary Surface Processes*. Cambridge University Press. [doi](https://doi.org/10.1017/CBO9780511977848)

- <a id="ref-mit2011"></a>MIT OpenCourseWare (2011). *12.811 Tropical Meteorology, Lecture 2: moist thermodynamics*. [pdf](https://ocw.mit.edu/courses/12-811-tropical-meteorology-spring-2011/4ddbaf9dc11400e0e2e238a50809f8ae_MIT12_811S11_lecture_2.pdf)

- <a id="ref-munk1998"></a>Munk, W., & Wunsch, C. (1998). Abyssal recipes II: Energetics of tidal and wind mixing. *Deep-Sea Research Part I*, 45(12), 1977–2010. [doi](https://doi.org/10.1016/S0967-0637(98)00070-3)

- <a id="ref-murray1999"></a>Murray, C. D., & Dermott, S. F. (1999). *Solar System Dynamics*. Cambridge University Press. [doi](https://doi.org/10.1017/CBO9781139174817)

- <a id="ref-pierrehumbert2010"></a>Pierrehumbert, R. T. (2010). *Principles of Planetary Climate*. Cambridge University Press. [publisher](https://www.cambridge.org/us/universitypress/subjects/earth-and-environmental-science/climatology-and-climate-change/principles-planetary-climate)

- <a id="ref-scheuer1981"></a>Scheuer, P. A. G. (1981). How high can a mountain be? *Journal of Astrophysics and Astronomy*, 2(2), 165–169. [doi](https://doi.org/10.1007/BF02715676)

- <a id="ref-selsis2007"></a>Selsis, F., Kasting, J. F., Levrard, B., Paillet, J., Ribas, I., & Delfosse, X. (2007). Habitable planets around the star Gliese 581? *Astronomy & Astrophysics*, 476(3), 1373–1387. [doi](https://doi.org/10.1051/0004-6361:20078091)

- <a id="ref-shields2013"></a>Shields, A. L., Meadows, V. S., Bitz, C. M., Pierrehumbert, R. T., Joshi, M. M., & Robinson, T. D. (2013). The effect of host star spectral energy distribution and ice-albedo feedback on the climate of extrasolar planets. *Astrobiology*, 13(8), 715–739. [doi](https://doi.org/10.1089/ast.2012.0961)

- <a id="ref-vallis2017"></a>Vallis, G. K. (2017). *Atmospheric and Oceanic Fluid Dynamics: Fundamentals and Large-Scale Circulation* (2nd ed.). Cambridge University Press. [doi](https://doi.org/10.1017/9781107588417)

- <a id="ref-wiscombe1980"></a>Wiscombe, W. J., & Warren, S. G. (1980). A model for the spectral albedo of snow. I: Pure snow. *Journal of the Atmospheric Sciences*, 37(12), 2712–2733. [doi](https://doi.org/10.1175/1520-0469(1980)037<2712:AMFTSA>2.0.CO;2)
