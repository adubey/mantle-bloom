// The lesson slider: a short name, an optional icon, a value readout and a plain-words tooltip (#1225).

import { useEffect, useId, useState } from "react";
import { formatNumber, t, type MessageKey } from "./i18n";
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
  // False for a quantity that has no direction, such as a depth: "80 km", not "+80 km".
  signed?: boolean;
  disabled?: boolean;
  onChange: (value: number) => void;
}

export function LessonSlider(props: LessonSliderProps) {
  const { label, tip, icon, value, min, max, step, unit, signed = true, disabled = false, onChange } = props;
  const id = useId();
  return (
    <div className="lesson-slider">
      <span className="lesson-slider-label">
        {icon && <Icon name={icon} />}
        <label htmlFor={id}>{label}</label>
        <Tip text={tip} />
      </span>
      <output htmlFor={id}>{signed ? formatSigned(value) : formatNumber(value)} {unit}</output>
      <input id={id} type="range" min={min} max={max} step={step} value={value} disabled={disabled}
        onChange={(event) => onChange(Number(event.target.value))} />
    </div>
  );
}

export interface TimeControlProps {
  frame: number;
  last: number;
  label: string;
  playMs?: number;
  setFrame: (k: number) => void;
}

export function TimeControl({ frame, last, label, playMs = 500, setFrame }: TimeControlProps) {
  const id = useId();
  const [playing, setPlaying] = useState(false);
  useEffect(() => {
    if (!playing) return;
    const timer = setInterval(() => setFrame(-1), playMs);
    return () => clearInterval(timer);
  }, [playing, playMs, setFrame]);
  useEffect(() => {
    if (playing && frame >= last) setPlaying(false);
  }, [playing, frame, last]);
  return (
    <div className="lesson-slider">
      <span className="lesson-slider-label">
        <label htmlFor={id}>{t("common.time")}</label>
      </span>
      <output htmlFor={id}>{label}</output>
      <input
        id={id}
        type="range"
        min={0}
        max={last}
        step={1}
        value={frame}
        onChange={(event) => { setPlaying(false); setFrame(Number(event.target.value)); }}
      />
      <button type="button" className="lesson-btn" onClick={() => { if (frame >= last) setFrame(0); setPlaying(!playing); }}>
        {playing ? t("common.pause") : t("common.play")}
      </button>
    </div>
  );
}

export function ChoiceList<T extends string>({
  options,
  selected,
  onSelect,
}: {
  options: readonly { id: T; label: MessageKey }[];
  selected: T | null;
  onSelect: (id: T) => void;
}) {
  return (
    <div className="lesson-choices">
      {options.map((opt) => (
        <button key={opt.id} type="button" className="lesson-choice" aria-pressed={selected === opt.id} onClick={() => onSelect(opt.id)}>
          {t(opt.label)}
        </button>
      ))}
    </div>
  );
}
