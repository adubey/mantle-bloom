// The arrows on the water lesson's planet (#1220): for a reservoir whose "Where does it go?" is open, one arrow per path water
// leaves it by, from where that reservoir is on the visible planet to where the water goes. Pure geometry, so it is tested in the
// node runner; WaterMap.tsx draws what this returns. The arrows are schematic: they join kinds of place (the ocean, the land, a
// river), not particular lakes or rivers, and a path to a place on the far side of the planet is simply not drawn.

import type { Mat3 } from "../../rotation";
import { ScreenProjector, type Pixel } from "../../screenProjector";
import { CLASS_ICE, CLASS_LAND, CLASS_OCEAN, OUTSIDE, lakeCentre, type WaterMapData } from "./mapModel";
import type { ReservoirId } from "./waterModel";

// Where a path ends.
type Place = "air" | "ocean" | "land" | "rivers" | "ice" | "surface";

// For each reservoir, where each of the model's flow paths (the keys of a row's components) takes the water. A key not listed
// here has no arrow (it is still in the written breakdown).
const DESTINATION: Record<ReservoirId, Record<string, Place>> = {
  atmosphere: { effective_precipitation: "surface" },
  ocean: { evaporation: "air" },
  rivers: { evaporation: "air", land_settlement: "land", ocean_export: "ocean" },
  lakes: { evaporation: "air", sublimation: "air", overflow: "rivers", to_glacier: "ice" },
  ice: { basal_melt: "rivers", surface_melt: "rivers", overflow: "rivers", calving: "ocean", sublimation: "air" },
};

// Where on the picture each kind of place is, or null where none of it is in view.
export interface Anchors {
  ocean: Pixel | null;
  land: Pixel | null;
  ice: Pixel | null;
  lakes: Pixel | null;
  rivers: Pixel | null;
  centre: Pixel;
  radius: number;
}

export interface Arrow {
  key: string;
  from: Pixel;
  to: Pixel;
  // This path's share of the reservoir's yearly outflow, 0 to 1.
  share: number;
}

// How far an arrow into the air rises, as a share of the planet's radius, and how far apart arrows leaving one place are spread.
const RISE = 0.34;
const SPREAD = 16;
// An arrow shorter than this (in pixels) says nothing.
const MIN_LENGTH = 14;
const STEP = 3;

const sourceOf = (id: ReservoirId): keyof Anchors | null => (id === "atmosphere" ? null : id === "ocean" ? "ocean" : id);

const distance = (a: Pixel, b: Pixel): number => Math.hypot(a[0] - b[0], a[1] - b[1]);

// The pixel of a kind that is nearest the middle of all its pixels (so the anchor is on the feature, not between two of them).
function middleOf(points: Pixel[]): Pixel | null {
  if (points.length === 0) return null;
  const mean: Pixel = [0, 0];
  for (const [x, y] of points) { mean[0] += x / points.length; mean[1] += y / points.length; }
  return points.reduce((best, p) => (distance(p, mean) < distance(best, mean) ? p : best));
}

// Where each kind of place is in the picture the student is looking at: the middle of the visible ocean, land and ice, the
// biggest lake in view, and a point on the biggest river in view. `cells` is the class under every pixel (classGrid).
export function findAnchors(map: WaterMapData, cells: Uint8Array, size: number, rotation: Mat3): Anchors {
  const ocean: Pixel[] = [];
  const land: Pixel[] = [];
  const ice: Pixel[] = [];
  for (let py = 0; py < size; py += STEP) {
    for (let px = 0; px < size; px += STEP) {
      const cell = cells[py * size + px];
      if (cell === OUTSIDE) continue;
      if (cell === CLASS_OCEAN) ocean.push([px, py]);
      else if (cell === CLASS_LAND) land.push([px, py]);
      else if (cell === CLASS_ICE) ice.push([px, py]);
    }
  }
  const projector = new ScreenProjector("globe", rotation, size, size);
  return {
    ocean: middleOf(ocean),
    land: middleOf(land),
    ice: middleOf(ice),
    lakes: biggestLake(map, projector),
    rivers: riverPoint(map, projector),
    centre: [size / 2, size / 2],
    radius: projector.transform.scale,
  };
}

// The biggest lake whose middle is on the near side (the lakes are listed biggest first, but the first may be on the far side).
function biggestLake(map: WaterMapData, projector: ScreenProjector): Pixel | null {
  for (const lake of map.lakes) {
    const at = projector.point(lakeCentre(lake));
    if (Number.isFinite(at[0])) return at;
  }
  return null;
}

// The middle of the first visible stretch of the biggest river that has one in view.
function riverPoint(map: WaterMapData, projector: ScreenProjector): Pixel | null {
  for (const river of map.rivers) {
    const visible = river.segments.map(([a, b]) => projector.segment(a, b)).filter(([start]) => Number.isFinite(start[0]));
    if (visible.length === 0) continue;
    const [start, end] = visible[Math.floor(visible.length / 2)];
    return [(start[0] + end[0]) / 2, (start[1] + end[1]) / 2];
  }
  return null;
}

function arrowTarget(place: Place, from: Pixel, anchors: Anchors): Pixel | null {
  switch (place) {
    case "air": return [from[0], from[1] - RISE * anchors.radius];
    case "surface": return [anchors.centre[0], anchors.centre[1] - 0.05 * anchors.radius];
    default: {
      const at = anchors[place];
      return at ? [at[0], at[1]] : null;
    }
  }
}

// The arrows for one reservoir's open breakdown: one per path that has water, from the reservoir's place to its destination, in the
// order of the paths' size. A path whose ends are not both in view, or that would be too short to see, gets none.
export function flowArrows(reservoir: ReservoirId, components: Record<string, number>, anchors: Anchors): Arrow[] {
  const total = Object.values(components).reduce((sum, value) => sum + value, 0);
  if (!(total > 0)) return [];
  const origin = sourceOf(reservoir);
  const start: Pixel | null = origin === null ? [anchors.centre[0], anchors.centre[1] - 0.8 * anchors.radius] : anchors[origin] as Pixel | null;
  if (!start) return [];
  const paths = Object.entries(components).filter(([key, value]) => value > 0 && key in DESTINATION[reservoir]).sort((a, b) => b[1] - a[1]);
  const arrows: Arrow[] = [];
  paths.forEach(([key, value], i) => {
    // Paths leaving one place are fanned out sideways at their tails, so two arrows do not start on top of each other. Paths to
    // one place end at that place, and the arrows' names are staggered so they can still be told apart.
    const offset = (i - (paths.length - 1) / 2) * SPREAD;
    const from: Pixel = [start[0] + offset, start[1]];
    const to = arrowTarget(DESTINATION[reservoir][key], from, anchors);
    if (to && distance(from, to) >= MIN_LENGTH) arrows.push({ key, from, to, share: value / total });
  });
  return arrows;
}
