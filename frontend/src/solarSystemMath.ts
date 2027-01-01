// Pure geometry & colour helpers for the isometric Solar System Config view.
// Everything is deliberately not to scale so every parameter (0.4-2.5 R⊕, 0.1-20 yr,
// 0-4 moons, 2500-15000 K star, tilt, rotation rate) stays clearly visible and clickable.

import {
  EARTH_GRAVITY_M_S2,
  EARTH_MASS_KG,
  EARTH_RADIUS_KM,
  EARTH_YEAR_DAYS,
  GRAVITATIONAL_CONSTANT_M3_KG_S2,
} from "./generatedConstants";

export {
  EARTH_GRAVITY_M_S2,
  EARTH_MASS_KG,
  EARTH_RADIUS_KM,
  EARTH_YEAR_DAYS,
  GRAVITATIONAL_CONSTANT_M3_KG_S2,
};

export const ISO_Y_SCALE = 0.36;
export const ORBIT_MIN_RX = 135;
export const ORBIT_MAX_RX = 395;
export const YEAR_MIN = 0.1;
export const YEAR_MAX = 20;
export const GRAVITY_MIN = 0.2 * EARTH_GRAVITY_M_S2;
export const GRAVITY_MAX = 3.0 * EARTH_GRAVITY_M_S2;
export const DENSITY_WARNING_MIN = 0.3;
export const DENSITY_WARNING_MAX = 3.0;

const clamp = (value: number, min: number, max: number): number =>
  Math.min(Math.max(value, min), max);

/** Tanner Helland blackbody sRGB fit — matches backend/app/planet.py:_blackbody_rgb. */
export function blackbodyRgb(tempK: number): [number, number, number] {
  const t = clamp(tempK / 100, 10, 400);
  const r = t <= 66 ? 255 : 329.698727446 * (t - 60) ** -0.1332047592;
  const g =
    t <= 66
      ? 99.4708025861 * Math.log(t) - 161.1195681661
      : 288.1221695283 * (t - 60) ** -0.0755148492;
  const b =
    t >= 66
      ? 255
      : t <= 19
        ? 0
        : 138.5177312231 * Math.log(t - 10) - 305.0447927307;
  return [
    Math.round(clamp(r, 0, 255)),
    Math.round(clamp(g, 0, 255)),
    Math.round(clamp(b, 0, 255)),
  ];
}

export function starSpectralClass(tempK: number): string {
  if (tempK >= 10000) return "B/A blue-white";
  if (tempK >= 7500) return "A white";
  if (tempK >= 6000) return "F yellow-white";
  if (tempK >= 5200) return "G Sun-like";
  if (tempK >= 3700) return "K orange";
  return "M red dwarf";
}

/** Kepler's third law around a 1 M☉ reference, for an intuitive AU readout. */
export function approxAuFromYear(yearLengthEarthYears: number): number {
  return Math.cbrt(Math.max(yearLengthEarthYears, 0.001) ** 2);
}

/** Log-scaled orbit semi-major axis in SVG px so 0.1-20 yr all fit comfortably. */
export function orbitRadiusVisual(yearLengthEarthYears: number): number {
  const clamped = clamp(yearLengthEarthYears, YEAR_MIN, YEAR_MAX);
  const t = (Math.log(clamped) - Math.log(YEAR_MIN)) / (Math.log(YEAR_MAX) - Math.log(YEAR_MIN));
  return ORBIT_MIN_RX + t * (ORBIT_MAX_RX - ORBIT_MIN_RX);
}

export function yearFromOrbitRadiusVisual(rx: number): number {
  const t = clamp((rx - ORBIT_MIN_RX) / (ORBIT_MAX_RX - ORBIT_MIN_RX), 0, 1);
  const raw = Math.exp(Math.log(YEAR_MIN) + t * (Math.log(YEAR_MAX) - Math.log(YEAR_MIN)));
  return Math.round(clamp(raw, YEAR_MIN, YEAR_MAX) * 10) / 10;
}

export function pointerOrbitRadius(
  starX: number,
  starY: number,
  pointerX: number,
  pointerY: number,
): number {
  const dx = pointerX - starX;
  const dy = (pointerY - starY) / ISO_Y_SCALE;
  return Math.hypot(dx, dy);
}

export function yearFromOrbitPointer(
  starX: number,
  starY: number,
  pointerX: number,
  pointerY: number,
): number {
  return yearFromOrbitRadiusVisual(pointerOrbitRadius(starX, starY, pointerX, pointerY));
}

/** Visual planet sphere radius in SVG px (not to scale). */
export function planetRadiusVisual(planetRadiusKm: number): number {
  const ratio = clamp(planetRadiusKm / EARTH_RADIUS_KM, 0.4, 2.5);
  return 18 + (ratio - 0.4) * (38 / 2.1);
}

/** Visual star core radius in SVG px, gently reflecting brightness/amount. */
export function starRadiusVisual(solarMultiplier: number, starTemperatureK: number): number {
  const flux = clamp(solarMultiplier, 0.25, 2.0);
  const tempNorm = clamp((starTemperatureK - 2500) / (15000 - 2500), 0, 1);
  return 34 + flux * 12 + tempNorm * 8;
}

/** Visual moon sphere radius in SVG px. */
export function moonRadiusVisual(moonSizeEarthMoons: number): number {
  return 3 + clamp(moonSizeEarthMoons, 0, 2) * 5;
}

/** Endpoints of the tilted rotation axis piercing through the planet. */
export function axisLineEndpoints(
  cx: number,
  cy: number,
  halfLength: number,
  tiltDeg: number,
): { northX: number; northY: number; southX: number; southY: number } {
  const rad = (clamp(tiltDeg, 0, 90) * Math.PI) / 180;
  const dx = Math.sin(rad) * halfLength;
  const dy = -Math.cos(rad) * halfLength;
  return {
    northX: cx + dx,
    northY: cy + dy,
    southX: cx - dx,
    southY: cy - dy,
  };
}

/** Computes axial tilt [0, 90] deg from a north-pole drag position relative to planet center. */
export function tiltDegFromDrag(cx: number, cy: number, pointerX: number, pointerY: number): number {
  const dx = Math.max(0, pointerX - cx);
  const dy = Math.max(0.001, cy - pointerY);
  const deg = (Math.atan2(dx, dy) * 180) / Math.PI;
  return Math.round(clamp(deg, 0, 90) * 2) / 2;
}

export interface EquatorPaths {
  backPath: string;
  frontArrowPath: string;
  arrowHeadPoints: string;
  hitPath: string;
}

/**
 * Generates isometric back-half and short front-half curved paths for a thick equator
 * rotation arrow tilted perpendicular to the planet's spin axis. Keeping most of the arc
 * behind the planet prevents it from obscuring the sphere.
 */
export function equatorArcPaths(
  cx: number,
  cy: number,
  planetRadius: number,
  tiltDeg: number,
): EquatorPaths {
  const rx = planetRadius * 1.48;
  const ry = planetRadius * 0.42;
  const rad = (clamp(tiltDeg, 0, 90) * Math.PI) / 180;
  const cosT = Math.cos(rad);
  const sinT = Math.sin(rad);

  const pt = (theta: number): [number, number] => {
    const lx = rx * Math.cos(theta);
    const ly = ry * Math.sin(theta);
    return [cx + lx * cosT - ly * sinT, cy + lx * sinT + ly * cosT];
  };

  const buildArc = (start: number, end: number, steps = 28): string => {
    const parts: string[] = [];
    for (let i = 0; i <= steps; i += 1) {
      const a = start + ((end - start) * i) / steps;
      const [x, y] = pt(a);
      parts.push(`${i === 0 ? "M" : "L"}${x.toFixed(2)},${y.toFixed(2)}`);
    }
    return parts.join(" ");
  };

  // Back half spans PI..2*PI (upper ellipse arc, drawn behind the planet).
  // With north up, prograde rotation carries the near (lower) side left-to-right,
  // so the front stub emerges at the left limb (PI+0.05) and curves rightward to PI-0.58.
  const backPath = buildArc(Math.PI * 0.92, Math.PI * 2.08, 32);
  const frontStart = Math.PI + 0.05;
  const frontEnd = Math.PI - 0.58;
  const frontArrowPath = buildArc(frontStart, frontEnd, 14);
  const hitPath = buildArc(Math.PI * 0.9, Math.PI * 2.1, 20);

  // Tangent arrowhead at frontEnd pointing in the decreasing-theta (prograde) direction.
  const [tipX, tipY] = pt(frontEnd);
  const [prevX, prevY] = pt(frontEnd + 0.14);
  const dirX = tipX - prevX;
  const dirY = tipY - prevY;
  const len = Math.hypot(dirX, dirY) || 1;
  const ux = dirX / len;
  const uy = dirY / len;
  const nx = -uy;
  const ny = ux;
  const headLen = Math.max(8, planetRadius * 0.28);
  const headW = Math.max(5.5, planetRadius * 0.19);
  const baseX = tipX - ux * headLen;
  const baseY = tipY - uy * headLen;
  const arrowHeadPoints = [
    `${(tipX + ux * 2).toFixed(2)},${(tipY + uy * 2).toFixed(2)}`,
    `${(baseX + nx * headW).toFixed(2)},${(baseY + ny * headW).toFixed(2)}`,
    `${(baseX - nx * headW).toFixed(2)},${(baseY - ny * headW).toFixed(2)}`,
  ].join(" ");

  return { backPath, frontArrowPath, arrowHeadPoints, hitPath };
}

export function isSolarSystemModified(
  planet: Record<string, number | string>,
  defaults: Record<string, number | string>,
  axialTiltDeg: number,
  defaultTiltDeg: number,
): boolean {
  if (axialTiltDeg !== defaultTiltDeg) return true;
  return Object.keys(defaults).some((key) => planet[key] !== defaults[key]);
}

/** Surface gravity at Earth-like bulk density (g ∝ R), clamped to RFC 0025 bounds. */
export function gravityForEarthDensity(planetRadiusKm: number): number {
  const ratio = planetRadiusKm / EARTH_RADIUS_KM;
  const g = clamp(EARTH_GRAVITY_M_S2 * ratio, GRAVITY_MIN, GRAVITY_MAX);
  return Math.round(g * 100) / 100;
}

/** Mirrors backend/app/planet.py:mass_earth (g * R^2 / (G * M_Earth)). */
export function impliedMassEarth(planetRadiusKm: number, surfaceGravityMS2: number): number {
  const radiusM = planetRadiusKm * 1000;
  return (surfaceGravityMS2 * radiusM * radiusM) / (GRAVITATIONAL_CONSTANT_M3_KG_S2 * EARTH_MASS_KG);
}

/** Mirrors backend/app/planet.py:bulk_density_earth (mass / (R / R_Earth)^3). */
export function impliedBulkDensityEarth(planetRadiusKm: number, surfaceGravityMS2: number): number {
  const r = Math.max(planetRadiusKm / EARTH_RADIUS_KM, 0.001);
  return impliedMassEarth(planetRadiusKm, surfaceGravityMS2) / (r * r * r);
}
