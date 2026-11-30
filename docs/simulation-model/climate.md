# Climate and atmospheric flow

[Back to the Simulation Model index](../simulation-model.md).

Climate describes how sunlight, terrain, air, and water shape temperature, wind, and rain.
In this simulator, climate is a practical approximation: some fields come from a time-stepped
wind calculation, while others are calculated from the current terrain each step. It is not
a forecast model and it does not represent seasons hour by hour. A **grid** here is a
regular array of locations used for calculations; the plate terrain itself remains attached
to the plates.

![A conceptual landscape with callouts for wind and clouds, rainfall, a dry rain-shadow side, ocean currents, and cold polar climate.](../img/issue-514/climate-landscape-annotated.svg)

*Conceptual climate landscape. The arrows identify features that help explain the model's
connected climate effects; this is not a simulation render.*

The model samples terrain onto a temporary regular grid to calculate some climate fields,
then transfers the results back to terrain cells. The sections below separate time-stepped
atmospheric behavior from fields that are recalculated as diagnostics.

Here, a **diagnostic** field is worked out from the current state whenever needed; a
**prognostic** field is stored and advanced through time. The atmospheric wind and air
temperature are prognostic. Many other climate fields are diagnostic. This distinction
matters when comparing map layers with saved simulation state.

## RFC 0022 seasonal-wind diagnostic (G1)

`backend/rust/src/climate_wind.rs` exposes the standalone W1 seasonal wind diagnostic through
`hydroclimate._climate_rust.compute_seasonal_winds`. It accepts latitude, elevation,
surface-temperature and ocean-mask grids plus one solar declination, and returns eastward and
northward wind in m/s, effective scalar speed in m/s, surface pressure in Pa, and the maximum
relative drag-force residual. The Rust kernel includes a smooth pressure-belt target, a smoothed
land-sea thermal pressure anomaly, roughness-dependent drag and Froude blocking.

This diagnostic is used by RFC 0022's G1 readiness gate; `compute_climate` does not call it yet.
It does not change climate fields or saved-world state. Reproduce the synthetic density-4
four-season scorecard with `bin/debug/rfc0022_wind_readiness.py`; the compact run output and
current gate status are recorded in [analysis/issue1083/README.md](../../analysis/issue1083/README.md).

## Climate (`climate.py`)

The climate module calculates seven fields: land temperature, ocean surface temperature,
air temperature, wind, ocean currents, humidity, and precipitation. The viewer can display
five of them as map layers. This is a simplified planetary climate model, not a complete
Earth-like atmosphere or ocean simulation. Of those
seven, only **wind and air temperature** are read straight off `World.atmosphere_cfd_state` --
a real, continuously time-integrated shallow-water solve (see [Atmospheric wind
solver](#atmospheric-wind-solver-fluid_dynamicspy-atmosphere_cfdpy)) -- rather than reconstructed by this module's own
formulas on every call. Land temperature stays a genuine per-call diagnostic (it's also the
CFD state's own equilibrium relaxation target, computed the same way). Ocean currents, ocean
surface temperature, humidity, and precipitation are all per-call diagnostics too: the
shallow-water *ocean* solver had no stable operating point on this grid and was retired
(`compute_ocean_currents` + `advect_ocean_temperature` run here every step instead, fed by the
CFD wind), and the CFD atmosphere's own humidity/precipitation had no orographic-lift,
moisture-convergence, or lake/river/vegetation term and produced a near-zero, uncalibrated
rainfall field that starved erosion and hydrology. The precipitation sweep is at steps 9-10
below. Rivers, lakes, and
vegetation feed back into humidity here (see
step 9 and "Moisture recycling") -- the one place this module reaches outside its own fixed
grid, into the persisted node fields hydrology.py/erosion.py/biomes.py already maintain. The
precipitation field is a steady-state advective sweep, so it already reads as long-term
average rainfall rather than an instantaneous rate.

**A third, genuinely fixed-shape grid, used only here.** Elevation is Lagrangian (see [Why
not a grid](foundations.md#why-not-a-grid)); the render grid ([Render image](rendering-and-inspectors.md#render-image-render_imagepy)) is a *ragged*
lat/lon sweep, immediately flattened to 1D. Neither supports the array tricks climate leans
on -- `np.roll` wraparound, centered-difference gradients, divergence, land-excluding
neighbor averaging. So climate gets its own equirectangular array, `lat: (H,)` / `lon: (W,)`,
every field `(H, W)`, `GRID_HEIGHT = 90` x `GRID_WIDTH = 180` (2 degrees/cell) at the
`climate_density = 1.0` reference -- scaled directly in each dimension by a world's own
`World.climate_density` (the UI's "climate & biome resolution" choice,
`climate.CLIMATE_DENSITY_CHOICES = (0.5, 1.0, 2.0, 4.0)`, `climate.DEFAULT_CLIMATE_DENSITY =
4.0`, see `climate.grid_dimensions`) for a sharper, less pixelated climate map at the cost of
real compute: confirmed directly, `2.0` (4x the cells) costs roughly 2-3x longer to render a
climate/biome-family view and only a modest ~10% longer per simulation step (climate is a
comparatively small share of a step's total cost next to boundary evolution/erosion/hydrology
over the plate node cloud); the default `4.0` (16x the cells) costs roughly 6x longer to
render such a view and roughly 1.5-2x longer per simulation step; `0.5` (a quarter of the
cells) is the corresponding lower-resolution option, for a coarser climate map and slightly
faster steps. Fixed-*degree* offset distances internal to the wind/current
mechanics below (mountain/coastal wake lookback, mountain tangent sampling) stay physically
meaningful at any density via `_REFERENCE_CELL_DEG`, a reference cell size decoupled from the
grid's own actual width -- one exception, noted where it's defined
(`MOUNTAIN_GRADIENT_SMOOTHING_ITERATIONS`): a handful of *iteration*-count-based smoothing
passes blur by a fixed number of grid cells rather than a fixed real distance, so their
real-world smoothing radius shrinks proportionally at a higher density -- a deliberate,
smaller-scope simplification, not rescaled. This grid is never stored on `World` and never
touches `world.plates`.

**Conceptual diagram — plate-local nodes are resampled onto separate render and climate grids; the climate grid also feeds diagnostic fields back to nodes.**

```mermaid
flowchart LR
    P[Rotating plate-local node lattices] -->|nearest-node resample| R[Ragged render grid]
    P -->|nearest-node resample| C[Fixed 2° climate grid]
    C -->|climate fields sampled at node coordinates| N[Persistent node fields]
    R --> V[Map image]
    C --> V
```

The three grids have different jobs and shapes: plate lattices own persistent terrain, the
ragged render grid samples that terrain for map output, and the regular climate grid supports
finite-difference and wraparound operations. The arrows show resampling direction, not
shared storage.

**Terrain-derived; wind/currents/temperature CFD-sourced, humidity/precipitation diagnostic.**
Elevation/is_ocean are resampled from scratch on every call, from whatever the *current* plate
elevation/crust_type happens to be (the same `SpatialIndex` nearest-neighbor sampling
`_render_grid_arrays` already uses) -- there's no persistent terrain field of climate's own to
keep in sync, since terrain itself already persists incrementally on the plates. `is_ocean`
comes from last step's hydrology cache (`hydrology.sample_is_ocean`), so an enclosed lake below
sea level is land here, while an enclosed ocean -- at least 8 million km² (#758, see
[Which water below sea level is ocean](hydrology.md#which-water-below-sea-level-is-ocean)) --
gets the ocean's currents, advected ocean temperature, ocean evaporation and coastal
deflection of currents, like the main ocean. Temperature/
wind/currents are read off the world's own always-on, genuinely prognostic CFD states (see
above); humidity/precipitation are recomputed by this module's own steps 9-10 every call, from
that CFD-sourced wind/ocean temperature. Either way climate is genuinely recomputed every step
regardless of whether a climate view is currently being rendered (see [Erosion](surface-processes.md#erosion-erosionpy),
which needs a live climate snapshot for rain/wind/humidity every step), not just on render.
`compute_climate`'s `skip_moisture=True` path (used only by `world._advance_fluid_dynamics`'s
CFD-forcing call, which consumes only elevation/is_ocean/the temperature baselines) skips the
humidity/precipitation sweep and returns those two as zeros.
Two more generation-time-fixed exceptions: `World.axial_tilt_deg` and `World.climate_density`,
both set once by `generate_world` and read again on every future step/render, since insolation
needs the former and the grid's own shape needs the latter long after generation, neither
being something to recompute per call.

**Pipeline order.** Wind needs a temperature field, but the *final* (current-advected) ocean
temperature needs currents, which need wind -- resolved by computing a pre-advection baseline
first and closing the loop only for the final consumer-facing fields:

1. **Heating index** (`compute_heating_index`, normalised, ~1 at the equator) -- `cos(lat)`
   zenith-angle law (clipped floor) at full sun (`SUNLIGHT = 1.0`), plus axial tilt: with
   tilt 0 it's the flat law; otherwise the mean of that same law over
   `AXIAL_TILT_DECLINATION_SAMPLES` declinations swept between `-tilt` and `+tilt` (the
   sub-solar latitude's annual sweep -- this model has no calendar, so it's an annual mean,
   not a season cycle). `World.solar_multiplier` scales it live. It's the temperature
   driver, not a flux. The physical top-of-atmosphere flux, `compute_insolation_w_m2`
   (daily-mean `S/pi * (h0 sin(lat) sin(dec) + cos(lat) cos(dec) sin(h0))` averaged over a
   circular orbit, `S = SOLAR_CONSTANT_W_M2 = 1361` times `solar_multiplier`: ~415 W/m² at
   the equator and ~172 at the poles at Earth's tilt), is stored as the diagnostic
   `ClimateFields.insolation_w_m2`. Temperature doesn't read it: annual sunlight alone can't
   produce Earth's polar cold (that comes from ice albedo and longwave loss, which the model
   lacks), so a W/m² mapping calibrated at tilt 23.5 swings the poles by many degrees per
   degree of tilt. Driving temperature from it needs an energy balance
   ([#522](https://github.com/adubey/mantle-bloom/issues/522)).
2. **Land temperature** = `LAND_TEMP_MIN_C + LAND_TEMP_RANGE_C * heating_index` (`-28 + 55*(·)`,
   calibrated so the equator-to-pole profile lands near `25 / 10 / -1 / -22 C` at lat
   `0 / 45 / 60 / 90` -- an earlier `-60 + 95*(·)` at a dimmed sun put the equator at ~18C
   and everything poleward of ~40 degrees below freezing) minus elevation-based lapse-rate
   cooling, kept as part of the same base-heating formula rather than a separate causal
   channel (mountains being cold is a consequence of solar heating at altitude).
3. **Ocean temperature baseline** = `WATER_TEMP_MIN_C + WATER_TEMP_RANGE_C * heating_index`
   (`-2 + 30*(·)`), a narrower range plus a freezing floor (water's greater thermal inertia)
   -- pre-advection.
4. **Wind** (`compute_wind`, m/s at 10 m; see [Surface-wind contract](#surface-wind-contract))
   -- `planetary_wind` first: the near-surface branch of the three-cell circulation, with
   direction from the latitude bands (trade winds/westerlies/polar easterlies,
   `meridional_direction_for_lat`) deflected zonally by `u = CORIOLIS_DEFLECTION_GAIN *
   sin(lat) * v`, and speed from `OCEAN_WIND_SPEED_M_S`, ERA5's 1990-2019 mean 10 m speed
   over open ocean by latitude (5.5 m/s in the doldrums, 6.6-6.7 in the trades, 8.9-9.4 at
   45-55 deg, falling to 5.9 near the poles; both hemispheres averaged). The gain of 1.8 is
   dimensionless: it is `2 * Omega / r` for an effective boundary-layer drag `r` of 8.1e-5
   s^-1, about five times Earth's, so the trades here are more meridional than ERA5's (u/v
   ~2.4). Terrain then scales speed by `_elevation_speed_factor` (down to 0.4 at 4 km). An
   additive thermal term, `GRADIENT_WIND_M_S_PER_C_PER_KM` (29 (m/s)/(degC/km)) times the
   gradient of the pre-advection land/ocean surface temperature, drives flow toward warmer
   air. That gradient is differenced across a fixed `THERMAL_GRADIENT_HALF_SPAN_DEG` (2 deg)
   either side, not across neighbouring cells, so the term doesn't change with
   `climate_density` from 1.0 up (at 0.5 a single 4 deg cell is the shortest span, and the term
   is about a fifth weaker). The banding supplies the planetary-scale structure that a gradient-only
   field doesn't produce; the gradient term is the temperature-responsive component. **Mountain
   deflection/Venturi/wake**: smooth elevation
   (Jacobi blur) before differencing into a gradient, cancel wind's into-slope component and
   redirect it tangentially with a speedup factor, ramped so gentle hills don't fully block;
   tangent side chosen by local topology (sample smoothed elevation along both perpendicular
   candidates, pick whichever is lower) -- mesoscale flow-splitting has no Coriolis-preferred
   side the way basin-scale currents do. Wake: walk backward along the (post-deflection) wind
   direction checking for upstream terrain, damping speed near the obstacle and relaxing back
   over a lookback window.
5. **Ocean currents** -- Ekman base (wind rotated by a fixed angle, hemisphere-flipped),
   redirected around coastlines by the same cancel/redirect mechanism as mountain deflection
   but with the tangent side chosen by a *fixed hemisphere sense* instead of local topology
   (real boundary currents have a Coriolis-preferred circulation direction), then smoothed
   along the coast (land-excluding Jacobi averaging, re-deflected each pass, so the effect
   propagates along a coastline rather than staying a single cell deep). **Land swirl**:
   every ocean cell gets a tangential contribution from its *nearest land cell* (`SpatialIndex`,
   nearest-cell-based rather than landmass-grouped), ramping from 0 at the coast to a peak then
   decaying with distance, direction matching the coastal deflection's hemisphere sense so
   the two agree. **Circumglobal boost**: a speedup on any row with zero land cells anywhere
   along it (a complete ocean ring) -- the stand-in for the Antarctic Circumpolar Current.
   **Wake**: the same backward-walk-and-damp structure as wind's, obstacle test is
   land-instead-of-elevation, plus a slowly drifting noise texture (deterministic in `(seed,
   elapsed_years)`, so repeated renders of the same world state don't flicker; see
   [Noise drift](#noise-drift)) standing in for turbulent mixing.
6. **Ocean swells** -- convergence (negative divergence, `np.roll` centered differences) of
   the *final* current field, weighted-sampled down to `MAX_OCEAN_SWELLS` points
   (weighted-without-replacement sampling over the convergence field).
7. **Final ocean surface temperature** -- semi-Lagrangian backward advection (single
   fixed-distance backward sample, nearest-cell) of the baseline along the final current
   field: "carried by ocean currents."
8. **Air temperature** -- the land baseline's own solar-heating formula, pulled toward the
   *nearest ocean cell's* final temperature by a distance-based (`exp` e-folding) falloff:
   "moderating effect of oceans," literally, right down to the "nearest ocean and its
   temperature" query being a `SpatialIndex` chord-distance search -- true 3D distance, so no
   pole/antimeridian special-casing is needed the way a lat/lon-tangent-plane BFS search would
   require. Land temperature itself is never moderated -- only air temperature is.
9. **Humidity** -- near-surface specific humidity in g/kg (`ClimateFields.humidity_g_kg`). Over
   ocean it's `open_water_humidity_g_kg` of the final ocean temperature:
   `MARINE_RELATIVE_HUMIDITY` (0.8) times the Clausius-Clapeyron saturation specific humidity
   at sea-level pressure (`saturation_specific_humidity_g_kg`, Magnus form), capped at
   `MAX_HUMIDITY_G_KG = 18.8` (open water at 28 C) -- ~3 g/kg over 0 C water, ~11.6 at
   20 C, close to real marine boundary-layer air. The humidity constants were converted from
   an earlier unitless index by one frozen factor, `HUMIDITY_INDEX_G_KG = 12.3` (open water
   at ~21 C), chosen so mean land and ocean precipitation stayed within ~1.5%; see
   [#522](https://github.com/adubey/mantle-bloom/issues/522). Over land it's that ocean
   moisture *plus* a local land-surface moisture source (lake/river evaporation and vegetation
   transpiration -- see "Moisture recycling" below), advected onto land by a wind-driven 2D
   sweep: a zonal pass and a meridional pass (each a sequential flow-direction walk,
   vectorized across the perpendicular axis, single-column evaporation/retention/orographic-
   dump step per iteration -- pure numpy, no `numba`), blended per-cell by each wind
   component's share of total wind magnitude. The zonal pass's sweep *direction* is the same
   fixed latitude-band lookup wind's meridional structure uses (`zonal_direction_for_lat`),
   not the literal local wind sign. Land-cell moisture (advected carry-over plus local source)
   is capped at the same `MAX_HUMIDITY_G_KG` open water saturates at -- without that cap, a long,
   uniformly-sourced land stretch (a continent-spanning rainforest belt) would compound its
   own source additively, cell after cell, toward an asymptote many multiples of any
   physically sensible humidity value; confirmed directly during development as a genuine
   runaway (mean land precipitation still climbing after ten simulated steps, land humidity
   exceeding the ocean's own maximum) before this cap was added.

   **Inland decay is a real per-km half-life, not a per-cell constant.** Each sweep step's
   carried-over moisture is discounted by `climate._retention_factor`, whose flat-land base
   rate (`_zonal_base_retention`/`_meridional_base_retention`) implements the rule of thumb
   that rainfall roughly halves a few hundred km inland (`MOISTURE_HALVING_DISTANCE_KM = 380`
   -- a little longer than the ~300 rule-of-thumb, since the CFD-sourced wind carries moisture
   inland less efficiently than the old diagnostic trade-wind field did, and a strict 300 dried
   continental interiors to near-total desert on the now-warmer planet) -- computed from each step's *actual* physical
   distance (`plates.PLANET_RADIUS_KM`-scaled degrees, `cos(lat)`-corrected for the zonal
   pass, since a step's real longitude distance shrinks toward the poles) rather than a fixed
   per-grid-cell multiplier. This matters because a fixed-per-cell retention silently decays
   inland moisture at a rate that depends on how much real distance one grid step happens to
   span -- which varies with `World.climate_density` (a lower-density world's larger cells
   cover 300km in barely more than one step) and, for the zonal pass, with latitude. An
   earlier fixed `RETENTION_PER_CELL = 0.96` was confirmed directly as the cause of humidity
   and precipitation reading *highest in continental interiors* rather than near coasts: at
   coarser densities a single step barely dented moisture even 300km inland (~95% retained,
   not the physically-expected ~50%), so land-locked interiors sat near the ocean's own
   humidity indefinitely, before any local land-surface source was even added on
   top -- unlike real Earth, where roughly 70-80% of precipitation falls over ocean and only
   20-23% over land, concentrated near coasts and windward mountain slopes rather than spread
   evenly (or worse, favoring the interior) across a continent. On-terrain wind slowdown
   (`elevation_factor`, from own-cell elevation and mountain wake) still applies as an
   *additional* multiplicative discount on top of this distance-based base rate, unchanged
   from before -- air moving slower through rough terrain loses proportionally more moisture
   to mixing independent of the distance it covered.

   **Coherent noise breaks the zonal banding.** Open-water humidity is a function of the
   insolation-driven ocean-temperature baseline, so it's very nearly a pure function of
   latitude, and both sweeps inherit those flat parallels -- visible as horizontal banding on
   the humidity map and in the precipitation baseline it scales. The same fractal gaussian
   perturbation the moisture-flux convergence uses (`_coherent_noise` -- a scale-free
   `1/k**MFC_NOISE_SPECTRAL_BETA` spectral field, correlation length
   `MFC_NOISE_CORRELATION_DEG`, drifting on its own RNG stream) is added to the
   blended humidity field at std `HUMIDITY_NOISE_STD_G_KG` (smaller than `MFC_NOISE_STD_G_KG` -- it
   perturbs the baseline everywhere, not just a belt edge), re-clipped to
   `[MIN_BACKGROUND_HUMIDITY_G_KG, MAX_HUMIDITY_G_KG]`. The orographic dump, a separate
   rain-shadow channel, is left untouched. **`MIN_BACKGROUND_HUMIDITY_G_KG`** is an irreducible
   background specific humidity -- the trace of water vapour no advective sweep drains
   completely. Without it the centre of a large cold continent reaches *exactly* zero
   humidity (the distance-decay sweeps with no local source over a frozen interior), hence
   exactly zero precipitation, which starves glacier accumulation (scaled by frozen
   precipitation, see [Glaciation](hydrology.md#glaciation-hydrologypy)) so a pole cold enough to keep ice forever
   never receives any to keep. ~0.25 g/kg is a few tens of mm/yr of baseline precipitation --
   the order of a real polar desert, enough to seed a polar ice cap over geological time.
10. **Precipitation** = `PRECIP_MM_PER_G_KG` (~122 mm/yr per g/kg) times humidity + an orographic bonus (continuous saturating
    windward-slope moisture dump, from wind blowing up-elevation) + a **Hadley/Ferrel
    moisture-flux convergence** term (`compute_moisture_flux_convergence`): the
    metric-correct spherical divergence `-div(humidity * wind)` of the CFD wind field,
    smoothed and blended toward its own per-latitude-row mean (`MFC_ZONAL_COHERENCE`) so the
    wet/dry belts read as continuous bands. Converging moisture-bearing wind adds rainfall
    (the ITCZ where the two hemispheres' trades meet, the ~50-65 deg sub-polar front);
    diverging wind multiplies the humidity baseline *down* (the subtropical highs at ~15-35
    deg, the poles under the polar cells) -- but the final field is floored at the
    `MIN_BACKGROUND_HUMIDITY_G_KG`-equivalent rainfall, so subsidence can suppress the convective
    baseline toward zero without ever driving precipitation to exactly zero (a polar plateau
    is permanently subsiding yet still accumulates snow). This is the model's zonal precipitation
    climatology -- but emergent from the winds, not a hardcoded function of latitude, so the
    bands shift and distort with the circulation (a supercontinent, an off-centre landmass, a
    monsoon dragging the ITCZ poleward over a summer continent). The convergence bonus is
    capped (`MFC_CONVERGENCE_MAX_G_KG`) for the same reason the humidity sweep is capped at
    `MAX_HUMIDITY_G_KG`: to keep the precipitation -> rainforest -> transpiration ->
    humidity recycling loop from running away along an equatorial forest belt.
    Because the row-mean blend leaves each latitude nearly flat, the belt edges would
    otherwise fall on hard parallels and show as horizontal banding in the map; a fractal
    gaussian perturbation (`_coherent_noise` -- white noise shaped by a
    `1/k**MFC_NOISE_SPECTRAL_BETA` power spectrum in the spectral domain, so it's isotropic
    and scale-free rather than one dominant bump size, std `MFC_NOISE_STD_G_KG`, correlation
    length `MFC_NOISE_CORRELATION_DEG`, drifting on its own RNG stream) added after the blend warps
    and stipples those edges the way real convergence zones meander, without moving the
    wind-derived per-row means.
    Feeds erosion and hydrology (see [Erosion](surface-processes.md#erosion-erosionpy) and [Hydrology](hydrology.md#hydrology-rivers-and-lakes-hydrologypy)), and
    -- one step later, via the moisture-recycling source above -- itself.

**Moisture recycling: rivers, lakes, and vegetation release moisture too** -- the "rain in a
rainforest" effect, where a wet, densely-vegetated region partly sustains its own
precipitation. `compute_humidity` samples the plates' own persisted `lake_depth`/
`channel_depth` fields onto the climate grid (the same nearest-neighbor resample elevation
itself already gets, see `_sample_elevation_and_crust`) to size a lake-evaporation and a
river-evaporation source; a third source, vegetation transpiration, comes from
`biomes.classify_biomes` (`VEGETATION_TRANSPIRATION_BY_BIOME`, a hand-picked weight per Köppen
class peaking at the wet-tropical / oceanic classes, near zero at ice/tundra/desert classes
and at every pelagic ocean class) applied to a *flat* classification with a broadcast latitude
row (continentality via a distance transform on `is_ocean`). Classifying vegetation needs a precipitation value, and
this step's own precipitation is exactly what transpiration itself feeds into -- so, like
every other circular coupling in this module (e.g. ocean current <-> temperature), the loop is
broken with a one-step lag: vegetation is classified from `World.climate_cache`, last step's
already-cached snapshot, not this step's still-unknown one. Zero everywhere on a world's very
first call (`world.climate_cache is None`), self-correcting after one step. A frozen surface
(`air_temperature_c` below `hydrology.FREEZE_POINT_C`) can't evaporate, so lake/river
evaporation -- but not transpiration, already near zero in any biome cold enough to freeze --
is zeroed there. This climate-grid moisture source continues to use `air_temperature_c`; RFC
0014 D3's hypsometry-based water-surface temperature is used by hydrology's lake freezing,
ice and water-budget evaporation calculations, without changing this diagnostic moisture
source (#661).

**Transpiration recycles last step's own rainfall -- it can't manufacture moisture from
nothing.** `_vegetation_transpiration_source` scales `VEGETATION_TRANSPIRATION_BY_BIOME`'s
per-biome weight by `VEGETATION_RECYCLING_FRACTION` (0.16 -- below the real Amazon-basin
quarter-to-half range, tuned down as the climate model got warmer, see the constant's own
comment) *and* by that same cell's own `prev.precipitation_mm` from `World.climate_cache`
(converted back to g/kg) -- a fraction of what actually fell there last turn, not a
flat per-biome constant. An earlier version used a fixed `VEGETATION_TRANSPIRATION_MAX` source
keyed only on biome type, with no real reservoir behind it -- confirmed directly as a real
multi-step runaway: mean land precipitation climbed turn after turn with no equilibrium,
eventually overtaking the ocean's own total. Tying the source to a fraction of real, already-
fallen rain gives the land/ocean split a genuine fixed point instead: stepping two seeds 65-80
turns past generation settles the land precipitation share near ~24% (real Earth is ~20-24%),
rather than climbing without bound toward a land-dominated one.

This also decreases the standing water it comes from, per the same request that asked for the
recycling effect in the first place: lake evaporation already shrinks `lake_depth` (lakes.py's
own water balance, a separate, unrelated mechanism computing the same physical process); river
evaporation is a new loss along `hydrology.route_downstream` (`RIVER_EVAPORATION_*`), reducing
`flow_accum` as water flows through a warm, dry stretch. That evaporation loss can't be the
same one climate.py's own source term reads, since hydrology.py runs *after* climate.py each
step (consuming its precipitation/temperature output) -- climate.py's land-surface term is
necessarily a same-step stand-in sized from the persisted channel_depth instead, not the
literal amount hydrology.py evaporates this same step.

**Scope, explicitly decided.** Kept out: river outflow feeding currents, deep currents.
Included, even though richer than a one-line causal description: axial tilt, wind's mountain
deflection/Venturi/wake, ocean currents' coastal deflection/land swirl/circumglobal
boost/wake, humidity's evapotranspiration term and lake/river climate influence, and
precipitation's zonal wet/dry banding -- the last modelled as the moisture-flux convergence
of the CFD wind field (step 10 above), not the hardcoded latitude climatology an earlier
design had ruled out. All implemented in full, not simplified down. Dropped outright: river
outflow feeding currents, the one river/lake/vegetation-climate coupling still not modeled.

**Rendering.** `render_image.py`'s `CLIMATE_VIEWS` (`temperature`, `wind`, `oceanCurrents`,
`humidity`, `precipitation`, `biome`) route to `_render_climate_view`, a separate path from
the plate-tectonics views since the data source is structurally different from the render
grid's ragged lattice. The land side of `temperature` draws the native `(npix,)` CFD state
directly; the other fields are `compute_climate_cached`'s diagnostic `(H, W)` fields,
resampled nearest-cell onto the HEALPix cells.
Heatmap views (temperature/humidity/precipitation) reuse the elevation view's
color-stop-interpolation technique with their own stop tables. Wind and ocean currents draw
super arrows, described below, and ocean currents also marks each sampled swell point with
a small circle. Temperature/humidity/precipitation additionally draw the
current coastline (see [Coastline](hydrology.md#coastline-coastlinepy)) -- a color-scale view carries no land/ocean
information on its own, unlike elevation's own hypsometric coloring. `biome` is categorical,
not a heatmap -- see [Biomes](#biomes-biomespy) below -- and (like wind/oceanCurrents) skips the
separate coastline stroke, since its own flat Ocean color already reads as a land/ocean
boundary on its own.

**Super arrows (#805).** The wind and ocean-current views draw a few long, smooth arrows
along the prevailing flow, as atlas maps of trade winds or ocean gyres do, rather than one
short arrow per cell. `flow_arrows.trace_flow_arrows` finds them on climate's
equirectangular grid; under the CFD wind model, the wind view first brings the HEALPix wind
back to that grid with `healpix_grid.resample_to_equirect`. Non-finite cells count as
invalid, so arrows stop at them. They are holes, not coasts: the coastal rule below uses the
caller's own mask, so a wind field passed as all valid never gets it.

The arrows are an interpretation of the computed field, not a plot of it. They are smoothed
for legibility, and near coasts they draw the model's coastal rule over a wider band than the
model applies it (see **Coasts**). On present-day Earth, 97% of current-arrow length in open
water lies within 45 degrees of the computed current, but only 48% inside the coastal band.
The legend says so.

1. **Cluster.** The field is smoothed with a Gaussian of `smoothing_deg` (3 degrees),
   using only valid cells: every cell for wind, ocean cells for currents. Each place is
   scored by its smoothed speed times the square of its *coherence*: the length of the mean
   vector over the mean speed, 1 where the neighbourhood flows one way and 0 where it
   cancels. Lattice points every `seed_spacing_deg` are tried in score order, so the first
   open-water seeds are the centres of the most coherent, fastest flow. Coastal impact
   points, described below, are tried before any of them.
2. **Grow.** A seed farther than `separation_deg` from every existing arrow grows into a
   streamline, forward and then backward, in `step_deg` midpoint steps on the sphere. It
   stops within `stop_deg` of another arrow, where the valid fraction drops below one half
   (a current reaching land), where the speed falls below `min_speed_fraction` of the 90th
   percentile, after turning `max_turn_deg` (130 degrees) net or `max_total_turn_deg` (200
   degrees) summed without sign, or at `max_length_deg`. Net turning is signed about the
   local vertical, so a loop is cut while an S-bend is not; the unsigned sum cuts squiggles.
   The turn limit cuts a gyre into a few arcs. Traces shorter than `min_length_deg` are
   dropped.
3. **Link.** Points every `control_spacing_deg` (6 degrees) of arc along the streamline
   become the control points of a clamped cubic B-spline, which is the arrow's path. The
   spline starts and ends on the trace's ends but only approaches the points between, so a
   wobble in the trace becomes a gentle bend, like a hand-drawn flow diagram. Where that
   would cut a corner over land, the arrow is rebuilt with control points 0.6 times as far
   apart, down to `min_control_spacing_deg`, until it stays on water. "On water" is the
   tracer's own test, the cell mask interpolated bilinearly at least 0.5, not the containing
   cell. If even the tightest spacing crosses land, the arrow is the traced path itself,
   thinned to about half a degree between points: on water, but not smoothed. On present-day
   Earth that happens to 1 of 80 current arrows.

   On present-day Earth the current arrows' kinks (more than 30 degrees of turning within 2
   degrees of arc) fall from 48, with an interpolating spline through control points 4
   degrees apart, to 7. The B-spline alone, at that spacing, gives 26; the rest comes from
   wider control spacing, the 200-degree unsigned turning cap and the wider coastal band. The
   median angle between an arrow and the computed current rises from 4.6 to 6.4 degrees.

**Coasts.** A current that meets land has to turn. The model does this in
`_deflect_into_coast`: the part of the flow aimed into land is cancelled and sent along the
coast at `DEFLECTION_SPEEDUP_FACTOR` times its speed, clockwise around land in the northern
hemisphere and anticlockwise in the southern. That happens only in ocean cells touching
land. On present-day Earth the flow one cell further out still points into the coast, and
the turn reaches less than 1 degree offshore, so an arrow traced on the smoothed field
would run into the coast and stop. Within `coast_band_deg` (3 degrees) of land, the tracer
applies the same rule to its own smoothed field. The rule's share grows from nothing at the
band's edge to all of it `coast_hold_off_deg` (1.5 degrees) from land, so arrows curve
before the coast and then run parallel to it. The coast normal comes from a smoothed
proximity to land, so the grid's stepped shoreline doesn't make arrows wiggle. In the band,
the trace steps at most `coast_step_deg`, and control points are `coast_control_spacing_deg`
apart. The speed floor and stop distance shrink across the band, to
`coast_speed_floor_fraction` and `coast_stop_fraction` of their open-water values. Turned
flow is slow more often near land (14% of cells within a degree of land on present-day
Earth, against 3% in open water), and arrows from both sides reach the same stretch of coast.

Arrows seeded in open water usually run out of length before reaching a coast, so seeding
starts at *impact points*: cells where the rule turns at least `min_impact_fraction` of the
flow, strongest first. Traced backward, an impact arrow runs out to sea along the incoming
current; traced forward, it runs along the coast. On present-day Earth this draws the
Brazil, Canary, California, Humboldt and Kuroshio-like boundary currents.

These coastal arrows show where, and which way, the model's rule turns flow. They don't show
the computed current there. Off Brazil (6 to 16 S), 76% of the band's cells flow north in the
computed field; only those within about half a degree of land run south. Yet the arrow there
runs south and is coloured warm. The model's own deflection stays a cell or two wide, and
that width is set in grid cells, so a finer climate grid narrows it.

`WIND_PARAMS` spaces wind arrows 18 degrees apart and `CURRENT_PARAMS` spaces currents 10
degrees apart. The broad, nearly zonal wind belts otherwise fill with a dense comb of
parallel arrows. Accepted arrows stamp a one-degree distance grid, so the spacing checks
take constant time.

`render_image._draw_flow_arrows` draws each arrow as a tapered body, from
`FLOW_ARROW_TAIL_WIDTH_FRACTION` of its width at the tail, with a triangular head whose base
is wider than the body. The body width grows with the square root of the arrow's mean speed,
between `FLOW_ARROW_BODY_MIN_PX` and `FLOW_ARROW_BODY_MAX_PX`. A dark halo goes under every
arrow. Arrows are drawn at `FLOW_ARROW_SUPERSAMPLE` times the image size, or
`FLOW_ARROW_SUPERSAMPLE_LARGE` above a 1920x1080 frame, and shrunk, so their edges are
smooth. A path that crosses the view's seam is cut there. If the last piece is too short
for a head, it is dropped, so the head goes on the piece before it. The globe projection
renders the view in Behrmann and samples only the facing hemisphere (`_render_globe`), which
hides far-side arrows and clips one crossing the limb. Wind arrows are `WIND_ARROW_COLOR`. A
current arrow is warm (`WARM_CURRENT_COLOR`) when more than `CURRENT_MERIDIONAL_SHARE` of
its length runs poleward and cold when as much runs equatorward; otherwise it is neutral.
The colour follows direction, not the SST anomaly, because the diagnostic SST has almost no
zonal contrast: along present-day Earth's arrows it stays within about 1 °C of each
latitude's mean.

The arrows are drawn from the solved field after the fact, so they don't change the climate
solve or its cost. On the default 0.5-degree grid, tracing takes about 70 ms for wind and
130 ms for currents on present-day Earth.

### Noise drift

The climate's three noise textures (current mixing, humidity, moisture-flux convergence) stand
for geography-scale structure, not weather. `_drifting_white_noise` makes each a pure function
of `(seed, salt, elapsed_years)`, so renders of one world state agree and saves carry no noise
state. Each passes from one independent keyframe to the next over
`CLIMATE_NOISE_DRIFT_PERIOD_YEARS` (40 Myr, about the time a plate at the median speed takes to
cross `MFC_NOISE_CORRELATION_DEG`). The cos/sin weights keep the field exactly standard normal
at every instant, so the noise's statistics don't change between keyframes. Over a step of
length Δt within one keyframe interval, the fields keep a correlation of cos(π Δt / 2T), so a 0.25 Myr step moves them about
1% of their spread, where a redraw would move them about 141% (#575). Swell positions are drawn
on the ocean-currents map only, and stay redrawn each world state.

### Biomes (`biomes.py`)

For this model, a **biome** is a broad climate-and-vegetation zone, such as a humid subtropical
region or polar ocean. Biome labels are estimated from temperature, rainfall, elevation, and
whether a cell is land or ocean. The model synthesizes seasonal patterns because it does not
calculate a full year of monthly weather.

A pure, stateless classification -- `biomes.classify_biomes(temperature_c, precipitation_mm,
elevation_m, slope, is_ocean, sea_level_m, *, lat_deg, axial_tilt_deg, continentality=None,
dist_to_land_rad=None, has_sea_ice=None)` -- assigning each land cell one of the **31
Köppen-Geiger** 3rd-level classes (`classify_koppen`) and each ocean cell one of **10 pelagic
classes** (`classify_pelagic`), with `is_ocean` settling the land/water split. `BIOME_NAMES` /
`BIOME_COLORS` are the Köppen classes first (descriptive names -- "Humid Subtropical", not
"Cfa"), then the pelagic classes; `OCEAN_IDS` is the id set of the latter.

Real Köppen keys off sub-annual quantities this model never produces -- coldest/warmest-month
temperature and the summer/winter precipitation split -- so `biomes.py` **synthesizes** them:
`seasonal_temp_amplitude` drives a mean-to-peak seasonal swing from `|lat|`, continentality
(distance inland, 0 at the coast), and `axial_tilt_deg` (a tilt-0 world gets amplitude 0, so
its `s`/`w`/`d` subtypes never occur); `_precip_season` drives a summer precipitation share
and a seasonality concentration from latitude (monsoon belt summer-wet and peaked, a narrow
subtropical dry-summer dip, mid-latitudes even), scaled by the same tilt factor. All of these
constants are visually tuned like the codebase's other openly-approximate values (e.g.
erosion.py's `RAIN_EROSION_COEFFICIENT`), calibrated so an Earth-like world lands its major
zones roughly where Earth's are -- latitude alone can't tell a west coast (Mediterranean) from
an east coast (humid) at the same latitude, so `s` is further gated on maritime
continentality and modest precipitation, and some regimes (the East-Asian-monsoon `Dw` belt)
read as their `f` sibling instead. The same `seasonal_temp_amplitude` (plus an optional relief
boost) also drives glacier melt -- see [Glaciation](hydrology.md#glaciation-hydrologypy).

**Pelagic classes** are PPOW's abiotic hierarchy rather than its Earth-geographic province
names (which can't transfer to a different planet): a thermal realm from sea-surface
temperature (polar / cold-temperate / temperate / subtropical / tropical) crossed with a
structural zone such as the coastal shelf (`dist_to_land_rad <= SHELF_RANGE_RAD`),
equatorial divergence (`|lat| <= 6` in the tropics), or the open ocean. On the maps,
`has_sea_ice` selects Polar Sea Ice when at least half the year is ice-covered.

`smooth_biome_field` computes `continentality` and coast distance from `is_ocean` via a
distance transform and runs a neighbour-vote cleanup on land cells. At the end of
`compute_climate`, it applies the half-year sea-ice mask and stores the result in
`ClimateFields.biome_ids` for Stats and cross-section colors. Map views and hex export
sample the same D6 balance and apply it to their own land and ocean masks.

#### Floating sea ice (`sea_ice.py`)

RFC 0015 D6 derives floating sea ice from annual climate. The surface-temperature proxy
`T_si` is sea-level air temperature from the land heating curve, with the climate's ice-age
cooling and the current anomaly `ocean_temperature_c − ocean_baseline_c`. Its seasonal
half-amplitude is the maritime value at the same latitude and axial tilt. The annual sinusoid
gives freezing degree-days below −1.8 °C and thawing degree-days above 0 °C.

Stefan growth is `sqrt(2 k FDD × 86,400 / (ρ_ice L_f))` metres. Annual loss combines surface
melt at the glacier ice degree-day factor (8 mm water equivalent per degree-day, converted to
ice thickness) with bottom melt from 2 W/m² of ocean heat. Ice is perennial where freezing
occurs and growth exceeds loss. Other cells that freeze are seasonal. Their ice-covered
fraction is the share of the year below −1.8 °C. The fraction is 1 for perennial ice and 0
for ice-free water.

Display samples this balance on the climate grid and applies it to floating-ocean cells.
It leaves ocean temperature, albedo, glacier storage, and sea level unchanged. At the
starting parameters G5's northern perennial edge was 8.4–8.5° equatorward of the observed
edge. The half-year Polar Sea Ice class covered 15–34 million km² per hemisphere compared
with 9–15 million km² observed. The gate applies with ice ages off. The full-cooling
results are report-only. [G5 report](../../analysis/issue548/README.md)

**Wetland and Carboniferous Forest** are no longer displayed climate classes (Köppen has no
such category), but `classify_wetland` and its constants stay: `geology.py`'s per-node coal
formation calls it directly (see [Resources and soil](surface-processes.md#resources-and-soil-geologypy-plus-volcanismpys-own-eruption-roll)). Both require
flat, low-lying land (`elevation_m > 0`, `<= WETLAND_MAX_ELEVATION_M`,
`slope <= WETLAND_MAX_SLOPE`); Carboniferous Forest is the warm
(`>= CARBONIFEROUS_MIN_TEMP_C`, aliased to `TROPICAL_TEMP_C`), very wet
(`>= CARBONIFEROUS_MIN_PRECIP_MM`, aliased to `HUMID_MM`) subtype.

**Slope** (`biomes.grid_slope`, still used by `classify_wetland` and `geology.py`) -- real
elevation difference to each cell's steeper of its north/south or east/west neighbor, divided
by that neighbor's real great-circle spacing in meters (longitude narrowed by `cos(lat)`, the
same convention `elevation_lines.iter_local_lattice` uses) -- computed on the fine Biome/Combined grid
(`_biome_fields`'s own `elevation_m`, previously unused by these two views) rather than
climate.py's coarser native grid. A different, coarser discretization than
`erosion.compute_slope`'s own node-cloud slope (used by `geology.py`, see below), but both are
genuine rise/run slopes over roughly comparable real distances (~100-125km), so
`WETLAND_MAX_SLOPE` is a shared, visually-tuned cutoff rather than two independently-fit
thresholds -- `stats.py`'s own `biome_land_fraction` reuses `grid_slope` too, against its own
coarser native climate grid, for the same reason.

No new per-step state or caching -- like `render_image.py`'s own `temperature_colors`/
`humidity_colors`, this runs fresh from whatever `climate.compute_climate_cached` already
produced, entirely inside `_render_climate_view`'s `"biome"` branch (and `_render_combined_view`
for "Combined", though Ocean/Intertidal Zone's own biome color is never actually visible there
-- see that view's own legend). Implemented with `np.select` (first-matching condition wins)
rather than chained `np.where` overwrites, so each band's cutoffs stay a self-contained,
independently checkable list instead of depending on write order to get boundary cells right.

**Combined-view shading.** `_render_combined_view` multiplies each land cell's flat Köppen
color by `biomes.biome_relative_shade_factor` -- a *continuous* brightness ramp from
`1 - BIOME_SHADE_AMPLITUDE` at a class's lowest-elevation cell to `1 + BIOME_SHADE_AMPLITUDE`
(±25%) at its highest, linear in that cell's elevation *rank among its own class's cells only*
(so a class pinned to a narrow absolute elevation band still spans the full range). Near real
peaks the result is further blended toward the elevation gradient (`RELIEF_BLEND_MAX`); ocean
cells are the pelagic-province color blended toward the hypsometric depth shade
(`OCEAN_PELAGIC_RELIEF_BLEND`), so deep basins still darken and shelves lighten while every
water cell carries its province's hue. Because that wide color spread means a pixel's *color*
no longer identifies its class, the render is **RGBA** and the per-pixel class/lake/glacier id
is carried in the alpha byte (`alpha = 255 - code`, every classified land and ocean cell now
carrying one; see `render_image.COMBINED_LAKE_ID_CODE`). `frontend/src/legendData.ts` mirrors
that id mapping by hand -- grouping the 41 classes into the ~17 1st/2nd-level legend rows --
and `MapCanvas.tsx` reads it straight off alpha for legend-click-to-highlight, then resets
alpha to opaque before display.

## Atmospheric wind solver (`fluid_dynamics.py`, `atmosphere_cfd.py`)

This solver updates wind over time using simplified fluid equations. A **solver** is a set of
numerical steps that estimates how a system changes. It does not simulate clouds or forecast
day-to-day weather; it provides a persistent wind and air-temperature field for the planetary
model.

Most of [Climate](#climate-climatepy) is *diagnostic* -- recomputed from scratch every call via
latitude-banded heuristics (Ekman currents, coastal deflection, mountain deflection),
not a real fluid solve. **Wind is the exception**: `World.atmosphere_cfd_state` is a genuine,
time-integrated **shallow-water** solve -- real Coriolis/pressure-gradient momentum physics,
explicit numerical time-stepping, real *prognostic* `u`/`v`/`eta`/`temperature_c` that persist
and evolve step to step (rather than being rebuilt every call the way `climate_cache` is), plus
a sustained latitude-banded forcing so the planetary circulation doesn't spin down.

**A shallow-water *ocean* solver (`ocean_cfd.py`) also existed** -- prognostic currents,
surface temperature, and a sediment tracer. It was **retired**: on this HEALPix grid it had no
stable operating point that produced realistic circulation (either an over-damped near-still
interior or a coastal grid-scale instability), and its sediment views had already been dropped.
Ocean currents and the current-advected surface temperature are diagnostic in `climate.py`
every step now (`compute_ocean_currents` + `advect_ocean_temperature`, see below), fed by the
CFD-solved wind.

### Always-on, not a mode

Earlier revisions gated Fluid Dynamics behind a three-way `World.fluid_mode` toggle
(`POST /worlds/{world_id}/mode`) that froze plate tectonics/climate while it was active. That's gone:
`World.atmosphere_cfd_state` is created once, by `generate_world`
(`atmosphere_cfd.init_atmosphere_cfd`, seeded from the diagnostic `compute_wind` bootstrap),
and never re-initialized again for the rest of that world's life.

**Every `POST /worlds/{world_id}/step` call advances it**, via `step_world`'s own
`_advance_fluid_dynamics`, right alongside plate tectonics/climate/erosion -- gated on
`World.simulate_climate_biomes` the same way erosion/hydrology already are (not on
`simulate_plate_movement`; wind keeps evolving even with plate movement paused), *and* on
`World.wind_model == "cfd"` -- the diagnostic wind model (see [Wind model](#wind-model-diagnostic-default-vs-cfd)
below) turns `_advance_fluid_dynamics` into a no-op.
Real atmospheric fluid dynamics needs timesteps of hours to days; plate tectonics needs
timesteps of thousands to millions of years -- reconciled by advancing the wind state by a
**fixed real-time increment per tectonics step, regardless of the tectonic `years`
requested**: `atmosphere_cfd.SECONDS_PER_TECTONIC_STEP` (one simulated day). A single
`/worlds/{world_id}/step` call covering a million tectonic years still only advances the atmosphere by one
simulated day -- an intentional decoupling.

**`refresh_forcing`** (called right before `step_atmosphere_cfd` each tectonics step) keeps the
state's terrain-derived boundary conditions -- `elevation_m`/`is_ocean`/
`equilibrium_temperature_c` -- in sync with the world's evolving plate state, while leaving the
genuinely prognostic `u`/`v`/`eta`/`temperature_c` untouched, so they keep evolving
continuously across tectonics steps rather than resetting. It's fed a `skip_moisture=True`
`compute_climate` snapshot at `World.fluid_density`'s resolution (the humidity/precipitation
sweep is dead weight for forcing that consumes only elevation/is_ocean/temperature baseline).

`climate.py`'s own `compute_wind` diagnostic still exists as the one-time cold-start
bootstrap `init_atmosphere_cfd` falls back to during `generate_world` (before
`World.atmosphere_cfd_state` exists yet) -- *and* as the full wind source whenever the
diagnostic wind model is selected, below.

### Wind model: `"diagnostic"` (default) vs `"cfd"`

`World.wind_model` (live-adjustable via the Controls window / `POST /worlds/{world_id}/controls`) picks
which wind field feeds `climate.py`:

- **`"cfd"`** -- the genuine shallow-water solve described above. At the default
  `fluid_density` this is the single most expensive piece of a `/worlds/{world_id}/step` (hundreds to
  a thousand+ CFL-stable substeps; see [Performance](#performance-and-grid-resolution)).
- **`"diagnostic"`** (default) -- skip that solve entirely. `_advance_fluid_dynamics` becomes a no-op
  (the CFD state is *kept*, just frozen, so switching back resumes from it rather than a
  cold start), and `climate.compute_climate` rebuilds wind from `compute_wind` and air
  temperature from `compute_air_temperature_diagnostic` every call -- the same closed-form
  "ABL" path the cold-start bootstrap uses, but for the whole run. `compute_air_temperature`
  (the maritime-moderation cold-start air temp) is *not* reused here: it's a poor match for
  the CFD's near-radiative-equilibrium temperature field (benchmarks at ~41% land-biome
  agreement vs the CFD, against `compute_air_temperature_diagnostic`'s ~90%).

**How close the two models are.** The diagnostic model cuts a 12-step run at
`fluid_density=2.0` from ~42 s to ~7 s (**~6x**). The CFD substep loop alone is ~15x faster
to skip, diluted by the rest of a step's fixed cost, and the multiple grows with
`fluid_density` (closer to ~1.5x at `0.5`). The two climates differ more than earlier
measurements suggested. On seed 7 at density 2 after 10 × 2 Myr steps
([`analysis/issue526`](../../analysis/issue526/README.md#agreement-with-the-cfd)), the
diagnostic model matches 62% of the CFD's land-biome map, with precipitation rel-RMS 0.52.
The precipitation gap comes from the wind: the CFD settles at 0.42-0.66x of its own target
([#530](https://github.com/adubey/mantle-bloom/issues/530)), and its convergence pattern
differs. Air temperature, the subject of
[#118](https://github.com/adubey/mantle-bloom/issues/118), accounts for part of the biome gap.
`stress_tests/test_climate.py::test_diagnostic_wind_model_tracks_the_cfd_biome_map` does not
yet compare the two models; [#529](https://github.com/adubey/mantle-bloom/issues/529) tracks
that.

**Rendering.** The `"wind"` and `"temperature"` map views normally draw
`World.atmosphere_cfd_state`'s native HEALPix arrays; under `"diagnostic"` they fall back to
`compute_climate`'s own wind/air-temperature (resampled onto the HEALPix cells like every
other climate field) so the maps reflect the model that's actually driving the sim rather
than a frozen CFD snapshot.

### Surface-wind contract

`ClimateFields.wind_u`/`wind_v` are eastward/northward wind in **m/s at 10 m above the
surface**, the reanalysis convention, whichever wind model is active. Consumers get them from
`climate.surface_wind(world, lat_deg, elevation_m, surface_temperature_c)`, which returns
`(u, v, elevation_factor)` and owns the diagnostic-vs-CFD selection
(`climate.uses_diagnostic_wind`, which the wind and temperature map views also use) so later
consumers don't repeat that test.

- **Magnitude is the mean speed.** `hypot(u, v)` is the climatological mean of the
  instantaneous speed, the quantity speed-linear processes (weathering, evaporation) need. It
  is not the length of a mean wind vector, which in the mid-latitudes is several times
  shorter: ERA5's mean vector at 30-40 deg is ~1.3 m/s against a 7.1-7.5 m/s mean speed.
- **Direction is the prevailing one.** The steady field has no transients.
- **Calibration.** Over open ocean the speed follows ERA5's zonal means
  (`OCEAN_WIND_SPEED_M_S`). On a mature world the diagnostic wind's ocean mean is ~7.0 m/s
  (ERA5 7.25). Over land the only slowdowns are elevation (`_elevation_speed_factor`) and
  mountain wakes, with no surface-roughness term, so flat lowland reads close to the ocean
  speed for its latitude, about twice ERA5's land values. The land mean therefore depends on
  how high a world's land stands: 3.1 m/s on a save averaging 3.2 km, 4.0 m/s on one averaging
  2.0 km (ERA5 3.46, or 3.02 excluding Antarctica and Greenland).
  [#534](https://github.com/adubey/mantle-bloom/issues/534) adds the roughness rule.
  [`analysis/issue526`](../../analysis/issue526/README.md) has the band-by-band comparison and
  the ERA5 extraction.
- **Other heights.** Use a neutral log profile, `u(z) = u10 * ln(z / z0) / ln(10 / z0)`,
  with roughness length `z0` ≈ 0.0002 m over open water and ≈ 0.1 m over land (grassland and
  cropland are 0.03-0.1 m; forest and towns are larger). For example, Penman's 2 m wind is
  ~0.85 × u10 over water and ~0.65 × u10 over land with `z0 = 0.1 m`. The helper is added
  with its first caller.
- **Under `"cfd"`** the solver's layer wind passes through unconverted. It is relaxed toward
  the same `planetary_wind` target but settles at 0.42-0.66x of it in every 15 deg ocean band, so CFD-mode
  consumers see weaker than 10 m speeds until
  [#530](https://github.com/adubey/mantle-bloom/issues/530) is resolved.

Wind stress on the ocean ([#234](https://github.com/adubey/mantle-bloom/issues/234)) and
open-water evaporation ([#519](https://github.com/adubey/mantle-bloom/issues/519)) are
expected to read this contract.

### The shallow-water formulation

Both solvers run on the same fixed equirectangular grid shape `climate.py` already uses (same
`(lat_deg, lon_deg, world_xyz)` shape convention, built via the same `climate.compute_climate`
pipeline), but at `World.fluid_density`'s own resolution rather than `World.climate_density`'s
-- a separate, independently choosable Advanced-settings option (same `climate.
CLIMATE_DENSITY_CHOICES` set, defaulting to match `climate_density`'s own default so an
unchanged world behaves exactly as before), letting a world keep a sharp climate/biome render
grid while running FD mode at a coarser (faster) resolution or vice versa; see
[Performance and grid resolution](#performance-and-grid-resolution) below. The solve is a two-equation shape
(`fluid_dynamics.py` holds every numerical primitive; the retired ocean solver shared them):

- **Momentum** (`u`, `v` -- east/north velocity, m/s): `du/dt = f*v - g'*d(eta)/dx + forcing_x - drag*u + nu*laplacian(u)`, symmetric for `dv/dt`. `f` is the *real* Coriolis parameter (`fluid_dynamics.coriolis_parameter`, `2*OMEGA*sin(lat)`, `OMEGA = 7.292e-5 rad/s` -- a genuine physical constant, unlike `climate.py`'s own simplified `sin(lat)` proxy, since this is an actual momentum equation) and `eta` a geopotential-height anomaly. `forcing_x` also carries the latitude-banded wind-forcing relaxation `WIND_FORCING_RELAXATION_PER_S * (u_target - u)` (see [Atmospheric Fluid Dynamics](#atmospheric-fluid-dynamics-atmosphere_cfdpy)).
- **Continuity** (`eta`): `d(eta)/dt = -div(H*(u, v))` plus a thermal-relaxation term (see [Atmospheric Fluid Dynamics](#atmospheric-fluid-dynamics-atmosphere_cfdpy) below), `H` a fixed troposphere-depth constant.
- **Advection-diffusion** of `temperature_c`, via `fluid_dynamics.semi_lagrangian_advect` -- the same backward-trace-and-sample technique `climate.py`'s own `advect_ocean_temperature`/`_sample_at_offset` already use: unconditionally stable regardless of how far `dt * speed` reaches relative to one grid cell, so advection never adds a second, stricter stability constraint on top of the gravity-wave one substep sizing is already built around.

**Reduced gravity.** Real values of `g` and layer depth give a gravity-wave speed near 200
m/s, which at planet-grid resolution forces the CFL-stable substep down near 100 seconds --
correct, but far more substeps than the large-scale wind pattern actually displayed needs to
look right. **Reduced gravity** (`atmosphere_cfd.REDUCED_GRAVITY_M_S2 = 0.5`) is the standard
technique barotropic models use to keep wave speed -- and thus substep count -- tractable
while the solver still *genuinely* integrates Coriolis/forcing/topography every substep.

**Substepping.** A UI "Step" (real seconds -- no relation to tectonic `years`) is subdivided
into as many CFL-stable substeps as the current grid spacing and reduced-gravity wave speed
demand (`fluid_dynamics.cfl_substeps`, CFL safety factor 0.4), computed fresh every call from
the grid's own real spacing (`fluid_dynamics.grid_spacing_m`, `cos(lat)`-corrected the same
way `climate.py` handles meridian convergence throughout) and the current flow speed. `dt`
always evenly divides the requested `seconds` (substep count computed first, `dt` derived
from it), and a hard ceiling (`MAX_SUBSTEPS_PER_STEP`, mirroring `main.MAX_ANIMATION_FRAMES`'s
own "bound worst-case request time" precedent) guards against a single request running
unboundedly long.

### The pole problem, and why both solvers need it solved

A fixed lat/lon grid's east-west cell spacing shrinks toward zero at the poles (`cos(lat) ->
0`) -- a real, well-known numerical challenge for exactly this kind of grid ("the pole
problem"), not specific to this codebase. Two consequences, both confirmed directly during
development:

- **CFL sizing.** If substep sizing respected the *true* spacing all the way to the pole, a
  handful of pole-adjacent cells would force an ever-smaller global timestep as grid
  resolution increases, regardless of how coarse the rest of the grid is.
- **Blow-up.** Even with substep sizing fixed, `gradient_m`/`laplacian_m`'s own `1/dx`
  (`1/dx^2` for the viscosity/diffusion terms) still explode at the pole-most rows if `dx`
  is allowed to keep shrinking -- confirmed directly: an early build stayed stable at a
  world's default (coarser) Detail setting but reliably diverged to `inf`/`NaN` within the
  first simulated day at the finest Detail setting, purely from this.

The fix (the same one real lat/lon-grid ocean/atmosphere models use, rather than a much
larger undertaking like a staggered/reduced/icosahedral grid): **`fluid_dynamics.
grid_spacing_m` clamps `dx_m` to its own value at `POLAR_FILTER_START_LAT_DEG` (75 deg) for
every row poleward of it** -- the grid's real spacing never shrinks further than that,
consistently, for every derivative *and* for CFL sizing. **`polar_zonal_filter`** blends each
row poleward of that same latitude toward its own zonal (east-west) mean, ramping to a full
zonal average at the pole-adjacent row, applied to `u`/`v`/`eta` every substep -- this is
what makes the clamp above honest: without also suppressing the *state's* own fine east-west
structure there, the raw physics would keep regenerating exactly the small-scale variation
the clamp assumes doesn't matter.

**The polar cap needs its own extra damping, too.** Removing zonal degrees of freedom near
the pole also removes the small-scale eddies that would normally dissipate momentum there, so
a merely-adequate mid-latitude drag left the zonally-averaged polar band spinning up to a
persistent, unrealistic drift under ordinary forcing (confirmed directly: sustained growth
well past any real wind-driven current, still rising after a 10-day run with nothing else on
the grid unstable). `fluid_dynamics.polar_sponge_drag_per_s` adds an extra damping *rate*
ramping up poleward of the same 75 deg latitude, on top of each solver's own ordinary drag.
Both this and ordinary drag are applied **semi-implicitly** (backward Euler for just the
linear drag term: divide by `(1 + dt*drag)` rather than subtract `dt*drag*u` outright) --
unconditionally stable regardless of how large `dt*drag` gets, which matters specifically
here: an explicit update needs `dt*drag` comfortably under 1, and confirmed directly to blow
up outright (not merely stay too energetic) once the sponge was strong enough to actually fix
the polar over-acceleration it exists to prevent.

**A related, non-polar tuning note.** The solver's own *ordinary* (non-polar) drag
(`atmosphere_cfd.SURFACE_DRAG_BASE_PER_S`) had to be tuned noticeably stronger than an initial
physically-naive guess: at high latitude generally (not
just inside the polar cap), the real Coriolis parameter is largest, which leaves a
weakly-damped system in a lightly-damped, Coriolis-dominated regime -- a persistent
near-inertial oscillation that, at too-weak a drag, hadn't decayed to a physically plausible
speed even after many simulated days. Since drag here is semi-implicit too, raising it is
never a stability risk, only a "how energetic does the flow look" tuning choice -- confirmed
directly by sweeping drag strength until sustained speeds settled into a realistic range.

### Ocean currents (retired CFD; now diagnostic in `climate.py`)

`ocean_cfd.py` was a shallow-water current solver (Coriolis + pressure-gradient momentum, a
`tau = Cd * |W| * W / MIXED_LAYER_DEPTH_M` wind stress over a near-surface mixed layer, a
temperature tracer the currents advected, and a suspended-sediment dye). On the HEALPix grid
it had no stable operating point: every drag/reduced-gravity/integration-time setting either
over-damped the interior to a near-still ~0.02 m/s or went grid-unstable at coastlines
(rogue cells, surface-height anomalies past 600 m). Fixing that properly means real
numerical-methods work (staggered C-grid, upwind advection, boundary-layer treatment).

It was removed. `climate.py`'s own `compute_ocean_currents` (Ekman base + coastal deflection +
land swirl + circumglobal boost + wake -- a stable, closed-gyre *diagnostic*, the same one that
used to be the CFD's cold-start bootstrap) runs every step now, and
`advect_ocean_temperature` carries the zonal baseline poleward along it. Current *speed* here
is a stylized, unitless quantity (wind-magnitude scale, meaningful only relative to other
cells -- direction and relative magnitude are what the map arrows and the temperature
advection use), not a physical m/s -- unchanged from how the diagnostic model always worked.

### Atmospheric Fluid Dynamics (`atmosphere_cfd.py`)

A shallow-water solve for wind and air temperature. Inputs: **Coriolis force** and
**elevation** (both baked into the momentum equation -- Coriolis directly, elevation via
orographic deflection around high terrain and a lapse-rate-cooled radiative-equilibrium
temperature target, see below).

**Humidity and precipitation are not solved here.** An earlier version carried humidity as a
prognostic wind-advected field with a flat evaporation source and a super-saturation
condensation sink; that produced a near-zero, uncalibrated precipitation field with no
orographic-lift term, which starved erosion and hydrology. Both fields moved back to
`climate.py`'s own diagnostic sweep (orographic lift + lake/river/vegetation moisture
recycling + per-km inland decay), fed by this solver's wind and the ocean solver's surface
temperature -- see [Climate](#climate-climatepy). This solver keeps only `u`/`v`/`eta`/`temperature_c`.

**Sustained prevailing wind.** The shallow-water momentum equation here has surface drag,
viscosity, and orographic damping but no term that would sustain a planetary circulation on
its own, so the bootstrap winds (`climate.compute_wind`'s latitude bands) spun down
to a near-still thermal-gradient balance within a few tectonic steps -- taking the
Ekman-forced ocean currents down with them. `(u, v)` is now additionally relaxed, in the
fast momentum pass, toward a latitude-banded target (`WIND_FORCING_RELAXATION_PER_S` toward
`climate.planetary_wind`, the same 10 m trade-wind/westerly/polar-easterly structure
`climate.compute_wind` starts from, *without* its mountain/temperature-gradient terms -- this
solver produces those itself). Steady-state planetary wind then settles at 0.42-0.66x of
the target's speeds ([#530](https://github.com/adubey/mantle-bloom/issues/530)) and holds there
step to step, while
Coriolis, the pressure-gradient/thermal term, and orographic deflection still reshape it away
from a pure zonal band.

**Thermal forcing.** `eta` (here, a geopotential-height anomaly rather than a literal sea-
surface height) relaxes toward a target proportional to the local temperature anomaly
(`ETA_TEMPERATURE_COUPLING_M_PER_C`) -- the real atmospheric "hypsometric" relationship (a
warmer air column is thicker, so upper-level geopotential height reads higher over warm
regions), standing in for a full 3D pressure/density solve the same way `climate.py`'s own
wind model already stands in for one. Temperature itself relaxes toward a radiative-
equilibrium target computed once at mode entry from `climate.compute_land_temperature`/
`compute_ocean_temperature_baseline` (frozen elevation/insolation, so this target itself
never changes mid-session) -- diabatic heating from real insolation
(`climate.compute_insolation`, reused directly) plus lapse-rate cooling with elevation,
exactly the mechanism `climate.py`'s own land-temperature formula already uses.

**Orographic deflection.** `_mountain_deflection_tendency` cancels wind's into-slope
component near high terrain and redirects a matching amount tangentially -- the same "cancel
and redirect" *shape* `climate.py`'s own `_mountain_deflection` uses, but expressed here as a
per-second *tendency* (added into `du_dt`/`dv_dt` alongside Coriolis/pressure-gradient/drag)
rather than a direct state overwrite. That distinction is required, not stylistic: an earlier
version applied the cancel-and-redirect transform (including a >1x "Venturi speedup" factor)
directly to `(u, v)` every substep, which is stable as a single diagnostic transform
(`climate.py`'s own version only ever runs once per whole climate computation) but compounds
*geometrically* when the same transform re-applies every substep to an already-redirected
velocity -- confirmed directly as a real bug during development, wind speeds diverging to
absurd values within a single UI "Step" purely from this. The tendency form (energy-neutral:
the damped magnitude is redirected exactly, no speedup factor) only ever damps a *persistent*
into-slope flow, the same stability property ordinary drag already has.

### Performance and grid resolution

The wind-solver grid resolution is set by **`World.fluid_density`** (the "Fluid dynamics
resolution" Advanced-settings choice, same `climate.CLIMATE_DENSITY_CHOICES = (0.5, 1.0, 2.0,
4.0)` set `climate_density` itself uses) -- independent of `World.climate_density`, so a world
can keep a sharp climate/biome render grid while running the wind solve at a coarser (faster)
resolution, or the reverse. Defaults to `climate.DEFAULT_CLIMATE_DENSITY = 4.0`, matching `climate_density`'s
own default, so a world generated without touching this setting behaves exactly as it did
before this option existed: a "Step" can take several seconds at the finest setting (many
hundreds of CFL-stable substeps, see `fluid_dynamics.cfl_substeps`, over a ~250k-cell grid),
an accepted trade-off rather than something silently degraded -- lowering `fluid_density`
trades that away deliberately, both by shrinking the cell count itself and, since CFL substep
count scales inversely with grid spacing, by needing fewer substeps to cover the same
requested `seconds` per step. `World.node_density` (plate terrain resolution) is
unrelated and has no bearing on either FD mode.

### Rendering

`_render_climate_view` draws the land side of `"temperature"` straight off
`World.atmosphere_cfd_state`'s own HEALPix `temperature_c`, and traces `"wind"`'s super arrows
(see [Rendering](#climate-climatepy)) from its `u`/`v`, resampled to climate's grid. Every other
field -- the ocean side of `"temperature"`, `"oceanCurrents"` (super arrows + swell markers), `"humidity"`,
`"precipitation"`, `"biome"` -- is a `climate.compute_climate_cached` diagnostic (see
[Climate](#climate-climatepy)) resampled nearest-cell onto the HEALPix cells. `render_image.render_png`
degrades to a plain background-only image if the state is somehow `None`, the same "always
renders *something* standalone" contract every other view in `VIEWS` has. The former
`"oceanCfdSediment"`/`"oceanCfdDeposition"` sediment views were removed with the ocean solver.
