// The draw-your-own-range step (#1221): the student paints ground on a square, picks a wind and sees the model's own rain
// fall on it. The stage (the canvas and the rain) and the controls (brush, presets, wind) share one `SandboxView`.

import { useEffect, useRef } from "react";
import { formatNumber, t } from "../i18n";
import { Legend } from "./Legend";
import { CELLS, MAX_LEVEL, SANDBOX_WINDS, sandboxAngle } from "./sandboxModel";
import type { SandboxView } from "./useSandbox";
import { WindArrows, WindButton } from "./WindArrows";

const CANVAS_PX = 400;
const CELL_PX = CANVAS_PX / CELLS;
// Paper to dark grey: the same grey ground the lesson's maps use, darker where higher.
const LOW = 236;
const HIGH = 70;

function drawGround(canvas: HTMLCanvasElement, levels: Float32Array) {
  const ctx = canvas.getContext?.("2d");
  if (!ctx) return;
  for (let row = 0; row < CELLS; row++) {
    for (let col = 0; col < CELLS; col++) {
      const grey = Math.round(LOW + (HIGH - LOW) * (levels[row * CELLS + col] / MAX_LEVEL));
      ctx.fillStyle = `rgb(${grey} ${grey} ${grey})`;
      ctx.fillRect(col * CELL_PX, row * CELL_PX, CELL_PX, CELL_PX);
    }
  }
}

export function SandboxStage({ sandbox }: { sandbox: SandboxView }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const painting = useRef(false);
  const { levels, version, answer } = sandbox;
  useEffect(() => {
    if (canvas.current) drawGround(canvas.current, levels);
  }, [levels, version]);
  const at = (event: React.PointerEvent<HTMLCanvasElement>) => {
    const box = event.currentTarget.getBoundingClientRect();
    sandbox.brush(((event.clientX - box.left) / box.width) * CELLS, ((event.clientY - box.top) / box.height) * CELLS);
  };
  return (
    <>
      <div className="lesson-pair">
        <figure>
          <canvas ref={canvas} className="lesson-map lesson-paint" width={CANVAS_PX} height={CANVAS_PX} data-shape="square"
            role="img" aria-label={t("rain.sandbox.canvasAlt")}
            onPointerDown={(event) => { painting.current = true; event.currentTarget.setPointerCapture?.(event.pointerId); at(event); }}
            onPointerMove={(event) => { if (painting.current) at(event); }}
            onPointerUp={() => { painting.current = false; }}
            onPointerCancel={() => { painting.current = false; }} />
          <figcaption>{t("rain.sandbox.canvasCaption")}</figcaption>
        </figure>
        <figure>
          {answer ? (
            <div className="lesson-mapwrap">
              <img className="lesson-map" data-shape="square" src={answer.mapUrl} alt={t("rain.sandbox.mapAlt")} />
              <WindArrows angleDeg={sandboxAngle(sandbox.windFrom)} />
            </div>
          ) : (
            <p className="lesson-note lesson-paint-empty" role="status">{t("rain.sandbox.empty")}</p>
          )}
          <figcaption>{t("rain.sandbox.mapCaption")}</figcaption>
        </figure>
      </div>
      <div className="lesson-readout">
        {answer && <span>{t("rain.sandbox.wettest")}<br /><strong>{t("rain.stage.mmPerYear", { mm: formatNumber(answer.wettestMm) })}</strong></span>}
        {answer && <span>{t("rain.sandbox.driest")}<br /><strong>{t("rain.stage.mmPerYear", { mm: formatNumber(answer.driestMm) })}</strong></span>}
        {sandbox.busy && <span role="status">{t("rain.stage.running")}</span>}
      </div>
      {sandbox.error && (
        <p className="lesson-note" data-tone="warn" role="alert">
          {t("common.modelNoAnswerWith", { error: sandbox.error })}{" "}
          <button type="button" className="lesson-btn" data-variant="quiet" onClick={sandbox.retry}>{t("common.tryAgain")}</button>
        </p>
      )}
    </>
  );
}

export function SandboxControls({ sandbox }: { sandbox: SandboxView }) {
  return (
    <>
      <div className="lesson-choices lesson-toolbar" role="group" aria-label={t("rain.sandbox.brush")}>
        <button type="button" className="lesson-choice" aria-pressed={sandbox.tool === "raise"} onClick={() => sandbox.setTool("raise")}>{t("rain.sandbox.raise")}</button>
        <button type="button" className="lesson-choice" aria-pressed={sandbox.tool === "lower"} onClick={() => sandbox.setTool("lower")}>{t("rain.sandbox.lower")}</button>
      </div>
      <div className="lesson-toolbar">
        <button type="button" className="lesson-btn" data-variant="quiet" onClick={sandbox.startWithRidge}>{t("rain.sandbox.ridge")}</button>
        <button type="button" className="lesson-btn" data-variant="quiet" onClick={sandbox.clear}>{t("rain.sandbox.clear")}</button>
      </div>
      <div className="lesson-wind-pad" role="group" aria-label={t("rain.sandbox.windLabel")}>
        {[0, 1, 2].flatMap((row) => [0, 1, 2].map((col) => {
          const wind = SANDBOX_WINDS.find((w) => Math.round(Math.cos((w.angle * Math.PI) / 180)) === col - 1 && Math.round(Math.sin((w.angle * Math.PI) / 180)) === row - 1);
          return wind
            ? <WindButton key={wind.from} angleDeg={wind.angle} label={t(wind.label)} pressed={sandbox.windFrom === wind.from} onClick={() => sandbox.setWind(wind.from)} />
            : <span key={`${row}-${col}`} className="lesson-wind-pad-centre" aria-hidden="true" />;
        }))}
      </div>
    </>
  );
}

export function SandboxLegend({ sandbox }: { sandbox: SandboxView }) {
  return <Legend ramp={sandbox.answer?.ramp ?? null} showBands={false} showCrest={false} />;
}
