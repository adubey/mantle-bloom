// Moving arrows laid over a map to show which way the wind blows (#1221). The wind is never named in words:
// the arrows drift across the picture in its direction. They are decoration for the sighted and hidden from screen
// readers, which get the wind control's own label; with reduced motion they stand still.

// `angleDeg` is the direction on the screen: 0 blows toward the right, 90 toward the bottom, 180 toward the left.
const ROWS = 6;

export function WindArrows({ angleDeg }: { angleDeg: number }) {
  return (
    <div className="lesson-wind" aria-hidden="true">
      <div className="lesson-wind-field" style={{ ["--wind-angle" as string]: `${angleDeg}deg` }}>
        {Array.from({ length: ROWS }, (_, i) => <div key={i} className="lesson-wind-row" style={{ ["--row" as string]: i }} />)}
      </div>
    </div>
  );
}

// A button that is just an arrow, for choosing the wind: it points the way the wind would blow. The label is for screen
// readers and the hover tip; the page shows only the arrow.
export function WindButton({ angleDeg, label, pressed, onClick }: { angleDeg: number; label: string; pressed: boolean; onClick: () => void }) {
  return (
    <button type="button" className="lesson-wind-button" aria-pressed={pressed} aria-label={label} title={label} onClick={onClick}>
      <svg viewBox="-14 -14 28 28" width="28" height="28" aria-hidden="true" style={{ transform: `rotate(${angleDeg}deg)` }}>
        <path d="M-10 0H10M3 -7L10 0L3 7" fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" />
      </svg>
    </button>
  );
}
