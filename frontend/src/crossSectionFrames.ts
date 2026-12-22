// Keep MIN/MAX synced with backend cross_section.py (derived from slabs.Z_CMB_M / 1000).
export const PLANET_RADIUS_KM = 6_371;
export const MIN_SECTION_DEPTH_KM = 350;
export const MAX_SECTION_DEPTH_KM = 2_890;
export const MIN_SECTION_ARC_LENGTH_KM = 3_000;
export const MAX_SECTION_ARC_LENGTH_KM = 9_000;
export const SECTION_DEPTH_PRESETS_KM = [350, 700, 1_400, 2_890] as const;

export interface SectionGeometry {
  depthKm: number;
  u: number;
  arcLengthKm: number;
  verticalExaggeration: number;
}

export function sectionGeometryForDepth(
  depthKm: number,
  planetRadiusKm: number = PLANET_RADIUS_KM,
): SectionGeometry {
  if (!Number.isFinite(depthKm)) {
    throw new RangeError("depthKm must be finite");
  }
  const radiusKm = Number.isFinite(planetRadiusKm) && planetRadiusKm > 0 ? planetRadiusKm : PLANET_RADIUS_KM;
  const scale = radiusKm / PLANET_RADIUS_KM;
  const minDepth = MIN_SECTION_DEPTH_KM * scale;
  const maxDepth = MAX_SECTION_DEPTH_KM * scale;
  const clamped = Math.min(Math.max(depthKm, minDepth), maxDepth);
  let u: number;
  if (clamped === minDepth) {
    u = 0;
  } else if (clamped === maxDepth) {
    u = 1;
  } else {
    u = Math.log(clamped / minDepth) / Math.log(maxDepth / minDepth);
  }
  const verticalExaggeration = 2 ** (1 - u);
  const arcLengthKm = (MIN_SECTION_ARC_LENGTH_KM + (MAX_SECTION_ARC_LENGTH_KM - MIN_SECTION_ARC_LENGTH_KM) * u) * scale;
  return { depthKm: clamped, u, arcLengthKm, verticalExaggeration };
}

export function depthKmFromZoomU(u: number, planetRadiusKm: number = PLANET_RADIUS_KM): number {
  const radiusKm = Number.isFinite(planetRadiusKm) && planetRadiusKm > 0 ? planetRadiusKm : PLANET_RADIUS_KM;
  const scale = radiusKm / PLANET_RADIUS_KM;
  const clampedU = Math.min(Math.max(u, 0), 1);
  if (clampedU === 0) return MIN_SECTION_DEPTH_KM * scale;
  if (clampedU === 1) return MAX_SECTION_DEPTH_KM * scale;
  return MIN_SECTION_DEPTH_KM * scale * (MAX_SECTION_DEPTH_KM / MIN_SECTION_DEPTH_KM) ** clampedU;
}

export function sectionDepthPresetsKm(planetRadiusKm: number = PLANET_RADIUS_KM): number[] {
  const radiusKm = Number.isFinite(planetRadiusKm) && planetRadiusKm > 0 ? planetRadiusKm : PLANET_RADIUS_KM;
  const scale = radiusKm / PLANET_RADIUS_KM;
  return SECTION_DEPTH_PRESETS_KM.map((preset) => preset * scale);
}

// Mirror backend cross_section.py's two-axis viewport fit so SectionPlaceholder matches the PNG.
export function sectionHorizontalScale(
  width: number,
  height: number,
  depthKm: number,
  planetRadiusKm: number = PLANET_RADIUS_KM,
): number {
  const radiusKm = Number.isFinite(planetRadiusKm) && planetRadiusKm > 0 ? planetRadiusKm : PLANET_RADIUS_KM;
  const marginX = Math.max(16, Math.round(width * 0.025));
  const marginTop = Math.max(30, Math.round(height * 0.075));
  const marginBottom = Math.max(45, Math.round(height * 0.11));
  const surfaceCenterY = marginTop + Math.round(height * 0.08);
  const arcWidth = Math.max((width - 2 * marginX) * (690 / 820), 1);
  const geom = sectionGeometryForDepth(depthKm, radiusKm);
  const halfArcAngle = geom.arcLengthKm / (2 * radiusKm);
  const widthFit = arcWidth / (2 * radiusKm * Math.sin(halfArcAngle));
  const availableHeight = Math.max(height - marginBottom - surfaceCenterY, 1);
  const depthDropKm = geom.verticalExaggeration
    * (radiusKm - (radiusKm - geom.depthKm) * Math.cos(halfArcAngle));
  const heightFit = availableHeight / Math.max(depthDropKm, 1);
  return Math.min(widthFit, heightFit);
}

export function advanceCrossSectionPosition(
  currentIndex: number,
  totalPositions: number,
  direction: number,
  step = 1,
): number {
  return (currentIndex + direction * step + totalPositions) % totalPositions;
}

export function nearbyCrossSectionPositions(centerIndex: number, totalPositions: number, limit: number): number[] {
  if (!Number.isInteger(totalPositions) || totalPositions < 1) {
    throw new RangeError("totalPositions must be a positive integer");
  }
  const center = ((centerIndex % totalPositions) + totalPositions) % totalPositions;
  const neighborCount = Math.max(0, Math.min(Math.floor(limit), totalPositions - 1));
  const positions: number[] = [];

  for (let distance = 1; positions.length < neighborCount; distance++) {
    positions.push((center - distance + totalPositions) % totalPositions);
    if (positions.length < neighborCount) positions.push((center + distance) % totalPositions);
  }

  return positions;
}
