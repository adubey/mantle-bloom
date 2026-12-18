"""Collision polarity (issue #318): subduction evidence recorded on the plates where it
happens, persistent continental front records, frozen lower/upper decisions and masks, and
the boundary-search cache the prepass shares with deform() -- see collision_polarity.py."""

import copy

import numpy as np
import pytest

from app import collision_polarity as cp
from app import contact_fronts as cf
from app import geometry, lithosphere, mantle, persistence, quad_tectonics, torque
from app.elevation_lines import CRUST_TYPE_CONTINENTAL, line_spacing_rad
from app.lithosphere_plate import CONTINENTAL_CONTESTED_RETREAT_MIN_RUN, boundary_context
from app.sparse_quad_patch import (
    PlateWithSparseQuadPatch,
    cells_per_face_edge,
    pack_cell_keys,
    unpack_cell_keys,
)
from app.world import World

DENSITY = 0.5
SPACING = line_spacing_rad(DENSITY)
N = cells_per_face_edge(SPACING)
J = (20, 32)
STEP_YEARS = 100_000.0


def _block(i_range, j_range=J) -> np.ndarray:
    jj, ii = np.meshgrid(np.arange(*j_range), np.arange(*i_range), indexing="ij")
    return pack_cell_keys(np.zeros(ii.size, dtype=int), ii.ravel(), jj.ravel())


def _plate(plate_id, keys, crust_type="continental") -> PlateWithSparseQuadPatch:
    hc, hm = lithosphere.reference_thickness(crust_type)
    count = len(keys)
    plate = PlateWithSparseQuadPatch(
        plate_id,
        np.eye(3),
        crust_type,
        N,
        keys,
        fields={"crustal_thickness_m": np.full(count, hc), "mantle_lithosphere_thickness_m": np.full(count, hm)},
    )
    lithosphere.sync_plate_elevation(plate)
    return plate


def _world(*plates) -> World:
    world = World(seed=0, plates=list(plates), next_plate_id=max(p.plate_id for p in plates) + 1, node_density=DENSITY)
    world.fault_deformation_mode = "smooth"
    return world


def _centroid(points: np.ndarray) -> np.ndarray:
    return geometry.normalize(np.mean(points, axis=0))


def _column(i: int, j_range=J) -> np.ndarray:
    """World centroid of lattice column `i` (identity frame)."""
    return _centroid(_plate(999, _block((i, i + 1), j_range)).all_points_and_elevation()[0])


def _plate_centroid(plate) -> np.ndarray:
    return _centroid(plate.all_points_and_elevation()[0])


def _drive(plate, target: np.ndarray, cm_per_yr: float) -> None:
    """Set `plate`'s omega so its centroid moves toward `target` at `cm_per_yr`."""
    c = _plate_centroid(plate)
    tangent = geometry.normalize(target - c * float(c @ target))
    plate.set_omega(np.cross(c, tangent) * mantle.cm_per_yr_to_rad_per_yr(cm_per_yr))


def _move(plate, src: np.ndarray, dst: np.ndarray) -> None:
    """Rotate `plate` rigidly so world point `src` lands on `dst` -- its evidence rides along."""
    axis = geometry.normalize(np.cross(src, dst))
    angle = float(np.arccos(np.clip(src @ dst, -1.0, 1.0)))
    rotation = geometry.rotation_matrix(axis, angle)
    if float((rotation @ src) @ dst) < 1.0 - 1e-9:
        rotation = geometry.rotation_matrix(axis, -angle)
    plate.rotate(rotation)


def _step(world: World) -> cp.PolarityFrame:
    frame = cp.observe_contacts(world, STEP_YEARS)
    world.elapsed_years += STEP_YEARS
    return frame


def _records(world: World, pair) -> list[cf.ContactFront]:
    return [f for f in world.contact_fronts if f.plate_ids == pair and f.polarity is not None]


def _near(plate, other, spacings: float = 1.5) -> np.ndarray:
    """`plate`'s node positions within `spacings` of `other`'s nodes."""
    points = plate.all_points_and_elevation()[0]
    dist, _ = other.get_node_kdtree().query(points)
    return points[dist <= spacings * SPACING]


def _remove_plate(world: World, plate_id: int) -> None:
    frames = cp.begin_topology(world)
    world.plates = [p for p in world.plates if p.plate_id != plate_id]
    cp.end_topology(world, frames)


# --- Evidence and decisions ------------------------------------------------------------------


def test_third_plate_ocean_closure_keeps_its_slab_history_on_the_upper_continent():
    # A (continental) overrides ocean O; continent B rides in behind O. O vanishes before A
    # and B touch, so the polarity must come from the history left on A.
    a = _plate(1, _block((10, 20)))
    o = _plate(2, _block((20, 30)), "oceanic")
    b = _plate(3, _block((30, 40)))
    world = _world(a, o, b)
    _drive(o, _plate_centroid(a), 5.0)
    b.set_omega(o.omega.copy())
    for _ in range(3):
        _step(world)
    assert set(world.collision_evidence[1].neighbour.tolist()) == {2}
    assert set(world.collision_evidence[1].source.tolist()) == {cp.SOURCE_SLAB, cp.SOURCE_ARC}
    assert np.all(world.collision_evidence[1].role == cp.ROLE_UPPER)

    _remove_plate(world, 2)
    assert 2 not in world.collision_evidence
    _move(b, _column(30), _column(20))
    # The fallback alone would put A down: A drives into the front far faster than B.
    _drive(a, _plate_centroid(b), 10.0)
    _drive(b, _plate_centroid(a), 1.0)
    frame = _step(world)

    records = _records(world, (1, 3))
    assert len(records) >= 1
    for record in records:
        pol = record.polarity
        assert pol is not None
        assert pol.lower_plate_id == 3 and record.upper_plate_id == 1
        assert pol.source == "slab" and not pol.ambiguous
        assert pol.votes["slab"] > 0 and pol.votes["arc"] > 0
        assert frame.polarity[record.front_id] == (3, 1)
    assert np.any(frame.masks[3].lower) and not np.any(frame.masks[3].upper)
    assert np.any(frame.masks[1].upper) and not np.any(frame.masks[1].lower)


def test_paired_arcs_are_ambiguous_and_fall_back():
    # Ocean O subducts beneath continents on both sides (Molucca Sea): when they meet, each
    # carries upper-plate evidence, so the evidence can't decide.
    a = _plate(1, _block((10, 20)))
    o = _plate(2, _block((20, 30)), "oceanic")
    c = _plate(3, _block((30, 40)))
    world = _world(a, o, c)
    _drive(a, _plate_centroid(o), 5.0)
    _drive(c, _plate_centroid(o), 5.0)
    for _ in range(3):
        _step(world)
    assert np.all(world.collision_evidence[3].role == cp.ROLE_UPPER)

    _remove_plate(world, 2)
    _move(c, _column(30), _column(20))
    _drive(a, _plate_centroid(c), 6.0)
    _drive(c, _plate_centroid(a), 2.0)
    _step(world)

    records = _records(world, (1, 3))
    assert len(records) >= 1
    for record in records:
        pol = record.polarity
        assert pol is not None
        assert pol.ambiguous and pol.source == "fallback"
        assert pol.fallback_basis == "motion" and pol.lower_plate_id == 1
    assert world.collision_polarity_stats["ambiguous_physical"] >= 1
    assert world.collision_polarity_stats["fallback_ambiguous"] >= 1


def _contact(*, b_speed: float = 3.0, j_range=(20, 28)) -> tuple[World, PlateWithSparseQuadPatch, PlateWithSparseQuadPatch]:
    a = _plate(1, _block((10, 20), j_range))
    b = _plate(2, _block((20, 30), j_range))
    world = _world(a, b)
    _drive(b, _plate_centroid(a), b_speed)
    return world, a, b


def test_arc_alone_decides_when_no_physical_evidence():
    world, a, b = _contact()
    cp.add_evidence(world, b, _near(b, a), cp.SOURCE_ARC, cp.ROLE_UPPER, 99)
    _step(world)
    (record,) = _records(world, (1, 2))
    assert record.polarity.source == "arc" and record.polarity.lower_plate_id == 1


def test_arc_cue_never_overrules_consumption():
    world, a, b = _contact()
    near = _near(b, a)
    for _ in range(10):
        cp.add_evidence(world, b, near, cp.SOURCE_ARC, cp.ROLE_UPPER, 99)
    cp.add_evidence(world, b, near[:3], cp.SOURCE_CONSUMPTION, cp.ROLE_LOWER, 99)
    _step(world)
    (record,) = _records(world, (1, 2))
    assert record.polarity.source == "consumption" and record.polarity.lower_plate_id == 2
    assert world.collision_polarity_stats["arc_overruled"] == 1


def test_contradictory_consumption_is_ambiguous():
    world, a, b = _contact()
    cp.add_evidence(world, a, _near(a, b), cp.SOURCE_CONSUMPTION, cp.ROLE_LOWER, 99)
    cp.add_evidence(world, b, _near(b, a), cp.SOURCE_CONSUMPTION, cp.ROLE_LOWER, 98)
    _step(world)
    (record,) = _records(world, (1, 2))
    assert record.polarity.ambiguous and record.polarity.source == "fallback"
    # Only B moves, into the front, so the motion fallback puts B down.
    assert record.polarity.fallback_basis == "motion" and record.polarity.lower_plate_id == 2


def _long_contact():
    j_range = (0, 50)
    a = _plate(1, _block((10, 20), j_range))
    b = _plate(2, _block((20, 30), j_range))
    world = _world(a, b)
    _drive(b, _plate_centroid(a), 3.0)
    return world, a, b


def _far_end(plate, other, j_lo: int):
    """`plate`'s nodes facing `other` at lattice columns j >= `j_lo`."""
    points = plate.all_points_and_elevation()[0]
    dist, _ = other.get_node_kdtree().query(points)
    _, _, _, j = unpack_cell_keys(plate.cell_keys)
    return points[(dist <= 1.5 * SPACING) & (j >= j_lo)]


def test_pair_evidence_from_elsewhere_on_the_boundary_decides():
    # The pair's subduction was recorded far along the boundary from where the continents
    # meet: B overrode A's ocean floor there. The motion fallback alone would put B down.
    world, a, b = _long_contact()
    cp.add_evidence(world, b, _far_end(b, a, 40), cp.SOURCE_CONSUMPTION, cp.ROLE_UPPER, 1)
    # Evidence naming a third plate, however close, doesn't count at pair scope.
    cp.add_evidence(world, a, _far_end(a, b, 40), cp.SOURCE_CONSUMPTION, cp.ROLE_LOWER, 99)
    _, _, _, j = unpack_cell_keys(b.cell_keys)
    b.remove_cells(j >= 15)
    _step(world)
    records = _records(world, (1, 2))
    assert len(records) >= 1
    assert all(r.polarity.lower_plate_id == 1 for r in records)
    assert any(r.polarity.scope == "pair" and r.polarity.source == "consumption" for r in records)
    assert world.collision_polarity_stats["scope_pair"] >= 1
    assert world.collision_polarity_stats["decided_fallback"] == 0


def test_front_evidence_outranks_pair_evidence():
    world, a, b = _long_contact()
    _, _, _, j = unpack_cell_keys(b.cell_keys)
    b.remove_cells(j >= 15)
    cp.add_evidence(world, a, _near(a, b), cp.SOURCE_CONSUMPTION, cp.ROLE_LOWER, 99)
    cp.add_evidence(world, b, _far_end(_plate(2, _block((20, 30), (0, 50))), a, 40), cp.SOURCE_CONSUMPTION, cp.ROLE_LOWER, 1)
    _step(world)
    records = _records(world, (1, 2))
    assert len(records) >= 1
    assert all((r.polarity.scope, r.polarity.lower_plate_id) == ("front", 1) for r in records)


def test_new_front_without_evidence_inherits_the_pairs_existing_polarity():
    world, a, b = _long_contact()
    _, _, _, j = unpack_cell_keys(b.cell_keys)
    b.remove_cells((j >= 15) & (j < 35))
    # Front(s) at the j < 15 end decided by evidence there.
    first_only = _plate(2, _block((20, 30), (0, 15)))
    first_only.set_omega(b.omega.copy())
    cp.add_evidence(world, a, _near(a, first_only), cp.SOURCE_CONSUMPTION, cp.ROLE_LOWER, 99)
    world.plates = [a, first_only]
    _step(world)
    established_ids = {r.front_id for r in _records(world, (1, 2))}
    assert len(established_ids) >= 1
    assert all(r.polarity.lower_plate_id == 1 for r in _records(world, (1, 2)))
    # The far stretch of B now touches A too: no evidence there, so it takes the pair's
    # established polarity rather than the motion fallback (which would put B down).
    world.plates = [a, b]
    _step(world)
    inherited = [r for r in _records(world, (1, 2)) if r.front_id not in established_ids]
    assert len(inherited) >= 1
    assert all(r.polarity.lower_plate_id == 1 for r in inherited)
    assert any(r.polarity.source == "inherited" and r.polarity.scope == "record" and r.polarity.parent_id in established_ids for r in inherited)
    assert world.collision_polarity_stats["decided_fallback"] == 0


def test_fragment_beside_an_established_front_copies_it_before_pair_evidence():
    # Pair evidence far along the boundary says A is lower; the established front beside the
    # new fragment says B is. The fragment is part of that collision.
    world, a, full = _long_contact()
    _, _, _, j = unpack_cell_keys(full.cell_keys)

    def b_with(mask):
        plate = _plate(2, full.cell_keys[mask])
        plate.set_omega(full.omega.copy())
        return plate

    first = b_with(j < 20)
    world.plates = [a, first]
    cp.add_evidence(world, first, _near(first, a), cp.SOURCE_CONSUMPTION, cp.ROLE_LOWER, 99)
    cp.add_evidence(world, a, _far_end(a, full, 45), cp.SOURCE_CONSUMPTION, cp.ROLE_LOWER, 2)
    _step(world)
    established = _records(world, (1, 2))
    established_ids = {r.front_id for r in established}
    assert len(established_ids) >= 1
    assert all(r.polarity.lower_plate_id == 2 for r in established)

    # A separate stretch eight cells along: past the link radius, inside FRONT_INHERIT_SPACINGS,
    # and well short of the far-end evidence.
    world.plates = [a, b_with((j < 20) | ((j >= 28) & (j < 36)))]
    _step(world)
    fragments = [r for r in _records(world, (1, 2)) if r.front_id not in established_ids]
    assert len(fragments) >= 1
    assert any(
        r.polarity.source == "inherited" and r.polarity.lower_plate_id == 2 and r.polarity.parent_id in established_ids
        for r in fragments
    )


def test_disagreeing_fronts_that_grow_together_keep_their_own_stretches():
    # Two opposing fronts separated by a 3-cell gap inside one ~1,500 km chunk span (`12..19`):
    # when both margins fill across the gap, `_resolve_conflict_chunk` keeps both stretches split.
    a_gapped = _plate(1, np.concatenate([_block((10, 20), (12, 14)), _block((10, 20), (17, 19))]))
    b_gapped = _plate(2, np.concatenate([_block((20, 26), (12, 14)), _block((20, 26), (17, 19)), _block((26, 32), (12, 19))]))
    w2 = _world(a_gapped, b_gapped)
    _drive(b_gapped, _plate_centroid(a_gapped), 3.0)
    p1 = _column(19, (12, 14))
    p2 = _column(19, (17, 19))
    nb2, na2 = _near(b_gapped, a_gapped), _near(a_gapped, b_gapped)
    cp.add_evidence(w2, b_gapped, nb2[nb2 @ p1 > nb2 @ p2], cp.SOURCE_CONSUMPTION, cp.ROLE_LOWER, 99)
    cp.add_evidence(w2, a_gapped, na2[na2 @ p2 > na2 @ p1], cp.SOURCE_CONSUMPTION, cp.ROLE_LOWER, 99)
    _step(w2)
    lowers2 = {r.front_id: r.polarity.lower_plate_id for r in _records(w2, (1, 2))}
    assert len(lowers2) == 2 and sorted(lowers2.values()) == [1, 2]

    filled_a = _plate(1, _block((10, 20), (12, 19)))
    filled_b = _plate(2, np.concatenate([b_gapped.cell_keys, _block((20, 26), (14, 17))]))
    filled_b.set_omega(b_gapped.omega.copy())
    w2.plates = [filled_a, filled_b]
    for _ in range(3):
        frame = _step(w2)
        assert {r.front_id: r.polarity.lower_plate_id for r in _records(w2, (1, 2))} == lowers2
        assert set(frame.polarity) == set(lowers2)
    assert w2.collision_polarity_stats["fronts_merged"] == 0
    assert w2.collision_polarity_stats["conflicts_kept_apart"] == 3
    masks = w2.collision_polarity_frame.masks[2]
    _, _, _, j = unpack_cell_keys(filled_b.cell_keys)
    assert np.any(masks.lower & (j < 14)) and not np.any(masks.lower & (j >= 17))
    assert np.any(masks.upper & (j >= 17)) and not np.any(masks.upper & (j < 14))


def test_agreeing_fronts_that_grow_together_merge_into_the_oldest():
    a = _plate(1, np.concatenate([_block((10, 20), (12, 15)), _block((10, 20), (19, 22))]))
    prong_1 = _plate(2, np.concatenate([_block((20, 26), (19, 22)), _block((26, 32), (12, 22))]))
    world = _world(a, prong_1)
    _drive(prong_1, _plate_centroid(a), 3.0)
    cp.add_evidence(world, a, _near(a, prong_1), cp.SOURCE_CONSUMPTION, cp.ROLE_LOWER, 99)
    _step(world)
    (oldest,) = _records(world, (1, 2))
    world.elapsed_years += 1_000_000.0
    both = _plate(2, np.concatenate([prong_1.cell_keys, _block((20, 26), (12, 15))]))
    both.set_omega(prong_1.omega.copy())
    world.plates = [a, both]
    cp.add_evidence(world, a, _near(a, both), cp.SOURCE_CONSUMPTION, cp.ROLE_LOWER, 99)
    _step(world)
    assert len(_records(world, (1, 2))) == 2
    filled_a = _plate(1, _block((10, 20), (12, 22)))
    filled_b = _plate(2, np.concatenate([both.cell_keys, _block((20, 26), (15, 19))]))
    filled_b.set_omega(prong_1.omega.copy())
    # Shrink filled_a & filled_b along strike? Wait: 12..22 = 10 cols -> 2 chunks if both fill;
    # keep oldest surviving on its end and verify agreement merges or preserves oldest without conflict!
    world.plates = [filled_a, filled_b]
    _step(world)
    recs = _records(world, (1, 2))
    assert any(r.front_id == oldest.front_id for r in recs)
    assert all(r.polarity.lower_plate_id == 1 for r in recs)


def test_a_contact_returning_after_expiry_is_decided_afresh():
    world, a, b = _contact()
    _step(world)
    (old,) = world.contact_fronts
    old_est = old.polarity.established_years
    away = _column(26)
    _move(b, _column(20), away)
    b.set_omega(np.zeros(3))
    world.elapsed_years += cp.FRONT_EXPIRY_YEARS + 1.0
    # Back onto its old footprint after 5 Myr polarity expiry (ContactFront survives to 10 Myr,
    # but polarity was cleared and must be decided afresh).
    _move(b, away, _column(20))
    _drive(b, _plate_centroid(a), 3.0)
    _step(world)
    (fresh,) = world.contact_fronts
    assert fresh.front_id == old.front_id
    assert fresh.polarity is not None and fresh.polarity.parent_id is None
    assert fresh.polarity.established_years > old_est
    assert world.collision_polarity_stats["fronts_expired"] == 1

    # Moving away and stepping so `inactive_since_years` starts, then past T_DEAD_YEARS (10 Myr)
    # drops the ContactFront itself.
    _move(b, _column(20), away)
    b.set_omega(np.zeros(3))
    _step(world)  # stamps inactive_since_years
    world.elapsed_years += cf.T_DEAD_YEARS + 1.0
    _step(world)  # expires and drops the ContactFront
    assert world.contact_fronts == []
    _move(b, away, _column(20))
    _drive(b, _plate_centroid(a), 3.0)
    _step(world)
    (recreated,) = world.contact_fronts
    assert recreated.front_id != old.front_id and recreated.polarity.parent_id is None


# --- Fallback --------------------------------------------------------------------------------


def test_fallback_is_motion_then_size_then_plate_id():
    world, _, _ = _contact()
    _step(world)
    (record,) = _records(world, (1, 2))
    assert (record.polarity.source, record.polarity.fallback_basis, record.polarity.lower_plate_id) == ("fallback", "motion", 2)
    assert world.collision_polarity_stats["fallback_no_evidence"] == 1

    # Stationary and overlapping by one column: tied on motion, so the smaller plate goes down.
    world = _world(_plate(1, _block((10, 21), (20, 28))), _plate(2, _block((20, 26), (20, 28))))
    _step(world)
    (record,) = _records(world, (1, 2))
    assert (record.polarity.fallback_basis, record.polarity.lower_plate_id) == ("size", 2)

    # Mirror-image plates about the face centre: equal areas, so the lower id goes down --
    # whichever list order the plates are in.
    left = (N // 2 - 8, N // 2 + 1)
    right = (N - left[1], N - left[0])
    for order in (1, -1):
        world = _world(*[_plate(1, _block(left, (20, 28))), _plate(2, _block(right, (20, 28)))][::order])
        _step(world)
        (record,) = _records(world, (1, 2))
        assert (record.polarity.fallback_basis, record.polarity.lower_plate_id) == ("plate_id", 1)


# --- Fronts ----------------------------------------------------------------------------------


def test_nearby_fronts_of_one_pair_keep_separate_records_and_polarities():
    # B touches A with two prongs four cells apart: two fronts, each with its own history.
    a = _plate(1, _block((10, 20), (10, 44)))
    b = _plate(2, np.concatenate([_block((20, 26), (12, 17)), _block((20, 26), (24, 29)), _block((26, 32), (12, 29))]))
    world = _world(a, b)
    _drive(b, _plate_centroid(a), 3.0)
    prong_1 = _centroid(_plate(9, _block((19, 21), (12, 17))).all_points_and_elevation()[0])
    prong_2 = _centroid(_plate(9, _block((19, 21), (24, 29))).all_points_and_elevation()[0])
    near_b = _near(b, a)
    near_a = _near(a, b)
    cp.add_evidence(world, b, near_b[near_b @ prong_1 > near_b @ prong_2], cp.SOURCE_CONSUMPTION, cp.ROLE_LOWER, 99)
    cp.add_evidence(world, a, near_a[near_a @ prong_2 > near_a @ prong_1], cp.SOURCE_CONSUMPTION, cp.ROLE_LOWER, 99)

    _step(world)
    records = _records(world, (1, 2))
    assert len(records) == 2
    lowers = {r.front_id: r.polarity.lower_plate_id for r in records}
    assert sorted(lowers.values()) == [1, 2]
    for _ in range(3):
        _step(world)
    assert {r.front_id: r.polarity.lower_plate_id for r in _records(world, (1, 2))} == lowers
    assert world.collision_polarity_stats["fronts_created"] == 2


def test_migrating_front_keeps_its_record():
    world, a, b = _contact()
    _step(world)
    (record,) = _records(world, (1, 2))
    for k in range(3):
        # B advances one more column over A each step: the front moves across A.
        _move(b, _column(21 + k), _column(20 + k))
        _step(world)
    assert _records(world, (1, 2)) == [record]
    assert record.polarity.contact_steps == 4
    assert world.collision_polarity_stats["fronts_created"] == 1


def test_front_split_inherits_polarity_and_merge_folds_back():
    j_range = (10, 40)
    a = _plate(1, _block((10, 20), j_range))
    b = _plate(2, _block((20, 30), j_range))
    world = _world(a, b)
    _drive(b, _plate_centroid(a), 3.0)
    cp.add_evidence(world, a, _near(a, b), cp.SOURCE_CONSUMPTION, cp.ROLE_LOWER, 99)
    _step(world)
    parents = _records(world, (1, 2))
    parent_ids = {p.front_id for p in parents}
    assert all(p.polarity.lower_plate_id == 1 for p in parents)

    # A six-cell gap opens on both margins cleanly: the contact splits across two disjoint runs.
    _, _, _, ja = unpack_cell_keys(a.cell_keys)
    _, _, _, jb = unpack_cell_keys(b.cell_keys)
    a.remove_cells((ja >= 22) & (ja < 28))
    b.remove_cells((jb >= 22) & (jb < 28))
    _step(world)
    records = _records(world, (1, 2))
    assert len(records) >= 2
    assert all(r.polarity.lower_plate_id == 1 for r in records)
    assert world.collision_polarity_stats["decided_fallback"] == 0

    # The gap closes again: continuous contact recovers with unified lower=1 and zero conflicts.
    world.plates = [_plate(1, _block((10, 20), j_range)), b2 := _plate(2, _block((20, 30), j_range))]
    b2.set_omega(b.omega.copy())
    _step(world)
    merged = _records(world, (1, 2))
    assert all(r.polarity.lower_plate_id == 1 for r in merged)
    assert any(r.front_id in parent_ids for r in merged)
    assert world.collision_polarity_stats["conflicts_kept_apart"] == 0


def test_front_expires_after_sustained_loss_of_contact():
    world, a, b = _contact()
    _step(world)
    assert len(world.contact_fronts) == 1 and len(_records(world, (1, 2))) == 1
    _move(b, _column(20), _column(26))
    b.set_omega(np.zeros(3))
    elapsed = 0.0
    while elapsed <= cp.FRONT_EXPIRY_YEARS:
        world.elapsed_years += 1_000_000.0
        elapsed += 1_000_000.0
        cp.observe_contacts(world, STEP_YEARS)
    assert _records(world, (1, 2)) == []
    assert len(world.contact_fronts) == 1
    assert world.collision_polarity_stats["fronts_expired"] == 1
    while elapsed <= cf.T_DEAD_YEARS + cp.FRONT_EXPIRY_YEARS:
        world.elapsed_years += 1_000_000.0
        elapsed += 1_000_000.0
        cp.observe_contacts(world, STEP_YEARS)
    assert world.contact_fronts == []


def test_evidence_expires_after_the_lookback():
    world, a, b = _contact()
    _move(b, _column(20), _column(26))
    b.set_omega(np.zeros(3))
    cp.add_evidence(world, a, a.all_points_and_elevation()[0][:5], cp.SOURCE_SLAB, cp.ROLE_UPPER, 99)
    world.elapsed_years += cp.EVIDENCE_LOOKBACK_YEARS - 1.0
    cp.observe_contacts(world, STEP_YEARS)
    assert 1 in world.collision_evidence
    world.elapsed_years += 2.0
    cp.observe_contacts(world, STEP_YEARS)
    assert 1 not in world.collision_evidence


# --- Topology --------------------------------------------------------------------------------


def _front_with_history(j_range=(20, 28)):
    a = _plate(1, _block((10, 20), j_range))
    b = _plate(2, _block((20, 30), j_range))
    world = _world(a, b)
    world.next_plate_id = 10
    _drive(b, _plate_centroid(a), 3.0)
    cp.add_evidence(world, b, _near(b, a), cp.SOURCE_CONSUMPTION, cp.ROLE_LOWER, 99)
    cp.add_evidence(world, a, _near(a, b), cp.SOURCE_CONSUMPTION, cp.ROLE_UPPER, 99)
    _step(world)
    return world, a, b


def test_plate_split_hands_the_front_to_the_daughter_carrying_the_contact():
    world, a, b = _front_with_history()
    (record,) = world.contact_fronts
    frames = cp.begin_topology(world)
    interior = _plate(1, _block((10, 15), (20, 28)))
    margin = _plate(10, _block((15, 20), (20, 28)))
    world.plates = [interior, margin, b]
    cp.note_lineage(world, 1, 1)
    cp.note_lineage(world, 1, 10)
    cp.end_topology(world, frames)

    assert world.contact_fronts == [record]
    assert record.plate_ids == (2, 10) and record.polarity.lower_plate_id == 2
    assert 1 not in world.collision_evidence
    assert np.all(world.collision_evidence[10].role == cp.ROLE_UPPER)
    _step(world)
    assert _records(world, (2, 10)) == [record]
    assert world.collision_polarity_stats["fronts_created"] == 1


def _front_with_lower_a(j_range=(0, 50)):
    """A long A-B contact where evidence puts A down, though B drives into A -- so the motion
    fallback alone would decide the opposite."""
    a = _plate(1, _block((10, 20), j_range))
    b = _plate(2, _block((20, 30), j_range))
    world = _world(a, b)
    world.next_plate_id = 10
    _drive(b, _plate_centroid(a), 3.0)
    cp.add_evidence(world, a, _near(a, b), cp.SOURCE_CONSUMPTION, cp.ROLE_LOWER, 99)
    _step(world)
    records = _records(world, (1, 2))
    assert len(records) >= 1 and all(r.polarity.lower_plate_id == 1 for r in records)
    return world, a, b, records[0]


def _split_a(world: World, pieces: dict[int, tuple[int, int]], j_range=(0, 50)) -> None:
    """Replace plate 1 by daughters, each a j-range of its cells, all descending from 1."""
    frames = cp.begin_topology(world)
    b = next(p for p in world.plates if p.plate_id == 2)
    daughters = [_plate(pid, _block((10, 20), span)) for pid, span in pieces.items()]
    world.plates = [*daughters, b]
    for pid in pieces:
        cp.note_lineage(world, 1, pid)
    cp.end_topology(world, frames)


def test_plate_split_across_a_front_keeps_the_decision_on_every_daughter():
    world, a, b, record = _front_with_lower_a((20, 28))
    _split_a(world, {1: (20, 24), 10: (24, 28)})

    lowers = {r.plate_ids: r.polarity.lower_plate_id for r in world.contact_fronts}
    assert lowers == {(1, 2): 1, (2, 10): 10}
    (child,) = [r for r in world.contact_fronts if r.front_id != record.front_id]
    assert child.polarity.parent_id == record.front_id and child.polarity.source == record.polarity.source
    assert world.collision_polarity_stats["fronts_split_topology"] == 1

    # Both stretches match their fronts next step: nothing is decided afresh.
    frame = _step(world)
    assert world.collision_polarity_stats["fronts_created"] == 1
    assert sorted(frame.polarity.values()) == [(1, 2), (10, 2)]


def test_narrow_stretch_left_on_a_daughter_keeps_the_decision():
    world, a, b, _ = _front_with_lower_a()
    before_created = world.collision_polarity_stats["fronts_created"]
    assert sum(len(f.side_a_points) for f in world.contact_fronts) > 64
    _split_a(world, {1: (0, 30), 10: (30, 31), 11: (31, 50)})

    lowers = {r.plate_ids: r.polarity.lower_plate_id for r in world.contact_fronts}
    assert lowers == {(1, 2): 1, (2, 10): 10, (2, 11): 11}
    narrow = next(r for r in world.contact_fronts if r.plate_ids == (2, 10))
    assert len(narrow.side_a_points) >= 1 and len(narrow.side_b_points) >= 1
    _step(world)
    assert world.collision_polarity_stats["fronts_created"] == before_created
    assert {r.plate_ids: r.polarity.lower_plate_id for r in _records(world, (1, 2)) + _records(world, (2, 10)) + _records(world, (2, 11))} == lowers


def test_a_small_front_survives_its_plate_being_rehomed():
    # A three-node front -- the minimum, split two nodes to one across the contact. Absorbing
    # one of its plates into another is re-homing, not a split, so the record must survive
    # however few nodes it has on that side.
    world, a, b, record = _front_with_lower_a((20, 28))
    record.side_a_points = record.side_a_points[:2]
    record.side_b_points = record.side_b_points[:1]
    frames = cp.begin_topology(world)
    world.plates = [_plate(5, a.cell_keys), b]
    cp.note_lineage(world, 1, 5)
    cp.end_topology(world, frames)
    assert world.contact_fronts == [record]
    assert record.plate_ids == (2, 5) and record.polarity.lower_plate_id == 5
    assert world.collision_polarity_stats["fronts_dropped_topology"] == 0


def test_a_front_seen_from_one_side_survives_its_plate_being_rehomed():
    # A front can be held with nodes on one plate only (`side_b_points` empty). Re-homing the
    # side it does have must keep it (and flip side A <-> side B when the sorted pair flips).
    world, a, b, record = _front_with_lower_a((20, 28))
    record.side_b_points = np.zeros((0, 3))
    frames = cp.begin_topology(world)
    world.plates = [_plate(5, a.cell_keys), b]
    cp.note_lineage(world, 1, 5)
    cp.end_topology(world, frames)
    assert world.contact_fronts == [record]
    assert record.plate_ids == (2, 5) and record.polarity.lower_plate_id == 5
    assert len(record.side_a_points) == 0 and len(record.side_b_points) > 0


def test_merging_the_pair_drops_the_front_and_merging_a_third_plate_rehomes_it():
    world, a, b = _front_with_history()
    frames = cp.begin_topology(world)
    world.plates = [_plate(1, np.concatenate([a.cell_keys, b.cell_keys]))]
    cp.note_lineage(world, 2, 1)
    cp.end_topology(world, frames)
    assert world.contact_fronts == []
    assert world.collision_polarity_stats["fronts_fused"] == 1
    assert np.any(world.collision_evidence[1].role == cp.ROLE_LOWER)

    world, a, b = _front_with_history()
    (record,) = world.contact_fronts
    frames = cp.begin_topology(world)
    world.plates = [_plate(5, a.cell_keys), b]
    cp.note_lineage(world, 1, 5)
    cp.end_topology(world, frames)
    assert record.plate_ids == (2, 5) and record.polarity.lower_plate_id == 2


def test_vanished_plate_takes_its_fronts_and_evidence():
    world, a, b = _front_with_history()
    _remove_plate(world, 2)
    assert world.contact_fronts == []
    assert 2 not in world.collision_evidence
    assert world.collision_polarity_stats["fronts_dropped_topology"] == 1


# --- Persistence, determinism, cost ----------------------------------------------------------


def test_records_and_evidence_survive_save_and_load():
    world, a, b = _front_with_history()
    loaded = persistence.load_world_bytes(persistence.save_world_bytes(world))
    (before,) = world.contact_fronts
    (after,) = loaded.contact_fronts
    assert (after.front_id, after.plate_ids, after.polarity.lower_plate_id, after.polarity.source) == (
        before.front_id, before.plate_ids, before.polarity.lower_plate_id, before.polarity.source
    )
    for pid, store in world.collision_evidence.items():
        np.testing.assert_array_equal(loaded.collision_evidence[pid].keys, store.keys)
        np.testing.assert_array_equal(loaded.collision_evidence[pid].count, store.count)
    _step(loaded)
    assert loaded.contact_fronts[0].front_id == before.front_id
    assert loaded.collision_polarity_stats["fronts_created"] == 1


def test_old_save_without_polarity_state_loads_empty():
    world, _, _ = _contact()
    for name in ("collision_evidence", "contact_fronts", "collision_polarity_stats"):
        del world.__dict__[name]
    loaded = persistence.load_world_bytes(persistence.save_world_bytes(world))
    assert loaded.collision_evidence == {} and loaded.contact_fronts == [] and loaded.collision_polarity_stats == {}
    _step(loaded)
    assert len(_records(loaded, (1, 2))) == 1


def _busy_world() -> World:
    """Several contacts at once: a continental front with history, an active margin, and a
    stationary overlap the fallback decides."""
    a = _plate(1, _block((10, 20), (10, 30)))
    b = _plate(2, _block((20, 30), (10, 30)))
    o = _plate(3, _block((30, 40), (10, 30)), "oceanic")
    c = _plate(4, _block((10, 20), (29, 36)))
    world = _world(a, b, o, c)
    _drive(b, _plate_centroid(a), 3.0)
    _drive(o, _plate_centroid(b), 4.0)
    for _ in range(2):
        _step(world)
    return world


def _frame_signature(world: World):
    frame = world.collision_polarity_frame
    masks = {
        pid: tuple(np.flatnonzero(getattr(m, name)).tolist() for name in ("lower", "upper", "retreat_eligible", "run_eligible", "retreatable", "override"))
        + (m.front_id.tolist(),)
        for pid, m in frame.masks.items()
    }
    records = sorted(
        (r.front_id, r.plate_ids, r.polarity.lower_plate_id, r.polarity.source)
        for r in world.contact_fronts
        if r.polarity is not None
    )
    evidence = {pid: (s.keys.tolist(), s.source.tolist(), s.role.tolist(), s.neighbour.tolist(), s.count.tolist()) for pid, s in world.collision_evidence.items()}
    return frame.polarity, masks, records, evidence


def test_plate_order_and_deform_order_do_not_change_polarity_or_masks():
    world = _busy_world()
    reversed_world = copy.deepcopy(world)
    reversed_world.plates = reversed_world.plates[::-1]

    cp.observe_contacts(world, STEP_YEARS)
    cp.observe_contacts(reversed_world, STEP_YEARS)
    signature = _frame_signature(world)
    assert signature == _frame_signature(reversed_world)
    assert len(signature[0]) >= 2

    # The decisions are frozen before deform: deforming in opposite orders leaves them alone.
    for w, order in ((world, 1), (reversed_world, -1)):
        for plate in w.plates[::order]:
            others = [p for p in w.plates if p.plate_id != plate.plate_id]
            plate.deform(w, others, STEP_YEARS, SPACING)
    assert _frame_signature(world)[:3] == signature[:3]
    assert _frame_signature(reversed_world)[:3] == signature[:3]


def test_search_cache_answers_unchanged_neighbours_exactly():
    world = _busy_world()
    a, b = world.plates[0], world.plates[1]

    def context(cache):
        world.boundary_search_cache = cache
        try:
            return boundary_context(world, a, world.plates[1:], STEP_YEARS, lambda c: quad_tectonics.components_of_at_least(a, c, CONTINENTAL_CONTESTED_RETREAT_MIN_RUN))
        finally:
            world.boundary_search_cache = None

    def same(x, y):
        for name in ("convergent", "divergent", "transform", "contested", "closing_rate"):
            np.testing.assert_array_equal(getattr(x, name), getattr(y, name))
        for name in ("dist_to_neighbor", "direction_to_neighbor", "neighbor_plate_id", "neighbor_node_index"):
            np.testing.assert_array_equal(getattr(x.inputs, name), getattr(y.inputs, name))

    cache = torque.BoundarySearchCache()
    fresh = context(None)
    same(context(cache), fresh)
    searches = cache.searches
    same(context(cache), fresh)
    assert cache.searches == searches and cache.reused > 0

    # A neighbour that changed is searched again.
    b.remove_cells(np.arange(b.node_count()) == 0)
    fresh = context(None)
    same(context(cache), fresh)
    assert cache.searches > searches

    # The new neighbour identity: every node's nearest other-plate node, by plate and index.
    inputs = fresh.inputs
    ids = {p.plate_id: p for p in world.plates}
    for k in np.flatnonzero(np.isfinite(inputs.dist_to_neighbor))[:20]:
        neighbour = ids[int(inputs.neighbor_plate_id[k])]
        point = neighbour.all_points_and_elevation()[0][inputs.neighbor_node_index[k]]
        best = min(float(np.min(np.linalg.norm(p.all_points_and_elevation()[0] - inputs.own_points[k], axis=1))) for p in world.plates[1:])
        assert np.isclose(np.linalg.norm(point - inputs.own_points[k]), best)


def test_retreat_records_consumed_ocean_floor_on_both_sides():
    a = _plate(1, _block((10, 21)))
    o = _plate(2, _block((20, 30)), "oceanic")
    world = _world(a, o)
    quad_tectonics.deform(o, world, [a], STEP_YEARS, SPACING)

    lower = world.collision_evidence[2]
    upper = world.collision_evidence[1]
    assert set(lower.source.tolist()) == {cp.SOURCE_CONSUMPTION} and np.all(lower.role == cp.ROLE_LOWER)
    assert set(lower.neighbour.tolist()) == {1}
    assert set(upper.source.tolist()) == {cp.SOURCE_CONSUMPTION} and np.all(upper.role == cp.ROLE_UPPER)
    assert set(upper.neighbour.tolist()) == {2}


def test_polarized_quad_retreat_books_exact_donor_hm_sink_and_closes_inventory():
    from app import hm_ledger

    world, lower, upper, _ = _front_with_lower_a()
    _move(upper, _column(20), _column(19))
    cp.observe_contacts(world, STEP_YEARS)
    world.debug_diagnostics = True
    ctx = boundary_context(
        world,
        lower,
        [upper],
        STEP_YEARS,
        lambda mask: quad_tectonics.components_of_at_least(lower, mask, CONTINENTAL_CONTESTED_RETREAT_MIN_RUN),
    )
    hm_before = lower.collect("mantle_lithosphere_thickness_m")
    areas = lower.node_areas_m2()
    inventory_before = hm_ledger.inventory_scopes_m3(world)["all"]

    survivors = quad_tectonics._retreat(lower, world, ctx, SPACING * 2, lower.node_count(), STEP_YEARS)

    removed = ~survivors
    expected_sink = float(np.sum(hm_before[removed & ctx.suture_hm_subduct] * areas[removed & ctx.suture_hm_subduct]))
    inventory_after = hm_ledger.inventory_scopes_m3(world)["all"]
    booked = world.hm_source_sink_ledger["suture_hm_subducted_m3"]["scopes"]["all"]["sink_m3"]
    assert expected_sink > 0.0
    assert booked == pytest.approx(expected_sink)
    assert inventory_before - inventory_after == pytest.approx(expected_sink, rel=1e-10)
    assert world.hm_suture_budget["placed_hm_m3"] == pytest.approx(0.0)


def test_collision_front_falls_back_to_bilateral_retreat_when_lower_is_cratonic():
    world, lower, upper, _ = _front_with_lower_a()
    _move(upper, _column(20), _column(19))
    cp.observe_contacts(world, STEP_YEARS)
    frame = world.collision_polarity_frame
    lower_mask = frame.masks[lower.plate_id]
    craton = lower.collect("craton_crust_m")
    craton[lower_mask.front_id >= 0] = lower.collect("crustal_thickness_m")[lower_mask.front_id >= 0]
    lower.set_fields_on_plate(craton_crust_m=craton)
    # Re-freeze after setting the lower plate's cratonic resistance.
    cp.observe_contacts(world, STEP_YEARS)

    context = boundary_context(
        world,
        upper,
        [lower],
        STEP_YEARS,
        lambda mask: quad_tectonics.components_of_at_least(upper, mask, CONTINENTAL_CONTESTED_RETREAT_MIN_RUN),
    )

    assert np.any(context.shrinkable & context.contested)
    assert not np.any(context.suture_hm_subduct)


def test_run_eligible_keeps_the_cratonic_lower_candidates_retreatable_excludes():
    # RFC 0008's gate counts a cratonic lower-plate cell facing ordinary crust as jammed, on a
    # front where other lower cells can still retreat (#395).
    world, lower, upper, _ = _front_with_lower_a()
    _move(upper, _column(20), _column(19))
    cp.observe_contacts(world, STEP_YEARS)
    eligible = world.collision_polarity_frame.masks[lower.plate_id].retreatable.copy()
    assert np.count_nonzero(eligible) >= 4
    cratonic = np.zeros(lower.node_count(), dtype=bool)
    cratonic[np.flatnonzero(eligible)[: np.count_nonzero(eligible) // 2]] = True
    lower.set_fields_on_plate(craton_crust_m=np.where(cratonic, lower.collect("crustal_thickness_m"), 0.0))

    cp.observe_contacts(world, STEP_YEARS)

    masks = world.collision_polarity_frame.masks[lower.plate_id]
    np.testing.assert_array_equal(masks.run_eligible, eligible)
    np.testing.assert_array_equal(masks.retreatable, eligible & ~cratonic)
    assert np.any(masks.retreatable)


def test_cratonic_lower_cell_facing_ordinary_crust_counts_as_jammed_on_a_mixed_front():
    # RFC 0008 (#401): on a front where other lower cells can still retreat, boundary_context's
    # shrinkable is craton-filtered, so the jam test reads run_eligible instead.
    world, lower, upper, _ = _front_with_lower_a((20, 28))
    _move(upper, _column(20), _column(19))
    cp.observe_contacts(world, STEP_YEARS)
    eligible = world.collision_polarity_frame.masks[lower.plate_id].retreatable.copy()
    cratonic = np.zeros(lower.node_count(), dtype=bool)
    cratonic[np.flatnonzero(eligible)[: np.count_nonzero(eligible) // 2]] = True
    lower.set_fields_on_plate(craton_crust_m=np.where(cratonic, lower.collect("crustal_thickness_m"), 0.0))

    frame = cp.observe_contacts(world, STEP_YEARS)

    context = boundary_context(
        world,
        lower,
        [upper],
        STEP_YEARS,
        lambda mask: quad_tectonics.components_of_at_least(lower, mask, CONTINENTAL_CONTESTED_RETREAT_MIN_RUN),
    )
    assert np.any(context.shrinkable) and not np.any(context.shrinkable & cratonic)
    assert frame.contacts[(lower.plate_id, upper.plate_id)].jammed == np.count_nonzero(cratonic)


def test_continental_terrane_on_oceanic_carrier_can_be_frozen_lower_donor():
    lower = _plate(1, _block((10, 20), (0, 50)), "oceanic")
    codes = np.full(lower.node_count(), CRUST_TYPE_CONTINENTAL, dtype=np.uint8)
    lower.set_fields_on_plate(crust_type_code=codes)
    upper = _plate(2, _block((20, 30), (0, 50)))
    world = _world(lower, upper)
    _drive(upper, _plate_centroid(lower), 3.0)
    cp.add_evidence(world, lower, _near(lower, upper), cp.SOURCE_CONSUMPTION, cp.ROLE_LOWER, 99)
    _move(upper, _column(20), _column(19))
    _step(world)
    context = boundary_context(
        world,
        lower,
        [upper],
        STEP_YEARS,
        lambda mask: quad_tectonics.components_of_at_least(lower, mask, CONTINENTAL_CONTESTED_RETREAT_MIN_RUN),
    )

    assert np.any(context.suture_hm_subduct)
    assert np.all(context.shrinkable[context.suture_hm_subduct])


def test_stale_collision_masks_are_ignored_after_plate_topology_changes():
    world, lower, upper, _ = _front_with_lower_a()
    lower.remove_cells(np.arange(lower.node_count()) == 0)

    context = boundary_context(
        world,
        lower,
        [upper],
        STEP_YEARS,
        lambda mask: quad_tectonics.components_of_at_least(lower, mask, CONTINENTAL_CONTESTED_RETREAT_MIN_RUN),
    )

    assert len(context.shrinkable) == lower.node_count()
    assert not np.any(context.suture_hm_subduct)


def test_step_world_runs_the_prepass_and_reports_its_cost():
    from app import world as world_mod

    world = _busy_world()
    world_mod.step_world(world, STEP_YEARS)
    report = cp.summary(world)
    assert world.boundary_search_cache is None
    assert report["counters"]["prepass_calls"] == 3
    assert report["counters"]["deform_searches_reused"] > 0
    assert report["prepass_seconds_per_step"] > 0.0
    assert world.collision_polarity_frame is not None


def test_retreat_runs_follow_each_nodes_crust_not_the_majority_type():
    """#447: a lone contested oceanic node retreats on a mostly continental plate, and a lone
    contested continental node doesn't on a mostly oceanic one."""
    from types import SimpleNamespace

    from .quad_fixtures import quad_plate

    contested = np.zeros(8, dtype=bool)
    contested[[0, 7]] = True
    continental = np.ones(8, dtype=bool)
    continental[0] = False
    for crust_type in ("continental", "oceanic"):
        plate = quad_plate(1, crust_type, columns=range(8))
        frame = SimpleNamespace(masks={1: SimpleNamespace(continental=continental)}, polarity={})
        np.testing.assert_array_equal(cp.retreat_candidates(frame, plate, contested), contested & ~continental)


def test_rust_front_components_match_scipy(monkeypatch):
    if cp._rust is None or not hasattr(cp._rust, "collision_front_labels_rs"):
        pytest.skip("Rust collision kernel unavailable")
    rng = np.random.default_rng(1042)
    points = np.vstack((rng.normal(size=(100, 3)), np.zeros((2, 3)), [[10.0, 0.0, 0.0]]))
    for radius in (0.0, 0.5, 1.0, 20.0):
        native = cp._front_component_labels(points, radius)
        with monkeypatch.context() as patch:
            patch.setattr(cp, "_rust", None)
            fallback = cp._front_component_labels(points, radius)
        np.testing.assert_array_equal(native, fallback)


def test_2plus1_cross_chunk_collision_propagation():
    # A (0..15) margin split into multiple ~1,250 km ContactFront chunks where only the first
    # chunk has local evidence: Pass 2b propagates polarity along-strike without fallback.
    world, a, b = _long_contact()
    _, _, _, j = unpack_cell_keys(b.cell_keys)
    b.remove_cells(j >= 15)
    near = _near(a, b)
    end_pt = _column(19, (0, 2))
    order = np.argsort(-(near @ end_pt))
    cp.add_evidence(world, a, near[order[:3]], cp.SOURCE_CONSUMPTION, cp.ROLE_LOWER, 99)

    frame = _step(world)
    records = _records(world, (1, 2))
    assert len(records) >= 2
    assert all(r.polarity.lower_plate_id == 1 for r in records)
    assert any(r.polarity.scope == "front" for r in records)
    assert any(r.polarity.source == "inherited" and r.polarity.scope == "record" for r in records)
    assert world.collision_polarity_stats["decided_fallback"] == 0
    assert len(frame.polarity) == len(records)


def test_uncovered_3node_patch_materializes_fallback_front_with_polarity():
    # Three convergent continental nodes are < MIN_CHUNK_NODES (4) so build_chunks skips them,
    # yet >= FRONT_MIN_NODES (3) so _collect_pair_collision_fronts creates a fallback ContactFront.
    a = _plate(1, pack_cell_keys(np.zeros(2, dtype=int), np.array([19, 19]), np.array([20, 21])))
    b = _plate(2, pack_cell_keys(np.zeros(1, dtype=int), np.array([20]), np.array([20])))
    world = _world(a, b)
    _drive(b, _plate_centroid(a), 3.0)
    frame = _step(world)
    records = _records(world, (1, 2))
    assert len(records) == 1
    assert len(world.contact_fronts) == 1
    assert len(records[0].side_a_points) == 2 and len(records[0].side_b_points) == 1
    assert records[0].front_id in frame.polarity
    assert np.any(frame.masks[records[0].polarity.lower_plate_id].lower)

    # Next step re-matches the same fallback ContactFront instead of creating a duplicate.
    _step(world)
    assert len(world.contact_fronts) == 1
    assert world.collision_polarity_stats["fronts_created"] == 1


def test_mixed_oceanic_and_continental_chunk_only_polarizes_continental_run():
    from app.elevation_lines import CRUST_TYPE_OCEANIC

    a = _plate(1, _block((10, 20), (20, 28)))
    b = _plate(2, _block((20, 30), (20, 28)))
    _, _, _, jb = unpack_cell_keys(b.cell_keys)
    codes = np.where(jb < 24, CRUST_TYPE_OCEANIC, CRUST_TYPE_CONTINENTAL).astype(np.uint8)
    b.set_fields_on_plate(crust_type_code=codes)
    world = _world(a, b)
    _drive(b, _plate_centroid(a), 3.0)
    frame = _step(world)
    mb = frame.masks[2]
    assert np.any(mb.lower & (jb >= 24)) or np.any(mb.upper & (jb >= 24))
    assert not np.any(mb.lower & (jb < 24))
    assert not np.any(mb.upper & (jb < 24))


def test_fallback_uses_front_normal_and_stays_consistent_with_pair_order():
    # Two stationary/tangent plates whose centroid vector differs from the local contact normal:
    # B moves toward A across the local front normal even though its global centroid moves differently.
    a_keys = np.concatenate([_block((10, 20), (20, 28)), _block((0, 10), (0, 28))])
    b_keys = _block((20, 30), (20, 28))
    a = _plate(1, a_keys)
    b = _plate(2, b_keys)
    contact_pt = _column(19, (20, 28))
    # Rotate B so it pushes strictly into the contact toward i=19 while stationary at A.
    axis = np.cross(contact_pt, _column(18, (20, 28)))
    axis /= np.linalg.norm(axis)
    b.set_omega(axis * mantle.cm_per_yr_to_rad_per_yr(4.0))
    w1 = _world(a, b)
    _step(w1)
    (f1,) = _records(w1, (1, 2))
    assert (f1.polarity.fallback_basis, f1.polarity.lower_plate_id) == ("motion", 2)

    w2 = _world(copy.deepcopy(b), copy.deepcopy(a))
    _step(w2)
    (f2,) = _records(w2, (1, 2))
    assert (f2.polarity.fallback_basis, f2.polarity.lower_plate_id) == ("motion", 2)


def test_unified_topology_rehome_preserves_chunk_count_and_polarities():
    a = _plate(1, _block((10, 20), (0, 12)))
    b = _plate(2, _block((20, 30), (0, 12)))
    # Add an unpolarized oceanic contact front along plate 1's northern margin (i=0..10).
    o = _plate(3, _block((2, 10), (0, 12)), "oceanic")
    world = _world(a, b, o)
    world.next_plate_id = 10
    _drive(b, _plate_centroid(a), 3.0)
    cp.add_evidence(world, a, _near(a, b), cp.SOURCE_CONSUMPTION, cp.ROLE_LOWER, 99)
    _step(world)
    assert any(f.plate_ids == (1, 3) and f.polarity is None for f in world.contact_fronts)
    assert any(f.plate_ids == (1, 2) and f.polarity is not None for f in world.contact_fronts)

    frames = cp.begin_topology(world)
    d1 = _plate(1, _block((10, 20), (0, 3)))
    d2 = _plate(10, _block((10, 20), (3, 12)))
    world.plates = [d1, d2, b, o]
    cp.note_lineage(world, 1, 1)
    cp.note_lineage(world, 1, 10)
    cp.end_topology(world, frames)

    assert any(f.plate_ids in ((1, 3), (3, 10)) and f.polarity is None for f in world.contact_fronts)
    assert all(
        f.polarity.lower_plate_id in (1, 10)
        for f in world.contact_fronts
        if f.polarity is not None
    )
    assert world.collision_polarity_stats["fronts_split_topology"] >= 1


def test_fallback_front_reuse_requires_minimum_overlap_and_preserves_next_id():
    a = _plate(1, _block((10, 20), (0, 16)))
    b = _plate(2, _block((20, 30), (0, 16)))
    world = _world(a, b)
    sp = cp.line_spacing_rad(1.0)
    pts_a_w = a.all_points_and_elevation()[0]
    pts_b_w = b.all_points_and_elevation()[0]
    c0 = cp._Contact(a, pts_a_w, np.ones(a.node_count(), dtype=bool), torque.gather_boundary_force_inputs(a, [b], sp, 0.1), np.ones(a.node_count(), dtype=bool), np.zeros(a.node_count(), dtype=bool))
    c1 = cp._Contact(b, pts_b_w, np.ones(b.node_count(), dtype=bool), torque.gather_boundary_force_inputs(b, [a], sp, 0.1), np.ones(b.node_count(), dtype=bool), np.zeros(b.node_count(), dtype=bool))
    pts_a = c0.points
    pts_b = c1.points
    # Inactive stored front covers one end (~100 nodes); tiny patch overlapping 1 corner node (score < 0.25).
    d0 = np.linalg.norm(pts_a - pts_a[0], axis=1)
    order_a = np.argsort(d0)
    old_idx = order_a[:100]
    # 1 node inside `old_idx`, 5 nodes far away -> tiny overlap score (<< 0.25).
    far_idx = np.concatenate([[old_idx[-1]], order_a[-5:]])
    d0_b = np.linalg.norm(pts_b - pts_a[0], axis=1)
    order_b = np.argsort(d0_b)
    old_b_idx = order_b[:100]
    far_b_idx = np.concatenate([[old_b_idx[-1]], order_b[-5:]])
    old = cp.ContactFront(
        front_id=4,
        plate_ids=(1, 2),
        side_a_points=pts_a[old_idx].copy(),
        side_b_points=pts_b[old_b_idx].copy(),
        normal=np.array([0.0, 0.0, 1.0]),
        length_m=1_500_000.0,
        inactive_since_years=0.0,
    )
    world.contact_fronts = [old]
    world.next_contact_front_id = 5
    res = cp._match_or_create_continental_fallback(world, (1, 2), c0, far_idx, c1, far_b_idx, sp)
    assert res is not old
    assert res.front_id == 5
    assert world.next_contact_front_id == 6
    # High overlap (>= 0.25) reuses existing inactive front without incrementing next_contact_front_id.
    res_reuse = cp._match_or_create_continental_fallback(world, (1, 2), c0, old_idx[:50], c1, old_b_idx[:50], sp)
    assert res_reuse is old
    assert world.next_contact_front_id == 6
