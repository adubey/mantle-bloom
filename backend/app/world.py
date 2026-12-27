"""Top-level world state: a collection of plates, a mantle-flow field, and elapsed time."""

from __future__ import annotations

from dataclasses import dataclass, field
import time
from typing import TYPE_CHECKING

import numpy as np
from scipy.spatial import ConvexHull, QhullError

from . import (
    collision_polarity,
    contact_fronts,
    cratons,
    crust_transfer,
    faults,
    geometry,
    gaps,
    healpix_grid,
    hm_ledger,
    initial_rock_ages,
    lithosphere,
    magma_transport,
    mantle,
    merge_split,
    painted_world,
    phase_budget,
    planet,
    plumes,
    slab_seeding,
    slabs,
    terranes,
    torque,
    trace,
    worldsketch,
)
from .hydroclimate.groundwater import GROUNDWATER_SHARE_DEFAULT
from .hydroclimate import (
    climate,
    erosion,
    eustasy,
    geology,
    hydrology,
    stranded_basin_tracking,
    volcanism,
)
from .elevation_lines import DEFAULT_NODE_DENSITY, line_spacing_rad
from . import lithosphere_plate
from . import synthetic_relief as synthetic_relief_mod
from .lithosphere_plate import generate_plates
from .plates import Plate, gather_node_positions, query_workers
from .spatial_index import SpatialIndex

if TYPE_CHECKING:
    from .hydroclimate.atmosphere_cfd import AtmosphereCFDState

DEFAULT_MANTLE_CENTERS = 8
DEFAULT_AXIAL_TILT_DEG = 23.5
POLAR_LAND_CLEARANCE_DEG = 10.0
POLAR_FALLBACK_AXIS_SAMPLES = 8192
# Bounds how large World.events can grow over a long play session -- the UI's console only
# ever needs recent history, not an unbounded transcript.
MAX_EVENT_LOG_LENGTH = 200
# Bounds World.removed_points_log the same way -- a count cap, not an age cap, since
# subduction/defragmentation/merge remove nodes essentially every step on a full-size save
# and an age-based retention window would grow unboundedly at high node_density. Sized well
# past MAX_EVENT_LOG_LENGTH since removal is per-node, not per-event -- see
# World.record_removed_points and the "Added/Removed Points" (`nodeAge`) debug render view.
MAX_REMOVED_POINTS_LOG = 20_000
# Frozen RFC 0023 Stage 3 Candidate 2 defaults (#1277), applied when newly generated worlds enter `slab_phase == 3`.
STAGE3_ADOPTED_KNOBS: dict[str, object] = {
    "ridge_push_form": "potential_energy",
    "slab_drag_form": "trench_normal",
    "age_force_column": True,
    "contact_drag_multiplier": 0.5,
    "z_pull_m": 400_000.0,
    "slab_pull_fraction": 0.72,
    "slab_drag_scale": 1.40,
    "slab_init_l_m": 150_000.0,
    "slab_init_r_peak_n_per_m": 2.5e12,
    "slab_pull_closing_gate": "threshold",
    "k_suction_scale": 1.0,
    "z_att_m": 2_000_000.0,
}

# Whether a newly generated world runs with slab memory & slab flow (RFC 0023 Stages 1-3, #1277).
SLAB_MEMORY_FOR_NEW_WORLDS = True
SLAB_FLOW_FOR_NEW_WORLDS = True


# The dimensionless geomorphic-budget tuning knobs on World (see the field group below),
# named once here so main.py's /world/controls route can validate/apply/echo them without
# repeating the list. All default 1.0; all must stay >= 0.
TUNING_MULTIPLIER_FIELDS = (
    "rain_erosion_multiplier",
    "river_erosion_multiplier",
    "wind_erosion_multiplier",
    "ocean_erosion_multiplier",
    "coastal_leveling_multiplier",
    "glacier_erosion_multiplier",
    "seismic_erosion_multiplier",
    "river_deposition_multiplier",
    "ocean_deposition_multiplier",
    "collision_uplift_multiplier",
    "collision_uplift_reach_multiplier",
    "contact_drag_multiplier",
    "craton_drag_multiplier",
    "mantle_flow_multiplier",
    "volcanism_multiplier",
    "fault_relief_multiplier",
    "plume_multiplier",
    "craton_formation_multiplier",
    "craton_decratonization_multiplier",
)


@dataclass
class World:
    seed: int
    plates: list[Plate] = field(default_factory=list)
    mantle_centers: list[mantle.ConvectionCenter] = field(default_factory=list)
    # Mantle plume population (RFC 0007, plumes.py): discrete long-lived events fixed
    # in the world frame, plus the next event index and arrival time per stream (head,
    # tail-only). Mutable defaults, so old saves are backfilled (see persistence.py).
    mantle_plumes: list = field(default_factory=list)
    plume_stream: dict = field(default_factory=dict)
    elapsed_years: float = 0.0
    next_plate_id: int = 0
    # Each plate's primary crust type and the youngest, mean and oldest of the starting ages
    # stamped on it (#744, #747), for inspection: `node_created_years` holds the ages
    # themselves, as negative years. Old saves backfill empty.
    initial_rock_ages: dict[int, dict[str, float | str]] = field(default_factory=dict)
    # Count of step_world calls on this world. Drives the cadence of merge_split.py's
    # geometric defragmentation pass (see DEFRAG_INTERVAL_STEPS) -- a step counter, not a
    # year counter, since that pass is about accumulated topology drift, not elapsed time,
    # and step sizes vary. A plain-int default is a class attribute, so worlds pickled
    # before this field existed still load (reading 0) -- see persistence.py.
    steps_taken: int = 0
    # Persistent source/sink accounts for the per-node continental-material tracer.  Live
    # inventories are derived from nodes; see continental_ledger.py.
    continental_material_ledger: dict[str, float] = field(default_factory=dict)
    # Persistent craton source/sink accounts, one per formation and destruction mechanism;
    # live craton volume is derived from nodes' craton_crust_m. See cratons.py.
    craton_ledger: dict[str, float] = field(default_factory=dict)
    # Persistent buoyant-crust accounts keyed by source (arc, plume_head, plume_tail);
    # live volumes are derived from nodes' plateau/arc tracers. See terranes.py.
    buoyant_crust_ledger: dict[str, dict] = field(default_factory=terranes.new_ledger)
    # Cumulative attempted / completed volume (m^3) of each orogenic relief process: suture
    # belts, tectonic escape, delamination, collapse and ductile flow. See orogeny.py.
    orogenic_relief_budget: dict[str, float] = field(default_factory=dict)
    # Persistent source/sink accounts for erosion's mobile cover; the live volume is derived
    # from nodes' mobile_cover_m. See mobile_cover.py.
    mobile_cover_ledger: dict[str, float] = field(default_factory=dict)
    # Debug-only Hm attribution. These are reset with phase_budget and remain empty during
    # ordinary simulation; see hm_ledger.py.
    hm_source_sink_ledger: dict[str, dict] = field(default_factory=dict)
    hm_suture_budget: dict = field(default_factory=dict)
    # Debug-only cost and volume counters for crust transfer at polarized continental
    # sutures (crust_transfer.py), reset with phase_budget.
    suture_transfer_stats: dict = field(default_factory=dict)
    # A fixed per-world property, like `seed` -- set once at generation and read again on
    # every future climate render (see climate.py's compute_heating_index), not rendering/cache
    # state. The one deliberate exception to climate being otherwise fully stateless.
    axial_tilt_deg: float = DEFAULT_AXIAL_TILT_DEG
    # Another fixed per-world property: which Premade-worlds tab entry (if any) this world
    # was generated from ("earth"/"pangaea"/"got"), `None` for every other Generate World tab.
    # Stored (not just consumed once at generation) so a later step, long after generation,
    # can still tell -- hydrology.py's own Gibraltar note is the one thing that currently
    # reads this, to apply an "earth"-only override; a plain default means a world pickled
    # before this field existed still loads (reading None, no override) same as any other
    # field added here, see persistence.py.
    premade_world_id: str | None = None
    # Another fixed per-world property, set once at generation (see lithosphere_plate.generate_plates'
    # own node_density parameter) and read for the rest of this world's life by every module
    # that builds new terrain cells or derives a distance/count threshold from
    # elevation_lines.TARGET_LINE_SPACING_RAD (quad_tectonics.py's deform(), gaps.py,
    # merge_split.py -- see elevation_lines.line_spacing_rad's own docstring for why each of those
    # needs this rather than reading the bare module constant), so a world generated at a
    # non-default density stays self-consistent through deforming/merging/splitting, not
    # just at the moment it's generated.
    node_density: float = DEFAULT_NODE_DENSITY
    # Another fixed per-world property, set once at generation (the UI's "climate & biome
    # resolution" choice, see climate.CLIMATE_DENSITY_CHOICES) and read for the rest of this
    # world's life by every caller that computes climate (erosion.py every step,
    # climate.compute_climate_cached for render_image.py/stats.py, main.py's /world/controls)
    # or the Biome/Combined/Resources/Soil-Quality views' own finer render grid
    # (render_image.biome_grid_dimensions) -- see climate.grid_dimensions' own docstring. Not
    # purely cosmetic: erosion.py samples precipitation/wind/humidity/temperature from this
    # same grid every step, so a finer grid resolves orographic rain shadow and mountain wind
    # deflection more precisely, which can subtly change simulated erosion outcomes too, not
    # just how smoothly the climate/biome maps render -- still fundamentally a resolution
    # choice, not a different climate model, but not entirely inconsequential to physics
    # either the way a pure render-quality setting would be.
    climate_density: float = climate.DEFAULT_CLIMATE_DENSITY
    # Legacy generation/save setting retained for compatibility (#1109).
    fluid_density: float = climate.DEFAULT_FLUID_DENSITY
    # Sustained-collision tracking for merge_split.py: (plate_id, plate_id) -> accumulated
    # convergent years. See merge_split.update_collision_progress.
    collision_progress: dict[tuple[int, int], float] = field(default_factory=dict)
    # The territory-overlap sibling of collision_progress: (plate_id, plate_id) -> accumulated
    # years the two continental plates have sat deeply superimposed. Feeds the forced
    # continental merge that resolves a stuck multi-plate pile-up the closing-rate timer above
    # can't (they overlap too completely to register a closing rate). See
    # merge_split.update_overlap_progress. A default_factory field -> backfilled on load of an
    # older save (persistence._backfill_added_fields).
    overlap_progress: dict[tuple[int, int], float] = field(default_factory=dict)
    # Cross-step memory for the stranded-basin diagnostic (docs/debugging/offline-cli.md): one
    # `stranded_basin_tracking.StrandedBasinTrack` per endorheic, below-sea-level, ocean-disconnected
    # basin currently present, reconciled by centroid proximity every hydrology step (see
    # stranded_basin_tracking.reconcile_world_tracks) so the report can say how long each pit has
    # persisted. Same "lightweight per-key first-seen tracker" role `collision_progress` plays
    # for plate pairs -- diagnostic only, nothing in the physics reads it back. A
    # `default_factory` field, so an older save without it is backfilled on load (see
    # persistence._backfill_added_fields).
    stranded_basin_tracks: list = field(default_factory=list)
    # Cross-step memory for the gap-age diagnostic (docs/debugging/map-views.md's overlapAge section):
    # one `gaps.GapTrack` per currently-uncovered lattice cluster, reconciled by centroid
    # proximity every gaps.GAP_FILL_INTERVAL_STEPS steps, right after that step's gap fill
    # (see gaps.reconcile_gap_tracks) -- the same "lightweight per-key first-seen tracker" role
    # stranded_basin_tracks plays for
    # basins, since a gap cluster has no persistent identity across steps any more than a
    # basin does. Diagnostic only, nothing in the physics reads it back. A `default_factory`
    # field -> backfilled on load (see persistence._backfill_added_fields).
    gap_tracks: list = field(default_factory=list)
    # Cross-step memory for lateral magma transport (GitHub issue #205, magma_transport.py):
    # exported convergent-boundary melt banked here every step (by quad_tectonics.deform)
    # and drained -- fully or partially, see MagmaParcel.unplaced_cycles -- every
    # magma_transport.MAGMA_TRANSPORT_INTERVAL_STEPS'th step's magma_transport.
    # run_magma_transport call below. A `default_factory` field -> backfilled on load (see
    # persistence._backfill_added_fields).
    pending_magma_parcels: list = field(default_factory=list)
    # Years accumulated since the last run_magma_transport firing -- that pass's own per-
    # destination-node rate cap needs the *banked* elapsed time (parcels queue across
    # MAGMA_TRANSPORT_INTERVAL_STEPS steps), not just the current step's own `years`. Reset to
    # 0.0 after each firing. A plain-float default, so an old pickle falls through to 0.0 with
    # no persistence backfill needed (same as steps_taken).
    magma_transport_banked_years: float = 0.0
    # Cross-step memory for the "Added/Removed Points" debug view's removed-node half (the
    # added half needs no cross-step state -- it reads straight off each live node's own
    # the `node_created_years` field). A node vanishes from every plate's own node cloud the
    # instant it's removed (retreat, interior-subduction carve, merge absorption, defrag
    # stripping, whole-plate subduction -- see World.record_removed_points' own call sites),
    # so unlike every other per-node diagnostic field this can't ride along on the node itself
    # -- it has to be its own short-lived history buffer here. Each entry is
    # (world_xyz, removed_years, plate_id); capped by count, not age, see
    # MAX_REMOVED_POINTS_LOG's own comment. `default_factory` -> backfilled on load (see
    # persistence._backfill_added_fields).
    removed_points_log: list[tuple[np.ndarray, float, int]] = field(default_factory=list)
    # Gate for the debug-only per-step diagnostics (the phase budget below and its ledgers) --
    # off by default (a plain-scalar field, so an old pickle falls through to False with no
    # persistence backfill needed), on by default for a "Debugging Worlds" tab world, and
    # toggleable for any other loaded save via POST /world/controls. Kept as an explicit flag
    # rather than always recording: this runs once per plate per phase per step.
    debug_diagnostics: bool = False
    # GitHub issue #216 (long-run Hc/Hm decline): cumulative per-phase Hc/Hm budget, populated
    # only while `debug_diagnostics` is True -- see phase_budget.py's module docstring for the
    # schema and `phase_budget.record`'s callers (lithosphere_plate.py, merge_split.py,
    # erosion.py) for which mechanisms feed it. Unlike `events` this is a running total,
    # not a capped event log -- reset it (`reset_phase_budget`) before stepping forward the
    # interval you want to measure. A `default_factory` field -> backfilled on load (see
    # persistence._backfill_added_fields).
    phase_budget: dict = field(default_factory=dict)
    # Debug-world-only: plate_id -> a fixed world-frame angular velocity (rad/yr) used as a
    # fixed degree of freedom in the coupled solve (see torque.py) -- the "Debugging
    # Worlds" tab's scripted-motion mechanism (see debug_worlds.py), so a tiny hand-built
    # scenario moves exactly as scripted every step rather than however real ridge-push/
    # slab-pull/basal-drag against world.mantle_centers happens to settle it. Empty for every
    # ordinarily-generated world. A `default_factory` field -> backfilled on load (see
    # persistence._backfill_added_fields).
    pinned_omegas: dict[int, np.ndarray] = field(default_factory=dict)
    # Intraplate fault lines (see faults.py) -- a `faults.Fault` per trace, geometry stored
    # in the owning plate's local frame so it rotates with the crust. Grown/retired/applied
    # by faults.update_faults every step and re-homed across topology changes by
    # faults.reconcile_faults. A `default_factory` field -> backfilled on load of an older
    # save (persistence._backfill_added_fields). `next_fault_id` is the monotonic id source,
    # a plain-int default so an old pickle falls through to 0.
    faults: list = field(default_factory=list)
    next_fault_id: int = 0
    # Boundary faults (see faults.generate_boundary_faults) -- `faults.Fault` traces laid
    # along every live plate-boundary segment, classified by that segment's motion
    # (convergent -> reverse, divergent -> normal, transform -> strike-slip). Rebuilt from
    # scratch every step against the current geometry, so unlike `faults` they are never
    # aged, retired, culled, or re-homed. They feed the same relief / earthquake / rendering
    # / fault_influence path as intraplate faults. `default_factory` -> backfilled on load.
    boundary_faults: list = field(default_factory=list)
    # Fault systems (see faults.FaultSystem) -- a first-class zone above the individual
    # trace: one long curving master lineament plus the strand family (`Fault`s carrying its
    # `system_id`) scattered along its belt. Same local-frame storage, same
    # update_faults / reconcile_faults lifecycle. `default_factory` -> backfilled on load;
    # `next_fault_system_id` is a plain-int default so an old pickle falls through to 0.
    fault_systems: list = field(default_factory=list)
    next_fault_system_id: int = 0
    # Recent earthquakes (see faults.Earthquake) -- transient located events produced when an
    # active fault ruptures (faults.update_faults), or when ice unloading ruptures a fault or
    # scar (faults.trigger_unloading_earthquakes, after erosion), each with a true-world-frame epicenter, a
    # magnitude, and the id of the fault that slipped. Not persistent geology: pruned once
    # older than faults.EARTHQUAKE_RETAIN_MYR every step, and never re-homed across topology
    # changes (an epicenter is a fixed point in space, and the window is short). Read by
    # erosion.py (a local seismic-erosion burst around each epicenter) and exposed via
    # GET /world/earthquakes for the "Fault lines" view's fading epicenter overlay.
    # `default_factory` -> backfilled on load; `next_earthquake_id` is a plain-int default an
    # old pickle falls through to 0.
    earthquakes: list = field(default_factory=list)
    next_earthquake_id: int = 0
    # Which model applies plate-boundary deformation (uplift / rift / transform). Live-
    # adjustable via POST /world/controls, same pattern as `wind_model`:
    #   "fault" (default) -- that boundary thickening is gated to proximity to an active fault
    #     trace (faults.fault_influence), and faults.py's own relief layer is scaled up to
    #     carry the deformation the bands give up, so transformation localises onto fault
    #     lines. Faults spawn boundary-hugging (see faults.SPAWN_PLACE_*), so the collision
    #     zone still deforms -- just as a family of fault-tracking ridges rather than one
    #     smooth swell.
    #   "boundary" -- quad_tectonics.deform's smooth distance-band thickening at the polygon
    #     edge, exactly as before the faults rework (bit-identical to a pre-field pickle
    #     stepped in "boundary" mode).
    #   "both" -- boundary bands at full strength *and* the scaled-up fault relief layer.
    # See faults.FAULT_DEFORMATION_MODES and quad_tectonics.deform.
    fault_deformation_mode: str = "fault"
    # Which structure `render_image._node_cloud_and_tree` resamples the node cloud through --
    # live-adjustable via POST /world/controls, but backend/API-only for now (no Controls-panel
    # entry): this is issue #133's phase-1 proving-out flag, not yet a user-facing tuning knob.
    # See healpix_grid.NODE_CLOUD_RESAMPLE_MODE_CHOICES:
    #   "kdtree" (default) -- today's `cKDTree(all_points).query(...)`, unchanged.
    #   "healpix" -- scatter the node cloud onto a `HealpixGrid` sized to the node count
    #     (healpix_grid.nside_for_node_count), wavefront-fill the empty pixels, and resolve
    #     every render query through an `ang2pix` lookup instead of a tree query
    #     (healpix_grid.build_node_pixel_index / NodePixelIndex). `_classify_terrain_relief`'s
    #     radius search is excluded (see its own call site in render_image.py) and still uses a
    #     real `SpatialIndex` regardless of this flag -- out of scope for issue #133's phase 1.
    node_cloud_resample_mode: str = "kdtree"
    # Human-readable log for the UI's event console, each entry (elapsed_years, message).
    events: list[tuple[float, str]] = field(default_factory=list)
    # One stats.compute_stats(self) snapshot per real advance (generate_world, then every
    # step_world -- see record_stats), for the Stats panel's history charts. Previously kept
    # only in the frontend's own React state (built one fetch at a time from the stateless
    # GET /world/stats -- see stats.py's own module docstring), which meant a Save/Load
    # round-trip silently dropped the whole run's history even though every other per-step
    # record (events) already survives one. Recorded here instead so it
    # rides along in the pickle like everything else on World, and GET /world/stats_history
    # (main.py) hands the *full* series back after a load. Deliberately uncapped, unlike
    # events -- a history chart needs the whole run, not just recent
    # activity, and mirrors what the frontend already kept unbounded client-side before this.
    # `default_factory` field -> backfilled on load (see persistence._backfill_added_fields).
    stats_history: list[dict] = field(default_factory=list)
    # Collision polarity (issue #318, collision_polarity.py): plate id -> that plate's binned
    # subduction evidence in its own local frame, and cumulative diagnostics counters.
    # Continental front polarities are stored on unified `contact_fronts` (`ContactFront.polarity`).
    # `default_factory` fields -> backfilled on load.
    collision_evidence: dict = field(default_factory=dict)
    collision_polarity_stats: dict = field(default_factory=dict)
    # This step's frozen polarity and per-plate lower/upper masks
    # (`collision_polarity.PolarityFrame`), set by the prepass before any plate deforms and
    # left in place until the next step's prepass replaces it.
    collision_polarity_frame: object | None = None
    # Slab memory (RFC 0023, issue #1174). The persistent contact fronts, the slab ribbons and inventory, their live
    # ledger and the warm-up centres are tables with a schema fixed for Phases 1-3 (`contact_fronts.ContactFront`,
    # `slabs`), so no later phase adds a stored field. `default_factory` fields -> backfilled on load; the rest are
    # plain defaults an old pickle falls through to. `slab_memory` False (every save from before this RFC) keeps the
    # model exactly as it was; `slab_diagnostics` builds and records the tables beside the unchanged model (G1).
    # `slab_phase` is the highest adopted phase this world runs (0-3). `slab_step` is step-scoped scratch
    # (`contact_fronts.SlabStep`), None outside a step, never saved.
    contact_fronts: list = field(default_factory=list)
    slab_ribbons: slabs.SlabRibbon = field(default_factory=slabs.SlabRibbon)
    slab_inventory: slabs.SlabInventory = field(default_factory=slabs.SlabInventory)
    slab_ledger: slabs.SlabLedger = field(default_factory=slabs.SlabLedger)
    warmup_centres: list = field(default_factory=list)
    slab_memory: bool = False
    slab_diagnostics: bool = False
    slab_pull_enabled: bool = False
    slab_couplings_enabled: bool = False
    slab_flow_enabled: bool = False
    slab_phase: int = 0
    slab_attached_flow: str = "split"
    next_contact_front_id: int = 0
    slab_step: object | None = None
    # Stage 2/3 tuning knobs (RFC 0023, #1277). Plain defaults so pre-change pickles fall through cleanly.
    z_pull_m: float = 212_000.0
    slab_drag_scale: float = 1.0
    slab_pull_mass_mode: bool = False
    slab_init_l_m: float = 0.0
    slab_init_r_peak_n_per_m: float = 0.0
    slab_pull_closing_gate: str = "jam"
    k_suction_scale: float = 1.0
    z_att_m: float = 1_000_000.0
    slab_flow_f0_rad: float = 0.4
    slab_flow_allow_null_control: bool = False
    slab_flow_saturated_steps: int = 0
    slab_flow_total_steps: int = 0
    # Step-scoped scratch (never saved; listed in npz_save._DERIVED_SCRATCH and persistence._drop_derived_caches).
    slab_solve_cache: object | None = None
    slab_flow_snapshot: object | None = None
    # Step-scoped scratch, None outside the passes that use it: motion creates the boundary
    # cache, the post-rotation prepass repopulates it, and deform() shares those searches
    # (`torque.BoundarySearchCache`); also the (parent, child)
    # plate-id pairs topology changes record (`collision_polarity.note_lineage`).
    boundary_search_cache: object | None = None
    # How a plate breaks up (RFC 0018, #846). "great_circle" is `merge_split.maybe_split_plate`'s cut along the great
    # circle between two mantle-flow regimes. "rift_lines" strains each plate along a rift line placed where it is
    # being pulled apart and splits it when the line breaks (rift_damage.py). Plain default, so an old save loads on
    # the great-circle method. `rift_line_params` overrides `rift_strength.RiftLineParams` by name, for tuning
    # (RFC 0021); empty means the RFC's starting values. `rift_runtime` is that method's per-step scratch, never saved.
    split_method: str = "great_circle"
    rift_line_params: dict = field(default_factory=dict)
    rift_runtime: object | None = None
    topology_lineage: list | None = None
    # Step-scoped scratch for the deform pass: the roots each upper plate may still shed
    # this step under crust transfer (`crust_transfer.root_capacity`), by plate id.
    suture_root_capacity: dict | None = None
    # This step's climate snapshot (see climate.py), populated by erosion.py -- which needs
    # a fresh one every step regardless -- and reused by /world/stats and a climate map
    # render so they don't each trigger their own (~50ms) recomputation the same turn. See
    # climate.compute_climate_cached and climate.py's own module docstring for why reusing
    # a value that's up to one step stale is an accepted simplification here, not a bug.
    climate_cache: climate.ClimateFields | None = None
    # `steps_taken` when `climate_cache` was solved: the revision that says which plate geometry it
    # describes (#1295). A reader may present the cache as current only while this equals
    # `steps_taken` (`climate.climate_availability`); a step that skips the solve (climate off, or
    # interrupted before it) leaves it behind, so the cache can no longer pass as current. `None`
    # when there is no cache, or in a hand-built world that never recorded one.
    climate_cache_step: int | None = None
    # This step's flow-routing snapshot (see hydrology.py), populated by erosion.py
    # alongside climate_cache -- same reuse pattern, same one-step-stale simplification.
    hydrology_cache: hydrology.HydrologyFields | None = None
    # steps_taken at the moment hydrology_cache was last (re)populated by erosion.py, or None
    # before the first hydrology pass. Saves may omit the cache while keeping this marker:
    # the loader uses it to distinguish a stepped world when rebuilding climate. Lets a reader
    # (stats.compute_stats) tell "one step stale" (this step just hasn't run erosion *yet*)
    # apart from "frozen for N steps" (simulate_climate_biomes toggled off, so hydrology_cache
    # keeps answering for an older coastline -- see GitHub issue #121): compare against
    # World.steps_taken at read time. With climate off compute_stats reports no grid metrics at
    # all (#1295), so there it never reads this.
    hydrology_cache_step: int | None = None
    # RFC 0016 G0's interim whole-world glacier water, physical m^3 (#732). Bookkeeping only:
    # nothing reads it but its own ledger, and it stays out of eustasy. `None` until the first
    # hydrology interval, which opens it from the model ice, so old saves need no backfill.
    glacier_water_account_m3: float | None = None
    # Last step's erosion breakdown (see erosion.ErosionResult), retained here purely so the
    # Geomorph Rate debug view (render_image._render_geomorph_view) can colour every node by
    # its net elevation change this step -- geology.py still receives its own copy as a direct
    # step_world argument (that's its only same-turn consumer; see ErosionResult's docstring).
    # None until the first climate/erosion step runs, and left at last-good (never reset to
    # None) if simulate_climate_biomes is later toggled off, same tolerance as the two caches
    # above. Not persisted -- a freshly loaded save shows the neutral field until it's stepped.
    erosion_cache: erosion.ErosionResult | None = None
    # Nearest-land spatial index backing distance_from_land_approx (below) -- reset to None
    # once per step (step_world, right where node_cloud is gathered, since land nodes' own
    # world positions and elevations can both have changed since the last build) and rebuilt
    # lazily on first use after that. None means "not built yet this step," not "no land" --
    # distance_from_land_approx itself is what tells those two cases apart.
    land_kdtree_cache: SpatialIndex | None = None
    # Ephemeral cache for eustasy.water_inventory_readout's measured connected-ocean volume
    # and residual `(total_m3, sea_level_m, liquid_m3, trapped_m3, residual_m3)`. Keyed on
    # the budget+shoreline it was measured at, invalidated whenever the sea-level solve or
    # water budget changes, and dropped on save/load like the other derived caches.
    water_inventory_readout_cache: tuple[float, float, float, float, float] | None = field(default=None, repr=False)
    # The render path's full node-cloud k-d tree (a cKDTree over plates.collect_all_points'
    # concatenated node positions -- ~131 K at node_density 4), paired with the concatenated
    # (points, elevation, owner) arrays it indexes into -- see render_image._node_cloud_and_tree.
    # The tree build is ~20 ms at that size (docs/profiling.md #6 -- the query over the render
    # grid is the larger cost and is already workers=parallel); the node cloud is fixed between
    # steps (only elevation/other per-node fields still move mid-step, and the render path
    # never runs mid-step), so this is built once by the first render after a step and reused
    # by every subsequent render -- and by the several separate resamples within a single
    # combined/elevation render -- until step_world resets it. Elevation is deliberately NOT
    # shared any earlier than this (e.g. with climate.py's own per-step resample, which runs
    # before erosion has finished mutating it that same step) -- see
    # node_position_tree_cache's own docstring for the piece that *is* safe to share mid-step.
    # Persisted like the other caches but dropped on load (persistence._drop_derived_caches).
    # The 4th slot is a `cKDTree` under the default "kdtree" node_cloud_resample_mode, or a
    # `healpix_grid.NodePixelIndex` under "healpix" -- both expose the same `.query()` shape
    # every caller here actually uses (see render_image._node_cloud_and_tree).
    node_kdtree_cache: tuple[np.ndarray, np.ndarray, np.ndarray, SpatialIndex | healpix_grid.NodePixelIndex] | None = None
    # The *positions-only* half of the cache above -- (all_points, cKDTree over them), no
    # elevation/owner -- shared between climate.py's own per-step resample
    # (`_sample_elevation_and_crust`, which runs early in a step, before erosion has finished
    # mutating elevation this same step) and render_image._node_cloud_and_tree (which runs
    # only after a step fully settles). Node *positions* really are fixed for the rest of a
    # step the instant shift()/deform()/topology changes finish (nothing moves a node again
    # until the next step's shift()), so this narrower cache is safe to write and read at any
    # point in that window -- unlike node_kdtree_cache's own elevation, which erosion.py is
    # still about to change when climate.py builds this. Reset alongside node_kdtree_cache
    # (same invalidation event: a node moved). Persisted like the other caches but dropped on
    # load (persistence._drop_derived_caches).
    node_position_tree_cache: tuple[np.ndarray, SpatialIndex] | None = None
    # "healpix" node_cloud_resample_mode's own caches, same invalidation event (a node moved)
    # as node_kdtree_cache/node_position_tree_cache above, reset alongside them. Split into two
    # because they vary on different things: the `HealpixGrid` itself (keyed by nside, which
    # only depends on node *count*) is stable for a world's whole life and only ever rebuilt if
    # that count actually changes class, while the node-pixel assignment (`NodePixelIndex`, the
    # scatter+fill result) depends on node *positions* and is rebuilt every step like the
    # cKDTree caches above. Built/reused via plates.cached_node_healpix_index -- the "healpix"
    # counterpart to node_position_tree_cache/cached_node_position_tree, shared the same way
    # across render_image._node_cloud_and_tree and climate._sample_elevation_and_crust (issue
    # #133 phase 2). Persisted like the other caches but dropped on load
    # (persistence._drop_derived_caches).
    node_healpix_grid_cache: tuple[int, float, healpix_grid.HealpixGrid] | None = None
    node_healpix_index_cache: healpix_grid.NodePixelIndex | None = None
    # `_classify_terrain_relief`'s own radius-search tree (see its call site in
    # render_image._render_grid_arrays) -- only ever built under "healpix" node_cloud_resample_
    # mode, since the default "kdtree" mode already has a real SpatialIndex in node_kdtree_cache's
    # 4th slot. `query_ball_point` has no HEALPix-pixel-index equivalent (issue #133 excludes
    # this call from scope), so this is a real `SpatialIndex`, built lazily only when the Elevation
    # view's relief toggles are on. Reset alongside the caches above.
    node_kdtree_relief_cache: SpatialIndex | None = None
    # Per-node display hillshade from the terrain and grounded glacier surface, reused by
    # Elevation and Combined. Reset on a terrain step or a sea-level control change that
    # can change grounding (render_image._hillshade_for_world, #1014).
    node_hillshade_cache: np.ndarray | None = None
    # Live-adjustable via POST /world/controls (see main.py) for the UI's "Controls" window
    # -- unlike axial_tilt_deg/node_density (fixed at generation), these are meant to be
    # tweaked mid-simulation. sea_level_m replaces the bare `elevation <= 0.0` convention
    # every is_ocean check in this codebase used to hardcode (climate.py, hydrology.py);
    # solar_multiplier scales climate.py's own SUNLIGHT constant (and the W/m² insolation
    # diagnostic's SOLAR_CONSTANT_W_M2). Changing
    # either forces an immediate climate_cache recompute (see main.py's controls route) so
    # /world/render and /world/stats reflect it right away, without waiting for a step.
    sea_level_m: float = 0.0
    # Eustatic sea level (see eustasy.py). `sea_level_m` above is no longer a fixed input --
    # `step_world` re-solves it every step so it tracks this conserved water volume (m^3)
    # against the world's changing hypsometry (deeper basins / drowned continents -> lower
    # stand). `None` until first initialized (a freshly built World, or a save written before
    # the budget was kept in m^3); `eustasy.initialize_water_budget` snapshots it from the flat
    # starting sea level at generation. The `/world/controls` slider sets this budget rather
    # than `sea_level_m` directly (adds/removes ocean water).
    ocean_water_volume_m3: float | None = None
    # Set once when a line-backed save is converted to sparse quads (legacy_conversion.py,
    # issue #248): `ConversionReport.summary()`, so a converted world says where it came from
    # and what the conversion changed. `None` for a generated world. A plain
    # default an old pickle falls through to, so no persistence backfill is needed.
    surface_conversion: dict | None = None
    solar_multiplier: float = 1.0
    # Per-world planetary parameters (RFC 0025). Plain scalars with Earth defaults so old
    # pickles fall through to the class attributes and v5 manifests carry them without a new
    # array schema. Radius and gravity are creation-only; the forcing controls are live-editable.
    planet_radius_km: float = planet.EARTH_RADIUS_KM
    surface_gravity_m_s2: float = planet.EARTH_GRAVITY_M_S2
    atmosphere_pressure_bar: float = planet.EARTH_ATMOSPHERE_PRESSURE_BAR
    greenhouse_optical_depth: float = planet.GREENHOUSE_OPTICAL_DEPTH_EARTH
    # Atmospheric composition authority and per-surface spectral albedos (#1286).
    atmosphere_mode: str = planet.EARTH_ATMOSPHERE_MODE
    co2_ppm: float = planet.EARTH_CO2_PPM
    background_pressure_bar: float = planet.EARTH_BACKGROUND_PRESSURE_BAR
    ground_albedo_short: float = planet.EARTH_SURFACE_ALBEDOS["ground"][0]
    ground_albedo_long: float = planet.EARTH_SURFACE_ALBEDOS["ground"][1]
    vegetation_albedo_short: float = planet.EARTH_SURFACE_ALBEDOS["vegetation"][0]
    vegetation_albedo_long: float = planet.EARTH_SURFACE_ALBEDOS["vegetation"][1]
    ocean_albedo_short: float = planet.EARTH_SURFACE_ALBEDOS["ocean"][0]
    ocean_albedo_long: float = planet.EARTH_SURFACE_ALBEDOS["ocean"][1]
    snow_albedo_short: float = planet.EARTH_SURFACE_ALBEDOS["snow"][0]
    snow_albedo_long: float = planet.EARTH_SURFACE_ALBEDOS["snow"][1]
    ice_albedo_short: float = planet.EARTH_SURFACE_ALBEDOS["ice"][0]
    ice_albedo_long: float = planet.EARTH_SURFACE_ALBEDOS["ice"][1]
    water_inventory_multiplier: float = 1.0
    reference_water_volume_m3: float | None = None
    # Active connected-ocean basin-spill partial fill (#1321): compact dict with
    # {spill_level_m, fill_level_m, node_indices, node_count, elevations_sum, use_occupied_floor}
    # written by `eustasy.update_sea_level(..., partial_fill=True)` when the target liquid budget
    # falls inside a discrete sill capacity jump. Cleared at the start of the next solve. None
    # for ordinary representable shorelines and legacy saves.
    partial_ocean_fill: dict | None = None
    star_temperature_k: float = planet.EARTH_SOLAR_TEMP_K
    obliquity_wobble_deg: float = 0.0
    obliquity_wobble_period_years: float = planet.OBLIQUITY_WOBBLE_PERIOD_DEFAULT_YEARS
    # Persisted duration of the most recent step, used by the complete-period wobble
    # quadrature (RFC 0025 §5); 0 means no step yet, so renders use the instantaneous tilt.
    last_step_years: float = 0.0
    moon_count: int = 1
    moon_size_earth_moons: float = 1.0
    moon_distance_km: float = planet.EARTH_MOON_DISTANCE_KM
    moon_wobble_coupling: float = 0.0
    day_length_hours: float = planet.EARTH_DAY_HOURS
    year_length_earth_years: float = 1.0
    eccentricity: float = 0.0
    perihelion_longitude_deg: float = planet.EARTH_PERIHELION_LONGITUDE_DEG
    # The "Ice Age Frequency" Controls slider (Climate tab): the full period, in years, of a
    # slow glacial<->interglacial temperature oscillation driven purely by `elapsed_years`.
    # 0.0 (the default) disables it entirely -- no ice-age cycle, bit-identical to before this
    # field existed and to an older save (a plain-scalar default an old pickle falls through
    # to, no persistence backfill needed). See climate.ice_age_glacial_intensity /
    # climate.ice_age_cooling_c: a raised-cosine intensity in [0, 1] (0 at generation and at
    # every whole multiple of the period, 1 at the half-period glacial maximum) scales a
    # uniform cooling applied to climate.py's land+ocean temperature baselines, so every
    # downstream consumer (air temperature, biomes, hydrology's freeze/glacier growth,
    # erosion) feels the ice age through fields it already reads. D6 also diagnoses more
    # sea ice in colder climates. Floating sea ice has no water-budget debit.
    ice_age_period_years: float = 0.0
    # Geomorphic-budget tuning knobs -- live-adjustable via POST /world/controls, same
    # "Controls" window / same immediate-climate-recompute pattern as sea_level_m/
    # solar_multiplier. Every one is a dimensionless multiplier, 1.0 == the model's
    # untuned behaviour exactly (so an old save, or a user who never opens the panel, is
    # bit-identical to before these existed). They exist because mantle-bloom's long-run
    # land budget is a balance between a handful of erosion, deposition, uplift,
    # contact-braking and volcanism processes whose individual hard-coded rates
    # can't be re-tuned for one seed
    # without regressing another -- these let the user rebalance a *live* world and watch
    # the result. Read directly off `world` by erosion.apply_erosion (the *_erosion_/
    # *_deposition_ knobs), quad_tectonics.deform (the collision_uplift_*
    # knobs, via rheology.apply_convergent_deformation's `strength`) and
    # volcanism.apply_volcanic_activity (volcanism_multiplier) -- none of those need a
    # signature change since they already take `world`. Plain-scalar defaults, so an older
    # pickle falls through to 1.0 with no persistence backfill needed (see persistence.py).
    rain_erosion_multiplier: float = 1.0
    river_erosion_multiplier: float = 1.0
    wind_erosion_multiplier: float = 1.0  # wind-driven weathering (erosion.WEATHERING_COEFFICIENT term)
    ocean_erosion_multiplier: float = 1.0  # submarine + coastal (wave/frost) sea-side erosion
    coastal_leveling_multiplier: float = 1.0  # the symmetric near-shore planation grind -- a prime long-run land drain
    glacier_erosion_multiplier: float = 1.0  # glacial abrasion + the ice-flattening blur
    seismic_erosion_multiplier: float = 1.0  # earthquake-triggered landsliding in active ranges
    river_deposition_multiplier: float = 1.0  # floodplain/delta retain fraction (erosion.DEPOSITION_FRACTION)
    ocean_deposition_multiplier: float = 1.0  # marine + beach sediment settling onto the shelf
    collision_uplift_multiplier: float = 1.0  # convergent mountain-building rate (rate, not reach)
    collision_uplift_reach_multiplier: float = 1.0  # horizontal reach of the collision/subduction uplift bands
    contact_drag_multiplier: float = 1.0  # the whole RFC 0008 contact brake (relief, craton and jam factors combined)
    craton_drag_multiplier: float = 1.0  # only the brake's craton component, against the relief term (#760)
    mantle_flow_multiplier: float = 1.0  # amplitude of the static mantle-flow field every reader sees (`mantle.world_flow_at`, #998)
    # RFC 0021's force-form switches (#971), read by `torque.force_forms`. Each default is the form before RFC 0021,
    # so an older pickle falls through to today's forces. B.1 ridge push ("water_load" or "potential_energy"),
    # B.2 sunk-slab drag ("isotropic" or "trench_normal"), B.3 the age force column, B.4 the subduction test
    # ("gate", "ramp" or "geometric"), `f_pull` and B.4a's `v_gate` in cm/yr. Experimental until G2 adopts them.
    ridge_push_form: str = "water_load"
    slab_drag_form: str = "isotropic"
    age_force_column: bool = False
    subduction_test: str = "gate"
    slab_pull_fraction: float = 1.0
    subduction_gate_cm_per_yr: float = 1.0
    volcanism_multiplier: float = 1.0  # per-node eruption frequency *and* per-eruption elevation added
    # Fault-based-only: scales the relief individual fault traces stamp onto the terrain (see
    # faults._apply_plate_fault_relief's `rate_scale`). A true no-op in "boundary"
    # fault_deformation_mode -- faults._relief_mode_scales hard-returns 1.0 there regardless of
    # this value, since boundary mode's smooth polygon-edge bands (not fault traces) carry the
    # deformation. Meaningful only in "fault"/"both" mode, where it directly controls how sharp
    # fault-line ridges/scarps read relative to the surrounding boundary swell.
    fault_relief_multiplier: float = 1.0
    # Mantle plume production (RFC 0007, plumes.py): scales stream acceptance against
    # the stream ceiling. At 0 no plume ever spawns, reproducing a matched plume-off
    # run. Plain-scalar default, so an older pickle falls through to 1.0.
    plume_multiplier: float = 1.0
    # Craton formation and destruction (#1001). craton_formation_multiplier scales the
    # Earth-like formation budget (cratons.CRATON_FORMATION_RATE_PER_GYR); 0 forms no new
    # craton. craton_decratonization_multiplier scales the craton area each plume head strips
    # (cratons.CRATON_PLUME_DECRATONIZATION_RADIUS_KM, area-wise); 0 strips none.
    craton_formation_multiplier: float = 1.0
    craton_decratonization_multiplier: float = 1.0
    # Cox clustering variant of the plume arrival process (sensitivity case only).
    plume_cox_modulation: bool = False
    # Cumulative mantle-plume head arrivals -- LIP events (RFC 0007, #583).
    # Incremented in `plumes.apply`'s fresh-arrival loop, read by stats.
    # Plain-scalar default, so an older pickle loads with 0.
    plume_heads_emplaced: int = 0
    # How a consumed lower-plate continental column splits at a polarized collision front
    # (issue #320, crust_transfer.py). Shares of the crust below the mobile cover, which all
    # goes with the scraped share. Scraped: thrust onto the upper plate's frontal belt.
    # Underthrust: pushed under the upper plate's front as lower crust. Lost: subducted with
    # the slab. Must sum to 1. These are model knobs for a partition that varies along
    # strike and is unresolved in the literature, not universal fractions; see
    # crust_transfer.py for the defaults' rationale. Plain-scalar defaults, so an older
    # pickle loads with them.
    suture_scrape_fraction: float = 0.7
    suture_underthrust_fraction: float = 0.27
    suture_lower_crust_loss_fraction: float = 0.03
    # Live-adjustable via POST /world/controls, same pattern as sea_level_m/solar_multiplier
    # above -- the UI's "Controls" window lets the user run *just* plate tectonics or *just*
    # climate & biomes. When False, step_world skips plate rotation, boundary evolution
    # (uplift/trench/ridge/rift), topology changes (merge/split), volcanism, and the periodic
    # gap-fill/regularize/reassign passes entirely -- world.plates is otherwise frozen, so
    # climate & biomes (if simulate_climate_biomes is still True) can be watched evolving on a
    # static landscape. elapsed_years still advances either way -- these two flags gate *what*
    # a step computes, not whether time passes.
    simulate_plate_movement: bool = True
    # Companion to simulate_plate_movement above, same live-adjustable pattern. When False,
    # step_world skips climate/erosion/hydrology/resource-formation entirely -- by
    # far the most expensive part of a step (climate.py's grid computation and hydrology.py's
    # flow routing) -- leaving hydrology_cache at whatever it was last computed to (kept for the
    # solvers' bookkeeping; `hydrology.display_cache` hides it from maps once it is stale). The
    # climate cache is dropped instead (#1295): it would describe an earlier plate geometry, so no
    # render or stats call shows it, and turning this back on leaves climate pending until a step.
    simulate_climate_biomes: bool = True
    # Companion to the two flags above, same live-adjustable pattern. When False,
    # compute_hydrology takes the same zero-length path as the MARCH_GLACIERS test knob
    # off (see hydrology.MARCH_GLACIERS): one opening-state ice solve, ice frozen for the
    # step -- minutes per Myr-step cheaper on generated worlds (issues #822, #811). Model
    # default True (RFC 0015 D2 marches); the UI creates worlds with it off (see App.tsx's
    # DEFAULT_SIMULATE_GLACIER_MARCH) and Time Settings toggles it back on, so interactive
    # stepping stays fast unless the user asks for the march.
    simulate_glacier_march: bool = True
    # Unspent craton-formation budget, m^2 of craton area (cratons.update, #1001): earned each
    # step at cratons.CRATON_FORMATION_RATE_PER_GYR x craton_formation_multiplier of the
    # genuine continental area, spent on the longest-quiet qualifying hosts; the leftover is
    # capped at CRATON_FORMATION_CREDIT_MAX_MYR of earnings (never below one host cell). A plain
    # class default, so older saves read 0.
    craton_formation_credit_m2: float = 0.0
    # Substep sizes and stopping conditions for lakes and glaciers (#999), live-adjustable
    # via POST /worlds/{world_id}/controls and the Time Settings dialog.
    # - lake_step_years: 50-1000 yr slice length (default 1000 yr); honors the chosen slice
    #   without the LAKE_MAX_SUBSTEPS cap.
    # - lake_stop_mode: "resolve" (default: lump remaining time into one slice once settled),
    #   "exhaust" (run every slice through the full tectonic step), or "max" (stop on settle
    #   or after lake_max_substeps slices, then lump remaining time into one final slice).
    # - glacier_step_years: 100-1000 yr substep length (default 250 yr).
    # - glacier_stop_mode: "resolve" (default: hold the settled state for the remainder
    #   of the step, D2), "exhaust" (march the full step, D3), or "max" (stop on settle or
    #   after glacier_max_substeps substeps, then hold and scale flows for the remainder).
    lake_step_years: float = 1000.0
    lake_stop_mode: str = "resolve"
    # Groundwater and lake-sediment options (#1285). Class defaults are off, so old pickles and
    # v5 saves load unchanged. `generate_world_progress` turns them on for new worlds.
    # - groundwater_share: share of each land node's rain runoff that travels underground past
    #   closed basins and re-enters at the first node that drains to the sea (global baseflow
    #   index 59 +/- 7%, Xie et al. 2024). 0 = off.
    # - groundwater_reach_km: optional cap on that distance (None = unlimited).
    # - lake_sediment_capture: lakes keep all the sediment that reaches them, not only the
    #   river-deposition fraction.
    groundwater_share: float = 0.0
    groundwater_reach_km: float | None = None
    lake_sediment_capture: bool = False
    lake_max_substeps: int = 20
    glacier_step_years: float = 250.0
    glacier_stop_mode: str = "resolve"
    glacier_max_substeps: int = 40
    # Preserve the requested value for API/save round trips. Both modes use seasonal climate.
    wind_model: str = "diagnostic"
    # Old saves may deserialize a CFD payload here. Loading discards it (#1109).
    atmosphere_cfd_state: AtmosphereCFDState | None = None

    def log_event(self, message: str) -> None:
        self.events.append((self.elapsed_years, message))
        if len(self.events) > MAX_EVENT_LOG_LENGTH:
            del self.events[: len(self.events) - MAX_EVENT_LOG_LENGTH]

    def record_stats(self) -> None:
        """Append this instant's `stats.compute_stats(self)` snapshot to `stats_history` --
        called once at the end of `finish_generation` and once at the end of
        every `step_world` (see `stats_history`'s own comment for why this lives on World at
        all now). Deduped by `elapsed_years`, the same guard the frontend's own client-side
        accumulation used to apply, so a `years=0` step (or any other call that leaves
        elapsed_years unchanged) doesn't pile up a redundant entry.

        A world with `simulate_climate_biomes` off records a partial row: the node-derived metrics
        (crust, mantle, plates, ledgers, cratons) are exact and the climate-grid metrics are
        null, because `stats.compute_stats` doesn't read the climate cache for such a world (its
        grid describes an earlier plate geometry, #1295). That keeps a climate-off run's history
        and ledger series complete without ever solving climate for a snapshot.

        A baseline taken while `climate_cache` is still empty (a never-stepped world generated without
        the river bootstrap) solves its climate for the row without keeping it
        (`compute_climate_cached` does not stash), so recording stats never gives the first step a
        history it would not otherwise have.

        A local import: stats.py imports World for its own type hint, so importing it back at
        module scope here would be circular."""
        from . import stats

        if self.stats_history and self.stats_history[-1]["elapsed_years"] == self.elapsed_years:
            return
        self.stats_history.append(stats.compute_stats(self))

    def record_removed_points(self, points_xyz: np.ndarray, plate_id: int) -> None:
        """Append one `removed_points_log` entry per point in `points_xyz` (world-frame, shape
        (n, 3)) at the current `elapsed_years`, against `plate_id` -- the plate that owned them
        just before they were dropped (retreat, interior-subduction carve, merge absorption,
        defrag stripping, or the whole plate being removed as defunct). A no-op for an empty
        array, so every call site can call this unconditionally rather than guarding on "did
        anything actually get removed this call." See removed_points_log's own comment for why
        this can't just be another surface field."""
        if len(points_xyz) == 0:
            return
        for point in points_xyz:
            self.removed_points_log.append((point, self.elapsed_years, plate_id))
        overflow = len(self.removed_points_log) - MAX_REMOVED_POINTS_LOG
        if overflow > 0:
            del self.removed_points_log[:overflow]

    def reset_phase_budget(self) -> None:
        """Clear `phase_budget` (see its own field comment) so the next stretch of stepping
        measures only its own interval -- e.g. before replaying a fixed number of years from a
        saved world to attribute that interval's Hc/Hm change to specific phases."""
        self.phase_budget = {}
        hm_ledger.reset(self)
        self.suture_transfer_stats = {}

    def distance_from_land_approx(self, points: np.ndarray) -> np.ndarray:
        """Approximate distance from each given world-xyz point (shape (n, 3)) to the
        nearest land node (elevation > sea_level_m) anywhere in this world -- lazily builds
        and reuses land_kdtree_cache (see its own docstring) off every plate's own public
        Plate.map_world_points()/ElevationPoint.get_elevation() interface. geology.py uses
        this in place of building its own land-only tree from scratch every call. np.inf for
        every point if this world has no land anywhere yet."""
        if self.land_kdtree_cache is None:
            self.land_kdtree_cache = _build_land_kdtree(self)
        if self.land_kdtree_cache is None:
            return np.full(len(points), np.inf)
        if len(points) == 0:
            return np.zeros(0)
        dist, _ = self.land_kdtree_cache.query(points, workers=query_workers(len(points)))
        return dist


def _build_land_kdtree(world: World) -> SpatialIndex | None:
    """Every land node's (elevation > world.sea_level_m) world position, across every
    plate, gathered via Plate's own public all_points_and_elevation() (a bulk per-plate
    array read, not a per-node point object) and indexed for World.distance_from_land_approx.
    None if this world has no land nodes at all."""
    chunks = []
    for plate in world.plates:
        points, elevation = plate.all_points_and_elevation()
        if len(points) == 0:
            continue
        chunks.append(points[elevation > world.sea_level_m])
    land_points = np.concatenate(chunks, axis=0) if chunks else np.zeros((0, 3))
    if len(land_points) == 0:
        return None
    # land_points forms contiguous coastal blobs rather than uniformly-scattered points: a
    # cKDTree's default (balanced, compact) build degraded ~8x on that shape, which is why
    # this used balanced_tree=False. The shared index's tree is unaffected (#1042).
    return SpatialIndex(land_points)


# Longest a streamed generate/step/animation run goes without yielding a line while one
# phase runs (#611): a multi-minute phase with no other output looks stalled -- the
# animate endpoint's client aborts such a stream outright, and every other stream's
# progress bar sits frozen. A third of animate's 3-minute idle watchdog, so a slow
# phase reads as alive, not stalled.
PROGRESS_HEARTBEAT_INTERVAL_S = 60.0


def _monotonic() -> float:
    # Indirection for time.monotonic so tests can pin the heartbeat clock (#611).
    return time.monotonic()


class HeartbeatClock:
    """Overdue-gated heartbeat ticks for the streamed generate/step/animation runs
    (#611). One clock per generator; `due()` reports whether
    PROGRESS_HEARTBEAT_INTERVAL_S has passed since the last emitted line (progress or
    heartbeat alike), stamping the new time when it has. Callers yield their own tick
    shape when it returns true, so each stream keeps its own message contract."""
    def __init__(self) -> None:
        self.last_emit = _monotonic()

    def stamp(self) -> None:
        """Mark a non-heartbeat line emitted: restart the window from now, so a
        progress line is itself proof of life for the client's watchdog."""
        self.last_emit = _monotonic()

    def due(self) -> bool:
        now = _monotonic()
        if now - self.last_emit >= PROGRESS_HEARTBEAT_INTERVAL_S:
            self.last_emit = now
            return True
        return False


def generate_world(seed: int, **options) -> World:
    """Generate a world, taking `generate_world_progress`'s options (see its docstring for
    what each one means) and returning the finished World without the progress reports."""
    world = None
    for message in generate_world_progress(seed, **options):
        if message[0] == "done":
            world = message[1]
    return world


def _least_land_support_axis(land_xyz: np.ndarray) -> tuple[np.ndarray, float]:
    """For #781, return the pole axis with greatest clearance from both land caps.

    The convex hull of +/- land points is symmetric about the origin. Its closest facet
    gives the smallest possible maximum absolute latitude projection over all pole axes.
    """
    symmetric = np.concatenate((land_xyz, -land_xyz), axis=0)
    try:
        hull = ConvexHull(symmetric)
        equations = hull.equations
        normal_norms = np.linalg.norm(equations[:, :3], axis=1)
        distances = -equations[:, 3] / normal_norms
        closest = int(np.argmin(distances))
        axis = equations[closest, :3] / normal_norms[closest]
    except QhullError:
        # A lower-dimensional land set has a free pole direction perpendicular to its span.
        _, _, right = np.linalg.svd(land_xyz, full_matrices=True)
        axis = right[-1]
    if axis[2] < 0.0:
        axis = -axis
    support = float(np.max(np.abs(land_xyz @ axis)))
    return axis, support


def _fibonacci_sphere_axes(count: int) -> np.ndarray:
    """Deterministic, approximately uniform unit vectors for the #781 fallback search."""
    indices = np.arange(count, dtype=float)
    z = 1.0 - (2.0 * indices + 1.0) / count
    longitude = indices * (np.pi * (3.0 - np.sqrt(5.0)))
    radius = np.sqrt(1.0 - z * z)
    return np.column_stack((radius * np.cos(longitude), radius * np.sin(longitude), z))


def _least_polar_land_axis(land_xyz: np.ndarray, preferred_axis: np.ndarray) -> np.ndarray:
    """For #781's infeasible case, sample axes and minimize land nodes in both polar caps."""
    axes = np.vstack((preferred_axis, _fibonacci_sphere_axes(POLAR_FALLBACK_AXIS_SAMPLES)))

    # For an axis n, land within either cap is land or antipodal land within 10° of n.
    cap_chord = 2.0 * np.sin(np.deg2rad(POLAR_LAND_CLEARANCE_DEG) / 2.0)
    land_tree = SpatialIndex(np.concatenate((land_xyz, -land_xyz), axis=0))
    cap_counts = land_tree.query_ball_point(axes, r=cap_chord, return_length=True)
    best = np.flatnonzero(cap_counts == np.min(cap_counts))
    return axes[best[int(np.argmax(axes[best, 2]))]]


def _rotate_world_to_clear_poles(world: World) -> None:
    """Rigidly orient generated land to minimize land within 10-degree polar caps."""
    land_chunks = []
    for plate in world.plates:
        points, elevation = plate.all_points_and_elevation()
        land = elevation > world.sea_level_m
        if np.any(land):
            land_chunks.append(points[land])
    if not land_chunks:
        return

    land_xyz = np.concatenate(land_chunks, axis=0)
    clearance_limit = float(np.cos(np.deg2rad(POLAR_LAND_CLEARANCE_DEG)))
    if float(np.max(np.abs(land_xyz[:, 2]))) <= clearance_limit:
        return

    axis, support = _least_land_support_axis(land_xyz)
    if support > clearance_limit + 1e-12:
        axis = _least_polar_land_axis(land_xyz, axis)

    rotation = geometry.rotation_between(axis, np.array([0.0, 0.0, 1.0]))
    for plate in world.plates:
        plate.rotate(rotation)
        plate.set_omega(rotation @ plate.omega)
    for center in world.mantle_centers:
        center.position = rotation @ center.position
    for front in getattr(world, "contact_fronts", ()):
        front.normal = geometry.normalize(rotation @ front.normal)
    world.pinned_omegas = {plate_id: rotation @ omega for plate_id, omega in world.pinned_omegas.items()}


def _apply_generation_slab_setup(
    world: World,
    initial_omegas: dict[int, np.ndarray],
    *,
    slab_f_seed: float,
    age_force_column: bool | None,
    world_knobs: dict[str, object] | None,
    is_premade_or_painted: bool,
    slab_pull_on: bool = False,
    slab_couplings_on: bool = False,
    slab_flow_on: bool = False,
    slab_phase: int = 1,
    slab_options: dict[str, object] | None = None,
) -> None:
    knobs = world_knobs or {}
    if slab_phase == 3:
        for knob, value in STAGE3_ADOPTED_KNOBS.items():
            if knob == "age_force_column" and age_force_column is not None:
                continue
            if slab_options and slab_options.get(knob) is not None:
                continue
            if knob in knobs:
                continue
            setattr(world, knob, value)
    if age_force_column is not None:
        world.age_force_column = bool(age_force_column)
    if slab_options:
        for knob, value in slab_options.items():
            if value is not None:
                setattr(world, knob, value)
    if world_knobs:
        for knob, value in world_knobs.items():
            if knob not in ("slab_pull_enabled", "slab_couplings_enabled", "slab_flow_enabled"):
                setattr(world, knob, value)
    # Keep Stage 2 force/flow flags inactive during seeding so generation candidate screening stays passive (#1277).
    world.slab_pull_enabled = False
    world.slab_couplings_enabled = False
    world.slab_flow_enabled = False
    world.slab_phase = 1
    if slab_f_seed > 0.0:
        slab_seeding.seed_initial_slabs(
            world,
            omegas=initial_omegas,
            age_force_column=bool(world.age_force_column),
            f_seed=slab_f_seed,
            use_warmup=False,
            is_premade_or_painted=is_premade_or_painted,
        )
    world.slab_pull_enabled = bool(knobs["slab_pull_enabled"]) if "slab_pull_enabled" in knobs else slab_pull_on
    world.slab_couplings_enabled = (
        bool(knobs["slab_couplings_enabled"]) if "slab_couplings_enabled" in knobs else slab_couplings_on
    )
    world.slab_flow_enabled = bool(knobs["slab_flow_enabled"]) if "slab_flow_enabled" in knobs else slab_flow_on
    any_stage2 = world.slab_pull_enabled or world.slab_couplings_enabled or world.slab_flow_enabled
    world.slab_phase = 3 if slab_phase == 3 else (2 if any_stage2 else 1)
    if world.slab_phase == 3 and world.slab_flow_enabled and "mantle_flow_multiplier" not in knobs:
        if len(world.slab_ribbons) > 0 or len(world.slab_inventory) > 0:
            world.mantle_flow_multiplier = 0.0
    slabs.validate_slab_flow_startup(world)


def _validate_generation_planet_options(**values) -> dict[str, object]:
    """Validate and return the non-None RFC 0025 / #1286 generation scalar overrides."""
    overrides = {name: value for name, value in values.items() if value is not None}
    atmo_in = {k: overrides[k] for k in planet.ALL_ATMOSPHERE_FIELDS if k in overrides}
    if atmo_in:
        planet.normalize_atmosphere_update({}, atmo_in)
    for name, value in overrides.items():
        if name == "atmosphere_mode":
            continue
        planet.validate_field(name, value)
    if "moon_count" in overrides:
        overrides["moon_count"] = int(overrides["moon_count"])
    return overrides


def generate_world_progress(
    seed: int,
    num_plates: int | None = None,
    continental_fraction: float | None = None,
    land_fraction: float | None = None,
    num_mantle_centers: int = DEFAULT_MANTLE_CENTERS,
    axial_tilt_deg: float | None = None,
    node_density: float = 1.0,
    initial_soil_maturity: float | None = None,
    climate_density: float = climate.DEFAULT_CLIMATE_DENSITY,
    fluid_density: float = 1.0,
    extra_sites_per_plate: int = lithosphere_plate.EXTRA_SITES_PER_PLATE,
    voronoi_points: int | None = None,
    sketch: worldsketch.SketchMasks | None = None,
    premade_world_id: str | None = None,
    cratons_first: bool | None = None,
    synthetic_relief: bool | None = None,
    keep_land_off_poles: bool = False,
    painted: worldsketch.SketchMasks | None = None,
    painted_cratons: bool = True,
    painted_plates: painted_world.PaintedPlates | None = None,
    slab_memory: bool = SLAB_MEMORY_FOR_NEW_WORLDS,
    slab_f_seed: float = slab_seeding.F_SEED_DEFAULT,
    age_force_column: bool | None = None,
    world_knobs: dict[str, object] | None = None,
    slab_pull_enabled: bool | None = None,
    slab_couplings_enabled: bool | None = None,
    slab_flow_enabled: bool | None = None,
    z_pull_m: float | None = None,
    slab_drag_scale: float | None = None,
    slab_pull_mass_mode: bool | None = None,
    k_suction_scale: float | None = None,
    z_att_m: float | None = None,
    slab_flow_f0_rad: float | None = None,
    slab_flow_allow_null_control: bool | None = None,
    water_inventory_multiplier: float | None = None,
    solar_multiplier: float | None = None,
    atmosphere_pressure_bar: float | None = None,
    greenhouse_optical_depth: float | None = None,
    atmosphere_mode: str | None = None,
    co2_ppm: float | None = None,
    background_pressure_bar: float | None = None,
    ground_albedo_short: float | None = None,
    ground_albedo_long: float | None = None,
    vegetation_albedo_short: float | None = None,
    vegetation_albedo_long: float | None = None,
    ocean_albedo_short: float | None = None,
    ocean_albedo_long: float | None = None,
    snow_albedo_short: float | None = None,
    snow_albedo_long: float | None = None,
    ice_albedo_short: float | None = None,
    ice_albedo_long: float | None = None,
    star_temperature_k: float | None = None,
    obliquity_wobble_deg: float | None = None,
    obliquity_wobble_period_years: float | None = None,
    moon_count: int | None = None,
    moon_size_earth_moons: float | None = None,
    day_length_hours: float | None = None,
    year_length_earth_years: float | None = None,
    eccentricity: float | None = None,
    perihelion_longitude_deg: float | None = None,
    planet_radius_km: float | None = None,
    surface_gravity_m_s2: float | None = None,
    groundwater_share: float | None = None,
    basin_fill: bool | None = None,
    moon_distance_km: float | None = None,
    moon_wobble_coupling: float | None = None,
):
    """Generate a world, yielding `("progress", fraction, phase)` at each of its three
    natural phase boundaries -- plate/site generation, mantle-center fitting, then the
    `finish_generation` bootstrap -- before a final `("done", world)` carrying the finished
    World, same progress/done contract as render_image.stream_animation_mp4. The phase is
    a human-readable label for the run overlay (#629): "Creating cratons" when the
    cratons-first layout is in play, else "Creating continents", then "Starting mantle
    convection" and "Seeding climate and oceans". Between those boundaries, an
    overdue-gated `("heartbeat", fraction)` tick fires wherever a slow sub-phase runs
    with no other output (#611): reaching *into* plate generation for finer progress
    would mean instrumenting lithosphere_plate.generate_plates itself, but the relief,
    soil and finish-bootstrap sub-calls subdivide far enough to keep a multi-minute
    generation reading as alive. `generate_world` just drains
    this to completion and returns the `done` payload. Necessarily coarser-grained than
    step_world_progress's per-plate resolution: unlike a step's shift()/deform() loops,
    nothing here naturally subdivides further without reaching into
    lithosphere_plate.generate_plates itself, so the three phases are treated as
    equal-weight thirds rather than a measured cost split.

    `num_plates` is optional -- see lithosphere_plate.generate_plates for why: the world
    tiles itself into a plausible number of plates rather than requiring the caller to pick
    one. `continental_fraction`/`land_fraction` are the UI's generation sliders -- see
    lithosphere_plate.generate_plates. `axial_tilt_deg` is the UI's third generation slider
    (degrees, defaults to DEFAULT_AXIAL_TILT_DEG = Earth's real tilt) -- doesn't affect plate
    generation at all, only climate.py's insolation, read at render time long after
    generation, which is why it's stored on World rather than consumed once here.
    `node_density` (the UI's "point density" choice) similarly affects only generation
    itself directly, but -- unlike axial_tilt_deg -- is stored on World because every later
    step also needs it (see World.node_density's own comment). `initial_soil_maturity` (the
    UI's "initial soil maturity" slider, 0 to 1, default None -> no seeding) is a one-time
    generation-time seed -- like continental_fraction/land_fraction, not stored on World,
    since nothing later needs to know what it was (see geology.seed_initial_soil).
    `climate_density` (the UI's "climate & biome resolution" choice, see
    climate.CLIMATE_DENSITY_CHOICES) doesn't affect plate generation at all, only how finely
    climate.py's own grid resolves the world's climate every future step/render -- stored on
    World for the same reason node_density is (see World.climate_density's own comment).
    `fluid_density` is retained for older API clients and saves.
    `extra_sites_per_plate` controls how many adjacent Voronoi cells each plate fuses at
    generation (see lithosphere_plate.build_plate_tiling) -- higher means lumpier, less
    convex initial plate outlines; 0 is the old one-cell-per-plate tiling. `voronoi_points`
    (the UI's "Voronoi points" Advanced-settings slider) is the total seed-point count and,
    when given, overrides `extra_sites_per_plate` -- see lithosphere_plate.generate_plates.
    `sketch` (an
    outline sketch, the "Premade worlds" tab's maps, see worldsketch.py) replaces noise-driven land/sea and
    random plate-site placement with a drawn/loaded coastline -- see
    lithosphere_plate.generate_plates's own `sketch` param for what it changes; `None` (every
    caller before this parameter existed) is unaffected. `premade_world_id` (`"earth"`,
    `"pangaea"`, or `"got"` -- the "Premade worlds" tab; see lithosphere_plate.generate_plates's
    own param of the same name for what it changes there, real-geography relief regions for
    every one of the three) additionally swaps the random mantle convection centers below for
    ones fit to reproduce known (or, for Pangaea, directionally-approximated) real plate
    motion, for `"earth"`/`"pangaea"` specifically -- see real_plates.py's
    `fit_mantle_centers`. `"got"` has no real-world motion to fit to and keeps the ordinary
    random centers. `cratons_first` lays a random world out cratons first (RFC 0009; see
    lithosphere_plate.generate_plates), defaulting to continent_layout.CRATONS_FIRST_DEFAULT.
    `synthetic_relief` (default `synthetic_relief.SYNTHETIC_RELIEF_DEFAULT`) replaces that
    layout's continental relief with relief from a synthetic tectonic history (#218, see
    synthetic_relief.py); it applies only when the cratons-first layout does.
    `keep_land_off_poles` rigidly reorients random worlds to clear 10-degree polar caps when
    possible, otherwise choosing an approximate orientation with the fewest land nodes in
    those caps. Sketches and premade worlds ignore it.

    `painted` (the "Human-made" tab's painted map, #1161, see painted_world.py) makes every
    node land exactly where the painting is: plates are laid over the painted continents and
    the coastline is pinned again after the relief passes. It overrides `sketch`,
    `premade_world_id`, `land_fraction`, `continental_fraction`, `voronoi_points`,
    `synthetic_relief` and `keep_land_off_poles`. `painted_cratons=False` leaves its
    continents without starting cratons. `painted_plates` are the plates drawn over it
    (`painted_world.drawn_partition`): they replace the random partition, each one's crust
    type decides its shelf, and the mantle is fitted to their requested motions
    (`painted_world.fit_plate_motions`).

    A generated world turns on the groundwater bypass (`groundwater_share`, default
    `groundwater.GROUNDWATER_SHARE_DEFAULT`) and lake sediment capture, which loaded saves keep
    off (#1285). The bypass is switched on after generation finishes, so the basin fill and the
    river bootstrap see the full runoff. `basin_fill` (None = on) fills overflowing closed basins at the end of
    generation, only on cratons-first worlds with synthetic relief (`basin_fill.py`)."""
    clock = HeartbeatClock()
    share = GROUNDWATER_SHARE_DEFAULT if groundwater_share is None else float(groundwater_share)
    if not 0.0 <= share <= 1.0:
        raise ValueError(f"groundwater_share must be in [0, 1] (got {share})")
    planet_overrides = _validate_generation_planet_options(
        planet_radius_km=planet_radius_km,
        surface_gravity_m_s2=surface_gravity_m_s2,
        atmosphere_pressure_bar=atmosphere_pressure_bar,
        greenhouse_optical_depth=greenhouse_optical_depth,
        atmosphere_mode=atmosphere_mode,
        co2_ppm=co2_ppm,
        background_pressure_bar=background_pressure_bar,
        ground_albedo_short=ground_albedo_short,
        ground_albedo_long=ground_albedo_long,
        vegetation_albedo_short=vegetation_albedo_short,
        vegetation_albedo_long=vegetation_albedo_long,
        ocean_albedo_short=ocean_albedo_short,
        ocean_albedo_long=ocean_albedo_long,
        snow_albedo_short=snow_albedo_short,
        snow_albedo_long=snow_albedo_long,
        ice_albedo_short=ice_albedo_short,
        ice_albedo_long=ice_albedo_long,
        water_inventory_multiplier=water_inventory_multiplier,
        solar_multiplier=solar_multiplier,
        star_temperature_k=star_temperature_k,
        obliquity_wobble_deg=obliquity_wobble_deg,
        obliquity_wobble_period_years=obliquity_wobble_period_years,
        moon_count=moon_count,
        moon_size_earth_moons=moon_size_earth_moons,
        moon_distance_km=moon_distance_km,
        moon_wobble_coupling=moon_wobble_coupling,
        day_length_hours=day_length_hours,
        year_length_earth_years=year_length_earth_years,
        eccentricity=eccentricity,
        perihelion_longitude_deg=perihelion_longitude_deg,
    )
    if cratons_first is None:
        cratons_first = lithosphere_plate.continent_layout.CRATONS_FIRST_DEFAULT
    if synthetic_relief is None:
        synthetic_relief = synthetic_relief_mod.SYNTHETIC_RELIEF_DEFAULT
    planet_radius_m = planet.radius_m_from_km(
        planet_overrides.get("planet_radius_km", planet.EARTH_RADIUS_KM)
    )
    surface_gravity_m_s2 = float(
        planet_overrides.get("surface_gravity_m_s2", planet.EARTH_GRAVITY_M_S2)
    )
    # The pass reads the layout, so build it here once and hand it to plate generation.
    painted_setup = None
    if painted is not None:
        sketch = None
        premade_world_id = None
        painted_setup = lithosphere_plate.painted_layout(
            seed, painted, num_plates, node_density, painted_plates,
            planet_radius_km=planet_radius_m / 1000.0,
        )
    layout_setup = None
    if synthetic_relief and lithosphere_plate.uses_cratons_first_layout(cratons_first, sketch, premade_world_id, painted):
        layout_setup = lithosphere_plate.cratons_first_layout(
            seed, num_plates, continental_fraction, land_fraction, node_density,
            planet_radius_km=planet_radius_m / 1000.0,
        )
    plates = generate_plates(
        seed,
        num_plates,
        continental_fraction,
        land_fraction,
        node_density,
        extra_sites_per_plate=extra_sites_per_plate,
        voronoi_points=voronoi_points,
        sketch=sketch,
        premade_world_id=premade_world_id,
        cratons_first=cratons_first,
        cratons_first_setup=painted_setup if painted is not None else layout_setup,
        painted=painted,
        planet_radius_m=planet_radius_m,
        surface_gravity_m_s2=surface_gravity_m_s2,
    )
    if lithosphere_plate.uses_cratons_first_layout(cratons_first, sketch, premade_world_id, painted):
        yield ("progress", 1 / 3, "Creating cratons")
    else:
        yield ("progress", 1 / 3, "Creating continents")

    rng = np.random.default_rng(seed)
    if premade_world_id in ("earth", "pangaea"):
        # Local import, same reasoning as generate_plates' own (avoid paying for
        # real_plates.py's data-file parsing on every other generation path). "got" has no
        # real-world motion to fit to, so it keeps the ordinary random centers below.
        from . import real_plates

        if premade_world_id == "earth":
            real_plate_list = real_plates.load_major_plates()
            candidates = real_plates.load_ridge_trench_candidates()
        else:
            real_plate_list = real_plates.pangaea_real_plates()
            candidates = real_plates.pangaea_ridge_trench_candidates(sketch, rng)
        mantle_centers = real_plates.fit_mantle_centers(
            real_plate_list, candidates, rng, planet_radius_km=planet_radius_m / 1000.0,
        )
    else:
        mantle_centers = mantle.generate_convection_centers(
            rng, n_centers=num_mantle_centers, planet_radius_km=planet_radius_m / 1000.0,
        )
    if painted_setup is not None and painted_setup.plate_motions:
        mantle_centers = painted_world.fit_plate_motions(
            plates, painted_setup.plate_motions, mantle_centers,
            planet_radius_km=planet_radius_m / 1000.0,
        )
    yield ("progress", 2 / 3, "Starting mantle convection")

    world = World(
        seed=seed,
        plates=plates,
        mantle_centers=mantle_centers,
        next_plate_id=len(plates),
        axial_tilt_deg=axial_tilt_deg if axial_tilt_deg is not None else DEFAULT_AXIAL_TILT_DEG,
        premade_world_id=premade_world_id,
        node_density=node_density,
        climate_density=climate_density,
        fluid_density=fluid_density,
        slab_memory=bool(slab_memory),
        slab_phase=1,
        **planet_overrides,
    )
    # The bypass stays off while generation runs, so the basin fill sizes closed basins against
    # their full catchment runoff (the early, wet climate that carved them); the requested share
    # is switched on once the world is finished and applies from the first step (#1285).
    world.lake_sediment_capture = True
    # Add one seed-stable spherical residual to low continental elevations before terrain
    # diagnostics, rivers, and the baseline stats snapshot are initialized.
    from . import initial_terrain

    if layout_setup is not None:
        # Synthetic history replaces both passes below on continental crust: it draws its own
        # belts (including predicted collisions) and interior relief, backed by Hc (#218).
        synthetic_relief_mod.apply_synthetic_relief(world, layout_setup.layout)
    else:
        initial_terrain.apply_lowland_spherical_relief(world)

        # The cratons-first layout has explicit plate boundaries, so use the coupled solver's
        # read-only first-step rates to seed modest convergent-belt relief. The solve informs
        # terrain only; plate positions and elapsed time remain at generation state.
        if cratons_first:
            initial_terrain.apply_predicted_orogens(world)

    if painted is not None:
        # The relief passes above keep dry land dry, but the relief noise can still leave a
        # painted node on the wrong side of sea level; the painting decides (#1161).
        painted_world.pin_painted_coastline(world, painted)
        if not painted_cratons:
            # Booking a zero starting volume marks the world seeded, so
            # cratons.ensure_initialized leaves its continents without cratons.
            world.craton_ledger["initial_m3"] = 0.0
    # Soil goes on land, so seed it once the relief passes have settled the coastline: the
    # synthetic pass moves it (#218); the others keep every node's land/sea side.
    if initial_soil_maturity is not None:
        geology.seed_initial_soil(world.plates, seed, initial_soil_maturity)
    if keep_land_off_poles and sketch is None and premade_world_id is None and painted is None:
        _rotate_world_to_clear_poles(world)
    contact_fronts.ensure_fronts(world)
    # 3/4: relief and soil behind us, into the finish bootstrap. Arbitrary equal
    # subdivision of the final third, same fiction as the thirds themselves (#611).
    if clock.due():
        yield ("heartbeat", 3 / 4)

    # After the relief passes, once crust types have settled. The solve is read-only: it only
    # says which boundaries are ridges, so plate motion and the world's streams are untouched.
    initial_omegas = torque.solve_plates_quasistatic(world)
    world.initial_rock_ages = initial_rock_ages.assign_initial_rock_ages(world, initial_omegas)
    pull_on = bool(slab_memory) if slab_pull_enabled is None else bool(slab_pull_enabled)
    couplings_on = bool(slab_memory) if slab_couplings_enabled is None else bool(slab_couplings_enabled)
    flow_on = SLAB_FLOW_FOR_NEW_WORLDS if slab_flow_enabled is None else bool(slab_flow_enabled)
    phase = (
        3
        if (SLAB_MEMORY_FOR_NEW_WORLDS and SLAB_FLOW_FOR_NEW_WORLDS and pull_on and couplings_on and flow_on)
        else (2 if (pull_on or couplings_on or flow_on) else 1)
    )
    _apply_generation_slab_setup(
        world,
        initial_omegas,
        slab_f_seed=slab_f_seed,
        age_force_column=age_force_column,
        world_knobs=world_knobs,
        is_premade_or_painted=(premade_world_id is not None or painted is not None),
        slab_pull_on=pull_on,
        slab_couplings_on=couplings_on,
        slab_flow_on=flow_on,
        slab_phase=phase,
        slab_options={
            "z_pull_m": z_pull_m,
            "slab_drag_scale": slab_drag_scale,
            "slab_pull_mass_mode": slab_pull_mass_mode,
            "k_suction_scale": k_suction_scale,
            "z_att_m": z_att_m,
            "slab_flow_f0_rad": slab_flow_f0_rad,
            "slab_flow_allow_null_control": slab_flow_allow_null_control,
        },
    )

    n_continents = sum(1 for p in plates if p.crust_type == "continental")
    for tick in finish_generation(
        world, f"World generated with {len(plates)} plates ({n_continents} continental).",
        initialize_rivers=bool(cratons_first),
        fill_basins=layout_setup is not None and basin_fill is not False,
    ):
        yield tick
    world.groundwater_share = share
    yield ("progress", 1.0, "Seeding climate and oceans")
    yield ("done", world)


def _needs_post_bootstrap_water_rebalance(world: World) -> bool:
    """Whether a non-default bootstrap needs re-solving against the initialized ocean mask.

    Generation's first sea-level solve runs before `hydrology_cache` exists, so its
    connected-ocean mask falls back to the blind below-level mask. `initialize_river_channels`
    then establishes the real connected ocean (dropping sub-threshold enclosed basins).
    Non-default original RFC 0025 controls trigger a re-solve against that mask even without
    bootstrap ice or lakes. Distance and coupling alone keep the Earth path unchanged (#1289).
    """
    return not planet.is_earth_default(world, fields=planet.BOOTSTRAP_DEFAULT_FIELDS)


def finish_generation(world: World, log_message: str, initialize_rivers: bool = False, fill_basins: bool = False):
    """Seed the water budget, optional rivers, and the generation stats baseline. With
    `fill_basins`, closed basins that would overflow are filled once the rivers are seeded and
    the rivers are seeded again over the filled ground (#1285)."""
    clock = HeartbeatClock()
    # Snapshot the ocean water volume from the flat starting sea level. Each step
    # re-solves sea_level_m against this fixed budget (eustasy.py).
    eustasy.initialize_water_budget(world)
    multiplier = float(getattr(world, "water_inventory_multiplier", 1.0))
    if multiplier != 1.0:
        # Generation uses the bounded spill-gap fallback like evolution instead of failing
        # the stream late; a non-default world without the hydrology bootstrap snaps its
        # conserved budget to the nearest representable shoreline immediately. With the
        # bootstrap, the post-hydrology re-solve below reconciles and snaps against the real
        # connected ocean.
        eustasy.set_water_inventory_multiplier(
            world, multiplier, reject_below_trapped=False, strict_gap=False,
        )
        if not initialize_rivers:
            eustasy.snap_generation_water_budget(world)
    if clock.due():
        yield ("heartbeat", 5 / 6)

    if initialize_rivers:
        # Seed first-step routing and river channels as part of generation, not as a later
        # terrain mutation. The short hydrology interval also lets cold high ranges acquire
        # initial ice while leaving most of their relief available for erosion.
        from . import initial_terrain

        initial_terrain.initialize_river_channels(world)
        if fill_basins:
            from . import basin_fill

            report = basin_fill.fill_overflowing_basins(world)
            if report.raised_share_of_land > 0.0:
                initial_terrain.reset_bootstrap_channels(world)
                initial_terrain.initialize_river_channels(world)
            world.log_event(report.summary())
        if _needs_post_bootstrap_water_rebalance(world):
            # Re-solve against the initialized connected ocean (and any bootstrap ice/lakes)
            # with the same conserved budget, then refresh the wet/climate snapshot; Earth
            # defaults keep the pre-RFC path bit-identical.
            from .hydroclimate import climate

            was_current = climate.climate_availability(world) == "available"
            old_cache = world.climate_cache if was_current else None
            eustasy.set_water_inventory_multiplier(
                world, float(world.water_inventory_multiplier),
                reject_below_trapped=False, rebuild_climate=False, strict_gap=False,
            )
            eustasy.snap_generation_water_budget(world)
            if old_cache is not None:
                climate.publish_climate(world, climate.rebuild_climate_cache(world, old_cache))
    if not world.simulate_climate_biomes:
        # The bootstrap solved a climate to route rivers by. A world that does not simulate one
        # keeps none: it would only describe the geometry before the first step (#1295).
        from .hydroclimate import climate

        climate.discard_climate(world)
    if clock.due():
        yield ("heartbeat", 11 / 12)

    # Seed the persistent continental-material tracer before the baseline stats/save state.
    # Later terrain work records transfers through continental_ledger's public API.
    from . import continental_ledger

    continental_ledger.ensure_initialized(world)
    # Seed the starting continents' deep interiors as pre-existing cratons (cratons.py).
    cratons.ensure_initialized(world)
    contact_fronts.ensure_fronts(world)
    world.log_event(log_message)
    world.record_stats()  # the elapsed_years=0 baseline entry -- see World.stats_history


def _clamp_column_caps(world: World) -> None:
    """`lithosphere.clamp_column_caps` on every plate, booking what it adds or removes under the
    "column_cap_clamp" phase of `World.phase_budget` -- nonzero there means some writer
    upstream left a column outside its caps this step."""
    spacing_rad = line_spacing_rad(world.node_density)
    for plate in world.plates:
        before = phase_budget.snapshot(plate, spacing_rad) if world.debug_diagnostics else None
        if lithosphere.clamp_column_caps(plate) and before is not None:
            phase_budget.record_snapshots(world, plate, "column_cap_clamp", before, phase_budget.snapshot(plate, spacing_rad))


def step_world(world: World, years: float, *, motion_diagnostics: list[dict] | None = None) -> None:
    """Advance the world by `years` -- thin wrapper draining step_world_progress to
    completion for callers that don't need its per-plate progress (every caller but main.py's
    streaming /world/step endpoint). See step_world_progress for what actually runs; this
    function's own former docstring, describing that same behavior, now lives there."""
    for _ in step_world_progress(world, years, motion_diagnostics=motion_diagnostics):
        pass


def step_world_progress(world: World, years: float, *, motion_diagnostics: list[dict] | None = None):  # noqa: C901
    """Generator form of step_world, advancing the world by `years` exactly as it did before
    this function existed, but yielding `("progress", fraction, phase)` tuples --
    fraction-complete (0 to 1) plus a human-readable label for the run overlay (#629) --
    after each per-plate `shift()`/`deform()` call and at each phase boundary of the
    tail, plus overdue-gated `("heartbeat", fraction)` ticks wherever a slow tail
    sub-phase runs with no other output (#611) -- same fraction the progress line would
    carry, no progress implied. main.py's /world/step endpoint streams these directly
    to the client as NDJSON progress lines (see render_image.stream_animation_mp4
    for the same streaming-generator shape elsewhere in this codebase). Consumers that
    only drain (step_world, the replay log, _drain_progress) ignore all three shapes
    alike. The two per-plate
    passes are treated as `2 * len(world.plates)` equal-weight units (plus one more for
    everything after them -- topology changes, climate/erosion/volcanism, sea level -- which
    has no comparable natural subdivision), not a measured cost split, but plate movement
    dominates a step's runtime on any world large enough for progress to matter, so this
    still tracks real, if coarse, completion. Boundary labels reuse the current fraction
    (no units are consumed by naming the next phase), so fractions stay non-decreasing.

    Plate movement (skippable via World.simulate_plate_movement) is a coupled solve and
    batch rotation through `torque.shift_plates_quasistatic`, then
    `deform(world, other_plates, years, D)` for every plate in a freshly randomized order
    each turn (Mohr-Coulomb yield/isostasy -- see quad_tectonics.py).
    Randomizing the processing order each turn is what keeps two neighbors from both claiming
    the same contested/unclaimed space in the same turn.

    Then topology changes: fully-subducted plates disappear, colliding continental plates
    merge, and plates whose flow field no longer fits one rigid rotation well can split; any
    resulting events are logged to world.events for the UI's console (see merge_split.py).

    Erosion and hydrology use the annual seasonal-climate fields (see erosion.py).
    Each step also rolls each active volcano's own eruption chance (see volcanism.py). Right after that, grows/relaxes
    soil and coal/oil-gas deposits from this same step's erosion/flow-routing results (see
    geology.py). Isostasy (lithosphere_plate.py/lithosphere.py) supersedes what a separate
    bathymetry-relaxation pass used to do for submerged continental crust.

    Both plate movement and climate/biomes are individually skippable, live, via
    World.simulate_plate_movement/World.simulate_climate_biomes (see their own docstrings and
    main.py's /world/controls) -- elapsed_years always advances regardless of either flag.
    """
    # Load the seasonal solver and validate its native exports before advancing
    # counters or moving any plates. The solver is otherwise imported lazily (#1354).
    if world.simulate_climate_biomes:
        from .hydroclimate import coupled_climate  # noqa: F401

    merge_split.check_split_settings(world)  # before anything moves, so a bad setting leaves the world untouched
    trace.check_cancelled()
    if int(getattr(world, "steps_taken", 0)) == 0:
        slabs.validate_slab_flow_startup(world)
    try:
        world.steps_taken += 1
        if not world.simulate_climate_biomes:
            # No climate is solved this step, and the plates may move: what the world holds describes
            # the geometry before it, so it goes now rather than lingering to be shown (#1295).
            from .hydroclimate import climate

            climate.discard_climate(world)
        # The render path's cached node-cloud k-d tree (see World.node_kdtree_cache) and its
        # positions-only sibling shared with climate.py (World.node_position_tree_cache) are both
        # a pure function of node positions, which shift()/deform()/topology changes below are
        # about to move -- drop both now so the first render after this step rebuilds
        # node_kdtree_cache fresh (reusing node_position_tree_cache's tree if climate.py already
        # rebuilt that one this step -- see its own docstring). (land_kdtree_cache is reset
        # separately, inside the simulate_climate_biomes block, since only that path reads it.)
        world.node_kdtree_cache = None
        world.node_position_tree_cache = None
        world.node_healpix_index_cache = None
        world.node_kdtree_relief_cache = None
        world.node_hillshade_cache = None
        # +1 for everything from here after the plate-movement phase (topology changes,
        # climate/erosion/volcanism, sea level) -- see this generator's own docstring for why
        # that's a single unit rather than further subdivided.
        total_units = (2 * len(world.plates) if world.simulate_plate_movement else 0) + 1
        done_units = 0
        clock = HeartbeatClock()
        # Cratons (cratons.py): every phase that can thin or remove crust is bracketed by a
        # PhaseAudit that books any cratonic volume it lost to that phase's mechanism.
        cratons.ensure_initialized(world)
        craton_ledger_before = dict(world.craton_ledger)
        craton_live_before = cratons.live_volume_m3(world)
        if world.simulate_plate_movement:
            # RFC 0012 G2: assemble all plate torques and drag from one frozen pre-step snapshot,
            # solve the coupled system, then apply every rotation. The per-plate progress units
            # remain the same even though the solve/rotation batch is simultaneous.
            slabs.begin_slab_step_caches(world)
            motion_result = {}
            distances = torque.shift_plates_quasistatic(
                world,
                years,
                diagnostics=motion_result if motion_diagnostics is not None else None,
            )
            if motion_diagnostics is not None:
                motion_diagnostics.append({"step": world.steps_taken, "elapsed_years": world.elapsed_years, **motion_result})
            for _plate in world.plates:
                done_units += 1
                yield ("progress", done_units / total_units, "Moving plates")
            # Collision polarity prepass (issue #318): every plate has moved and none has deformed,
            # so record subduction evidence and freeze each continental front's lower/upper plate
            # now, independent of the deform order below. Rotation invalidated the motion-phase
            # node trees; this prepass repopulates the cache for the following deformation pass.
            collision_polarity.observe_contacts(world, years, retreat_distances=distances)
            # Fail before any plate deforms, not at the first polarized front mid-pass.
            crust_transfer.partition(world)
            world.suture_root_capacity = {}
            order = list(world.plates)
            # Deterministic per (seed, elapsed_years) so a replayed session still deforms plates
            # in the same order -- not the same order every turn, which is the whole point (see
            # docstring above), but reproducible given the same seed and step history.
            np.random.default_rng((world.seed, round(world.elapsed_years))).shuffle(order)
            # deform() books its own rifting, consumption and delamination at each site. A column
            # some writer left thinner than its craton is clipped to audit_clipped, not to a
            # guessed mechanism (#340); any cratonic volume still vanishing lands in unattributed.
            audit = cratons.PhaseAudit(world)
            # One span around the whole pass, not one per deform(): a per-plate span would finish (and
            # credit its share of the overlay's bar) after the first plate (#801).
            with trace.span("Reshaping plates", trace.PLATES, user=True):
                for plate in order:
                    trace.check_cancelled()
                    others = [p for p in world.plates if p.plate_id != plate.plate_id]
                    plate.deform(world, others, years, distances.get(plate.plate_id, 0.0))
                    done_units += 1
                    yield ("progress", done_units / total_units, "Reshaping plates")
            collision_polarity.finish_deform_pass(world, years)
            world.suture_root_capacity = None
            audit.settle("audit_clipped_m3")
            # Buoyant-crust tracers (RFC 0007, issue #581): the deform pass instruments
            # thinning, melt-through, docking and conversion directly; the audit holds
            # anything they missed (ceiling-overflow moves, crust-type changes) to the
            # column bounds, booking corrections to `clipped_m3`.
            terranes.audit_world(world, "tectonic")
            # Intraplate faults: age/spawn/retire and apply their own relief, on top of (never
            # replacing) deform()'s boundary classification -- see faults.py. Before topology
            # changes so a fresh fault's relief is in place when merge/split geometry is judged.
            audit = cratons.PhaseAudit(world)
            faults.update_faults(world, years)
            audit.settle("collision_reworked_m3")
            # Lateral magma export (magma_transport.py) just banked this step's own share of
            # exported convergent-boundary melt into world.pending_magma_parcels above (inside
            # deform()) -- bank the elapsed time alongside it so the eventual transport-pass firing
            # below can rate-cap its deposit against the *banked* interval, not just its own step.
            world.magma_transport_banked_years += years
        world.elapsed_years += years
        # Persist this step's interval before climate/erosion runs so the wobble window is
        # [elapsed - last_step, elapsed] for both stepping and later renders (RFC 0025 §5).
        world.last_step_years = float(years)
        if world.simulate_plate_movement:
            # Topology: merges and splits conserve craton volume by remap; a plate or
            # stranded fragment removed outright takes its craton with it (failed rifts book their
            # own thinning, see merge_split.maybe_split_plate).
            yield ("progress", done_units / total_units, "Merging and splitting plates")
            audit = cratons.PhaseAudit(world)
            frames_before = collision_polarity.begin_topology(world)
            buoyant_live_before = terranes.world_live_volumes_m3(world)
            try:
                for message in merge_split.apply_topology_changes(world, years):
                    world.log_event(message)
            finally:
                # Hand collision evidence and front records to the plates now carrying them.
                collision_polarity.end_topology(world, frames_before)
            audit.settle("unattributed_m3", "topology_removed_m3")
            # Merge remaps conserve tracers, but a plate removed outright takes its
            # live buoyant crust with it: book the vanished volumes to the dedicated
            # in-balance `topology_removed_m3` sink (the continental ledger's
            # `topology_removed_m3` precedent), so the books close without touching
            # `unattributed_m3` (RFC 0007, #581).
            buoyant_ledger = terranes.ensure_ledger(world)
            buoyant_live_after = terranes.world_live_volumes_m3(world)
            for source, before in buoyant_live_before.items():
                lost = before - buoyant_live_after.get(source, 0.0)
                if lost > 0.0:
                    terranes.record(buoyant_ledger, source, "topology_removed_m3", lost)
            # Re-home faults onto surviving plates after any merge/split, drop subducted ones.
            faults.reconcile_faults(world)
            # Stamp/clear the `overlap_onset_years` field and advance World.overlap_progress
            # against this step's final geometry (see merge_split.update_overlap_tracking /
            # docs/debugging/map-views.md).
            merge_split.update_overlap_tracking(world, years)
            # Whole-sphere coverage maintenance, every step: grow adjacent plates into, or spawn
            # new crust over, any region no plate covers (see gaps.py) -- e.g. ocean floor a
            # fully-subducted plate vacated, or seams boundary advance leaves between plates.
            if world.debug_diagnostics:
                spacing_rad = line_spacing_rad(world.node_density)
                before_gap_fill = {p.plate_id: phase_budget.snapshot(p, spacing_rad) for p in world.plates}
            yield ("progress", done_units / total_units, "Filling seafloor gaps")
            for message in gaps.fill_gaps_by_growing_neighbours(world, years=years):
                world.log_event(message)
            if world.debug_diagnostics:
                for plate in world.plates:
                    after = phase_budget.snapshot(plate, spacing_rad)
                    before = before_gap_fill.get(plate.plate_id)
                    if before is None:
                        empty = np.array([])
                        before = phase_budget.Snapshot(
                            empty,
                            empty,
                            np.array([], dtype=after.codes.dtype),
                            empty,
                            empty,
                            np.empty((0, after.node_ids.shape[1]), dtype=after.node_ids.dtype),
                            np.array([], dtype=bool),
                        )
                    phase_budget.record_snapshots(world, plate, "gap_fill", before, after)
            # Gap-age diagnostic (see docs/debugging/map-views.md's overlapAge section): reconciles
            # world.gap_tracks against this step's uncovered-lattice clusters -- the same
            # whole-sphere sweep as fill_gaps_by_growing_neighbours, kept on an interval since
            # nothing in the physics reads it -- see gaps.reconcile_gap_tracks.
            if world.steps_taken % gaps.GAP_FILL_INTERVAL_STEPS == 0:
                gaps.reconcile_gap_tracks(world)
            # Lateral magma transport (GitHub issue #205, magma_transport.py): another whole-sphere
            # pass, so gated the same way and (deliberately) placed after topology has fully
            # settled for this step -- same reasoning as gaps.py's own placement here, since this
            # pass writes into destination lines by (plate_id, line_index) and running it earlier
            # could target a line that subducts, splits, or merges away in this same step.
            if world.steps_taken % magma_transport.MAGMA_TRANSPORT_INTERVAL_STEPS == 0:
                yield ("progress", done_units / total_units, "Moving magma")
                for message in magma_transport.run_magma_transport(world, world.magma_transport_banked_years / 1_000_000.0):
                    world.log_event(message)
                world.magma_transport_banked_years = 0.0
            # Mantle plumes (RFC 0007, plumes.py): a whole-sphere pass after topology has
            # settled for this step, same reasoning as magma_transport above. Interval
            # overlap makes any step length exact; multiplier 0 is a strict no-op.
            yield ("progress", done_units / total_units, "Raising mantle plumes")
            plumes.apply(world, years)
            # Topology behind us; climate/erosion ahead. The tail has no per-plate loop,
            # so an overdue tick here is the only sign of life a slow step sends (#611).
            if clock.due():
                yield ("heartbeat", done_units / total_units)

        erosion_result = None
        if world.simulate_climate_biomes:
            # Gathered once here since node positions are fixed for the rest of this step --
            # nothing between here and the next step's shift() moves a node or changes line
            # topology (only elevation and other per-node fields still change, which each of
            # climate.py/erosion.py/hydrology.py still reads fresh off world.plates itself) --
            # see plates.gather_node_positions's own docstring for why this was worth factoring
            # out. Skipped entirely, alongside erosion below, when simulate_climate_biomes is off.
            yield ("progress", done_units / total_units, "Resolving glaciers")
            node_cloud = gather_node_positions(world.plates)
            # Same "fixed for the rest of this step" reasoning as node_cloud above applies to
            # land_kdtree_cache -- reset here, then lazily rebuilt on whichever future caller
            # this step reads it first.
            world.land_kdtree_cache = None
            # GitHub issue #216 item 11: erosion books net geomorphic removal/deposition (plus
            # isostatic rebound) straight into Hc, per plate, with no node-count change -- snapshot
            # each plate around the one whole-world call rather than threading instrumentation
            # into erosion.py itself.
            if world.debug_diagnostics:
                spacing_rad = line_spacing_rad(world.node_density)
                before_erosion = {p.plate_id: phase_budget.snapshot(p, spacing_rad) for p in world.plates}
            audit = cratons.PhaseAudit(world)
            erosion_result = erosion.apply_erosion(world, years, node_cloud=node_cloud)
            audit.settle("eroded_m3")
            # Erosion thins columns without touching tracers: the audit holds them to
            # the new bounds, booking erosion's share as "eroded" (RFC 0007, #581).
            terranes.audit_world(world, "eroded")
            if world.debug_diagnostics:
                for plate in world.plates:
                    before = before_erosion.get(plate.plate_id)
                    if before is None:
                        continue
                    phase_budget.record_snapshots(world, plate, "erosion", before, phase_budget.snapshot(plate, spacing_rad))
            world.erosion_cache = erosion_result
            # Issue #275 phase 5: ice that came off this step unloads the crust beneath it, which
            # can trigger ruptures on nearby faults and scars (see faults.trigger_unloading_earthquakes).
            if erosion_result is not None:
                faults.trigger_unloading_earthquakes(world, erosion_result.points, erosion_result.ice_load_change_pa, years)
            # Erosion (the slowest tail call on a big world) behind us; volcanism and
            # resource formation ahead -- same overdue tick, same reason as above (#611).
            if clock.due():
                yield ("heartbeat", done_units / total_units)
        if world.simulate_plate_movement:
            yield ("progress", done_units / total_units, "Raising volcanoes")
            volcanism.apply_volcanic_activity(world, years)
        if erosion_result is not None:
            yield ("progress", done_units / total_units, "Forming natural resources")
            geology.apply_resource_formation(world, years, erosion_result)
            # Reconcile the stranded-basin tracker against this step's freshly-rebuilt depression
            # hierarchy (world.hydrology_cache, just set by erosion) -- only on a step that
            # actually recomputed hydrology, so persistence timers count simulated hydrology steps.
            stranded_basin_tracking.reconcile_world_tracks(world)
        # Volcanism and geology behind us; caps, craton clocks and sea level ahead (#611).
        if clock.due():
            yield ("heartbeat", done_units / total_units)

        # Every Hc/Hm writer has run for this step: hold each column to its caps (issue #256), so
        # the hard invariant holds even where a writer misses one. Sea level below then sees the
        # clamped hypsometry. Its audit also catches every unaudited writer since the erosion
        # phase, so what it clips is audit_clipped, not delamination (#340).
        yield ("progress", done_units / total_units, "Balancing sea level")
        audit = cratons.PhaseAudit(world)
        _clamp_column_caps(world)
        audit.settle("audit_clipped_m3")
        # Column caps are the last Hc writer of the step: hold tracers to the final
        # columns (RFC 0007, issue #581).
        terranes.audit_world(world, "capped")
        # Advance the craton formation clocks against this step's final columns, then report any
        # mechanism that destroyed a noticeable share of the cratons this step.
        cratons.update(world, years)
        cratons.log_destruction(world, craton_ledger_before, craton_live_before)
        # Last slow block behind us; only sea level, stats and the final progress tick
        # ahead. Same overdue tick (#611).
        if clock.due():
            yield ("heartbeat", done_units / total_units)

        # Eustatic sea level: re-solve world.sea_level_m against this step's final hypsometry,
        # holding the conserved ocean water volume fixed (see eustasy.py). Unconditional -- both
        # tectonics and erosion reshape the basins, and even a movement-and-climate-off step
        # should keep sea level self-consistent if a control just changed the water budget.
        # Only ordinary world evolution enables Branch B partial filling (#1321); generation
        # snapping and live edits keep the strict single-level shoreline contract.
        eustasy.update_sea_level(world, partial_fill=True)

        world.record_stats()
        done_units += 1
        yield ("progress", done_units / total_units, "Balancing sea level")
    finally:
        slabs.clear_slab_step_caches(world)
