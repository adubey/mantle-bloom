// Browser side of profile_combined.py. Bundle using the worktree's esbuild.
import { animateWorld, fetchAnimationFrame, parseRecordingFrame, uploadAnimationFrame } from "../../frontend/src/api";
import { createTessellatedRecorder } from "../../frontend/src/tessellatedRecorder";
import { createGlFrameRenderer } from "../../frontend/src/tessellatedFrameRenderer";
import { tessellatedLinesFor, DEFAULT_PERSISTED_TESSELLATED_LINES } from "../../frontend/src/tessellatedLines";

interface FrameTiming {
  i: number;
  start: number;
  bytes?: number;
  fetched?: number;
  rendered?: number;
  png?: number;
  uploaded?: number;
}

function post(data: unknown) {
  return fetch("/timings", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
}

async function run() {
  const { id, frames, steps } = await (await fetch("/params")).json();
  const lines = tessellatedLinesFor(DEFAULT_PERSISTED_TESSELLATED_LINES, []);
  const rotation = [1, 0, 0, 0, 1, 0, 0, 0, 1];
  const source = createGlFrameRenderer({
    projection: "eckert4", rotation, width: 2200, height: 1222, distance: 3, lines,
  });
  const timings: FrameTiming[] = [];
  // The recording queue draws one frame at a time, so the interval between
  // parsing it and handing off the PNG contains both drawing and PNG creation.
  let current: FrameTiming;
  const recorder = createTessellatedRecorder(source, {
    async fetchFrame(i) {
      current = { i, start: performance.now() };
      timings.push(current);
      const buffer = await fetchAnimationFrame(id, i);
      if (!buffer) throw new Error("Missing frame");
      const frame = parseRecordingFrame(buffer);
      current.bytes = buffer.byteLength;
      current.fetched = performance.now();
      return frame;
    },
    async uploadFrame(i, png) {
      current.rendered = performance.now();
      current.png = png.size;
      await uploadAnimationFrame(id, i, png);
      current.uploaded = performance.now();
    },
  }, () => {}, e => post({ error: String(e) }));

  const start = performance.now();
  const result = await animateWorld(
    id, "eckert4", "combinedTessellated", 2200, 1222, rotation, 10000, steps, frames,
    undefined, undefined, false, false, { ...lines, globeDistance: 3 }, i => recorder.frameReady(i),
  );
  const total = (performance.now() - start) / 1000;
  recorder.dispose();
  await post({ timings, total, video: result.videoBase64, error: result.error, stopped: result.stoppedEarly });
}

run().catch(e => post({ error: String(e), stack: e.stack }));
