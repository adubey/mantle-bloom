import math
from types import SimpleNamespace

import numpy as np

from app import contact_fronts, geometry, lithosphere, slabs
from app.elevation_lines import CRUST_TYPE_CONTINENTAL, CRUST_TYPE_OCEANIC, line_spacing_rad
from app.world import generate_world, step_world


def _band_points(lat_deg: np.ndarray, lon_deg: np.ndarray) -> np.ndarray:
    return geometry.latlon_to_xyz(np.radians(lat_deg), np.radians(lon_deg))


def _fake_plate(plate_id: int, points: np.ndarray, omega=None, crust_type="oceanic"):
    n = len(points)
    codes = np.full(n, CRUST_TYPE_CONTINENTAL if crust_type == "continental" else CRUST_TYPE_OCEANIC, dtype=np.int8)
    plate = SimpleNamespace(
        plate_id=plate_id,
        frame=np.eye(3),
        omega=np.zeros(3) if omega is None else np.asarray(omega, dtype=float),
        crust_type=crust_type,
        cell_keys=np.arange(n, dtype=np.int64),
        _points=points,
        _codes=codes,
        _hm=np.full(n, 80_000.0),
        _hc=np.full(n, 7_000.0),
        _created=np.full(n, -1.0),
        _plateau=np.zeros(n),
        _arc=np.zeros(n),
    )
    plate.collect = lambda name: {
        "crust_type_code": plate._codes,
        "mantle_lithosphere_thickness_m": plate._hm,
        "crustal_thickness_m": plate._hc,
        "node_created_years": plate._created,
        "plateau_crust_m": plate._plateau,
        "arc_crust_m": plate._arc,
        "buoyant_crust_time_m_yr": np.zeros(n),
        "craton_crust_m": np.zeros(n),
    }[name]
    plate.all_points_and_elevation = lambda: (plate._points, np.zeros(n))
    plate.set_omega = lambda w: setattr(plate, "omega", np.asarray(w, dtype=float))
    plate.get_node_kdtree = lambda: __import__("scipy.spatial").spatial.cKDTree(plate._points)
    return plate


def _fake_world():
    return SimpleNamespace(
        elapsed_years=0.0,
        contact_fronts=[],
        slab_ribbons=slabs.SlabRibbon(),
        slab_inventory=slabs.SlabInventory(),
        slab_ledger=slabs.SlabLedger(),
        next_contact_front_id=0,
        node_density=1.0,
        age_force_column=False,
        slab_step=None,
    )


def _contact(plate, other_id: int, dist: float = 0.01):
    n = len(plate._points)
    return SimpleNamespace(
        plate=plate,
        points=plate._points,
        contested=np.zeros(n, dtype=bool),
        inputs=SimpleNamespace(
            neighbor_plate_id=np.full(n, other_id, dtype=np.int64),
            dist_to_neighbor=np.full(n, dist, dtype=float),
        ),
    )


def test_bucket_splits_connected_components_and_omits_low_aspect():
    spacing = line_spacing_rad(1.0)
    reach = 3.0 * spacing
    # Two parallel walls 6 spacings apart (wider than LINK_SPACINGS * spacing) inside one 1,250 km latitudinal bucket.
    lons = np.linspace(-4.0, 4.0, 8)
    pa = _fake_plate(0, np.concatenate([_band_points(np.full(8, 0.0), lons), _band_points(np.full(8, 7.0), lons)]))
    pb = _fake_plate(1, np.concatenate([_band_points(np.full(8, 0.5), lons), _band_points(np.full(8, 7.5), lons)]))
    contacts = {0: _contact(pa, 1), 1: _contact(pb, 0)}
    chunks = contact_fronts.build_chunks(contacts, spacing, reach)[(0, 1)]
    assert len(chunks) == 2

    # Isotropic blob (aspect < 1.2) is omitted.
    blob_lat, blob_lon = np.meshgrid([-0.5, 0.5], [-0.5, 0.5])
    pa_blob = _fake_plate(0, _band_points(blob_lat.ravel(), blob_lon.ravel()))
    pb_blob = _fake_plate(1, _band_points(blob_lat.ravel() + 0.1, blob_lon.ravel() + 0.1))
    assert (0, 1) not in contact_fronts.build_chunks({0: _contact(pa_blob, 1), 1: _contact(pb_blob, 0)}, spacing, reach)


def test_split_copies_c_and_divides_ribbon_by_along_strike_share():
    world = _fake_world()
    spacing = line_spacing_rad(1.0)
    reach = 3.0 * spacing
    lons = np.linspace(-10.0, 10.0, 20)
    pa = _fake_plate(0, _band_points(np.zeros(20), lons))
    pb = _fake_plate(1, _band_points(np.full(20, 0.5), lons))
    contact_fronts.update_fronts(world, {0: _contact(pa, 1), 1: _contact(pb, 0)}, spacing, reach)
    assert len(world.contact_fronts) == 2  # ~2,200 km -> 2 chunks

    # Give front 0 an attached slab with C=120 km and 2e15 m^3 of ribbon.
    f0 = world.contact_fronts[0]
    f0.attached_side = 0
    f0.c_a_m = 120_000.0
    f0.onset_a_years = 1.0e6
    world.slab_ribbons = slabs.ribbon_add(world.slab_ribbons, f0.front_id, 0.0, 1.0e6, 2.0e15, 1.0e10, 20e6, 4.0e19)
    world.slab_ledger.opening_balance_m3 = 2.0e15

    # Replace front 0's region with two separated sub-chunks (> 2.81 deg gap) both overlapping f0's points.
    lons_split_1 = np.linspace(-10.0, -6.0, 6)
    lons_split_2 = np.linspace(-2.0, -0.5, 5)
    pa2 = _fake_plate(0, _band_points(np.zeros(11), np.concatenate([lons_split_1, lons_split_2])))
    pb2 = _fake_plate(1, _band_points(np.full(11, 0.5), np.concatenate([lons_split_1, lons_split_2])))
    world.elapsed_years = 1.0e6
    contact_fronts.update_fronts(world, {0: _contact(pa2, 1), 1: _contact(pb2, 0)}, spacing, reach)

    active = [f for f in world.contact_fronts if math.isnan(f.inactive_since_years)]
    assert len(active) == 2
    assert {f.attached_side for f in active} == {0}
    assert all(math.isclose(f.c_a_m, 120_000.0) for f in active)
    assert all(math.isclose(f.onset_a_years, 1.0e6) for f in active)
    # Ribbon volume is divided, never copied.
    assert math.isclose(slabs.ribbon_volume(world.slab_ribbons), 2.0e15, rel_tol=1e-12)
    assert slabs.ledger_closes(world.slab_ribbons, world.slab_inventory, world.slab_ledger)


def test_merge_same_and_opposite_polarity_detaches_loser_ribbon():
    world = _fake_world()
    spacing = line_spacing_rad(1.0)
    reach = 3.0 * spacing

    # Two stored fronts merging into one chunk: front 10 (longer, attached to 0) and front 11 (shorter, attached to 1).
    lons1 = np.linspace(-5.0, 1.0, 10)
    lons2 = np.linspace(1.5, 4.5, 6)
    f_long = contact_fronts.ContactFront(
        front_id=10,
        plate_ids=(0, 1),
        side_a_points=_band_points(np.zeros(10), lons1),
        side_b_points=_band_points(np.full(10, 0.5), lons1),
        normal=np.array([0.0, 0.0, 1.0]),
        length_m=700_000.0,
        attached_side=0,
        c_a_m=200_000.0,
        onset_a_years=2.0e6,
        initial_slab_a=True,
    )
    f_opp = contact_fronts.ContactFront(
        front_id=11,
        plate_ids=(0, 1),
        side_a_points=_band_points(np.zeros(6), lons2),
        side_b_points=_band_points(np.full(6, 0.5), lons2),
        normal=np.array([0.0, 0.0, 1.0]),
        length_m=300_000.0,
        attached_side=1,
        c_b_m=150_000.0,
        onset_b_years=1.0e6,
    )
    world.contact_fronts = [f_long, f_opp]
    world.next_contact_front_id = 12
    world.slab_ribbons = slabs.ribbon_add(world.slab_ribbons, 10, 0.0, 1.0e6, 3.0e15, 1.0e10, 30e6, 5.0e19)
    world.slab_ribbons = slabs.ribbon_add(world.slab_ribbons, 11, 0.0, 1.0e6, 1.0e15, 0.5e10, 15e6, 2.0e19)
    world.slab_ledger.opening_balance_m3 = 4.0e15

    lons_merged = np.linspace(-5.0, 4.5, 16)
    pa = _fake_plate(0, _band_points(np.zeros(16), lons_merged))
    pb = _fake_plate(1, _band_points(np.full(16, 0.5), lons_merged))
    world.elapsed_years = 5.0e6
    contact_fronts.update_fronts(world, {0: _contact(pa, 1), 1: _contact(pb, 0)}, spacing, reach)

    assert len(world.contact_fronts) == 1
    merged = world.contact_fronts[0]
    assert merged.front_id == 10
    assert merged.attached_side == 0
    assert math.isclose(merged.c_a_m, 200_000.0)
    assert merged.c_b_m == 0.0
    assert merged.initial_slab_a is True
    assert math.isclose(slabs.ribbon_volume(world.slab_ribbons, 10), 3.0e15)
    assert math.isclose(slabs.inventory_volume(world.slab_inventory), 1.0e15)
    assert slabs.ledger_closes(world.slab_ribbons, world.slab_inventory, world.slab_ledger)


def test_short_gap_below_t_dead_rematches_and_expired_detaches():
    world = _fake_world()
    spacing = line_spacing_rad(1.0)
    reach = 3.0 * spacing
    lons = np.linspace(-3.0, 3.0, 8)
    pa = _fake_plate(0, _band_points(np.zeros(8), lons))
    pb = _fake_plate(1, _band_points(np.full(8, 0.5), lons))
    contact_fronts.update_fronts(world, {0: _contact(pa, 1), 1: _contact(pb, 0)}, spacing, reach)
    fid = world.contact_fronts[0].front_id
    world.contact_fronts[0].attached_side = 0
    world.contact_fronts[0].c_a_m = 50_000.0
    world.slab_ribbons = slabs.ribbon_add(world.slab_ribbons, fid, 0.0, 1.0e6, 1.2e15, 0.5e10, 10e6, 2.0e19)
    world.slab_ledger.opening_balance_m3 = 1.2e15

    # Unmatched for 5 Myr (< T_dead = 10 Myr)
    world.elapsed_years = 5.0e6
    contact_fronts.update_fronts(world, {0: _contact(pa, 1, dist=1.0), 1: _contact(pb, 0, dist=1.0)}, spacing, reach)
    assert len(world.contact_fronts) == 1
    assert world.contact_fronts[0].inactive_since_years == 5.0e6
    assert math.isclose(slabs.ribbon_volume(world.slab_ribbons, fid), 1.2e15)

    # Re-matched at 9 Myr (< 5 + 10 Myr): keeps front_id and ribbon
    world.elapsed_years = 9.0e6
    contact_fronts.update_fronts(world, {0: _contact(pa, 1), 1: _contact(pb, 0)}, spacing, reach)
    assert len(world.contact_fronts) == 1
    assert world.contact_fronts[0].front_id == fid
    assert math.isnan(world.contact_fronts[0].inactive_since_years)
    assert math.isclose(world.contact_fronts[0].c_a_m, 50_000.0)

    # Unmatched again at 10 Myr, then past T_dead at 20 Myr -> expires and detaches
    world.elapsed_years = 10.0e6
    contact_fronts.update_fronts(world, {0: _contact(pa, 1, dist=1.0), 1: _contact(pb, 0, dist=1.0)}, spacing, reach)
    world.elapsed_years = 20.0e6
    contact_fronts.update_fronts(world, {0: _contact(pa, 1, dist=1.0), 1: _contact(pb, 0, dist=1.0)}, spacing, reach)
    assert len(world.contact_fronts) == 0
    assert slabs.ribbon_volume(world.slab_ribbons) == 0.0
    assert math.isclose(slabs.inventory_volume(world.slab_inventory), 1.2e15)


def test_fast_retreating_trench_at_2_myr_and_bucket_shift():
    world = _fake_world()
    spacing = line_spacing_rad(1.0)
    reach = 3.0 * spacing
    lons = np.linspace(-12.0, 12.0, 24)
    pa = _fake_plate(0, _band_points(np.zeros(24), lons))
    pb = _fake_plate(1, _band_points(np.full(24, 0.5), lons))
    contact_fronts.update_fronts(world, {0: _contact(pa, 1), 1: _contact(pb, 0)}, spacing, reach)
    orig_ids = [f.front_id for f in world.contact_fronts]
    assert len(orig_ids) >= 2

    # Retreat trench by ~200 km (1.8 deg) in 2 Myr AND shift endpoints by 1.5 deg along strike.
    pa2 = _fake_plate(0, _band_points(np.full(24, 1.8), lons + 1.5))
    pb2 = _fake_plate(1, _band_points(np.full(24, 2.3), lons + 1.5))
    world.elapsed_years = 2.0e6
    retreat_rad = 210_000.0 / lithosphere.PLANET_RADIUS_M
    contact_fronts.update_fronts(
        world, {0: _contact(pa2, 1), 1: _contact(pb2, 0)}, spacing, reach, retreat_distances={0: retreat_rad, 1: retreat_rad}
    )
    new_ids = [f.front_id for f in world.contact_fronts]
    assert set(orig_ids).issubset(set(new_ids))


def test_contested_node_joins_nearest_band_node_front():
    world = _fake_world()
    spacing = line_spacing_rad(1.0)
    reach = 3.0 * spacing
    lons = np.linspace(-3.0, 3.0, 8)
    pa_pts = np.concatenate([_band_points(np.zeros(8), lons), _band_points(np.array([1.0]), np.array([0.0]))])
    pb_pts = _band_points(np.full(8, 0.5), lons)
    pa = _fake_plate(0, pa_pts)
    pb = _fake_plate(1, pb_pts)
    c0 = _contact(pa, 1)
    c0.inputs.dist_to_neighbor[-1] = math.inf
    c0.contested[-1] = True
    step = contact_fronts.update_fronts(world, {0: c0, 1: _contact(pb, 0)}, spacing, reach)
    assert step.node_front_id[0][-1] == world.contact_fronts[0].front_id


def test_topology_split_and_merge_rehoming():
    world = _fake_world()
    spacing = line_spacing_rad(1.0)
    reach = 3.0 * spacing
    lons = np.linspace(-4.0, 4.0, 10)
    pa = _fake_plate(0, _band_points(np.zeros(10), lons))
    pb = _fake_plate(1, _band_points(np.full(10, 0.5), lons))
    contact_fronts.update_fronts(world, {0: _contact(pa, 1), 1: _contact(pb, 0)}, spacing, reach)
    f = world.contact_fronts[0]
    f.attached_side = 0
    world.slab_ribbons = slabs.ribbon_add(world.slab_ribbons, f.front_id, 0.0, 1.0e6, 2.0e15, 1.0e10, 20e6, 4.0e19)
    world.slab_ledger.opening_balance_m3 = 2.0e15

    # Plate 0 splits into 2 and 3 holding 6 and 4 nodes respectively.
    p2 = _fake_plate(2, _band_points(np.zeros(6), lons[:6]))
    p3 = _fake_plate(3, _band_points(np.zeros(4), lons[6:]))
    world.plates = [pb, p2, p3]
    frames_before = {0: np.eye(3), 1: np.eye(3)}
    contact_fronts.rehome_topology(world, frames_before, [(0, 2), (0, 3)])
    assert len(world.contact_fronts) == 2
    assert math.isclose(slabs.ribbon_volume(world.slab_ribbons), 2.0e15, rel_tol=1e-12)

    # Now plates 1 and 2 merge into 1 -> front (1, 2) becomes interior and detaches.
    p1_merged = _fake_plate(1, np.concatenate([pb._points, p2._points]))
    world.plates = [p1_merged, p3]
    frames_before2 = {1: np.eye(3), 2: np.eye(3), 3: np.eye(3)}
    contact_fronts.rehome_topology(world, frames_before2, [(2, 1)])
    assert len(world.contact_fronts) == 1
    assert world.contact_fronts[0].plate_ids == (1, 3)
    assert slabs.ledger_closes(world.slab_ribbons, world.slab_inventory, world.slab_ledger)


def test_real_world_diagnostics_and_flag_off_noop():
    # Flag off: zero fronts, zero ribbons, zero inventory
    w_off = generate_world(seed=42, num_plates=4, node_density=0.5, climate_density=0.5, fluid_density=0.5)
    assert w_off.slab_memory is False
    assert w_off.slab_diagnostics is False
    step_world(w_off, 1_000_000.0)
    assert w_off.contact_fronts == []
    assert len(w_off.slab_ribbons) == 0
    assert len(w_off.slab_inventory) == 0

    # Diagnostic mode on: builds fronts, attributes subduction, closes ledger to 1e-9
    w_diag = generate_world(seed=42, num_plates=4, node_density=0.5, climate_density=0.5, fluid_density=0.5)
    w_diag.slab_diagnostics = True
    w_diag.simulate_climate_biomes = False
    for _ in range(3):
        step_world(w_diag, 1_000_000.0)
        assert slabs.ledger_closes(w_diag.slab_ribbons, w_diag.slab_inventory, w_diag.slab_ledger)
    assert len(w_diag.contact_fronts) > 0


def test_g2_reciprocal_ocean_ocean_keeps_one_owner_in_both_deform_orders():
    from app import torque

    spacing = line_spacing_rad(1.0)
    reach = 3.0 * spacing
    lons = np.linspace(-3.0, 3.0, 8)

    def run_order(order_plates: tuple[int, int]):
        world = _fake_world()
        world.slab_memory = True
        world.slab_arm = "A2"
        world.elapsed_years = 50_000_000.0
        pa = _fake_plate(0, _band_points(np.zeros(8), lons))
        pb = _fake_plate(1, _band_points(np.full(8, 0.5), lons))
        # Equal consumed area (2 cells each), pb is older (created at 0 vs pa created at 30 Myr)
        pa._created = np.full(8, 30_000_000.0)
        pb._created = np.full(8, 0.0)
        world.plates = [pa, pb]
        contact_fronts.update_fronts(world, {0: _contact(pa, 1), 1: _contact(pb, 0)}, spacing, reach)
        areas = np.full(8, lithosphere.node_area_m2(spacing))
        mask = np.zeros(8, dtype=bool)
        mask[:2] = True
        plates_map = {0: pa, 1: pb}
        for pid in order_plates:
            p = plates_map[pid]
            contact_fronts.record_subduction(world, p, mask, p._points, p._codes, areas)
        contact_fronts.commit_deform_pass(world, 1_000_000.0)
        return world, pa, pb

    w01, pa01, pb01 = run_order((0, 1))
    w10, pa10, pb10 = run_order((1, 0))
    for w, pa, pb in ((w01, pa01, pb01), (w10, pa10, pb10)):
        assert len(w.contact_fronts) == 1
        f = w.contact_fronts[0]
        assert f.attached_side == 1  # older floor wins tie in both deform orders
        assert f.c_b_m > 0.0 and f.c_a_m == 0.0
        assert len(w.slab_ribbons) == 1 and w.slab_ribbons.load_n[0] > 0.0
        assert len(w.slab_inventory) == 1 and w.slab_inventory.origin[0] == slabs.ORIGIN_OTHER_SIDE
        assert slabs.ledger_closes(w.slab_ribbons, w.slab_inventory, w.slab_ledger)
        # Only plate 1 pulls
        in0 = torque.gather_boundary_force_inputs(pa, [pb], spacing, reach)
        in1 = torque.gather_boundary_force_inputs(pb, [pa], spacing, reach)
        assert not np.any(torque.subducting_boundary_mask(pa, in0, reach, world=w))
        assert np.any(torque.subducting_boundary_mask(pb, in1, reach, world=w))


def test_g2_flip_after_t_dead_detaches_then_reattaches_other_side():
    from app import torque

    world = _fake_world()
    world.slab_memory = True
    world.slab_arm = "A2"
    spacing = line_spacing_rad(1.0)
    reach = 3.0 * spacing
    lons = np.linspace(-3.0, 3.0, 8)
    pa = _fake_plate(0, _band_points(np.zeros(8), lons))
    pb = _fake_plate(1, _band_points(np.full(8, 0.5), lons))
    world.plates = [pa, pb]
    areas = np.full(8, lithosphere.node_area_m2(spacing))
    mask = np.zeros(8, dtype=bool)
    mask[:2] = True

    # Step 1: plate 0 consumes -> attached_side = 0
    contact_fronts.update_fronts(world, {0: _contact(pa, 1), 1: _contact(pb, 0)}, spacing, reach)
    contact_fronts.record_subduction(world, pa, mask, pa._points, pa._codes, areas)
    contact_fronts.commit_deform_pass(world, 1_000_000.0)
    assert world.contact_fronts[0].attached_side == 0

    # Step 2 (at 5 Myr < T_dead): plate 1 consumes while plate 0 is silent -> goes to inventory, does NOT pull
    world.elapsed_years = 5_000_000.0
    contact_fronts.update_fronts(world, {0: _contact(pa, 1), 1: _contact(pb, 0)}, spacing, reach)
    contact_fronts.record_subduction(world, pb, mask, pb._points, pb._codes, areas)
    contact_fronts.commit_deform_pass(world, 1_000_000.0)
    assert world.contact_fronts[0].attached_side == 0
    assert len(world.slab_inventory) == 1
    in1 = torque.gather_boundary_force_inputs(pb, [pa], spacing, reach)
    assert not np.any(torque.subducting_boundary_mask(pb, in1, reach, world=world))

    # Step 3 (at 11 Myr >= 1 Myr + T_dead): plate 0 silent past T_dead -> detaches old ribbon and resets
    world.elapsed_years = 11_000_000.0
    contact_fronts.update_fronts(world, {0: _contact(pa, 1), 1: _contact(pb, 0)}, spacing, reach)
    contact_fronts.commit_deform_pass(world, 1_000_000.0)
    assert world.contact_fronts[0].attached_side == -1
    assert world.contact_fronts[0].c_a_m == 0.0
    assert slabs.ribbon_volume(world.slab_ribbons) == 0.0

    # Step 4: plate 1 consumes -> new attachment on 1 starting from C=0 and empty ribbon
    world.elapsed_years = 12_000_000.0
    contact_fronts.update_fronts(world, {0: _contact(pa, 1), 1: _contact(pb, 0)}, spacing, reach)
    contact_fronts.record_subduction(world, pb, mask, pb._points, pb._codes, areas)
    contact_fronts.commit_deform_pass(world, 1_000_000.0)
    assert world.contact_fronts[0].attached_side == 1
    assert world.contact_fronts[0].c_b_m > 0.0
    assert len(world.slab_ribbons) == 1 and world.slab_ribbons.window[0] == 12
    assert slabs.ledger_closes(world.slab_ribbons, world.slab_inventory, world.slab_ledger)


def test_g2_underthrust_then_released_and_capped_retreat():
    from app import torque

    world = _fake_world()
    world.slab_memory = True
    world.slab_arm = "A2"
    spacing = line_spacing_rad(1.0)
    reach = 3.0 * spacing
    lons = np.linspace(-3.0, 3.0, 8)
    pa = _fake_plate(0, _band_points(np.zeros(8), lons))
    pb = _fake_plate(1, _band_points(np.full(8, 0.5), lons))
    world.plates = [pa, pb]
    areas = np.full(8, lithosphere.node_area_m2(spacing))

    # Capped retreat removes 2 cells (area = 2 * cell_area) over 1 Myr
    contact_fronts.update_fronts(world, {0: _contact(pa, 1), 1: _contact(pb, 0)}, spacing, reach)
    f = world.contact_fronts[0]
    mask = np.zeros(8, dtype=bool)
    mask[:2] = True
    contact_fronts.record_subduction(world, pa, mask, pa._points, pa._codes, areas)
    contact_fronts.commit_deform_pass(world, 1_000_000.0)
    expected_dc = float(areas[:2].sum()) / f.length_m
    assert math.isclose(f.c_a_m, expected_dc, rel_tol=1e-12)
    assert math.isclose(f.consumption_rate_a_m_per_yr, expected_dc / 1_000_000.0, rel_tol=1e-12)

    # Released (zero velocity): keeps pulling with C > 0
    pa.set_omega(np.zeros(3))
    pb.set_omega(np.zeros(3))
    in0 = torque.gather_boundary_force_inputs(pa, [pb], spacing, reach)
    assert np.any(torque.subducting_boundary_mask(pa, in0, reach, world=world))


def test_a1m_records_consumption_and_expiry_per_side_independently():
    from app import mantle, torque

    world = _fake_world()
    world.slab_memory = True
    world.slab_arm = "A1m"
    world.elapsed_years = 50_000_000.0
    world.age_force_column = False
    world.rift_line_params = {}
    spacing = line_spacing_rad(1.0)
    reach = 3.0 * spacing
    lons = np.linspace(-3.0, 3.0, 8)
    pa = _fake_plate(0, _band_points(np.zeros(8), lons))
    pb = _fake_plate(1, _band_points(np.full(8, 0.5), lons))
    # Younger side pa (10 Myr) consumes MORE (3 cells) than older side pb (50 Myr, 1 cell).
    pa._created = np.full(8, 40_000_000.0)
    pb._created = np.full(8, 0.0)
    fast = mantle.cm_per_yr_to_rad_per_yr(3.0)
    pa.set_omega(np.array([0.0, -fast, 0.0]))
    pb.set_omega(np.array([0.0, fast, 0.0]))
    world.plates = [pa, pb]
    areas = np.full(8, lithosphere.node_area_m2(spacing))

    contact_fronts.update_fronts(world, {0: _contact(pa, 1), 1: _contact(pb, 0)}, spacing, reach)
    mask_a = np.zeros(8, dtype=bool)
    mask_a[:3] = True
    mask_b = np.zeros(8, dtype=bool)
    mask_b[:1] = True
    contact_fronts.record_subduction(world, pa, mask_a, pa._points, pa._codes, areas)
    contact_fronts.record_subduction(world, pb, mask_b, pb._points, pb._codes, areas)
    contact_fronts.commit_deform_pass(world, 1_000_000.0)

    f = world.contact_fronts[0]
    assert f.attached_side == -1
    assert f.c_a_m > f.c_b_m > 0.0
    assert slabs.ledger_closes(world.slab_ribbons, world.slab_inventory, world.slab_ledger)

    # Under A1m, only older floor (pb) pulls; younger floor (pa) does not pull despite larger consumption.
    for p, nbr in ((pa, pb), (pb, pa)):
        p.node_count = lambda p=p: len(p._points)
        p.accounting_areas_m2 = lambda _s, p=p: np.full(len(p._points), lithosphere.node_area_m2(spacing))
        p.get_node_kdtree = lambda p=p: __import__("scipy.spatial").spatial.cKDTree(p._points)
        p.get_neighbours = lambda _others, threshold_rad=0.0, nbr=nbr: [nbr]
    in0 = torque.gather_boundary_force_inputs(pa, [pb], spacing, reach)
    in1 = torque.gather_boundary_force_inputs(pb, [pa], spacing, reach)
    world.ridge_push_form = "water_load"
    world.slab_drag_form = "isotropic"
    world.subduction_test = "gate"
    world.slab_pull_fraction = 1.0
    world.subduction_gate_cm_per_yr = 1.0
    forms = torque.force_forms(world)
    torque.apply_force_forms(world, pa, [pb], in0, forms)
    torque.apply_force_forms(world, pb, [pa], in1, forms)
    torque.apply_slab_memory(world, pa, in0, reach)
    torque.apply_slab_memory(world, pb, in1, reach)
    assert not np.any(torque.subducting_boundary_mask(pa, in0, reach, world=world))
    assert np.any(torque.subducting_boundary_mask(pb, in1, reach, world=world))

    # Younger side silent past T_dead expires independently while older side stays active.
    world.elapsed_years = 61_000_000.0
    contact_fronts.update_fronts(world, {0: _contact(pa, 1), 1: _contact(pb, 0)}, spacing, reach)
    contact_fronts.record_subduction(world, pb, mask_b, pb._points, pb._codes, areas)
    contact_fronts.commit_deform_pass(world, 1_000_000.0)
    assert f.c_a_m == 0.0 and f.c_b_m > 0.0
    assert slabs.ribbon_volume(world.slab_ribbons) > 0.0
    assert slabs.ledger_closes(world.slab_ribbons, world.slab_inventory, world.slab_ledger)

    # Once older side also expires past T_dead, ribbons detach and ledger closes.
    world.elapsed_years = 72_000_000.0
    contact_fronts.update_fronts(world, {0: _contact(pa, 1), 1: _contact(pb, 0)}, spacing, reach)
    contact_fronts.commit_deform_pass(world, 1_000_000.0)
    assert f.c_a_m == 0.0 and f.c_b_m == 0.0
    assert slabs.ribbon_volume(world.slab_ribbons) == 0.0
    assert slabs.ledger_closes(world.slab_ribbons, world.slab_inventory, world.slab_ledger)




def test_sticky_initial_slab_survives_merge_and_t_dead():
    # MVP repair (#1180): with slab_sticky_initial_slabs on, a seeded front merged
    # into a longer non-seeded front keeps its lineage, and a seeded attached side
    # silent for >= T_dead does not detach. With the knob off, both losses occur.
    spacing = line_spacing_rad(1.0)
    reach = 3.0 * spacing

    def build(sticky: bool):
        world = _fake_world()
        world.slab_sticky_initial_slabs = sticky
        lons1 = np.linspace(-5.0, 1.0, 10)
        lons2 = np.linspace(1.5, 4.5, 6)
        world.contact_fronts = [
            contact_fronts.ContactFront(
                front_id=10, plate_ids=(0, 1),
                side_a_points=_band_points(np.zeros(10), lons1),
                side_b_points=_band_points(np.full(10, 0.5), lons1),
                normal=np.array([0.0, 0.0, 1.0]), length_m=700_000.0,
                attached_side=0, c_a_m=200_000.0, onset_a_years=2.0e6,
            ),
            contact_fronts.ContactFront(
                front_id=11, plate_ids=(0, 1),
                side_a_points=_band_points(np.zeros(6), lons2),
                side_b_points=_band_points(np.full(6, 0.5), lons2),
                normal=np.array([0.0, 0.0, 1.0]), length_m=300_000.0,
                attached_side=0, c_a_m=250_000.0, onset_a_years=0.0,
                initial_slab_a=True, last_consumption_a_years=0.0,
            ),
        ]
        world.next_contact_front_id = 12
        lons_merged = np.linspace(-5.0, 4.5, 16)
        pa = _fake_plate(0, _band_points(np.zeros(16), lons_merged))
        pb = _fake_plate(1, _band_points(np.full(16, 0.5), lons_merged))
        world.elapsed_years = 5.0e6
        contact_fronts.update_fronts(world, {0: _contact(pa, 1), 1: _contact(pb, 0)}, spacing, reach)
        return world

    merged_on = build(True).contact_fronts[0]
    assert merged_on.initial_slab_a is True
    merged_off = build(False).contact_fronts[0]
    assert merged_off.initial_slab_a is False

    # T_dead: seeded front silent since t=0, commit at 20 Myr.
    for sticky, expect_attached in ((True, 0), (False, -1)):
        world = _fake_world()
        world.slab_sticky_initial_slabs = sticky
        world.elapsed_years = 20.0e6
        world.plates = []
        front = contact_fronts.ContactFront(
            front_id=0, plate_ids=(0, 1),
            side_a_points=_band_points(np.zeros(4), np.linspace(-2.0, 2.0, 4)),
            side_b_points=_band_points(np.full(4, 0.5), np.linspace(-2.0, 2.0, 4)),
            normal=np.array([0.0, 0.0, 1.0]), length_m=500_000.0,
            attached_side=0, c_a_m=250_000.0, onset_a_years=0.0,
            initial_slab_a=True, last_consumption_a_years=0.0,
        )
        world.contact_fronts = [front]
        world.slab_step = contact_fronts.SlabStep()
        contact_fronts.commit_deform_pass(world, 1.0e6)
        assert front.attached_side == expect_attached


def test_buoyancy_onset_blocks_equal_age_ocean_ocean_attachment():
    # MVP repair (#1180): with slab_buoyancy_onset on, two oceanic sides of
    # near-equal floor age both consuming do not attach (no slab pull is
    # earned), while a clear age contrast still attaches to the older side.
    # With the knob off, the older side attaches in both cases.
    spacing = line_spacing_rad(1.0)
    reach = 3.0 * spacing
    lons = np.linspace(-3.0, 3.0, 8)

    def run(created_a: float, created_b: float, gate: bool):
        world = _fake_world()
        world.slab_memory = True
        world.slab_arm = "A2"
        world.slab_buoyancy_onset = gate
        world.elapsed_years = 50_000_000.0
        pa = _fake_plate(0, _band_points(np.zeros(8), lons))
        pb = _fake_plate(1, _band_points(np.full(8, 0.5), lons))
        pa._created = np.full(8, created_a)
        pb._created = np.full(8, created_b)
        world.plates = [pa, pb]
        contact_fronts.update_fronts(world, {0: _contact(pa, 1), 1: _contact(pb, 0)}, spacing, reach)
        areas = np.full(8, lithosphere.node_area_m2(spacing))
        mask = np.zeros(8, dtype=bool)
        mask[:2] = True
        contact_fronts.record_subduction(world, pa, mask, pa._points, pa._codes, areas)
        contact_fronts.record_subduction(world, pb, mask, pb._points, pb._codes, areas)
        contact_fronts.commit_deform_pass(world, 1_000_000.0)
        return world

    # Near-equal ages (20 vs 22 Myr): gate blocks onset, both sides book to inventory.
    blocked = run(30_000_000.0, 28_000_000.0, True)
    front = blocked.contact_fronts[0]
    assert front.attached_side == -1 and front.c_a_m == 0.0 and front.c_b_m == 0.0
    assert len(blocked.slab_ribbons) == 0 and len(blocked.slab_inventory) == 2
    assert slabs.ledger_closes(blocked.slab_ribbons, blocked.slab_inventory, blocked.slab_ledger)
    # Same ages with the knob off: the older side (plate 1) attaches as before.
    assert run(30_000_000.0, 28_000_000.0, False).contact_fronts[0].attached_side == 1
    # Clear contrast (20 vs 50 Myr): gate still attaches to the older side.
    assert run(30_000_000.0, 0.0, True).contact_fronts[0].attached_side == 1
