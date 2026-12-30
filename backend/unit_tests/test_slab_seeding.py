import math
from types import SimpleNamespace

import numpy as np

from app import contact_fronts, slab_seeding, slabs
from app.world import generate_world, step_world


def test_f_seed_zero_leaves_world_unseeded():
    world = generate_world(
        seed=17, num_plates=4, node_density=0.5, climate_density=0.5, fluid_density=0.5,
        slab_memory=False, slab_flow_enabled=False, slab_f_seed=0.0,
    )
    assert world.slab_phase == 1
    assert world.warmup_centres == []
    assert world.slab_ledger.opening_balance_m3 == 0.0
    assert len(world.slab_ribbons) == 0
    assert len(world.slab_inventory) == 0
    assert slabs.ledger_closes(world.slab_ribbons, world.slab_inventory, world.slab_ledger)


def test_default_f_seed_seeds_deterministically_without_mutating_fronts_or_cache():
    w_base = generate_world(
        seed=42, num_plates=6, node_density=0.5, climate_density=0.5, fluid_density=0.5,
        slab_memory=False, slab_flow_enabled=False, slab_f_seed=0.0,
    )
    w_seed = generate_world(
        seed=42, num_plates=6, node_density=0.5, climate_density=0.5, fluid_density=0.5,
        slab_memory=False, slab_flow_enabled=False,
    )
    assert w_seed.slab_phase == 1
    assert w_seed.warmup_centres == []
    assert [f.front_id for f in w_seed.contact_fronts] == [f.front_id for f in w_base.contact_fronts]
    for fb, fs in zip(w_base.contact_fronts, w_seed.contact_fronts):
        np.testing.assert_array_equal(fs.side_a_points, fb.side_a_points)
        np.testing.assert_array_equal(fs.side_b_points, fb.side_b_points)
        np.testing.assert_array_equal(fs.normal, fb.normal)

    assert w_seed.slab_ledger.opening_balance_m3 > 0.0
    assert len(w_seed.slab_ribbons) > 0
    assert np.all(np.isfinite(w_seed.slab_ribbons.down_dip_length_m))
    assert np.all(np.isfinite(w_seed.slab_ribbons.dip_shallow_rad))
    assert slabs.ledger_closes(w_seed.slab_ribbons, w_seed.slab_inventory, w_seed.slab_ledger)

    # Every seeded ribbon terminates at or above 660 km (exact 660 km when lower-mantle slices exist).
    for fid in np.unique(w_seed.slab_ribbons.front_id):
        _, rows = slabs.ribbon_pop(w_seed.slab_ribbons, int(fid))
        segs = slabs.walk_ribbon_geometry(rows)
        assert segs[-1].z_bot_m <= slabs.Z_660_M + 1.0

    # Lower-mantle parcels sit below 660 km and strictly above CMB.
    if len(w_seed.slab_inventory):
        assert np.all(w_seed.slab_inventory.origin == slabs.ORIGIN_INITIAL)
        assert np.all(w_seed.slab_inventory.depth_m >= slabs.Z_660_M)
        assert np.all(w_seed.slab_inventory.depth_m < slabs.Z_CMB_M)

    # Stepping preserves live ledger closure.
    w_seed.simulate_climate_biomes = False
    step_world(w_seed, 1_000_000.0)
    step_world(w_seed, 2_000_000.0)
    assert slabs.ledger_closes(w_seed.slab_ribbons, w_seed.slab_inventory, w_seed.slab_ledger)


def test_seed_initial_slabs_preserves_caller_boundary_cache():
    world = generate_world(
        seed=19, num_plates=4, node_density=0.5, climate_density=0.5, fluid_density=0.5, slab_f_seed=0.0,
    )
    sentinel_cache = object()
    world.boundary_search_cache = sentinel_cache
    slab_seeding.seed_initial_slabs(world, f_seed=0.20)
    assert world.boundary_search_cache is sentinel_cache


def test_backfill_front_splits_660_and_2890_conservatively_and_offsets_x660():
    mid = np.array([1.0, 0.0, 0.0])
    upper = np.array([0.0, 0.0, 1.0])
    front = contact_fronts.ContactFront(
        front_id=3, plate_ids=(0, 1),
        side_a_points=np.zeros((0, 3)), side_b_points=np.zeros((0, 3)),
        normal=upper.copy(), length_m=1_000_000.0,
    )
    side = slab_seeding._SideOceanicStats(
        has_oceanic=True, oceanic_area_m2=1.0e12, b4b_age_yr=50.0e6,
        mean_hm_m=80_000.0, mean_force_hm_m=80_000.0, mean_age_yr=50.0e6,
        mean_plateau_m=0.0, mean_arc_m=0.0, is_continental_majority=False,
    )
    cand = slab_seeding._Candidate(
        front=front, downgoing_id=0, overriding_id=1, overriding_is_continental=False,
        closing_m_per_s=1e-9, rank_age_yr=50.0e6, midpoint=mid, upper_normal=upper, side=side,
    )
    world = SimpleNamespace(elapsed_years=0.0)
    ribbon_rows: list[slabs.SlabRibbon] = []
    inv_rows: dict[str, list] = {f: [] for f in slabs._INVENTORY_FIELDS}
    # 200 Myr at 5 cm/yr = 10,000 km -> crosses both 660 km and 2,890 km (CMB).
    opened = slab_seeding._backfill_front(world, cand, 200.0e6, 500_000.0, ribbon_rows, inv_rows)
    rib = slabs._concat(ribbon_rows)
    segs = slabs.walk_ribbon_geometry(rib)
    assert math.isclose(segs[-1].z_bot_m, slabs.Z_660_M, rel_tol=1e-9)
    assert len(inv_rows["volume_m3"]) > 0
    assert all(slabs.Z_660_M <= d < slabs.Z_CMB_M for d in inv_rows["depth_m"])
    # Lower-mantle parcels are offset into the upper plate (+z) at x_660, not at trench midpoint z = 0.
    assert all(p[2] > 0.0 for p in inv_rows["position"])
    # Ledger opening balance equals ribbon + retained LM inventory (assimilated tail excluded).
    total_retained = float(rib.volume_m3.sum()) + float(sum(inv_rows["volume_m3"]))
    assert math.isclose(opened, total_retained, rel_tol=1e-12)
    full_200myr_vol = 200.0e6 * slab_seeding.V_SEED_M_YR * front.length_m * side.mean_hm_m
    assert opened < full_200myr_vol


def test_backfill_front_respects_flat_slab_dip():
    mid = np.array([1.0, 0.0, 0.0])
    upper = np.array([0.0, 0.0, 1.0])
    front = contact_fronts.ContactFront(
        front_id=4, plate_ids=(0, 1),
        side_a_points=np.zeros((0, 3)), side_b_points=np.zeros((0, 3)),
        normal=upper.copy(), length_m=1_000_000.0,
    )
    flat_side = slab_seeding._SideOceanicStats(
        has_oceanic=True, oceanic_area_m2=1.0e12, b4b_age_yr=50.0e6,
        mean_hm_m=80_000.0, mean_force_hm_m=80_000.0, mean_age_yr=50.0e6,
        mean_plateau_m=4_000.0, mean_arc_m=0.0, is_continental_majority=False,
    )
    cand = slab_seeding._Candidate(
        front=front, downgoing_id=0, overriding_id=1, overriding_is_continental=False,
        closing_m_per_s=1e-9, rank_age_yr=50.0e6, midpoint=mid, upper_normal=upper, side=flat_side,
    )
    ribbon_rows: list[slabs.SlabRibbon] = []
    inv_rows: dict[str, list] = {f: [] for f in slabs._INVENTORY_FIELDS}
    slab_seeding._backfill_front(SimpleNamespace(elapsed_years=0.0), cand, 10.0e6, 500_000.0, ribbon_rows, inv_rows)
    rib = slabs._concat(ribbon_rows)
    flat_rad = math.radians(slabs.DIP_FLAT_DEG)
    np.testing.assert_allclose(rib.dip_shallow_rad, flat_rad)
    finite_deep = rib.dip_deep_rad[np.isfinite(rib.dip_deep_rad)]
    if len(finite_deep):
        np.testing.assert_allclose(finite_deep, flat_rad)


def test_select_systems_premade_log_key_avoids_underflow():
    mid = np.array([1.0, 0.0, 0.0])
    upper = np.array([0.0, 0.0, 1.0])
    side = slab_seeding._SideOceanicStats(
        has_oceanic=True, oceanic_area_m2=1.0e12, b4b_age_yr=50.0e6,
        mean_hm_m=80_000.0, mean_force_hm_m=80_000.0, mean_age_yr=50.0e6,
        mean_plateau_m=0.0, mean_arc_m=0.0, is_continental_majority=False,
    )
    closing = 0.05 / 31_557_600.0  # 5 cm/yr in m/s; w = 200 km * closing ~ 3.17e-4
    c0 = slab_seeding._Candidate(
        front=contact_fronts.ContactFront(1, (0, 1), np.zeros((0, 3)), np.zeros((0, 3)), upper, 200_000.0),
        downgoing_id=0, overriding_id=1, overriding_is_continental=False,
        closing_m_per_s=closing, rank_age_yr=50.0e6, midpoint=mid, upper_normal=upper, side=side, system_id=0,
    )
    c1 = slab_seeding._Candidate(
        front=contact_fronts.ContactFront(2, (0, 1), np.zeros((0, 3)), np.zeros((0, 3)), upper, 200_000.0),
        downgoing_id=0, overriding_id=1, overriding_is_continental=False,
        closing_m_per_s=closing, rank_age_yr=50.0e6, midpoint=mid, upper_normal=upper, side=side, system_id=1,
    )

    class _StubRng:
        def __init__(self, draws):
            self._draws = iter(draws)

        def random(self):
            return next(self._draws)

        def exponential(self, scale):
            return 20.0e6

    # Draws 0.2 and 0.5 both underflow u ** (1/w) to 0.0; log(u)/w picks system 1 (higher draw).
    selected = slab_seeding._select_systems([[c0], [c1]], 100_000.0, _StubRng([0.2, 0.5]), True)
    assert len(selected) == 1
    assert selected[0][0].front.front_id == 2


def test_backfill_front_uses_velocity_dependent_dip_kv():
    mid = np.array([1.0, 0.0, 0.0])
    upper = np.array([0.0, 0.0, 1.0])
    front = contact_fronts.ContactFront(
        front_id=5, plate_ids=(0, 1),
        side_a_points=np.zeros((0, 3)), side_b_points=np.zeros((0, 3)),
        normal=upper.copy(), length_m=1_000_000.0,
    )
    side = slab_seeding._SideOceanicStats(
        has_oceanic=True, oceanic_area_m2=1.0e12, b4b_age_yr=50.0e6,
        mean_hm_m=80_000.0, mean_force_hm_m=80_000.0, mean_age_yr=50.0e6,
        mean_plateau_m=0.0, mean_arc_m=0.0, is_continental_majority=False,
    )
    cand = slab_seeding._Candidate(
        front=front, downgoing_id=0, overriding_id=1, overriding_is_continental=True,
        closing_m_per_s=1e-9, rank_age_yr=50.0e6, midpoint=mid, upper_normal=upper, side=side,
        overriding_v_up_cm_per_yr=-10.0,
    )
    ribbon_rows: list[slabs.SlabRibbon] = []
    inv_rows: dict[str, list] = {f: [] for f in slabs._INVENTORY_FIELDS}
    slab_seeding._backfill_front(
        SimpleNamespace(elapsed_years=0.0, slab_dip_kv=3.0), cand, 10.0e6, 500_000.0, ribbon_rows, inv_rows
    )
    rib = slabs._concat(ribbon_rows)
    np.testing.assert_allclose(rib.dip_shallow_rad, math.radians(18.0), atol=1e-2)
