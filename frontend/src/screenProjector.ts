import type { Projection } from "./api";
import type { Mat3, RenderTransform, Vec3 } from "./rotation";
import {
  getRenderTransform, isFarSide, latLonToXyz, matApply, matTranspose, project, toPixels, unproject,
  vecDot, vecNormalize, wrapLongitudeNear, xyzToLatLon,
} from "./rotation";

export type Pixel = [number, number];

// Where a far-side point goes in the globe projection: canvas calls ignore non-finite
// coordinates, so a hidden dot or edge is simply not drawn.
const HIDDEN: Pixel = [NaN, NaN];

// Same "skip segments longer than N times the median" seam-break technique as backend
// render_image._stroke_robust_loop.
const SEGMENT_BREAK_FACTOR = 6;

// The orthographic view looks from +X onto (y, z). Work in that right-handed
// plane until the last step, since toPixels flips the vertical axis (#500).
const EPSILON = 1e-12;
const TURN = 2 * Math.PI;

function rimArc(start: number, sweep: number): Pixel[] {
  const steps = Math.ceil(sweep / (Math.PI / 90));
  return Array.from({ length: steps }, (_, i) => {
    const angle = start + sweep * i / steps;
    return [Math.cos(angle), Math.sin(angle)];
  });
}

function uncutRings(points: Vec3[], visible: boolean): Pixel[][] {
  const outline: Pixel[] = points.map(([, y, z]) => [y, z]);
  // Measure winding in a stereographic projection from the opposite pole.
  // Orthographic projection flattens slivers at the rim so much that rounding
  // the API coordinates can reverse the sign of their area (#500).
  let area = 0;
  let previous = points.at(-1)!;
  for (const p of points) {
    const cross = previous[1] * p[2] - previous[2] * p[1];
    area += cross / ((1 + Math.abs(previous[0])) * (1 + Math.abs(p[0])));
    previous = p;
  }
  // Projection reverses winding on the far side. A positive hidden loop
  // encloses the whole face. A negative visible loop cuts a hole in it.
  if (Math.abs(area) <= EPSILON) return [];
  if (!visible) return area > 0 ? [rimArc(0, TURN)] : [];
  return area > 0 ? [outline] : [rimArc(0, TURN), outline];
}

// Intersect the chord with x = 0. Its direction gives the great-circle
// crossing too, so the rim point is independent of the chord's length.
function rimAngle(near: Vec3, far: Vec3): number {
  return Math.atan2(near[0] * far[2] - far[0] * near[2], near[0] * far[1] - far[0] * near[1]);
}

interface VisibleRun {
  entry: number;
  exit: number;
  path: Pixel[];
}

function visibleRuns(points: Vec3[], hidden: number): VisibleRun[] {
  const runs: VisibleRun[] = [];
  let previous = points[hidden];
  let path: Pixel[] = [];
  let entry = 0;
  let hasInterior = false;
  // Start behind the globe so the closing edge is treated like any other.
  for (let i = 1; i <= points.length; i++) {
    const p = points[(hidden + i) % points.length];
    if (p[0] >= 0) {
      if (previous[0] < 0) entry = rimAngle(p, previous);
      if (p[0] > 0) hasInterior = true;
      path.push([p[1], p[2]]);
    } else if (previous[0] >= 0) {
      // A hidden outline touching the rim never entered the visible face.
      if (hasInterior) runs.push({ entry, exit: rimAngle(previous, p), path });
      path = [];
      hasInterior = false;
    }
    previous = p;
  }
  return runs;
}

function joinRuns(runs: VisibleRun[]): Pixel[][] {
  // The interior is on the left. Walk counter-clockwise to the next entry
  // around the rim, which need not be the next entry along the ellipse.
  const crossings = runs.flatMap((run, index) => [
    { angle: run.entry, index, entering: true }, { angle: run.exit, index, entering: false },
  ]).sort((a, b) => a.angle - b.angle);
  const next: number[] = [];
  for (const [i, crossing] of crossings.entries()) {
    const after = crossings[(i + 1) % crossings.length];
    // A simple loop alternates entry and exit at distinct rim points.
    const gap = Math.abs(after.angle - crossing.angle);
    if (after.entering === crossing.entering || Math.min(gap, TURN - gap) < EPSILON) return [];
    if (!crossing.entering) next[crossing.index] = after.index;
  }

  const rings: Pixel[][] = [];
  const visited = new Set<number>();
  for (let i = 0; i < runs.length; i++) {
    if (visited.has(i)) continue;
    const ring: Pixel[] = [];
    for (let j = i; !visited.has(j); j = next[j]) {
      visited.add(j);
      const { entry, exit, path } = runs[j];
      const sweep = (runs[next[j]].entry - exit + TURN) % TURN;
      ring.push([Math.cos(entry), Math.sin(entry)], ...path, ...rimArc(exit, sweep));
    }
    rings.push(ring);
  }
  return rings;
}

function globeRings(points: Vec3[]): Pixel[][] {
  if (points.length < 3) return [];
  for (const [i, p] of points.entries()) {
    if (!p.every(Number.isFinite) || vecDot(p, points[(i + 1) % points.length]) <= -1 + EPSILON) return [];
    if (Math.abs(p[0]) < EPSILON) p[0] = 0;
  }
  const hidden = points.findIndex(([x]) => x < 0);
  if (!points.some(([x]) => x > 0)) return uncutRings(points, false);
  if (hidden === -1) return uncutRings(points, true);
  return joinRuns(visibleRuns(points, hidden));
}

// Projects *true* world points onto the canvas under one (possibly in-progress) view rotation:
// the projection steps every client-drawn view (MapCanvas and the inspectors) repeats for each
// frame it draws.
export class ScreenProjector {
  readonly transform: RenderTransform;
  private readonly projection: Projection;
  private readonly rotation: Mat3;

  constructor(projection: Projection, rotation: Mat3, width: number, height: number) {
    this.projection = projection;
    this.rotation = rotation;
    this.transform = getRenderTransform(projection, width, height);
  }

  private toScreen(lat: number, lon: number): Pixel {
    if (isFarSide(this.projection, lat, lon)) return HIDDEN;
    const [x, y] = project(this.projection, lat, lon);
    return toPixels(this.transform, x, y);
  }

  // A lone point. Fine for independent dots, but two endpoints projected this way can bow a
  // short edge clear across the map at the antimeridian seam -- use segment()/loop() for
  // strokes and fillRings() for fills.
  point(p: Vec3): Pixel {
    const [lat, lon] = xyzToLatLon(matApply(this.rotation, p));
    return this.toScreen(lat, lon);
  }

  // One edge (two true world points a short 3D hop apart), unwrapping the second point's
  // longitude relative to the first's -- the same technique backend render_image.py's
  // _draw_rivers uses server-side (_project_offset).
  segment(a: Vec3, b: Vec3): [Pixel, Pixel] {
    const [latA, lonA] = xyzToLatLon(matApply(this.rotation, a));
    const [latB, rawLonB] = xyzToLatLon(matApply(this.rotation, b));
    const start = this.toScreen(latA, lonA);
    const end = this.toScreen(latB, wrapLongitudeNear(rawLonB, lonA));
    // Both ends hidden if either is: a batched path would otherwise join the visible end to
    // the previous edge.
    if (Number.isNaN(start[0]) || Number.isNaN(end[0])) return [HIDDEN, HIDDEN];
    return [start, end];
  }

  // Requires a simple, non-collapsed loop with the interior on the left,
  // as emitted by plate_bounding_ellipse for a nonzero minor diameter.
  // Fill the resulting rings in one path so opposite windings cancel (#500).
  fillRings(points: Vec3[], center: Vec3): Pixel[][] {
    if (this.projection !== "globe") return [this.loop(points, center)];
    // A zero vector has no direction. vecNormalize would substitute the pole.
    if (points.some((p) => vecDot(p, p) < EPSILON)) return [];
    const rotated = points.map((p) => vecNormalize(matApply(this.rotation, p)));
    return globeRings(rotated).map((ring) => ring.map(([y, z]) => toPixels(this.transform, y, z)));
  }

  // A closed loop, unwrapping every point's longitude relative to the loop's own (rotated)
  // center -- see rotation.ts's wrapLongitudeNear for why a naive projection of a rotated
  // loop can bow a filled shape across the whole map.
  loop(points: Vec3[], center: Vec3): Pixel[] {
    const [, centerLon] = xyzToLatLon(matApply(this.rotation, center));
    return points.map((p) => {
      const [lat, lon] = xyzToLatLon(matApply(this.rotation, p));
      return this.toScreen(lat, wrapLongitudeNear(lon, centerLon));
    });
  }
}

// The true (un-rotated) [latDeg, lonDeg] under a click at backing-store pixel (x, y), or null
// for a click off the sphere's projected silhouette.
export function trueLatLonDegAt(
  projection: Projection, rotation: Mat3, width: number, height: number, backingX: number, backingY: number,
): [number, number] | null {
  const transform = getRenderTransform(projection, width, height);
  const x = (backingX - transform.offsetX) / transform.scale;
  const y = -(backingY - transform.offsetY) / transform.scale;
  const latLon = unproject(projection, x, y);
  if (!latLon) return null;
  const displayXyz = latLonToXyz(latLon[0], latLon[1]); // in the *display* (rotated) frame
  const trueXyz = matApply(matTranspose(rotation), displayXyz); // transpose == inverse for a rotation matrix
  const [trueLat, trueLon] = xyzToLatLon(trueXyz);
  return [(trueLat * 180) / Math.PI, (trueLon * 180) / Math.PI];
}

// Tab/Shift+Tab selection cycling: the id after (or before) `currentId` in ascending order,
// wrapping; the first (or last) id when nothing in `ids` is selected; null when `ids` is empty.
export function cycleId(ids: number[], currentId: number | null, backwards: boolean): number | null {
  if (ids.length === 0) return null;
  const sorted = [...ids].sort((a, b) => a - b);
  const currentIndex = currentId == null ? -1 : sorted.indexOf(currentId);
  const delta = backwards ? -1 : 1;
  const nextIndex = currentIndex === -1 ? (backwards ? sorted.length - 1 : 0) : (currentIndex + delta + sorted.length) % sorted.length;
  return sorted[nextIndex];
}

// Strokes a closed loop of projected pixels, skipping any segment much longer than the loop's
// median: a shape whose true angular extent exceeds what one reference-longitude unwrap can
// resolve still crosses the antimeridian seam, rarely, even after ScreenProjector.loop.
export function strokeRobustLoop(
  ctx: CanvasRenderingContext2D, pixels: Pixel[], color: string, lineWidth: number, canvasWidth: number,
) {
  const n = pixels.length;
  if (n < 2) return;
  const segLengths: number[] = [];
  for (let i = 0; i < n; i++) {
    const next = pixels[(i + 1) % n];
    segLengths.push(Math.hypot(next[0] - pixels[i][0], next[1] - pixels[i][1]));
  }
  const sorted = segLengths.filter(Number.isFinite).sort((a, b) => a - b);
  const median = sorted[Math.floor(sorted.length / 2)] || 0;
  const breakThreshold = Math.max(median * SEGMENT_BREAK_FACTOR, 20 * (canvasWidth / 1100));
  ctx.strokeStyle = color;
  ctx.lineWidth = lineWidth;
  for (let i = 0; i < n; i++) {
    if (segLengths[i] > breakThreshold) continue;
    const next = pixels[(i + 1) % n];
    ctx.beginPath();
    ctx.moveTo(pixels[i][0], pixels[i][1]);
    ctx.lineTo(next[0], next[1]);
    ctx.stroke();
  }
}
