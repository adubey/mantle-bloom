import { readFileSync } from "node:fs";
import { join } from "node:path";
import { parseMelting } from "../src/lessons/melting/meltingModel";

export const meltingBody = () => readFileSync(join(import.meta.dirname, "../../backend/app/data/melting_lesson.json"), "utf8");
export const meltingData = () => parseMelting(JSON.parse(meltingBody()));
