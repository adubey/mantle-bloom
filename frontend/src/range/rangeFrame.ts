// The binary frame of the mountain-range view (backend/app/range_api.py, encode_frame) and
// what the page derives from it. Pure, so the frontend tests cover it.

import {
  RANGE_DISCHARGE_CODES_PER_DECADE as DISCHARGE_CODES_PER_DECADE,
  RANGE_ELEVATION_OFFSET_M as ELEVATION_OFFSET_M,
  RANGE_ELEVATION_STEP_M as ELEVATION_STEP_M,
} from "../generatedConstants";

export const MAP_KM = 1000;
const HEADER_BYTES = 16;
const OUTLET = 8;

// The server's description of the range the grids were read from.
export interface RangeState {
  n: number;
  dx_m: number;
  years: number;
  max_elevation_m: number;
  mean_elevation_m: number;
  ice_area_km2: number;
  max_discharge_m3s: number;
  wedge_width_km: number;
  shortening_km: number;
  controls: RangeControls;
  suture_km: number[];
  faults_km: { frontal_thrust: number[] };
}

export interface RangeControls {
  convergence_mm_per_yr: number;
  wind_from_deg: number;
  rainfall_m_per_yr: number;
  temperature_offset_c: number;
  latitude_deg: number;
}

export interface RangeFrame {
  state: RangeState;
  n: number;
  coarseN: number;
  // Row-major, south row first.
  elevationM: Float32Array;
  iceM: Float32Array;
  rainM: Float32Array; // coarseN x coarseN, m/yr
  // n x n x 4 bytes: log-discharge code, flow direction, lake depth (m), unused.
  surface: Uint8Array;
}

// A session may lend its previous arrays to the next decode (#1202). The returned wrapper
// and state are new, but same-sized pixel arrays are overwritten: these are live view data,
// not historical snapshots. Validate the entire envelope before touching lent storage.
export function decodeRangeFrame(buffer: ArrayBuffer, previous?: RangeFrame | null): RangeFrame {
  const view = new DataView(buffer);
  const magic = String.fromCharCode(...new Uint8Array(buffer, 0, 4));
  if (magic !== "MBR2") throw new Error("range frame: bad magic");
  const n = view.getUint32(4, true);
  const coarseN = view.getUint32(8, true);
  const stateBytes = view.getUint32(12, true);
  const cells = n * n;
  const coarse = coarseN * coarseN;
  const expected = HEADER_BYTES + stateBytes + cells * 7 + coarse * 2;
  if (buffer.byteLength !== expected) {
    throw new Error(`range frame: ${buffer.byteLength} bytes, expected ${expected}`);
  }
  const state = JSON.parse(new TextDecoder().decode(new Uint8Array(buffer, HEADER_BYTES, stateBytes))) as RangeState;
  let offset = HEADER_BYTES + stateBytes;
  const u16 = (count: number) => {
    const values = new Uint16Array(buffer, offset, count);
    offset += count * 2;
    return values;
  };
  const u8 = (count: number) => {
    const values = new Uint8Array(buffer, offset, count);
    offset += count;
    return values;
  };
  const elevation = u16(cells);
  const ice = u16(cells);
  const rain = u16(coarse);
  const discharge = u8(cells);
  const direction = u8(cells);
  const lake = u8(cells);

  const sameGrid = previous?.n === n;
  const elevationM = scaled(elevation, sameGrid ? previous.elevationM : undefined, ELEVATION_STEP_M, ELEVATION_OFFSET_M);
  const iceM = scaled(ice, sameGrid ? previous.iceM : undefined, 0.1);
  const rainM = scaled(rain, previous?.coarseN === coarseN ? previous.rainM : undefined, 0.001);
  const surface = sameGrid ? previous.surface : new Uint8Array(cells * 4);
  for (let i = 0; i < cells; i++) {
    surface[4 * i] = discharge[i];
    surface[4 * i + 1] = direction[i];
    surface[4 * i + 2] = lake[i];
  }
  // The pixel arrays are not enumerable. The frame travels through React props and state, and
  // React's development build walks enumerable props to describe them in the performance
  // timeline, which makes Firefox and Safari spend minutes (or all their memory) on millions
  // of cells per render. Plain property access is unaffected.
  const frame = { state, n, coarseN } as RangeFrame;
  Object.defineProperties(frame, {
    elevationM: { value: elevationM },
    iceM: { value: iceM },
    rainM: { value: rainM },
    surface: { value: surface },
  });
  return frame;
}

// TypedArray.from(source, mapFn) can materialize millions of intermediate JS values in
// Firefox. Write straight into the reusable destination instead (#1202).
function scaled(source: Uint16Array, previous: Float32Array | undefined, scale: number, offset = 0): Float32Array {
  const result = previous ?? new Float32Array(source.length);
  for (let i = 0; i < source.length; i++) result[i] = source[i] * scale + offset;
  return result;
}

export function decodeDischarge(code: number): number {
  return 10 ** (code / DISCHARGE_CODES_PER_DECADE) - 1;
}

// Downstream hydraulic geometry, w = k Q^0.5 (Leopold & Maddock): ~20 m at 10 m3/s, ~200 m
// at 1,000 m3/s. The shader in rangeShaders.ts uses the same coefficient.
export const CHANNEL_WIDTH_COEFFICIENT = 6;

export function channelWidthM(dischargeM3s: number): number {
  return CHANNEL_WIDTH_COEFFICIENT * Math.sqrt(Math.max(dischargeM3s, 0));
}

export interface CellReading {
  elevationM: number;
  iceM: number;
  rainM: number;
  lakeM: number;
  // The largest river in the cells around the pointer, so a thin line is easy to hit.
  dischargeM3s: number;
}

export function readCell(frame: RangeFrame, eastKm: number, northKm: number): CellReading | null {
  if (eastKm < 0 || northKm < 0 || eastKm >= MAP_KM || northKm >= MAP_KM) return null;
  const col = Math.floor((eastKm / MAP_KM) * frame.n);
  const row = Math.floor((northKm / MAP_KM) * frame.n);
  const at = row * frame.n + col;
  let code = 0;
  for (let y = Math.max(row - 1, 0); y <= Math.min(row + 1, frame.n - 1); y++) {
    for (let x = Math.max(col - 1, 0); x <= Math.min(col + 1, frame.n - 1); x++) {
      const k = 4 * (y * frame.n + x);
      if (frame.surface[k + 1] !== OUTLET) code = Math.max(code, frame.surface[k]);
    }
  }
  const coarseCol = Math.floor((eastKm / MAP_KM) * frame.coarseN);
  const coarseRow = Math.floor((northKm / MAP_KM) * frame.coarseN);
  return {
    elevationM: frame.elevationM[at],
    iceM: frame.iceM[at],
    lakeM: frame.surface[4 * at + 2],
    rainM: frame.rainM[coarseRow * frame.coarseN + coarseCol],
    dischargeM3s: decodeDischarge(code),
  };
}
