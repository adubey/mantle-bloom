// Water-lesson test data: the real prepared answers (backend/app/data/water_lesson.json) dressed as the server's response
// (#1220), so the page and the hook are tested against what the lesson really shows.

import { readFileSync } from "node:fs";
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

export function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (error: Error) => void;
  const promise = new Promise<T>((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}
