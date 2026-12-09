# Climate and atmospheric flow

[Back to the Simulation Model index](../simulation-model.md).

Climate describes how sunlight, terrain, air, and water shape temperature, wind, and rain.
The simulator resolves seasonal wind and moisture from the current terrain, then
uses annual fields to drive surface processes over a geological step.

![A conceptual landscape with callouts for wind and clouds, rainfall, a dry rain-shadow side, ocean currents, and cold polar climate.](../img/issue-514/climate-landscape-annotated.svg)

*Conceptual climate landscape. The arrows identify features that help explain the model's
connected climate effects; this is not a simulation render.*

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
   roughness-dependent drag, and blocking by terrain. The blocking calculation uses
   sea-surface height for ocean pixels and terrain height for land pixels. Average
   and rotate the seasonal vectors onto the latitude–longitude grid.
4. Compute currents and sample swells. Advect baseline sea-surface temperature upstream
   along the currents, then transfer the result to HEALPix by wet overlap. Only uncovered
   fine pixels whose parent moisture cell is ocean borrow the nearest ocean temperature;
   land-parent pixels do not need projected SST.
5. Solve lower-boundary and free-troposphere vapor and cloud reservoirs, then sum their
   effective precipitation for each solstice.
   Open ocean supplies evaporation. Lake and channel depths supply an inland wet
   fraction where the seasonal land temperature is above freezing. The fraction is
   the sum of lake depth divided by 20 m and channel depth divided by 50 m, capped
   at one and averaged from the wind grid. At nside 64,
   distribute effective rain to the four nside 128 children with normalized inverse
   condensation weights. Transfer rainfall to the interface by area and convert the
   mean vapor column to specific humidity in g/kg.
6. Combine the fields into a latitude–longitude snapshot and classify the surface biomes.
   Horizontal diffusion mixes annual land air temperature for hydrology, erosion,
   and biomes. LFPM evaluates seasonal land temperature on its own grid.

### Vertically layered moisture (`climate_moisture.py`)

Each HEALPix moisture cell carries vapor and cloud water in two atmospheric reservoirs.
Surface evaporation enters the lower reservoir. Both reservoirs use the same condensation
and fallout rules; rain from both is added before the existing conservative transfers to
the wind and consumer grids. The layer graph uses separate horizontal transport rates,
with wind scales of `0.7` and `1.6` applied to the production seasonal surface wind. A
column-continuity projection balances their combined horizontal air flux. Its remaining
lower-layer divergence drives conservative vertical air exchange; a `100,000 s` shallow
mixing time adds vapor exchange between the layers. Cloud water follows vertical air
exchange but does not take part in shallow vapor mixing.

The two-layer structure uses a fixed lower air-mass share of `0.425` within the existing
`2,400 kg/m²` column. These fixed ratios and the shared surface-wind direction are a
production approximation: the model does not yet calculate a vertical wind profile or
seasonal layer temperatures. Both layers inherit the column's terrain, convergence and
marine condensation modifier rather than calculating separate layer forcing. The values
`0.7`, `1.6`, `0.425` and `100,000 s` were selected on the single Earth snapshot; they are
exploratory settings, not independent physical constraints. The structure is represented by
`MoistureLayerStructure`; `SINGLE_LAYER_MOISTURE` keeps the previous one-column solver
available for paired comparisons. In the production Earth snapshot, this partially improves
the ocean/land rainfall partition compared with the previous production solver, but still
over-rains coastal land, under-rains deep inland, and scores lower on major-group Köppen
agreement. It is not a reproduction of the separate longer-rainout diagnostic in
[#1107](https://github.com/adubey/mantle-bloom/issues/1107).

This production option retains LFPM's existing linear vapor-cloud exchange. The humidity-aware
condensation rule and 1% background branch selected in the #1107 longer-rainout experiment are
not part of this change; the diagnostic's two-layer rainfall values therefore do not describe
this production implementation.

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
A climate-density change that alters the moisture grid also starts with zero recycling.

### Moisture diagnostics

Run [`measure_climate_fields.py`](../debugging/scripts-water-ice.md#measure_climate_fieldspy)
with `--myr 0` to inspect a saved world's current climate. It reports annual rainfall
in mm/year over land, ocean and the globe using the consumer grid's ocean mask. The
LFPM report includes the per-season evaporation and effective-rain ledger, water
residence time, and ocean shares on the moisture solve grid. Separate residuals track
the transfer to wind-grid children and the remap to the consumer grid. The same
snapshot supplies the G3b regional means and coastal contrasts.

### Rendering

Temperature, humidity, precipitation, wind and ocean currents share the cached
latitude–longitude `ClimateFields`. The renderer samples scalars and backdrops on
HEALPix cells at the seasonal wind model's nside, 32 or 128 according to climate
density. The renderer shares the base grid with the wind solver and gives each cell
a footprint of at least one pixel before clipping. Temperature displays annual land
air temperature, advected sea-surface temperature over open ocean, and ice-surface
temperature over glaciers and perennial sea ice. The three heatmaps draw the current
[coastline](hydrology.md#coastline-coastlinepy).
The biome view evaluates biome classes directly on its finer display grid.

**Super arrows (#805).** The wind and ocean-current views draw a few long, smooth arrows
along the prevailing flow, as atlas maps of trade winds or ocean gyres do, rather than one
short arrow per cell. `flow_arrows.trace_flow_arrows` finds them on climate's
latitude–longitude grid using its annual wind and current vectors. Non-finite cells
terminate a streamline. The ocean mask adds a coastal rule for currents.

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
its length runs poleward and cold when as much runs equatorward; otherwise it is neutral
(`NEUTRAL_CURRENT_COLOR`, a pale aqua, so it stays distinct from the white wind arrows where
both are shown). The app draws these arrows as the Wind and Ocean currents map overlays over
the Elevation, Biome and Elevation & Biome maps (`map_overlays.py`, #1132), not as views of
their own.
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

### Surface-wind contract

Annual climate returns the mean eastward and northward surface wind vector in m/s.
Ocean circulation uses that vector. The moisture solve uses each season's effective
wind speed for evaporation and its vector for transport. Currents combine Ekman
turning, coastal deflection, land swirl, circumglobal enhancement, and a lee wake.
The current field's relative magnitude guides map arrows and SST advection.

## Legacy atmosphere settings

Both API values for `wind_model` use annual seasonal climate. The API also accepts
the historical `fluid_density` setting at generation. The loader discards any
saved `AtmosphereCFDState` while preserving the world and its climate snapshot. The
standalone legacy solver and data type live in `hydroclimate/atmosphere_cfd.py`.
See [save compatibility](../save-compatibility.md#8-version-5-saves).
