import assert from "node:assert/strict";
import { test, type TestContext } from "node:test";
import { AnimationDisconnected, animateWorld, attachAnimationStream, fetchAnimationFrame, uploadAnimationFrame } from "../src/api";

const job = { job_id: "first", active: true, frame: 34, total: 480, projection: "eckert4", view: "combinedTessellated" };
const ready = { type: "frame_ready", frame: 34 };
const progress = { type: "progress", frame: 34, total: 480 };
const done = { type: "done", job_id: "first", video_base64: "video", mime: "video/mp4" };

function stream(...lines: object[]) {
  return new Response(lines.map(line => JSON.stringify(line) + "\n").join(""));
}

function interrupted() {
  let sent = false;
  return new Response(new ReadableStream({
    pull(controller) {
      if (sent) return controller.error(new TypeError("Error in input stream"));
      controller.enqueue(new TextEncoder().encode(JSON.stringify(progress) + "\n"));
      sent = true;
    },
  }));
}

function mockRequests(t: TestContext, responses: (Response | Error)[]) {
  const requests: string[] = [];
  t.mock.method(globalThis, "fetch", async (url: string, init: RequestInit = {}) => {
    requests.push((init.method ?? "GET") + " " + url.split("/worlds/w/")[1]);
    const next = responses.shift();
    assert.ok(next, "unexpected request");
    if (next instanceof Error) throw next;
    return next;
  });
  return requests;
}

function start(frames: number[] = []) {
  return animateWorld("w", "eckert4", "combinedTessellated", 2200, 1222, undefined, 10000, 10, 480,
    undefined, undefined, false, false, undefined, frame => frames.push(frame));
}

test("a broken POST stream resumes pending draws over GET and survives another drop after progress", async t => {
  const requests = mockRequests(t, [
    interrupted(), Response.json({ animation: job }), Response.json({ animation: job }),
    stream(ready, { ...progress, frame: 35 }), Response.json({ animation: { ...job, frame: 35 } }),
    stream({ ...ready, frame: 35 }, done),
  ]);
  const frames: number[] = [];
  assert.equal((await start(frames)).videoBase64, "video");
  assert.deepEqual(frames, [34, 35]);
  assert.deepEqual(requests, ["POST animate", "GET run", "GET run", "GET animate/stream", "GET run", "GET animate/stream"]);
});

test("a reloaded tab collects the same job's buffered video after a truncated stream", async t => {
  const requests = mockRequests(t, [
    new Response('{"type":"done","video_base64":"trunc'), Response.json({ animation: { ...job, active: false, has_result: true } }), stream(done),
  ]);
  assert.equal((await attachAnimationStream("w", undefined, undefined, undefined, job.job_id)).videoBase64, "video");
  assert.deepEqual(requests, ["GET animate/stream", "GET run", "GET animate/stream"]);
});

test("a replacement job is never attached", async t => {
  const requests = mockRequests(t, [stream(progress), Response.json({ animation: job }),
    Response.json({ animation: { ...job, job_id: "other" } })]);
  await assert.rejects(start(), /without a result/);
  assert.equal(requests.length, 3);
});

test("a terminal error line does not trigger reconnect", async t => {
  const requests = mockRequests(t, [stream({ type: "error", detail: "encoder failed" })]);
  await assert.rejects(attachAnimationStream("w"), /encoder failed/);
  assert.deepEqual(requests, ["GET animate/stream"]);
});

test("cancelling a reconnect prevents further requests", async t => {
  const controller = new AbortController();
  const requests = mockRequests(t, [stream(progress)]);
  await assert.rejects(attachAnimationStream("w", () => controller.abort(), controller.signal), { name: "AbortError" });
  assert.deepEqual(requests, ["GET animate/stream"]);
});

test("a refused start is never retried or attached to another tab's recording", async t => {
  const requests = mockRequests(t, [new Response("busy", { status: 503 })]);
  await assert.rejects(start(), /busy/);
  assert.deepEqual(requests, ["POST animate"]);
});

test("replaying the same progress cannot reset the reconnect limit", async t => {
  const delays: number[] = [];
  t.mock.method(globalThis, "setTimeout", (callback: () => void, ms: number) => {
    if (ms < 10_000) {
      delays.push(ms);
      queueMicrotask(callback);
    }
  });
  const requests = mockRequests(t, [stream(progress), ...Array.from({ length: 5 },
    () => [Response.json({ animation: job }), stream(progress)]).flat()]);
  await assert.rejects(attachAnimationStream("w"), AnimationDisconnected);
  assert.equal(requests.length, 11);
  assert.deepEqual(delays, [1000, 2000, 4000, 8000]);
});

test("failed frame transfers retry the same snapshot and PNG without stopping", async t => {
  const requests = mockRequests(t, [
    new DOMException("The operation timed out.", "TimeoutError"), new Response("mesh"), new Response("busy", { status: 502 }), new Response(),
  ]);
  assert.equal(new TextDecoder().decode((await fetchAnimationFrame("w", 34))!), "mesh");
  await uploadAnimationFrame("w", 34, new Blob(["png"]));
  assert.deepEqual(requests, ["GET", "GET", "POST", "POST"].map(method => method + " animate/frames/34"));
});

test("an invalid frame fails without retrying", async t => {
  const requests = mockRequests(t, [new Response("wrong size", { status: 400 })]);
  await assert.rejects(uploadAnimationFrame("w", 34, new Blob()), /wrong size/);
  assert.equal(requests.length, 1);
});


test("an unavailable frame transfer leaves the recording alive after bounded retries", async t => {
  t.mock.method(globalThis, "setTimeout", (callback: () => void) => queueMicrotask(callback));
  const requests = mockRequests(t, Array.from({ length: 6 }, () => new TypeError("offline")));
  await assert.rejects(fetchAnimationFrame("w", 34), AnimationDisconnected);
  assert.deepEqual(requests, Array(6).fill("GET animate/frames/34"));
});
