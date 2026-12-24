// A list of answers to pick one from, for a lesson's prediction step (#1225). The picked one stays pressed.

import { t, type MessageKey } from "./i18n";

export interface ChoicesProps<T extends string> {
  // `picture`: the address of a still image shown above the label (decorative: the label names the answer).
  options: { id: T; label: MessageKey; picture?: string }[];
  value: T | null;
  onChange: (id: T) => void;
  // The answers can no longer be changed (the picked one stays shown as pressed).
  disabled?: boolean;
}

export function Choices<T extends string>({ options, value, onChange, disabled }: ChoicesProps<T>) {
  return (
    <div className="lesson-choices" data-pictures={options.some((option) => option.picture) || undefined}>
      {options.map((option) => (
        <button key={option.id} type="button" className="lesson-choice" aria-pressed={value === option.id} disabled={disabled} onClick={() => onChange(option.id)}>
          {option.picture && <img src={option.picture} alt="" width={140} height={140} />}
          <span>{t(option.label)}</span>
        </button>
      ))}
    </div>
  );
}
