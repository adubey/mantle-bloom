import "./domSetup";
import assert from "node:assert/strict";
import { StrictMode } from "react";
import { afterEach, describe, it } from "node:test";
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import { nearestStop, type WaterRun } from "../src/lessons/water/waterModel";
import { body, DATASET, deferred, fake } from "./waterFixtures";
import { WARM_SUNLIGHT, useWater, waterApi, type WaterApi } from "../src/lessons/water/useWater";

afterEach(cleanup);

const fakeApi: WaterApi = { run: async (stop) => fake(stop) };

describe("useWater", () => {
  it("asks for today's sunlight first, then the guided one, and shows both", async () => {
    const asked: number[] = [];
    const counting: WaterApi = { run: async (stop) => { asked.push(stop); return fake(stop); } };
    const { result } = renderHook(() => useWater(counting));
    await waitFor(() => assert.equal(result.current.warmed, 2));
    assert.deepEqual(asked, [0, 4], "each is asked for once, today's sunlight first");
    assert.equal(result.current.baseline?.sunlight, 0);
    assert.equal(result.current.guided?.sunlight, 4);
    assert.deepEqual(WARM_SUNLIGHT, [0, 4]);
    assert.equal(result.current.run?.sunlight, 0);
    assert.equal(result.current.busy, false);
  });

  it("loads any other setting only when it is selected, and only once", async () => {
    const asked: number[] = [];
    const counting: WaterApi = { run: async (stop) => { asked.push(stop); return fake(stop); } };
    const { result } = renderHook(() => useWater(counting));
    await waitFor(() => assert.equal(result.current.warmed, 2));
    assert.ok(!asked.includes(-2));
    act(() => result.current.setSunlight(-2));
    await waitFor(() => assert.equal(result.current.run?.sunlight, -2));
    act(() => result.current.setSunlight(0));
    act(() => result.current.setSunlight(-2));
    await waitFor(() => assert.equal(result.current.run?.sunlight, -2));
    assert.deepEqual(asked.filter((s) => s === -2), [-2]);
  });

  it("shares one request when the warm-up and the selector want the same setting", async () => {
    const asked: number[] = [];
    const gate = deferred<void>();
    const slow: WaterApi = { run: async (stop) => { asked.push(stop); await gate.promise; return fake(stop); } };
    const { result } = renderHook(() => useWater(slow));
    await waitFor(() => assert.deepEqual(asked, [0]));
    act(() => result.current.setSunlight(0));
    gate.resolve();
    await waitFor(() => assert.equal(result.current.warmed, 2));
    assert.equal(asked.filter((s) => s === 0).length, 1);
  });

  it("keeps the last answer on screen while a new setting loads, but gives no answer for it yet", async () => {
    const gate = deferred<WaterRun>();
    const slow: WaterApi = { run: async (stop) => (stop === 2 ? gate.promise : fake(stop)) };
    const { result } = renderHook(() => useWater(slow));
    await waitFor(() => assert.equal(result.current.warmed, 2));
    act(() => result.current.setSunlight(2));
    await waitFor(() => assert.equal(result.current.busy, true));
    assert.equal(result.current.run, null, "a gate reading `run` sees nothing for a setting that has not arrived");
    assert.equal(result.current.shown?.sunlight, 0, "the table still shows the last answer");
    gate.resolve(fake(2));
    await waitFor(() => assert.equal(result.current.run?.sunlight, 2));
    assert.equal(result.current.shown?.sunlight, 2);
  });

  it("lets the latest selection win when answers arrive late and out of order", async () => {
    const gates = new Map<number, ReturnType<typeof deferred<WaterRun>>>([[-4, deferred()], [-2, deferred()]]);
    const slow: WaterApi = { run: async (stop) => (gates.has(stop) ? gates.get(stop)!.promise : fake(stop)) };
    const { result } = renderHook(() => useWater(slow));
    await waitFor(() => assert.equal(result.current.warmed, 2));
    act(() => result.current.setSunlight(-4));
    act(() => result.current.setSunlight(-2));
    gates.get(-2)!.resolve(fake(-2));
    await waitFor(() => assert.equal(result.current.run?.sunlight, -2));
    gates.get(-4)!.resolve(fake(-4)); // the earlier selection answers last
    await act(async () => { await Promise.resolve(); });
    assert.equal(result.current.sunlight, -2);
    assert.equal(result.current.run?.sunlight, -2, "a late answer for an earlier selection never replaces the current one");
    act(() => result.current.setSunlight(-4));
    await waitFor(() => assert.equal(result.current.run?.sunlight, -4), { timeout: 2000 });
  });

  it("refuses an answer for another setting than the one asked for", async () => {
    const wrong: WaterApi = { run: async () => fake(4) };
    const { result } = renderHook(() => useWater(wrong, [0, 4]));
    await waitFor(() => assert.match(result.current.error ?? "", /incomplete/));
    assert.equal(result.current.run, null, "today's sunlight is not satisfied by the guided answer");
    assert.equal(result.current.baseline, null);
  });

  it("accepts the server's nearest-stop answer for a raw selector value, and asks for the stop itself", async () => {
    const asked: number[] = [];
    // A server that snaps, as `snap_water_sunlight` does: an unprepared value is answered with the nearest stop.
    const snapping: WaterApi = { run: async (stop) => { asked.push(stop); return fake(nearestStop(stop, [-4, -2, 0, 2, 4])); } };
    const { result } = renderHook(() => useWater(snapping));
    await waitFor(() => assert.equal(result.current.warmed, 2));
    act(() => result.current.setSunlight(3)); // a tie: the stop nearer today's sunlight
    await waitFor(() => assert.equal(result.current.run?.sunlight, 2));
    assert.equal(result.current.error, null);
    act(() => result.current.setSunlight(2));
    await waitFor(() => assert.equal(result.current.run?.sunlight, 2));
    act(() => result.current.setSunlight(2.4));
    await waitFor(() => assert.equal(result.current.run?.sunlight, 2));
    assert.deepEqual(asked.filter((s) => s === 2 || s === 3 || s === 2.4), [2], "3, 2 and 2.4 share one request for stop 2");
  });

  it("refuses an answer for a stop that is not the nearest to the one asked for", async () => {
    const wrong: WaterApi = { run: async (stop) => fake(stop === 0 ? 0 : stop === 4 ? 4 : 2) };
    const { result } = renderHook(() => useWater(wrong));
    await waitFor(() => assert.equal(result.current.warmed, 2));
    act(() => result.current.setSunlight(-4)); // answered with stop 2
    await waitFor(() => assert.match(result.current.error ?? "", /incomplete/));
    assert.equal(result.current.run, null);
  });

  it("keeps a warm-up failure when the student moves to a setting already loaded, and clears a selector failure", async () => {
    const flaky: WaterApi = { run: async (stop) => { if (stop === 4 || stop === -2) throw new Error(`no ${stop}`); return fake(stop); } };
    const { result } = renderHook(() => useWater(flaky));
    await waitFor(() => assert.match(result.current.error ?? "", /no 4/));
    act(() => result.current.setSunlight(-2));
    await waitFor(() => assert.match(result.current.error ?? "", /no -2/));
    act(() => result.current.setSunlight(0)); // already loaded: the selector's failure goes, the guided one stays
    await waitFor(() => assert.match(result.current.error ?? "", /no 4/));
    assert.equal(result.current.guided, null);
    assert.equal(result.current.run?.sunlight, 0);
  });

  it("is busy while a selected setting loads even after the warm-up has failed", async () => {
    const gate = deferred<WaterRun>();
    const partial: WaterApi = { run: async (stop) => { if (stop === 4) throw new Error("no 4"); return stop === -2 ? gate.promise : fake(stop); } };
    const { result } = renderHook(() => useWater(partial));
    await waitFor(() => assert.match(result.current.error ?? "", /no 4/));
    act(() => result.current.setSunlight(-2));
    await waitFor(() => assert.equal(result.current.busy, true));
    assert.equal(result.current.run, null);
    gate.resolve(fake(-2));
    await waitFor(() => assert.equal(result.current.run?.sunlight, -2));
    assert.equal(result.current.busy, false);
  });

  it("counts a warm-up value that is not a stop as the stop the server snaps it to", async () => {
    const snapping: WaterApi = { run: async (stop) => fake(nearestStop(stop, [-4, -2, 0, 2, 4])) };
    const { result } = renderHook(() => useWater(snapping, [0, 3]));
    await waitFor(() => assert.equal(result.current.warmed, 2));
    assert.equal(result.current.guided?.sunlight, 2);
  });

  it("does not ask for more answers when retry is pressed in the incompatible state", async () => {
    let swapped = false;
    const asked: number[] = [];
    const changing: WaterApi = { run: async (stop) => { asked.push(stop); return fake(stop, swapped ? "e".repeat(64) : undefined); } };
    const { result } = renderHook(() => useWater(changing));
    await waitFor(() => assert.equal(result.current.warmed, 2));
    swapped = true;
    act(() => result.current.setSunlight(2));
    await waitFor(() => assert.equal(result.current.incompatible, true));
    const before = asked.length;
    act(() => result.current.retry());
    await act(async () => { await new Promise((r) => setTimeout(r, 10)); });
    assert.equal(asked.length, before, "only a reload helps");
  });

  it("keeps reporting the changed dataset as an error after the selector's own error has been cleared", async () => {
    let swapped = false;
    const changing: WaterApi = { run: async (stop) => fake(stop, swapped ? "e".repeat(64) : undefined) };
    const { result } = renderHook(() => useWater(changing));
    await waitFor(() => assert.equal(result.current.warmed, 2));
    swapped = true;
    act(() => result.current.setSunlight(2));
    await waitFor(() => assert.equal(result.current.incompatible, true));
    await act(async () => { await new Promise((r) => setTimeout(r, 20)); });
    assert.match(result.current.error ?? "", /data changed/);
  });

  it("puts the selector back on today's sunlight when it reloads", async () => {
    const { result } = renderHook(() => useWater(fakeApi));
    await waitFor(() => assert.equal(result.current.warmed, 2));
    act(() => result.current.setSunlight(2));
    await waitFor(() => assert.equal(result.current.run?.sunlight, 2));
    act(() => result.current.reload());
    assert.equal(result.current.sunlight, 0);
    await waitFor(() => assert.equal(result.current.run?.sunlight, 0));
  });

  it("does not send a second request for a setting that is still on its way when retry is pressed", async () => {
    const asked: number[] = [];
    const gate = deferred<void>();
    const slow: WaterApi = { run: async (stop) => { asked.push(stop); if (stop === 4) await gate.promise; if (stop === -2) throw new Error("429"); return fake(stop); } };
    const { result } = renderHook(() => useWater(slow));
    await waitFor(() => assert.deepEqual(asked, [0, 4]));
    act(() => result.current.setSunlight(-2));
    await waitFor(() => assert.match(result.current.error ?? "", /429/));
    act(() => result.current.retry());
    await act(async () => { await new Promise((r) => setTimeout(r, 10)); });
    assert.equal(asked.filter((s) => s === 4).length, 1, "the slow guided request is not asked for again");
    gate.resolve();
    await waitFor(() => assert.equal(result.current.guided?.sunlight, 4));
  });

  it("reports a failed first load and recovers on retry", async () => {
    let fail = true;
    const flaky: WaterApi = { run: async (stop) => { if (fail) throw new Error("down"); return fake(stop); } };
    const { result } = renderHook(() => useWater(flaky));
    await waitFor(() => assert.match(result.current.error ?? "", /down/));
    assert.equal(result.current.run, null);
    assert.equal(result.current.busy, false);
    fail = false;
    act(() => result.current.retry());
    await waitFor(() => assert.equal(result.current.warmed, 2));
    assert.equal(result.current.error, null);
  });

  it("stops warming at the first error and keeps what it already has", async () => {
    const asked: number[] = [];
    const partial: WaterApi = { run: async (stop) => { asked.push(stop); if (stop === 4) throw new Error("no guided"); return fake(stop); } };
    const { result } = renderHook(() => useWater(partial, [0, 4, 2]));
    await waitFor(() => assert.match(result.current.error ?? "", /no guided/));
    assert.deepEqual(asked, [0, 4], "the third setting is not tried after the second failed");
    assert.equal(result.current.baseline?.sunlight, 0, "today's answer stays");
    assert.equal(result.current.run?.sunlight, 0);
  });

  it("stops asking once the page is gone, and aborts what is in flight", async () => {
    const asked: number[] = [];
    const signals: (AbortSignal | undefined)[] = [];
    const gate = deferred<void>();
    const slow: WaterApi = { run: async (stop, signal) => { asked.push(stop); signals.push(signal); await gate.promise; return fake(stop); } };
    const { unmount } = renderHook(() => useWater(slow));
    await waitFor(() => assert.deepEqual(asked, [0]));
    unmount();
    assert.equal(signals[0]?.aborted, true);
    gate.resolve();
    await new Promise((r) => setTimeout(r, 20));
    assert.deepEqual(asked, [0], "the guided setting is never asked for after unmount");
  });

  it("rejects an answer from another dataset and offers a clean reload", async () => {
    let swapped = false;
    const changing: WaterApi = { run: async (stop) => fake(stop, swapped ? "b".repeat(64) : undefined) };
    const { result } = renderHook(() => useWater(changing));
    await waitFor(() => assert.equal(result.current.warmed, 2));
    swapped = true;
    act(() => result.current.setSunlight(2));
    await waitFor(() => assert.equal(result.current.incompatible, true));
    assert.equal(result.current.run, null, "the mismatched answer is not used");
    assert.equal(result.current.baseline?.sunlight, 0);
    act(() => result.current.reload());
    await waitFor(() => assert.equal(result.current.warmed, 2));
    assert.equal(result.current.incompatible, false);
    assert.equal(result.current.baseline?.dataset.fingerprint, "b".repeat(64), "the reload starts from the new dataset");
  });

  it("loads without an error under React's strict mode, which mounts, unmounts and mounts again", async () => {
    const asked: number[] = [];
    // A request that rejects the moment its signal aborts, as a real fetch does.
    const abortable: WaterApi = {
      run: (stop, signal) => new Promise((resolve, reject) => {
        asked.push(stop);
        signal?.addEventListener("abort", () => reject(new DOMException("aborted", "AbortError")));
        setTimeout(() => resolve(fake(stop)), 5);
      }),
    };
    const { result } = renderHook(() => useWater(abortable), { wrapper: StrictMode });
    await waitFor(() => assert.equal(result.current.warmed, 2));
    assert.equal(result.current.error, null, "the first mount's cancelled request is not shown as a failure");
    assert.equal(result.current.run?.sunlight, 0);
    assert.equal(result.current.busy, false);
  });

  it("asks past the browser's cache after a mismatch, so one reload ends it", async () => {
    // The browser's cache holds the old dataset for today's and the guided setting; a request past it gets the new one.
    const calls: { stop: number; fresh: boolean | undefined }[] = [];
    const cached = (stop: number, fresh?: boolean) => fake(stop, fresh || stop === -2 ? "c".repeat(64) : undefined);
    const caching: WaterApi = { run: async (stop, _signal, fresh) => { calls.push({ stop, fresh }); return cached(stop, fresh); } };
    const { result } = renderHook(() => useWater(caching));
    await waitFor(() => assert.equal(result.current.warmed, 2));
    act(() => result.current.setSunlight(-2)); // the one answer the browser had not cached: already the new dataset
    await waitFor(() => assert.equal(result.current.incompatible, true));
    act(() => result.current.reload());
    await waitFor(() => assert.equal(result.current.warmed, 2));
    assert.equal(result.current.incompatible, false);
    assert.equal(result.current.baseline?.dataset.fingerprint, "c".repeat(64));
    assert.ok(calls.slice(-2).every((c) => c.fresh === true), "every request after the reload skips the cache");
    assert.ok(calls.slice(0, 3).every((c) => !c.fresh), "before the mismatch nothing was forced");
  });

  it("does not let an answer that arrives after a reload start a mismatch", async () => {
    const stale = deferred<WaterRun>();
    let reloaded = false;
    const slow: WaterApi = {
      run: async (stop) => (stop === 2 && !reloaded ? stale.promise : fake(stop, reloaded ? "d".repeat(64) : undefined)),
    };
    const { result } = renderHook(() => useWater(slow));
    await waitFor(() => assert.equal(result.current.warmed, 2));
    act(() => result.current.setSunlight(2));
    reloaded = true;
    act(() => result.current.reload());
    await waitFor(() => assert.equal(result.current.warmed, 2));
    stale.resolve(fake(2)); // the pre-reload request answers with the old dataset, after the reload
    await act(async () => { await new Promise((r) => setTimeout(r, 10)); });
    assert.equal(result.current.incompatible, false);
    assert.equal(result.current.baseline?.dataset.fingerprint, "d".repeat(64));
  });

  it("gives no guided answer when only one setting is warmed, rather than today's under the guided name", async () => {
    const { result } = renderHook(() => useWater(fakeApi, [0]));
    await waitFor(() => assert.equal(result.current.warmed, 1));
    assert.equal(result.current.guided, null);
  });

  it("warms the two settings the dataset names as today's and the guided one", () => {
    assert.deepEqual(WARM_SUNLIGHT, [DATASET.control.default, DATASET.control.guided_target]);
  });

  it("works from a first request that is slow, so Start does not have to wait for it", async () => {
    const gate = deferred<WaterRun>();
    const slow: WaterApi = { run: async (stop) => (stop === 0 ? gate.promise : fake(stop)) };
    const { result } = renderHook(() => useWater(slow));
    assert.equal(result.current.busy, true);
    assert.equal(result.current.run, null);
    gate.resolve(fake(0));
    await waitFor(() => assert.equal(result.current.warmed, 2));
    assert.equal(result.current.busy, false);
  });
});

describe("waterApi", () => {
  const realFetch = globalThis.fetch;
  afterEach(() => { globalThis.fetch = realFetch; });

  it("asks again past the browser's cache once when the answer it got is incomplete", async () => {
    const seen: (string | undefined)[] = [];
    globalThis.fetch = (async (_url: unknown, init?: RequestInit) => {
      seen.push(init?.cache);
      return new Response(JSON.stringify(seen.length === 1 ? { sunlight: 0 } : body(0)));
    }) as typeof fetch;
    const run = await waterApi.run(0);
    assert.deepEqual(seen, ["default", "reload"]);
    assert.equal(run.sunlight, 0);
  });

  it("gives up with the lesson's message when the second answer is incomplete too, or the server fails", async () => {
    globalThis.fetch = (async () => new Response(JSON.stringify({}))) as typeof fetch;
    await assert.rejects(waterApi.run(0), /incomplete/);
    let fetches = 0;
    globalThis.fetch = (async () => { fetches += 1; return new Response("down", { status: 503 }); }) as typeof fetch;
    await assert.rejects(waterApi.run(0), /503/);
    assert.equal(fetches, 1, "a server error is reported at once, not asked for again past the cache");
  });

  it("asks again past the cache when the body is not JSON, as for any answer the page cannot read", async () => {
    const seen: (string | undefined)[] = [];
    globalThis.fetch = (async (_url: unknown, init?: RequestInit) => {
      seen.push(init?.cache);
      return new Response(seen.length === 1 ? "{\"truncated\":" : JSON.stringify(body(0)));
    }) as typeof fetch;
    assert.equal((await waterApi.run(0)).sunlight, 0);
    assert.deepEqual(seen, ["default", "reload"]);
  });

  it("goes straight past the browser's cache when asked for a fresh answer", async () => {
    const seen: (string | undefined)[] = [];
    globalThis.fetch = (async (_url: unknown, init?: RequestInit) => { seen.push(init?.cache); return new Response(JSON.stringify(body(0))); }) as typeof fetch;
    await waterApi.run(0, undefined, true);
    assert.deepEqual(seen, ["reload"]);
  });

  it("asks for the setting and the response version, and does not retry an aborted request", async () => {
    const urls: string[] = [];
    globalThis.fetch = (async (url: unknown) => { urls.push(String(url)); return new Response(JSON.stringify(body(4))); }) as typeof fetch;
    await waterApi.run(4);
    assert.match(urls[0], /\/public\/lessons\/water\?planet=earth&sunlight=4&v=\d+$/);
    await waterApi.run(4, undefined, false, "made_up");
    assert.match(urls[1], /\/public\/lessons\/water\?planet=made_up&sunlight=4&v=\d+$/);
    const controller = new AbortController();
    controller.abort();
    urls.length = 0;
    globalThis.fetch = (async (url: unknown) => { urls.push(String(url)); throw new DOMException("aborted", "AbortError"); }) as typeof fetch;
    await assert.rejects(waterApi.run(4, controller.signal));
    assert.equal(urls.length, 1, "an abort is final");
  });
});
