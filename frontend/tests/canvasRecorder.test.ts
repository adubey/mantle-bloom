import assert from "node:assert/strict";
import { test } from "node:test";
import { pickVideoMime, recordingFilename } from "../src/range/canvasRecorder";

test("pickVideoMime takes the first format the browser supports", () => {
  assert.equal(pickVideoMime((m) => m === "video/webm"), "video/webm");
  assert.equal(pickVideoMime((m) => m.startsWith("video/webm;codecs=vp9")), "video/webm;codecs=vp9");
  assert.equal(pickVideoMime(() => false), null);
});

test("recordingFilename names the container and the time", () => {
  const when = new Date("2026-12-09T14:21:26.123Z");
  assert.equal(recordingFilename("video/webm;codecs=vp9", when), "mountain-range-2026-12-09T14-21-26.webm");
  assert.equal(recordingFilename("video/mp4", when), "mountain-range-2026-12-09T14-21-26.mp4");
});
