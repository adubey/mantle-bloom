// Client-side math for the "rotate the planet" feature: just enough of geometry.py/
// projections.py/render_image.py ported to TypeScript to (a) drive the drag-to-pan gesture
// and (b) draw a cheap wireframe graticule preview while dragging, without needing a round
// trip to the server for every mouse move (the real detailed map -- elevation fill, plate
// boundaries, climate heatmaps -- is far too slow to re-render at that rate; see
// docs/simulation-model/maps-and-inspectors.md#views-at-a-glance). The final committed rotation is sent to
// `/worlds/{world_id}/render`'s `rotation` query param (see api.ts's renderWorld) for the real render.

import type { Projection } from "./api";
import { BEHRMANN_STANDARD_PARALLEL_DEG, ECKERT4_C, ECKERT4_RHS_SCALE } from "./generatedConstants";

export type Vec3 = [number, number, number];
// Row-major 3x3, flattened -- matches the wire format render.py's _parse_view_rotation
// expects (9 comma-separated floats).
export type Mat3 = number[];

export const IDENTITY_ROTATION: Mat3 = [1, 0, 0, 0, 1, 0, 0, 0, 1];

export function latLonToXyz(latRad: number, lonRad: number): Vec3 {
  const cosLat = Math.cos(latRad);
  return [cosLat * Math.cos(lonRad), cosLat * Math.sin(lonRad), Math.sin(latRad)];
}

export function xyzToLatLon([x, y, z]: Vec3): [number, number] {
  const lat = Math.asin(Math.min(1, Math.max(-1, z)));
  const lon = Math.atan2(y, x);
  return [lat, lon];
}

export function vecLength([x, y, z]: Vec3): number {
  return Math.hypot(x, y, z);
}

export function vecNormalize(v: Vec3): Vec3 {
  const len = vecLength(v);
  if (len < 1e-12) return [0, 0, 1];
  return [v[0] / len, v[1] / len, v[2] / len];
}

export function vecDot(a: Vec3, b: Vec3): number {
  return a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
}

export function vecCross(a: Vec3, b: Vec3): Vec3 {
  return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
}

export function matIdentity(): Mat3 {
  return [...IDENTITY_ROTATION];
}

export function matApply(m: Mat3, [x, y, z]: Vec3): Vec3 {
  return [
    m[0] * x + m[1] * y + m[2] * z,
    m[3] * x + m[4] * y + m[5] * z,
    m[6] * x + m[7] * y + m[8] * z,
  ];
}

// Rotation matrices are orthonormal, so transpose == inverse -- used to go from a click's
// world position in the *display* (rotated) frame back to the *true* frame (see
// PlateInspector.tsx's click handling).
export function matTranspose(m: Mat3): Mat3 {
  return [m[0], m[3], m[6], m[1], m[4], m[7], m[2], m[5], m[8]];
}

// Rodrigues' rotation formula -- same construction as backend geometry.py's rotation_matrix,
// ported directly so the two stay in exact agreement.
export function rotationMatrix(axis: Vec3, angleRad: number): Mat3 {
  const n = vecLength(axis);
  if (n < 1e-12 || Math.abs(angleRad) < 1e-12) return matIdentity();
  const [ax, ay, az] = [axis[0] / n, axis[1] / n, axis[2] / n];
  const sin = Math.sin(angleRad);
  const cos = Math.cos(angleRad);
  const t = 1 - cos;
  return [
    t * ax * ax + cos, t * ax * ay - sin * az, t * ax * az + sin * ay,
    t * ax * ay + sin * az, t * ay * ay + cos, t * ay * az - sin * ax,
    t * ax * az - sin * ay, t * ay * az + sin * ax, t * az * az + cos,
  ];
}

// The rotation that carries unit vector `from` onto unit vector `to`, via the shortest arc.
export function rotationBetween(from: Vec3, to: Vec3): Mat3 {
  const dot = Math.min(1, Math.max(-1, vecDot(from, to)));
  if (dot > 1 - 1e-12) return matIdentity(); // already (almost) the same point
  if (dot < -1 + 1e-12) {
    // Antipodal: any axis perpendicular to `from` gives a valid 180-degree rotation.
    const helper: Vec3 = Math.abs(from[0]) < 0.9 ? [1, 0, 0] : [0, 1, 0];
    const axis = vecNormalize(vecCross(from, helper));
    return rotationMatrix(axis, Math.PI);
  }
  const axis = vecNormalize(vecCross(from, to));
  return rotationMatrix(axis, Math.acos(dot));
}

// --- Pan-to-center: given a target view center (lat, lon), the rotation that puts it there.
// Replaces the old arcball trackball drag: dragging is now simple linear panning (see
// rotationDrag.ts) -- N screen pixels of drag always yields the same angular pan regardless
// of where on the canvas or in which direction the drag happens, unlike an arcball's
// position/edge-dependent sensitivity.
//
// Which true-world point is currently shown at the display center? render_image.py's
// _rotate computes `display_pos = view_rotation @ true_pos` for every drawn point (ported
// here as matApply's convention); PlateInspector.tsx/RiverInspector.tsx's own click handlers
// independently confirm the inverse direction is `true_pos = view_rotation^T @ display_pos`
// (`matApply(matTranspose(rotation), displayXyz)`, load-bearing there since it's what's sent
// to the server's plate_at/river_at). So the true point at the display center (display_pos =
// [1, 0, 0]) is `view_rotation^T @ [1, 0, 0]` -- meaning the rotation that puts a *chosen*
// target there needs `view_rotation^T @ [1, 0, 0] = target`, i.e. `view_rotation =
// rotationBetween(target, [1, 0, 0])` (not the other argument order -- that would instead
// solve the untransposed equation, mirroring every pan). `rotationBetween`'s own shortest-
// arc construction also has no roll/twist about the target axis (matching the identity
// rotation's own "no twist" convention at lat=0/lon=0), so repeated small pans never
// accumulate spurious roll the way naively composing incremental rotations would.
export function rotationForCenter(latRad: number, lonRad: number): Mat3 {
  return rotationBetween(latLonToXyz(latRad, lonRad), [1, 0, 0]);
}

// The inverse of rotationForCenter: which true (lat, lon) is currently shown at the display
// center, for a given committed rotation -- see rotationForCenter's own docstring for the
// transpose relationship this relies on. Used to seed a new drag from wherever the *previous*
// one left off (see rotationDrag.ts), and (via App.tsx) for the "Center: ..." readout once a
// drag has committed.
export function centerOfRotation(rotation: Mat3): [number, number] {
  return xyzToLatLon(matApply(matTranspose(rotation), [1, 0, 0]));
}

// Normalizes a pan target (lat, lon) in radians: longitude wraps cyclically (a full
// east-or-west drag just keeps circling the globe), and latitude "wraps" by going *over*
// the pole -- past +-90 degrees, it reflects back down and the longitude flips 180 degrees,
// the same way a real globe looks continuous if you keep dragging past a pole rather than
// clamping dead at it. `latRad` is reduced modulo a full turn *before* reflecting so this
// stays correct for a single large cumulative drag, not just a small overshoot past the
// pole: two pole crossings 180 degrees of longitude-flip apart cancel out, the same way
// walking a full meridian circle (360 degrees of arc) returns you to your start with no net
// longitude change at all.
export function wrapPanLatLon(latRad: number, lonRad: number): [number, number] {
  const twoPi = 2 * Math.PI;
  const t = (((latRad + Math.PI) % twoPi) + twoPi) % twoPi - Math.PI; // latRad reduced to [-pi, pi)
  let lat = t;
  let lon = lonRad;
  if (t > Math.PI / 2) {
    lat = Math.PI - t;
    lon += Math.PI;
  } else if (t < -Math.PI / 2) {
    lat = -Math.PI - t;
    lon += Math.PI;
  }
  lon = (((lon + Math.PI) % twoPi) + twoPi) % twoPi - Math.PI;
  return [lat, lon];
}

// Pixels-per-radian at the map's own center (lat=0/lon=0), derived from the projection's
// local Jacobian there (central difference) combined with the current render transform's
// pixel scale -- this is what calibrates "dragging N pixels pans the view by N pixels" (see
// rotationDrag.ts): dragging by this many backing pixels rotates the view by exactly 1
// radian, so a feature that was under the cursor at the *center* of the map stays under the
// cursor throughout the drag. Away from center, real projection distortion means this is an
// approximation, same inherent limit as panning any non-equirectangular map projection.
const JACOBIAN_EPS_RAD = 1e-4;

export interface PixelsPerRadian {
  x: number; // longitude (east-west drag)
  y: number; // latitude (north-south drag)
}

function computePixelsPerRadian(projection: Projection, width: number, height: number): PixelsPerRadian {
  const transform = getRenderTransform(projection, width, height);
  const [xLonPlus, yLonPlus] = project(projection, 0, JACOBIAN_EPS_RAD);
  const [xLonMinus, yLonMinus] = project(projection, 0, -JACOBIAN_EPS_RAD);
  const [xLatPlus, yLatPlus] = project(projection, JACOBIAN_EPS_RAD, 0);
  const [xLatMinus, yLatMinus] = project(projection, -JACOBIAN_EPS_RAD, 0);
  const dxdlon = (xLonPlus - xLonMinus) / (2 * JACOBIAN_EPS_RAD);
  const dydlon = (yLonPlus - yLonMinus) / (2 * JACOBIAN_EPS_RAD);
  const dxdlat = (xLatPlus - xLatMinus) / (2 * JACOBIAN_EPS_RAD);
  const dydlat = (yLatPlus - yLatMinus) / (2 * JACOBIAN_EPS_RAD);
  return {
    x: transform.scale * Math.hypot(dxdlon, dydlon),
    y: transform.scale * Math.hypot(dxdlat, dydlat),
  };
}

const pixelsPerRadianCache = new Map<string, PixelsPerRadian>();

export function getPixelsPerRadian(projection: Projection, width: number, height: number): PixelsPerRadian {
  const key = `${projection}:${width}:${height}`;
  let cached = pixelsPerRadianCache.get(key);
  if (!cached) {
    cached = computePixelsPerRadian(projection, width, height);
    pixelsPerRadianCache.set(key, cached);
  }
  return cached;
}

// Matches backend app/elevation_lines.py's PLANET_RADIUS_KM -- the single source of truth for
// both the static equator-only Legend.tsx scale bar and the draggable/measuring tools below,
// which both need to turn angles into real-world km.
export const PLANET_RADIUS_KM = 6371;

export interface LocalPixelScale {
  pxPerKmHorizontal: number; // along a parallel (east-west) through this point
  pxPerKmVertical: number; // along a meridian (north-south) through this point
}

// Like getPixelsPerRadian above, but at an arbitrary *display*-frame (lat, lon) instead of a
// fixed map center -- lets DraggableScaleBar.tsx recompute an accurate local scale wherever the
// bar has been dragged to, rather than only at the map's own center. Converted from px/radian
// to px/km using each direction's own km-per-radian: a meridian is always a great circle (R
// km/radian, independent of latitude), while a parallel's real length per radian of longitude
// shrinks toward the poles (R*cos(lat) km/radian) -- same reasoning as Legend.tsx's equator-only
// scale bar, just generalized to any latitude instead of assuming lat=0.
export function getLocalPixelScale(
  projection: Projection, width: number, height: number, lat: number, lon: number,
  planetRadiusKm: number = PLANET_RADIUS_KM,
): LocalPixelScale {
  const transform = getRenderTransform(projection, width, height);
  const [xLonPlus, yLonPlus] = project(projection, lat, lon + JACOBIAN_EPS_RAD);
  const [xLonMinus, yLonMinus] = project(projection, lat, lon - JACOBIAN_EPS_RAD);
  const [xLatPlus, yLatPlus] = project(projection, lat + JACOBIAN_EPS_RAD, lon);
  const [xLatMinus, yLatMinus] = project(projection, lat - JACOBIAN_EPS_RAD, lon);
  const pxPerRadianLon = (transform.scale * Math.hypot(xLonPlus - xLonMinus, yLonPlus - yLonMinus)) / (2 * JACOBIAN_EPS_RAD);
  const pxPerRadianLat = (transform.scale * Math.hypot(xLatPlus - xLatMinus, yLatPlus - yLatMinus)) / (2 * JACOBIAN_EPS_RAD);
  const radiusKm = Number.isFinite(planetRadiusKm) && planetRadiusKm > 0 ? planetRadiusKm : PLANET_RADIUS_KM;
  const kmPerRadianLon = radiusKm * Math.cos(lat);
  return {
    pxPerKmHorizontal: kmPerRadianLon > 1e-6 ? pxPerRadianLon / kmPerRadianLon : Infinity,
    pxPerKmVertical: pxPerRadianLat / radiusKm,
  };
}

// Screen (backing-pixel) <-> display-frame lat/lon, factored out of MapCanvas.tsx's
// handleProbeClick since DraggableScaleBar.tsx and MeasureOverlay.tsx both need the same
// pixel-to-map-location conversion but, unlike the click-to-inspect popup, never need to go on
// to the *true* (un-rotated) frame -- a screen distance or on-screen position is the same
// physical thing in either frame, since rotation is just which point currently faces the
// viewer.
export function backingPixelsToDisplayLatLon(projection: Projection, width: number, height: number, backingX: number, backingY: number): [number, number] | null {
  const transform = getRenderTransform(projection, width, height);
  const x = (backingX - transform.offsetX) / transform.scale;
  const y = -(backingY - transform.offsetY) / transform.scale;
  return unproject(projection, x, y);
}

// Great-circle distance between two display-frame lat/lons, in km -- valid for MeasureOverlay's
// rubber-band tool without needing either point's *true* (un-rotated) lat/lon: rotation is an
// isometry of the sphere, so the angle between two points (and thus the distance between them)
// is identical in either frame.
export function greatCircleDistanceKm(
  aLat: number, aLon: number, bLat: number, bLon: number,
  planetRadiusKm: number = PLANET_RADIUS_KM,
): number {
  const dot = Math.min(1, Math.max(-1, vecDot(latLonToXyz(aLat, aLon), latLonToXyz(bLat, bLon))));
  const radiusKm = Number.isFinite(planetRadiusKm) && planetRadiusKm > 0 ? planetRadiusKm : PLANET_RADIUS_KM;
  return radiusKm * Math.acos(dot);
}

// --- Projections: direct ports of backend/app/projections.py, same formulas, same units
// (radians in, planar units out for a unit-radius sphere).

const BEHRMANN_STANDARD_PARALLEL = (BEHRMANN_STANDARD_PARALLEL_DEG * Math.PI) / 180;
const BEHRMANN_COS_PHI0 = Math.cos(BEHRMANN_STANDARD_PARALLEL);

function behrmann(lat: number, lon: number): [number, number] {
  return [lon * BEHRMANN_COS_PHI0, Math.sin(lat) / BEHRMANN_COS_PHI0];
}

const ECKERT4_NEWTON_ITERS = 30;

function eckert4Theta(lat: number): number {
  const target = ECKERT4_RHS_SCALE * Math.sin(lat);
  if (Math.abs(Math.abs(lat) - Math.PI / 2) < 1e-9) return Math.sign(lat) * (Math.PI / 2);
  let theta = lat / 2;
  for (let i = 0; i < ECKERT4_NEWTON_ITERS; i++) {
    const sinT = Math.sin(theta);
    const cosT = Math.cos(theta);
    const f = theta + sinT * cosT + 2 * sinT - target;
    const fPrime = 2 * cosT * (cosT + 1);
    theta -= f / (Math.abs(fPrime) < 1e-9 ? 1e-9 : fPrime);
  }
  return theta;
}

function eckert4(lat: number, lon: number): [number, number] {
  const theta = eckert4Theta(lat);
  return [ECKERT4_C * lon * (1 + Math.cos(theta)), ECKERT4_C * Math.PI * Math.sin(theta)];
}

// The "globe" view (#497): orthographic, looking at display lat=0/lon=0 -- backend
// projections.py's orthographic. Far-side points land inside the same disc as near ones, so
// anything drawn client-side must skip them (see isFarSide and ScreenProjector).
function orthographic(lat: number, lon: number): [number, number] {
  return [Math.cos(lat) * Math.sin(lon), Math.sin(lat)];
}

export function isFarSide(projection: Projection, lat: number, lon: number): boolean {
  return projection === "globe" && Math.cos(lat) * Math.cos(lon) < 0;
}

export function project(projection: Projection, lat: number, lon: number): [number, number] {
  if (projection === "globe") return orthographic(lat, lon);
  return projection === "behrmann" ? behrmann(lat, lon) : eckert4(lat, lon);
}

// --- Inverse projections: for turning a click's planar (x, y) back into (lat, lon), so
// PlateInspector can unproject a click and ask the server which plate is there
// (/worlds/{world_id}/plate_at). Both return null outside their valid domain (e.g. a click landed in the
// canvas's background padding, off the sphere's own projected silhouette) -- callers must
// skip the plate_at call on null, not coerce it to NaN.

function inverseBehrmann(x: number, y: number): [number, number] | null {
  const sinLat = y * BEHRMANN_COS_PHI0;
  if (sinLat < -1 || sinLat > 1) return null;
  const lon = x / BEHRMANN_COS_PHI0;
  if (lon < -Math.PI || lon > Math.PI) return null;
  return [Math.asin(sinLat), lon];
}

// Closed-form in this direction even though the forward direction needs Newton iteration:
// y = C*pi*sin(theta) gives theta directly via one asin; plugging that theta into the same
// defining equation (theta + sin(theta)cos(theta) + 2sin(theta) = (2+pi/2)*sin(lat)) then
// solves lat via one more asin, since lat only ever appears there inside a sin.
function inverseEckert4(x: number, y: number): [number, number] | null {
  const sinTheta = y / (ECKERT4_C * Math.PI);
  if (sinTheta < -1 || sinTheta > 1) return null;
  const theta = Math.asin(sinTheta);
  const sinLat = (theta + Math.sin(theta) * Math.cos(theta) + 2 * Math.sin(theta)) / ECKERT4_RHS_SCALE;
  if (sinLat < -1 || sinLat > 1) return null;
  const denom = ECKERT4_C * (1 + Math.cos(theta));
  if (Math.abs(denom) < 1e-9) return null; // exactly at a pole (theta=+-pi/2): lon undefined
  return [Math.asin(sinLat), x / denom];
}

// Off the disc is null; on it, the near-side point (the far one is hidden behind it).
function inverseOrthographic(x: number, y: number): [number, number] | null {
  const r2 = x * x + y * y;
  if (r2 > 1) return null;
  return [Math.asin(y), Math.atan2(x, Math.sqrt(1 - r2))];
}

export function unproject(projection: Projection, x: number, y: number): [number, number] | null {
  if (projection === "globe") return inverseOrthographic(x, y);
  return projection === "behrmann" ? inverseBehrmann(x, y) : inverseEckert4(x, y);
}

// --- The render transform (scale/offset from a bounding-box fit) -- see render_image.py's
// render_png/_render_climate_view. Deliberately kept in exact sync (REFERENCE_WIDTH_PX,
// PADDING_PX) since this needs to reproduce the server's own transform pixel-for-pixel for
// the graticule preview to align with the last real rendered frame underneath it.
const REFERENCE_WIDTH_PX = 1100;
const PADDING_PX = 20;

export interface RenderTransform {
  scale: number;
  offsetX: number;
  offsetY: number;
}

// The whole sphere's projected bounding box is identical regardless of view rotation (see
// docs/simulation-model/maps-and-inspectors.md#views-at-a-glance) -- rotation only permutes which physical point
// lands at which lat/lon, never changes the set of lat/lon values a full sphere covers. So
// this only needs `projection`/`width`/`height` as inputs, and is cheap enough (a few
// thousand points, computed once, memoized below) to just compute directly rather than
// hardcode per-projection constants.
function computeExtent(projection: Projection, width: number, height: number): RenderTransform {
  let minX = Infinity;
  let maxX = -Infinity;
  let minY = Infinity;
  let maxY = -Infinity;
  const LAT_SAMPLES = 181;
  const LON_SAMPLES = 361;
  for (let i = 0; i < LAT_SAMPLES; i++) {
    const lat = (-90 + (180 * i) / (LAT_SAMPLES - 1)) * (Math.PI / 180);
    for (let j = 0; j < LON_SAMPLES; j++) {
      const lon = (-180 + (360 * j) / (LON_SAMPLES - 1)) * (Math.PI / 180);
      const [x, y] = project(projection, lat, lon);
      if (x < minX) minX = x;
      if (x > maxX) maxX = x;
      if (y < minY) minY = y;
      if (y > maxY) maxY = y;
    }
  }

  const pixelScale = width / REFERENCE_WIDTH_PX;
  const paddingPx = PADDING_PX * pixelScale;
  const dataW = Math.max(maxX - minX, 1e-9);
  const dataH = Math.max(maxY - minY, 1e-9);
  const scale = Math.min((width - 2 * paddingPx) / dataW, (height - 2 * paddingPx) / dataH);
  const offsetX = width / 2 - (scale * (minX + maxX)) / 2;
  const offsetY = height / 2 + (scale * (minY + maxY)) / 2;
  return { scale, offsetX, offsetY };
}

const extentCache = new Map<string, RenderTransform>();

export function getRenderTransform(projection: Projection, width: number, height: number): RenderTransform {
  const key = `${projection}:${width}:${height}`;
  let cached = extentCache.get(key);
  if (!cached) {
    cached = computeExtent(projection, width, height);
    extentCache.set(key, cached);
  }
  return cached;
}

export function toPixels(transform: RenderTransform, x: number, y: number): [number, number] {
  return [transform.scale * x + transform.offsetX, -transform.scale * y + transform.offsetY];
}

// Unwraps `lon` to the representative within +-pi of `referenceLon` -- a direct port of the
// technique backend render_image._project_offset uses server-side. atan2's own +pi/-pi jump
// at the antimeridian means two points a tiny true angular distance apart can still land on
// opposite sides of it; a *known-nearby* reference longitude (e.g. a shape's own rotated
// center) lets every other point in that same shape be unwrapped safely before projecting,
// so a filled shape's edge never bows across the whole map (see PlateInspector.tsx).
export function wrapLongitudeNear(lon: number, referenceLon: number): number {
  const twoPi = 2 * Math.PI;
  return referenceLon + (((((lon - referenceLon + Math.PI) % twoPi) + twoPi) % twoPi) - Math.PI);
}

// --- Graticule: meridians and parallels for the live drag preview.

const GRATICULE_STEP_DEG = 30;
const MERIDIAN_SAMPLES = 37;
const PARALLEL_SAMPLES = 73;

export interface GraticuleLine {
  points: Vec3[]; // world-space unit vectors, un-rotated -- caller applies the current rotation
}

let cachedGraticule: GraticuleLine[] | null = null;

export function getGraticule(): GraticuleLine[] {
  if (cachedGraticule) return cachedGraticule;
  const lines: GraticuleLine[] = [];

  for (let lonDeg = -180; lonDeg < 180; lonDeg += GRATICULE_STEP_DEG) {
    const lon = (lonDeg * Math.PI) / 180;
    const points: Vec3[] = [];
    for (let i = 0; i < MERIDIAN_SAMPLES; i++) {
      const lat = (-90 + (180 * i) / (MERIDIAN_SAMPLES - 1)) * (Math.PI / 180);
      points.push(latLonToXyz(lat, lon));
    }
    lines.push({ points });
  }

  for (let latDeg = -60; latDeg <= 60; latDeg += GRATICULE_STEP_DEG) {
    const lat = (latDeg * Math.PI) / 180;
    const points: Vec3[] = [];
    for (let i = 0; i < PARALLEL_SAMPLES; i++) {
      const lon = (-180 + (360 * i) / (PARALLEL_SAMPLES - 1)) * (Math.PI / 180);
      points.push(latLonToXyz(lat, lon));
    }
    lines.push({ points });
  }

  cachedGraticule = lines;
  return lines;
}
