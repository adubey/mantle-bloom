// Screen position <-> planet position on the tessellated views, for arrows, probing and
// measuring (#1179). Pure. The flat maps use the 2D views' transform (they line up with the
// server's maps); the globe uses the perspective camera.

import type { Projection } from "./api";
import { perspectiveProject, perspectiveUnproject } from "./globeCamera";
import { backingPixelsToDisplayLatLon, matApply, xyzToLatLon, type Mat3, type Vec3 } from "./rotation";
import { ScreenProjector, trueLatLonDegAt, type Pixel } from "./screenProjector";

export interface TessellatedCamera {
  projection: Projection;
  // The globe camera distance; unused by the flat maps.
  distance: number;
  width: number;
  height: number;
}

// A projector of true world points to viewport pixels; NaN where the globe hides the point.
export function tessellatedProjector(camera: TessellatedCamera, rotation: Mat3): (p: Vec3) => Pixel {
  const { projection, distance, width, height } = camera;
  if (projection === "globe") {
    return (p) => perspectiveProject(matApply(rotation, p), distance, width, height) ?? [NaN, NaN];
  }
  const flat = new ScreenProjector(projection, rotation, width, height);
  return (p) => flat.point(p);
}

// The *display* (view-rotated) lat/lon in radians under a viewport pixel, or null off the map.
export function displayLatLonAt(camera: TessellatedCamera, px: number, py: number): [number, number] | null {
  const { projection, distance, width, height } = camera;
  if (projection !== "globe") return backingPixelsToDisplayLatLon(projection, width, height, px, py);
  const hit = perspectiveUnproject(px, py, distance, width, height);
  return hit ? xyzToLatLon(hit) : null;
}

// The planet's own lat/lon in degrees under a viewport pixel, or null off the map.
export function trueLatLonAt(camera: TessellatedCamera, rotation: Mat3, px: number, py: number): [number, number] | null {
  const { projection, distance, width, height } = camera;
  if (projection !== "globe") return trueLatLonDegAt(projection, rotation, width, height, px, py);
  const hit = perspectiveUnproject(px, py, distance, width, height);
  if (!hit) return null;
  // R transposed takes a display direction back to the world frame.
  const r = rotation;
  const world: Vec3 = [
    r[0] * hit[0] + r[3] * hit[1] + r[6] * hit[2],
    r[1] * hit[0] + r[4] * hit[1] + r[7] * hit[2],
    r[2] * hit[0] + r[5] * hit[1] + r[8] * hit[2],
  ];
  const [lat, lon] = xyzToLatLon(world);
  return [(lat * 180) / Math.PI, (lon * 180) / Math.PI];
}
