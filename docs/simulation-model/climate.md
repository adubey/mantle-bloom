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
**prognostic** field is stored and advanced through time. CFD-layer winds and air
temperature are prognostic. Seasonal surface winds, ocean currents and moisture fields
are diagnostic. Seasonal winds drive currents and moisture in every wind mode; CFD wind
and air-temperature state is used by CFD views and the CFD air-temperature path. This
distinction matters when comparing map layers with saved simulation state.

## HEALPix seasonal wind diagnostic

RFC 0022 G1 has a standalone HEALPix wind diagnostic in
`bin/debug/rfc0022_healpix_g1.py`, with native pressure and drag kernels in
`backend/rust/src/healpix_wind_probe.rs`. The diagnostic computes static seasonal winds
on the HEALPix grid, including a smooth spherical pressure field, roughness-dependent drag
and a synthetic ridge partition. It does not supply production climate fields. Its inputs,
measurements and limitations are recorded in [analysis/issue1085/README.md](../../analysis/issue1085/README.md).

## Climate (`climate.py`)

The climate module samples each step's plate surface onto a latitude–longitude grid.
The default density 4 uses a 360 × 720 interface. Ocean currents and display fields use
that grid, while the wind and moisture solvers work on nested equal-area HEALPix grids.

| Climate density | Surface wind nside | Moisture nside |
| --- | ---: | ---: |
| 0.5, 1 | 32 | 32 |
| 2, 4, 8 | 128 | 64 |

1. Sample terrain and water depth. Use hydrology's connectivity-aware ocean mask so
   enclosed depressions below sea level remain land. The wind grid classifies a pixel as
   ocean at 50% overlap, and the moisture grid takes the majority of its wind pixels,
   resolving ties as ocean.
2. Apply the heating index and solar multiplier to the two temperature baselines.
   Elevation adds a 6.5 °C/km lapse rate over land. Ice-age cooling lowers both baselines.
   The physical annual insolation in W/m² is a separate diagnostic.
3. Solve the two solstice surface winds, or solve once at zero tilt. The wind balance
   combines broad thermal pressure anomalies, latitude-dependent pressure belts,
   roughness-dependent drag, and blocking by terrain. Average and rotate the seasonal
   vectors onto the latitude–longitude grid.
4. Compute currents and sample swells. Advect baseline sea-surface temperature upstream
   along the currents, then transfer the result to HEALPix by wet overlap. Only uncovered
   fine pixels whose parent moisture cell is ocean borrow the nearest ocean temperature;
   land-parent pixels do not need projected SST.
5. Solve the vapor and cloud columns and effective precipitation for each solstice.
   Open ocean supplies evaporation. Lakes and channels add a depth-scaled inland
   water fraction where the seasonal land temperature is above freezing. At nside 64,
   distribute effective rain to the four nside 128 children with normalized inverse
   condensation weights. Transfer rainfall to the interface by area and convert the
   mean vapor column to specific humidity in g/kg.
6. Combine the fields into a latitude–longitude snapshot and classify the surface biomes.
   Air temperature uses the CFD layer in CFD mode, the diagnostic diffusion model in
   diagnostic mode, and maritime moderation before the CFD state exists.

### Moisture recycling

Vegetation recycling follows RFC 0022's H2 fallback. Current land temperature and the
previous step's moisture-grid rain determine Köppen classes and assign recycling
fractions of 0.30, 0.18, 0.07 or 0. The first solve without moisture history uses zero
recycling. Hydrology receives the annual effective rainfall as mm/year and owns the
surface-water reservoirs. The atmospheric solve accounts for recycled vapor in its own ledger.

The climate cache keeps the moisture-grid rainfall and the earlier rainfall used to
compute it. Refreshes at the same simulation time reuse the earlier input. Default
and exact saves preserve the history. Compact saves rebuild climate with an empty
history, and saves that predate the seasonal solver start recycling after a solve.
CFD forcing calls keep the same seasonal winds, currents and temperatures.
They bypass SST projection and LFPM and return zero humidity and precipitation. Their
forcing snapshot still computes winds, currents, swells and SST as needed by the CFD
forcing state.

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
every step (`compute_ocean_currents` and `advect_ocean_temperature`), driven by the annual
seasonal surface wind vector.

### Always-on, not a mode

Earlier revisions gated Fluid Dynamics behind a three-way `World.fluid_mode` toggle
(`POST /worlds/{world_id}/mode`) that froze plate tectonics/climate while it was active. That's gone:
`World.atmosphere_cfd_state` is created once, by `generate_world`
(`atmosphere_cfd.init_atmosphere_cfd`, using the climate bootstrap snapshot),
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

### Wind model: `"diagnostic"` (default) vs `"cfd"`

The selection controls air temperature and whether the shallow-water atmosphere advances.
The annual climate and its ocean and moisture coupling use the seasonal surface winds in
both modes. The atmospheric layer remains available to the CFD wind and temperature map paths.

### Surface-wind contract

Annual climate returns the mean eastward and northward surface wind vector in m/s.
Ocean circulation uses that vector. The moisture solve uses each season's effective wind
speed for evaporation and its vector for transport. The CFD layer's speeds remain in
the CFD display and forcing paths.

### The shallow-water formulation

The solver runs on a HEALPix grid (`healpix_grid.build`) whose resolution comes from
`World.fluid_density`, a separate Advanced-settings option from `World.climate_density`
(`healpix_grid.NSIDE_CHOICES` maps densities 0.5, 1 and 2 to `nside` 16, 32 and 64). A world
can therefore keep a sharp climate and biome grid while running the wind solve at a coarser
(faster) resolution, or the reverse; see
[Performance and grid resolution](#performance-and-grid-resolution) below. The solve is a two-equation shape
(`fluid_dynamics_healpix.py` holds the HEALPix stencils; `fluid_dynamics.py` holds the Coriolis parameter and substep sizing):

- **Momentum** (`u`, `v` -- east/north velocity, m/s): `du/dt = f*v - g'*d(eta)/dx + forcing_x - drag*u + nu*laplacian(u)`, symmetric for `dv/dt`. `f` is the *real* Coriolis parameter (`fluid_dynamics.coriolis_parameter`, `2*OMEGA*sin(lat)`, `OMEGA = 7.292e-5 rad/s` -- a genuine physical constant, unlike `climate.py`'s own simplified `sin(lat)` proxy, since this is an actual momentum equation) and `eta` a geopotential-height anomaly. `forcing_x` also carries the latitude-banded wind-forcing relaxation `WIND_FORCING_RELAXATION_PER_S * (u_target - u)` (see [Atmospheric Fluid Dynamics](#atmospheric-fluid-dynamics-atmosphere_cfdpy)).
- **Continuity** (`eta`): `d(eta)/dt = -div(H*(u, v))` plus a thermal-relaxation term (see [Atmospheric Fluid Dynamics](#atmospheric-fluid-dynamics-atmosphere_cfdpy) below), `H` a fixed troposphere-depth constant.
- **Advection-diffusion** of `temperature_c`, by a semi-Lagrangian backward trace over the HEALPix cells (`fluid_dynamics_healpix.semi_lagrangian_advect`, inlined in the atmosphere step kernel) -- the same backward-trace-and-sample technique `climate.py`'s own `advect_ocean_temperature`/`_sample_at_offset` already use: unconditionally stable regardless of how far `dt * speed` reaches relative to one grid cell, so advection never adds a second, stricter stability constraint on top of the gravity-wave one substep sizing is already built around.

**Reduced gravity.** Real values of `g` and layer depth give a gravity-wave speed near 200
m/s, which at planet-grid resolution forces the CFL-stable substep down near 100 seconds --
correct, but far more substeps than the large-scale wind pattern actually displayed needs to
look right. **Reduced gravity** (`atmosphere_cfd.REDUCED_GRAVITY_M_S2 = 0.5`) is the standard
technique barotropic models use to keep wave speed -- and thus substep count -- tractable
while the solver still *genuinely* integrates Coriolis/forcing/topography every substep.

**Substepping.** A UI "Step" (real seconds -- no relation to tectonic `years`) is subdivided
into as many CFL-stable substeps as the current grid spacing and reduced-gravity wave speed
demand (`fluid_dynamics.cfl_substeps`, CFL safety factor 0.4), computed fresh every call from
the grid's shortest neighbour distance divided by `CFL_STENCIL_SAFETY_DIVISOR`
(`fluid_dynamics_healpix.min_spacing_m`) and the current flow speed. `dt`
always evenly divides the requested `seconds` (substep count computed first, `dt` derived
from it), and a hard ceiling (`MAX_SUBSTEPS_PER_STEP`, mirroring `main.MAX_ANIMATION_FRAMES`'s
own "bound worst-case request time" precedent) guards against a single request running
unboundedly long.

### Poles and drag

HEALPix pixels have equal area, and neighbour spacing stays bounded at every latitude, so the
solver needs no polar spacing clamp, zonal filter or sponge drag. Those belonged to the retired
equirectangular solver and were removed with its stencils
([#1043](https://github.com/adubey/mantle-bloom/issues/1043)). Substep sizing uses the
shortest neighbour distance anywhere on the grid (`fluid_dynamics_healpix.min_spacing_m`).

Drag is applied **semi-implicitly**: the momentum update divides by `(1 + dt*drag)` rather
than subtracting `dt*drag*u`, which is stable for any `dt*drag`. The per-pixel drag is
`SURFACE_DRAG_BASE_PER_S` plus an orographic term that grows with elevation up to
`MOUNTAIN_OBSTACLE_ELEVATION_M` (`atmosphere_cfd.step_atmosphere_cfd`).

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

The CFD state carries wind, layer height and temperature. The seasonal HEALPix LFPM
solve supplies humidity and precipitation for [annual climate](#climate-climatepy).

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
