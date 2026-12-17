// A list of answers to pick one from, for a lesson's prediction step (#1225). The picked one stays pressed.

import { t, type MessageKey } from "./i18n";

export interface ChoicesProps<T extends string> {
  options: { id: T; label: MessageKey }[];
  value: T | null;
  onChange: (id: T) => void;
}

export function Choices<T extends string>({ options, value, onChange }: ChoicesProps<T>) {
  return (
    <div className="lesson-choices">
      {options.map((option) => (
        <button key={option.id} type="button" className="lesson-choice" aria-pressed={value === option.id} onClick={() => onChange(option.id)}>
          {t(option.label)}
        </button>
      ))}
    </div>
  );
}
