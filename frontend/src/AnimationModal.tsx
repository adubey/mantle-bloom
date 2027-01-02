import { useState } from "react";
import { isTessellatedView, type MapView } from "./api";
import ModalShell from "./ModalShell";

// How many simulation steps each animation frame advances the world -- the real years each
// frame covers is this times the app's current plate step size (see App.tsx's
// DEFAULT_STEP_YEARS and timeSettings.ts), so the animation and Play move the world in the
// same unit. A few sane presets, not a free-form input. 10 steps per frame is the default,
// giving a useful amount of visible progress per frame.
const STEPS_PER_FRAME_OPTIONS = [1, 10, 100];
const DEFAULT_STEPS_PER_FRAME = 10;
// Defaults to the max (see MAX_NUM_FRAMES) -- a bounded recording is almost always "record a
// good long run", so start the slider at the ceiling rather than a short clip.
const DEFAULT_NUM_FRAMES = 480;
// Matching backend app/main.py's MAX_ANIMATION_FRAMES.
const MAX_NUM_FRAMES = 480;

const NON_RENDERED_VIEWS: MapView[] = ["crossSection", "plateInspector", "riverInspector", "lakeInspector", "platesAndFaults"];

interface Props {
  hasWorld: boolean;
  // The app's current plate step size (see App.tsx's DEFAULT_STEP_YEARS / timeSettings.ts) --
  // one animation frame advances the world by `stepsPerFrame * stepYears` real years.
  stepYears: number;
  mapView: MapView;
  // Map overlays (#1132) are on. They're composited in the browser, not drawn into the frames
  // the server records, so the dialog says the video leaves them out.
  overlaysActive?: boolean;
  onClose: () => void;
  // The "Record" toolbar button's whole point -- closes this dialog and starts recording in
  // the background off the current map view (see App.tsx's handleStartAnimation).
  // `unbounded` is "keep going until Stop is pressed": `numFrames` is still a real, finite
  // safety ceiling underneath it (the caller is never expected to reach it), it's just not
  // shown to the user as the run's actual endpoint. `stepsPerFrame` is passed through as-is
  // (not pre-multiplied into a years total) -- the backend runs every one of those steps for
  // real between frames, only rendering the last, rather than taking one bigger step (see
  // api.ts's animateWorld).
  onStartAnimation: (opts: {
    numFrames: number;
    stepsPerFrame: number;
    unbounded: boolean;
    previewIntermediateSteps: boolean;
  }) => void;
}

function fmtMyr(years: number): string {
  // Steps per frame can be as fine as one 10,000-year step, so a plain "0.0 Myr" is possible
  // -- fall back to kyr below a million years so the number stays readable.
  if (years < 1e6) return `${Math.round(years / 1e3).toLocaleString()} kyr`;
  return `${(years / 1e6).toFixed(1)} Myr`;
}

export default function AnimationModal({ hasWorld, stepYears, mapView, onClose, onStartAnimation }: Props) {
  const [numFrames, setNumFrames] = useState(DEFAULT_NUM_FRAMES);
  const [stepsPerFrame, setStepsPerFrame] = useState(DEFAULT_STEPS_PER_FRAME);
  const [previewIntermediateSteps, setPreviewIntermediateSteps] = useState(false);
  const totalSteps = (numFrames - 1) * stepsPerFrame;
  const totalYears = totalSteps * stepYears;

  const isRenderedMapView = !NON_RENDERED_VIEWS.includes(mapView);
  const canStart = hasWorld && isRenderedMapView;
  // The tessellated views are drawn by this tab (#1166), so they have no server-side previews.
  const drawnByThisTab = isTessellatedView(mapView);

  return (
    <ModalShell title="⏺ Record Animation" onClose={onClose} width={440} maxWidth="92vw">
        {!isRenderedMapView ? (
          <div style={{ fontSize: 11, opacity: 0.6, marginBottom: 12 }}>
            Switch to a rendered map view to make an animation.
          </div>
        ) : (
          <>
            <label style={{ display: "block", marginBottom: 8 }}>
              Maximum number of frames: {numFrames}
              <input
                type="range" min={2} max={MAX_NUM_FRAMES} value={numFrames}
                onChange={(e) => setNumFrames(Number(e.target.value))}
                style={{ width: "100%" }}
              />
            </label>
            <label style={{ display: "block", marginBottom: 6 }}>
              Steps per frame
              <select
                value={stepsPerFrame}
                onChange={(e) => setStepsPerFrame(Number(e.target.value))}
                style={{ width: "100%", fontSize: 12 }}
              >
                {STEPS_PER_FRAME_OPTIONS.map((s) => (
                  <option key={s} value={s}>{s.toLocaleString()}</option>
                ))}
              </select>
            </label>
            {!drawnByThisTab && <label
              style={{
                display: "flex",
                alignItems: "center",
                gap: 6,
                marginBottom: 10,
                cursor: stepsPerFrame > 1 ? "pointer" : "default",
                opacity: stepsPerFrame > 1 ? 1 : 0.5,
              }}
              title={
                stepsPerFrame > 1
                  ? "Render intermediate simulation steps for the live map without adding them to the MP4"
                  : "Only applies when Steps per frame is greater than 1"
              }
            >
              <input
                type="checkbox"
                checked={previewIntermediateSteps && stepsPerFrame > 1}
                disabled={stepsPerFrame <= 1}
                onChange={(e) => setPreviewIntermediateSteps(e.target.checked)}
              />
              Display frames that aren&apos;t part of the animation
            </label>}
            <div style={{ fontSize: 11, opacity: 0.75, marginBottom: 4 }}>
              Recording will advance the simulation this much:
            </div>
            <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 11, marginBottom: 12, textAlign: "right" }}>
              <thead>
                <tr style={{ opacity: 0.65, borderBottom: "1px solid #333" }}>
                  <th style={{ padding: "4px 6px", fontWeight: 500 }}>Frames</th>
                  <th style={{ padding: "4px 6px", fontWeight: 500 }}>Steps/Frame</th>
                  <th style={{ padding: "4px 6px", fontWeight: 500 }}>Steps</th>
                  <th style={{ padding: "4px 6px", fontWeight: 500 }}>Years/Step</th>
                  <th style={{ padding: "4px 6px", fontWeight: 500 }}>Years</th>
                </tr>
              </thead>
              <tbody>
                <tr>
                  <td style={{ padding: "4px 6px" }}>{numFrames.toLocaleString()}</td>
                  <td style={{ padding: "4px 6px" }}>{stepsPerFrame.toLocaleString()}</td>
                  <td style={{ padding: "4px 6px" }}>{totalSteps.toLocaleString()}</td>
                  <td style={{ padding: "4px 6px" }}>{stepYears.toLocaleString()}</td>
                  <td style={{ padding: "4px 6px" }}>{fmtMyr(totalYears)}</td>
                </tr>
              </tbody>
            </table>
            <button
              onClick={() =>
                onStartAnimation({
                  numFrames,
                  stepsPerFrame,
                  unbounded: false,
                  previewIntermediateSteps: previewIntermediateSteps && stepsPerFrame > 1,
                })
              }
              disabled={!canStart}
              style={{ width: "100%", fontSize: 12 }}
            >
              ⏺ Start Recording
            </button>
            <div style={{ fontSize: 11, opacity: 0.75, marginTop: 8 }}>
              Keep tab open until you press STOP or we&apos;ve reached {numFrames} frames
            </div>
          </>
        )}
    </ModalShell>
  );
}
