// Water-lesson test data: the real prepared answers (backend/app/data/water_lesson.json) dressed as the server's response
// (#1220), so the page and the hook are tested against what the lesson really shows.

import { readFileSync } from "node:fs";
import { parseMapBody, type WaterMapData } from "../src/lessons/water/mapModel";
import { RESERVOIR_IDS, parseWaterBody, type WaterPlanet, type WaterRun } from "../src/lessons/water/waterModel";

const load = (file: string) => JSON.parse(readFileSync(new URL(`../../backend/app/data/${file}`, import.meta.url), "utf8"));

// Each prepared planet's committed dataset. `DATASET` is Earth's, which most tests use.
export const DATASETS: Record<WaterPlanet, ReturnType<typeof load>> = { earth: load("water_lesson.json"), made_up: load("water_lesson_made_up.json") };
export const DATASET = DATASETS.earth;

export function body(stop: number, fingerprint?: string, planet: WaterPlanet = "earth") {
  const data = DATASETS[planet];
  return {
    dataset: {
      id: data.id, schema_version: data.schema_version, engine_revision: data.engine_revision,
      prepared: data.prepared, fingerprint: fingerprint ?? data.fingerprints.content,
    },
    planet: data.planet, control: data.control, interval: data.interval, sunlight: stop,
    reservoirs: RESERVOIR_IDS.map((key) => data.scenarios[String(stop)].rows[key]),
    not_modelled: ["groundwater"],
  };
}
export const fake = (stop: number, fingerprint?: string, planet: WaterPlanet = "earth"): WaterRun => parseWaterBody(body(stop, fingerprint, planet));

// The server's answer for the prepared map, as `GET /public/lessons/water/map` returns it.
export function mapBody(fingerprint?: string, planet: WaterPlanet = "earth") {
  const data = DATASETS[planet];
  return {
    dataset: {
      id: data.id, schema_version: data.schema_version, engine_revision: data.engine_revision,
      prepared: data.prepared, fingerprint: fingerprint ?? data.fingerprints.content,
    },
    planet: data.planet, map: data.map,
  };
}
export function fakeMap(fingerprint?: string, planet: WaterPlanet = "earth"): WaterMapData {
  const parsed = parseMapBody(mapBody(fingerprint, planet));
  if (!parsed) throw new Error("the committed map does not parse");
  return parsed;
}

export function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (error: Error) => void;
  const promise = new Promise<T>((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}
