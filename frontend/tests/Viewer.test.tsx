import { resetDom } from "./domSetup";
import assert from "node:assert/strict";
import { afterEach, beforeEach, describe, it, type TestContext } from "node:test";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import Viewer from "../src/Viewer";
import type { WorldRecord } from "../src/api";
import type { PublicState, PublicWorldListing } from "../src/publicApi";

const TINY_PNG_BASE64 =
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII=";

function makeListing(overrides: Partial<PublicWorldListing> & { world_id: string; name: string }): PublicWorldListing {
  return {
    revision: "rev-1",
    seed: 42,
    elapsed_years: 100_000,
    running: false,
    is_default: false,
    ...overrides,
  };
}

function makeState(listing: PublicWorldListing, overrides: Partial<PublicState> = {}): PublicState {
  return {
    name: listing.name,
    view: "combined",
    rotation: [1, 0, 0, 0, 1, 0, 0, 0, 1],
    is_default: listing.is_default,
    world: {
      revision: listing.revision,
      seed: listing.seed,
      elapsed_years: listing.elapsed_years,
    },
    running: listing.running,
    steps_remaining: 3,
    step_limit: 3,
    step_years: 50_000,
    step_progress: null,
    ...overrides,
  };
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function abortablePending(signal?: AbortSignal | null): Promise<Response> {
  return new Promise((_resolve, reject) => {
    if (signal?.aborted) {
      reject(new DOMException("Aborted", "AbortError"));
      return;
    }
    signal?.addEventListener("abort", () => reject(new DOMException("Aborted", "AbortError")), { once: true });
  });
}

interface FetchMockOptions {
  worlds: () => PublicWorldListing[];
  onOverlay?: (layer: string) => void;
  onRender?: (view: string) => void;
  ownedWorlds?: () => WorldRecord[];
  states?: Record<string, Partial<PublicState>>;
  onStep?: (worldId: string) => Response | Promise<Response>;
  onSaveWorld?: (worldId: string) => Response | Promise<Response>;
  admin?: boolean;
  billingAvailable?: boolean;
  user?: { name: string | null; provider: string; tier?: "free" | "paid"; manage_subscription?: boolean } | null;
}

function handlePublicWorldFetch(
  url: URL,
  init: RequestInit | undefined,
  { worlds, states = {}, onStep, onOverlay, onRender }: Pick<FetchMockOptions, "worlds" | "states" | "onStep" | "onOverlay" | "onRender">,
): Promise<Response> | Response | null {
  const match = /^\/public\/worlds\/([^/]+)\/(world|render|overlay|step)$/.exec(url.pathname);
  if (!match) return null;
  const worldId = decodeURIComponent(match[1]);
  const endpoint = match[2];
  const listing = worlds().find((w) => w.world_id === worldId);
  if (endpoint === "world") {
    if (url.searchParams.has("after")) return abortablePending(init?.signal);
    if (!listing) return jsonResponse({ detail: "Not found" }, 404);
    return jsonResponse(makeState(listing, states[worldId]));
  }
  // Tell a test which layer or view this request asked for.
  const observed = { overlay: { param: "layer", notify: onOverlay }, render: { param: "view", notify: onRender } }[endpoint];
  observed?.notify?.(url.searchParams.get(observed.param) ?? "");
  if (endpoint === "render" || endpoint === "overlay") {
    return jsonResponse({
      revision: listing?.revision ?? "rev-1",
      seed: listing?.seed ?? 42,
      elapsed_years: listing?.elapsed_years ?? 100_000,
      image_base64: TINY_PNG_BASE64,
    });
  }
  if (endpoint === "step" && onStep) return onStep(worldId);
  return null;
}

function installFetchMock({ worlds, ownedWorlds = () => [], states = {}, onStep, onOverlay, onRender, onSaveWorld, admin = false, billingAvailable = false, user = null }: FetchMockOptions): { worldsCalls: () => number } {
  let publicWorldsCalls = 0;
  globalThis.fetch = (async (input: string | URL | Request, init?: RequestInit): Promise<Response> => {
    const rawUrl = typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
    const url = new URL(rawUrl, "http://localhost");

    if (url.pathname === "/auth/session") {
      return jsonResponse({ admin, local: false, login: admin ? "owner" : null, login_available: false, billing_available: billingAvailable, user });
    }
    if (url.pathname === "/worlds") {
      return jsonResponse({ worlds: ownedWorlds() });
    }
    const saveMatch = /^\/worlds\/([^/]+)\/save$/.exec(url.pathname);
    if (saveMatch && onSaveWorld) {
      return onSaveWorld(decodeURIComponent(saveMatch[1]));
    }
    if (url.pathname === "/public/worlds") {
      publicWorldsCalls += 1;
      return jsonResponse({ worlds: worlds() });
    }

    const publicResp = handlePublicWorldFetch(url, init, { worlds, states, onStep, onOverlay, onRender });
    if (publicResp) return publicResp;

    throw new Error(`Unexpected fetch: ${url.pathname}${url.search}`);
  }) as typeof fetch;

  return { worldsCalls: () => publicWorldsCalls };
}

describe("Viewer (/view)", () => {
  const realFetch = globalThis.fetch;

  beforeEach(() => {
    resetDom("http://localhost/view");
  });

  afterEach(() => {
    cleanup();
    globalThis.fetch = realFetch;
  });

  it("adopts a lone live world when no world is selected (#597)", async () => {
    const idle = makeListing({ world_id: "w-idle", name: "Kepler-186 f", running: false });
    const live = makeListing({ world_id: "w-live", name: "TRAPPIST-1 e", running: true, elapsed_years: 2_400_000 });
    installFetchMock({ worlds: () => [idle, live] });

    render(<Viewer />);

    await screen.findByText("TRAPPIST-1 e");
    assert.equal(window.location.search, "?world=w-live");
    const select = screen.getByLabelText("World") as HTMLSelectElement;
    assert.equal(select.value, "w-live");
    assert.ok(screen.getByText("● Live"));
  });

  it("prefers the default world over a lone live world", async () => {
    const live = makeListing({ world_id: "w-live", name: "TRAPPIST-1 e", running: true });
    const def = makeListing({ world_id: "w-def", name: "Proxima Centauri b", is_default: true });
    installFetchMock({ worlds: () => [live, def] });

    render(<Viewer />);

    await screen.findByText("Proxima Centauri b");
    assert.equal(window.location.search, "?world=w-def");
  });

  it("falls back to the first listed world when multiple live worlds exist without a default", async () => {
    const idle = makeListing({ world_id: "w-idle", name: "Kepler-186 f", running: false });
    const live1 = makeListing({ world_id: "w-live-1", name: "TRAPPIST-1 e", running: true });
    const live2 = makeListing({ world_id: "w-live-2", name: "LHS 1140 b", running: true });
    installFetchMock({ worlds: () => [idle, live1, live2] });

    render(<Viewer />);

    await screen.findByText("Kepler-186 f");
    assert.equal(window.location.search, "?world=w-idle");
  });

  it("keeps an explicit valid ?world= even when another world is marked default", async () => {
    resetDom("http://localhost/view?world=w-explicit");
    const def = makeListing({ world_id: "w-def", name: "Proxima Centauri b", is_default: true });
    const explicit = makeListing({ world_id: "w-explicit", name: "Kepler-186 f" });
    installFetchMock({ worlds: () => [def, explicit] });

    render(<Viewer />);

    await screen.findByText("Kepler-186 f");
    assert.equal(window.location.search, "?world=w-explicit");
  });

  it("keeps the selected world on 15s polling when a new live world appears (#597)", async (t: TestContext) => {
    resetDom("http://localhost/view?world=w1");
    t.mock.timers.enable({ apis: ["setInterval"] });

    const w1 = makeListing({ world_id: "w1", name: "Kepler-186 f", running: false });
    const w2 = makeListing({ world_id: "w2", name: "TRAPPIST-1 e", running: true });
    let list = [w1];
    const { worldsCalls } = installFetchMock({ worlds: () => list });

    render(<Viewer />);

    await screen.findByText("Kepler-186 f");
    assert.equal(worldsCalls(), 1);

    list = [w1, w2];
    t.mock.timers.tick(15_000);

    await waitFor(() => assert.equal(worldsCalls(), 2));
    const select = (await screen.findByLabelText("World")) as HTMLSelectElement;
    assert.equal(select.value, "w1");
    assert.equal(window.location.search, "?world=w1");
    assert.ok(screen.getByRole("option", { name: /TRAPPIST-1 e ● live/ }));
  });

  it("shows empty message when no worlds exist and falls back from unknown ?world=", async () => {
    let list: PublicWorldListing[] = [];
    installFetchMock({ worlds: () => list });

    const { unmount } = render(<Viewer />);
    await screen.findByText("No world has been generated yet. Check back later.");
    unmount();

    resetDom("http://localhost/view?world=missing");
    list = [makeListing({ world_id: "w1", name: "Kepler-186 f" })];
    render(<Viewer />);
    await screen.findByText("Kepler-186 f");
    assert.equal(window.location.search, "?world=w1");
  });

  it("advances a world, handles caught-up notices, and surfaces 429/503 refusals", async () => {
    const w1 = makeListing({ world_id: "w1", name: "Kepler-186 f", elapsed_years: 100_000 });
    let stepMode: "caught-up" | "429" | "503" = "caught-up";
    installFetchMock({
      worlds: () => [w1],
      onStep: () => {
        if (stepMode === "429") return jsonResponse({ detail: "limit" }, 429);
        if (stepMode === "503") return jsonResponse({ detail: "busy" }, 503);
        return jsonResponse({
          world: { revision: "rev-2", seed: 42, elapsed_years: 150_000 },
          computed: false,
          steps_remaining: 2,
        });
      },
    });

    render(<Viewer />);

    const advanceBtn = (await screen.findByRole("button", { name: "Step — Advance 50,000 years" })) as HTMLButtonElement;
    assert.ok(advanceBtn.textContent?.includes("Step"));
    assert.ok(advanceBtn.querySelector("svg"));
    assert.equal(advanceBtn.style.background, "#22863a");
    fireEvent.click(advanceBtn);

    await screen.findByText("The world had already changed, so you're caught up to it for free.");
    assert.ok(screen.getByText(/2 of 3 advances left in this browser/));

    stepMode = "503";
    fireEvent.click(advanceBtn);
    await screen.findByText("The world is busy with another run right now. Try again in a moment.");

    stepMode = "429";
    fireEvent.click(advanceBtn);
    await waitFor(() => assert.equal(advanceBtn.disabled, true));
    assert.notEqual(advanceBtn.style.background, "#22863a");
    assert.ok(screen.getByText(/You've used all 3 of this browser's advances\./));
  });

  it("offers the climate and plate-boundary overlays as one choice of view (#1132)", async () => {
    const w1 = makeListing({ world_id: "w1", name: "Kepler-186 f" });
    const requested: string[] = [];
    installFetchMock({ worlds: () => [w1], onOverlay: (layer) => requested.push(layer) });

    render(<Viewer />);

    await screen.findByText("Kepler-186 f");
    // The shared map alone is the first view: nothing over it, nothing fetched.
    const views = screen.getByRole("radiogroup", { name: "Views" });
    assert.equal((screen.getByLabelText("Elevation & biome") as HTMLInputElement).checked, true);
    assert.equal(requested.length, 0);
    assert.equal(screen.queryByLabelText("Overlay legend"), null);
    assert.equal(views.querySelectorAll("input[type=radio]").length, 7);

    fireEvent.click(screen.getByLabelText("Temperature"));
    await waitFor(() => assert.deepEqual(requested, ["temperatureLayer"]));
    assert.ok(screen.getByLabelText("Overlay legend").textContent?.includes("Temperature (°C)"));

    // Views are exclusive: Wind replaces Temperature, legend and all.
    fireEvent.click(screen.getByLabelText("Wind"));
    assert.equal((screen.getByLabelText("Temperature") as HTMLInputElement).checked, false);
    await waitFor(() => assert.ok(requested.includes("windLayer")));
    const legend = screen.getByLabelText("Overlay legend");
    assert.ok(legend.textContent?.includes("Wind"));
    assert.ok(!legend.textContent?.includes("Temperature (°C)"));

    // Back to a view already shown is served from what's already loaded.
    fireEvent.click(screen.getByLabelText("Temperature"));
    assert.equal(requested.filter((layer) => layer === "temperatureLayer").length, 1);

    fireEvent.click(screen.getByLabelText("Elevation & biome"));
    assert.equal(screen.queryByLabelText("Overlay legend"), null);
  });

  it("falls back to Elevation and disables the climate overlays while the world has no current climate (#1295)", async () => {
    const w1 = makeListing({ world_id: "w1", name: "Kepler-186 f" });
    const rendered: string[] = [];
    const requested: string[] = [];
    installFetchMock({
      worlds: () => [w1],
      onRender: (view) => rendered.push(view),
      onOverlay: (layer) => requested.push(layer),
      states: { w1: { world: { revision: "rev-1", seed: 42, elapsed_years: 100_000, climate_availability: "off" } } },
    });

    render(<Viewer />);

    await screen.findByText("Kepler-186 f");
    // The owner shared Elevation & Biome, but the guest sees terrain alone, with the reason.
    await waitFor(() => assert.deepEqual(rendered, ["elevation"]));
    assert.ok(screen.getByLabelText("Elevation") as HTMLInputElement);
    assert.equal(screen.queryByLabelText("Elevation & biome"), null);
    assert.ok(screen.getByText(/Climate and biomes are off/));
    for (const label of ["Temperature", "Moisture (humidity)", "Precipitation", "Wind", "Ocean currents"]) {
      assert.equal((screen.getByLabelText(label) as HTMLInputElement).disabled, true, label);
    }
    assert.equal((screen.getByLabelText("Plate boundaries") as HTMLInputElement).disabled, false);

    fireEvent.click(screen.getByLabelText("Plate boundaries"));
    await waitFor(() => assert.deepEqual(requested, ["plateBoundariesLayer"]));
  });

  it("asks for the shared biome view and climate overlays again once the world has a current climate (#1295)", async () => {
    const w1 = makeListing({ world_id: "w1", name: "Kepler-186 f" });
    const rendered: string[] = [];
    installFetchMock({
      worlds: () => [w1],
      onRender: (view) => rendered.push(view),
      states: { w1: { world: { revision: "rev-1", seed: 42, elapsed_years: 100_000, climate_availability: "available" } } },
    });

    render(<Viewer />);

    await screen.findByText("Kepler-186 f");
    await waitFor(() => assert.deepEqual(rendered, ["combined"]));
    assert.equal((screen.getByLabelText("Temperature") as HTMLInputElement).disabled, false);
    assert.equal(screen.queryByText(/Climate and biomes are off/), null);
  });

  it("offers guests an open expando of the full version's other views (#560)", async () => {
    installFetchMock({ worlds: () => [makeListing({ world_id: "w1", name: "Kepler-186 f" })] });

    render(<Viewer />);

    await screen.findByText("Kepler-186 f");
    const summary = await screen.findByText("Features of the full version");
    const details = summary.closest("details");
    assert.ok(details);
    assert.equal(details.open, true);
    const images = [...details.querySelectorAll("img")];
    assert.deepEqual(
      images.map((img) => img.getAttribute("src")),
      ["/preview/cross-section.webp", "/preview/pangaea.webp"],
    );
    // /view shows climate itself now (#1132), so the expando shows what it can't: the
    // cross-section, a recorded animation, and making and saving worlds.
    const video = details.querySelector("video");
    assert.ok(video);
    assert.equal(video.getAttribute("src"), "/preview/animation.mp4");
    assert.equal(video.getAttribute("preload"), "none");
    assert.ok(video.muted);
    assert.ok(details.textContent?.includes("Create animations"));
    assert.ok(details.textContent?.includes("Create & export worlds"));
    // Scheduling hints so preview images stay low priority behind the map render.
    assert.ok(
      images.every(
        (img) =>
          img.getAttribute("alt") &&
          img.getAttribute("loading") === "lazy" &&
          img.getAttribute("fetchpriority") === "low",
      ),
    );

    fireEvent.click(summary);
    assert.equal(details.open, false);
  });

  it("offers the open expando even when no world is public yet (#560)", async () => {
    installFetchMock({ worlds: () => [] });

    render(<Viewer />);

    await screen.findByText("No world has been generated yet. Check back later.");
    const summary = await screen.findByText("Features of the full version");
    const details = summary.closest("details");
    assert.ok(details);
    assert.equal(details.open, true);
  });

  it("shows a signed-in free user their name and a sign-out form instead of Sign in (#929)", async () => {
    installFetchMock({
      worlds: () => [makeListing({ world_id: "w1", name: "Kepler-186 f" })],
      user: { name: "Ada Lovelace", provider: "google" },
    });

    render(<Viewer />);

    const signOut = await screen.findByRole("button", { name: "Sign out" });
    assert.ok(screen.getByText(/Ada Lovelace/));
    assert.equal(screen.queryByRole("link", { name: "Sign in" }), null);
    const form = signOut.closest("form");
    assert.equal(form?.getAttribute("method"), "post");
    assert.ok(form?.getAttribute("action")?.endsWith("/logout"));
    // Signed in is still the free viewer: the browser's step allowance is unchanged. Awaited,
    // because the session can resolve before the world's state has loaded.
    assert.ok(await screen.findByText(/3 of 3 advances left in this browser/));
  });

  it("offers Sign in to a signed-out visitor (#929)", async () => {
    installFetchMock({ worlds: () => [makeListing({ world_id: "w1", name: "Kepler-186 f" })] });

    render(<Viewer />);

    const link = await screen.findByRole("link", { name: "Sign in" });
    assert.ok(link.getAttribute("href")?.endsWith("/login"));
    assert.equal(screen.queryByRole("button", { name: "Sign out" }), null);
  });

  it("hides the preview from the admin, who already has the full app (#560)", async () => {
    installFetchMock({ worlds: () => [makeListing({ world_id: "w1", name: "Kepler-186 f" })], admin: true });

    render(<Viewer />);

    await screen.findByText("Kepler-186 f");
    await waitFor(() => assert.equal(screen.queryByText("Features of the full version"), null));
  });

  it("offers Upgrade and Manage subscription buttons when billing is available (#945)", async () => {
    installFetchMock({
      worlds: () => [makeListing({ world_id: "w1", name: "Kepler-186 f" })],
      billingAvailable: true,
      user: { name: "Ada Lovelace", provider: "google", tier: "free", manage_subscription: false },
    });

    const { unmount } = render(<Viewer />);
    assert.ok(await screen.findByRole("button", { name: "Upgrade" }));
    assert.ok(screen.getByRole("button", { name: "Paid Upgrade" }));
    unmount();

    installFetchMock({
      worlds: () => [makeListing({ world_id: "w1", name: "Kepler-186 f" })],
      billingAvailable: true,
      user: { name: "Ada Lovelace", provider: "google", tier: "paid", manage_subscription: true },
    });
    render(<Viewer />);
    const manageButtons = await screen.findAllByRole("button", { name: "Manage subscription" });
    assert.ok(manageButtons.length >= 1);
  });

  it("keeps Learn more links visible for ~1s per phase when updates arrive quickly", async () => {
    const w1 = makeListing({ world_id: "w1", name: "Kepler-186 f", running: true });
    let pollResolve: ((res: Response) => void) | null = null;
    globalThis.fetch = (async (input: string | URL | Request, init?: RequestInit): Promise<Response> => {
      const rawUrl = typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
      const url = new URL(rawUrl, "http://localhost");
      if (url.pathname === "/auth/session") {
        return jsonResponse({ admin: false, local: false, login: null, login_available: false, billing_available: false, user: null });
      }
      if (url.pathname === "/public/worlds") {
        return jsonResponse({ worlds: [w1] });
      }
      if (url.pathname === "/public/worlds/w1/world") {
        if (url.searchParams.has("after")) {
          return new Promise<Response>((resolve, reject) => {
            pollResolve = resolve;
            init?.signal?.addEventListener("abort", () => reject(new DOMException("Aborted", "AbortError")), { once: true });
          });
        }
        return jsonResponse(makeState(w1, {
          step_progress: { fraction: 0.1, phase: "Moving plates" },
          progress_seq: 1,
        }));
      }
      if (url.pathname === "/public/worlds/w1/render") {
        return jsonResponse({ revision: w1.revision, seed: w1.seed, elapsed_years: w1.elapsed_years, image_base64: TINY_PNG_BASE64 });
      }
      throw new Error(`Unexpected fetch: ${url.pathname}${url.search}`);
    }) as typeof fetch;

    // A 500ms dwell (instead of 50ms) gives the awaits below a wide margin on
    // slow CI: with 50ms the dwell could expire before the second phase was
    // pushed, so the first phase's links vanished early and this test flaked.
    render(<Viewer learnMoreDwellMs={500} />);

    await screen.findByText("Plate tectonics — Wikipedia");
    await waitFor(() => assert.ok(pollResolve));

    // Rapidly push a second phase and then clear step_progress.
    const pushPoll = async (stepProgress: PublicState["step_progress"], seq: number) => {
      const resolve = pollResolve!;
      pollResolve = null;
      resolve(jsonResponse(makeState(w1, { step_progress: stepProgress, progress_seq: seq })));
      await waitFor(() => assert.ok(pollResolve));
    };

    await pushPoll({ fraction: 0.6, phase: "Resolving climate" }, 2);
    // First phase's Learn more links remain visible during its dwell.
    assert.ok(screen.getByText("Plate tectonics — Wikipedia"));
    assert.equal(screen.queryByText("Climate — Wikipedia"), null);

    await pushPoll(null, 3);
    // Progress bar disappears when step_progress is null, while Learn more still dwells.
    assert.equal(screen.queryByRole("progressbar", { name: "Advance in progress" }), null);
    assert.ok(screen.getByText("Plate tectonics — Wikipedia"));

    // After the dwell elapses, the queued second phase appears, then clears.
    await screen.findByText("Climate — Wikipedia");
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 600));
    });
    assert.equal(screen.queryByText("Climate — Wikipedia"), null);
  });

  it("displays preserved worlds with .bloom export for a signed-in free user (#1022)", async () => {
    const savedIds: string[] = [];
    const origCreateObjectURL = URL.createObjectURL;
    const origRevokeObjectURL = URL.revokeObjectURL;
    URL.createObjectURL = () => "blob:test-bloom";
    URL.revokeObjectURL = () => {};
    try {
      const owned: WorldRecord[] = [
        {
          world_id: "owned-1",
          name: "Ada Preserved",
          is_public: false,
          is_default: false,
          viewer_view: "combined",
          viewer_rotation: null,
          created_at: 1,
          updated_at: 2,
          load_error: null,
          run: null,
          summary: {
            world_id: "owned-1",
            revision: "1",
            seed: 77,
            elapsed_years: 250_000,
            num_plates: 4,
            surface: "quad",
            events: [],
            replay_logs: [],
          },
        },
        {
          world_id: "owned-empty",
          name: "Ada Empty",
          is_public: false,
          is_default: false,
          viewer_view: "combined",
          viewer_rotation: null,
          created_at: 1,
          updated_at: 1,
          load_error: null,
          run: null,
          summary: null,
        },
      ];
      installFetchMock({
        worlds: () => [makeListing({ world_id: "w1", name: "Kepler-186 f" })],
        ownedWorlds: () => owned,
        onSaveWorld: (worldId) => {
          savedIds.push(worldId);
          return new Response(new Uint8Array([1, 2, 3]), {
            status: 200,
            headers: { "Content-Type": "application/octet-stream" },
          });
        },
        billingAvailable: true,
        user: { name: "Ada Lovelace", provider: "google", tier: "free", manage_subscription: false },
      });

      render(<Viewer />);

      const panel = await screen.findByRole("region", { name: "Your saved worlds" });
      assert.ok(panel.textContent?.includes("Ada Preserved"));
      assert.ok(panel.textContent?.includes("Ada Empty"));
      assert.ok(panel.textContent?.includes("(empty)"));
      assert.ok(screen.getByRole("button", { name: "Re-subscribe" }));

      const exportButtons = screen.getAllByRole("button", { name: "Export .bloom" });
      assert.equal(exportButtons.length, 1);
      fireEvent.click(exportButtons[0]);

      await waitFor(() => assert.deepEqual(savedIds, ["owned-1"]));
    } finally {
      URL.createObjectURL = origCreateObjectURL;
      URL.revokeObjectURL = origRevokeObjectURL;
    }
  });
});
