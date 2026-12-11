// What the colours on the map and the side view mean (#1217). Under the step box, beside the map.

import { useId } from "react";

export interface LegendProps {
  showCut: boolean;
  onShowCut: (show: boolean) => void;
  // Whether the side view is showing the student's prediction.
  showPrediction: boolean;
}

export function Legend({ showCut, onShowCut, showPrediction }: LegendProps) {
  const cutId = useId();
  return (
    <>
      <h3>What the colours mean</h3>
      <ul className="lesson-key">
        <li><span className="lesson-swatch" data-swatch="river" />The river we follow</li>
        <li><span className="lesson-swatch" data-swatch="cut" />Where that river has cut lower than the bowl alone made it</li>
        <li>
          <span className="lesson-swatch" data-swatch="land" />
          <label htmlFor={cutId}>
            <input id={cutId} type="checkbox" checked={showCut} onChange={(event) => onShowCut(event.target.checked)} />
            Show other land cut lower
          </label>
        </li>
        <li><span className="lesson-swatch" data-swatch="water" />Other rivers and lakes</li>
        <li><span className="lesson-swatch" data-swatch="sea" />The sea</li>
        <li><span className="lesson-swatch" data-swatch="ring" />A ring for every 100 m the land has sunk</li>
        <li><span className="lesson-swatch" data-swatch="outlet" />The outlet, where the river meets the sea</li>
        <li><span className="lesson-swatch" data-swatch="before" />Side view: the river before</li>
        {showPrediction && <li><span className="lesson-swatch" data-swatch="prediction" />Side view: your prediction</li>}
      </ul>
    </>
  );
}
