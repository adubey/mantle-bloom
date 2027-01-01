// Interactive north-up watershed map (#1223). Supports mouse/touch clicks and keyboard cursor
// movement (Arrow keys = 10 km, Shift+Arrow = 2 km, Enter = drop/pick; Tab always leaves).

import { type KeyboardEvent, type MouseEvent, useEffect, useRef, useState } from "react";
import { formatNumber, t } from "../i18n";
import {
  type DropTrace,
  type GuidedOutletEntry,
  type GuidedOutletId,
  type RainStop,
  WORLD_SIZE_KM,
  fracToCoord,
  rowColToSvg,
} from "./watershedModel";

export type MapMode = "pick" | "drop" | "view" | "explore";

export interface LandMapProps {
  mapUrl: string;
  n: number;
  rainPct: RainStop;
  mode: MapMode;
  guidedOutlets: GuidedOutletEntry[];
  selectedGuidedId: GuidedOutletId;
  activeOutlet: { row: number; col: number; eastKm: number; northKm: number } | null;
  overlayUrl: string | null;
  showOverlay: boolean;
  drops: DropTrace[];
  floodPulse?: boolean;
  onPickGuided: (id: GuidedOutletId) => void;
  onPointAction: (eastKm: number, northKm: number) => void;
}

const PIN_LABELS: Record<GuidedOutletId, "watershed.outlet.icy" | "watershed.outlet.lakes" | "watershed.outlet.dry"> = {
  icy: "watershed.outlet.icy",
  lakes: "watershed.outlet.lakes",
  dry: "watershed.outlet.dry",
};

function pathPoints(path: Array<[number, number]>, n: number): string {
  return path.map(([r, c]) => {
    const [x, y] = rowColToSvg(r, c, n);
    return `${x.toFixed(2)},${y.toFixed(2)}`;
  }).join(" ");
}

function useCrossfade(mapUrl: string) {
  const [displayUrl, setDisplayUrl] = useState(mapUrl);
  const [prevUrl, setPrevUrl] = useState<string | null>(null);
  const [fadeIn, setFadeIn] = useState(false);

  // Smoothly crossfade the map whenever a new hydrological layer turns on (e.g. Step 3 builder).
  useEffect(() => {
    if (mapUrl === displayUrl) return;
    setPrevUrl(displayUrl);
    setDisplayUrl(mapUrl);
    setFadeIn(false);
    const raf = window.requestAnimationFrame?.(() => setFadeIn(true)) ?? 0;
    const timer = window.setTimeout(() => setPrevUrl(null), 950);
    return () => {
      if (raf && window.cancelAnimationFrame) window.cancelAnimationFrame(raf);
      window.clearTimeout(timer);
    };
  }, [mapUrl, displayUrl]);

  return { displayUrl, prevUrl, fadeIn };
}

function useDropAnimation(drops: DropTrace[]) {
  const [animProgress, setAnimProgress] = useState(1);
  const latestDrop = drops.length > 0 ? drops[drops.length - 1] : null;
  const dropKey = latestDrop ? `${drops.length}-${latestDrop.startRow}-${latestDrop.startCol}` : "";

  useEffect(() => {
    if (!latestDrop || typeof window === "undefined" || !window.requestAnimationFrame) {
      setAnimProgress(1);
      return;
    }
    const reduced = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false;
    if (reduced || latestDrop.path.length < 2) {
      setAnimProgress(1);
      return;
    }
    const durationMs = 1100;
    const start = performance.now();
    let raf = 0;
    setAnimProgress(0);
    const tick = (now: number) => {
      const p = Math.min((now - start) / durationMs, 1);
      setAnimProgress(p);
      if (p < 1) raf = window.requestAnimationFrame(tick);
    };
    raf = window.requestAnimationFrame(tick);
    return () => window.cancelAnimationFrame(raf);
  }, [dropKey, latestDrop]);

  return animProgress;
}

export function LandMap({
  mapUrl,
  n,
  rainPct,
  mode,
  guidedOutlets,
  selectedGuidedId,
  activeOutlet,
  overlayUrl,
  showOverlay,
  drops,
  floodPulse = false,
  onPickGuided,
  onPointAction,
}: LandMapProps) {
  const [cursor, setCursor] = useState<[number, number]>([500, 500]);
  const imgRef = useRef<HTMLImageElement>(null);
  const { displayUrl, prevUrl, fadeIn } = useCrossfade(mapUrl);
  const animProgress = useDropAnimation(drops);
  const interactive = mode === "drop" || mode === "explore";

  const handleClick = (event: MouseEvent<HTMLDivElement>) => {
    if (!interactive) return;
    // Measure the inner image box rather than the outer bordered container so clicks stay exact.
    const rect = (imgRef.current ?? event.currentTarget).getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return;
    const fx = (event.clientX - rect.left) / rect.width;
    const fy = (event.clientY - rect.top) / rect.height;
    const [east, north] = fracToCoord(fx, fy);
    setCursor([east, north]);
    onPointAction(east, north);
  };

  const handleKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (!interactive) return;
    const step = event.shiftKey ? 2 : 10;
    let [east, north] = cursor;
    if (event.key === "ArrowLeft") east = Math.max(0, east - step);
    else if (event.key === "ArrowRight") east = Math.min(WORLD_SIZE_KM, east + step);
    else if (event.key === "ArrowUp") north = Math.min(WORLD_SIZE_KM, north + step);
    else if (event.key === "ArrowDown") north = Math.max(0, north - step);
    else if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      onPointAction(east, north);
      return;
    } else {
      return;
    }
    event.preventDefault();
    setCursor([east, north]);
  };

  const cursorX = (cursor[0] / WORLD_SIZE_KM) * 100;
  const cursorY = (1 - cursor[1] / WORLD_SIZE_KM) * 100;

  return (
    <figure className="watershed-figure">
      <div
        className="watershed-map"
        data-interactive={interactive || undefined}
        tabIndex={interactive ? 0 : undefined}
        role={interactive ? "application" : undefined}
        aria-label={t("watershed.map.aria", { rain: rainPct })}
        onClick={handleClick}
        onKeyDown={handleKeyDown}
      >
        {prevUrl && (
          <img className="watershed-prev-map" src={prevUrl} alt="" aria-hidden="true" draggable={false} />
        )}
        <img
          ref={imgRef}
          className={prevUrl ? (fadeIn ? "watershed-fade-in" : "watershed-fade-start") : undefined}
          src={displayUrl}
          alt={t("watershed.map.alt", { rain: rainPct })}
          draggable={false}
        />
        {floodPulse && <div className="watershed-flood-pulse" aria-hidden="true" />}
        {showOverlay && overlayUrl && (
          <img className="watershed-overlay" src={overlayUrl} alt="" aria-hidden="true" draggable={false} />
        )}
        <svg className="watershed-svg" viewBox="0 0 100 100" aria-hidden="true">
          {drops.map((drop, i) => {
            const isLatest = i === drops.length - 1;
            const visibleCount = isLatest ? Math.max(1, Math.ceil(animProgress * drop.path.length)) : drop.path.length;
            const visiblePath = drop.path.slice(0, visibleCount);
            const tip = visiblePath[visiblePath.length - 1];
            const [tipX, tipY] = rowColToSvg(tip[0], tip[1], n);
            const strokeColor = drop.reachesOutlet ? "#22c55e" : "#ff6b6b";
            return (
              <g key={`${drop.startRow}-${drop.startCol}-${i}`}>
                <polyline
                  points={pathPoints(visiblePath, n)}
                  fill="none"
                  stroke={strokeColor}
                  strokeWidth="0.65"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                />
                <circle
                  cx={rowColToSvg(drop.startRow, drop.startCol, n)[0]}
                  cy={rowColToSvg(drop.startRow, drop.startCol, n)[1]}
                  r="0.95"
                  fill={strokeColor}
                  stroke="#111"
                  strokeWidth="0.2"
                />
                {isLatest && (
                  <circle
                    className="watershed-water-dot"
                    cx={tipX}
                    cy={tipY}
                    r="1.6"
                    fill="#38bdf8"
                    stroke="#0f172a"
                    strokeWidth="0.35"
                  />
                )}
              </g>
            );
          })}
          {activeOutlet && (
            <circle
              cx={rowColToSvg(activeOutlet.row, activeOutlet.col, n)[0]}
              cy={rowColToSvg(activeOutlet.row, activeOutlet.col, n)[1]}
              r="1.8"
              fill="#ffffff"
              stroke="#0f172a"
              strokeWidth="0.5"
            />
          )}
          {interactive && (
            <g transform={`translate(${cursorX}, ${cursorY})`}>
              <circle r="2.2" fill="none" stroke="#fff" strokeWidth="0.5" />
              <circle r="1.4" fill="none" stroke="#0f172a" strokeWidth="0.35" />
            </g>
          )}
        </svg>
        {mode === "pick" && guidedOutlets.map((entry) => {
          const [x, y] = rowColToSvg(entry.row, entry.col, n);
          const selected = entry.id === selectedGuidedId;
          const align = x < 30 ? "left" : x > 70 ? "right" : "center";
          return (
            <button
              key={entry.id}
              type="button"
              className="watershed-pin"
              data-selected={selected || undefined}
              data-align={align}
              style={{ left: `${x}%`, top: `${y}%` }}
              onClick={(e) => {
                e.stopPropagation();
                onPickGuided(entry.id);
              }}
              aria-pressed={selected}
            >
              {t(PIN_LABELS[entry.id])}
            </button>
          );
        })}
      </div>
      <figcaption className="watershed-legend">
        <span><i className="ws-swatch ws-river" />{t("watershed.legend.river")}</span>
        <span><i className="ws-swatch ws-lake" />{t("watershed.legend.lake")}</span>
        <span><i className="ws-swatch ws-ice" />{t("watershed.legend.ice")}</span>
        {activeOutlet && <span><i className="ws-swatch ws-outlet" />{t("watershed.legend.outlet")}</span>}
        {showOverlay && <span><i className="ws-swatch ws-basin" />{t("watershed.legend.basin")}</span>}
        {drops.length > 0 && (
          <>
            <span><i className="ws-swatch ws-in" />{t("watershed.legend.dropIn")}</span>
            <span><i className="ws-swatch ws-out" />{t("watershed.legend.dropOut")}</span>
          </>
        )}
        <span className="watershed-compass">{t("watershed.legend.northUp")}</span>
      </figcaption>
      {interactive && (
        <p className="lesson-note watershed-keys">
          {t("watershed.map.keys", { east: formatNumber(cursor[0], 0), north: formatNumber(cursor[1], 0) })}
        </p>
      )}
    </figure>
  );
}
