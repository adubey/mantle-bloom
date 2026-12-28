// What TessellatedMap.tsx draws for a decoded globe mesh (globeMesh.ts): the node mesh after Loop
// subdivision (globeSubdivide.ts), with the server's attributes turned into float channels.
// Pure, no three.js.
//
// Edges drawn from per-vertex values (coast, lake shores, glacier, frozen lake, inland sea)
// come from "loop" channels that are +1 on one side and at most 0 on the other, so they are
// cut at 0 per pixel and Loop's smoothing rounds them. A channel is bounded to [-1, 1] before
// smoothing because Loop's weights reach a vertex's neighbours' neighbours: an unbounded
// depth or height there would drag the edge inward and erase one-vertex islands and lakes.
// Within that bound the dry or ocean side keeps a gradient over SHORE_GRADE_M, so an edge
// still sits nearer a vertex that barely clears the water.

import type { CombinedPalette, ElevationPalette, GlobeGrid, GlobeMeshData, GlobeMeshHeader } from "./globeMesh";
import { subdivide, subdivisionLevels } from "./globeSubdivide";

// Height above the water over which a dry vertex goes from "at the shore" (0) to "dry" (-1).
export const SHORE_GRADE_M = 20;

// Bits of the `flags` attribute (backend globe_mesh.FLAG_*).
const FLAG_OCEAN = 1 << 0;
const FLAG_INLAND_SEA = 1 << 1;
const FLAG_GLACIER = 1 << 2;
const FLAG_FROZEN_LAKE = 1 << 3;
const FLAG_MOUNTAIN = 1 << 4;
const FLAG_PLAINS_PLATEAU = 1 << 5;

export interface GlobeSurface {
  header: GlobeMeshHeader;
  positions: Float32Array;
  triangles: Uint32Array;
  channels: Record<string, Float32Array>; // per vertex, keyed by shader attribute name
  grids: Record<string, GlobeGrid>;
  levels: number; // subdivision levels applied
}

function attribute(data: GlobeMeshData, name: string): Float32Array | Uint8Array {
  const values = data.attributes[name];
  if (!values) throw new Error(`globe mesh: attribute ${name} missing`);
  return values;
}

// TypedArray.from(source, mapFn) can materialize an intermediate JS value per element in
// Firefox; on a big mesh that extra churn caused the animation recorder's PNG encoding to
// stall. Fill a normal typed array in a loop instead (#1202).
function flagChannel(flags: Float32Array | Uint8Array, bit: number): Float32Array {
  const out = new Float32Array(flags.length);
  for (let i = 0; i < flags.length; i++) out[i] = flags[i] & bit ? 1 : 0;
  return out;
}

// +1 on land, -min(depth / SHORE_GRADE_M, 1) at sea. The Elevation view's sea is everything
// below sea level, as in render_image.elevation_colors; the Biome and Combined views' is the
// ocean flag (`sample_is_ocean`), so dry enclosed basins below sea level stay land.
export function coastChannel(data: GlobeMeshData): Float32Array {
  const elevation = attribute(data, "elevation_m");
  const seaLevel = data.header.sea_level_m;
  const flags = data.header.field === "elevation" ? null : attribute(data, "flags");
  const out = new Float32Array(elevation.length);
  for (let i = 0; i < elevation.length; i++) {
    const e = elevation[i];
    const ocean = flags ? (flags[i] & FLAG_OCEAN) !== 0 : e < seaLevel;
    out[i] = ocean ? -Math.min(Math.max(seaLevel - e, 0) / SHORE_GRADE_M, 1) : 1;
  }
  return out;
}

// +1 where the server's lake_shore_m shows visible water, else minus the vertex's height above
// the neighbouring lake surface over SHORE_GRADE_M, capped at -1 (backend
// globe_mesh_core.lake_shore_field).
export function lakeChannel(data: GlobeMeshData): Float32Array {
  const visible = (data.header.palette as ElevationPalette | CombinedPalette).lake_visible_depth_m;
  const source = attribute(data, "lake_shore_m");
  const out = new Float32Array(source.length);
  for (let i = 0; i < source.length; i++) {
    const value = source[i];
    out[i] = value > visible ? 1 : Math.max(Math.min(value, 0) / SHORE_GRADE_M, -1);
  }
  return out;
}

// Channels by shader attribute name. All are Loop-smoothed (globeSubdivide.ts): land or sea
// comes from `coast`, not elevation, so smoothing elevation shades the shelf without moving
// the coast.
function channelsFor(data: GlobeMeshData): Record<string, Float32Array> {
  if (data.header.vertex_count === 0) return {};
  const coast = coastChannel(data);
  if (data.header.field === "biome") return { coast };
  const flags = attribute(data, "flags");
  const seaIceSource = attribute(data, "sea_ice_cover");
  const seaIce = new Float32Array(seaIceSource.length);
  for (let i = 0; i < seaIceSource.length; i++) seaIce[i] = seaIceSource[i] / 255;
  const channels: Record<string, Float32Array> = {
    elevation_m: new Float32Array(attribute(data, "elevation_m")),
    hillshade: new Float32Array(attribute(data, "hillshade")),
    sea_ice: seaIce,
    coast,
    lake: lakeChannel(data),
    inland_sea: flagChannel(flags, FLAG_INLAND_SEA),
    glacier: flagChannel(flags, FLAG_GLACIER),
    frozen_lake: flagChannel(flags, FLAG_FROZEN_LAKE),
  };
  if (data.header.field === "elevation") {
    channels.mountain = flagChannel(flags, FLAG_MOUNTAIN);
    channels.plains_plateau = flagChannel(flags, FLAG_PLAINS_PLATEAU);
  }
  if (data.header.field === "combined") {
    channels.biome_shade = new Float32Array(attribute(data, "biome_shade"));
  }
  return channels;
}

// A grid of 1 to 4 uint8 components as opaque RGBA texels (three.js has no RGB texture format):
// missing colour components are 0, alpha 255.
export function rgbaTexels(grid: GlobeGrid): Uint8Array {
  const cells = grid.height * grid.width;
  const out = new Uint8Array(cells * 4).fill(255);
  for (let i = 0; i < cells; i++) {
    for (let k = 0; k < 3; k++) out[i * 4 + k] = k < grid.components ? grid.data[i * grid.components + k] : 0;
  }
  return out;
}

export function globeSurface(data: GlobeMeshData, maxVertices?: number): GlobeSurface {
  const named = channelsFor(data);
  const names = Object.keys(named);
  const levels = subdivisionLevels(data.header.vertex_count, maxVertices);
  const out = subdivide({
    positions: data.positions,
    triangles: data.triangles,
    channels: names.map((name) => named[name]),
  }, levels);
  const channels: Record<string, Float32Array> = {};
  names.forEach((name, i) => { channels[name] = out.channels[i]; });
  return { header: data.header, positions: out.positions, triangles: out.triangles, channels, grids: data.grids, levels };
}
