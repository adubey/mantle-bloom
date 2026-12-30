import { useEffect, useState } from "react";
import type { RefObject } from "react";
import type { GlobeField, MapView, Projection } from "./api";
import { CRATON_LEGEND_LABEL, faultKindForLegendLabel, legendFor, overlayLegendFor } from "./legendData";
import type { LegendGradient, LegendSymbol, SwatchKind } from "./legendData";
import type { MapOverlay } from "./mapOverlays";
import ScaleBar from "./ScaleBar";

interface Props {
  mapView: MapView | GlobeField;
  // Passed straight through to ScaleBar (see its own doc comment) -- Legend itself has no use
  // for these, it just hosts the bar's docked position in its own layout row.
  projection: Projection;
  width: number;
  height: number;
  displayWidth: number;
  displayHeight: number;
  mapWrapperRef: RefObject<HTMLDivElement | null>;
  planetRadiusKm?: number;
  // False before any world has been generated or loaded (see App.tsx's `summary`) -- the real
  // legend has nothing to describe yet, so the panel shows a prompt to get started instead.
  hasWorld: boolean;
  // Legend-click-to-highlight (Biome and Combined views only -- see App.tsx/MapCanvas.tsx):
  // the currently highlighted swatch's label, and a callback fired with a swatch's label on
  // click (App.tsx toggles it off if the same label is clicked again). Both omitted on every
  // other view, where the legend stays the plain, non-interactive read-only panel it always was.
  highlightedBiome?: string | null;
  onBiomeClick?: (label: string) => void;
  // Elevation view's own "Mountains" / "Plains & Plateaus" toggle rows -- independent
  // checkboxes (either, both, or neither can be on), unlike highlightedBiome's single-select
  // click-to-highlight above, and baked server-side into the rendered image rather than a
  // client-side redraw (see App.tsx's terrainOverlayRef/refresh). Omitted on every other view.
  showMountains?: boolean;
  onToggleMountains?: () => void;
  showPlainsPlateaus?: boolean;
  onTogglePlainsPlateaus?: () => void;
  // The map overlays drawn over this view (#1132, see mapOverlays.ts), bottom first; each gets
  // its own compact entry under the base map's legend.
  overlays?: (MapOverlay | "plateMotion")[];
  // False on the tessellated views' perspective globe, whose perspective has no single map scale.
  showScaleBar?: boolean;
}

const SWATCH_SIZE = 14;

function Swatch({ kind, color, outline }: { kind: SwatchKind; color: string; outline?: string }) {
  const s = SWATCH_SIZE;
  switch (kind) {
    case "line":
      return (
        <svg width={s} height={s} aria-hidden>
          <line x1={1} y1={s / 2} x2={s - 1} y2={s / 2} stroke={color} strokeWidth={2} />
        </svg>
      );
    case "square":
      return (
        <svg width={s} height={s} aria-hidden>
          <rect x={0} y={2} width={s} height={s - 4} fill={color} />
        </svg>
      );
    case "circle":
      return (
        <svg width={s} height={s} aria-hidden>
          <circle cx={s / 2} cy={s / 2} r={s / 2 - 1} fill={color} stroke={outline ?? "#ffffff"} strokeWidth={1} />
        </svg>
      );
    case "ring":
      return (
        <svg width={s} height={s} aria-hidden>
          <circle cx={s / 2} cy={s / 2} r={s / 2 - 1.5} fill="none" stroke={color} strokeWidth={1.5} />
        </svg>
      );
    case "arrow":
      return (
        <svg width={s} height={s} aria-hidden>
          {/* The map's super arrows (#805): a body that swells from a thin tail, then a head. */}
          <polygon points={`1,${s / 2 - 0.4} ${s - 6},${s / 2 - 1.3} ${s - 6},${s / 2 + 1.3} 1,${s / 2 + 0.4}`} fill={color} />
          <polygon points={`${s - 1},${s / 2} ${s - 7},${s / 2 - 3.5} ${s - 7},${s / 2 + 3.5}`} fill={color} />
        </svg>
      );
    case "arc":
      return (
        <svg width={s} height={s} viewBox={`0 0 ${s} ${s}`} aria-hidden>
          <path
            d={`M ${s * 0.15} ${s * 0.75} A ${s * 0.4} ${s * 0.4} 0 1 1 ${s * 0.85} ${s * 0.75}`}
            fill="none"
            stroke={color}
            strokeWidth={1.5}
          />
          <polygon points={`${s * 0.85},${s * 0.75} ${s * 0.68},${s * 0.66} ${s * 0.72},${s * 0.9}`} fill={color} />
        </svg>
      );
    default:
      return null;
  }
}

function GradientBar({ gradient }: { gradient: LegendGradient }) {
  const span = gradient.max - gradient.min;
  const pct = (v: number) => (span <= 0 ? 0 : ((v - gradient.min) / span) * 100);
  const css = `linear-gradient(to right, ${gradient.stops.map((s) => `${s.color} ${pct(s.value)}%`).join(", ")})`;
  return (
    <div style={{ marginBottom: 4 }}>
      <div style={{ height: 14, borderRadius: 2, background: css }} />
      <div style={{ position: "relative", height: 14 }}>
        {gradient.ticks.map((t) => (
          <span
            key={t.label}
            style={{
              position: "absolute",
              left: `${pct(t.value)}%`,
              transform: "translateX(-50%)",
              fontSize: 10,
              opacity: 0.85,
              whiteSpace: "nowrap",
            }}
          >
            {t.label}
          </span>
        ))}
      </div>
    </div>
  );
}

function SymbolRow({ symbol, onClick, selected }: { symbol: LegendSymbol; onClick?: () => void; selected?: boolean }) {
  return (
    <div
      onClick={onClick}
      style={{
        display: "flex",
        alignItems: "center",
        gap: 6,
        padding: "2px 4px",
        margin: "0 -4px",
        borderRadius: 3,
        cursor: onClick ? "pointer" : undefined,
        background: selected ? "rgba(255, 255, 255, 0.16)" : "transparent",
      }}
    >
      <Swatch kind={symbol.kind} color={symbol.color} outline={symbol.outline} />
      <span style={{ fontSize: 11, fontWeight: selected ? 700 : 400 }}>{symbol.label}</span>
    </div>
  );
}

// The active overlays' entries, below a rule under the base map's legend: a narrow gradient
// for a scalar wash, then its symbols, side by side so several overlays stay one or two rows.
function OverlayLegends({ overlays }: { overlays: (MapOverlay | "plateMotion")[] }) {
  if (overlays.length === 0) return null;
  return (
    <div
      aria-label="Overlay legend"
      style={{ display: "flex", flexWrap: "wrap", gap: "8px 28px", marginTop: 8, paddingTop: 6, borderTop: "1px solid #2e3446" }}
    >
      {overlays.map((overlay) => {
        const spec = overlayLegendFor(overlay);
        return (
          <div key={overlay} style={{ flex: "0 1 auto", minWidth: 180, maxWidth: 380 }}>
            <div style={{ fontSize: 11, fontWeight: 600, marginBottom: 2 }}>{spec.title}</div>
            {spec.gradient && (
              <div style={{ width: 240, maxWidth: "100%", padding: "0 12px", boxSizing: "border-box" }}>
                <GradientBar gradient={spec.gradient} />
              </div>
            )}
            <div style={{ display: "flex", flexWrap: "wrap", columnGap: 12, rowGap: 2 }}>
              {spec.symbols.map((sym) => (
                <SymbolRow key={sym.label} symbol={sym} />
              ))}
            </div>
            {spec.note && <div style={{ fontSize: 10, opacity: 0.65, marginTop: 3 }}>{spec.note}</div>}
          </div>
        );
      })}
    </div>
  );
}

// Rendered client-side (see legendData.ts for why) as a full-width HTML bar below the map,
// in normal document flow (see App.tsx) rather than overlaid on top of it -- unlike that old
// server-baked panel, which sat in the map's bottom-left corner and partially covered it,
// this one never obscures any part of the map. Still updates instantly on a projection/view
// change and stays legible during a live rotation-preview drag (which only ever re-draws the
// canvas above it).
//
// A native <details> expando: on narrow viewports it starts closed so the map gets the
// screen, while desktop pins it open. The open state is driven from a matchMedia query
// rather than CSS overrides: Chromium >=131 hides closed details through ::details-content
// content-visibility, which a child's display:block does not escape, so a CSS-only
// force-open would leave desktop Chrome with a hidden legend (#654 review). Native
// disclosure still means touch expand/collapse and the expanded state come free.
export default function Legend({
  mapView,
  projection,
  width,
  height,
  displayWidth,
  displayHeight,
  mapWrapperRef,
  planetRadiusKm,
  hasWorld,
  highlightedBiome,
  onBiomeClick,
  showMountains,
  onToggleMountains,
  showPlainsPlateaus,
  onTogglePlainsPlateaus,
  overlays = [],
  showScaleBar = true,
}: Props) {
  // Wide viewport pins the expando open (see the component doc comment); the query
  // listener keeps it correct across rotation, resize, and devtools docking.
  const [isDesktop, setIsDesktop] = useState(() => window.matchMedia("(min-width: 701px)").matches);
  useEffect(() => {
    const query = window.matchMedia("(min-width: 701px)");
    const onChange = (e: MediaQueryListEvent) => setIsDesktop(e.matches);
    query.addEventListener("change", onChange);
    return () => query.removeEventListener("change", onChange);
  }, []);
  // The user's own toggle, meaningful only off-desktop where the summary reads as one.
  const [mobileOpen, setMobileOpen] = useState(false);

  if (!hasWorld) {
    return (
      <div
        style={{
          marginTop: 10,
          padding: 10,
          background: "rgba(16, 20, 34, 0.92)",
          border: "1px solid #4b5060",
          borderRadius: 4,
          color: "#dee2eb",
          userSelect: "none",
          fontSize: 13,
        }}
      >
        Click &apos;Create...&apos; or &apos;File&apos; to begin.
      </div>
    );
  }

  const spec = legendFor(mapView);
  if (!spec) return null;

  // Views with clickable swatches: Biome / Combined / "Last elevation change" match on exact
  // pixel colour (see the Props doc comment); "Plates & Faults" instead resolves a clicked
  // fault-type row to a FaultKind the client-drawn view isolates (see faultKindForLegendLabel),
  // or its Cratons row to isolating the craton layer.
  const clickable =
    (mapView === "biome" || mapView === "combined" || mapView === "elevReason" || mapView === "platesAndFaults") &&
    !!onBiomeClick;
  // Elevation view's own toggle rows (see the Props doc comment) -- independent checkboxes,
  // handled entirely separately from the click-to-highlight `clickable` mechanism above.
  const TERRAIN_TOGGLES: Record<string, { on?: boolean; toggle?: () => void }> = {
    Mountains: { on: showMountains, toggle: onToggleMountains },
    "Plains & Plateaus": { on: showPlainsPlateaus, toggle: onTogglePlainsPlateaus },
  };

  return (
    <details
      className="legend-details"
      open={isDesktop || mobileOpen}
      onToggle={(e) => {
        if (!isDesktop) setMobileOpen((e.target as HTMLDetailsElement).open);
      }}
      style={{
        marginTop: 10,
        padding: 10,
        background: "rgba(16, 20, 34, 0.92)",
        border: "1px solid #4b5060",
        borderRadius: 4,
        color: "#dee2eb",
        userSelect: "none",
      }}
    >
      <summary className="legend-summary">
        <span style={{ fontSize: 13, fontWeight: 600 }}>{spec.title}</span>
        <span className="legend-chevron" aria-hidden>
          ▸
        </span>
      </summary>
      <div className="legend-body">
      <div style={{ display: "flex", alignItems: "center", gap: 16, flexWrap: "wrap" }}>
        {spec.gradient && (
          <div style={{ flex: "1 1 260px", minWidth: 200, maxWidth: 420 }}>
            <GradientBar gradient={spec.gradient} />
          </div>
        )}
        {spec.gradients?.map(({ label, gradient }) => (
          <div key={label} style={{ flex: "1 1 260px", minWidth: 200, maxWidth: 420 }}>
            <div style={{ fontSize: 10, opacity: 0.65, marginBottom: 1 }}>{label}</div>
            <GradientBar gradient={gradient} />
          </div>
        ))}
        {showScaleBar && (
          <ScaleBar
            projection={projection}
            width={width}
            height={height}
            displayWidth={displayWidth}
            displayHeight={displayHeight}
            mapWrapperRef={mapWrapperRef}
            planetRadiusKm={planetRadiusKm}
          />
        )}
      </div>
      <div style={{ display: "flex", flexWrap: "wrap", columnGap: 16, rowGap: 2, marginTop: spec.gradient || spec.gradients ? 2 : 8 }}>
        {spec.symbols.map((sym) => {
          const terrainToggle = mapView === "elevation" ? TERRAIN_TOGGLES[sym.label] : undefined;
          // No handler (the public viewer, #373): the overlay can't be shown, so don't list it.
          if (terrainToggle && !terrainToggle.toggle) return null;
          if (terrainToggle) {
            return (
              <SymbolRow key={sym.label} symbol={sym} onClick={terrainToggle.toggle} selected={!!terrainToggle.on} />
            );
          }
          // On "Plates & Faults" only the three fault-type rows and the Cratons row do
          // anything; elsewhere every row but "Coastline" (a plain orientation cue) is clickable.
          const rowClickable =
            clickable &&
            (mapView === "platesAndFaults"
              ? faultKindForLegendLabel(sym.label) !== null || sym.label === CRATON_LEGEND_LABEL
              : sym.label !== "Coastline");
          return (
            <SymbolRow
              key={sym.label}
              symbol={sym}
              onClick={rowClickable ? () => onBiomeClick!(sym.label) : undefined}
              selected={rowClickable && highlightedBiome === sym.label}
            />
          );
        })}
      </div>
      {spec.note && <div style={{ fontSize: 11, opacity: 0.7, marginTop: 6, maxWidth: 560 }}>{spec.note}</div>}
      <OverlayLegends overlays={overlays} />
      </div>
    </details>
  );
}
