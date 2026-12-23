import { useEffect, useId, useRef, useState, type CSSProperties } from "react";
import {
  activeScalarOverlay,
  LINE_OVERLAYS,
  SCALAR_OVERLAYS,
  withLineOverlay,
  withScalarOverlay,
  type LineOverlay,
  type MapOverlay,
  type ScalarOverlay,
} from "./mapOverlays";
import { overlayNeedsClimate } from "./climateAvailability";
import {
  TESSELLATED_LINE_OPTIONS,
  type TessellatedLineLayer,
  type TessellatedLines,
} from "./tessellatedLines";

interface Props {
  overlays: MapOverlay[];
  onChange: (overlays: MapOverlay[]) => void;
  disabled?: boolean;
  // Why the climate overlays can't be used right now (see climateAvailability.ts), or null/absent
  // when they can. They stay listed but disabled, with this as their explanation (#1295).
  climateMessage?: string | null;
}

interface Option {
  id: string;
  label: string;
  disabled?: boolean;
}

// An option's disabled flag and tooltip when it needs a climate that isn't there.
function climateGate(needsClimate: boolean, message: string | null | undefined): Pick<Option, "disabled"> & { title?: string } {
  return needsClimate && message ? { disabled: true, title: message } : {};
}

const ROW_LABEL: CSSProperties = { display: "flex", gap: 6, alignItems: "center", whiteSpace: "nowrap" };

function summarizeSelected(options: Option[], isChecked: (id: string) => boolean): string {
  const on = options.filter(({ id, disabled }) => !disabled && isChecked(id));
  if (on.length === 0) return "Overlays: none";
  if (on.length === 1) return `Overlays: ${on[0].label}`;
  return `Overlays: ${on.length} on`;
}

function CheckboxDropdown({
  options,
  isChecked,
  onToggle,
  disabled,
}: {
  options: (Option & { title?: string })[];
  isChecked: (id: string) => boolean;
  onToggle: (id: string, checked: boolean) => void;
  disabled?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const boxRef = useRef<HTMLDivElement>(null);
  const menuId = useId();

  // Close the dropdown on a click elsewhere or Escape, like a native select.
  useEffect(() => {
    if (!open) return;
    const onPointer = (e: PointerEvent) => {
      if (!boxRef.current?.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    document.addEventListener("pointerdown", onPointer);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("pointerdown", onPointer);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);
  useEffect(() => {
    if (disabled) setOpen(false);
  }, [disabled]);

  return (
    <div ref={boxRef} style={{ position: "relative" }}>
      <button
        type="button"
        disabled={disabled}
        aria-haspopup="true"
        aria-expanded={open}
        aria-controls={menuId}
        onClick={() => setOpen((o) => !o)}
        style={{ width: "100%", fontSize: 12, display: "flex", justifyContent: "space-between", gap: 6 }}
      >
        <span>{summarizeSelected(options, isChecked)}</span>
        <span aria-hidden="true">▾</span>
      </button>
      {open && (
        <div
          id={menuId}
          role="group"
          aria-label="Overlays"
          style={{
            position: "absolute",
            top: "100%",
            left: 0,
            right: 0,
            zIndex: 20,
            marginTop: 2,
            padding: "6px 8px",
            display: "flex",
            flexDirection: "column",
            gap: 4,
            background: "#1b1d24",
            border: "1px solid #444",
            borderRadius: 6,
            boxShadow: "0 6px 18px rgba(0, 0, 0, 0.45)",
          }}
        >
          {options.map(({ id, label, disabled: optionDisabled, title }) => (
            <label key={id} style={{ ...ROW_LABEL, ...(optionDisabled ? { opacity: 0.5 } : {}) }} title={title}>
              <input
                type="checkbox"
                checked={!optionDisabled && isChecked(id)}
                disabled={optionDisabled}
                onChange={(e) => onToggle(id, e.target.checked)}
              />
              {label}
            </label>
          ))}
        </div>
      )}
    </div>
  );
}

function ShadingSelect({
  value,
  onChange,
  disabled,
  climateMessage,
}: {
  value: ScalarOverlay | null;
  onChange: (next: ScalarOverlay | null) => void;
  disabled?: boolean;
  climateMessage?: string | null;
}) {
  return (
    <select
      aria-label="Shading"
      value={value ?? ""}
      disabled={disabled}
      onChange={(e) => onChange((e.target.value || null) as ScalarOverlay | null)}
      style={{ width: "100%", fontSize: 12 }}
    >
      <option value="">Orbital view</option>
      {SCALAR_OVERLAYS.map(({ id, label }) => (
        <option key={id} value={id} {...climateGate(true, climateMessage)}>
          {label}
        </option>
      ))}
    </select>
  );
}

// The full app's map overlay picker (#1132), inside the sidebar's Map View box: a select for
// the shading (one translucent wash at a time, since two washes mix into colours neither
// legend describes; "Orbital view" is the plain map, as seen from orbit) and an "Overlays"
// dropdown of checkboxes for the lines and arrows, which stack.
export function OverlayPicker({ overlays, onChange, disabled, climateMessage }: Props) {
  const scalar = activeScalarOverlay(overlays);
  const lineOptions = LINE_OVERLAYS.map((option) => ({ ...option, ...climateGate(overlayNeedsClimate(option.id), climateMessage) }));

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 6, marginBottom: 6 }}>
      <ShadingSelect
        value={scalar}
        onChange={(next) => onChange(withScalarOverlay(overlays, next))}
        disabled={disabled}
        climateMessage={climateMessage}
      />
      <CheckboxDropdown
        options={lineOptions}
        isChecked={(id) => overlays.includes(id as LineOverlay)}
        onToggle={(id, checked) => onChange(withLineOverlay(overlays, id as LineOverlay, checked))}
        disabled={disabled}
      />
    </div>
  );
}

// The tessellated views' picker (#1159, #1179): the same shading select as the 2D maps, and one
// dropdown of every line and arrow layer.
export function TessellatedLinePicker({
  lines,
  onChange,
  disabled,
  climateMessage,
}: {
  lines: TessellatedLines;
  onChange: (next: TessellatedLines) => void;
  disabled?: boolean;
  climateMessage?: string | null;
}) {
  const lineOptions = TESSELLATED_LINE_OPTIONS.map((option) => ({
    ...option,
    ...climateGate(option.id === "wind" || option.id === "oceanCurrents", climateMessage),
  }));
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 6, marginBottom: 6 }}>
      <ShadingSelect
        value={lines.shading}
        onChange={(shading) => onChange({ ...lines, shading })}
        disabled={disabled}
        climateMessage={climateMessage}
      />
      <CheckboxDropdown
        options={lineOptions}
        isChecked={(id) => lines[id as TessellatedLineLayer]}
        onToggle={(id, checked) => onChange({ ...lines, [id as TessellatedLineLayer]: checked })}
        disabled={disabled}
      />
    </div>
  );
}

// /view's strip above the map (#1132): the shared map itself (`baseLabel`) and each overlay over
// it are the choices of one "Views" radio group, so the guest page shows one thing at a time
// with one legend, and the strip wraps cleanly on a phone.
export function ViewPicker({ overlays, onChange, disabled, baseLabel, climateMessage }: Props & { baseLabel: string }) {
  const name = useId();
  const current = overlays.length > 0 ? overlays[overlays.length - 1] : null;
  const choices: { id: MapOverlay | null; label: string; disabled?: boolean; title?: string }[] = [
    { id: null, label: baseLabel },
    ...SCALAR_OVERLAYS,
    ...LINE_OVERLAYS,
  ].map((choice) => ({ ...choice, ...climateGate(choice.id !== null && overlayNeedsClimate(choice.id), climateMessage) }));
  return (
    <fieldset
      disabled={disabled}
      style={{ border: "1px solid #333", borderRadius: 6, padding: 8, fontSize: 12, margin: "0 0 12px" }}
    >
      <legend style={{ fontSize: 11 }}>Views</legend>
      <div
        role="radiogroup"
        aria-label="Views"
        style={{ display: "flex", flexWrap: "wrap", alignItems: "center", columnGap: 14, rowGap: 4 }}
      >
        {choices.map(({ id, label, disabled: choiceDisabled, title }) => (
          <label key={id ?? "none"} style={{ ...ROW_LABEL, ...(choiceDisabled ? { opacity: 0.5 } : {}) }} title={title}>
            <input
              type="radio"
              name={name}
              checked={current === id}
              disabled={choiceDisabled}
              onChange={() => onChange(id ? [id] : [])}
            />
            {label}
          </label>
        ))}
      </div>
    </fieldset>
  );
}
