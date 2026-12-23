import { API_BASE, type WorldId } from "./api";
import { asJson } from "./apiResponse";
import { publicWorldBase } from "./worldRoutes";
import type { MapOverlayLayer } from "./mapOverlays";
import type { ClimateAvailability } from "./climateAvailability";

// The logged-out viewer's routes (backend app/main.py's /public/worlds/*,
// app/public_view.py, #373, #563). Each addresses one world the owner marked
// public. The allowance rides on an HttpOnly cookie, which a same-origin fetch
// sends by default; it is per browser across all public worlds.

export type PublicView = "elevation" | "biome" | "combined";

export interface PublicWorld {
  revision: string;
  seed: number;
  elapsed_years: number;
  // Whether the world has a current climate (GitHub #1295); absent from a server that predates
  // it. The map falls back to Elevation and the climate overlays are disabled unless "available".
  climate_availability?: ClimateAvailability;
}

export interface PublicWorldListing extends PublicWorld {
  world_id: WorldId;
  name: string;
  // Whether this world's run loop is on: live worlds list even when private (#597).
  running: boolean;
  // The owner's chosen landing world: /view opens on it first (#755).
  is_default: boolean;
}

export interface PublicStepProgress {
  fraction: number;
  phase: string;
  // The phase's "<bar>/<group>" from the backend's trace spans (#801); null for a generator's own line.
  group?: string | null;
}

export interface PublicState {
  // The planet's name, on the state itself so /view can always show it (#711).
  name: string;
  // The shared presentation every viewer of this world sees (#755): the
  // owner's map view and orientation (9 row-major floats).
  view: PublicView;
  rotation: number[];
  is_default: boolean;
  world: PublicWorld | null;
  // Whether the selected world's run loop is on (#597).
  running: boolean;
  // null: unlimited (the owner, viewing /view).
  steps_remaining: number | null;
  step_limit: number;
  step_years: number;
  // A guest step computing right now, whoever triggered it: the wait progress
  // bar's live position, or null when no step is running (#653).
  step_progress: PublicStepProgress | null;
  // A counter that moves on every phase change; sent back with the next long poll so a change
  // landing between two polls is answered at once (#801).
  progress_seq?: number;
  snapshot_first?: boolean;
}

export interface PublicStepResult {
  world: PublicWorld;
  // False when the world had already moved on, or another viewer's step was running, and this
  // request was served that result without computing (or charging) anything.
  computed: boolean;
  steps_remaining: number | null;
  // The shared view for the world as it now is (a step can bring the climate back, which changes it).
  view?: PublicState["view"];
}

// A step the server refused with a status the viewer explains: 429 (allowance spent) or 503
// (the owner is using the world).
export class PublicStepRefused extends Error {
  readonly status: number;
  constructor(status: number) {
    super(`step refused (${status})`);
    this.status = status;
  }
}

export function fetchPublicWorlds(): Promise<{ worlds: PublicWorldListing[] }> {
  return fetch(`${API_BASE}/public/worlds`).then(asJson<{ worlds: PublicWorldListing[] }>);
}

// With `after` (the revision on screen), the server holds the request until the
// addressed world moves past it or ~25 s pass, so every viewer follows other
// viewers' steps (#374).
export function fetchPublicState(worldId: WorldId, after?: string, signal?: AbortSignal, guestDemo = false, progress?: number): Promise<PublicState> {
  const params = new URLSearchParams();
  if (after !== undefined) params.set("after", after);
  if (guestDemo) params.set("guest_demo", "true");
  if (progress !== undefined) params.set("progress", String(progress));
  const encoded = params.toString();
  const query = encoded ? `?${encoded}` : "";
  return fetch(`${publicWorldBase(API_BASE, worldId)}/world${query}`, { signal }).then(asJson<PublicState>);
}

export function renderPublicWorld(worldId: WorldId, view: PublicView, width: number, height: number): Promise<PublicWorld & { image_base64: string }> {
  const params = new URLSearchParams({ view, width: String(width), height: String(height) });
  return fetch(`${publicWorldBase(API_BASE, worldId)}/render?${params}`).then(asJson<PublicWorld & { image_base64: string }>);
}

// One overlay layer (#1132) of the world's shared presentation, a transparent PNG the viewer
// composites over the shared map; the server renders each once per revision.
export function renderPublicOverlay(worldId: WorldId, layer: MapOverlayLayer, width: number, height: number): Promise<PublicWorld & { image_base64: string }> {
  const params = new URLSearchParams({ layer, width: String(width), height: String(height) });
  return fetch(`${publicWorldBase(API_BASE, worldId)}/overlay?${params}`).then(asJson<PublicWorld & { image_base64: string }>);
}

export function publicPreviewUrl(worldId: WorldId, revision: string, view: PublicView, rotation: string): string {
  const params = new URLSearchParams({ revision, view, rotation });
  return `${publicWorldBase(API_BASE, worldId)}/preview.png?${params}`;
}

export function warmPublicWorld(worldId: WorldId): Promise<Response> {
  return fetch(`${publicWorldBase(API_BASE, worldId)}/warm`, { method: "POST" });
}

export async function stepPublicWorld(worldId: WorldId, revision: string, guestDemo = false): Promise<PublicStepResult> {
  const query = guestDemo ? "?guest_demo=true" : "";
  const resp = await fetch(`${publicWorldBase(API_BASE, worldId)}/step${query}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ revision }),
  });
  if (resp.status === 429 || resp.status === 503) throw new PublicStepRefused(resp.status);
  return asJson<PublicStepResult>(resp);
}
