"""Cross-plate merge for `PlateWithSparseQuadPatch` plates (issue #228 Phase 4).

The retired line engine fused two plates by resampling both node clouds onto a fresh lattice
in the surviving plate's frame, carrying only Hc/Hm by nearest neighbour and re-deriving
elevation. Nearest-neighbour sampling at a constant nominal node area can't conserve volume,
and the resample discarded every other field.

Quad plates keep the surviving plate's cells and IDs as they are and remap the absorbed plate
onto that plate's lattice by exact area:

- **Frame remap.** Each absorbed cell is split into `MERGE_REMAP_SUBSAMPLES`^2 sub-cells on
  its own lattice, whose exact solid angles sum to the cell's own area. Each sub-cell centre
  is carried through world space into the surviving plate's local frame and located on its
  lattice. The sub-cell areas form the overlap weights between absorbed and surviving cells.
- **Territory.** An empty surviving-lattice cell becomes active when absorbed sub-cells cover
  at least `NEW_CELL_MIN_COVERAGE` of its exact area, no part of it lies in a third plate's
  cell (sampled at `FOOTPRINT_SAMPLES_PER_SIDE`), and it isn't closer to some third plate's
  node than to either fusing plate's (the Voronoi exclusivity the line merge uses).
- **Transfer.** A new cell takes the area-weighted remap of the sub-cells inside it. For
  extensive fields that's the mean thickness, so a partly covered boundary cell isn't left
  thin. The volume of sub-cells whose cell wasn't activated, plus the coverage difference,
  is restored by one ratio per field across the new cells, so Hc/Hm and every other
  extensive field are conserved exactly by cell area. Where the absorbed plate overlapped
  the surviving one (the suture), its volume stacks onto the surviving column, with Hc
  capped at `SUTURE_ACCRETION_MAX_HC_M` as in the line merge. Hc stacked past the cap is
  placed like suture crust, through `quad_tectonics._place_suture_crust`, with its share of
  continental material (issue #276); only what that can't place, and Hm past its own
  ceiling, leave. Every other field follows its
  `surface_fields.RemapClass`, with the same rules `coarsen_cells` uses; on a suture cell
  both plates' values combine that way, the survivor's weighted by its own cell area.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING

import numpy as np
from scipy.spatial import cKDTree

from . import volcano_sources
from . import cratons, geometry, lithosphere, terranes
from .elevation_lines import CRUST_TYPE_CONTINENTAL, CRUST_TYPE_INHERIT, CRUST_TYPE_OCEANIC
from .lithosphere_plate import SUTURE_ACCRETION_MAX_HC_M
from .surface_fields import CRATON_UNFORMED_YEARS, SURFACE_FIELDS, RemapClass, majority_history

if TYPE_CHECKING:
    from .sparse_quad_patch import PlateWithSparseQuadPatch
    from .world import World

# Sub-cells per absorbed-cell side for the frame remap. Conservation doesn't depend on it
# (the sub-cell areas sum to each cell's exact area whatever the count); it sets how finely
# partial coverage of a surviving-lattice cell is resolved -- 1/16 of a cell at 4.
MERGE_REMAP_SUBSAMPLES = 4

# Fraction of an empty surviving-lattice cell's exact area the absorbed plate must cover for
# the cell to become part of the merged plate. A half keeps the merged footprint's area close
# to the absorbed plate's: the two lattices are rotated against each other, so boundary cells
# are partly covered, and those under half cover give their share to a neighbour instead.
NEW_CELL_MIN_COVERAGE = 0.5

# Sample intervals per side of a candidate cell's footprint, corners and edges included, for
# the third-plate check. A neighbour's cell reaching less than 1/8 of a cell into a candidate
# between two samples can go unseen; at 8, that's ~81 points a candidate (issue #344).
FOOTPRINT_SAMPLES_PER_SIDE = 8

# Inset of the footprint samples from the cell's own edges, in cell units, so a point on an
# edge isn't read as the neighbouring lattice cell's.
FOOTPRINT_EDGE_INSET = 1e-6


def merge(
    keep: "PlateWithSparseQuadPatch",
    absorb: "PlateWithSparseQuadPatch",
    other_points_xyz: np.ndarray,
    other_plates: Sequence["PlateWithSparseQuadPatch"] = (),
    world: "World | None" = None,
) -> None:
    """Fuse `absorb` into `keep` in place: `keep`'s frame, cells, and cell IDs survive, and
    `absorb`'s territory and fields are remapped onto `keep`'s lattice by exact area (see the
    module docstring). `other_points_xyz` are every other live plate's nodes (world xyz),
    which `keep` doesn't grow over; nor does it grow into any of `other_plates`' cells. With
    `world`, the cells the suture welds are marked as belt (RFC 0009). The caller chooses
    the survivor: collision merges keep the lower plate ID, while forced overlap merges keep
    the plate with more nodes. The retained plate's rate can therefore be either faster
    or slower than the absorbed plate's rate until the next solve (RFC 0012, #547).

    Plate motion is solved from the merged plate's new loads on the next motion pass; this
    topology change transfers material but does not assign a rate (RFC 0012, #547)."""
    if absorb.node_count():
        welded = _transfer(keep, absorb, np.asarray(other_points_xyz, dtype=float).reshape(-1, 3), other_plates)
        if world is not None:
            cratons.mark_belt(world, keep, welded)
    keep.reset_age()


def subsample_cells(plate: "PlateWithSparseQuadPatch", per_side: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(source node, local centre, exact area in m^2) of each of `per_side`^2 sub-cells per
    active cell, on the plate's own lattice. Each cell's sub-cell areas are normalised to sum
    to its `node_areas_m2` exactly, so any partition of the sub-cells partitions the plate's
    area (and hence its volume) with no residual beyond floating-point summation."""
    from .sparse_quad_patch import cell_areas_sr, lattice_points, unpack_cell_keys

    face, level, i, j = unpack_cell_keys(plate.cell_keys)
    count = per_side * per_side
    da, db = (offset.ravel() for offset in np.meshgrid(np.arange(per_side), np.arange(per_side), indexing="ij"))
    source = np.repeat(np.arange(len(face)), count)
    sub_face = face[source]
    sub_level = level[source]
    sub_i = i[source] * per_side + np.tile(da, len(face))
    sub_j = j[source] * per_side + np.tile(db, len(face))
    local = np.zeros((len(source), 3))
    area = np.zeros(len(source))
    for lev in np.unique(sub_level):
        at = sub_level == lev
        resolution = plate.cells_per_edge * (1 << int(lev)) * per_side
        local[at] = lattice_points(sub_face[at], sub_i[at] + 0.5, sub_j[at] + 0.5, resolution)
        area[at] = cell_areas_sr(sub_i[at], sub_j[at], resolution) * plate.planet_radius_m**2
    area *= (plate.node_areas_m2() / np.bincount(source, weights=area, minlength=len(face)))[source]
    return source, local, area


def _free_cell_keys(plate: "PlateWithSparseQuadPatch", local: np.ndarray) -> np.ndarray:
    """For local points in no active leaf of `plate`: the coarsest lattice cell containing
    each that overlaps no active leaf. Level 0 unless the plate is refined nearby; at the
    deepest active level it always exists, since the point isn't in any active leaf there."""
    from .sparse_quad_patch import locate_cells, pack_cell_keys, unpack_cell_keys

    keys = np.full(len(local), -1, dtype=np.int64)
    max_level = int(unpack_cell_keys(plate.cell_keys)[1].max(initial=0))
    for lev in range(max_level + 1):
        todo = np.flatnonzero(keys < 0)
        if not len(todo):
            break
        face, i, j = locate_cells(local[todo], plate.cells_per_edge * (1 << lev))
        candidate = pack_cell_keys(face, i, j, lev)
        free = ~plate._overlaps_active(candidate)
        keys[todo[free]] = candidate[free]
    return keys


def _on_other_plates(
    keep: "PlateWithSparseQuadPatch",
    absorb: "PlateWithSparseQuadPatch",
    keys: np.ndarray,
    other_points_xyz: np.ndarray,
    other_plates: Sequence["PlateWithSparseQuadPatch"],
) -> np.ndarray:
    """Per candidate cell of `keep`'s lattice: whether it belongs to some third plate, so the
    merge mustn't activate it. A cell does if its centre is nearer a node in `other_points_xyz`
    than either fusing plate's, or if any part of its footprint lies in one of `other_plates`."""
    blocked = np.zeros(len(keys), dtype=bool)
    if len(other_points_xyz):
        centres = geometry.to_world(keep.frame, keep.cell_centres_local(keys))
        own = np.concatenate([keep.all_points_and_elevation()[0], absorb.all_points_and_elevation()[0]])
        own_dist, _ = cKDTree(own).query(centres)
        other_dist, _ = cKDTree(other_points_xyz).query(centres)
        blocked |= other_dist < own_dist
    # A quad plate's cells are its territory, whichever node is nearest. Where `absorb` already
    # overlapped a third plate, its own nodes win the distance test above, and the rotated
    # lattice put new cells' centres inside that plate; a cell centred just outside can still
    # lie across its edge. So no part of a new cell's footprint may be in a third plate
    # (issue #344).
    if other_plates:
        footprint = _footprint_points(keep, keys).reshape(-1, 3)
        for other in other_plates:
            blocked |= other.contains_batch(footprint).reshape(len(keys), -1).any(axis=1)
    return blocked


def _footprint_points(plate: "PlateWithSparseQuadPatch", keys: np.ndarray) -> np.ndarray:
    """World points sampling each of `keys`' (not necessarily active) cells on `plate`'s
    lattice, edges and corners included: shape (len(keys), (FOOTPRINT_SAMPLES_PER_SIDE + 1)^2, 3)."""
    from .sparse_quad_patch import lattice_points, unpack_cell_keys

    face, level, i, j = unpack_cell_keys(keys)
    offsets = np.linspace(FOOTPRINT_EDGE_INSET, 1.0 - FOOTPRINT_EDGE_INSET, FOOTPRINT_SAMPLES_PER_SIDE + 1)
    da, db = (offset.ravel() for offset in np.meshgrid(offsets, offsets, indexing="ij"))
    count = len(da)
    local = np.zeros((len(keys), count, 3))
    for lev in np.unique(level):
        at = level == lev
        local[at] = lattice_points(
            face[at, None], i[at, None] + da, j[at, None] + db, plate.cells_per_edge * (1 << int(lev))
        )
    return geometry.to_world(plate.frame, local.reshape(-1, 3)).reshape(len(keys), count, 3)


def _explicit_codes(codes: np.ndarray, crust_type: str) -> np.ndarray:
    """`crust_type_code` with CRUST_TYPE_INHERIT resolved against the owning plate's type."""
    inherited = CRUST_TYPE_CONTINENTAL if crust_type == "continental" else CRUST_TYPE_OCEANIC
    return np.where(codes == CRUST_TYPE_INHERIT, inherited, codes).astype(codes.dtype)


def _place_craton_on_new_cells(
    values: np.ndarray,
    hc: np.ndarray,
    sub_area: np.ndarray,
    target: np.ndarray,
    orphan: np.ndarray,
    is_new: np.ndarray,
    mapped_area: np.ndarray,
    target_area: np.ndarray,
    hc_new_values: np.ndarray,
    added: np.ndarray,
    cap_hc: float = SUTURE_ACCRETION_MAX_HC_M,
) -> tuple[np.ndarray, np.ndarray]:
    """Keep craton local on new cells; use host-column headroom for any orphaned share."""
    n = len(target_area)
    mapped = ~orphan
    hc_volume = np.bincount(target[mapped], weights=(hc * sub_area)[mapped], minlength=n)
    hc_mean = np.divide(hc_volume, mapped_area, out=np.zeros(n), where=mapped_area > 0.0)
    hc_placed = float(np.dot(hc_mean[is_new], target_area[is_new]))
    hc_owed = float(np.sum(hc_volume[is_new])) + float(np.sum((hc * sub_area)[orphan]))
    hc_ratio = hc_owed / hc_placed if hc_placed > 0.0 else 0.0

    craton_volume = np.bincount(target[mapped], weights=(values * sub_area)[mapped], minlength=n)
    craton_mean = np.divide(
        craton_volume, mapped_area, out=np.zeros(n), where=mapped_area > 0.0
    )
    host_hc = np.clip(
        hc_new_values,
        lithosphere.MIN_CRUSTAL_THICKNESS_M,
        float(cap_hc),
    )
    new_values = np.minimum(craton_mean * hc_ratio, host_hc)
    owed = float(np.sum(craton_volume[is_new])) + float(np.sum((values * sub_area)[orphan]))
    placed = float(np.dot(new_values[is_new], target_area[is_new]))
    if placed > owed and placed > 0.0:
        # Hc can need a larger coverage correction than this patchy craton field. Keep the
        # local pattern, but don't create craton volume when that correction over-restores it.
        new_values[is_new] *= owed / placed
        placed = owed
    leftover = max(owed - placed, 0.0)

    supported = is_new & (craton_mean > 0.0)
    headroom = np.maximum(host_hc - new_values, 0.0)
    capacity = float(np.dot(headroom[supported], target_area[supported]))
    if leftover > 0.0 and capacity > 0.0:
        fill = min(leftover / capacity, 1.0)
        new_values[supported] += fill * headroom[supported]
    return new_values, added


def _date_new_plateau(
    moments: np.ndarray,
    plateau: np.ndarray,
    extensive: Callable[[np.ndarray], tuple[np.ndarray, np.ndarray]],
    sub_area: np.ndarray,
    target: np.ndarray,
    orphan: np.ndarray,
    is_new: np.ndarray,
    target_area: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """`extensive` for the plateau's emplacement moment (issue #838). Restoring the moment
    by its own ratio could date a partly covered cell later than any contributor. Instead
    each new cell takes its own mapped material, and the coverage it is topped up by comes
    from the other cells and the orphans at their mixed time."""
    mapped_new = ~orphan & is_new[target]
    volume = np.bincount(target[mapped_new], weights=(plateau * sub_area)[mapped_new], minlength=len(is_new))[is_new]
    if not np.any(volume > 0.0):  # `extensive` stacked both on the same nearest cells
        return extensive(moments)
    # Existing cells take only their own sub-cells; the orphans are dated onto the new
    # cells below. `extensive` would choose its branch from the moment, which is zero for
    # material dated 0, and count the orphans twice.
    mapped = np.bincount(target[~orphan], weights=(moments * sub_area)[~orphan], minlength=len(is_new))
    added = np.where(is_new, 0.0, mapped) / target_area
    new_moments = np.zeros(len(is_new))
    moment = np.bincount(target[mapped_new], weights=(moments * sub_area)[mapped_new], minlength=len(is_new))[is_new]
    new_plateau, _ = extensive(plateau)
    dated, _, _ = terranes.allocate_buoyant_moment(
        np.append(volume, np.sum((plateau * sub_area)[orphan])),
        np.append(moment, np.sum((moments * sub_area)[orphan])),
        new_plateau[is_new] * target_area[is_new],
        np.arange(len(volume)),
    )
    new_moments[is_new] = dated / target_area[is_new]
    return new_moments, added


def _transfer_fields(plate, names):
    fields = {name: plate.collect(name) for name in names}
    if "volcano_sources" in fields:
        fields["volcano_sources"] = volcano_sources.history(fields)
    return fields


def _transfer(
    keep: "PlateWithSparseQuadPatch",
    absorb: "PlateWithSparseQuadPatch",
    other_points_xyz: np.ndarray,
    other_plates: Sequence["PlateWithSparseQuadPatch"] = (),
) -> np.ndarray:
    """Remap `absorb` onto `keep` in place and return welded cells: those stacked at the
    suture and those the stacking overflow was placed on (`merge` marks them as belt)."""
    gravity = float(getattr(keep, "surface_gravity_m_s2", lithosphere.GRAVITY_M_S2))
    scale = lithosphere.crust_cap_gravity_scale(gravity)
    cap_hc = SUTURE_ACCRETION_MAX_HC_M * scale
    cap_hm = lithosphere.MAX_MANTLE_LITHOSPHERE_THICKNESS_M * scale
    max_z = lithosphere.max_elevation_m(gravity)
    source, absorb_local, sub_area = subsample_cells(absorb, MERGE_REMAP_SUBSAMPLES)
    sub_world = geometry.to_world(absorb.frame, absorb_local)
    sub_local = geometry.to_local(keep.frame, sub_world)

    # Sub-cells under an existing `keep` leaf (the suture) versus open lattice.
    in_keep = keep._leaf_key_at(sub_local)
    fresh = in_keep < 0
    candidate = _free_cell_keys(keep, sub_local[fresh])
    cell_keys, cell_of = np.unique(candidate, return_inverse=True)
    coverage = np.bincount(cell_of, weights=sub_area[fresh], minlength=len(cell_keys))
    chosen = coverage >= NEW_CELL_MIN_COVERAGE * _cell_areas_m2(keep, cell_keys)
    if (len(other_points_xyz) or other_plates) and np.any(chosen):
        at = np.flatnonzero(chosen)
        chosen[at[_on_other_plates(keep, absorb, cell_keys[at], other_points_xyz, other_plates)]] = False

    old_keys = keep.cell_keys.copy()
    old_fields = _transfer_fields(keep, _materialised(keep, absorb))
    inserted = keep.insert_cells(cell_keys[chosen])
    new_keys = cell_keys[chosen][inserted]

    # Target node (in the merged order) of every sub-cell. Orphans -- sub-cells of an open
    # cell that wasn't activated -- are given the nearest cell, but only their extensive volume
    # is used (see `extensive` below); values are remapped from mapped sub-cells alone.
    target = np.full(len(source), -1, dtype=np.int64)
    target[~fresh] = keep._index_of_keys(in_keep[~fresh])
    target[fresh] = keep._index_of_keys(candidate)
    orphan = target < 0
    if np.any(orphan):
        _, nearest = cKDTree(keep.surface_nodes().local_xyz).query(sub_local[orphan])
        target[orphan] = nearest
    mapped = ~orphan

    n = keep.node_count()
    is_new = np.isin(keep.cell_keys, new_keys)
    old_index = np.searchsorted(old_keys, keep.cell_keys[~is_new])
    target_area = keep.node_areas_m2()
    mapped_area = np.bincount(target[mapped], weights=sub_area[mapped], minlength=n)

    absorb_fields = _transfer_fields(absorb, old_fields)
    absorb_fields["crust_type_code"] = _relative_codes(
        _explicit_codes(absorb_fields["crust_type_code"], absorb.crust_type), keep.crust_type
    )

    def summed(values: np.ndarray, weights: np.ndarray, among: np.ndarray = mapped) -> np.ndarray:
        """Per merged node, sum of `weights * values` over the sub-cells `among` it receives."""
        return np.bincount(target[among], weights=(weights * values)[among], minlength=n)

    def weighted_mean(values: np.ndarray, weights: np.ndarray) -> np.ndarray:
        total = summed(np.ones(len(values)), weights)
        return np.divide(summed(values, weights), total, out=np.zeros(n), where=total > 0.0)

    def extensive(values: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """(value on new cells, thickness added to existing cells) for an extensive field.
        A suture cell stacks the volume of the sub-cells under it. A new cell takes the
        area-weighted mean of its own sub-cells, so a boundary cell that is only partly
        covered isn't left thin; the orphans' volume and that coverage difference are then
        restored by one ratio across the new cells, which makes the total exact without
        putting stray volume in any one cell. With no new cell to take it, orphan volume
        stacks onto the nearest cell instead."""
        volume = summed(values, sub_area)
        added = np.where(is_new, 0.0, volume) / target_area
        mean = np.divide(volume, mapped_area, out=np.zeros(n), where=mapped_area > 0.0)
        placed = float(np.sum((mean * target_area)[is_new]))
        owed = float(np.sum(volume[is_new])) + float(np.sum((values * sub_area)[orphan]))
        if placed > 0.0:
            return mean * (owed / placed), added
        orphan_volume = summed(values, sub_area, orphan) / target_area
        return orphan_volume, added + np.where(is_new, 0.0, orphan_volume)

    # A craton is a share of Hc, not an independent extensive layer. Independent restoring
    # ratios can concentrate a patchy craton field onto new cells more strongly than Hc,
    # leaving craton above its host column after a merge (#443, H4). Preserve its local pattern
    # with Hc's restoring ratio; only use remaining Hc headroom on cells that already received
    # craton. The merge audit books volume that cannot fit there to merge_capped_m3.

    hc_source = absorb_fields["crustal_thickness_m"][source]

    def extensive_craton(values: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        new_values, added = extensive(values)
        if not np.any(is_new):
            return new_values, added
        hc_new_values, _ = extensive(hc_source)
        return _place_craton_on_new_cells(
            values,
            hc_source,
            sub_area,
            target,
            orphan,
            is_new,
            mapped_area,
            target_area,
            hc_new_values,
            added,
            cap_hc=cap_hc,
        )

    extensive_remappers = {
        "craton_crust_m": extensive_craton,
        "buoyant_crust_time_m_yr": lambda values: _date_new_plateau(
            values, absorb_fields["plateau_crust_m"][source], extensive, sub_area, target, orphan, is_new, target_area
        ),
    }

    # Existing cells that take in absorbed sub-cells (the suture) combine both plates' values
    # by each field's remap class, with the survivor's own value weighted by its cell area;
    # a new cell is the same combination with no survivor share.
    receiving = is_new | (mapped_area > 0.0)
    own_weight = np.where(is_new, 0.0, target_area)

    def own_values(name: str) -> np.ndarray:
        spec = SURFACE_FIELDS[name]
        values = np.full(n, spec.default, dtype=spec.dtype)
        values[~is_new] = old_fields[name][old_index]
        return values

    coupled = {"soil_mineral_content": "soil_depth", "soil_organic_content": "soil_depth", "channel_width": "channel_depth"}
    out: dict[str, np.ndarray] = {}
    for name in old_fields:
        spec = SURFACE_FIELDS[name]
        own = own_values(name)
        merged = own.copy()
        values = absorb_fields[name][source]
        if spec.remap_class == RemapClass.EXTENSIVE:
            new_values, added = extensive_remappers.get(name, extensive)(values)
            merged[is_new] = new_values[is_new]
            merged[~is_new] += added[~is_new]
        elif name in ("channel_depth", "breach_notch_depth_m") or spec.remap_class == RemapClass.COUNTDOWN:
            peak = np.where(is_new, -np.inf, own.astype(float))
            np.maximum.at(peak, target[mapped], values[mapped])
            merged[receiving] = peak[receiving]
        elif spec.remap_class in (RemapClass.HISTORY, RemapClass.WRITE_ONCE_HISTORY):
            earliest = np.where(~is_new & (own != spec.sentinel), own.astype(float), np.inf)
            valid = mapped & (values != spec.sentinel)
            np.minimum.at(earliest, target[valid], values[valid])
            merged[receiving] = np.where(np.isfinite(earliest), earliest, spec.sentinel)[receiving]
        elif spec.remap_class == RemapClass.MAJORITY_HISTORY:
            voted = majority_history(target[mapped], values[mapped], sub_area[mapped], n, spec.sentinel, own, own_weight)
            merged[receiving] = voted[receiving]
        elif spec.remap_class in (RemapClass.BITSET, RemapClass.BOOLEAN_PROVENANCE):
            np.bitwise_or.at(merged, target[mapped], values[mapped])
        elif spec.remap_class == RemapClass.CATEGORICAL:
            # Composition votes by crust volume -- a stacked column's density follows the
            # crust that makes it up; other categories by area. Ties keep the survivor's.
            weight, own_vote = sub_area, own_weight
            if name == "crust_type_code":
                weight = sub_area * absorb_fields["crustal_thickness_m"][source]
                own_vote = own_weight * own_values("crustal_thickness_m")
            choices = np.unique(np.concatenate([values, own[~is_new]]))
            votes = np.stack([summed((values == c).astype(float), weight) + own_vote * (own == c) for c in choices])
            best = votes.max(axis=0)
            own_votes = votes[np.minimum(np.searchsorted(choices, own), len(choices) - 1), np.arange(n)]
            # Relative tolerance: equal areas summed from sub-cells differ in the last ulp.
            winner = np.where(~is_new & (own_votes >= best * (1.0 - 1e-9)), own, choices[np.argmax(votes, axis=0)])
            merged[receiving] = winner[receiving]
        elif name != "elevation":
            weight, own_w = sub_area, own_weight
            if name in coupled:
                weight = sub_area * absorb_fields[coupled[name]][source]
                own_w = own_weight * own_values(coupled[name])
            total = summed(np.ones(len(values)), weight) + own_w
            blended = summed(values, weight) + own_w * own
            mixed = receiving & (total > 0.0)
            merged[mixed] = (blended / np.where(total > 0.0, total, 1.0))[mixed]
            merged[is_new & (total <= 0.0)] = 0.0
        out[name] = merged

    _keep_craton_continental(keep, out)

    # Crust: the suture cap applies to stacked columns only, never lowers a column already
    # past it, and caps Hm the way `quad_tectonics._accrete_onto_survivors` does.
    old_hc = own_values("crustal_thickness_m")
    old_hm = own_values("mantle_lithosphere_thickness_m")
    hc, hm = out["crustal_thickness_m"], out["mantle_lithosphere_thickness_m"]
    uncapped_hc = hc.copy()
    stacked = ~is_new & ((hc != old_hc) | (hm != old_hm))
    hc[stacked] = np.maximum(old_hc[stacked], np.minimum(hc[stacked], cap_hc))
    hm[stacked] = np.maximum(old_hm[stacked], np.minimum(hm[stacked], cap_hm))
    # New cells are held to both caps: `extensive`'s restoring ratio can lift a column the
    # absorbed plate held at a cap past it, or lower one held at a floor below it (issue #256).
    hc[is_new] = np.clip(hc[is_new], lithosphere.MIN_CRUSTAL_THICKNESS_M, cap_hc)
    hm[is_new] = np.clip(hm[is_new], lithosphere.MIN_MANTLE_LITHOSPHERE_THICKNESS_M, cap_hm)
    overflow = np.where(stacked | is_new, np.maximum(uncapped_hc - hc, 0.0), 0.0)
    spread = _place_stacking_overflow(keep, out, overflow, target_area)

    # Elevation: isostasy from the new column plus the carried erosion/texture residual, as in
    # `coarsen_cells`; on a stacked column both plates' residuals blend by area.
    density = lithosphere.node_crust_density(out["crust_type_code"], keep.crust_type)
    absorb_residual = absorb_fields["elevation"] - lithosphere.isostatic_elevation(
        absorb.collect("crustal_thickness_m"),
        absorb.collect("mantle_lithosphere_thickness_m"),
        lithosphere.node_crust_density(absorb.collect("crust_type_code"), absorb.crust_type),
        max_elevation_m=max_z,
    )
    own_residual = own_values("elevation") - lithosphere.isostatic_elevation(
        old_hc, old_hm, lithosphere.node_crust_density(own_values("crust_type_code"), keep.crust_type),
        max_elevation_m=max_z,
    )
    total = own_weight + mapped_area
    residual = (own_weight * own_residual + summed(absorb_residual[source], sub_area)) / np.where(total > 0.0, total, 1.0)
    changed = receiving | stacked | spread
    elevation = out["elevation"]
    elevation[changed] = np.clip(
        lithosphere.isostatic_elevation(hc, hm, density, max_elevation_m=max_z) + residual,
        lithosphere.MIN_ELEVATION_M, max_z,
    )[changed]
    out["elevation"] = elevation
    # After the overflow placement, which can carry craton onto cells the vote marked.
    cratons.keep_belts_off_cratons(out)
    keep.set_fields_on_plate(**out)

    return stacked | spread


def _keep_craton_continental(keep: "PlateWithSparseQuadPatch", out: dict[str, np.ndarray]) -> None:
    """In place on `out`: a column holding craton stays continental, however much other crust
    the vote counts on it. Craton lives only on continental hosts, so a thick oceanic-coded
    pile fused onto a craton would otherwise strip it (#340: 4.4 M km^3 in one terrane
    accretion on the seed 910211954 replay)."""
    if "craton_crust_m" not in out or "crust_type_code" not in out:
        return
    codes = out["crust_type_code"]
    oceanic = (codes == CRUST_TYPE_OCEANIC) | ((codes == CRUST_TYPE_INHERIT) & (keep.crust_type == "oceanic"))
    relabel = (out["craton_crust_m"] > 0.0) & oceanic
    codes[relabel] = CRUST_TYPE_INHERIT if keep.crust_type == "continental" else CRUST_TYPE_CONTINENTAL


def _place_stacking_overflow(
    keep: "PlateWithSparseQuadPatch", out: dict[str, np.ndarray], overflow: np.ndarray, areas: np.ndarray
) -> np.ndarray:
    """In place on `out`: Hc stacked past the suture cap (`overflow`, thickness per cell, a new
    cell's included) is suture crust like any other, so it goes through the same staged
    placement (`quad_tectonics._place_suture_crust`: belts, then the far field) across the
    merged plate's continental cells, carrying each overflowing cell's share of its
    continental material (issue #276). Where craton stacked on craton past the cap, the craton
    above the capped column is the overflow's own: it goes with the overflow and keeps its
    oldest date, so welding two cratons doesn't destroy any (#340). What can't be placed
    leaves its material and craton above the column for `merge_split.merge_plates` and its
    craton audit to book. Returns the cells whose Hc the placement changed."""
    volume = float(overflow @ areas)
    if volume <= 0.0:
        return np.zeros(len(overflow), dtype=bool)
    out.setdefault("continental_material_m", np.zeros(len(overflow)))
    out.setdefault("plateau_crust_m", np.zeros(len(overflow)))
    out.setdefault("buoyant_crust_time_m_yr", np.zeros(len(overflow)))
    from . import quad_tectonics
    from .elevation_lines import effective_is_continental_from_codes

    gravity = float(getattr(keep, "surface_gravity_m_s2", lithosphere.GRAVITY_M_S2))
    cap_hc = SUTURE_ACCRETION_MAX_HC_M * lithosphere.crust_cap_gravity_scale(gravity)
    hc = out["crustal_thickness_m"]
    material = out["continental_material_m"]
    continental = effective_is_continental_from_codes(out["crust_type_code"], keep.crust_type == "continental")
    front = np.flatnonzero(overflow > 0.0)
    share = np.divide(overflow, hc + overflow, out=np.zeros(len(hc)), where=overflow > 0.0)
    moving = material * share
    material_volume = float(moving @ areas)
    material -= moving
    # Buoyant-crust tracers ride the overflow like any other Hc share (RFC 0007,
    # issue #581). Overflow receivers are continental, so a nonzero carried share
    # converts at the next phase audit or accretion pass, not here: the merge
    # machinery is world-free. The arc channel rides symmetrically once RFC 0006
    # registers it (`out` carries no `arc_crust_m` key until then).
    plateau = out["plateau_crust_m"]
    moment = out["buoyant_crust_time_m_yr"]
    arc = out.get("arc_crust_m")
    zeros = np.zeros(len(hc))
    moving_plateau = plateau * share
    moving_arc = arc * share if arc is not None else None
    moving_moment = moment * share
    overflow_plateau_m3 = float(moving_plateau @ areas)
    overflow_arc_m3 = float(moving_arc @ areas) if moving_arc is not None else 0.0
    overflow_moment_m3_yr = float(moving_moment @ areas)
    plateau -= moving_plateau
    if arc is not None:
        arc -= moving_arc
    moment -= moving_moment
    # The craton summed past the capped column (craton on craton) can only be overflow; it is
    # never more than the overflow, so no receiver ends up with craton above its Hc.
    craton = out.get("craton_crust_m")
    craton_moving = np.maximum(craton - hc, 0.0) if craton is not None else np.zeros(len(hc))
    craton_volume = float(craton_moving @ areas)
    if craton is not None:
        craton -= craton_moving
    hc_before = hc.copy()
    changed, _ = quad_tectonics._place_suture_crust(
        hc,
        areas,
        quad_tectonics._adjacency_matrix(keep),
        keep.surface_nodes().local_xyz,
        front,
        continental if np.any(continental) else np.ones(len(hc), dtype=bool),
        volume,
        cap_hc,
        None,
        None,
    )
    placed = quad_tectonics._carry_material(material, areas, hc - hc_before, volume, material_volume)
    # The unplaced share stays on the overflowing cells, in proportion.
    material += (1.0 - placed) * moving
    placed_tracers = quad_tectonics._carry_tracers(
        plateau, arc if arc is not None else zeros, moment, areas, hc - hc_before, volume,
        overflow_plateau_m3, overflow_arc_m3, overflow_moment_m3_yr,
    )
    plateau += (1.0 - placed_tracers) * moving_plateau
    if arc is not None:
        arc += (1.0 - placed_tracers) * moving_arc
    moment += (1.0 - placed_tracers) * moving_moment
    if craton_volume > 0.0:
        before = craton.copy()
        quad_tectonics._carry_material(craton, areas, hc - hc_before, volume, craton_volume)
        craton += (1.0 - placed) * craton_moving
        formed = out.get("craton_formed_years")
        if formed is not None:
            # The placement fills nearest-first, so a receiver's craton came from its nearest
            # overflowing cell; it keeps the older of that date and its own (HISTORY).
            sources = np.flatnonzero((craton_moving > 0.0) & (formed != CRATON_UNFORMED_YEARS))
            gained = np.flatnonzero(craton > before)
            if len(sources) and len(gained):
                points = keep.surface_nodes().local_xyz
                _, nearest = cKDTree(points[sources]).query(points[gained])
                formed[gained] = np.minimum(formed[gained], formed[sources][nearest])
    return changed


def _materialised(keep: "PlateWithSparseQuadPatch", absorb: "PlateWithSparseQuadPatch") -> list[str]:
    """Every field either plate has stored, plus the column fields the transfer always
    writes -- a field neither plate has touched stays at its registry default for free."""
    names = set(keep._fields) | set(absorb._fields)
    names |= {"elevation", "crustal_thickness_m", "mantle_lithosphere_thickness_m", "crust_type_code"}
    buoyant = {"plateau_crust_m", "buoyant_crust_time_m_yr"}
    if names & buoyant:
        names |= buoyant  # the remap dates one from the other (issue #838)
    return sorted(names)


def _relative_codes(explicit: np.ndarray, crust_type: str) -> np.ndarray:
    """Explicit crust codes re-encoded for a plate of `crust_type`: its own type becomes
    CRUST_TYPE_INHERIT again, the other stays explicit."""
    own = CRUST_TYPE_CONTINENTAL if crust_type == "continental" else CRUST_TYPE_OCEANIC
    return np.where(explicit == own, CRUST_TYPE_INHERIT, explicit).astype(explicit.dtype)


def _cell_areas_m2(plate: "PlateWithSparseQuadPatch", keys: np.ndarray) -> np.ndarray:
    """Exact area of each (not necessarily active) cell of `plate`'s lattice."""
    from .sparse_quad_patch import cell_areas_sr, unpack_cell_keys

    _, level, i, j = unpack_cell_keys(keys)
    areas = np.zeros(len(keys))
    for lev in np.unique(level):
        at = level == lev
        areas[at] = cell_areas_sr(i[at], j[at], plate.cells_per_edge * (1 << int(lev)))
    return areas * plate.planet_radius_m**2
