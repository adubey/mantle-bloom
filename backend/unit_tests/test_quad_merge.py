"""Cross-plate merge on sparse quad plates (issue #228 Phase 4): the frame remap of an absorbed
plate onto the surviving plate's lattice, checked by exact cell area -- see quad_merge.py."""


import numpy as np
import pytest

from app import continental_ledger, geometry, lithosphere, mantle, merge_split, quad_merge, torque
from app.elevation_lines import (
    CRUST_TYPE_CONTINENTAL,
    CRUST_TYPE_INHERIT,
    CRUST_TYPE_OCEANIC,
    line_spacing_rad,
)
from app.lithosphere_plate import SUTURE_ACCRETION_MAX_HC_M
from app.sparse_quad_patch import PLANET_RADIUS_M, PlateWithSparseQuadPatch, unpack_cell_keys
from app.surface_fields import CRATON_UNFORMED_YEARS
from app.world import World

DENSITY = 0.5
SPACING = line_spacing_rad(DENSITY)
RADIUS = 8 * SPACING

# An arbitrary, fixed rotation, so the absorbed plate's lattice lines up with the survivor's
# nowhere -- the case a frame remap exists for.
_Q, _ = np.linalg.qr(np.random.default_rng(3).normal(size=(3, 3)))
ROTATED = _Q * np.sign(np.linalg.det(_Q))


def _direction(angle: float) -> np.ndarray:
    """World unit vector `angle` radians from +x toward +y."""
    return np.array([np.cos(angle), np.sin(angle), 0.0])


def _cap(plate_id, frame, centre, radius=RADIUS, crust_type="continental") -> PlateWithSparseQuadPatch:
    plate = PlateWithSparseQuadPatch.from_lattice(plate_id, frame, crust_type, SPACING, lambda pts: pts @ centre > np.cos(radius))
    world = plate.all_points_and_elevation()[0]
    hc, hm = lithosphere.reference_thickness(crust_type)
    plate.set_fields_on_plate(
        crustal_thickness_m=hc + 4000.0 * world[:, 1],
        mantle_lithosphere_thickness_m=np.full(len(world), hm),
    )
    lithosphere.sync_plate_elevation(plate)
    return plate


def _volume(plates, name) -> float:
    return float(sum(np.sum(p.collect(name) * p.node_areas_m2()) for p in plates))


def _area(plates) -> float:
    return float(sum(np.sum(p.node_areas_m2()) for p in plates))


def _world(*plates) -> World:
    return World(seed=0, plates=list(plates), next_plate_id=max(p.plate_id for p in plates) + 1, node_density=DENSITY)


def test_subsamples_partition_each_cell_by_exact_area():
    plate = _cap(1, ROTATED, _direction(0.0))

    source, local, area = quad_merge.subsample_cells(plate, 4)

    assert np.allclose(np.bincount(source, weights=area), plate.node_areas_m2(), rtol=1e-14, atol=0.0)
    # Every sub-cell centre lies inside the cell it came from.
    assert np.array_equal(plate._leaf_key_at(local), plate.cell_keys[source])


def test_merge_across_rotated_frames_conserves_every_extensive_field_exactly():
    keep = _cap(1, np.eye(3), _direction(0.0))
    absorb = _cap(2, ROTATED, _direction(2 * RADIUS + 0.5 * SPACING))
    rng = np.random.default_rng(0)
    for plate in (keep, absorb):
        plate.set_fields_on_plate(
            silt_depth=rng.uniform(0.0, 5.0, plate.node_count()),
            coal_deposit_m=rng.uniform(0.0, 2.0, plate.node_count()),
        )
    names = ("crustal_thickness_m", "mantle_lithosphere_thickness_m", "silt_depth", "coal_deposit_m")
    before = {name: _volume([keep, absorb], name) for name in names}
    area_before = _area([keep, absorb])

    quad_merge.merge(keep, absorb, np.zeros((0, 3)))

    for name in names:
        assert _volume([keep], name) == pytest.approx(before[name], rel=1e-12), name
    # The footprint comes out within a boundary ring of the two plates' combined area.
    ring = 2 * np.pi * RADIUS * SPACING * PLANET_RADIUS_M**2
    assert abs(_area([keep]) - area_before) < 0.5 * ring
    keep._validate_leaf_topology()


def test_merge_keeps_the_survivors_cells_ids_and_values():
    keep = _cap(1, np.eye(3), _direction(0.0))
    absorb = _cap(2, ROTATED, _direction(2 * RADIUS + 0.5 * SPACING))
    before = dict(zip(map(int, keep.cell_keys), keep.collect("elevation")))

    quad_merge.merge(keep, absorb, np.zeros((0, 3)))

    after = dict(zip(map(int, keep.cell_keys), keep.collect("elevation")))
    assert set(before) <= set(after)
    untouched = [key for key in before if after[key] == before[key]]
    # Only the survivor's cells along the seam can take in stray sub-cells.
    assert len(untouched) > 0.9 * len(before)
    assert keep.frame is not None and np.array_equal(keep.frame, np.eye(3))


def test_remapped_territory_covers_the_absorbed_plate():
    keep = _cap(1, np.eye(3), _direction(0.0))
    absorb = _cap(2, ROTATED, _direction(2 * RADIUS + 0.5 * SPACING))
    absorbed_points = absorb.all_points_and_elevation()[0].copy()

    quad_merge.merge(keep, absorb, np.zeros((0, 3)))

    assert keep.contains_batch(absorbed_points).mean() > 0.97


def test_frame_remap_puts_values_where_they_were_in_world_space():
    # A field that is a smooth function of world position must come out as the same function
    # after the remap -- the check that the absorbed cells land in the right place.
    keep = _cap(1, np.eye(3), _direction(0.0))
    absorb = _cap(2, ROTATED, _direction(2 * RADIUS + 0.5 * SPACING))
    absorb.set_fields_on_plate(divergent_age_myr=100.0 * absorb.all_points_and_elevation()[0][:, 1])
    old_keys = set(map(int, keep.cell_keys))

    quad_merge.merge(keep, absorb, np.zeros((0, 3)))

    new = np.array([int(k) not in old_keys for k in keep.cell_keys])
    world = keep.all_points_and_elevation()[0][new]
    error = keep.collect("divergent_age_myr")[new] - 100.0 * world[:, 1]
    # Interior cells average a linear field exactly up to sub-cell resolution; boundary
    # cells, which are only partly covered, are off by at most about a cell.
    assert np.median(np.abs(error)) < 100.0 * 0.2 * SPACING
    assert np.max(np.abs(error)) < 100.0 * 1.5 * SPACING


def test_partly_covered_rim_cells_are_neither_thin_nor_thick():
    # Remapping volume cell by cell leaves the rim of the absorbed plate as a ring of thin
    # (partly covered) and thick (fed stray sub-cells) columns, i.e. false relief. The remap
    # instead keeps every new cell within the single conserving ratio of the source.
    keep = _cap(1, np.eye(3), _direction(0.0))
    absorb = _cap(2, ROTATED, _direction(2 * RADIUS + 0.5 * SPACING))
    old_keys = set(map(int, keep.cell_keys))

    quad_merge.merge(keep, absorb, np.zeros((0, 3)))

    new = np.array([int(k) not in old_keys for k in keep.cell_keys])
    world = keep.all_points_and_elevation()[0][new]
    expected = lithosphere.reference_thickness("continental")[0] + 4000.0 * world[:, 1]
    assert np.max(np.abs(keep.collect("crustal_thickness_m")[new] / expected - 1.0)) < 0.03


def test_suture_overlap_stacks_crust_and_conserves_it_below_the_cap():
    keep = _cap(1, np.eye(3), _direction(0.0))
    absorb = _cap(2, ROTATED, _direction(2 * RADIUS - 3 * SPACING))
    overlap = keep.contains_batch(absorb.all_points_and_elevation()[0])
    assert overlap.sum() > 20
    before = _volume([keep, absorb], "crustal_thickness_m")
    keep_hc = dict(zip(map(int, keep.cell_keys), keep.collect("crustal_thickness_m")))

    quad_merge.merge(keep, absorb, np.zeros((0, 3)))

    assert _volume([keep], "crustal_thickness_m") == pytest.approx(before, rel=1e-12)
    hc = dict(zip(map(int, keep.cell_keys), keep.collect("crustal_thickness_m")))
    thickened = [key for key in keep_hc if hc[key] > keep_hc[key] + 1000.0]
    assert len(thickened) > 20
    assert max(hc.values()) <= SUTURE_ACCRETION_MAX_HC_M


def test_crust_stacked_past_the_suture_cap_is_placed_not_lost(monkeypatch):
    # Issue #276: Hc stacked past the cap goes through the staged suture placement with its
    # continental material, so a merge with room elsewhere on the plate loses none of either.
    keep = _cap(1, np.eye(3), _direction(0.0))
    absorb = _cap(2, ROTATED, _direction(2 * RADIUS - 3 * SPACING))
    keep.set_fields_on_plate(crustal_thickness_m=np.full(keep.node_count(), 0.8 * SUTURE_ACCRETION_MAX_HC_M))
    for plate in (keep, absorb):
        plate.set_fields_on_plate(continental_material_m=plate.collect("crustal_thickness_m"))
    before = _volume([keep, absorb], "crustal_thickness_m")
    material_before = _volume([keep, absorb], "continental_material_m")

    quad_merge.merge(keep, absorb, np.zeros((0, 3)))

    hc = keep.collect("crustal_thickness_m")
    assert np.all(hc <= SUTURE_ACCRETION_MAX_HC_M + 1e-6)
    assert _volume([keep], "crustal_thickness_m") == pytest.approx(before, rel=1e-9)
    assert _volume([keep], "continental_material_m") == pytest.approx(material_before, rel=1e-9)
    assert np.all(keep.collect("continental_material_m") <= hc + 1e-6)
    # Without the cap the same pair stacks past it, so there was overflow to place.
    keep2 = _cap(1, np.eye(3), _direction(0.0))
    keep2.set_fields_on_plate(crustal_thickness_m=np.full(keep2.node_count(), 0.8 * SUTURE_ACCRETION_MAX_HC_M))
    absorb2 = _cap(2, ROTATED, _direction(2 * RADIUS - 3 * SPACING))
    cap = SUTURE_ACCRETION_MAX_HC_M
    monkeypatch.setattr(quad_merge, "SUTURE_ACCRETION_MAX_HC_M", np.inf)
    quad_merge.merge(keep2, absorb2, np.zeros((0, 3)))
    assert np.any(keep2.collect("crustal_thickness_m") > cap)


def test_craton_stacked_on_craton_past_the_cap_goes_with_the_overflow():
    # Issue #340: welding two cratons conserves both. Craton summed past the capped column is
    # the overflow's own crust, so it is placed with it, never above a receiver's Hc.
    keep = _cap(1, np.eye(3), _direction(0.0))
    absorb = _cap(2, ROTATED, _direction(2 * RADIUS - 3 * SPACING))
    for plate, formed in ((keep, -1e9), (absorb, -2e9)):
        hc = np.full(plate.node_count(), 0.6 * SUTURE_ACCRETION_MAX_HC_M)
        plate.set_fields_on_plate(
            crustal_thickness_m=hc, continental_material_m=hc, craton_crust_m=hc,
            craton_formed_years=np.full(plate.node_count(), formed),
        )
    craton_before = _volume([keep, absorb], "craton_crust_m")

    quad_merge.merge(keep, absorb, np.zeros((0, 3)))

    craton, hc = keep.collect("craton_crust_m"), keep.collect("crustal_thickness_m")
    assert _volume([keep], "craton_crust_m") == pytest.approx(craton_before, rel=1e-9)
    assert np.all(craton <= hc + 1e-6)
    assert keep.collect("craton_formed_years").min() == -2e9


def test_patchy_craton_is_carried_with_hc_onto_new_cells():
    # Issue #443 (H4): preserve the source patch on new cells while using Hc's restoring ratio;
    # orphan craton may use only the Hc headroom of cells that already received craton.
    keep = _cap(1, np.eye(3), _direction(0.0))
    absorb = _cap(2, ROTATED, _direction(2 * RADIUS + 0.5 * SPACING))
    hc = absorb.collect("crustal_thickness_m")
    points = absorb.all_points_and_elevation()[0]
    patch_limit = np.quantile(points[:, 1], 0.55)
    patch = points[:, 1] > patch_limit
    absorb.set_fields_on_plate(
        craton_crust_m=np.where(patch, hc, 0.0),
        craton_formed_years=np.where(patch, -2e9, CRATON_UNFORMED_YEARS),
        crust_type_code=np.where(patch, CRUST_TYPE_CONTINENTAL, CRUST_TYPE_OCEANIC),
    )
    craton_before = _volume([absorb], "craton_crust_m")
    old_keys = set(map(int, keep.cell_keys))

    quad_merge.merge(keep, absorb, np.zeros((0, 3)))

    new = np.array([int(key) not in old_keys for key in keep.cell_keys])
    craton = keep.collect("craton_crust_m")
    merged_hc = keep.collect("crustal_thickness_m")
    formed = keep.collect("craton_formed_years")
    codes = keep.collect("crust_type_code")
    merged_points = keep.all_points_and_elevation()[0]
    away_from_patch = new & (merged_points[:, 1] < patch_limit - 2.0 * SPACING)

    assert np.any(new & (craton > 0.0))
    assert np.any(away_from_patch)
    assert np.all(craton[away_from_patch] == 0.0)
    assert np.all(codes[away_from_patch] == CRUST_TYPE_OCEANIC)
    assert np.all(formed[craton > 0.0] != CRATON_UNFORMED_YEARS)
    assert np.all(craton[new] <= merged_hc[new] + 1e-6)
    assert _volume([keep], "craton_crust_m") == pytest.approx(craton_before, rel=1e-9)


def test_a_craton_column_stays_continental_under_a_thicker_oceanic_pile():
    # Issue #340: the crust-type vote counts crust volume, so an oceanic-coded pile at the Hc
    # cap fused onto a craton used to retype it oceanic and strip its craton.
    keep = _cap(1, np.eye(3), _direction(0.0))
    absorb = _cap(2, ROTATED, _direction(2 * RADIUS - 3 * SPACING), crust_type="oceanic")
    keep.set_fields_on_plate(craton_crust_m=keep.collect("crustal_thickness_m"))
    absorb.set_fields_on_plate(crustal_thickness_m=np.full(absorb.node_count(), SUTURE_ACCRETION_MAX_HC_M))
    craton_before = _volume([keep], "craton_crust_m")

    quad_merge.merge(keep, absorb, np.zeros((0, 3)))

    craton, codes = keep.collect("craton_crust_m"), keep.collect("crust_type_code")
    assert _volume([keep], "craton_crust_m") == pytest.approx(craton_before, rel=1e-9)
    assert not np.any((craton > 0.0) & (codes == CRUST_TYPE_OCEANIC))


@pytest.mark.parametrize("hc, hm", [
    (lithosphere.MAX_CRUSTAL_THICKNESS_M, lithosphere.MAX_MANTLE_LITHOSPHERE_THICKNESS_M),
    (lithosphere.MIN_CRUSTAL_THICKNESS_M, lithosphere.MIN_MANTLE_LITHOSPHERE_THICKNESS_M),
])
def test_new_cells_stay_within_both_column_caps(hc, hm):
    """Issue #256: the suture cap covered stacked cells only. A new cell's column is its
    sub-cells' mean scaled by `extensive`'s restoring ratio, which can carry a plate held at
    a cap past it -- the seed-7 parity run's 242,448 m Hm."""
    keep = _cap(1, np.eye(3), _direction(0.0))
    absorb = _cap(2, ROTATED, _direction(2 * RADIUS + 0.5 * SPACING))
    n = absorb.node_count()
    absorb.set_fields_on_plate(crustal_thickness_m=np.full(n, hc), mantle_lithosphere_thickness_m=np.full(n, hm))
    lithosphere.sync_plate_elevation(absorb)

    quad_merge.merge(keep, absorb, np.zeros((0, 3)))

    merged_hc = keep.collect("crustal_thickness_m")
    merged_hm = keep.collect("mantle_lithosphere_thickness_m")
    assert np.all((merged_hc >= lithosphere.MIN_CRUSTAL_THICKNESS_M) & (merged_hc <= lithosphere.MAX_CRUSTAL_THICKNESS_M))
    assert np.all(
        (merged_hm >= lithosphere.MIN_MANTLE_LITHOSPHERE_THICKNESS_M) & (merged_hm <= lithosphere.MAX_MANTLE_LITHOSPHERE_THICKNESS_M)
    )
    density = lithosphere.node_crust_density(keep.collect("crust_type_code"), keep.crust_type)
    np.testing.assert_allclose(keep.collect("elevation"), lithosphere.isostatic_elevation(merged_hc, merged_hm, density), atol=1e-6)


def test_merge_does_not_grow_over_a_third_plate_and_still_conserves():
    keep = _cap(1, np.eye(3), _direction(0.0))
    absorb = _cap(2, ROTATED, _direction(2 * RADIUS + 0.5 * SPACING))
    # A third plate sitting on part of the absorbed plate's territory.
    third = _cap(3, np.eye(3), _direction(3 * RADIUS), radius=0.6 * RADIUS, crust_type="oceanic")
    assert np.any(third.contains_batch(absorb.all_points_and_elevation()[0]))
    before = _volume([keep, absorb], "crustal_thickness_m")

    quad_merge.merge(keep, absorb, third.all_points_and_elevation()[0])

    assert _volume([keep], "crustal_thickness_m") == pytest.approx(before, rel=1e-12)
    # No new cell sits deep inside the third plate: at most a boundary sliver shared by the
    # Voronoi split.
    deep = third.contains_batch(keep.all_points_and_elevation()[0])
    shrunk = _cap(4, np.eye(3), _direction(3 * RADIUS), radius=0.6 * RADIUS - 1.5 * SPACING, crust_type="oceanic")
    assert not np.any(shrunk.contains_batch(keep.all_points_and_elevation()[0]))
    assert deep.sum() < 0.1 * third.node_count()


def test_merge_plates_puts_no_new_cell_inside_a_third_plate_the_absorbed_one_overlapped():
    # Issue #344: where the absorbed plate already overlapped a third plate, its own nodes are
    # nearer than the third plate's, so the nearest-node test alone let the rotated lattice
    # put new cells' centres inside the third plate's cells. The third plate has a lattice of
    # its own and cuts about one cell into the absorbed plate's edge.
    q, _ = np.linalg.qr(np.random.default_rng(7).normal(size=(3, 3)))
    keep = _cap(1, np.eye(3), _direction(0.0))
    absorb = _cap(2, ROTATED, _direction(2 * RADIUS + 0.5 * SPACING))
    third = _cap(3, q * np.sign(np.linalg.det(q)), _direction(3.6 * RADIUS - 0.5 * SPACING), radius=0.6 * RADIUS, crust_type="oceanic")
    assert np.any(third.contains_batch(absorb.all_points_and_elevation()[0]))
    world = _world(keep, absorb, third)
    before = _volume([keep, absorb], "crustal_thickness_m")

    merge_split.merge_plates(world, keep.plate_id, absorb.plate_id)

    assert not np.any(third.contains_batch(keep.all_points_and_elevation()[0]))
    assert _volume([keep], "crustal_thickness_m") == pytest.approx(before, rel=1e-12)


def test_merge_plates_grows_no_new_cell_across_a_third_plates_edge():
    # Issue #344 review: a new cell centred just outside a third plate can still lie across its
    # edge. Here the absorbed plate stops short of the third plate, so any overlap after the
    # merge is new.
    q, _ = np.linalg.qr(np.random.default_rng(11).normal(size=(3, 3)))
    keep = _cap(1, np.eye(3), _direction(0.0))
    absorb = _cap(2, ROTATED, _direction(2 * RADIUS + 0.5 * SPACING))
    third = _cap(3, q * np.sign(np.linalg.det(q)), _direction(3.6 * RADIUS + 1.1 * SPACING), radius=0.6 * RADIUS, crust_type="oceanic")

    def overlap(plates):
        total = 0.0
        for plate in plates:
            _, local, area = quad_merge.subsample_cells(plate, 8)
            total += float(area[third.contains_batch(geometry.to_world(plate.frame, local))].sum())
        return total

    assert overlap([keep, absorb]) == 0.0
    before = _volume([keep, absorb], "crustal_thickness_m")

    merge_split.merge_plates(_world(keep, absorb, third), keep.plate_id, absorb.plate_id)

    assert overlap([keep]) == 0.0
    assert _volume([keep], "crustal_thickness_m") == pytest.approx(before, rel=1e-12)


def test_merge_carries_composition_provenance_and_history():
    keep = _cap(1, np.eye(3), _direction(0.0))
    absorb = _cap(2, ROTATED, _direction(2 * RADIUS + 0.5 * SPACING))
    world = absorb.all_points_and_elevation()[0]
    oceanic = world[:, 2] > 0.0
    codes = np.where(oceanic, CRUST_TYPE_OCEANIC, CRUST_TYPE_INHERIT).astype(np.int8)
    volcano = np.zeros(absorb.node_count(), dtype=bool)
    volcano[np.argmax(world[:, 1])] = True
    absorb.set_fields_on_plate(
        crust_type_code=codes,
        is_volcano=volcano,
        volcano_active_years_remaining=np.where(volcano, 5e5, 0.0),
        node_created_years=np.where(oceanic, 2e6, 1e6),
    )
    old_keys = set(map(int, keep.cell_keys))

    quad_merge.merge(keep, absorb, np.zeros((0, 3)))

    new = np.array([int(k) not in old_keys for k in keep.cell_keys])
    world_new = keep.all_points_and_elevation()[0][new]
    new_codes = keep.collect("crust_type_code")[new]
    clear = np.abs(world_new[:, 2]) > 1.5 * SPACING
    assert np.all(new_codes[clear & (world_new[:, 2] > 0)] == CRUST_TYPE_OCEANIC)
    # Continental cells stay inherited on a continental survivor.
    assert np.all(new_codes[clear & (world_new[:, 2] < 0)] == CRUST_TYPE_INHERIT)
    assert keep.collect("is_volcano")[new].sum() >= 1
    assert keep.collect("volcano_active_years_remaining")[new].max() == 5e5
    created = keep.collect("node_created_years")[new]
    assert set(np.unique(created)) <= {1e6, 2e6}


def test_merge_of_an_oceanic_plate_freezes_its_inherited_composition():
    keep = _cap(1, np.eye(3), _direction(0.0))
    absorb = _cap(2, ROTATED, _direction(2 * RADIUS + 0.5 * SPACING), crust_type="oceanic")
    old_keys = set(map(int, keep.cell_keys))

    quad_merge.merge(keep, absorb, np.zeros((0, 3)))

    new = np.array([int(k) not in old_keys for k in keep.cell_keys])
    assert np.all(keep.collect("crust_type_code")[new] == CRUST_TYPE_OCEANIC)


def test_merged_elevation_is_isostatic_plus_the_carried_residual():
    keep = _cap(1, np.eye(3), _direction(0.0))
    absorb = _cap(2, ROTATED, _direction(2 * RADIUS + 0.5 * SPACING))
    absorb.set_fields_on_plate(elevation=absorb.collect("elevation") - 250.0)
    old_keys = set(map(int, keep.cell_keys))

    quad_merge.merge(keep, absorb, np.zeros((0, 3)))

    new = np.array([int(k) not in old_keys for k in keep.cell_keys])
    density = lithosphere.node_crust_density(keep.collect("crust_type_code"), keep.crust_type)
    isostatic = lithosphere.isostatic_elevation(keep.collect("crustal_thickness_m"), keep.collect("mantle_lithosphere_thickness_m"), density)
    assert np.allclose((keep.collect("elevation") - isostatic)[new], -250.0)


def test_merge_does_not_blend_angular_velocity_from_absorbed_plate():
    keep = _cap(1, np.eye(3), _direction(0.0))
    absorb = _cap(2, ROTATED, _direction(2 * RADIUS + 0.5 * SPACING))
    keep_omega = np.array([0.0, 0.0, 1e-9])
    keep.set_omega(keep_omega)
    absorb.set_omega(np.array([2e-9, 0.0, 0.0]))

    quad_merge.merge(keep, absorb, np.zeros((0, 3)))

    np.testing.assert_array_equal(keep.omega, keep_omega)
    assert keep.age_years == 0.0


def test_merge_preserves_survivor_rate_below_the_normal_speed_floor():
    keep = _cap(1, np.eye(3), _direction(0.0))
    absorb = _cap(2, ROTATED, _direction(2 * RADIUS + 0.5 * SPACING))
    keep_omega = np.array([0.0, 0.0, mantle.cm_per_yr_to_rad_per_yr(0.1)])
    keep.set_omega(keep_omega)
    absorb.set_omega(np.array([2e-9, 0.0, 0.0]))

    quad_merge.merge(keep, absorb, np.zeros((0, 3)))

    np.testing.assert_array_equal(keep.omega, keep_omega)


def test_crust_removed_at_the_suture_cap_does_not_assign_a_merged_rate():
    # Both plates at the cap, so overflow has nowhere on the merged plate to go and leaves.
    keep = _cap(1, np.eye(3), _direction(0.0))
    absorb = _cap(2, ROTATED, _direction(2 * RADIUS - 3 * SPACING))
    for plate in (keep, absorb):
        plate.set_fields_on_plate(crustal_thickness_m=np.full(plate.node_count(), SUTURE_ACCRETION_MAX_HC_M))
    keep_omega = np.array([0.0, 0.0, 1e-9])
    keep.set_omega(keep_omega)
    absorb.set_omega(np.array([2e-9, 0.0, 0.0]))
    before = _volume([keep, absorb], "crustal_thickness_m")

    quad_merge.merge(keep, absorb, np.zeros((0, 3)))

    assert _volume([keep], "crustal_thickness_m") < before
    np.testing.assert_array_equal(keep.omega, keep_omega)


def test_overflow_placed_on_the_merged_plate_conserves_crustal_volume():
    # PR #306 review: overflow placed elsewhere on the merged plate remains in the world.
    keep = _cap(1, np.eye(3), _direction(0.0))
    absorb = _cap(2, ROTATED, _direction(2 * RADIUS - 3 * SPACING))
    keep.set_fields_on_plate(crustal_thickness_m=np.full(keep.node_count(), 0.8 * SUTURE_ACCRETION_MAX_HC_M))
    before = _volume([keep, absorb], "crustal_thickness_m")

    quad_merge.merge(keep, absorb, np.zeros((0, 3)))

    assert _volume([keep], "crustal_thickness_m") == pytest.approx(before, rel=1e-9)


def test_merged_plate_motion_comes_from_its_current_loads():
    keep = _cap(1, np.eye(3), _direction(0.0))
    absorb = _cap(2, ROTATED, _direction(2 * RADIUS + 0.5 * SPACING))
    quad_merge.merge(keep, absorb, np.zeros((0, 3)))
    # The identity tests above cover rate preservation; this test covers solver response to
    # new loads independently of the survivor's stored rate.
    world = _world(keep)
    world.mantle_centers = []

    np.testing.assert_array_equal(torque.solve_plates_quasistatic(world)[keep.plate_id], np.zeros(3))
    world.mantle_centers = mantle.generate_convection_centers(np.random.default_rng(930), n_centers=8)
    loaded_rate_a = torque.solve_plates_quasistatic(world)[keep.plate_id]
    world.mantle_centers = mantle.generate_convection_centers(np.random.default_rng(931), n_centers=8)
    loaded_rate_b = torque.solve_plates_quasistatic(world)[keep.plate_id]
    assert np.linalg.norm(loaded_rate_a) > 0.0
    assert np.linalg.norm(loaded_rate_b) > 0.0
    assert not np.allclose(loaded_rate_a, loaded_rate_b, rtol=1e-6, atol=0.0)


def _overlapping_pair():
    """A survivor and an absorbed plate on the same lattice, the absorbed one wholly on top
    of the survivor: every absorbed cell lands on exactly one survivor cell (the suture)."""
    keep = _cap(1, np.eye(3), _direction(0.0))
    absorb = _cap(2, np.eye(3), _direction(0.0), radius=0.5 * RADIUS)
    hc, _ = lithosphere.reference_thickness("continental")
    keep.set_fields_on_plate(crustal_thickness_m=np.full(keep.node_count(), 0.5 * hc))
    absorb.set_fields_on_plate(crustal_thickness_m=np.full(absorb.node_count(), 0.5 * hc))
    lithosphere.sync_plate_elevation(keep)
    lithosphere.sync_plate_elevation(absorb)
    under = keep.contains_batch(absorb.all_points_and_elevation()[0])
    assert under.all()
    stacked = np.isin(keep.cell_keys, absorb.cell_keys)
    return keep, absorb, stacked


def test_a_wholly_overlapping_merge_keeps_the_absorbed_volcanoes():
    keep, absorb, stacked = _overlapping_pair()
    absorb.set_fields_on_plate(
        is_volcano=np.ones(absorb.node_count(), dtype=bool),
        volcano_active_years_remaining=np.full(absorb.node_count(), 5e5),
    )
    count = keep.node_count()

    quad_merge.merge(keep, absorb, np.zeros((0, 3)))

    assert keep.node_count() == count
    assert np.all(keep.collect("is_volcano")[stacked])
    assert np.all(keep.collect("volcano_active_years_remaining")[stacked] == 5e5)
    assert not np.any(keep.collect("is_volcano")[~stacked])


def test_a_wholly_overlapping_merge_transfers_volcano_marker_without_setting_is_volcano():
    keep, absorb, stacked = _overlapping_pair()
    absorb.set_fields_on_plate(volcano_marker=np.ones(absorb.node_count(), dtype=bool))

    quad_merge.merge(keep, absorb, np.zeros((0, 3)))

    assert np.all(keep.collect("volcano_marker")[stacked])
    assert not np.any(keep.collect("volcano_marker")[~stacked])
    assert not np.any(keep.collect("is_volcano"))


def test_suture_cells_combine_both_plates_by_remap_class():
    keep, absorb, stacked = _overlapping_pair()
    keep.set_fields_on_plate(
        divergent_age_myr=np.full(keep.node_count(), 10.0),
        node_created_years=np.full(keep.node_count(), 3e6),
        overlap_onset_years=np.zeros(keep.node_count()),
        elev_change_reason=np.full(keep.node_count(), 3.0),
    )
    absorb.set_fields_on_plate(
        divergent_age_myr=np.full(absorb.node_count(), 30.0),
        node_created_years=np.full(absorb.node_count(), 1e6),
        overlap_onset_years=np.full(absorb.node_count(), 2e6),
        elev_change_reason=np.full(absorb.node_count(), 5.0),
        # Thinner explicitly oceanic crust: outvoted by the survivor's by volume.
        crust_type_code=np.full(absorb.node_count(), CRUST_TYPE_OCEANIC, dtype=np.int8),
        crustal_thickness_m=np.full(absorb.node_count(), 7000.0),
    )

    quad_merge.merge(keep, absorb, np.zeros((0, 3)))

    # Intensive: area-weighted mean of two equal-area contributions.
    assert np.allclose(keep.collect("divergent_age_myr")[stacked], 20.0)
    assert np.allclose(keep.collect("divergent_age_myr")[~stacked], 10.0)
    # History: the earliest valid time, ignoring the sentinel.
    assert np.all(keep.collect("node_created_years")[stacked] == 1e6)
    assert np.all(keep.collect("overlap_onset_years")[stacked] == 2e6)
    # Categorical: an equal-area tie keeps the survivor's; composition votes by volume.
    assert np.all(keep.collect("elev_change_reason")[stacked] == 3.0)
    assert np.all(keep.collect("crust_type_code")[stacked] == CRUST_TYPE_INHERIT)


def test_suture_elevation_blends_both_residuals():
    keep, absorb, stacked = _overlapping_pair()
    absorb.set_fields_on_plate(elevation=absorb.collect("elevation") - 200.0)

    quad_merge.merge(keep, absorb, np.zeros((0, 3)))

    density = lithosphere.node_crust_density(keep.collect("crust_type_code"), keep.crust_type)
    isostatic = lithosphere.isostatic_elevation(keep.collect("crustal_thickness_m"), keep.collect("mantle_lithosphere_thickness_m"), density)
    assert np.allclose((keep.collect("elevation") - isostatic)[stacked], -100.0)


def test_quad_pairs_are_offered_to_merge_and_fuse_through_merge_plates():
    keep = _cap(1, np.eye(3), _direction(0.0))
    absorb = _cap(2, ROTATED, _direction(2 * RADIUS + 0.5 * SPACING))
    bystander = _cap(3, np.eye(3), _direction(-2.5 * RADIUS), crust_type="oceanic")
    world = _world(keep, absorb, bystander)
    world.debug_diagnostics = True
    before = _volume([keep, absorb], "crustal_thickness_m")

    merge_split.merge_plates(world, 1, 2)

    assert [p.plate_id for p in world.plates] == [1, 3]
    assert _volume([keep], "crustal_thickness_m") == pytest.approx(before, rel=1e-12)
    # The phase budget books the merge by exact area: no spurious gain or loss from the
    # remap onto differently sized cells.
    scope = world.phase_budget["plate_merge"]["scopes"]["all"]
    assert scope["hc_volume_after_m3"] == pytest.approx(scope["hc_volume_before_m3"], rel=1e-12)


def test_merge_across_a_cube_face_seam_of_the_survivors_lattice():
    # The absorbed plate sits 45+ degrees from the survivor's seed, so it lands on the
    # survivor's lattice across a cube-face edge.
    keep = _cap(1, np.eye(3), geometry.normalize(np.array([1.0, 0.9, 0.0])))
    absorb = _cap(2, ROTATED, geometry.normalize(geometry.normalize(np.array([1.0, 0.9, 0.0])) + np.array([0.0, 0.0, 2.05 * RADIUS])))
    before = _volume([keep, absorb], "crustal_thickness_m")

    quad_merge.merge(keep, absorb, np.zeros((0, 3)))

    assert _volume([keep], "crustal_thickness_m") == pytest.approx(before, rel=1e-12)
    faces = np.unique(unpack_cell_keys(keep.cell_keys)[0])
    assert len(faces) > 1
    keep._validate_leaf_topology()


# Stranded continental fragments (issue #305): a defragmentation fragment or a plate with no
# territory left that still carries continental material accretes onto the plate it touches
# instead of being dropped as geometric cleanup.

ISLET_ANGLE = RADIUS + 6 * SPACING  # 4 spacings clear of the parent body: its own component
ISLET_RADIUS = 2 * SPACING


def _islet_world(crust_type="continental", touching=True, material=None):
    """Plate 1: a cap at angle 0 plus a small detached islet at ISLET_ANGLE. Plate 2: a cap
    whose rim is one spacing from the islet's (or far away, `touching=False`)."""
    body, islet = _direction(0.0), _direction(ISLET_ANGLE)
    parent = PlateWithSparseQuadPatch.from_lattice(
        1,
        np.eye(3),
        crust_type,
        SPACING,
        lambda pts: (pts @ body > np.cos(RADIUS)) | (pts @ islet > np.cos(ISLET_RADIUS)),
    )
    hc, hm = lithosphere.reference_thickness(crust_type)
    if material is None:
        material = hc if crust_type == "continental" else 0.0
    parent.set_fields_on_plate(
        crustal_thickness_m=np.full(parent.node_count(), hc),
        mantle_lithosphere_thickness_m=np.full(parent.node_count(), hm),
        continental_material_m=np.full(parent.node_count(), material),
        mobile_cover_m=np.full(parent.node_count(), 10.0),
    )
    lithosphere.sync_plate_elevation(parent)
    gap = 1 * SPACING if touching else 3.0
    neighbour = _cap(2, ROTATED, _direction(ISLET_ANGLE + ISLET_RADIUS + gap + RADIUS), crust_type="oceanic")
    neighbour.set_age_years(1.7e6)
    world = _world(parent, neighbour)
    continental_ledger.ensure_initialized(world)
    return world, parent, neighbour


def _material(world) -> float:
    return continental_ledger.surface_volume_m3(world)


def test_a_stranded_continental_fragment_accretes_onto_the_plate_it_touches():
    world, parent, neighbour = _islet_world()
    material, hc = _material(world), _volume(world.plates, "crustal_thickness_m")
    cover = _volume(world.plates, "mobile_cover_m")
    neighbour_cells = neighbour.node_count()

    events = merge_split.defragment_plates(world)

    assert [p.plate_id for p in world.plates] == [1, 2]
    assert world.next_plate_id == 3  # no tiny plate spawned
    receiver = world.plates[1]
    assert receiver.node_count() > neighbour_cells
    assert receiver.age_years == 1.7e6  # a terrane this small doesn't reset the split cooldown
    assert len(events) == 1 and "stranded fragment" in events[0] and "onto plate 2" in events[0]
    assert world.continental_material_ledger["topology_removed_m3"] == 0.0
    assert world.mobile_cover_ledger.get("stranded_m3", 0.0) == 0.0
    assert _material(world) == pytest.approx(material, rel=1e-12)
    assert _volume(world.plates, "crustal_thickness_m") == pytest.approx(hc, rel=1e-12)
    assert _volume(world.plates, "mobile_cover_m") == pytest.approx(cover, rel=1e-12)
    assert abs(continental_ledger.balance_error_m3(world)) < 1e-9 * material


def test_an_oceanic_fragment_carrying_continental_sediment_accretes_too():
    world, parent, neighbour = _islet_world(crust_type="oceanic", material=200.0)
    material = _material(world)
    neighbour_cells = neighbour.node_count()

    events = merge_split.defragment_plates(world)

    assert world.plates[1].node_count() > neighbour_cells
    assert len(events) == 1 and "accreted onto plate 2" in events[0]
    assert world.continental_material_ledger["topology_removed_m3"] == 0.0
    assert _material(world) == pytest.approx(material, rel=1e-12)


def test_a_stranded_oceanic_fragment_without_continental_material_is_still_dropped():
    world, parent, neighbour = _islet_world(crust_type="oceanic")
    neighbour_cells = neighbour.node_count()

    events = merge_split.defragment_plates(world)

    assert world.plates[1].node_count() == neighbour_cells
    assert len(events) == 1 and events[0].startswith("Plate 1 shed ")
    assert world.mobile_cover_ledger["stranded_m3"] > 0.0


def test_a_continental_fragment_no_plate_touches_is_dropped_and_booked():
    world, parent, neighbour = _islet_world(touching=False)
    material = _material(world)
    neighbour_cells = neighbour.node_count()

    events = merge_split.defragment_plates(world)

    assert world.plates[1].node_count() == neighbour_cells
    assert len(events) == 1 and events[0].startswith("Plate 1 shed ")
    removed = world.continental_material_ledger["topology_removed_m3"]
    assert removed > 0.0
    assert _material(world) == pytest.approx(material - removed, rel=1e-12)
    assert abs(continental_ledger.balance_error_m3(world)) < 1e-9 * material


def test_a_continental_plate_with_no_territory_left_accretes_onto_its_neighbour():
    world, parent, neighbour = _islet_world()
    points = parent.all_points_and_elevation()[0]
    rim = neighbour.all_points_and_elevation()[0]
    # The islet's three cells nearest the neighbour: below OUTLINE_MIN_NODES_FOR_HULL.
    nearest = np.argsort(-np.max(points @ rim.T, axis=1))[:3]
    keep = np.zeros(parent.node_count(), dtype=bool)
    keep[nearest] = True
    parent.remove_cells(~keep)
    assert parent.has_negligible_territory()
    material = _material(world)

    events = merge_split.remove_defunct_plates(world)

    assert [p.plate_id for p in world.plates] == [2]
    assert events == ["Plate 1's last crust accreted onto plate 2."]
    assert world.continental_material_ledger["topology_removed_m3"] == 0.0
    assert _material(world) == pytest.approx(material, rel=1e-12)


def test_overflow_craton_keeps_the_date_of_the_front_it_came_from():
    # #340: two overflowing fronts in one merge; a receiver gets its nearest front's date, not
    # the oldest of them all.
    from app.sparse_quad_patch import cells_per_face_edge, pack_cell_keys
    from app.surface_fields import CRATON_UNFORMED_YEARS

    n = 16
    keys = pack_cell_keys(np.zeros(n, dtype=int), np.arange(10, 10 + n), np.full(n, 20))
    hc = np.full(n, lithosphere.REFERENCE_HC_CONTINENTAL_M)
    hc[[0, -1]] = SUTURE_ACCRETION_MAX_HC_M
    keep = PlateWithSparseQuadPatch(
        1, np.eye(3), "continental", cells_per_face_edge(SPACING), keys,
        fields={"crustal_thickness_m": hc, "mantle_lithosphere_thickness_m": np.full(n, 100_000.0)},
    )
    overflow = np.zeros(n)
    overflow[[0, -1]] = 5_000.0
    craton = np.zeros(n)
    craton[[0, -1]] = SUTURE_ACCRETION_MAX_HC_M + 5_000.0
    formed = np.full(n, CRATON_UNFORMED_YEARS)
    formed[0], formed[-1] = -3e9, -1e9
    out = {
        "crustal_thickness_m": hc.copy(), "crust_type_code": np.zeros(n, dtype=np.int8),
        "continental_material_m": hc + overflow, "craton_crust_m": craton, "craton_formed_years": formed,
    }

    quad_merge._place_stacking_overflow(keep, out, overflow, keep.node_areas_m2())

    received = (out["craton_crust_m"] > 0.0) & (np.arange(n) > 0) & (np.arange(n) < n - 1)
    assert np.any(received[: n // 2]) and np.any(received[n // 2 :])
    assert np.all(out["craton_formed_years"][: n // 2][received[: n // 2]] == -3e9)
    assert np.all(out["craton_formed_years"][n // 2 :][received[n // 2 :]] == -1e9)


def test_a_merge_marks_exactly_its_stacked_cells_as_belt():
    """RFC 0009: the suture's stacked columns are welded crust; the survivor's other cells
    are not, and a merge without a world marks nothing."""
    from app import cratons

    keep, absorb, stacked = _overlapping_pair()
    world = _world(keep, absorb)
    world.elapsed_years = 4.0e8

    merge_split.merge_plates(world, 1, 2)

    np.testing.assert_array_equal(cratons.belt_mask(keep, world.elapsed_years), stacked)
    assert np.all(keep.collect("belt_formed_years")[stacked] == 4.0e8)
    keep, absorb, _ = _overlapping_pair()
    quad_merge.merge(keep, absorb, np.zeros((0, 3)))
    assert not np.any(cratons.belt_mask(keep, 4.0e8))


@pytest.mark.parametrize("own, absorbed, expected", [(None, 5.0e8, None), (1.0e8, 5.0e8, 5.0e8), (1.0e8, None, None)])
def test_a_suture_cell_stays_a_belt_only_if_most_of_its_area_was(own, absorbed, expected):
    """The majority-by-area remap: each stacked cell here is half survivor, half absorbed, so
    it is a belt only when both halves are, with the later date."""
    from app.surface_fields import BELT_UNMARKED_YEARS

    keep, absorb, stacked = _overlapping_pair()
    for plate, date in ((keep, own), (absorb, absorbed)):
        plate.set_fields_on_plate(belt_formed_years=np.full(plate.node_count(), BELT_UNMARKED_YEARS if date is None else date))

    quad_merge.merge(keep, absorb, np.zeros((0, 3)))

    belt = keep.collect("belt_formed_years")
    assert np.all(belt[stacked] == (BELT_UNMARKED_YEARS if expected is None else expected))
    assert np.all(belt[~stacked] == (BELT_UNMARKED_YEARS if own is None else own))


def test_a_cratonic_receiver_is_never_left_a_belt_by_the_merge_vote():
    """A stacked cell that keeps craton is not a belt, even when every contributor carried a
    mark: belts and cores stay disjoint (#474 review)."""
    from app.surface_fields import BELT_UNMARKED_YEARS

    keep, absorb, stacked = _overlapping_pair()
    cratonic = stacked & (np.arange(keep.node_count()) % 2 == 0)
    keep.set_fields_on_plate(
        craton_crust_m=np.where(cratonic, 10_000.0, 0.0),
        craton_formed_years=np.where(cratonic, -2.0e9, CRATON_UNFORMED_YEARS),
        belt_formed_years=np.full(keep.node_count(), 1.0e8),
    )
    absorb.set_fields_on_plate(belt_formed_years=np.full(absorb.node_count(), 3.0e8))

    quad_merge.merge(keep, absorb, np.zeros((0, 3)))

    belt = keep.collect("belt_formed_years")
    craton = keep.collect("craton_crust_m") > 0.0
    assert np.any(craton & stacked) and np.any(~craton & stacked)
    assert np.all(belt[craton] == BELT_UNMARKED_YEARS)
    assert np.all(belt[stacked & ~craton] == 3.0e8)


@pytest.mark.parametrize("left,right,expected", [(1, 2, 3), (1, None, 5), (None, 2, 6)])
def test_coincident_markers_union_known_and_unclassified_histories(left, right, expected):
    keep, absorb = [_cap(i, np.eye(3), _direction(0.0)) for i in (1, 2)]
    for plate, bits in ((keep, left), (absorb, right)):
        plate.set_fields_on_plate(volcano_marker=np.ones(plate.node_count(), bool))
        if bits is not None:
            plate.set_fields_on_plate(volcano_sources=np.full(plate.node_count(), bits))
    quad_merge.merge(keep, absorb, np.zeros((0, 3)))
    assert np.all(keep.collect("volcano_sources") == expected)


def test_merge_dates_topped_up_plateau_from_the_cells_that_gave_it():
    """A half-covered new cell is topped up from a fully covered one, so it takes that
    cell's material at that cell's date: (33.3, 100) Myr, both integrals kept (#838)."""
    sub_area = np.ones(3) * 0.5
    target = np.array([0, 1, 1])  # cell 0 half covered, cell 1 fully
    plateau = np.full(3, 6.0)
    moments = np.array([0.0, 600.0, 600.0])
    is_new, target_area = np.ones(2, dtype=bool), np.ones(2)

    def extensive(values):
        volume = np.bincount(target, weights=values * sub_area, minlength=2)
        mean = volume / np.bincount(target, weights=sub_area, minlength=2)
        return mean * (volume.sum() / mean.sum()), np.zeros(2)

    new_moments, _ = quad_merge._date_new_plateau(
        moments, plateau, extensive, sub_area, target, np.zeros(3, dtype=bool), is_new, target_area
    )
    new_plateau, _ = extensive(plateau)

    np.testing.assert_allclose(new_plateau, [4.5, 4.5])
    np.testing.assert_allclose(new_moments, [150.0, 450.0])

def test_merge_keeps_plateau_dates_within_the_contributors():
    keep = _cap(1, np.eye(3), _direction(0.0))
    absorb = _cap(2, ROTATED, _direction(2 * RADIUS - 3 * SPACING), crust_type="oceanic")
    world = absorb.all_points_and_elevation()[0]
    plateau = np.full(len(world), 3_000.0)
    absorb.set_fields_on_plate(
        crustal_thickness_m=np.full(len(world), 20_000.0),
        plateau_crust_m=plateau, buoyant_crust_time_m_yr=plateau * np.where(world[:, 2] > 0.0, 100e6, 20e6)
    )
    before = {name: _volume([absorb], name) for name in ("plateau_crust_m", "buoyant_crust_time_m_yr")}

    quad_merge.merge(keep, absorb, np.zeros((0, 3)))

    for name, volume in before.items():
        assert _volume([keep], name) == pytest.approx(volume, rel=1e-9), name
    live = keep.collect("plateau_crust_m") > 0.0
    dates = keep.collect("buoyant_crust_time_m_yr")[live] / keep.collect("plateau_crust_m")[live]
    assert dates.min() >= 20e6 * (1.0 - 1e-9) and dates.max() <= 100e6 * (1.0 + 1e-9)


@pytest.mark.parametrize("new_date", [0.0, 100.0])
def test_merge_dates_an_orphan_once_even_when_the_mapped_material_is_dated_zero(new_date):
    """One new cell and one survivor, with an orphan sub-cell nearest the survivor (#838)."""
    sub_area, target = np.ones(3), np.array([0, 1, 1])
    orphan, is_new = np.array([False, False, True]), np.array([True, False])
    plateau = np.array([6.0, 0.0, 2.0])
    moments = np.array([6.0 * new_date, 0.0, 2.0 * 100.0])

    def extensive(values):
        owed = values[0] + values[2]
        return np.where(is_new, owed, 0.0), np.zeros(2)

    new_moments, added = quad_merge._date_new_plateau(
        moments, plateau, extensive, sub_area, target, orphan, is_new, np.ones(2)
    )

    assert added.tolist() == [0.0, 0.0]
    assert new_moments[0] == pytest.approx(moments.sum())


def test_overflow_past_the_suture_cap_keeps_the_plateaus_date():
    keep = _cap(1, np.eye(3), _direction(0.0))
    absorb = _cap(2, ROTATED, _direction(2 * RADIUS - 3 * SPACING), crust_type="oceanic")
    keep.set_fields_on_plate(crustal_thickness_m=np.full(keep.node_count(), 0.8 * SUTURE_ACCRETION_MAX_HC_M))
    plateau = np.full(absorb.node_count(), 6_000.0)
    absorb.set_fields_on_plate(
        crustal_thickness_m=np.full(absorb.node_count(), 30_000.0),
        plateau_crust_m=plateau, buoyant_crust_time_m_yr=plateau * 40e6,
    )
    volume = _volume([absorb], "plateau_crust_m")

    quad_merge.merge(keep, absorb, np.zeros((0, 3)))

    assert _volume([keep], "plateau_crust_m") == pytest.approx(volume, rel=1e-9)
    plateau, moment = keep.collect("plateau_crust_m"), keep.collect("buoyant_crust_time_m_yr")
    np.testing.assert_allclose(moment, plateau * 40e6, rtol=1e-9, atol=1.0)
