import type { Point, SectionProfile, Setting } from "./crossSectionApi";

export const rocks = { Ocean: "#56badc", Crust: "#d2af8b", "Plate mantle": "#5b5969", Mantle: "#b7442d" };

export function setting(data: SectionProfile): Setting | null {
  const kind = data.kind === "volcano" ? data.context : data.kind;
  if (kind === "tail" || kind === "divergent") return kind;
  return kind === "convergent" && (data.kind === "volcano" || data.slabs.some(s => s.front === data.id))
    ? kind : null;
}

function roofAt(top: Point[], x: number) {
  for (let i = 1; i < top.length; i++) {
    const [a, z] = top[i - 1], [b, end] = top[i];
    if (a !== b && (x - a) * (x - b) <= 0) return z + (end - z) * (x - a) / (b - a);
  }
  return undefined;
}

export function arcPocket(data: SectionProfile) {
  // Fit the entire sketch in the mantle wedge. A thick lid or short slab may
  // leave no space at all, in which case only the separate illustration applies.
  const slab = data.slabs.find(s => s.front === data.id);
  if (!slab) return null;
  const candidates = [];
  for (let i = 4; i < data.base.length - 4; i++) {
    const x = i * 5 - 300;
    if (x - 15 < slab.window[0] || x + 15 > slab.window[1]) continue;
    const left = roofAt(slab.top, x - 15), right = roofAt(slab.top, x + 15);
    if (left === undefined || right === undefined) continue;
    const floor = Math.min(left, right, 280);
    const lid = Math.max(...data.base.slice(i - 3, i + 4));
    if (floor - lid >= 22 && floor < 210) candidates.push({ x, z: floor - 11 });
  }
  const best = candidates.sort((a, b) => Math.abs(a.z - 100) - Math.abs(b.z - 100))[0];
  return best ?? null;
}

// A nearby ridge or plume can lie outside a volcano's cut. Only illustrate the
// setting in the separate sketch, without connecting an unknown vent to it.
export function showPath(data: SectionProfile) {
  if (data.kind === "convergent") return arcPocket(data) !== null;
  return data.kind === "tail" || data.kind === "divergent";
}
