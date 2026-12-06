import assert from "node:assert/strict";
import { test } from "node:test";
import { parseRecordingFrame, type RecordingFrameData } from "../src/api";
import { createTessellatedRecorder, type FrameSink, type FrameSource } from "../src/tessellatedRecorder";

const DATA: RecordingFrameData = { mesh: new ArrayBuffer(4), lines: {} };

function harness(options: { failRenderAt?: number; failUploadAt?: number } = {}) {
  const log: string[] = [];
  let inFlight = 0;
  let maxInFlight = 0;
  const track = async <T>(name: string, value: T): Promise<T> => {
    inFlight++;
    maxInFlight = Math.max(maxInFlight, inFlight);
    log.push(name);
    await new Promise((resolve) => setTimeout(resolve, 1));
    inFlight--;
    return value;
  };
  let rendered = 0;
  const source: FrameSource = {
    async render() {
      const n = rendered++;
      if (n === options.failRenderAt) throw new Error("context lost");
      return track(`render ${n}`, new Blob(["png"]));
    },
    dispose() { log.push("dispose"); },
  };
  const sink: FrameSink = {
    fetchFrame: async (frame) => track(`fetch ${frame}`, DATA),
    uploadFrame: async (frame) => {
      if (frame === options.failUploadAt) throw new Error("413");
      await track(`upload ${frame}`, undefined);
    },
  };
  return { log, source, sink, maxInFlight: () => maxInFlight };
}

const settle = () => new Promise((resolve) => setTimeout(resolve, 60));

test("frames are drawn and uploaded in order, one at a time", async () => {
  const h = harness();
  const done: number[] = [];
  const recorder = createTessellatedRecorder(h.source, h.sink, (frame) => done.push(frame), () => assert.fail("error"));
  recorder.frameReady(1);
  recorder.frameReady(0);
  recorder.frameReady(2);
  await settle();
  assert.deepEqual(done.sort(), [0, 1, 2]);
  assert.equal(h.maxInFlight(), 1);
  // Frame 1 started before 0 and 2 arrived; the rest follow in order, each finished before the next.
  const uploads = h.log.filter((l) => l.startsWith("upload"));
  assert.deepEqual(uploads, ["upload 1", "upload 0", "upload 2"]);
  const lastFetch = h.log.lastIndexOf("fetch 2");
  assert.ok(h.log.indexOf("upload 0") < lastFetch);
});

test("a replayed frame_ready is not drawn twice", async () => {
  const h = harness();
  const done: number[] = [];
  const recorder = createTessellatedRecorder(h.source, h.sink, (frame) => done.push(frame), () => assert.fail("error"));
  recorder.frameReady(0);
  recorder.frameReady(0);
  await settle();
  recorder.frameReady(0);
  await settle();
  assert.deepEqual(done, [0]);
});

test("a render failure is reported once and ends the loop", async () => {
  const h = harness({ failRenderAt: 1 });
  const errors: unknown[] = [];
  const done: number[] = [];
  const recorder = createTessellatedRecorder(h.source, h.sink, (frame) => done.push(frame), (e) => errors.push(e));
  for (const frame of [0, 1, 2]) recorder.frameReady(frame);
  await settle();
  assert.deepEqual(done, [0]);
  assert.equal(errors.length, 1);
  assert.match(String(errors[0]), /context lost/);
});

test("an upload failure is reported", async () => {
  const h = harness({ failUploadAt: 0 });
  const errors: unknown[] = [];
  const recorder = createTessellatedRecorder(h.source, h.sink, () => {}, (e) => errors.push(e));
  recorder.frameReady(0);
  await settle();
  assert.equal(errors.length, 1);
});

test("dispose releases the renderer and ignores later frames", async () => {
  const h = harness();
  const done: number[] = [];
  const recorder = createTessellatedRecorder(h.source, h.sink, (frame) => done.push(frame), () => assert.fail("error"));
  recorder.dispose();
  recorder.frameReady(0);
  await settle();
  assert.deepEqual(done, []);
  assert.deepEqual(h.log, ["dispose"]);
});

test("parseRecordingFrame splits the mesh from the line JSON", () => {
  const mesh = new Uint8Array([1, 2, 3, 4, 5]);
  const json = new TextEncoder().encode(JSON.stringify({ coastline_segments: [] }));
  const body = new Uint8Array(4 + mesh.length + json.length);
  new DataView(body.buffer).setUint32(0, mesh.length, true);
  body.set(mesh, 4);
  body.set(json, 4 + mesh.length);
  const parsed = parseRecordingFrame(body.buffer);
  assert.deepEqual([...new Uint8Array(parsed.mesh)], [1, 2, 3, 4, 5]);
  assert.deepEqual(parsed.lines, { coastline_segments: [] });
});

test("a frame another tab already drew (fetch gives null) is skipped, not an error", async () => {
  const h = harness();
  const errors: unknown[] = [];
  const done: number[] = [];
  const sink: FrameSink = { ...h.sink, fetchFrame: async (frame) => (frame === 0 ? null : DATA) };
  const recorder = createTessellatedRecorder(h.source, sink, (frame) => done.push(frame), (e) => errors.push(e));
  recorder.frameReady(0);
  recorder.frameReady(1);
  await settle();
  assert.deepEqual(errors, []);
  assert.deepEqual(done, [1]);
});
