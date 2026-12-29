import { useEffect, useMemo, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";
import { rotationForCenter, wrapPanLatLon } from "../../rotation";
import { trueLatLonDegAt } from "../../screenProjector";
import { formatNumber, t } from "../i18n";
import { classAt, classGrid, OUTSIDE, type GlobeRaster } from "../water/mapModel";
import { WorldLabel } from "./WorldLabel";
import { at, decodeGlobe, worlds, type Pair, type World } from "./iceSeaModel";

type Centre = [number, number];
const degree = Math.PI / 180;
const size = 320;
const views = [
  { key: "iceSea.map.greenland", lat: 74.75, lon: -47.75 },
  { key: "iceSea.map.antarctica", lat: -79.75, lon: 31.75 },
  { key: "iceSea.map.equator", lat: 0, lon: 15 },
] as const;

// The five surfaces and two optional highlights returned by decodeGlobe.
const surfaces = [
  ["iceSea.map.ocean", [28, 76, 131]],
  ["iceSea.map.land", [133, 152, 100]],
  ["iceSea.map.ice", [244, 248, 255]],
  ["iceSea.map.lake", [70, 201, 207]],
  ["iceSea.map.river", [150, 221, 255]],
  ["iceSea.map.gain", [123, 90, 209]],
  ["iceSea.map.loss", [250, 145, 45]],
] as const;

function draw(canvas: HTMLCanvasElement, map: GlobeRaster, [lat, lon]: Centre) {
  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  const codes = classGrid(map, size, "globe", rotationForCenter(lat, lon));
  const image = ctx.createImageData(size, size);
  for (let i = 0; i < codes.length; i++) {
    const code = codes[i];
    if (code === OUTSIDE) continue;
    const rgb = surfaces[code][1];
    const x = ((i % size) + 0.5) * 2 / size - 1;
    const y = (Math.floor(i / size) + 0.5) * 2 / size - 1;
    const light = 0.78 + 0.24 * Math.sqrt(Math.max(0, 1 - x * x - y * y)) - 0.08 * (x + y);
    for (let c = 0; c < 3; c++) image.data[i * 4 + c] = rgb[c] * light;
    image.data[i * 4 + 3] = 255;
  }
  ctx.putImageData(image, 0, 0);
}

interface GlobeView {
  highlight: boolean;
  centre: Centre;
  turn: (next: Centre) => void;
}

function Globe({ encoded, year, id, centre, turn, highlight }: GlobeView & { encoded: string; year: number; id?: World }) {
  const ref = useRef<HTMLCanvasElement>(null);
  const drag = useRef<{ pointer: number; x: number; y: number; origin: Centre; moved: boolean } | null>(null);
  const map = useMemo(() => decodeGlobe(encoded, year, highlight), [encoded, year, highlight]);
  useEffect(() => {
    const frame = requestAnimationFrame(() => { if (ref.current) draw(ref.current, map, centre); });
    return () => cancelAnimationFrame(frame);
  }, [map, centre]);

  function start(event: PointerEvent<HTMLCanvasElement>) {
    if (!event.isPrimary || event.button !== 0) return;
    event.currentTarget.setPointerCapture(event.pointerId);
    drag.current = { pointer: event.pointerId, x: event.clientX, y: event.clientY, origin: centre, moved: false };
  }

  function move(event: PointerEvent<HTMLCanvasElement>) {
    const press = drag.current;
    if (!press || press.pointer !== event.pointerId) return;
    const dx = event.clientX - press.x, dy = event.clientY - press.y;
    if (!press.moved && Math.hypot(dx, dy) < 4) return;
    press.moved = true;
    const scale = Math.PI / event.currentTarget.clientWidth;
    turn(wrapPanLatLon(press.origin[0] + dy * scale, press.origin[1] - dx * scale));
  }

  function select(event: PointerEvent<HTMLCanvasElement>) {
    const press = drag.current;
    if (!press || press.pointer !== event.pointerId) return;
    drag.current = null;
    if (press.moved) return;
    const box = event.currentTarget.getBoundingClientRect();
    const point = trueLatLonDegAt("globe", rotationForCenter(...centre), box.width, box.height,
      event.clientX - box.left, event.clientY - box.top);
    if (point) turn([point[0] * degree, point[1] * degree]);
  }

  function key(event: KeyboardEvent) {
    const dx = Number(event.key === "ArrowRight") - Number(event.key === "ArrowLeft");
    const dy = Number(event.key === "ArrowUp") - Number(event.key === "ArrowDown");
    if (!dx && !dy) return;
    event.preventDefault();
    // Repeated key presses should stop at the pole instead of bouncing across it.
    const lat = Math.max(-Math.PI / 2, Math.min(Math.PI / 2, centre[0] + dy * 10 * degree));
    turn(wrapPanLatLon(lat, centre[1] + dx * 10 * degree));
  }

  const surface = classAt(map, centre[0] / degree, centre[1] / degree);
  const label = id ? t("iceSea.map.world", { ppm: t(id === "400" ? "iceSea.reference" : "iceSea.double"),
    year: formatNumber(year) }) : t("iceSea.map.origin");
  return (
    <figure>
      {id && <WorldLabel id={id} />}
      <div className="ice-sphere">
        <canvas width={size} height={size} ref={ref} tabIndex={0} role="img" aria-label={label}
          onPointerDown={start} onPointerMove={move} onPointerUp={select}
          onLostPointerCapture={() => { drag.current = null; }} onKeyDown={key} />
      </div>
      <figcaption aria-live="polite">{t("iceSea.map.centre", { surface: t(surfaces[surface][0]) })}</figcaption>
    </figure>
  );
}

interface Props {
  pair: Pair;
  year: number;
  opening?: boolean;
  focus?: World;
}

export function Globes({ pair, year, opening, focus }: Props) {
  const [centre, turn] = useState<Centre>([views[0].lat * degree, views[0].lon * degree]);
  const [highlight, setHighlight] = useState(true);
  const showChanges = !opening && highlight;
  const ids = opening ? ["400" as const] : focus ? [focus] : worlds;
  return (
    <div className="ice-atlas">
      <div className="ice-views">
        {views.map(({ key, lat, lon }) => (
          <button key={key} type="button" onClick={() => turn([lat * degree, lon * degree])}>{t(key)}</button>
        ))}
        {!opening && <label>
          <input type="checkbox" checked={highlight} onChange={(event) => setHighlight(event.target.checked)} />
          {t("iceSea.map.highlight")}
        </label>}
      </div>
      <div className="ice-globes">
        {ids.map((id) => <Globe key={id} id={opening ? undefined : id} year={year}
          encoded={at(pair.runs[id], year).map} centre={centre} turn={turn} highlight={showChanges} />)}
      </div>
      <div className="ice-legend">
        {surfaces.slice(0, showChanges ? 7 : 5).map(([key, rgb]) => (
          <span key={key}><i style={{ backgroundColor: `rgb(${rgb.join(",")})` }} />{t(key)}</span>
        ))}
      </div>
      {!opening && <div className="lesson-note">{showChanges ? t("iceSea.map.key", {
        amount: t("iceSea.levelUnit", { n: formatNumber(pair.map_change_m) }),
      }) : t("iceSea.map.surface")}</div>}
      <div className="lesson-note">{t(ids.length === 2 ? "iceSea.map.linked" : "iceSea.map.how")}</div>
    </div>
  );
}
