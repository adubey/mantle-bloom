// Legend content for every /worlds/{world_id}/render map view -- rendered client-side (see Legend.tsx)
// rather than baked into the PNG server-side the way it used to be (see backend
// app/render_image.py's own "No server-side legend" comment). None of this is actually
// data-dependent (the color stops/symbols are fixed per view, not derived from world state),
// so a plain static table keyed on MapView is enough -- no new API endpoint needed. Kept in
// sync by hand with render_image.py's own color constants, the same relationship
// elevationColor.ts used to have before it was deleted in favor of server-side rendering
// (see that module's docstring) -- this is the one place that duplication is back, and only
// for the legend's own display, not for the actual map coloring.
//
// The elevation gradient's ticks are in meters *relative to the current sea level*, not an
// absolute figure -- render_image.py's elevation_colors shifts its stops by
// World.sea_level_m (see main.py's /worlds/{world_id}/controls), so "0" on this static bar always means
// "at whatever sea level currently is," accurate regardless of that live-adjustable value
// without this legend needing to know it.

import type { FaultKind, GlobeField, MapView } from "./api";
import { LAKE_COLOR_RGB, RIVER_COLOR_RGB, SEA_COLOR_RGB } from "./generatedConstants";
import type { MapOverlay } from "./mapOverlays";

export type SwatchKind = "line" | "square" | "circle" | "ring" | "arrow" | "arc";

export interface LegendSymbol {
  kind: SwatchKind;
  color: string;
  outline?: string;
  label: string;
}

export interface GradientStop {
  value: number;
  color: string;
}

export interface LegendTick {
  value: number;
  label: string;
}

export interface LegendGradient {
  min: number;
  max: number;
  stops: GradientStop[];
  ticks: LegendTick[];
}

export interface LegendSpec {
  title: string;
  gradient?: LegendGradient;
  // For a view that needs more than one independent ramp at once (e.g. "nodeAge"'s separate
  // added/removed ramps) -- rendered as one labeled GradientBar per entry, alongside (or
  // instead of) the single `gradient` above.
  gradients?: { label: string; gradient: LegendGradient }[];
  symbols: LegendSymbol[];
  // A sentence on how to read the view, shown under the symbols (e.g. where the drawing is
  // an interpretation rather than the computed field).
  note?: string;
}

const rgb = (r: number, g: number, b: number) => `rgb(${r}, ${g}, ${b})`;
const rgba = (r: number, g: number, b: number, a: number) => `rgba(${r}, ${g}, ${b}, ${a})`;

// --- Colors, ported from render_image.py (see that module for the authoritative values). ---

const RIVER_COLOR = rgb(...RIVER_COLOR_RGB);
const LAKE_COLOR = rgb(...LAKE_COLOR_RGB);
const SEA_COLOR = rgb(...SEA_COLOR_RGB);
const GLACIER_COLOR = rgb(255, 255, 255);
const COASTLINE_COLOR = rgb(235, 235, 235);
const SYMBOL_COLOR = rgb(200, 205, 215);
const WIND_ARROW_COLOR = rgb(230, 230, 255);
// Ocean currents are coloured by actual SST along each streamline (#234).
const WARM_CURRENT_COLOR = rgb(255, 95, 65);
const COLD_CURRENT_COLOR = rgb(70, 150, 255);
const MILD_CURRENT_COLOR = rgb(120, 225, 180);
// map_overlays.PLATE_BOUNDARY_RGB and ISOLINE_RGB (#1132).
const PLATE_BOUNDARY_COLOR = rgb(255, 92, 196);
const ISOLINE_COLOR = rgb(246, 246, 246);
// MOUNTAIN_OVERLAY_RGB / PLAINS_PLATEAU_OVERLAY_RGB -- the Elevation view's own
// "Mountains" / "Plains & Plateaus" toggle rows (see Legend.tsx). The actual map overlay is a
// translucent wash over the hypsometric colour (TERRAIN_OVERLAY_ALPHA), not this flat swatch
// colour -- the swatch is just these same RGBs at full opacity, for legibility at this size.
const MOUNTAIN_OVERLAY_COLOR = rgb(196, 64, 56);
const PLAINS_PLATEAU_OVERLAY_COLOR = rgb(214, 188, 74);

// _ELEVATION_STOP_E / _ELEVATION_STOP_RGB (now in app/elevation_palette.py).
const ELEVATION_GRADIENT: LegendGradient = {
  min: -11000,
  max: 9000,
  stops: [
    { value: -11000, color: rgb(10, 10, 40) },
    { value: -4000, color: rgb(15, 40, 110) },
    { value: -1500, color: rgb(40, 110, 190) },
    { value: -200, color: rgb(110, 170, 210) },
    { value: 0, color: rgb(200, 210, 150) },
    { value: 200, color: rgb(90, 150, 60) },
    { value: 1200, color: rgb(170, 160, 90) },
    { value: 3000, color: rgb(120, 90, 60) },
    { value: 6000, color: rgb(195, 188, 178) },
    { value: 9000, color: rgb(222, 217, 210) },
  ],
  ticks: [
    { value: -8000, label: "-8k" },
    { value: -4000, label: "-4k" },
    { value: 0, label: "0" },
    { value: 4000, label: "4k" },
    { value: 8000, label: "8k" },
  ],
};

// _TEMPERATURE_STOP_C / _TEMPERATURE_STOP_RGB.
const TEMPERATURE_GRADIENT: LegendGradient = {
  min: -60,
  max: 30,
  stops: [
    { value: -60, color: rgb(255, 255, 255) },
    { value: -45, color: rgb(148, 0, 211) },
    { value: -30, color: rgb(75, 0, 130) },
    { value: -15, color: rgb(0, 0, 255) },
    { value: 0, color: rgb(0, 200, 0) },
    { value: 10, color: rgb(255, 255, 0) },
    { value: 15, color: rgb(255, 140, 0) },
    { value: 20, color: rgb(255, 0, 0) },
    { value: 30, color: rgb(0, 0, 0) },
  ],
  ticks: [
    { value: -60, label: "-60°" },
    { value: 0, label: "0°" },
    { value: 10, label: "10°" },
    { value: 20, label: "20°" },
    { value: 30, label: "30°" },
  ],
};

// map_overlays.HUMIDITY_STOP_G_KG / HUMIDITY_STOP_RGB, with the wash's opacity ramp
// (HUMIDITY_ALPHA, square-root in the value) so dry reads as clear here as it does on the map.
const HUMIDITY_GRADIENT: LegendGradient = {
  min: 0,
  max: 20,
  stops: [
    { value: 0, color: rgba(255, 210, 220, 0.05) },
    { value: 2, color: rgba(255, 150, 180, 0.29) },
    { value: 6, color: rgba(250, 80, 130, 0.46) },
    { value: 12, color: rgba(225, 35, 95, 0.63) },
    { value: 20, color: rgba(175, 15, 70, 0.8) },
  ],
  ticks: [
    { value: 0, label: "0" },
    { value: 4, label: "4" },
    { value: 8, label: "8" },
    { value: 16, label: "16" },
  ],
};

// map_overlays.PRECIPITATION_STOP_MM / PRECIPITATION_STOP_RGB, with PRECIPITATION_ALPHA's ramp.
const PRECIPITATION_GRADIENT: LegendGradient = {
  min: 0,
  max: 6000,
  stops: [
    { value: 0, color: rgba(215, 180, 255, 0.04) },
    { value: 1000, color: rgba(170, 110, 255, 0.32) },
    { value: 3000, color: rgba(125, 60, 245, 0.52) },
    { value: 6000, color: rgba(90, 30, 200, 0.72) },
  ],
  ticks: [
    { value: 0, label: "0" },
    { value: 2000, label: "2000" },
    { value: 6000, label: "6000" },
  ],
};

// biomes.BIOME_NAMES / biomes.BIOME_COLORS, in the same order (the 31 Köppen-Geiger land
// classes -- descriptive names, internal 3rd-level detail -- then the 10 pelagic ocean
// classes). Kept as raw [r, g, b] tuples (not just CSS strings) and exported for each legend
// row's own swatch color (see groupSwatchColor) and for combinedIdCode's index lookup below --
// not for pixel matching: both the Biome and Combined views now blend a boundary cell's color
// toward its runner-up class (see backend app/render_image.py's _biome_blend_rgb), so a pixel
// is no longer reliably any single one of these colors. Both views instead carry the
// *dominant* class id in the render's alpha channel (see combinedIdCode / highlightTargetFor
// below) for click-to-highlight. Hand-synced with biomes.py, same precedent this file always
// had with render_image.py's color constants.
export const BIOME_RGB_ENTRIES: [string, [number, number, number]][] = [
  ["Tropical Rainforest", [26, 51, 21]],
  ["Tropical Monsoon", [34, 66, 29]],
  ["Tropical Savanna", [74, 92, 44]],
  ["Tropical Savanna (Dry Summer)", [92, 103, 52]],
  ["Hot Desert", [176, 141, 99]],
  ["Cold Desert", [150, 136, 104]],
  ["Hot Semi-Arid", [156, 134, 78]],
  ["Cold Semi-Arid", [124, 128, 82]],
  ["Hot-Summer Mediterranean", [150, 138, 66]],
  ["Warm-Summer Mediterranean", [128, 136, 76]],
  ["Cold-Summer Mediterranean", [112, 126, 86]],
  ["Humid Subtropical (Dry Winter)", [94, 116, 54]],
  ["Subtropical Highland", [100, 122, 66]],
  ["Cold Subtropical Highland", [106, 124, 80]],
  ["Humid Subtropical", [58, 96, 44]],
  ["Oceanic", [72, 104, 56]],
  ["Subpolar Oceanic", [92, 112, 76]],
  ["Mediterranean Continental (Hot Summer)", [132, 126, 80]],
  ["Mediterranean Continental (Warm Summer)", [124, 124, 84]],
  ["Mediterranean Subarctic", [120, 122, 92]],
  ["Extremely Cold Mediterranean Subarctic", [128, 126, 104]],
  ["Monsoon Continental (Hot Summer)", [96, 110, 56]],
  ["Monsoon Continental (Warm Summer)", [104, 116, 68]],
  ["Monsoon Subarctic", [116, 118, 84]],
  ["Extremely Cold Monsoon Subarctic", [128, 122, 100]],
  ["Hot-Summer Humid Continental", [84, 104, 52]],
  ["Warm-Summer Humid Continental", [100, 114, 66]],
  ["Subarctic (Boreal)", [122, 112, 80]],
  ["Extremely Cold Subarctic", [140, 128, 100]],
  ["Tundra", [150, 152, 132]],
  ["Ice Cap", [234, 238, 240]],
  ["Tropical Open Ocean", [7, 17, 43]],
  ["Subtropical Gyre", [4, 12, 36]],
  ["Equatorial Divergence", [14, 40, 78]],
  ["Tropical Coastal Waters", [34, 82, 122]],
  ["Temperate Open Ocean", [10, 26, 58]],
  ["Temperate Shelf", [30, 70, 106]],
  ["Cold-Temperate Open Ocean", [18, 42, 72]],
  ["Cold-Temperate Shelf", [38, 74, 104]],
  ["Polar Ocean", [32, 62, 94]],
  ["Polar Sea Ice", [226, 233, 237]],
];

const RGB_BY_LABEL = new Map(BIOME_RGB_ENTRIES.map(([label, tuple]) => [label, tuple]));

// The legend shows 1st-level Köppen groups split by selected 2nd-level distinctions (and the
// pelagic classes by thermal realm), not all 41 internal classes. Each group lists the class
// labels (from BIOME_RGB_ENTRIES) it covers; a click highlights every member. `swatch` is the
// representative member whose color the legend row shows.
interface BiomeGroup {
  label: string;
  swatch: string;
  members: string[];
}

const LAND_GROUPS: BiomeGroup[] = [
  { label: "Tropical Rainforest", swatch: "Tropical Rainforest", members: ["Tropical Rainforest", "Tropical Monsoon"] },
  { label: "Tropical Savanna", swatch: "Tropical Savanna", members: ["Tropical Savanna", "Tropical Savanna (Dry Summer)"] },
  { label: "Desert", swatch: "Hot Desert", members: ["Hot Desert", "Cold Desert"] },
  { label: "Semi-Arid Steppe", swatch: "Hot Semi-Arid", members: ["Hot Semi-Arid", "Cold Semi-Arid"] },
  {
    label: "Mediterranean",
    swatch: "Hot-Summer Mediterranean",
    members: ["Hot-Summer Mediterranean", "Warm-Summer Mediterranean", "Cold-Summer Mediterranean"],
  },
  {
    label: "Humid Subtropical",
    swatch: "Humid Subtropical",
    members: ["Humid Subtropical", "Humid Subtropical (Dry Winter)"],
  },
  {
    label: "Subtropical Highland",
    swatch: "Subtropical Highland",
    members: ["Subtropical Highland", "Cold Subtropical Highland"],
  },
  { label: "Oceanic", swatch: "Oceanic", members: ["Oceanic", "Subpolar Oceanic"] },
  {
    label: "Humid Continental",
    swatch: "Warm-Summer Humid Continental",
    members: [
      "Hot-Summer Humid Continental",
      "Warm-Summer Humid Continental",
      "Mediterranean Continental (Hot Summer)",
      "Mediterranean Continental (Warm Summer)",
      "Monsoon Continental (Hot Summer)",
      "Monsoon Continental (Warm Summer)",
    ],
  },
  {
    label: "Subarctic (Boreal)",
    swatch: "Subarctic (Boreal)",
    members: [
      "Subarctic (Boreal)",
      "Extremely Cold Subarctic",
      "Mediterranean Subarctic",
      "Extremely Cold Mediterranean Subarctic",
      "Monsoon Subarctic",
      "Extremely Cold Monsoon Subarctic",
    ],
  },
  { label: "Tundra", swatch: "Tundra", members: ["Tundra"] },
  { label: "Ice Cap", swatch: "Ice Cap", members: ["Ice Cap"] },
];

// Coldest-first, so "Sea Ice" and "Polar Ocean" sit right after land's "Ice Cap" in
// BIOME_GROUPS -- the two frozen biomes (Ice Cap, Sea Ice) end up adjacent, and the whole
// ocean block stays contiguous next to them (see BIOME_GROUPS).
const OCEAN_GROUPS: BiomeGroup[] = [
  { label: "Sea Ice", swatch: "Polar Sea Ice", members: ["Polar Sea Ice"] },
  { label: "Polar Ocean", swatch: "Polar Ocean", members: ["Polar Ocean"] },
  {
    label: "Cold-Temperate Seas",
    swatch: "Cold-Temperate Open Ocean",
    members: ["Cold-Temperate Open Ocean", "Cold-Temperate Shelf"],
  },
  { label: "Temperate Seas", swatch: "Temperate Open Ocean", members: ["Temperate Open Ocean", "Temperate Shelf"] },
  {
    label: "Tropical Seas",
    swatch: "Tropical Open Ocean",
    members: ["Tropical Open Ocean", "Subtropical Gyre", "Equatorial Divergence", "Tropical Coastal Waters"],
  },
];

const BIOME_GROUPS: BiomeGroup[] = [...LAND_GROUPS, ...OCEAN_GROUPS];

const groupSwatchColor = (g: BiomeGroup): string => {
  const t = RGB_BY_LABEL.get(g.swatch)!;
  return rgb(t[0], t[1], t[2]);
};

const COASTLINE_SYMBOL: LegendSymbol = { kind: "line", color: COASTLINE_COLOR, label: "Coastline" };

// Resources view -- see backend app/render_image.py's RESOURCE_LAND_BACKDROP_RGB/
// RESOURCE_OCEAN_BACKDROP_RGB/COAL_COLOR_RGB/OIL_GAS_COLOR_RGB/MINERAL_COLOR_RGB.
const RESOURCE_LAND_COLOR = rgb(82, 76, 68);
const RESOURCE_OCEAN_COLOR = rgb(22, 32, 48);
const COAL_COLOR = rgb(28, 24, 22);
const OIL_GAS_COLOR = rgb(92, 56, 14);
const MINERAL_COLOR = rgb(175, 62, 205);

// Speckle / coastal-dither debug view -- see backend app/render_image.py's SPECKLE_* constants
// (_SPECKLE_STOP_F / _SPECKLE_STOP_RGB, SPECKLE_*_BACKDROP_RGB, SPECKLE_FLAG_RGB). The
// gradient runs over the coastal-dither fraction (share of a near-sea-level node's nearest
// neighbours on the opposite side of the waterline), 0 = clean coast, ~0.5 = checkerboard.
const SPECKLE_LAND_COLOR = rgb(54, 58, 46);
const SPECKLE_OCEAN_COLOR = rgb(24, 34, 52);
const SPECKLE_FLAG_COLOR = rgb(255, 0, 200);
const SPECKLE_GRADIENT: LegendGradient = {
  min: 0,
  max: 1,
  stops: [
    { value: 0.0, color: rgb(60, 130, 90) },
    { value: 0.2, color: rgb(150, 180, 70) },
    { value: 0.35, color: rgb(240, 205, 70) },
    { value: 0.5, color: rgb(240, 140, 50) },
    { value: 1.0, color: rgb(230, 50, 50) },
  ],
  ticks: [
    { value: 0, label: "Clean" },
    { value: 0.5, label: "Dither" },
    { value: 1, label: "Isolated" },
  ],
};

// geology.py's own soil_fertility_colors stops (_SOIL_STOP_V / _SOIL_STOP_RGB) -- fertility
// is already a [0, 1] score (sqrt(mineral_content * organic_content)), not a physical unit.
const SOIL_QUALITY_GRADIENT: LegendGradient = {
  min: 0,
  max: 1,
  stops: [
    { value: 0.0, color: rgb(168, 150, 120) },
    { value: 0.15, color: rgb(150, 120, 80) },
    { value: 0.35, color: rgb(120, 90, 55) },
    { value: 0.6, color: rgb(80, 58, 36) },
    { value: 1.0, color: rgb(35, 26, 18) },
  ],
  ticks: [
    { value: 0, label: "Barren" },
    { value: 1, label: "Rich" },
  ],
};

// Hand-synced with backend render_image.py's _ELEV_REASON_RGB and elevation_lines.py's
// ELEV_CHANGE_LABELS (index == ELEV_CHANGE_* code) -- the "Last elevation change" debug view
// (_render_elev_reason_view): one flat colour per process that last moved a node's elevation.
// Kept as raw [label, [r, g, b]] tuples (like BIOME_RGB_ENTRIES) so Legend-click-to-highlight
// can exact-RGB-match a clicked swatch against the view's decoded pixels -- that view draws
// every cell as exactly one of these colours (coastline overlay aside), so tolerance 0 picks
// a process's cells out with no server round-trip.
export const ELEV_REASON_RGB_ENTRIES: [string, [number, number, number]][] = [
  ["Unchanged since generation", [112, 112, 120]],
  ["Continental collision uplift", [150, 28, 28]],
  ["Legacy far-field collision uplift", [198, 120, 110]],
  ["Subduction-arc uplift", [214, 118, 40]],
  ["Oceanic trench subsidence", [86, 44, 110]],
  ["Transform pressure ridge", [198, 160, 30]],
  ["Divergent rift / ridge", [22, 150, 130]],
  ["New crust at spreading edge", [24, 110, 96]],
  ["Volcanic eruption", [232, 50, 40]],
  ["Erosion (worn down)", [150, 90, 50]],
  ["Sediment deposition", [60, 140, 200]],
  ["Coastal planation / infill", [122, 190, 226]],
  ["Submarine erosion / sediment", [28, 80, 140]],
  ["Glacial flattening", [212, 232, 244]],
  ["Lake / basin siltation", [70, 200, 176]],
  ["Fault: normal (graben)", [120, 190, 90]],
  ["Fault: reverse (thrust)", [176, 60, 90]],
  ["Fault: strike-slip", [230, 190, 70]],
  ["Volcanic plain", [224, 130, 24]],
  ["Lateral magma transport deposit", [232, 90, 190]],
];

const ELEV_REASON_ENTRIES: LegendSymbol[] = ELEV_REASON_RGB_ENTRIES.map(
  ([label, [r, g, b]]) => ({ kind: "square", color: rgb(r, g, b), label }),
);

// render_image.py's geomorph_colors stops (_GEOMORPH_STOP_M / _GEOMORPH_STOP_RGB) -- this
// step's net per-node elevation change in metres, a diverging scale centred on 0 (warm =
// the step net-lowered a node, cool = it net-raised one), clamped past +-60 m/step.
const GEOMORPH_GRADIENT: LegendGradient = {
  min: -60,
  max: 60,
  stops: [
    { value: -60, color: rgb(120, 42, 20) },
    { value: -20, color: rgb(206, 96, 44) },
    { value: -4, color: rgb(224, 200, 170) },
    { value: 0, color: rgb(232, 232, 232) },
    { value: 4, color: rgb(168, 206, 214) },
    { value: 20, color: rgb(52, 132, 184) },
    { value: 60, color: rgb(18, 52, 112) },
  ],
  ticks: [
    { value: -60, label: "-60 m" },
    { value: 0, label: "0" },
    { value: 60, label: "+60 m" },
  ],
};

// render_image.py's overlap_age_colors stops (_OVERLAP_AGE_STOP_MYR / _OVERLAP_AGE_STOP_RGB) --
// how long (Myr) each still-overlapping node has been sitting on top of another plate,
// pale where fresh (transient), magenta where stuck for tens of Myr. Clamped at 60 Myr.
const OVERLAP_AGE_GRADIENT: LegendGradient = {
  min: 0,
  max: 60,
  stops: [
    { value: 0, color: rgb(250, 244, 190) },
    { value: 2, color: rgb(252, 205, 120) },
    { value: 10, color: rgb(232, 126, 74) },
    { value: 30, color: rgb(196, 52, 96) },
    { value: 60, color: rgb(120, 20, 110) },
  ],
  ticks: [
    { value: 0, label: "0" },
    { value: 30, label: "30 My" },
    { value: 60, label: "60+ My" },
  ],
};

// render_image.py's gap_age_colors stops (_GAP_AGE_STOP_MYR/_GAP_AGE_STOP_RGB) -- the
// overlapAge view's second layer: how long (Myr) a still-uncovered lattice cluster
// (gaps.GapTrack) has persisted. A disjoint cool teal/blue ramp so it's never confusable with
// OVERLAP_AGE_GRADIENT's own warm yellow-to-magenta ramp even on the same map. Clamped at 60 Myr.
const GAP_AGE_GRADIENT: LegendGradient = {
  min: 0,
  max: 60,
  stops: [
    { value: 0, color: rgb(200, 245, 240) },
    { value: 2, color: rgb(120, 220, 210) },
    { value: 10, color: rgb(50, 170, 190) },
    { value: 30, color: rgb(20, 100, 160) },
    { value: 60, color: rgb(10, 40, 100) },
  ],
  ticks: [
    { value: 0, label: "0" },
    { value: 30, label: "30 My" },
    { value: 60, label: "60+ My" },
  ],
};

// render_image.py's node_added_colors/node_removed_colors stops (_NODE_ADDED_STOP_*/
// _NODE_REMOVED_STOP_*) -- the "Added/Removed Points" (nodeAge) debug view's two independent
// ramps. Deliberately disjoint hues from OVERLAP_AGE_GRADIENT (and from each other) so all
// three debug views stay visually unambiguous. Both clamped at 20 Myr.
const NODE_ADDED_GRADIENT: LegendGradient = {
  min: 0,
  max: 20,
  stops: [
    { value: 0, color: rgb(255, 250, 200) },
    { value: 1, color: rgb(255, 200, 90) },
    { value: 5, color: rgb(230, 120, 30) },
    { value: 20, color: rgb(150, 60, 10) },
  ],
  ticks: [
    { value: 0, label: "0" },
    { value: 20, label: "20+ My" },
  ],
};

const NODE_REMOVED_GRADIENT: LegendGradient = {
  min: 0,
  max: 20,
  stops: [
    { value: 0, color: rgb(210, 240, 255) },
    { value: 1, color: rgb(120, 200, 240) },
    { value: 5, color: rgb(50, 120, 210) },
    { value: 20, color: rgb(20, 40, 110) },
  ],
  ticks: [
    { value: 0, label: "0" },
    { value: 20, label: "20+ My" },
  ],
};

// Biome and Combined's shared per-pixel *dominant* class id, carried in the render's alpha
// channel (see backend app/render_image.py's COMBINED_LAKE_ID_CODE comment): alpha = 255 -
// code, where code is a class's index in BIOME_RGB_ENTRIES + 1 (that order matches backend
// biomes.BIOME_NAMES, same hand-sync precedent as BIOME_RGB_ENTRIES itself -- every classified
// cell carries one, land Köppen and ocean pelagic alike), one of the water overlay codes
// below (Combined only), or 0 for a gap between cells. MapCanvas.tsx reads this straight
// off each pixel's alpha byte -- exact, no RGB match -- so both views' colors are free to
// blend across a boundary (and Combined's to additionally span a wide shaded-relief range)
// with click-to-highlight still picking out a single, never-tied dominant class per pixel (see
// biomes.MIN_DOMINANT_SHARE).
const COMBINED_LAKE_ID_CODE = BIOME_RGB_ENTRIES.length + 1;
const COMBINED_SEA_ID_CODE = BIOME_RGB_ENTRIES.length + 3;

function biomeIdCode(label: string): number | null {
  const idx = BIOME_RGB_ENTRIES.findIndex(([l]) => l === label);
  return idx < 0 ? null : idx + 1;
}

function groupFor(label: string): BiomeGroup | undefined {
  return BIOME_GROUPS.find((g) => g.label === label);
}

export interface PaletteEntry {
  label: string;
  colors: [number, number, number][];
}

// Two ways to pick out a clicked swatch's pixels (see MapCanvas.tsx's applyHighlight):
//   - `palette` + `tolerance`: nearest-neighbor RGB match across every classifiable label
//     (the elevReason debug view -- every pixel is exactly one of ELEV_REASON_RGB_ENTRIES,
//     tolerance 0).
//   - `idCodes`: exact match on the per-pixel dominant-class id carried in the alpha channel
//     (Biome and Combined -- see biomeIdCode above). When set, `palette`/`tolerance` are unused.
export interface HighlightTarget {
  selected: string;
  palette: PaletteEntry[];
  tolerance: number;
  idCodes?: number[];
}

// Resolves a clicked legend group label to a HighlightTarget for the three clickable views
// (see Legend.tsx). A legend row is a 1st/2nd-level group covering several internal classes,
// so a click highlights every member: Biome and Combined both match on the members'
// alpha-channel id codes (see biomeIdCode above -- both views carry the same dominant-class
// coding), including the Ice Cap and Sea Ice groups.
export function highlightTargetFor(view: MapView | GlobeField, label: string): HighlightTarget | null {
  if (view === "elevReason") {
    // The "Last elevation change" view draws every cell as exactly one _ELEV_REASON_RGB
    // colour (the coastline overlay aside, which matches no entry) -- nearest-neighbour
    // across the whole palette at tolerance 0 (it has no alpha-encoded id).
    if (label === "Coastline") return null;
    const palette: PaletteEntry[] = ELEV_REASON_RGB_ENTRIES.map(([l, c]) => ({ label: l, colors: [c] }));
    return { selected: label, palette, tolerance: 0 };
  }
  if (view === "combined" && label === "Lake") {
    return { selected: label, palette: [], tolerance: 0, idCodes: [COMBINED_LAKE_ID_CODE] };
  }
  if (view === "combined" && label === "Salt Sea") {
    return { selected: label, palette: [], tolerance: 0, idCodes: [COMBINED_SEA_ID_CODE] };
  }

  const group = groupFor(label);
  if (!group) return null;

  if (view === "biome" || view === "combined") {
    const idCodes = group.members
      .map((m) => biomeIdCode(m))
      .filter((c): c is number => c !== null);
    if (idCodes.length === 0) return null;
    return { selected: label, palette: [], tolerance: 0, idCodes };
  }
  return null;
}

// The "Plates & Faults" view is client-drawn (PlatesAndFaults.tsx), not a classified PNG, so
// its legend can't use the pixel-matching HighlightTarget path above. Instead a clicked
// fault-type row resolves to one FaultKind and the component haloes that regime's strands +
// systems and dims everything else. Only the three fault rows are clickable -- "Plate
// outline", "Coastline" and the activity markers stay read-only.
export function faultKindForLegendLabel(label: string): FaultKind | null {
  switch (label) {
    case "Fault: normal (graben)":
      return "normal";
    case "Fault: reverse (thrust)":
      return "reverse";
    case "Fault: strike-slip":
      return "strike_slip";
    default:
      return null;
  }
}

// "Plates & Faults" legend row that isolates the craton layer (see App.tsx / PlatesAndFaults.tsx),
// the same click-to-isolate gesture as the fault-type rows above.
export const CRATON_LEGEND_LABEL = "Cratons (red = predate run, orange = formed)";

export function legendFor(view: MapView | GlobeField): LegendSpec | null {
  switch (view) {
    case "elevation":
      return {
        title: "Elevation (m)",
        gradient: ELEVATION_GRADIENT,
        symbols: [
          { kind: "line", color: RIVER_COLOR, label: "River" },
          { kind: "square", color: LAKE_COLOR, label: "Lake" },
          { kind: "square", color: SEA_COLOR, label: "Salt Sea" },
          { kind: "square", color: GLACIER_COLOR, label: "Perennial ice" },
          // Toggle rows, not click-to-highlight swatches -- see Legend.tsx's own special-case
          // handling of these two labels on this view (showMountains/showPlainsPlateaus props,
          // independent checkboxes rather than legendFor's usual single-select highlight).
          { kind: "square", color: MOUNTAIN_OVERLAY_COLOR, label: "Mountains" },
          { kind: "square", color: PLAINS_PLATEAU_OVERLAY_COLOR, label: "Plains & Plateaus" },
        ],
      };
    case "platesAndFaults":
      // Colours match PlatesAndFaults.tsx's KIND_RGB / EARTHQUAKE_RGB / VOLCANO_RGB and the
      // _ELEV_REASON_RGB fault stops. Plate outlines are drawn in each plate's own palette
      // colour, so the legend just names the boundary symbol generically.
      return {
        title: "Plates & Faults",
        symbols: [
          { kind: "line", color: SYMBOL_COLOR, label: "Plate outline" },
          { kind: "line", color: rgb(176, 60, 90), label: "Fault: reverse (thrust)" },
          { kind: "line", color: rgb(120, 190, 90), label: "Fault: normal (graben)" },
          { kind: "line", color: rgb(230, 190, 70), label: "Fault: strike-slip" },
          { kind: "circle", color: rgb(255, 180, 70), label: "Recent earthquake (size ∝ magnitude)" },
          { kind: "circle", color: rgb(255, 120, 40), label: "Volcano (filled = active)" },
          // render_image.py's CRATON_VIEW_SEEDED_RGB / WATER_LAYER_OCEAN_RGB (the layers the
          // sidebar's Overlays checkboxes toggle).
          { kind: "square", color: rgb(150, 34, 40), label: CRATON_LEGEND_LABEL },
          { kind: "square", color: rgb(40, 90, 170), label: "Ocean / lake (translucent)" },
          COASTLINE_SYMBOL,
        ],
      };
    case "platesDetail":
      return {
        title: "Elevation (m)",
        gradient: ELEVATION_GRADIENT,
        symbols: [{ kind: "line", color: SYMBOL_COLOR, label: "Plate boundary" }],
      };
    case "biome":
      return {
        // 1st-level Köppen groups split by selected 2nd-level distinctions, then the pelagic
        // ocean classes by thermal realm (see BIOME_GROUPS). Each row covers several internal
        // 3rd-level classes; a click highlights every member (see highlightTargetFor).
        title: "Köppen Climate",
        symbols: BIOME_GROUPS.map((g) => ({ kind: "square", color: groupSwatchColor(g), label: g.label }) as LegendSymbol),
      };
    case "combined": {
      // Same grouped Köppen/pelagic list as the Biome view (see BIOME_GROUPS) for
      // consistency between the two, plus the river/lake/ice overlays drawn on top. The
      // hypsometric elevation gradient isn't shown as its own bar: land brightness already
      // varies visibly with elevation and ocean with depth (see _render_combined_view), so
      // the grouped swatches stay the single click target.
      //
      // Water overlays follow the ocean biome swatches.
      const groupSymbol = (g: BiomeGroup): LegendSymbol => ({
        kind: "square",
        color: groupSwatchColor(g),
        label: g.label,
      });
      return {
        title: "Elevation & Köppen Climate",
        symbols: [
          ...LAND_GROUPS.map(groupSymbol),
          ...OCEAN_GROUPS.map(groupSymbol),
          { kind: "square", color: SEA_COLOR, label: "Salt Sea" },
          { kind: "square", color: LAKE_COLOR, label: "Lake" },
          { kind: "line", color: RIVER_COLOR, label: "River" },
        ],
      };
    }
    case "resources":
      return {
        title: "Resources",
        symbols: [
          { kind: "square", color: RESOURCE_LAND_COLOR, label: "Land" },
          { kind: "square", color: RESOURCE_OCEAN_COLOR, label: "Ocean" },
          { kind: "square", color: COAL_COLOR, label: "Coal" },
          { kind: "square", color: OIL_GAS_COLOR, label: "Oil & Gas" },
          { kind: "square", color: MINERAL_COLOR, label: "Minerals" },
        ],
      };
    case "soilQuality":
      return { title: "Soil Quality", gradient: SOIL_QUALITY_GRADIENT, symbols: [COASTLINE_SYMBOL] };
    case "speckle":
      return {
        title: "Coastal dither (opposite-class neighbour fraction)",
        gradient: SPECKLE_GRADIENT,
        symbols: [
          { kind: "square", color: SPECKLE_FLAG_COLOR, label: "Flagged (fraction ≥ 0.75)" },
          { kind: "square", color: SPECKLE_LAND_COLOR, label: "Land backdrop" },
          { kind: "square", color: SPECKLE_OCEAN_COLOR, label: "Ocean backdrop" },
        ],
      };
    case "geomorph":
      return { title: "Elevation change / step", gradient: GEOMORPH_GRADIENT, symbols: [COASTLINE_SYMBOL] };
    case "elevReason":
      return { title: "Last elevation change", symbols: [...ELEV_REASON_ENTRIES, COASTLINE_SYMBOL] };
    case "overlapAge":
      return {
        title: "Plate overlap / gap age (Myr)",
        gradients: [
          { label: "Overlap", gradient: OVERLAP_AGE_GRADIENT },
          { label: "Gap", gradient: GAP_AGE_GRADIENT },
        ],
        symbols: [
          { kind: "square", color: SPECKLE_LAND_COLOR, label: "Land backdrop" },
          { kind: "square", color: SPECKLE_OCEAN_COLOR, label: "Ocean backdrop" },
          COASTLINE_SYMBOL,
        ],
      };
    case "craton":
      // render_image.py's CRATON_VIEW_* colours (craton_colors).
      return {
        title: "Cratons",
        symbols: [
          { kind: "square", color: "rgb(150, 34, 40)", label: "Craton (predates the run)" },
          { kind: "square", color: "rgb(232, 112, 38)", label: "Craton (formed during the run)" },
          { kind: "square", color: "rgb(214, 186, 96)", label: "Quiet interior near cratonising" },
          { kind: "square", color: "rgb(40, 150, 140)", label: "Belt: welded or rifted crust, never cratonises" },
          { kind: "square", color: "rgb(128, 126, 118)", label: "Other continental crust" },
          { kind: "square", color: "rgb(24, 38, 72)", label: "Oceanic crust" },
          COASTLINE_SYMBOL,
        ],
      };
    case "plumes":
      // render_image.py's PLUME_VIEW_* colours (plume_colors + _draw_plume_markers).
      return {
        title: "Mantle plumes",
        gradients: [
          {
            label: "Heat halo (Myr remaining)",
            gradient: {
              min: 0,
              max: 20,
              stops: [
                { value: 0, color: "rgb(128, 126, 118)" },
                { value: 10, color: "rgb(192, 138, 79)" },
                { value: 20, color: "rgb(255, 150, 40)" },
              ],
              ticks: [
                { value: 0, label: "0" },
                { value: 10, label: "10" },
                { value: 20, label: "20" },
              ],
            },
          },
        ],
        symbols: [
          { kind: "square", color: "rgb(90, 200, 120)", label: "Live plume-head plateau" },
          { kind: "square", color: "rgb(255, 90, 40)", label: "Active head footprint" },
          { kind: "square", color: "rgb(120, 160, 255)", label: "Tail footprint (young)" },
          { kind: "square", color: "rgb(40, 55, 90)", label: "Tail footprint (old)" },
          COASTLINE_SYMBOL,
        ],
      };
    case "nodeAge":
      return {
        title: "Added/Removed Points",
        gradients: [
          { label: "Added", gradient: NODE_ADDED_GRADIENT },
          { label: "Removed", gradient: NODE_REMOVED_GRADIENT },
        ],
        symbols: [
          { kind: "square", color: SPECKLE_LAND_COLOR, label: "Land backdrop" },
          { kind: "square", color: SPECKLE_OCEAN_COLOR, label: "Ocean backdrop" },
          COASTLINE_SYMBOL,
        ],
      };
    default:
      return null; // plateInspector/riverInspector never had a server-drawn legend either
  }
}

// Legend entries for the map overlays (#1132, see mapOverlays.ts), shown under the base map's
// own legend. Scalar overlays describe both their translucent wash (the gradient) and their
// isolines; the line overlays their strokes.
export function overlayLegendFor(overlay: MapOverlay | "plateMotion"): LegendSpec {
  switch (overlay) {
    case "temperature":
      return {
        title: "Temperature (°C)",
        gradient: TEMPERATURE_GRADIENT,
        symbols: [{ kind: "line", color: ISOLINE_COLOR, label: "Isotherm every 10 °C (bold: 0 °C)" }],
      };
    case "humidity":
      return {
        title: "Moisture: humidity (g/kg)",
        gradient: HUMIDITY_GRADIENT,
        symbols: [{ kind: "line", color: ISOLINE_COLOR, label: "1, 2, 4, 8, 12 and 16 g/kg" }],
      };
    case "precipitation":
      return {
        title: "Precipitation (mm/yr)",
        gradient: PRECIPITATION_GRADIENT,
        symbols: [{ kind: "line", color: ISOLINE_COLOR, label: "250, 500 and 2,000 mm/yr" }],
      };
    case "wind":
      return {
        title: "Wind",
        symbols: [{ kind: "arrow", color: WIND_ARROW_COLOR, label: "Prevailing wind (wider is faster)" }],
        note: "Arrows are smoothed: they follow the prevailing wind, not every local turn.",
      };
    case "oceanCurrents":
      return {
        title: "Ocean currents",
        symbols: [
          { kind: "arrow", color: WARM_CURRENT_COLOR, label: "Warm SST (~27 °C)" },
          { kind: "arrow", color: MILD_CURRENT_COLOR, label: "Mild SST (~14 °C)" },
          { kind: "arrow", color: COLD_CURRENT_COLOR, label: "Cold SST (≤ −2 °C)" },
          { kind: "ring", color: "#ffffff", label: "Ocean swell" },
        ],
        // #805: near coasts the arrows draw the model's coastal turning rule across a band
        // wider than the model applies it, so they can disagree with the computed current.
        note:
          "Arrows are smoothed: they follow the prevailing current, not every local turn. Within about 3° of a coast they show the model's rule that turns currents along the shore, drawn wider than the model applies it, so there they can differ from the computed current.",
      };
    case "plateMotion":
      return {
        title: "Plate motion",
        // backend map_layer_data.PLATE_MOTION_RGB and PLATE_MOTION_DEG_PER_CM_YR.
        symbols: [{ kind: "arrow", color: "rgb(255, 214, 92)", label: "Direction (longer is faster)" }],
        note: "An arrow spanning 10° of the planet is about 4 cm/yr; they stop growing at 6. Plates slower than 0.4 cm/yr have none.",
      };
    case "plateBoundaries":
      return {
        title: "Plate boundaries",
        symbols: [{ kind: "line", color: PLATE_BOUNDARY_COLOR, label: "Plate boundary" }],
      };
  }
}
