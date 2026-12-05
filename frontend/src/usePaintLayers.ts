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
  type History,
  type PaintAction,
  type PaintPoint,
} from "./paintCanvas";

// The painter's two bitmap layers (#1161): the painted land and the plate boundary lines.
// Each starts from an optional image and keeps every edit, so undo replays the rest.

export const BOUNDARY_COLOR = "#ffffff";

// A boundary edit: a pen or eraser stroke, or the whole layer replaced (by suggested
// boundaries, or emptied when `image` is null).
export type BoundaryAction =
  | { kind: "stroke"; erase: boolean; size: number; points: PaintPoint[] }
  | { kind: "layer"; image: HTMLImageElement | null };

export function loadImage(dataUrl: string): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.onload = () => resolve(img);
    img.onerror = () => reject(new Error("could not load the image"));
    img.src = dataUrl;
  });
}

export function drawBoundaryStroke(ctx: CanvasRenderingContext2D, erase: boolean, size: number, points: PaintPoint[]): void {
  ctx.save();
  ctx.globalCompositeOperation = erase ? "destination-out" : "source-over";
  drawStroke(ctx, BOUNDARY_COLOR, size, points);
  ctx.restore();
}

function drawBoundaryAction(ctx: CanvasRenderingContext2D, action: BoundaryAction): void {
  if (action.kind === "stroke") {
    drawBoundaryStroke(ctx, action.erase, action.size, action.points);
    return;
  }
  ctx.clearRect(0, 0, PAINT_WIDTH, PAINT_HEIGHT);
  if (action.image) ctx.drawImage(action.image, 0, 0, PAINT_WIDTH, PAINT_HEIGHT);
}

// A canvas layer replayed from a base image plus an undo history of actions.
function useLayer<A>(initialDataUrl: string | null | undefined, clear: (ctx: CanvasRenderingContext2D) => void, draw: (ctx: CanvasRenderingContext2D, action: A) => void, onRedraw: (ctx: CanvasRenderingContext2D) => void) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const baseRef = useRef<HTMLImageElement | null>(null);
  const [history, setHistory] = useState<History<A>>(EMPTY_HISTORY);
  const [ready, setReady] = useState(!initialDataUrl);

  const redraw = useCallback(
    (h: History<A>) => {
      const ctx = canvasRef.current?.getContext("2d");
      if (!ctx) return;
      clear(ctx);
      if (baseRef.current) ctx.drawImage(baseRef.current, 0, 0, PAINT_WIDTH, PAINT_HEIGHT);
      for (const action of h.done) draw(ctx, action);
      onRedraw(ctx);
    },
    [clear, draw, onRedraw],
  );

  useEffect(() => {
    if (!initialDataUrl) {
      redraw(EMPTY_HISTORY);
      return;
    }
    let cancelled = false;
    loadImage(initialDataUrl)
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
  }, [initialDataUrl, redraw]);

  // Replace the history (undo/redo) and replay it.
  const apply = useCallback(
    (next: History<A>) => {
      setHistory(next);
      redraw(next);
    },
    [redraw],
  );

  // Record an action already drawn live on the canvas.
  const commit = useCallback(
    (action: A) => {
      setHistory((h) => pushAction(h, action));
      const ctx = canvasRef.current?.getContext("2d");
      if (ctx) onRedraw(ctx);
    },
    [onRedraw],
  );

  return { canvasRef, history, ready, apply, commit };
}

const clearToWater = (ctx: CanvasRenderingContext2D) => {
  ctx.fillStyle = PAINT_COLORS.water;
  ctx.fillRect(0, 0, PAINT_WIDTH, PAINT_HEIGHT);
};
const clearToTransparent = (ctx: CanvasRenderingContext2D) => ctx.clearRect(0, 0, PAINT_WIDTH, PAINT_HEIGHT);

// The painted land, with its live share of the surface.
export function useLandLayer(initialDataUrl: string | null | undefined) {
  const [land, setLand] = useState(0);
  const measure = useCallback((ctx: CanvasRenderingContext2D) => {
    setLand(landShare(ctx.getImageData(0, 0, PAINT_WIDTH, PAINT_HEIGHT).data, PAINT_WIDTH, PAINT_HEIGHT));
  }, []);
  const layer = useLayer<PaintAction>(initialDataUrl, clearToWater, drawAction, measure);
  return { ...layer, land };
}

// The plate boundary lines (opaque on transparent). `lines` is bumped after every change, so
// the plates read from them (`readLines`) can be refreshed.
export function useBoundaryLayer(initialDataUrl: string | null | undefined) {
  const [lines, setLines] = useState(0);
  const bump = useCallback(() => setLines((n) => n + 1), []);
  const layer = useLayer<BoundaryAction>(initialDataUrl, clearToTransparent, drawBoundaryAction, bump);
  const readLines = useCallback((): Uint8Array | null => {
    const ctx = layer.canvasRef.current?.getContext("2d");
    if (!ctx) return null;
    const rgba = ctx.getImageData(0, 0, PAINT_WIDTH, PAINT_HEIGHT).data;
    const out = new Uint8Array(PAINT_WIDTH * PAINT_HEIGHT);
    for (let i = 0; i < out.length; i++) out[i] = rgba[i * 4 + 3] > 0 ? 1 : 0;
    return out;
  }, [layer.canvasRef]);
  return { ...layer, lines, readLines };
}
