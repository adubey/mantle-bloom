"""Per-step deformation on sparse quad plates (issue #228 Phase 4): the cell-graph topology
primitives, 2D boundary retreat/advance, and the step passes that had to learn about quad
plates (volcanism, gap filling, overlap tracking, merge eligibility) -- see
quad_tectonics.py."""

import numpy as np
import pytest

from app import (
    continental_ledger,
    gaps,
    geometry,
    lithosphere,
    merge_split,
    orogeny,
    plates,
    quad_tectonics,
    terranes,
)
from app.hydroclimate import volcanism
from app.elevation_lines import CRUST_TYPE_CONTINENTAL, CRUST_TYPE_OCEANIC, line_spacing_rad
from app.lithosphere_plate import (
    CONTINENTAL_AREA_BUDGET_MULT,
    CONTINENTAL_BUDGET_HC_FRACTION,
    CONTINENTAL_CONTESTED_RETREAT_MIN_RUN,
    EXTEND_THRESHOLD_MULTIPLIER,
    SUTURE_ACCRETION_MAX_HC_M,
    SUTURE_ACCRETION_SPREAD_NODES,
    boundary_context,
    new_plate,
)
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


def _block(i_range, j_range, face: int = 0) -> np.ndarray:
    jj, ii = np.meshgrid(np.arange(*j_range), np.arange(*i_range), indexing="ij")
    return pack_cell_keys(np.full(ii.size, face), ii.ravel(), jj.ravel())


def _plate(plate_id, keys, crust_type="oceanic", frame=None, **fields) -> PlateWithSparseQuadPatch:
    count = len(keys)
    hc, hm = lithosphere.reference_thickness(crust_type)
    defaults = {
        "crustal_thickness_m": np.full(count, hc),
        "mantle_lithosphere_thickness_m": np.full(count, hm),
    }
    defaults.update(fields)
    plate = PlateWithSparseQuadPatch(plate_id, np.eye(3) if frame is None else frame, crust_type, N, keys, fields=defaults)
    if "elevation" not in fields:
        lithosphere.sync_plate_elevation(plate)
    return plate


def _world(*plates) -> World:
    world = World(seed=0, plates=list(plates), next_plate_id=max(p.plate_id for p in plates) + 1, node_density=DENSITY)
    world.fault_deformation_mode = "smooth"
    return world


def _columns(plate) -> tuple[np.ndarray, np.ndarray]:
    _, _, i, j = unpack_cell_keys(plate.cell_keys)
    return i, j


# --- Topology primitives ------------------------------------------------------------------


def test_insert_cells_keeps_existing_ids_and_skips_active_or_duplicate_keys():
    plate = _plate(1, _block((10, 12), (10, 12)), elevation=np.arange(4.0))
    before = dict(zip(map(int, plate.cell_keys), plate.collect("elevation")))
    fresh = int(pack_cell_keys(0, 12, 10))
    keys = np.array([fresh, fresh, int(plate.cell_keys[0])])

    inserted = plate.insert_cells(keys, {"elevation": np.array([50.0, 60.0, 70.0])})

    np.testing.assert_array_equal(inserted, [True, False, False])
    after = dict(zip(map(int, plate.cell_keys), plate.collect("elevation")))
    assert after.pop(fresh) == 50.0
    assert after == before
    assert plate.topology_revision == 1


def test_insert_cells_rejects_cells_that_would_break_two_to_one_balance():
    plate = _plate(1, _block((10, 12), (10, 12)))
    target = int(pack_cell_keys(0, 11, 11))
    grandchild = plate.refine_cells(np.array([target]))[target][1]
    plate.refine_cells(np.array([grandchild]))
    # A level-0 cell beside the level-2 leaves would touch a leaf two levels finer.
    beside = int(pack_cell_keys(0, 12, 11))

    inserted = plate.insert_cells(np.array([beside]))

    assert not inserted[0]
    assert beside not in set(map(int, plate.cell_keys))
    plate._validate_leaf_topology()


def test_insert_cells_rejects_a_cell_overlapping_a_finer_active_leaf():
    plate = _plate(1, _block((10, 11), (10, 11)))
    parent = int(plate.cell_keys[0])
    plate.refine_cells(np.array([parent]))

    assert not plate.insert_cells(np.array([parent]))[0]


def test_empty_neighbour_keys_cross_a_cube_face_seam():
    corner = pack_cell_keys(np.array([0]), np.array([N - 1]), np.array([N // 2]))
    plate = _plate(1, corner)

    sources, candidates = plate.empty_neighbour_keys(np.array([0]))

    assert len(candidates) == 4
    assert np.all(sources == 0)
    faces = unpack_cell_keys(candidates)[0]
    assert set(faces.tolist()) == {0, 1}
    assert np.all(plate.insert_cells(candidates))
    graph = plate.adjacency()
    centre = int(plate._index_of_keys(corner)[0])
    assert graph.offsets[centre + 1] - graph.offsets[centre] == 4


def test_remove_cells_keeps_survivor_values():
    plate = _plate(1, _block((10, 13), (10, 11)), elevation=np.array([1.0, 2.0, 3.0]))

    plate.remove_cells(np.array([False, True, False]))

    np.testing.assert_array_equal(plate.collect("elevation"), [1.0, 3.0])


def test_hop_distance_and_components_walk_the_cell_graph():
    plate = _plate(1, _block((10, 16), (10, 11)))
    mask = np.zeros(6, dtype=bool)
    mask[0] = True

    np.testing.assert_array_equal(quad_tectonics.hop_distance(plate, mask, 3), [0, 1, 2, 3, 4, 4])

    split = np.array([True, True, False, True, True, True])
    np.testing.assert_array_equal(
        quad_tectonics.components_of_at_least(plate, split, 3), [False, False, False, True, True, True]
    )


# --- Advance ------------------------------------------------------------------------------


def test_boundary_advances_into_open_ground_but_stops_short_of_a_neighbour():
    a = _plate(1, _block((10, 20), (20, 30)))
    b = _plate(2, _block((26, 36), (20, 30)))
    world = _world(a, b)
    count_before = a.node_count()

    a.deform(world, [b], 1_000_000, 0.0)

    assert a.node_count() > count_before
    a._validate_leaf_topology()
    new = a.collect("node_created_years") == world.elapsed_years
    assert np.any(new)
    # Every new cell is fresh crust: no neighbour's territory, and clear of its nodes.
    new_points = a.all_points_and_elevation()[0][new]
    assert not np.any(b.contains_batch(new_points))
    distances = np.arccos(np.clip(new_points @ b.all_points_and_elevation()[0].T, -1.0, 1.0)).min(axis=1)
    assert np.all(distances > EXTEND_THRESHOLD_MULTIPLIER * SPACING)
    # Growth is isotropic -- away from the neighbour too, not only along one lattice axis.
    i, j = _columns(a)
    assert i.min() < 10 and j.min() < 20 and j.max() > 29
    assert i.max() - 19 <= quad_tectonics.MAX_ADVANCE_LAYERS_PER_STEP


def test_two_plates_close_a_gap_between_them_from_both_sides():
    a = _plate(1, _block((10, 20), (20, 30)))
    b = _plate(2, _block((30, 40), (20, 30)))
    world = _world(a, b)

    a.deform(world, [b], 1_000_000, 0.0)
    b.deform(world, [a], 1_000_000, 0.0)

    ia, ja = _columns(a)
    ib, jb = _columns(b)
    row = (ja == 25)
    gap_cells = ib[jb == 25].min() - ia[row].max() - 1
    assert gap_cells <= 2


def test_new_cells_thin_the_cells_behind_them():
    # Continental, so the thinned margin stays above the rift-melting threshold instead of
    # erupting straight back to a fresh reference column.
    a = _plate(1, _block((10, 20), (20, 30)), "continental")
    world = _world(a)
    hc_before = dict(zip(map(int, a.cell_keys), a.collect("crustal_thickness_m")))

    a.deform(world, [], 1_000_000, 0.0)

    hc_after = dict(zip(map(int, a.cell_keys), a.collect("crustal_thickness_m")))
    edge = int(pack_cell_keys(0, 19, 25))
    interior = int(pack_cell_keys(0, 15, 25))
    assert hc_after[edge] < hc_before[edge]
    assert hc_after[interior] == pytest.approx(hc_before[interior])


def _volume(plate) -> float:
    return float(np.sum(plate.node_areas_m2() * plate.collect("crustal_thickness_m")))


def _grow(plate, world, neighbours, layers):
    n = plate.node_count()
    return quad_tectonics.grow_frontier(
        plate, world, np.ones(n, dtype=bool), np.zeros(n, dtype=bool), neighbours, SPACING, layers, 10_000
    )


def test_rift_opening_with_nothing_in_view_stretches_crust_without_losing_volume():
    a = _plate(1, _block((10, 20), (20, 30)), "continental")
    world = _world(a)
    volume_before = _volume(a)
    old = set(map(int, a.cell_keys))

    assert _grow(a, world, [], 2) > 0

    # Pure stretching: every new cell's crust came from the margin behind it.
    assert _volume(a) == pytest.approx(volume_before, rel=1e-9)
    hc = dict(zip(map(int, a.cell_keys), a.collect("crustal_thickness_m")))
    new = np.array([k not in old for k in map(int, a.cell_keys)])
    codes = a.collect("crust_type_code")
    assert np.all(codes[new] == CRUST_TYPE_CONTINENTAL)
    # A stretched margin, thinning outward: edge < one row in < untouched interior.
    reference = lithosphere.REFERENCE_HC_CONTINENTAL_M
    edge, inner, interior = (hc[int(pack_cell_keys(0, i, 25))] for i in (19, 18, 15))
    assert edge < inner < interior == pytest.approx(reference)
    assert hc[int(pack_cell_keys(0, 20, 25))] < edge


def test_rift_opening_never_thins_donor_hm_below_its_floor():
    """Issue #256: donors behind a rifted cell thin by `ratio` in both Hc and Hm. A thick
    crust over a thin mantle lid never melts through, so Hm used to drop past
    `MIN_MANTLE_LITHOSPHERE_THICKNESS_M` with nothing to reset it."""
    keys = _block((10, 20), (20, 30))
    thin_hm = 1.05 * lithosphere.MIN_MANTLE_LITHOSPHERE_THICKNESS_M
    a = _plate(1, keys, "continental", mantle_lithosphere_thickness_m=np.full(len(keys), thin_hm))
    world = _world(a)

    assert _grow(a, world, [], 2) > 0

    hc, hm = a.collect("crustal_thickness_m"), a.collect("mantle_lithosphere_thickness_m")
    old = np.isin(a.cell_keys, keys)
    assert np.any(old & (hc < lithosphere.REFERENCE_HC_CONTINENTAL_M)), "some donor must have thinned"
    assert np.all(hm >= lithosphere.MIN_MANTLE_LITHOSPHERE_THICKNESS_M)
    density = lithosphere.node_crust_density(a.collect("crust_type_code"), a.crust_type)
    np.testing.assert_allclose(a.collect("elevation")[old], lithosphere.isostatic_elevation(hc, hm, density)[old])


def test_ocean_ridge_between_separating_plates_accretes_fresh_crust():
    # Oceanic crust already near the rift threshold breaks up rather than stretching on.
    keys = _block((10, 20), (20, 30))
    a = _plate(1, keys, crustal_thickness_m=np.full(len(keys), 5_200.0))
    b = _plate(2, _block((30, 40), (20, 30)))
    world = _world(a, b)
    old = set(map(int, a.cell_keys))

    _grow(a, world, [b], 1)

    new = np.array([k not in old for k in map(int, a.cell_keys)])
    assert np.any(new)
    codes = a.collect("crust_type_code")
    hc = a.collect("crustal_thickness_m")
    assert np.all(codes[new] == CRUST_TYPE_OCEANIC)
    # The margin facing b stretched through the threshold and erupted a fresh column.
    erupted = a.collect("is_volcano") & ~new
    assert np.any(erupted)
    np.testing.assert_allclose(hc[erupted], lithosphere.REFERENCE_HC_OCEANIC_M)


def test_growth_across_the_separation_direction_is_mostly_magmatic():
    # b sits beyond a's +i edge, so cells a grows off its +/-j sides step across the
    # separation direction: little stretch share, mostly fresh ocean floor.
    a = _plate(1, _block((10, 20), (20, 30)), "continental")
    b = _plate(2, _block((24, 34), (20, 30)), "continental")
    world = _world(a, b)
    old = set(map(int, a.cell_keys))

    _grow(a, world, [b], 1)

    hc = dict(zip(map(int, a.cell_keys), a.collect("crustal_thickness_m")))
    codes = dict(zip(map(int, a.cell_keys), a.collect("crust_type_code")))
    side = int(pack_cell_keys(0, 15, 30))
    toward_b = int(pack_cell_keys(0, 20, 25))
    assert side not in old and toward_b not in old
    assert codes[side] == CRUST_TYPE_OCEANIC
    assert codes[toward_b] == CRUST_TYPE_CONTINENTAL
    assert hc[toward_b] > hc[side]


def test_over_budget_continental_plate_does_not_grow():
    thin = lithosphere.REFERENCE_HC_OCEANIC_M
    keys = _block((10, 20), (20, 30))
    a = _plate(1, keys, "continental", crustal_thickness_m=np.full(len(keys), thin))
    world = _world(a)

    a.deform(world, [], 1_000_000, 0.0)

    np.testing.assert_array_equal(a.cell_keys, keys)


# --- Retreat ------------------------------------------------------------------------------


def test_oceanic_plate_subducts_its_contested_overlap_layer_by_layer():
    a = _plate(1, _block((10, 24), (20, 30)))
    b = _plate(2, _block((20, 34), (20, 30)))
    world = _world(a, b)

    a.deform(world, [b], 1_000_000, 10 * SPACING)

    i, j = _columns(a)
    overlap_rows = (j >= 20) & (j < 30)
    assert i[overlap_rows].max() < 20
    assert not np.any(b.contains_batch(a.all_points_and_elevation()[0]))
    assert len(world.removed_points_log) == 40


def test_retreat_depth_is_capped_by_this_steps_displacement():
    a = _plate(1, _block((10, 24), (20, 30)))
    b = _plate(2, _block((20, 34), (20, 30)))
    world = _world(a, b)

    a.deform(world, [b], 1_000_000, 1.5 * SPACING)

    i, j = _columns(a)
    assert i[(j >= 20) & (j < 30)].max() == 22


def test_continental_suture_retreat_conserves_crustal_volume():
    # Thin enough that no survivor -- even one nearest several donors at the overlap's
    # corners -- reaches SUTURE_ACCRETION_MAX_HC_M, past which the excess delaminates.
    keys = _block((10, 24), (20, 30))
    a = _plate(1, keys, "continental", crustal_thickness_m=np.full(len(keys), 20_000.0))
    b = _plate(2, _block((20, 34), (20, 30)), "continental")
    world = _world(a, b)
    ctx = boundary_context(
        world, a, [b], 1_000_000,
        lambda contested: quad_tectonics.components_of_at_least(a, contested, CONTINENTAL_CONTESTED_RETREAT_MIN_RUN),
        node_weight=a.node_areas_m2() / lithosphere.node_area_m2(SPACING),
    )
    volume_before = float(np.sum(a.node_areas_m2() * a.collect("crustal_thickness_m")))
    elevation_before = a.collect("elevation").max()

    survivors = quad_tectonics._retreat(a, world, ctx, 1.5 * SPACING, 1000)

    assert not np.all(survivors)
    volume_after = float(np.sum(a.node_areas_m2() * a.collect("crustal_thickness_m")))
    assert volume_after == pytest.approx(volume_before, rel=1e-9)
    assert a.collect("elevation").max() > elevation_before


def test_suture_accretion_carries_cap_overflow_into_later_bands():
    keys = _block((10, 20), (20, 21))
    near_cap = SUTURE_ACCRETION_MAX_HC_M - 4_000.0
    hc = np.full(len(keys), near_cap)
    hc[0] = 20_000.0
    a = _plate(1, keys, "continental", crustal_thickness_m=hc)
    donors = np.zeros(len(keys), dtype=bool)
    donors[0] = True
    survivors = ~donors
    areas = a.node_areas_m2()
    expected = float(np.sum(hc[donors] * areas[donors]) + np.sum(hc[survivors] * areas[survivors]))

    quad_tectonics._accrete_onto_survivors(a, donors, survivors)

    after = a.collect("crustal_thickness_m")
    actual = float(np.sum(after[survivors] * areas[survivors]))
    assert actual == pytest.approx(expected, rel=1e-11)
    # The ordinary three-hop band only has 12 km of room, so most of the donor must reach
    # farther inland instead of disappearing at the cap.
    assert np.any(after[SUTURE_ACCRETION_SPREAD_NODES + 1 :] > near_cap)
    assert np.all(after[survivors] <= SUTURE_ACCRETION_MAX_HC_M)


def _strip_with_full_belts(length: int):
    """A one-cell-wide continental strip: a 30 km donor at one end, near-cap belts out to
    `SUTURE_ACCRETION_MAX_HOPS`, and reference crust with room beyond them."""
    keys = _block((10, 10 + length), (20, 21))
    hc = np.full(len(keys), lithosphere.REFERENCE_HC_CONTINENTAL_M)
    hc[1 : quad_tectonics.SUTURE_ACCRETION_MAX_HOPS + 1] = SUTURE_ACCRETION_MAX_HC_M - 1_500.0
    hc[0] = 30_000.0
    a = _plate(1, keys, "continental", crustal_thickness_m=hc)
    donors = np.zeros(len(keys), dtype=bool)
    donors[0] = True
    return a, donors


def test_a_cap_hit_alone_does_not_delaminate_suture_crust():
    a, donors = _strip_with_full_belts(30)
    world = _world(a)
    survivors = ~donors
    areas = a.node_areas_m2()
    hc = a.collect("crustal_thickness_m")
    expected = float(hc @ areas)

    # No time has passed, so no root can founder: everything the full belts turn away
    # reaches the reference crust beyond them.
    quad_tectonics._accrete_onto_survivors(a, donors, survivors, world)

    after = a.collect("crustal_thickness_m")
    assert float(after[survivors] @ areas[survivors]) == pytest.approx(expected, rel=1e-11)
    assert world.continental_material_ledger["delaminated_lower_crust_m3"] == 0.0
    budget = world.orogenic_relief_budget
    assert budget["far_field_placed_m3"] > 0.0
    assert budget["delamination_completed_m3"] == 0.0
    assert budget["no_outlet_subducted_m3"] == 0.0


def test_suture_delamination_needs_an_eligible_root_and_is_bounded():
    a, donors = _strip_with_full_belts(30)
    world = _world(a)
    continental_ledger.ensure_initialized(world)
    survivors = ~donors
    areas = a.node_areas_m2()
    hc = a.collect("crustal_thickness_m")
    hm = a.collect("mantle_lithosphere_thickness_m")
    # Belts half continental-derived, donor wholly: the delaminated material's fraction then
    # tells whose crust sank.
    belts = np.zeros(len(hc), dtype=bool)
    belts[1 : quad_tectonics.SUTURE_ACCRETION_MAX_HOPS + 1] = True
    material = np.where(belts, 0.5 * hc, hc)
    a.set_fields_on_plate(continental_material_m=material)
    donated = float(hc[0] * areas[0])
    before = float(hc[survivors] @ areas[survivors])
    capacity = float(orogeny.delamination_capacity_m(hc[belts], hm[belts], 1.0) @ areas[belts])
    assert capacity > 0.0  # near-cap belts are hot and carry an eclogitic root

    quad_tectonics._accrete_onto_survivors(a, donors, survivors, world, years=1_000_000.0)

    lost = donated - (float(a.collect("crustal_thickness_m")[survivors] @ areas[survivors]) - before)
    budget = world.orogenic_relief_budget
    assert lost == pytest.approx(budget["delamination_completed_m3"], rel=1e-9)
    assert 0.0 < lost <= min(capacity, quad_tectonics.SUTURE_ACCRETION_MAX_DELAMINATION_FRACTION * donated) * (1 + 1e-9)
    # The belts' own roots sank, carrying their half-continental provenance; the donor's
    # crust and all its material were placed.
    delaminated = world.continental_material_ledger["delaminated_lower_crust_m3"]
    assert delaminated == pytest.approx(0.5 * lost, rel=1e-9)
    material_after = float(a.collect("continental_material_m")[survivors] @ areas[survivors])
    assert material_after + delaminated == pytest.approx(float(material @ areas), rel=1e-9)


def test_full_belts_without_an_eclogitic_root_never_delaminate():
    # A belt full at a 55 km cap has only 5 km of crust below the eclogite transition, too
    # thin to founder, so however much time passes the overflow must go elsewhere.
    a, donors = _strip_with_full_belts(30)
    hc = a.collect("crustal_thickness_m")
    hm = a.collect("mantle_lithosphere_thickness_m")
    cap = 55_000.0
    hc[1 : quad_tectonics.SUTURE_ACCRETION_MAX_HOPS + 1] = cap
    areas = a.node_areas_m2()
    root_capacity = orogeny.delamination_capacity_m(hc, hm, 100.0) * areas
    assert not np.any(root_capacity)
    volume = float(hc[0] * areas[0])

    _, stages = quad_tectonics._place_suture_crust(
        hc, areas, quad_tectonics._adjacency_matrix(a), a.surface_nodes().local_xyz,
        np.array([0]), ~donors, volume, cap, None, root_capacity,
    )

    assert stages["delamination_completed_m3"] == 0.0
    assert stages["far_field_placed_m3"] == pytest.approx(volume, rel=1e-9)


def test_suture_roots_shed_restite_first():
    a, donors = _strip_with_full_belts(30)
    belts = np.zeros(len(donors), dtype=bool)
    belts[1 : quad_tectonics.SUTURE_ACCRETION_MAX_HOPS + 1] = True
    restite = np.where(belts, 15_000.0, 0.0)
    a.set_fields_on_plate(restite_m=restite)
    world = _world(a)
    continental_ledger.ensure_initialized(world)
    areas = a.node_areas_m2()

    quad_tectonics._accrete_onto_survivors(a, donors, ~donors, world, years=1_000_000.0)

    budget = world.orogenic_relief_budget
    assert budget["delamination_completed_m3"] > 0.0
    assert budget["restite_delaminated_m3"] == pytest.approx(budget["delamination_completed_m3"], rel=1e-9)
    left = float(a.collect("restite_m")[belts] @ areas[belts])
    assert left == pytest.approx(float(restite @ areas) - budget["restite_delaminated_m3"], rel=1e-9)


def test_belts_whose_moho_still_lags_have_no_root_to_shed():
    a, donors = _strip_with_full_belts(30)
    a.set_fields_on_plate(moho_thermal_lag_c=np.full(len(donors), 400.0))
    world = _world(a)

    quad_tectonics._accrete_onto_survivors(a, donors, ~donors, world, years=1_000_000.0)

    assert world.orogenic_relief_budget["delamination_completed_m3"] == 0.0
    assert world.orogenic_relief_budget["far_field_placed_m3"] > 0.0


def test_accreted_crust_buries_its_receivers_moho():
    a, donors = _strip_with_full_belts(30)
    world = _world(a)
    hc_before = a.collect("crustal_thickness_m")
    moho_before = orogeny.moho_temperature_c(hc_before, a.collect("mantle_lithosphere_thickness_m"))

    quad_tectonics._accrete_onto_survivors(a, donors, ~donors, world)

    hc = a.collect("crustal_thickness_m")
    moho = orogeny.moho_temperature_c(hc, a.collect("mantle_lithosphere_thickness_m"), a.collect("moho_thermal_lag_c"))
    survivors = ~donors
    np.testing.assert_allclose(moho[survivors], moho_before[survivors], atol=1e-9)
    # The far field took stacked crust, so it now sits colder than its new steady state.
    far = survivors & (hc > hc_before + 1_000.0) & (hc_before < 40_000.0)
    assert np.any(far) and np.all(a.collect("moho_thermal_lag_c")[far] > 0.0)


def _capped_strip(length: int, overflowing: int = 2):
    keys = _block((10, 10 + length), (20, 21))
    hc = np.full(len(keys), lithosphere.REFERENCE_HC_CONTINENTAL_M)
    hc[:overflowing] = lithosphere.MAX_CRUSTAL_THICKNESS_M
    a = _plate(1, keys, "continental", crustal_thickness_m=hc, continental_material_m=hc.copy())
    overflow = np.zeros(len(keys))
    overflow[:overflowing] = 4_000.0
    return a, overflow


def test_ceiling_overflow_places_its_melt_and_books_its_residue():
    a, overflow = _capped_strip(30)
    world = _world(a)
    continental_ledger.ensure_initialized(world)
    areas = a.node_areas_m2()
    hc0 = a.collect("crustal_thickness_m")
    volume = float(overflow @ areas)
    fraction = orogeny.melt_fraction(orogeny.moho_temperature_c(hc0, a.collect("mantle_lithosphere_thickness_m")))
    melt = float((overflow * fraction) @ areas)
    assert 0.0 < melt < volume
    material = float(a.collect("continental_material_m") @ areas)

    quad_tectonics._place_ceiling_overflow(a, world, overflow, None)

    hc = a.collect("crustal_thickness_m")
    assert float(hc @ areas) == pytest.approx(float(hc0 @ areas) + melt, rel=1e-12)
    assert np.all(hc <= lithosphere.MAX_CRUSTAL_THICKNESS_M + 1e-6)
    assert hc[2] > hc0[2]
    # Shortening was never in the material tracer, and melt intrudes hot.
    assert float(a.collect("continental_material_m") @ areas) == pytest.approx(material, rel=1e-12)
    assert not np.any(a.collect("moho_thermal_lag_c"))
    budget = world.orogenic_relief_budget
    assert budget["ceiling_overflow_m3"] == pytest.approx(volume)
    assert budget["ceiling_overflow_melt_placed_m3"] == pytest.approx(melt)
    assert budget["ceiling_overflow_residue_m3"] == pytest.approx(volume - melt)
    assert budget["ceiling_overflow_no_outlet_m3"] == 0.0
    continental_ledger.assert_closed(world)


def test_a_cold_overflowing_column_has_no_melt_to_place():
    a, overflow = _capped_strip(30)
    a.set_fields_on_plate(moho_thermal_lag_c=np.full(a.node_count(), 600.0))
    world = _world(a)
    hc0 = a.collect("crustal_thickness_m")

    quad_tectonics._place_ceiling_overflow(a, world, overflow, None)

    np.testing.assert_array_equal(a.collect("crustal_thickness_m"), hc0)
    budget = world.orogenic_relief_budget
    assert budget["ceiling_overflow_residue_m3"] == pytest.approx(budget["ceiling_overflow_m3"])
    assert budget["ceiling_overflow_melt_placed_m3"] == 0.0


def _converging_ctx(n: int, convergent: np.ndarray, divergent: np.ndarray | None = None, arc: bool = False):
    from types import SimpleNamespace

    zeros = np.zeros(n, dtype=bool)
    divergent = zeros if divergent is None else divergent
    rate = 0.1 / (365.25 * 86400.0)
    return SimpleNamespace(
        convergent=convergent, divergent=divergent, transform=zeros,
        closing_rate=np.where(convergent, rate, np.where(divergent, -rate, 0.0)),
        inputs=SimpleNamespace(neighbor_is_oceanic=zeros),
        arc_band=convergent if arc else zeros, arc_intensity=np.where(convergent & arc, 1.0, 0.0),
        fault_influence=np.ones(n), orogen_contested_strength=1.0, orogen_amount=1.0,
        fault_noise=None, own_points=np.zeros((n, 3)),
    )


def test_column_pass_reports_ceiling_overflow_for_the_caller_to_place():
    from app.lithosphere_plate import COLUMN_FIELDS, deform_columns

    a, _ = _capped_strip(12)
    world = _world(a)
    continental_ledger.ensure_initialized(world)
    n = a.node_count()
    convergent = np.zeros(n, dtype=bool)
    convergent[:2] = True
    fields = {name: a.collect(name) for name in COLUMN_FIELDS}
    overflow = np.zeros(n)

    columns = deform_columns(
        world, a, _converging_ctx(n, convergent), fields, lambda: None, a.node_areas_m2(), 0, 1_000_000.0, ceiling_overflow=overflow,
    )

    assert np.all(overflow[:2] > 0.0) and not np.any(overflow[2:])
    np.testing.assert_array_equal(columns["crustal_thickness_m"][~convergent], fields["crustal_thickness_m"][~convergent])


def test_oceanic_relaxation_leaves_a_continental_terrane_keel_alone():
    # Issue #311: the oceanic Hm relaxation used to pull every node on an oceanic plate
    # toward REFERENCE_HM_OCEANIC_M, continental terranes included.
    from app.lithosphere_plate import COLUMN_FIELDS, deform_columns

    keys = _block((10, 14), (20, 21))
    codes = np.array([CRUST_TYPE_OCEANIC, 0, CRUST_TYPE_CONTINENTAL, CRUST_TYPE_CONTINENTAL], dtype=np.int8)
    hm0 = np.array([lithosphere.YOUNG_RIDGE_HM_M, 60_000.0, 150_000.0, 150_000.0])
    a = _plate(1, keys, "oceanic", crust_type_code=codes, mantle_lithosphere_thickness_m=hm0)
    world = _world(a)
    continental_ledger.ensure_initialized(world)
    fields = {name: a.collect(name) for name in COLUMN_FIELDS}
    n = len(keys)

    columns = deform_columns(
        world, a, _converging_ctx(n, np.zeros(n, dtype=bool)), fields, lambda: None,
        a.node_areas_m2(), 0, 1_000_000.0,
    )

    hm = columns["mantle_lithosphere_thickness_m"]
    assert hm[0] > hm0[0] and hm[1] < hm0[1]  # oceanic nodes relax toward the reference, explicit or inherited
    np.testing.assert_array_equal(hm[2:], hm0[2:])


def _thermal_state_after_columns(a, ctx):
    from app.lithosphere_plate import COLUMN_FIELDS, deform_columns

    world = _world(a)
    continental_ledger.ensure_initialized(world)
    fields = {name: a.collect(name) for name in COLUMN_FIELDS}
    strained: dict = {}
    columns = deform_columns(
        world, a, ctx, fields, lambda: None, a.node_areas_m2(), 0, 1_000_000.0,
        ceiling_overflow=np.zeros(a.node_count()), strained=strained,
    )
    return fields, strained, columns, quad_tectonics._column_thermal_state(a, fields, strained, columns)


def test_shortening_buries_the_moho_but_arc_magma_on_top_does_not():
    keys = _block((10, 16), (20, 21))
    a = _plate(1, keys, "continental", restite_m=np.full(len(keys), 2_000.0))
    convergent = np.zeros(len(keys), dtype=bool)
    convergent[:3] = True

    before, strained, columns, thermal = _thermal_state_after_columns(a, _converging_ctx(len(keys), convergent, arc=True))

    hc0, hm0 = before["crustal_thickness_m"], before["mantle_lithosphere_thickness_m"]
    hc = columns["crustal_thickness_m"]
    shortened = strained["crustal_thickness_m"]
    assert np.all(shortened[convergent] > hc0[convergent])
    assert np.all(hc[convergent] > shortened[convergent])  # arc magma on top
    lag = thermal["moho_thermal_lag_c"]
    np.testing.assert_allclose(
        lag, orogeny.bury_moho(np.zeros(len(keys)), hc0, hm0, shortened, strained["mantle_lithosphere_thickness_m"])
    )
    assert np.all(lag[convergent] > 0.0) and not np.any(lag[~convergent])
    # The hot arc crust leaves the Moho warmer than shortening alone would.
    moho = orogeny.moho_temperature_c(hc, columns["mantle_lithosphere_thickness_m"], lag)
    assert np.all(moho[convergent] > orogeny.moho_temperature_c(hc0, hm0)[convergent])
    # Restite thickens with the strain, not with the arc crust on top.
    np.testing.assert_allclose(thermal["restite_m"], 2_000.0 * shortened / hc0)


def test_rift_thinning_exhumes_the_moho_into_a_negative_lag():
    keys = _block((10, 16), (20, 21))
    a = _plate(1, keys, "continental", restite_m=np.full(len(keys), 2_000.0))
    divergent = np.zeros(len(keys), dtype=bool)
    divergent[:3] = True

    before, strained, columns, thermal = _thermal_state_after_columns(
        a, _converging_ctx(len(keys), np.zeros(len(keys), dtype=bool), divergent)
    )

    hc0, hm0 = before["crustal_thickness_m"], before["mantle_lithosphere_thickness_m"]
    thinned_hc, thinned_hm = strained["crustal_thickness_m"], strained["mantle_lithosphere_thickness_m"]
    assert np.all(thinned_hc[divergent] < hc0[divergent])
    lag = thermal["moho_thermal_lag_c"]
    assert np.all(lag[divergent] < 0.0) and not np.any(lag[~divergent])
    np.testing.assert_allclose(
        orogeny.moho_temperature_c(thinned_hc, thinned_hm, lag)[divergent], orogeny.moho_temperature_c(hc0, hm0)[divergent]
    )
    assert np.all(thermal["restite_m"][divergent] < 2_000.0)


def test_tectonic_escape_moves_crust_along_strike_not_inland():
    # A short suture front along j at i = 10; the overriding plate lies toward -i.
    keys = _block((10, 40), (0, 50))
    a = _plate(1, keys, "continental")
    i, j = _columns(a)
    donors = (i == 10) & (j >= 23) & (j < 28)
    hops = quad_tectonics.hop_distance(a, donors, 40)
    hc = a.collect("crustal_thickness_m")
    hc[(hops > 0) & (hops <= quad_tectonics.SUTURE_ACCRETION_MAX_HOPS)] = SUTURE_ACCRETION_MAX_HC_M
    hc[donors] = 60_000.0
    a.set_fields_on_plate(crustal_thickness_m=hc)
    points = a.surface_nodes().local_xyz
    toward_overrider = geometry.normalize(points[(i == 10) & (j == 25)][0] - points[(i == 11) & (j == 25)][0])
    convergence = np.tile(toward_overrider, (a.node_count(), 1))
    world = _world(a)
    areas = a.node_areas_m2()
    expected = float(hc @ areas)

    quad_tectonics._accrete_onto_survivors(a, donors, ~donors, world, convergence_xyz=convergence)

    after = a.collect("crustal_thickness_m")
    assert float(after[~donors] @ areas[~donors]) == pytest.approx(expected, rel=1e-11)
    gained = (after > hc + 1e-6) & ~donors
    assert world.orogenic_relief_budget["escape_placed_m3"] > 0.0
    assert np.any(gained)
    # Every receiver lies within 45 degrees of strike as seen from the front's centre, and
    # the cells straight inland of the front receive nothing.
    assert np.all(np.abs(j[gained] - 25) >= i[gained] - 10)
    assert not np.any(gained & (j >= 23) & (j < 28))


def test_a_saturated_plate_books_its_suture_remainder_as_collision_subduction():
    keys = _block((10, 20), (20, 21))
    hc = np.full(len(keys), SUTURE_ACCRETION_MAX_HC_M)
    hc[0] = 30_000.0
    a = _plate(1, keys, "continental", crustal_thickness_m=hc)
    world = _world(a)
    continental_ledger.ensure_initialized(world)
    donors = np.zeros(len(keys), dtype=bool)
    donors[0] = True
    areas = a.node_areas_m2()

    quad_tectonics._accrete_onto_survivors(a, donors, ~donors, world)

    donated = float(hc[0] * areas[0])
    assert np.all(a.collect("crustal_thickness_m")[~donors] == SUTURE_ACCRETION_MAX_HC_M)
    assert world.orogenic_relief_budget["no_outlet_subducted_m3"] == pytest.approx(donated)
    assert world.continental_material_ledger["collision_subducted_m3"] == pytest.approx(donated)
    assert world.continental_material_ledger["delaminated_lower_crust_m3"] == 0.0


def test_a_saturated_continent_spills_suture_crust_onto_its_oceanic_margin():
    keys = _block((10, 24), (20, 21))
    a = _plate(1, keys, "continental")
    hc = a.collect("crustal_thickness_m")
    codes = a.collect("crust_type_code")
    hc[:10] = SUTURE_ACCRETION_MAX_HC_M
    hc[0] = 40_000.0
    codes[10:] = CRUST_TYPE_OCEANIC  # a drowned margin beyond the full continent
    hc[10:] = lithosphere.REFERENCE_HC_OCEANIC_M
    a.set_fields_on_plate(crustal_thickness_m=hc, crust_type_code=codes, continental_material_m=np.where(codes == CRUST_TYPE_OCEANIC, 0.0, hc))
    world = _world(a)
    continental_ledger.ensure_initialized(world)
    donors = np.zeros(len(keys), dtype=bool)
    donors[0] = True
    areas = a.node_areas_m2()
    material_before = float(a.collect("continental_material_m") @ areas)

    quad_tectonics._accrete_onto_survivors(a, donors, ~donors, world)

    after = a.collect("crustal_thickness_m")
    assert float(after[~donors] @ areas[~donors]) == pytest.approx(float(hc @ areas), rel=1e-11)
    budget = world.orogenic_relief_budget
    assert budget["foreland_spill_placed_m3"] == pytest.approx(float(hc[0] * areas[0]), rel=1e-9)
    assert budget["no_outlet_subducted_m3"] == 0.0
    assert world.continental_material_ledger["delaminated_lower_crust_m3"] == 0.0
    material = a.collect("continental_material_m")
    assert float(material[~donors] @ areas[~donors]) == pytest.approx(material_before, rel=1e-9)
    # The nearest margin cell took most of it and now carries a continental column.
    assert a.collect("crust_type_code")[10] == CRUST_TYPE_CONTINENTAL


def test_a_consumed_saturated_plate_accretes_its_crust_onto_the_overriding_plate():
    # A small continent with every cell at the cap, overridden along its i = 13 edge.
    a = _plate(1, _block((10, 14), (20, 24)), "continental",
               crustal_thickness_m=np.full(16, SUTURE_ACCRETION_MAX_HC_M))
    b = _plate(2, _block((13, 40), (10, 34)), "continental")
    world = _world(a, b)
    continental_ledger.ensure_initialized(world)
    i, _ = _columns(a)
    donors = i == 13
    a_areas, b_areas = a.node_areas_m2(), b.node_areas_m2()
    donated = float(a.collect("crustal_thickness_m")[donors] @ a_areas[donors])
    b_before = float(b.collect("crustal_thickness_m") @ b_areas)
    material_before = continental_ledger.surface_volume_m3(world)

    quad_tectonics._accrete_onto_survivors(a, donors, ~donors, world, overriders=[b])

    gained = float(b.collect("crustal_thickness_m") @ b_areas) - b_before
    assert gained == pytest.approx(donated, rel=1e-9)
    budget = world.orogenic_relief_budget
    assert budget["overrider_placed_m3"] == pytest.approx(donated, rel=1e-9)
    assert budget["no_outlet_subducted_m3"] == 0.0
    assert world.continental_material_ledger["delaminated_lower_crust_m3"] == 0.0
    # The donor cells are still on `a` here (retreat removes them next), so the material
    # they hand over is counted twice until then: once on `a`, once on `b`.
    handed_material = float(a.collect("continental_material_m")[donors] @ a_areas[donors])
    assert continental_ledger.surface_volume_m3(world) == pytest.approx(material_before + handed_material, rel=1e-9)
    # It lands next to the suture, not across the plate.
    bi, _ = _columns(b)
    grew = b.collect("crustal_thickness_m") > lithosphere.REFERENCE_HC_CONTINENTAL_M + 1.0
    assert bi[grew].min() <= 13 + quad_tectonics.SUTURE_ACCRETION_MAX_HOPS


def test_a_saturated_overrider_passes_the_crust_on_to_a_continental_neighbour():
    # Issue #276: two small saturated plates grinding each other down are each the other's
    # only overrider. The crust escapes into a continental neighbour with room instead of
    # stranding -- not into a nearer oceanic one, whose cells this path wouldn't retype.
    full = SUTURE_ACCRETION_MAX_HC_M
    a = _plate(1, _block((10, 14), (20, 24)), "continental", crustal_thickness_m=np.full(16, full))
    b = _plate(2, _block((13, 16), (20, 24)), "continental", crustal_thickness_m=np.full(12, full))
    ocean = _plate(3, _block((4, 10), (20, 24)), "oceanic")
    c = _plate(4, _block((19, 40), (10, 34)), "continental")
    world = _world(a, b, ocean, c)
    continental_ledger.ensure_initialized(world)
    i, _ = _columns(a)
    donors = i == 13
    donated = float(a.collect("crustal_thickness_m")[donors] @ a.node_areas_m2()[donors])
    before = {p.plate_id: float(p.collect("crustal_thickness_m") @ p.node_areas_m2()) for p in (b, ocean, c)}

    quad_tectonics._accrete_onto_survivors(a, donors, ~donors, world, overriders=[b, ocean, c])

    after = {p.plate_id: float(p.collect("crustal_thickness_m") @ p.node_areas_m2()) for p in (b, ocean, c)}
    assert after[2] == pytest.approx(before[2])
    assert after[3] == pytest.approx(before[3])
    assert after[4] - before[4] == pytest.approx(donated, rel=1e-9)
    assert world.orogenic_relief_budget["no_outlet_subducted_m3"] == 0.0
    assert world.continental_material_ledger["collision_subducted_m3"] == 0.0


def test_old_saves_carry_their_terminal_remainder_into_the_renamed_account():
    world = _world(_plate(1, _block((10, 12), (10, 12)), "continental"))
    world.orogenic_relief_budget = {"no_outlet_delaminated_m3": 5.0}

    budget = orogeny.ensure_budget(world)

    assert "no_outlet_delaminated_m3" not in budget
    assert budget["no_outlet_subducted_m3"] == 5.0


def test_the_overriding_plate_sheds_its_own_roots_not_the_handed_crust():
    a = _plate(1, _block((10, 14), (20, 24)), "continental",
               crustal_thickness_m=np.full(16, SUTURE_ACCRETION_MAX_HC_M))
    # A hot overrider whose whole continent is near the cap, half continental-derived.
    b_hc = np.full(27 * 24, SUTURE_ACCRETION_MAX_HC_M - 500.0)
    b = _plate(2, _block((13, 40), (10, 34)), "continental", crustal_thickness_m=b_hc)
    b.set_fields_on_plate(continental_material_m=0.5 * b_hc)
    world = _world(a, b)
    continental_ledger.ensure_initialized(world)
    i, _ = _columns(a)
    donors = i == 13
    a_areas, b_areas = a.node_areas_m2(), b.node_areas_m2()
    donated = float(a.collect("crustal_thickness_m")[donors] @ a_areas[donors])
    donor_material = float(a.collect("continental_material_m")[donors] @ a_areas[donors])
    b_material_before = float(b.collect("continental_material_m") @ b_areas)
    b_hc_before = float(b.collect("crustal_thickness_m") @ b_areas)

    quad_tectonics._accrete_onto_survivors(a, donors, ~donors, world, years=1_000_000.0, overriders=[b])

    budget = world.orogenic_relief_budget
    handed = budget["overrider_placed_m3"]
    assert handed > 0.0
    # Whatever `b` didn't net-gain of what it was handed is root it shed to make room.
    b_shed = handed - (float(b.collect("crustal_thickness_m") @ b_areas) - b_hc_before)
    assert b_shed > 0.0
    # `b` lost half-continental root and kept all the handed crust's material (wholly
    # continental, in proportion to what was handed).
    handed_material = donor_material * handed / donated
    b_material_after = float(b.collect("continental_material_m") @ b_areas)
    assert b_material_after == pytest.approx(b_material_before + handed_material - 0.5 * b_shed, rel=1e-9)


def test_suture_accretion_conserves_volume_across_unequal_area_cells():
    keys = _block((10, 30), (20, 22))
    a = _plate(1, keys, "continental")
    a.refine_cells(a.cell_keys[10:14])
    i, j = _columns(a)
    hc = a.collect("crustal_thickness_m")
    donors = i == 10
    hc[~donors] = SUTURE_ACCRETION_MAX_HC_M - 5_000.0
    a.set_fields_on_plate(crustal_thickness_m=hc, continental_material_m=hc.copy())
    world = _world(a)
    areas = a.node_areas_m2()
    assert np.ptp(areas) > 0.5 * areas.max()

    quad_tectonics._accrete_onto_survivors(a, donors, ~donors, world)

    after = a.collect("crustal_thickness_m")
    assert float(after[~donors] @ areas[~donors]) == pytest.approx(float(hc @ areas), rel=1e-11)
    material = a.collect("continental_material_m")
    assert float(material[~donors] @ areas[~donors]) == pytest.approx(float(hc @ areas), rel=1e-9)


def test_suture_accretion_reaches_a_distant_same_type_survivor_when_local_band_is_empty():
    keys = _block((10, 30), (20, 21))
    a = _plate(1, keys, "continental")
    donors = np.zeros(len(keys), dtype=bool)
    donors[0] = True
    survivors = np.zeros(len(keys), dtype=bool)
    survivors[-1] = True  # 19 hops away, beyond SUTURE_ACCRETION_MAX_HOPS.
    areas = a.node_areas_m2()
    hc_before = a.collect("crustal_thickness_m")
    hm_before = a.collect("mantle_lithosphere_thickness_m")
    expected = float(hc_before[donors] @ areas[donors] + hc_before[survivors] @ areas[survivors])
    expected_hm = float(hm_before[donors] @ areas[donors] + hm_before[survivors] @ areas[survivors])

    quad_tectonics._accrete_onto_survivors(a, donors, survivors)

    actual = float(a.collect("crustal_thickness_m")[survivors] @ areas[survivors])
    assert actual == pytest.approx(expected, rel=1e-11)
    actual_hm = float(a.collect("mantle_lithosphere_thickness_m")[survivors] @ areas[survivors])
    assert actual_hm == pytest.approx(expected_hm, rel=1e-11)


def test_accretion_falls_back_to_any_type_when_no_same_type_survivor_exists():
    keys = _block((10, 20), (20, 21))
    a = _plate(1, keys, "continental")
    codes = a.collect("crust_type_code")
    codes[0] = CRUST_TYPE_OCEANIC
    a.set_fields_on_plate(crust_type_code=codes)
    donors = np.zeros(len(keys), dtype=bool)
    donors[0] = True
    survivors = ~donors
    areas = a.node_areas_m2()
    hc_before = a.collect("crustal_thickness_m")
    hm_before = a.collect("mantle_lithosphere_thickness_m")
    expected = float(np.dot(hc_before, areas))
    expected_hm = float(np.dot(hm_before, areas))
    world = _world(a)
    world.debug_diagnostics = True
    world.reset_phase_budget()

    quad_tectonics._accrete_onto_survivors(a, donors, survivors, world)

    actual = float(a.collect("crustal_thickness_m")[survivors] @ areas[survivors])
    assert actual == pytest.approx(expected, rel=1e-11)
    actual_hm = float(a.collect("mantle_lithosphere_thickness_m")[survivors] @ areas[survivors])
    assert actual_hm == pytest.approx(expected_hm, rel=1e-11)
    transfer = world.hm_source_sink_ledger["subduction_and_suture_transfer"]["scopes"]
    placed = world.hm_suture_budget["placed_hm_m3"]
    assert transfer["continental_node"]["reclassification_m3"] == pytest.approx(placed)
    assert transfer["oceanic_node"]["reclassification_m3"] == pytest.approx(-placed)


def test_foreland_spill_retypes_cells_and_books_their_existing_hm():
    keys = _block((10, 13), (20, 21))
    hc = np.array([SUTURE_ACCRETION_MAX_HC_M, 30_000.0, 7_000.0])
    hm = np.array([100_000.0, 90_000.0, 60_000.0])
    a = _plate(1, keys, "continental", crustal_thickness_m=hc, mantle_lithosphere_thickness_m=hm)
    codes = a.collect("crust_type_code")
    codes[1] = CRUST_TYPE_CONTINENTAL  # consumed continental donor
    codes[2] = CRUST_TYPE_OCEANIC  # foreland cell with room; it will become continental
    a.set_fields_on_plate(crust_type_code=codes)
    donors = np.array([False, True, False])
    survivors = ~donors
    world = _world(a)
    world.debug_diagnostics = True
    world.reset_phase_budget()
    area = a.node_areas_m2()[2]
    existing_oceanic_hm = hm[2] * area

    quad_tectonics._accrete_onto_survivors(a, donors, survivors, world)

    assert a.collect("crust_type_code")[2] == CRUST_TYPE_CONTINENTAL
    scopes = world.hm_source_sink_ledger["subduction_and_suture_transfer"]["scopes"]
    assert scopes["continental_node"]["reclassification_m3"] == pytest.approx(existing_oceanic_hm)
    assert scopes["oceanic_node"]["reclassification_m3"] == pytest.approx(-existing_oceanic_hm)


def test_oceanic_plate_retreat_accretes_continental_terrane_onto_terrane_survivors():
    keys = _block((10, 24), (20, 30))
    a = _plate(1, keys, "oceanic")
    i, _ = _columns(a)
    codes = a.collect("crust_type_code")
    codes[i >= 18] = CRUST_TYPE_CONTINENTAL
    a.set_fields_on_plate(crust_type_code=codes)
    b = _plate(2, _block((20, 34), (20, 30)), "continental")
    world = _world(a, b)
    ctx = boundary_context(
        world,
        a,
        [b],
        1_000_000,
        lambda contested: quad_tectonics.components_of_at_least(a, contested, CONTINENTAL_CONTESTED_RETREAT_MIN_RUN),
        node_weight=a.node_areas_m2() / lithosphere.node_area_m2(SPACING),
    )
    continental = a.collect("crust_type_code") == CRUST_TYPE_CONTINENTAL
    volume_before = float(np.sum((a.collect("crustal_thickness_m") * a.node_areas_m2())[continental]))

    survivors = quad_tectonics._retreat(a, world, ctx, 1.5 * SPACING, 1_000)

    assert not np.all(survivors)
    continental = a.collect("crust_type_code") == CRUST_TYPE_CONTINENTAL
    volume_after = float(np.sum((a.collect("crustal_thickness_m") * a.node_areas_m2())[continental]))
    assert volume_after == pytest.approx(volume_before, rel=1e-9)


def test_fully_consumed_terrane_relocates_without_relabeling_oceanic_volume():
    keys = _block((10, 20), (20, 21))
    a = _plate(1, keys, "oceanic")
    codes = a.collect("crust_type_code")
    codes[0] = CRUST_TYPE_CONTINENTAL
    a.set_fields_on_plate(crust_type_code=codes)
    donors = np.zeros(len(keys), dtype=bool)
    donors[0] = True
    survivors = ~donors
    areas = a.node_areas_m2()
    hc_before = a.collect("crustal_thickness_m")
    continental_before = float(hc_before[0] * areas[0])
    total_before = float(np.dot(hc_before, areas))

    quad_tectonics._accrete_onto_survivors(a, donors, survivors, terrane_mask=donors)

    hc_after = a.collect("crustal_thickness_m")
    continental = a.collect("crust_type_code") == CRUST_TYPE_CONTINENTAL
    assert float(np.dot(hc_after[continental & survivors], areas[continental & survivors])) == pytest.approx(
        continental_before, rel=1e-11
    )
    assert float(np.dot(hc_after[survivors], areas[survivors])) == pytest.approx(total_before, rel=1e-11)


def test_disconnected_terrane_relocation_takes_only_the_footprint_it_needs():
    keys = np.sort(np.concatenate([_block((10, 11), (10, 11)), _block((30, 35), (30, 31))]))
    a = _plate(1, keys, "oceanic")
    codes = a.collect("crust_type_code")
    donor = int(a._index_of_keys(_block((10, 11), (10, 11)))[0])
    codes[donor] = CRUST_TYPE_CONTINENTAL
    a.set_fields_on_plate(crust_type_code=codes)
    donors = np.zeros(len(keys), dtype=bool)
    donors[donor] = True
    survivors = ~donors
    areas = a.node_areas_m2()
    total_before = float(np.dot(a.collect("crustal_thickness_m"), areas))
    hm_before = float(np.dot(a.collect("mantle_lithosphere_thickness_m"), areas))

    quad_tectonics._accrete_onto_survivors(a, donors, survivors, terrane_mask=donors)

    continental = a.collect("crust_type_code") == CRUST_TYPE_CONTINENTAL
    assert np.count_nonzero(continental & survivors) == 1
    assert np.any(~continental & survivors)
    total_after = float(a.collect("crustal_thickness_m")[survivors] @ areas[survivors])
    assert total_after == pytest.approx(total_before, rel=1e-11)
    hm_after = float(a.collect("mantle_lithosphere_thickness_m")[survivors] @ areas[survivors])
    assert hm_after == pytest.approx(hm_before, rel=1e-11)


def _plate_with_overlay(crust_type):
    a = _plate(1, _block((10, 30), (10, 30)), crust_type)
    # b has slid onto a just inside a's edge: a's own edge rows in front of it stay uncovered,
    # so no contested cell of a touches open ground.
    b = _plate(2, _block((12, 16), (18, 22)), "continental")
    return a, b


def test_oceanic_plate_carves_out_an_interior_overlap_the_edge_peel_cannot_reach():
    a, b = _plate_with_overlay("oceanic")
    world = _world(a, b)
    covered = b.contains_batch(a.all_points_and_elevation()[0])
    assert covered.sum() == 16

    a.deform(world, [b], 1_000_000, SPACING)

    assert not np.any(b.contains_batch(a.all_points_and_elevation()[0]))
    assert len(world.removed_points_log) == 16
    a._validate_leaf_topology()
    # The carve leaves a hole: a now has an inner boundary loop.
    assert len(a.boundary_loops_world()) == 2


def test_continental_plate_is_never_carved_mid_plate():
    a, b = _plate_with_overlay("continental")
    world = _world(a, b)
    covered = b.contains_batch(a.all_points_and_elevation()[0])

    a.deform(world, [b], 1_000_000, SPACING)

    assert b.contains_batch(a.all_points_and_elevation()[0]).sum() == covered.sum() == 16


def _interior_patch():
    """A 10x10 oceanic plate with a 4x4 contested patch two cells in from every edge, and
    an `open_half` with nothing peeled."""
    a = _plate(1, _block((10, 20), (10, 20)))
    i, j = _columns(a)
    patch = (i >= 13) & (i < 17) & (j >= 13) & (j < 17)
    open_half = a._probe_neighbour_indices() < 0
    return a, patch, open_half


def test_interior_carve_opens_a_connected_hole_in_a_patch_larger_than_its_budget():
    a, patch, open_half = _interior_patch()

    carved = quad_tectonics._carve_interior(a, patch, open_half, 5)

    assert carved.sum() == 5
    assert not np.any(carved & ~patch)
    assert len(quad_tectonics.components_of_at_least(a, carved, 5).nonzero()[0]) == 5


def test_interior_carve_treats_a_half_open_side_as_unreachable():
    a, patch, open_half = _interior_patch()
    # One probe on one side of a patch cell opens onto nothing -- a coarse/fine partial
    # boundary. The peel needs a wholly open side, so it can't take this cell either.
    cell = np.flatnonzero(patch)[0]
    open_half[cell, 0, 0] = True

    carved = quad_tectonics._carve_interior(a, patch, open_half, 100)

    np.testing.assert_array_equal(carved, patch)


def test_a_lone_contested_continental_cell_does_not_retreat():
    a = _plate(1, _block((10, 20), (20, 30)), "continental")
    # One cell of b pokes onto a's edge.
    b_keys = np.concatenate([_block((20, 30), (20, 30)), pack_cell_keys(np.array([0]), np.array([19]), np.array([25]))])
    b = _plate(2, np.sort(b_keys), "continental")
    world = _world(a, b)

    a.deform(world, [b], 1_000_000, 10 * SPACING)

    assert int(pack_cell_keys(0, 19, 25)) in set(map(int, a.cell_keys))


# --- Other step passes ----------------------------------------------------------------------


def test_quad_volcano_erupts_through_the_surface_field_api():
    keys = _block((10, 14), (20, 24))
    count = len(keys)
    is_volcano = np.zeros(count, dtype=bool)
    is_volcano[5] = True
    a = _plate(1, keys, is_volcano=is_volcano, volcano_active_years_remaining=np.where(is_volcano, 5e6, 0.0))
    world = _world(a)
    world.volcanism_multiplier = 1000.0
    hc_before = a.collect("crustal_thickness_m")

    volcanism.apply_volcanic_activity(world, 1_000_000)

    hc_after = a.collect("crustal_thickness_m")
    assert hc_after[5] > hc_before[5]
    assert a.collect("mineral_deposit_m")[5] > 0.0
    assert a.collect("volcano_active_years_remaining")[5] == pytest.approx(4e6)


def test_gap_fill_grows_an_adjacent_quad_plate_into_the_gap():
    whole = _plate(1, np.concatenate([_block((0, N), (0, N), face) for face in range(6)]))
    points = whole.all_points_and_elevation()[0]
    hole = points @ np.array([1.0, 0.0, 0.0]) > np.cos(12 * SPACING)
    whole.remove_cells(hole)
    world = _world(whole)
    count_before = whole.node_count()

    gaps.fill_gaps_by_growing_neighbours(world)

    assert len(world.plates) == 1
    assert whole.node_count() > count_before
    whole._validate_leaf_topology()


def test_gap_fill_stretch_draws_more_from_a_heated_craton(monkeypatch):
    """RFC 0007 (#582): gap-fill growth weakens heated cratonic stretch donors
    when the step length reaches them, drawing more than the unweakened path."""
    from app import plumes

    monkeypatch.setattr(plumes, "PLUME_CRATON_WEAKENING", 0.5)

    def donor_loss(years):
        whole = _plate(1, np.concatenate([_block((0, N), (0, N), face) for face in range(6)]), "continental")
        hc = whole.collect("crustal_thickness_m")
        whole.set_fields_on_plate(craton_crust_m=hc, plume_heat_myr=np.full(whole.node_count(), 20.0))
        points = whole.all_points_and_elevation()[0]
        hole = points @ np.array([1.0, 0.0, 0.0]) > np.cos(12 * SPACING)
        assert np.any(hole)
        whole.remove_cells(hole)
        keys_before = set(map(int, whole.cell_keys))
        hc_before = dict(zip(map(int, whole.cell_keys), whole.collect("crustal_thickness_m")))
        areas = dict(zip(map(int, whole.cell_keys), whole.node_areas_m2()))
        world = _world(whole)
        gaps.fill_gaps_by_growing_neighbours(world, years=years)
        assert whole.node_count() > len(keys_before)
        hc_after = dict(zip(map(int, whole.cell_keys), whole.collect("crustal_thickness_m")))
        return float(sum(max(0.0, hc_before[k] - hc_after[k]) * areas[k] for k in keys_before))

    cold_loss = donor_loss(0.0)
    hot_loss = donor_loss(1_000_000)
    assert 0.0 < cold_loss < hot_loss


def test_gap_spawn_in_a_quad_world_makes_a_quad_plate():
    plate = new_plate(
        5, np.eye(3), "oceanic", SPACING, seed=0,
        is_owned=lambda pts: pts @ np.array([1.0, 0.0, 0.0]) > np.cos(5 * SPACING),
        node_is_continental=lambda pts: pts[:, 1] > 0.0,
    )

    assert isinstance(plate, PlateWithSparseQuadPatch)
    assert plate.node_count() > 0
    codes = plate.collect("crust_type_code")
    assert np.any(codes == CRUST_TYPE_CONTINENTAL) and np.any(codes != CRUST_TYPE_CONTINENTAL)
    assert np.all(plate.collect("crustal_thickness_m") > 0.0)


def test_a_quad_pair_past_its_forced_merge_time_comes_due():
    # Quad merge (quad_merge.py) lifted the guard that kept quad collisions from ending.
    a = _plate(1, _block((10, 20), (20, 30)), "continental")
    b = _plate(2, _block((20, 30), (20, 30)), "continental")
    world = _world(a, b)
    world.overlap_progress[(1, 2)] = merge_split.FORCED_MERGE_SUSTAINED_YEARS * 2

    forced = merge_split.pop_ready_forced_merge(world)

    assert set(forced) == {1, 2}


def test_mostly_magmatic_new_cells_are_volcanic_vents_and_stretched_ones_are_not():
    # Same layout as the test above: the +/-j side cells are fresh magma, the cells toward b
    # are stretched continental margin.
    a = _plate(1, _block((10, 20), (20, 30)), "continental")
    b = _plate(2, _block((24, 34), (20, 30)), "continental")
    world = _world(a, b)

    _grow(a, world, [b], 1)

    index = {k: n for n, k in enumerate(map(int, a.cell_keys))}
    side, toward_b = index[int(pack_cell_keys(0, 15, 30))], index[int(pack_cell_keys(0, 20, 25))]
    is_volcano = a.collect("is_volcano")
    remaining = a.collect("volcano_active_years_remaining")
    assert is_volcano[side] and remaining[side] > 0.0
    assert not is_volcano[toward_b]
    # Igniting leaves the column alone: the vent keeps the fresh magmatic crust it was grown with.
    assert a.collect("crust_type_code")[side] == CRUST_TYPE_OCEANIC
    assert a.collect("crustal_thickness_m")[side] > 5_000.0


def test_quad_eruption_draw_is_keyed_by_cell_not_node_order():
    keys = _block((10, 14), (20, 24))
    count = len(keys)
    vent = 9
    is_volcano = np.zeros(count, dtype=bool)
    is_volcano[vent] = True
    fields = dict(is_volcano=is_volcano, volcano_active_years_remaining=np.where(is_volcano, 5e8, 0.0))
    a = _plate(1, keys, **fields)
    # The same plate with extra cells ahead of the vent in node order.
    b = _plate(1, keys, **fields)
    b.insert_cells(_block((10, 14), (18, 20)))
    world_a, world_b = _world(a), _world(b)
    vent_key = int(keys[vent])
    outcomes = []
    for step in range(40):
        for world in (world_a, world_b):
            world.elapsed_years = step * 1_000_000.0
            # ~50% per step: p = 1 - exp(-rate * multiplier * 1 Myr).
            world.volcanism_multiplier = np.log(2.0) / volcanism.ERUPTION_RATE_PER_MYR
        hc_a = a.collect("crustal_thickness_m")[a._index_of_keys(np.array([vent_key]))[0]]
        hc_b = b.collect("crustal_thickness_m")[b._index_of_keys(np.array([vent_key]))[0]]
        volcanism.apply_volcanic_activity(world_a, 1_000_000)
        volcanism.apply_volcanic_activity(world_b, 1_000_000)
        erupted_a = a.collect("crustal_thickness_m")[a._index_of_keys(np.array([vent_key]))[0]] > hc_a
        erupted_b = b.collect("crustal_thickness_m")[b._index_of_keys(np.array([vent_key]))[0]] > hc_b
        assert erupted_a == erupted_b
        outcomes.append(erupted_a)
    assert any(outcomes) and not all(outcomes)


def _misaligned_frame() -> np.ndarray:
    """A frame whose face-0 cells sit half a cell off the identity frame's along both axes, so
    each node is ~0.7 spacings from the nearest node of an identity-frame plate: farther than
    the node-proximity overlap tolerance, though well inside that plate's cells."""
    half_cell = 0.5 * (np.pi / 2.0) / N
    z = geometry.rotation_matrix(np.array([0.0, 0.0, 1.0]), half_cell)
    y = geometry.rotation_matrix(np.array([0.0, 1.0, 0.0]), half_cell)
    return z @ y


def test_quad_overlap_is_read_by_containment():
    a = _plate(1, _block((10, 30), (20, 40)))
    b = _plate(2, _block((26, 40), (20, 40)), frame=_misaligned_frame())
    world = _world(a, b)
    tol = plates.OVERLAP_TOLERANCE_MULT * SPACING

    overlap = plates.compute_node_overlap(world.plates)

    # A node-proximity reading would miss this overlap entirely.
    points = [p.all_points_and_elevation()[0] for p in (a, b)]
    assert np.arccos(np.clip(points[0] @ points[1].T, -1.0, 1.0)).min() > tol
    for plate, other in ((a, b), (b, a)):
        inside = other.contains_batch(plate.all_points_and_elevation()[0])
        assert np.any(inside)
        np.testing.assert_array_equal(overlap[plate.plate_id]["overlap_mask"], inside)
        np.testing.assert_array_equal(overlap[plate.plate_id]["cover_count"], inside.astype(int))
        # Both plates are oceanic, so neither contributes to a continental cover count.
        assert not overlap[plate.plate_id]["continental_cover_count"].any()
        assert overlap[plate.plate_id]["by_partner"] == {other.plate_id: int(inside.sum())}


def test_quad_overlap_sees_a_plate_buried_inside_another():
    big = _plate(1, _block((0, N), (0, N)), "continental")
    buried = _plate(2, _block((N // 2 - 3, N // 2 + 3), (N // 2 - 3, N // 2 + 3)), "continental", frame=_misaligned_frame())
    world = _world(big, buried)

    overlap = plates.compute_node_overlap(world.plates)

    assert overlap[2]["overlap_mask"].all()
    assert overlap[1]["by_partner"][2] > 0
    assert (overlap[2]["continental_cover_count"] == 1).all()


def test_overlap_tracking_stamps_onset_on_quad_plates():
    a = _plate(1, _block((10, 30), (20, 40)))
    b = _plate(2, _block((26, 40), (20, 40)), frame=_misaligned_frame())
    world = _world(a, b)
    world.elapsed_years = 7e6

    merge_split.update_overlap_tracking(world, 1_000_000)

    inside = a.contains_batch(b.all_points_and_elevation()[0])
    onset = b.collect("overlap_onset_years")
    np.testing.assert_array_equal(onset > 0.0, inside)
    assert np.all(onset[inside] == 7e6)


def _seam_world():
    """Two plates one empty column apart -- the seam boundary advance leaves, since a cell
    there is within EXTEND_THRESHOLD_MULTIPLIER spacings of the neighbour's nodes -- and a
    third plate covering the rest of the sphere, so the seam is the only uncovered ground."""
    a = _plate(1, _block((10, 20), (20, 40)))
    b = _plate(2, _block((21, 31), (20, 40)))
    seam = _block((20, 21), (20, 40))
    everything = np.concatenate([_block((0, N), (0, N), face) for face in range(6)])
    rest = _plate(3, everything[~np.isin(everything, np.concatenate([a.cell_keys, b.cell_keys, seam]))])
    return a, b, _world(a, b, rest), seam


def test_boundary_advance_leaves_a_one_cell_seam():
    a, b, world, seam = _seam_world()
    a, b = (_plate(p.plate_id, p.cell_keys) for p in (a, b))
    world = _world(a, b)

    a.deform(world, [b], 1_000_000, 0.0)
    b.deform(world, [a], 1_000_000, 0.0)

    assert not np.any(a._index_of_keys(seam) >= 0) and not np.any(b._index_of_keys(seam) >= 0)


def test_gap_fill_closes_a_one_cell_seam_between_quad_plates():
    a, b, world, seam = _seam_world()
    context = gaps._existing_node_tree(world)
    # Node distance can't see the seam; containment finds it and nothing else.
    assert len(gaps._find_gap_points(context, SPACING)) == 0
    found = gaps._find_gap_points(context, SPACING, world.plates)
    assert len(found) > 0 and np.all(_plate(9, seam).contains_batch(found))

    gaps.fill_gaps_by_growing_neighbours(world)

    seam_points = geometry.to_world(np.eye(3), a.cell_centres_local(seam))
    covered = np.zeros(len(seam_points), dtype=bool)
    for plate in world.plates:
        covered |= plate.contains_batch(seam_points)
        plate._validate_leaf_topology()
    assert covered.all()
    # Filled, not overlapped: no plate took a cell another holds.
    overlap = plates.compute_node_overlap(world.plates)
    assert not any(info["overlap_mask"].any() for info in overlap.values())


def test_gap_fill_requires_most_of_a_candidate_cell_to_be_uncovered():
    plate = _plate(1, _block((10, 11), (20, 21)))
    candidates = _block((11, 13), (20, 21))

    class SampleMask:
        def contains_batch(self, points):
            covered = np.zeros(len(points), dtype=bool)
            # Candidate 0 is 9/16 covered and must be rejected; candidate 1 is 7/16 covered
            # and must remain claimable. The helper batches 16 footprint probes per cell.
            covered[:9] = True
            covered[16:23] = True
            return covered

    np.testing.assert_array_equal(
        quad_tectonics._gap_cells_mostly_uncovered(plate, candidates, [SampleMask()]),
        [False, True],
    )


def test_a_small_isolated_quad_gap_is_not_spawned_into_a_plate():
    whole = _plate(1, np.concatenate([_block((0, N), (0, N), face) for face in range(6)]))
    points = whole.all_points_and_elevation()[0]
    # A hole well under MIN_GAP_NODES, deep enough that nothing lies within
    # ADJACENT_PLATE_REACH_MULT spacings of its middle... except its own rim, so the plate
    # grows into it rather than a new plate spawning there.
    whole.remove_cells(points @ np.array([1.0, 0.0, 0.0]) > np.cos(3 * SPACING))
    world = _world(whole)

    gaps.fill_gaps_by_growing_neighbours(world)

    assert len(world.plates) == 1
    assert len(gaps._find_gap_points(gaps._existing_node_tree(world), SPACING, world.plates)) == 0


def test_gap_tracks_on_a_quad_world_see_the_seam():
    _, _, world, _ = _seam_world()

    gaps.reconcile_gap_tracks(world)

    assert len(world.gap_tracks) >= 1


def test_continental_shortening_reaches_the_interior_and_is_booked():
    # Issue #314: a continental quad plate's convergent band hands its shortening to the
    # cascade, which thickens the interior beyond the band and books what it returns.
    from app import phase_budget
    from app.lithosphere_plate import COLUMN_FIELDS, deform_columns

    keys = _block((0, 40), (20, 23))
    a = _plate(1, keys, "continental")
    world = _world(a)
    world.debug_diagnostics = True
    continental_ledger.ensure_initialized(world)
    n = a.node_count()
    i, _ = _columns(a)
    convergent = i < 2
    ctx = _converging_ctx(n, convergent)
    ctx.contested = np.zeros(n, dtype=bool)
    areas = a.node_areas_m2()
    accommodate = quad_tectonics._shortening_accommodation(a, world, ctx, areas, SPACING)
    fields = {name: a.collect(name) for name in COLUMN_FIELDS}
    hc0 = fields["crustal_thickness_m"].copy()

    columns = deform_columns(
        world, a, ctx, fields, lambda: None, areas, 0, 1_000_000.0,
        ceiling_overflow=np.zeros(n), accommodate=accommodate,
    )

    hc = columns["crustal_thickness_m"]
    assert np.all(hc[convergent] > hc0[convergent])
    assert np.any(hc[~convergent] > hc0[~convergent] + 1.0)
    assert np.all(hc <= lithosphere.MAX_CRUSTAL_THICKNESS_M)
    book = world.phase_budget[phase_budget.SHORTENING_PHASE]["shortening"]
    assert book["demand_m2"] > 0.0
    assert book["absorbed_m2"] + book["returned_decay_m2"] + book["returned_unrouted_m2"] == pytest.approx(book["demand_m2"], rel=1e-12)
    assert float((hc - hc0) @ areas) == pytest.approx(book["absorbed_hc_m3"], rel=1e-9)


def test_continental_shortening_is_a_no_op_without_a_collision():
    keys = _block((0, 10), (20, 22))
    a = _plate(1, keys, "continental")
    world = _world(a)
    n = a.node_count()
    ctx = _converging_ctx(n, np.zeros(n, dtype=bool))
    ctx.contested = np.zeros(n, dtype=bool)
    accommodate = quad_tectonics._shortening_accommodation(a, world, ctx, a.node_areas_m2(), SPACING)
    hc, hm = a.collect("crustal_thickness_m"), a.collect("mantle_lithosphere_thickness_m")
    assert not np.any(accommodate(np.zeros(n), hc, hm))


# --- Column physics shared by every deform (lithosphere_plate.deform_columns) ---------------


def _quiet_ctx(n: int, **overrides):
    """No convergent, divergent or transform band: only what `overrides` switches on runs."""
    ctx = _converging_ctx(n, np.zeros(n, dtype=bool))
    for name, value in overrides.items():
        setattr(ctx, name, value)
    return ctx


def _columns_after(plate, ctx, years: float = 1_000_000.0) -> tuple[dict, dict]:
    """(the columns going in, the columns `deform_columns` returns)."""
    from app.lithosphere_plate import COLUMN_FIELDS, deform_columns

    world = _world(plate)
    continental_ledger.ensure_initialized(world)
    fields = {name: plate.collect(name) for name in COLUMN_FIELDS}
    return fields, deform_columns(world, plate, ctx, fields, lambda: None, plate.node_areas_m2(), 0, years)


def test_decompression_melting_types_the_erupted_crust_by_its_pre_melt_elevation():
    # A rift that thins past RIFT_CRITICAL_THICKNESS_M erupts fresh crust in place: continental
    # where the column still stood above sea level, oceanic where it was already drowned.
    from app import rheology
    from app.elevation_lines import ELEV_CHANGE_VOLCANO

    keys = _block((10, 12), (20, 21))
    a = _plate(1, keys, "continental", crustal_thickness_m=np.full(2, 5_050.0), elevation=np.array([500.0, -2_000.0]))
    rate = -0.05 / rheology.SECONDS_PER_YEAR
    ctx = _quiet_ctx(2, divergent=np.ones(2, dtype=bool), closing_rate=np.full(2, rate))

    _, columns = _columns_after(a, ctx)

    np.testing.assert_array_equal(columns["crust_type_code"], [CRUST_TYPE_CONTINENTAL, CRUST_TYPE_OCEANIC])
    np.testing.assert_allclose(columns["crustal_thickness_m"], [lithosphere.REFERENCE_HC_CONTINENTAL_M, lithosphere.REFERENCE_HC_OCEANIC_M])
    assert columns["is_volcano"].all()
    np.testing.assert_array_equal(columns["volcano_sources"], [8, 8])
    assert np.all(columns["elev_change_reason"] == ELEV_CHANGE_VOLCANO)
    assert columns["elevation"][1] < -3_000.0  # a fresh oceanic column floats at abyssal depth


def test_unbacked_relief_debt_decays_toward_isostatic_equilibrium():
    # Elevation a column's Hc/Hm don't support (transform pressure ridges leave it behind) is
    # worked off as a bare elevation delta, never laundered into crust (issue #189).
    from app.lithosphere_plate import UNBACKED_RELIEF_DECAY_PER_MYR

    keys = _block((10, 13), (20, 21))
    hc0, hm0 = lithosphere.reference_thickness("continental")
    equilibrium = float(lithosphere.isostatic_elevation(np.array([hc0]), np.array([hm0]), lithosphere.RHO_CONTINENTAL_CRUST)[0])
    debt = np.array([3_000.0, 0.0, 3_000.0])
    hc = np.array([hc0, hc0, 0.0])  # the last node has no column to define an equilibrium
    hm = np.array([hm0, hm0, 0.0])
    a = _plate(
        1, keys, "continental", crustal_thickness_m=hc, mantle_lithosphere_thickness_m=hm,
        elevation=np.array([equilibrium + debt[0], equilibrium, 5_000.0]),
    )
    years = 10_000_000.0

    _, columns = _columns_after(a, _quiet_ctx(3), years)

    relief = debt[0] * (1.0 - np.exp(-UNBACKED_RELIEF_DECAY_PER_MYR * years / 1e6))
    np.testing.assert_allclose(columns["elevation"], [equilibrium + debt[0] - relief, equilibrium, 5_000.0], atol=1e-6)
    np.testing.assert_array_equal(columns["crustal_thickness_m"], hc)


def test_arc_magmatism_thickens_only_the_arc_band():
    from app import rheology

    keys = _block((10, 16), (20, 21))
    a = _plate(1, keys, "continental")
    arc = np.array([True, True, True, False, False, False])
    rate = 0.05 / rheology.SECONDS_PER_YEAR
    ctx = _quiet_ctx(6, arc_band=arc, arc_intensity=np.where(arc, 1.0, 0.0), closing_rate=np.where(arc, rate, 0.0))
    before, columns = _columns_after(a, ctx)

    gain = columns["crustal_thickness_m"] - before["crustal_thickness_m"]
    assert np.all(gain[arc] > 300.0)
    np.testing.assert_array_equal(gain[~arc], 0.0)
    # The juvenile crust is continental material, booked as such.
    np.testing.assert_allclose(columns["continental_material_m"] - before["continental_material_m"], np.where(arc, gain, 0.0))


def test_arc_markers_are_sparse_contact_proximal_and_keep_capped_columns_eligible(monkeypatch):
    """Milestone 1 (#1316): contact-proximal arc markers thin along strike, keep capped
    contact columns eligible, exclude back-arc fringe (> 1.5 spacings), and leave every
    physical output identical to marker-suppressed execution."""
    from app import lithosphere_plate as lp
    from app import rheology

    keys = _block((10, 20), (20, 21))
    a = _plate(1, keys, "continental")
    n = a.node_count()
    pts = a.all_points_and_elevation()[0]
    pts = pts / np.linalg.norm(pts, axis=1, keepdims=True)
    arc = np.ones(n, dtype=bool)
    dist = np.full(n, 0.8 * SPACING)
    dist[8:] = 2.0 * SPACING  # beyond 1.5 * spacing window (back-arc fringe)
    rate = 0.05 / rheology.SECONDS_PER_YEAR
    # Cap column 0 at max_hc to confirm mature contact columns remain eligible.
    hc = a.collect("crustal_thickness_m").copy()
    hc[0] = lithosphere.max_crustal_thickness_m(lithosphere.GRAVITY_M_S2)
    a.set_fields_on_plate(crustal_thickness_m=hc)

    def make_ctx():
        ctx = _quiet_ctx(n, arc_band=arc, arc_intensity=np.ones(n), closing_rate=np.full(n, rate))
        ctx.own_points = pts
        ctx.spacing_rad = SPACING
        ctx.inputs.dist_to_neighbor = dist.copy()
        return ctx

    _, marked = _columns_after(a, make_ctx())
    monkeypatch.setattr(lp, "_mark_arc_volcanoes", lambda _p, _c, m, _c0, _y: m.copy())
    _, plain = _columns_after(a, make_ctx())

    m = marked["volcano_marker"]
    assert m.any()
    np.testing.assert_array_equal(marked["volcano_sources"], m.astype(np.uint8))
    assert m[0]  # capped trench-side contact cell remains eligible
    assert not np.any(m[8:])  # fringe outside 1.5 * spacing excluded
    assert not np.any(marked["is_volcano"])
    assert not np.any(marked["volcano_active_years_remaining"] > 0.0)
    # Pairwise spacing of newly accepted markers is at least 3 * spacing.
    chosen = pts[m]
    excl_chord = 2.0 * np.sin(0.5 * 3.0 * SPACING)
    for i in range(len(chosen)):
        for j in range(i + 1, len(chosen)):
            assert float(np.linalg.norm(chosen[i] - chosen[j])) > excl_chord
    # Every non-marker output matches exactly.
    for key in plain:
        if key not in ("volcano_marker", "volcano_sources"):
            np.testing.assert_array_equal(marked[key], plain[key], err_msg=key)


def test_arc_markers_are_idempotent_on_stationary_steps():
    """Repeated stationary steps never double-stamp new arc markers inside 3 spacings (#1316)."""
    from app import rheology

    keys = _block((10, 20), (20, 21))
    a = _plate(1, keys, "continental")
    n = a.node_count()
    pts = a.all_points_and_elevation()[0]
    pts = pts / np.linalg.norm(pts, axis=1, keepdims=True)
    ctx = _quiet_ctx(
        n,
        arc_band=np.ones(n, dtype=bool),
        arc_intensity=np.ones(n),
        closing_rate=np.full(n, 0.05 / rheology.SECONDS_PER_YEAR),
    )
    ctx.own_points = pts
    ctx.spacing_rad = SPACING
    ctx.inputs.dist_to_neighbor = np.full(n, 0.8 * SPACING)

    _, step1 = _columns_after(a, ctx)
    a.set_fields_on_plate(volcano_marker=step1["volcano_marker"])  # legacy flags with no evidence
    _, step2 = _columns_after(a, ctx)
    np.testing.assert_array_equal(step2["volcano_marker"], step1["volcano_marker"])
    np.testing.assert_array_equal(step2["volcano_sources"], 4 * step1["volcano_marker"])


def test_arc_markers_filter_non_arc_and_oceanic_cells_and_break_ties_by_key():
    """Milestone 1 (#1316): cells outside `arc_band` or with oceanic crust are excluded,
    equal-distance candidates break ties by smallest stable cell key, and `years <= 0` no-ops."""
    from app import rheology

    keys = _block((10, 14), (20, 21))
    codes = np.array([CRUST_TYPE_OCEANIC, CRUST_TYPE_CONTINENTAL, CRUST_TYPE_CONTINENTAL, CRUST_TYPE_CONTINENTAL], dtype=np.int8)
    a = _plate(1, keys, "continental", crust_type_code=codes)
    n = a.node_count()
    pts = a.all_points_and_elevation()[0]
    pts = pts / np.linalg.norm(pts, axis=1, keepdims=True)
    # All within 0.8 spacings, but node 0 is oceanic and node 1 is outside arc_band.
    arc_band = np.array([True, False, True, True], dtype=bool)
    ctx = _quiet_ctx(
        n,
        arc_band=arc_band,
        arc_intensity=np.ones(n),
        closing_rate=np.full(n, 0.05 / rheology.SECONDS_PER_YEAR),
    )
    ctx.own_points = pts
    ctx.spacing_rad = SPACING
    ctx.inputs.dist_to_neighbor = np.full(n, 0.8 * SPACING)

    _, zero_step = _columns_after(a, ctx, years=0.0)
    assert not np.any(zero_step["volcano_marker"])

    _, columns = _columns_after(a, ctx)
    marker = columns["volcano_marker"]
    assert not marker[0]  # oceanic excluded
    assert not marker[1]  # non-arc excluded
    expected_winner = 2 if int(a.cell_keys[2]) < int(a.cell_keys[3]) else 3
    assert marker[expected_winner]
    assert int(marker.sum()) == 1


def test_oceanic_override_retreat_waits_for_arc_creation_but_a_suture_does_not():
    # Issue #177: a continental margin overridden by an oceanic neighbour subducts only as much
    # volume as this step's arc magmatism creates. These plates are static, so no arc grows and
    # nothing retreats against the ocean; a continental suture conserves its own volume and is
    # not capped.
    def survivors_against(neighbour_crust: str) -> np.ndarray:
        a = _plate(1, _block((10, 24), (20, 30)), "continental")
        b = _plate(2, _block((20, 34), (20, 30)), neighbour_crust)
        world = _world(a, b)
        ctx = boundary_context(
            world, a, [b], 1_000_000,
            lambda contested: quad_tectonics.components_of_at_least(a, contested, CONTINENTAL_CONTESTED_RETREAT_MIN_RUN),
            node_weight=a.node_areas_m2() / lithosphere.node_area_m2(SPACING),
        )
        assert ctx.oceanic_override_retreat_budget_hc[0] == 0.0
        return quad_tectonics._retreat(a, world, ctx, 1.5 * SPACING, 1000)

    assert np.all(survivors_against("oceanic"))
    assert not np.all(survivors_against("continental"))



# --- Mixed plates: each node follows its own crust's rule (RFC 0009, #447) -----------------


def test_arc_band_follows_each_nodes_crust_not_the_majority_type():
    from types import SimpleNamespace

    from app import rheology
    from app.lithosphere_plate import continental_arc_band

    inputs = SimpleNamespace(
        own_points=np.zeros((3, 3)),
        own_crust_type_codes=np.array([0, CRUST_TYPE_CONTINENTAL, CRUST_TYPE_OCEANIC], dtype=np.int8),
        neighbor_is_oceanic=np.ones(3, dtype=bool),
        dist_to_neighbor=np.full(3, 0.001),
    )
    closing = np.full(3, 2.0 * rheology.ARC_MIN_CONVERGENCE_M_PER_S)
    # A continental margin on a mostly oceanic plate grows an arc; ocean floor on a mostly
    # continental plate doesn't.
    np.testing.assert_array_equal(continental_arc_band(SimpleNamespace(crust_type="oceanic"), inputs, closing), [False, True, False])
    np.testing.assert_array_equal(continental_arc_band(SimpleNamespace(crust_type="continental"), inputs, closing), [True, True, False])


def _context(a, others):
    world = _world(a, *others)
    return world, boundary_context(
        world, a, list(others), 1_000_000,
        lambda contested: quad_tectonics.components_of_at_least(a, contested, CONTINENTAL_CONTESTED_RETREAT_MIN_RUN),
        node_weight=a.node_areas_m2() / lithosphere.node_area_m2(SPACING),
    )


def test_growth_gate_weighs_a_continent_against_its_own_area_not_its_plates_ocean_floor():
    # A genuine continent riding a plate that is mostly its own ocean floor is within its
    # area budget; before #447 the ocean floor counted against it.
    keys = _block((10, 20), (20, 21))
    i, _ = _columns(_plate(1, keys))
    ocean = i >= 12
    hc = np.where(ocean, lithosphere.REFERENCE_HC_OCEANIC_M, lithosphere.REFERENCE_HC_CONTINENTAL_M)
    a = _plate(1, keys, "continental", crust_type_code=np.where(ocean, CRUST_TYPE_OCEANIC, 0).astype(np.int8), crustal_thickness_m=hc)
    _, ctx = _context(a, [])
    assert not ctx.suppress_growth


def test_growth_gate_suppresses_growth_when_continental_area_exceeds_its_crust_budget():
    # Three thin continental cells contribute footprint without enough crustal volume to
    # count as genuine continent; the remaining cell carries reference continental crust.
    # Their area ratio is 4:1, above the production budget multiplier (1.8).
    keys = _block((10, 14), (20, 21))
    hc = np.full(len(keys), lithosphere.MIN_CRUSTAL_THICKNESS_M)
    hc[0] = lithosphere.REFERENCE_HC_CONTINENTAL_M
    plate = _plate(1, keys, "continental", crustal_thickness_m=hc)

    _, ctx = _context(plate, [])

    assert CONTINENTAL_BUDGET_HC_FRACTION * lithosphere.REFERENCE_HC_CONTINENTAL_M > hc[1]
    assert CONTINENTAL_AREA_BUDGET_MULT == pytest.approx(1.8)
    assert ctx.suppress_growth


def test_contested_ocean_floor_on_a_continental_plate_retreats_cell_by_cell_and_does_not_accrete():
    # Ocean floor retreats wherever it is contested, with no run to wait for, and goes down
    # rather than accreting as a suture (#447).
    keys = _block((10, 24), (20, 30))
    i, j = _columns(_plate(1, keys))
    ocean = (i == 23) & (j == 25)
    a = _plate(1, keys, "continental", crust_type_code=np.where(ocean, CRUST_TYPE_OCEANIC, 0).astype(np.int8))
    b = _plate(2, np.sort(np.concatenate([_block((24, 34), (20, 30)), pack_cell_keys(np.array([0]), np.array([23]), np.array([25]))])), "continental")
    _, ctx = _context(a, [b])
    assert ctx.contested[ocean].all() and np.count_nonzero(ctx.contested) == 1
    assert ctx.shrinkable[ocean].all()
    assert not ctx.accrete.any()


def test_column_update_reads_each_nodes_own_density_label_and_cooling():
    from app import rheology
    from app.elevation_lines import ELEV_CHANGE_COLLISION, ELEV_CHANGE_TRENCH

    keys = _block((10, 14), (20, 21))
    codes = np.array([CRUST_TYPE_OCEANIC, CRUST_TYPE_OCEANIC, 0, 0], dtype=np.int8)
    hm0 = np.array([lithosphere.YOUNG_RIDGE_HM_M, lithosphere.YOUNG_RIDGE_HM_M, 150_000.0, 150_000.0])
    a = _plate(1, keys, "continental", crust_type_code=codes, mantle_lithosphere_thickness_m=hm0)
    ctx = _converging_ctx(4, np.array([True, False, True, False]))
    before, columns = _columns_after(a, ctx)

    # Ocean floor on a continental plate cools like any other (#447)...
    assert columns["mantle_lithosphere_thickness_m"][1] > hm0[1]
    assert columns["mantle_lithosphere_thickness_m"][3] == hm0[3]
    # ...rises or sinks at its own density...
    rho = lithosphere.node_crust_density(codes, "continental")
    expected = before["elevation"] + (
        lithosphere.isostatic_elevation(columns["crustal_thickness_m"], columns["mantle_lithosphere_thickness_m"], rho)
        - lithosphere.isostatic_elevation(before["crustal_thickness_m"], hm0, rho)
    )
    np.testing.assert_allclose(columns["elevation"], rheology.clip_elevation_bounds(expected), atol=1e-6)
    # ...and a convergent band on it is a trench, not a collision.
    assert columns["elev_change_reason"][0] == ELEV_CHANGE_TRENCH
    assert columns["elev_change_reason"][2] == ELEV_CHANGE_COLLISION


def test_fault_relief_noise_only_roughens_continental_crust():
    class Rough:
        def sample(self, xyz):
            return np.full(4, -1.0)

    keys = _block((10, 14), (20, 21))
    codes = np.array([CRUST_TYPE_OCEANIC, CRUST_TYPE_OCEANIC, 0, 0], dtype=np.int8)
    convergent = np.ones(4, dtype=bool)

    def gain(noise):
        a = _plate(1, keys, "continental", crust_type_code=codes)
        before, columns = _columns_after(a, _quiet_ctx(4, convergent=convergent, closing_rate=np.full(4, 0.1 / (365.25 * 86400.0)), fault_noise=noise))
        return columns["crustal_thickness_m"] - before["crustal_thickness_m"]

    plain, rough = gain(None), gain(Rough())
    np.testing.assert_array_equal(rough[:2], plain[:2])
    assert np.all(rough[2:] != plain[2:])


def test_shortening_spreads_through_continental_cells_only_on_any_plate():
    # A continental plate's ocean floor takes up its own shortening in place; before #447 the
    # cascade carried it into the ocean floor's neighbours as if it were continent.
    keys = _block((10, 20), (20, 21))
    i, _ = _columns(_plate(1, keys))
    ocean = i < 13
    a = _plate(1, keys, "continental", crust_type_code=np.where(ocean, CRUST_TYPE_OCEANIC, 0).astype(np.int8))
    world = _world(a)
    n = a.node_count()
    convergent = i == 10
    ctx = _converging_ctx(n, convergent)
    ctx.contested = np.zeros(n, dtype=bool)
    accommodate = quad_tectonics._shortening_accommodation(a, world, ctx, a.node_areas_m2(), SPACING)
    strain = np.where(convergent, 0.01, 0.0)

    taken = accommodate(strain, a.collect("crustal_thickness_m"), a.collect("mantle_lithosphere_thickness_m"))

    assert taken[convergent].all()
    assert not taken[~convergent].any()


def _terrane_retreat(continental_from: int):
    """An oceanic plate whose cells from column `continental_from` on are a terrane, overlapped
    at its end by a still oceanic plate. Returns (survivors, terrane volume before, after)."""
    keys = _block((10, 30), (20, 30))
    i, _ = _columns(_plate(1, keys))
    terrane = i >= continental_from
    a = _plate(1, keys, "oceanic", crust_type_code=np.where(terrane, CRUST_TYPE_CONTINENTAL, 0).astype(np.int8))
    b = _plate(2, _block((24, 40), (20, 30)), "oceanic")
    world, ctx = _context(a, [b])

    def volume():
        cells = a.collect("crust_type_code") == CRUST_TYPE_CONTINENTAL
        return float((a.collect("crustal_thickness_m") * a.node_areas_m2())[cells].sum())

    before = volume()
    survivors = quad_tectonics._retreat(a, world, ctx, 1.5 * SPACING, 1000)
    return survivors, before, volume()


def test_a_terrane_docks_only_where_its_own_plates_slab_drags_it_in():
    """#447: behind its plate's ocean floor subducting at the same contact, a terrane is
    dragged in and docks, its crust conserved (#253). With no slab of its own plate there, it
    is a continental margin under an oceanic neighbour, held to the #177 arc budget like any
    other: these plates are still, so no arc grows and nothing retreats. Before, every
    continental cell of an oceanic-majority plate docked."""
    survivors, before, after = _terrane_retreat(26)
    assert not np.all(survivors)
    assert after == pytest.approx(before, rel=1e-9)

    survivors, _, _ = _terrane_retreat(18)
    assert np.all(survivors)


def test_a_continental_plate_carves_out_ocean_floor_the_edge_peel_cannot_reach():
    a, b = _plate_with_overlay("continental")
    covered = b.contains_batch(a.all_points_and_elevation()[0])
    a.set_fields_on_plate(crust_type_code=np.where(covered, CRUST_TYPE_OCEANIC, 0).astype(np.int8))
    world = _world(a, b)

    a.deform(world, [b], 1_000_000, SPACING)

    assert not np.any(b.contains_batch(a.all_points_and_elevation()[0]))
    assert len(a.boundary_loops_world()) == 2


def test_a_continental_margin_on_an_oceanic_plate_grows_continental_arc_crust():
    from types import SimpleNamespace

    from app.elevation_lines import ELEV_CHANGE_SUBDUCTION_ARC
    from app.lithosphere_plate import ARC_MARGIN_SEED_HC_M

    keys = _block((10, 20), (20, 30))
    i, _ = _columns(_plate(1, keys))
    margin = i >= 17
    a = _plate(1, keys, "oceanic", crust_type_code=np.where(margin, CRUST_TYPE_CONTINENTAL, 0).astype(np.int8))
    world = _world(a)
    continental_ledger.ensure_initialized(world)
    n = a.node_count()
    ctx = SimpleNamespace(
        contested=np.zeros(n, dtype=bool), inputs=SimpleNamespace(dist_to_neighbor=np.full(n, np.inf)),
        arc_band=margin & (i == 19),
    )

    quad_tectonics._advance(a, world, ctx, np.ones(n, dtype=bool), [], SPACING, 100)

    i_after, _ = _columns(a)
    grown_beyond_margin = i_after >= 20
    assert np.any(grown_beyond_margin)
    np.testing.assert_array_equal(a.collect("crust_type_code")[grown_beyond_margin], CRUST_TYPE_CONTINENTAL)
    np.testing.assert_array_equal(a.collect("crustal_thickness_m")[grown_beyond_margin], ARC_MARGIN_SEED_HC_M)
    np.testing.assert_array_equal(a.collect("elev_change_reason")[grown_beyond_margin], ELEV_CHANGE_SUBDUCTION_ARC)
    # The ocean floor's own edge grows ordinary fresh crust, not arc.
    assert not np.any(a.collect("elev_change_reason")[i_after < 10] == ELEV_CHANGE_SUBDUCTION_ARC)


def test_suture_accretion_marks_exactly_the_continental_cells_it_welds_onto():
    """RFC 0009: the survivors a suture's crust lands on are belt, dated now; the rest of the
    plate, and every cell when no world is given, stays unmarked."""
    from app import cratons

    def accrete(with_world: bool):
        keys = _block((10, 30), (20, 21))
        a = _plate(1, keys, "continental")
        donors = np.zeros(len(keys), dtype=bool)
        donors[0] = True
        world = _world(a)
        world.elapsed_years = 3.0e8
        hc_before = a.collect("crustal_thickness_m")
        quad_tectonics._accrete_onto_survivors(a, donors, ~donors, world if with_world else None)
        return a, ~donors & (a.collect("crustal_thickness_m") > hc_before), world

    a, welded, world = accrete(True)
    assert np.any(welded) and not np.all(welded[1:])
    np.testing.assert_array_equal(cratons.belt_mask(a, world.elapsed_years), welded)
    assert np.all(a.collect("belt_formed_years")[welded] == 3.0e8)
    a, _, world = accrete(False)
    assert not np.any(cratons.belt_mask(a, world.elapsed_years))


# --- RFC 0007 docking and conversion (#581) ---------------------------------------


def _buoyant_overlap(excess_m: float, age_myr: float, elapsed_years: float):
    """An oceanic plate overlapped at its end, buoyant crust stamped on the consumed
    end. Returns (plate, world, ctx, stamped mask, emplaced volume)."""
    keys = _block((10, 30), (20, 30))
    a = _plate(1, keys, "oceanic")
    b = _plate(2, _block((24, 40), (20, 30)), "oceanic")
    world, ctx = _context(a, [b])
    world.elapsed_years = elapsed_years
    i, _ = _columns(a)
    stamped = i >= 24
    hc = a.collect("crustal_thickness_m")
    hc[stamped] = lithosphere.REFERENCE_HC_OCEANIC_M + excess_m
    plateau = np.where(stamped, excess_m, 0.0)
    moment = np.where(stamped, excess_m * (elapsed_years - age_myr * 1e6), 0.0)
    a.set_fields_on_plate(
        crustal_thickness_m=hc, plateau_crust_m=plateau, buoyant_crust_time_m_yr=moment
    )
    lithosphere.sync_plate_elevation(a)
    ledger = terranes.ensure_ledger(world)
    emplaced = float(np.dot(plateau, a.node_areas_m2()))
    terranes.record(ledger, "plume_head", "emplaced_m3", emplaced)
    return a, world, ctx, stamped, emplaced


def _buoyant_live(a) -> float:
    areas = a.node_areas_m2()
    return float(np.sum(a.collect("plateau_crust_m") * areas))


def _consumed_tracer_vol(excess_m: float, survivors: np.ndarray, stamped: np.ndarray, areas: np.ndarray) -> float:
    """Pre-removal tracer volume on consumed stamped cells."""
    return float(np.dot(np.where(~survivors & stamped, excess_m, 0.0), areas))


def test_docking_patch_joins_donors_minus_lower_crust_loss(monkeypatch):
    """A docking patch accretes minus exactly its lower-crust share; the kept
    share converts 90/10 juvenile/foundered on the survivors instead of staying
    live, and the ledger closes with unattributed at zero (#581; conversion
    behavior #622)."""
    monkeypatch.setattr(terranes, "docking_draw", lambda *args: True)
    a, world, ctx, stamped, emplaced = _buoyant_overlap(20_000.0, 1.0, 50_000_000.0)
    areas_before = a.node_areas_m2()
    hc_before = float(np.dot(a.collect("crustal_thickness_m"), areas_before))
    tracer_before = float(np.dot(a.collect("plateau_crust_m"), areas_before))

    survivors = quad_tectonics._retreat(a, world, ctx, 1.5 * SPACING, 1000)

    assert np.any(~survivors & stamped)
    consumed_vol = _consumed_tracer_vol(20_000.0, survivors, stamped, areas_before)
    kept_vol = (1.0 - terranes.DOCK_LOWER_CRUST_LOSS) * consumed_vol
    lost_vol = terranes.DOCK_LOWER_CRUST_LOSS * consumed_vol
    ledger = terranes.ensure_ledger(world)
    assert ledger["plume_head"]["docked_m3"] == pytest.approx(kept_vol, rel=1e-9)
    assert ledger["plume_head"]["subducted_m3"] == pytest.approx(lost_vol, rel=1e-9)
    # The kept share converts on the survivors along with any reworked prior
    # live tracer on the placed cells; the loss and the foundered share both
    # leave Hc.
    converted = ledger["plume_head"]["converted_m3"]
    foundered = ledger["plume_head"]["foundered_m3"]
    assert converted > 0.0
    assert converted == pytest.approx(9.0 * foundered, rel=1e-9)
    # At least the fresh kept share converted; reworked prior live tracer adds.
    assert converted + foundered >= kept_vol * (1.0 - 1e-9)
    live_after = _buoyant_live(a)
    assert converted + foundered + ledger["plume_head"]["subducted_m3"] + live_after == pytest.approx(
        tracer_before, rel=1e-9
    )
    hc_after = float(np.dot(a.collect("crustal_thickness_m"), a.node_areas_m2()))
    assert hc_after == pytest.approx(hc_before - lost_vol - foundered, rel=1e-9)
    residual = terranes.balance_residual(ledger, terranes.world_live_volumes_m3(world))
    assert residual["plume_head"] == pytest.approx(0.0, abs=1e-9 * emplaced)
    _assert_dated(a, 49_000_000.0)
    assert ledger["plume_head"]["unattributed_m3"] == 0.0


def _assert_dated(plate, years):
    """Whatever plateau a plate still holds is dated `years`, and nothing else carries a
    moment: the date travelled with the material (issue #838)."""
    plateau, moment = plate.collect("plateau_crust_m"), plate.collect("buoyant_crust_time_m_yr")
    np.testing.assert_allclose(moment, plateau * years, rtol=1e-9, atol=1.0)


def test_subducting_patch_books_whole(monkeypatch):
    """A patch that does not dock subducts whole: nothing stays live beyond the
    unconsumed cells, and the ledger closes (#581)."""
    monkeypatch.setattr(terranes, "docking_draw", lambda *args: False)
    a, world, ctx, stamped, emplaced = _buoyant_overlap(1_000.0, 100.0, 150_000_000.0)
    areas_before = a.node_areas_m2()
    tracer_before = float(np.dot(a.collect("plateau_crust_m"), areas_before))

    survivors = quad_tectonics._retreat(a, world, ctx, 1.5 * SPACING, 1000)

    assert np.any(~survivors & stamped)
    consumed_vol = _consumed_tracer_vol(1_000.0, survivors, stamped, areas_before)
    ledger = terranes.ensure_ledger(world)
    assert ledger["plume_head"]["docked_m3"] == 0.0
    assert ledger["plume_head"]["subducted_m3"] == pytest.approx(consumed_vol, rel=1e-9)
    assert _buoyant_live(a) == pytest.approx(tracer_before - consumed_vol, rel=1e-9)
    residual = terranes.balance_residual(ledger, terranes.world_live_volumes_m3(world))
    assert residual["plume_head"] == pytest.approx(0.0, abs=1e-9 * emplaced)
    _assert_dated(a, 50_000_000.0)


def test_young_thick_patch_docks_and_old_thin_patch_subducts():
    """The natural draw follows the age-dependent threshold: a young thick patch
    docks, an old thin one subducts (#581). The forced-draw tests above pin the
    exact shares; this one pins the real draw path end to end. Outcomes are
    deterministic on the fixed seed, and the P-range assertions document the
    intent independently of them."""
    assert terranes.docking_probability(20_000.0, 1.0) > 0.99
    a, world, ctx, stamped, _ = _buoyant_overlap(20_000.0, 1.0, 50_000_000.0)
    areas_before = a.node_areas_m2()
    survivors = quad_tectonics._retreat(a, world, ctx, 1.5 * SPACING, 1000)
    ledger = terranes.ensure_ledger(world)
    consumed_vol = _consumed_tracer_vol(20_000.0, survivors, stamped, areas_before)
    assert ledger["plume_head"]["docked_m3"] == pytest.approx(
        (1.0 - terranes.DOCK_LOWER_CRUST_LOSS) * consumed_vol, rel=1e-9
    )
    assert ledger["plume_head"]["subducted_m3"] == pytest.approx(
        terranes.DOCK_LOWER_CRUST_LOSS * consumed_vol, rel=1e-9
    )

    assert terranes.docking_probability(1_000.0, 100.0) < 0.01
    a, world, ctx, stamped, _ = _buoyant_overlap(1_000.0, 100.0, 150_000_000.0)
    areas_before = a.node_areas_m2()
    survivors = quad_tectonics._retreat(a, world, ctx, 1.5 * SPACING, 1000)
    ledger = terranes.ensure_ledger(world)
    consumed_vol = _consumed_tracer_vol(1_000.0, survivors, stamped, areas_before)
    assert ledger["plume_head"]["docked_m3"] == 0.0
    assert ledger["plume_head"]["subducted_m3"] == pytest.approx(consumed_vol, rel=1e-9)


def _converting_accretion(crust_type: str):
    """A 10-cell strip whose first cell donates 5 km of plateau crust onto roomy
    same-type survivors. Returns (plate, world, front volume, Hc total before)."""
    keys = _block((10, 20), (20, 21))
    a = _plate(1, keys, crust_type)
    donors = np.zeros(len(keys), dtype=bool)
    donors[0] = True
    hc = a.collect("crustal_thickness_m")
    hc[0] = lithosphere.REFERENCE_HC_OCEANIC_M + 9_000.0
    plateau = np.zeros(len(keys))
    plateau[0] = 5_000.0
    world = _world(a)
    world.elapsed_years = 100_000_000.0
    moment = np.zeros(len(keys))
    moment[0] = 5_000.0 * 90_000_000.0
    a.set_fields_on_plate(
        crustal_thickness_m=hc, plateau_crust_m=plateau, buoyant_crust_time_m_yr=moment
    )
    lithosphere.sync_plate_elevation(a)
    ledger = terranes.ensure_ledger(world)
    front_vol = float(5_000.0 * a.node_areas_m2()[0])
    terranes.record(ledger, "plume_head", "emplaced_m3", front_vol)
    hc_before = float(np.dot(a.collect("crustal_thickness_m"), a.node_areas_m2()))
    quad_tectonics._accrete_onto_survivors(a, donors, ~donors, world)
    a.remove_cells(donors)
    return a, world, front_vol, hc_before


def test_conversion_books_juvenile_once_clears_tracers():
    """Buoyant crust on continental-coded receivers converts: the preserved share
    books juvenile once, the foundered share leaves Hc, tracers clear (#581)."""
    a, world, front_vol, hc_before = _converting_accretion("continental")
    ledger = terranes.ensure_ledger(world)
    juvenile_vol = terranes.PLATEAU_PRESERVED_FRACTION * front_vol
    foundered_vol = front_vol - juvenile_vol
    assert ledger["plume_head"]["converted_m3"] == pytest.approx(juvenile_vol, rel=1e-9)
    assert ledger["plume_head"]["foundered_m3"] == pytest.approx(foundered_vol, rel=1e-9)
    assert world.continental_material_ledger["juvenile_plateau_m3"] == pytest.approx(juvenile_vol, rel=1e-9)
    assert _buoyant_live(a) == pytest.approx(0.0, abs=1e-9 * front_vol)
    # Survivors hold the pre-accretion Hc minus exactly the foundered share.
    areas = a.node_areas_m2()
    hc_live = float(np.dot(a.collect("crustal_thickness_m"), areas))
    assert hc_live == pytest.approx(hc_before - foundered_vol, rel=1e-9)
    residual = terranes.balance_residual(ledger, terranes.world_live_volumes_m3(world))
    assert residual["plume_head"] == pytest.approx(0.0, abs=1e-9 * front_vol)
    assert ledger["plume_head"]["unattributed_m3"] == 0.0


def test_oceanic_hosted_docked_crust_converts():
    """Buoyant crust accreted onto oceanic-coded receivers converts: the preserved
    share books juvenile continental material (which may sit on oceanic crust
    until a later retyping), the foundered share leaves Hc, tracers clear.
    Reverses the #581 stays-live rule (RFC 0007, #622)."""
    a, world, front_vol, hc_before = _converting_accretion("oceanic")
    ledger = terranes.ensure_ledger(world)
    juvenile_vol = terranes.PLATEAU_PRESERVED_FRACTION * front_vol
    foundered_vol = front_vol - juvenile_vol
    assert ledger["plume_head"]["converted_m3"] == pytest.approx(juvenile_vol, rel=1e-9)
    assert ledger["plume_head"]["foundered_m3"] == pytest.approx(foundered_vol, rel=1e-9)
    assert world.continental_material_ledger["juvenile_plateau_m3"] == pytest.approx(juvenile_vol, rel=1e-9)
    assert _buoyant_live(a) == pytest.approx(0.0, abs=1e-9 * front_vol)
    # Survivors hold the pre-accretion Hc minus exactly the foundered share.
    areas = a.node_areas_m2()
    hc_live = float(np.dot(a.collect("crustal_thickness_m"), areas))
    assert hc_live == pytest.approx(hc_before - foundered_vol, rel=1e-9)
    residual = terranes.balance_residual(ledger, terranes.world_live_volumes_m3(world))
    assert residual["plume_head"] == pytest.approx(0.0, abs=1e-9 * front_vol)
    assert ledger["plume_head"]["unattributed_m3"] == 0.0


def test_patch_emplacement_years_weights_by_area():
    """The draw's emplacement time is volume-weighted: cells with more area count
    more, and uniform areas degenerate to the plain mean (review B2, #581)."""
    plateau = np.array([1_000.0, 1_000.0])
    arc = np.zeros(2)
    moment = np.array([1_000.0 * 10e6, 1_000.0 * 20e6])
    patch = np.array([0, 1])
    assert quad_tectonics._patch_emplacement_years(
        plateau, arc, moment, np.array([1.0, 1.0]), patch
    ) == pytest.approx(15e6, rel=1e-12)
    assert quad_tectonics._patch_emplacement_years(
        plateau, arc, moment, np.array([1.0, 3.0]), patch
    ) == pytest.approx(17.5e6, rel=1e-12)


def test_docking_draw_is_deterministic_across_identical_runs():
    """Two identical retreat setups draw the same outcome (review M1, #581)."""
    def run_once():
        a, world, ctx, _, _ = _buoyant_overlap(20_000.0, 1.0, 50_000_000.0)
        survivors = quad_tectonics._retreat(a, world, ctx, 1.5 * SPACING, 1000)
        return survivors, terranes.ensure_ledger(world)

    survivors_a, ledger_a = run_once()
    survivors_b, ledger_b = run_once()
    np.testing.assert_array_equal(survivors_a, survivors_b)
    assert ledger_a["plume_head"]["docked_m3"] == pytest.approx(ledger_b["plume_head"]["docked_m3"])
    assert ledger_a["plume_head"]["subducted_m3"] == pytest.approx(ledger_b["plume_head"]["subducted_m3"])


def test_rift_stretch_transfers_buoyant_crust_live_without_booking():
    """Rifting moves the stretched tracer share to rifted cells live: no thinned
    booking on the transferred mass, ledger closes (regression for review B1)."""
    keys = _block((10, 20), (20, 21))
    a = _plate(1, keys, "continental")
    world = _world(a)
    world.elapsed_years = 100_000_000.0
    plateau = np.full(len(keys), 3_000.0)
    moment = np.full(len(keys), 3_000.0 * 90_000_000.0)
    a.set_fields_on_plate(plateau_crust_m=plateau, buoyant_crust_time_m_yr=moment)
    ledger = terranes.ensure_ledger(world)
    emplaced = float(np.dot(plateau, a.node_areas_m2()))
    terranes.record(ledger, "plume_head", "emplaced_m3", emplaced)

    inserted = a.insert_cells(pack_cell_keys(np.array([0]), np.array([20]), np.array([20])))
    assert inserted[0]
    new = a._index_of_keys(pack_cell_keys(np.array([0]), np.array([20]), np.array([20])))

    quad_tectonics._open_rift(a, world, 1, new, new, np.array([1.0]))

    assert ledger["plume_head"]["thinned_m3"] == 0.0
    assert ledger["plume_head"]["reset_m3"] == 0.0
    assert _buoyant_live(a) == pytest.approx(emplaced, rel=1e-9)
    residual = terranes.balance_residual(ledger, terranes.world_live_volumes_m3(world))
    assert residual["plume_head"] == pytest.approx(0.0, abs=1e-9 * emplaced)
    _assert_dated(a, 90_000_000.0)


def test_rift_melt_donor_books_reset_only_on_the_retained_share():
    """A donor that melts through transfers its stretched share live and books
    `reset_m3` only on the retained share that vanishes with it (review B1)."""
    keys = _block((10, 20), (20, 21))
    a = _plate(1, keys, "continental")
    thin_hc = np.full(len(keys), 6_000.0)
    a.set_fields_on_plate(crustal_thickness_m=thin_hc, is_volcano=np.ones(len(keys), dtype=bool))
    world = _world(a)
    world.elapsed_years = 100_000_000.0
    plateau = np.full(len(keys), 2_000.0)
    moment = np.full(len(keys), 2_000.0 * 90_000_000.0)
    a.set_fields_on_plate(plateau_crust_m=plateau, buoyant_crust_time_m_yr=moment)
    ledger = terranes.ensure_ledger(world)
    emplaced = float(np.dot(plateau, a.node_areas_m2()))
    terranes.record(ledger, "plume_head", "emplaced_m3", emplaced)

    inserted = a.insert_cells(pack_cell_keys(np.array([0]), np.array([20]), np.array([20])))
    assert inserted[0]
    new = a._index_of_keys(pack_cell_keys(np.array([0]), np.array([20]), np.array([20])))

    quad_tectonics._open_rift(a, world, 1, new, new, np.array([1.0]))

    donor_sources = np.delete(a.collect("volcano_sources"), new)
    assert 72 in donor_sources and set(donor_sources) <= {64, 72}
    assert ledger["plume_head"]["reset_m3"] > 0.0
    assert ledger["plume_head"]["thinned_m3"] == 0.0
    assert _buoyant_live(a) + ledger["plume_head"]["reset_m3"] == pytest.approx(emplaced, rel=1e-9)
    residual = terranes.balance_residual(ledger, terranes.world_live_volumes_m3(world))
    assert residual["plume_head"] == pytest.approx(0.0, abs=1e-9 * emplaced)
    _assert_dated(a, 90_000_000.0)


def test_audit_world_holds_tracers_to_columns_and_books_phase():
    """The phase audit clips oceanic excess and zeroes continental hosts, booking
    each correction to `clipped_m3` under the calling phase (review M3, #581)."""
    ocean = _plate(1, _block((10, 20), (20, 21)), "oceanic")
    ocean_hc = ocean.collect("crustal_thickness_m")
    over = (lithosphere.REFERENCE_HC_OCEANIC_M + 2_000.0) - ocean_hc
    plateau = np.full(ocean.node_count(), 5_000.0)
    moment = plateau * 50_000_000.0
    ocean.set_fields_on_plate(
        crustal_thickness_m=ocean_hc + over, plateau_crust_m=plateau, buoyant_crust_time_m_yr=moment
    )
    continent = _plate(2, _block((30, 32), (20, 21)), "continental")
    stale = np.full(continent.node_count(), 1_000.0)
    continent.set_fields_on_plate(plateau_crust_m=stale, buoyant_crust_time_m_yr=stale * 40_000_000.0)
    world = _world(ocean, continent)

    terranes.audit_world(world, "eroded")

    ledger = terranes.ensure_ledger(world)
    ocean_areas = ocean.node_areas_m2()
    assert ledger["plume_head"]["clipped_m3"] == pytest.approx(
        float(np.dot(np.full(ocean.node_count(), 3_000.0), ocean_areas))
        + float(np.dot(stale, continent.node_areas_m2())),
        rel=1e-9,
    )
    assert ledger["plume_head"]["clipped_by_phase"]["eroded"] == pytest.approx(
        ledger["plume_head"]["clipped_m3"], rel=1e-12
    )
    assert _buoyant_live(ocean) + _buoyant_live(continent) == pytest.approx(
        float(np.dot(np.full(ocean.node_count(), 2_000.0), ocean_areas)), rel=1e-9
    )


def test_nearest_node_over_matches_one_concatenated_index():
    """`_nearest_node_over` across per-plate indexes equals one index over their concatenated
    nodes, exact cross-plate ties included (#1042)."""
    from app.spatial_index import SpatialIndex

    rng = np.random.default_rng(1042)
    clouds = [rng.normal(size=(n, 3)) for n in (40, 1, 75)]
    clouds = [c / np.linalg.norm(c, axis=1)[:, None] for c in clouds]
    clouds[2][5] = clouds[0][7]  # a node two plates share exactly
    queries = rng.normal(size=(200, 3))
    queries = np.vstack([queries / np.linalg.norm(queries, axis=1)[:, None], clouds[0][7]])
    dist, where = quad_tectonics._nearest_node_over([SpatialIndex(c) for c in clouds], queries)
    joined = np.concatenate(clouds)
    want_dist, want_idx = SpatialIndex(joined).query(queries)
    np.testing.assert_array_equal(dist, want_dist)
    np.testing.assert_array_equal(where, joined[want_idx])
    assert dist[-1] == 0.0


def test_rift_vent_sources_distinguish_ignition_from_opening_and_melting():
    from app import rheology

    plate = _plate(1, _block((10, 13), (20, 21)), "continental",
                   crustal_thickness_m=np.array([20_001., 7_000., 4_000.]))
    ctx = _quiet_ctx(3, divergent=np.array([True, False, False]),
                     closing_rate=np.full(3, -0.05 / rheology.SECONDS_PER_YEAR))
    _, columns = _columns_after(plate, ctx)
    np.testing.assert_array_equal(columns["volcano_sources"], [16, 0, 0])

    new = np.array([1, 2])
    quad_tectonics._open_rift(plate, _world(plate), 1, new, new, np.zeros(2))
    np.testing.assert_array_equal(plate.collect("volcano_sources"), [0, 32, 8])
    np.testing.assert_array_equal(plate.collect("is_volcano"), [False, True, True])
