// Decoder for GET /worlds/{world_id}/globe's binary body (backend app/globe_mesh.py's
// `encode`; layout in docs/api-reference.md). Pure, no three.js, so it is unit-tested against
// the golden fixture the backend tests also check (tests/fixtures/globe_mesh_v1.bin).

import type { GlobeField } from "./api";
import { GLOBE_MESH_MAGIC as MAGIC } from "./generatedConstants";

const FORMAT_VERSION = 1;
const PREAMBLE_BYTES = 12;

type SectionDtype = "float32" | "uint32" | "uint8";

const DTYPE_BYTES: Record<SectionDtype, number> = { float32: 4, uint32: 4, uint8: 1 };

interface GlobeSection {
  name: string;
  dtype: SectionDtype;
  components: number;
  count: number; // vertices, triangles or grid cells
  offset: number;
  byte_length: number;
}

export interface BaseElevationPalette {
  stops_m: number[];
  stops_rgb: number[][];
  lake_rgb: number[];
  sea_rgb: number[];
  glacier_rgb: number[];
  lake_visible_depth_m: number;
}

export interface ElevationPalette extends BaseElevationPalette {
  glacier_tone_base: number;
  glacier_tone_range: number;
  glacier_tone_full_elevation_m: number;
  mountain_rgb: number[];
  plains_plateau_rgb: number[];
  terrain_overlay_alpha: number;
}

export interface CombinedPalette extends BaseElevationPalette {
  relief_blend_max: number;
  relief_elevation_range_m: number;
  ocean_pelagic_relief_blend: number;
  lake_id_code: number;
  sea_id_code: number;
}

// Empty: Biome's colours travel in its grids.
export type BiomePalette = Record<string, never>;

export interface GlobeMeshHeader {
  world_id: string;
  elapsed_years: number;
  steps_taken: number;
  field: GlobeField;
  vertex_count: number;
  triangle_count: number;
  sea_level_m: number;
  palette: ElevationPalette | BiomePalette | CombinedPalette;
  grids: Record<string, { height: number; width: number }>;
  sections: GlobeSection[];
}

// A lat/lon grid section: row 0 is the northernmost row, column 0 starts at longitude -180.
export interface GlobeGrid {
  height: number;
  width: number;
  components: number;
  data: Uint8Array;
}

export interface GlobeMeshData {
  header: GlobeMeshHeader;
  positions: Float32Array;
  triangles: Uint32Array;
  attributes: Record<string, Float32Array | Uint8Array>; // per vertex
  grids: Record<string, GlobeGrid>;
}

function expectedCount(header: GlobeMeshHeader, section: GlobeSection): number {
  const grid = header.grids[section.name];
  if (grid) return grid.height * grid.width;
  return section.name === "triangles" ? header.triangle_count : header.vertex_count;
}

function sectionView(buf: ArrayBuffer, section: GlobeSection, count: number): Float32Array | Uint32Array | Uint8Array {
  const size = DTYPE_BYTES[section.dtype];
  if (size === undefined) throw new Error(`globe mesh: section ${section.name} has unknown dtype ${section.dtype}`);
  if (section.offset % 4 !== 0) throw new Error(`globe mesh: section ${section.name} is not 4-byte aligned`);
  if (section.offset < 0 || section.offset + section.byte_length > buf.byteLength) {
    throw new Error(`globe mesh: section ${section.name} runs past the end of the body`);
  }
  const length = count * section.components;
  if (section.byte_length !== length * size) {
    throw new Error(`globe mesh: section ${section.name} is ${section.byte_length} bytes, expected ${length * size}`);
  }
  if (section.dtype === "float32") return new Float32Array(buf, section.offset, length);
  if (section.dtype === "uint32") return new Uint32Array(buf, section.offset, length);
  return new Uint8Array(buf, section.offset, length);
}

function readHeader(buf: ArrayBuffer): GlobeMeshHeader {
  if (buf.byteLength < PREAMBLE_BYTES) throw new Error("globe mesh: body is too short");
  const magic = new TextDecoder().decode(new Uint8Array(buf, 0, 4));
  if (magic !== MAGIC) throw new Error(`globe mesh: bad magic ${JSON.stringify(magic)}`);
  const view = new DataView(buf);
  const version = view.getUint32(4, true);
  if (version !== FORMAT_VERSION) throw new Error(`globe mesh: unsupported format version ${version}`);
  const headerLength = view.getUint32(8, true);
  if (PREAMBLE_BYTES + headerLength > buf.byteLength) throw new Error("globe mesh: header runs past the end of the body");
  const text = new TextDecoder().decode(new Uint8Array(buf, PREAMBLE_BYTES, headerLength));
  return JSON.parse(text) as GlobeMeshHeader;
}

// Typed-array views into `buf` (no copies). Throws on any layout mismatch.
export function decodeGlobeMesh(buf: ArrayBuffer): GlobeMeshData {
  const header = readHeader(buf);
  let positions: Float32Array | null = null;
  let triangles: Uint32Array | null = null;
  const attributes: Record<string, Float32Array | Uint8Array> = {};
  const grids: Record<string, GlobeGrid> = {};
  header.grids ??= {};
  for (const section of header.sections) {
    const count = expectedCount(header, section);
    if (section.count !== count) {
      throw new Error(`globe mesh: section ${section.name} holds ${section.count} items, expected ${count}`);
    }
    const values = sectionView(buf, section, count);
    const grid = header.grids[section.name];
    if (section.name === "positions") positions = values as Float32Array;
    else if (section.name === "triangles") triangles = values as Uint32Array;
    else if (values instanceof Uint32Array) throw new Error(`globe mesh: attribute ${section.name} cannot be uint32`);
    else if (!grid) attributes[section.name] = values;
    else if (values instanceof Uint8Array) grids[section.name] = { ...grid, components: section.components, data: values };
    else throw new Error(`globe mesh: grid ${section.name} must be uint8`);
  }
  if (!positions || !triangles) throw new Error("globe mesh: positions or triangles section missing");
  for (let i = 0; i < triangles.length; i++) {
    if (triangles[i] >= header.vertex_count) throw new Error(`globe mesh: triangle index ${triangles[i]} is out of range`);
  }
  return { header, positions, triangles, attributes, grids };
}
