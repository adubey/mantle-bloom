import { useEffect, useRef } from "react";
import type { RefObject } from "react";
import type { Projection } from "./api";
import type { Mat3, PixelsPerRadian } from "./rotation";
import { centerOfRotation, getPixelsPerRadian, rotationForCenter, wrapPanLatLon } from "./rotation";

// The long-press-then-drag "rotate the planet" gesture (see
// docs/simulation-model/rendering-and-inspectors.md#rotating-the-view), extracted out of MapCanvas.tsx so
// PlateInspector.tsx can reuse the exact same interaction instead of duplicating this
// state machine -- both need "drag to pan the view," they just draw completely different
// content while doing it (a PNG + graticule wireframe vs. translucent plate ellipses).
//
// Dragging is simple linear panning, not an arcball trackball: N backing-store pixels of
// drag always pans the view by the same angle regardless of where on the canvas the drag
// starts or which direction it goes, calibrated (via rotation.ts's getPixelsPerRadian) so a
// feature under the cursor at the map's own center stays under the cursor as you drag --
// "scrolling left by one pixel moves the planet left by one pixel." Longitude wraps
// cyclically and latitude wraps *over* the pole (see rotation.ts's wrapPanLatLon), so
// dragging far in any one direction just keeps circling the globe rather than stopping dead
// at an edge.

const LONG_PRESS_MS = 350;
// In *display* (CSS) pixels -- movement past this before the long-press timer fires cancels
// it, so an ordinary click/drag-to-select-text gesture elsewhere on the page never
// accidentally starts a rotation.
const MOVE_CANCEL_PX = 6;

// What a pointer movement `movedPx` (display px) from the press point does before a drag has
// started: nothing yet, cancel the pending long press (so a drag elsewhere never rotates), or,
// with no long press at all (`longPressMs` 0, the 3D globe), start rotating at once.
export function pressMoveAction(longPressMs: number, movedPx: number): "wait" | "cancel" | "rotate" {
  if (movedPx <= MOVE_CANCEL_PX) return "wait";
  return longPressMs <= 0 ? "rotate" : "cancel";
}

// The drag calibration: the caller's override (the 3D globe's perspective scale), else the 2D
// projection's own (rotation.ts's getPixelsPerRadian).
export function dragPixelsPerRadian(
  projection: Projection, width: number, height: number, override?: PixelsPerRadian,
): PixelsPerRadian {
  return override ?? getPixelsPerRadian(projection, width, height);
}

export interface UseRotationDragOptions {
  elementRef: RefObject<HTMLElement | null>;
  width: number;
  height: number;
  displayWidth: number;
  displayHeight: number;
  projection: Projection;
  // The currently *committed* view rotation -- each new drag starts from this and composes
  // its own incremental rotation on top.
  rotation: Mat3;
  // Called once when a drag begins (with the committed rotation, before any movement) and
  // again on every mouse move while dragging, so the caller can redraw its own content at
  // the in-progress rotation.
  onFrame: (previewRotation: Mat3) => void;
  onRotationCommitted: (rotation: Mat3) => void;
  // The map center's live lat/lon under the in-progress rotation -- optional since not every
  // caller needs a live readout.
  onRotationPreview?: (latDeg: number, lonDeg: number) => void;
  // An ordinary press+release that never turned into a drag (mouseup arrived before the
  // long-press timer armed, with movement under MOVE_CANCEL_PX) -- reported in *backing
  // store* pixel coordinates. Routed through this same state machine rather than a separate
  // click listener specifically so a completed drag's terminating mouseup can never also be
  // mistaken for a click on whatever happens to be under the release point.
  onClick?: (backingX: number, backingY: number) => void;
  // When true, the gesture is inert -- no rotate-drag, no click. Used while a background
  // animation holds the world lock (see App.tsx): a rotation/click there would only 503.
  disabled?: boolean;
  // How long a press must be held before a drag rotates, default LONG_PRESS_MS. With 0 the
  // drag rotates as soon as it moves past MOVE_CANCEL_PX (the 3D globe, where dragging is the
  // main interaction); a press and release without that movement is still a click.
  longPressMs?: number;
  // Overrides getPixelsPerRadian's 2D calibration (the 3D globe's perspective, which changes
  // with zoom). Read at drag time, so a new value never rebuilds the listeners.
  pixelsPerRadian?: PixelsPerRadian;
}

export function useRotationDrag(options: UseRotationDragOptions): void {
  const {
    elementRef, width, height, displayWidth, displayHeight, projection, rotation, onFrame, onRotationCommitted, onRotationPreview, onClick, disabled,
    longPressMs = LONG_PRESS_MS, pixelsPerRadian,
  } = options;

  // Interaction state lives in refs, not React state -- none of it should trigger a
  // re-render; content is painted directly, imperatively, by the caller's onFrame.
  const longPressTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const dragStartClientPos = useRef<{ clientX: number; clientY: number } | null>(null);
  const dragStartBackingPos = useRef<{ x: number; y: number } | null>(null);
  // The true (lat, lon) shown at the display center when this drag began (see
  // rotation.ts's centerOfRotation) -- every subsequent frame computes its pan target as an
  // offset from this fixed base, not incrementally frame-to-frame, so small per-frame
  // rounding can never accumulate drift over a long drag.
  const dragBaseCenter = useRef<[number, number]>([0, 0]);
  const isRotating = useRef(false);

  // Callbacks are read through refs updated on every render (not via the effect's own
  // dependency array) so they can close over whatever data the caller's latest render has
  // (e.g. PlateInspector's current `plates`/`selectedPlateId`) without going stale, *and*
  // without tearing down and rebuilding the drag's window-level mousemove/mouseup listeners
  // on every render -- critical here specifically because onRotationPreview typically
  // triggers a parent state update (a live lat/lon readout) on every single mousemove, which
  // would otherwise mean a teardown+rebuild mid-drag on nearly every frame.
  const onFrameRef = useRef(onFrame);
  onFrameRef.current = onFrame;
  const onRotationCommittedRef = useRef(onRotationCommitted);
  onRotationCommittedRef.current = onRotationCommitted;
  const onRotationPreviewRef = useRef(onRotationPreview);
  onRotationPreviewRef.current = onRotationPreview;
  const onClickRef = useRef(onClick);
  onClickRef.current = onClick;
  const pixelsPerRadianRef = useRef(pixelsPerRadian);
  pixelsPerRadianRef.current = pixelsPerRadian;

  useEffect(() => {
    const element = elementRef.current;
    if (!element || disabled) return;

    const toBackingPixels = (clientX: number, clientY: number) => {
      const rect = element.getBoundingClientRect();
      const displayX = clientX - rect.left;
      const displayY = clientY - rect.top;
      return { x: displayX * (width / displayWidth), y: displayY * (height / displayHeight) };
    };

    // Pan target for a given backing-pixel offset from where this drag started -- linear in
    // pixel delta (see rotation.ts's getPixelsPerRadian for the calibration and module
    // docstring above for the sign convention: dragging left/up moves the displayed content
    // left/up by the same number of pixels, same as grabbing and dragging a photo).
    const panTargetFor = (backingX: number, backingY: number): [number, number] => {
      const startPos = dragStartBackingPos.current;
      if (!startPos) return dragBaseCenter.current;
      const ppr = dragPixelsPerRadian(projection, width, height, pixelsPerRadianRef.current);
      const dx = backingX - startPos.x;
      const dy = backingY - startPos.y;
      const [baseLat, baseLon] = dragBaseCenter.current;
      return wrapPanLatLon(baseLat + dy / ppr.y, baseLon - dx / ppr.x);
    };

    const reportPreview = (lat: number, lon: number) => {
      onRotationPreviewRef.current?.((lat * 180) / Math.PI, (lon * 180) / Math.PI);
    };

    const onWindowMouseMove = (e: MouseEvent) => {
      if (!isRotating.current) return;
      const { x, y } = toBackingPixels(e.clientX, e.clientY);
      const [lat, lon] = panTargetFor(x, y);
      onFrameRef.current(rotationForCenter(lat, lon));
      reportPreview(lat, lon);
    };

    const onWindowMouseUp = (e: MouseEvent) => {
      window.removeEventListener("mousemove", onWindowMouseMove);
      window.removeEventListener("mouseup", onWindowMouseUp);
      if (!isRotating.current) return;
      isRotating.current = false;
      const { x, y } = toBackingPixels(e.clientX, e.clientY);
      const [lat, lon] = panTargetFor(x, y);
      dragStartBackingPos.current = null;
      onRotationCommittedRef.current(rotationForCenter(lat, lon));
    };

    const beginRotating = () => {
      isRotating.current = true;
      dragBaseCenter.current = centerOfRotation(rotation);
      const pos = dragStartClientPos.current;
      if (pos) {
        dragStartBackingPos.current = toBackingPixels(pos.clientX, pos.clientY);
      }
      const [lat, lon] = dragBaseCenter.current;
      onFrameRef.current(rotationForCenter(lat, lon));
      reportPreview(lat, lon);
      window.addEventListener("mousemove", onWindowMouseMove);
      window.addEventListener("mouseup", onWindowMouseUp);
    };

    const reportClick = (upEvent: MouseEvent) => {
      if (onClickRef.current) {
        const { x, y } = toBackingPixels(upEvent.clientX, upEvent.clientY);
        onClickRef.current(x, y);
      }
    };

    // No long press: the first movement past MOVE_CANCEL_PX starts the rotation, and a
    // release before that is a click. Both listeners go as soon as either happens, so a drag's
    // own mouseup can't also report a click.
    const beginImmediateDrag = (e: MouseEvent) => {
      const startOnMove = (moveEvent: MouseEvent) => {
        if (pressMoveAction(0, Math.hypot(moveEvent.clientX - e.clientX, moveEvent.clientY - e.clientY)) === "wait") return;
        window.removeEventListener("mousemove", startOnMove);
        window.removeEventListener("mouseup", clickOnRelease);
        beginRotating();
        onWindowMouseMove(moveEvent);
      };
      const clickOnRelease = (upEvent: MouseEvent) => {
        window.removeEventListener("mousemove", startOnMove);
        window.removeEventListener("mouseup", clickOnRelease);
        reportClick(upEvent);
      };
      window.addEventListener("mousemove", startOnMove);
      window.addEventListener("mouseup", clickOnRelease);
    };

    const onMouseDown = (e: MouseEvent) => {
      if (e.button !== 0) return;
      dragStartClientPos.current = { clientX: e.clientX, clientY: e.clientY };
      if (longPressMs <= 0) {
        beginImmediateDrag(e);
        return;
      }
      longPressTimer.current = setTimeout(beginRotating, longPressMs);

      const cancelIfMoved = (moveEvent: MouseEvent) => {
        const dx = moveEvent.clientX - e.clientX;
        const dy = moveEvent.clientY - e.clientY;
        if (pressMoveAction(longPressMs, Math.hypot(dx, dy)) === "cancel" && longPressTimer.current) {
          clearTimeout(longPressTimer.current);
          longPressTimer.current = null;
          window.removeEventListener("mousemove", cancelIfMoved);
          window.removeEventListener("mouseup", cancelOnEarlyRelease);
        }
      };
      const cancelOnEarlyRelease = (upEvent: MouseEvent) => {
        // Only reachable when no movement past MOVE_CANCEL_PX has happened yet (otherwise
        // cancelIfMoved already unregistered this listener) -- i.e. this genuinely is a
        // plain click, not a drag that happened to end quickly.
        if (longPressTimer.current) {
          clearTimeout(longPressTimer.current);
          longPressTimer.current = null;
        }
        window.removeEventListener("mousemove", cancelIfMoved);
        window.removeEventListener("mouseup", cancelOnEarlyRelease);
        reportClick(upEvent);
      };
      window.addEventListener("mousemove", cancelIfMoved);
      window.addEventListener("mouseup", cancelOnEarlyRelease);
    };

    element.addEventListener("mousedown", onMouseDown);
    return () => {
      element.removeEventListener("mousedown", onMouseDown);
      window.removeEventListener("mousemove", onWindowMouseMove);
      window.removeEventListener("mouseup", onWindowMouseUp);
      if (longPressTimer.current) clearTimeout(longPressTimer.current);
    };
    // onFrame/onRotationCommitted/onRotationPreview/onClick are deliberately excluded --
    // read through the *Ref indirection above instead, so a new callback identity on every
    // render (very likely: onRotationPreview typically drives a parent state update on every
    // mousemove) never tears down and rebuilds the drag's window-level listeners mid-drag.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [elementRef, width, height, displayWidth, displayHeight, projection, rotation, disabled, longPressMs]);
}
