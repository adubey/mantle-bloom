// The last step (#1219): any stored place, with its depth, temperature, water or volcano marker to change.

import { LessonSlider } from "../Control";
import { formatNumber, t } from "../i18n";
import type { ExploreState } from "./exploreModel";
import { atAxis, slabDepthAt, type Guide, type Site } from "./meltingModel";

export function ExploreControls({ site, guide, state, set, message }: {
  site: Site; guide: Guide; state: ExploreState; set: (patch: Partial<ExploreState>) => void; message: string;
}) {
  const marker = site.kind === "trench" ? slabDepthAt(site.slab!, state.markerKm) : null;
  return (
    <>
      {site.kind !== "trench" && (
        <LessonSlider label={t("melting.slider.depth")} tip={t("melting.slider.depthTip")} unit="km" signed={false}
          min={Math.ceil(atAxis(site, "plate_base_depth_km"))} max={guide.rise_start_depth_km} step={1}
          value={Math.round(Math.max(Math.ceil(atAxis(site, "plate_base_depth_km")), state.depthKm))}
          onChange={(depthKm) => set({ depthKm })} />
      )}
      <LessonSlider label={t("melting.slider.temperature")} tip={t("melting.slider.temperatureTip")} unit="°C"
        min={-200} max={200} step={25} value={state.offsetC} onChange={(offsetC) => set({ offsetC })} />
      {site.kind === "trench" && (
        <>
          <label className="melting-switch">
            <input type="checkbox" checked={state.wet} onChange={(e) => set({ wet: e.target.checked })} />
            {t("melting.water.label")}
          </label>
          <LessonSlider label={t("melting.slider.marker")} tip={t("melting.slider.markerTip")} unit="km" signed={false}
            min={0} max={Math.floor(site.marker_max_km!)} step={1} value={state.markerKm} onChange={(markerKm) => set({ markerKm })} />
          <p className="lesson-note" role="status">{t("melting.marker.depth", { depth: formatNumber(marker!) })}</p>
        </>
      )}
      <p role="status">{message}</p>
    </>
  );
}
