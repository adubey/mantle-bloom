# 10. Tuning a world and imaginary worlds

[Back to the Simulation Model index](../simulation-model.md) · Previous: [Ledgers](ledgers.md) · Next: [Maps and inspectors](maps-and-inspectors.md)

![Elevation view of a young world. The land is still close to how it was first laid out.](../img/user-guide/lakes-rivers-world.png)

## Birth of a world at a glance

Every world starts as an act of layout. The model first places the old strong cores of continents, then divides the shell into plates around them, then gives the land a rough past. That rough past matters. A world that starts perfectly smooth would take ages to grow its first mountains, so new worlds start with relief already sketched in, as if tectonics had been running before you arrived.

The number of plates is chosen for you from the seed. Your main choices at birth are the seed itself, how much of the shell is continental, how much of the surface is land, and whether land is kept away from the poles. The same seed always makes the same starting world. Change the seed to shop for a geography you like.

A new world also gets its drainage tidied once, at birth. Some low basins in the rough relief would fill with water and spill over in the very first step. Real basins like that do not stay as deep holes. They overflow, cut an outlet and fill with sediment until water can leave. So the model fills them in before the first step, raising the ground the way sediment would, and writes the log line "Filled overflowing closed basins" with how much land it raised. A basin that would stay closed, because it is dry or sits below sea level, is left alone. New worlds also start with the groundwater and lake-sediment settings described in [Lakes and rivers](lakes-and-rivers.md#rain-that-goes-underground), which a loaded older save does not get.

Point density is the other birth choice worth knowing. Denser worlds have more, smaller tiles. They show finer coasts and rivers, and they run slower. Climate density is separate and controls how finely wind and rain are worked out.

## Painting and sketching a world

You do not have to accept a random geography. A painted world lets you place land, plates, and motions by hand, so you can ask what-if questions such as what happens when one continent rams another. An outline sketch lets you draw continent shapes in ink and have the model fill in plates beneath them.

Painted and sketched worlds are best for learning. Random worlds mix every cause at once. A painted collision isolates one cause, so when mountains rise in the painted spot and nowhere else, you know why.

## Tuning while the world runs

Tuning knobs are multipliers that make one process stronger or weaker while the world runs: more erosion, weaker volcanism, faster cooling, and so on. They do not rebuild the world. They change the rates from the next step onward.

Use one knob at a time, and write down what you changed. If you turn three knobs and the world improves, you have learned nothing about which knob helped. Turn one, step the world, and read the maps and accounts before touching another. The [Ledgers](ledgers.md) are especially useful here, because a knob that quietly creates or destroys material shows up as a growing leftover.

Knobs are for exploring, not for fixing faults. If a knob only hides a problem, the problem is still there at other settings. A good habit is to return every knob to its middle value and check that the behaviour you liked still makes sense.

## Planet parameters

You can also ask how the same model behaves on a planet unlike Earth. The Generate World dialog's
Advanced settings has a Planet section for creation-time choices, and Controls has a Planet tab for
live forcing changes. All of these are stored as physical scalars on the world, and every Earth
default short-circuits to the existing Earth-calibrated behaviour.

- **Size and gravity** (`planet_radius_km`, `surface_gravity_m_s2`) are creation-only. Radius
  scales angular-to-distance conversions, cell areas and volumes (`R²` for fixed-metre
  elevations), interior reference depths, and HEALPix/cache geometry; gravity scales the
  explicit `g` terms in plate buoyancy/drag, ice load/yield, relief pushback, and the
  crust/mantle thickness caps (`clip(g⊕/g, 0.5–2.0)`), with the Airy elevation ceiling
  following the scaled caps. Physical shelf width stays 200 km, mantle-flow and plate-rate
  bounds keep their physical cm/yr scale, the pelagic shelf band scales by `R⊕/R` in both the
  Python and Rust biome classifiers, and the cross-section arc length scales with radius so the
  angular wedge never folds over. On non-Earth worlds coastal wave/frost erosion follows the
  actual shoreline rather than the 0 m datum. Implied bulk density and rotational-breakup warnings
  are reported in Controls.
- **Atmosphere and greenhouse** (`atmosphere_pressure_bar`, `greenhouse_optical_depth`): pressure
  is a bounded seasonal heat-capacity proxy (thicker air damps seasonal temperature swings) and
  caps saturation at low pressure; greenhouse optical depth scales the calibrated sea-level
  temperature in Kelvin through the shared fourth-root radiative factor. This is a grey-atmosphere
  proxy, not a CO₂ or composition model.
- **Water inventory** (`water_inventory_multiplier`, 0–5): scales the world's reference water
  volume. 0 generates a dry, oceanless world; a live reduction below water currently trapped in
  ice or lakes is rejected. On non-default planet-parameter worlds, the budget is re-solved
  against the initialized connected ocean (and any bootstrap ice) before the t=0 snapshot, using
  the bounded spill-gap fallback; `water_inventory_residual_m3` reports any gap left. Default
  Earth worlds keep the pre-RFC path (the same ice is folded in on the first step).
- **Sunlight** (`solar_multiplier` amount, `star_temperature_k` colour): amount scales the
  calibrated baseline by the fourth root in Kelvin; star temperature sets a full-spectrum blackbody
  colour swatch, a global spectral gain and a snow/ice melt contrast applied consistently to all
  ice surfaces. 5772 K is the Sun.
- **Wobble** (`obliquity_wobble_deg`, `obliquity_wobble_period_years`): a sinusoidal obliquity
  cycle averaged over each step with complete-period splitting and one effective tilt shared by
  every tilt-dependent process and render; an Earth-like preset is ±1.2° on 41,000 yr.
- **Moons** (`moon_count`, `moon_size_earth_moons`): a tidal forcing index (`count × size³`) that
  scales coastal wave erosion only; moons do not orbit, collide, or change obliquity in MVS.
- **Day length** (`day_length_hours`, sidereal): rotation rate enters Coriolis deflection in the
  wind solvers and a bounded Hadley-edge pressure-belt latitude scaling; the diurnal cycle is
  averaged out.
- **Year length** (`year_length_earth_years`): a saturating single-pole seasonal response with
  separate land and ocean thermal time constants; at fixed sun amount annual-mean insolation is
  unchanged, so a longer year changes seasonal amplitude rather than mean temperature.

The Controls Planet tab also shows derived diagnostics (mass, implied bulk density, radiative and
pressure factors, tidal index, boiling point, water totals and Earth-ocean equivalent) and
validity warnings (boiling point, triple point, rotational breakup, implausible density). These
controls are scientifically labelled proxies for exploration, not predictions of real exoplanet
climates.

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
