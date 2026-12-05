import assert from "node:assert/strict";
import { describe, it } from "node:test";
import {
  GLOBE_FOV_DEG, centerPixelsPerRadian, clampDistance, cubeFaceSize, flatMapTransform, initialDistance,
  rotationToMatrix4Elements, screenRadiusPx,
} from "../src/globeCamera.js";
import { getRenderTransform, project as projectMap, toPixels, unproject, IDENTITY_ROTATION, latLonToXyz, rotationForCenter, type Mat3, type Vec3 } from "../src/rotation.js";

const HEIGHT = 600;

// Applies a column-major 4x4 (three.js Matrix4.elements) to a point, as three's shaders do.
function applyElements(e: number[], [x, y, z]: Vec3): Vec3 {
  return [
    e[0] * x + e[4] * y + e[8] * z + e[12],
    e[1] * x + e[5] * y + e[9] * z + e[13],
    e[2] * x + e[6] * y + e[10] * z + e[14],
  ];
}

// Camera at (d, 0, 0) looking at the origin with +z up: screen right is +y, screen up is +z,
// depth is d - x. Returns screen px from the viewport centre (y up).
function project(rotation: Mat3, truePoint: Vec3, d: number): [number, number] {
  const [x, y, z] = applyElements(rotationToMatrix4Elements(rotation), truePoint);
  const f = HEIGHT / 2 / Math.tan((GLOBE_FOV_DEG * Math.PI) / 360);
  return [(f * y) / (d - x), (f * z) / (d - x)];
}

function close(actual: number, expected: number, tolerance = 1e-9) {
  assert.ok(Math.abs(actual - expected) <= tolerance, `${actual} != ${expected}`);
}

describe("globeCamera", () => {
  it("stores the rotation column-major with an identity last row and column", () => {
    const r = [1, 2, 3, 4, 5, 6, 7, 8, 9];
    const e = rotationToMatrix4Elements(r);
    // Row 0 of R is elements 0, 4, 8.
    assert.deepEqual([e[0], e[4], e[8]], [1, 2, 3]);
    assert.deepEqual([e[1], e[5], e[9]], [4, 5, 6]);
    assert.deepEqual([e[3], e[7], e[11], e[12], e[13], e[14], e[15]], [0, 0, 0, 0, 0, 0, 1]);
  });

  it("shows true (0, 0) at the centre and 90E to the right under the identity rotation", () => {
    const [cx, cy] = project(IDENTITY_ROTATION, latLonToXyz(0, 0), 3);
    close(cx, 0);
    close(cy, 0);
    const [ex, ey] = project(IDENTITY_ROTATION, latLonToXyz(0, Math.PI / 4), 3);
    assert.ok(ex > 0);
    close(ey, 0);
    const [nx, ny] = project(IDENTITY_ROTATION, latLonToXyz(Math.PI / 4, 0), 3);
    close(nx, 0);
    assert.ok(ny > 0);
  });

  it("brings the chosen centre to the middle of the view", () => {
    const lat = 0.6;
    const lon = -2.1;
    const [x, y] = project(rotationForCenter(lat, lon), latLonToXyz(lat, lon), 2.5);
    close(x, 0, 1e-6);
    close(y, 0, 1e-6);
  });

  it("matches the projected limb and centre slope", () => {
    const d = 3;
    // The limb point seen from (d, 0, 0) touches the sphere at x = 1 / d.
    const limb: Vec3 = [1 / d, Math.sqrt(1 - 1 / (d * d)), 0];
    close(project(IDENTITY_ROTATION, limb, d)[0], screenRadiusPx(d, GLOBE_FOV_DEG, HEIGHT), 1e-6);
    const small = 1e-5;
    const moved = project(IDENTITY_ROTATION, latLonToXyz(0, small), d)[0];
    close(moved / small, centerPixelsPerRadian(d, GLOBE_FOV_DEG, HEIGHT), 1e-3);
  });

  it("shrinks the globe as the camera backs off, within the zoom limits", () => {
    assert.ok(screenRadiusPx(2, GLOBE_FOV_DEG, HEIGHT) > screenRadiusPx(3, GLOBE_FOV_DEG, HEIGHT));
    assert.equal(clampDistance(0.5), 1.15);
    assert.equal(clampDistance(100), 6);
    const d = initialDistance(GLOBE_FOV_DEG, 1000, HEIGHT);
    close(screenRadiusPx(d, GLOBE_FOV_DEG, HEIGHT), 0.45 * HEIGHT, 1e-6);
  });
});

describe("flat tessellated maps", () => {
  it("sizes the cube map at two texels per buffer pixel around the equator", () => {
    assert.equal(cubeFaceSize(2200, 16384), 2048);
    assert.equal(cubeFaceSize(1100, 16384), 1024);
    assert.equal(cubeFaceSize(300, 16384), 512);
    assert.equal(cubeFaceSize(4000, 16384), 2048);
    assert.equal(cubeFaceSize(2200, 1024), 1024);
  });

  it("scales the 2D views' transform to the drawing buffer", () => {
    for (const projection of ["behrmann", "eckert4"] as const) {
      const css = getRenderTransform(projection, 1100, 611);
      const buffer = flatMapTransform(projection, 1100, 611, 2200);
      const lat = 0.6;
      const lon = -2.1;
      const [x, y] = projectMap(projection, lat, lon);
      const [cssX, cssY] = toPixels(css, x, y);
      const [bx, by] = toPixels(buffer, x, y);
      assert.ok(Math.abs(bx - 2 * cssX) < 1e-9 && Math.abs(by - 2 * cssY) < 1e-9);
      // The shader's inverse: buffer pixel back to the same (lat, lon).
      const back = unproject(projection, (bx - buffer.offsetX) / buffer.scale, (buffer.offsetY - by) / buffer.scale);
      assert.ok(back && Math.abs(back[0] - lat) < 1e-9 && Math.abs(back[1] - lon) < 1e-9);
    }
  });
});
