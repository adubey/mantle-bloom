// Modal for picking a 1,000 x 1,000 km patch around colliding plates on a loaded `.bloom` save.

import { useMemo, useState } from "react";
import type { BloomPreview } from "./rangeApi";
import { MAP_KM } from "./rangeFrame";

const KM_PER_DEG_LAT = 111.32;
const VIEW_W = 960;
const VIEW_H = 480;

function latLonToXY(latDeg: number, lonDeg: number): [number, number] {
  const x = ((lonDeg + 180) / 360) * VIEW_W;
  const y = ((90 - latDeg) / 180) * VIEW_H;
  return [x, y];
}

function xyToLatLon(x: number, y: number): [number, number] {
  const lon = (x / VIEW_W) * 360 - 180;
  const lat = 90 - (y / VIEW_H) * 180;
  return [Math.max(-89, Math.min(89, lat)), Math.max(-180, Math.min(180, lon))];
}

function patchBox(latDeg: number, lonDeg: number): { x: number; y: number; w: number; h: number } {
  const latSpan = MAP_KM / KM_PER_DEG_LAT;
  const cosLat = Math.max(Math.cos((latDeg * Math.PI) / 180), 0.15);
  const lonSpan = Math.min(MAP_KM / (KM_PER_DEG_LAT * cosLat), 360);
  const [cx, cy] = latLonToXY(latDeg, lonDeg);
  const w = (lonSpan / 360) * VIEW_W;
  const h = (latSpan / 180) * VIEW_H;
  return { x: cx - w / 2, y: cy - h / 2, w, h };
}

export default function BloomPickerModal(props: {
  preview: BloomPreview;
  mapUrl: string;
  busy: boolean;
  onCancel: () => void;
  onConfirm: (latDeg: number, lonDeg: number, resolutionM: number) => void;
}) {
  const { preview, mapUrl, busy, onCancel, onConfirm } = props;
  const initial = useMemo(() => {
    const pick = preview.collisions[0];
    return pick ? { lat: pick.lat_deg, lon: pick.lon_deg } : { lat: 0, lon: 0 };
  }, [preview]);
  const [center, setCenter] = useState(initial);
  const [resolution, setResolution] = useState(1000);
  const box = patchBox(center.lat, center.lon);

  const handleMapClick = (event: React.MouseEvent<SVGSVGElement>) => {
    const rect = event.currentTarget.getBoundingClientRect();
    const x = ((event.clientX - rect.left) / rect.width) * VIEW_W;
    const y = ((event.clientY - rect.top) / rect.height) * VIEW_H;
    const [lat, lon] = xyToLatLon(x, y);
    setCenter({ lat, lon });
  };

  return (
    <div className="range-modal-backdrop" role="dialog" aria-modal="true" aria-label="Select patch from .bloom save">
      <div className="range-modal">
        <div className="range-modal-header">
          <h2>Select a 1,000 × 1,000 km patch from .bloom save</h2>
          <button type="button" onClick={onCancel} disabled={busy}>Close</button>
        </div>
        <p className="range-modal-meta">
          Seed {preview.seed} · {(preview.elapsed_years / 1e6).toFixed(1)} Myr · {preview.plate_count} plates ·{" "}
          <span className="range-dot-continental">●</span> {preview.continental_collision_count} continental collisions ·{" "}
          <span className="range-dot-oceanic">●</span> {preview.collision_count - preview.continental_collision_count} oceanic convergent
        </p>

        <div className="range-bloom-map">
          <img src={mapUrl} alt="Loaded .bloom world elevation map" width={VIEW_W} height={VIEW_H} />
          <svg
            viewBox={`0 0 ${VIEW_W} ${VIEW_H}`}
            className="range-bloom-overlay"
            onClick={handleMapClick}
          >
            {preview.collisions.map((c, i) => {
              const [x, y] = latLonToXY(c.lat_deg, c.lon_deg);
              return (
                <circle
                  key={`${c.plate_a}-${c.plate_b}-${i}`}
                  cx={x}
                  cy={y}
                  r={c.continental ? 3.2 : 2.1}
                  fill={c.continental ? "#ff5a36" : "#ffb703"}
                  fillOpacity={c.continental ? 0.9 : 0.65}
                />
              );
            })}
            <rect
              x={box.x}
              y={box.y}
              width={box.w}
              height={box.h}
              fill="rgba(138, 180, 248, 0.18)"
              stroke="#ffffff"
              strokeWidth={2}
            />
          </svg>
        </div>

        <div className="range-modal-footer">
          <span>
            Centre: {center.lat.toFixed(1)}°, {center.lon.toFixed(1)}° (click the map to move the box)
          </span>
          <label>
            Grid spacing
            <select value={resolution} onChange={(e) => setResolution(Number(e.target.value))}>
              <option value={500}>500 m (slow)</option>
              <option value={1000}>1 km</option>
              <option value={2000}>2 km (fast)</option>
            </select>
          </label>
          <button type="button" disabled={busy} onClick={() => onConfirm(center.lat, center.lon, resolution)}>
            {busy ? "Loading patch…" : "Load patch into /range"}
          </button>
        </div>
      </div>
    </div>
  );
}
