// The explore step's state, readout and picture (#1219).

import { useState } from "react";
import { formatNumber, t } from "../i18n";
import { HOT_ROCK_C, dryMeltC, meltStart, risingTempC, wetMeltC, type RisingKind } from "./meltingCurve";
import { atAxis, waterAboveRockKm, type Guide, type Site } from "./meltingModel";
import type { SceneProps } from "./Scene";

export interface ExploreState {
  depthKm: number;
  offsetC: number;
  wet: boolean;
  markerKm: number;
}

export function useExplore(guide: Guide) {
  const [state, setState] = useState<ExploreState>({ depthKm: guide.rise_start_depth_km, offsetC: 0, wet: false, markerKm: 0 });
  const set = (patch: Partial<ExploreState>) => setState((s) => ({ ...s, ...patch }));
  return [state, set] as const;
}

// The readout and picture for the chosen place.
export function exploreScene(site: Site, guide: Guide, state: ExploreState): { scene: SceneProps; message: string } {
  if (site.kind === "trench") {
    const depth = guide.hot_rock_depth_km;
    const water = waterAboveRockKm(site);
    const temp = HOT_ROCK_C + state.offsetC;
    const curve = state.wet ? wetMeltC(depth, water)! : dryMeltC(depth, water);
    const melting = temp >= curve;
    return {
      scene: {
        site, wet: state.wet, marker: { xKm: state.markerKm, label: t("melting.scene.yourVolcano") },
        rock: { xKm: site.target_x_km!, depthKm: depth, melting, tempC: temp },
      },
      message: t(melting ? "melting.hot.melts" : "melting.hot.solid", { depth: formatNumber(depth) }),
    };
  }
  const kind = site.kind as RisingKind;
  const top = atAxis(site, "plate_base_depth_km");
  const water = atAxis(site, "surface_depth_km");
  const depth = Math.min(guide.rise_start_depth_km, Math.max(top, state.depthKm));
  const found = meltStart(kind, water, top, guide.rise_start_depth_km, state.offsetC);
  const message = found.kind === "solid" ? t("melting.readout.solid")
    : t(found.kind === "already" ? "melting.readout.already" : "melting.readout.crosses", { depth: formatNumber(found.depthKm) });
  const temp = risingTempC(kind, depth, state.offsetC);
  return {
    scene: {
      site, rise: { kind, fromKm: guide.rise_start_depth_km, offsetC: state.offsetC },
      rock: { xKm: 0, depthKm: depth, melting: temp >= dryMeltC(depth, water), tempC: temp },
    },
    message,
  };
}
