import { useState, type MouseEvent, type PointerEvent, type KeyboardEvent } from "react";
import type { Cut, SectionProfile } from "./crossSectionApi";
import { latLonToXyz, vecCross, vecDot, xyzToLatLon, type Vec3 } from "./rotation";

const rad = Math.PI / 180;
export type Move = (cut: Cut, keepMapOpen?: boolean) => void;

function east(lon: number): Vec3 {
  return [-Math.sin(lon), Math.cos(lon), 0];
}

function turn(a: Vec3, b: Vec3, angle: number): Vec3 {
  return a.map((v, i) => Math.cos(angle) * v + Math.sin(angle) * b[i]) as Vec3;
}

// Match _terrain's along-track x and downward y (#1424). At a fixed x the
// along-track tangent is perpendicular to the entire cross-track arc.
export function localCut(data: SectionProfile, x: number, y: number): Cut {
  const [lon, lat] = data.position;
  const center = latLonToXyz(lat * rad, lon * rad);
  const e = east(Math.abs(lat) === 90 ? 0 : lon * rad);
  const along = turn(vecCross(center, e), e, data.bearing * rad);
  const angle = x / data.radius_km;
  const next = turn(turn(center, along, angle), vecCross(center, along), -y / data.radius_km);
  const tangent = turn(along, center, -angle);
  const [phi, lambda] = xyzToLatLon(next);
  const right = east(Math.abs(phi) === Math.PI / 2 ? 0 : lambda);
  const bearing = Math.atan2(vecDot(tangent, right), vecDot(tangent, vecCross(next, right))) / rad;
  return { lon: lambda / rad, lat: phi / rad, bearing: (bearing + 360) % 360 };
}

function svgPoint(event: MouseEvent<SVGSVGElement>) {
  const svg = event.currentTarget;
  const point = svg.createSVGPoint();
  point.x = event.clientX;
  point.y = event.clientY;
  return point.matrixTransform(svg.getScreenCTM()!.inverse());
}

export function mapControls(data: SectionProfile, move: Move, world: boolean) {
  const place = (x: number, y: number, keepMapOpen = false) => {
    if (!world) return move(localCut(data, x, y));
    move({ lon: ((x + 540) % 360) - 180, lat: Math.max(-90, Math.min(90, -y)), bearing: data.bearing }, keepMapOpen);
  };
  return {
    tabIndex: 0, className: "section-picker", role: "group",
    onClick(event: MouseEvent<SVGSVGElement>) {
      const { x, y } = svgPoint(event);
      place(x, y);
    },
    onKeyDown(event: KeyboardEvent<SVGSVGElement>) {
      const dx = Number(event.key === "ArrowRight") - Number(event.key === "ArrowLeft");
      const dy = Number(event.key === "ArrowDown") - Number(event.key === "ArrowUp");
      if (!dx && !dy) return;
      event.preventDefault();
      const [lon, lat] = data.position;
      // Keep the focused map mounted for the next keystroke.
      if (world) place(lon + dx * 5, -lat + dy * 5, true);
      else place(dx * 50, dy * 50);
    },
  };
}

type Drag = { data: SectionProfile; pointer: number; start: number; shift: number };

export function usePan(data: SectionProfile, move: Move) {
  const [drag, setDrag] = useState<Drag>();
  const active = drag?.data === data ? drag : undefined;
  const cancel = () => setDrag(undefined);
  const interrupted = (event: PointerEvent<SVGSVGElement>) => {
    if (drag?.pointer === event.pointerId) cancel();
  };
  function update(event: PointerEvent<SVGSVGElement>, finish: boolean) {
    if (!active || active.pointer !== event.pointerId) return;
    const shift = Math.max(-600, Math.min(600, svgPoint(event).x - active.start));
    if (!finish) return setDrag({ ...active, shift });
    cancel();
    if (Math.abs(shift) >= 3) move(localCut(data, -shift, 0));
  }
  return {
    shift: active?.shift ?? 0,
    handlers: {
      tabIndex: 0,
      onPointerDown(event: PointerEvent<SVGSVGElement>) {
        if (event.button !== 0 || active) return;
        event.currentTarget.setPointerCapture(event.pointerId);
        setDrag({ data, pointer: event.pointerId, start: svgPoint(event).x, shift: 0 });
      },
      onPointerMove: (event: PointerEvent<SVGSVGElement>) => update(event, false),
      onPointerUp: (event: PointerEvent<SVGSVGElement>) => update(event, true),
      onLostPointerCapture: interrupted,
      onPointerCancel: interrupted,
      onKeyDown(event: KeyboardEvent<SVGSVGElement>) {
        if (event.key === "Escape") cancel();
        if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
        event.preventDefault();
        cancel();
        move(localCut(data, event.key === "ArrowLeft" ? -50 : 50, 0));
      },
    },
  };
}
