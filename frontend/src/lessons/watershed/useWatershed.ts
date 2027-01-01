// Data hook for the watershed lesson (#1223). Steps 1-5 load in a single GET /public/lessons/watershed
// request; Step 6 (Explore) calls /public/lessons/watershed/basin with stale-response protection.

import { useCallback, useEffect, useRef, useState } from "react";
import { API_BASE } from "../../api";
import { decodeBytes } from "../bytes";
import { t } from "../i18n";
import type {
  BasinNullReason,
  GuidedOutletEntry,
  GuidedOutletId,
  WatershedBasin,
  WatershedBudget,
  WatershedLand,
} from "./watershedModel";

interface BudgetBody {
  area_km2: number;
  rain_km3_yr: number;
  snow_km3_yr: number;
  precip_km3_yr: number;
  evap_km3_yr: number;
  river_km3_yr: number;
  river_m3_s: number;
  lake_km3: number;
  glacier_water_km3: number;
  residual_rel: number;
}

interface BasinBody {
  outlet: { row: number; col: number; east_km: number; north_km: number; guided_id: GuidedOutletId | null } | null;
  reason: BasinNullReason | null;
  overlay_base64: string | null;
  budgets: Record<string, BudgetBody> | null;
}

interface LandBody {
  n: number;
  dx_km: number;
  rain_stops: number[];
  maps: Record<string, string>;
  stage_maps?: Record<string, string>;
  flow_dir_b64: string;
  guided_outlets: Array<{
    id: GuidedOutletId;
    row: number;
    col: number;
    east_km: number;
    north_km: number;
    basin: BasinBody;
  }>;
}

function parseBudget(b: BudgetBody): WatershedBudget {
  return {
    areaKm2: b.area_km2,
    rainKm3Yr: b.rain_km3_yr,
    snowKm3Yr: b.snow_km3_yr,
    precipKm3Yr: b.precip_km3_yr,
    evapKm3Yr: b.evap_km3_yr,
    riverKm3Yr: b.river_km3_yr,
    riverM3S: b.river_m3_s,
    lakeKm3: b.lake_km3,
    glacierWaterKm3: b.glacier_water_km3,
    residualRel: b.residual_rel,
  };
}

function parseBasin(b: BasinBody): WatershedBasin {
  const budgets: Record<string, WatershedBudget> | null = b.budgets
    ? Object.fromEntries(Object.entries(b.budgets).map(([k, v]) => [k, parseBudget(v)]))
    : null;
  return {
    outlet: b.outlet
      ? {
          row: b.outlet.row,
          col: b.outlet.col,
          eastKm: b.outlet.east_km,
          northKm: b.outlet.north_km,
          guidedId: b.outlet.guided_id,
        }
      : null,
    reason: b.reason,
    overlayUrl: b.overlay_base64 ? `data:image/png;base64,${b.overlay_base64}` : null,
    budgets,
  };
}

function parseLand(body: LandBody): WatershedLand {
  const maps: Record<string, string> = Object.fromEntries(
    Object.entries(body.maps).map(([k, v]) => [k, `data:image/jpeg;base64,${v}`]),
  );
  const rawStages = body.stage_maps;
  const fallback = maps["100"] ?? Object.values(maps)[0] ?? "";
  const stageMaps = {
    dry: rawStages?.dry ? `data:image/jpeg;base64,${rawStages.dry}` : fallback,
    rain: rawStages?.rain ? `data:image/jpeg;base64,${rawStages.rain}` : fallback,
    lakes: rawStages?.lakes ? `data:image/jpeg;base64,${rawStages.lakes}` : fallback,
    snow: rawStages?.snow ? `data:image/jpeg;base64,${rawStages.snow}` : fallback,
  };
  const guidedOutlets: GuidedOutletEntry[] = body.guided_outlets.map((g) => ({
    id: g.id,
    row: g.row,
    col: g.col,
    eastKm: g.east_km,
    northKm: g.north_km,
    basin: parseBasin(g.basin),
  }));
  return {
    n: body.n,
    dxKm: body.dx_km,
    rainStops: body.rain_stops,
    maps,
    stageMaps,
    flowDir: decodeBytes(body.flow_dir_b64),
    guidedOutlets,
  };
}

export interface WatershedApi {
  land(): Promise<WatershedLand>;
  basin(eastKm: number, northKm: number): Promise<WatershedBasin>;
}

export const watershedApi: WatershedApi = {
  async land() {
    const res = await fetch(`${API_BASE}/public/lessons/watershed`);
    if (!res.ok) throw new Error(t("error.serverStatus", { status: res.status }));
    return parseLand((await res.json()) as LandBody);
  },
  async basin(eastKm: number, northKm: number) {
    const url = `${API_BASE}/public/lessons/watershed/basin?east=${encodeURIComponent(eastKm)}&north=${encodeURIComponent(northKm)}`;
    const res = await fetch(url);
    if (!res.ok) throw new Error(t("error.serverStatus", { status: res.status }));
    return parseBasin((await res.json()) as BasinBody);
  },
};

export interface WatershedView {
  land: WatershedLand | null;
  error: string | null;
  retry: () => void;
  exploreBasin: WatershedBasin | null;
  exploreBusy: boolean;
  exploreError: string | null;
  exploreNullReason: BasinNullReason | null;
  lookupExplore: (eastKm: number, northKm: number) => void;
  retryExplore: () => void;
}

export function useWatershed(api: WatershedApi = watershedApi): WatershedView {
  const [land, setLand] = useState<WatershedLand | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);

  const [exploreBasin, setExploreBasin] = useState<WatershedBasin | null>(null);
  const [exploreBusy, setExploreBusy] = useState(false);
  const [exploreError, setExploreError] = useState<string | null>(null);
  const [exploreNullReason, setExploreNullReason] = useState<BasinNullReason | null>(null);
  const seqRef = useRef(0);
  const lastQueryRef = useRef<[number, number] | null>(null);
  const aliveRef = useRef(true);

  useEffect(() => {
    aliveRef.current = true;
    return () => {
      aliveRef.current = false;
    };
  }, []);

  useEffect(() => {
    let live = true;
    api.land().then(
      (got) => {
        if (live && aliveRef.current) {
          setLand(got);
          setError(null);
        }
      },
      (err) => {
        if (live && aliveRef.current) setError(String(err));
      },
    );
    return () => {
      live = false;
    };
  }, [api, attempt]);

  const retry = useCallback(() => {
    setError(null);
    setAttempt((n) => n + 1);
  }, []);

  const lookupExplore = useCallback((eastKm: number, northKm: number) => {
    lastQueryRef.current = [eastKm, northKm];
    const mySeq = ++seqRef.current;
    setExploreBusy(true);
    setExploreError(null);
    setExploreNullReason(null);
    api.basin(eastKm, northKm).then(
      (got) => {
        if (!aliveRef.current || mySeq !== seqRef.current) return;
        setExploreBusy(false);
        if (got.outlet === null) {
          // Keep the last valid basin on screen while showing why this click was refused.
          setExploreNullReason(got.reason ?? "no_river");
        } else {
          setExploreNullReason(null);
          setExploreBasin(got);
        }
      },
      (err) => {
        if (!aliveRef.current || mySeq !== seqRef.current) return;
        setExploreBusy(false);
        setExploreError(String(err));
      },
    );
  }, [api]);

  const retryExplore = useCallback(() => {
    const q = lastQueryRef.current;
    if (q) lookupExplore(q[0], q[1]);
  }, [lookupExplore]);

  return {
    land,
    error,
    retry,
    exploreBasin,
    exploreBusy,
    exploreError,
    exploreNullReason,
    lookupExplore,
    retryExplore,
  };
}
