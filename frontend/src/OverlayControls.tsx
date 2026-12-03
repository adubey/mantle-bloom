import { useId, type CSSProperties } from "react";
import {
  activeScalarOverlay,
  LINE_OVERLAYS,
  SCALAR_OVERLAYS,
  withLineOverlay,
  withScalarOverlay,
  type MapOverlay,
  type ScalarOverlay,
} from "./mapOverlays";

interface Props {
  overlays: MapOverlay[];
  onChange: (overlays: MapOverlay[]) => void;
  disabled?: boolean;
  // "column": the full app's sidebar fieldset. "row": /view's strip above the map.
  layout?: "column" | "row";
}

const ROW_LABEL: CSSProperties = { display: "flex", gap: 6, alignItems: "center", whiteSpace: "nowrap" };
const HEADING: CSSProperties = { fontSize: 10, opacity: 0.65, textTransform: "uppercase", letterSpacing: 0.4 };

// The map overlay toggles (#1132), shared by the full app and /view: shading is a radio group
// (one translucent wash at a time, since two washes mix into colours neither legend
// describes), lines and arrows are independent checkboxes that stack.
export default function OverlayControls({ overlays, onChange, disabled, layout = "column" }: Props) {
  const name = useId();
  const scalar = activeScalarOverlay(overlays);
  const row = layout === "row";
  const group: CSSProperties = row
    ? { display: "flex", flexWrap: "wrap", alignItems: "center", columnGap: 12, rowGap: 2 }
    : { display: "flex", flexDirection: "column", gap: 1 };
  const setScalar = (id: ScalarOverlay | null) => onChange(withScalarOverlay(overlays, id));
  return (
    <fieldset
      disabled={disabled}
      style={{
        border: "1px solid #333",
        borderRadius: 6,
        padding: 8,
        fontSize: 12,
        display: "flex",
        flexDirection: row ? "row" : "column",
        flexWrap: "wrap",
        gap: row ? "4px 24px" : 6,
        margin: row ? "0 0 12px" : undefined,
      }}
    >
      <legend style={{ fontSize: 11 }}>Overlays</legend>
      <div role="radiogroup" aria-label="Shading (one at a time)" style={group}>
        <span style={HEADING}>Shading (one at a time)</span>
        <label style={ROW_LABEL}>
          <input type="radio" name={name} checked={scalar === null} onChange={() => setScalar(null)} />
          None
        </label>
        {SCALAR_OVERLAYS.map(({ id, label }) => (
          <label key={id} style={ROW_LABEL}>
            <input type="radio" name={name} checked={scalar === id} onChange={() => setScalar(id)} />
            {label}
          </label>
        ))}
      </div>
      <div role="group" aria-label="Lines and arrows" style={group}>
        <span style={HEADING}>Lines &amp; arrows</span>
        {LINE_OVERLAYS.map(({ id, label }) => (
          <label key={id} style={ROW_LABEL}>
            <input
              type="checkbox"
              checked={overlays.includes(id)}
              onChange={(e) => onChange(withLineOverlay(overlays, id, e.target.checked))}
            />
            {label}
          </label>
        ))}
      </div>
    </fieldset>
  );
}
