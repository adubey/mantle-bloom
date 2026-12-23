import { useCallback, useEffect, useRef, useState } from "react";
import { API_BASE, fetchWorlds, saveWorld, type WorldRecord } from "./api";
import { DATA_SOURCES_URL } from "./DataCredit";
import { downloadBlob } from "./download";
import FullVersionPreview, { BillingActionButton } from "./FullVersionPreview";
import Legend from "./Legend";
import MapCanvas from "./MapCanvas";
import { ViewPicker } from "./OverlayControls";
import type { MapOverlay } from "./mapOverlays";
import { climateMessage, effectiveMapView, effectiveOverlays, resolveClimateAvailability, viewNeedsClimate } from "./climateAvailability";
import { isClimateUnavailableError } from "./apiResponse";
import { useMapOverlayImages } from "./useMapOverlayImages";
import ProgressBar from "./ProgressBar";
import { groupName, phaseLinks } from "./phaseInfo";
import { createPhaseDwellQueue } from "./phaseDwell";
import {
  fetchPublicState,
  fetchPublicWorlds,
  publicPreviewUrl,
  PublicStepRefused,
  renderPublicOverlay,
  renderPublicWorld,
  stepPublicWorld,
  warmPublicWorld,
  type PublicState,
  type PublicView,
  type PublicWorldListing,
} from "./publicApi";
import { worldIdFromSearch, type WorldId } from "./worldRoutes";
import { IDENTITY_ROTATION, type Mat3 } from "./rotation";
import { useSession } from "./session";

// The logged-out viewer at /view (#373): the shared world in Eckert IV, elevation and biome
// only, with a "Views" choice of one climate or plate-boundary overlay over it (#1132),
// plus a fixed-size step limited per browser. /demo/view previews this UI locally;
// everything else is the full app at /, and the server enforces the API split.

const REPO_URL = "https://github.com/adubey/mantle-bloom";
const COFFEE_URL = "https://buymeacoffee.com/mantlebloom";
const MAX_DISPLAY_WIDTH = 1100;
// The Eckert IV map's aspect, same as the full app's 1100x611 frame.
const ASPECT = 611 / 1100;
const RENDER_SCALE = 2;
const PAGE_GUTTER = 16;
const noop = () => {};
const POLL_RETRY_MS = 5000;
// How often the world list itself re-polls: new, newly public, or newly live
// worlds show up in the picker without a reload (#597). Cheap and infrequent
// on purpose -- revision changes on the open world still stream through the
// long poll below, and a websocket would be new infra for data nobody needs
// within milliseconds.
const WORLDS_POLL_MS = 15000;
const DEMO_STEP_PAUSE_MS = 1000;
const isDemo = window.location.pathname.replace(/\/+$/, "") === "/demo/view";

function GitHubIcon() {
  return (
    <svg aria-hidden="true" viewBox="0 0 16 16" width="16" height="16" fill="currentColor" style={{ verticalAlign: "-3px", marginRight: 5 }}>
      <path d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38l-.01-1.49c-2.23.49-2.7-.95-2.7-.95-.36-.92-.89-1.16-.89-1.16-.73-.5.06-.49.06-.49.8.06 1.22.82 1.22.82.72 1.21 1.88.86 2.34.66.07-.52.28-.86.51-1.06-1.78-.2-3.64-.89-3.64-3.96 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82a7.65 7.65 0 0 1 4 0c1.53-1.03 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.28.82 2.15 0 3.08-1.87 3.76-3.65 3.96.29.25.54.73.54 1.48l-.01 2.19c0 .21.15.46.55.38A8.01 8.01 0 0 0 16 8c0-4.42-3.58-8-8-8Z" />
    </svg>
  );
}

function StepIcon() {
  return (
    <svg aria-hidden="true" viewBox="0 0 16 16" width="20" height="20" fill="currentColor">
      <polygon points="2,2 11,8 2,14" />
      <rect x="12" y="2" width="2.5" height="12" rx="0.5" />
    </svg>
  );
}

function StepButton({
  onClick,
  stepping,
  exhausted,
  hasProgress,
  stepYears,
}: {
  onClick: () => void;
  stepping: boolean;
  exhausted: boolean;
  hasProgress: boolean;
  stepYears: number;
}) {
  const disabled = stepping || exhausted;
  const label = stepping ? (hasProgress ? "Stepping..." : "Preparing...") : "Step";
  const yearsLabel = `Advance ${stepYears.toLocaleString("en-US")} years`;
  return (
    <button
      onClick={onClick}
      disabled={disabled}
      title={yearsLabel}
      aria-label={`Step — ${yearsLabel}`}
      style={{
        display: "inline-flex",
        alignItems: "center",
        gap: 8,
        padding: "8px 16px",
        fontSize: 16,
        fontWeight: 600,
        lineHeight: 1,
        borderRadius: 6,
        background: disabled ? "#1f2538" : "#22863a",
        border: disabled ? "1px solid #333" : "1px solid #2ea043",
        color: disabled ? "#8b8fa3" : "#ffffff",
      }}
    >
      <StepIcon />
      <span>{label}</span>
    </button>
  );
}

function useDisplayWidth(): number {
  const measure = () => Math.min(MAX_DISPLAY_WIDTH, window.innerWidth - 2 * PAGE_GUTTER);
  const [width, setWidth] = useState(measure);
  useEffect(() => {
    // The render is re-requested only on a view or world change, not per resize: the canvas
    // just scales the existing frame.
    const onResize = () => setWidth(measure());
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);
  return width;
}

function formatMillionYears(years: number): string {
  return `${(years / 1e6).toFixed(1)} Million years`;
}

function refusalMessage(err: unknown): string {
  if (err instanceof PublicStepRefused && err.status === 503) {
    return "The world is busy with another run right now. Try again in a moment.";
  }
  return `Advance failed: ${err instanceof Error ? err.message : String(err)}`;
}

// The learn-more links for the phase a step is in (#801), as on the full app's run overlay.
// Reserves one line's height while hidden so ProgressBar below doesn't shift vertically.
function PhaseLinks({ phase }: { phase: string | null }) {
  const links = phaseLinks(phase);
  if (links.length === 0) return <div style={{ fontSize: 12, minHeight: 18 }} aria-hidden="true" />;
  return (
    <div style={{ fontSize: 12, minHeight: 18 }}>
      <span style={{ opacity: 0.7 }}>Learn more: </span>
      {links.map((link, i) => (
        <span key={link.url}>
          {i > 0 && " · "}
          <a href={link.url} target="_blank" rel="noreferrer">{link.label}</a>
        </span>
      ))}
    </div>
  );
}

// Keep "Learn more" links visible for ~1s per phase so fast steps on small maps stay clickable.
function useLearnMorePhase(phase: string | null | undefined, dwellMs?: number): string | null {
  const [displayed, setDisplayed] = useState<string | null>(null);
  const controllerRef = useRef<ReturnType<typeof createPhaseDwellQueue> | null>(null);

  useEffect(() => {
    const controller = createPhaseDwellQueue({ onPhaseChange: setDisplayed, dwellMs });
    controllerRef.current = controller;
    return () => {
      controller.dispose();
      controllerRef.current = null;
    };
  }, [dwellMs]);

  useEffect(() => {
    controllerRef.current?.update(phase);
  }, [phase]);

  return displayed;
}

function StepProgressPanel({
  stepProgress,
  dwellMs,
}: {
  stepProgress: PublicState["step_progress"];
  dwellMs?: number;
}) {
  const learnMorePhase = useLearnMorePhase(stepProgress?.phase, dwellMs);
  if (!stepProgress && !learnMorePhase) return null;
  return (
    <div style={{ marginBottom: 12 }}>
      <PhaseLinks phase={learnMorePhase} />
      {stepProgress && (
        <div style={{ marginTop: 4 }}>
          <ProgressBar
            label="Advance in progress"
            text={`Advance in progress: ${stepProgress.group ? `${groupName(stepProgress.group)} · ` : ""}${stepProgress.phase}`}
            fraction={stepProgress.fraction}
          />
        </div>
      )}
    </div>
  );
}

function AllowanceNote({ state, demo = false }: { state: PublicState; demo?: boolean }) {
  if (demo) {
    return state.steps_remaining === 0 ? <span role="status">Out of advances for this world.</span> : null;
  }
  if (state.steps_remaining === null) return <span style={{ opacity: 0.7 }}>Unlimited advances (signed in)</span>;
  if (state.steps_remaining > 0) {
    return (
      <span style={{ opacity: 0.7 }}>
        {state.steps_remaining} of {state.step_limit} advances left in this browser
      </span>
    );
  }
  return (
    <span role="status">
      You've used all {state.step_limit} of this browser's advances.{" "}
      <a href={REPO_URL}><GitHubIcon />GitHub</a> to run your own worlds.
    </span>
  );
}

// Whoever already has the full app (the owner, a paid user, or a local run) doesn't need it advertised,
// except on /demo/view, which exists to show them the logged-out page.
function FullVersionTeaser() {
  const session = useSession();
  // Wait for /auth/session on /view so admin/paid users don't get a flash of the open preview.
  if (!isDemo && (!session || session.admin || session.user?.tier === "paid")) return null;
  const canManage = Boolean(session?.user && (session.user.tier === "paid" || session.user.manage_subscription));
  return (
    <FullVersionPreview
      repoUrl={REPO_URL}
      apiBase={API_BASE}
      billingAvailable={Boolean(session?.billing_available && !isDemo)}
      signedIn={Boolean(session?.user)}
      manageSubscription={canManage}
    />
  );
}

function AccountLink() {
  const [billingSuccess] = useState(() => new URLSearchParams(window.location.search).get("billing") === "success");
  const session = useSession(billingSuccess);

  useEffect(() => {
    if (!billingSuccess) return;
    const url = new URL(window.location.href);
    if (url.searchParams.has("billing")) {
      url.searchParams.delete("billing");
      window.history.replaceState(null, "", `${url.pathname}${url.search}${url.hash}`);
    }
  }, [billingSuccess]);

  // Always offered once the session state is known: on a server without login configured
  // the /login page explains the setup (#626), instead of /view silently having no login
  // entry at all.
  if (isDemo || !session || session.admin) return null;
  // A signed-in user (#929, #945): identity, optional billing action, and sign-out.
  if (session.user) {
    const canManage = Boolean(session.user.tier === "paid" || session.user.manage_subscription);
    const statusLabel =
      session.user.tier === "paid"
        ? " (Paid)"
        : session.user.manage_subscription
          ? " (Payment issue)"
          : billingSuccess
            ? " (Activating…)"
            : "";
    return (
      <div style={{ display: "inline-flex", alignItems: "center", gap: 8 }}>
        <span style={{ opacity: 0.7 }}>
          {session.user.name ?? "Signed in"}
          {statusLabel} ·
        </span>
        {session.user.tier === "paid" && <a href="/">Open app</a>}
        {session.billing_available && <BillingActionButton apiBase={API_BASE} manage={canManage} />}
        <form method="post" action={`${API_BASE}/logout`} style={{ margin: 0 }}>
          <button type="submit">Sign out</button>
        </form>
      </div>
    );
  }
  return <a href={`${API_BASE}/login`}>Sign in</a>;
}

// Preserved worlds for a signed-in free (downgraded/past-due) user (#1022):
// list owned worlds with a .bloom export action alongside the billing re-subscribe entry.
function PreservedWorldsPanel() {
  const session = useSession();
  const [worlds, setWorlds] = useState<WorldRecord[]>([]);
  const [exportingId, setExportingId] = useState<WorldId | null>(null);
  const [exportError, setExportError] = useState<string | null>(null);

  const isSignedInFree = Boolean(!isDemo && session?.user && session.user.tier !== "paid");
  useEffect(() => {
    if (!isSignedInFree) {
      setWorlds([]);
      return;
    }
    let cancelled = false;
    fetchWorlds().then(
      ({ worlds: list }) => {
        if (!cancelled) setWorlds(list);
      },
      (err) => {
        if (!cancelled) console.warn("Failed to load saved worlds:", err);
      },
    );
    return () => {
      cancelled = true;
    };
  }, [isSignedInFree]);

  if (!isSignedInFree || worlds.length === 0) return null;

  const canManage = Boolean(session?.user?.manage_subscription);
  async function handleExport(world: WorldRecord) {
    if (!world.summary) return;
    setExportingId(world.world_id);
    setExportError(null);
    try {
      const blob = await saveWorld(world.world_id);
      downloadBlob(blob, `mantle-bloom-seed${world.summary.seed}-${Math.round(world.summary.elapsed_years)}y.bloom`);
    } catch (err) {
      setExportError(err instanceof Error ? err.message : "Export failed");
    } finally {
      setExportingId(null);
    }
  }

  return (
    <section
      aria-label="Your saved worlds"
      style={{
        border: "1px solid #2e3446",
        background: "#161a24",
        borderRadius: 8,
        padding: "12px 16px",
        marginBottom: 16,
      }}
    >
      <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: 8, marginBottom: 8 }}>
        <strong>Your saved worlds</strong>
        <span style={{ opacity: 0.75, fontSize: 14 }}>
          Read/export only while your subscription is inactive.
        </span>
        {session?.billing_available && (
          <span style={{ marginLeft: "auto" }}>
            <BillingActionButton
              apiBase={API_BASE}
              manage={canManage}
              label={canManage ? "Manage subscription" : "Re-subscribe"}
            />
          </span>
        )}
      </div>
      <ul style={{ listStyle: "none", margin: 0, padding: 0, display: "grid", gap: 6 }}>
        {worlds.map((w) => (
          <li key={w.world_id} style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <span>
              <strong>{w.name}</strong>
              <span style={{ opacity: 0.75 }}>
                {w.summary ? ` · ${formatMillionYears(w.summary.elapsed_years)} elapsed` : " (empty)"}
              </span>
            </span>
            {w.summary && (
              <button
                type="button"
                disabled={exportingId === w.world_id}
                onClick={() => void handleExport(w)}
                style={{ marginLeft: "auto" }}
              >
                {exportingId === w.world_id ? "Exporting…" : "Export .bloom"}
              </button>
            )}
          </li>
        ))}
      </ul>
      {exportError && (
        <p role="alert" style={{ color: "#ff9b9b", margin: "8px 0 0", fontSize: 13 }}>
          {exportError}
        </p>
      )}
    </section>
  );
}

// Which public world to show (#563, #597): `?world=<id>`, the only live world
// when one is running, or else the first listed one, with a picker when there
// are several.
function usePublicWorldId(): { worlds: PublicWorldListing[] | null; worldId: WorldId | null; selectWorld: (id: WorldId | null) => void } {
  const [worlds, setWorlds] = useState<PublicWorldListing[] | null>(null);
  const [worldId, setWorldId] = useState<WorldId | null>(() => worldIdFromSearch(window.location.search));

  const selectWorld = useCallback((id: WorldId | null) => {
    setWorldId(id);
    const url = new URL(window.location.href);
    if (id) url.searchParams.set("world", id);
    else url.searchParams.delete("world");
    window.history.replaceState(null, "", `${url.pathname}${url.search}${url.hash}`);
  }, []);

  // Applies the selection rules to a freshly fetched list: keep watching the
  // selected world (a new live world only joins the picker, never steals the
  // view), and otherwise open on a listed world straight away -- every public
  // world's image is pre-rendered on the server (#658), so there is no reason
  // to show an empty page under a picker that already displays a world.
  const adoptFromList = useCallback(
    (list: PublicWorldListing[]) => {
      const urlId = worldIdFromSearch(window.location.search);
      if (urlId && list.some((w) => w.world_id === urlId)) return;
      if (list.length === 0) {
        selectWorld(null);
        return;
      }
      // The owner's default world wins over every heuristic (#755): it is
      // the planet /view exists to show, with its image kept ready.
      const chosen = list.find((w) => w.is_default);
      if (chosen) {
        selectWorld(chosen.world_id);
        return;
      }
      // No selection and exactly one live world: adopt it, so /view opens on
      // the planet that is currently stepping (#597).
      const live = list.filter((w) => w.running);
      if (!urlId && live.length === 1) {
        selectWorld(live[0].world_id);
        return;
      }
      // Otherwise the first listed world: with no selection, the one the picker
      // shows; with an unknown, private, or deleted one, a fallback instead of a
      // blank page (#563 S8).
      selectWorld(list[0].world_id);
    },
    [selectWorld],
  );

  useEffect(() => {
    fetchPublicWorlds().then(
      ({ worlds: list }) => {
        setWorlds(list);
        adoptFromList(list);
      },
      () => {},
    );
  }, [adoptFromList]);

  // Re-polls the world list so worlds created, published, or started elsewhere
  // show up in the picker without a reload. Skipped while the tab is hidden.
  useEffect(() => {
    const timer = window.setInterval(() => {
      if (document.hidden) return;
      fetchPublicWorlds().then(
        ({ worlds: list }) => {
          setWorlds(list);
          adoptFromList(list);
        },
        () => {},
      );
    }, WORLDS_POLL_MS);
    return () => window.clearInterval(timer);
  }, [adoptFromList]);

  return { worlds, worldId, selectWorld };
}

export default function Viewer({ learnMoreDwellMs }: { learnMoreDwellMs?: number } = {}) {
  const { worlds, worldId, selectWorld } = usePublicWorldId();

  return (
    <main
      style={{
        fontFamily: "system-ui, sans-serif",
        color: "#e6e8ef",
        maxWidth: MAX_DISPLAY_WIDTH,
        margin: "0 auto",
        padding: `24px ${PAGE_GUTTER}px`,
      }}
    >
      <header style={{ display: "flex", alignItems: "flex-start", gap: 12, marginBottom: 12 }}>
        <div style={{ flex: 1, minWidth: 0 }}>
          <h1 style={{ fontSize: 22, margin: 0 }}>Mantle-Bloom</h1>
          <p style={{ opacity: 0.7, margin: "2px 0 0" }}>Geophysics-aware random worldbuilder.</p>
        </div>
        <div style={{ display: "flex", flexDirection: "column", alignItems: "flex-end", gap: 2, flexShrink: 0 }}>
          <a href={REPO_URL}><GitHubIcon />Source (GitHub)</a>
          <a href={COFFEE_URL} target="_blank" rel="noreferrer">☕ Buy me a coffee</a>
          <a href={DATA_SOURCES_URL} target="_blank" rel="noreferrer">Data sources</a>
          <AccountLink />
        </div>
      </header>
      <PreservedWorldsPanel />
      {worlds && worlds.length > 1 && (
        <label style={{ display: "block", marginBottom: 12 }}>
          World{" "}
          <select value={worldId ?? ""} onChange={(e) => selectWorld(e.target.value)} aria-label="World">
            {worlds.map((w) => (
              <option key={w.world_id} value={w.world_id}>
                {w.name}
                {w.running ? " ● live" : ""} · {formatMillionYears(w.elapsed_years)}
              </option>
            ))}
          </select>
        </label>
      )}
      {!worldId && worlds && worlds.length === 0 && <p>No world has been generated yet. Check back later.</p>}
      {worlds === null && (
        <div style={{ padding: "48px 0", textAlign: "center" }}>
          <span className="run-spinner" role="status" aria-label="Loading" />
        </div>
      )}
      {worldId && <WorldView key={worldId} worldId={worldId} learnMoreDwellMs={learnMoreDwellMs} />}
      <FullVersionTeaser />
    </main>
  );
}

// The "Views" choice that shows the shared map with nothing over it (#1132).
const BASE_VIEW_LABELS: Record<PublicView, string> = {
  combined: "Elevation & biome",
  elevation: "Elevation",
  biome: "Biome",
};

// The owner's shared presentation every viewer of a world sees (#755): the
// same map view and orientation, served from the one cached image.
// With no current climate (GitHub #1295) the biome-bearing views fall back to Elevation, derived
// here from the world's own availability so a guest step that changes it takes effect in the same
// update as the new revision, never one fetch later.
function sharedPresentation(state: PublicState | null): { view: PublicView; rotation: Mat3 } {
  const availability = resolveClimateAvailability(state?.world?.climate_availability, null);
  return {
    view: effectiveMapView(state?.view ?? "combined", availability) as PublicView,
    rotation: state?.rotation?.length === 9 ? state.rotation : IDENTITY_ROTATION,
  };
}

// One public world's page: its state, stepping, and map (#563).
function WorldView({ worldId, learnMoreDwellMs }: { worldId: WorldId; learnMoreDwellMs?: number }) {
  const [state, setState] = useState<PublicState | null>(null);
  const { view, rotation: sharedRotation } = sharedPresentation(state);
  // A value key for the orientation: every poll response deserializes a fresh
  // array, so depending on the array itself would re-download the PNG on
  // progress-only answers whose orientation never changed (review on #756).
  const rotationKey = sharedRotation.join(",");
  const [image, setImage] = useState<string | null>(null);
  // The view the image on screen was drawn for. A failed fetch for a different view must not leave
  // that image up under the new view's legend (the biome map under Elevation, #1295).
  const shownViewRef = useRef<PublicView | null>(null);
  const warmRequested = useRef(false);
  const [stepping, setStepping] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const displayWidth = useDisplayWidth();
  const displayHeight = Math.round(displayWidth * ASPECT);
  const mapWrapperRef = useRef<HTMLDivElement>(null);
  const revision = state?.world?.revision ?? null;
  const snapshotFirst = Boolean(state?.snapshot_first);
  const loaded = state !== null;
  // The phase cursor of the last answer, sent with each poll (#801).
  const progressSeqRef = useRef<number | undefined>(undefined);
  // This viewer's own overlays over the shared map (#1132). Off at first, so the first paint is
  // the cached map alone (#658); each one turned on is a separately cached server image.
  const [savedOverlays, setSavedOverlays] = useState<MapOverlay[]>([]);
  const climateAvailability = resolveClimateAvailability(state?.world?.climate_availability, null);
  const climateNote = climateMessage(climateAvailability, "guest");
  const overlays = effectiveOverlays(savedOverlays, climateAvailability);
  const renderWidth = MAX_DISPLAY_WIDTH * RENDER_SCALE;
  const renderHeight = Math.round(MAX_DISPLAY_WIDTH * ASPECT) * RENDER_SCALE;
  const overlayImages = useMapOverlayImages(
    revision === null ? null : `${worldId}|${rotationKey}|${climateAvailability}`,
    revision ?? "",
    overlays,
    (layer) => renderPublicOverlay(worldId, layer, renderWidth, renderHeight),
    // A "no climate" refusal is the world's state, which the picker already shows.
    (err) => { if (!isClimateUnavailableError(err)) setError(String(err)); },
  );

  useEffect(() => {
    let cancelled = false;
    fetchPublicState(worldId, undefined, undefined, isDemo).then(
      (s) => {
        if (cancelled) return;
        progressSeqRef.current = s.progress_seq;
        setState(s);
      },
      (err) => {
        if (!cancelled) setError(String(err));
      },
    );
    return () => {
      cancelled = true;
    };
  }, [worldId]);

  // Follow the selected public world: a long poll that answers when anyone
  // (another viewer, or the owner) changes it, so this page re-renders
  // without stepping itself (#374). Restarted on every revision change,
  // including this viewer's own steps. A poll answer that only carries new
  // step progress (same revision) still commits: that is the wait progress
  // bar's live feed (#653). So does a rename or a run starting or stopping (#711).
  const followKeyRef = useRef<string | null>(null);
  useEffect(() => {
    if (!loaded) return;
    const seen = revision ?? "";
    const controller = new AbortController();
    let timer: number | undefined;
    const poll = () => {
      fetchPublicState(worldId, seen, controller.signal, isDemo, progressSeqRef.current).then(
        (next) => {
          progressSeqRef.current = next.progress_seq;
          const followKey = JSON.stringify([
            next.name, next.running, next.view, next.rotation, next.step_progress ?? null, next.world?.climate_availability ?? null,
          ]);
          const sameRevision = (next.world?.revision ?? "") === seen;
          if (sameRevision && followKey === followKeyRef.current) {
            poll();
            return;
          }
          followKeyRef.current = followKey;
          setState(next);
          // Only a new revision restarts this effect; otherwise keep following (#711).
          if (sameRevision) poll();
        },
        () => {
          // Back off on errors (server restarting, network blip) rather than spinning.
          if (!controller.signal.aborted) timer = window.setTimeout(poll, POLL_RETRY_MS);
        },
      );
    };
    poll();
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [loaded, revision, worldId]);

  // The biome image goes the moment the shared view falls back to terrain, not when the
  // terrain replacing it lands: for that wait it would sit under the wrong legend (#1295).
  useEffect(() => {
    const shown = shownViewRef.current;
    if (shown !== null && viewNeedsClimate(shown) && !viewNeedsClimate(view)) {
      shownViewRef.current = null;
      setImage(null);
    }
  }, [view]);

  useEffect(() => {
    if (revision === null) return;
    const controller = new AbortController();
    let objectUrl: string | undefined;
    const load = async () => {
      setError(null);
      if (snapshotFirst) {
        const response = await fetch(publicPreviewUrl(worldId, revision, view, rotationKey), { signal: controller.signal });
        if (response.ok) {
          const blob = await response.blob();
          if (controller.signal.aborted) return;
          objectUrl = URL.createObjectURL(blob);
          shownViewRef.current = view;
          setImage(objectUrl);
          return;
        }
      }
      const render = await renderPublicWorld(worldId, view, MAX_DISPLAY_WIDTH * RENDER_SCALE, Math.round(MAX_DISPLAY_WIDTH * ASPECT) * RENDER_SCALE);
      if (!controller.signal.aborted) {
        shownViewRef.current = view;
        setImage(`data:image/png;base64,${render.image_base64}`);
      }
    };
    void load().catch((err) => {
      if (controller.signal.aborted) return;
      if (shownViewRef.current !== view) setImage(null);
      setError(String(err));
    });
    return () => {
      controller.abort();
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
    // rotationKey: a changed shared orientation re-fetches, since the cached
    // image on screen is the old orientation's (#755).
  }, [view, revision, worldId, rotationKey, snapshotFirst]);

  const warmAfterPaint = useCallback((source: string) => {
    if (!source.startsWith("blob:") || warmRequested.current) return;
    warmRequested.current = true;
    void warmPublicWorld(worldId).catch(() => {});
  }, [worldId]);

  const step = useCallback(async () => {
    if (revision === null) return;
    setStepping(true);
    setNotice(null);
    setError(null);
    try {
      const result = await stepPublicWorld(worldId, revision, isDemo);
      setState((s) => s && {
        ...s, world: result.world, steps_remaining: result.steps_remaining, ...(result.view ? { view: result.view } : {}),
      });
      if (!result.computed) setNotice("The world had already changed, so you're caught up to it for free.");
    } catch (err) {
      if (err instanceof PublicStepRefused && err.status === 429) {
        setState((s) => s && { ...s, steps_remaining: 0 });
      } else {
        setError(refusalMessage(err));
      }
    } finally {
      setStepping(false);
    }
  }, [revision, worldId]);

  const exhausted = state?.steps_remaining === 0;

  useEffect(() => {
    if (!isDemo || revision === null || stepping || exhausted) return;
    const timer = window.setTimeout(() => void step(), DEMO_STEP_PAUSE_MS);
    return () => window.clearTimeout(timer);
  }, [exhausted, revision, stepping, step]);

  if (state && !state.world) return <p>This world is no longer public. Check back later.</p>;
  // A failed fetch used to fall through to a blank page, swallowing the message (#563 S8).
  if (!state?.world) {
    if (error) return <p role="alert" style={{ color: "#ff9b9b" }}>{error}</p>;
    // The first fetch hasn't landed: a spinner, not a blank page (#658).
    return (
      <div style={{ padding: "48px 0", textAlign: "center" }}>
        <span className="run-spinner" role="status" aria-label="Loading" />
      </div>
    );
  }
  const worldState = state.world;
  return (
    <>
      <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: 12, marginBottom: 12 }}>
        <span>
          <strong>{state.name}</strong>
          <span style={{ opacity: 0.7 }}> · {formatMillionYears(worldState.elapsed_years)} elapsed</span>
        </span>
        {state.running && <span style={{ color: "#7dffa8" }}>● Live</span>}
        <div style={{ display: "flex", flexDirection: "column", alignItems: "flex-end", gap: 4, marginLeft: "auto", textAlign: "right" }}>
          {!isDemo && (
            <StepButton
              onClick={step}
              stepping={stepping}
              exhausted={exhausted}
              hasProgress={Boolean(state.step_progress)}
              stepYears={state.step_years}
            />
          )}
          <AllowanceNote state={state} demo={isDemo} />
        </div>
      </div>
      {notice && <p style={{ opacity: 0.8 }}>{notice}</p>}
      <StepProgressPanel stepProgress={state.step_progress} dwellMs={learnMoreDwellMs} />
      {climateNote && <p role="status" style={{ fontSize: 12, opacity: 0.75, margin: "0 0 6px" }}>{climateNote}</p>}
      <ViewPicker
        overlays={overlays}
        // One radio choice at a time, so a pick replaces the saved one outright: a hidden climate
        // overlay must not come back beside it, or override an explicit "nothing" (#1295).
        onChange={setSavedOverlays}
        baseLabel={BASE_VIEW_LABELS[view]}
        climateMessage={climateNote}
      />
      <div ref={mapWrapperRef}>
        <MapCanvas
          imageUrl={image}
          onImagePainted={warmAfterPaint}
          width={MAX_DISPLAY_WIDTH * RENDER_SCALE}
          height={Math.round(MAX_DISPLAY_WIDTH * ASPECT) * RENDER_SCALE}
          displayWidth={displayWidth}
          displayHeight={displayHeight}
          projection="eckert4"
          rotation={sharedRotation}
          onRotationPreview={noop}
          onRotationCommitted={noop}
          alphaEncodedIds
          interactionDisabled
          overlayImages={overlayImages}
        />
      </div>
      <Legend
        mapView={view}
        projection="eckert4"
        width={MAX_DISPLAY_WIDTH * RENDER_SCALE}
        height={Math.round(MAX_DISPLAY_WIDTH * ASPECT) * RENDER_SCALE}
        displayWidth={displayWidth}
        displayHeight={displayHeight}
        mapWrapperRef={mapWrapperRef}
        hasWorld
        overlays={overlays}
      />
      {error && <p role="alert" style={{ color: "#ff9b9b" }}>{error}</p>}
    </>
  );
}
