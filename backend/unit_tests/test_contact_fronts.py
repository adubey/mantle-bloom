import math
from types import SimpleNamespace

import numpy as np
import pytest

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
    }[name]
    plate.get_node_kdtree = lambda: __import__("scipy.spatial").spatial.cKDTree(plate._points)
    return plate


def _fake_world():
    return SimpleNamespace(
        elapsed_years=0.0,
        plates=[],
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


def test_narrow_stub_tangent_normal_points_across_boundary():
    # A 1-column stub deeper across the band (lat span > lon span) must still orient its
    # normal from A to B rather than 90 degrees along strike.
    a_pts = _band_points(np.array([-2.0, -2.0, -1.0, -1.0]), np.array([-0.2, 0.2, -0.2, 0.2]))
    b_pts = _band_points(np.array([1.0, 1.0, 2.0, 2.0]), np.array([-0.2, 0.2, -0.2, 0.2]))
    _, normal, _ = contact_fronts.tangent_normal(np.concatenate([a_pts, b_pts]), a_pts, b_pts)
    across = geometry.normalize((b_pts.mean(axis=0) - a_pts.mean(axis=0))[None, :])[0]
    assert float(normal @ across) > 0.9


def test_triple_junction_contested_node_stays_with_same_opponent():
    world = _fake_world()
    spacing = line_spacing_rad(1.0)
    reach = 3.0 * spacing
    lons = np.linspace(-3.0, 3.0, 8)
    # Plate 0 band faces plate 1, plus two contested nodes: one facing plate 1 (gets front),
    # one facing plate 2 (no band front against plate 2 -> stays -1 instead of mixing with plate 1).
    pa_pts = np.concatenate([_band_points(np.zeros(8), lons), _band_points(np.array([1.0, 1.2]), np.array([0.0, 0.1]))])
    pb_pts = _band_points(np.full(8, 0.5), lons)
    pa = _fake_plate(0, pa_pts)
    pb = _fake_plate(1, pb_pts)
    c0 = _contact(pa, 1)
    c0.inputs.dist_to_neighbor[-2:] = math.inf
    c0.inputs.neighbor_plate_id[-1] = 2
    c0.contested[-2:] = True
    step = contact_fronts.update_fronts(world, {0: c0, 1: _contact(pb, 0)}, spacing, reach)
    assert step.node_front_id[0][-2] == world.contact_fronts[0].front_id
    assert step.node_front_id[0][-1] == -1


def test_cold_start_ensure_fronts_is_idempotent():
    from app.world import World

    lons = np.linspace(-4.0, 4.0, 8)
    pa = _fake_plate(0, _band_points(np.zeros(8), lons))
    pb = _fake_plate(1, _band_points(np.full(8, 0.5), lons))
    for p in (pa, pb):
        p.node_count = lambda p=p: len(p._points)
        p.all_points_and_elevation = lambda p=p: (p._points, np.zeros(len(p._points)))
        p.get_neighbours = lambda others, threshold_rad=0.0, p=p: [o for o in others if o.plate_id != p.plate_id]
        p.collect = lambda name, p=p: {
            "crust_type_code": p._codes,
            "mantle_lithosphere_thickness_m": p._hm,
            "crustal_thickness_m": p._hc,
            "node_created_years": p._created,
            "plateau_crust_m": p._plateau,
            "arc_crust_m": p._arc,
            "craton_crust_m": np.zeros(len(p._points)),
        }[name]
    world = World(seed=0, plates=[pa, pb], next_plate_id=2, node_density=0.5)
    assert world.contact_fronts == []
    contact_fronts.ensure_fronts(world)
    assert len(world.contact_fronts) == 1
    assert world.slab_step is None
    fid = world.contact_fronts[0].front_id
    contact_fronts.ensure_fronts(world)
    assert [f.front_id for f in world.contact_fronts] == [fid]


def test_generation_pole_rotation_rotates_front_normals():
    w = generate_world(seed=7, num_plates=4, node_density=0.5, climate_density=0.5, fluid_density=0.5, keep_land_off_poles=True)
    assert len(w.contact_fronts) > 0
    by_id = {p.plate_id: p for p in w.plates}
    for f in w.contact_fronts:
        pa, pb = by_id[f.plate_ids[0]], by_id[f.plate_ids[1]]
        across = geometry.to_world(pb.frame, f.side_b_points).mean(axis=0) - geometry.to_world(pa.frame, f.side_a_points).mean(axis=0)
        assert float(f.normal @ across) > 0.0


def test_real_world_unconditional_passive_slab_recording():
    # Stage 1a records passive slabs unconditionally while Stage 2 force/coupling/flow flags stay False.
    w = generate_world(
        seed=42, num_plates=4, node_density=0.5, climate_density=0.5, fluid_density=0.5,
        slab_memory=False, slab_flow_enabled=False,
    )
    w.simulate_climate_biomes = False
    assert w.slab_memory is False
    assert w.slab_diagnostics is False
    assert w.slab_phase == 1
    assert w.slab_pull_enabled is False
    assert w.slab_couplings_enabled is False
    assert w.slab_flow_enabled is False
    assert len(w.contact_fronts) > 0
    for _ in range(3):
        step_world(w, 1_000_000.0)
        assert slabs.ledger_closes(w.slab_ribbons, w.slab_inventory, w.slab_ledger)
    assert any(f.contact_age_years > 0.0 for f in w.contact_fronts)
    assert w.slab_step is None
    assert w.slab_ledger.routed_subduction_m3 > 0.0
    assert len(w.slab_ribbons) > 0 or len(w.slab_inventory) > 0
    if len(w.slab_ribbons) > 0:
        assert np.all(np.isfinite(w.slab_ribbons.dip_shallow_rad))


def test_attach_fronts_to_inputs_fast_path_and_length_conservation():
    world = _fake_world()
    spacing = line_spacing_rad(1.0)
    reach = 3.0 * spacing
    lons = np.linspace(-4.0, 4.0, 10)
    pa = _fake_plate(0, _band_points(np.zeros(10), lons))
    pb = _fake_plate(1, _band_points(np.full(10, 0.5), lons))
    c0, c1 = _contact(pa, 1), _contact(pb, 0)
    step = contact_fronts.update_fronts(world, {0: c0, 1: c1}, spacing, reach)
    front = world.contact_fronts[0]

    # Fast path reads world.slab_step when keys match; spatial fallback gives identical ids when slab_step is None.
    fast_inputs = c0.inputs
    fast_inputs.own_points = pa._points
    contact_fronts.attach_fronts_to_inputs(world, pa, fast_inputs, reach_rad=reach)
    np.testing.assert_array_equal(fast_inputs.front_id, step.node_front_id[0])

    world.slab_step = None
    spatial_inputs = _contact(pa, 1).inputs
    spatial_inputs.own_points = pa._points
    contact_fronts.attach_fronts_to_inputs(world, pa, spatial_inputs, reach_rad=reach)
    np.testing.assert_array_equal(spatial_inputs.front_id, fast_inputs.front_id)

    m = fast_inputs.front_id == front.front_id
    assert np.all(m)
    np.testing.assert_allclose(np.sum(fast_inputs.front_normal[m] * fast_inputs.own_points[m], axis=1), 0.0, atol=1e-12)
    np.testing.assert_allclose(np.linalg.norm(fast_inputs.front_normal[m], axis=1), 1.0, atol=1e-12)
    assert float(fast_inputs.front_length_m[m].sum()) == pytest.approx(front.length_m)


def test_assign_contested_to_inputs_isolates_opponents_and_conserves_front_length():
    world = _fake_world()
    spacing = line_spacing_rad(1.0)
    reach = 3.0 * spacing
    lons = np.linspace(-3.0, 3.0, 8)
    pa_pts = np.concatenate([_band_points(np.zeros(8), lons), _band_points(np.array([1.0, 1.2]), np.array([0.0, 0.1]))])
    pb_pts = _band_points(np.full(8, 0.5), lons)
    pa, pb = _fake_plate(0, pa_pts), _fake_plate(1, pb_pts)
    c0, c1 = _contact(pa, 1), _contact(pb, 0)
    c0.inputs.dist_to_neighbor[-2:] = math.inf
    c0.inputs.neighbor_plate_id[-1] = 2
    contact_fronts.update_fronts(world, {0: c0, 1: c1}, spacing, reach)
    world.slab_step = None
    inputs = _contact(pa, 1).inputs
    inputs.own_points = pa_pts
    inputs.dist_to_neighbor[-2:] = math.inf
    inputs.neighbor_plate_id[-1] = 2
    contact_fronts.attach_fronts_to_inputs(world, pa, inputs, reach_rad=reach)
    assert inputs.front_id[-2] == -1 and inputs.front_id[-1] == -1

    contested = np.zeros(len(pa_pts), dtype=bool)
    contested[-2:] = True
    contact_fronts.assign_contested_to_inputs(pa, inputs, contested, reach_rad=reach)
    front = world.contact_fronts[0]
    assert inputs.front_id[-2] == front.front_id
    assert inputs.front_id[-1] == -1
    in_band = (inputs.dist_to_neighbor <= reach) & (inputs.neighbor_plate_id >= 0)
    m_band = (inputs.front_id == front.front_id) & in_band
    assert float(inputs.front_length_m[m_band].sum()) == pytest.approx(front.length_m)
    assert math.isnan(float(inputs.front_length_m[-2]))


def test_match_pair_weak_polarized_overlap_keeps_unpolarized_id_and_skips_conflict():
    world = _fake_world()
    spacing = line_spacing_rad(1.0)
    lons = np.linspace(-8.0, 8.0, 20)
    pa = _fake_plate(0, _band_points(np.zeros(20), lons))
    pb = _fake_plate(1, _band_points(np.full(20, 0.5), lons))
    # Stored front X is unpolarized spanning 18/20 nodes; Y and Z are polarized 1-node touches (share ~0.05 < 0.15).
    x_pts = pa._points[:18]
    xb_pts = pb._points[:18]
    y_pts = pa._points[18:19]
    yb_pts = pb._points[18:19]
    z_pts = pa._points[19:20]
    zb_pts = pb._points[19:20]
    pol_y = contact_fronts.CollisionPolarity(0, "consumption", False, None, {"consumption": 1.0}, 100_000.0, 500_000.0)
    pol_z = contact_fronts.CollisionPolarity(1, "slab", False, None, {"slab": 1.0}, 200_000.0, 500_000.0)
    fx = contact_fronts.ContactFront(10, (0, 1), x_pts.copy(), xb_pts.copy(), np.array([0.0, 0.0, 1.0]), 1_000_000.0, polarity=None)
    fy = contact_fronts.ContactFront(11, (0, 1), y_pts.copy(), yb_pts.copy(), np.array([0.0, 0.0, 1.0]), 100_000.0, polarity=pol_y)
    fz = contact_fronts.ContactFront(12, (0, 1), z_pts.copy(), zb_pts.copy(), np.array([0.0, 0.0, 1.0]), 100_000.0, polarity=pol_z)

    chunk = contact_fronts._BuiltChunk(
        pair=(0, 1),
        idx_a=np.arange(20),
        idx_b=np.arange(20),
        pts_a_world=pa._points,
        pts_b_world=pb._points,
        normal=np.array([0.0, 0.0, 1.0]),
        length_m=1_100_000.0,
        boundary_class="convergent",
    )
    world.next_contact_front_id = 20
    active, _ = contact_fronts._match_pair(world, (0, 1), [chunk], [fx, fy, fz], pa, pb, spacing, {}, 1_000_000.0)
    assert len(active) == 1
    assert active[0][1].front_id == 10
    assert active[0][1].polarity is None


def test_conflict_split_assigns_unique_front_ids_and_single_age_increment():
    world = _fake_world()
    spacing = line_spacing_rad(1.0)
    lons = np.linspace(-10.0, 10.0, 21)
    pa = _fake_plate(0, _band_points(np.zeros(21), lons))
    pb = _fake_plate(1, _band_points(np.full(21, 0.5), lons))
    pa.all_points_and_elevation = lambda: (pa._points, np.zeros(len(pa._points)))
    pb.all_points_and_elevation = lambda: (pb._points, np.zeros(len(pb._points)))
    pol_a = contact_fronts.CollisionPolarity(0, "consumption", False, None, {"consumption": 1.0}, 100_000.0, 0.0)
    pol_b = contact_fronts.CollisionPolarity(1, "slab", False, None, {"slab": 1.0}, 200_000.0, 0.0)
    stored = [
        contact_fronts.ContactFront(10, (0, 1), pa._points[:6].copy(), pb._points[:6].copy(), np.array([0.0, 0.0, 1.0]), 600_000.0, polarity=pol_a),
        contact_fronts.ContactFront(11, (0, 1), pa._points[6:15].copy(), pb._points[6:15].copy(), np.array([0.0, 0.0, 1.0]), 900_000.0, polarity=pol_b),
        contact_fronts.ContactFront(12, (0, 1), pa._points[15:].copy(), pb._points[15:].copy(), np.array([0.0, 0.0, 1.0]), 600_000.0, polarity=contact_fronts.clone_polarity(pol_a)),
    ]
    world.contact_fronts = stored
    world.next_contact_front_id = 20
    # Split strip into two abutting chunks (10 nodes + 11 nodes), each straddling stored front 11.
    chunk0 = contact_fronts._BuiltChunk((0, 1), np.arange(10), np.arange(10), pa._points[:10], pb._points[:10], np.array([0.0, 0.0, 1.0]), 900_000.0, "convergent")
    chunk1 = contact_fronts._BuiltChunk((0, 1), np.arange(10, 21), np.arange(10, 21), pa._points[10:], pb._points[10:], np.array([0.0, 0.0, 1.0]), 1_000_000.0, "convergent")
    active, _ = contact_fronts._match_pair(world, (0, 1), [chunk0, chunk1], stored, pa, pb, spacing, {}, 1_000_000.0)
    world.contact_fronts = [f for _, f in active]
    world.slab_step = contact_fronts.SlabStep()
    contact_fronts.commit_deform_pass(world, 1_000_000.0)
    ids = [f.front_id for f in world.contact_fronts]
    assert len(ids) == len(set(ids))
    assert all(f.contact_age_years == 1_000_000.0 for f in world.contact_fronts)


def test_ensure_fronts_preserves_live_slab_step_when_fronts_empty():
    world = _fake_world()
    pa = _fake_plate(0, _band_points(np.zeros(4), np.linspace(-2.0, 2.0, 4)))
    pb = _fake_plate(1, _band_points(np.full(4, 30.0), np.linspace(-2.0, 2.0, 4)))
    world.plates = [pa, pb]
    live_step = contact_fronts.SlabStep(node_front_id={0: np.full(4, -1, dtype=np.int64)}, node_keys={0: pa.cell_keys})
    world.slab_step = live_step
    contact_fronts.ensure_fronts(world)
    assert world.slab_step is live_step


def test_attach_fronts_to_inputs_rematches_stale_cached_opponent_after_retreat():
    world = _fake_world()
    spacing = line_spacing_rad(1.0)
    reach = 3.0 * spacing
    lons = np.linspace(-3.0, 3.0, 6)
    pa = _fake_plate(0, _band_points(np.zeros(6), lons))
    pb = _fake_plate(1, _band_points(np.full(6, 0.5), lons))
    pc = _fake_plate(2, _band_points(np.full(6, -0.5), lons))
    f_ab = contact_fronts.ContactFront(10, (0, 1), pa._points.copy(), pb._points.copy(), np.array([0.0, 1.0, 0.0]), 600_000.0)
    f_ac = contact_fronts.ContactFront(20, (0, 2), pa._points.copy(), pc._points.copy(), np.array([0.0, -1.0, 0.0]), 600_000.0)
    world.contact_fronts = [f_ab, f_ac]
    world.slab_step = contact_fronts.SlabStep(
        node_front_id={0: np.full(6, 10, dtype=np.int64)},
        node_keys={0: pa.cell_keys.copy()},
    )
    inputs = _contact(pa, 1).inputs
    inputs.own_points = pa._points
    inputs.neighbor_plate_id[-2:] = 2
    contact_fronts.attach_fronts_to_inputs(world, pa, inputs, reach_rad=reach)
    assert np.all(inputs.front_id[:-2] == 10)
    assert np.all(inputs.front_id[-2:] == 20)
    assert np.all(inputs.front_neighbor_plate_id == inputs.neighbor_plate_id)


def test_rehome_topology_one_sided_split_picks_adjacent_descendant():
    world = _fake_world()
    world.plates = []
    # Side 0 has zero stored points; parent 0 splits into distant 0 (lon=+80) and adjacent 10 (lon=0).
    p_far = _fake_plate(0, _band_points(np.zeros(5), np.linspace(80.0, 84.0, 5)))
    p_adj = _fake_plate(10, _band_points(np.zeros(5), np.linspace(-2.0, 2.0, 5)))
    pb = _fake_plate(1, _band_points(np.full(5, 0.5), np.linspace(-2.0, 2.0, 5)))
    for p in (p_far, p_adj, pb):
        p.all_points_and_elevation = lambda pts=p._points: (pts, np.zeros(len(pts)))
        p.node_count = lambda pts=p._points: len(pts)
    world.plates = [p_far, p_adj, pb]
    front = contact_fronts.ContactFront(
        front_id=5,
        plate_ids=(0, 1),
        side_a_points=np.zeros((0, 3)),
        side_b_points=pb._points.copy(),
        normal=np.array([0.0, 1.0, 0.0]),
        length_m=500_000.0,
    )
    world.contact_fronts = [front]
    frames_before = {0: np.eye(3), 1: np.eye(3)}
    contact_fronts.rehome_topology(world, frames_before, [(0, 0), (0, 10)])
    assert len(world.contact_fronts) == 1
    assert world.contact_fronts[0].plate_ids == (1, 10)


def test_pre_onset_spatial_bins_preserved_for_losing_side_and_unfronted():
    # Two distant removals on the same losing side (opposite hemispheres) must land in distinct HEALPix bins.
    pts_a = np.array([[1.0, 0.0, 0.0], [0.999, 0.0, 0.0447], [0.0, 1.0, 0.0]])
    pts_b = np.array([[1.0, 0.0, 0.0], [-1.0, 0.0, 0.0]])
    pa = _fake_plate(0, pts_a, crust_type="oceanic")
    pb = _fake_plate(1, pts_b, crust_type="oceanic")
    world = _fake_world()
    world.plates = [pa, pb]
    world.contact_fronts = [
        contact_fronts.ContactFront(
            front_id=10,
            plate_ids=(0, 1),
            side_a_points=pts_a[:2].copy(),
            side_b_points=pts_b.copy(),
            normal=np.array([0.0, 0.0, 1.0]),
            length_m=1_000_000.0,
        )
    ]
    world.slab_step = contact_fronts.SlabStep(
        node_front_id={
            0: np.array([10, 10, -1], dtype=np.int64),
            1: np.array([10, 10], dtype=np.int64),
        },
        node_keys={0: pa.cell_keys.copy(), 1: pb.cell_keys.copy()},
    )
    areas_a = np.array([2.0e10, 2.0e10, 0.5e10])  # Plate 0 wins onset (4e10 vs 2e10); 3rd cell is unfronted.
    areas_b = np.array([1.0e10, 1.0e10])
    contact_fronts.record_subduction(world, pa, np.ones(3, dtype=bool), pts_a, pa._codes, areas_a)
    contact_fronts.record_subduction(world, pb, np.ones(2, dtype=bool), pts_b, pb._codes, areas_b)
    contact_fronts.commit_deform_pass(world, 1_000_000.0)

    assert world.contact_fronts[0].attached_side == 0
    other_mask = world.slab_inventory.origin == slabs.ORIGIN_OTHER_SIDE
    assert int(np.count_nonzero(other_mask)) == 2
    other_pos = world.slab_inventory.position[other_mask]
    assert np.linalg.norm(other_pos[0] - other_pos[1]) > 1.5  # opposite hemispheres, never averaged
    unfronted_mask = world.slab_inventory.origin == slabs.ORIGIN_UNFRONTED
    assert int(np.count_nonzero(unfronted_mask)) == 1
    assert np.all(np.isfinite(world.slab_ribbons.dip_shallow_rad))
    assert slabs.ledger_closes(world.slab_ribbons, world.slab_inventory, world.slab_ledger)


def test_t_dead_clears_all_attached_lineage_and_jam_fields():
    f = contact_fronts.ContactFront(
        front_id=1,
        plate_ids=(0, 1),
        side_a_points=np.zeros((0, 3)),
        side_b_points=np.zeros((0, 3)),
        normal=np.array([0.0, 0.0, 1.0]),
        length_m=1_000_000.0,
        attached_side=0,
        c_a_m=100_000.0,
        onset_a_years=1.0e6,
        last_consumption_a_years=2.0e6,
        initial_slab_a=True,
        consumption_rate_a_m_per_yr=0.05,
        l_bar_solve_a_m=100_000.0,
        jam_clock_years=3.0e6,
        jam_break_age_years=40.0e6,
        last_jam_years=5.0e6,
    )
    contact_fronts._clear_attached_state(f)
    assert f.attached_side == -1
    assert f.c_a_m == 0.0 and f.c_b_m == 0.0
    assert math.isnan(f.onset_a_years) and math.isnan(f.last_consumption_a_years)
    assert f.initial_slab_a is False and f.initial_slab_b is False
    assert f.consumption_rate_a_m_per_yr == 0.0 and f.l_bar_solve_a_m == 0.0
    assert f.jam_clock_years == 0.0
    assert math.isnan(f.jam_break_age_years) and math.isnan(f.last_jam_years)


@pytest.mark.parametrize("dt_yr", [1_000_000.0, 2_000_000.0])
def test_commit_applies_velocity_dependent_shallow_clamp(dt_yr):
    # Codex PR #1273 repro: continental overrider with v_up = -10 cm/yr, k_v = 3.0 -> both dips clamp to 18 deg.
    pts_a = np.array([[1.0, 0.0, 0.0], [0.999, 0.0, 0.0447]])
    pts_b = np.array([[1.0, 0.0, 0.0], [0.999, 0.0, 0.0447]])
    pa = _fake_plate(0, pts_a, crust_type="oceanic")
    # Overriding plate 1 at midpoint ~[1, 0, 0] with upper_normal = [0, 0, 1]:
    # v_world = omega x [1, 0, 0] * R. Setting omega_y = +0.10 / R gives v_z = -0.10 m/yr = -10 cm/yr.
    omega_y = 0.10 / lithosphere.PLANET_RADIUS_M
    pb = _fake_plate(1, pts_b, omega=np.array([0.0, omega_y, 0.0]), crust_type="continental")
    world = _fake_world()
    world.plates = [pa, pb]
    world.slab_dip_kv = 3.0
    world.contact_fronts = [
        contact_fronts.ContactFront(
            front_id=10,
            plate_ids=(0, 1),
            side_a_points=pts_a.copy(),
            side_b_points=pts_b.copy(),
            normal=np.array([0.0, 0.0, 1.0]),
            length_m=1_000_000.0,
        )
    ]
    world.slab_step = contact_fronts.SlabStep(
        node_front_id={0: np.array([10, 10], dtype=np.int64), 1: np.array([10, 10], dtype=np.int64)},
        node_keys={0: pa.cell_keys.copy(), 1: pb.cell_keys.copy()},
    )
    contact_fronts.record_subduction(world, pa, np.ones(2, dtype=bool), pts_a, pa._codes, np.array([1.0e10, 1.0e10]))
    contact_fronts.commit_deform_pass(world, dt_yr)
    assert len(world.slab_ribbons) >= 1
    np.testing.assert_allclose(world.slab_ribbons.dip_shallow_rad, math.radians(18.0), atol=1e-2)


def test_asymmetric_95_5_overlap_remapping_excludes_minor_fragment():
    world = _fake_world()
    pts_a = _band_points(np.zeros(20), np.linspace(-5.0, 5.0, 20))
    pts_b = _band_points(np.full(20, 0.3), np.linspace(-5.0, 5.0, 20))
    pa = _fake_plate(0, pts_a, crust_type="oceanic")
    pb = _fake_plate(1, pts_b, crust_type="oceanic")
    world.plates = [pa, pb]

    # Parent front spans 20 nodes; chunk 0 overlaps 19 nodes (95%), chunk 1 overlaps 1 node (5%).
    ds, dd = slabs.compute_dips_rad(False)
    parent = contact_fronts.ContactFront(
        front_id=10, plate_ids=(0, 1),
        side_a_points=pts_a.copy(), side_b_points=pts_b.copy(),
        normal=np.array([0.0, 0.0, 1.0]), length_m=1_000_000.0,
        attached_side=0, c_a_m=200_000.0, onset_a_years=0.0,
    )
    world.slab_ribbons = slabs.ribbon_add(
        slabs.SlabRibbon(), 10, 0.0, 1.0e6, 2.0e15, 2.0e10, 40.0e6, 2.0e19,
        down_dip_length_m=300_000.0, dip_shallow_rad=ds, dip_deep_rad=dd,
    )
    counts = np.array([[38], [2]], dtype=np.int64)
    # Use parent_total = 40; chunk 1 only has 2/40 = 5% of parent -> ineligible when chunk share < 0.35.
    shares_low = np.array([[0.95], [0.05]])
    dist, dist_w = contact_fronts._distribute_parent_ribbons(
        world, {0}, {0: [0, 1]}, [parent], shares_low, counts, pa, pb, 2.0e6,
    )
    assert len(dist[0]) == 1 and len(dist[1]) == 0
    assert dist_w[0] == [38.0]
    assert math.isclose(float(dist[0][0][1].volume_m3.sum()), 2.0e15)
    assert math.isclose(float(dist[0][0][1].down_dip_length_m[0]), 300_000.0)

    # All-minor shatter (< 0.35 chunk share and < 0.25 parent share) detaches in 3-D.
    world.slab_ribbons = slabs.ribbon_add(
        slabs.SlabRibbon(), 10, 1.0e6, 2.0e6, 1.0e15, 1.0e10, 40.0e6, 1.0e19,
        down_dip_length_m=200_000.0, dip_shallow_rad=ds, dip_deep_rad=dd,
    )
    world.slab_ribbons = slabs.ribbon_add(
        world.slab_ribbons, 10, 0.0, 1.0e6, 1.0e15, 1.0e10, 40.0e6, 1.0e19,
        down_dip_length_m=400_000.0, dip_shallow_rad=ds, dip_deep_rad=dd,
    )
    world.slab_inventory = slabs.SlabInventory()
    shatter, _ = contact_fronts._distribute_parent_ribbons(
        world, {0}, {0: [0, 1, 2, 3, 4]}, [parent],
        np.full((5, 1), 0.1), np.full((5, 1), 2, dtype=np.int64), pa, pb, 2.0e6,
    )
    assert not any(shatter.values())
    assert len(world.slab_ribbons) == 0
    assert len(world.slab_inventory) == 2
    assert np.all(world.slab_inventory.depth_m > 0.0)


def test_resolve_conflict_chunk_overlap_weighted_95_5_and_60_40_down_dip_invariant():
    world = _fake_world()
    pts_a = _band_points(np.zeros(20), np.linspace(-5.0, 5.0, 20))
    pts_b = _band_points(np.full(20, 0.3), np.linspace(-5.0, 5.0, 20))
    pa = _fake_plate(0, pts_a, crust_type="oceanic")
    pb = _fake_plate(1, pts_b, crust_type="oceanic")
    world.plates = [pa, pb]
    ds, dd = slabs.compute_dips_rad(False)
    p0 = contact_fronts.ContactFront(
        front_id=1, plate_ids=(0, 1),
        side_a_points=pts_a[:19].copy(), side_b_points=pts_b[:19].copy(),
        normal=np.array([0.0, 0.0, 1.0]), length_m=950_000.0,
        attached_side=0, c_a_m=100_000.0, onset_a_years=0.0,
        polarity=contact_fronts.CollisionPolarity(0, "consumption", False, None, {}, 0.0, 0.0),
    )
    p1 = contact_fronts.ContactFront(
        front_id=2, plate_ids=(0, 1),
        side_a_points=pts_a[19:].copy(), side_b_points=pts_b[19:].copy(),
        normal=np.array([0.0, 0.0, 1.0]), length_m=50_000.0,
        attached_side=-1,
        polarity=contact_fronts.CollisionPolarity(1, "consumption", False, None, {}, 0.0, 0.0),
    )
    rows0 = slabs.ribbon_add(
        slabs.SlabRibbon(), 1, 0.0, 1.0e6, 2.0e15, 2.0e10, 40.0e6, 2.0e19,
        down_dip_length_m=250_000.0, dip_shallow_rad=ds, dip_deep_rad=dd,
    )
    chunk = contact_fronts._BuiltChunk(
        (0, 1), np.arange(20), np.arange(20), pts_a, pts_b, np.array([0.0, 0.0, 1.0]), 1_000_000.0, "convergent",
    )
    tol = line_spacing_rad(1.0)
    out = contact_fronts._resolve_conflict_chunk(
        world, chunk, [p0, p1], [(p0, rows0), (p1, slabs.SlabRibbon())],
        {0: 0, 1: 1}, set(), 0, [p0, p1], [p0, p1], pa, pb, tol, 2.0e6, None, tol_a=tol, tol_b=tol,
    )
    assert len(out) == 2
    by_lower = {f.polarity.lower_plate_id: f for _, f in out}
    assert by_lower[0].attached_side == 0
    assert by_lower[1].attached_side == -1  # 5% minor overlap gets no attachment or ribbon
    assert math.isclose(slabs.ribbon_volume(world.slab_ribbons, by_lower[0].front_id), 2.0e15)
    assert math.isclose(float(world.slab_ribbons.down_dip_length_m[0]), 250_000.0)


def test_non_commit_transfers_preserve_3d_depths():
    ds, dd = slabs.compute_dips_rad(False)
    pts_a = _band_points(np.zeros(4), np.linspace(-1.0, 1.0, 4))
    pts_b = _band_points(np.full(4, 0.2), np.linspace(-1.0, 1.0, 4))
    pa = _fake_plate(0, pts_a, crust_type="oceanic")
    pb = _fake_plate(1, pts_b, crust_type="oceanic")

    def make_two_row_ribbon(fid: int) -> slabs.SlabRibbon:
        r = slabs.ribbon_add(
            slabs.SlabRibbon(), fid, 1.0e6, 2.0e6, 1.0e15, 1.0e10, 40.0e6, 1.0e19,
            down_dip_length_m=300_000.0, dip_shallow_rad=ds, dip_deep_rad=dd,
        )
        return slabs.ribbon_add(
            r, fid, 0.0, 1.0e6, 1.0e15, 1.0e10, 40.0e6, 1.0e19,
            down_dip_length_m=300_000.0, dip_shallow_rad=ds, dip_deep_rad=dd,
        )

    # 1. Opposite-side merge detaches losing side in 3-D and preserves jam from longer jammed same-side part.
    world = _fake_world()
    world.plates = [pa, pb]
    win_short = contact_fronts.ContactFront(
        1, (0, 1), pts_a, pts_b, np.array([0.0, 0.0, 1.0]), 300_000.0,
        attached_side=0, c_a_m=100_000.0, jam_clock_years=0.0,
    )
    win_jam = contact_fronts.ContactFront(
        2, (0, 1), pts_a, pts_b, np.array([0.0, 0.0, 1.0]), 800_000.0,
        attached_side=0, c_a_m=200_000.0, jam_clock_years=5.0e6, jam_break_age_years=30.0e6, last_jam_years=6.0e6,
    )
    opp = contact_fronts.ContactFront(
        3, (0, 1), pts_a, pts_b, np.array([0.0, 0.0, 1.0]), 400_000.0,
        attached_side=1, c_b_m=100_000.0,
    )
    target = contact_fronts.ContactFront(10, (0, 1), pts_a, pts_b, np.array([0.0, 0.0, 1.0]), 1_000_000.0)
    contact_fronts._merge_contributing_parts(
        world, [(win_short, make_two_row_ribbon(1)), (win_jam, make_two_row_ribbon(2)), (opp, make_two_row_ribbon(3))],
        target, pa, pb, 7.0e6,
    )
    assert target.jam_clock_years == 5.0e6
    assert target.jam_break_age_years == 30.0e6
    assert target.last_jam_years == 6.0e6
    assert len(world.slab_inventory) == 2
    assert np.all(world.slab_inventory.depth_m > 0.0)

    # 2. Missing-plate retirement detaches in 3-D.
    world_miss = _fake_world()
    world_miss.plates = [pa]
    world_miss.contact_fronts = [
        contact_fronts.ContactFront(
            5, (0, 1), pts_a, pts_b, np.array([0.0, 0.0, 1.0]), 500_000.0, attached_side=0,
        )
    ]
    world_miss.slab_ribbons = make_two_row_ribbon(5)
    contact_fronts.update_fronts(world_miss, {0: _contact(pa, 1)}, line_spacing_rad(1.0), 3.0 * line_spacing_rad(1.0))
    assert len(world_miss.slab_inventory) == 2
    assert np.all(world_miss.slab_inventory.depth_m > 0.0)

    # 3. rehome_topology partial fused_weight > 0 preserves both buried depths.
    # Plate 0 splits into 0 (matches first 2 pts) and 1 (merges with side b -> fused_weight > 0).
    world_rh2 = _fake_world()
    p_keep = _fake_plate(0, pts_a[:2], crust_type="oceanic")
    p_fused = _fake_plate(1, np.vstack([pts_a[2:], pts_b]), crust_type="oceanic")
    for p in (p_keep, p_fused):
        p.all_points_and_elevation = lambda pts=p._points: (pts, np.zeros(len(pts)))
        p.node_count = lambda pts=p._points: len(pts)
    world_rh2.plates = [p_keep, p_fused]
    world_rh2.contact_fronts = [
        contact_fronts.ContactFront(
            9, (0, 1), pts_a, pts_b, np.array([0.0, 0.0, 1.0]), 500_000.0, attached_side=0,
        )
    ]
    world_rh2.slab_ribbons = make_two_row_ribbon(9)
    contact_fronts.rehome_topology(world_rh2, {0: np.eye(3), 1: np.eye(3)}, [(0, 0), (0, 1), (1, 1)])
    assert len(world_rh2.slab_inventory) == 2
    assert np.all(world_rh2.slab_inventory.depth_m > 0.0)


@pytest.mark.parametrize("dt_yr", [1_000_000.0, 2_000_000.0])
def test_jam_clock_breakoff_suspend_reset_and_oceanic_guard(dt_yr):
    ds, dd = slabs.compute_dips_rad(False)
    pts = np.array([[1.0, 0.0, 0.0], [0.999, 0.0, 0.0447]])

    def make_world(attached_crust: str, attached_hc: float, over_crust: str, over_hc: float, age_yr: float, *, with_ribbon: bool = True):
        pa = _fake_plate(0, pts, crust_type=attached_crust)
        pa._hc[:] = attached_hc
        pb = _fake_plate(1, pts, crust_type=over_crust)
        pb._hc[:] = over_hc
        w = _fake_world()
        w.plates = [pa, pb]
        w.contact_fronts = [
            contact_fronts.ContactFront(
                10, (0, 1), pts.copy(), pts.copy(), np.array([0.0, 0.0, 1.0]), 1_000_000.0,
                attached_side=0, c_a_m=100_000.0, onset_a_years=0.0, last_consumption_a_years=0.0,
            )
        ]
        if with_ribbon:
            w.slab_ribbons = slabs.ribbon_add(
                slabs.SlabRibbon(), 10, 0.0, 1.0e6, 2.0e15, 2.0e10, age_yr, 2.0e19,
                down_dip_length_m=300_000.0, dip_shallow_rad=ds, dip_deep_rad=dd,
            )
        return w, pa, pb

    def step_commit(w, pa, pb):
        w.slab_step = contact_fronts.SlabStep(
            node_front_id={0: np.array([10, 10], dtype=np.int64), 1: np.array([10, 10], dtype=np.int64)},
            node_keys={0: pa.cell_keys.copy(), 1: pb.cell_keys.copy()},
        )
        contact_fronts.commit_deform_pass(w, dt_yr)
        w.elapsed_years += dt_yr

    # 1. Undated ribbon on continental attached plate breaks at T_break(NaN) = 15 Myr (rounded up to dt_yr).
    w_jam, pa, pb = make_world("continental", 50_000.0, "oceanic", 7_000.0, math.nan)
    target_steps = math.ceil(15.0e6 / dt_yr)
    for k in range(target_steps):
        step_commit(w_jam, pa, pb)
        if k < target_steps - 1:
            assert w_jam.contact_fronts[0].attached_side == 0  # active jam suspends T_dead (10 Myr)
    assert w_jam.contact_fronts[0].attached_side == -1
    assert len(w_jam.slab_ribbons) == 0
    assert len(w_jam.slab_inventory) == 1
    assert float(w_jam.slab_inventory.depth_m[0]) > 0.0

    # 2. Jam pause & reset after T_dead (10 Myr unjammed resets jam_clock_years to 0 and clears attachment under Option B).
    w_reset, pa, pb = make_world("continental", 50_000.0, "oceanic", 7_000.0, 20.0e6)
    step_commit(w_reset, pa, pb)
    assert w_reset.contact_fronts[0].jam_clock_years == dt_yr
    pa._hc[:] = 7_000.0  # unjam
    pa._codes[:] = CRUST_TYPE_OCEANIC
    for _ in range(int(10.0e6 / dt_yr)):
        step_commit(w_reset, pa, pb)
    assert w_reset.contact_fronts[0].jam_clock_years == 0.0
    assert math.isnan(w_reset.contact_fronts[0].jam_break_age_years)
    assert w_reset.contact_fronts[0].attached_side == -1

    # 3. Oceanic attached side facing thick continental overriding plate must NOT falsely jam.
    w_oc, pa, pb = make_world("oceanic", 7_000.0, "continental", 60_000.0, 40.0e6)
    step_commit(w_oc, pa, pb)
    assert w_oc.contact_fronts[0].jam_clock_years == 0.0

    # 4. Empty ribbon never detaches under jam, but DOES trench-die after T_dead silence.
    w_emp, pa, pb = make_world("continental", 50_000.0, "oceanic", 7_000.0, 40.0e6, with_ribbon=False)
    step_commit(w_emp, pa, pb)
    assert w_emp.contact_fronts[0].attached_side == 0
    assert w_emp.contact_fronts[0].jam_clock_years == 0.0
    pa._hc[:] = 7_000.0
    pa._codes[:] = CRUST_TYPE_OCEANIC
    for _ in range(int(10.0e6 / dt_yr)):
        step_commit(w_emp, pa, pb)
    assert w_emp.contact_fronts[0].attached_side == -1


def test_review_fixes_contributing_weight_id_keeper_and_conflict_zero_vote():
    ds, dd = slabs.compute_dips_rad(False)
    pts_a = _band_points(np.zeros(20), np.linspace(-5.0, 5.0, 20))
    pts_b = _band_points(np.full(20, 0.3), np.linspace(-5.0, 5.0, 20))
    pa = _fake_plate(0, pts_a, crust_type="oceanic")
    pb = _fake_plate(1, pts_b, crust_type="oceanic")

    # 1. Minor long parent (length 1,250 km, weight 6) vs dominant short parent (length 400 km, weight 14):
    # winner must follow contributing weight (side 1), detaching side 0's share in 3-D.
    world = _fake_world()
    world.plates = [pa, pb]
    long_minor = contact_fronts.ContactFront(
        1, (0, 1), pts_a[:3], pts_b[:3], np.array([0.0, 0.0, 1.0]), 1_250_000.0,
        attached_side=0, c_a_m=500_000.0, jam_clock_years=5.0e6, jam_break_age_years=30.0e6, last_jam_years=5.0e6,
    )
    short_dom = contact_fronts.ContactFront(
        2, (0, 1), pts_a[3:10], pts_b[3:10], np.array([0.0, 0.0, 1.0]), 400_000.0,
        attached_side=1, c_b_m=200_000.0,
    )
    rows_minor = slabs.ribbon_add(
        slabs.SlabRibbon(), 1, 0.0, 1.0e6, 1.0e15, 1.0e10, 40.0e6, 1.0e19,
        down_dip_length_m=300_000.0, dip_shallow_rad=ds, dip_deep_rad=dd,
    )
    rows_dom = slabs.ribbon_add(
        slabs.SlabRibbon(), 2, 0.0, 1.0e6, 2.0e15, 2.0e10, 40.0e6, 2.0e19,
        down_dip_length_m=300_000.0, dip_shallow_rad=ds, dip_deep_rad=dd,
    )
    target = contact_fronts.ContactFront(10, (0, 1), pts_a[:10], pts_b[:10], np.array([0.0, 0.0, 1.0]), 500_000.0)
    contact_fronts._merge_contributing_parts(
        world, [(long_minor, rows_minor), (short_dom, rows_dom)], target, pa, pb, 6.0e6, part_weights=[6.0, 14.0]
    )
    assert target.attached_side == 1
    assert target.jam_clock_years == 0.0
    assert math.isclose(slabs.ribbon_volume(world.slab_ribbons, 10), 2.0e15)
    assert len(world.slab_inventory) == 1 and float(world.slab_inventory.depth_m[0]) > 0.0

    # 2. No-attached-parts branch clears stale lineage and jam state on reused ID keeper.
    stale = contact_fronts.ContactFront(
        9, (0, 1), pts_a[:4], pts_b[:4], np.array([0.0, 0.0, 1.0]), 200_000.0,
        attached_side=0, c_a_m=100_000.0, onset_a_years=1.0e6, last_consumption_a_years=2.0e6,
        initial_slab_a=True, jam_clock_years=4.0e6, jam_break_age_years=35.0e6, last_jam_years=4.0e6,
    )
    unatt = contact_fronts.ContactFront(3, (0, 1), pts_a[:4], pts_b[:4], np.array([0.0, 0.0, 1.0]), 200_000.0)
    contact_fronts._merge_contributing_parts(world, [(unatt, slabs.SlabRibbon())], stale, pa, pb, 5.0e6)
    assert stale.attached_side == -1
    assert stale.initial_slab_a is False
    assert stale.jam_clock_years == 0.0 and math.isnan(stale.jam_break_age_years) and math.isnan(stale.last_jam_years)

    # 3. Conflict split with tol=0 (ov_total == 0) detaches attached parent in 3-D instead of spreading.
    world_z = _fake_world()
    world_z.plates = [pa, pb]
    p0 = contact_fronts.ContactFront(
        1, (0, 1), pts_a[:10].copy(), pts_b[:10].copy(), np.array([0.0, 0.0, 1.0]), 500_000.0,
        attached_side=0, c_a_m=100_000.0, onset_a_years=0.0,
        polarity=contact_fronts.CollisionPolarity(0, "consumption", False, None, {}, 0.0, 0.0),
    )
    p1 = contact_fronts.ContactFront(
        2, (0, 1), pts_a[10:].copy(), pts_b[10:].copy(), np.array([0.0, 0.0, 1.0]), 500_000.0,
        attached_side=-1,
        polarity=contact_fronts.CollisionPolarity(1, "consumption", False, None, {}, 0.0, 0.0),
    )
    chunk = contact_fronts._BuiltChunk(
        (0, 1), np.arange(20), np.arange(20), pts_a, pts_b, np.array([0.0, 0.0, 1.0]), 1_000_000.0, "convergent",
    )
    out = contact_fronts._resolve_conflict_chunk(
        world_z, chunk, [p0, p1], [(p0, rows_minor), (p1, slabs.SlabRibbon())],
        {0: 0, 1: 1}, set(), 0, [p0, p1], [p0, p1], pa, pb, line_spacing_rad(1.0), 2.0e6, None,
        tol_a=0.0, tol_b=0.0,
    )
    assert all(f.attached_side == -1 for _, f in out)
    assert len(world_z.slab_ribbons) == 0
    assert len(world_z.slab_inventory) == 1 and float(world_z.slab_inventory.depth_m[0]) > 0.0

    # 4. id_keeper prefers larger matched overlap count (90/100) over higher chunk fraction (10/10).
    world_id = _fake_world()
    world_id.plates = [pa, pb]
    c_small_pts_a = _band_points(np.zeros(2), np.linspace(-5.0, -4.5, 2))
    c_small_pts_b = _band_points(np.full(2, 0.3), np.linspace(-5.0, -4.5, 2))
    c_big_pts_a = _band_points(np.zeros(10), np.linspace(0.0, 4.5, 10))
    c_big_pts_b = _band_points(np.full(10, 0.3), np.linspace(0.0, 4.5, 10))
    far_a = _band_points(np.zeros(2), np.linspace(20.0, 20.5, 2))
    far_b = _band_points(np.full(2, 0.3), np.linspace(20.0, 20.5, 2))
    pa_id = _fake_plate(0, np.vstack([c_small_pts_a, c_big_pts_a, far_a]), crust_type="oceanic")
    pb_id = _fake_plate(1, np.vstack([c_small_pts_b, c_big_pts_b, far_b]), crust_type="oceanic")
    stored_parent = contact_fronts.ContactFront(
        77, (0, 1), np.vstack([c_small_pts_a, c_big_pts_a]), np.vstack([c_small_pts_b, c_big_pts_b]),
        np.array([0.0, 0.0, 1.0]), 800_000.0, attached_side=0, c_a_m=100_000.0, onset_a_years=0.0,
    )
    chunk_small = contact_fronts._BuiltChunk(
        (0, 1), np.arange(2), np.arange(2), c_small_pts_a, c_small_pts_b,
        np.array([0.0, 0.0, 1.0]), 100_000.0, "convergent",
    )
    chunk_big = contact_fronts._BuiltChunk(
        (0, 1), np.arange(2, 14), np.arange(2, 14), np.vstack([c_big_pts_a, far_a]), np.vstack([c_big_pts_b, far_b]),
        np.array([0.0, 0.0, 1.0]), 600_000.0, "convergent",
    )
    active, _ = contact_fronts._match_pair(
        world_id, (0, 1), [chunk_small, chunk_big], [stored_parent], pa_id, pb_id,
        line_spacing_rad(1.0), {}, 2.0e6,
    )
    by_len = sorted(active, key=lambda pair: pair[0].length_m)
    assert by_len[1][1].front_id == 77  # larger matched overlap keeps parent ID


def test_same_side_merge_retains_latest_consumption_timestamp():
    ds, dd = slabs.compute_dips_rad(False)
    pts = np.array([[1.0, 0.0, 0.0], [0.999, 0.0, 0.0447]])
    pa = _fake_plate(0, pts, crust_type="oceanic")
    pb = _fake_plate(1, pts, crust_type="oceanic")
    world = _fake_world()
    world.plates = [pa, pb]
    world.elapsed_years = 9.0e6
    old_win = contact_fronts.ContactFront(
        1, (0, 1), pts.copy(), pts.copy(), np.array([0.0, 0.0, 1.0]), 600_000.0,
        attached_side=0, c_a_m=100_000.0, onset_a_years=0.0, last_consumption_a_years=0.0,
    )
    fresh_minor = contact_fronts.ContactFront(
        2, (0, 1), pts.copy(), pts.copy(), np.array([0.0, 0.0, 1.0]), 400_000.0,
        attached_side=0, c_a_m=100_000.0, onset_a_years=8.0e6, last_consumption_a_years=9.0e6,
    )
    r1 = slabs.ribbon_add(
        slabs.SlabRibbon(), 1, 0.0, 1.0e6, 1.0e15, 1.0e10, 40.0e6, 1.0e19,
        down_dip_length_m=200_000.0, dip_shallow_rad=ds, dip_deep_rad=dd,
    )
    r2 = slabs.ribbon_add(
        slabs.SlabRibbon(), 2, 8.0e6, 9.0e6, 1.0e15, 1.0e10, 40.0e6, 1.0e19,
        down_dip_length_m=200_000.0, dip_shallow_rad=ds, dip_deep_rad=dd,
    )
    target = contact_fronts.ContactFront(10, (0, 1), pts.copy(), pts.copy(), np.array([0.0, 0.0, 1.0]), 1_000_000.0)
    contact_fronts._merge_contributing_parts(
        world, [(old_win, r1), (fresh_minor, r2)], target, pa, pb, 9.0e6, part_weights=[6.0, 4.0]
    )
    assert target.last_consumption_a_years == 9.0e6
    world.contact_fronts = [target]
    world.slab_step = contact_fronts.SlabStep(
        node_front_id={0: np.array([10, 10], dtype=np.int64), 1: np.array([10, 10], dtype=np.int64)},
        node_keys={0: pa.cell_keys.copy(), 1: pb.cell_keys.copy()},
    )
    contact_fronts.commit_deform_pass(world, 1.0e6)
    assert target.attached_side == 0
    assert math.isclose(slabs.ribbon_volume(world.slab_ribbons, 10), 2.0e15)


@pytest.mark.parametrize("dt_yr", [1_000_000.0, 2_000_000.0])
def test_onset_jam_independent_of_unrelated_front(dt_yr):
    pts = np.array([[1.0, 0.0, 0.0], [0.999, 0.0, 0.0447]])

    # Oceanic ribbon entry on front 10 while attached side has >50% jammed continental band nodes.
    def run_mixed(with_other_attached: bool):
        pa = _fake_plate(0, pts, crust_type="continental")
        pa._hc[:] = 50_000.0
        pb = _fake_plate(1, pts, crust_type="oceanic")
        pc = _fake_plate(2, pts, crust_type="oceanic")
        w = _fake_world()
        w.plates = [pa, pb, pc]
        f_new = contact_fronts.ContactFront(
            10, (0, 1), pts.copy(), pts.copy(), np.array([0.0, 0.0, 1.0]), 1_000_000.0,
        )
        w.contact_fronts = [f_new]
        if with_other_attached:
            w.contact_fronts.append(
                contact_fronts.ContactFront(
                    20, (0, 2), pts.copy(), pts.copy(), np.array([0.0, 0.0, 1.0]), 1_000_000.0,
                    attached_side=0, c_a_m=100_000.0, onset_a_years=0.0, last_consumption_a_years=0.0,
                )
            )
        w.slab_step = contact_fronts.SlabStep(
            node_front_id={
                0: np.array([10, 10], dtype=np.int64),
                1: np.array([10, 10], dtype=np.int64),
                2: np.array([20, 20], dtype=np.int64),
            },
            node_keys={0: pa.cell_keys.copy(), 1: pb.cell_keys.copy(), 2: pc.cell_keys.copy()},
        )
        oc_codes = np.full(2, CRUST_TYPE_OCEANIC, dtype=np.int8)
        contact_fronts.record_subduction(w, pa, np.ones(2, dtype=bool), pts, oc_codes, np.array([1.0e10, 1.0e10]))
        contact_fronts.commit_deform_pass(w, dt_yr)
        return f_new.jam_clock_years, f_new.jam_break_age_years

    assert run_mixed(False) == run_mixed(True)
    assert run_mixed(False)[0] == dt_yr


@pytest.mark.parametrize("dt_yr", [1_000_000.0, 2_000_000.0])
def test_commit_deform_pass_sinks_existing_and_coalesces_new_parcels(dt_yr):
    pts = np.array([[1.0, 0.0, 0.0], [0.999, 0.0, 0.0447]])
    pa = _fake_plate(0, pts, crust_type="oceanic")
    pb = _fake_plate(1, pts, crust_type="oceanic")
    w = _fake_world()
    w.debug_diagnostics = True
    w.plates = [pa, pb]
    w.contact_fronts = [
        contact_fronts.ContactFront(
            10, (0, 1), pts.copy(), pts.copy(), np.array([0.0, 0.0, 1.0]), 1_000_000.0,
            attached_side=0, c_a_m=100_000.0, onset_a_years=0.0, last_consumption_a_years=0.0,
        )
    ]
    w.slab_inventory = slabs.inventory_add(
        slabs.SlabInventory(), pts[0], 3.0e15, 3.0e19, 40.0e6, 0.0, slabs.ORIGIN_DETACHED, 99, depth_m=200_000.0,
    )
    w.slab_ledger.opening_balance_m3 = 3.0e15
    w.slab_step = contact_fronts.SlabStep(
        node_front_id={0: np.array([10, -1], dtype=np.int64), 1: np.array([10, 10], dtype=np.int64)},
        node_keys={0: pa.cell_keys.copy(), 1: pb.cell_keys.copy()},
    )
    # Book one unfronted cell (pa[0]) and one other-side cell (pb[0]) in the same HEALPix pixel at t1.
    w.slab_step = contact_fronts.SlabStep(
        node_front_id={0: np.array([-1, 10], dtype=np.int64), 1: np.array([10, 10], dtype=np.int64)},
        node_keys={0: pa.cell_keys.copy(), 1: pb.cell_keys.copy()},
    )
    contact_fronts.record_subduction(w, pa, np.array([True, False]), pts, pa._codes, np.array([1.0e10, 0.0]))
    contact_fronts.record_subduction(w, pb, np.array([True, False]), pts, pb._codes, np.array([1.0e10, 0.0]))
    contact_fronts.commit_deform_pass(w, dt_yr)

    assert slabs.ledger_closes(w.slab_ribbons, w.slab_inventory, w.slab_ledger)
    assert len(w.slab_inventory) == 2  # historical parcel (sunk by dt) + coalesced t1 surface parcel
    depths = sorted(w.slab_inventory.depth_m.tolist())
    assert math.isclose(depths[0], 0.0, abs_tol=1e-12)
    assert math.isclose(depths[1], 200_000.0 + slabs.V_UM_M_YR * dt_yr, rel_tol=1e-12)
