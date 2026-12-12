// The lesson slider: a short name, an optional icon, a value readout and a plain-words tooltip (#1225).

import { useId } from "react";
import { t } from "./i18n";
import { Icon, type IconName } from "./Icon";
import { formatSigned } from "./stepMath";

export function Tip({ text }: { text: string }) {
  const id = useId();
  return (
    <span className="lesson-tip">
      <button type="button" className="lesson-tip-button" aria-label={t("common.tipButton")} aria-describedby={id}>?</button>
      <span role="tooltip" id={id} className="lesson-tip-text">{text}</span>
    </span>
  );
}

export interface LessonSliderProps {
  label: string;
  tip: string;
  icon?: IconName;
  value: number;
  min: number;
  max: number;
  step: number;
  // Shown after the value in the readout, e.g. "m".
  unit: string;
  onChange: (value: number) => void;
}

export function LessonSlider(props: LessonSliderProps) {
  const { label, tip, icon, value, min, max, step, unit, onChange } = props;
  const id = useId();
  return (
    <div className="lesson-slider">
      <span className="lesson-slider-label">
        {icon && <Icon name={icon} />}
        <label htmlFor={id}>{label}</label>
        <Tip text={tip} />
      </span>
      <output htmlFor={id}>{formatSigned(value)} {unit}</output>
      <input id={id} type="range" min={min} max={max} step={step} value={value}
        onChange={(event) => onChange(Number(event.target.value))} />
    </div>
  );
}
