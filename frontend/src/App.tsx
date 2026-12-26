import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import "./index.css";
import {
  animateWorld, attachAnimationStream, fetchAnimationFrame, parseRecordingFrame, uploadAnimationFrame, createWorld, deleteWorld, dismissAnimationResult, fetchAnimationRecovery, fetchControls, fetchDebugScenarios, fetchEarthquakes, fetchElevationPointAt, fetchFaults, fetchLakes, fetchNodeAt, fetchPlates, fetchPointSample, fetchRivers, fetchRunState, fetchStats, fetchStatsHistory, fetchSuggestedName, fetchVolcanoes, fetchWorldSummary, fetchWorlds, generateDebugWorld, generateWorld, patchWorld, renderWorld, setRunState, stopAnimation, suggestPaintPlates, updateControls, worldLabel,
  RunStateRefused, TUNING_MULTIPLIER_KEYS, isTessellatedView, linesFromClientRender, tessellatedField,
} from "./api";
import type {
  AnimateProgress, AnimateResponse, AnimationRecovery, AtmosphereMode, ControlsState, DebugScenario, EarthquakeSummary, ElevationPointResponse, FaultSummary, FaultSystemSummary, LakeAtResponse, LakeSummary, MapRiverSegments, MapView, NodeAtResponse, PlanetDiagnostics, PlanetLiveControls, PlanetLiveKey, PlanetValues, PlateSummary, PointSample, Projection, RenderResponse, RiverSummary, Segment, SplitMethod, StopMode, TuningKey, TuningMultipliers, ViewerView, VolcanoSummary, WorldRecord, WorldStats, WorldSummary,
} from "./api";
import {
  clearAnimationOverlayCollapsed,
  formatStepDuration,
  readAnimationOverlayCollapsed,
  writeAnimationOverlayCollapsed,
} from "./animationOverlayPrefs";
import { withWorldId, worldIdFromSearch, type WorldId } from "./worldRoutes";
import MapCanvas from "./MapCanvas";
import MantleCrossSection from "./MantleCrossSection";
// three.js comes with it, so only the tessellated views load that chunk.
const TessellatedMap = lazy(() => import("./TessellatedMap"));
const createGlFrameRenderer = () => import("./tessellatedFrameRenderer").then((m) => m.createGlFrameRenderer);
import GlobeSelector from "./GlobeSelector";
import PaintTab from "./PaintTab";
import type { PaintedPlanet } from "./plateLabels";
import PlateInspector from "./PlateInspector";
import type { InspectorViewProps } from "./InspectorCanvas";
import RiverInspector from "./RiverInspector";
import { isVisibleRiver } from "./riverVisibility";
import LakeInspector from "./LakeInspector";
import PlatesAndFaults from "./PlatesAndFaults";
import type { PlatesLayers } from "./PlatesAndFaults";
import EventConsole from "./EventConsole";
import StatsModal from "./StatsModal";
import ControlsModal from "./ControlsModal";
import TimeSettingsModal from "./TimeSettingsModal";
import AdvancedSettingsModal from "./AdvancedSettingsModal";
import SolarSystemConfigModal from "./SolarSystemConfig";
import { isSolarSystemModified } from "./solarSystemMath";
import FileModal from "./FileModal";
import ManageWorldsModal from "./ManageWorldsModal";
import AnimationModal from "./AnimationModal";
import AnimationStoppedModal, { type FailedAnimation } from "./AnimationStoppedModal";
import SaveAnimationModal from "./SaveAnimationModal";
import Legend from "./Legend";
import { OverlayPicker, TessellatedLinePicker } from "./OverlayControls";
import { appClimateAvailability, climateMessage, effectiveMapView, effectiveOverlays, mergeOverlayChange, viewNeedsClimate } from "./climateAvailability";
import { createTessellatedRecorder, type TessellatedRecorder } from "./tessellatedRecorder";
import { GLOBE_FOV_DEG, initialDistance } from "./globeCamera";
import {
  normalizeOverlays, overlayForLegacyView, supportsOverlays, withLineOverlay, withScalarOverlay, type MapOverlay,
} from "./mapOverlays";
import {
  DEFAULT_PERSISTED_TESSELLATED_LINES, normalizePersistedTessellatedLines, tessellatedLinesFor,
  type PersistedTessellatedLines, type TessellatedLines,
} from "./tessellatedLines";
import { displayLatLonAt, type TessellatedCamera } from "./tessellatedPicking";
import { DEFAULT_MAP_VIEW, migratedMapView, VIEW_COOKIE_VERSION } from "./viewDefaults";
import { useMapOverlayImages } from "./useMapOverlayImages";
import { isClimateUnavailableError } from "./apiResponse";
import MeasureOverlay from "./MeasureOverlay";
import ProgressBar from "./ProgressBar";
import RunOverlay from "./RunOverlay";
import { groupName, PLAYING_FALLBACK_PHASE, playingPhaseView } from "./phaseInfo";
import ModalShell from "./ModalShell";
import AdminSession from "./AdminSession";
import { isDebugUiEnabled, useSession } from "./session";
import ProbePopup from "./ProbePopup";
import DataCredit from "./DataCredit";
import { PREMADE_WORLDS } from "./premadeWorlds";
import { CRATON_LEGEND_LABEL, faultKindForLegendLabel, highlightTargetFor } from "./legendData";
import { centerOfRotation, IDENTITY_ROTATION, rotationForCenter } from "./rotation";
import type { Mat3 } from "./rotation";
import { getCookie, setCookie } from "./cookies";
import { saveRecordedVideo } from "./download";
import {
  DEFAULT_AXIAL_TILT_DEG, DEFAULT_GLACIER_MAX_SUBSTEPS, DEFAULT_GLACIER_STEP_YEARS, DEFAULT_GLACIER_STOP_MODE,
  DEFAULT_KEEP_LAND_OFF_POLES, DEFAULT_LAKE_MAX_SUBSTEPS, DEFAULT_LAKE_STEP_YEARS,
  DEFAULT_LAKE_STOP_MODE, DEFAULT_SIMULATE_GLACIER_MARCH, DEFAULT_SPLIT_METHOD,
  DEFAULT_GROUNDWATER_SHARE, DEFAULT_PLANET_VALUES, DEFAULT_STEP_YEARS, DEFAULT_TUNING, freshWorldControls,
} from "./uiDefaults";
import { maxSubstepsBound } from "./timeSettings";

// The map is displayed at DISPLAY_WIDTH x DISPLAY_HEIGHT (CSS pixels, unchanged from
// before), but the image requested from the server is RENDER_SCALE times bigger -- a
// sharper, retina-style render at the same on-screen size, rather than a bigger map.
// Whether the page was loaded with ?deb in the URL -- gates a cluster of developer-only UI:
// the Generate World dialog's "Debugging Worlds" tab (see backend debug_worlds.py), the Event
// Console and corner-notch log side panels, and the "Debug >" group of Map View choices.
// Without it, none of that is present at all (not just disabled), so an ordinarily-generated
// world's sidebar/dialogs stay uncluttered by default. Read once at module load (this is a
// browser-only SPA bundle, so `window` is always available) since it's a one-time flag for the
// whole page load, not something that changes while the app is open. Works identically on the
// packaged prod server and the dev/debug server -- it only ever looks at the URL the browser
// actually loaded, never which backend is serving it.
const HAS_DEB_PARAM = new URLSearchParams(window.location.search).has("deb");

// How often the World list re-polls itself (see the worlds effect below): new,
// renamed, published, or newly running worlds show up without a reload (#597).
// Infrequent on purpose -- selection changes stream through their own effects.
const WORLDS_POLL_MS = 15000;
// How often a playing tab asks the server which phase its step is in (#801).
const RUN_PHASE_POLL_MS = 1500;

// Current page URL with the `deb` flag added (bare `deb`, no value) -- target of the
// sidebar's "Debug..." link. Preserves any existing query params and the hash;
// `&deb` when there is already a query string, `?deb` when there is not.
function debugUrl(): string {
  const url = new URL(window.location.href);
  if (url.searchParams.has("deb")) return url.href;
  const hash = url.hash;
  url.hash = "";
  const separator = url.search ? "&" : "?";
  return `${url.href}${separator}deb${hash}`;
}

const DISPLAY_WIDTH = 1100;
const DISPLAY_HEIGHT = 611;
const RENDER_SCALE = 2;
const RENDER_WIDTH = DISPLAY_WIDTH * RENDER_SCALE;
const RENDER_HEIGHT = DISPLAY_HEIGHT * RENDER_SCALE;
// Plate/lake/glacier step & stop defaults live in uiDefaults.ts (#1007).
// After a failed long poll of the run status, wait this long before asking again.
const RUN_POLL_RETRY_MS = 2000;
// Percent, matching backend app/plates.py's DEFAULT_CONTINENTAL_FRACTION/DEFAULT_LAND_FRACTION.
const DEFAULT_CONTINENTAL_PERCENT = 70;
const DEFAULT_LAND_PERCENT = 29;
// Percent, matching backend app/geology.py's own default (0, a fully barren starting world --
// see geology.seed_initial_soil).
const DEFAULT_INITIAL_SOIL_MATURITY_PERCENT = 0;
// The Generate dialog's single "Detail" control, driving both backend app/plates.py's
// NODE_DENSITY_CHOICES/DEFAULT_NODE_DENSITY (elevation point density) and app/climate.py's
// CLIMATE_DENSITY_CHOICES/DEFAULT_CLIMATE_DENSITY (climate & biome resolution) together --
// the two share the same discrete multiplier set, so one dial covers both rather than
// asking the user to reason about two separately. A discrete set, not a free-form slider,
// since there's no continuous unit for "how many points/cells," only "how many times as
// many." "Very Low" is the coarsest, fastest option; the default ("Standard") is one step
// short of the finest. "High" is the exception to the "one dial, one multiplier" rule above:
// it trades more cost for sharper detail unevenly -- 1.5x Standard's point density but 2x its
// climate-grid resolution -- so it carries its own `climateDensity` override (see
// climateDensityForDetail below) instead of reusing `value` as both.
const DETAIL_CHOICES: { value: number; label: string; climateDensity?: number }[] = [
  { value: 6, label: "High", climateDensity: 8 },
  { value: 4, label: "Standard" },
  { value: 2, label: "Medium" },
  { value: 1, label: "Low" },
  { value: 0.5, label: "Very Low" },
];
const DEFAULT_DETAIL = 4;
// node_density and climate_density (see DETAIL_CHOICES' own comment) agree for every choice
// except "High", which asks for more climate resolution than point density -- look up its
// override, falling back to `detail` itself (node_density == climate_density) everywhere else.
function climateDensityForDetail(detail: number): number {
  return DETAIL_CHOICES.find((d) => d.value === detail)?.climateDensity ?? detail;
}

function planetValuesFromControls(controls: ControlsState): PlanetValues {
  return {
    planetRadiusKm: controls.planet_radius_km,
    surfaceGravityMS2: controls.surface_gravity_m_s2,
    atmospherePressureBar: controls.atmosphere_pressure_bar,
    greenhouseOpticalDepth: controls.greenhouse_optical_depth,
    atmosphereMode: controls.atmosphere_mode ?? DEFAULT_PLANET_VALUES.atmosphereMode,
    co2Ppm: controls.co2_ppm ?? DEFAULT_PLANET_VALUES.co2Ppm,
    backgroundPressureBar: controls.background_pressure_bar ?? DEFAULT_PLANET_VALUES.backgroundPressureBar,
    groundAlbedoShort: controls.ground_albedo_short ?? DEFAULT_PLANET_VALUES.groundAlbedoShort,
    groundAlbedoLong: controls.ground_albedo_long ?? DEFAULT_PLANET_VALUES.groundAlbedoLong,
    vegetationAlbedoShort: controls.vegetation_albedo_short ?? DEFAULT_PLANET_VALUES.vegetationAlbedoShort,
    vegetationAlbedoLong: controls.vegetation_albedo_long ?? DEFAULT_PLANET_VALUES.vegetationAlbedoLong,
    oceanAlbedoShort: controls.ocean_albedo_short ?? DEFAULT_PLANET_VALUES.oceanAlbedoShort,
    oceanAlbedoLong: controls.ocean_albedo_long ?? DEFAULT_PLANET_VALUES.oceanAlbedoLong,
    snowAlbedoShort: controls.snow_albedo_short ?? DEFAULT_PLANET_VALUES.snowAlbedoShort,
    snowAlbedoLong: controls.snow_albedo_long ?? DEFAULT_PLANET_VALUES.snowAlbedoLong,
    iceAlbedoShort: controls.ice_albedo_short ?? DEFAULT_PLANET_VALUES.iceAlbedoShort,
    iceAlbedoLong: controls.ice_albedo_long ?? DEFAULT_PLANET_VALUES.iceAlbedoLong,
    waterInventoryMultiplier: controls.water_inventory_multiplier,
    solarMultiplier: controls.solar_multiplier,
    starTemperatureK: controls.star_temperature_k,
    obliquityWobbleDeg: controls.obliquity_wobble_deg,
    obliquityWobblePeriodYears: controls.obliquity_wobble_period_years,
    moonCount: controls.moon_count,
    moonSizeEarthMoons: controls.moon_size_earth_moons,
    dayLengthHours: controls.day_length_hours,
    yearLengthEarthYears: controls.year_length_earth_years,
  };
}
// MIN_PLATES matches backend app/plates.py's MIN_AUTO_PLATES; the manual slider deliberately
// runs past the auto (seed-based) MAX_AUTO_PLATES (20) up to 40, so a hand-picked value can be
// denser than "Auto" would ever choose. The backend puts no upper clamp on an explicit
// num_plates; ids past 20 just wrap the 20-colour PLATE_PALETTE (cosmetic only).
const MIN_PLATES = 8;
const MAX_PLATES = 40;
const DEFAULT_PLATES = 14;
// The Advanced-settings "Voronoi points" slider -- the total number of Voronoi seed points the
// plate tiling scatters before merging cells down to the chosen plate count (see backend
// lithosphere_plate.generate_plates' voronoi_points param). Higher makes plate outlines
// lumpier/less convex (and, for a sketch-driven world, makes the continental/oceanic boundary
// hug the drawn coastline more tightly -- see DEFAULT_VORONOI_POINTS_SKETCH below); lower makes
// them smoother/coarser. Max was 10,000 (down to 2,000, see issue #128): VoronoiPreview.tsx's
// client-side preview does a brute-force O(240x120xpoints) scan that got noticeably slow near
// the old max.
const MIN_VORONOI_POINTS = 8;
const MAX_VORONOI_POINTS = 2000;
// Default for "random" (procedural, no sketch) worlds.
const DEFAULT_VORONOI_POINTS_RANDOM = 500;
// Default for sketch-driven worlds ("Human-made" and "Premade worlds", including Pangaea) --
// the new max. A sketch's land/sea comes from the drawing itself, but only for nodes whose
// plate is already continental/oceanic to begin with (see lithosphere_plate.generate_plates);
// that continental/oceanic boundary is a Voronoi cell boundary between the sketch-placed sites,
// not the sketch's own outline, so more points (smaller cells) makes generated coastlines
// resemble the actual drawing much more closely instead of clipping/filling past a coarse,
// blobby plate boundary.
const DEFAULT_VORONOI_POINTS_SKETCH = MAX_VORONOI_POINTS;
// Matching backend app/world.py's World.sea_level_m/World.solar_multiplier defaults.
const DEFAULT_SEA_LEVEL_M = 0;
const DEFAULT_SOLAR_MULTIPLIER = 1;
// Matching backend app/world.py's World.ice_age_period_years default -- 0 == no ice-age cycle.
const DEFAULT_ICE_AGE_PERIOD_YEARS = 0;
// Tuning, glacier-march and split-method UI defaults live in uiDefaults.ts
// (#1007); they diverge from the backend model defaults on purpose, UI only.
// Matching backend app/world.py's World.simulate_plate_movement/World.simulate_climate_biomes
// defaults -- both on, i.e. a normal full simulation.
const DEFAULT_SIMULATE_PLATE_MOVEMENT = true;
const DEFAULT_SIMULATE_CLIMATE_BIOMES = true;
// Matching backend app/world.py's World.fault_deformation_mode default. "fault" localises
// plate-boundary deformation onto fault lines (faults spawn boundary-hugging, so the
// collision zone still deforms -- as fault-tracking ridges rather than one smooth swell);
// "boundary" is the pre-faults-rework behaviour (smooth uplift/rift bands at the polygon
// edge); "both" runs the boundary bands plus the scaled-up fault relief. See faults.py /
// lithosphere_plate.deform_columns.
const DEFAULT_FAULT_DEFORMATION_MODE = "fault";
// Off by default for an ordinarily-generated/loaded world -- see World.debug_diagnostics.
const DEFAULT_DEBUG_DIAGNOSTICS = false;

function randomSeed(): number {
  return Math.floor(Math.random() * 1_000_000_000);
}

function formatLatLon(latDeg: number, lonDeg: number): string {
  const latDir = latDeg >= 0 ? "N" : "S";
  const lonDir = lonDeg >= 0 ? "E" : "W";
  return `${Math.abs(latDeg).toFixed(1)}°${latDir}, ${Math.abs(lonDeg).toFixed(1)}°${lonDir}`;
}

// Pre-fills the center-edit popup's lat/lon inputs (see handleOpenCenterEdit) at full
// precision but without the visual noise of trailing zeros -- 12.5 rather than 12.5000, but
// 2.0 rather than a bare 2 (still reads as a decimal field, not truncated to an int). Only
// used to populate the fields when the popup opens; once open, the user's own typing is kept
// as raw text untouched (see centerEditValue's own comment) and never re-run through this.
function formatCoordForEdit(deg: number): string {
  return deg.toFixed(4).replace(/(\.\d*?)0+$/, "$1").replace(/\.$/, ".0");
}

function isIdentityRotation(rotation: Mat3): boolean {
  return rotation.every((v, i) => v === IDENTITY_ROTATION[i]);
}

// Persists the map's view state (projection/mapView/rotation/overlays) across a browser refresh --
// these three are otherwise pure client-local React state (see the `rotation` field's own
// comment above), so without this a refresh would silently reset the view to its defaults
// even when /worlds/{world_id}/summary below finds the same world still sitting in server memory. Kept
// as its own small cookie rather than folded into anything server-side since it's display
// state, not simulation state -- same reasoning `rotation` itself already gets.
const VIEW_COOKIE_NAME = "mantle-bloom-view";
const MAP_VIEW_CHOICES = new Set<MapView>([

  "crossSection", "elevation", "platesDetail", "speckle", "biome", "combined",
  "resources", "soilQuality", "geomorph", "elevReason", "overlapAge", "nodeAge", "plateInspector", "riverInspector", "lakeInspector", "platesAndFaults", "hc", "hm", "craton", "plumes", "combinedTessellated", "elevationTessellated", "biomeTessellated",
]);
const PROJECTION_CHOICES = new Set<Projection>(["behrmann", "eckert4", "globe"]);
// The Map View select's "Debug >" optgroup (see the HAS_DEB_PARAM comment above) -- kept as its own
// set so a restored VIEW_COOKIE_NAME cookie pointing at one of these can be sanitized back to
// the default when the page loads without ?deb, rather than landing on a view whose picker
// option is no longer there to switch away from.
const DEBUG_MAP_VIEWS = new Set<MapView>([
  "platesDetail", "speckle", "platesAndFaults", "geomorph", "elevReason", "overlapAge", "nodeAge",
  "plateInspector", "riverInspector", "lakeInspector", "hc", "hm", "craton", "plumes",
]);

interface ViewCookie {
  projection: Projection;
  mapView: MapView;
  rotation: Mat3;
  // The map overlays (#1132, see mapOverlays.ts); absent in cookies written before them.
  overlays: MapOverlay[];
  // Tessellated WebGL line toggles (#1159, see tessellatedLines.ts).
  tessellatedLines: PersistedTessellatedLines;
}

function loadViewCookie(): ViewCookie | null {
  const raw = getCookie(VIEW_COOKIE_NAME);
  if (!raw) return null;
  try {
    const parsed = JSON.parse(raw);
    // A view that's an overlay since #1132 (Temperature, Wind, ...) opens as that overlay over
    // Elevation & Biome, rather than dropping the whole saved view.
    const legacyOverlay = overlayForLegacyView(parsed.mapView);
    if (legacyOverlay) {
      parsed.mapView = "combined";
      parsed.overlays = [...(Array.isArray(parsed.overlays) ? parsed.overlays : []), legacyOverlay];
    }
    // The single "3D Globe" view with its own field select, before the tessellated views.
    if (parsed.mapView === "globe3d") {
      parsed.mapView = parsed.globeField === "biome"
        ? "biomeTessellated"
        : parsed.globeField === "combined"
        ? "combinedTessellated"
        : "elevationTessellated";
    }
    parsed.mapView = migratedMapView(parsed.mapView, parsed.version);
    if (!PROJECTION_CHOICES.has(parsed.projection) || !MAP_VIEW_CHOICES.has(parsed.mapView)) return null;
    if (!Array.isArray(parsed.rotation) || parsed.rotation.length !== 9 || !parsed.rotation.every((v: unknown) => typeof v === "number" && Number.isFinite(v))) {
      return null;
    }
    return {
      projection: parsed.projection,
      mapView: parsed.mapView,
      rotation: parsed.rotation,
      overlays: normalizeOverlays(parsed.overlays),
      tessellatedLines: normalizePersistedTessellatedLines(parsed.tessellatedLines),
    };
  } catch {
    return null;
  }
}

// Read once at module load (this is a browser-only SPA bundle, so `document` is always
// available) rather than inside the component -- every useState initializer below just reads
// this same snapshot, so a page that never had a cookie set falls back to the same defaults
// it always used.
const initialView = loadViewCookie();

// The Human-made painting's part of the generate request: its land as bare base64 and its
// drawn plates (none without a painting).
function paintRequest(planet: PaintedPlanet | null) {
  if (!planet) return { paintImageBase64: null, paintPlates: null };
  return { paintImageBase64: planet.land.split(",", 2)[1] ?? null, paintPlates: planet.plates };
}

// oxlint-disable-next-line eslint/complexity -- over the cap when it was turned on; split it rather than add more
export default function App() {
  const [showGenerateDialog, setShowGenerateDialog] = useState(false);
  // "Random" (today's noise-driven generation, default) vs. "Human-made" (a painted or loaded
  // map, #1161) vs. "Premade worlds" (one of PREMADE_WORLDS' built-in coastline sketches) vs.
  // "Debugging Worlds" (see below) -- see PaintTab.tsx, backend app/painted_world.py and
  // app/worldsketch.py. sketchImageDataUrl is the premade pick, a full data URL (so it can
  // double as an <img> preview source), and paintedPlanet the Human-made painting (its land
  // and plate boundaries as data URLs, plus its plates); handleGenerate strips the
  // `data:image/png;base64,` prefix before sending. None of
  // "random"/"human"/"premade" resets on a successful Generate, so re-opening the dialog to
  // tweak the seed/detail keeps the same painting/pick around rather than discarding it.
  const [generateMode, setGenerateMode] = useState<"random" | "human" | "premade" | "debug">("random");
  const [sketchImageDataUrl, setSketchImageDataUrl] = useState<string | null>(null);
  const [paintedPlanet, setPaintedPlanet] = useState<PaintedPlanet | null>(null);
  const [paintCratons, setPaintCratons] = useState(true);
  // The selected Premade world's backendId (see premadeWorlds.ts) -- rides alongside
  // sketchImageDataUrl/seed to generateWorld's own premadeWorldId param so the backend can
  // ground plate placement/mantle convection in real data for Earth/Pangaea; null for Z&D
  // (and for every other tab, where it's simply unused).
  const [premadeWorldId, setPremadeWorldId] = useState<"earth" | "pangaea" | "got" | null>(null);
  const session = useSession();
  // ?deb / &deb is admin-only (#953): paid users get no debug UI even if they add it to the URL.
  const debugUi = isDebugUiEnabled(window.location.search, session);
  // "Debugging Worlds" tab (see backend debug_worlds.py) -- tiny scripted plate scenarios for
  // fast iteration on the gap-filling problem. The scenario list is fetched once (static,
  // server-authoritative so the frontend never hardcodes it) and the picker defaults to
  // whichever comes first.
  const [debugScenarios, setDebugScenarios] = useState<DebugScenario[]>([]);
  const [debugScenario, setDebugScenario] = useState<string>("");
  useEffect(() => {
    if (!debugUi) return; // "Debugging Worlds" tab is hidden without ?deb -- nothing to populate it with
    fetchDebugScenarios()
      .then((r) => {
        setDebugScenarios(r.scenarios);
        setDebugScenario((cur) => cur || r.scenarios[0]?.name || "");
      })
      .catch(() => {
        // Best-effort -- if this fails the "Debugging Worlds" tab just shows an empty picker;
        // every other Generate World tab is unaffected.
      });
  }, [debugUi]);
  const [showAdvancedSettings, setShowAdvancedSettings] = useState(false);
  const [showSolarSystemConfig, setShowSolarSystemConfig] = useState(false);
  const [seed, setSeed] = useState(randomSeed());
  const [cratonsFirst, setCratonsFirst] = useState(true);
  const [syntheticRelief, setSyntheticRelief] = useState(true);
  const [keepLandOffPoles, setKeepLandOffPoles] = useState(DEFAULT_KEEP_LAND_OFF_POLES);
  // The Generate World dialog's name field (blank: keep the record's name) and
  // Public checkbox: admin worlds default to public (#597); paid users opt in (#953).
  const [generateName, setGenerateName] = useState("");
  const [generatePublic, setGeneratePublic] = useState(false);
  const defaultGeneratePublic = Boolean(session?.admin);
  useEffect(() => {
    if (session) setGeneratePublic(Boolean(session.admin));
  }, [session]);
  const [continentalPercent, setContinentalPercent] = useState(DEFAULT_CONTINENTAL_PERCENT);
  const [landPercent, setLandPercent] = useState(DEFAULT_LAND_PERCENT);
  const [axialTiltDeg, setAxialTiltDeg] = useState(DEFAULT_AXIAL_TILT_DEG);
  const [detail, setDetail] = useState(DEFAULT_DETAIL);
  const [initialSoilMaturityPercent, setInitialSoilMaturityPercent] = useState(DEFAULT_INITIAL_SOIL_MATURITY_PERCENT);
  const [autoPlates, setAutoPlates] = useState(true);
  const [numPlates, setNumPlates] = useState(DEFAULT_PLATES);
  const [voronoiPoints, setVoronoiPoints] = useState(DEFAULT_VORONOI_POINTS_RANDOM);

  const [stepYears, setStepYears] = useState(DEFAULT_STEP_YEARS);
  const [projection, setProjection] = useState<Projection>(initialView?.projection ?? "eckert4");
  // Never start on a debug view before `session` resolves: a paid user visiting `/?deb`
  // with a debug view in their saved cookie must not fire a debug render on initial load.
  const [summary, setSummary] = useState<WorldSummary | null>(null);
  // The Controls toggle as the form shows it: an edit is a draft until the server applies it.
  const [simulateClimateBiomes, setSimulateClimateBiomes] = useState(DEFAULT_SIMULATE_CLIMATE_BIOMES);
  // The toggle as the server last *applied* it, and for which world. Availability follows this,
  // not the draft: an edit queued behind a recording must not change the map before it lands.
  const [appliedClimate, setAppliedClimate] = useState<{ worldId: WorldId | null; on: boolean } | null>(null);
  // Whether the world has a current climate (GitHub #1295): the server's word on the summary,
  // with the applied toggle consulted for a server that doesn't send it and while a turn-on has
  // not yet reached the summary. The biome-bearing views and the climate overlays are disabled
  // while it isn't "available"; what the user picked stays saved.
  const { availability: climateAvailability, settled: climateSettled } = appClimateAvailability(
    summary?.climate_availability, summary?.world_id ?? null, appliedClimate,
  );
  // What the status line says: nothing while a legacy server's world has no toggle to read yet.
  const climateNote = climateSettled ? climateMessage(climateAvailability) : null;
  // What disables the biome views, the climate overlays and hex export: any availability but
  // "available", settled or not, so none of them is usable in the unsettled window either.
  const climateGate = climateMessage(climateAvailability);
  const summaryRef = useRef(summary);
  summaryRef.current = summary;
  const [savedMapView, setMapView] = useState<MapView>(
    initialView && !DEBUG_MAP_VIEWS.has(initialView.mapView) ? initialView.mapView : DEFAULT_MAP_VIEW,
  );
  // The view actually drawn and requested; `savedMapView` is the user's choice, which
  // availability never rewrites (and the cookie keeps).
  const mapView = effectiveMapView(savedMapView, climateAvailability);
  // The saved view for handlers that work out the view for a *new* summary themselves: their
  // closure's `mapView` was derived from the previous summary.
  const savedMapViewRef = useRef(savedMapView);
  savedMapViewRef.current = savedMapView;
  // The view to draw for a summary just received, with the toggle the server reports for that same
  // world: the handlers that fetch a new summary use this instead of the closure's `mapView`, which
  // was derived from the one before it (#1295).
  const effectiveViewFor = useCallback(
    (s: WorldSummary, appliedOn: boolean | null): MapView =>
      effectiveMapView(
        savedMapViewRef.current,
        appClimateAvailability(s.climate_availability, s.world_id, appliedOn === null ? null : { worldId: s.world_id, on: appliedOn }).availability,
      ),
    [],
  );
  useEffect(() => {
    if (session?.admin && HAS_DEB_PARAM && initialView && DEBUG_MAP_VIEWS.has(initialView.mapView)) {
      setMapView(initialView.mapView);
    } else if (session && !session.admin && DEBUG_MAP_VIEWS.has(savedMapView)) {
      setMapView(DEFAULT_MAP_VIEW);
    }
  }, [session, savedMapView]);
  // Overlays on the Elevation/Biome/Combined maps (#1132): kept across view switches, drawn
  // only on those three views.
  const [savedMapOverlays, setSavedMapOverlays] = useState<MapOverlay[]>(initialView?.overlays ?? []);
  // The overlays drawn and requested: the saved ones without the climate ones while climate
  // isn't current. They return, as saved, when it is.
  const mapOverlays = useMemo(() => effectiveOverlays(savedMapOverlays, climateAvailability), [savedMapOverlays, climateAvailability]);
  const handleOverlaysChange = useCallback(
    (next: MapOverlay[]) => setSavedMapOverlays((prev) => mergeOverlayChange(prev, next, climateAvailability)),
    [climateAvailability],
  );
  const [persistedTessellatedLines, setPersistedTessellatedLines] = useState<PersistedTessellatedLines>(
    initialView?.tessellatedLines ?? DEFAULT_PERSISTED_TESSELLATED_LINES,
  );
  const tessellatedLines: TessellatedLines = useMemo(
    () => tessellatedLinesFor(persistedTessellatedLines, mapOverlays),
    [persistedTessellatedLines, mapOverlays],
  );
  const handleTessellatedLinesChange = useCallback((next: TessellatedLines) => {
    setPersistedTessellatedLines({
      rivers: next.rivers,
      coastline: next.coastline,
      graticule: next.graticule,
      plateMotion: next.plateMotion,
    });
    setSavedMapOverlays((prev) => {
      // The picker only ever saw the effective overlays, so change those and merge the result
      // back over the saved list (which keeps the climate ones hidden right now).
      let overlays = withScalarOverlay(effectiveOverlays(prev, climateAvailability), next.shading);
      for (const id of ["wind", "oceanCurrents", "plateBoundaries"] as const) {
        overlays = withLineOverlay(overlays, id, next[id]);
      }
      const merged = mergeOverlayChange(prev, overlays, climateAvailability);
      return merged.join() === prev.join() ? prev : merged;
    });
  }, [climateAvailability]);
  // The mesh field when a tessellated view (#1157) is shown, else null.
  const meshField = tessellatedField(mapView);
  // These controls describe only the cross-section's great-circle cut. Keep them independent
  // of the map projection/rotation state, and retain their values when switching views.
  const [crossSectionPlaneAngleDeg, setCrossSectionPlaneAngleDeg] = useState(0);
  const [crossSectionArcPosition, setCrossSectionArcPosition] = useState(0);
  const [crossSectionDepthKm, setCrossSectionDepthKm] = useState(350);
  const [crossSectionShowBoundaries, setCrossSectionShowBoundaries] = useState(false);
  const [crossSectionShowFaults, setCrossSectionShowFaults] = useState(false);
  const [crossSectionShowPlumes, setCrossSectionShowPlumes] = useState(false);
  const [crossSectionShowSlabs, setCrossSectionShowSlabs] = useState(true);
  // Local cache epoch: advance it after every operation that can change sampled section data.
  // The globes (see globeTexture.ts) key their world map on it too, and the tessellated views
  // (TessellatedMap.tsx) their mesh, so it is shared now despite the name.
  const [crossSectionWorldRevision, setCrossSectionWorldRevision] = useState(0);
  // A callback's closure over `mapView` is captured when its work *starts*, so if the map
  // mode changes while (say) a load is still in flight, its follow-up refresh would otherwise
  // render the world's new (stepped) state back in the old, now-stale map mode -- overwriting
  // whatever the mode change's own refresh (the effect below) just showed. This ref always
  // holds the current value, so the post-step refresh renders whatever mode is selected by the
  // time the step actually finishes, not whatever was selected when it started.
  const mapViewRef = useRef(mapView);
  mapViewRef.current = mapView;
  // The map's current view orientation (see rotation.ts and
  // docs/simulation-model/maps-and-inspectors.md#views-at-a-glance) -- lives entirely here, like
  // projection/mapView, sent fresh with every render call rather than stored server-side
  // (it's client-local view state, not simulation state). centerLatLon is derived display
  // state: it tracks `rotation` normally, but during an active drag MapCanvas overrides it
  // continuously via onRotationPreview, since the real legend is baked server-side into the
  // PNG and can't update mid-drag.
  const [rotation, setRotation] = useState<Mat3>(initialView?.rotation ?? IDENTITY_ROTATION);
  const [centerLatLon, setCenterLatLon] = useState(() => {
    if (!initialView) return { lat: 0, lon: 0 };
    const [latRad, lonRad] = centerOfRotation(initialView.rotation);
    return { lat: (latRad * 180) / Math.PI, lon: (lonRad * 180) / Math.PI };
  });
  // Press-and-hold on the "Center: ..." readout (see the render below) opens these editable
  // lat/lon fields so the view can be recentered on a typed coordinate instead of only by
  // dragging. centerEditValue holds the raw text (not numbers) while typing, so an in-progress
  // entry like "-" or "12." doesn't get clobbered by parsing/reformatting on every keystroke;
  // it's only parsed and validated on submit (see handleCommitCenterEdit).
  const [editingCenter, setEditingCenter] = useState(false);
  const [centerEditValue, setCenterEditValue] = useState({ lat: "", lon: "" });
  const [centerEditError, setCenterEditError] = useState<string | null>(null);
  // Legend-click-to-highlight (see Legend.tsx/MapCanvas.tsx) -- only ever meaningful on the
  // views whose legend swatches are clickable (Biome, Combined, "Last elevation change" and
  // "Plates & Faults"), so it's cleared any time the view changes away from all of them rather
  // than silently carrying a stale selection into a view whose legend can't reflect or clear it.
  const [highlightedBiome, setHighlightedBiome] = useState<string | null>(null);
  useEffect(() => {
    const view = tessellatedField(mapView) ?? mapView;
    if (view !== "biome" && view !== "combined" && view !== "elevReason" && view !== "platesAndFaults") {
      setHighlightedBiome(null);
    }
  }, [mapView]);
  // Memoized so its identity only changes with the selection itself, not on every render --
  // MapCanvas.tsx's highlight-toggle effect is keyed directly on this object's identity.
  const highlightTarget = useMemo(
    () => (highlightedBiome ? highlightTargetFor(tessellatedField(mapView) ?? mapView, highlightedBiome) : null),
    [mapView, highlightedBiome],
  );
  // Elevation view's own "Mountains" / "Plains & Plateaus" legend toggles (see Legend.tsx) --
  // baked server-side into the rendered PNG (render_image.py's terrain-relief overlay), not a
  // client-side highlight like highlightedBiome above, so they need their own refresh() call
  // rather than a pure client-side redraw. Same "reset on leaving the view, don't persist
  // across a browser refresh" precedent as highlightedBiome.
  const [showMountains, setShowMountains] = useState(false);
  const [showPlainsPlateaus, setShowPlainsPlateaus] = useState(false);
  useEffect(() => {
    if ((tessellatedField(mapView) ?? mapView) !== "elevation") {
      setShowMountains(false);
      setShowPlainsPlateaus(false);
    }
  }, [mapView]);
  // refresh() reads these at call time (see its own definition below) rather than taking them
  // as arguments -- avoids threading more params through every one of refresh()'s several
  // call sites, the same `mapViewRef` pattern used just above for the same reason.
  // (High-res sea ice and its soft edge used to be toggles here too; both are always on now,
  // renderWorld's defaults.)
  const meshHighlight = useMemo(
    () => ({ idCodes: highlightTarget?.idCodes ?? [], mountains: showMountains, plainsPlateaus: showPlainsPlateaus }),
    [highlightTarget, showMountains, showPlainsPlateaus],
  );
  const terrainOverlayRef = useRef({ showMountains, showPlainsPlateaus });
  terrainOverlayRef.current = { showMountains, showPlainsPlateaus };
  // Every world in this server process and the one this tab is showing (#563).
  // The selection lives in `?world=<id>` so tabs can show different worlds and
  // a refresh returns to the same one.
  const [worlds, setWorlds] = useState<WorldRecord[]>([]);
  const [worldId, setWorldId] = useState<WorldId | null>(() => worldIdFromSearch(window.location.search));
  const worldIdRef = useRef<WorldId | null>(worldId);
  worldIdRef.current = worldId;

  const [renderData, setRenderData] = useState<RenderResponse | null>(null);
  // Plate Inspector's own data (see PlateInspector.tsx) -- true-frame/rotation-independent,
  // so unlike renderData it's only refetched on an actual world-state change (generate/step),
  // never on a projection/rotation change. selectedPlateId only makes sense within one
  // world's lifetime (plate ids aren't stable across a regenerate), so it resets there too.
  const [platesData, setPlatesData] = useState<PlateSummary[]>([]);
  const [selectedPlateId, setSelectedPlateId] = useState<number | null>(null);
  // River Inspector's own data (see RiverInspector.tsx) -- same true-frame/world-state-only
  // refresh pattern as platesData. river_id is only meaningful against the most recent
  // /worlds/{world_id}/rivers response (rivers are regrouped fresh every call, no persistent identity --
  // see backend app/hydrology.py's group_rivers), so it's reset on every generate *and* step,
  // not just generate like selectedPlateId.
  const [riversData, setRiversData] = useState<RiverSummary[]>([]);
  const [mapRiversData, setMapRiversData] = useState<MapRiverSegments | null>(null);
  const [selectedRiverId, setSelectedRiverId] = useState<number | null>(null);
  // The land/lake-vs-ocean boundary (see backend app/coastline.py), fetched alongside rivers
  // from the same /worlds/{world_id}/rivers response -- the River Inspector has no other land/ocean cue.
  const [coastlineSegments, setCoastlineSegments] = useState<Segment[]>([]);
  // Lake Inspector's own data (see LakeInspector.tsx) -- same true-frame/world-state-only
  // refresh pattern as riversData, and reuses the same coastlineSegments fetched above rather
  // than a second copy (both /worlds/{world_id}/rivers and /worlds/{world_id}/lakes compute the identical boundary).
  // `selectedBasin` is whatever's currently displayed -- either one of `lakesData`
  // (`selectedBasin.is_lake`) or a dry basin/no-basin/ocean result from a land click, which
  // isn't itself a member of `lakesData` (see api.ts's LakeAtResponse) -- `selectedKind` carries
  // which of those a `null` `selectedBasin` actually means (nothing clicked yet vs. an ocean or
  // no-basin click). Reset on every generate *and* step, same as selectedRiverId: lake_id is
  // only meaningful against the most recent /worlds/{world_id}/lakes response.
  const [lakesData, setLakesData] = useState<LakeSummary[]>([]);
  const [selectedBasin, setSelectedBasin] = useState<LakeSummary | null>(null);
  const [selectedBasinKind, setSelectedBasinKind] = useState<LakeAtResponse["kind"] | null>(null);
  // Intraplate fault + fault-system + activity data for the "Plates & Faults" view -- same
  // true-frame/world-state-only refresh pattern as platesData. Faults aren't individually
  // selectable there (plate selection is), so there's no fault-id selection state.
  const [faultsData, setFaultsData] = useState<FaultSummary[]>([]);
  const [faultSystemsData, setFaultSystemsData] = useState<FaultSystemSummary[]>([]);
  // Recent earthquakes + current volcano vents for the "Plates & Faults" view's activity
  // overlay (see faults.Earthquake / GET /worlds/{world_id}/earthquakes, volcanism.py / GET
  // /worlds/{world_id}/volcanoes). Refreshed alongside faultsData; both are pure overlays, nothing to
  // select. `showQuakesVolcanoes` is the sidebar checkbox that toggles the whole overlay.
  const [earthquakesData, setEarthquakesData] = useState<EarthquakeSummary[]>([]);
  const [volcanoesData, setVolcanoesData] = useState<VolcanoSummary[]>([]);
  const [showQuakesVolcanoes, setShowQuakesVolcanoes] = useState(true);
  // The view's other Overlays checkboxes. Faults are vectors already in faultsData; cratons
  // and ocean/lake are server-rendered transparent layers (`platesLayers`, fetched below
  // only while one is wanted), drawn under the vectors.
  const [showFaults, setShowFaults] = useState(true);
  const [showCratons, setShowCratons] = useState(false);
  const [showWater, setShowWater] = useState(false);
  const [platesLayers, setPlatesLayers] = useState<PlatesLayers | null>(null);
  // The Elevation & Biome / Elevation / Biome views' click-to-inspect popup (see
  // MapCanvas.tsx's onProbe and the popup JSX below). `displayX`/`displayY` place it over the
  // map in CSS pixels; `sample` fills in once GET /worlds/{world_id}/sample_at resolves. Cleared on any
  // view/projection/rotation change and on every render refresh (a step moves everything
  // that was under it), so a stale popup never lingers over ground it no longer describes.
  const [probe, setProbe] = useState<
    | { displayX: number; displayY: number; latDeg: number; lonDeg: number; status: "loading" | "ok" | "error"; sample: PointSample | null }
    | null
  >(null);
  // Tags each sample_at request so a slow earlier response (or a dismissal) can't overwrite a
  // newer click's -- same monotonic-id guard as renderRequestIdRef below.
  const probeRequestIdRef = useRef(0);
  const handleProbe = useCallback(
    (next: { displayX: number; displayY: number; latDeg: number; lonDeg: number } | null) => {
      const requestId = ++probeRequestIdRef.current;
      if (!next) {
        setProbe(null);
        return;
      }
      setProbe({ ...next, status: "loading", sample: null });
      fetchPointSample(worldIdRef.current!, next.latDeg, next.lonDeg)
        .then((sample) => {
          if (requestId === probeRequestIdRef.current) setProbe({ ...next, status: "ok", sample });
        })
        .catch(() => {
          // A click that races a generate/step (no world yet), or a dropped request -- show
          // the failure in place rather than a silently empty popup.
          if (requestId === probeRequestIdRef.current) setProbe({ ...next, status: "error", sample: null });
        });
    },
    [],
  );
  // Any of these means the popup's anchor no longer maps to the same ground -- rotation/
  // projection/view change moves the map under it, and a new renderData means a step or a
  // Controls edit just changed what's there -- so drop it rather than leave it floating.
  useEffect(() => {
    probeRequestIdRef.current++;
    setProbe(null);
    // The tessellated views have no renderData; their steps show in the world's revision.
  }, [mapView, projection, rotation, renderData, summary?.revision, climateAvailability]);
  // The "Added/Removed Points" (nodeAge) view's own click-to-inspect popup -- same shape and
  // lifecycle as `probe` above, kept as a separate state (rather than widening PointSample's
  // union) since the two views' popups show entirely different fields.
  const [nodeProbe, setNodeProbe] = useState<
    | { displayX: number; displayY: number; latDeg: number; lonDeg: number; status: "loading" | "ok" | "error"; result: NodeAtResponse | null }
    | null
  >(null);
  const nodeProbeRequestIdRef = useRef(0);
  const handleNodeProbe = useCallback(
    (next: { displayX: number; displayY: number; latDeg: number; lonDeg: number } | null) => {
      const requestId = ++nodeProbeRequestIdRef.current;
      if (!next) {
        setNodeProbe(null);
        return;
      }
      setNodeProbe({ ...next, status: "loading", result: null });
      fetchNodeAt(worldIdRef.current!, next.latDeg, next.lonDeg)
        .then((result) => {
          if (requestId === nodeProbeRequestIdRef.current) setNodeProbe({ ...next, status: "ok", result });
        })
        .catch(() => {
          if (requestId === nodeProbeRequestIdRef.current) setNodeProbe({ ...next, status: "error", result: null });
        });
    },
    [],
  );
  useEffect(() => {
    nodeProbeRequestIdRef.current++;
    setNodeProbe(null);
  }, [mapView, projection, rotation, renderData]);
  // The "Points" (platesDetail) debug view's click-to-inspect (see MapCanvas.tsx's
  // highlightPoint prop and fetchElevationPointAt in api.ts). Kept as its own probe, same
  // reasoning as nodeProbe above (a different view's popup shows entirely different fields).
  const [pointProbe, setPointProbe] = useState<
    | {
        displayX: number; displayY: number; latDeg: number; lonDeg: number;
        status: "loading" | "ok" | "error"; result: ElevationPointResponse | null;
      }
    | null
  >(null);
  const pointProbeRequestIdRef = useRef(0);
  const handlePointProbe = useCallback(
    (next: { displayX: number; displayY: number; latDeg: number; lonDeg: number } | null) => {
      const requestId = ++pointProbeRequestIdRef.current;
      if (!next) {
        setPointProbe(null);
        return;
      }
      setPointProbe({ ...next, status: "loading", result: null });
      fetchElevationPointAt(worldIdRef.current!, next.latDeg, next.lonDeg)
        .then((result) => {
          if (requestId === pointProbeRequestIdRef.current) {
            setPointProbe({ ...next, status: "ok", result });
          }
        })
        .catch(() => {
          if (requestId === pointProbeRequestIdRef.current) setPointProbe({ ...next, status: "error", result: null });
        });
    },
    [],
  );
  useEffect(() => {
    pointProbeRequestIdRef.current++;
    setPointProbe(null);
  }, [mapView, projection, rotation, renderData]);
  // Stats panel data (see StatsModal.tsx) -- `stats` is the latest snapshot, `statsHistory`
  // accumulates one entry per generate/step (deduped by elapsed_years) for the panel's graph
  // tabs. Recorded continuously, not just while the modal is open, so opening it later still
  // shows the full history since the world was generated. The backend now keeps its own copy
  // too (World.stats_history, persisted in every saved .mbworld -- see backend app/world.py),
  // which handleWorldReplaced below restores this from after a Load -- otherwise a loaded
  // save would resume with an empty chart despite however much history it was saved with.
  const [stats, setStats] = useState<WorldStats | null>(null);
  const [statsHistory, setStatsHistory] = useState<WorldStats[]>([]);
  const [showStatsModal, setShowStatsModal] = useState(false);
  // Live world controls (see ControlsModal.tsx and backend app/world.py's World.sea_level_m/
  // World.solar_multiplier) -- reset to their defaults on every fresh Generate, same as
  // every other generation-time value here, even though these two are adjustable afterward
  // too (unlike the others) via /worlds/{world_id}/controls.
  const [seaLevelM, setSeaLevelM] = useState(DEFAULT_SEA_LEVEL_M);
  const [solarMultiplier, setSolarMultiplier] = useState(DEFAULT_SOLAR_MULTIPLIER);
  // Full period (years) of the glacial<->interglacial cycle; 0 == disabled. Live-adjustable
  // via Controls like seaLevelM/solarMultiplier. See backend app/world.py's World.ice_age_period_years.
  const [iceAgePeriodYears, setIceAgePeriodYears] = useState(DEFAULT_ICE_AGE_PERIOD_YEARS);
  // Same live-adjustable-via-Controls pattern as seaLevelM/solarMultiplier above -- lets the
  // user run plate tectonics only, climate & biomes only, or (the default) both together. See
  // backend app/world.py's World.simulate_plate_movement/World.simulate_climate_biomes.
  const [simulatePlateMovement, setSimulatePlateMovement] = useState(DEFAULT_SIMULATE_PLATE_MOVEMENT);
  const [simulateGlacierMarch, setSimulateGlacierMarch] = useState(DEFAULT_SIMULATE_GLACIER_MARCH);
  const [lakeStepYears, setLakeStepYears] = useState(DEFAULT_LAKE_STEP_YEARS);
  const [groundwaterShare, setGroundwaterShare] = useState(DEFAULT_GROUNDWATER_SHARE);
  const [lakeStopMode, setLakeStopMode] = useState<StopMode>(DEFAULT_LAKE_STOP_MODE);
  const [lakeMaxSubsteps, setLakeMaxSubsteps] = useState(DEFAULT_LAKE_MAX_SUBSTEPS);
  const [glacierStepYears, setGlacierStepYears] = useState(DEFAULT_GLACIER_STEP_YEARS);
  const [glacierStopMode, setGlacierStopMode] = useState<StopMode>(DEFAULT_GLACIER_STOP_MODE);
  const [glacierMaxSubsteps, setGlacierMaxSubsteps] = useState(DEFAULT_GLACIER_MAX_SUBSTEPS);
  // "boundary" / "fault" / "both" -- see backend app/world.py's World.fault_deformation_mode.
  // Live-adjustable via Controls.
  const [faultDeformationMode, setFaultDeformationMode] = useState(DEFAULT_FAULT_DEFORMATION_MODE);
  // "rift_lines" (UI default, RFC 0018) or "great_circle" -- see backend World.split_method.
  const [splitMethod, setSplitMethod] = useState<SplitMethod>(DEFAULT_SPLIT_METHOD);
  // Gate for the debug-only diagnostics -- see backend World.debug_diagnostics. Live-adjustable
  // via Controls.
  const [debugDiagnostics, setDebugDiagnostics] = useState(DEFAULT_DEBUG_DIAGNOSTICS);
  // Geomorphic-budget tuning knobs (see DEFAULT_TUNING / backend World's *_multiplier
  // group) -- one object of dimensionless multipliers, live-adjustable via Controls, reset
  // to all-1.0 on a fresh Generate and synced from the loaded world on Load.
  const [tuning, setTuning] = useState<TuningMultipliers>(DEFAULT_TUNING);
  // RFC 0025 planet generation options (Advanced settings) and live Controls → Planet state.
  const [planetGenerate, setPlanetGenerate] = useState<PlanetValues>(DEFAULT_PLANET_VALUES);
  const [planetLive, setPlanetLive] = useState<PlanetValues>(DEFAULT_PLANET_VALUES);
  const [planetDiagnostics, setPlanetDiagnostics] = useState<PlanetDiagnostics | null>(null);
  const crossSectionPlanetRadiusKm = planetLive.planetRadiusKm;
  const previousCrossSectionPlanetRadiusRef = useRef(crossSectionPlanetRadiusKm);
  useEffect(() => {
    const previous = previousCrossSectionPlanetRadiusRef.current;
    if (previous > 0 && crossSectionPlanetRadiusKm > 0 && previous !== crossSectionPlanetRadiusKm) {
      setCrossSectionDepthKm((depth) => depth * (crossSectionPlanetRadiusKm / previous));
    }
    previousCrossSectionPlanetRadiusRef.current = crossSectionPlanetRadiusKm;
  }, [crossSectionPlanetRadiusKm]);
  const [showControlsModal, setShowControlsModal] = useState(false);
  const [showTimeModal, setShowTimeModal] = useState(false);
  const [showFileModal, setShowFileModal] = useState(false);
  const [showManageWorlds, setShowManageWorlds] = useState(false);
  // The Record toolbar button's dialog (see AnimationModal.tsx) -- separate from showFileModal
  // now that recording isn't nested inside "File...".
  const [showAnimationModal, setShowAnimationModal] = useState(false);
  // The div wrapping whichever map view component is currently mounted -- see
  // FileModal.tsx's own "Save Image" comment for why it reads the live <canvas> straight
  // out of this DOM node rather than a ref threaded through four separate components.
  const mapWrapperRef = useRef<HTMLDivElement>(null);
  const [playing, setPlaying] = useState(false);
  // Stop was pressed, and the server's last step may still be landing (see handleStopRun).
  const [stopping, setStopping] = useState(false);
  const [busy, setBusy] = useState(false);
  // What the `busy` run is, for the overlay headline: loading or switching to a saved world
  // re-solves its climate rather than generating anything, and the hosted server is slow
  // enough for people to read the headline.
  const [busyKind, setBusyKind] = useState<"generate" | "load">("generate");
  // Real percent-complete for the `busy` progress bar below, fed by
  // generateWorld's `onProgress` (see api.ts and issue #195) -- `undefined`
  // until that run's first NDJSON progress line arrives (ProgressBar falls back to its old
  // indeterminate animation for that brief window), and reset to `undefined` again once the
  // run ends so a stale 100% doesn't flash before the bar disappears on the next one.
  const [genProgress, setGenProgress] = useState<number | undefined>(undefined);
  // The run overlay's current phase text (#629): the backend's label for generate runs,
  // "Frame i of N" for recordings, a generic line for Play's run loop (which streams no
  // phases), and null before a run's first checkpoint arrives.
  const [runPhase, setRunPhase] = useState<string | null>(null);
  // The phase's "<bar>/<group>" from the backend's spans (#801), shown above the phase text.
  // Cleared with the phase, whichever of the many places clears that.
  const [runGroup, setRunGroup] = useState<string | null>(null);
  // The step phase a recording is in between its frame lines (#801), polled like Play's.
  const [animationPhase, setAnimationPhase] = useState<{ label: string; group: string | null } | null>(null);
  // The overlay's X collapses to just the pulsing progress line; its pop-out icon
  // re-opens the overlay. Generate and Record start expanded; Play (stepping) starts
  // collapsed on the progress line (#653).
  const [overlayCollapsed, setOverlayCollapsed] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Background animation (recording) -- see AnimationModal.tsx and handleStartAnimation
  // below. `animation` is non-null only while a run is in flight -- it holds the live frame
  // count for the sidebar progress display, but that display only makes sense for a
  // fixed-frame-count run (`unbounded: false`): "frame 12 of 20" is meaningful, "frame 12 of
  // (whenever I press Stop)" isn't, so the unbounded case relies on the main map's live
  // preview plus the ticking "elapsed" readout instead (see the sidebar render below).
  // `animationResult` holds the finished MP4 (+ world summary) until the user saves or
  // discards it via SaveAnimationModal, which pops up as soon as it's set -- reached whether
  // the run finished on its own or the toolbar's Stop button ended it early, so ending a
  // recording always leads straight to that save-or-discard choice rather than a sidebar
  // panel to go looking for. The run streams each frame's PNG straight onto the main map, and
  // holds the server's world lock throughout, so every world-mutating / rendering control is
  // disabled while `animation` is set (see `animating`). The toolbar's "Stop" button goes
  // through api.ts's stopAnimation rather than aborting the request, so the stream ends
  // cleanly and still returns the video (see handleStopAnimation below).
  const [animation, setAnimation] = useState<{
    frame: number;
    total: number;
    unbounded: boolean;
    elapsedYears: number | null;
    secondsPerStep: number | null;
  } | null>(null);
  const [animationStopping, setAnimationStopping] = useState(false);
  const [animationResult, setAnimationResult] = useState<AnimateResponse | null>(null);
  // Why the save dialog's last Save failed; the dialog stays open so the video isn't lost (#961).
  const [animationSaveError, setAnimationSaveError] = useState<string | null>(null);
  // A recording that failed mid-run (#638): the dialog replaces the old bare error,
  // offering recovery from the server's per-frame checkpoints. `recovery` is the
  // animate/recovery payload fetched when the failure landed (null when the run never
  // recorded a frame or already finished). `recoveringAnimation` guards Recover
  // against double clicks while the resume run starts.
  const [animationFailure, setAnimationFailure] = useState<{ failure: FailedAnimation; recovery: AnimationRecovery | null } | null>(null);
  const [recoveringAnimation, setRecoveringAnimation] = useState(false);
  const animationFrameRef = useRef(0);
  const activeAnimationWorldRef = useRef<WorldId | null>(null);
  const animating = animation !== null;
  // The globe's camera distance, as the user has zoomed it: a tessellated recording fixes it
  // for the run (#1166).
  const globeDistanceRef = useRef(initialDistance(GLOBE_FOV_DEG, DISPLAY_WIDTH, DISPLAY_HEIGHT));
  // The tessellated map's camera as laid out and zoomed, for measuring on it.
  const [meshCamera, setMeshCamera] = useState<TessellatedCamera | null>(null);
  const handleCameraChange = useCallback((camera: TessellatedCamera) => {
    globeDistanceRef.current = camera.distance;
    setMeshCamera(camera);
    // A zoom or resize moves the ground out from under an open probe popup.
    probeRequestIdRef.current++;
    setProbe(null);
  }, []);
  const recorderRef = useRef<TessellatedRecorder | null>(null);
  // The latest frame this tab drew for a tessellated recording, shown over the (frozen) map.
  const [recordingPreviewUrl, setRecordingPreviewUrl] = useState<string | null>(null);

  // Two refresh() calls can be in flight at once -- e.g. changing map mode while a step is
  // in flight fires one from the mode-change effect below (for the pre-step world) and
  // another from handleWorldAdvanced's own Promise.all (for the post-step world) -- and
  // nothing guarantees they resolve in the order they were issued (server thread-pool
  // scheduling, retries, network jitter). Without a guard, whichever response happens to
  // land last wins even if it's the stale one, which is what let the map mode visibly revert
  // when a step's own render landed after a mode-change render that was issued earlier but
  // resolved later. This ref tags every call with a monotonic id and only ever commits the
  // response from the most recently *issued* call, so a stale response is silently dropped
  // instead of overwriting a newer one.
  const renderRequestIdRef = useRef(0);
  // A map render of the world is in flight (rotation commit, projection/view change).
  // Rotations and view switches had no busy indication at all (#634) -- this drives
  // the sidebar's indeterminate progress line while the fetch runs. Counted by the
  // same request id as the data commit: a stale response resolving first must not
  // clear the line while the latest fetch is still out.
  const [rendering, setRendering] = useState(false);
  const shownRenderViewRef = useRef<MapView | null>(null);
  const refresh = useCallback(async (proj: Projection, view: MapView, viewRotation: Mat3) => {
    // Frontend-rendered views do not use renderData. Invalidate any render still in
    // flight on the way out (#644): without this, a pending fetch's finally stays the
    // latest-request cleanup and the "Rendering map" line lingers until it settles,
    // even though nothing on screen wants its image any more.
    if (view === "crossSection" || view === "plateInspector" || view === "riverInspector" || view === "lakeInspector" || view === "platesAndFaults" || isTessellatedView(view)) {
      renderRequestIdRef.current++;
      setRendering(false);
      return;
    }
    const requestId = ++renderRequestIdRef.current;
    const { showMountains: mountains, showPlainsPlateaus: plainsPlateaus } = terrainOverlayRef.current;
    setRendering(true);
    try {
      const data = await renderWorld(
        worldIdRef.current!, proj, view, RENDER_WIDTH, RENDER_HEIGHT, viewRotation,
        mountains, plainsPlateaus,
      );
      if (requestId === renderRequestIdRef.current) {
        shownRenderViewRef.current = view;
        setRenderData(data);
      }
    } catch (e) {
      if (requestId === renderRequestIdRef.current) {
        setError(String(e));
        // A different view that failed to draw must not leave the previous one's image up under
        // the new view's legend (the biome map after the climate went away, say).
        if (shownRenderViewRef.current !== view) setRenderData(null);
      }
    } finally {
      if (requestId === renderRequestIdRef.current) setRendering(false);
    }
  }, []);

  // The biome image on screen is dropped the moment the climate goes, not when the terrain
  // replacing it arrives: for that wait it would sit under the wrong legend (#1295).
  useEffect(() => {
    const shown = shownRenderViewRef.current;
    if (climateAvailability !== "available" && shown !== null && viewNeedsClimate(shown)) {
      shownRenderViewRef.current = null;
      setRenderData(null);
    }
  }, [climateAvailability]);

  // Each refresh below captures the selected world up front and drops its response
  // when the selection moved on mid-flight (#563 S7): without the guard, a slow
  // response for the old world would paint over the newly selected one.
  const refreshPlates = useCallback(async () => {
    const id = worldIdRef.current;
    try {
      const data = await fetchPlates(id!, );
      if (worldIdRef.current !== id) return;
      setPlatesData(data.plates);
    } catch (e) {
      if (worldIdRef.current !== id) return;
      setError(String(e));
    }
  }, []);

  const refreshRivers = useCallback(async () => {
    const id = worldIdRef.current;
    try {
      const data = await fetchRivers(id!, );
      if (worldIdRef.current !== id) return;
      setRiversData(data.rivers);
      setMapRiversData(data.map_rivers ?? null);
      setCoastlineSegments(data.coastline_segments);
    } catch (e) {
      if (worldIdRef.current !== id) return;
      setError(String(e));
    }
  }, []);

  const refreshLakes = useCallback(async () => {
    const id = worldIdRef.current;
    try {
      const data = await fetchLakes(id!, );
      if (worldIdRef.current !== id) return;
      setLakesData(data.lakes);
    } catch (e) {
      if (worldIdRef.current !== id) return;
      setError(String(e));
    }
  }, []);

  const refreshFaults = useCallback(async () => {
    const id = worldIdRef.current;
    try {
      const [faults, quakes, volcanoes] = await Promise.all([fetchFaults(id!, ), fetchEarthquakes(id!, ), fetchVolcanoes(id!, )]);
      if (worldIdRef.current !== id) return;
      setFaultsData(faults.faults);
      setFaultSystemsData(faults.fault_systems);
      setEarthquakesData(quakes.earthquakes);
      setVolcanoesData(volcanoes.volcanoes);
    } catch (e) {
      if (worldIdRef.current !== id) return;
      setError(String(e));
    }
  }, []);

  // The "Plates & Faults" raster layers: rendered for the committed projection + rotation, and
  // refetched whenever those or the world (`summary` changes on every generate/step/load) do.
  // The legend's Cratons row isolates cratons, so it wants the craton layer even when unchecked.
  const highlightCratons = mapView === "platesAndFaults" && highlightedBiome === CRATON_LEGEND_LABEL;
  const wantCratonLayer = showCratons || highlightCratons;
  // A new world invalidates the layers outright (they'd otherwise stay drawable, since the
  // canvas only checks projection + rotation) -- nothing is drawn until its own render lands.
  useEffect(() => {
    setPlatesLayers(null);
  }, [summary]);
  useEffect(() => {
    if (mapView !== "platesAndFaults" || !summary || (!wantCratonLayer && !showWater)) return;
    let cancelled = false;
    const id = worldIdRef.current;
    Promise.all([
      wantCratonLayer ? renderWorld(id!, projection, "cratonLayer", RENDER_WIDTH, RENDER_HEIGHT, rotation) : null,
      showWater ? renderWorld(id!, projection, "waterLayer", RENDER_WIDTH, RENDER_HEIGHT, rotation) : null,
    ])
      .then(([craton, water]) => {
        if (cancelled || worldIdRef.current !== id) return;
        setPlatesLayers({
          projection, rotation, craton: craton?.image_base64 ?? null, water: water?.image_base64 ?? null,
        });
      })
      .catch((e) => {
        if (!cancelled && worldIdRef.current === id) setError(String(e));
      });
    return () => {
      cancelled = true;
    };
  }, [mapView, summary, projection, rotation, wantCratonLayer, showWater]);

  // The overlay layers for the committed projection + rotation (#1132). A recording streams its
  // own frames, which overlays aren't part of, so none are shown or fetched while one runs.
  const overlayImages = useMapOverlayImages(
    // Availability is part of the geometry, so a climate overlay rendered before climate went off
    // never reappears (or lands late) over the map once it is back (#1295).
    summary && supportsOverlays(mapView) && !animating ? `${worldId}|${projection}|${rotation.join(",")}|${climateAvailability}` : null,
    summary?.revision ?? "",
    mapOverlays,
    (layer) => renderWorld(worldIdRef.current!, projection, layer, RENDER_WIDTH, RENDER_HEIGHT, rotation),
    // A "no climate" refusal is the world's state, which the picker already shows.
    (e) => { if (!isClimateUnavailableError(e)) setError(String(e)); },
  );

  // Shared by recordStats below and the animation progress handler (see handleStartAnimation)
  // -- both just land a WorldStats snapshot, one fetched, one riding along an animate() stream
  // line, so both dedupe against the history's last entry the same way.
  const applyStats = useCallback((s: WorldStats) => {
    setStats(s);
    setStatsHistory((prev) =>
      prev.length > 0 && prev[prev.length - 1].elapsed_years === s.elapsed_years ? prev : [...prev, s],
    );
  }, []);

  // Stats are a secondary/best-effort feature -- a failed fetch here (e.g. a transient
  // network blip) shouldn't surface as the main error line or block generate/step, unlike
  // refresh/refreshPlates above which are core to the map actually updating.
  const recordStats = useCallback(async () => {
    const id = worldIdRef.current;
    try {
      const s = await fetchStats(id!, );
      if (worldIdRef.current !== id) return;
      applyStats(s);
    } catch {
      // ignored -- see comment above
    }
  }, [applyStats]);



  // Debounced so dragging a Controls slider doesn't fire a network request (and force a
  // climate recompute, see main.py's /worlds/{world_id}/controls) on every single pixel of movement --
  // only once movement has paused briefly. Local slider state (seaLevelM/solarMultiplier)
  // still updates immediately on every change, so the slider itself never feels laggy.
  const controlsDebounceRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  // Accumulates every touched control between debounce fires (and deep-merges `tuning`), so
  // adjusting two different knobs inside the 150ms window doesn't drop the first one.
  const pendingControlsRef = useRef<{
    seaLevelM?: number;
    solarMultiplier?: number;
    iceAgePeriodYears?: number;
    simulatePlateMovement?: boolean;
    simulateClimateBiomes?: boolean;
    simulateGlacierMarch?: boolean;
    lakeStepYears?: number;
    lakeStopMode?: StopMode;
    groundwaterShare?: number;
    lakeMaxSubsteps?: number;
    glacierStepYears?: number;
    glacierStopMode?: StopMode;
    glacierMaxSubsteps?: number;
    faultDeformationMode?: string;
    splitMethod?: SplitMethod;
    debugDiagnostics?: boolean;
    planet?: PlanetLiveControls;
    tuning?: Partial<TuningMultipliers>;
  }>({});
  const lastControlsRef = useRef<ControlsState | null>(null);
  // Counts the edits sent and the steps and loads that have landed, so a Controls response that has
  // been overtaken can tell and stop (GitHub #1295).
  const controlsEpochRef = useRef(0);
  // The toggle last applied on the server, per world: what a `pending` response (queued edits not
  // applied yet) must fall back to, since its own toggle is not in force.
  const appliedClimateRef = useRef<{ worldId: WorldId | null; on: boolean } | null>(null);
  const appliedToggleFor = useCallback((controls: ControlsState, worldId: WorldId): boolean | null => {
    if (!controls.pending) return controls.simulate_climate_biomes;
    const known = appliedClimateRef.current;
    return known && known.worldId === worldId ? known.on : null;
  }, []);
  const applyPlanetControlsState = useCallback((controls: ControlsState) => {
    lastControlsRef.current = controls;
    // A `pending` response carries edits queued behind a recording, merged over the live values:
    // they are not applied yet, so they stay out of what the map follows.
    if (!controls.pending) {
      appliedClimateRef.current = { worldId: worldIdRef.current, on: controls.simulate_climate_biomes };
      setAppliedClimate(appliedClimateRef.current);
      // Another tab's change shows in the Controls checkbox too, unless an edit of this tab's own
      // is waiting to be sent.
      if (pendingControlsRef.current.simulateClimateBiomes === undefined) setSimulateClimateBiomes(controls.simulate_climate_biomes);
    }
    setPlanetLive(planetValuesFromControls(controls));
    setPlanetDiagnostics(controls.pending ? null : controls);
    setSeaLevelM(controls.sea_level_m);
    setSolarMultiplier(controls.solar_multiplier);
  }, []);
  const pushControls = useCallback((next: typeof pendingControlsRef.current) => {
    const initiatingWorldId = worldIdRef.current;
    const pending = pendingControlsRef.current;
    const mergedPlanet = { ...pending.planet, ...next.planet };
    // Sea level and water inventory are two views of one conserved budget; keep the newer
    // edit authoritative instead of letting an older sibling in the same debounce win.
    if (next.seaLevelM !== undefined && next.planet?.waterInventoryMultiplier === undefined) {
      delete mergedPlanet.waterInventoryMultiplier;
    }
    if (next.planet?.waterInventoryMultiplier !== undefined && next.seaLevelM === undefined) {
      delete pending.seaLevelM;
    }
    pendingControlsRef.current = {
      ...pending, ...next,
      planet: mergedPlanet,
      tuning: { ...pending.tuning, ...next.tuning },
    };
    if (controlsDebounceRef.current) clearTimeout(controlsDebounceRef.current);
    controlsDebounceRef.current = setTimeout(async () => {
      if (initiatingWorldId !== worldIdRef.current) {
        pendingControlsRef.current = {};
        return;
      }
      const payload = pendingControlsRef.current;
      pendingControlsRef.current = {};
      // Whatever this edit leads to is dropped if another edit, a step or another world
      // overtakes it: a response that was overtaken describes a state that no longer holds.
      const epoch = ++controlsEpochRef.current;
      const overtaken = () => worldIdRef.current !== initiatingWorldId || controlsEpochRef.current !== epoch;
      try {
        const res = await updateControls(initiatingWorldId!, payload);
        // Before anything is written: an overtaken response must not touch the applied toggle.
        if (overtaken()) return;
        if (!res.pending) {
          applyPlanetControlsState(res);
          if (res.controls_error) setError(res.controls_error);
          setCrossSectionWorldRevision((revision) => revision + 1);
          // The edit may have changed whether the world has a current climate (#1295): take the
          // server's word, which is what turning climate on waits for.
          const fresh = await fetchWorldSummary(initiatingWorldId!).catch(() => null);
          if (overtaken()) return;
          // Never taken from a summary older than the one held: a step may have landed meanwhile.
          const held = summaryRef.current;
          const accepted = fresh && held && held.world_id === fresh.world_id && fresh.elapsed_years >= held.elapsed_years ? fresh : held;
          if (accepted && accepted !== held) setSummary(accepted);
          // The summary in force names the world's availability, with the toggle just applied.
          const view = accepted && accepted.world_id === initiatingWorldId ? effectiveViewFor(accepted, res.simulate_climate_biomes) : mapViewRef.current;
          await Promise.all([refresh(projection, view, rotation), refreshRivers(), recordStats()]);
        } else {
          setPlanetDiagnostics(null);
          if (res.controls_error) setError(res.controls_error);
        }
      } catch (e) {
        if (overtaken()) return;
        if (lastControlsRef.current) {
          setPlanetLive(planetValuesFromControls(lastControlsRef.current));
          setSeaLevelM(lastControlsRef.current.sea_level_m);
          setSolarMultiplier(lastControlsRef.current.solar_multiplier);
        }
        setError(String(e));
      }
    }, 150);
  }, [effectiveViewFor, projection, rotation, refresh, refreshRivers, recordStats, applyPlanetControlsState]);

  // A pending debounced edit belongs to the world it was made on; drop it on selection change.
  useEffect(() => {
    if (controlsDebounceRef.current) clearTimeout(controlsDebounceRef.current);
    pendingControlsRef.current = {};
    lastControlsRef.current = null;
  }, [worldId]);

  const handleSeaLevelChange = useCallback((v: number) => {
    setSeaLevelM(v);
    pushControls({ seaLevelM: v });
  }, [pushControls]);

  const handleTuningChange = useCallback((key: TuningKey, v: number) => {
    setTuning((prev) => ({ ...prev, [key]: v }));
    pushControls({ tuning: { [key]: v } });
  }, [pushControls]);

  const handleTuningReset = useCallback(() => {
    setTuning(DEFAULT_TUNING);
    pushControls({ tuning: DEFAULT_TUNING });
  }, [pushControls]);

  // Checkboxes, not sliders, so no dragging concern -- still routed through the same
  // (harmlessly short) debounce as the sliders above, for one shared code path.
  const handleSimulatePlateMovementChange = useCallback((v: boolean) => {
    setSimulatePlateMovement(v);
    pushControls({ simulatePlateMovement: v });
  }, [pushControls]);

  const handleSimulateClimateBiomesChange = useCallback((v: boolean) => {
    setSimulateClimateBiomes(v);
    pushControls({ simulateClimateBiomes: v });
  }, [pushControls]);

  const handleSimulateGlacierMarchChange = useCallback((v: boolean) => {
    setSimulateGlacierMarch(v);
    pushControls({ simulateGlacierMarch: v });
  }, [pushControls]);

  const handleLakeStepYearsChange = useCallback((v: number) => {
    setLakeStepYears(v);
    const bound = maxSubstepsBound(stepYears, v);
    if (lakeMaxSubsteps > bound) {
      setLakeMaxSubsteps(bound);
      pushControls({ lakeStepYears: v, lakeMaxSubsteps: bound });
    } else {
      pushControls({ lakeStepYears: v });
    }
  }, [pushControls, stepYears, lakeMaxSubsteps]);

  const handleLakeStopModeChange = useCallback((v: StopMode) => {
    setLakeStopMode(v);
    pushControls({ lakeStopMode: v });
  }, [pushControls]);

  const handleLakeMaxSubstepsChange = useCallback((v: number) => {
    setLakeMaxSubsteps(v);
    pushControls({ lakeMaxSubsteps: v });
  }, [pushControls]);

  const handleGlacierStepYearsChange = useCallback((v: number) => {
    setGlacierStepYears(v);
    const bound = maxSubstepsBound(stepYears, v);
    if (glacierMaxSubsteps > bound) {
      setGlacierMaxSubsteps(bound);
      pushControls({ glacierStepYears: v, glacierMaxSubsteps: bound });
    } else {
      pushControls({ glacierStepYears: v });
    }
  }, [pushControls, stepYears, glacierMaxSubsteps]);

  const handleGlacierStopModeChange = useCallback((v: StopMode) => {
    setGlacierStopMode(v);
    pushControls({ glacierStopMode: v });
  }, [pushControls]);

  const handleGlacierMaxSubstepsChange = useCallback((v: number) => {
    setGlacierMaxSubsteps(v);
    pushControls({ glacierMaxSubsteps: v });
  }, [pushControls]);

  const handleSolarMultiplierChange = useCallback((v: number) => {
    setSolarMultiplier(v);
    setPlanetLive((prev) => ({ ...prev, solarMultiplier: v }));
    pushControls({ solarMultiplier: v });
  }, [pushControls]);

  const handlePlanetLiveChange = useCallback((key: PlanetLiveKey, v: number | AtmosphereMode) => {
    setPlanetLive((prev) => ({ ...prev, [key]: v }));
    pushControls({ planet: { [key]: v } });
  }, [pushControls]);

  const handlePlanetGenerateChange = useCallback((key: keyof PlanetValues, v: number | AtmosphereMode) => {
    setPlanetGenerate((prev) => ({ ...prev, [key]: v }));
  }, []);

  const handleGroundwaterShareChange = useCallback((v: number) => {
    setGroundwaterShare(v);
    pushControls({ groundwaterShare: v });
  }, [pushControls]);

  const handleIceAgePeriodChange = useCallback((v: number) => {
    setIceAgePeriodYears(v);
    pushControls({ iceAgePeriodYears: v });
  }, [pushControls]);

  const handleFaultDeformationModeChange = useCallback((v: string) => {
    setFaultDeformationMode(v);
    pushControls({ faultDeformationMode: v });
  }, [pushControls]);

  const handleSplitMethodChange = useCallback((v: SplitMethod) => {
    setSplitMethod(v);
    pushControls({ splitMethod: v });
  }, [pushControls]);

  const handleDebugDiagnosticsChange = useCallback((v: boolean) => {
    setDebugDiagnostics(v);
    pushControls({ debugDiagnostics: v });
  }, [pushControls]);

  // FileModal's "Load World" -- a loaded world fully replaces the current one, same as a
  // fresh Generate (see handleGenerate above), plus syncing every live Controls value
  // (seaLevelM/solarMultiplier/simulatePlateMovement/simulateClimateBiomes) to the *loaded*
  // world's own real values: calling updateControls with no fields set changes nothing but
  // still returns the current world's current values (see api.ts's updateControls/backend
  // app/main.py's /worlds/{world_id}/controls), which is simpler than adding a new endpoint just to read
  // them back. statsHistory is restored the same way, from GET /worlds/{world_id}/stats_history -- the
  // loaded save's own recorded series (see World.stats_history), not reset to empty the way
  // it used to be before the backend persisted this itself.
  const handleWorldReplaced = useCallback(async (s: WorldSummary) => {
    // The summary names its own world: when the selection moved on mid-flight, drop
    // the stale commit instead of painting the old world over the new one (#563 S7).
    if (s.world_id !== worldIdRef.current) return;
    controlsEpochRef.current++;
    setBusyKind("load");
    setBusy(true);
    setGenProgress(undefined);
    setRunPhase(null);
    setRunGroup(null);
    setError(null);
    try {
      setSummary(s);
      setCrossSectionWorldRevision((revision) => revision + 1);
      setSelectedPlateId(null);
      setSelectedRiverId(null);
      setSelectedBasin(null);
      setSelectedBasinKind(null);
      // Awaited (not fire-and-forget) so it lands before the Promise.all below's own
      // recordStats() call appends this instant's reading on top of it -- otherwise the two
      // setStatsHistory calls could resolve in either order and recordStats()'s plain-array
      // append would risk being clobbered by this one landing second.
      try {
        const { history } = await fetchStatsHistory(s.world_id, );
        if (s.world_id !== worldIdRef.current) return;
        setStatsHistory(history);
      } catch {
        // best-effort, same spirit as recordStats below -- see its own comment
      }
      const controls = await fetchControls(s.world_id);
      if (s.world_id !== worldIdRef.current) return;
      applyPlanetControlsState(controls);
      if (controls.controls_error) setError(controls.controls_error);
      setSeaLevelM(controls.sea_level_m);
      setSolarMultiplier(controls.solar_multiplier);
      setIceAgePeriodYears(controls.ice_age_period_years);
      setSimulatePlateMovement(controls.simulate_plate_movement);
      setSimulateClimateBiomes(controls.simulate_climate_biomes);
      setSimulateGlacierMarch(controls.simulate_glacier_march);
      setLakeStepYears(controls.lake_step_years);
      setGroundwaterShare(controls.groundwater_share);
      setLakeStopMode(controls.lake_stop_mode);
      setLakeMaxSubsteps(controls.lake_max_substeps);
      setGlacierStepYears(controls.glacier_step_years);
      setGlacierStopMode(controls.glacier_stop_mode);
      setGlacierMaxSubsteps(controls.glacier_max_substeps);
      setFaultDeformationMode(controls.fault_deformation_mode);
      setSplitMethod(controls.split_method);
      setDebugDiagnostics(controls.debug_diagnostics);
      setTuning(Object.fromEntries(TUNING_MULTIPLIER_KEYS.map((k) => [k, controls[k]])) as TuningMultipliers);
      // The new world's own availability, not the closure's: `mapView` was derived from the
      // world being replaced.
      const view = effectiveViewFor(s, appliedToggleFor(controls, s.world_id));
      await Promise.all([refresh(projection, view, rotation), refreshPlates(), refreshRivers(), refreshLakes(), refreshFaults(), recordStats()]);
    } catch (e) {
      if (s.world_id === worldIdRef.current) setError(String(e));
    } finally {
      setBusy(false);
    }
  }, [effectiveViewFor, appliedToggleFor, projection, rotation, refresh, refreshPlates, refreshRivers, refreshLakes, refreshFaults, recordStats, applyPlanetControlsState]);

  // Post-step refresh -- after an animation run (see api.ts's animateWorld) or each step of
  // the server's run (see handlePlay), both of which already advanced the world for real.
  const handleWorldAdvanced = useCallback(async (s: WorldSummary) => {
    // Same stale-world guard as handleWorldReplaced above (#563 S7).
    if (s.world_id !== worldIdRef.current) return;
    const epoch = ++controlsEpochRef.current;
    setSummary(s);
    setCrossSectionWorldRevision((revision) => revision + 1);
    setSelectedRiverId(null);
    setSelectedBasin(null);
    setSelectedBasinKind(null);
    // Reconcile the live controls with the authoritative server state after a step/run:
    // effective tilt, trapped/liquid water and a queued edit's solved shoreline all move.
    const controls = await fetchControls(s.world_id).catch(() => null);
    if (s.world_id !== worldIdRef.current) return;
    // An edit sent while that read was in flight is newer than it: keep what the edit set, and
    // let the edit's own response draw the map.
    const overtaken = controlsEpochRef.current !== epoch;
    if (controls && !overtaken) {
      applyPlanetControlsState(controls);
      if (controls.controls_error) setError(controls.controls_error);
    }
    // The view for *this* summary (a step can make the climate current again), from the toggle
    // just read; mapViewRef.current -- see the ref's own comment above -- when that read failed.
    const view = controls || s.climate_availability !== undefined
      ? effectiveViewFor(s, controls ? appliedToggleFor(controls, s.world_id) : null)
      : mapViewRef.current;
    await Promise.all([
      ...(overtaken ? [] : [refresh(projection, view, rotation)]), refreshPlates(), refreshRivers(), refreshLakes(), refreshFaults(), recordStats(),
    ]);
  }, [effectiveViewFor, appliedToggleFor, projection, rotation, refresh, refreshPlates, refreshRivers, refreshLakes, refreshFaults, recordStats, applyPlanetControlsState]);

  const applyAnimationProgress = useCallback(
    (id: WorldId, frameProjection: Projection, unbounded: boolean, p: AnimateProgress) => {
      // Frames belong to the world the run started on; drop them when the
      // selection moved on rather than painting the old world (#563 S7).
      if (worldIdRef.current !== id) return;
      if (p.isPreview) {
        setAnimation((prev) =>
          prev
            ? {
                ...prev,
                elapsedYears: p.elapsedYears,
                secondsPerStep: p.secondsPerStep ?? prev.secondsPerStep,
              }
            : prev,
        );
      } else {
        setAnimation((prev) => ({
          frame: p.frame,
          total: p.total,
          unbounded,
          elapsedYears: p.elapsedYears,
          secondsPerStep: p.secondsPerStep ?? prev?.secondsPerStep ?? null,
        }));
        animationFrameRef.current = p.frame;
        setRunPhase(unbounded ? `Recorded ${p.frame} frames` : `Frame ${p.frame} of ${p.total}`);
      }
      // Keep the sidebar's "elapsed" readout climbing frame by frame instead of it
      // sitting frozen at the pre-recording value until the whole run resolves.
      setSummary((prev) => (prev ? { ...prev, elapsed_years: p.elapsedYears } : prev));
      // Likewise for the Stats panel -- GET /worlds/{world_id}/stats would just block on the
      // world lock for the whole run, so this stream-carried snapshot (see api.ts's
      // AnimateProgress) is what lets it update live instead (GitHub issue #155).
      if (p.stats) applyStats(p.stats);
      if (p.imageBase64) {
        // Paint the frame onto the main map. renderRequestIdRef is bumped so any
        // pre-animation refresh() still in flight can't clobber it afterward.
        renderRequestIdRef.current++;
        shownRenderViewRef.current = null; // a frame, not any one view's render
        setRenderData({ projection: frameProjection, elapsed_years: p.elapsedYears, image_base64: p.imageBase64 });
      }
    },
    [applyStats],
  );

  const finishAnimationSuccess = useCallback(
    async (id: WorldId, result: AnimateResponse, numFrames: number, unbounded: boolean) => {
      if (worldIdRef.current !== id) return;
      if (result.error) {
        const recovery = await fetchAnimationRecovery(id).catch(() => null);
        if (worldIdRef.current !== id) return;
        setAnimationFailure({
          failure: { frame: animationFrameRef.current, total: numFrames, unbounded, error: result.error, partialVideo: true },
          recovery,
        });
      }
      setAnimationResult(result);
      await handleWorldAdvanced(result);
    },
    [handleWorldAdvanced],
  );

  const finishAnimationError = useCallback(
    async (id: WorldId, error: unknown, numFrames: number, unbounded: boolean) => {
      if (worldIdRef.current !== id) return;
      const recovery = await fetchAnimationRecovery(id).catch(() => null);
      if (worldIdRef.current !== id) return;
      setAnimationFailure({
        failure: { frame: animationFrameRef.current, total: numFrames, unbounded, error: String(error) },
        recovery,
      });
    },
    [],
  );

  // A tessellated recording draws its frames in this tab (#1166): one recorder per run, which
  // fetches each published frame, draws it offscreen with the live view's renderer and uploads it.
  const startRecorder = useCallback(
    async (
      id: WorldId,
      params: {
        projection: Projection; rotation: number[]; lines: TessellatedLines; distance: number;
        width?: number; height?: number;
      },
    ): Promise<TessellatedRecorder> => {
      const createRenderer = await createGlFrameRenderer();
      const source = createRenderer({
        ...params, width: params.width ?? RENDER_WIDTH, height: params.height ?? RENDER_HEIGHT,
      });
      const recorder = createTessellatedRecorder(
        source,
        {
          fetchFrame: async (frame) => {
            const body = await fetchAnimationFrame(id, frame);
            return body === null ? null : parseRecordingFrame(body);
          },
          uploadFrame: (frame, png) => uploadAnimationFrame(id, frame, png),
        },
        (_frame, png) => {
          setRecordingPreviewUrl((prev) => {
            if (prev) URL.revokeObjectURL(prev);
            return URL.createObjectURL(png);
          });
        },
        (e) => {
          // The server keeps every frame encoded so far: ending the run gives a partial video.
          setError(`Recording stopped: this tab couldn't draw a frame (${String(e)})`);
          stopAnimation(id).catch(() => {});
        },
      );
      recorderRef.current?.dispose();
      recorderRef.current = recorder;
      return recorder;
    },
    [],
  );

  const stopRecorder = useCallback(() => {
    recorderRef.current?.dispose();
    recorderRef.current = null;
    setRecordingPreviewUrl((prev) => {
      if (prev) URL.revokeObjectURL(prev);
      return null;
    });
  }, []);

  // The Record toolbar button's AnimationModal -- run the whole recording in the background.
  // Each streamed frame's PNG is painted straight onto the main map (the run holds the server
  // world lock, so a normal render would 503 -- see api.ts/main.py), so the main display
  // doubles as the animation preview; every world-mutating control is disabled until it
  // finishes or the Stop button ends it (see `animating`, handleStopAnimation).
  const handleStartAnimation = useCallback(
    async ({
      numFrames,
      stepsPerFrame,
      unbounded,
      previewIntermediateSteps = false,
      resume,
    }: {
      numFrames: number;
      stepsPerFrame: number;
      unbounded: boolean;
      previewIntermediateSteps?: boolean;
      // A recovery resumes the interrupted run's own view and line layers, not the current UI's.
      resume?: { view: MapView; lines?: TessellatedLines; distance?: number };
    }) => {
      setShowAnimationModal(false);
      const view = resume?.view ?? mapViewRef.current;
      const lines = resume?.lines ?? tessellatedLines;
      const distance = resume?.distance ?? globeDistanceRef.current;
      // The tessellated views are drawn in the browser: this tab renders their frames (#1166).
      let recorder: TessellatedRecorder | null = null;
      if (isTessellatedView(view) && worldIdRef.current) {
        try {
          recorder = await startRecorder(worldIdRef.current, {
            projection, rotation, lines, distance,
          });
        } catch (e) {
          setError(`Can't record this view: ${String(e)}`);
          return;
        }
      }
      setError(null);
      setAnimationResult(null);
      setAnimationSaveError(null);
      setAnimationStopping(false);
      setAnimation({
        frame: 0,
        total: numFrames,
        unbounded,
        elapsedYears: summary?.elapsed_years ?? null,
        secondsPerStep: null,
      });
      animationFrameRef.current = 0;
      setOverlayCollapsed(false);
      setRunPhase(null);
      const id = worldIdRef.current;
      if (id) {
        activeAnimationWorldRef.current = id;
        writeAnimationOverlayCollapsed(id, false);
      }
      try {
        const result = await animateWorld(
          id!,
          projection,
          view,
          RENDER_WIDTH,
          RENDER_HEIGHT,
          rotation,
          stepYears,
          stepsPerFrame,
          numFrames,
          (p) => applyAnimationProgress(id!, projection, unbounded, p),
          undefined,
          unbounded,
          previewIntermediateSteps,
          recorder ? { ...lines, globeDistance: distance } : undefined,
          recorder ? (frame) => recorder.frameReady(frame) : undefined,
        );
        await finishAnimationSuccess(id!, result, numFrames, unbounded);
      } catch (e) {
        // A failed recording ends in the "Animation stopped" dialog, not a bare
        // error (#638): the server kept every completed frame's simulation work,
        // so offer resuming from the last checkpoint.
        await finishAnimationError(id!, e, numFrames, unbounded);
      } finally {
        if (recorder) stopRecorder();
        if (id) {
          clearAnimationOverlayCollapsed(id);
          if (activeAnimationWorldRef.current === id) activeAnimationWorldRef.current = null;
        }
        setAnimation(null);
        setAnimationStopping(false);
        setRunPhase(null);
      }
    },
    [
      projection, rotation, stepYears, summary?.elapsed_years, tessellatedLines, applyAnimationProgress,
      finishAnimationSuccess, finishAnimationError, startRecorder, stopRecorder,
    ],
  );

  // The stopped-animation dialog's "Recover..." button (#638): resumes the frames
  // the failed run never reached as a new bounded run from the checkpointed world,
  // which already holds the completed frames' simulation work. The resumed run's
  // own save dialog follows normally; the lost partial video can't be rebuilt.
  const handleRecoverAnimation = useCallback(async () => {
    const failed = animationFailure;
    if (!failed || !failed.recovery) return;
    const remaining = failed.recovery.total_frames - failed.recovery.completed_frames;
    if (remaining < 1) return;
    // Resuming would splice elevation frames onto a video of the biome or a climate layer.
    const resumeLines = failed.recovery.client_render ? linesFromClientRender(failed.recovery.client_render) : null;
    if (
      climateGate !== null
      && (viewNeedsClimate(failed.recovery.view) || (resumeLines !== null && (resumeLines.shading !== null || resumeLines.wind || resumeLines.oceanCurrents)))
    ) {
      setAnimationFailure(null);
      setError(`Can't resume this recording: ${climateGate}`);
      return;
    }
    setRecoveringAnimation(true);
    setAnimationFailure(null);
    try {
      await handleStartAnimation({
        numFrames: remaining,
        stepsPerFrame: failed.recovery.steps_per_frame,
        unbounded: false,
        resume: {
          view: failed.recovery.view as MapView,
          lines: failed.recovery.client_render && linesFromClientRender(failed.recovery.client_render),
          distance: failed.recovery.client_render?.globe_distance,
        },
      });
    } finally {
      setRecoveringAnimation(false);
    }
  }, [animationFailure, climateGate, handleStartAnimation]);

  // The Stop button while recording (toolbar, RunOverlay, or collapsed ProgressBar) --
  // asks the server to end the animation cleanly after its current frame (see api.ts's
  // stopAnimation) so it still finishes with a complete, saveable video rather than being
  // abandoned mid-run.
  const handleStopAnimation = useCallback(() => {
    setAnimationStopping(true);
    stopAnimation(worldIdRef.current!).catch((e) => {
      setAnimationStopping(false);
      setError(String(e));
    });
  }, []);

  // The save-or-discard dialog's "Save" button (see SaveAnimationModal.tsx) -- downloads the
  // finished MP4, then clears the server's buffered copy before closing. A failed save or
  // server dismissal keeps the dialog open with the reason so the user can retry (#961, #1033).
  const handleSaveAnimation = useCallback(async () => {
    if (!animationResult) return;
    try {
      saveRecordedVideo(animationResult);
    } catch (e) {
      console.error("[mantle-bloom] Saving the recording failed", e);
      setAnimationSaveError(String(e));
      return;
    }
    try {
      await dismissAnimationResult(animationResult.world_id, animationResult.jobId);
    } catch (e) {
      console.error("[mantle-bloom] Clearing the server recording failed", e);
      setAnimationSaveError(`Video downloaded, but clearing the server copy failed (click Discard to retry): ${String(e)}`);
      return;
    }
    setAnimationSaveError(null);
    setAnimationResult(null);
  }, [animationResult]);

  // The save-or-discard dialog's "Discard" button -- clears the server's buffered copy and
  // throws away the finished video. Keeps the dialog open if the server DELETE fails so
  // the user can retry instead of hitting a 409 on the next Record (#1033).
  const handleDiscardAnimation = useCallback(async () => {
    if (!animationResult) return;
    try {
      await dismissAnimationResult(animationResult.world_id, animationResult.jobId);
    } catch (e) {
      console.error("[mantle-bloom] Clearing the server recording failed", e);
      setAnimationSaveError(`Clearing the server copy failed: ${String(e)}`);
      return;
    }
    setAnimationSaveError(null);
    setAnimationResult(null);
  }, [animationResult]);

  // Resets the view orientation back to the default (lat=0/lon=0, see rotation.ts) -- just
  // updates state, same as a completed drag; the effect below does the actual re-fetch.
  const handleRecenter = useCallback(() => {
    setRotation(IDENTITY_ROTATION);
    setCenterLatLon({ lat: 0, lon: 0 });
  }, []);

  // Click on the "Center: ..." readout opens the editable lat/lon popup (see the editingCenter
  // state above).
  const handleOpenCenterEdit = useCallback(() => {
    if (busy || !summary || animating || editingCenter) return;
    setCenterEditValue({ lat: formatCoordForEdit(centerLatLon.lat), lon: formatCoordForEdit(centerLatLon.lon) });
    setCenterEditError(null);
    setEditingCenter(true);
  }, [busy, summary, animating, editingCenter, centerLatLon]);

  const handleCancelCenterEdit = useCallback(() => {
    setEditingCenter(false);
    setCenterEditError(null);
  }, []);

  // Validates the typed lat/lon before committing it as the new view center -- same
  // rotationForCenter math MapCanvas's drag-to-pan gesture uses to commit a completed drag
  // (see rotationDrag.ts), just fed a typed target instead of a dragged one.
  const handleCommitCenterEdit = useCallback(() => {
    const latText = centerEditValue.lat.trim();
    const lonText = centerEditValue.lon.trim();
    const lat = Number(latText);
    const lon = Number(lonText);
    if (
      latText === "" || lonText === "" || !Number.isFinite(lat) || !Number.isFinite(lon) ||
      lat < -90 || lat > 90 || lon < -180 || lon > 180
    ) {
      setCenterEditError("Latitude must be -90 to 90 and longitude -180 to 180.");
      return;
    }
    setRotation(rotationForCenter((lat * Math.PI) / 180, (lon * Math.PI) / 180));
    setCenterLatLon({ lat, lon });
    setEditingCenter(false);
    setCenterEditError(null);
  }, [centerEditValue]);

  const selectedPlate = platesData.find((p) => p.plate_id === selectedPlateId) ?? null;
  const visibleRivers = riversData.filter(isVisibleRiver);
  const selectedRiver = visibleRivers.find((r) => r.river_id === selectedRiverId) ?? null;

  // Re-render with the current world whenever the projection, map view, view rotation, or the
  // Elevation view's terrain-relief toggles change -- all baked server-side into the returned
  // image (see api.ts's renderWorld). A completed drag (see MapCanvas's onRotationCommitted
  // below) just updates `rotation` state; this effect is what actually re-fetches, the same
  // pattern projection/mapView already used before rotation existed.
  useEffect(() => {
    if (summary) {
      refresh(projection, mapView, rotation);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [projection, mapView, rotation, showMountains, showPlainsPlateaus]);

  // Persists projection/mapView/rotation to VIEW_COOKIE_NAME on every change, so the next
  // page load's `initialView` (see loadViewCookie above) picks up wherever the user left off.
  useEffect(() => {
    setCookie(VIEW_COOKIE_NAME, JSON.stringify({
      version: VIEW_COOKIE_VERSION,
      projection, mapView: savedMapView, rotation, overlays: savedMapOverlays, tessellatedLines: persistedTessellatedLines,
    }));
  }, [projection, savedMapView, rotation, savedMapOverlays, persistedTessellatedLines]);

  // The world list and this tab's selection (#563). The list is refreshed after
  // local world actions and when the tab regains focus, so a second tab's new
  // world shows up without a reload.
  // A refresh never overwrites a list from a later-started one. Closing the
  // Delete confirm dialog refocuses the window, and that focus refresh can be
  // answered before the DELETE yet land after the delete's own refresh --
  // putting the deleted world back in the selector until the next poll. Keyed
  // on the newest committed request, not the newest started, so a later
  // request that fails doesn't also discard an earlier one's fresh list.
  const worldsRequestRef = useRef(0);
  const worldsCommittedRef = useRef(0);
  const refreshWorlds = useCallback(async (): Promise<WorldRecord[]> => {
    const request = ++worldsRequestRef.current;
    const { worlds: list } = await fetchWorlds();
    if (request > worldsCommittedRef.current) {
      worldsCommittedRef.current = request;
      setWorlds(list);
    }
    return list;
  }, []);

  useEffect(() => {
    refreshWorlds().catch(() => {
      // best-effort: the empty state still offers Add, which surfaces errors
    });
    const onFocus = () => refreshWorlds().catch(() => {});
    window.addEventListener("focus", onFocus);
    // Re-polls the world list so worlds created, renamed, published, or
    // started elsewhere show up without a reload or refocus (#597). Never
    // touches the selection: with no world selected the page stays empty.
    // Skipped while the tab is hidden.
    const timer = window.setInterval(() => {
      if (document.hidden) return;
      refreshWorlds().catch(() => {});
    }, WORLDS_POLL_MS);
    return () => {
      window.removeEventListener("focus", onFocus);
      window.clearInterval(timer);
    };
  }, [refreshWorlds]);

  // Selects a world: updates the URL (preserving ?deb), drops everything
  // derived from the previously shown world, and lets the restore effect below
  // load the new one. Responses already in flight for the old world check
  // `worldIdRef` before painting.
  const selectWorld = useCallback((id: WorldId | null) => {
    worldIdRef.current = id;
    setWorldId(id);
    if (id) window.history.replaceState(null, "", withWorldId(window.location.href, id));
    setSummary(null);
    // A render still out for the previous world must not land on this one.
    renderRequestIdRef.current++;
    shownRenderViewRef.current = null;
    setRendering(false);
    // Another world's applied toggle says nothing about the next one shown (#1295).
    appliedClimateRef.current = null;
    controlsEpochRef.current++;
    setAppliedClimate(null);
    // Drop everything derived from the previously shown world, so the old map,
    // overlays, stats, and error line can't linger under the new world's name
    // while its own restore loads (#563 S7, and N5 for the error line).
    setRenderData(null);
    setPlatesData([]);
    setRiversData([]);
    setMapRiversData(null);
    setCoastlineSegments([]);
    setLakesData([]);
    setFaultsData([]);
    setFaultSystemsData([]);
    setEarthquakesData([]);
    setVolcanoesData([]);
    setPlatesLayers(null);
    setStats(null);
    setStatsHistory([]);
    setError(null);
    setPlaying(false);
    setStopping(false);
    shownRevisionRef.current = undefined;
  }, []);

  // Picks a fresh unused exoplanet name into the dialog's Name field (#603).
  const refreshGenerateName = useCallback(() => {
    fetchSuggestedName().then(
      ({ name }) => setGenerateName(name),
      () => {},
    );
  }, []);

  // Opens the Generate World dialog for a brand-new planet: Create always adds
  // a world and never replaces the current one, so the dialog starts blank and
  // public, with an unused exoplanet pick filled in once it arrives. The
  // suggestion only lands if the user hasn't typed something meanwhile.
  const openGenerateDialog = useCallback(() => {
    setGenerateName("");
    setGeneratePublic(defaultGeneratePublic);
    setShowGenerateDialog(true);
    fetchSuggestedName().then(
      ({ name }) => setGenerateName((prev) => (prev === "" ? name : prev)),
      () => {},
    );
  }, [defaultGeneratePublic]);

  // Shares one world creation between rapid Generate confirmations: without it
  // a double-confirm could mint two worlds (and orphan one) before either selects.
  const createInflightRef = useRef<Promise<WorldId> | null>(null);

  const createAndSelectWorld = useCallback(async (name?: string | null): Promise<WorldId> => {
    if (!createInflightRef.current) {
      createInflightRef.current = (async (): Promise<WorldId> => {
        const record = await createWorld(name ?? undefined);
        await refreshWorlds();
        selectWorld(record.world_id);
        return record.world_id;
      })().finally(() => {
        createInflightRef.current = null;
      });
    }
    return createInflightRef.current;
  }, [refreshWorlds, selectWorld]);

  // Worlds only come into existence through an explicit creation action (the
  // Generate dialog's Add, via createAndSelectWorld above, or File > Load World's
  // import, via handleWorldImported below). #639's auto-minting on selection stays
  // removed: nothing here creates a world behind the user's back.

  // FileModal's "Load World" (#652) -- the save arrives as a brand-new record, so
  // unlike handleWorldReplaced there is nothing to sync into the live view:
  // refresh the menu and select the newcomer, and the selection-restore effect
  // loads it exactly like a world picked from the menu.
  const handleWorldImported = useCallback(async (record: WorldRecord) => {
    await refreshWorlds();
    selectWorld(record.world_id);
  }, [refreshWorlds, selectWorld]);

  // Rejects on failure, so each caller reports it in its own place.
  const handleRenameWorld = useCallback(async (id: WorldId, name: string) => {
    await patchWorld(id, { name });
    await refreshWorlds();
  }, [refreshWorlds]);

  // The Manage Worlds dialog's /view choices (#755): which world is the
  // default, and the shared presentation its viewers see. Reject on failure
  // like handleRenameWorld, so the dialog reports it.
  const handleWorldDefaultChange = useCallback(async (id: WorldId, isDefault: boolean) => {
    await patchWorld(id, { is_default: isDefault });
    await refreshWorlds();
  }, [refreshWorlds]);

  const handleViewerViewChange = useCallback(async (id: WorldId, viewerView: ViewerView) => {
    await patchWorld(id, { viewer_view: viewerView });
    await refreshWorlds();
  }, [refreshWorlds]);

  // Shares this tab's current map orientation with every /view viewer of the
  // world (#755): the owner's rotation becomes the shared one.
  const handleShareViewerOrientation = useCallback(async (id: WorldId) => {
    await patchWorld(id, { viewer_rotation: [...rotation] });
    await refreshWorlds();
  }, [refreshWorlds, rotation]);

  // The Controls modal's World tab: renaming and publishing apply to the
  // selected world immediately (#597). A blank name keeps the current one.
  const handleWorldNameChange = useCallback(async (name: string) => {
    const id = worldIdRef.current;
    if (!id) return;
    setError(null);
    try {
      await handleRenameWorld(id, name);
    } catch (e) {
      setError(String(e));
    }
  }, [handleRenameWorld]);

  const handleWorldPublicChange = useCallback(async (isPublic: boolean) => {
    const id = worldIdRef.current;
    if (!id) return;
    setError(null);
    try {
      await patchWorld(id, { is_public: isPublic });
      await refreshWorlds();
    } catch (e) {
      setError(String(e));
    }
  }, [refreshWorlds]);

  // The Manage Worlds dialog's Delete, on any world rather than just the selected
  // one. A failed delete rejects so the dialog can show it. Past that the world is
  // gone whatever else fails, so a failed refresh falls back to the local list
  // (the poll corrects it) and the selection still moves off the deleted world.
  const handleDeleteWorld = useCallback(async (id: WorldId) => {
    await deleteWorld(id);
    const list = await refreshWorlds().catch(() => {
      const remaining = worlds.filter((w) => w.world_id !== id);
      setWorlds(remaining);
      return remaining;
    });
    if (list.length === 0 || worldIdFromSearch(window.location.search) === id) {
      // Drop the stale ?world= so a reload shows the empty state instead of a
      // deleted ID. Not only for the selected world: picking "Select a world…"
      // leaves the URL as it was.
      const url = new URL(window.location.href);
      url.searchParams.delete("world");
      window.history.replaceState(null, "", `${url.pathname}${url.search}${url.hash}`);
    }
    if (worldIdRef.current === id) selectWorld(list[0]?.world_id ?? null);
  }, [refreshWorlds, selectWorld, worlds]);

  const handleGenerate = useCallback(async () => {
    // Null until the world being generated into is known: the selection may
    // move mid-run (once the selector stays enabled for other states), so every
    // commit and the error line below bail when it no longer matches instead of
    // painting the old world over the new one.
    let id: WorldId | null = null;
    setBusyKind("generate");
    setBusy(true);
    setGenProgress(undefined);
    setRunPhase(null);
    setOverlayCollapsed(false);
    // The dialog goes away the moment Generate is pressed: the spinner overlay covers
    // the run from here, and a failure surfaces as the error dialog, not a reopened
    // dialog (#629).
    setShowGenerateDialog(false);
    setError(null);
    try {
      // Add always adds a world and never replaces the current one: mint a fresh
      // record even when one is already selected.
      id = await createAndSelectWorld();
      // The "Premade worlds" sketch and the "Human-made" painting ride along as bare base64
      // payloads -- strip the data URL's `data:image/png;base64,` prefix.
      const sketchBase64 = generateMode === "premade" && sketchImageDataUrl ? sketchImageDataUrl.split(",", 2)[1] ?? null : null;
      const paint = paintRequest(generateMode === "human" ? paintedPlanet : null);
      // The "Debugging Worlds" tab's generateDebugWorld has no progress stream to report --
      // its scripted scenarios are tiny and generate near-instantly (see debug_worlds.py) --
      // so genProgress just stays undefined (indeterminate) for that path.
      // Fresh worlds always start with the UI march default (on, #1007), matching
      // the reset below -- not the previous world's toggle, which stays behind.
      const generateIdentity = { name: generateName.trim() || null, isPublic: generatePublic, simulateGlacierMarch: DEFAULT_SIMULATE_GLACIER_MARCH };
      const s =
        generateMode === "debug"
          ? await generateDebugWorld(id!, debugScenario, seed, generateIdentity)
          : await generateWorld(id!, {
              seed,
              ...generateIdentity,
              cratonsFirst: generateMode === "random" ? cratonsFirst : false,
              syntheticRelief: generateMode === "random" && cratonsFirst ? syntheticRelief : false,
              keepLandOffPoles: generateMode === "random" && keepLandOffPoles,
              continentalFraction: continentalPercent / 100,
              landFraction: landPercent / 100,
              axialTiltDeg,
              planetRadiusKm: planetGenerate.planetRadiusKm,
              surfaceGravityMS2: planetGenerate.surfaceGravityMS2,
              atmospherePressureBar: planetGenerate.atmospherePressureBar,
              greenhouseOpticalDepth: planetGenerate.greenhouseOpticalDepth,
              atmosphereMode: planetGenerate.atmosphereMode,
              co2Ppm: planetGenerate.co2Ppm,
              backgroundPressureBar: planetGenerate.backgroundPressureBar,
              groundAlbedoShort: planetGenerate.groundAlbedoShort,
              groundAlbedoLong: planetGenerate.groundAlbedoLong,
              vegetationAlbedoShort: planetGenerate.vegetationAlbedoShort,
              vegetationAlbedoLong: planetGenerate.vegetationAlbedoLong,
              oceanAlbedoShort: planetGenerate.oceanAlbedoShort,
              oceanAlbedoLong: planetGenerate.oceanAlbedoLong,
              snowAlbedoShort: planetGenerate.snowAlbedoShort,
              snowAlbedoLong: planetGenerate.snowAlbedoLong,
              iceAlbedoShort: planetGenerate.iceAlbedoShort,
              iceAlbedoLong: planetGenerate.iceAlbedoLong,
              waterInventoryMultiplier: planetGenerate.waterInventoryMultiplier,
              solarMultiplier: planetGenerate.solarMultiplier,
              starTemperatureK: planetGenerate.starTemperatureK,
              obliquityWobbleDeg: planetGenerate.obliquityWobbleDeg,
              obliquityWobblePeriodYears: planetGenerate.obliquityWobblePeriodYears,
              moonCount: planetGenerate.moonCount,
              moonSizeEarthMoons: planetGenerate.moonSizeEarthMoons,
              dayLengthHours: planetGenerate.dayLengthHours,
              yearLengthEarthYears: planetGenerate.yearLengthEarthYears,
              nodeDensity: detail,
              initialSoilMaturity: initialSoilMaturityPercent / 100,
              climateDensity: climateDensityForDetail(detail),
              numPlates: autoPlates ? null : numPlates,
              voronoiPoints,
              sketchImageBase64: sketchBase64,
              ...paint,
              paintCratons,
              premadeWorldId: generateMode === "premade" ? premadeWorldId : null,
              onProgress: (p) => {
                if (worldIdRef.current === id) {
                  setGenProgress(p.fraction);
                  // Heartbeat ticks carry a fraction but no phase (#611): they move
                  // the bar without clearing the current phase text.
                  if (p.phase !== undefined) {
                    setRunPhase(p.phase);
                    setRunGroup(p.group ?? null);
                  }
                }
              },
            });
      if (worldIdRef.current !== id) return;
      // Push the UI defaults that diverge from the backend world defaults
      // (lake/glacier substeps & stops, RFC 0018 splitting, the #998
      // braking/mantle-flow/force-form setting -- #1007, #998) so the new world itself, not just the controls below, starts
      // from them. Loading a world never does this: it adopts stored values.
      const controls = await updateControls(id, freshWorldControls());
      if (worldIdRef.current !== id) return;
      applyPlanetControlsState(controls);
      if (controls.controls_error) setError(controls.controls_error);
      setSummary(s);
      setCrossSectionWorldRevision((revision) => revision + 1);
      setSelectedPlateId(null);
      setSelectedRiverId(null);
      setSelectedBasin(null);
      setSelectedBasinKind(null);
      setStatsHistory([]); // plate ids and elapsed_years both reset with a fresh world
      setSeaLevelM(controls.sea_level_m);
      setSolarMultiplier(controls.solar_multiplier);
      setIceAgePeriodYears(DEFAULT_ICE_AGE_PERIOD_YEARS);
      setSimulatePlateMovement(DEFAULT_SIMULATE_PLATE_MOVEMENT);
      setSimulateClimateBiomes(DEFAULT_SIMULATE_CLIMATE_BIOMES);
      setSimulateGlacierMarch(DEFAULT_SIMULATE_GLACIER_MARCH);
      setLakeStepYears(DEFAULT_LAKE_STEP_YEARS);
      setGroundwaterShare(controls.groundwater_share);
      setLakeStopMode(DEFAULT_LAKE_STOP_MODE);
      setLakeMaxSubsteps(DEFAULT_LAKE_MAX_SUBSTEPS);
      setGlacierStepYears(DEFAULT_GLACIER_STEP_YEARS);
      setGlacierStopMode(DEFAULT_GLACIER_STOP_MODE);
      setGlacierMaxSubsteps(DEFAULT_GLACIER_MAX_SUBSTEPS);
      setFaultDeformationMode(DEFAULT_FAULT_DEFORMATION_MODE);
      setSplitMethod(DEFAULT_SPLIT_METHOD);
      // A debug world starts with diagnostics already on server-side (see debug_worlds.py) --
      // match that here rather than resetting to the ordinary default.
      setDebugDiagnostics(generateMode === "debug" ? true : DEFAULT_DEBUG_DIAGNOSTICS);
      setTuning(DEFAULT_TUNING);
      // Names (and the public flag) live on the world list, so refresh it too.
      const view = effectiveViewFor(s, appliedToggleFor(controls, s.world_id));
      await Promise.all([refresh(projection, view, rotation), refreshPlates(), refreshRivers(), refreshLakes(), refreshFaults(), recordStats(), refreshWorlds()]);
    } catch (e) {
      if (worldIdRef.current === id) setError(String(e));
    } finally {
      setBusy(false);
      setGenProgress(undefined);
      setRunPhase(null);
    }
  }, [
    seed, cratonsFirst, syntheticRelief, keepLandOffPoles, continentalPercent, landPercent, axialTiltDeg, planetGenerate, detail, initialSoilMaturityPercent, autoPlates, numPlates, voronoiPoints,
    generateMode, sketchImageDataUrl, paintedPlanet, paintCratons, premadeWorldId, debugScenario, projection, rotation, refresh, refreshPlates, refreshRivers, refreshLakes, refreshFaults, recordStats, createAndSelectWorld, generateName, generatePublic, refreshWorlds, applyPlanetControlsState, effectiveViewFor, appliedToggleFor,
  ]);

  // Restores the selected world's map after a browser refresh or a world
  // switch: worlds live in server memory (see backend main.py), so one is
  // often still there even though this component's state starts blank. A 404
  // (an empty record, or one deleted in another tab) leaves the blank state;
  // a deleted selection falls back to the list.
  useEffect(() => {
    if (!worldId) return;
    let cancelled = false;
    (async () => {
      try {
        const s = await fetchWorldSummary(worldId);
        if (!cancelled && worldIdRef.current === worldId) await handleWorldReplaced(s);
      } catch {
        if (!cancelled && worldIdRef.current === worldId) {
          refreshWorlds()
            .then((list) => {
              if (worldIdRef.current === worldId && !list.some((w) => w.world_id === worldId)) {
                selectWorld(list[0]?.world_id ?? null);
              }
            })
            .catch(() => {});
        }
      }
    })();
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [worldId]);

  // Play and Stop set the server's run status (#375): the server steps the world itself, so
  // it keeps running with this tab closed, and across a server restart. This tab follows it
  // with a long poll, refreshing the map whenever the world moves on.
  const handlePlay = useCallback(async () => {
    setError(null);
    // The run loop streams no phases, so the overlay shows a generic line for it (#629).
    // Stepping starts on the progress line, not the pop-out overlay (#653): the toolbar's
    // Stop button stays clickable either way, and the line's pop-out icon re-opens it.
    setOverlayCollapsed(true);
    setRunPhase(PLAYING_FALLBACK_PHASE);
    setRunGroup(null);
    setGenProgress(undefined);
    try {
      setPlaying((await setRunState(worldIdRef.current!, true, stepYears)).running);
    } catch (e) {
      setError(String(e));
      setRunPhase(null);
    }
  }, [stepYears]);

  // Leaves `playing` to the follow loop below, which ends it once the server is idle: a step
  // under way when Stop is pressed still finishes, and should still reach the map.
  const handleStopRun = useCallback(async () => {
    setStopping(true);
    try {
      await setRunState(worldIdRef.current!, false);
    } catch (e) {
      // A 500 means stopped but not saved; anything else may not have stopped at all. Either
      // way the follow loop reports what the server is actually doing.
      setError(String(e));
      setStopping(false);
    }
  }, []);

  // A change of step size while running takes effect on the server's next step.
  const handleStepYearsChange = useCallback((years: number) => {
    setStepYears(years);
    const lakeBound = maxSubstepsBound(years, lakeStepYears);
    const glacierBound = maxSubstepsBound(years, glacierStepYears);
    const nextControls: { lakeMaxSubsteps?: number; glacierMaxSubsteps?: number } = {};
    if (lakeMaxSubsteps > lakeBound) {
      setLakeMaxSubsteps(lakeBound);
      nextControls.lakeMaxSubsteps = lakeBound;
    }
    if (glacierMaxSubsteps > glacierBound) {
      setGlacierMaxSubsteps(glacierBound);
      nextControls.glacierMaxSubsteps = glacierBound;
    }
    if (nextControls.lakeMaxSubsteps !== undefined || nextControls.glacierMaxSubsteps !== undefined) {
      pushControls(nextControls);
    }
    if (playing) setRunState(worldIdRef.current!, true, years).catch((e) => setError(String(e)));
  }, [playing, lakeStepYears, glacierStepYears, lakeMaxSubsteps, glacierMaxSubsteps, pushControls]);

  // The world revision this tab last showed while following a run.
  const shownRevisionRef = useRef<string | undefined>(undefined);
  useEffect(() => {
    if (runPhase === null) setRunGroup(null);
  }, [runPhase]);
  const worldAdvancedRef = useRef(handleWorldAdvanced);
  worldAdvancedRef.current = handleWorldAdvanced;

  // While the server runs the world, shows which phase its current step is in (#801). The follow
  // loop below long-polls, which only wakes when the world moves on, so the phase text gets a
  // short poll of its own; the runner publishes it without touching the run version.
  useEffect(() => {
    if (!playing || !worldId) return;
    let cancelled = false;
    const timer = window.setInterval(() => {
      fetchRunState(worldId)
        .then((run) => {
          if (cancelled || worldIdRef.current !== worldId) return;
          const view = playingPhaseView(run.phase);
          setRunPhase(view.phase);
          setRunGroup(view.group);
          setGenProgress(view.fraction);
        })
        .catch(() => {
          // best-effort: the follow loop below reports a refused or failed poll
        });
    }, RUN_PHASE_POLL_MS);
    // Not resetting genProgress here: this cleanup also runs when the selection moves on, and
    // that must not wipe a Generate or load that is mid-run. The follow loop's finish() does.
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [playing, worldId]);

  // The same short poll while a recording runs, so the overlay names the step's phase between
  // frames (#801). /run answers without the world lock the recording holds.
  const recordingWorldId = animation !== null ? worldId : null;
  useEffect(() => {
    if (!recordingWorldId) return;
    let cancelled = false;
    const timer = window.setInterval(() => {
      fetchRunState(recordingWorldId)
        .then((run) => {
          if (cancelled || worldIdRef.current !== recordingWorldId) return;
          setAnimationPhase(run.phase ? { label: run.phase.label, group: run.phase.group } : null);
          const rate = run.animation?.seconds_per_step;
          if (typeof rate === "number") {
            setAnimation((prev) => (prev ? { ...prev, secondsPerStep: rate } : prev));
          }
        })
        .catch(() => {
          // best-effort, like Play's poll above
        });
    }, RUN_PHASE_POLL_MS);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
      setAnimationPhase(null);
    };
  }, [recordingWorldId]);

  // Polls the run state until the server is idle (stopped, with no step under way), showing
  // each new revision. `shownRevisionRef` carries the revision on screen from one run to the
  // next, so a world that moved in between is shown when the next run starts.
  useEffect(() => {
    if (!playing || !worldId) return;
    const controller = new AbortController();
    const finish = (message: string | null) => {
      if (message) setError(message);
      setPlaying(false);
      setStopping(false);
      setRunPhase(null);
      setGenProgress(undefined);
    };
    (async () => {
      let runVersion: number | undefined;
      while (!controller.signal.aborted) {
        try {
          // The first request answers at once, with the run_version later ones wait past.
          const after = runVersion === undefined ? undefined : shownRevisionRef.current;
          const run = await fetchRunState(worldIdRef.current!, after, runVersion, controller.signal);
          // The selection moved on mid-poll (the effect's cleanup aborts too, but a
          // resolved fetch can slip past it): drop it rather than following the old
          // world's run under the new world's name (#563 S7).
          if (worldIdRef.current !== worldId) return;
          runVersion = run.run_version;
          const revision = run.world?.revision;
          if (revision !== shownRevisionRef.current) {
            const hadOne = shownRevisionRef.current !== undefined;
            shownRevisionRef.current = revision;
            if (hadOne && revision !== undefined) {
              const s = await fetchWorldSummary(worldIdRef.current!, );
              await worldAdvancedRef.current(s);
            }
          }
          if (!run.running && !run.stepping) return finish(run.error);
        } catch (e) {
          if (controller.signal.aborted) return;
          if (e instanceof RunStateRefused) return finish(String(e));
          await new Promise((resolve) => setTimeout(resolve, RUN_POLL_RETRY_MS));
        }
      }
    })();
    return () => controller.abort();
  }, [playing, worldId]);

  // A run or background animation the server already has going (started before a refresh,
  // from another tab, or resumed after a restart) reconnects on load (#375, #1033).
  useEffect(() => {
    if (!worldId) return;
    const controller = new AbortController();
    fetchRunState(worldId, undefined, undefined, controller.signal)
      .then((run) => {
        if (controller.signal.aborted || worldIdRef.current !== worldId) return;
        shownRevisionRef.current = run.world?.revision;
        if (run.running) {
          if (Number.isFinite(run.step_years) && run.step_years > 0) {
            setStepYears(Math.round(run.step_years));
          }
          setPlaying(true);
          // Same collapsed default as a fresh Play press above (#653).
          setOverlayCollapsed(true);
          setRunPhase(PLAYING_FALLBACK_PHASE);
        }
        const job = run.animation;
        if (!job || activeAnimationWorldRef.current === worldId) return;
        if (job.active) {
          activeAnimationWorldRef.current = worldId;
          setAnimation({
            frame: job.frame,
            total: job.total,
            unbounded: job.unbounded,
            elapsedYears: job.elapsed_years,
            secondsPerStep: typeof job.seconds_per_step === "number" ? job.seconds_per_step : null,
          });
          animationFrameRef.current = job.frame;
          setAnimationStopping(job.stopping);
          setOverlayCollapsed(readAnimationOverlayCollapsed(worldId));
          setRunPhase(
            job.frame > 0
              ? (job.unbounded ? `Recorded ${job.frame} frames` : `Frame ${job.frame} of ${job.total}`)
              : null,
          );
          const clearAttached = () => {
            stopRecorder();
            if (!controller.signal.aborted) {
              clearAnimationOverlayCollapsed(worldId);
              setAnimation(null);
              setAnimationStopping(false);
              setRunPhase(null);
            }
            if (activeAnimationWorldRef.current === worldId) activeAnimationWorldRef.current = null;
          };
          // A tessellated recording's frames are drawn by whichever tab is attached: pick the
          // run up again here after a reload (#1166).
          const attachRecorder = async (): Promise<TessellatedRecorder | null> => {
            const cr = job.client_render;
            if (job.mode !== "client_rendered" || !cr) return null;
            return startRecorder(worldId, {
              projection: job.projection,
              rotation: cr.rotation ? cr.rotation.split(",").map(Number) : IDENTITY_ROTATION,
              lines: linesFromClientRender(cr),
              distance: cr.globe_distance,
              width: cr.width,
              height: cr.height,
            }).catch((e) => {
              setError(`Can't carry on recording this view: ${String(e)}`);
              return null;
            });
          };
          const attachActive = async (retriesLeft: number) => {
            const recorder = await attachRecorder();
            if (controller.signal.aborted) {
              stopRecorder();
              return;
            }
            attachAnimationStream(
              worldId,
              (p) => applyAnimationProgress(worldId, job.projection, job.unbounded, p),
              controller.signal,
              recorder ? (frame) => recorder.frameReady(frame) : undefined,
            )
              .then(async (result) => {
                await finishAnimationSuccess(worldId, result, job.total, job.unbounded);
                clearAttached();
              })
              .catch(async (e) => {
                if (controller.signal.aborted) {
                  clearAttached();
                  return;
                }
                if (retriesLeft > 0) {
                  const nextRun = await fetchRunState(worldId, undefined, undefined, controller.signal).catch(() => null);
                  if (controller.signal.aborted || worldIdRef.current !== worldId) {
                    clearAttached();
                    return;
                  }
                  if (nextRun?.animation?.active || nextRun?.animation?.has_result) {
                    setAnimationStopping(Boolean(nextRun.animation.stopping));
                    attachActive(retriesLeft - 1);
                    return;
                  }
                }
                await finishAnimationError(worldId, e, job.total, job.unbounded);
                clearAttached();
              });
          };
          attachActive(1);
          return;
        }
        if (job.has_result) {
          attachAnimationStream(worldId, undefined, controller.signal)
            .then(async (result) => {
              if (controller.signal.aborted || worldIdRef.current !== worldId) return;
              if (result.error) {
                const recovery = await fetchAnimationRecovery(worldId).catch(() => null);
                if (controller.signal.aborted || worldIdRef.current !== worldId) return;
                setAnimationFailure({
                  failure: {
                    frame: job.frame,
                    total: job.total,
                    unbounded: job.unbounded,
                    error: result.error,
                    partialVideo: true,
                  },
                  recovery,
                });
              }
              setAnimationResult(result);
              // Refresh from the live world summary rather than applying the cached
              // recording snapshot, in case another tab stepped the world afterward (#1033).
              const liveSummary = await fetchWorldSummary(worldId).catch(() => null);
              if (liveSummary && !controller.signal.aborted && worldIdRef.current === worldId) {
                await handleWorldAdvanced(liveSummary);
              }
            })
            .catch(() => {
              // best-effort: result may have been dismissed in another tab
            });
          return;
        }
        if (job.error) {
          animationFrameRef.current = job.frame;
          finishAnimationError(worldId, job.error, job.total, job.unbounded).finally(() => {
            dismissAnimationResult(worldId, job.job_id).catch(() => {});
          });
        }
      })
      .catch(() => {
        // best-effort: without it, Play still shows the run's state once pressed
      });
    return () => controller.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [worldId]);

  // The view props every client-drawn inspector takes (see InspectorCanvas.tsx).
  const inspectorView: InspectorViewProps = {
    width: RENDER_WIDTH,
    height: RENDER_HEIGHT,
    displayWidth: DISPLAY_WIDTH,
    displayHeight: DISPLAY_HEIGHT,
    projection,
    rotation,
    onRotationPreview: (latDeg, lonDeg) => setCenterLatLon({ lat: latDeg, lon: lonDeg }),
    onRotationCommitted: (newRotation) => setRotation(newRotation),
    interactionDisabled: animating,
  };

  // The run overlay's inputs (#629): which run is showing, its headline, phase text,
  // and fraction when the run reports one. Play's run loop streams no checkpoints, so
  // it gets the generic phase and no fraction.
  const runActive = busy || playing || animation !== null;
  const overlayHeadline = animation ? "Recording animation" : busy ? (busyKind === "load" ? "Loading, rebuilding render cache & resolving climate" : "Generating world") : "Run in progress";
  // While recording, the frame counter is the headline's context and the step's own phase (and
  // its learn links) is the text, once the server has reported one.
  const recordingPhase = animation && animationPhase ? animationPhase : null;
  const shownPhase = recordingPhase ? recordingPhase.label : runPhase;
  const shownGroup = recordingPhase ? recordingPhase.group : runGroup;
  const shownContext = recordingPhase ? runPhase : null;
  const animationStepRate =
    animation && animation.secondsPerStep !== null ? formatStepDuration(animation.secondsPerStep) : null;
  const overlayFraction =
    animation && !animation.unbounded && animation.total > 0
      ? animation.frame / animation.total
      : busy || playing
        ? genProgress
        : undefined;

  return (
    <div style={{ fontFamily: "system-ui, sans-serif", color: "#e6e8ef", padding: 24 }}>
      <div style={{ display: "flex", gap: 16, alignItems: "flex-start" }}>
        <div style={{ display: "flex", flexDirection: "column", gap: 8, width: 170, flexShrink: 0 }}>
          <h1 style={{ fontSize: 20, marginTop: 0, marginBottom: 4, textAlign: "center" }}>Mantle-Bloom</h1>
          <p style={{ opacity: 0.7, marginTop: 0, marginBottom: 16 }}>
            Physical World Builder
          </p>
          <AdminSession session={session} />

          <button
            onClick={() => setShowFileModal(true)}
            disabled={animating}
            style={{ fontSize: 12 }}
          >
            📁 File...
          </button>
          {/* The run's pulsing line (#629): during a generate it carries the live
              fraction; once the overlay's X collapses it, the line stays behind for every
              run type, with its pop-out icon to re-open the overlay. */}
          {(busy || (runActive && overlayCollapsed)) && (
            <ProgressBar
              label={overlayHeadline}
              text={
                shownPhase
                  ? `${overlayHeadline}: ${shownContext ? `${shownContext} · ` : shownGroup ? `${groupName(shownGroup)} · ` : ""}${animationStepRate ? `${animationStepRate} · ` : ""}${shownPhase}`
                  : animationStepRate
                    ? `${overlayHeadline}: ${animationStepRate}`
                    : overlayHeadline
              }
              fraction={overlayFraction}
              onStop={animating ? handleStopAnimation : undefined}
              stopping={animationStopping}
              stopLabel="Stop recording"
              onExpand={
                overlayCollapsed
                  ? () => {
                      setOverlayCollapsed(false);
                      if (animating && worldId) writeAnimationOverlayCollapsed(worldId, false);
                    }
                  : undefined
              }
            />
          )}
          {/* Map renders have no run behind them, so the overlay above never covers
              them -- rotation commits and view switches get the same indeterminate
              line instead, suppressed while a run's own display is up (#634). */}
          {rendering && !runActive && (
            <ProgressBar label="Rendering map" />
          )}
          {runActive && !overlayCollapsed && (
            <RunOverlay
              headline={overlayHeadline}
              phase={shownPhase}
              group={shownGroup}
              context={shownContext}
              subcontext={animationStepRate}
              fraction={overlayFraction}
              onStop={animating ? handleStopAnimation : undefined}
              stopping={animationStopping}
              stopLabel="⏹ Stop recording"
              onCollapse={() => {
                setOverlayCollapsed(true);
                if (animating && worldId) writeAnimationOverlayCollapsed(worldId, true);
              }}
            />
          )}

          {/* The world selector (#563): this tab's selection lives in
              `?world=<id>`, so tabs can show different worlds. Generating a
              world populates only the selected record. */}
          <fieldset style={{ border: "1px solid #333", borderRadius: 6, padding: 8, fontSize: 12 }}>
            <legend style={{ fontSize: 11 }}>World</legend>
            {worlds.length === 0 ? (
              <div style={{ opacity: 0.7, marginBottom: 6 }}>No worlds have been created yet.</div>
            ) : (
              <select
                value={worldId ?? ""}
                onChange={(e) => selectWorld(e.target.value || null)}
                // An explicit empty option: without it the browser would display the
                // first world while nothing is actually selected (#597: starting
                // with no world is the point), and that world would then be
                // unpickable since picking it fires no change event.
                disabled={busy || animating || playing}
                title={busy || animating || playing ? "Stop the current operation first" : undefined}
                style={{ width: "100%", fontSize: 12, marginBottom: 6 }}
                aria-label="World"
              >
                <option value="">Select a world…</option>
                {worlds.map((w) => (
                  <option key={w.world_id} value={w.world_id}>
                    {worldLabel(w)}
                  </option>
                ))}
              </select>
            )}
            <div style={{ display: "flex", gap: 6, marginBottom: 6 }}>
              <button onClick={openGenerateDialog} disabled={busy || animating || playing} style={{ flex: 1, fontSize: 12 }} title="Open the Generate World dialog">
                Create...
              </button>
              <button
                onClick={() => setShowManageWorlds(true)}
                disabled={worlds.length === 0 || busy || animating || playing}
                style={{ flex: 1, fontSize: 12 }}
                title="Rename or delete worlds"
              >
                Manage...
              </button>
            </div>
          </fieldset>

          <button onClick={() => setShowStatsModal(true)} disabled={!summary && !stats} style={{ fontSize: 12 }}>
            📊 Stats…
          </button>

          <button
            onClick={() => setShowControlsModal(true)}
            disabled={!summary && !animating}
            style={{ fontSize: 12 }}
          >
            🎛️ Controls…
          </button>

          <fieldset style={{ border: "1px solid #333", borderRadius: 6, padding: 8, fontSize: 12 }}>
            <legend style={{ fontSize: 11 }}>Time</legend>
            <button
              type="button"
              onClick={() => setShowTimeModal(true)}
              disabled={!summary || animating}
              style={{ width: "100%", fontSize: 12, marginBottom: 6 }}
            >
              {stepYears.toLocaleString()} years/step…
            </button>
            {/* Play / Stop / Record -- the classic tape-deck order. Play has the server advance
                the world continuously (a step of "Years per step" at a time, see handlePlay)
                until Stop is pressed; Record opens AnimationModal to configure and
                start a video recording, which Stop also ends (cleanly -- see
                handleStopAnimation). Stop is only enabled while one of the two is running.
                Ending a recording, whether by Stop or by running its course, resolves
                handleStartAnimation's animateWorld call and pops up SaveAnimationModal
                (below) to save or discard the finished MP4 -- there's no separate "ready"
                panel to go looking for elsewhere in the sidebar for that part. A fixed-frame
                recording does still get its own sidebar panel *while it runs* (frame X of Y,
                below); a "keep going until Stop" one (the AnimationModal default) instead
                relies on the map's live preview and the ticking "elapsed" readout for
                progress, since it has no fixed total to show a fraction of. */}
            <div style={{ display: "flex", gap: 6 }}>
              <button
                onClick={handlePlay}
                disabled={busy || !summary || animating || playing}
                title="Play"
                aria-label="Play"
                // Green while clickable, same "color signals affordance" treatment as Record's
                // red (below) -- both go back to the default (undefined) color once disabled.
                style={{
                  flex: 1, fontSize: 15, lineHeight: 1, padding: "4px 0",
                  color: busy || !summary || animating || playing ? undefined : "#27c93f",
                }}
              >
                ▶
              </button>
              <button
                onClick={() => (animating ? handleStopAnimation() : handleStopRun())}
                disabled={(!playing && !animating) || stopping || animationStopping}
                title="Stop"
                aria-label="Stop"
                style={{ flex: 1, fontSize: 15, lineHeight: 1, padding: "4px 0" }}
              >
                ⏹
              </button>
              <button
                onClick={() => setShowAnimationModal(true)}
                disabled={busy || !summary || animating || playing}
                title="Record animation"
                aria-label="Record animation"
                // Flashes red/grey while a recording is in flight (see index.css's
                // .record-flashing, which overrides the static `color` below for as long as
                // it's applied) so it reads as "recording" the way a camcorder's tally light
                // does, distinct from just being disabled like the other controls.
                className={animating ? "record-flashing" : undefined}
                style={{
                  flex: 1, fontSize: 15, lineHeight: 1, padding: "4px 0",
                  color: busy || !summary || animating || playing ? undefined : "#ff5f56",
                }}
              >
                ⏺
              </button>
            </div>
          </fieldset>

          <fieldset style={{ border: "1px solid #333", borderRadius: 6, padding: 8, fontSize: 12 }}>
            <legend style={{ fontSize: 11 }}>Map View</legend>
            <select
              value={mapView}
              onChange={(e) => {
                const nextView = e.target.value as MapView;
                setMapView(nextView);
                if (nextView === "crossSection") {
                  setEditingCenter(false);
                  setCenterEditError(null);
                }
              }}
              disabled={animating || !summary}
              style={{ width: "100%", marginBottom: 6, fontSize: 12 }}
            >
              <optgroup label="Maps">
                <option value="combinedTessellated" disabled={climateGate !== null} title={climateGate ?? undefined}>Elevation &amp; Biome</option>
                <option value="elevationTessellated">Elevation</option>
                <option value="biomeTessellated" disabled={climateGate !== null} title={climateGate ?? undefined}>Biome</option>
                <option value="combined" disabled={climateGate !== null} title={climateGate ?? undefined}>Elevation &amp; Biome (2D)</option>
                <option value="elevation">Elevation (2D)</option>
                <option value="biome" disabled={climateGate !== null} title={climateGate ?? undefined}>Biome (2D)</option>
                <option value="crossSection">Mantle cross-section</option>
                <option value="resources">Resources</option>
                <option value="soilQuality">Soil Quality</option>
              </optgroup>
              {debugUi && (
                <optgroup label="Debug &gt;">
                  <option value="platesDetail">Points</option>
                  <option value="speckle">Coastal dither (speckle)</option>
                  <option value="platesAndFaults">Plates &amp; Faults</option>
                  <option value="geomorph">Erosion &amp; Deposition</option>
                  <option value="elevReason">Last elevation change</option>
                  <option value="overlapAge">Plate overlap age</option>
                  <option value="nodeAge">Added/removed points</option>
                  <option value="plateInspector">Plate Inspector</option>
                  <option value="riverInspector">Rivers</option>
                  <option value="lakeInspector">Lake Inspector</option>
                  <option value="hc">Hc (crustal thickness)</option>
                  <option value="hm">Hm (mantle lithosphere thickness)</option>
                  <option value="craton">Cratons</option>
                  <option value="plumes">Plumes</option>
                </optgroup>
              )}
            </select>
            {climateNote && (
              <div role="status" style={{ fontSize: 11, opacity: 0.75, margin: "0 0 6px" }}>{climateNote}</div>
            )}
            {/* Climate and plate-boundary overlays over the three surface maps (#1132). */}
            {supportsOverlays(mapView) && (
              <OverlayPicker overlays={mapOverlays} onChange={handleOverlaysChange} disabled={animating || !summary} climateMessage={climateGate} />
            )}
            {meshField && (
              <TessellatedLinePicker lines={tessellatedLines} onChange={handleTessellatedLinesChange} disabled={animating || !summary} climateMessage={climateGate} />
            )}
            {mapView !== "crossSection" && (
              <>
            <select
              value={projection}
              onChange={(e) => setProjection(e.target.value as Projection)}
              disabled={animating || !summary}
              style={{ width: "100%", fontSize: 12 }}
            >
              <option value="behrmann">Behrmann (cylindrical equal-area)</option>
              <option value="eckert4">Eckert IV (pseudocylindrical equal-area)</option>
              {/* The tessellated views draw the globe with a perspective camera. */}
              <option value="globe">{meshField ? "Globe (perspective)" : "Globe (orthographic)"}</option>
            </select>
            {/* position: relative anchors the popup below to this row specifically (not the
                whole fieldset), so it floats over the Re-center button rather than pushing it
                down -- same floating-card treatment the map's click-to-inspect probe popup uses
                (see the `probe &&` block above). */}
            <div style={{ position: "relative", marginTop: 6 }}>
              <div
                onClick={handleOpenCenterEdit}
                title={!summary || animating || editingCenter ? undefined : "Click to type a center coordinate"}
                style={{ opacity: 0.8, cursor: !summary || animating || editingCenter ? undefined : "pointer", userSelect: "none" }}
              >
                Center: {formatLatLon(centerLatLon.lat, centerLatLon.lon)}
              </div>
              {editingCenter && (
                <form
                  onSubmit={(e) => {
                    e.preventDefault();
                    handleCommitCenterEdit();
                  }}
                  onKeyDown={(e) => {
                    if (e.key === "Escape") handleCancelCenterEdit();
                  }}
                  style={{
                    position: "absolute",
                    top: "100%",
                    left: 0,
                    right: 0,
                    marginTop: 4,
                    zIndex: 30,
                    background: "#151a2e",
                    border: "1px solid #333",
                    borderRadius: 6,
                    padding: 8,
                    boxShadow: "0 2px 10px rgba(0, 0, 0, 0.5)",
                  }}
                >
                  <div style={{ display: "flex", gap: 4 }}>
                    <input
                      type="number"
                      inputMode="decimal"
                      step="any"
                      min={-90}
                      max={90}
                      value={centerEditValue.lat}
                      onChange={(e) => setCenterEditValue((v) => ({ ...v, lat: e.target.value }))}
                      placeholder="lat (-90 to 90)"
                      aria-label="Center latitude"
                      autoFocus
                      style={{ width: "50%", fontSize: 12 }}
                    />
                    <input
                      type="number"
                      inputMode="decimal"
                      step="any"
                      min={-180}
                      max={180}
                      value={centerEditValue.lon}
                      onChange={(e) => setCenterEditValue((v) => ({ ...v, lon: e.target.value }))}
                      placeholder="lon (-180 to 180)"
                      aria-label="Center longitude"
                      style={{ width: "50%", fontSize: 12 }}
                    />
                  </div>
                  {centerEditError && (
                    <div style={{ color: "#ff8080", fontSize: 10, marginTop: 2 }}>{centerEditError}</div>
                  )}
                  <div style={{ display: "flex", gap: 4, marginTop: 4 }}>
                    <button type="submit" style={{ flex: 1, fontSize: 12 }}>
                      Set
                    </button>
                    <button type="button" onClick={handleCancelCenterEdit} style={{ flex: 1, fontSize: 12 }}>
                      Cancel
                    </button>
                  </div>
                </form>
              )}
            </div>
            <button
              onClick={handleRecenter}
              disabled={busy || !summary || animating || isIdentityRotation(rotation) || editingCenter}
              style={{ width: "100%", marginTop: 6, fontSize: 12 }}
            >
              Re-center
            </button>
            {/* Hidden while the world runs (Play or Record): the map is busy following the run,
                and a recording's camera is fixed when it starts (#497). */}
            {!playing && !animating && (
              <GlobeSelector
                worldId={worldId ?? ""}
                worldRevision={summary ? crossSectionWorldRevision : 0}
                rotation={rotation}
                onRotationPreview={(latDeg, lonDeg) => setCenterLatLon({ lat: latDeg, lon: lonDeg })}
                onRotationCommitted={(newRotation) => setRotation(newRotation)}
                disabled={busy || !summary || editingCenter}
              />
            )}
              </>
            )}
          </fieldset>

          {/* Reloads the same page with &deb added, turning on the developer-only UI
              described at HAS_DEB_PARAM above. Hidden for non-admins and once already in debug mode. */}
          {Boolean(session?.admin) && !debugUi && (
            <a href={debugUrl()} style={{ fontSize: 11, color: "#5b8cff" }}>
              Debug...
            </a>
          )}

          {/* Only for a fixed-frame-count recording -- "frame 12 of 20" is meaningful
              progress, but a "keep going until Stop is pressed" run has no total to show a
              fraction of, so it relies on the main map's live preview and the ticking
              "elapsed" readout above instead (see the `animation` state comment). */}
          {animation && !animation.unbounded && (
            <fieldset style={{ border: "1px solid #3a4d8f", borderRadius: 6, padding: 8, fontSize: 12 }}>
              <legend style={{ fontSize: 11 }}>Animation</legend>
              <div style={{ height: 6, borderRadius: 3, background: "#2a3050", overflow: "hidden" }}>
                <div
                  style={{
                    height: "100%",
                    width: `${(animation.frame / animation.total) * 100}%`,
                    background: "#5b8cff",
                    transition: "width 0.2s linear",
                  }}
                />
              </div>
              <div style={{ fontSize: 11, opacity: 0.7, margin: "4px 0 0" }}>
                Rendering frame {animation.frame} of {animation.total}… the map is stepping in
                the background. Press ⏹ Stop above to finish early.
              </div>
              {animationStepRate && (
                <div style={{ fontSize: 11, opacity: 0.7, marginTop: 2 }}>{animationStepRate}</div>
              )}
            </fieldset>
          )}

          {(mapView === "plateInspector" || mapView === "platesAndFaults") && (
            <fieldset style={{ border: "1px solid #333", borderRadius: 6, padding: 8, fontSize: 12 }}>
              <legend style={{ fontSize: 11 }}>Selected plate</legend>
              {selectedPlate ? (
                <div style={{ opacity: 0.9 }}>
                  <div>id: {selectedPlate.plate_id}</div>
                  <div>crust: {selectedPlate.crust_type}</div>
                  <div>points: {selectedPlate.num_points}</div>
                  <div>age: {(selectedPlate.age_years / 1e6).toFixed(2)} Myr</div>
                  <div style={{ color: selectedPlate.at_max_rate ? "#e06c4b" : undefined }}>
                    speed: {selectedPlate.speed_cm_per_yr.toFixed(2)} cm/yr{selectedPlate.at_max_rate ? " (railed at MAX)" : ""}
                  </div>
                  {selectedPlate.euler_pole && (
                    <div>
                      euler pole: {selectedPlate.euler_pole.lat_deg.toFixed(0)}&deg;, {selectedPlate.euler_pole.lon_deg.toFixed(0)}&deg;
                    </div>
                  )}
                  {selectedPlate.median_elevation_m != null && (
                    <div
                      style={{
                        color:
                          selectedPlate.crust_type === "continental" && selectedPlate.submerged_fraction > 0.5
                            ? "#e06c4b"
                            : undefined,
                      }}
                    >
                      median elev: {selectedPlate.median_elevation_m.toFixed(0)} m &middot;{" "}
                      {(selectedPlate.submerged_fraction * 100).toFixed(0)}% submerged
                    </div>
                  )}
                  {selectedPlate.bounding_ellipse && (
                    <>
                      <div>diameter A: {selectedPlate.bounding_ellipse.diameter_a_km.toFixed(0)} km</div>
                      <div>diameter B: {selectedPlate.bounding_ellipse.diameter_b_km.toFixed(0)} km</div>
                    </>
                  )}
                  {selectedPlate.overlaps.length > 0 && (
                    <div style={{ marginTop: 4 }}>
                      overlaps:{" "}
                      {selectedPlate.overlaps
                        .filter((o) => o.fraction >= 0.01)
                        .map(
                          (o) =>
                            `#${o.plate_id} (${(o.fraction * 100).toFixed(0)}%` +
                            (o.since_years != null
                              ? `, since ${(o.since_years / 1e6).toFixed(0)} My`
                              : "") +
                            ")",
                        )
                        .join(", ") || "<1% only"}
                    </div>
                  )}
                  {selectedPlate.collisions.length > 0 && (
                    <div>
                      colliding:{" "}
                      {selectedPlate.collisions
                        .map((c) => `#${c.plate_id} (${(c.years / 1e6).toFixed(1)} My)`)
                        .join(", ")}
                    </div>
                  )}
                </div>
              ) : (
                <div style={{ opacity: 0.6 }}>Click a plate, or press Tab.</div>
              )}
            </fieldset>
          )}

          {mapView === "platesAndFaults" && (
            <fieldset style={{ border: "1px solid #333", borderRadius: 6, padding: 8, fontSize: 12 }}>
              <legend style={{ fontSize: 11 }}>Overlays</legend>
              <label style={{ display: "flex", gap: 6, alignItems: "center" }}>
                <input
                  type="checkbox"
                  checked={showQuakesVolcanoes}
                  onChange={(e) => setShowQuakesVolcanoes(e.target.checked)}
                />
                Earthquakes &amp; volcanoes
              </label>
              <label style={{ display: "flex", gap: 6, alignItems: "center" }}>
                <input type="checkbox" checked={showFaults} onChange={(e) => setShowFaults(e.target.checked)} />
                Faults
              </label>
              <label style={{ display: "flex", gap: 6, alignItems: "center" }}>
                <input type="checkbox" checked={showCratons} onChange={(e) => setShowCratons(e.target.checked)} />
                Cratons
              </label>
              <label style={{ display: "flex", gap: 6, alignItems: "center" }}>
                <input type="checkbox" checked={showWater} onChange={(e) => setShowWater(e.target.checked)} />
                Ocean / lake (translucent)
              </label>
            </fieldset>
          )}

          {mapView === "riverInspector" && (
            <fieldset style={{ border: "1px solid #333", borderRadius: 6, padding: 8, fontSize: 12 }}>
              <legend style={{ fontSize: 11 }}>Selected river</legend>
              {selectedRiver ? (
                <div style={{ opacity: 0.9 }}>
                  <div>id: {selectedRiver.river_id}</div>
                  <div>ends at: {selectedRiver.mouth_type}</div>
                  <div>flow rate: {selectedRiver.flow_rate.toFixed(1)} m³/s</div>
                  <div>speed (model): {selectedRiver.speed.toFixed(2)}</div>
                  <div>tributaries: {selectedRiver.num_tributaries}</div>
                  <div>nodes: {selectedRiver.num_nodes}</div>
                </div>
              ) : (
                <div style={{ opacity: 0.6 }}>
                  {visibleRivers.length > 0 ? "Click a river, or press Tab." : "No rivers yet -- step the world forward."}
                </div>
              )}
            </fieldset>
          )}

          {mapView === "lakeInspector" && (
            <fieldset style={{ border: "1px solid #333", borderRadius: 6, padding: 8, fontSize: 12 }}>
              <legend style={{ fontSize: 11 }}>Selected basin</legend>
              {selectedBasin ? (
                <div style={{ opacity: 0.9 }}>
                  <div>{selectedBasin.is_lake ? `lake id: ${selectedBasin.lake_id}` : "dry basin (no standing water)"}</div>
                  <div>nodes: {selectedBasin.member_count}</div>
                  <div>lowest point: {selectedBasin.floor_elevation_m.toFixed(0)} m</div>
                  {selectedBasin.is_lake && (
                    <>
                      <div>water level: {selectedBasin.water_elevation_m?.toFixed(0)} m</div>
                      <div>{selectedBasin.is_spilling ? "spilling over its outlet" : "not currently spilling"}</div>
                    </>
                  )}
                  <div>
                    exit (edge low point):{" "}
                    {selectedBasin.outlet_elevation_m != null ? `${selectedBasin.outlet_elevation_m.toFixed(0)} m` : "none known -- closed basin"}
                  </div>
                  <div style={{ marginTop: 6 }}>
                    inflowing rivers: {selectedBasin.inflow_rivers.length === 0 ? "none" : ""}
                  </div>
                  {selectedBasin.inflow_rivers.map((r, i) => (
                    <div key={i} style={{ paddingLeft: 8, opacity: 0.8 }}>
                      - flow {r.flow_rate.toFixed(1)} m³/s, {r.num_nodes} nodes
                    </div>
                  ))}
                  <div style={{ marginTop: 6 }}>
                    outflowing river:{" "}
                    {selectedBasin.outflow_river
                      ? ""
                      : selectedBasin.is_spilling
                        ? "not yet a real channel"
                        : "none -- not currently spilling"}
                  </div>
                  {selectedBasin.outflow_river && (
                    <div style={{ paddingLeft: 8, opacity: 0.8 }}>
                      - ends at {selectedBasin.outflow_river.mouth_type}, flow{" "}
                      {selectedBasin.outflow_river.flow_rate.toFixed(1)} m³/s, {selectedBasin.outflow_river.num_nodes} nodes
                    </div>
                  )}
                </div>
              ) : selectedBasinKind === "ocean" ? (
                <div style={{ opacity: 0.6 }}>That's open ocean.</div>
              ) : selectedBasinKind === "no_basin" ? (
                <div style={{ opacity: 0.6 }}>This point drains straight to the ocean -- no enclosed basin here.</div>
              ) : (
                <div style={{ opacity: 0.6 }}>
                  {lakesData.length > 0 ? "Click a lake or basin, or press Tab." : "Click any point on land to inspect its basin."}
                </div>
              )}
            </fieldset>
          )}

          {(summary || animation) && (
            <div style={{ fontSize: 11, opacity: 0.8 }}>
              {summary && <div>seed: {summary.seed}</div>}
              {summary && <div>plates: {summary.num_plates}</div>}
              {(summary?.elapsed_years ?? animation?.elapsedYears ?? null) !== null && (
                <div>
                  elapsed: {(((summary?.elapsed_years ?? animation?.elapsedYears) as number) / 1e6).toFixed(stepYears < 10_000 ? 3 : stepYears < 100_000 ? 2 : 1)} Myr
                </div>
              )}
              {animation && <div>{animation.frame} frames recorded</div>}
              {animationStepRate && <div>{animationStepRate}</div>}
            </div>
          )}
          {error && (
            <ModalShell title="Something went wrong" onClose={() => setError(null)} zIndex={300}>
              <p style={{ margin: "0 0 12px" }}>{error}</p>
              <div style={{ display: "flex", justifyContent: "flex-end" }}>
                <button type="button" onClick={() => setError(null)}>
                  Dismiss
                </button>
              </div>
            </ModalShell>
          )}

          {debugUi && (
            <EventConsole
              events={[...(summary?.events ?? []), ...(summary?.replay_logs ?? [])].sort(
                (a, b) => a.elapsed_years - b.elapsed_years,
              )}
            />
          )}
        </div>

        <div>
          <div ref={mapWrapperRef} style={{ position: "relative", width: DISPLAY_WIDTH, height: DISPLAY_HEIGHT }}>
          {mapView === "crossSection" ? (
            <MantleCrossSection
              worldId={worldId ?? ""}
              width={DISPLAY_WIDTH}
              height={DISPLAY_HEIGHT}
              worldRevision={crossSectionWorldRevision}
              planeAngleDeg={crossSectionPlaneAngleDeg}
              arcPosition={crossSectionArcPosition}
              depthKm={crossSectionDepthKm}
              planetRadiusKm={crossSectionPlanetRadiusKm}
              showBoundaries={crossSectionShowBoundaries}
              showFaults={crossSectionShowFaults}
              showPlumes={crossSectionShowPlumes}
              showSlabs={crossSectionShowSlabs}
              onLayerToggle={(layer, enabled) => {
                if (layer === "boundaries") setCrossSectionShowBoundaries(enabled);
                else if (layer === "plumes") setCrossSectionShowPlumes(enabled);
                else if (layer === "slabs") setCrossSectionShowSlabs(enabled);
                else setCrossSectionShowFaults(enabled);
              }}
              onPlaneAngleChange={setCrossSectionPlaneAngleDeg}
              onArcPositionChange={setCrossSectionArcPosition}
              onDepthKmChange={setCrossSectionDepthKm}
            />
          ) : meshField ? (
            <Suspense fallback={<div style={{ padding: 8, fontSize: 12, opacity: 0.75 }}>Loading map…</div>}>
              <div style={{ position: "relative", width: DISPLAY_WIDTH, maxWidth: "100%" }}>
              <TessellatedMap
                worldId={worldId ?? ""}
                worldRevision={summary ? crossSectionWorldRevision : 0}
                field={meshField}
                projection={projection}
                rotation={rotation}
                lines={tessellatedLines}
                mapRivers={mapRiversData}
                coastlineSegments={coastlineSegments}
                plates={platesData}
                onRotationCommitted={setRotation}
                onRotationPreview={(latDeg, lonDeg) => setCenterLatLon({ lat: latDeg, lon: lonDeg })}
                displayWidth={DISPLAY_WIDTH}
                displayHeight={DISPLAY_HEIGHT}
                disabled={animating}
                onError={(e) => setError(String(e))}
                onFallback={() => setMapView(tessellatedField(savedMapView) ?? meshField)}
                onCameraChange={handleCameraChange}
                highlight={meshHighlight}
                onProbe={handleProbe}
              />
              {/* The latest frame this tab drew for the recording, over the frozen live map. */}
              {animating && recordingPreviewUrl && (
                <img
                  src={recordingPreviewUrl}
                  alt="Latest recorded frame"
                  style={{ position: "absolute", inset: 0, width: "100%", height: "100%", pointerEvents: "none" }}
                />
              )}
              </div>
            </Suspense>
          ) : mapView === "plateInspector" ? (
            <PlateInspector
              {...inspectorView}
              worldId={worldId ?? ""}
              plates={platesData}
              selectedPlateId={selectedPlateId}
              onSelectPlate={setSelectedPlateId}
            />
          ) : mapView === "riverInspector" ? (
            <RiverInspector
              {...inspectorView}
              worldId={worldId ?? ""}
              rivers={visibleRivers}
              coastlineSegments={coastlineSegments}
              selectedRiverId={selectedRiverId}
              onSelectRiver={setSelectedRiverId}
            />
          ) : mapView === "lakeInspector" ? (
            <LakeInspector
              {...inspectorView}
              worldId={worldId ?? ""}
              lakes={lakesData}
              coastlineSegments={coastlineSegments}
              selectedBasin={selectedBasin}
              onSelect={(kind, basin) => {
                setSelectedBasinKind(kind);
                setSelectedBasin(basin);
              }}
            />
          ) : mapView === "platesAndFaults" ? (
            <PlatesAndFaults
              {...inspectorView}
              worldId={worldId ?? ""}
              plates={platesData}
              faults={faultsData}
              faultSystems={faultSystemsData}
              earthquakes={earthquakesData}
              volcanoes={volcanoesData}
              coastlineSegments={coastlineSegments}
              showQuakesVolcanoes={showQuakesVolcanoes}
              showFaults={showFaults}
              showCratons={showCratons}
              showWater={showWater}
              layers={platesLayers}
              highlightCratons={highlightCratons}
              highlightedFaultKind={highlightedBiome ? faultKindForLegendLabel(highlightedBiome) : null}
              selectedPlateId={selectedPlateId}
              onSelectPlate={setSelectedPlateId}
            />
          ) : (
            <div style={{ display: "inline-block" }}>
              <MapCanvas
                imageBase64={renderData?.image_base64 ?? null}
                width={RENDER_WIDTH}
                height={RENDER_HEIGHT}
                displayWidth={DISPLAY_WIDTH}
                displayHeight={DISPLAY_HEIGHT}
                projection={projection}
                rotation={rotation}
                onRotationPreview={(latDeg, lonDeg) => setCenterLatLon({ lat: latDeg, lon: lonDeg })}
                onRotationCommitted={(newRotation) => setRotation(newRotation)}
                highlightTarget={highlightTarget}
                onProbe={
                  mapView === "nodeAge"
                    ? handleNodeProbe
                    : mapView === "platesDetail"
                      ? handlePointProbe
                      : mapView === "combined" || mapView === "elevation" || mapView === "biome"
                        ? handleProbe
                        : undefined
                }
                highlightPoint={mapView === "platesDetail" && pointProbe?.result ? pointProbe.result.point_xyz : null}
                alphaEncodedIds={mapView === "combined" || mapView === "biome"}
                interactionDisabled={animating}
                coastlineSegments={coastlineSegments}
                overlayImages={overlayImages}
              />
            </div>
          )}
          {mapView !== "crossSection" && probe && (
            <ProbePopup
              displayX={probe.displayX}
              displayY={probe.displayY}
              title={formatLatLon(probe.latDeg, probe.lonDeg)}
              status={probe.status}
              width={198}
              maxHeight={206}
              mapWidth={DISPLAY_WIDTH}
              mapHeight={DISPLAY_HEIGHT}
              onClose={() => handleProbe(null)}
            >
              {probe.sample && (
                <div style={{ display: "grid", gridTemplateColumns: "auto 1fr", columnGap: 8, rowGap: 1 }}>
                  <span style={{ opacity: 0.55 }}>Elevation</span>
                  <span>{Math.round(probe.sample.elevation_m).toLocaleString()} m</span>
                  {probe.sample.bed_elevation_m !== probe.sample.elevation_m && (
                      <>
                        <span style={{ opacity: 0.55 }}>Bed elevation</span>
                        <span>{Math.round(probe.sample.bed_elevation_m).toLocaleString()} m</span>
                      </>
                  )}
                  {climateAvailability !== "available" || probe.sample.biome === null || probe.sample.temperature_c === null || probe.sample.precipitation_mm === null ? (
                    <>
                      <span style={{ opacity: 0.55 }}>Climate</span>
                      <span title={climateMessage(climateAvailability) ?? undefined}>Unavailable</span>
                    </>
                  ) : (
                    <>
                      <span style={{ opacity: 0.55 }}>Biome</span>
                      <span>{probe.sample.biome}</span>
                      {probe.sample.surface_climate !== probe.sample.biome && (
                        <>
                          <span style={{ opacity: 0.55 }}>Surface climate</span>
                          <span>{probe.sample.surface_climate}</span>
                        </>
                      )}
                      {probe.sample.sea_ice_state && (
                        <>
                          <span style={{ opacity: 0.55 }}>Sea ice</span>
                          <span style={{ textTransform: "capitalize" }}>
                            {probe.sample.sea_ice_state}
                            {probe.sample.sea_ice_state !== "ice-free" && ` (${Math.round(100 * (probe.sample.sea_ice_fraction ?? 0))}% of year)`}
                          </span>
                        </>
                      )}
                      <span style={{ opacity: 0.55 }}>Precip.</span>
                      <span>{Math.round(probe.sample.precipitation_mm).toLocaleString()} mm</span>
                      <span style={{ opacity: 0.55 }}>Temp.</span>
                      <span>{probe.sample.temperature_c.toFixed(1)} °C</span>
                    </>
                  )}
                  <span style={{ opacity: 0.55 }}>Plate</span>
                  <span>{probe.sample.plate_id ?? "—"}</span>
                </div>
              )}
            </ProbePopup>
          )}
          {nodeProbe && (
            <ProbePopup
              displayX={nodeProbe.displayX}
              displayY={nodeProbe.displayY}
              title={formatLatLon(nodeProbe.latDeg, nodeProbe.lonDeg)}
              status={nodeProbe.status}
              width={188}
              maxHeight={170}
              mapWidth={DISPLAY_WIDTH}
              mapHeight={DISPLAY_HEIGHT}
              onClose={() => handleNodeProbe(null)}
            >
              {nodeProbe.result && (
                <div>
                  {nodeProbe.result.node && (
                    <div style={{ display: "grid", gridTemplateColumns: "auto 1fr", columnGap: 8, rowGap: 1 }}>
                      <span style={{ opacity: 0.55 }}>Plate</span>
                      <span>{nodeProbe.result.node.plate_id}</span>
                      <span style={{ opacity: 0.55 }}>Phi</span>
                      <span>{nodeProbe.result.node.phi.toFixed(4)} rad</span>
                      <span style={{ opacity: 0.55 }}>Theta</span>
                      <span>{nodeProbe.result.node.theta.toFixed(4)} rad</span>
                      <span style={{ opacity: 0.55 }}>Elevation</span>
                      <span>{Math.round(nodeProbe.result.node.elevation_m).toLocaleString()} m</span>
                      <span style={{ opacity: 0.55 }}>Created</span>
                      <span>
                        {nodeProbe.result.node.node_created_years === -1
                          ? "predates tracking"
                          : nodeProbe.result.node.node_created_years < 0
                            ? `${(-nodeProbe.result.node.node_created_years / 1e6).toFixed(1)} My before start`
                            : `${(nodeProbe.result.node.node_created_years / 1e6).toFixed(1)} My`}
                      </span>
                    </div>
                  )}
                  {nodeProbe.result.removed && (
                    <div
                      style={{
                        marginTop: nodeProbe.result.node ? 6 : 0,
                        paddingTop: nodeProbe.result.node ? 6 : 0,
                        borderTop: nodeProbe.result.node ? "1px solid #333" : "none",
                        display: "grid",
                        gridTemplateColumns: "auto 1fr",
                        columnGap: 8,
                        rowGap: 1,
                      }}
                    >
                      <span style={{ opacity: 0.55 }}>Removed</span>
                      <span>{(nodeProbe.result.removed.removed_years / 1e6).toFixed(1)} My ago</span>
                      <span style={{ opacity: 0.55 }}>From plate</span>
                      <span>{nodeProbe.result.removed.plate_id}</span>
                    </div>
                  )}
                  {!nodeProbe.result.node && !nodeProbe.result.removed && (
                    <div style={{ opacity: 0.7 }}>No recent activity here.</div>
                  )}
                </div>
              )}
            </ProbePopup>
          )}
          {pointProbe && (
            <ProbePopup
              displayX={pointProbe.displayX}
              displayY={pointProbe.displayY}
              title={formatLatLon(pointProbe.latDeg, pointProbe.lonDeg)}
              status={pointProbe.status}
              width={188}
              maxHeight={190}
              mapWidth={DISPLAY_WIDTH}
              mapHeight={DISPLAY_HEIGHT}
              onClose={() => handlePointProbe(null)}
            >
              {pointProbe.result && (
                <div>
                  <div style={{ display: "grid", gridTemplateColumns: "auto 1fr", columnGap: 8, rowGap: 1 }}>
                    <span style={{ opacity: 0.55 }}>Plate</span>
                    <span>{pointProbe.result.plate_id}</span>
                    <span style={{ opacity: 0.55 }}>Phi</span>
                    <span>{pointProbe.result.point.phi.toFixed(4)} rad</span>
                    <span style={{ opacity: 0.55 }}>Theta</span>
                    <span>{pointProbe.result.point.theta.toFixed(4)} rad</span>
                    <span style={{ opacity: 0.55 }}>Elevation</span>
                    <span>{Math.round(pointProbe.result.point.elevation_m).toLocaleString()} m</span>
                  </div>
                </div>
              )}
            </ProbePopup>
          )}
          <MeasureOverlay
            // A rotation, zoom or change of map moves the ground under a placed measurement: drop it.
            key={`${projection}|${rotation.join()}|${meshField && meshCamera ? meshCamera.distance : ""}`}
            projection={projection}
            width={meshField && meshCamera ? meshCamera.width : RENDER_WIDTH}
            height={meshField && meshCamera ? meshCamera.height : RENDER_HEIGHT}
            displayWidth={meshField && meshCamera ? meshCamera.width : DISPLAY_WIDTH}
            displayHeight={meshField && meshCamera ? meshCamera.height : DISPLAY_HEIGHT}
            latLonAt={meshField && meshCamera ? (x, y) => displayLatLonAt(meshCamera, x, y) : undefined}
            planetRadiusKm={planetLive.planetRadiusKm}
            disabled={animating || mapView === "crossSection"}
          />
          </div>
          <Legend
            // A tessellated view shows its field's own legend, and a scale bar on its flat maps
            // but not on the perspective globe, whose perspective has no single scale.
            mapView={meshField ?? mapView}
            showScaleBar={!(meshField && projection === "globe")}
            projection={projection}
            width={RENDER_WIDTH}
            height={RENDER_HEIGHT}
            displayWidth={DISPLAY_WIDTH}
            displayHeight={DISPLAY_HEIGHT}
            mapWrapperRef={mapWrapperRef}
            planetRadiusKm={planetLive.planetRadiusKm}
            hasWorld={!!summary}
            highlightedBiome={highlightedBiome}
            onBiomeClick={(label) => setHighlightedBiome((cur) => (cur === label ? null : label))}
            showMountains={showMountains}
            onToggleMountains={() => setShowMountains((cur) => !cur)}
            showPlainsPlateaus={showPlainsPlateaus}
            onTogglePlainsPlateaus={() => setShowPlainsPlateaus((cur) => !cur)}
            overlays={
              animating
                ? undefined
                : supportsOverlays(mapView)
                  ? mapOverlays
                  : meshField
                    ? tessellatedLines.plateMotion ? [...mapOverlays, "plateMotion"] : mapOverlays
                    : undefined
            }
          />
          <p style={{ fontSize: 11, opacity: 0.6, marginTop: 4 }}>
            {meshField
              ? projection === "globe"
                ? "Drag to rotate the globe and scroll to zoom. Both happen in the browser, with no new map render."
                : "Drag to rotate the map. It is drawn in the browser, with no new map render."
              : mapView === "crossSection"
              ? "Drag the locator globe up or down to tilt the cut, and move the arc center with its slider. The section follows sampled world fields; nearby arc positions are prepared in the background."
              : mapView === "plateInspector"
              ? "Click a plate to select it. Tab / Shift+Tab cycles plates. Press and hold, then drag to rotate."
              : mapView === "riverInspector"
                ? "Click a river to select it. Tab / Shift+Tab cycles rivers. Press and hold, then drag to rotate."
                : mapView === "lakeInspector"
                  ? "Click a lake or any point on land to inspect its basin. Tab / Shift+Tab cycles lakes. Press and hold, then drag to rotate."
                  : mapView === "platesAndFaults"
                  ? "Click a plate to select it (its fault strands emphasise, and its Euler pole + a speed-scaled motion arc appear). Tab / Shift+Tab cycles plates. Click a fault type or Cratons in the legend to isolate it. Toggle faults, cratons, ocean/lake and the earthquake & volcano overlay in the sidebar. Press and hold, then drag to rotate."
                  : mapView === "combined" || mapView === "elevation" || mapView === "biome"
                    ? "Click any point for its elevation, biome, precipitation, temperature, and plate. Press and hold, then drag to rotate."
                    : mapView === "platesDetail"
                      ? "Click a point for its plate, phi/theta and elevation. Press and hold, then drag to rotate."
                      : "Press and hold, then drag the map to rotate it."}
          </p>
        </div>
      </div>

      {showGenerateDialog && (
        <div
          style={{
            position: "fixed",
            inset: 0,
            background: "rgba(0, 0, 0, 0.6)",
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
          }}
        >
          <div
            style={{
              background: "#151a2e",
              border: "1px solid #333",
              borderRadius: 8,
              padding: 20,
              minWidth: 280,
              width: 380,
              maxWidth: "66vw",
              maxHeight: "85vh",
              overflowY: "auto",
            }}
          >
            <h2 style={{ fontSize: 16, marginTop: 0, marginBottom: 12 }}>Generate World</h2>

            <div style={{ display: "flex", marginBottom: 16, borderBottom: "1px solid #333" }}>
              {(debugUi
                ? (["random", "human", "premade", "debug"] as const)
                : (["random", "human", "premade"] as const)
              ).map((mode) => (
                <button
                  key={mode}
                  type="button"
                  onClick={() => {
                    // Only reset on an actual mode change -- re-clicking the already-active tab
                    // must not discard a manual slider adjustment. "debug" is excluded from the
                    // reset entirely: generateDebugWorld never reads voronoi_points at all (see
                    // handleGenerate), so resetting it there would just be a misleading no-op
                    // value shown in Advanced settings.
                    if (mode !== generateMode) {
                      setGenerateMode(mode);
                      if (mode !== "debug") {
                        // Reset to the mode-appropriate default (see DEFAULT_VORONOI_POINTS_RANDOM/
                        // _SKETCH's own comments) so switching tabs doesn't leave a value picked
                        // for a different mode's fidelity needs -- a manual adjustment within a
                        // mode is kept until the next tab switch.
                        setVoronoiPoints(mode === "random" ? DEFAULT_VORONOI_POINTS_RANDOM : DEFAULT_VORONOI_POINTS_SKETCH);
                      }
                    }
                  }}
                  style={{
                    flex: 1,
                    padding: "6px 0",
                    fontSize: 12,
                    border: "none",
                    background: "none",
                    cursor: "pointer",
                    color: generateMode === mode ? "#e6e8ef" : "#8b8fa3",
                    borderBottom: generateMode === mode ? "2px solid #5b8cff" : "2px solid transparent",
                  }}
                >
                  {mode === "random"
                    ? "Random"
                    : mode === "human"
                      ? "Human-made"
                      : mode === "premade"
                        ? "Premade worlds"
                        : "Debugging Worlds"}
                </button>
              ))}
            </div>

            {generateMode === "human" && (
              <PaintTab
                planet={paintedPlanet}
                onPlanetChange={setPaintedPlanet}
                suggestPlates={(landBase64) => suggestPaintPlates(landBase64, seed, autoPlates ? null : numPlates, detail)}
                cratons={paintCratons}
                onCratonsChange={setPaintCratons}
                busy={busy}
              />
            )}

            {generateMode === "debug" && (
              <div style={{ marginBottom: 16 }}>
                <label style={{ display: "block" }}>
                  Scenario
                  <select
                    value={debugScenario}
                    onChange={(e) => setDebugScenario(e.target.value)}
                    style={{ width: "100%", marginTop: 4 }}
                  >
                    {debugScenarios.map((s) => (
                      <option key={s.name} value={s.name}>
                        {s.label}
                      </option>
                    ))}
                  </select>
                </label>
                <div style={{ fontSize: 11, color: "#999", marginTop: 6 }}>
                  Tiny, low-resolution plate configurations with pinned (scripted, not
                  torque-driven) motion, for fast iteration on the plate-boundary gap-filling
                  problem -- see docs/debugging/debug-ui.md. Debug diagnostics (the corner-notch decision
                  log) start on automatically.
                </div>
              </div>
            )}

            {generateMode === "premade" && (
              <div style={{ marginBottom: 16 }}>
                <div style={{ display: "flex", gap: 8 }}>
                  {PREMADE_WORLDS.map((world) => (
                    <button
                      key={world.id}
                      type="button"
                      onClick={() => {
                        setSketchImageDataUrl(world.dataUrl);
                        setSeed(world.seed);
                        setPremadeWorldId(world.backendId);
                      }}
                      disabled={busy}
                      style={{
                        flex: 1,
                        padding: 4,
                        display: "flex",
                        flexDirection: "column",
                        alignItems: "center",
                        gap: 4,
                        cursor: "pointer",
                        background: "none",
                        border: sketchImageDataUrl === world.dataUrl ? "2px solid #5b8cff" : "2px solid #333",
                        borderRadius: 4,
                      }}
                    >
                      <img
                        src={world.dataUrl}
                        alt={`${world.label} coastline preview`}
                        style={{ width: "100%", borderRadius: 2, background: "#fff", display: "block" }}
                      />
                      <span style={{ fontSize: 11, color: "#e6e8ef", textAlign: "center" }}>{world.label}</span>
                    </button>
                  ))}
                </div>
                <div style={{ fontSize: 11, color: "#999", marginTop: 6 }}>
                  Same coastline-driven generation as "Human-made" above, just starting from one
                  of these built-in maps instead of a drawn or loaded one. "Present-day Earth"
                  also seeds real-world mountain ranges and rivers, not just coastlines.
                  "Pangaea" reassembles real continent outlines into the classic supercontinent
                  fit; "Dragons &amp; Zombie World" is an original interpretation of a
                  well-known fantasy world's geography, not a reproduction of any map.
                </div>
                <DataCredit />
              </div>
            )}

            <label style={{ display: "block", marginBottom: 16 }}>
              Seed
              <div style={{ display: "flex", gap: 6 }}>
                <input
                  type="number"
                  value={seed}
                  onChange={(e) => setSeed(Number(e.target.value))}
                  disabled={generateMode === "premade"}
                  style={{ flex: 1 }}
                />
                <button
                  type="button"
                  title="Randomize seed"
                  aria-label="Randomize seed"
                  onClick={() => setSeed(randomSeed())}
                  disabled={generateMode === "premade"}
                >
                  🎲
                </button>
              </div>
              {generateMode === "premade" && (
                <div style={{ fontSize: 11, color: "#999", marginTop: 4 }}>
                  Fixed for premade worlds -- each one is tuned to this seed so it always
                  generates looking like its preview above, not a random plate layout.
                </div>
              )}
            </label>

            {generateMode !== "debug" && (
              <label style={{ display: "block", marginBottom: 16 }}>
                Detail
                <select
                  value={detail}
                  onChange={(e) => setDetail(Number(e.target.value))}
                  style={{ width: "100%", marginTop: 4 }}
                >
                  {DETAIL_CHOICES.map((d) => (
                    <option key={d.value} value={d.value}>
                      {d.label}
                    </option>
                  ))}
                </select>
                <div style={{ fontSize: 11, color: "#999", marginTop: 4 }}>
                  Elevation point density and climate & biome resolution together. Higher is
                  sharper -- less pixelated Temperature/Wind/Currents/Humidity/Precipitation/
                  Biome/Elevation &amp; Biome/Resources/Soil Quality maps and more terrain nodes -- but
                  simulation steps and rendering both run slower. Lower runs faster but coarser.
                </div>
              </label>
            )}

            <label style={{ display: "block", marginBottom: 12 }}>
              Name
              <div style={{ display: "flex", gap: 6, marginTop: 4 }}>
                <input
                  type="text"
                  value={generateName}
                  onChange={(e) => setGenerateName(e.target.value)}
                  placeholder="Leave blank for an automatic name"
                  disabled={busy}
                  style={{ flex: 1, boxSizing: "border-box", minWidth: 0 }}
                />
                <button
                  type="button"
                  onClick={refreshGenerateName}
                  disabled={busy}
                  title="Suggest another name"
                  aria-label="Suggest another name"
                  style={{ fontSize: 14, lineHeight: 1 }}
                >
                  ↻
                </button>
              </div>
            </label>
            <label style={{ display: "flex", alignItems: "center", gap: 6, marginBottom: 16, fontSize: 12 }}>
              <input
                type="checkbox"
                checked={generatePublic}
                onChange={(e) => setGeneratePublic(e.target.checked)}
                disabled={busy}
              />{" "}
              Public
              <span style={{ color: "#999" }}>Listed on /view for anyone to watch</span>
            </label>

            <div style={{ display: "flex", gap: 8, justifyContent: "space-between", flexWrap: "wrap" }}>
              {generateMode !== "debug" && (
                <div style={{ display: "flex", gap: 6 }}>
                  <button type="button" onClick={() => setShowSolarSystemConfig(true)} disabled={busy}>
                    {isSolarSystemModified(planetGenerate, DEFAULT_PLANET_VALUES, axialTiltDeg, DEFAULT_AXIAL_TILT_DEG)
                      ? "Solar system config •"
                      : "Solar system config"}
                  </button>
                  <button type="button" onClick={() => setShowAdvancedSettings(true)} disabled={busy}>
                    Advanced settings
                  </button>
                </div>
              )}
              <div style={{ display: "flex", gap: 8, marginLeft: generateMode === "debug" ? "auto" : undefined }}>
                <button onClick={() => setShowGenerateDialog(false)} disabled={busy}>
                  Cancel
                </button>
                <button
                  onClick={handleGenerate}
                  disabled={
                    busy ||
                    (generateMode === "human" && !paintedPlanet) ||
                    (generateMode === "premade" && !sketchImageDataUrl) ||
                    (generateMode === "debug" && !debugScenario)
                  }
                >
                  Generate
                </button>
              </div>
            </div>
          </div>
        </div>
      )}

      {showSolarSystemConfig && (
        <SolarSystemConfigModal
          worldName={generateName}
          planet={planetGenerate}
          axialTiltDeg={axialTiltDeg}
          onWorldNameChange={setGenerateName}
          onPlanetChange={handlePlanetGenerateChange}
          onAxialTiltDegChange={setAxialTiltDeg}
          onClose={() => setShowSolarSystemConfig(false)}
        />
      )}

      {showAdvancedSettings && (
        <AdvancedSettingsModal
          landPercent={landPercent}
          continentalPercent={continentalPercent}
          autoPlates={autoPlates}
          numPlates={numPlates}
          minPlates={MIN_PLATES}
          maxPlates={MAX_PLATES}
          voronoiPoints={voronoiPoints}
          minVoronoiPoints={MIN_VORONOI_POINTS}
          maxVoronoiPoints={MAX_VORONOI_POINTS}
          effectivePlateCount={autoPlates ? DEFAULT_PLATES : numPlates}
          generateMode={generateMode}
          sketchImageDataUrl={sketchImageDataUrl}
          seed={seed}
          axialTiltDeg={axialTiltDeg}
          initialSoilMaturityPercent={initialSoilMaturityPercent}
          cratonsFirst={cratonsFirst}
          syntheticRelief={syntheticRelief}
          keepLandOffPoles={keepLandOffPoles}
          planet={planetGenerate}
          onPlanetChange={handlePlanetGenerateChange}
          onLandPercentChange={setLandPercent}
          onContinentalPercentChange={setContinentalPercent}
          onAutoPlatesChange={setAutoPlates}
          onNumPlatesChange={setNumPlates}
          onVoronoiPointsChange={setVoronoiPoints}
          onAxialTiltDegChange={setAxialTiltDeg}
          onInitialSoilMaturityPercentChange={setInitialSoilMaturityPercent}
          onCratonsFirstChange={setCratonsFirst}
          onSyntheticReliefChange={setSyntheticRelief}
          onKeepLandOffPolesChange={setKeepLandOffPoles}
          onClose={() => setShowAdvancedSettings(false)}
        />
      )}

      {showStatsModal && <StatsModal stats={stats} history={statsHistory} planetDiagnostics={planetDiagnostics} onClose={() => setShowStatsModal(false)} />}

      {showControlsModal && (
        <ControlsModal
          seaLevelM={seaLevelM}
          solarMultiplier={solarMultiplier}
          iceAgePeriodYears={iceAgePeriodYears}
          groundwaterShare={groundwaterShare}
          onGroundwaterShareChange={handleGroundwaterShareChange}
          simulatePlateMovement={simulatePlateMovement}
          simulateClimateBiomes={simulateClimateBiomes}
          faultDeformationMode={faultDeformationMode}
          splitMethod={splitMethod}
          debugDiagnostics={debugDiagnostics}
          tuning={tuning}
          planet={planetLive}
          planetDiagnostics={planetDiagnostics}
          animating={animating}
          onSeaLevelChange={handleSeaLevelChange}
          onSolarMultiplierChange={handleSolarMultiplierChange}
          onIceAgePeriodChange={handleIceAgePeriodChange}
          onSimulatePlateMovementChange={handleSimulatePlateMovementChange}
          onSimulateClimateBiomesChange={handleSimulateClimateBiomesChange}
          onFaultDeformationModeChange={handleFaultDeformationModeChange}
          onSplitMethodChange={handleSplitMethodChange}
          onDebugDiagnosticsChange={handleDebugDiagnosticsChange}
          onPlanetChange={handlePlanetLiveChange}
          onTuningChange={handleTuningChange}
          onTuningReset={handleTuningReset}
          worldName={worlds.find((w) => w.world_id === worldId)?.name ?? ""}
          isPublic={worlds.find((w) => w.world_id === worldId)?.is_public ?? false}
          onWorldNameChange={handleWorldNameChange}
          onWorldPublicChange={handleWorldPublicChange}
          onClose={() => setShowControlsModal(false)}
        />
      )}

      {showTimeModal && (
        <TimeSettingsModal
          stepYears={stepYears}
          lakeStepYears={lakeStepYears}
          lakeStopMode={lakeStopMode}
          lakeMaxSubsteps={lakeMaxSubsteps}
          glacierStepYears={glacierStepYears}
          glacierStopMode={glacierStopMode}
          glacierMaxSubsteps={glacierMaxSubsteps}
          simulateClimateBiomes={simulateClimateBiomes}
          simulateGlacierMarch={simulateGlacierMarch}
          onStepYearsChange={handleStepYearsChange}
          onLakeStepYearsChange={handleLakeStepYearsChange}
          onLakeStopModeChange={handleLakeStopModeChange}
          onLakeMaxSubstepsChange={handleLakeMaxSubstepsChange}
          onGlacierStepYearsChange={handleGlacierStepYearsChange}
          onGlacierStopModeChange={handleGlacierStopModeChange}
          onGlacierMaxSubstepsChange={handleGlacierMaxSubstepsChange}
          onSimulateGlacierMarchChange={handleSimulateGlacierMarchChange}
          onClose={() => setShowTimeModal(false)}
        />
      )}

      {showFileModal && (
        <FileModal
          worldId={worldId ?? ""}
          hasWorld={!!summary}
          seed={summary?.seed ?? null}
          elapsedYears={summary?.elapsed_years ?? null}
          mapView={mapView}
          climateNote={climateGate}
          mapWrapperRef={mapWrapperRef}
          onClose={() => setShowFileModal(false)}
          onWorldImported={handleWorldImported}
        />
      )}

      {showManageWorlds && (
        <ManageWorldsModal
          worlds={worlds}
          selectedWorldId={worldId}
          isAdmin={Boolean(session?.admin)}
          onRename={handleRenameWorld}
          onDelete={handleDeleteWorld}
          onSetDefault={handleWorldDefaultChange}
          onViewerViewChange={handleViewerViewChange}
          onShareOrientation={handleShareViewerOrientation}
          onClose={() => setShowManageWorlds(false)}
        />
      )}

      {showAnimationModal && (
        <AnimationModal
          hasWorld={!!summary}
          stepYears={stepYears}
          mapView={mapView}
          overlaysActive={supportsOverlays(mapView) && mapOverlays.length > 0}
          onClose={() => setShowAnimationModal(false)}
          onStartAnimation={handleStartAnimation}
        />
      )}

      {animationResult && (
        <SaveAnimationModal
          result={animationResult}
          saveError={animationSaveError}
          onSave={handleSaveAnimation}
          onDiscard={handleDiscardAnimation}
        />
      )}

      {animationFailure && !animationResult && (
        <AnimationStoppedModal
          failure={animationFailure.failure}
          recovery={animationFailure.recovery}
          recovering={recoveringAnimation}
          onRecover={handleRecoverAnimation}
          onClose={() => setAnimationFailure(null)}
        />
      )}
    </div>
  );
}
