"""Lateral magma transport (GitHub issue #205, follow-up to #120's "Land fraction slowly
declines"). Everything that thickened crust then (`apply_convergent_deformation`, the line
engine's near-field ring, arc magmatism, delamination melt intrusion) either acted right at a
collision boundary or, at most, a fixed ~350 km ring on the *same* plate. Nothing transported mass from a plate actively being over-thickened by
collision to a plate (or a distant part of the same plate) losing land to stretching/thinning
elsewhere -- #120's own remaining land-loss driver.

This module is the transport/deposit half of the fix. The source half -- a small, continuous
skim of `apply_convergent_deformation`'s own strain increment at core convergent nodes,
diverted into a `MagmaParcel` instead of thickening the node in place -- lives in
`rheology.magma_export_strength_and_volume` (the mechanism reasoning, including why it's melt
and not diverted solid rock, is documented there) and is
wired in by `quad_tectonics.deform`, which appends parcels to
`world.pending_magma_parcels`.

Parcels are banked across steps (real magmatic transport is a slow cumulative process, in the
same 150-450 m/Myr rate range as every other magmatic-addition path in this codebase) and
processed here at a fixed cadence (see `MAGMA_TRANSPORT_INTERVAL_STEPS`, same reasoning and
cadence as `gaps.GAP_FILL_INTERVAL_STEPS`'s own whole-sphere pass) by `world.step_world`, at the
same point in the step `gaps.py`'s own whole-sphere pass runs -- after this step's topology
changes have already settled, so a deposit is never targeted at a line that subducts, splits,
or merges away in the same step it's written.

A parcel is deliberately index-free (`{origin_xyz, volume_m3, step_generated,
unplaced_cycles}`, no `(plate_id, line_index, node_index)` reference): its origin's own local
strength was already reduced in the same step it was generated, so nothing about a banked
parcel ever needs to be re-addressed on the mesh, and there is no plate/line handle that could
go stale across a merge/split while it waits to fire. `origin_xyz` is frozen at generation and
not updated for the plate motion of the (few) banked steps before this pass runs -- a small,
deliberate approximation relative to `MAGMA_TRANSPORT_RANGE_KM`'s >=1000 km scale.

Design discussion (mechanism, data structures, what existing constructs might be
simplified/removed once this lands) went through two full review rounds on GitHub issue #205
before settling on this shape (referred to as "v3" there); see that issue's own comment history
for the reasoning behind each individual choice below, most of which exists specifically to
close a gap an earlier draft's review caught:

- Destinations are continental nodes only (`elevation_lines.effective_is_continental_from_codes`
  -- the correct per-node type resolution, not a plate-level or Hc-threshold check, since a
  plate's nominal crust_type can diverge from what an individual node actually is).
- Weighted toward thinner-than-reference continental crust with an inverse-distance falloff --
  both because thin lithosphere is mechanically easier to breach and because it directly
  targets the exact nodes #120 identifies as the land-loss mechanism.
- One *global*, per-destination-node rate cap, resolved after every parcel's own candidate
  destinations for the step are gathered -- not a per-parcel/per-source cap. A per-source cap
  alone doesn't stop several unrelated collisions worldwide from each (validly, by their own
  local budget) piling onto the same globally-thinnest node, which is a different route back to
  GitHub issue #145's "unbounded reappearance concentrated on a small target set" regression
  that the line engine's delamination melt intrusion already had to fix once.
- The deposit uses the same before/after isostasy-*delta* idiom `quad_tectonics.deform`
  itself uses (see that method's own comment on why an elevation overwrite would silently
  launder/erase erosion history or existing transform debt already baked into a line's
  elevation), with per-node-resolved crust density (a destination can be a
  diverged-type patch, same reason the continental filter above is per-node not per-plate).
- Hc-only at both ends, no Hm coupling: this is genuinely mantle-derived melt (see
  `rheology.magma_export_strength_and_volume`'s own docstring for why), not relocated solid
  crust dragging its own mantle-lithosphere root along -- unlike suture accretion
  (quad_tectonics.py, see `lithosphere_plate.SUTURE_ACCRETION_SPREAD_NODES`), which is a
  different case (relocating an already-solid retreated column) and does couple Hm.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np
from scipy.spatial import cKDTree

from . import continental_ledger, lithosphere, planet, spatial_index, trace
from .elevation_lines import (
    ELEV_CHANGE_LATERAL_MAGMA,
    ELEV_CHANGE_MIN_DELTA_M,
    PLANET_RADIUS_KM,
    effective_is_continental_from_codes,
    line_spacing_rad,
)

try:
    import mantle_bloom_rust as _rust
except ImportError:
    _rust = None


if TYPE_CHECKING:
    from .world import World

# Cadence: a whole-sphere lattice/tree pass, cheap but not free -- same reasoning and same
# cadence as gaps.GAP_FILL_INTERVAL_STEPS, which world.step_world calls it alongside.
MAGMA_TRANSPORT_INTERVAL_STEPS = 4

# Starting sweep value only, not a physically-shared quantity: broad enough to carry collision
# melt well beyond the boundary, still regional rather than whole-continent/global. Tune with
# the same #120-style toggle-sweep methodology as rheology.MAGMA_EXPORT_FRACTION.
MAGMA_TRANSPORT_RANGE_KM = 1000.0

# Same order of magnitude as the arc-magmatic rate (rheology.ARC_MAGMATIC_HC_RATE_M_PER_MYR) --
# melt arriving faster than this can place it in one firing is not banked for later at that
# destination ("lost, not banked"). Applied once per
# destination *node*, not summed across the whole world -- each destination has exactly one
# ceiling, enforced once, however many parcels (from however many unrelated collisions)
# independently targeted it this firing.
MAGMA_DEPOSIT_RATE_M_PER_MYR = 300.0

# A parcel that can't find rate-cap headroom at any qualifying destination for this many
# transport-pass firings running is dropped rather than banked indefinitely -- same "arrives too
# fast/too congested to place, is lost, not banked forever" convention the per-node rate cap
# above uses within one firing, applied across firings.
MAGMA_PARCEL_MAX_AGE_CYCLES = 3

# A parcel with less than this much unplaced volume left is considered fully placed and
# dropped -- avoids keeping a parcel alive indefinitely over a floating-point dust remainder.
_NEGLIGIBLE_VOLUME_M3 = 1.0


@dataclass
class MagmaParcel:
    """One banked unit of exported convergent-boundary melt, not yet placed -- see module
    docstring for why this is deliberately index-free (no mesh address)."""

    origin_xyz: np.ndarray  # (3,) unit vector, frozen at generation
    volume_m3: float  # remaining unplaced volume
    step_generated: int  # diagnostic only -- nothing reads this back
    unplaced_cycles: int = 0  # consecutive transport-pass firings with zero placement


class _ContinentalNodeIndex:
    """Whole-sphere snapshot of every live continental node, addressable back to its own
    representation-neutral ``(plate_id, flat_index)`` surface address."""

    def __init__(
        self,
        xyz: np.ndarray,
        plate_id: np.ndarray,
        flat_index: np.ndarray,
        hc_m: np.ndarray,
        area_m2: np.ndarray,
    ) -> None:
        self._tree = None
        self.xyz = xyz
        self.plate_id = plate_id
        self.flat_index = flat_index
        self.hc_m = hc_m
        self.area_m2 = area_m2  # each node's `Plate.accounting_areas_m2`

    def __len__(self) -> int:
        return len(self.xyz)

    @property
    def tree(self):
        """Build the scipy tree only for the Python fallback (#1042)."""
        if self._tree is None and len(self.xyz):
            self._tree = cKDTree(self.xyz)
        return self._tree


def _build_continental_node_index(world: "World") -> _ContinentalNodeIndex:
    """Build a surface-order-addressable index, pre-filtered to continental nodes (this
    pass's destinations are never oceanic -- an oceanic destination is just ordinary seafloor
    volcanism, not the land-fraction fix this exists for)."""
    spacing_rad = line_spacing_rad(world.node_density)
    xyz_chunks, plate_id_chunks, flat_index_chunks, hc_chunks, area_chunks = [], [], [], [], []
    for plate in world.plates:
        own_points, _ = plate.all_points_and_elevation()
        if len(own_points) == 0:
            continue
        plate_is_continental = plate.crust_type == "continental"
        crust_codes = plate.collect("crust_type_code")
        hc = plate.collect("crustal_thickness_m")
        is_continental = effective_is_continental_from_codes(crust_codes, plate_is_continental)
        if not np.any(is_continental):
            continue
        xyz_chunks.append(own_points[is_continental])
        plate_id_chunks.append(np.full(int(np.count_nonzero(is_continental)), plate.plate_id))
        flat_index_chunks.append(np.flatnonzero(is_continental))
        hc_chunks.append(hc[is_continental])
        area_chunks.append(plate.accounting_areas_m2(spacing_rad)[is_continental])
    if not xyz_chunks:
        return _ContinentalNodeIndex(np.zeros((0, 3)), np.zeros(0, dtype=int), np.zeros(0, dtype=int), np.zeros(0), np.zeros(0))
    return _ContinentalNodeIndex(
        np.concatenate(xyz_chunks, axis=0),
        np.concatenate(plate_id_chunks),
        np.concatenate(flat_index_chunks),
        np.concatenate(hc_chunks),
        np.concatenate(area_chunks),
    )


def _weighted_destination_pairs(
    parcel_origins_xyz: np.ndarray, dest_index: _ContinentalNodeIndex, range_rad: float,
    planet_radius_km: float = PLANET_RADIUS_KM,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Every (parcel, destination) pair within `range_rad` with nonzero weight, as three flat
    arrays `(parcel_idx, dest_idx, weight)` -- weight is thinness-relative-to-reference
    (`REFERENCE_HC_CONTINENTAL_M - hc`, floored at 0) times a linear inverse-distance falloff to
    zero at `MAGMA_TRANSPORT_RANGE_KM`. Distance is the plain cKDTree chord distance over
    unit-sphere points, times `PLANET_RADIUS_KM`; at this regional scale the chord/arc error is
    well under 1%."""
    # Use the same scipy distance rounding probed by the shared index. If Rust is
    # disabled, absent, or stale, retain the original scipy implementation (#1042).
    kernel = getattr(_rust, "magma_destination_pairs_rs", None)
    if kernel is not None and spatial_index.RUST_AVAILABLE:
        return kernel(
            np.ascontiguousarray(parcel_origins_xyz, dtype=np.float64),
            np.ascontiguousarray(dest_index.xyz, dtype=np.float64),
            np.ascontiguousarray(dest_index.hc_m, dtype=np.float64),
            range_rad, float(planet_radius_km), MAGMA_TRANSPORT_RANGE_KM,
            lithosphere.REFERENCE_HC_CONTINENTAL_M, spatial_index.FUSED,
        )

    origin_tree = cKDTree(parcel_origins_xyz)
    candidates = origin_tree.query_ball_tree(dest_index.tree, range_rad)

    parcel_idx_chunks, dest_idx_chunks, weight_chunks = [], [], []
    for p, dest_candidates in enumerate(candidates):
        if not dest_candidates:
            continue
        # The native radius query returns ascending indices; use that same order for
        # the sequential parcel and destination reductions on both paths (#1042).
        dest_candidates = np.sort(np.asarray(dest_candidates))
        dist_km = np.linalg.norm(parcel_origins_xyz[p] - dest_index.xyz[dest_candidates], axis=1) * float(planet_radius_km)
        thinness = np.clip(lithosphere.REFERENCE_HC_CONTINENTAL_M - dest_index.hc_m[dest_candidates], 0.0, None)
        falloff = np.clip(1.0 - dist_km / MAGMA_TRANSPORT_RANGE_KM, 0.0, 1.0)
        weight = thinness * falloff
        keep = weight > 0.0
        if not np.any(keep):
            continue
        parcel_idx_chunks.append(np.full(int(np.count_nonzero(keep)), p))
        dest_idx_chunks.append(dest_candidates[keep])
        weight_chunks.append(weight[keep])

    if not parcel_idx_chunks:
        return np.zeros(0, dtype=int), np.zeros(0, dtype=int), np.zeros(0)
    return np.concatenate(parcel_idx_chunks), np.concatenate(dest_idx_chunks), np.concatenate(weight_chunks)


def _allocate_magma(
    parcel_idx, dest_idx, weight, parcel_volume, dest_index, banked_myr,
    max_hc: float = lithosphere.MAX_CRUSTAL_THICKNESS_M,
):
    """Allocate melt in pair order, enforcing each destination's shared cap and headroom.

    Bound the promised placement by the same crust ceiling used by the actual write, so
    unplaceable melt stays in the parcel instead of disappearing from its mass account (#205).
    """
    cap_hc = max(MAGMA_DEPOSIT_RATE_M_PER_MYR * banked_myr, 0.0)
    kernel = getattr(_rust, "magma_allocate_rs", None)
    # NumPy propagates NaNs through clipping and minimum; Rust's f64 min/max do not.
    # Keep malformed inputs on the authoritative Python path (#1042).
    valid = (
        np.isfinite(cap_hc)
        and all(np.isfinite(a).all() for a in (weight, parcel_volume, dest_index.area_m2, dest_index.hc_m))
        and np.all(weight > 0.0)
        and np.all(parcel_volume >= 0.0)
        and np.all(dest_index.area_m2 > 0.0)
    )
    if kernel is not None and spatial_index.RUST_AVAILABLE and valid:
        return kernel(
            np.ascontiguousarray(parcel_idx, dtype=np.int64), np.ascontiguousarray(dest_idx, dtype=np.int64),
            np.ascontiguousarray(weight, dtype=np.float64), np.ascontiguousarray(parcel_volume, dtype=np.float64),
            np.ascontiguousarray(dest_index.area_m2, dtype=np.float64), np.ascontiguousarray(dest_index.hc_m, dtype=np.float64),
            cap=cap_hc, max_hc=float(max_hc),
        )
    sums = np.zeros(len(parcel_volume))
    np.add.at(sums, parcel_idx, weight)
    area = dest_index.area_m2[dest_idx]
    requested = parcel_volume[parcel_idx] * (weight / sums[parcel_idx]) / area
    totals = np.zeros(len(dest_index))
    np.add.at(totals, dest_idx, requested)
    headroom = np.clip(float(max_hc) - dest_index.hc_m, 0.0, None)
    realized = np.minimum(np.minimum(totals, cap_hc), headroom)
    safe_total = np.where(totals > 0.0, totals, 1.0)
    ratio = np.where(totals > 0.0, realized / safe_total, 0.0)
    placed = np.zeros(len(parcel_volume))
    np.add.at(placed, parcel_idx, (requested * ratio[dest_idx]) * area)
    return placed, realized


@trace.traced("Moving magma", trace.PLATES, user=True)
def run_magma_transport(world: "World", banked_myr: float) -> list[str]:
    """Resolve every banked `world.pending_magma_parcels` entry against the current whole-sphere
    continental-node set, apply one global per-destination-node rate cap, scatter-write the
    realized deposits, and update `world.pending_magma_parcels` in place (partial placements
    keep their remaining volume banked; fully-placed or stale parcels are dropped -- see module
    docstring / `MAGMA_PARCEL_MAX_AGE_CYCLES`). Returns event strings for `world.log_event`;
    a no-op (returns `[]`, mutates nothing) when there are no pending parcels."""
    continental_ledger.ensure_initialized(world)
    parcels = world.pending_magma_parcels
    if not parcels:
        return []

    dest_index = _build_continental_node_index(world)
    if len(dest_index) == 0:
        # Nothing to deposit onto at all -- every parcel just ages a cycle.
        for parcel in parcels:
            parcel.unplaced_cycles += 1
        world.pending_magma_parcels = [p for p in parcels if p.unplaced_cycles < MAGMA_PARCEL_MAX_AGE_CYCLES]
        return []

    radius_km = planet.radius_km(world)
    range_rad = MAGMA_TRANSPORT_RANGE_KM / radius_km

    parcel_origins = np.array([p.origin_xyz for p in parcels])
    parcel_volume = np.array([p.volume_m3 for p in parcels])
    parcel_idx, dest_idx, weight = _weighted_destination_pairs(
        parcel_origins, dest_index, range_rad, planet_radius_km=radius_km,
    )

    placed_per_parcel = np.zeros(len(parcels))
    n_deposited = 0
    total_deposited_m = 0.0

    if len(parcel_idx) > 0:
        # A destination has one cap across all parcels, bounded by its remaining crust
        # headroom so reported placement always matches the actual write (#205).
        gravity = float(getattr(world.plates[0], "surface_gravity_m_s2", lithosphere.GRAVITY_M_S2)) if world.plates else lithosphere.GRAVITY_M_S2
        max_hc = lithosphere.max_crustal_thickness_m(gravity)
        placed_per_parcel, realized_at_dest = _allocate_magma(
            parcel_idx, dest_idx, weight, parcel_volume, dest_index, banked_myr, max_hc=max_hc,
        )

        deposit_mask = realized_at_dest > 0.0
        n_deposited = int(np.count_nonzero(deposit_mask))
        total_deposited_m = float(np.sum(realized_at_dest[deposit_mask]))
        if n_deposited > 0:
            _scatter_write_deposits(world, dest_index, deposit_mask, realized_at_dest)

    new_parcels: list[MagmaParcel] = []
    for i, parcel in enumerate(parcels):
        remaining = max(parcel_volume[i] - placed_per_parcel[i], 0.0)
        parcel.unplaced_cycles = 0 if placed_per_parcel[i] > 0.0 else parcel.unplaced_cycles + 1
        if remaining <= _NEGLIGIBLE_VOLUME_M3:
            continue  # fully placed -- done
        if parcel.unplaced_cycles >= MAGMA_PARCEL_MAX_AGE_CYCLES:
            continue  # stale -- couldn't find headroom for MAGMA_PARCEL_MAX_AGE_CYCLES firings running
        parcel.volume_m3 = remaining
        new_parcels.append(parcel)
    world.pending_magma_parcels = new_parcels

    if n_deposited == 0:
        return []
    return [f"Lateral magma transport deposited {total_deposited_m:.0f} m of crust across {n_deposited} nodes."]


def _scatter_write_deposits(
    world: "World", dest_index: _ContinentalNodeIndex, deposit_mask: np.ndarray, realized_at_dest: np.ndarray
) -> None:
    """Group deposits by plate and write through the representation-neutral surface API.

    Reuses `deform()`'s own
    before/after isostasy-delta idiom (see module docstring) -- never a raw isostasy overwrite,
    which would silently erase erosion history or existing unbacked-relief debt already baked
    into a line's elevation."""
    plates_by_id = {plate.plate_id: plate for plate in world.plates}
    deposit_indices = np.flatnonzero(deposit_mask)

    groups: dict[int, list[tuple[int, float]]] = {}
    for d in deposit_indices:
        key = int(dest_index.plate_id[d])
        groups.setdefault(key, []).append((int(dest_index.flat_index[d]), float(realized_at_dest[d])))

    for plate_id, entries in groups.items():
        plate = plates_by_id.get(plate_id)
        if plate is None:
            continue  # defensive -- shouldn't happen, this pass runs after topology settles
        node_idx = np.array([e[0] for e in entries])
        delta_hc = np.array([e[1] for e in entries])

        hc = plate.collect("crustal_thickness_m").copy()
        hm = plate.collect("mantle_lithosphere_thickness_m")
        rho_c = lithosphere.node_crust_density(plate.collect("crust_type_code")[node_idx], plate.crust_type)
        gravity = float(getattr(plate, "surface_gravity_m_s2", lithosphere.GRAVITY_M_S2))
        max_hc = lithosphere.max_crustal_thickness_m(gravity)
        max_z = lithosphere.max_elevation_m(gravity)
        elevation_before = lithosphere.isostatic_elevation(
            hc[node_idx], hm[node_idx], rho_c, max_elevation_m=max_z,
        )
        old_hc_touched = hc[node_idx].copy()
        new_hc_touched = np.minimum(old_hc_touched + delta_hc, max_hc)
        elevation_after = lithosphere.isostatic_elevation(
            new_hc_touched, hm[node_idx], rho_c, max_elevation_m=max_z,
        )
        hc[node_idx] = new_hc_touched

        elevation = plate.collect("elevation").copy()
        new_elevation_touched = np.clip(
            elevation[node_idx] + (elevation_after - elevation_before),
            lithosphere.MIN_ELEVATION_M, max_z,
        )
        moved = np.abs(new_elevation_touched - elevation[node_idx]) >= ELEV_CHANGE_MIN_DELTA_M
        elevation[node_idx] = new_elevation_touched

        reason = plate.collect("elev_change_reason").copy()
        reason[node_idx[moved]] = ELEV_CHANGE_LATERAL_MAGMA

        plate.set_fields_on_plate(crustal_thickness_m=hc, elevation=elevation, elev_change_reason=reason)
        material_delta = np.zeros(plate.node_count())
        material_delta[node_idx] = new_hc_touched - old_hc_touched
        continental_ledger.add_material_thickness(
            world, plate, material_delta, "remelted_relaminated_returns_m3"
        )
