// Water-lesson test data: the real prepared answers (backend/app/data/water_lesson.json) dressed as the server's response
// (#1220), so the page and the hook are tested against what the lesson really shows.

import { readFileSync } from "node:fs";
import { parseMapBody, type WaterMapData } from "../src/lessons/water/mapModel";
import { RESERVOIR_IDS, parseWaterBody, type WaterRun } from "../src/lessons/water/waterModel";

export const DATASET = JSON.parse(readFileSync(new URL("../../backend/app/data/water_lesson.json", import.meta.url), "utf8"));

export function body(stop: number, fingerprint: string = DATASET.fingerprints.content) {
  return {
    dataset: {
      id: DATASET.id, schema_version: DATASET.schema_version, engine_revision: DATASET.engine_revision,
      prepared: DATASET.prepared, fingerprint,
    },
    control: DATASET.control, interval: DATASET.interval, sunlight: stop,
    reservoirs: RESERVOIR_IDS.map((key) => DATASET.scenarios[String(stop)].rows[key]),
    not_modelled: ["groundwater"],
  };
}
export const fake = (stop: number, fingerprint?: string): WaterRun => parseWaterBody(body(stop, fingerprint));

// The server's answer for the prepared map, as `GET /public/lessons/water/map` returns it.
export function mapBody(fingerprint: string = DATASET.fingerprints.content) {
  return {
    dataset: {
      id: DATASET.id, schema_version: DATASET.schema_version, engine_revision: DATASET.engine_revision,
      prepared: DATASET.prepared, fingerprint,
    },
    planet: DATASET.planet, map: DATASET.map,
  };
}
export function fakeMap(fingerprint?: string): WaterMapData {
  const parsed = parseMapBody(mapBody(fingerprint));
  if (!parsed) throw new Error("the committed map does not parse");
  return parsed;
}

export function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (error: Error) => void;
  const promise = new Promise<T>((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}
