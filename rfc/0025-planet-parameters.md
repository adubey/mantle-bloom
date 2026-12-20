# RFC 0025: Non-Earth planet parameters: size, atmosphere, water, star, wobble, moons, day and year

**Status:** Draft
**Date:** 2026-12-20
**Related:** [RFC 0022](0022-annual-climate-wind-and-lfpm.md) (seasonal wind and moisture),
[RFC 0015](0015-frozen-water-in-physical-units.md) and
[RFC 0016](0016-effective-land-water-store.md) (water, ice and sea level),
[#1275](https://github.com/adubey/mantle-bloom/pull/1275) (latest main); no tracking issue yet.

## Problem

Mantle-Bloom generates and evolves one kind of planet: an Earth-sized, Earth-gravity,
Earth-rotation, Sun-lit world with a fixed greenhouse calibration and a single Moon's worth
of nothing in the physics. The model's Earth constants are spread through module globals and
calibrated formulas rather than stored on `World`, so users cannot ask how the same model
behaves on a smaller, larger, drier, hotter, slower-rotating or redder-star world.

The requested exploration axes are all currently hard-coded or absent:

| Axis | Current state in the codebase |
|---|---|
| (a) Size and gravity | `elevation_lines.PLANET_RADIUS_KM = 6371.0` and `mantle.PLANET_RADIUS_KM` are duplicated module constants imported by 53 files in 250 places; `lithosphere.GRAVITY_M_S2 = 9.81` is another module global. No `World` field carries either. |
| (b) Atmosphere and greenhouse | Temperature is a calibrated linear map of a normalised heating index (`insolation.LAND_TEMP_MIN_C`, `LAND_TEMP_RANGE_C`, `WATER_TEMP_MIN_C`, `WATER_TEMP_RANGE_C`), with `LAPSE_RATE_C_PER_KM = 6.5`. There is no greenhouse, surface-pressure or atmospheric-mass control. Air density is fixed at `1.2 kg/m³` in `climate_wind`, `climate_moisture` and `coupled_climate`. |
| (c) Water amount | `World.ocean_water_volume_m3` is conserved and the live sea-level slider (`POST /worlds/{world_id}/controls`, `eustasy.set_sea_level_via_water_budget`) adds or removes water, but generation always snapshots the budget from the flat starting sea level. There is no way to choose a dry or ocean-rich planet before generation. |
| (d) Sunlight colour and amount | `World.solar_multiplier` scales `insolation.SOLAR_CONSTANT_W_M2 = 1361.0 W/m²` and the heating index, with a 0.5–1.5× slider in `ControlsModal.tsx`. There is no stellar-temperature or spectral control. |
| (e) Wobble | `World.axial_tilt_deg` is fixed at generation (`DEFAULT_AXIAL_TILT_DEG = 23.5°`) and read everywhere as a scalar. There is no obliquity oscillation or precession. |
| (f) Moons | No moon or tide state exists anywhere. Ocean-current mixing is a fixed `0.5` array in `climate.compute_climate`; coastal wave erosion uses a fixed `COASTAL_EROSION_WAVE_RATE_M_PER_MYR`. |
| (g) Day length | Earth's rotation rate is hard-coded three times: `climate_wind._CORIOLIS_OMEGA_RAD_S = 7.2921e-5`, `fluid_dynamics.EARTH_ANGULAR_VELOCITY_RAD_S = 7.292e-5` and `backend/rust/src/climate_wind.rs`'s `CORIOLIS_OMEGA_RAD_S`. `climate.CORIOLIS_DEFLECTION_DEG = 35.0` is also fixed. |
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

"No need to be perfect immediately": this RFC therefore defines a Minimum Viable Solution
(MVS) that exposes every control behind a physically meaningful seam, with explicit fallback
rungs and deferred refinement targets rather than pretending the model has a full GCM,
radiative transfer, tidal model or N-body orbital solution.

## Proposed solutions

### What happens in nature

- **Size and gravity.** A planet's radius sets its surface area and the physical scale of
  every distance-based feature, while surface gravity sets body forces. On a strength-limited
  lithosphere the maximum sustainable mountain height scales roughly inversely with gravity
  (`h ~ strength / (rho g)`), and gravity also scales lithostatic pressure, plate-driving
  buoyancy forces and ice-sheet basal stress [[Scheuer, 1981]](#ref-scheuer1981),
  [[Melosh, 2011]](#ref-melosh2011) and [[Conrad & Lithgow-Bertelloni,
  2002]](#ref-conrad2002).
  Airy isostasy itself is independent of gravity because the same `g` multiplies both the
  crustal and mantle buoyancy terms, but the model's shortening pushback, lithostatic
  pressure and yield terms are not.
- **Atmosphere and greenhouse.** A grey atmosphere with longwave optical depth `tau` has
  surface temperature `T_s = T_eff (1 + tau)^(1/4)`, and atmospheric mass/surface pressure
  controls air density, heat capacity and moisture transport [[Pierrehumbert,
  2010]](#ref-pierrehumbert2010). Real greenhouse limits depend on composition, clouds and
  spectral absorption [[Kasting, 1988]](#ref-kasting1988), [[Kasting et al.,
  1993]](#ref-kasting1993) and [[Kopparapu et al., 2013]](#ref-kopparapu2013), which this model
  does not resolve.
- **Water amount.** Earth's ocean volume is about `1.335 × 10^9 km³`
  (`1.335 × 10^18 m³`) [[Charette & Smith, 2010]](#ref-charette2010). Changing the total
  surface-water inventory moves sea level, land fraction, ocean heat transport and the
  hydrological cycle; `eustasy.py` already conserves a `m³` water budget and solves sea level
  against the current hypsometry.
- **Sunlight colour and amount.** A star's effective temperature sets its blackbody
  spectrum: cooler stars emit more near-infrared relative to visible light, hotter stars more
  visible/ultraviolet. Total bolometric flux (amount) and spectral shape (colour) are
  separate controls; spectral shape matters for surfaces whose albedo varies with wavelength,
  especially snow and ice, whose visible albedo is much higher than near-infrared albedo
  [[Wiscombe & Warren, 1980]](#ref-wiscombe1980). Stellar temperature also shifts the
  habitable-zone flux for a given atmosphere [[Kasting et al., 1993]](#ref-kasting1993),
  [[Kopparapu et al., 2013]](#ref-kopparapu2013) and [[Selsis et al., 2007]](#ref-selsis2007).
  The total solar irradiance reference used by the model is `1361 W/m²`
  [[Kopp & Lean, 2011]](#ref-kopp2011).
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
  2000]](#ref-egbert2000) and [[Murray & Dermott, 1999]](#ref-murray1999). More or larger moons
  increase tidal forcing (and can also stabilise or destabilise obliquity
  [[Laskar et al., 1993]](#ref-laskar1993)).
- **Day length.** Rotation rate sets the Coriolis parameter `f = 2 Ω sin φ`, which controls
  Rossby radius, Hadley-cell width and jet structure [[Vallis, 2017]](#ref-vallis2017).
  Climate-model experiments with varied rotation rate show wider Hadley cells and different
  eddy heat transport on slower rotators [[Jansen et al., 2019]](#ref-jansen2019) and
  [[Guendelman & Kaspi, 2019]](#ref-guendelman2019). The model resolves this through the
  seasonal wind solver and ocean-current deflection, not through a diurnal cycle.
- **Year length.** Orbital period sets the length of seasons relative to atmospheric and
  ocean thermal response times; longer seasons allow larger seasonal temperature swings and
  shorter seasons damp them [[Guendelman & Kaspi, 2019]](#ref-guendelman2019). At fixed
  bolometric flux on a circular orbit, annual-mean insolation is independent of orbital
  period; year length matters here through seasonal amplitude, ice/snow seasonality and
  thermal lag.

### Alternatives considered

1. **Option A — Per-world physical parameter layer wired into existing mechanisms
   (recommended).** Add plain scalar planet fields to `World` (defaults equal today's Earth
   constants), a small `planet.py` helper module for unit conversions and derived quantities,
   and thread those values into the existing geometry, gravity, climate, hydrology and erosion
   seams. Geometry (radius) and gravity are creation-time properties; forcing parameters
   (atmosphere, star, wobble, moons, day, year, water inventory) can also be edited live via
   the controls route. Every default remains bit-identical to `origin/main`.
   - *Trade-offs:* the radius/gravity refactor touches many modules that currently import
     module constants (about 53 files for radius), so implementation must be split into
     dependency-ordered issues. The physics of each new control is intentionally a simple
     calibrated proxy (grey greenhouse, two-band spectral gains, tidal forcing index,
     phase-averaged obliquity), not a full GCM or N-body simulation.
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

Adopt **Option A**. Implement the MVS controls behind `planet.py` and the existing
`GenerateRequest` / `ControlsRequest` / frontend dialogs, with the fallback ladder in §9.
The model remains Earth-calibrated at all defaults; non-Earth worlds are explicit,
scientifically labelled approximations whose qualitative responses are tested before any
calibration refinement.

## Design

### 0. Parameter surface, units and ownership

All new per-world properties are plain scalar fields on `World` (so an old pickle falls
through to its class default and a v5 manifest saves it with no new array schema). The
canonical Earth constants live in the new `backend/app/planet.py`; existing module constants
remain as compatibility re-exports for tests and callers that have no `World`.

| Control | World field | Default (Earth) | Valid range | Set at | MVS physical channel |
|---|---|---|---|---|---|
| Planet radius | `planet_radius_km` | `6371.0` km | `0.25–4.0 R⊕` (1593–25 484 km) | Generation only | Scales angular→length/area/volume conversions and physical cell size; display scale and export radius. |
| Surface gravity | `surface_gravity_m_s2` | `9.81 m/s²` | `0.2–3.0 g` (1.96–29.4 m/s²) | Generation only | Scales explicit `g` terms in plate driving/buoyancy, shortening pushback, ice yield, isostatic load and (with atmosphere) dry lapse rate; elevation cap scales as `1/g` within bounds. |
| Atmosphere pressure | `atmosphere_pressure_bar` | `1.01325` bar | `0.05–10.0` bar | Generation + live | Scales air density and moisture column mass (`ρ_air`, `AIR_DENSITY_KG_M3`); affects wind drag/pressure force and moisture transport. |
| Greenhouse | `greenhouse_optical_depth` | `0.62` (design reference) | `0.0–3.0` | Generation + live | Grey-atmosphere Kelvin factor `((1+τ)/(1+τ⊕))^(1/4)` applied to land/ocean temperature baselines; default factor exactly 1. |
| Water inventory | `water_inventory_multiplier` | `1.0` | `0.0–10.0` | Generation + live | Sets conserved `ocean_water_volume_m3 = multiplier × reference_water_volume_m3`; 0 is a dry world; re-solves sea level. |
| Sun colour | `star_temperature_k` | `5772` K | `2500–15000` K | Generation + live | Blackbody spectrum → RGB swatch and visible/NIR band fractions → land/ocean/ice spectral heating gains normalised to 1 at 5772 K. |
| Sun amount | `solar_multiplier` (existing) | `1.0` | `0.1–5.0` | Generation + live | Existing scaling of `SOLAR_CONSTANT_W_M2` and heating index; slider range widened. |
| Wobble amplitude | `obliquity_wobble_deg` | `0.0` (Earth-like preset `1.2`) | `0.0–30.0°` | Generation + live | Effective axial tilt `base + amplitude·sin(2π elapsed / period)`, clipped to `[0, 90]`; step-averaged when the step spans the cycle. |
| Wobble period | `obliquity_wobble_period_years` | `41000` yr | `1000–1 000 000` yr | Generation + live | Period of the sinusoidal obliquity oscillation (Earth years). |
| Moon count | `moon_count` | `1` | `0–8` | Generation + live | Tidal forcing index `T = count · size³` (normalised to 1 for Earth's Moon). |
| Moon size | `moon_size_earth_moons` | `1.0` | `0.0–4.0` (radius relative to Moon) | Generation + live | Same-density mass scales as `size³`; drives tidal mixing and coastal erosion factor. |
| Day length | `day_length_hours` | `23.9345` h (sidereal) | `1.0–1000.0` h | Generation + live | Angular velocity `Ω = 2π / (hours·3600)` enters Coriolis parameter in the wind solver (Python + Rust) and `fluid_dynamics.coriolis_parameter`. |
| Year length | `year_length_earth_years` | `1.0` | `0.1–20.0` | Generation + live | Scales seasonal temperature amplitude by `sqrt(year_length_earth_years)` (clipped) and reports seasons in Earth days; annual-mean bolometric insolation unchanged at fixed `solar_multiplier`. |

Additional derived diagnostics are not separate controls: planet mass in Earth masses
(`g R² / (G M⊕)`), star blackbody RGB, tidal index, greenhouse factor, season length and
ocean volume in Earth oceans (`volume / 1.335e18 m³`). They are returned by `/controls` and
shown in the Planet panel/tooltips.

**Creation vs live.** Radius and gravity are generation-time geometry properties: changing
them live would rescale every stored elevation, area and water volume and invalidate the
existing terrain. `POST /controls` rejects attempts to change them (or the UI disables
them with a tooltip); they are set in the Generate World dialog's Advanced settings. Water
inventory is live-editable because `eustasy` already supports resetting the conserved budget
and re-solving sea level. Atmosphere, greenhouse, star, wobble, moons, day length and year
length are live-editable because they only change future climate/erosion calculations and
the controls route already recomputes `climate_cache`; the sea-level slider remains as the
current-level convenience view of the same water budget.

**Validation.** `GenerateRequest` and `ControlsRequest` validate ranges with HTTP 400 on
non-finite/out-of-range input (following `_validate_controls_request`'s existing pattern).
`day_length_hours` has a strictly positive floor, `obliquity_wobble_period_years` is
strictly positive, `atmosphere_pressure_bar` is clamped to a small positive floor (not zero)
so air density and moisture division remain finite, and `moon_count` is an integer.
`water_inventory_multiplier = 0` is explicitly supported (dry world) rather than clamped to a
small positive value.

### 1. (a) Planet size and gravity

**Radius.** Add `planet.radius_m(world)` / `planet.radius_km(world)` and replace every
`PLANET_RADIUS_KM` / `PLANET_RADIUS_M` read that describes the simulated planet with a
world-aware value: geometry distances (`geometry.angular_distance * radius`), cell areas
and volumes (`plates`, `lithosphere`, `eustasy`, `stats`, `geodesic`, `layout_lattice`,
`faults`, `continent_layout`, `magma_transport`, `erosion`, `cross_section`,
`render_image` scale/export), and Rust calls that take `planet_radius_km` (glacier march).
The angular grid spacing (`elevation_lines.TARGET_LINE_SPACING_RAD`) stays fixed so a world
of any radius has the same node count at a given `node_density`; physical cell width becomes
`line_spacing_rad · radius_m`. Physical-distance constants (e.g. craton core radius, fault
spacing, neighbour search radii) convert to radians using the world's radius through
`planet.angular_distance(world, km)` rather than the import-time Earth conversion. A larger
planet therefore has coarser physical cells at fixed node density; the user can raise
`node_density` to refine it. This is a deliberate runtime bound (Principle 2) and is stated
in the UI/docs.

**Gravity.** Add `planet.gravity_m_s2(world)` and thread it into the existing explicit `g`
terms rather than inventing new empirical laws:

- plate driving/buoyancy: `torque.column_buoyancy_pa`, `torque.ridge_push_force_vectors_n`,
  `torque.slab_drag_torque`, `torque._column_pressure_integral`,
  `slab_seeding.seed_initial_slabs` and `contact_fronts._SideTally.add` replace
  `lithosphere.GRAVITY_M_S2` with the world's gravity;
- lithostatic load and ice: `lithosphere.ice_load_pa`, `ice_sheet`'s basal yield scale
  `yield_stress_pa / (RHO_ICE * g)`;
- mountain strength: `shortening.acceptance_factor`'s relief pushback
  `CASCADE_RELIEF_PUSHBACK * rho_c * g * relief_m` and
  `rheology`'s closing-rate/velocity conversions use the world's radius/gravity;
- elevation bounds: `MAX_ELEVATION_M`/`MIN_ELEVATION_M` become world-aware helpers scaled
  by `clip(g_earth / g, 0.5, 3.0)` (higher gravity -> lower cap, lower gravity -> higher
  cap), so a low-gravity world can actually build taller mountains than the Earth 9 km cap.
  The existing `isostatic_elevation` keeps its density-only Airy formula (where `g` cancels);
  its clip uses the world-aware bounds when a world is available.

**MVS response.** On a fixed collision test, higher `g` raises relief pushback and lowers
equilibrium mountain relief; lower `g` raises it; radius scales areas/volumes by
`R²`/`R³` and cell spacing linearly. No change to `World` defaults: `g = 9.81` and
`R = 6371 km` reproduce today's numbers bit-for-bit.

**Uncertainty.** The model does not vary crust/mantle density, rock strength or heat flow
with planet size; those are held Earth-like. Gravity affects only the explicit terms above,
not every erosion coefficient (rain/river coefficients are calibrated at Earth `g` and left
unchanged in MVS; a gravity scaling of mass-wasting/seismic erosion is a refinement target).

### 2. (b) Atmosphere and greenhouse

**Greenhouse.** Add `planet.greenhouse_factor(world) = ((1 + τ)/(1 + τ⊕))^(1/4)` with
`τ⊕ = GREENHOUSE_OPTICAL_DEPTH_EARTH = 0.62` (a design reference chosen so the default
factor is exactly 1.0; the grey-atmosphere relation is textbook
[[Pierrehumbert, 2010]](#ref-pierrehumbert2010)). Apply it in Kelvin to the temperature
baselines in `climate.compute_land_temperature` and
`climate.compute_ocean_temperature_baseline`:
`T_new[K] = T_old[K] · greenhouse_factor`, then convert back to °C. Every downstream
consumer (air temperature, biomes, hydrology's freeze/glacier terms, sea ice, erosion)
already reads those fields, so the control has one causal channel. At `τ = τ⊕` the factor
is exactly 1.0 and results are unchanged; `τ = 0` gives an airless/greenhouse-free
reference (~0.886× Kelvin) and higher `τ` warms monotonically. The same factor is passed to
`climate_wind._compute_thermal_anomalies` and `sea_ice`'s baseline calls so seasonal wind
and sea-ice diagnostics agree with the annual fields.

**Surface pressure.** Add `planet.air_density_kg_m3(world) = 1.2 · (P_bar / 1.01325)` and
pass it into `climate_wind.compute_seasonal_winds` (including the Rust kernel's
`AIR_DENSITY_KG_M3` argument), `climate_moisture.MoistureParams`/`compute_seasonal_moisture`
and `coupled_climate`'s column-air-mass conversion. At default `P = 1.01325 bar` the density
is `1.2` and results are unchanged. Higher pressure increases air density and moisture
column mass; lower pressure decreases them. The dry adiabatic lapse rate scales with gravity
(`Γ = g / c_p`), so `LAPSE_RATE_C_PER_KM` becomes `6.5 · (g / 9.81)` in `climate.py`
(default unchanged); pressure does not directly scale `LAPSE_RATE_C_PER_KM` in MVS.

**Bounds and model boundary.** `τ` is bounded `[0, 3]` and pressure `[0.05, 10]` bar; the
model has no composition, clouds, UV/IR radiative transfer or runaway-greenhouse physics.
The UI labels the control "Greenhouse effect (grey-atmosphere optical depth)" and notes
that it is a temperature-scaling proxy, not a CO₂ concentration. A composition/CO₂ control
is a refinement target.

### 3. (c) Water amount

Add `World.water_inventory_multiplier = 1.0` and
`World.reference_water_volume_m3: float | None = None`. At generation,
`finish_generation` snapshots the legacy baseline volume
(`eustasy.water_volume_for_sea_level(world, 0.0) + trapped_water_volume_m3(world)`) into
`reference_water_volume_m3`, then sets `ocean_water_volume_m3 = multiplier × reference`.
At default 1.0 this is exactly the current `initialize_water_budget` result (bit-identical).
The live control sets `ocean_water_volume_m3 = multiplier × reference` and re-solves
`sea_level_m` through `eustasy.update_sea_level`; the existing sea-level slider remains a
view of the same budget (moving it updates the multiplier so the controls state stays
consistent). `water_inventory_multiplier = 0` gives `ocean_water_volume_m3 = 0`, no ocean
and a dry climate; `>1` raises sea level until continents drown. The reference volume is
in `m³`, so it automatically scales with planet radius through the area calculations. The
UI shows the multiplier and the equivalent in Earth oceans (`volume / 1.335e18 m³`,
[[Charette & Smith, 2010]](#ref-charette2010)). No new water is created: the budget remains
the single owner (`World.ocean_water_volume_m3`), and `eustasy`'s conservation and
flooding tests apply unchanged.

### 4. (d) Sunlight colour and amount

**Amount.** Keep the existing `World.solar_multiplier` semantics, widen the UI range from
0.5–1.5× to 0.1–5.0×, and add it to the generation defaults so a world can be born with
different sunlight. Default 1.0 is unchanged.

**Colour.** Add `World.star_temperature_k = 5772.0` (Sun effective temperature). A new
`planet.star_spectrum(star_temperature_k)` integrates the Planck blackbody function over
two bands, visible `400–700 nm` and near-infrared `700–2500 nm`, relative to the Sun at
5772 K (the Planck law is textbook; the stellar-temperature framing follows
[[Kasting et al., 1993]](#ref-kasting1993) and [[Kopparapu et al., 2013]](#ref-kopparapu2013)),
and returns:

- an sRGB swatch for the UI (red for 2500–3500 K, white near 5772 K, blue-white for
  10 000+ K);
- three bounded spectral heating gains normalised to exactly 1.0 at 5772 K:
  `land_gain`, `ocean_gain`, `ice_gain`, from a simple two-band absorbed-fraction model.
  The default absorbed fractions are design choices: land `(visible 0.75, NIR 0.45)`,
  ocean `(0.94, 0.90)`, ice/snow `(0.15, 0.45)`; the snow values follow the spectral albedo
  behaviour in [[Wiscombe & Warren, 1980]](#ref-wiscombe1980). A cooler star's larger NIR
  share therefore increases `ice_gain` (snow absorbs more NIR) while decreasing `land_gain`
  (vegetation/land absorbs less NIR), and a hotter star does the opposite.

`insolation.compute_heating_index` gains an optional `spectral_gain: float = 1.0`;
`compute_land_temperature`/`compute_ocean_temperature_baseline` use the land/ocean gains and
`sea_ice.climate_grid_balance`/`balance_at` use `ice_gain`, so colour changes absorbed
heating on each surface without changing bolometric `solar_multiplier`. All gains are
clamped to `[0.5, 1.5]` (Principle 5 bounds) and are exactly 1.0 at 5772 K. The map palette
is not tinted (biome/elevation legends stay readable); the star swatch is shown in the
Planet panel and Stats. A full wavelength-dependent radiative transfer is out of scope.

### 5. (e) Obliquity wobble

Add `World.obliquity_wobble_deg = 0.0` and
`World.obliquity_wobble_period_years = 41000.0`, and a helper
`planet.axial_tilt_deg(world, elapsed_years=None)`:

```
tilt(t) = clip(axial_tilt_deg + obliquity_wobble_deg * sin(2π t / period), 0, 90)
```

At `wobble_deg = 0` this is exactly `world.axial_tilt_deg`, preserving every existing
result. All climate/seasonal/sea-ice/biome/erosion call sites that currently read
`world.axial_tilt_deg` switch to the helper: `climate.compute_climate`,
`climate_wind.compute_seasonal_winds`, `coupled_climate._recycling`,
`biomes.seasonal_temp_amplitude`/`classify_koppen` callers, `sea_ice.climate_grid_balance`
and `balance_at`, `erosion`'s seasonal amplitude, and render caches that pass axial tilt.

**Step-size robustness.** A tectonic step can span more than the wobble period. MVS stores
`World.last_step_years` (plain scalar, default 0.0) set by `step_world`/`step_world_progress`;
when `wobble_deg > 0`, climate forcing averages `compute_heating_index` over sampled wobble
phases spanning `[t - last_step_years, t]` (at least 8 samples when the interval covers a
full cycle, otherwise midpoint sampling for intervals shorter than `period/4`). A render
call outside a step uses the instantaneous `tilt(elapsed_years)`. This keeps accumulated
climate/erosion from aliasing a 41 kyr cycle on a 100 kyr step; a 10 kyr vs 50 kyr step
gate checks the agreement (§15). Precession and eccentricity are not modelled; the UI calls
this control "Obliquity wobble" with an Earth-like preset (1.2°, 41 kyr).

### 6. (f) Moons and tides

Add `World.moon_count = 1` and `World.moon_size_earth_moons = 1.0`. Define
`planet.tidal_index(world) = moon_count * moon_size_earth_moons**3`, normalised so Earth's
single Moon is 1.0 (same-density mass scales as radius cubed; each moon is assumed at the
Earth–Moon separation and the tidal potentials add linearly
[[Murray & Dermott, 1999]](#ref-murray-dermott1999)). Zero moons gives 0. The MVS couples
the index to two existing channels:

1. **Ocean mixing:** `climate.compute_climate` currently sets
   `mixing = np.full(..., 0.5)` for the wake-mixing noise in
   `compute_ocean_currents`. Replace it with
   `mixing = clip(0.5 * tidal_mixing_factor(T), 0.0, 1.0)` where
   `tidal_mixing_factor(T) = clip(1 + TIDAL_MIXING_GAIN * (T - 1), 0.25, 4.0)` and
   `TIDAL_MIXING_GAIN = 0.5` is a design knob; at `T = 1` it is exactly 0.5.
2. **Coastal erosion:** multiply `coastal_erosion_amount` by
   `tidal_erosion_factor(T) = clip(1 + TIDAL_EROSION_GAIN * (T - 1), 0.25, 4.0)` with
   `TIDAL_EROSION_GAIN = 0.5`, at Earth default exactly 1.0. Tidal energy scales with the
   square of tidal amplitude in reality, but a linear bounded factor is the MVS proxy;
   tidal range/dissipation is not simulated.

**Refinement:** a tidal-range diagnostic and a `moon_distance_earth_moon` control;
stabilisation of obliquity by moons [[Laskar et al., 1993]](#ref-laskar1993) as an optional
coupling to the wobble amplitude. MVS leaves wobble independent because the user can set
both controls explicitly, and documents that moons do not orbit or collide.

### 7. (g) Day length

Add `World.day_length_hours = 23.9345` and `planet.angular_velocity_rad_s(world) =
2π / (day_length_hours * 3600)`. Thread `omega_rad_s` into:

- `climate_wind.compute_seasonal_winds` → `_compute_thermal_anomalies` and
  `_solve_seasonal_winds_numpy`'s `f = 2·Ω·z` (replacing `_CORIOLIS_OMEGA_RAD_S`);
- the Rust kernel `backend/rust/src/climate_wind.rs`'s `solve_seasonal_winds_rs`: replace
  the `CORIOLIS_OMEGA_RAD_S` const with an `omega_rad_s` parameter passed through
  `_climate_rust.solve_seasonal_winds`; keep the default call value equal to Earth's rate so
  the existing kernel parity tests stay bit-identical;
- `fluid_dynamics.coriolis_parameter` (take `omega_rad_s`/world; default Earth) and
  `atmosphere_cfd.coriolis_parameter`/`_rust_atmosphere_context` where the CFD path is
  still reachable.

The seasonal solver already computes `f = 2Ω sin(lat)` and the surface wind responds to
Coriolis through the geostrophic-Ekman balance; faster rotation increases deflection and
weakens the equatorial response, slower rotation shifts winds toward pressure-gradient flow.
`climate._ekman_current`'s fixed `CORIOLIS_DEFLECTION_DEG = 35°` is left as the calibrated
Earth value in MVS (ocean currents respond indirectly through the wind field); scaling that
deflection with `Ω` is a refinement target. The model still averages out the diurnal cycle;
day length affects circulation, not daily temperature swings. The UI shows the equivalent
day length in Earth hours and marks tidally locked/slow limits as not modelled.

### 8. (h) Year length

Add `World.year_length_earth_years = 1.0` (displayed as `year_length_earth_years * 365.25`
Earth days). In MVS it scales the seasonal temperature amplitude:

```
year_factor = clip(sqrt(year_length_earth_years), 0.25, 4.0)
```

applied to `biomes.seasonal_temp_amplitude` (multiplying the returned amplitude, including
its tilt/continentality/relief terms) and to the land/ocean seasonal anomalies in
`climate_wind._compute_thermal_anomalies` (`land_seasonal_amp_c`,
`ocean_seasonal_amp_c`). At default `year_length_earth_years = 1.0` the factor is exactly
1.0 and results are unchanged. A longer year gives larger seasonal temperature swings (more
time for land/ocean surfaces to heat and cool against fixed thermal inertia); a shorter year
damps them. `hydrology_seasonal`'s degree-day averages are per unit time and remain
valid; the seasonal time available is reflected through the amplitude scaling. The model's
annual-mean temperature at fixed `solar_multiplier` is unchanged by orbital period on a
circular orbit; the UI/docs state this explicitly so users do not expect a longer year to
change mean insolation. Refinement: pass `season_length_seconds = year_length_earth_years *
SECONDS_PER_YEAR / 4` into the moisture/wind thermal-response terms and add eccentricity/
precession later.

### 9. Minimum Viable Solution and fallback ladder

MVS is all eight controls behind the fields above, with Earth defaults bit-identical. If a
primary channel fails its gate or proves unstable, step down only as written here (owner
approval via [`edit-rfc`](../.agents/skills/edit-rfc/SKILL.md) is required for any other
criterion/design change):

| Parameter | Primary MVS channel | Pre-authorized fallback rung | Trigger |
|---|---|---|---|
| Size/gravity | Radius threaded through geometry/areas/volumes; gravity in existing `g` terms + elevation caps | If full radius threading misses the runtime/parity gate, keep `planet_radius_km` wired to geometry/area/volume/scale/export and gravity terms, and defer remaining physical-distance constants; document the gap | G0/G3 failure |
| Atmosphere | Grey-atmosphere Kelvin factor + pressure-scaled air density/column mass | If pressure scaling destabilises moisture/wind, ship greenhouse factor live and pressure as a stored/diagnostic control with fixed density/lapse until recalibrated | G2 pressure test failure |
| Water | Multiplier on reference water budget | If a dry world breaks a downstream hydrology/erosion path, clamp the UI minimum to a tiny positive multiplier and fix the path before raising the floor | G3 dry-world failure |
| Star colour | Two-band spectral gains (land/ocean/ice) + RGB swatch | If per-surface gains break calibration, use a single global spectral gain normalised at Sun, still with the RGB swatch and temperature field | G2 monotonicity/parity failure |
| Wobble | Phase-averaged time-varying obliquity | If step-averaging cannot pass G3, restrict the default step/wobble period relationship in the UI and use midpoint tilt, explicitly documenting the aliasing limit | G3 step-size failure |
| Moons | Tidal index scales ocean mixing and coastal erosion | If mixing response is too noisy, keep the coastal-erosion channel only and expose the tidal index diagnostic | G2/G3 monotonicity failure |
| Day length | Coriolis Ω in wind solver (Python + Rust) and `fluid_dynamics` | If Rust signature change blocks parity, keep Python/CFD path wired and gate the Rust kernel behind a feature flag until updated; default Earth stays bit-identical | G0 kernel parity failure |
| Year length | Seasonal amplitude `sqrt(year)` scaling | If seasonal amplitude scaling destabilises glacier/sea-ice calibration, store/display year length and scale only `biomes.seasonal_temp_amplitude` | G2/G3 stability failure |

### 10. Knobs, calibration and sensitivity

| Knob | Starting value | Source | Tuning / sensitivity plan |
|---|---|---|---|
| `GREENHOUSE_OPTICAL_DEPTH_EARTH` | `0.62` | Design reference from grey atmosphere `T_s/T_eff = (1+τ)^(1/4)` | Fixed so default factor 1; sensitivity over `τ` 0–3 is the gate test. |
| `STAR_ABSORB_VIS`/`STAR_ABSORB_NIR` (land/ocean/ice) | land `0.75/0.45`, ocean `0.94/0.90`, ice `0.15/0.45` | Design choice; snow spectral contrast from [[Wiscombe & Warren, 1980]](#ref-wiscombe1980) | Sensitivity runs on `smoke` seeds; tune only the ice contrast if needed; do not fit held-out seeds. |
| `TIDAL_MIXING_GAIN`, `TIDAL_EROSION_GAIN` | `0.5`, `0.5` | Design choice (linear bounded proxy) | Sensitivity at `T = 0, 1, 4`; report coastal erosion volume and current-mixing metric; tune on `smoke`, verify `eval20`. |
| `SEASONAL_AMPLITUDE_YEAR_EXPONENT` | `0.5` | Thermal-inertia `P^0.5` scaling (design choice) | Sensitivity `0.25–0.5` on `smoke`; keep default 0.5 unless stability gate fails. |
| `OBLIQUITY_WOBBLE_PERIOD_DEFAULT_YEARS` | `41000` | Earth obliquity cycle [[Laskar et al., 2004]](#ref-laskar2004) | Default amplitude 0 preserves parity; Earth-like preset uses 1.2° [[Laskar et al., 1993]](#ref-laskar1993). |
| `EARTH_OCEAN_VOLUME_M3` | `1.335e18` m³ | [[Charette & Smith, 2010]](#ref-charette2010) | Diagnostic display conversion only. |
| `EARTH_MOON_RADIUS_RATIO` | `1.0` | Earth's Moon | Normalisation for tidal index. |
| Day/year/radius/gravity defaults | `23.9345 h`, `1.0 yr`, `6371 km`, `9.81 m/s²` | Earth values | Parity baseline; no tuning. |

Development/tuning seeds: shared `smoke` / `eval20` cohorts via `bin/debug/` replay
scripts. Held-out acceptance seeds (`heldout`) are scored once at acceptance and not used
for tuning. Every numeric claim in a gate report is tied to a script, seed set, step size
and metric in the PR/issue record.

### 11. Timestep robustness, conservation and ownership

- **Wobble** is a forcing phase, not a state variable: forcing is averaged over the
  step interval when the step spans the cycle (§5), so accumulated climate/erosion does not
  depend on step partition beyond the usual climate cache tolerance. Tests use 10 kyr and
  50 kyr steps over the same elapsed time.
- **Greenhouse/star/gravity/rotation** are algebraic per-step scaling of existing fields;
  none adds a time-stepped rate nonlinear in a changing quantity. Existing step-size
  invariance tests continue to apply.
- **Water** has one owner, `World.ocean_water_volume_m3`; the multiplier and sea-level
  slider both set that same conserved volume through `eustasy`. No new water source/sink is
  introduced. A dry world's zero budget is handled by the existing bisection guard
  (`water_volume_m3 <= 0`).
- **Radius/gravity** conversions live in one module (`planet.py`) and use physical units;
  cell-area weights remain `Plate.accounting_areas_m2`, so mass/volume conservation is
  unchanged at Earth defaults and scales consistently for other radii. The gravity terms
  preserve the existing ledger ownership (torque forces, shortening pushback, ice yield are
  not new reservoirs).
- **No random events** are keyed by the new parameters; existing RNG streams are untouched
  at defaults. Tidal mixing changes only the deterministic `mixing` array, not RNG draws.

### 12. Runtime and save compatibility

- **Runtime:** defaults add only scalar lookups/helpers; no new grid or sparse solve. The
  only per-call additions are a few array multiplies in temperature/seasonal/star code and
  one extra scalar argument in the wind kernel. Budget: climate wall time at densities 1
  and 4 within 1% of `origin/main` when all controls are at Earth defaults; a non-Earth
  world with all controls active within 1.10× Earth baseline on `eval20` (measured in the
  G4 gate). Wobble phase averaging adds at most 8 scalar heating-index evaluations on a
  latitude vector per step, not per grid cell.
- **Save compatibility:** all new fields are plain scalars on `World` with Earth defaults
  (no `default_factory`), so legacy pickles and v5 saves load with defaults via normal
  attribute fallback; `reference_water_volume_m3` defaults to `None` and is lazily
  initialised from the current budget if missing (like `eustasy.initialize_water_budget`'s
  existing backfill). `_backfill_added_fields` needs no new mutable entries. New v5 saves
  carry the scalars in the manifest; `test_persistence.py` adds round-trip and old-save
  default tests.

### 13. Detailed design (provisional touchpoints)

New module:

- `backend/app/planet.py` (new): Earth constants (`EARTH_RADIUS_KM`, `EARTH_GRAVITY_M_S2`,
  `EARTH_DAY_HOURS`, `EARTH_YEAR_DAYS`, `EARTH_SOLAR_TEMP_K`,
  `GREENHOUSE_OPTICAL_DEPTH_EARTH`, `EARTH_OCEAN_VOLUME_M3`), `radius_km`/`radius_m`,
  `gravity_m_s2`, `angular_velocity_rad_s`, `greenhouse_factor`, `air_density_kg_m3`,
  `spectral_gains`, `star_rgb`, `tidal_index`, `tidal_mixing_factor`,
  `tidal_erosion_factor`, `axial_tilt_deg`, `effective_heating_index` (wobble averaging),
  `year_factor`, `mass_earth`.

Backend touchpoints (provisional; verify names before editing):

- `world.py`: new `World` scalar fields, `last_step_years`, `generate_world_progress`
  parameters/forwarding, `finish_generation` reference-water snapshot, `step_world_progress`
  sets `last_step_years`.
- `persistence.py` / `npz_save.py`: scalar round-trip and legacy default coverage;
  `eustasy.py`: reference-volume helper and water-budget setter for the multiplier.
- `elevation_lines.py`, `lithosphere.py`, `mantle.py`, `plates.py`, `geometry.py`,
  `geodesic.py`, `faults.py`, `layout_lattice.py`, `continent_layout.py`,
  `magma_transport.py`, `cross_section.py`, `render_image.py`, `stats.py`, `cratons.py`,
  `initial_terrain.py`, `painted_world.py`, `hydroclimate/erosion.py`,
  `hydroclimate/hydrology_ocean.py`, `hydroclimate/_glacier_rust.py`: replace module
  radius/gravity reads with world-aware values (or pass radius/gravity explicitly where no
  `World` exists); add world-aware elevation bounds.
- `torque.py`, `shortening.py`, `rheology.py`, `slab_seeding.py`, `contact_fronts.py`,
  `hydroclimate/ice_sheet.py`: gravity parameter in existing `g` terms.
- `hydroclimate/insolation.py`, `climate.py`, `climate_wind.py`, `coupled_climate.py`,
  `climate_moisture.py`, `biomes.py`, `sea_ice.py`, `hydrology_seasonal.py`,
  `hydroclimate/erosion.py`: greenhouse/spectral gains, pressure air density, Coriolis
  omega, wobble tilt, year factor, tidal mixing/coastal erosion.
- `backend/rust/src/climate_wind.rs` and `hydroclimate/_climate_rust.py`: `omega_rad_s`
  and `air_density_kg_m3` arguments (defaults preserve existing kernel results).
- `main.py`: `GenerateRequest` and `ControlsRequest` fields/validation,
  `_apply_controls_locked` (water multiplier, live climate parameters, reject creation-only
  fields), `_controls_state` (new fields + derived diagnostics); `api-reference.md`.
- `frontend/src/api.ts`: `GenerateWorldOptions`, `ControlsState`, `updateControls`
  mappings; `App.tsx`: state, defaults, reset-on-generate, controls push/sync;
  `AdvancedSettingsModal.tsx`: "Planet" section (radius, gravity, water, atmosphere, star,
  wobble, moons, day, year; creation-only note for radius/gravity);
  `ControlsModal.tsx`: new "Planet" tab (live controls with units/tooltips and derived
  readouts); `StatsModal.tsx`/stats if derived diagnostics are shown.
- Docs: `docs/simulation-model/making-and-tuning.md`, `docs/architecture.md`,
  `docs/api-reference.md`, `docs/save-compatibility.md`, `docs/simulation-model/other.md`
  (model-boundary limits).
- Tests: `backend/unit_tests/test_planet.py` (new: conversions, bounds, spectral/star,
  tidal, wobble, year), `test_insolation.py`/`test_climate.py`/`test_sea_ice.py`/
  `test_erosion.py`/`test_eustasy.py`/`test_persistence.py`/`test_main.py` additions,
  Rust tests for the wind kernel omega/density parity; frontend `npm test` if pure helpers
  are added.

### 14. Assumptions and uncertainty

- The model has no radiative transfer, atmospheric composition, cloud or albedo fields;
  the greenhouse optical depth and surface pressure are calibrated grey-atmosphere proxies.
  They are useful for qualitative planetary exploration, not for predicting real
  exoplanet climates.
- Star colour is a two-band visible/NIR proxy; it ignores UV photochemistry, Rayleigh
  scattering and the detailed wavelength dependence of vegetation and ocean absorption.
- Moons are a tidal forcing index, not orbiting bodies; all moons share a canonical
  Earth–Moon separation and density, and their gravitational influence on obliquity is
  deferred. Tides are not resolved as waves or range.
- Wobble is a single sinusoidal obliquity mode; precession, eccentricity, nutation and
  chaotic obliquity are out of scope. Step averaging is an explicit aggregate approximation
  (Principle 3), not a calendar.
- Day length affects Coriolis circulation only; diurnal temperature range, atmospheric
  tides and tidal locking are not represented.
- Year length affects seasonal amplitude/response only at fixed circular-orbit bolometric
  flux; orbital distance/Kepler coupling and eccentricity are not represented.
- Planet radius changes geometry/areas/volumes, but crust/mantle density, heat flow and rock
  strength remain Earth-like; gravity's effect on erosion coefficients other than the
  existing explicit `g` terms is deferred.
- Calibration assumptions are separated from literature-constrained values in §10; each
  design-choice knob has a sensitivity plan.

### 15. Acceptance criteria

MVS gates (hard invariants; run with `./bin/affected_test.sh --base origin/main`,
`./bin/unit_test.sh`, `ruff`, frontend lint/build, `quality_check.sh` where applicable):

- **G0 — Earth parity and compatibility.**
  - With all new fields at defaults, climate/erosion/wind outputs are bit-identical to
    `origin/main` on the `smoke` seeds (checksum/equality at 1e-12 relative or exact where
    existing code is deterministic); the Rust wind kernel default call is bit-identical.
  - Old saves (pickle v1–v4 and v5 without the new fields) load with Earth defaults;
    new v5 saves round-trip every new field; `test_persistence.py` passes.
  - Existing unit suite for touched modules passes; no new `# noqa`/dead-code baseline
    additions.
- **G1 — Control surface and validation.**
  - `GenerateRequest` accepts all generation fields and rejects out-of-range/non-finite
    values with HTTP 400; `ControlsRequest` accepts all live fields, rejects creation-only
    radius/gravity changes with a clear error, and `GET /controls` returns every new field
    plus derived diagnostics.
  - Frontend Advanced settings and Controls "Planet" tab compile, lint and build; a fresh
    Generate sends the new defaults and a loaded world hydrates them from `/controls`.
  - Unit tests cover every field's default, bounds, round-trip and persistence.
- **G2 — Per-parameter directional response (unit/integration).**
  - Size/gravity: surface area/water volume scale as `R²`/`R³` and angular-to-km scale as
    `R`; `shortening.acceptance_factor` relief pushback and a fixed collision test show
    higher `g` → lower equilibrium mountain relief and lower `g` → higher relief, with
    `g = 1g` exact; elevation caps follow the bounded `1/g` scaling; `torque`/`slab`/
    `contact_fronts` `g` terms scale linearly.
  - Atmosphere: `greenhouse_factor = 1` at default; global mean temperature increases
    monotonically with `τ` over `{0, 0.62, 1.24, 3.0}`; pressure over `{0.1, 1, 10}` bar
    changes air density/column moisture mass monotonically and preserves finite climate.
  - Water: ocean fraction/sea level increases monotonically with multiplier
    `{0, 0.5, 1, 2, 5}`; multiplier 0 generates and steps with no ocean and zero budget;
    water conservation residual stays within existing tolerance.
  - Star colour: `star_temperature_k` over `{3000, 5772, 10000}` produces monotonic RGB
    (red→white→blue), gains exactly 1.0 at 5772 K, and changes absorbed heating on
    ice/land/ocean in the expected direction; `solar_multiplier` over `{0.1, 1, 5}` changes
    global temperature monotonically.
  - Wobble: `axial_tilt_deg(world, t)` matches the sinusoid at sampled times; a wobble
    world shows time-varying seasonal amplitude/sea ice; a 10 kyr vs 50 kyr step run over
    200 kyr agrees within 10% on mean temperature/ice cover (step-averaging test).
  - Moons: tidal index equals `count · size³`; worlds with `(0, 0)`, `(1, 1)`, `(4, 1)`,
    `(1, 2)` give monotonic tidal mixing/coastal erosion response, with `(1, 1)` exactly
    the current Earth baseline.
  - Day length: `angular_velocity_rad_s` equals `2π/(hours·3600)`; the wind solver's
    Coriolis parameter matches `2Ω sin φ`; 12 h vs 24 h vs 48 h produces a monotonic
    circulation metric (e.g. equatorial wind speed or deflection), and 23.9345 h is
    bit-identical to today.
  - Year length: `year_factor = sqrt(year_length_earth_years)` clipped; 0.25/1/4 year
    changes seasonal amplitude and snow/ice seasonality in the expected direction, with
    annual-mean temperature at fixed insolation and default amplitude parity unchanged.
- **G3 — Stepped non-Earth worlds and step-size robustness.**
  - Generate and step three representative non-Earth worlds for 20 steps at 10 kyr and at
    20 kyr (same total elapsed time) on `eval20` seeds: (i) high-g dry/weak-greenhouse,
    (ii) low-g ocean-rich red-dwarf with wobble, (iii) slow-day large-moon long-year.
    Require: no crash/NaN, existing continental-material/craton/water ledger residuals
    within current tolerances, and 10 vs 20 kyr climate/land metrics within 10%.
  - Render all map views and Stats for each; qualitative checks (e.g. high-g lower relief,
    greenhouse reduces ice, dry world no ocean, wobble changes seasonal sea ice) are
    recorded in the gate report with step sizes and metrics.
- **G4 — Runtime and save-size budget.**
  - Defaults: climate wall time at density 1 and 4 within 1% of `origin/main` on `eval20`;
    all-controls-active non-Earth world within 1.10× Earth baseline; no new persistent
    arrays; save-size increase from scalar fields is negligible.
- **G5 — Documentation and UI.**
  - Docs updated in `docs/simulation-model/making-and-tuning.md`,
    `docs/simulation-model/other.md`, `docs/api-reference.md`, `docs/architecture.md`,
    `docs/save-compatibility.md`; UI labels carry units, Earth defaults and model-boundary
    caveats.

Refinement targets (not MVS blockers; follow-up issues after MVS ships):

- Per-surface spectral albedo/vegetation productivity and a CO₂/composition atmosphere
  control; tidal range/dissipation and moon orbital distance; obliquity stabilisation by
  moons; precession/eccentricity; scaling of erosion coefficients with gravity and planet
  size; a gravity-dependent maximum mountain height beyond the bounded elevation cap;
  pressure-dependent lapse rate/scale height and moist thermodynamics; year-length thermal
  response in the moisture solver; radius/gravity live editing with full re-scaling.

### 16. Falsification criteria

- **Default parity or save compatibility fails:** the new fields/threading changed Earth
  behavior or broke old saves. The design seam is wrong; fix parity before shipping any
  non-Earth behavior (do not relax G0).
- **Radius scaling produces inconsistent geometry, conservation residuals or runtime over
  budget:** the per-world radius refactor is incomplete or too broad. Step down to the
  §9 fallback rung or split the refactor; do not expose a radius control that leaves areas/
  volumes on Earth's radius.
- **Greenhouse/pressure response is non-monotonic or unphysical at moderate settings:**
  the grey-atmosphere/pressure proxy is inadequate. Revise the calibration or fall back to
  a bounded temperature-offset proxy and document it; do not claim radiative-transfer
  accuracy.
- **Star spectral gains break Earth calibration or produce no measurable surface
  response:** the two-band albedo proxy is too weak/ill-conditioned. Fall back to a single
  global spectral gain or restrict the claimed effect to the RGB/diagnostic field.
- **Wobble fails the step-size test:** phase-averaged obliquity is insufficient. Either
  restrict the supported period/step regime in the UI, or revise the aggregate forcing; if
  neither is possible, mark wobble as a fixed-tilt diagnostic only and revise the RFC.
- **Moons/day/year show no measurable climate or geomorphic signal:** the physical channel
  is absent or overwhelmed. Add the channel or explicitly document the control as
  diagnostic-only; do not present it as a physical effect.
- **Non-Earth worlds crash, produce NaN, or violate conservation ledgers:** the parameter
  range exceeds what the model can handle. Constrain the range or take the pre-authorized
  fallback; owner decides any gate change.

## References

- <a id="ref-charette2010"></a>Charette, M. A., & Smith, W. H. F. (2010). The volume of Earth's ocean. *Oceanography*, 23(2), 112–114. [doi](https://doi.org/10.5670/oceanog.2010.51)

- <a id="ref-conrad2002"></a>Conrad, C. P., & Lithgow-Bertelloni, C. (2002). How mantle slabs drive plate tectonics. *Science*, 298(5591), 207–209. [doi](https://doi.org/10.1126/science.1074161)

- <a id="ref-egbert2000"></a>Egbert, G. D., & Ray, R. D. (2000). Significant dissipation of tidal energy in the deep ocean inferred from satellite altimeter data. *Nature*, 405(6788), 775–778. [doi](https://doi.org/10.1038/35015531)

- <a id="ref-guendelman2019"></a>Guendelman, I., & Kaspi, Y. (2019). Atmospheric dynamics on terrestrial planets: The seasonal response to changes in orbital, rotational, and radiative timescales. *The Astrophysical Journal*, 881(1), 67. [doi](https://doi.org/10.3847/1538-4357/ab2a06)

- <a id="ref-jansen2019"></a>Jansen, T., Scharf, C., Way, M., & Del Genio, A. (2019). Climates of warm Earth-like planets. II. Rotational “Goldilocks” zones for fractional habitability and silicate weathering. *The Astrophysical Journal*, 877(2), 119. [doi](https://doi.org/10.3847/1538-4357/ab113d)

- <a id="ref-kasting1988"></a>Kasting, J. F. (1988). Runaway and moist greenhouse atmospheres and the evolution of Earth and Venus. *Icarus*, 74(3), 472–494. [doi](https://doi.org/10.1016/0019-1035(88)90116-9)

- <a id="ref-kasting1993"></a>Kasting, J. F., Whitmire, D. P., & Reynolds, R. T. (1993). Habitable zones around main sequence stars. *Icarus*, 101(1), 108–128. [doi](https://doi.org/10.1006/icar.1993.1010)

- <a id="ref-kopp2011"></a>Kopp, G., & Lean, J. L. (2011). A new, lower value of total solar irradiance: Evidence and climate significance. *Geophysical Research Letters*, 38, L01706. [doi](https://doi.org/10.1029/2010GL045777)

- <a id="ref-kopparapu2013"></a>Kopparapu, R. K., Ramirez, R., Kasting, J. F., Eymet, V., Robinson, T. D., Mahadevan, S., Terrien, R. C., Domagal-Goldman, S., Meadows, V., & Deshpande, R. (2013). Habitable zones around main-sequence stars: New estimates. *The Astrophysical Journal*, 765(2), 131. [doi](https://doi.org/10.1088/0004-637X/765/2/131)

- <a id="ref-laskar1993"></a>Laskar, J., Joutel, F., & Robutel, P. (1993). Stabilization of the Earth's obliquity by the Moon. *Nature*, 361(6413), 615–617. [doi](https://doi.org/10.1038/361615a0)

- <a id="ref-laskar2004"></a>Laskar, J., Robutel, P., Joutel, F., Gastineau, M., Correia, A. C. M., & Levrard, B. (2004). A long-term numerical solution for the insolation quantities of the Earth. *Astronomy & Astrophysics*, 428(1), 261–285. [doi](https://doi.org/10.1051/0004-6361:20041335)

- <a id="ref-melosh2011"></a>Melosh, H. J. (2011). *Planetary Surface Processes*. Cambridge University Press. [doi](https://doi.org/10.1017/CBO9780511977848)

- <a id="ref-munk1998"></a>Munk, W., & Wunsch, C. (1998). Abyssal recipes II: Energetics of tidal and wind mixing. *Deep-Sea Research Part I*, 45(12), 1977–2010. [doi](https://doi.org/10.1016/S0967-0637(98)00070-3)

- <a id="ref-murray1999"></a>Murray, C. D., & Dermott, S. F. (1999). *Solar System Dynamics*. Cambridge University Press. [doi](https://doi.org/10.1017/CBO9781139174817)

- <a id="ref-pierrehumbert2010"></a>Pierrehumbert, R. T. (2010). *Principles of Planetary Climate*. Cambridge University Press. [publisher](https://www.cambridge.org/us/universitypress/subjects/earth-and-environmental-science/climatology-and-climate-change/principles-planetary-climate)

- <a id="ref-scheuer1981"></a>Scheuer, P. A. G. (1981). How high can a mountain be? *Journal of Astrophysics and Astronomy*, 2(2), 165–169. [doi](https://doi.org/10.1007/BF02715676)

- <a id="ref-selsis2007"></a>Selsis, F., Kasting, J. F., Levrard, B., Paillet, J., Ribas, I., & Delfosse, X. (2007). Habitable planets around the star Gliese 581? *Astronomy & Astrophysics*, 476(3), 1373–1387. [doi](https://doi.org/10.1051/0004-6361:20078091)

- <a id="ref-vallis2017"></a>Vallis, G. K. (2017). *Atmospheric and Oceanic Fluid Dynamics: Fundamentals and Large-Scale Circulation* (2nd ed.). Cambridge University Press. [doi](https://doi.org/10.1017/9781107588417)

- <a id="ref-wiscombe1980"></a>Wiscombe, W. J., & Warren, S. G. (1980). A model for the spectral albedo of snow. I: Pure snow. *Journal of the Atmospheric Sciences*, 37(12), 2712–2733. [doi](https://doi.org/10.1175/1520-0469(1980)037<2712:AMFTSA>2.0.CO;2)
