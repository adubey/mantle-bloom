# 10. Tuning a world and imaginary worlds

[Back to the Simulation Model index](../simulation-model.md) · Previous: [Ledgers](ledgers.md) · Next: [Maps and inspectors](maps-and-inspectors.md)

![Elevation view of a young world. The land is still close to how it was first laid out.](../img/user-guide/lakes-rivers-world.png)

## Birth of a world at a glance

Every world starts as an act of layout. The model first places the old strong cores of continents, then divides the shell into plates around them, then gives the land a rough past. That rough past matters. A world that starts perfectly smooth would take ages to grow its first mountains, so new worlds start with relief already sketched in, as if tectonics had been running before you arrived.

The number of plates is chosen for you from the seed. Your main choices at birth are the seed itself, how much of the shell is continental, how much of the surface is land, and whether land is kept away from the poles. The same seed always makes the same starting world. Change the seed to shop for a geography you like.

A new world also gets its drainage tidied once, at birth. Some low basins in the rough relief would fill with water and spill over in the very first step. Real basins like that do not stay as deep holes. They overflow, cut an outlet and fill with sediment until water can leave. So the model fills them in before the first step, raising the ground the way sediment would, and writes the log line "Filled overflowing closed basins" with how much land it raised. A basin that would stay closed, because it is dry or sits below sea level, is left alone. New worlds also start with the groundwater and lake-sediment settings described in [Lakes and rivers](lakes-and-rivers.md#rain-that-goes-underground), which a loaded older save does not get.

Point density is the other birth choice worth knowing. Denser worlds have more, smaller tiles. They show finer coasts and rivers, and they run slower. Climate density is separate and controls how finely wind and rain are worked out. Ocean solver resolution is a third choice: its standard setting is smooth on the map and fastest, while the high setting runs the ocean on a finer grid for sharper coastal currents and sea temperature at a higher solve cost.

## ETOPO Earth

In **Premade worlds**, choose **ETOPO Earth** to open a local Earth save.
The simulator looks for **ETOPO Earth v3** first, then v2. If neither is
available, it builds Earth from the built-in coastline and relief data.

V3 starts with the same terrain and 66 plates as v2. It adds sinking slabs at
29 plate contacts near reconstructed trenches. The trenches guide where the
slabs start and which way they dip. The simulator estimates the buried rock
and its pull. [How v3 was built](../../analysis/issue1317/README.md) explains
which parts of the reconstruction carry over.

## Painting and sketching a world

You do not have to accept a random geography. A painted world lets you place land, plates, and motions by hand, so you can ask what-if questions such as what happens when one continent rams another. An outline sketch lets you draw continent shapes in ink and have the model fill in plates beneath them.

Painted and sketched worlds are best for learning. Random worlds mix every cause at once. A painted collision isolates one cause, so when mountains rise in the painted spot and nowhere else, you know why.

## Pangaea at 200 Ma

Choose **Pangaea (200 Ma)** under **Premade worlds** to start 200 million
years ago. The [Merdith reconstruction](https://zenodo.org/records/13635864)
places the coastlines and the plates beneath both land and sea. At a trench,
the map tells the model which plate dives under its neighbour. Along a
continental rift the rock starts weaker, so it takes less stretching to
break it. The model estimates how much slab has already sunk and how much
the rock has stretched.

Once you start the clock, the forces in the simulation move the plates.
You can [compare a 200-million-year run with modern Earth](../model-comparisons.md#could-pangaea-split-into-todays-continents).

## Tuning while the world runs

Tuning knobs are multipliers that make one process stronger or weaker while the world runs: more erosion, weaker volcanism, faster cooling, and so on. They do not rebuild the world. They change the rates from the next step onward.

Use one knob at a time, and write down what you changed. If you turn three knobs and the world improves, you have learned nothing about which knob helped. Turn one, step the world, and read the maps and accounts before touching another. The [Ledgers](ledgers.md) are especially useful here, because a knob that quietly creates or destroys material shows up as a growing leftover.

Knobs are for exploring, not for fixing faults. If a knob only hides a problem, the problem is still there at other settings. A good habit is to return every knob to its middle value and check that the behaviour you liked still makes sense.

## Planet parameters

You can also ask how the same model behaves on a planet unlike Earth. The Generate World dialog's
Advanced settings has a Planet section for creation-time choices, and Controls has a Planet tab for
live forcing changes. All of these are stored as physical scalars on the world, and every Earth
default short-circuits to the existing Earth-calibrated behaviour.

- **Size and gravity** (`planet_radius_km`, `surface_gravity_m_s2`) can be changed on a live
  world; a gravity increase that would leave columns over the thickness caps is refused. Radius
  scales angular-to-distance conversions, cell areas and volumes (`R²` for fixed-metre
  elevations), interior reference depths, and HEALPix/cache geometry; gravity sets the
  atmosphere's scale height, moisture-column mass and thermal wind forcing, and scales the
  explicit `g` terms in plate buoyancy/drag, ice load/yield, relief pushback, and the
  crust/mantle thickness caps (`clip(g⊕/g, 0.5–2.0)`), with the Airy elevation ceiling
  following the scaled caps. Physical shelf width stays 200 km, mantle-flow and plate-rate
  bounds keep their physical cm/yr scale, the pelagic shelf band scales by `R⊕/R` in both the
  Python and Rust biome classifiers, and the cross-section arc length scales with radius so the
  angular wedge never folds over. On non-Earth worlds coastal wave/frost erosion follows the
  actual shoreline rather than the 0 m datum. Implied bulk density and rotational-breakup warnings
  are reported in Controls.
- **Atmosphere and greenhouse** (`atmosphere_pressure_bar`, `greenhouse_optical_depth`): surface
  pressure sets air density, the wind's pressure field and the moisture column (see
  [wind and rain](wind-and-rain.md#air-pressure-and-gravity)), and through a bounded proxy damps
  seasonal temperature swings in thicker air; greenhouse optical depth scales the calibrated sea-level
  temperature in Kelvin through the shared fourth-root radiative factor. This is a grey-atmosphere
  proxy, not a CO₂ or composition model.
- **Water inventory** (`water_inventory_multiplier`, 0–5): scales the world's reference water
  volume. 0 generates a dry, oceanless world; a live reduction below water currently trapped in
  ice or lakes is rejected. With non-default original RFC 0025 settings, the budget is re-solved
  against the initialized connected ocean (and any bootstrap ice) before the t=0 snapshot, using
  the bounded spill-gap fallback. `water_inventory_residual_m3` reports any gap left.
  Generated worlds at default settings reconcile their seed ice on the first step.
  Before initial drainage, mountains at least 2,500 m high and above sea level
  get 150 m of seed ice if local air is at or below −3 °C and water permits.
  The temperature now includes the height difference from the climate cell
  to each node. This can add ice on higher peaks and remove it on lower slopes
  compared with an earlier build of the same seed.
  When a [surface raster accompanies the bed](../../bin/debug/build_earth_save.py),
  generation instead reconciles water at initialization. It uses measured
  surface minus bed above 5 m. The supplied bed already carries the ice.
  After excluding floating columns, the builder estimates how far the bed
  would rebound without the ice using the [usual load law](glaciers.md).
  It records the depression so an unchanged load leaves the bed and air
  temperature unchanged. It drops ice if the crust cannot support the
  inferred height or connected water would still be deeper than 500 m
  after rebound. Enclosed depressions can hold ice. The builder leaves
  bare terrain bare and keeps the accepted profile for initial drainage.
  Redistribution starts on the first glacier solve after initialization.
- **Sunlight** (`solar_multiplier` amount, `star_temperature_k` colour): amount scales the
  calibrated baseline by the fourth root in Kelvin; star temperature sets a full-spectrum blackbody
  colour swatch, a global spectral gain and a snow/ice melt contrast applied consistently to all
  ice surfaces. 5772 K is the Sun.
- **Wobble** (`obliquity_wobble_deg`, `obliquity_wobble_period_years`): a sinusoidal obliquity
  cycle averaged over each step with complete-period splitting and one effective tilt shared by
  every tilt-dependent process and render; an Earth-like preset is ±1.2° on 41,000 yr.
- **Moons** control wave erosion and the [lunar equilibrium range](#moons-tides-and-wobble).
  Optionally let them damp or amplify the configured wobble.
- **Day length** (`day_length_hours`, sidereal): rotation rate enters Coriolis deflection in the
  wind solvers and a bounded Hadley-edge pressure-belt latitude scaling; the diurnal cycle is
  averaged out.
- **Year length** (`year_length_earth_years`): a saturating single-pole seasonal response with
  separate land and ocean thermal time constants; on a circular orbit annual-mean insolation is
  unchanged at fixed sun amount. Single-orbit sea-ice growth and melt scale with the orbital
  period and the [heat that open water can store](oceans.md), while glacier and lake-ice rates stay
  on the Earth-year clock.
- **Orbit** (`eccentricity`, `perihelion_longitude_deg`): fixed-perihelion elliptical orbit proxy
  (`e ∈ [0, 0.2]`, `ϖ ∈ [0, 360°]`, Earth `0.0167, 282.9°`). `solar_multiplier` is the
  semi-major-axis flux, so annual-mean insolation includes Kepler's `1/sqrt(1−e²)`. Seasonal
  temperature amplitudes combine obliquity and the direct annual eccentric flux harmonic via a
  continuous correlation factor `c(φ)` and a global-envelope cap; precipitation seasonality
  remains tilt-only, solstice wind/moisture snapshots stay circular, and there is no calendar
  or precession cycle (deferred after failing the melt-quadrature gate in #1290).

The Controls Planet tab also shows derived diagnostics (mass, implied bulk density, radiative and
pressure factors, tidal index, boiling point, water totals and Earth-ocean equivalent) and
validity warnings (boiling point, triple point, rotational breakup, implausible density). These
controls are scientifically labelled proxies for exploration, not predictions of real exoplanet
climates.

### Moons, tides and wobble

Move a moon twice as far away and its tide falls to one eighth. Double its radius
at the same density and the tide grows eightfold. In **Generate → Advanced** or
**Controls → Planet**, choose 0–4 identical moons (`moon_count`, default 1), each with
a radius of 0–2 times the Moon’s (`moon_size_earth_moons`, default 1). They share one
centre-to-centre distance (`moon_distance_km`), from half to twice the
[Earth–Moon mean of 384,400 km](https://science.nasa.gov/moon/by-the-numbers/).
This keeps even the largest planet’s radius below 9% of the separation for the
leading-order tidal approximation. The model does not check orbital stability.

**Tidal forcing.** [`planet.tidal_index`](../../backend/app/planet.py) adds the
contributions as if all moons lined up. At fixed density mass scales with radius cubed.
For radius ratio `s` and distance `d` in km, `T = moon_count × s³ × (384400 / d)³`.
Earth gives 1, a moonless world gives 0 and the largest setting gives 256.
The wave part of coastal erosion scales by `min(4, 0.5 + 0.5 log₂(1 + T))`.
Controls warns above the original range of 0–32 and when the multiplier reaches
4× at T = 127. The tide does not enter the frost formula directly, though cooler seas can shift frost
erosion slightly.

**Tidal ocean mixing.** Stronger tides stir warm surface water into the cold water
below, so only the excess over Earth's tide (`T` above 1) adds
[vertical mixing](oceans.md#tidal-mixing). Removing the Moon, or moving it farther
away, leaves this part of the ocean exactly as it is on Earth.

**Lunar equilibrium range.** The high-to-low difference on a rigid planet with a
uniform ocean is `tidal_range_m = 1.5 × GM × R² × T / (g × 384400000³)`.
Use planet radius `R` in metres, surface gravity `g` in m/s² and
[the Moon’s GM](https://ssd.jpl.nasa.gov/sats/phys_par/) of 4.9028 × 10¹² m³/s².
The factor 1.5 is the difference between the peak (+1) and trough (−½) of the
[degree-two tidal potential](https://austides.com/wp-content/uploads/The_Oceanography_of_Tides.pdf#page=13).
Earth gives about 0.536 m. This diagnostic stays hypothetical on dry worlds.
It omits solar tides, basin geometry, resonance and orbital phases. It moves no water
and predicts no local shoreline. Distance and coupling alone leave the water
initialization method unchanged.

**Moon influence on wobble.** Set a nonzero wobble amplitude to see an effect.
`moon_wobble_coupling` is a dimensionless strength `c` from 0 (off) to 1 (full).
[`planet.effective_wobble`](../../backend/app/planet.py) multiplies both the configured
amplitude and period by `1 + 0.5 × c × (1 − T)/(1 + T)`. The fraction centres the
response on Earth and keeps each change within 50%. The proxy does not resolve
spin resonances. A tidal index above 1 damps and shortens the cycle. Below 1,
it amplifies and lengthens the cycle. Doubling planet radius alone quadruples the
range in metres but leaves the index and wobble unchanged. T = 1 or c = 0 preserves both
inputs, and zero amplitude always stays zero.

The adjusted amplitude stays within 0–45° and the period within 500–1,500,000 Earth
years. At full influence without moons, ±4° over 40,000 years becomes ±6° over
60,000 years. Live edits recompute phase from elapsed Earth years, so the current
tilt may jump. The solver clips tilt to 0–90° before averaging it over the last step.
Saves keep the configured inputs, so loading never applies the multiplier twice.

## Loading and saving a world

A saved world keeps the plates, their tiles, and everything written on the tiles: height, water, ice, channels, and more. Weather answers are worked out again after loading, so a freshly loaded world needs one step before its rivers and ice settle against the current rain, as explained in [Lakes and rivers](lakes-and-rivers.md).

A world with climate and biomes off saves no weather, because it would describe land that has since moved. Such a world opens with climate off, whatever the save held, and if you turn climate back on it waits for one step. A world with climate on keeps its weather only if it was worked out for the land as it stands; if it cannot be shown to be, the loaded world also waits for one step.

Old saves keep working as the model grows. New fields start at sensible empty values in old worlds rather than breaking the load. If an old world looks strangely empty of lakes or ice at first open, step it once before judging it. Imaginary worlds you paint yourself save and load exactly like grown ones, so an experiment can be kept, shared, and resumed.

## Limitations of a made-up world

Planet radius and surface gravity scale geometry, cell areas/volumes, interior depths, explicit gravity terms and crust/mantle caps; rock makeup, heat flow and erosion coefficients remain Earth-like and are not rescaled with planet size or gravity. Forcing controls (atmosphere, greenhouse, star colour/amount, water, wobble, moons, day and year) are live-editable proxies, not a full radiative-transfer, tidal or N-body model.

Coastal wave/frost erosion and marine depth processes use the actual shoreline datum on
non-Earth geometry/water worlds; Earth geometry/water keeps the legacy 0 m datum as a parity
shim, so unrelated forcing controls such as moon count cannot move the band. Moving the
sea-level slider sets `water_inventory_multiplier` to the resulting budget ratio, so even an
Earth-geometry world leaves the legacy datum once the slider has moved. Making the actual
shoreline datum unconditional is a follow-up with an accepted Earth-parity break.

The model also starts from a ready-made planet. It does not simulate the early solar system: no cooling from a molten start, no forming Moon, and no planetary impacts, whether the giant impact that made Earth's Moon or the asteroid that ended the dinosaurs. Worlds begin with plates and relief already in place, as described above, and history runs forward from there.

## Atmosphere mode and surface albedos

Planet generation and the live **Controls → Planet** tab expose two atmosphere modes: **manual** (direct `atmosphere_pressure_bar` and effective grey optical depth `greenhouse_optical_depth`) and **composition** (`co2_ppm` and non-CO₂ `background_pressure_bar`, mapped to effective optical depth and total surface pressure through a documented first-order proxy with validity warnings outside its calibrated range). The Earth default stays bit-identical at 400 ppm CO₂ and 1.0128447 bar background pressure.

Five surface classes (**ground**, **vegetation**, **ocean**, **snow**, **ice**) each take independent **short-band** (400–700 nm) and **long-band** (>700 nm) albedos. Default Earth values give exact unity spectral gains at 5772 K so unchanged worlds stay bit-identical.

## The range view is not a world

The mountain-range view is not a world and is not supposed to be one. It saves nothing and shares nothing with the planet simulation. It is its own small tuning bench. Its sliders set how fast the plates converge, which way the wind blows, how much rain falls, and how warm the air is. Because it runs fast and saves nothing, it is the safest place to build intuition before tuning a whole planet. Start with the exercises in [Glaciers](glaciers.md) and [Lakes and rivers](lakes-and-rivers.md).

## Try it

Make two worlds from nearby seeds with the same settings. Step both the same span. Note which features differ wildly, such as continent shape, and which stay similar, such as how wet the windward coasts are. The first kind is luck of the layout. The second kind is the physics showing through.
