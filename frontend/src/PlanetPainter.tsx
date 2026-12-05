import { useCallback, useEffect, useRef, useState } from "react";
import {
  EMPTY_HISTORY,
  PAINT_COLORS,
  PAINT_HEIGHT,
  PAINT_WIDTH,
  drawAction,
  drawStroke,
  landShare,
  pushAction,
  redo,
  undo,
  type PaintHistory,
  type PaintPoint,
  type PaintTool,
} from "./paintCanvas";

// The full-screen "Paint a planet" editor opened from the Generate World dialog's
// "Human-made" tab (#1161). Land is painted green over blue water with a round brush wide
// enough to fill a continent; the water brush paints the sea back. The canvas is the
// backend's own paint grid (painted_world.py), so the generated world's land is exactly
// what's painted here. Every stroke is kept, so undo replays the rest over the starting
// image.

const TOOL_CHOICES: { value: PaintTool; label: string; hint: string }[] = [
  { value: "land", label: "🌿 Land", hint: "Paint land (L)" },
  { value: "water", label: "🌊 Water", hint: "Paint water over land (W)" },
  { value: "mountain", label: "⛰️ Mountains", hint: "Paint land with mountains (M)" },
];
const TOOL_KEYS: Record<string, PaintTool> = { l: "land", w: "water", m: "mountain" };

const MIN_BRUSH = 4;
const MAX_BRUSH = 200;
const DEFAULT_BRUSH = 48;
const GRATICULE_COLOR = "rgba(255, 255, 255, 0.18)";

interface Props {
  // The map being edited, as a data URL (a previous painting, or an imported image);
  // null starts from an all-water planet.
  initialImageDataUrl?: string | null;
  // Called with the finished painting as a PNG data URL.
  onDone: (dataUrl: string) => void;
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

function loadImage(dataUrl: string): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.onload = () => resolve(img);
    img.onerror = () => reject(new Error("could not load the image"));
    img.src = dataUrl;
  });
}

// The painting canvas, its base image and undo history: everything but the toolbar.
function usePaintCanvas(initialImageDataUrl: string | null | undefined) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const baseRef = useRef<HTMLImageElement | null>(null);
  const [history, setHistory] = useState<PaintHistory>(EMPTY_HISTORY);
  const [land, setLand] = useState(0);
  const [ready, setReady] = useState(!initialImageDataUrl);

  const redraw = useCallback((h: PaintHistory) => {
    const ctx = canvasRef.current?.getContext("2d");
    if (!ctx) return;
    ctx.fillStyle = PAINT_COLORS.water;
    ctx.fillRect(0, 0, PAINT_WIDTH, PAINT_HEIGHT);
    if (baseRef.current) ctx.drawImage(baseRef.current, 0, 0, PAINT_WIDTH, PAINT_HEIGHT);
    for (const action of h.done) drawAction(ctx, action);
    setLand(landShare(ctx.getImageData(0, 0, PAINT_WIDTH, PAINT_HEIGHT).data, PAINT_WIDTH, PAINT_HEIGHT));
  }, []);

  useEffect(() => {
    if (!initialImageDataUrl) {
      redraw(EMPTY_HISTORY);
      return;
    }
    let cancelled = false;
    loadImage(initialImageDataUrl)
      .then((img) => {
        if (cancelled) return;
        baseRef.current = img;
        redraw(EMPTY_HISTORY);
      })
      .catch(() => redraw(EMPTY_HISTORY))
      .finally(() => !cancelled && setReady(true));
    return () => {
      cancelled = true;
    };
  }, [initialImageDataUrl, redraw]);

  const apply = useCallback(
    (next: PaintHistory) => {
      setHistory(next);
      redraw(next);
    },
    [redraw],
  );

  const commit = useCallback(
    (action: Parameters<typeof pushAction>[1]) => {
      setHistory((h) => pushAction(h, action));
      const ctx = canvasRef.current?.getContext("2d");
      if (ctx) setLand(landShare(ctx.getImageData(0, 0, PAINT_WIDTH, PAINT_HEIGHT).data, PAINT_WIDTH, PAINT_HEIGHT));
    },
    [],
  );

  return { canvasRef, history, land, ready, apply, commit };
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

export default function PlanetPainter({ initialImageDataUrl, onDone, onCancel }: Props) {
  const { canvasRef, history, land, ready, apply, commit } = usePaintCanvas(initialImageDataUrl);
  const overlayRef = useRef<HTMLCanvasElement>(null);
  const strokeRef = useRef<PaintPoint[] | null>(null);
  const [tool, setTool] = useState<PaintTool>("land");
  const [brush, setBrush] = useState(DEFAULT_BRUSH);
  const [cursor, setCursor] = useState<{ x: number; y: number; scale: number } | null>(null);

  useEffect(() => drawGraticule(overlayRef.current), []);

  const handleUndo = useCallback(() => apply(undo(history)), [apply, history]);
  const handleRedo = useCallback(() => apply(redo(history)), [apply, history]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const mod = e.metaKey || e.ctrlKey;
      const key = e.key.toLowerCase();
      if (mod && key === "z") {
        e.preventDefault();
        if (e.shiftKey) handleRedo();
        else handleUndo();
      } else if (mod && key === "y") {
        e.preventDefault();
        handleRedo();
      } else if (!mod && key === "[") {
        setBrush((b) => Math.max(MIN_BRUSH, Math.round(b / 1.25)));
      } else if (!mod && key === "]") {
        setBrush((b) => Math.min(MAX_BRUSH, Math.round(b * 1.25)));
      } else if (!mod && TOOL_KEYS[key]) {
        setTool(TOOL_KEYS[key]);
      } else if (key === "escape") {
        onCancel();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [handleUndo, handleRedo, onCancel]);

  const canvasPoint = (e: React.PointerEvent<HTMLCanvasElement>): PaintPoint => {
    const rect = e.currentTarget.getBoundingClientRect();
    return {
      x: ((e.clientX - rect.left) / rect.width) * PAINT_WIDTH,
      y: ((e.clientY - rect.top) / rect.height) * PAINT_HEIGHT,
    };
  };

  const handlePointerDown = (e: React.PointerEvent<HTMLCanvasElement>) => {
    if (!ready) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    const point = canvasPoint(e);
    strokeRef.current = [point];
    const ctx = canvasRef.current?.getContext("2d");
    if (ctx) drawStroke(ctx, tool, brush, [point]);
  };

  const handlePointerMove = (e: React.PointerEvent<HTMLCanvasElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    setCursor({ x: e.clientX - rect.left, y: e.clientY - rect.top, scale: rect.width / PAINT_WIDTH });
    const points = strokeRef.current;
    if (!points) return;
    const point = canvasPoint(e);
    const ctx = canvasRef.current?.getContext("2d");
    // Only the newest segment is drawn live; the whole stroke is kept for undo's replay.
    if (ctx) drawStroke(ctx, tool, brush, [points[points.length - 1], point]);
    points.push(point);
  };

  const finishStroke = () => {
    const points = strokeRef.current;
    strokeRef.current = null;
    if (points) commit({ kind: "stroke", tool, size: brush, points });
  };

  const fillAll = (fillTool: PaintTool) => {
    const ctx = canvasRef.current?.getContext("2d");
    if (!ctx) return;
    const action = { kind: "fill", tool: fillTool } as const;
    drawAction(ctx, action);
    commit(action);
  };

  const handleDone = () => {
    const canvas = canvasRef.current;
    if (canvas) onDone(canvas.toDataURL("image/png"));
  };

  return (
    <div
      style={{
        position: "fixed",
        inset: 0,
        background: "rgba(0, 0, 0, 0.85)",
        zIndex: 300,
        display: "flex",
        flexDirection: "column",
        alignItems: "center",
        justifyContent: "center",
        color: "#e6e8ef",
        fontFamily: "system-ui, sans-serif",
      }}
    >
      <div style={{ width: "min(1000px, 92vw)" }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 10 }}>
          <span style={{ fontSize: 16, fontWeight: 600 }}>Paint a planet</span>
          <span style={{ fontSize: 12, opacity: 0.8 }}>Land: {(land * 100).toFixed(1)}% of the surface</span>
          <button type="button" onClick={onCancel} aria-label="Close" style={{ background: "none", border: "none", color: "#8b8fa3", cursor: "pointer", fontSize: 16 }}>
            ✕
          </button>
        </div>

        <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap", marginBottom: 10, fontSize: 12 }}>
          {TOOL_CHOICES.map((t) => (
            <ToolButton key={t.value} active={tool === t.value} label={t.label} hint={t.hint} onClick={() => setTool(t.value)} />
          ))}
          <label style={{ display: "flex", alignItems: "center", gap: 6, marginLeft: 8 }} title="Brush size ([ and ])">
            Brush
            <input type="range" min={MIN_BRUSH} max={MAX_BRUSH} value={brush} onChange={(e) => setBrush(Number(e.target.value))} style={{ width: 120 }} />
          </label>
          <span style={{ marginLeft: "auto", display: "flex", gap: 6 }}>
            <ToolButton label="↶ Undo" hint="Undo (Ctrl/⌘+Z)" onClick={handleUndo} disabled={!history.done.length} />
            <ToolButton label="↷ Redo" hint="Redo (Shift+Ctrl/⌘+Z)" onClick={handleRedo} disabled={!history.undone.length} />
            <ToolButton label="All water" hint="Flood the whole planet (undoable)" onClick={() => fillAll("water")} />
            <ToolButton label="All land" hint="Make the whole planet land (undoable)" onClick={() => fillAll("land")} />
          </span>
        </div>

        <div style={{ position: "relative", width: "100%", aspectRatio: "2 / 1", borderRadius: 6, overflow: "hidden", border: "1px solid #333" }}>
          <canvas
            ref={canvasRef}
            width={PAINT_WIDTH}
            height={PAINT_HEIGHT}
            style={{ position: "absolute", inset: 0, width: "100%", height: "100%", touchAction: "none", cursor: "none" }}
            onPointerDown={handlePointerDown}
            onPointerMove={handlePointerMove}
            onPointerUp={finishStroke}
            onPointerCancel={finishStroke}
            onPointerLeave={() => setCursor(null)}
          />
          <canvas
            ref={overlayRef}
            width={PAINT_WIDTH}
            height={PAINT_HEIGHT}
            style={{ position: "absolute", inset: 0, width: "100%", height: "100%", pointerEvents: "none" }}
          />
          {cursor && (
            <div
              style={{
                position: "absolute",
                left: cursor.x - (brush * cursor.scale) / 2,
                top: cursor.y - (brush * cursor.scale) / 2,
                width: brush * cursor.scale,
                height: brush * cursor.scale,
                borderRadius: "50%",
                border: "1px solid rgba(255, 255, 255, 0.9)",
                boxShadow: "0 0 0 1px rgba(0, 0, 0, 0.5)",
                pointerEvents: "none",
              }}
            />
          )}
        </div>

        <p style={{ fontSize: 11, opacity: 0.7, marginTop: 8, marginBottom: 0 }}>
          The generated world's land is exactly what's painted green or brown here; everything blue is
          sea. Brown paints land with mountains. Strokes wrap across the left and right edges, which are
          the same meridian. Keys: L, W, M pick a brush; [ and ] resize it; Ctrl/⌘+Z undoes.
        </p>

        <div style={{ display: "flex", gap: 8, justifyContent: "flex-end", marginTop: 14 }}>
          <button type="button" onClick={onCancel}>
            Cancel
          </button>
          <button type="button" onClick={handleDone} disabled={!ready || land === 0} title={land === 0 ? "Paint some land first" : undefined}>
            Done
          </button>
        </div>
      </div>
    </div>
  );
}
