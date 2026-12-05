import assert from "node:assert/strict";
import { describe, it } from "node:test";
import type { PlateSummary, RiverSummary, Segment } from "../src/api.js";
import {
  buildCoastlineBatch, buildGraticuleBatch, buildPlateBoundaryBatch, buildRiverBatches, MAX_ARC_ANGLE_RAD,
} from "../src/globeLines.js";
import {
  DEFAULT_PERSISTED_TESSELLATED_LINES, normalizePersistedTessellatedLines,
} from "../src/tessellatedLines.js";

function unit(x: number, y: number, z: number): [number, number, number] {
  const len = Math.hypot(x, y, z);
  return [x / len, y / len, z / len];
}

describe("globeLines", () => {
  it("subdivides long segments along great circles and keeps short ones intact", () => {
    const shortCoast: Segment[] = [[unit(1, 0, 0), unit(1, 0.01, 0)]];
    assert.equal(buildCoastlineBatch(shortCoast).count, 1);

    const longCoast: Segment[] = [[unit(1, 0, 0), unit(0, 1, 0)]]; // pi/2 rad (~1.57 rad)
    const batch = buildCoastlineBatch(longCoast);
    assert.equal(batch.count, Math.ceil((Math.PI / 2) / MAX_ARC_ANGLE_RAD));
    // Every intermediate endpoint lies on the unit sphere.
    for (let i = 0; i < batch.count; i++) {
      const len = Math.hypot(batch.ends[i * 3], batch.ends[i * 3 + 1], batch.ends[i * 3 + 2]);
      assert.ok(Math.abs(len - 1) < 1e-5);
    }
  });

  it("splits map_rivers into canyon, halo, and core water batches matching 2D river styling", () => {
    const batches = buildRiverBatches({
      segments: [
        [[1, 0, 0], unit(1, 0.01, 0)],
        [unit(1, 0.01, 0), unit(1, 0.02, 0)],
        [unit(1, 0.02, 0), unit(1, 0.03, 0)],
      ],
      canyon_alpha: [1.0, 0.5, 0.0],
      water_alpha: [0.0, 0.4, 0.7],
      width_frac: [0.0, 0.0, 1.0],
    }, []);

    assert.equal(batches.canyon.count, 2);
    assert.equal(batches.canyon.alphas[0], 1.0);
    assert.equal(batches.canyon.alphas[1], 0.5);

    assert.equal(batches.halo.count, 1);
    assert.equal(batches.halo.widths[0], 2.0);
    assert.ok(Math.abs(batches.halo.alphas[0] - 0.7 * 0.55) < 1e-6);

    assert.equal(batches.water.count, 2);
    assert.equal(batches.water.widths[0], 1.0);
    assert.equal(batches.water.widths[1], 1.0); // max(2.0 * 0.5, 1.0)
    assert.ok(Math.abs(batches.water.alphas[0] - 0.4) < 1e-6);
    assert.ok(Math.abs(batches.water.alphas[1] - 0.7) < 1e-6);
  });

  it("falls back to visible major rivers when map_rivers is absent", () => {
    const rivers: RiverSummary[] = [
      {
        river_id: 1, num_nodes: 40, length_m: 3_000_000,
        segments: [[[1, 0, 0], unit(1, 0.01, 0)]],
        mouth_xyz: [1, 0, 0], mouth_type: "ocean", flow_rate: 50_000, speed: 1, num_tributaries: 2,
      },
      {
        river_id: 2, num_nodes: 5, length_m: 200_000, // too short
        segments: [[[1, 0, 0], unit(1, -0.01, 0)]],
        mouth_xyz: [1, 0, 0], mouth_type: "ocean", flow_rate: 50_000, speed: 1, num_tributaries: 0,
      },
      {
        river_id: 3, num_nodes: 40, length_m: 3_000_000,
        segments: [[[1, 0, 0], unit(1, 0, 0.01)]],
        mouth_xyz: [1, 0, 0], mouth_type: "ocean", flow_rate: 5_000, // below flow floor
        speed: 1, num_tributaries: 1,
      },
    ];
    const batches = buildRiverBatches(null, rivers);
    assert.equal(batches.canyon.count, 0);
    assert.equal(batches.halo.count, 0);
    assert.equal(batches.water.count, 1);
    assert.equal(batches.water.widths[0], 2.0);
  });

  it("drops long hole-stitching bridge jumps from plate boundary outlines", () => {
    const ring: [number, number, number][] = [];
    for (let i = 0; i < 16; i++) {
      const a = i * 0.01;
      ring.push(unit(1, Math.sin(a), 0));
    }
    // Insert a faraway hole vertex that creates two long bridge jumps (~0.5 rad).
    ring.push(unit(1, 0, 0.5));
    const plates = [{ plate_id: 1, outline: ring } as unknown as PlateSummary];
    const batch = buildPlateBoundaryBatch(plates);
    // 15 small outer steps kept (each <= 0.01 rad < MAX_ARC_ANGLE_RAD), 2 bridge jumps dropped.
    assert.equal(batch.count, 15);
  });

  it("builds a non-empty graticule batch", () => {
    const grat = buildGraticuleBatch();
    assert.ok(grat.count > 100);
  });

  it("normalizes persisted tessellated line toggles with defaults", () => {
    assert.deepEqual(normalizePersistedTessellatedLines(undefined), DEFAULT_PERSISTED_TESSELLATED_LINES);
    assert.deepEqual(
      normalizePersistedTessellatedLines({ rivers: false, coastline: true, graticule: "bad" }),
      { rivers: false, coastline: true, graticule: false },
    );
  });
});
