// The water lesson's planet (#1220): the prepared map drawn as a globe the student can turn and click. A click on the ocean,
// a lake, a river or the ice picks that feature, says what it is and where its water goes, and (where the step lets the
// student choose a reservoir) selects that reservoir's row. Drawing and picking are in mapModel.ts, which has the tests; this
// is the canvas, the pointer and the words. The coast is drawn where the ocean meets anything else, so nothing here depends
// on colour alone: every kind of feature is named in the list under the planet, which is also the keyboard's way in.

import { useEffect, useRef, useState, type KeyboardEvent } from "react";
import { rotationForCenter, type Mat3, type Vec3 } from "../../rotation";
import { useRotationDrag } from "../../rotationDrag";
import { ScreenProjector, trueLatLonDegAt } from "../../screenProjector";
import { formatNumber, t } from "../i18n";
import { findAnchors, flowArrows, type Arrow } from "./flowArrows";
import {
  bestViewCentre, classGrid, defaultFeature, lakeCentre, paintGlobe, pickFeature, reservoirOf, riverFlow, riverWeights, stepFeature,
  ICE_RGB, LAKE_RGB, LAND_RGB, OCEAN_RGB, type Feature, type WaterMapData,
} from "./mapModel";
import { flowText, MAP_KIND_TEXT, MOUTH_TEXT } from "./waterText";
import { formatSig, nearestStop, type ReservoirId, type WaterRun } from "./waterModel";

const SIZE = 420; // backing pixels of the canvas
const RIVER_RGB = "150, 220, 255";
const SELECTED_RGB = "255, 214, 90";
const KINDS: { id: Extract<ReservoirId, "ocean" | "lakes" | "rivers" | "ice">; swatch: string }[] = [
  { id: "ocean", swatch: `rgb(${OCEAN_RGB.join(",")})` },
  { id: "lakes", swatch: `rgb(${LAKE_RGB.join(",")})` },
  { id: "rivers", swatch: `rgb(${RIVER_RGB})` },
  { id: "ice", swatch: `rgb(${ICE_RGB.join(",")})` },
];

const million = (km2: number) => formatNumber(km2 / 1e6, 1);

function ListedWords({ run, reservoir }: { run: WaterRun; reservoir: ReservoirId }) {
  const parts = Object.entries(run.rows[reservoir].components).filter(([, value]) => value > 0).sort((a, b) => b[1] - a[1]).slice(0, 3);
  const total = Object.values(run.rows[reservoir].components).reduce((sum, value) => sum + value, 0);
  if (parts.length === 0 || total <= 0) return null;
  const list = parts.map(([key, value]) => t("water.map.goesItem", { label: t(flowText(key)), share: formatNumber((100 * value) / total, 0) })).join("; ");
  return <> {t("water.map.goes", { list })}</>;
}

function Info({ map, run, feature, whole }: { map: WaterMapData; run: WaterRun; feature: Feature | null; whole: boolean }) {
  if (!feature) return <>{t("water.map.info.none")}</>;
  // The table's row is selected and no single feature was picked: say what the whole reservoir is, not about its largest member.
  if (whole && feature.kind === "lake") {
    const volume = map.lakes.reduce((sum, lake) => sum + lake.volumeKm3, 0) + map.otherLakesKm3;
    return <>{t("water.map.info.lakes", { count: map.lakes.length, volume: formatSig(volume, 2) })}<ListedWords run={run} reservoir="lakes" /></>;
  }
  if (whole && feature.kind === "river") {
    return <>{t("water.map.info.rivers", { count: map.rivers.length })}<ListedWords run={run} reservoir="rivers" /></>;
  }
  const stop = nearestStop(run.sunlight, Object.keys(map.flows).map(Number));
  switch (feature.kind) {
    case "ocean":
      return <>{t("water.map.info.ocean", { area: million(map.oceanAreaKm2) })}<ListedWords run={run} reservoir="ocean" /></>;
    case "ice":
      return (
        <>
          {t("water.map.info.ice", { area: million(map.ice.areaKm2), thickness: formatSig(map.ice.meanThicknessM, 2), max: formatSig(map.ice.maxThicknessM, 2) })}
          <ListedWords run={run} reservoir="ice" />
        </>
      );
    case "lake": {
      const lake = map.lakes[feature.index];
      return (
        <>
          {t("water.map.info.lake", {
            rank: feature.index + 1, count: map.lakes.length, volume: formatSig(lake.volumeKm3, 2), area: formatSig(lake.areaKm2, 2), depth: formatSig(lake.maxDepthM, 2),
          })}
          <ListedWords run={run} reservoir="lakes" />
        </>
      );
    }
    default: {
      const river = map.rivers[feature.index];
      const flow = riverFlow(map, stop, feature.index) ?? 0;
      return (
        <>
          {t("water.map.info.river", {
            rank: feature.index + 1, count: map.rivers.length, length: formatSig(river.lengthKm, 2), flow: formatSig(flow, 2), mouth: t(MOUTH_TEXT[river.mouth]),
          })}
          <ListedWords run={run} reservoir="rivers" />
        </>
      );
    }
  }
}

// One arrow: a gentle curve with a head, in the selection's gold on a dark edge so it reads on ocean, land and ice alike, and
// the path's name and share at its middle. Its width is the path's share of the reservoir's outflow.
function drawArrow(ctx: CanvasRenderingContext2D, arrow: Arrow, index: number) {
  const [x1, y1] = arrow.from;
  const [x2, y2] = arrow.to;
  const dx = x2 - x1;
  const dy = y2 - y1;
  const length = Math.hypot(dx, dy);
  // The curve bows to one side by a sixth of its length.
  const cx = (x1 + x2) / 2 - (dy / length) * (length / 6);
  const cy = (y1 + y2) / 2 + (dx / length) * (length / 6);
  const width = 2 + 5 * arrow.share;
  const angle = Math.atan2(y2 - cy, x2 - cx);
  const head = 7 + 4 * arrow.share;
  const stroke = (colour: string, extra: number) => {
    ctx.strokeStyle = colour;
    ctx.fillStyle = colour;
    ctx.lineWidth = width + extra;
    ctx.beginPath();
    ctx.moveTo(x1, y1);
    ctx.quadraticCurveTo(cx, cy, x2 - Math.cos(angle) * head * 0.6, y2 - Math.sin(angle) * head * 0.6);
    ctx.stroke();
    ctx.beginPath();
    ctx.moveTo(x2, y2);
    for (const side of [-1, 1]) ctx.lineTo(x2 - Math.cos(angle) * head - side * Math.sin(angle) * head * 0.6 - extra * Math.cos(angle) * 0.5, y2 - Math.sin(angle) * head + side * Math.cos(angle) * head * 0.6 - extra * Math.sin(angle) * 0.5);
    ctx.closePath();
    ctx.fill();
  };
  ctx.save();
  ctx.lineCap = "round";
  stroke("rgba(10, 20, 35, 0.9)", 3);
  stroke(`rgb(${SELECTED_RGB})`, 0);
  // The name sits towards the head, where arrows that leave one place have spread apart, and each arrow's name is a line higher
  // than the last, so two names are not written over each other.
  const at = 0.62;
  const lx = (1 - at) * (1 - at) * x1 + 2 * (1 - at) * at * cx + at * at * x2;
  const ly = (1 - at) * (1 - at) * y1 + 2 * (1 - at) * at * cy + at * at * y2 - 8 - 13 * (index % 3);
  const label = t("water.map.arrow", { label: t(flowText(arrow.key)), share: formatNumber(100 * arrow.share, 0) });
  ctx.font = "600 12px system-ui, sans-serif";
  ctx.textAlign = "center";
  ctx.lineWidth = 3;
  ctx.strokeStyle = "rgba(10, 20, 35, 0.9)";
  ctx.strokeText(label, lx, ly);
  ctx.fillStyle = "#fff";
  ctx.fillText(label, lx, ly);
  ctx.restore();
}

function draw(canvas: HTMLCanvasElement | null, map: WaterMapData, run: WaterRun, rotation: Mat3, selected: Feature | null, whole: boolean, flow: ReservoirId | null) {
  const ctx = canvas?.getContext("2d");
  if (!canvas || !ctx) return;
  ctx.clearRect(0, 0, SIZE, SIZE);
  const cells = classGrid(map, SIZE, "globe", rotation);
  ctx.putImageData(new ImageData(paintGlobe(map, { size: SIZE, projection: "globe", rotation, selected, whole, cells }), SIZE, SIZE), 0, 0);
  const projector = new ScreenProjector("globe", rotation, SIZE, SIZE);
  const stop = nearestStop(run.sunlight, Object.keys(map.flows).map(Number));
  const weights = riverWeights(map, stop);
  const base = SIZE / 1100 + 0.6;
  map.rivers.forEach((river, index) => {
    const picked = selected?.kind === "river" && (whole || selected.index === index);
    ctx.save();
    ctx.lineCap = "round";
    traceRiver(ctx, projector, river.segments, picked ? `rgb(${SELECTED_RGB})` : `rgba(${RIVER_RGB}, 0.95)`, base * weights[index] * (picked ? 1.8 : 1));
    ctx.restore();
  });
  if (selected?.kind === "lake") {
    // A ring round each lake in view: a lake is often smaller than a pixel of the picture, so its raster cells alone would be missed.
    ctx.strokeStyle = `rgb(${SELECTED_RGB})`;
    ctx.lineWidth = whole ? 1.5 : 2.5;
    for (const lake of whole ? map.lakes : [map.lakes[selected.index]]) {
      const [x, y] = projector.point(lakeCentre(lake));
      ctx.beginPath();
      ctx.arc(x, y, whole ? 6 : 10, 0, 2 * Math.PI);
      ctx.stroke();
    }
  }
  if (flow !== null) {
    const anchors = findAnchors(map, cells, SIZE, rotation);
    flowArrows(flow, run.rows[flow].components, anchors).forEach((arrow, index) => drawArrow(ctx, arrow, index));
  }
}

function traceRiver(ctx: CanvasRenderingContext2D, projector: ScreenProjector, segments: [Vec3, Vec3][], colour: string, width: number) {
  ctx.strokeStyle = colour;
  ctx.lineWidth = width;
  ctx.beginPath();
  for (const [a, b] of segments) {
    const [[x1, y1], [x2, y2]] = projector.segment(a, b);
    ctx.moveTo(x1, y1);
    ctx.lineTo(x2, y2);
  }
  ctx.stroke();
}

export interface WaterMapProps {
  map: WaterMapData;
  // The run on screen: its sunlight sets the rivers' weight and its rows say where each reservoir's water goes.
  run: WaterRun;
  // The reservoir the table has selected, and how to select one; both absent in a step where the table does not select.
  selected?: ReservoirId | null;
  onSelect?: (id: ReservoirId) => void;
  // The reservoir whose "Where does it go?" is open (the one opened last, if several are): an arrow is drawn for each path its water leaves by.
  flow?: ReservoirId | null;
}

export function WaterMap({ map, run, selected = null, onSelect, flow = null }: WaterMapProps) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const [rotation, setRotation] = useState<Mat3>(() => {
    const [lat, lon] = bestViewCentre(map);
    return rotationForCenter((lat * Math.PI) / 180, (lon * Math.PI) / 180);
  });
  const [picked, setPicked] = useState<Feature | null>(null);
  const [displaySize, setDisplaySize] = useState(SIZE);
  const frameRef = useRef<HTMLDivElement>(null);
  const sectionRef = useRef<HTMLElement>(null);
  // Where the table selects, the table's reservoir decides what is shown, unless the student picked a feature of that kind.
  // A feature picked earlier is forgotten when the table moves to another reservoir, so coming back to a row lights its whole reservoir again.
  useEffect(() => { if (onSelect) setPicked((current) => (current && reservoirOf(current) !== selected ? null : current)); }, [selected, onSelect]);
  const own = onSelect ? picked && reservoirOf(picked) === selected : true;
  const active = onSelect ? (own ? picked : defaultFeature(map, selected)) : picked;
  // The table's row, not a feature the student picked, is what is selected: the whole reservoir is lit (every lake, every river).
  const whole = !!onSelect && !own && active !== null;

  const redraw = (view: Mat3) => draw(canvasRef.current, map, run, view, active, whole, flow);
  useEffect(() => { redraw(rotation); }); // every render: the selection, the stop and the turn all change the picture

  // The picture is as wide as the section it sits in (up to its own size), measured on the section and not on the
  // shrink-to-fit frame, so it grows back when the window widens and the pick maths always knows the drawn size.
  useEffect(() => {
    const section = sectionRef.current;
    const fit = () => setDisplaySize(Math.max(160, Math.min(SIZE, section?.clientWidth || SIZE)));
    fit();
    if (typeof ResizeObserver === "undefined" || !section) {
      window.addEventListener("resize", fit);
      return () => window.removeEventListener("resize", fit);
    }
    const watcher = new ResizeObserver(fit);
    watcher.observe(section);
    return () => watcher.disconnect();
  }, []);

  const choose = (feature: Feature | null) => {
    setPicked(feature);
    if (feature && onSelect) onSelect(reservoirOf(feature));
  };

  useRotationDrag({
    elementRef: canvasRef, width: SIZE, height: SIZE, displayWidth: displaySize, displayHeight: displaySize, projection: "globe", rotation,
    onFrame: redraw, onRotationCommitted: setRotation, longPressMs: 0,
    onClick: (x, y) => {
      const latLon = trueLatLonDegAt("globe", rotation, SIZE, SIZE, x, y);
      if (latLon) choose(pickFeature(map, latLon[0], latLon[1]));
    },
  });

  const onKey = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key === "ArrowRight" || event.key === "ArrowDown") choose(stepFeature(map, active, false));
    else if (event.key === "ArrowLeft" || event.key === "ArrowUp") choose(stepFeature(map, active, true));
    else if (event.key === "Enter" && active) choose(active);
    else return;
    event.preventDefault();
  };

  const summary = t("water.map.summary", { ocean: million(map.oceanAreaKm2), lakes: map.lakes.length, rivers: map.rivers.length, ice: million(map.ice.areaKm2) });
  return (
    <section ref={sectionRef} className="lesson-planet" aria-label={t("water.map.label")}>
      <div ref={frameRef} className="lesson-planet-frame" tabIndex={0} role="group" aria-label={`${t("water.map.label")}. ${summary}`} aria-describedby="water-map-help" onKeyDown={onKey}>
        <canvas ref={canvasRef} width={SIZE} height={SIZE} style={{ width: displaySize, height: displaySize }} aria-hidden="true" />
      </div>
      <p id="water-map-help" className="lesson-note">{t("water.map.help")}</p>
      <div className="lesson-planet-kinds" role="group" aria-label={t("water.map.kinds")}>
        {KINDS.map(({ id, swatch }) => {
          const first = defaultFeature(map, id);
          const current = active !== null && reservoirOf(active) === id;
          return (
            <button key={id} type="button" className="lesson-btn" data-variant="quiet" aria-pressed={current} disabled={first === null}
              aria-label={t("water.map.showKind", { kind: t(MAP_KIND_TEXT[id]) })} onClick={() => choose(first)}>
              <span className="lesson-planet-swatch" style={{ background: swatch }} aria-hidden="true" /> {t(MAP_KIND_TEXT[id])}
            </button>
          );
        })}
        <span className="lesson-planet-land"><span className="lesson-planet-swatch" style={{ background: `rgb(${LAND_RGB.join(",")})` }} aria-hidden="true" /> {t(MAP_KIND_TEXT.land)}</span>
      </div>
      <p className="lesson-planet-info" role="status" aria-live="polite"><Info map={map} run={run} feature={active} whole={whole} /></p>
      {flow !== null && <p className="lesson-note">{t("water.map.arrows")}</p>}
      <p className="lesson-note">{t("water.map.note")}</p>
    </section>
  );
}
