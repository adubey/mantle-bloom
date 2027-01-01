import { readdirSync } from "node:fs";
import { spawnSync } from "node:child_process";

// Keep the lesson suite together: release validation rebuilds its prepared data first. #1357
const lessonFiles = [
  "floatingCrustLesson.test.tsx",
  "flowArrows.test.ts",
  "glacierModel.test.ts",
  "iceSeaLesson.test.tsx",
  "lessonText.test.tsx",
  "lessons.test.tsx",
  "meltingLesson.test.tsx",
  "meltingModel.test.ts",
  "rainShadowLesson.test.tsx",
  "riverLesson.test.tsx",
  "useWater.test.tsx",
  "waterLesson.test.tsx",
  "waterMap.test.ts",
  "waterModel.test.ts",
  "waterPictures.test.ts",
  "watershedLesson.test.tsx",
];

const mode = process.argv[2];
if (mode !== "routine" && mode !== "lessons") {
  throw new Error("usage: node scripts/run-tests.mjs routine|lessons");
}

const tests = readdirSync("tests")
  .filter((file) => /\.test\.(?:ts|tsx)$/.test(file))
  .filter((file) => (mode === "lessons") === lessonFiles.includes(file))
  .sort();
const missing = mode === "lessons" ? lessonFiles.filter((file) => !tests.includes(file)) : [];
if (missing.length) throw new Error(`Lesson test list has missing files: ${missing.join(", ")}`);

const typecheck = spawnSync(process.execPath, ["node_modules/typescript/bin/tsc", "-p", "tsconfig.test.json"], {
  stdio: "inherit",
});
if (typecheck.status !== 0) process.exit(typecheck.status ?? 1);

const result = spawnSync(process.execPath, ["--import", "tsx", "--test", ...tests.map((file) => `tests/${file}`)], {
  stdio: "inherit",
  env: { ...process.env, TSX_TSCONFIG_PATH: "tsconfig.test.json" },
});
process.exit(result.status ?? 1);
