import { resetDom } from "./domSetup";
import assert from "node:assert/strict";
import { afterEach, beforeEach, describe, it } from "node:test";
import { cleanup, renderHook, waitFor } from "@testing-library/react";
import { useMapOverlayImages } from "../src/useMapOverlayImages";
import type { MapOverlay } from "../src/mapOverlays";

describe("useMapOverlayImages (#1295)", () => {
  beforeEach(() => resetDom());
  afterEach(() => cleanup());

  it("does not show an old geometry's image when its key returns", async () => {
    let fetched = 0;
    const fetchLayer = async () => ({ image_base64: `img${++fetched}` });
    const overlays: MapOverlay[] = ["temperature"];
    const { result, rerender } = renderHook(
      ({ geometry }: { geometry: string | null }) => useMapOverlayImages(geometry, "rev", overlays, fetchLayer, () => {}),
      { initialProps: { geometry: "w1|available" as string | null } },
    );
    await waitFor(() => assert.deepEqual(result.current, ["data:image/png;base64,img1"]));

    // Climate goes away and the key changes: nothing is shown for it.
    rerender({ geometry: "w1|off" });
    await waitFor(() => assert.equal(fetched, 2));
    // It returns: the first image was dropped, so what shows is a fresh fetch, never img1.
    rerender({ geometry: "w1|available" });
    await waitFor(() => assert.equal(fetched, 3));
    await waitFor(() => assert.deepEqual(result.current, ["data:image/png;base64,img3"]));
  });
});
