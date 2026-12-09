import math
from types import SimpleNamespace

import numpy as np

from scipy.spatial import cKDTree

from app import contact_fronts, geometry, mantle, slab_seeding, slabs, torque
from app.elevation_lines import CRUST_TYPE_CONTINENTAL, CRUST_TYPE_OCEANIC, line_spacing_rad
from app.world import generate_world


def _band_points(lat_deg: np.ndarray, lon_deg: np.ndarray) -> np.ndarray:
    return geometry.latlon_to_xyz(np.radians(lat_deg), np.radians(lon_deg))


def _fake_plate(
    plate_id: int,
    points: np.ndarray,
    *,
    crust_type: str = "oceanic",
    hm_m: float = 80_000.0,
    hc_m: float = 7_000.0,
    created_yr: float = -50e6,
):
    n = len(points)
    codes = np.full(n, CRUST_TYPE_CONTINENTAL if crust_type == "continental" else CRUST_TYPE_OCEANIC, dtype=np.int8)
    spacing = line_spacing_rad(1.0)
    plate = SimpleNamespace(
        plate_id=plate_id,
        frame=np.eye(3),
        omega=np.zeros(3),
        crust_type=crust_type,
        geometry_revision=0,
        cell_keys=np.arange(n, dtype=np.int64),
        _points=points,
        _codes=codes,
        _hm=np.full(n, hm_m),
        _hc=np.full(n, hc_m),
        _created=np.full(n, created_yr),
        _plateau=np.zeros(n),
        _arc=np.zeros(n),
        _area=np.full(n, (spacing * 6_371_000.0) ** 2),
    )
    plate.node_count = lambda: len(plate._points)
    plate.accounting_areas_m2 = lambda _s: plate._area
    plate.get_node_kdtree = lambda: cKDTree(plate._points)
    plate.get_neighbours = lambda others, threshold_rad=0.0: [o for o in others if o.plate_id != plate.plate_id]
    plate.contains_batch = lambda pts: np.zeros(len(pts), dtype=bool)
    plate.all_points_and_elevation = lambda: (plate._points, np.zeros(len(plate._points)))
    plate.collect = lambda name: {
        "crust_type_code": plate._codes,
        "mantle_lithosphere_thickness_m": plate._hm,
        "crustal_thickness_m": plate._hc,
        "node_created_years": plate._created,
        "plateau_crust_m": plate._plateau,
        "arc_crust_m": plate._arc,
    }.get(name, np.zeros(n))
    return plate


def _fake_world(plates: list) -> SimpleNamespace:
    return SimpleNamespace(
        seed=42,
        plates=plates,
        elapsed_years=0.0,
        node_density=1.0,
        age_force_column=False,
        rift_line_params={},
        contact_fronts=[],
        slab_ribbons=slabs.SlabRibbon(),
        slab_inventory=slabs.SlabInventory(),
        slab_ledger=slabs.SlabLedger(),
        warmup_centres=[],
        next_contact_front_id=0,
        boundary_search_cache=None,
        slab_step=None,
        warmup_k=mantle.WARMUP_K_DEFAULT,
        warmup_falloff_rad=mantle.WARMUP_FALLOFF_RAD,
        slab_l_sink_m=torque.SUBDUCTION_LSINK_M,
    )


def test_seed_initial_slabs_reaches_f_seed_within_one_front_and_closes_ledger():
    world = generate_world(seed=101, node_density=0.5)
    slab_seeding.seed_initial_slabs(world, f_seed=0.20)

    assert world.slab_step is None
    assert len(world.contact_fronts) > 0
    seeded = [f for f in world.contact_fronts if f.attached_side >= 0]
    assert len(seeded) > 0
    total_len = sum(f.length_m for f in world.contact_fronts)
    seeded_len = sum(f.length_m for f in seeded)
    max_front_len = max(f.length_m for f in world.contact_fronts)

    assert seeded_len >= 0.20 * total_len
    assert seeded_len <= 0.20 * total_len + max_front_len + 1e-6
    for f in seeded:
        assert math.isclose(f.side_c(f.attached_side), torque.SUBDUCTION_LSINK_M)
        if f.attached_side == f.plate_ids[0]:
            assert f.initial_slab_a and not f.initial_slab_b
        else:
            assert f.initial_slab_b and not f.initial_slab_a
    assert len(world.warmup_centres) == len(seeded)
    assert slabs.ledger_closes(world.slab_ribbons, world.slab_inventory, world.slab_ledger)
    assert world.slab_ledger.opening_balance_m3 > 0.0


def test_seed_all_candidates_seeds_every_candidate_mature():
    # RFC 0023 Phase 1 rung 2 for initial slabs (#1180): no f_seed target.
    w_rung1 = generate_world(seed=101, node_density=0.5)
    slab_seeding.seed_initial_slabs(w_rung1, f_seed=0.20)
    w_rung2 = generate_world(seed=101, node_density=0.5)
    slab_seeding.seed_initial_slabs(w_rung2, seed_all_candidates=True)

    def seeded_len(w):
        return sum(f.length_m for f in w.contact_fronts if f.attached_side >= 0)

    assert seeded_len(w_rung2) > seeded_len(w_rung1)
    for f in w_rung2.contact_fronts:
        if f.attached_side >= 0:
            assert math.isclose(f.side_c(f.attached_side), torque.SUBDUCTION_LSINK_M)
            assert f.initial_slab_a or f.initial_slab_b
    assert slabs.ledger_closes(w_rung2.slab_ribbons, w_rung2.slab_inventory, w_rung2.slab_ledger)


def test_trench_system_cut_is_contiguous_along_trace():
    # Build one long 4-chunk trench (~45 deg along the equator) between oceanic plate 0 and continental plate 1.
    lons = np.linspace(-22.0, 22.0, 44)
    p0 = _fake_plate(0, _band_points(np.zeros(44), lons), crust_type="oceanic", created_yr=-80e6)
    p1 = _fake_plate(1, _band_points(np.full(44, 0.5), lons), crust_type="continental", created_yr=-500e6)
    world = _fake_world([p0, p1])

    # Run with monkeypatched solve_plates_quasistatic so omegas are 0 (stationary / non-diverging).
    orig_solve = torque.solve_plates_quasistatic
    torque.solve_plates_quasistatic = lambda _w: {0: np.zeros(3), 1: np.zeros(3)}
    try:
        slab_seeding.seed_initial_slabs(world, f_seed=0.45)
    finally:
        torque.solve_plates_quasistatic = orig_solve

    assert len(world.contact_fronts) >= 3
    seeded_flags = [f.attached_side >= 0 for f in sorted(world.contact_fronts, key=lambda f: f.front_id)]
    # Contiguous run from one end: transitions between True and False happen at most once.
    transitions = sum(a != b for a, b in zip(seeded_flags, seeded_flags[1:]))
    assert any(seeded_flags)
    assert not all(seeded_flags)
    assert transitions <= 1


def test_backfill_depth_split_above_660_to_ribbon_older_to_inventory_and_past_cmb_excluded():
    p0 = _fake_plate(0, _band_points(np.zeros(12), np.linspace(-5, 5, 12)), crust_type="oceanic", created_yr=-80e6)
    p1 = _fake_plate(1, _band_points(np.full(12, 0.5), np.linspace(-5, 5, 12)), crust_type="continental", created_yr=-500e6)
    world = _fake_world([p0, p1])
    front = contact_fronts.ContactFront(
        front_id=0,
        plate_ids=(0, 1),
        side_a_points=p0._points,
        side_b_points=p1._points,
        normal=np.array([0.0, 0.0, 1.0]),
        length_m=1_000_000.0,
    )
    cand = slab_seeding._Candidate(
        front=front,
        downgoing_id=0,
        overriding_id=1,
        overriding_is_continental=True,
        closing_m_per_s=0.0,
        rank_age_yr=80e6,
        midpoint=np.array([1.0, 0.0, 0.0]),
        upper_normal=np.array([0.0, 0.0, 1.0]),
        side=slab_seeding._SideOceanicStats(True, 1e12, 80e6, 80_000.0, 80_000.0, 80e6, 0.0, 0.0, False),
    )

    # 200 Myr exceeds the ~174 Myr assimilation horizon: slices <660 km enter ribbon, 660..2890 km enter inventory, >2890 km excluded.
    ribbon_rows: list[slabs.SlabRibbon] = []
    inv_rows: dict[str, list] = {f: [] for f in slabs._INVENTORY_FIELDS}
    opened = slab_seeding._backfill_front(world, cand, 200e6, torque.SUBDUCTION_LSINK_M, ribbon_rows, inv_rows)

    rib = slabs._concat(ribbon_rows)
    assert 15 <= len(rib) <= 25  # ~19.8 Myr to reach 660 km under continental overriding dips (27.5/48 deg)
    assert len(inv_rows["depth_m"]) > 100
    assert len(rib) + len(inv_rows["depth_m"]) < 200  # oldest slices past 2,890 km are assimilated / excluded
    assert all(660_000.0 <= d < 2_890_000.0 for d in inv_rows["depth_m"])
    assert all(o == slabs.ORIGIN_INITIAL for o in inv_rows["origin"])
    assert math.isclose(opened, float(rib.volume_m3.sum()) + float(sum(inv_rows["volume_m3"])), rel_tol=1e-12)


def test_seed_initial_slabs_is_deterministic_and_premade_skips_warmup():
    w1 = generate_world(seed=77, node_density=0.5)
    w2 = generate_world(seed=77, node_density=0.5)
    slab_seeding.seed_initial_slabs(w1, f_seed=0.20)
    slab_seeding.seed_initial_slabs(w2, f_seed=0.20)

    assert [f.attached_side for f in w1.contact_fronts] == [f.attached_side for f in w2.contact_fronts]
    assert np.array_equal(w1.slab_ribbons.volume_m3, w2.slab_ribbons.volume_m3)
    assert np.array_equal(w1.slab_inventory.depth_m, w2.slab_inventory.depth_m)
    assert w1.slab_ledger.opening_balance_m3 == w2.slab_ledger.opening_balance_m3
    assert len(w1.warmup_centres) == len(w2.warmup_centres)
    for c1, c2 in zip(w1.warmup_centres, w2.warmup_centres):
        assert np.allclose(c1.position, c2.position)
        assert c1.strength == c2.strength

    # Premade/painted path: deterministic, seeds fronts, skips warmup_centres.
    wp1 = generate_world(seed=77, node_density=0.5)
    wp2 = generate_world(seed=77, node_density=0.5)
    slab_seeding.seed_initial_slabs(wp1, f_seed=0.20, is_premade_or_painted=True)
    slab_seeding.seed_initial_slabs(wp2, f_seed=0.20, is_premade_or_painted=True)
    assert wp1.warmup_centres == []
    assert [f.attached_side for f in wp1.contact_fronts] == [f.attached_side for f in wp2.contact_fronts]
    assert wp1.slab_ledger.opening_balance_m3 == wp2.slab_ledger.opening_balance_m3

    # Random world with use_warmup=False also skips warmup_centres.
    w_nowarm = generate_world(seed=77, node_density=0.5)
    slab_seeding.seed_initial_slabs(w_nowarm, f_seed=0.20, use_warmup=False)
    assert w_nowarm.warmup_centres == []


def test_age_force_column_scales_load_without_changing_volume():
    # Old 150 Myr oceanic floor has larger age-cooled force column than a 50 km Hm, keeping volume identical.
    lons = np.linspace(-5.0, 5.0, 12)
    p0_a = _fake_plate(0, _band_points(np.zeros(12), lons), crust_type="oceanic", hm_m=50_000.0, created_yr=-150e6)
    p1_a = _fake_plate(1, _band_points(np.full(12, 0.5), lons), crust_type="continental", created_yr=-500e6)
    w_plain = _fake_world([p0_a, p1_a])

    p0_b = _fake_plate(0, _band_points(np.zeros(12), lons), crust_type="oceanic", hm_m=50_000.0, created_yr=-150e6)
    p1_b = _fake_plate(1, _band_points(np.full(12, 0.5), lons), crust_type="continental", created_yr=-500e6)
    w_cooled = _fake_world([p0_b, p1_b])

    orig_solve = torque.solve_plates_quasistatic
    torque.solve_plates_quasistatic = lambda _w: {0: np.zeros(3), 1: np.zeros(3)}
    try:
        slab_seeding.seed_initial_slabs(w_plain, f_seed=1.0, age_force_column=False)
        slab_seeding.seed_initial_slabs(w_cooled, f_seed=1.0, age_force_column=True)
    finally:
        torque.solve_plates_quasistatic = orig_solve

    assert math.isclose(w_plain.slab_ledger.opening_balance_m3, w_cooled.slab_ledger.opening_balance_m3, rel_tol=1e-12)
    assert float(w_cooled.slab_ribbons.load_n.sum()) > float(w_plain.slab_ribbons.load_n.sum())


def test_zero_closing_front_is_seeded_and_diverging_front_is_excluded():
    lons = np.linspace(-5.0, 5.0, 12)
    p0 = _fake_plate(0, _band_points(np.zeros(12), lons), crust_type="oceanic", created_yr=-60e6)
    p1 = _fake_plate(1, _band_points(np.full(12, 0.5), lons), crust_type="continental", created_yr=-500e6)
    w_zero = _fake_world([p0, p1])

    orig_solve = torque.solve_plates_quasistatic
    torque.solve_plates_quasistatic = lambda _w: {0: np.zeros(3), 1: np.zeros(3)}
    try:
        slab_seeding.seed_initial_slabs(w_zero, f_seed=1.0)
    finally:
        torque.solve_plates_quasistatic = orig_solve
    assert len(w_zero.contact_fronts) == 1
    assert w_zero.contact_fronts[0].attached_side == 0

    # Diverging plates (omega_0 pulls south, omega_1 pulls north -> opening > transform threshold) -> not seeded.
    p0_d = _fake_plate(0, _band_points(np.zeros(12), lons), crust_type="oceanic", created_yr=-60e6)
    p1_d = _fake_plate(1, _band_points(np.full(12, 0.5), lons), crust_type="continental", created_yr=-500e6)
    w_div = _fake_world([p0_d, p1_d])
    fast = mantle.cm_per_yr_to_rad_per_yr(5.0)
    torque.solve_plates_quasistatic = lambda _w: {0: np.array([0.0, fast, 0.0]), 1: np.array([0.0, -fast, 0.0])}
    try:
        slab_seeding.seed_initial_slabs(w_div, f_seed=1.0)
    finally:
        torque.solve_plates_quasistatic = orig_solve
    assert len(w_div.contact_fronts) == 1
    assert w_div.contact_fronts[0].attached_side == -1


def test_b4b_older_ocean_floor_goes_down_and_undated_counts_as_older():
    lons = np.linspace(-5.0, 5.0, 12)
    # Plate 0 is 30 Myr, plate 1 is 100 Myr -> plate 1 goes down.
    p0 = _fake_plate(0, _band_points(np.zeros(12), lons), crust_type="oceanic", created_yr=-30e6)
    p1 = _fake_plate(1, _band_points(np.full(12, 0.5), lons), crust_type="oceanic", created_yr=-100e6)
    w1 = _fake_world([p0, p1])

    orig_solve = torque.solve_plates_quasistatic
    torque.solve_plates_quasistatic = lambda _w: {0: np.zeros(3), 1: np.zeros(3)}
    try:
        slab_seeding.seed_initial_slabs(w1, f_seed=1.0)
    finally:
        torque.solve_plates_quasistatic = orig_solve
    assert w1.contact_fronts[0].attached_side == 1

    # Plate 0 is undated (-1.0), plate 1 is 100 Myr -> undated plate 0 counts as older and goes down.
    p0_u = _fake_plate(0, _band_points(np.zeros(12), lons), crust_type="oceanic", created_yr=-1.0)
    p1_u = _fake_plate(1, _band_points(np.full(12, 0.5), lons), crust_type="oceanic", created_yr=-100e6)
    w2 = _fake_world([p0_u, p1_u])
    torque.solve_plates_quasistatic = lambda _w: {0: np.zeros(3), 1: np.zeros(3)}
    try:
        slab_seeding.seed_initial_slabs(w2, f_seed=1.0)
    finally:
        torque.solve_plates_quasistatic = orig_solve
    assert w2.contact_fronts[0].attached_side == 0


def test_generation_world_knobs_reach_seeding_and_keep_a0_parity():
    w_a0 = generate_world(seed=101, node_density=0.5, slab_memory=False)
    w_a1p = generate_world(seed=101, node_density=0.5, slab_memory=True, slab_arm="A1p", age_force_column=True)
    w_a4_default = generate_world(seed=101, node_density=0.5, slab_memory=True, slab_arm="A4")
    knobs = {
        "age_force_column": True,
        "ridge_push_form": "potential_energy",
        "slab_drag_form": "trench_normal",
        "contact_drag_multiplier": 0.5,
        "mantle_flow_multiplier": 4.0,
        "slab_l_sink_m": 400_000.0,
        "warmup_k": 2.0,
        "warmup_falloff_rad": 0.55,
        "warmup_tau_years": 20_000_000.0,
    }
    w_a4_custom = generate_world(seed=101, node_density=0.5, slab_memory=True, slab_arm="A4", world_knobs=knobs)

    for w_other in (w_a1p, w_a4_custom):
        assert len(w_other.plates) == len(w_a0.plates)
        assert w_other.initial_rock_ages == w_a0.initial_rock_ages
        for pa, pb in zip(w_a0.plates, w_other.plates):
            np.testing.assert_array_equal(pa.cell_keys, pb.cell_keys)
            np.testing.assert_array_equal(pa.collect("crustal_thickness_m"), pb.collect("crustal_thickness_m"))
            np.testing.assert_array_equal(
                pa.collect("mantle_lithosphere_thickness_m"), pb.collect("mantle_lithosphere_thickness_m")
            )
            np.testing.assert_array_equal(pa.collect("elevation"), pb.collect("elevation"))
            np.testing.assert_array_equal(pa.collect("node_created_years"), pb.collect("node_created_years"))

    seeded = [f for f in w_a4_custom.contact_fronts if f.attached_side >= 0]
    assert seeded
    assert all(math.isclose(f.side_c(f.attached_side), 400_000.0) for f in seeded)
    assert w_a4_custom.warmup_centres
    assert all(math.isclose(c.falloff, 0.55) for c in w_a4_custom.warmup_centres)
    total_default = abs(sum(c.strength for c in w_a4_default.warmup_centres))
    total_custom = abs(sum(c.strength for c in w_a4_custom.warmup_centres))
    assert total_custom > 1.5 * total_default


def test_evaluate_candidate_uses_midpoint_closing_not_tail():
    # Front along equator (-15 to +15 deg lon): midpoint is at x-axis ([1, 0, 0]).
    # Rotate plate 1 around z -> v = omega x p moves in +y at midpoint? Set normal = +z:
    # Choose omega_0 = 0, omega_1 = [w, 0, 0]: v_1(p) = [0, -w*z, w*y].
    # At midpoint [1, 0, 0]: v_1 . normal(+z) = 0; at +lon tail (y > 0): v_1 . +z = w*y -> strong divergence if w < 0.
    lons = np.linspace(-15.0, 15.0, 24)
    p0 = _fake_plate(0, _band_points(np.zeros(24), lons), crust_type="oceanic", created_yr=-80e6)
    p1 = _fake_plate(1, _band_points(np.full(24, 0.5), lons), crust_type="continental", created_yr=-500e6)
    world = _fake_world([p0, p1])
    w_spin = -mantle.cm_per_yr_to_rad_per_yr(10.0) / math.sin(math.radians(15.0))
    orig_solve = torque.solve_plates_quasistatic
    torque.solve_plates_quasistatic = lambda _w: {0: np.zeros(3), 1: np.array([w_spin, 0.0, 0.0])}
    try:
        slab_seeding.seed_initial_slabs(world, f_seed=1.0)
    finally:
        torque.solve_plates_quasistatic = orig_solve
    assert len(world.contact_fronts) >= 1
    assert any(f.attached_side == 0 for f in world.contact_fronts)

