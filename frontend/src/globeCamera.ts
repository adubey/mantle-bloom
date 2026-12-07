// Pure camera maths for the tessellated views (TessellatedMap.tsx), kept free of three.js so it
// can be tested.
//
// Scene frame: the server's display frame (backend geometry.latlon_to_xyz,
// projections.orthographic). The camera sits on +x looking at the origin with +z up, so
// display (lat 0, lon 0) is the centre of the view, +y is screen-right and +z is screen-up.
// A view rotation R (rotation.ts's row-major Mat3) maps a true position p to the display
// position R p, as the server's render_image._rotate does; the globe mesh carries R as its
// model matrix and the camera never moves for rotation.

import type { Projection } from "./api";
import { getRenderTransform, type Mat3, type RenderTransform, type Vec3 } from "./rotation";

export const GLOBE_FOV_DEG = 30;
// Reference width (px) matching backend render_image.REFERENCE_WIDTH_PX for blur and line widths.
export const REFERENCE_WIDTH_PX = 1100;
// Camera distance limits, in globe radii.
const MIN_DISTANCE = 1.15;
const MAX_DISTANCE = 6;
// The globe's diameter as a share of the viewport's shorter side at the starting zoom.
const INITIAL_FILL = 0.9;

// R as a three.js Matrix4's `elements`, which are column-major: element (row i, column j) is
// at index 4 * j + i. Mat3 is row-major, so R[3 * i + j] goes to 4 * j + i.
export function rotationToMatrix4Elements(r: Mat3): number[] {
  return [
    r[0], r[3], r[6], 0,
    r[1], r[4], r[7], 0,
    r[2], r[5], r[8], 0,
    0, 0, 0, 1,
  ];
}

function focalPx(fovDeg: number, viewportHeightPx: number): number {
  return viewportHeightPx / 2 / Math.tan((fovDeg * Math.PI) / 360);
}

// The on-screen radius of the unit globe, in px, seen from `cameraDistance` radii away with a
// vertical field of view of `fovDeg`: the silhouette's angular radius is asin(1 / d).
export function screenRadiusPx(cameraDistance: number, fovDeg: number, viewportHeightPx: number): number {
  return focalPx(fovDeg, viewportHeightPx) * Math.tan(Math.asin(1 / cameraDistance));
}

// Screen px per radian of rotation for a feature at the centre of the view: a point at angle
// t from the centre lands at f sin t / (d - cos t), whose slope at t = 0 is f / (d - 1). The
// drag uses this so the feature under the cursor stays under it near the centre. (The 2D
// orthographic map's calibration is its disc radius, which a perspective view's is not.)
export function centerPixelsPerRadian(cameraDistance: number, fovDeg: number, viewportHeightPx: number): number {
  return focalPx(fovDeg, viewportHeightPx) / (cameraDistance - 1);
}

export function clampDistance(d: number): number {
  return Math.min(MAX_DISTANCE, Math.max(MIN_DISTANCE, d));
}

// The starting camera distance: the globe fills INITIAL_FILL of the shorter viewport side.
export function initialDistance(fovDeg: number, viewportWidthPx: number, viewportHeightPx: number): number {
  const radiusPx = (INITIAL_FILL * Math.min(viewportWidthPx, viewportHeightPx)) / 2;
  const angle = Math.atan(radiusPx / focalPx(fovDeg, viewportHeightPx));
  return clampDistance(1 / Math.sin(angle));
}

// Where a display-frame point lands on the perspective globe's viewport (px, y down), or null
// when the globe hides it: a unit-sphere point is visible while d * x >= 1.
export function perspectiveProject(
  [x, y, z]: Vec3, cameraDistance: number, width: number, height: number,
): [number, number] | null {
  if (x * cameraDistance < 1) return null;
  const f = focalPx(GLOBE_FOV_DEG, height) / (cameraDistance - x);
  return [width / 2 + f * y, height / 2 - f * z];
}

// The inverse: the display-frame point under a viewport pixel (the near side of the globe), or
// null off the globe.
export function perspectiveUnproject(
  px: number, py: number, cameraDistance: number, width: number, height: number,
): Vec3 | null {
  const f = focalPx(GLOBE_FOV_DEG, height);
  const u = (px - width / 2) / f;
  const v = (height / 2 - py) / f;
  // The ray (d - t, u t, v t) meets the sphere where (1 + u^2 + v^2) t^2 - 2 d t + d^2 - 1 = 0.
  const a = 1 + u * u + v * v;
  const disc = cameraDistance * cameraDistance - a * (cameraDistance * cameraDistance - 1);
  if (disc < 0) return null;
  const t = (cameraDistance - Math.sqrt(disc)) / a;
  return [cameraDistance - t, u * t, v * t];
}

// The flat maps' cube-map face size: two texels per drawing-buffer pixel around the equator
// (four faces span 360 degrees), as a power of two within [512, min(2048, maxCubemapSize)].
export function cubeFaceSize(bufferWidthPx: number, maxCubemapSize: number): number {
  const wanted = Math.max(1, bufferWidthPx / 2);
  const size = 2 ** Math.ceil(Math.log2(wanted));
  return Math.max(Math.min(512, maxCubemapSize), Math.min(size, 2048, maxCubemapSize));
}

// The 2D views' render transform (rotation.ts getRenderTransform, laid out for the CSS size)
// scaled to drawing-buffer pixels, so a flat tessellated map lines up with the server's map
// of the same projection.
export function flatMapTransform(
  projection: Projection, cssWidth: number, cssHeight: number, bufferWidth: number,
): RenderTransform {
  const css = getRenderTransform(projection, cssWidth, cssHeight);
  const ratio = bufferWidth / cssWidth;
  return { scale: css.scale * ratio, offsetX: css.offsetX * ratio, offsetY: css.offsetY * ratio };
}
