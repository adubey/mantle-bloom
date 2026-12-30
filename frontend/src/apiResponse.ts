// A refused request. Keeps the HTTP status so a caller can tell an answer that will not change by
// asking again (the server saying the world has no current climate, #1295) from a transient failure.
export class ApiError extends Error {
  readonly status: number;
  readonly detail: string;
  constructor(status: number, statusText: string, detail: string) {
    super(`${status} ${statusText}: ${detail}`);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

// The code the server puts in the body of the `409` it answers a climate-dependent map, mesh field
// or layer with while the world has no current climate (a JSON `detail` object whose `code` is this).
export const CLIMATE_UNAVAILABLE_CODE = "climate_unavailable";

// That refusal, and only that: an unrelated 409 on the same route is not a reason to stop retrying.
// Retrying it only repeats the refusal until the world changes.
export function isClimateUnavailableError(error: unknown): boolean {
  return error instanceof ApiError && error.status === 409 && error.detail.includes(`"${CLIMATE_UNAVAILABLE_CODE}"`);
}

async function ensureOk(resp: Response): Promise<void> {
  if (!resp.ok) {
    const detail = await resp.text();
    throw new ApiError(resp.status, resp.statusText, detail);
  }
}

export async function asJson<T>(resp: Response): Promise<T> {
  await ensureOk(resp);
  return resp.json() as Promise<T>;
}

export async function asBlob(resp: Response): Promise<Blob> {
  await ensureOk(resp);
  return resp.blob();
}

export async function asArrayBuffer(resp: Response): Promise<ArrayBuffer> {
  await ensureOk(resp);
  return resp.arrayBuffer();
}

export interface ColumnarStatsHistory {
  format: "columnar-v1";
  length: number;
  columns: Record<string, unknown[] | ColumnarMap>;
}

interface ColumnarMap {
  keys: string[];
  columns: Record<string, unknown[]>;
  states: Array<0 | 1 | 2>;
}

export function expandColumnarStatsHistory<T = Record<string, unknown>>(payload: ColumnarStatsHistory): T[] {
  if (payload.format !== "columnar-v1" || !Number.isInteger(payload.length) || payload.length < 0) {
    throw new Error("Invalid columnar stats history header");
  }

  const rows = Array.from({ length: payload.length }, () => ({} as Record<string, unknown>));
  for (const [field, column] of Object.entries(payload.columns)) {
    if (Array.isArray(column)) {
      if (column.length !== payload.length) throw new Error(`Invalid stats history column length: ${field}`);
      column.forEach((value, index) => {
        rows[index][field] = value;
      });
      continue;
    }

    const mapColumn = column as ColumnarMap;
    if (
      !Array.isArray(mapColumn.keys) || !Array.isArray(mapColumn.states) || mapColumn.states.length !== payload.length
    ) {
      throw new Error(`Invalid stats history map column: ${field}`);
    }
    for (const key of mapColumn.keys) {
      if (!Array.isArray(mapColumn.columns[key]) || mapColumn.columns[key].length !== payload.length) {
        throw new Error(`Invalid stats history map values: ${field}.${key}`);
      }
    }

    for (let index = 0; index < payload.length; index++) {
      const state = mapColumn.states[index];
      if (state === 0) {
        rows[index][field] = null;
      } else if (state === 1) {
        rows[index][field] = {};
      } else if (state === 2) {
        const value: Record<string, unknown> = {};
        for (const key of mapColumn.keys) {
          const item = mapColumn.columns[key][index];
          if (item !== null) value[key] = item;
        }
        rows[index][field] = value;
      } else {
        throw new Error(`Invalid stats history map state: ${field}`);
      }
    }
  }
  return rows as unknown as T[];
}
