// Which message goes with which reservoir, status, flow and direction in the water lesson (#1220). Every key is written
// out in full so the text-catalog check can see that each message is used; nothing here builds a key from a string.

import { t, type MessageKey } from "../i18n";
import { formatResidence, type Availability, type Direction, type RangeId, type RangeMatch, type Residence, type ReservoirId, type WaterPlanet, SIZE_IDS, type SizeId } from "./waterModel";

// A residence time with its unit, as the student reads it.
export const timeText = (r: Residence): string => t(r.unit === "days" ? "water.time.days" : "water.time.years", { value: formatResidence(r) });

export const RESERVOIR_NAME: Record<ReservoirId, MessageKey> = {
  atmosphere: "water.reservoir.atmosphere.name",
  ocean: "water.reservoir.ocean.name",
  rivers: "water.reservoir.rivers.name",
  lakes: "water.reservoir.lakes.name",
  ice: "water.reservoir.ice.name",
};

export const RESERVOIR_WHAT: Record<ReservoirId, MessageKey> = {
  atmosphere: "water.reservoir.atmosphere.what",
  ocean: "water.reservoir.ocean.what",
  rivers: "water.reservoir.rivers.what",
  lakes: "water.reservoir.lakes.what",
  ice: "water.reservoir.ice.what",
};

// What a row says in place of a time, for each kind of row that has none.
export const STATUS_TEXT: Record<Exclude<Availability, "estimate">, MessageKey> = {
  filling: "water.status.filling",
  draining: "water.status.draining",
  interval: "water.status.interval",
  empty: "water.status.empty",
  no_outflow: "water.status.no_outflow",
  unavailable: "water.status.unavailable",
};

// The ranges a student picks an estimate from, and what the page says about a pick.
export const RANGE_TEXT: Record<RangeId, MessageKey> = {
  days: "water.range.days",
  years: "water.range.years",
  decades: "water.range.decades",
  centuries: "water.range.centuries",
  millennia: "water.range.millennia",
};

export const RANGE_FEEDBACK: Record<RangeMatch, MessageKey> = {
  right: "water.feedback.right",
  near: "water.feedback.near",
  far: "water.feedback.far",
};

const FLOW_TEXT: Record<string, MessageKey> = {
  effective_precipitation: "water.flow.effective_precipitation",
  evaporation: "water.flow.evaporation",
  land_settlement: "water.flow.land_settlement",
  ocean_export: "water.flow.ocean_export",
  overflow: "water.flow.overflow",
  sublimation: "water.flow.sublimation",
  to_glacier: "water.flow.to_glacier",
  basal_melt: "water.flow.basal_melt",
  calving: "water.flow.calving",
  surface_melt: "water.flow.surface_melt",
};

// A path the page has no words for is still listed, under a general name, so a breakdown always adds up on screen.
export const flowText = (key: string): MessageKey => FLOW_TEXT[key] ?? "water.flow.other";

const NOT_MODELLED_TEXT: Record<string, MessageKey> = {
  groundwater: "water.notModelled.groundwater",
  soil_water: "water.notModelled.soil_water",
  biological_water: "water.notModelled.biological_water",
  sea_ice: "water.notModelled.sea_ice",
  seasonal_snow: "water.notModelled.seasonal_snow",
};

export const notModelledText = (id: string): MessageKey => NOT_MODELLED_TEXT[id] ?? "water.notModelled.other";

export const DIRECTION_TEXT: Record<Direction, MessageKey> = {
  longer: "water.direction.longer",
  shorter: "water.direction.shorter",
  same: "water.direction.same",
};

export const EXPLAIN_TEXT: Record<Direction, MessageKey> = {
  longer: "water.result.explain.longer",
  shorter: "water.result.explain.shorter",
  same: "water.result.explain.same",
};

// The prediction choices are the three directions, in the order a student reads them.
// They are worded exactly as the model's answer is (DIRECTION_TEXT), so a matching prediction reads as the same answer.
export const PREDICTIONS: { id: Direction; label: MessageKey }[] = [
  { id: "longer", label: DIRECTION_TEXT.longer },
  { id: "shorter", label: DIRECTION_TEXT.shorter },
  { id: "same", label: DIRECTION_TEXT.same },
];

// How big the change in the ocean's time will be, smallest first.
export const SIZE_TEXT: Record<SizeId, MessageKey> = {
  under5: "water.size.under5", from5: "water.size.from5", from10: "water.size.from10", over25: "water.size.over25",
};
export const SIZES: { id: SizeId; label: MessageKey }[] = SIZE_IDS.map((id) => ({ id, label: SIZE_TEXT[id] }));

// What the map's legend calls each kind of feature, and what a river empties into.
export const MAP_KIND_TEXT = {
  ocean: "water.map.kind.ocean",
  lakes: "water.map.kind.lakes",
  rivers: "water.map.kind.rivers",
  ice: "water.map.kind.ice",
  land: "water.map.kind.land",
} as const satisfies Record<string, MessageKey>;

export const MOUTH_TEXT: Record<"ocean" | "lake" | "other", MessageKey> = {
  ocean: "water.map.mouth.ocean",
  lake: "water.map.mouth.lake",
  other: "water.map.mouth.other",
};

// The planet choice on the opening screen, and what each planet is.
export const PLANET_NAME = { earth: "water.planet.earth", made_up: "water.planet.madeUp" } as const satisfies Record<WaterPlanet, MessageKey>;
// The still pictures of the two planets (bin/debug/render_water_planets.ts), shown beside the choice.
export const PLANET_PICTURE = { earth: "/water-lesson/planet-earth.png", made_up: "/water-lesson/planet-made-up.png" } as const satisfies Record<WaterPlanet, string>;
export const PLANET_HELP = { earth: "water.planet.earthHelp", made_up: "water.planet.madeUpHelp" } as const satisfies Record<WaterPlanet, MessageKey>;
