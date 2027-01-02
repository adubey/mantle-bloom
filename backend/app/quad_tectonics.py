"""Per-step tectonics for `PlateWithSparseQuadPatch` plates (issue #228 Phase 4).

The retired line-backed engine (#251) moved boundaries by editing the two ends of plate-local
latitude rows: end-trim for retreat, end-stretch plus whole-row claims plus a diagonal
corner-notch filler for advance, and a whole-leading-row drop for the "parallel suture" case
end-trim couldn't reach. Every one of those existed because a row can only grow or shrink
along its own axis. A quad surface has no preferred axis, so this module does all of it with
two operations on the cell graph:

- **Retreat** peels the plate's contested boundary in layers: any retreatable cell with a
  wholly exposed side (the 2D analogue of a line end) is deactivated, then the newly exposed
  layer is considered, up to this step's displacement in cells. At a polarized continental
  collision front only the lower plate retreats; its consumed crust is partitioned onto the
  upper plate and its mantle lithosphere subducts (`crust_transfer.py`, issues #319-#320).
  Any other continental suture's
  consumed crust is thrust onto the nearest surviving cells (area-weighted, so volume is
  conserved). Past the receiving
  belts it escapes along strike before any of it may delaminate (issue #290; `orogeny.py`).
  A continental plate's convergent shortening is carried into its interior by the shortening
  cascade (`shortening.py`, issue #314), which keeps every column under the caps; on an
  oceanic plate, the melt of the band's shortening past the Hc ceiling is placed the same way
  as suture crust (`_place_ceiling_overflow`). An oceanic plate also carves out contested
  patches the peel can't reach from its edge (`_carve_interior`).
- **Advance** activates the empty cell across each exposed side of an eligible boundary
  cell, wherever no neighbour already covers it, again in layers. Ordinary new ground is a
  rift opening (`_open_rift`): the share of each new cell's footprint that lines up with the
  plates' separation is covered by stretching the crust within
  `K_NEIGHBOUR_ROWS_FOR_MASS_CONSERVATION` cells behind it, volume-conservingly -- and the
  rest is fresh magmatic oceanic crust.
  Columns stretched through `RIFT_CRITICAL_THICKNESS_M` erupt (breakup / ridge accretion).
  An active continental margin grows juvenile arc crust instead (`ARC_MARGIN_SEED_*`).

Boundary classification and the per-node column physics (convergent/arc/divergent/transform
updates, melting, provenance) live in `lithosphere_plate.boundary_context` and
`deform_columns`. Nothing here needs regularizing: cells never drift off the lattice.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, NamedTuple, Any, Protocol

import numpy as np
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import breadth_first_order, connected_components

from . import volcano_sources
from . import (
    collision_polarity,
    contact_fronts,
    continental_ledger,
    crust_transfer,
    cratons,
    geometry,
    hm_ledger,
    lithosphere,
    orogeny,
    phase_budget,
    rheology,
    rift_damage,
    shortening,
    terrain_noise,
    terranes,
    torque,
)
from .hydroclimate import mobile_cover
from .elevation_lines import (
    COVERAGE_RADIUS_MULT,
    CRUST_TYPE_CONTINENTAL,
    CRUST_TYPE_OCEANIC,
    ELEV_CHANGE_NEW_CRUST,
    ELEV_CHANGE_RIFT,
    ELEV_CHANGE_SUBDUCTION_ARC,
    ELEV_CHANGE_VOLCANO,
    effective_is_continental_from_codes,
    line_spacing_rad,
)
from .lithosphere_plate import (
    ARC_MARGIN_END_SCAN_NODES,
    ARC_MARGIN_SEED_HC_M,
    ARC_MARGIN_SEED_HM_M,
    COLUMN_FIELDS,
    CONTINENTAL_CONTESTED_RETREAT_MIN_RUN,
    EXTEND_THRESHOLD_MULTIPLIER,
    K_NEIGHBOUR_ROWS_FOR_MASS_CONSERVATION,
    MAX_CLAIM_ROWS_PER_STEP,
    MAX_EXTEND_NODES_PER_STEP,
    SUTURE_ACCRETION_MAX_HC_M,
    SUTURE_ACCRETION_SPREAD_NODES,
    _TERRAIN_SEED_TAG,
    _erupt_melted_nodes,
    _ignite_early_rift_volcanoes,
    boundary_context,
    deform_columns,
    growth_seed_thickness,
)
from .plates import _contested_by_any
from .sparse_quad_patch import lattice_points, unpack_cell_keys
from .spatial_index import SpatialIndex
from .surface_fields import CRATON_UNFORMED_YEARS, SURFACE_FIELDS

if TYPE_CHECKING:
    from .sparse_quad_patch import PlateWithSparseQuadPatch


class QuadTectonicsHost(Protocol):
    """Minimum host surface used by quad_tectonics."""

    collision_uplift_reach_multiplier: float
    debug_diagnostics: bool
    elapsed_years: float
    node_density: float
    seed: int
    split_method: str
    def record_removed_points(self, points_xyz: Any, plate_id: int) -> None: ...

# How many layers of cells a boundary may advance in one step (see MAX_CLAIM_ROWS_PER_STEP).
MAX_ADVANCE_LAYERS_PER_STEP = MAX_CLAIM_ROWS_PER_STEP


def _gravity_caps(plate) -> tuple[float, float, float]:
    gravity = float(getattr(plate, "surface_gravity_m_s2", lithosphere.GRAVITY_M_S2))
    return (
        lithosphere.max_crustal_thickness_m(gravity),
        lithosphere.max_mantle_lithosphere_thickness_m(gravity),
        lithosphere.max_elevation_m(gravity),
    )

# Minimum size (cells) of an interior patch of contested oceanic cells for
# `_carve_interior` to remove it. Smaller transient contests are left for when they
# reach the boundary.
INTERIOR_SUBDUCTION_MIN_CELLS = 4

# The eruption rng stream keys `deform_columns` / `_open_rift` use in place of a line index.
# Distinct values keep the column pass's melting draw and each advance layer's draws from
# sharing one (seed, step, plate) stream: the advance uses `_ADVANCE_RNG_INDEX + 2 * layer` for
# new cells and the next value for the stretched cells behind them.
_COLUMN_RNG_INDEX = 0
_ADVANCE_RNG_INDEX = 1

# Gap fill is allowed to bridge the sub-cell sliver between independently rotated quad
# lattices, but not by claiming a cell whose centre happens to be free while most of its
# footprint already belongs to a neighbour. Four samples per axis avoid making that decision
# depend on the centre point that the frontier's ordinary openness test already checks.
_GAP_FILL_SAMPLE_FRACTIONS = np.array([0.125, 0.375, 0.625, 0.875])

# A saturated suture may carry overflow through three additional belts of the same width:
# the broad orogen's own lateral spreading (issue #253).
SUTURE_ACCRETION_MAX_HOPS = 4 * SUTURE_ACCRETION_SPREAD_NODES
# Past the belts, tectonic escape (issue #290): crust squeezed out of a full orogen moves
# along strike, collision-parallel, as Indochina and Anatolia did, not straight inland. It
# reaches this many hops farther, into cells within `SUTURE_ESCAPE_MAX_ANGLE_DEG` of the
# suture's strike as seen from the front.
SUTURE_ESCAPE_EXTRA_HOPS = 4 * SUTURE_ACCRETION_SPREAD_NODES
SUTURE_ESCAPE_MAX_ANGLE_DEG = 45.0
# Only then may part of the donation delaminate, and only from the belts' eligible dense roots
# (`orogeny.delamination_capacity_m`). At most this share of any one donation, which also
# bounds cumulative suture delamination to this share of all donated crust. Calibrated in
# issue #276 against Earth's ~1.1 km^3/yr of orogenic lower-crust delamination (Clift,
# Vannucchi & Morgan 2009), ~0.015% of the continental inventory per Myr: at 0.20, the seeds
# with the most suture churn delaminated ~0.05%/Myr over 500 Myr and the #272 save ~0.3%/Myr;
# 0.10 cuts both by up to ~40% and leaves the quieter seeds' rates (~0.01%/Myr) about where
# they were. See `bin/debug/calibrate_collision_sinks.py`.
SUTURE_ACCRETION_MAX_DELAMINATION_FRACTION = 0.10


def _adjacency_matrix(plate: "PlateWithSparseQuadPatch") -> csr_matrix:
    graph = plate.adjacency()
    n = plate.node_count()
    rows = np.repeat(np.arange(n), np.diff(graph.offsets))
    return csr_matrix((np.ones(len(graph.neighbours), dtype=np.int8), (rows, graph.neighbours)), shape=(n, n))


def hop_distance(
    plate: "PlateWithSparseQuadPatch", mask: np.ndarray, width: int, adjacency: csr_matrix | None = None
) -> np.ndarray:
    """Per cell, edge hops to the nearest `mask` cell, saturating at `width + 1`. `adjacency`
    reuses the plate's cell graph."""
    dist = np.where(mask, 0, width + 1)
    if width <= 0 or not np.any(mask):
        return dist
    if adjacency is None:
        adjacency = _adjacency_matrix(plate)
    reached = np.asarray(mask, dtype=bool).copy()
    frontier = reached.copy()
    for hop in range(1, width + 1):
        frontier = (adjacency @ frontier.astype(np.int8) > 0) & ~reached
        if not np.any(frontier):
            break
        dist[frontier] = hop
        reached |= frontier
    return dist


def components_of_at_least(plate: "PlateWithSparseQuadPatch", mask: np.ndarray, min_size: int) -> np.ndarray:
    """`mask`, with every edge-connected component smaller than `min_size` cleared."""
    mask = np.asarray(mask, dtype=bool)
    if min_size <= 1 or not np.any(mask):
        return mask.copy()
    members = np.flatnonzero(mask)
    sub = _adjacency_matrix(plate)[members][:, members]
    _, labels = connected_components(sub, directed=False)
    sizes = np.bincount(labels)
    out = np.zeros_like(mask)
    out[members[sizes[labels] >= min_size]] = True
    return out


def deform(plate: "PlateWithSparseQuadPatch", world: QuadTectonicsHost, other_plates: list, years: float, max_distance: float) -> None:
    """One step of this plate's boundary tectonics -- see this module's docstring."""
    if plate.node_count() == 0:
        return
    continental_ledger.ensure_initialized(world)
    spacing_rad = line_spacing_rad(world.node_density)
    nominal_area_m2 = lithosphere.node_area_m2(spacing_rad)
    areas = plate.node_areas_m2()
    ctx = boundary_context(
        world,
        plate,
        other_plates,
        years,
        lambda contested: components_of_at_least(plate, contested, CONTINENTAL_CONTESTED_RETREAT_MIN_RUN),
        node_weight=areas / nominal_area_m2,
    )
    # Convergent shortening spreads into continental interiors through the shortening cascade
    # (issue #314).
    accommodate = _shortening_accommodation(plate, world, ctx, areas, spacing_rad)
    fields = {name: plate.collect(name) for name in COLUMN_FIELDS}
    ceiling_overflow = np.zeros(plate.node_count())
    strained: dict[str, np.ndarray] = {}
    columns = deform_columns(
        world,
        plate,
        ctx,
        fields,
        lambda: plate.surface_nodes().local_xyz,
        areas,
        _COLUMN_RNG_INDEX,
        years,
        ceiling_overflow=ceiling_overflow,
        strained=strained,
        accommodate=accommodate,
    )
    columns.update(_column_thermal_state(plate, fields, strained, columns))
    plate.set_fields_on_plate(**columns)
    # Buoyant-crust tracers thin with their strained column and clear where it
    # melted through, booked by mechanism (RFC 0007, issue #581). `strained`
    # carries post-strain pre-magma Hc, so fresh magmatic thickening never
    # un-thins them.
    _apply_buoyant_column_update(
        world,
        plate,
        fields["crustal_thickness_m"],
        strained.get("crustal_thickness_m", columns["crustal_thickness_m"]),
        strained.get("melted", np.zeros(plate.node_count(), dtype=bool)),
        areas,
    )

    _place_ceiling_overflow(plate, world, ceiling_overflow, torque.effective_direction(ctx.inputs))

    max_cells = max(1, round(MAX_EXTEND_NODES_PER_STEP * np.sqrt(world.node_density)))
    before = phase_budget.snapshot(plate, spacing_rad) if world.debug_diagnostics else None
    survivors = _retreat(plate, world, ctx, max_distance, max_cells, years)
    if world.debug_diagnostics:
        after = phase_budget.snapshot(plate, spacing_rad)
        phase_budget.record_snapshots(world, plate, "boundary_retreat", before, after)
        before = after

    if not ctx.suppress_growth:
        # Wide enough to see every plate a MAX_ADVANCE_LAYERS_PER_STEP-deep advance could run
        # into, not just the ones inside the boundary-force reach.
        growth_neighbours = plate.get_neighbours(
            other_plates, threshold_rad=ctx.reach_rad + (MAX_ADVANCE_LAYERS_PER_STEP + 1) * spacing_rad
        )
        _advance(plate, world, ctx, survivors, growth_neighbours, spacing_rad, max_cells, years)
        if world.debug_diagnostics:
            after = phase_budget.snapshot(plate, spacing_rad)
            phase_budget.record_snapshots(world, plate, "boundary_advance", before, after)
            before = after

    # Standing orogens heat up, partially melt, and collapse and flow into their surroundings
    # (issue #290), making room for next step's suture accretion before any of it may
    # delaminate.
    orogeny.evolve_standing_orogens(plate, world, years)
    if world.debug_diagnostics:
        phase_budget.record_snapshots(world, plate, "orogenic_relief", before, phase_budget.snapshot(plate, spacing_rad))


def _shortening_front(
    plate: "PlateWithSparseQuadPatch", convergent: np.ndarray, contested: np.ndarray, host: np.ndarray
) -> np.ndarray:
    """The cells the shortening cascade's rings count out from: the convergent band's contact
    with its neighbour -- cells already overlapped, or on the edge of the plate or of its
    `host` crust. The whole band when no such cell exists."""
    probe = plate._probe_neighbour_indices()
    edge = np.any(np.any(probe < 0, axis=2), axis=1)
    edge |= np.any(np.any((probe >= 0) & ~host[np.maximum(probe, 0)], axis=2), axis=1)
    front = convergent & host & (contested | edge)
    return front if np.any(front) else convergent & host


def _shortening_accommodation(
    plate: "PlateWithSparseQuadPatch", world: QuadTectonicsHost, ctx, areas: np.ndarray, spacing_rad: float
):
    """`deform_columns`' `accommodate` hook: carry the convergent band's demanded strain into
    the plate's continental interior with `shortening.ring_cascade`, book it, and return the
    strain each cell takes up. Shortening routes through the plate's continental cells only;
    its oceanic cells take up their own demand in place, whatever the plate's majority type
    (RFC 0009, #447). None for a plate with no continental crust."""
    codes = plate.collect("crust_type_code")
    host = effective_is_continental_from_codes(codes, plate.crust_type == "continental")
    if not np.any(host):
        return None

    def accommodate(strain: np.ndarray, hc: np.ndarray, hm: np.ndarray) -> np.ndarray:
        demand = shortening.demand_m2(strain, areas, spacing_rad, planet_radius_km=plate.planet_radius_m / 1000.0)
        if not np.any(demand > 0.0):
            return np.zeros(len(areas))
        density = lithosphere.node_crust_density(codes, plate.crust_type)
        _, _, max_z = _gravity_caps(plate)
        relief = np.clip(
            lithosphere.isostatic_elevation(hc, hm, density, max_elevation_m=max_z)
            - torque.CONTINENTAL_REFERENCE_ELEVATION_M, 0.0, None,
        )
        result = shortening.ring_cascade(
            shortening.ShorteningProblem(
                adjacency=_adjacency_matrix(plate),
                areas_m2=areas,
                front=_shortening_front(plate, ctx.convergent, ctx.contested, host),
                demand_m2=demand,
                hc_m=hc,
                hm_m=hm,
                craton_strength=cratons.strength(plate.collect("craton_crust_m")),
                relief_m=relief,
                crust_density=density,
                drive_stress_pa=shortening.drive_stress_pa(ctx.closing_rate, demand),
                spacing_rad=spacing_rad,
                reach_scale=world.collision_uplift_reach_multiplier,
                host=None if np.all(host) else host,
                planet_radius_m=float(getattr(plate, "planet_radius_m", 6371000.0)),
                surface_gravity_m_s2=float(getattr(plate, "surface_gravity_m_s2", 9.81)),
            )
        )
        phase_budget.record_shortening(world, demand, result, hc, hm)
        return result.absorbed_m2 / areas

    return accommodate


def _column_thermal_state(
    plate: "PlateWithSparseQuadPatch", before: dict, strained: dict, after: dict
) -> dict[str, np.ndarray]:
    """The thermal lag and restite after `deform_columns` (issue #290), from `strained`, its
    columns with only this step's tectonic strain applied. Shortening buries the Moho with
    its old temperature and rift thinning exhumes it (`orogeny.bury_moho`: a positive or a
    negative lag); arc and rift magma arrive hot and leave the lag alone. Restite is a share
    of its column, so it thickens and thins with the strain. A column that melted through was
    reset: it starts at steady state, with no restite, as does one that is now oceanic."""
    hc0, hm0 = before["crustal_thickness_m"], before["mantle_lithosphere_thickness_m"]
    hc_strained, hm_strained = strained["crustal_thickness_m"], strained["mantle_lithosphere_thickness_m"]
    lag = orogeny.bury_moho(plate.collect("moho_thermal_lag_c"), hc0, hm0, hc_strained, hm_strained)
    restite = plate.collect("restite_m") * np.divide(hc_strained, hc0, out=np.ones(len(hc0)), where=hc0 > 0.0)
    melted = strained["melted"]
    continental = effective_is_continental_from_codes(after["crust_type_code"], plate.crust_type == "continental")
    restite = np.where(continental & ~melted, np.clip(restite, 0.0, after["crustal_thickness_m"]), 0.0)
    return {"moho_thermal_lag_c": np.where(melted, 0.0, lag), "restite_m": restite}


def _place_ceiling_overflow(
    plate: "PlateWithSparseQuadPatch",
    world: QuadTectonicsHost,
    overflow_hc: np.ndarray,
    convergence_xyz: np.ndarray | None,
) -> None:
    """Melt out the convergent band's shortening past `MAX_CRUSTAL_THICKNESS_M`
    (`deform_columns`' ceiling overflow, thickness per cell) -- issue #290. The overflow is
    the bottom of its column, so it melts at that column's (lagged) Moho temperature:
    `orogeny.melt_fraction` of it, nothing at all from a column still cold after thickening.
    That melt rises and spreads, so each edge-connected run of overflowing cells places it
    through the same staged `_place_suture_crust` a suture front uses, seeded at those cells:
    belts, escape along strike, then the far field. It intrudes hot, so it neither sheds roots
    to make room nor buries anyone's Moho. The refractory residue founders with the root it
    came from (`ceiling_overflow_residue_m3`), and melt with no outlet is dropped
    (`ceiling_overflow_no_outlet_m3`).

    The shortening increment was never in the continental-material tracer, so none of this
    touches the ledger. This replaced the line engine's delamination melt intrusion, which
    intruded a fixed 35% of the overflow into a near-field ring at a capped rate and dropped
    the rest unbooked. Placing all of it instead fills the continents with crust the
    tracer never counted and leaves sutures' real crust nowhere to go."""
    areas = plate.node_areas_m2()
    cap_hc, _, max_z = _gravity_caps(plate)
    overflowing = np.flatnonzero(overflow_hc * areas > 0.0)
    if not len(overflowing):
        return
    hc = plate.collect("crustal_thickness_m")
    hm = plate.collect("mantle_lithosphere_thickness_m")
    codes = plate.collect("crust_type_code")
    continental = effective_is_continental_from_codes(codes, plate.crust_type == "continental")
    melt_fraction = orogeny.melt_fraction(orogeny.moho_temperature_c(hc, hm, plate.collect("moho_thermal_lag_c")))
    adjacency = _adjacency_matrix(plate)
    points = plate.surface_nodes().local_xyz
    convergence_local = (
        geometry.to_local(plate.frame, np.asarray(convergence_xyz, dtype=float)) if convergence_xyz is not None else None
    )

    hc_before = hc.copy()
    changed = np.zeros(len(hc), dtype=bool)
    _, labels = connected_components(adjacency[overflowing][:, overflowing], directed=False)
    for label in np.unique(labels):
        front = overflowing[labels == label]
        volume = float(overflow_hc[front] @ areas[front])
        melt = float((overflow_hc[front] * melt_fraction[front]) @ areas[front])
        orogeny.record(world, "ceiling_overflow_m3", volume)
        orogeny.record(world, "ceiling_overflow_residue_m3", volume - melt)
        if melt <= 0.0:
            continue
        filled, stages = _place_suture_crust(
            hc,
            areas,
            adjacency,
            points,
            front,
            continental == bool(np.mean(continental[front]) >= 0.5),
            melt,
            cap_hc,
            _suture_strike(points, front, convergence_local),
            None,
        )
        changed |= filled
        no_outlet = stages["no_outlet_subducted_m3"]
        orogeny.record(world, "ceiling_overflow_melt_placed_m3", max(melt - no_outlet, 0.0))
        orogeny.record(world, "ceiling_overflow_no_outlet_m3", no_outlet)
    if not np.any(changed):
        return
    density = lithosphere.node_crust_density(codes, plate.crust_type)
    shift = lithosphere.isostatic_elevation(
        hc, hm, density, max_elevation_m=max_z,
    ) - lithosphere.isostatic_elevation(
        hc_before, hm, density, max_elevation_m=max_z,
    )
    plate.set_fields_on_plate(
        crustal_thickness_m=hc,
        elevation=np.clip(plate.collect("elevation") + shift, lithosphere.MIN_ELEVATION_M, max_z),
    )


def _book_shed_roots(
    world: QuadTectonicsHost | None,
    material: np.ndarray,
    craton: np.ndarray,
    restite: np.ndarray,
    areas: np.ndarray,
    hc_before: np.ndarray,
    shed: np.ndarray,
) -> None:
    """In place: delaminated roots (`shed`, thickness per cell) take their columns'
    non-cratonic continental material with them (`_shed_provenance`), and they are restite
    first -- the dense residue at the base of the column. The craton stays (#340). Books
    both."""
    shed_material = _shed_provenance(material, craton, hc_before, shed)
    shed_restite = np.minimum(restite, shed)
    restite -= shed_restite
    if world is not None:
        continental_ledger.record(world, "delaminated_lower_crust_m3", float(shed_material @ areas))
        orogeny.record(world, "restite_delaminated_m3", float(shed_restite @ areas))


def _patch_emplacement_years(
    plateau: np.ndarray, arc: np.ndarray, moment: np.ndarray, areas: np.ndarray, patch: np.ndarray
) -> float:
    """Volume-weighted emplacement time of one consumable patch (years).

    Both the tracer and age-moment sums weight by represented cell area, so the
    age -- and the docking draw keyed on it -- does not drift with the patch's
    latitude or refinement level (RFC 0007, issue #581). The caller skips
    tracer-free patches; the result is undefined for them.
    """
    tracer_vol = (np.asarray(plateau)[patch] + np.asarray(arc)[patch]) * np.asarray(areas)[patch]
    return float(np.sum(np.asarray(moment)[patch] * np.asarray(areas)[patch])) / float(np.sum(tracer_vol))


def _dock_consumable_patches(
    world: QuadTectonicsHost,
    plate: "PlateWithSparseQuadPatch",
    consumable: np.ndarray,
    plateau: np.ndarray,
    arc: np.ndarray,
    moment: np.ndarray,
    hc: np.ndarray,
    areas: np.ndarray,
) -> np.ndarray:
    """Judge each connected consumable patch at the trench; returns the docked mask.

    Consumable cells are removed oceanic-coded cells carrying buoyant crust. Each
    patch gets one deterministic draw from its area-weighted excess and
    volume-weighted age (`terranes.docking_draw`, keyed on the patch's lowest
    cell index and its quantized emplacement time). A docking patch joins the
    terrane donors minus `DOCK_LOWER_CRUST_LOSS` of its buoyant crust -- the loss
    leaves Hc for the trench and books to `subducted_m3`, the kept share is
    counted in `docked_m3` outside the balance -- while a patch that does not
    dock subducts whole, booked to `subducted_m3`. In place on `hc` and the
    tracers; the caller writes them back and routes the docked cells to
    `_accrete_onto_survivors` (RFC 0007, issue #581).
    """
    docked = np.zeros(len(hc), dtype=bool)
    if not np.any(consumable):
        return docked
    rows, columns = _adjacency_matrix(plate).nonzero()
    pairs = np.stack((rows, columns), axis=1)
    ledger = terranes.ensure_ledger(world)
    now_years = world.elapsed_years
    for patch in terranes.group_patches(len(hc), pairs, consumable):
        if float(np.sum((plateau[patch] + arc[patch]) * areas[patch])) <= 0.0:
            continue
        # The draw re-derives its key from live tracers every step: proportional
        # thinning and docking losses preserve the emplacement time, so a patch
        # the step does not fully consume keeps a stable key while its cells do.
        # Encounter memory across steps (re-judging a surviving patch with its
        # original key) is tuning-run scope (#584), not this issue.
        emplaced_years = _patch_emplacement_years(plateau, arc, moment, areas, patch)
        age_myr = (now_years - emplaced_years) / 1_000_000.0
        probability = terranes.docking_probability(
            terranes.patch_excess_m(hc, areas, patch, 0.0), age_myr
        )
        quantized_emplacement_years = float(round(emplaced_years / 1_000_000.0) * 1_000_000.0)
        if terranes.docking_draw(world.seed, plate.plate_id, int(patch.min()), quantized_emplacement_years, probability):
            (kept_plateau, kept_arc, kept_moment), (lost_plateau, lost_arc, _) = terranes.split_docking_loss(
                plateau[patch], arc[patch], moment[patch]
            )
            plateau[patch], arc[patch], moment[patch] = kept_plateau, kept_arc, kept_moment
            hc[patch] -= lost_plateau + lost_arc
            for source, lost_thick, kept_thick in (
                ("plume_head", lost_plateau, kept_plateau),
                ("arc", lost_arc, kept_arc),
            ):
                lost_volume = float(np.dot(lost_thick, areas[patch]))
                if lost_volume > 0.0:
                    terranes.record(ledger, source, "subducted_m3", lost_volume)
                kept_volume = float(np.dot(kept_thick, areas[patch]))
                if kept_volume > 0.0:
                    terranes.record_docked(ledger, source, kept_volume)
            docked[patch] = True
        else:
            for source, thick in (("plume_head", plateau[patch]), ("arc", arc[patch])):
                volume = float(np.dot(thick, areas[patch]))
                if volume > 0.0:
                    terranes.record(ledger, source, "subducted_m3", volume)
    return docked


class RetreatDisposition(NamedTuple):
    """What happens to a cell if it retreats this step, decided once per `_retreat`. In order
    of precedence:

    1. `donor`: a suture donor, its crust conserved -- accreted onto the plate's own survivors,
       relocated as a terrane, or handed to a polarized front's upper plate
       (`_accrete_onto_survivors`). Continental crust behind a continental neighbour or a
       frozen front (`ctx.accrete`), and terranes dragged in behind their own plate's slab
       (`ctx.terrane`, issues #253, #447).
    2. `budgeted`: any other continental cell, a margin under an oceanic neighbour. It
       subducts only as much as this step's arc magmatism creates (#177), whole cells and
       craton attrition alike.
    3. Everything else, ocean floor, subducts freely.

    Both 2 and 3 are booked as deep subduction. Before #447 the plate's majority type chose
    among these for all its continental cells."""

    donor: np.ndarray
    budgeted: np.ndarray


def _retreat_disposition(ctx, continental: np.ndarray) -> RetreatDisposition:
    donor = ctx.accrete | ctx.terrane
    return RetreatDisposition(donor=donor, budgeted=continental & ~donor)


def _retreat(
    plate: "PlateWithSparseQuadPatch",
    world: QuadTectonicsHost,
    ctx,
    max_distance: float,
    max_cells: int,
    years: float = 0.0,
) -> np.ndarray:
    """Peel retreatable boundary cells, layer by layer -- see the module docstring. Returns the
    survivor mask over the pre-retreat node order. `years` sets how much craton a trench
    wears away and how much of the receiving belts' dense roots may delaminate (none at 0)."""
    n = plate.node_count()
    survivors = np.ones(n, dtype=bool)
    if n <= 1:
        return survivors
    probes = plate._probe_neighbour_indices()
    has_probe = probes >= 0
    safe_probes = np.where(has_probe, probes, 0)
    budget_hc = ctx.oceanic_override_retreat_budget_hc
    codes = plate.collect("crust_type_code")
    continental = effective_is_continental_from_codes(codes, plate.crust_type == "continental")
    fate = _retreat_disposition(ctx, continental)
    # Boundary retreat never consumes a craton cell whole (cratons.retreat_allowed, #340). At a
    # collision front it jams; at a trench its exposed edge wears back by subduction erosion
    # first, and the cell retreats once no craton is left.
    if years > 0.0 and np.any(ctx.shrinkable & (plate.collect("craton_crust_m") > 0.0)):
        trench = ctx.shrinkable & ~fate.donor & np.any(np.all(~has_probe, axis=2), axis=1)
        # A continental margin under an oceanic neighbour subducts only as much as this
        # step's arc magmatism creates (#177), and attrition is part of that.
        node_area = lithosphere.node_area_m2(ctx.spacing_rad)
        worn = cratons.attrite(world, plate, trench, years, max(float(budget_hc[0]), 0.0) * node_area)
        budget_hc[0] -= worn / node_area
    retreatable = ctx.shrinkable & cratons.retreat_allowed(plate)
    if not np.any(retreatable):
        return survivors

    weights = plate.node_areas_m2() / lithosphere.node_area_m2(ctx.spacing_rad)
    hc = plate.collect("crustal_thickness_m")
    remaining = min(max_cells, n - 1)
    removed = np.zeros(n, dtype=bool)
    for _ in range(max(1, int(max_distance / ctx.spacing_rad))):
        # Exposed now: a whole side with no leaf at all, or only leaves already peeled.
        open_half = ~has_probe | removed[safe_probes]
        exposed = np.flatnonzero(retreatable & ~removed & np.any(np.all(open_half, axis=2), axis=1))
        take = np.zeros(n, dtype=bool)
        take[exposed[:remaining]] = True
        # Issue #177: a continental passive margin overridden by an oceanic neighbour may
        # only subduct as much volume as this step's arc magmatism creates (see
        # lithosphere_plate.OCEANIC_OVERRIDE_RETREAT_BUDGET_MULTIPLIER).
        override = np.flatnonzero(take & fate.budgeted)
        cost = np.cumsum(hc[override] * weights[override])
        allowed = cost <= max(float(budget_hc[0]), 0.0)
        take[override[~allowed]] = False
        if np.any(allowed):
            budget_hc[0] -= float(cost[allowed][-1])
        chosen = np.flatnonzero(take)
        if not len(chosen):
            break
        removed[chosen] = True
        remaining -= len(chosen)
        if remaining <= 0:
            break
    if remaining > 0 and not np.all(continental):
        removed |= _carve_interior(plate, retreatable & ~removed & ~continental, ~has_probe | removed[safe_probes], remaining)
    if not np.any(removed):
        return survivors

    own_points = ctx.own_points
    world.record_removed_points(own_points[removed], plate.plate_id)
    # Oceanic floor going under a neighbour is the subduction history a later continental
    # collision inherits its polarity from (issue #318).
    collision_polarity.record_consumption(
        world, plate, own_points[removed], ~continental[removed], ctx.inputs.neighbor_plate_id[removed], ctx.neighbours
    )
    donors = removed & fate.donor
    areas = plate.node_areas_m2()
    # Buoyant-crust docking (RFC 0007, issue #581): removed oceanic-coded cells
    # carrying plateau or arc crust group into patches; each patch docks (joining
    # the terrane donors minus its lower-crust loss, which leaves Hc for the
    # trench) or subducts whole, every share booked to the buoyant-crust ledger.
    docked = np.zeros(n, dtype=bool)
    if np.any(removed & ~donors & ~continental):
        plateau, arc, moment = terranes.plate_tracers(plate)
        consumable = removed & ~donors & ~continental & ((plateau + arc) > 0.0)
        docked = _dock_consumable_patches(world, plate, consumable, plateau, arc, moment, hc, areas)
    if np.any(docked):
        donors |= docked
        plate.set_fields_on_plate(crustal_thickness_m=hc)
        _write_tracers(plate, plateau, arc, moment)
    # Everything else removed goes down the trench: its craton and its continental-derived
    # material leave the surface as deep subduction.
    subducted = removed & ~donors
    hm_ledger.record_sink_by_mask(
        world,
        plate,
        "oceanic_and_deep_subduction",
        plate.collect("mantle_lithosphere_thickness_m"),
        codes,
        areas,
        subducted,
    )
    contact_fronts.record_subduction(world, plate, subducted, own_points, codes, areas)
    cratons.record(world, "subducted_m3", float(np.dot(plate.collect("craton_crust_m")[subducted], areas[subducted])))
    continental_ledger.record(
        world, "deeply_subducted_m3", float(np.dot(plate.collect("continental_material_m")[subducted], areas[subducted]))
    )
    # Their mobile cover goes down the trench with them; a suture donor's is metamorphosed
    # into the crust it thrusts onto the survivors. A polarized front's donors book theirs
    # where their crust lands (crust_transfer).
    mobile_cover.book_removed(world, plate, subducted, "subducted_m3")
    mobile_cover.book_removed(world, plate, donors & (ctx.suture_upper_plate_id < 0), "accreted_m3")
    if np.any(donors):
        _accrete_onto_survivors(
            plate, donors, ~removed, world, convergence_xyz=torque.effective_direction(ctx.inputs), years=years,
            overriders=ctx.neighbours, hm_subduct_mask=ctx.suture_hm_subduct,
            upper_plate_ids=ctx.suture_upper_plate_id, neighbour_plate_ids=ctx.inputs.neighbor_plate_id,
            terrane_mask=ctx.terrane,
        )
    plate.remove_cells(removed)
    return ~removed


def _carve_interior(plate: "PlateWithSparseQuadPatch", retreatable: np.ndarray, open_half: np.ndarray, max_cells: int) -> np.ndarray:
    """Interior subduction: remove contested patches the layered peel can never reach, leaving a hole the quad surface
    represents directly. Returns the mask to remove.

    Eligibility. A patch is an edge-connected component of `retreatable` cells (contested by
    a neighbour overriding this plate somewhere other than its edge) with at least
    `INTERIOR_SUBDUCTION_MIN_CELLS` cells. Oceanic cells only, on any plate (#447); the
    caller never passes a continental cell, since carving a continent's middle would sever
    it into a spurious defragmentation plate.

    Reachability. A patch is left to the peel when any of its cells has a wholly open side.
    `open_half` is per cell, side and half-side probe: whether that half-side borders nothing
    or an already-peeled cell. A side is open only when both halves are, the same whole-side
    test the peel uses, so a patch touching open ground only through a half-side is
    unreachable and is carved here.

    Partial carve. At most `max_cells` cells go in total. A patch larger than what remains of
    that budget is carved partway, as a breadth-first prefix grown from one of its cells, so
    the removed part is connected and the hole it opens gives next step's peel an exposed
    edge to continue from."""
    carved = np.zeros(len(retreatable), dtype=bool)
    members = np.flatnonzero(retreatable)
    if len(members) < INTERIOR_SUBDUCTION_MIN_CELLS or max_cells <= 0:
        return carved
    exposed = np.any(np.all(open_half[members], axis=2), axis=1)
    sub = _adjacency_matrix(plate)[members][:, members]
    _, labels = connected_components(sub, directed=False)
    sizes = np.bincount(labels)
    reachable = np.bincount(labels, weights=exposed) > 0
    budget = max_cells
    for label in np.flatnonzero((sizes >= INTERIOR_SUBDUCTION_MIN_CELLS) & ~reachable):
        if budget <= 0:
            break
        patch = np.flatnonzero(labels == label)
        if len(patch) > budget:
            order = breadth_first_order(sub, patch[0], directed=False, return_predecessors=False)
            patch = order[:budget]
        carved[members[patch]] = True
        budget -= len(patch)
    return carved


def _relocate_consumed_front(
    world: QuadTectonicsHost | None,
    plate: "PlateWithSparseQuadPatch",
    front: np.ndarray,
    front_ids: list[int],
    hc: np.ndarray,
    hm: np.ndarray,
    codes: np.ndarray,
    continental: np.ndarray,
    areas: np.ndarray,
    points: np.ndarray,
    adjacency,
    survivors: np.ndarray,
    hc_volume: float,
    hm_volume: float,
    hc_front_start: np.ndarray,
    material: np.ndarray,
    craton: np.ndarray,
    formed: np.ndarray,
    restite: np.ndarray,
    plateau: np.ndarray,
    arc: np.ndarray,
    moment: np.ndarray,
    front_plateau_m3: float,
    front_arc_m3: float,
    front_moment_m3_yr: float,
    material_volume: float,
    craton_volume: float,
    restite_volume: float,
    changed: np.ndarray,
    welded: np.ndarray,
    donor_type: bool,
    *,
    cap_hc: float = SUTURE_ACCRETION_MAX_HC_M,
    cap_hm: float = lithosphere.MAX_MANTLE_LITHOSPHERE_THICKNESS_M,
) -> bool:
    """Relocate one consumed front's column onto a surviving oceanic footprint.

    The `_accrete_onto_survivors` isolated-terrane branch, extracted so the caller
    stays under the complexity cap. Moves the front's Hc/Hm and provenance onto the
    footprint relocation retypes continental; the front's buoyant crust replaces the
    footprint's, and the displaced oceanic columns' tracers ride their Hc to the
    other receivers in proportion to each receiver's gain. Returns whether
    relocation placed the front (the caller's per-front `continue`).
    """
    was_continental = continental.copy()
    plateau_before, moment_before = plateau.copy(), moment.copy()
    arc_before = arc.copy()
    hc_relocate_start = hc.copy()
    relocated = _relocate_terrane_column(
        hc, hm, codes, continental, areas, points, adjacency, front, survivors, hc_volume, hm_volume,
        cap_hc=cap_hc, cap_hm=cap_hm,
    )
    if not np.any(relocated):
        return False
    changed |= relocated
    # The terrane's new footprint is the cells relocation retyped; the rest of
    # `relocated` received the oceanic columns it displaced.
    _relocate_tracers(
        material, craton, formed, areas, hc - hc_front_start, front, continental & ~was_continental,
        material_volume, craton_volume,
    )
    terrane_cells = continental & ~was_continental
    chosen_area = float(areas[terrane_cells].sum())
    if chosen_area > 0.0:
        plateau[terrane_cells] = front_plateau_m3 / chosen_area
        arc[terrane_cells] = front_arc_m3 / chosen_area
        moment[terrane_cells] = front_moment_m3_yr / chosen_area
    receiver_gain = np.maximum(hc - hc_relocate_start, 0.0)
    receiver_gain[terrane_cells] = 0.0
    placed_gain = float(np.dot(receiver_gain, areas))
    # The age moment is shared across both tracer channels: distribute the whole
    # displaced moment once, inside whichever source iteration runs first, so a
    # later "fix" cannot double-count it.
    displaced_moment_m3_yr = float(np.dot(moment_before[terrane_cells], areas[terrane_cells]))
    for source, before, live in (("plume_head", plateau_before, plateau), ("arc", arc_before, arc)):
        displaced_m3 = float(np.dot(before[terrane_cells], areas[terrane_cells]))
        if displaced_m3 <= 0.0:
            continue
        if placed_gain > 0.0:
            live += displaced_m3 * receiver_gain / placed_gain
            moment += displaced_moment_m3_yr * receiver_gain / placed_gain
            displaced_moment_m3_yr = 0.0
        elif world is not None:
            terranes.record(terranes.ensure_ledger(world), source, "subducted_m3", displaced_m3)
    welded |= terrane_cells
    restite[terrane_cells] = restite_volume / float(areas[terrane_cells].sum())
    # The oceanic columns the terrane displaced take their cover into the
    # crust they were thickened into.
    mobile_cover.end(world, plate, terrane_cells, "accreted_m3")
    hm_ledger.record_suture_front(
        world,
        plate.plate_id,
        front_ids,
        hm_volume,
        hm_volume,
        donor_is_continental=bool(donor_type),
        placed_hm_continental_m3=hm_volume,
    )
    return True


def _accrete_onto_survivors(
    plate: "PlateWithSparseQuadPatch",
    donors: np.ndarray,
    survivors: np.ndarray,
    world: QuadTectonicsHost | None = None,
    convergence_xyz: np.ndarray | None = None,
    years: float = 0.0,
    overriders: list | None = None,
    hm_subduct_mask: np.ndarray | None = None,
    upper_plate_ids: np.ndarray | None = None,
    neighbour_plate_ids: np.ndarray | None = None,
    terrane_mask: np.ndarray | None = None,
) -> None:
    """Thrust each continental suture's consumed Hc/Hm volume onto the surviving cells within
    `SUTURE_ACCRETION_SPREAD_NODES` hops behind it, as a uniform thickening. Each edge-connected run of donor cells is one suture
    front with its own band, so separate sutures on one plate don't share volume. Donors and
    receivers are matched by effective crust type, which keeps continental terranes on
    nominally oceanic plates in the continental reservoir. A terrane on an oceanic plate
    relocates onto oceanic footprint when its reservoir has no room.

    When the first band fills, Hc goes where `_place_suture_crust` finds room, in order
    (issue #290): three more belts (lateral spreading), cells along the suture's strike
    (tectonic escape; strike from `convergence_xyz`, the world-frame direction to the
    overriding plate per node, or the front's own long axis), the belts' eligible dense
    roots (delamination, rate-limited over `years`), the nearest capacity farther across the
    plate, then the plate's own non-continental cells (a foreland spill, retyping a cell
    continental once continental crust makes up most of it), then the overriding plate among
    `overriders` (`_hand_to_overrider`), and only what none of those can hold, a terminal
    delamination remainder.
    Hm spreads through the belts and delaminates past them, as an over-thickened mantle
    root does.

    Each front's continental-derived material (`continental_material_m`) and restite travel
    with the Hc it placed and its delaminated share is booked to the continental ledger; its
    cratonic crust becomes ordinary orogenic crust (craton ledger: collision reworked) or
    delaminates. A relocated terrane keeps all three whole. Shed roots are restite first.
    Receivers' Moho is buried under the crust they take (`orogeny.bury_moho`). Booking needs
    `world`; without one only the fields move.

    Donors with a frozen upper plate in `upper_plate_ids` (the lower side of a polarized
    collision front) don't come here: their crust is partitioned and goes to that plate, and
    their Hm subducts (`crust_transfer`, issue #320); `neighbour_plate_ids` (each node's
    nearest other plate) aims each front at its upper plate. `hm_subduct_mask` subducts the
    Hm of any such donor whose upper plate is gone, which falls back to this path, and the
    caller must not have booked those donors' mobile cover."""
    if upper_plate_ids is not None and world is not None:
        donors = donors & ~crust_transfer.transfer_fronts(
            world, plate, donors, upper_plate_ids, convergence_xyz, neighbour_plate_ids, years, overriders
        )
        # A polarized donor whose upper plate is gone accretes here; its cover too.
        mobile_cover.book_removed(world, plate, donors & (upper_plate_ids >= 0), "accreted_m3")
    survivor_idx = np.flatnonzero(survivors)
    if not len(survivor_idx):
        return
    cap_hc, cap_hm, max_z = _gravity_caps(plate)
    areas = plate.node_areas_m2()
    hc = plate.collect("crustal_thickness_m")
    hm = plate.collect("mantle_lithosphere_thickness_m")
    elevation = plate.collect("elevation")
    codes = plate.collect("crust_type_code")
    codes_before = codes.copy()
    continental = effective_is_continental_from_codes(codes, plate.crust_type == "continental")
    adjacency = _adjacency_matrix(plate)
    points = plate.surface_nodes().local_xyz
    changed = np.zeros(len(hc), dtype=bool)
    # The cells the fronts' crust welds onto, marked as belt once the fields are written.
    welded = np.zeros(len(hc), dtype=bool)
    elevation_before = elevation.copy()
    hc_before = hc.copy()
    hm_before = hm.copy()
    material = plate.collect("continental_material_m")
    craton = plate.collect("craton_crust_m")
    formed = plate.collect("craton_formed_years")
    restite = plate.collect("restite_m")
    # Buoyant-crust tracers ride the fronts' Hc (RFC 0007, issue #581).
    plateau, arc, moment = terranes.plate_tracers(plate)
    # Dense-root volume each surviving continental column may shed this step, drawn down
    # as fronts use it so two fronts sharing a belt can't both spend it.
    root_capacity = np.where(survivors, orogeny.plate_delamination_capacity_m3(plate, continental, years), 0.0)
    convergence_local = (
        geometry.to_local(plate.frame, np.asarray(convergence_xyz, dtype=float)) if convergence_xyz is not None else None
    )

    def front_neighbour_ids(front: np.ndarray) -> list[int]:
        """Current plates actually touching this connected front, not every reach neighbour."""
        candidates = [p for p in (overriders or []) if p is not plate and p.node_count() > 0]
        if not candidates or world is None or not world.debug_diagnostics:
            return []
        front_world = geometry.to_world(plate.frame, points[front])
        touching = [p.plate_id for p in candidates if np.any(p.contains_batch(front_world))]
        if touching:
            return touching
        centre = geometry.normalize(front_world.mean(axis=0))
        nearest = min(candidates, key=lambda p: float(p.get_node_kdtree().query(centre)[0]))
        return [nearest.plate_id]

    for donor_type in (False, True):
        typed_donors = donors & (continental == donor_type)
        donor_idx = np.flatnonzero(typed_donors)
        if not len(donor_idx):
            continue
        _, labels = connected_components(adjacency[donor_idx][:, donor_idx], directed=False)
        for label in np.unique(labels):
            front = donor_idx[labels == label]
            hc_front_start = hc.copy()
            hm_front_start = hm.copy()
            material_volume = float(np.dot(material[front], areas[front]))
            craton_volume = float(np.dot(craton[front], areas[front]))
            restite_volume = float(np.dot(restite[front], areas[front]))
            front_plateau_m3 = float(np.dot(plateau[front], areas[front]))
            front_arc_m3 = float(np.dot(arc[front], areas[front]))
            front_moment_m3_yr = float(np.dot(moment[front], areas[front]))
            typed_survivors = survivors & (continental == donor_type)
            hc_volume = float(np.sum(hc[front] * areas[front]))
            hm_front_volume = float(np.sum(hm[front] * areas[front]))
            hm_sink_idx = np.array([], dtype=int) if hm_subduct_mask is None else front[hm_subduct_mask[front]]
            hm_subducted_volume = float(np.sum(hm[hm_sink_idx] * areas[hm_sink_idx]))
            hm_volume = max(hm_front_volume - hm_subducted_volume, 0.0)
            hc_room = float(
                np.sum(
                    np.maximum(cap_hc - hc[typed_survivors], 0.0)
                    * areas[typed_survivors]
                )
            )
            hm_room = float(
                np.sum(
                    np.maximum(cap_hm - hm[typed_survivors], 0.0)
                    * areas[typed_survivors]
                )
            )
            needs_new_footprint = hc_room < hc_volume * (1.0 - 1e-12) or hm_room < hm_volume * (1.0 - 1e-12)
            if (
                terrane_mask is not None
                and np.any(terrane_mask[front])
                and donor_type
                and needs_new_footprint
                and np.any(survivors & ~continental)
            ):
                # The retreat consumed an isolated terrane, or every remaining continental
                # receiver is full. Move this front's column onto the nearest surviving
                # oceanic footprint, displacing that footprint's old oceanic column back into
                # the oceanic reservoir. This preserves both categorical Hc volume and total
                # Hc instead of either losing the fragment or counting its oceanic substrate
                # as newly continental.
                if _relocate_consumed_front(
                    world, plate, front, front_neighbour_ids(front), hc, hm, codes, continental,
                    areas, points, adjacency, survivors, hc_volume, hm_volume, hc_front_start,
                    material, craton, formed, restite, plateau, arc, moment,
                    front_plateau_m3, front_arc_m3, front_moment_m3_yr,
                    material_volume, craton_volume, restite_volume, changed, welded, donor_type,
                    cap_hc=cap_hc, cap_hm=cap_hm,
                ):
                    continue
            if not np.any(typed_survivors):
                # Preserve the old any-type nearest-survivor fallback. Same-type placement is
                # preferred because it preserves the categorical reservoir, but the column's
                # actual Hc/Hm volume must not vanish when that representation has no receiver.
                typed_survivors = survivors
            strike = _suture_strike(points, front, convergence_local)
            shed = np.zeros(len(hc))
            filled, stages = _place_suture_crust(
                hc,
                areas,
                adjacency,
                points,
                front,
                typed_survivors,
                hc_volume,
                cap_hc,
                strike,
                root_capacity if donor_type else None,
                shed,
            )
            # The shed roots take their own columns' continental material and cratonic
            # crust with them, in proportion to the column they left, and are restite first.
            _book_shed_roots(world, material, craton, restite, areas, hc_front_start, shed)
            changed |= filled
            welded |= filled
            stuck = stages["no_outlet_subducted_m3"]
            spill_cells = survivors & ~continental
            if donor_type and stuck > 0.0 and np.any(spill_cells):
                # Every continental receiver is full -- typically a small plate whose whole
                # continent sits at the cap, where collapse has no gradient to work with.
                # The crust thrusts out over the plate's own drowned margin or oceanic
                # foreland instead, nearest first; a cell left mostly continental crust is
                # retyped continental.
                hc_before_spill = hc.copy()
                spilled, spill_stages = _place_suture_crust(
                    hc, areas, adjacency, points, front, spill_cells, stuck, cap_hc, None, None
                )
                changed |= spilled
                welded |= spilled
                left = spill_stages["no_outlet_subducted_m3"]
                stages["foreland_spill_placed_m3"] = stuck - left
                stages["no_outlet_subducted_m3"] = left
                retyped = spilled & (hc - hc_before_spill > 0.5 * hc)
                codes[retyped] = CRUST_TYPE_CONTINENTAL
                continental[retyped] = True
                hm_ledger.record_reclassification(
                    world,
                    "subduction_and_suture_transfer",
                    float(np.dot(hm[retyped], areas[retyped])),
                    from_continental=False,
                    to_continental=True,
                )
            handed_share = 0.0
            stuck = stages["no_outlet_subducted_m3"]
            handed_plateau_m3 = handed_arc_m3 = handed_moment_m3_yr = 0.0
            if donor_type and stuck > 0.0 and overriders and hc_volume > 0.0:
                # The plate is being consumed faster than it can hold its own crust -- a
                # microcontinent ground into a collision. What it can't keep accretes to the
                # plate overriding it, as real suture crust does.
                share = stuck / hc_volume
                handed_plateau_m3, handed_arc_m3, handed_moment_m3_yr = (
                    share * front_plateau_m3, share * front_arc_m3, share * front_moment_m3_yr
                )
                handed = _hand_to_overrider(
                    world, plate, geometry.to_world(plate.frame, points[front]), overriders, stuck,
                    share * material_volume, _overrider_approach(convergence_xyz, front), years, share * restite_volume,
                    front_plateau_m3=handed_plateau_m3, front_arc_m3=handed_arc_m3,
                    front_moment_m3_yr=handed_moment_m3_yr,
                )
                handed_share = handed / hc_volume
                stages["overrider_placed_m3"] = handed
                stages["no_outlet_subducted_m3"] = max(stuck - handed, 0.0)
            placed_share = _carry_material(material, areas, hc - hc_front_start + shed, hc_volume, material_volume)
            _carry_material(restite, areas, hc - hc_front_start + shed, hc_volume, restite_volume)
            # The front's buoyant crust rides the Hc it placed, in the same
            # proportion (RFC 0007, issue #581). The handed share is passed in
            # full, like the material: what the overriders cannot hold returns
            # to the terminal remainder below.
            _carry_tracers(
                plateau, arc, moment, areas, hc - hc_front_start + shed, hc_volume,
                front_plateau_m3, front_arc_m3, front_moment_m3_yr,
            )
            lost_share = max(1.0 - placed_share - handed_share, 0.0)
            if world is not None:
                # The terminal remainder is crust of a plate being consumed with no room
                # anywhere: it goes down with the slab, as deep continental subduction in a
                # collision does, rather than delaminating (issue #276).
                continental_ledger.record(world, "collision_subducted_m3", lost_share * material_volume)
                cratons.record(world, "collision_reworked_m3", (1.0 - lost_share) * craton_volume)
                cratons.record(world, "subducted_m3", lost_share * craton_volume)
                orogeny.record(world, "suture_donated_m3", hc_volume)
                for account, volume in stages.items():
                    orogeny.record(world, account, volume)
                # The remainder's buoyant share leaves the surface with it.
                ledger = terranes.ensure_ledger(world)
                for source, front_m3 in (("plume_head", front_plateau_m3), ("arc", front_arc_m3)):
                    if front_m3 > 0.0 and lost_share > 0.0:
                        terranes.record(ledger, source, "subducted_m3", lost_share * front_m3)
            changed |= _spread_accretion_volume(
                hm,
                areas,
                adjacency,
                front,
                typed_survivors,
                hm_volume,
                cap_hm,
            )
            placed_hm_by_node = np.maximum(hm - hm_front_start, 0.0) * areas
            placed_hm_volume = float(placed_hm_by_node.sum())
            placed_hm_continental_volume = float(placed_hm_by_node[continental].sum())
            hm_ledger.record_suture_front(
                world,
                plate.plate_id,
                front_neighbour_ids(front),
                hm_front_volume,
                placed_hm_volume,
                donor_is_continental=bool(donor_type),
                placed_hm_continental_m3=placed_hm_continental_volume,
                subducted_hm_m3=hm_subducted_volume,
            )

    # Buoyant crust a front placed converts wherever it landed: the preserved
    # share becomes juvenile continental material (which may sit on oceanic
    # crust until a later retyping), the foundered share leaves Hc. Gating on
    # continental coding starved the conversion -- accreted plateau lands on
    # oceanic-coded receivers and sat live forever (RFC 0007, #622). Only Hc
    # gainers convert, so Hm-only spread and shed cells carrying pre-existing
    # tracer are left alone; cells without tracer are no-ops inside the call.
    # Runs before the elevation write below so the foundered removal's relief
    # follows (RFC 0007, issue #581).
    placed = changed & (continental | ((hc - hc_before) > 0.0))
    _convert_buoyant_on_continental(world, placed, hc, material, plateau, arc, moment, areas)
    _write_tracers(plate, plateau, arc, moment)

    gained = np.flatnonzero(changed)
    density_before = lithosphere.node_crust_density(codes_before[gained], plate.crust_type)
    density_after = lithosphere.node_crust_density(codes[gained], plate.crust_type)
    before = lithosphere.isostatic_elevation(
        hc_before[gained], hm_before[gained], density_before, max_elevation_m=max_z,
    )
    after = lithosphere.isostatic_elevation(
        hc[gained], hm[gained], density_after, max_elevation_m=max_z,
    )
    elevation[gained] = np.clip(
        elevation_before[gained] + (after - before), lithosphere.MIN_ELEVATION_M, max_z,
    )
    lag = plate.collect("moho_thermal_lag_c")
    lag[gained] = orogeny.bury_moho(lag[gained], hc_before[gained], hm_before[gained], hc[gained], hm[gained])
    plate.set_fields_on_plate(
        crustal_thickness_m=hc,
        mantle_lithosphere_thickness_m=hm,
        crust_type_code=codes,
        elevation=elevation,
        continental_material_m=material,
        craton_crust_m=craton,
        craton_formed_years=formed,
        restite_m=np.minimum(restite, hc),
        moho_thermal_lag_c=lag,
    )
    if world is not None:
        cratons.mark_belt(world, plate, welded)


def _shed_provenance(material: np.ndarray, craton: np.ndarray, hc_before: np.ndarray, shed: np.ndarray) -> np.ndarray:
    """In place: remove the continental material that delaminated roots (`shed`, thickness
    per cell) take with them -- each cell's own fraction of the non-cratonic crust it had
    before this front arrived. Roots never take craton: the capacity they shed from excludes
    it (`orogeny.plate_delamination_capacity_m3`, #340). Returns the removed thickness."""
    fertile = hc_before - craton
    fraction = np.divide(shed, fertile, out=np.zeros(len(shed)), where=(shed > 0.0) & (fertile > 0.0))
    shed_material = np.maximum(material - craton, 0.0) * np.minimum(fraction, 1.0)
    material -= shed_material
    return shed_material


def _carry_material(
    material: np.ndarray, areas: np.ndarray, hc_gain: np.ndarray, hc_volume: float, material_volume: float
) -> float:
    """In place: give each receiver the front's continental-derived material in proportion to
    the Hc volume it received (`hc_gain`, thickness). Returns the share of the front's Hc
    that was placed rather than delaminated."""
    gained = np.maximum(hc_gain, 0.0)
    placed = float(np.dot(gained, areas))
    if hc_volume <= 0.0 or placed <= 0.0:
        return 0.0
    share = min(placed / hc_volume, 1.0)
    material += share * material_volume * gained / placed
    return share


def _write_tracers(plate: "PlateWithSparseQuadPatch", plateau: np.ndarray, arc: np.ndarray, moment: np.ndarray) -> None:
    """Write buoyant-crust tracers back; the arc channel only once RFC 0006 registers it."""
    plate.set_fields_on_plate(plateau_crust_m=plateau, buoyant_crust_time_m_yr=moment)
    if "arc_crust_m" in SURFACE_FIELDS:
        plate.set_fields_on_plate(arc_crust_m=arc)


def _apply_buoyant_column_update(
    world: QuadTectonicsHost | None,
    plate: "PlateWithSparseQuadPatch",
    hc_before: np.ndarray,
    strained_hc: np.ndarray,
    melted: np.ndarray,
    areas: np.ndarray,
) -> None:
    """Thin buoyant-crust tracers with their strained column and clear melt-through.

    Runs after a whole-column update that kept node order (`deform_columns` via
    `strained`, `_open_rift` donors, failed rifts): tracers scale by the Hc ratio
    clipped to [0, 1] (thickening never inflates them), booked to `thinned_m3` by
    source, and a column that melted through is cleared, booked to `reset_m3`.
    With `world=None` the fields still update but nothing is booked (RFC 0007,
    issue #581).
    """
    plateau, arc, moment = terranes.plate_tracers(plate)
    if not np.any(plateau) and not np.any(arc):
        return
    ledger = terranes.ensure_ledger(world) if world is not None else None
    if np.any(melted):
        for source, values in (("plume_head", plateau), ("arc", arc)):
            reset_volume = float(np.dot(values[melted], areas[melted]))
            if reset_volume > 0.0 and ledger is not None:
                terranes.record(ledger, source, "reset_m3", reset_volume)
            values[melted] = 0.0
        moment[melted] = 0.0
    ratio = np.divide(
        strained_hc, hc_before, out=np.ones(len(hc_before)), where=np.asarray(hc_before) > 0.0
    )
    np.clip(ratio, 0.0, 1.0, out=ratio)
    thinned = ratio < 1.0
    if np.any(thinned):
        for source, values in (("plume_head", plateau), ("arc", arc)):
            lost = values[thinned] * (1.0 - ratio[thinned])
            thinned_volume = float(np.dot(lost, areas[thinned]))
            if thinned_volume > 0.0 and ledger is not None:
                terranes.record(ledger, source, "thinned_m3", thinned_volume)
            values[thinned] *= ratio[thinned]
        moment[thinned] *= ratio[thinned]
    _write_tracers(plate, plateau, arc, moment)


def _carry_tracers(
    plateau: np.ndarray,
    arc: np.ndarray,
    moment: np.ndarray,
    areas: np.ndarray,
    hc_gain: np.ndarray,
    hc_volume: float,
    front_plateau_m3: float,
    front_arc_m3: float,
    front_moment_m3_yr: float,
) -> float:
    """In place: carry a consumed front's buoyant-crust tracers with the Hc they ride
    on, in proportion to each receiver's Hc gain -- the tracer analog of
    `_carry_material` (RFC 0007, issue #581). Returns the placed share."""
    gained = np.maximum(hc_gain, 0.0)
    placed = float(np.dot(gained, areas))
    if hc_volume <= 0.0 or placed <= 0.0:
        return 0.0
    share = min(placed / hc_volume, 1.0)
    weight = share * gained / placed
    plateau += front_plateau_m3 * weight
    arc += front_arc_m3 * weight
    moment += front_moment_m3_yr * weight
    return share


def _convert_buoyant_on_continental(
    world: QuadTectonicsHost | None,
    mask: np.ndarray,
    hc: np.ndarray,
    material: np.ndarray,
    plateau: np.ndarray,
    arc: np.ndarray,
    moment: np.ndarray,
    areas: np.ndarray,
) -> None:
    """In place: convert buoyant crust on the masked cells, whatever their crust
    code (callers pass placed receivers; #622).

    `PLATEAU_PRESERVED_FRACTION` of the plateau + arc tracer becomes continental
    material, booked once as juvenile (`juvenile_plateau_m3` from plateau crust,
    plain `juvenile_additions_m3` from arc crust, whose maturation RFC 0006
    owns); the foundered mafic share leaves Hc, booked to `foundered_m3`, and
    the whole converted volume to `converted_m3` by source. Tracers are cleared
    on converted cells. With `world=None` the fields still update but nothing is
    booked (RFC 0007, issue #581).
    """
    cells = np.flatnonzero(mask & ((plateau + arc) > 0.0))
    if not len(cells):
        return
    kept_fraction = float(np.clip(terranes.PLATEAU_PRESERVED_FRACTION, 0.0, 1.0))
    for name, values in (("plateau", plateau[cells]), ("arc", arc[cells])):
        kept = values * kept_fraction
        lost = values - kept
        juvenile_volume = float(np.dot(kept, areas[cells]))
        foundered_volume = float(np.dot(lost, areas[cells]))
        if world is not None and (juvenile_volume > 0.0 or foundered_volume > 0.0):
            source = "plume_head" if name == "plateau" else "arc"
            terranes.record(terranes.ensure_ledger(world), source, "converted_m3", juvenile_volume)
            terranes.record(terranes.ensure_ledger(world), source, "foundered_m3", foundered_volume)
            if juvenile_volume > 0.0:
                if name == "plateau":
                    continental_ledger.record(world, "juvenile_plateau_m3", juvenile_volume)
                else:
                    continental_ledger.record(world, "juvenile_additions_m3", juvenile_volume)
        material[cells] += kept
        hc[cells] -= lost
    plateau[cells] = 0.0
    arc[cells] = 0.0
    moment[cells] = 0.0


def _relocate_tracers(
    material: np.ndarray,
    craton: np.ndarray,
    formed: np.ndarray,
    areas: np.ndarray,
    hc_change: np.ndarray,
    front: np.ndarray,
    chosen: np.ndarray,
    material_volume: float,
    craton_volume: float,
) -> None:
    """In place: a relocated terrane (`_relocate_terrane_column`) carries its continental
    material, cratonic crust and craton date onto the `chosen` cells; the oceanic columns it
    displaced take their own material with them to the cells that received their Hc."""
    chosen_area = float(areas[chosen].sum())
    displaced = float(np.dot(material[chosen], areas[chosen]))
    gained = np.where(chosen, 0.0, np.maximum(hc_change, 0.0))
    placed = float(np.dot(gained, areas))
    if placed > 0.0:
        material += displaced * gained / placed
    material[chosen] = material_volume / chosen_area
    craton[chosen] = craton_volume / chosen_area
    dated = formed[front][formed[front] != CRATON_UNFORMED_YEARS]
    formed[chosen] = float(dated.min()) if len(dated) and craton_volume > 0.0 else CRATON_UNFORMED_YEARS


def _relocate_terrane_column(
    hc: np.ndarray,
    hm: np.ndarray,
    codes: np.ndarray,
    continental: np.ndarray,
    areas: np.ndarray,
    points: np.ndarray,
    adjacency: csr_matrix,
    front: np.ndarray,
    survivors: np.ndarray,
    hc_volume: float,
    hm_volume: float,
    *,
    cap_hc: float = SUTURE_ACCRETION_MAX_HC_M,
    cap_hm: float = lithosphere.MAX_MANTLE_LITHOSPHERE_THICKNESS_M,
) -> np.ndarray:
    """Re-home a fully consumed continental fragment without mixing reservoir labels.

    The nearest oceanic survivor cells become the fragment and receive exactly its Hc/Hm
    volumes. Their displaced oceanic columns spread back into the remaining oceanic plate.
    """
    oceanic = survivors & ~continental
    changed = np.zeros(len(hc), dtype=bool)
    if not np.any(oceanic):
        return changed

    reached = np.zeros(len(hc), dtype=bool)
    reached[front] = True
    frontier = reached.copy()
    chosen = np.zeros(len(hc), dtype=bool)
    chosen_area = 0.0
    while (
        chosen_area * cap_hc < hc_volume
        or chosen_area * cap_hm < hm_volume
    ):
        next_frontier = (adjacency @ frontier.astype(np.int8) > 0) & ~reached
        if not np.any(next_frontier):
            # A plate can be briefly disconnected before the topology cleanup pass. Preserve
            # the fragment on its nearest reachable component when possible, then take only
            # as much of the nearest other component(s) as the terrane column actually needs.
            remaining = np.flatnonzero(oceanic & ~chosen)
            if not len(remaining):
                break
            # `front` and candidates are already in one plate-local frame. Chord distance is
            # monotonic with spherical distance, so sorting by it avoids building another
            # spatial index for this rare cleanup path.
            centre = points[front].mean(axis=0)
            order = np.argsort(np.linalg.norm(points[remaining] - centre, axis=1), kind="stable")
            for idx in remaining[order]:
                chosen[idx] = True
                chosen_area += float(areas[idx])
                if (
                    chosen_area * cap_hc >= hc_volume
                    and chosen_area * cap_hm >= hm_volume
                ):
                    break
            break
        frontier = next_frontier
        reached |= frontier
        layer = frontier & oceanic
        chosen |= layer
        chosen_area += float(areas[layer].sum())
    if not np.any(chosen):
        return changed
    if (
        chosen_area * cap_hc < hc_volume * (1.0 - 1e-12)
        or chosen_area * cap_hm < hm_volume * (1.0 - 1e-12)
    ):
        return changed

    displaced_hc = float(np.sum(hc[chosen] * areas[chosen]))
    displaced_hm = float(np.sum(hm[chosen] * areas[chosen]))
    oceanic_receivers = survivors & ~continental & ~chosen
    hc_room = float(
        np.sum(np.maximum(cap_hc - hc[oceanic_receivers], 0.0) * areas[oceanic_receivers])
    )
    hm_room = float(
        np.sum(
            np.maximum(cap_hm - hm[oceanic_receivers], 0.0)
            * areas[oceanic_receivers]
        )
    )
    if hc_room < displaced_hc * (1.0 - 1e-12) or hm_room < displaced_hm * (1.0 - 1e-12):
        return changed
    hc[chosen] = min(hc_volume / chosen_area, cap_hc)
    hm[chosen] = min(hm_volume / chosen_area, cap_hm)
    codes[chosen] = CRUST_TYPE_CONTINENTAL
    continental[chosen] = True
    changed |= chosen

    if np.any(oceanic_receivers):
        changed |= _spread_accretion_volume(
            hc,
            areas,
            adjacency,
            np.flatnonzero(chosen),
            oceanic_receivers,
            displaced_hc,
            cap_hc,
            0.0,
        )
        changed |= _spread_accretion_volume(
            hm,
            areas,
            adjacency,
            np.flatnonzero(chosen),
            oceanic_receivers,
            displaced_hm,
            cap_hm,
            0.0,
        )
    return changed


def _spread_accretion_volume(
    thickness: np.ndarray,
    areas: np.ndarray,
    adjacency: csr_matrix,
    front: np.ndarray,
    eligible: np.ndarray,
    volume: float,
    cap: float,
    max_delamination_fraction: float = 1.0,
) -> np.ndarray:
    """Spread one reservoir outward from a donor front, carrying cap overflow onward.

    The ordinary suture width remains the first receiving band. Only overflow reaches cells
    farther inland, one graph-hop layer at a time, through three additional suture-width belts.
    Within each accumulated band the added thickness is uniform except where a cell hits
    `cap`; water-filling then gives the rest to cells with remaining room. Anything the four
    belts cannot hold delaminates, up to `max_delamination_fraction` of this donation; larger
    overflow must find room elsewhere in the same reservoir. A suture's mantle lithosphere
    keeps the full-delamination default, and a relocated terrane's displaced oceanic columns
    use 0. A suture's crust goes through `_place_suture_crust` instead (issue #290).
    Returns the cells whose thickness changed.
    """
    changed = np.zeros(len(thickness), dtype=bool)
    if volume <= 0.0 or not np.any(eligible):
        return changed

    reached = np.zeros(len(thickness), dtype=bool)
    reached[front] = True
    frontier = reached.copy()
    receivers = np.zeros(len(thickness), dtype=bool)
    hops = 0
    remaining = volume
    placed_locally = False
    far_fallback = False
    while remaining > max(volume, 1.0) * 1e-12:
        if hops > 0:
            receivers |= frontier & eligible
        if hops >= SUTURE_ACCRETION_SPREAD_NODES and np.any(receivers):
            before_fill = remaining
            remaining, filled = _fill_capped_volume(thickness, areas, receivers, remaining, cap)
            changed |= filled
            placed_locally |= remaining < before_fill
            receivers[:] = False
        if hops >= SUTURE_ACCRETION_MAX_HOPS:
            # If the finite belt found no receiver with room, retain the old unbounded search
            # instead of treating mere distance as delamination. Once that fallback starts it
            # walks every farther graph layer until the column is placed or the graph ends.
            far_fallback |= not placed_locally
            if not far_fallback:
                must_place = max(remaining - max_delamination_fraction * volume, 0.0)
                if must_place > 0.0:
                    _, filled = _fill_capped_volume(thickness, areas, eligible, must_place, cap)
                    changed |= filled
                break
        next_frontier = (adjacency @ frontier.astype(np.int8) > 0) & ~reached
        if not np.any(next_frontier):
            # Preserve the old nearest-survivor fallback for a temporarily disconnected
            # plate, but only after every graph-reachable band has had first call.
            if remaining > max(volume, 1.0) * 1e-12:
                remaining, filled = _fill_capped_volume(thickness, areas, eligible, remaining, cap)
                changed |= filled
            break
        reached |= next_frontier
        frontier = next_frontier
        hops += 1
    return changed


def _suture_strike(points: np.ndarray, front: np.ndarray, convergence_local: np.ndarray | None) -> np.ndarray | None:
    """Unit tangent along a suture front's strike, in the plate's local frame: perpendicular to
    the front's mean direction toward the overriding plate when that is known, else the
    front's own long axis. None when neither defines one (a single cell with no direction)."""
    centre = geometry.normalize(points[front].mean(axis=0))
    if convergence_local is not None:
        toward = convergence_local[front].mean(axis=0)
        toward = toward - np.dot(toward, centre) * centre
        if np.linalg.norm(toward) > 1e-9:
            return geometry.normalize(np.cross(centre, toward))
    if len(front) < 2:
        return None
    offsets = points[front] - points[front].mean(axis=0)
    offsets = offsets - np.outer(offsets @ centre, centre)
    _, singular, axes = np.linalg.svd(offsets, full_matrices=False)
    if singular[0] <= 1e-12 or (len(singular) > 1 and singular[1] >= 0.999 * singular[0]):
        return None  # no long axis: a compact front has no strike
    return axes[0]


def _overrider_approach(convergence_xyz: np.ndarray | None, front: np.ndarray) -> np.ndarray | None:
    """The world-frame direction an overriding plate converges on a consumed front from:
    against the front's mean direction toward it (`convergence_xyz`, per node). None
    without one."""
    if convergence_xyz is None:
        return None
    return -np.asarray(convergence_xyz, dtype=float)[front].mean(axis=0)


def _hand_to_overrider(
    world: QuadTectonicsHost | None,
    plate: "PlateWithSparseQuadPatch",
    front_world: np.ndarray,
    overriders: list,
    volume: float,
    material_volume: float,
    approach_world: np.ndarray | None,
    years: float,
    restite_volume: float = 0.0,
    front_plateau_m3: float = 0.0,
    front_arc_m3: float = 0.0,
    front_moment_m3_yr: float = 0.0,
) -> float:
    """Accrete `volume` of a consumed front's Hc onto the quad plates overriding it, each
    through `_place_on_overrider`. The first is the candidate containing most of the front's
    cell centres (the nearest one if none does). What it can't hold goes on to the other
    candidates with continental crust, most overlap first, then nearest. Two small plates
    grinding each other down are often both saturated, and each is the other's only
    overrider; the orogen they make spans their neighbours too, so the crust escapes into
    those rather than stranding (issue #276). An oceanic neighbour is skipped, since its
    cells aren't retyped. The front's continental material and `restite_volume` go with the
    Hc each places, in proportion. Whatever none of them can hold is left for the caller's
    terminal remainder. `front_world` is the front's cell centres and `approach_world` the
    direction the overriders converge on it from (`_overrider_approach`), both world frame.
    Returns the Hc volume placed."""
    candidates = [p for p in overriders if p is not plate and hasattr(p, "adjacency") and p.node_count() > 0]
    if not candidates or volume <= 0.0:
        return 0.0
    centre = geometry.normalize(front_world.mean(axis=0))

    def rank(candidate) -> tuple[int, float]:
        inside = int(np.count_nonzero(candidate.contains_batch(front_world)))
        nearest = float(candidate.get_node_kdtree().query(centre)[0])
        return -inside, nearest

    ranked = [c for _, _, c in sorted(((rank(c), i, c) for i, c in enumerate(candidates)), key=lambda entry: entry[:2])]
    order = ranked[:1] + [c for c in ranked[1:] if _has_continental_crust(c)]
    placed = 0.0
    tolerance = max(volume, 1.0) * 1e-12
    for over in order:
        remaining = volume - placed
        if remaining <= tolerance:
            break
        share = remaining / volume
        placed += _place_on_overrider(
            world, over, front_world, remaining, share * material_volume, approach_world, years,
            share * restite_volume,
            front_plateau_m3=share * front_plateau_m3, front_arc_m3=share * front_arc_m3,
            front_moment_m3_yr=share * front_moment_m3_yr,
        )
    return placed


def _has_continental_crust(plate: "PlateWithSparseQuadPatch") -> bool:
    return bool(
        np.any(effective_is_continental_from_codes(plate.collect("crust_type_code"), plate.crust_type == "continental"))
    )


def _overrider_seed(over: "PlateWithSparseQuadPatch", front_world: np.ndarray) -> np.ndarray:
    """`over`'s cells nearest each of a front's world-frame cell centres, through the plate's
    cached spatial index."""
    _, seed = over.get_node_kdtree().query(front_world)
    return np.unique(seed)


def _place_on_overrider(
    world: QuadTectonicsHost | None,
    over: "PlateWithSparseQuadPatch",
    front_world: np.ndarray,
    volume: float,
    material_volume: float,
    approach_world: np.ndarray | None,
    years: float,
    restite_volume: float,
    adjacency: csr_matrix | None = None,
    seed: np.ndarray | None = None,
    root_capacity: np.ndarray | None = None,
    front_plateau_m3: float = 0.0,
    front_arc_m3: float = 0.0,
    front_moment_m3_yr: float = 0.0,
) -> float:
    """Accrete `volume` of a consumed front's Hc onto one overriding quad plate `over`, through
    the same staged `_place_suture_crust` placement on that plate, seeded at its cells nearest
    the front (`front_world`). The front's continental material goes with the Hc it placed, in
    proportion, and so does its `restite_volume`; its cratonic crust becomes ordinary orogenic
    crust, which the caller books. The overrider's own belts may shed eligible roots to make
    room, booked here with their own provenance, and the Moho of the cells that take crust is
    buried under it. `approach_world` is the world-frame direction `over` converges on the
    front from, which sets the suture's strike; `adjacency` reuses `over`'s cell graph and
    `seed` its cells nearest the front. `root_capacity` (volume per cell) is the roots `over`
    may still shed this step, drawn down in place so several fronts landing on one plate
    share one step's allowance; without it, a fresh one is computed. Returns the Hc volume
    placed."""
    if seed is None:
        seed = _overrider_seed(over, front_world)

    areas = over.node_areas_m2()
    cap_hc, _, _ = _gravity_caps(over)
    hc = over.collect("crustal_thickness_m")
    codes = over.collect("crust_type_code")
    material = over.collect("continental_material_m")
    craton = over.collect("craton_crust_m")
    restite = over.collect("restite_m")
    continental = effective_is_continental_from_codes(codes, over.crust_type == "continental")
    eligible = continental.copy() if np.any(continental) else np.ones(len(hc), dtype=bool)
    if root_capacity is None:
        root_capacity = orogeny.plate_delamination_capacity_m3(over, continental, years)
    # A shared allowance was computed earlier in the step; the column may have thinned since,
    # and a shed root never takes craton (#340).
    np.minimum(root_capacity, np.maximum(hc - craton, 0.0) * areas, out=root_capacity)
    points = over.surface_nodes().local_xyz
    convergence_local = None
    if approach_world is not None:
        convergence_local = np.zeros_like(points)
        convergence_local[seed] = geometry.to_local(over.frame, np.asarray(approach_world, dtype=float)[None, :])[0]
    strike = _suture_strike(points, seed, convergence_local)

    hc_before = hc.copy()
    shed = np.zeros(len(hc))
    changed, stages = _place_suture_crust(
        hc, areas, _adjacency_matrix(over) if adjacency is None else adjacency, points, seed, eligible, volume,
        cap_hc, strike,
        root_capacity, shed,
    )
    placed = max(volume - stages["no_outlet_subducted_m3"], 0.0)
    if placed <= 0.0:
        return 0.0
    _book_shed_roots(world, material, craton, restite, areas, hc_before, shed)
    plateau, arc, moment = terranes.plate_tracers(over)
    # Settle distributes the front's material and restite by this Hc gain, so
    # snapshot it before conversion removes the foundered share (RFC 0007 #581).
    settle_gain = hc - hc_before + shed
    _carry_tracers(
        plateau, arc, moment, areas, settle_gain, volume,
        front_plateau_m3, front_arc_m3, front_moment_m3_yr,
    )
    # Same #622 rule as the in-plate path: handed buoyant crust converts on any
    # receiver it thickened, not just continental-coded ones.
    _convert_buoyant_on_continental(
        world, changed & (continental | (settle_gain > 0.0)), hc, material, plateau, arc, moment, areas
    )
    _write_tracers(over, plateau, arc, moment)
    if world is not None:
        for account in (
            "suture_belt_placed_m3", "escape_attempted_m3", "escape_placed_m3", "delamination_attempted_m3",
            "delamination_completed_m3", "far_field_placed_m3",
        ):
            orogeny.record(world, account, stages[account])
    settle_received_crust(
        over, hc_before, hc, settle_gain, changed, volume, material_volume, restite_volume,
        material, restite, craton, world=world,
    )
    return placed


def settle_received_crust(
    over: "PlateWithSparseQuadPatch",
    hc_before: np.ndarray,
    hc: np.ndarray,
    gain: np.ndarray,
    changed: np.ndarray,
    volume: float,
    material_volume: float,
    restite_volume: float,
    material: np.ndarray,
    restite: np.ndarray,
    craton: np.ndarray | None = None,
    world: QuadTectonicsHost | None = None,
) -> None:
    """Write crust a plate received (`hc`, from `hc_before`) back onto it: the donation's
    continental material and restite go with each cell's `gain` (thickness) in proportion,
    the `changed` cells' elevation follows their Hc change isostatically, and their Moho is
    buried under it. Mantle lithosphere is unchanged. `material`, `restite` and `craton` are
    the plate's own fields as the caller left them (shed roots already taken out). With
    `world`, the `changed` cells are welded crust and are marked as belt (RFC 0009)."""
    areas = over.node_areas_m2()
    hm = over.collect("mantle_lithosphere_thickness_m")
    codes = over.collect("crust_type_code")
    lag = over.collect("moho_thermal_lag_c")
    elevation = over.collect("elevation")
    _carry_material(material, areas, gain, volume, material_volume)
    _carry_material(restite, areas, gain, volume, restite_volume)
    gained = np.flatnonzero(changed)
    density = lithosphere.node_crust_density(codes[gained], over.crust_type)
    _, _, max_z = _gravity_caps(over)
    shift = lithosphere.isostatic_elevation(
        hc[gained], hm[gained], density, max_elevation_m=max_z,
    ) - lithosphere.isostatic_elevation(
        hc_before[gained], hm[gained], density, max_elevation_m=max_z,
    )
    elevation[gained] = np.clip(
        elevation[gained] + shift, lithosphere.MIN_ELEVATION_M, max_z,
    )
    lag[gained] = orogeny.bury_moho(lag[gained], hc_before[gained], hm[gained], hc[gained], hm[gained])
    fields = dict(
        crustal_thickness_m=hc,
        continental_material_m=material,
        restite_m=np.minimum(restite, hc),
        moho_thermal_lag_c=lag,
        elevation=elevation,
    )
    if craton is not None:
        fields["craton_crust_m"] = craton
    over.set_fields_on_plate(**fields)
    if world is not None:
        cratons.mark_belt(world, over, changed)


def _place_suture_crust(
    thickness: np.ndarray,
    areas: np.ndarray,
    adjacency: csr_matrix,
    points: np.ndarray,
    front: np.ndarray,
    eligible: np.ndarray,
    volume: float,
    cap: float,
    strike: np.ndarray | None,
    root_capacity: np.ndarray | None,
    shed: np.ndarray | None = None,
) -> tuple[np.ndarray, dict[str, float]]:
    """Place one front's donated Hc `volume` under `cap`, in the order of issue #290:

    1. **Belts** -- graph-hop bands up to `SUTURE_ACCRETION_MAX_HOPS` from the front, water-
       filled band by band once the first `SUTURE_ACCRETION_SPREAD_NODES` hops are reached.
    2. **Tectonic escape** -- the next `SUTURE_ESCAPE_EXTRA_HOPS` hops, but only cells within
       `SUTURE_ESCAPE_MAX_ANGLE_DEG` of `strike` as seen from the front. Skipped without one.
    3. **Delamination** -- the belts shed part of their own dense roots, drawn from
       `root_capacity` (volume per cell, drawn down in place) up to
       `SUTURE_ACCRETION_MAX_DELAMINATION_FRACTION` of `volume`, and the donation takes the
       room that frees. What sinks is the receivers' old lower crust, not the incoming crust:
       each cell's shed thickness is added to `shed` for the caller to book with that cell's
       own provenance. None when `root_capacity` is None.
    4. **Far field** -- every eligible cell reached so far, then farther hops one at a time,
       then (a plate the graph doesn't connect) any eligible cell.
    5. **No outlet** -- whatever still has no room among `eligible`. The caller spills a
       continental front's remainder onto the plate's non-continental cells before booking
       any of it as terminal delamination.

    Returns the cells whose thickness changed and the volume each stage handled, keyed by
    `orogeny.BUDGET_ACCOUNTS` name."""
    changed = np.zeros(len(thickness), dtype=bool)
    stages = dict.fromkeys(
        (
            "suture_belt_placed_m3",
            "escape_attempted_m3",
            "escape_placed_m3",
            "delamination_attempted_m3",
            "delamination_completed_m3",
            "far_field_placed_m3",
            "foreland_spill_placed_m3",
            "overrider_placed_m3",
            "no_outlet_subducted_m3",
        ),
        0.0,
    )
    if volume <= 0.0 or not np.any(eligible):
        return changed, stages
    tolerance = max(volume, 1.0) * 1e-12
    remaining = volume

    def fill(receivers: np.ndarray) -> float:
        nonlocal remaining
        before = remaining
        remaining, filled = _fill_capped_volume(thickness, areas, receivers, remaining, cap)
        changed[:] |= filled
        return before - remaining

    reached = np.zeros(len(thickness), dtype=bool)
    reached[front] = True
    frontier = reached.copy()
    hops = 0

    def step() -> bool:
        nonlocal frontier, hops
        next_frontier = (adjacency @ frontier.astype(np.int8) > 0) & ~reached
        if not np.any(next_frontier):
            return False
        reached[:] |= next_frontier
        frontier = next_frontier
        hops += 1
        return True

    # 1. Belts.
    belts = np.zeros(len(thickness), dtype=bool)
    receivers = np.zeros(len(thickness), dtype=bool)
    graph_open = True
    while remaining > tolerance and hops < SUTURE_ACCRETION_MAX_HOPS:
        graph_open = step()
        if not graph_open:
            break
        receivers |= frontier & eligible
        belts |= frontier & eligible
        if hops >= SUTURE_ACCRETION_SPREAD_NODES and np.any(receivers):
            stages["suture_belt_placed_m3"] += fill(receivers)
            receivers[:] = False
    if remaining > tolerance and np.any(receivers):
        # The graph ended inside the first band.
        stages["suture_belt_placed_m3"] += fill(receivers)

    # 2. Tectonic escape along strike.
    if remaining > tolerance and graph_open and strike is not None:
        stages["escape_attempted_m3"] = remaining
        centre = geometry.normalize(points[front].mean(axis=0))
        offsets = points - centre
        offsets -= np.outer(offsets @ centre, centre)
        length = np.linalg.norm(offsets, axis=1)
        alignment = np.abs(offsets @ strike) / np.where(length > 0.0, length, 1.0)
        along_strike = alignment >= np.cos(np.radians(SUTURE_ESCAPE_MAX_ANGLE_DEG))
        escape_end = hops + SUTURE_ESCAPE_EXTRA_HOPS
        while remaining > tolerance and hops < escape_end:
            graph_open = step()
            if not graph_open:
                break
            stages["escape_placed_m3"] += fill(frontier & eligible & along_strike)

    # 3. Delamination from the belts' eligible dense roots.
    if remaining > tolerance and root_capacity is not None:
        stages["delamination_attempted_m3"] = remaining
        available = float(root_capacity[belts].sum())
        take = min(remaining, available, SUTURE_ACCRETION_MAX_DELAMINATION_FRACTION * volume)
        if take > 0.0:
            lost = root_capacity * np.where(belts, take / available, 0.0)
            root_capacity -= lost
            thickness -= lost / areas
            if shed is not None:
                shed += lost / areas
            changed |= lost > 0.0
            stages["delamination_completed_m3"] = take
            fill(belts)

    # 4. Far field: nearest remaining capacity first.
    if remaining > tolerance:
        stages["far_field_placed_m3"] += fill(reached & eligible)
        while remaining > tolerance and graph_open:
            graph_open = step()
            if graph_open:
                stages["far_field_placed_m3"] += fill(frontier & eligible)
        if remaining > tolerance:
            stages["far_field_placed_m3"] += fill(eligible)

    # 5. No outlet anywhere on the plate.
    if remaining > tolerance:
        stages["no_outlet_subducted_m3"] = remaining
    return changed, stages


def _fill_capped_volume(
    thickness: np.ndarray,
    areas: np.ndarray,
    receivers: np.ndarray,
    volume: float,
    cap: float,
) -> tuple[float, np.ndarray]:
    """Water-fill `volume` across receivers, returning (unplaced volume, changed mask)."""
    changed = np.zeros(len(thickness), dtype=bool)
    idx = np.flatnonzero(receivers & (thickness < cap))
    if not len(idx) or volume <= 0.0:
        return volume, changed
    room = np.maximum(cap - thickness[idx], 0.0)
    take = min(volume, float(np.dot(room, areas[idx])))
    if take <= 0.0:
        return volume, changed

    # Find the common added thickness whose capped per-cell volumes sum to `take` despite
    # unequal quad-cell areas.
    lo, hi = 0.0, float(room.max())
    for _ in range(52):
        mid = 0.5 * (lo + hi)
        if float(np.dot(np.minimum(room, mid), areas[idx])) < take:
            lo = mid
        else:
            hi = mid
    add = np.minimum(room, hi)
    thickness[idx] += add
    changed[idx[add > 0.0]] = True
    placed = min(float(np.dot(add, areas[idx])), volume)
    return volume - placed, changed


def _advance(
    plate: "PlateWithSparseQuadPatch",
    world: QuadTectonicsHost,
    ctx,
    survivors: np.ndarray,
    neighbours: list,
    spacing_rad: float,
    max_cells: int,
    years: float = 0.0,
) -> None:
    """Grow the boundary into open ground, layer by layer -- see the module docstring."""
    inputs = ctx.inputs
    extend_threshold_rad = EXTEND_THRESHOLD_MULTIPLIER * spacing_rad
    # Sources for the first layer: uncontested boundary cells with open water between them
    # and the nearest neighbour.
    eligible = (~ctx.contested & (inputs.dist_to_neighbor > extend_threshold_rad))[survivors]
    if not np.any(eligible):
        return
    # Active margin: a continental arc-band cell, or one still stamped by a recent
    # subduction-arc step, within ARC_MARGIN_END_SCAN_NODES hops -- the per-cell version of the
    # line engine's end scan. Continental cells only, on any plate (#447).
    continental = effective_is_continental_from_codes(plate.collect("crust_type_code"), plate.crust_type == "continental")
    arc_source = np.zeros(plate.node_count(), dtype=bool)
    if np.any(continental):
        signal = continental & (ctx.arc_band[survivors] | (plate.collect("elev_change_reason") == ELEV_CHANGE_SUBDUCTION_ARC))
        arc_source = continental & (hop_distance(plate, signal, ARC_MARGIN_END_SCAN_NODES - 1) < ARC_MARGIN_END_SCAN_NODES)
    grow_frontier(plate, world, eligible, arc_source, neighbours, spacing_rad, MAX_ADVANCE_LAYERS_PER_STEP, max_cells, years=years)


def _nearest_node_over(trees: list[SpatialIndex], points: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Distance to, and position of, each point's nearest node across `trees`. Querying each
    neighbour's cached node tree and keeping the nearer answer gives what one tree over their
    concatenated nodes would (an exact tie goes to the earlier tree, then the lower index), without
    rebuilding that tree for every frontier growth (#1042)."""
    best = np.full(len(points), np.inf)
    where = np.zeros((len(points), 3))
    for tree in trees:
        dist, idx = tree.query(points)
        closer = dist < best
        best[closer] = dist[closer]
        where[closer] = tree.data[idx[closer]]
    return best, where


def grow_frontier(
    plate: "PlateWithSparseQuadPatch",
    world: QuadTectonicsHost,
    eligible: np.ndarray,
    arc_source: np.ndarray,
    neighbours: list,
    spacing_rad: float,
    max_layers: int,
    max_cells: int,
    claimable=None,
    standoff: bool = True,
    years: float = 0.0,
) -> int:
    """Activate open empty cells across the exposed sides of `eligible` cells, then across
    the newest layer's, for up to `max_layers` layers and `max_cells` cells -- the shared
    areal-growth walk behind boundary advance and gap filling. A candidate is open when no
    plate in `neighbours` contains it and, with `standoff`, none of their nodes lies within
    `EXTEND_THRESHOLD_MULTIPLIER` spacings; `claimable(keys, world_pts)`, when given, narrows
    that further. Cells grown from an `arc_source` cell are arc crust; the rest are fresh crust
    that stretch-thins the cells behind them. Returns how many cells were added."""
    extend_threshold_rad = EXTEND_THRESHOLD_MULTIPLIER * spacing_rad
    neighbour_trees = [tree for p in neighbours if (tree := p.get_node_kdtree()) is not None]
    hc0, hm0 = growth_seed_thickness()
    amp = hc0 * 0.1
    texture = terrain_noise.FractalTexture(np.random.default_rng((world.seed, plate.plate_id, _TERRAIN_SEED_TAG)))

    # Per current node: may it grow this layer, and is it an arc margin. Kept aligned with
    # the plate's node order across each insertion.
    keys = plate.cell_keys.copy()
    state = {"eligible": np.asarray(eligible, dtype=bool), "arc": np.asarray(arc_source, dtype=bool)}
    budget = max_cells
    for layer in range(max_layers):
        if budget <= 0:
            break
        sources, candidates = plate.empty_neighbour_keys(np.flatnonzero(state["eligible"]))
        if not len(candidates):
            break
        local = plate.cell_centres_local(candidates)
        world_pts = geometry.to_world(plate.frame, local)
        open_mask = ~_contested_by_any(world_pts, neighbours)
        if claimable is not None:
            open_mask &= claimable(candidates, world_pts)
        gap_direction = np.zeros((len(candidates), 3))
        if neighbour_trees:
            dist, nearest = _nearest_node_over(neighbour_trees, world_pts)
            if standoff:
                open_mask &= dist > extend_threshold_rad
            finite = np.isfinite(dist)
            gap_direction[finite] = nearest[finite] - world_pts[finite]
        sources, candidates, local, world_pts, gap_direction = (
            array[open_mask][:budget] for array in (sources, candidates, local, world_pts, gap_direction)
        )
        if not len(candidates):
            break
        arc = state["arc"][sources]
        stretch_share = _stretch_share(plate, local, sources, gap_direction, arc)
        fields = _new_cell_fields(plate, world, world_pts, arc, hc0, hm0, amp, texture)
        inserted = plate.insert_cells(candidates, fields)
        if not np.any(inserted):
            break
        budget -= int(inserted.sum())

        # Re-align per-node state with the new node order: old nodes by key, new nodes
        # inherit from the source that grew them.
        new_keys = plate.cell_keys
        old_pos = np.searchsorted(keys, new_keys)
        is_old = (old_pos < len(keys)) & (keys[np.minimum(old_pos, len(keys) - 1)] == new_keys)
        new_index = plate._index_of_keys(candidates[inserted])
        arc_added = arc[inserted]
        if np.any(arc_added):
            continental_ledger.record(
                world,
                "juvenile_additions_m3",
                float(np.dot(fields["continental_material_m"][inserted], plate.node_areas_m2()[new_index])),
            )
        grown_from = sources[inserted]
        for name, values in state.items():
            aligned = np.zeros((len(new_keys),) + values.shape[1:], dtype=values.dtype)
            aligned[is_old] = values[old_pos[is_old]]
            aligned[new_index] = values[grown_from]
            state[name] = aligned
        # Only the newest layer grows next.
        state["eligible"] = np.zeros(len(new_keys), dtype=bool)
        state["eligible"][new_index] = True
        keys = new_keys.copy()

        rifted = ~arc[inserted]
        if np.any(rifted):
            # Crust stretched into a new margin cell carries its donors' rift strain (RFC 0018); read it before
            # `_open_rift` thins them.
            follows_rift_lines = world is not None and world.split_method == "rift_lines"
            donor_damage = (
                rift_damage.margin_donor_damage(plate, new_index, new_index[rifted], K_NEIGHBOUR_ROWS_FOR_MASS_CONSERVATION)
                if follows_rift_lines else None
            )
            _open_rift(plate, world, _ADVANCE_RNG_INDEX + 2 * layer, new_index, new_index[rifted], stretch_share[inserted][rifted], years)
            rift_damage.inherit_margin_damage(plate, new_index[rifted], stretch_share[inserted][rifted], donor_damage)
    return max_cells - budget


def _stretch_share(
    plate: "PlateWithSparseQuadPatch",
    local: np.ndarray,
    sources: np.ndarray,
    gap_direction: np.ndarray,
    arc: np.ndarray,
) -> np.ndarray:
    """Per candidate cell, the share of its footprint the plate covers by stretching its own
    crust rather than by fresh magmatic accretion: how much of the outward step from its
    source runs along the separation direction (toward the nearest neighbour node -- 1 with
    no neighbour in view, where the whole step is the plate pulling apart). Arc cells are fed by the slab, not by stretching: 0."""
    source_local = plate.surface_nodes().local_xyz[sources]
    outward = geometry.normalize(local - source_local)
    toward = np.zeros_like(outward)
    has_gap = np.linalg.norm(gap_direction, axis=1) > 0.0
    if np.any(has_gap):
        toward[has_gap] = geometry.normalize(geometry.to_local(plate.frame, gap_direction[has_gap]))
    alignment = np.where(has_gap, np.abs(np.sum(outward * toward, axis=1)), 1.0)
    return np.where(arc, 0.0, np.clip(alignment, 0.0, 1.0))


def _new_cell_fields(
    plate: "PlateWithSparseQuadPatch",
    world: QuadTectonicsHost,
    world_pts: np.ndarray,
    arc: np.ndarray,
    hc0: float,
    hm0: float,
    amp: float,
    texture: "terrain_noise.FractalTexture",
) -> dict[str, np.ndarray]:
    """Field values each candidate cell is inserted with. Arc cells are final: juvenile arc
    crust (`ARC_MARGIN_SEED_*`). Every other cell starts as the fresh magmatic column -- the
    oceanic growth seed plus the plate's terrain texture, explicitly typed oceanic -- which
    `_open_rift` then blends with the stretched crust it draws from behind."""
    count = len(world_pts)
    _, _, max_z = _gravity_caps(plate)
    fields = {name: np.full(count, SURFACE_FIELDS[name].default, dtype=SURFACE_FIELDS[name].dtype) for name in (
        "elevation", "crustal_thickness_m", "mantle_lithosphere_thickness_m", "crust_type_code",
        "elev_change_reason", "node_created_years", "continental_material_m",
    )}
    fields["node_created_years"][:] = world.elapsed_years
    ordinary = ~arc
    if np.any(ordinary):
        hc = hc0 + amp * texture.sample(world_pts[ordinary])
        fields["crustal_thickness_m"][ordinary] = hc
        fields["mantle_lithosphere_thickness_m"][ordinary] = hm0
        fields["crust_type_code"][ordinary] = CRUST_TYPE_OCEANIC
        fields["elevation"][ordinary] = lithosphere.isostatic_elevation(
            hc, np.full(len(hc), hm0), lithosphere.RHO_OCEANIC_CRUST, max_elevation_m=max_z,
        )
        fields["elev_change_reason"][ordinary] = ELEV_CHANGE_NEW_CRUST
    if np.any(arc):
        # Arc crust is continental on any plate (#447): typed explicitly where the plate's own
        # type would read it as oceanic.
        density = lithosphere.RHO_CONTINENTAL_CRUST
        if plate.crust_type != "continental":
            fields["crust_type_code"][arc] = CRUST_TYPE_CONTINENTAL
        fields["crustal_thickness_m"][arc] = ARC_MARGIN_SEED_HC_M
        fields["mantle_lithosphere_thickness_m"][arc] = ARC_MARGIN_SEED_HM_M
        fields["elevation"][arc] = lithosphere.isostatic_elevation(
            np.array([ARC_MARGIN_SEED_HC_M]), np.array([ARC_MARGIN_SEED_HM_M]), density, max_elevation_m=max_z,
        )[0]
        fields["elev_change_reason"][arc] = ELEV_CHANGE_SUBDUCTION_ARC
        fields["continental_material_m"][arc] = ARC_MARGIN_SEED_HC_M
    return fields


@dataclass(frozen=True)
class _StretchTransfer:
    """How a rift layer's stretched share is paid for, from `_allocate_stretch`. Donors are
    the pre-existing cells that cover some new cell's stretched footprint; every volume is in
    m * m^2 (thickness times area) and aligned to the rifted cells it is received by."""

    donor_indices: np.ndarray  # node indices of cells that thin
    donor_thinning_ratio: np.ndarray  # a / (a + D) per donor: its new thickness / its old
    received_hc_volume: np.ndarray  # Hc volume each rifted cell receives from its donors
    received_hm_volume: np.ndarray  # Hm volume each rifted cell receives
    received_continental_hc_volume: np.ndarray  # the part of received_hc_volume that was continental
    withheld_area: np.ndarray  # m^2 of each rifted cell's stretched share cratonic donors withheld
    received_continental_material_volume: np.ndarray
    # Mobile cover (mobile_cover.py) each rifted cell receives, and its continental share.
    received_cover_volume: np.ndarray | None = None
    received_cover_material_volume: np.ndarray | None = None
    # Buoyant-crust tracers each rifted cell receives with its stretched share, and
    # their age moment (RFC 0007, issue #581).
    received_plateau_volume: np.ndarray | None = None
    received_arc_volume: np.ndarray | None = None
    received_moment_volume: np.ndarray | None = None


def _allocate_stretch(
    plate: "PlateWithSparseQuadPatch",
    inserted_indices: np.ndarray,
    rifted: np.ndarray,
    stretch_share: np.ndarray,
    hc: np.ndarray,
    hm: np.ndarray,
    continental: np.ndarray,
    continental_material: np.ndarray,
    craton: np.ndarray | None = None,
    cover: np.ndarray | None = None,
    cover_material: np.ndarray | None = None,
    plateau: np.ndarray | None = None,
    arc: np.ndarray | None = None,
    moment: np.ndarray | None = None,
    heat: np.ndarray | None = None,
    step_years: float = 0.0,
) -> _StretchTransfer:
    """Share each rifted cell's stretched footprint (`stretch_share` of its area) out over its
    donor band -- the pre-existing cells within `K_NEIGHBOUR_ROWS_FOR_MASS_CONSERVATION` hops,
    weighted by donor area -- and work out what each donor loses and each rifted cell receives.

    A donor asked to cover `D` m^2 of new ground on top of its own area `a` thins by
    `a / (a + D)`; the volume that removes, `thickness * a * (1 - ratio)`, goes to the cells
    that asked, in proportion to how much each asked. Total volume is unchanged by
    construction. A rifted cell with no pre-existing cell in reach asks for nothing.

    A cratonic donor (`craton`, its cratonic thickness per node) is asked for only
    `1 - CRATON_STRETCH_RESISTANCE * strength` of its area share (with the strength
    weakened by plume heat for the heated fraction of the step, RFC 0007 #582);
    what it withholds is not
    shifted onto the other donors but left to the rifted cell's magmatic share
    (`withheld_area`), so the stretch concentrates in the younger crust beside a craton.
    Mobile cover (`cover`, its continental share `cover_material`) stretches with its column
    the same way."""
    areas = plate.node_areas_m2()
    preexisting_mask = np.ones(plate.node_count(), dtype=bool)
    preexisting_mask[inserted_indices] = False
    preexisting = np.flatnonzero(preexisting_mask)
    adjacency = _adjacency_matrix(plate).astype(float)
    reach = adjacency[rifted][:, preexisting]
    band = reach.copy()
    preexisting_adjacency = adjacency[preexisting][:, preexisting]
    for _ in range(K_NEIGHBOUR_ROWS_FOR_MASS_CONSERVATION - 1):
        reach = reach @ preexisting_adjacency
        band = band + reach
    # band_area_by_donor[c, d]: donor d's area if it is in rifted cell c's band, else 0.
    in_band = (band > 0).astype(float)
    band_area_by_donor = in_band.multiply(areas[preexisting][None, :]).tocsr()
    band_area = np.asarray(band_area_by_donor.sum(axis=1)).ravel()
    requested_area_by_cell = np.where(band_area > 0.0, stretch_share * areas[rifted], 0.0)
    willing = np.ones(len(preexisting))
    if craton is not None:
        # Plume heat weakens a cratonic donor's stretch resistance for the heated
        # fraction of the step (RFC 0007, #582); without heat (or without a step to
        # scale it by) this is exactly the unweakened strength.
        donor_strength = cratons.strength(craton[preexisting])
        if heat is not None and step_years > 0.0:
            donor_strength = cratons.heated_strength(craton[preexisting], heat[preexisting], step_years)
        willing = 1.0 - cratons.CRATON_STRETCH_RESISTANCE * donor_strength
    # requested_area[c, d]: footprint rifted cell c asks of donor d, in m^2.
    requested_area = csr_matrix(
        in_band.multiply((areas[preexisting] * willing)[None, :]).multiply(
            (requested_area_by_cell / np.where(band_area > 0.0, band_area, 1.0))[:, None]
        )
    )
    requested_area_by_donor = np.asarray(requested_area.sum(axis=0)).ravel()
    donor_area = areas[preexisting]
    thinning_ratio = donor_area / (donor_area + requested_area_by_donor)
    # share_of_donor[c, d]: the fraction of donor d's lost volume rifted cell c receives.
    share_of_donor = csr_matrix(
        requested_area.multiply((1.0 / np.where(requested_area_by_donor > 0.0, requested_area_by_donor, 1.0))[None, :])
    )

    lost_fraction = donor_area * (1.0 - thinning_ratio)
    lost_hc_volume = hc[preexisting] * lost_fraction
    lost_hm_volume = hm[preexisting] * donor_area * (1.0 - thinning_ratio)
    if plateau is None or arc is None or moment is None:
        received_plateau_volume = received_arc_volume = received_moment_volume = None
    else:
        lost_tracer = donor_area * (1.0 - thinning_ratio)
        received_plateau_volume = share_of_donor @ (plateau[preexisting] * lost_tracer)
        received_arc_volume = share_of_donor @ (arc[preexisting] * lost_tracer)
        received_moment_volume = share_of_donor @ (moment[preexisting] * lost_tracer)
    is_donor = requested_area_by_donor > 0.0
    return _StretchTransfer(
        donor_indices=preexisting[is_donor],
        donor_thinning_ratio=thinning_ratio[is_donor],
        received_hc_volume=share_of_donor @ lost_hc_volume,
        received_hm_volume=share_of_donor @ lost_hm_volume,
        received_continental_hc_volume=share_of_donor @ (lost_hc_volume * continental[preexisting]),
        withheld_area=requested_area_by_cell - np.asarray(requested_area.sum(axis=1)).ravel(),
        received_continental_material_volume=share_of_donor @ (
            continental_material[preexisting] * donor_area * (1.0 - thinning_ratio)
        ),
        received_cover_volume=None if cover is None else share_of_donor @ (cover[preexisting] * lost_fraction),
        received_cover_material_volume=None if cover_material is None else share_of_donor @ (cover_material[preexisting] * lost_fraction),
        received_plateau_volume=received_plateau_volume,
        received_arc_volume=received_arc_volume,
        received_moment_volume=received_moment_volume,
    )


def _open_rift(
    plate: "PlateWithSparseQuadPatch",
    world: QuadTectonicsHost,
    rng_index: int,
    inserted_indices: np.ndarray,
    rifted: np.ndarray,
    stretch_share: np.ndarray,
    years: float = 0.0,
) -> None:
    """Rift opening for this layer's `rifted` cells (node indices; `inserted_indices` is every
    cell this layer inserted, arc cells included). Each rifted cell covers `stretch_share` of
    its footprint by stretching the pre-existing cells behind it (`_allocate_stretch`), and
    the rest with the fresh magmatic column it was inserted with. Exactly volume-conserving.

    So a continental margin pulled apart thins into a widening band of stretched continental
    crust instead of losing it, and only once a column thins past `RIFT_CRITICAL_THICKNESS_M`
    does it erupt -- continental breakup or ridge accretion, through the same
    `_erupt_melted_nodes` path the column pass uses. Magmatic share is new crust from the
    mantle, as at any spreading ridge. A cell that is mostly magmatic is a vent: it starts a
    volcano lifecycle without changing its column."""
    cap_hc, cap_hm, max_z = _gravity_caps(plate)
    hc = plate.collect("crustal_thickness_m")
    hm = plate.collect("mantle_lithosphere_thickness_m")
    codes = plate.collect("crust_type_code")
    is_volcano = plate.collect("is_volcano")
    sources = volcano_sources.history({"is_volcano": is_volcano, "volcano_sources": plate.collect("volcano_sources")})
    remaining = plate.collect("volcano_active_years_remaining")
    elevation = plate.collect("elevation")
    reason = plate.collect("elev_change_reason")
    craton = plate.collect("craton_crust_m")
    material = plate.collect("continental_material_m")
    cover = plate.collect("mobile_cover_m")
    cover_material = plate.collect("mobile_cover_continental_m")
    heat = plate.collect("plume_heat_myr")
    plateau, arc, moment = terranes.plate_tracers(plate)
    continental = effective_is_continental_from_codes(codes, plate.crust_type == "continental")
    transfer = _allocate_stretch(
        plate, inserted_indices, rifted, stretch_share, hc, hm, continental, material, craton, cover, cover_material,
        plateau, arc, moment, heat=heat, step_years=years,
    )
    areas = plate.node_areas_m2()
    ledger = terranes.ensure_ledger(world) if world is not None else None

    # Donors: thin in place, erupting any column that thins through the rift threshold.
    donors, ratio = transfer.donor_indices, transfer.donor_thinning_ratio
    if len(donors):
        before = lithosphere.isostatic_elevation(
            hc[donors], hm[donors], lithosphere.node_crust_density(codes[donors], plate.crust_type),
            max_elevation_m=max_z,
        )
        # Hm floored at the lithosphere minimum: a donor too thin to melt through is never
        # reset, and repeated rifts would otherwise thin it without limit (issue #256).
        new_hc = hc[donors] * ratio
        new_hm = np.maximum(hm[donors] * ratio, lithosphere.MIN_MANTLE_LITHOSPHERE_THICKNESS_M)
        melting = (hc[donors] >= rheology.RIFT_CRITICAL_THICKNESS_M) & (new_hc < rheology.RIFT_CRITICAL_THICKNESS_M)
        sub_codes, sub_volcano, sub_remaining = codes[donors], is_volcano[donors], remaining[donors]
        material[donors] *= ratio
        # Buoyant-crust tracers thin with their donors and clear where a donor
        # melts through (RFC 0007, issue #581). The stretched share rides to the
        # rifted cells live, so it is never booked here: only the retained share
        # a melting donor's reset column destroys books to `reset_m3`.
        melt_donors = donors[melting]
        sources[melt_donors] |= volcano_sources.MELT
        for source, values in (("plume_head", plateau), ("arc", arc)):
            if np.any(melt_donors):
                reset_volume = float(np.dot(values[melt_donors] * ratio[melting], areas[melt_donors]))
                if reset_volume > 0.0 and ledger is not None:
                    terranes.record(ledger, source, "reset_m3", reset_volume)
                values[melt_donors] = 0.0
            values[donors] *= ratio
        moment[melt_donors] = 0.0
        moment[donors] *= ratio
        # A donor's mobile cover stretches with it (the rest goes to the rifted cells), and is
        # gone where it melted through.
        cover[donors] *= ratio
        cover_material[donors] *= ratio
        mobile_cover.record(world, "rift_reset_m3", float(np.dot(np.where(melting, cover[donors], 0.0), areas[donors])))
        cover[donors[melting]] = 0.0
        cover_material[donors[melting]] = 0.0
        hc_before_melting = new_hc.copy()
        _erupt_melted_nodes(world, plate.plate_id, rng_index + 1, new_hc, new_hm, sub_codes, sub_volcano, sub_remaining, melting, elevation[donors])
        donor_continental = effective_is_continental_from_codes(sub_codes, plate.crust_type == "continental")
        donor_juvenile = np.where(melting & donor_continental, np.maximum(new_hc - hc_before_melting, 0.0), 0.0)
        material[donors] += donor_juvenile
        continental_ledger.record(
            world,
            "juvenile_additions_m3",
            float(np.dot(donor_juvenile, plate.node_areas_m2()[donors])),
        )
        donor_oceanic = melting & ~donor_continental
        if np.any(donor_oceanic):
            removed = np.where(donor_oceanic, material[donors], 0.0)
            material[donors[donor_oceanic]] = 0.0
            continental_ledger.record(
                world, "rift_thinned_m3",
                float(np.dot(removed, plate.node_areas_m2()[donors])),
            )
        after = lithosphere.isostatic_elevation(
            new_hc, new_hm, lithosphere.node_crust_density(sub_codes, plate.crust_type),
            max_elevation_m=max_z,
        )
        elevation[donors] = np.clip(
            elevation[donors] + (after - before), lithosphere.MIN_ELEVATION_M, max_z,
        )
        hc[donors], hm[donors] = new_hc, new_hm
        codes[donors], is_volcano[donors], remaining[donors] = sub_codes, sub_volcano, sub_remaining
        reason[donors[melting]] = ELEV_CHANGE_VOLCANO
        # A donor's cratonic crust thins with it, and is gone where it melted through.
        thinned = np.where(melting, 0.0, craton[donors] * ratio)
        cratons.record(world, "rifted_stretch_m3", float(np.dot(craton[donors] - thinned, plate.node_areas_m2()[donors])))
        craton[donors] = thinned

    # Rifted cells: stretched crust received from behind plus the magmatic remainder.
    cell_area = plate.node_areas_m2()[rifted]
    magmatic_area = (1.0 - stretch_share) * cell_area + np.maximum(transfer.withheld_area, 0.0)
    cell_hc = (transfer.received_hc_volume + magmatic_area * hc[rifted]) / cell_area
    cell_hm = np.maximum(
        (transfer.received_hm_volume + magmatic_area * hm[rifted]) / cell_area, lithosphere.MIN_MANTLE_LITHOSPHERE_THICKNESS_M
    )
    mostly_continental = transfer.received_continental_hc_volume > 0.5 * cell_hc * cell_area
    cell_codes = np.where(mostly_continental, CRUST_TYPE_CONTINENTAL, CRUST_TYPE_OCEANIC).astype(codes.dtype)
    cell_material = transfer.received_continental_material_volume / cell_area
    # Rifted cells receive their donors' stretched buoyant crust with the same
    # shares; fresh magmatic crust carries none (RFC 0007, issue #581).
    cell_plateau = transfer.received_plateau_volume / cell_area
    cell_arc = transfer.received_arc_volume / cell_area
    cell_moment = transfer.received_moment_volume / cell_area
    magmatic_material = np.where(
        mostly_continental, magmatic_area * hc[rifted] / cell_area, 0.0
    )
    cell_material += magmatic_material
    cell_cover = transfer.received_cover_volume / cell_area
    cell_cover_material = transfer.received_cover_material_volume / cell_area
    cell_elevation = lithosphere.isostatic_elevation(
        cell_hc, cell_hm, lithosphere.node_crust_density(cell_codes, plate.crust_type),
        max_elevation_m=max_z,
    )
    melting = cell_hc < rheology.RIFT_CRITICAL_THICKNESS_M
    sub_volcano, sub_remaining = is_volcano[rifted], remaining[rifted]
    hc_before_melting = cell_hc.copy()
    _erupt_melted_nodes(world, plate.plate_id, rng_index, cell_hc, cell_hm, cell_codes, sub_volcano, sub_remaining, melting, cell_elevation)
    cell_continental = effective_is_continental_from_codes(cell_codes, plate.crust_type == "continental")
    melt_juvenile = np.where(melting & cell_continental, np.maximum(cell_hc - hc_before_melting, 0.0), 0.0)
    cell_material += melt_juvenile
    continental_ledger.record(
        world,
        "juvenile_additions_m3",
        float(np.dot(magmatic_material + melt_juvenile, cell_area)),
    )
    mobile_cover.record(world, "rift_reset_m3", float(np.dot(np.where(melting, cell_cover, 0.0), cell_area)))
    cell_cover = np.where(melting, 0.0, cell_cover)
    cell_cover_material = np.where(melting, 0.0, cell_cover_material)
    cell_oceanic = melting & ~cell_continental
    if np.any(cell_oceanic):
        removed = np.where(cell_oceanic, cell_material, 0.0)
        cell_material[cell_oceanic] = 0.0
        continental_ledger.record(
            world, "rift_thinned_m3", float(np.dot(removed, cell_area))
        )
    # This ignition records a mostly magmatic opening, not a thinning
    # threshold crossing like the column pass (#1415).
    opening = ~melting & (stretch_share < 0.5)
    _ignite_early_rift_volcanoes(world, plate.plate_id, rng_index, sub_volcano, sub_remaining, opening)
    sources[rifted[melting]] |= volcano_sources.MELT
    sources[rifted[opening]] |= volcano_sources.OPENING
    # A rifted cell that melts through resets, like a melted donor.
    if np.any(melting):
        for source, cell_values in (("plume_head", cell_plateau), ("arc", cell_arc)):
            reset_volume = float(np.dot(cell_values[melting], cell_area[melting]))
            if reset_volume > 0.0 and ledger is not None:
                terranes.record(ledger, source, "reset_m3", reset_volume)
        cell_plateau[melting] = 0.0
        cell_arc[melting] = 0.0
        cell_moment[melting] = 0.0
    hc[rifted], hm[rifted], codes[rifted] = cell_hc, cell_hm, cell_codes
    material[rifted] = cell_material
    plateau[rifted] += cell_plateau
    arc[rifted] += cell_arc
    moment[rifted] += cell_moment
    cover[rifted] = cell_cover
    cover_material[rifted] = np.minimum(cell_cover_material, cell_material)
    is_volcano[rifted], remaining[rifted] = sub_volcano, sub_remaining
    elevation[rifted] = lithosphere.isostatic_elevation(
        cell_hc, cell_hm, lithosphere.node_crust_density(cell_codes, plate.crust_type),
        max_elevation_m=max_z,
    )
    reason[rifted] = np.where(melting, ELEV_CHANGE_VOLCANO, np.where(stretch_share >= 0.5, ELEV_CHANGE_RIFT, ELEV_CHANGE_NEW_CRUST))
    plate.set_fields_on_plate(
        crustal_thickness_m=hc,
        mantle_lithosphere_thickness_m=hm,
        crust_type_code=codes,
        is_volcano=is_volcano,
        volcano_sources=sources,
        volcano_active_years_remaining=remaining,
        elevation=elevation,
        elev_change_reason=reason,
        craton_crust_m=craton,
        continental_material_m=material,
        mobile_cover_m=cover,
        mobile_cover_continental_m=np.minimum(cover_material, material),
    )
    _write_tracers(plate, plateau, arc, moment)


def _gap_cells_mostly_uncovered(
    plate: "PlateWithSparseQuadPatch", keys: np.ndarray, others: list
) -> np.ndarray:
    """Whether more than half of each candidate cell's sampled footprint is unclaimed."""
    keys = np.asarray(keys, dtype=np.int64).reshape(-1)
    if len(keys) == 0 or not others:
        return np.ones(len(keys), dtype=bool)
    face, level, i, j = unpack_cell_keys(keys)
    scale = np.left_shift(1, level)
    u, v = np.meshgrid(_GAP_FILL_SAMPLE_FRACTIONS, _GAP_FILL_SAMPLE_FRACTIONS, indexing="xy")
    u, v = u.ravel(), v.ravel()
    a = (i[:, None] + u) / scale[:, None]
    b = (j[:, None] + v) / scale[:, None]
    local = lattice_points(
        np.broadcast_to(face[:, None], a.shape).ravel(),
        a.ravel(),
        b.ravel(),
        plate._n,
    )
    world_points = geometry.to_world(plate.frame, local)
    covered = _contested_by_any(world_points, others).reshape(len(keys), len(u))
    return np.mean(~covered, axis=1) > 0.5


def fill_gap(
    world: QuadTectonicsHost, plate: "PlateWithSparseQuadPatch", gap_points: np.ndarray, others: list, spacing_rad: float, max_layers: int,
    years: float = 0.0,
) -> int:
    """Grow `plate` into the uncovered `gap_points` (world xyz) for `gaps.py`. The same
    frontier walk as boundary advance, from every boundary cell, restricted to cells whose centre lies within
    `COVERAGE_RADIUS_MULT` spacings of a gap point and that no plate in `others` contains.
    A 4x4 interior sample must also show that most of the candidate footprint is uncovered;
    checking only its centre lets a rotated neighbour already own most of the cell (#268).

    Unlike boundary advance there is no standoff from the neighbours' nodes. Advance keeps a
    new cell's centre `EXTEND_THRESHOLD_MULTIPLIER` spacings from them, which is what leaves
    a seam about one cell wide between two plates that stopped short of each other; gap
    filling is what closes it. `years` carries the step length so stretch donors behind the
    growth weaken with plume heat like any other rift advance (RFC 0007, #582); without it
    donors use unweakened strength. Returns how many cells were added."""
    if plate.node_count() == 0 or len(gap_points) == 0:
        return 0
    gap_tree = SpatialIndex(gap_points)
    coverage_radius_rad = COVERAGE_RADIUS_MULT * spacing_rad

    def claimable(keys: np.ndarray, world_pts: np.ndarray) -> np.ndarray:
        dist, _ = gap_tree.query(world_pts)
        near = dist <= coverage_radius_rad
        if np.any(near):
            near[near] &= _gap_cells_mostly_uncovered(plate, keys[near], neighbours)
        return near

    neighbours = plate.get_neighbours(others, threshold_rad=(max_layers + 1) * spacing_rad)
    n = plate.node_count()
    return grow_frontier(
        plate, world, np.ones(n, dtype=bool), np.zeros(n, dtype=bool), neighbours, spacing_rad,
        max_layers, max(1, 2 * len(gap_points)), claimable=claimable, standoff=False, years=years,
    )
