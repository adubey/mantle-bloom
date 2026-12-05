import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { EMPTY_HISTORY, PAINT_COLORS, PAINT_HEIGHT, PAINT_WIDTH, drawAction, drawStroke, isWaterPixel, pushAction, redo, undo, type History, type PaintPoint, type PaintTool } from "./paintCanvas";
import PlateMarksOverlay from "./PlateMarksOverlay";
import {
  MAX_PLATES,
  labelPlates,
  motionMark,
  nextCrust,
  plateRequest,
  resolveSettings,
  type PaintedPlanet,
  type PlateLabels,
  type PlateMark,
  type PlateMotion,
  type PlateSettings,
} from "./plateLabels";
import { drawBoundaryStroke, loadImage, useBoundaryLayer, useLandLayer } from "./usePaintLayers";

// The full-screen "Paint a planet" wizard opened from the Generate World dialog's
// "Human-made" tab (#1161), in four steps:
// 1. Land: paint land green over blue water with a round brush wide enough to fill a
//    continent; the water brush paints the sea back, brown paints mountains. The canvas is
//    the backend's own paint grid (painted_world.py), so the generated world's land is
//    exactly what's painted.
// 2. Plates: draw plate boundaries (or start from suggested ones); the plates are the
//    regions between the lines. With none drawn, generation lays the plates out itself.
// 3. Motion: drag an arrow on a plate to set its direction and speed; the mantle is fitted
//    to the arrows (painted_world.fit_plate_motions).
// 4. Crust: click a plate to choose whether its water near land is continental shelf.
// Each step keeps its own undo history.

type Step = "land" | "plates" | "motion" | "crust";
type BoundaryTool = "pen" | "eraser";

const STEPS: { value: Step; label: string }[] = [
  { value: "land", label: "1 · Land" },
  { value: "plates", label: "2 · Plates" },
  { value: "motion", label: "3 · Motion" },
  { value: "crust", label: "4 · Crust" },
];

const TOOL_CHOICES: { value: PaintTool; label: string; hint: string }[] = [
  { value: "land", label: "🌿 Land", hint: "Paint land (L)" },
  { value: "water", label: "🌊 Water", hint: "Paint water over land (W)" },
  { value: "mountain", label: "⛰️ Mountains", hint: "Paint land with mountains (M)" },
];
const TOOL_KEYS: Record<string, PaintTool> = { l: "land", w: "water", m: "mountain" };

const BRUSH_RANGE = { land: { min: 4, max: 200, initial: 48 }, plates: { min: 2, max: 60, initial: 6 } };
const ERASER_SIZE = 30;
const GRATICULE_COLOR = "rgba(255, 255, 255, 0.18)";
// Plate tints: one hue per plate in the Plates and Motion steps.
const PLATE_HUES = [0, 210, 120, 45, 280, 170, 330, 90, 20, 240, 150, 300];
const CRUST_TINT = { continental: [217, 178, 111, 120], oceanic: [11, 29, 64, 140] };

const STEP_HELP: Record<Step, string> = {
  land:
    "The generated world's land is exactly what's painted green or brown here; everything blue is sea. Brown paints land with mountains. Strokes wrap across the left and right edges, which are the same meridian. Keys: L, W, M pick a brush; [ and ] resize it; Ctrl/⌘+Z undoes.",
  plates:
    "Draw the boundaries between plates; each region they close off is a plate (tiny ones join their neighbours). Lines wrap across the left and right edges. Start from suggested boundaries if you like, then redraw or erase them. Leave this step empty to let generation lay out the plates.",
  motion:
    "Drag from a point on a plate to set the way it moves: the arrow's length is its speed. Click a plate to make it still again. The mantle is fitted to the arrows, so plates start near the motion you set and then evolve with the forces between them; plates without an arrow follow the mantle.",
  crust:
    "Click a plate to cycle its crust: a continental plate's water within about 150 km of land is shallow continental shelf; an oceanic plate's water is ocean floor right up to the coast. Auto is continental for a plate with land on it.",
};

interface Props {
  // The planet being edited (a previous painting or an imported map); null starts from an
  // all-water planet with no plates.
  initial?: PaintedPlanet | { land: string } | null;
  // Suggested plate boundaries for a painted map, as a PNG (bare base64 in and out).
  suggestPlates?: (landBase64: string) => Promise<string>;
  onDone: (planet: PaintedPlanet) => void;
  onCancel: () => void;
}

function drawGraticule(canvas: HTMLCanvasElement | null) {
  const ctx = canvas?.getContext("2d");
  if (!ctx) return;
  ctx.clearRect(0, 0, PAINT_WIDTH, PAINT_HEIGHT);
  ctx.strokeStyle = GRATICULE_COLOR;
  ctx.lineWidth = 1;
  ctx.beginPath();
  // Every 30 degrees, on a separate overlay so the lines never reach the painted map.
  for (let lat = -60; lat <= 60; lat += 30) {
    const y = ((90 - lat) / 180) * PAINT_HEIGHT;
    ctx.moveTo(0, y);
    ctx.lineTo(PAINT_WIDTH, y);
  }
  for (let lon = -150; lon <= 150; lon += 30) {
    const x = ((lon + 180) / 360) * PAINT_WIDTH;
    ctx.moveTo(x, 0);
    ctx.lineTo(x, PAINT_HEIGHT);
  }
  ctx.stroke();
}

function hueRgb(hue: number): [number, number, number] {
  const f = (n: number) => {
    const k = (n + hue / 30) % 12;
    return Math.round(255 * (0.5 - 0.5 * Math.max(-1, Math.min(k - 3, 9 - k, 1))));
  };
  return [f(0), f(8), f(4)];
}

function plateTint(step: Step, p: number, settings: PlateSettings[], hasLand: boolean[]): number[] {
  if (step !== "crust") return [...hueRgb(PLATE_HUES[p % PLATE_HUES.length]), 70];
  const crust = settings[p]?.crust ?? "auto";
  const continental = crust === "continental" || (crust === "auto" && hasLand[p]);
  return continental ? CRUST_TINT.continental : CRUST_TINT.oceanic;
}

function drawPlateTint(canvas: HTMLCanvasElement | null, step: Step, plates: PlateLabels, settings: PlateSettings[], hasLand: boolean[]) {
  const ctx = canvas?.getContext("2d");
  if (!ctx) return;
  ctx.clearRect(0, 0, PAINT_WIDTH, PAINT_HEIGHT);
  if (step === "land" || plates.count === 0) return;
  const tints = Array.from({ length: plates.count }, (_, p) => plateTint(step, p, settings, hasLand));
  const image = ctx.createImageData(PAINT_WIDTH, PAINT_HEIGHT);
  for (let i = 0; i < plates.labels.length; i++) image.data.set(tints[plates.labels[i]], i * 4);
  ctx.putImageData(image, 0, 0);
}

// Each plate's painted land: whether any of its pixels is land.
function platesWithLand(landCanvas: HTMLCanvasElement | null, plates: PlateLabels): boolean[] {
  const has = new Array<boolean>(plates.count).fill(false);
  const rgba = landCanvas?.getContext("2d")?.getImageData(0, 0, PAINT_WIDTH, PAINT_HEIGHT).data;
  if (!rgba) return has;
  for (let i = 0; i < plates.labels.length; i++) {
    if (!has[plates.labels[i]] && !isWaterPixel(rgba[i * 4], rgba[i * 4 + 1], rgba[i * 4 + 2])) has[plates.labels[i]] = true;
  }
  return has;
}

// The plate labels as the backend's label map: a PNG whose red channel is each pixel's plate.
function encodeLabels(plates: PlateLabels): string {
  const canvas = document.createElement("canvas");
  canvas.width = PAINT_WIDTH;
  canvas.height = PAINT_HEIGHT;
  const ctx = canvas.getContext("2d")!;
  const image = ctx.createImageData(PAINT_WIDTH, PAINT_HEIGHT);
  for (let i = 0; i < plates.labels.length; i++) image.data.set([plates.labels[i], 0, 0, 255], i * 4);
  ctx.putImageData(image, 0, 0);
  return canvas.toDataURL("image/png").split(",", 2)[1] ?? "";
}

function ToolButton({ active, label, hint, onClick, disabled }: { active?: boolean; label: string; hint: string; onClick: () => void; disabled?: boolean }) {
  return (
    <button
      type="button"
      title={hint}
      onClick={onClick}
      disabled={disabled}
      style={{
        padding: "6px 10px",
        borderRadius: 6,
        border: active ? "1px solid #5b8cff" : "1px solid #333",
        background: active ? "#232a4a" : "#151a2e",
        color: "#e6e8ef",
        cursor: disabled ? "default" : "pointer",
        opacity: disabled ? 0.5 : 1,
      }}
    >
      {label}
    </button>
  );
}

function canvasPoint(e: React.PointerEvent<HTMLElement>): PaintPoint {
  const rect = e.currentTarget.getBoundingClientRect();
  return { x: ((e.clientX - rect.left) / rect.width) * PAINT_WIDTH, y: ((e.clientY - rect.top) / rect.height) * PAINT_HEIGHT };
}

// The plate marks (Motion and Crust steps) with their undo history, and the plates and
// settings read from the boundary lines.
function usePlates(initialMarks: PlateMark[], boundary: ReturnType<typeof useBoundaryLayer>, landCanvas: React.RefObject<HTMLCanvasElement | null>) {
  const [marks, setMarks] = useState<History<PlateMark>>(EMPTY_HISTORY);
  const [plates, setPlates] = useState<PlateLabels>({ labels: new Int32Array(0), count: 0, anchors: [] });
  const [hasLand, setHasLand] = useState<boolean[]>([]);
  const { lines, readLines } = boundary;
  useEffect(() => {
    const line = readLines();
    if (!line) return;
    const next = labelPlates(line, PAINT_WIDTH, PAINT_HEIGHT);
    setPlates(next);
    setHasLand(platesWithLand(landCanvas.current, next));
  }, [lines, readLines, landCanvas]);
  const allMarks = useMemo(() => [...initialMarks, ...marks.done], [initialMarks, marks]);
  const settings = useMemo(() => resolveSettings(plates, allMarks, PAINT_WIDTH, PAINT_HEIGHT), [plates, allMarks]);
  const refreshLand = useCallback(() => setHasLand(platesWithLand(landCanvas.current, plates)), [landCanvas, plates]);
  return { marks, setMarks, plates, settings, hasLand, allMarks, refreshLand };
}

type LandLayer = ReturnType<typeof useLandLayer>;
type BoundaryLayer = ReturnType<typeof useBoundaryLayer>;
type Marks = ReturnType<typeof usePlates>;

interface Tools {
  step: Step;
  tool: PaintTool;
  brush: number;
  boundaryTool: BoundaryTool;
  penSize: number;
}

function brushSizeFor(t: Tools): number {
  if (t.step === "land") return t.brush;
  return t.boundaryTool === "eraser" ? ERASER_SIZE : t.penSize;
}

function plateAt(plates: PlateLabels, point: PaintPoint): number {
  const row = Math.min(PAINT_HEIGHT - 1, Math.max(0, Math.floor(point.y)));
  return plates.labels[row * PAINT_WIDTH + (((Math.floor(point.x) % PAINT_WIDTH) + PAINT_WIDTH) % PAINT_WIDTH)];
}

// Pointer input on the map for whichever step is open: brush strokes (Land, Plates), an arrow
// drag (Motion) or a click (Crust).
function usePainterPointer(t: Tools, ready: boolean, landLayer: LandLayer, boundary: BoundaryLayer, marks: Marks) {
  const strokeRef = useRef<PaintPoint[] | null>(null);
  const [dragArrow, setDragArrow] = useState<PlateMotion | null>(null);
  const [cursor, setCursor] = useState<{ x: number; y: number; scale: number } | null>(null);
  const size = brushSizeFor(t);
  const { plates, settings, setMarks } = marks;

  const drawLive = (points: PaintPoint[]) => {
    const layer = t.step === "land" ? landLayer : boundary;
    const ctx = layer.canvasRef.current?.getContext("2d");
    if (!ctx) return;
    if (t.step === "land") drawStroke(ctx, PAINT_COLORS[t.tool], size, points);
    else drawBoundaryStroke(ctx, t.boundaryTool === "eraser", size, points);
  };

  const onPointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!ready) return;
    const point = canvasPoint(e);
    if (t.step === "crust") {
      if (plates.count > 0) setMarks((h) => pushAction(h, { kind: "crust", x: point.x, y: point.y, crust: nextCrust(settings[plateAt(plates, point)]?.crust ?? "auto") }));
      return;
    }
    if (t.step === "motion" && plates.count === 0) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    strokeRef.current = [point];
    if (t.step === "motion") setDragArrow({ x: point.x, y: point.y, east: 0, north: 0 });
    else drawLive([point]);
  };

  const onPointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    setCursor({ x: e.clientX - rect.left, y: e.clientY - rect.top, scale: rect.width / PAINT_WIDTH });
    const points = strokeRef.current;
    if (!points) return;
    const point = canvasPoint(e);
    if (t.step === "motion") {
      const mark = motionMark(points[0].x, points[0].y, point.x, point.y);
      setDragArrow(mark.kind === "motion" ? { x: mark.x, y: mark.y, east: mark.east, north: mark.north } : { x: points[0].x, y: points[0].y, east: 0, north: 0 });
      return;
    }
    // Only the newest segment is drawn live; the whole stroke is kept for undo's replay.
    drawLive([points[points.length - 1], point]);
    points.push(point);
  };

  const onPointerUp = (e: React.PointerEvent<HTMLDivElement>) => {
    const points = strokeRef.current;
    strokeRef.current = null;
    if (!points) return;
    if (t.step === "motion") {
      setDragArrow(null);
      const end = canvasPoint(e);
      setMarks((h) => pushAction(h, motionMark(points[0].x, points[0].y, end.x, end.y)));
    } else if (t.step === "land") {
      landLayer.commit({ kind: "stroke", tool: t.tool, size, points });
    } else {
      boundary.commit({ kind: "stroke", erase: t.boundaryTool === "eraser", size, points });
    }
  };

  return { dragArrow, cursor, size, handlers: { onPointerDown, onPointerMove, onPointerUp, onPointerCancel: onPointerUp, onPointerLeave: () => setCursor(null) } };
}

interface ToolbarProps {
  t: Tools;
  setTool: (tool: PaintTool) => void;
  setBrush: (size: number) => void;
  setBoundaryTool: (tool: BoundaryTool) => void;
  setPenSize: (size: number) => void;
  undoable: History<unknown>;
  onUndo: () => void;
  onRedo: () => void;
  onFill: (tool: PaintTool) => void;
  onSuggest?: () => void;
  suggesting: boolean;
  onClearBoundaries: () => void;
  onClearArrows: () => void;
  moving: number;
}

function LandTools({ t, setTool, setBrush, onFill }: ToolbarProps) {
  return (
    <>
      {TOOL_CHOICES.map((c) => (
        <ToolButton key={c.value} active={t.tool === c.value} label={c.label} hint={c.hint} onClick={() => setTool(c.value)} />
      ))}
      <label style={{ display: "flex", alignItems: "center", gap: 6, marginLeft: 8 }} title="Brush size ([ and ])">
        Brush
        <input type="range" min={BRUSH_RANGE.land.min} max={BRUSH_RANGE.land.max} value={t.brush} onChange={(e) => setBrush(Number(e.target.value))} style={{ width: 120 }} />
      </label>
      <ToolButton label="All water" hint="Flood the whole planet (undoable)" onClick={() => onFill("water")} />
      <ToolButton label="All land" hint="Make the whole planet land (undoable)" onClick={() => onFill("land")} />
    </>
  );
}

function PlateTools({ t, setBoundaryTool, setPenSize, onSuggest, suggesting, onClearBoundaries }: ToolbarProps) {
  return (
    <>
      <ToolButton active={t.boundaryTool === "pen"} label="✏️ Boundary" hint="Draw a plate boundary" onClick={() => setBoundaryTool("pen")} />
      <ToolButton active={t.boundaryTool === "eraser"} label="🧽 Erase" hint="Erase boundary lines" onClick={() => setBoundaryTool("eraser")} />
      <label style={{ display: "flex", alignItems: "center", gap: 6, marginLeft: 8 }} title="Line width ([ and ])">
        Line
        <input type="range" min={BRUSH_RANGE.plates.min} max={BRUSH_RANGE.plates.max} value={t.penSize} onChange={(e) => setPenSize(Number(e.target.value))} style={{ width: 90 }} />
      </label>
      {onSuggest && <ToolButton label={suggesting ? "Suggesting…" : "Suggest plates"} hint="Replace the lines with the plates generation would lay out (undoable)" onClick={onSuggest} disabled={suggesting} />}
      <ToolButton label="Clear" hint="Remove every boundary (undoable)" onClick={onClearBoundaries} />
    </>
  );
}

function Toolbar(props: ToolbarProps) {
  const { t, undoable, onUndo, onRedo, onClearArrows, moving } = props;
  return (
    <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap", marginBottom: 10, fontSize: 12, minHeight: 32 }}>
      {t.step === "land" && <LandTools {...props} />}
      {t.step === "plates" && <PlateTools {...props} />}
      {t.step === "motion" && <ToolButton label="Clear arrows" hint="Make every plate follow the mantle (undoable)" onClick={onClearArrows} disabled={!moving} />}
      <span style={{ marginLeft: "auto", display: "flex", gap: 6 }}>
        <ToolButton label="↶ Undo" hint="Undo (Ctrl/⌘+Z)" onClick={onUndo} disabled={!undoable.done.length} />
        <ToolButton label="↷ Redo" hint="Redo (Shift+Ctrl/⌘+Z)" onClick={onRedo} disabled={!undoable.undone.length} />
      </span>
    </div>
  );
}

function Header({ step, setStep, land, plateCount, moving, onCancel }: { step: Step; setStep: (s: Step) => void; land: number; plateCount: number; moving: number; onCancel: () => void }) {
  const plateText = plateCount >= 2 ? `${plateCount} plates${moving ? `, ${moving} moving` : ""}` : "plates automatic";
  return (
    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 10, gap: 12 }}>
      <span style={{ fontSize: 16, fontWeight: 600 }}>Paint a planet</span>
      <span style={{ display: "flex", gap: 4 }}>
        {STEPS.map((s) => (
          <ToolButton key={s.value} active={step === s.value} label={s.label} hint={`Go to step ${s.label}`} onClick={() => setStep(s.value)} />
        ))}
      </span>
      <span style={{ fontSize: 12, opacity: 0.8 }}>
        Land {(land * 100).toFixed(1)}% · {plateText}
      </span>
      <button type="button" onClick={onCancel} aria-label="Close" style={{ background: "none", border: "none", color: "#8b8fa3", cursor: "pointer", fontSize: 16 }}>
        ✕
      </button>
    </div>
  );
}

function Footer({ step, setStep, onCancel, onDone, blocked, blockedHint }: { step: Step; setStep: (s: Step) => void; onCancel: () => void; onDone: () => void; blocked: boolean; blockedHint?: string }) {
  const index = STEPS.findIndex((s) => s.value === step);
  return (
    <div style={{ display: "flex", gap: 8, justifyContent: "flex-end", marginTop: 14 }}>
      <button type="button" onClick={onCancel}>
        Cancel
      </button>
      {index > 0 && (
        <button type="button" onClick={() => setStep(STEPS[index - 1].value)}>
          Back
        </button>
      )}
      {index < STEPS.length - 1 && (
        <button type="button" onClick={() => setStep(STEPS[index + 1].value)}>
          Next
        </button>
      )}
      <button type="button" onClick={onDone} disabled={blocked} title={blockedHint}>
        Done
      </button>
    </div>
  );
}

interface MapProps {
  step: Step;
  layers: React.RefObject<HTMLCanvasElement | null>[];
  boundaryRef: React.RefObject<HTMLCanvasElement | null>;
  pointer: ReturnType<typeof usePainterPointer>;
  marks: Marks;
}

function PainterMap({ step, layers, boundaryRef, pointer, marks }: MapProps) {
  const { cursor, size, dragArrow, handlers } = pointer;
  const brush = (step === "land" || step === "plates") && cursor;
  const markStep = step === "motion" || step === "crust" ? step : null;
  return (
    <div style={{ position: "relative", width: "100%", aspectRatio: "2 / 1", borderRadius: 6, overflow: "hidden", border: "1px solid #333", touchAction: "none", cursor: brush ? "none" : "crosshair" }} {...handlers}>
      {layers.map((ref, i) => (
        <canvas key={i} ref={ref} width={PAINT_WIDTH} height={PAINT_HEIGHT} style={{ position: "absolute", inset: 0, width: "100%", height: "100%", pointerEvents: "none", opacity: ref === boundaryRef && step === "land" ? 0.35 : 1 }} />
      ))}
      {markStep && marks.plates.count > 0 && <PlateMarksOverlay step={markStep} plates={marks.plates} settings={marks.settings} dragArrow={dragArrow} hasLand={marks.hasLand} />}
      {markStep && marks.plates.count === 0 && (
        <div style={{ position: "absolute", inset: 0, display: "flex", alignItems: "center", justifyContent: "center", pointerEvents: "none", fontSize: 14, textShadow: "0 0 4px #000", padding: 24, textAlign: "center" }}>
          Draw plate boundaries in step 2 first: without them, generation lays out the plates and the mantle itself.
        </div>
      )}
      {brush && (
        <div
          style={{
            position: "absolute",
            left: cursor.x - (size * cursor.scale) / 2,
            top: cursor.y - (size * cursor.scale) / 2,
            width: size * cursor.scale,
            height: size * cursor.scale,
            borderRadius: "50%",
            border: "1px solid rgba(255, 255, 255, 0.9)",
            boxShadow: "0 0 0 1px rgba(0, 0, 0, 0.5)",
            pointerEvents: "none",
          }}
        />
      )}
    </div>
  );
}

// Undo, redo and keyboard shortcuts for the open step's own history.
function usePainterKeys(t: Tools, landLayer: LandLayer, boundary: BoundaryLayer, setMarks: Marks["setMarks"], setters: { setTool: (tool: PaintTool) => void; setBrush: React.Dispatch<React.SetStateAction<number>>; setPenSize: React.Dispatch<React.SetStateAction<number>> }, onCancel: () => void) {
  const { step } = t;
  const handleUndo = useCallback(() => {
    if (step === "land") landLayer.apply(undo(landLayer.history));
    else if (step === "plates") boundary.apply(undo(boundary.history));
    else setMarks((h) => undo(h));
  }, [step, landLayer, boundary, setMarks]);
  const handleRedo = useCallback(() => {
    if (step === "land") landLayer.apply(redo(landLayer.history));
    else if (step === "plates") boundary.apply(redo(boundary.history));
    else setMarks((h) => redo(h));
  }, [step, landLayer, boundary, setMarks]);
  const { setTool, setBrush, setPenSize } = setters;

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const mod = e.metaKey || e.ctrlKey;
      const key = e.key.toLowerCase();
      if (mod && (key === "z" || key === "y")) {
        e.preventDefault();
        if (key === "y" || e.shiftKey) handleRedo();
        else handleUndo();
      } else if (!mod && (key === "[" || key === "]")) {
        const grow = key === "]" ? 1.25 : 1 / 1.25;
        const range = step === "land" ? BRUSH_RANGE.land : BRUSH_RANGE.plates;
        const resize = (b: number) => Math.min(range.max, Math.max(range.min, Math.round(b * grow)));
        (step === "land" ? setBrush : setPenSize)(resize);
      } else if (!mod && step === "land" && TOOL_KEYS[key]) {
        setTool(TOOL_KEYS[key]);
      } else if (key === "escape") {
        onCancel();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [handleUndo, handleRedo, onCancel, step, setTool, setBrush, setPenSize]);
  return { handleUndo, handleRedo };
}

// The planet as the painter hands it back (see PaintedPlanet).
function finishedPlanet(landLayer: LandLayer, boundary: BoundaryLayer, marks: Marks): PaintedPlanet | null {
  const land = landLayer.canvasRef.current?.toDataURL("image/png");
  const lines = boundary.readLines();
  if (!land || !lines) return null;
  const { plates, settings } = marks;
  return {
    land,
    boundaries: lines.some((v) => v) ? (boundary.canvasRef.current?.toDataURL("image/png") ?? null) : null,
    marks: marks.allMarks,
    plates: plates.count >= 2 ? { labelsBase64: encodeLabels(plates), settings: plateRequest(settings, PAINT_WIDTH, PAINT_HEIGHT) } : null,
  };
}

export default function PlanetPainter({ initial, suggestPlates, onDone, onCancel }: Props) {
  const planet = initial && "marks" in initial ? initial : null;
  const landLayer = useLandLayer(initial?.land);
  const boundary = useBoundaryLayer(planet?.boundaries);
  const initialMarks = useMemo(() => planet?.marks ?? [], [planet]);
  const marks = usePlates(initialMarks, boundary, landLayer.canvasRef);
  const graticuleRef = useRef<HTMLCanvasElement>(null);
  const tintRef = useRef<HTMLCanvasElement>(null);
  const [step, setStep] = useState<Step>("land");
  const [tool, setTool] = useState<PaintTool>("land");
  const [brush, setBrush] = useState(BRUSH_RANGE.land.initial);
  const [boundaryTool, setBoundaryTool] = useState<BoundaryTool>("pen");
  const [penSize, setPenSize] = useState(BRUSH_RANGE.plates.initial);
  const [suggesting, setSuggesting] = useState(false);
  const [suggestError, setSuggestError] = useState<string | null>(null);
  const t: Tools = { step, tool, brush, boundaryTool, penSize };
  const { plates, settings, hasLand, setMarks, refreshLand } = marks;

  useEffect(() => drawGraticule(graticuleRef.current), []);
  useEffect(() => drawPlateTint(tintRef.current, step, plates, settings, hasLand), [step, plates, settings, hasLand]);
  // Painted land decides "auto" crust: read it again on leaving the Land step.
  useEffect(() => {
    if (step !== "land") refreshLand();
  }, [step, refreshLand]);

  const ready = landLayer.ready && boundary.ready;
  const pointer = usePainterPointer(t, ready, landLayer, boundary, marks);
  const { handleUndo, handleRedo } = usePainterKeys(t, landLayer, boundary, setMarks, { setTool, setBrush, setPenSize }, onCancel);

  const fillAll = (fillTool: PaintTool) => {
    const ctx = landLayer.canvasRef.current?.getContext("2d");
    if (!ctx) return;
    const action = { kind: "fill", tool: fillTool } as const;
    drawAction(ctx, action);
    landLayer.commit(action);
  };
  const setBoundaryLayer = (image: HTMLImageElement | null) => boundary.apply(pushAction(boundary.history, { kind: "layer", image }));
  const handleSuggest = async () => {
    const land = landLayer.canvasRef.current?.toDataURL("image/png").split(",", 2)[1];
    if (!suggestPlates || !land) return;
    setSuggesting(true);
    setSuggestError(null);
    try {
      setBoundaryLayer(await loadImage(`data:image/png;base64,${await suggestPlates(land)}`));
    } catch (err) {
      setSuggestError(err instanceof Error ? err.message : String(err));
    } finally {
      setSuggesting(false);
    }
  };
  const handleDone = () => {
    const finished = finishedPlanet(landLayer, boundary, marks);
    if (finished) onDone(finished);
  };

  const undoable: History<unknown> = step === "land" ? landLayer.history : step === "plates" ? boundary.history : marks.marks;
  const tooMany = plates.count > MAX_PLATES;
  const moving = settings.filter((s) => s.motion).length;

  return (
    <div style={{ position: "fixed", inset: 0, background: "rgba(0, 0, 0, 0.85)", zIndex: 300, display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center", color: "#e6e8ef", fontFamily: "system-ui, sans-serif" }}>
      <div style={{ width: "min(1000px, 92vw)" }}>
        <Header step={step} setStep={setStep} land={landLayer.land} plateCount={plates.count} moving={moving} onCancel={onCancel} />
        <Toolbar
          t={t}
          setTool={setTool}
          setBrush={setBrush}
          setBoundaryTool={setBoundaryTool}
          setPenSize={setPenSize}
          undoable={undoable}
          onUndo={handleUndo}
          onRedo={handleRedo}
          onFill={fillAll}
          onSuggest={suggestPlates && ready ? handleSuggest : undefined}
          suggesting={suggesting}
          onClearBoundaries={() => setBoundaryLayer(null)}
          onClearArrows={() => setMarks((h) => pushAction(h, { kind: "clearMotions" }))}
          moving={moving}
        />
        <PainterMap step={step} layers={[landLayer.canvasRef, tintRef, boundary.canvasRef, graticuleRef]} boundaryRef={boundary.canvasRef} pointer={pointer} marks={marks} />
        <p style={{ fontSize: 11, opacity: 0.7, marginTop: 8, marginBottom: 0 }}>{STEP_HELP[step]}</p>
        {step === "plates" && suggestError && <p style={{ fontSize: 11, color: "#ff8080", margin: "4px 0 0" }}>Couldn't suggest plates: {suggestError}</p>}
        {tooMany && (
          <p style={{ fontSize: 11, color: "#ff8080", margin: "4px 0 0" }}>
            {plates.count} plates is more than {MAX_PLATES}: erase some boundaries.
          </p>
        )}
        <Footer step={step} setStep={setStep} onCancel={onCancel} onDone={handleDone} blocked={!ready || landLayer.land === 0 || tooMany} blockedHint={landLayer.land === 0 ? "Paint some land first" : undefined} />
      </div>
    </div>
  );
}
