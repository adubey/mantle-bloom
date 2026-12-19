import math
from types import SimpleNamespace

import numpy as np

from app import contact_fronts, slabs


def test_multi_myr_step_spreads_proportionally_across_entry_windows():
    # A 2 Myr step [0.5, 2.5] Myr overlaps window 0 (0.5 Myr), window 1 (1.0 Myr), window 2 (0.5 Myr).
    ribbon = slabs.SlabRibbon()
    ribbon = slabs.ribbon_add(
        ribbon,
        front_id=7,
        t0_years=500_000.0,
        t1_years=2_500_000.0,
        volume_m3=4.0e15,
        area_m2=2.0e10,
        age_years=40_000_000.0,
        load_n=8.0e19,
        plateau_crust_m=1500.0,
        arc_crust_m=500.0,
        down_dip_length_m=100_000.0,
        dip_shallow_rad=math.radians(42.5),
    )
    assert list(ribbon.front_id) == [7, 7, 7]
    assert list(ribbon.window) == [0, 1, 2]
    np.testing.assert_allclose(ribbon.volume_m3, [1.0e15, 2.0e15, 1.0e15])
    np.testing.assert_allclose(ribbon.area_m2, [0.5e10, 1.0e10, 0.5e10])
    np.testing.assert_allclose(ribbon.load_n, [2.0e19, 4.0e19, 2.0e19])
    np.testing.assert_allclose(ribbon.down_dip_length_m, [25_000.0, 50_000.0, 25_000.0])
    np.testing.assert_allclose(ribbon.dip_shallow_rad, [math.radians(42.5)] * 3)
    assert np.all(np.isnan(ribbon.dip_deep_rad))
    np.testing.assert_allclose(ribbon.age_years, [40_000_000.0] * 3)
    np.testing.assert_allclose(ribbon.plateau_crust_m, [1500.0] * 3)
    np.testing.assert_allclose(ribbon.arc_crust_m, [500.0] * 3)


def test_down_dip_length_temporal_sum_vs_along_strike_split_and_merge():
    # Temporal accumulation: two 0.5 Myr steps inside window 0 sum down_dip_length_m.
    r = slabs.SlabRibbon()
    r = slabs.ribbon_add(r, 1, 0.0, 0.5e6, 1.0e15, 1.0e10, 30e6, 2.0e19, down_dip_length_m=25_000.0, dip_shallow_rad=0.5)
    r = slabs.ribbon_add(r, 1, 0.5e6, 1.0e6, 1.0e15, 1.0e10, 50e6, 2.0e19, down_dip_length_m=25_000.0, dip_shallow_rad=0.5)
    assert len(r) == 1
    assert math.isclose(r.volume_m3[0], 2.0e15)
    assert math.isclose(r.area_m2[0], 2.0e10)
    assert math.isclose(r.down_dip_length_m[0], 50_000.0)
    assert math.isclose(r.age_years[0], 40e6)

    # Along-strike split: scales volume/area/load, preserves down_dip_length_m and dips.
    piece = slabs.ribbon_scaled(r, 0.4, front_id=2)
    assert math.isclose(piece.volume_m3[0], 0.8e15)
    assert math.isclose(piece.area_m2[0], 0.8e10)
    assert math.isclose(piece.load_n[0], 1.6e19)
    assert math.isclose(piece.down_dip_length_m[0], 50_000.0)
    assert math.isclose(piece.dip_shallow_rad[0], 0.5)

    # Along-strike merge (ribbon_append / coalesce default): area-weighted mean prevents doubling depth.
    equal_other = slabs.ribbon_scaled(r, 1.0, front_id=1)
    merged = slabs.ribbon_append(r, equal_other)
    assert len(merged) == 1
    assert math.isclose(merged.volume_m3[0], 4.0e15)
    assert math.isclose(merged.area_m2[0], 4.0e10)
    assert math.isclose(merged.down_dip_length_m[0], 50_000.0)


def test_coalesce_sums_extensive_and_area_weights_intensive():
    r = slabs.SlabRibbon(
        front_id=np.array([1, 1, 1], dtype=np.int64),
        window=np.array([5, 5, 6], dtype=np.int64),
        volume_m3=np.array([1.0e15, 2.0e15, 3.0e15]),
        area_m2=np.array([1.0e10, 3.0e10, 2.0e10]),
        age_years=np.array([20.0e6, 60.0e6, math.nan]),
        load_n=np.array([1.0e19, 3.0e19, 2.0e19]),
        plateau_crust_m=np.array([4000.0, 0.0, 1000.0]),
        arc_crust_m=np.array([0.0, 2000.0, 500.0]),
        down_dip_length_m=np.array([40_000.0, 80_000.0, 60_000.0]),
        dip_shallow_rad=np.array([0.4, 0.8, 0.5]),
        dip_deep_rad=np.array([math.nan, 1.0, math.nan]),
    )
    c = slabs.coalesce(r)
    assert list(c.window) == [5, 6]
    np.testing.assert_allclose(c.volume_m3, [3.0e15, 3.0e15])
    np.testing.assert_allclose(c.area_m2, [4.0e10, 2.0e10])
    np.testing.assert_allclose(c.load_n, [4.0e19, 2.0e19])
    assert math.isclose(c.age_years[0], 50.0e6)
    assert math.isnan(c.age_years[1])
    assert math.isclose(c.plateau_crust_m[0], 1000.0)
    assert math.isclose(c.arc_crust_m[0], 1500.0)
    assert math.isclose(c.down_dip_length_m[0], 70_000.0)
    assert math.isclose(c.down_dip_length_m[1], 60_000.0)
    assert math.isclose(c.dip_shallow_rad[0], 0.7)
    assert math.isclose(c.dip_deep_rad[0], 1.0)
    assert math.isnan(c.dip_deep_rad[1])


def test_backfill_ribbon_geometry_orders_length_shallow_walk_and_fallback():
    # Front 10: attached to oceanic plate 0, overriding plate 1 is oceanic (42.5 / 68 deg).
    front_10 = contact_fronts.ContactFront(
        front_id=10,
        plate_ids=(0, 1),
        side_a_points=np.zeros((0, 3)),
        side_b_points=np.zeros((0, 3)),
        normal=np.array([0.0, 0.0, 1.0]),
        length_m=1_000_000.0,
        attached_side=0,
    )
    plates = {0: SimpleNamespace(crust_type="oceanic"), 1: SimpleNamespace(crust_type="oceanic")}
    # Window 1 (youngest): 100 km down-dip (z_top = 0 < 125 km).
    # Window 0 (older): 200 km down-dip (z_top = 67.6 km < 125 km, still shallow under z_top >= 125 km rule).
    # Window -1 (oldest): 150 km down-dip (z_top = 202.7 km >= 125 km -> gets deep dip 68 deg).
    # Front 99 (missing from contact_fronts): deterministic fallback length 1,250 km & continental dips (27.5 / 48 deg).
    ribbon = slabs.SlabRibbon(
        front_id=np.array([10, 10, 10, 99], dtype=np.int64),
        window=np.array([-1, 0, 1, 0], dtype=np.int64),
        volume_m3=np.array([1.0e15, 1.0e15, 1.0e15, 1.0e15]),
        area_m2=np.array([1.5e11, 2.0e11, 1.0e11, 1.25e11]),
        age_years=np.array([40e6, 40e6, 40e6, 40e6]),
        load_n=np.array([1.0e19, 1.0e19, 1.0e19, 1.0e19]),
        plateau_crust_m=np.zeros(4),
        arc_crust_m=np.zeros(4),
    )
    slabs.backfill_ribbon_geometry(ribbon, [front_10], plates)
    np.testing.assert_allclose(ribbon.down_dip_length_m, [150_000.0, 200_000.0, 100_000.0, 100_000.0])
    assert math.isclose(ribbon.dip_shallow_rad[0], math.radians(42.5))
    assert math.isclose(ribbon.dip_shallow_rad[1], math.radians(42.5))
    assert math.isclose(ribbon.dip_shallow_rad[2], math.radians(42.5))
    assert math.isnan(ribbon.dip_deep_rad[2])  # z_top = 0 < 125 km
    assert math.isnan(ribbon.dip_deep_rad[1])  # z_top = 67.6 km < 125 km
    assert math.isclose(ribbon.dip_deep_rad[0], math.radians(68.0))  # z_top = 202.7 km >= 125 km
    assert math.isclose(ribbon.dip_shallow_rad[3], math.radians(27.5))
    assert math.isnan(ribbon.dip_deep_rad[3])  # z_top = 0 < 125 km


def test_stage2_enabled_helper():
    w_off = SimpleNamespace(slab_pull_enabled=False, slab_couplings_enabled=False, slab_flow_enabled=False)
    assert slabs.stage2_enabled(w_off) is False
    for flag in ("slab_pull_enabled", "slab_couplings_enabled", "slab_flow_enabled"):
        w_on = SimpleNamespace(slab_pull_enabled=False, slab_couplings_enabled=False, slab_flow_enabled=False)
        setattr(w_on, flag, True)
        assert slabs.stage2_enabled(w_on) is True


def test_compute_dips_rad_oceanic_continental_rung2_kv_and_clamps():
    s_o, d_o = slabs.compute_dips_rad(False)
    assert math.isclose(math.degrees(s_o), 42.5)
    assert math.isclose(math.degrees(d_o), 68.0)

    s_c, d_c = slabs.compute_dips_rad(True)
    assert math.isclose(math.degrees(s_c), 27.5)
    assert math.isclose(math.degrees(d_c), 48.0)

    s_r2, d_r2 = slabs.compute_dips_rad(False, rung=2)
    assert math.isclose(math.degrees(s_r2), 32.0)
    assert math.isclose(math.degrees(d_r2), 58.0)

    # k_v * v_up shifts deep dip and clamps to [10, 80] deg; shallow dip clamps to [10, deep].
    _, d_hi = slabs.compute_dips_rad(False, v_up_cm_per_yr=10.0, k_v=3.0)
    assert math.isclose(math.degrees(d_hi), 80.0)
    s_lo, d_lo = slabs.compute_dips_rad(True, v_up_cm_per_yr=-20.0, k_v=3.0)
    assert math.isclose(math.degrees(d_lo), 10.0)
    assert math.isclose(math.degrees(s_lo), 10.0)


def test_walk_ribbon_geometry_matches_analytical_660_and_212_distances():
    # Under the per-segment z_top >= 125 km rule (RFC 0023 line 426), multi-segment walks closely
    # match the analytical worked checks (762 / 991 km to 660 km; 279 / 388 km to 212 km).
    for over_cont, l_660_km, l_212_km in ((False, 762.03, 279.0), (True, 990.67, 388.0)):
        ds, dd = slabs.compute_dips_rad(over_cont)
        n_seg = 10
        r660 = slabs.SlabRibbon()
        for k in range(n_seg):
            r660 = slabs.ribbon_add(
                r660, 1, k * 1.0e6, (k + 1) * 1.0e6, 1.0e14, 1.0e9, 40e6, 1.0e18,
                down_dip_length_m=(l_660_km * 1000.0) / n_seg, dip_shallow_rad=ds, dip_deep_rad=dd,
            )
        seg = slabs.walk_ribbon_geometry(r660)[-1]
        assert math.isclose(seg.z_bot_m, 660_000.0, rel_tol=0.05)
        assert seg.x_bot_m > 0.0

        r212 = slabs.SlabRibbon()
        for k in range(n_seg):
            r212 = slabs.ribbon_add(
                r212, 1, k * 1.0e6, (k + 1) * 1.0e6, 1.0e14, 1.0e9, 40e6, 1.0e18,
                down_dip_length_m=(l_212_km * 1000.0) / n_seg, dip_shallow_rad=ds, dip_deep_rad=dd,
            )
        seg212 = slabs.walk_ribbon_geometry(r212)[-1]
        assert math.isclose(seg212.z_bot_m, 212_000.0, rel_tol=0.08)

    # Flat slab kink (plateau + arc > 3 km) walks at 10 deg.
    rf = slabs.ribbon_add(
        slabs.SlabRibbon(), 2, 0.0, 1.0e6, 1.0e15, 1.0e10, 40e6, 1.0e19,
        plateau_crust_m=4_000.0, down_dip_length_m=100_000.0, dip_shallow_rad=math.radians(42.5),
    )
    segf = slabs.walk_ribbon_geometry(rf)[0]
    assert segf.is_flat is True
    assert math.isclose(segf.z_bot_m, 100_000.0 * math.sin(math.radians(10.0)), rel_tol=1e-9)


def test_post_burial_velocity_and_crust_reversal_does_not_redip_buried_segments():
    mid = np.array([1.0, 0.0, 0.0])
    upper = np.array([0.0, 0.0, 1.0])
    inv = slabs.SlabInventory()
    s_ocn, d_ocn = slabs.compute_dips_rad(False, v_up_cm_per_yr=2.0, k_v=3.0)  # 42.5 / 74 deg
    r = slabs.SlabRibbon()
    # Window 1 (top): 200 km (z_top = 0, shallow 42.5 -> z_bot = 135.1 km).
    # Window 0 (buried): 100 km (z_top = 135.1 km >= 125 km -> freezes deep dip 74 deg).
    r = slabs.ribbon_add(r, 1, 1.0e6, 2.0e6, 1.0e15, 1.0e10, 40e6, 1.0e19, down_dip_length_m=200_000.0, dip_shallow_rad=s_ocn)
    r = slabs.ribbon_add(r, 1, 0.0, 1.0e6, 0.5e15, 0.5e10, 40e6, 0.5e19, down_dip_length_m=100_000.0, dip_shallow_rad=s_ocn)
    r, inv = slabs.freeze_dips_and_transfer_660(r, inv, d_ocn, mid, upper, 2.0e6, 1)
    segs_before = {int(r.window[s.row]): s for s in slabs.walk_ribbon_geometry(r)}
    assert segs_before[0].z_top_m >= slabs.Z_DIP_TRANSITION_M
    assert math.isnan(r.dip_deep_rad[segs_before[1].row])
    assert math.isclose(r.dip_deep_rad[segs_before[0].row], d_ocn)

    # Flip overriding crust to continental and reverse v_up strongly negative (10 deg deep dip).
    s_rev, d_rev = slabs.compute_dips_rad(True, v_up_cm_per_yr=-10.0, k_v=3.0)
    new_len = 50_000.0
    r = slabs.ribbon_add(r, 1, 2.0e6, 3.0e6, 2.0e14, 2.0e9, 40e6, 2.0e18, down_dip_length_m=new_len, dip_shallow_rad=s_rev)
    r, inv = slabs.freeze_dips_and_transfer_660(r, inv, d_rev, mid, upper, 3.0e6, 1)

    segs_after = {int(r.window[s.row]): s for s in slabs.walk_ribbon_geometry(r)}
    old_row = segs_after[0].row
    assert math.isclose(r.dip_shallow_rad[old_row], s_ocn)
    assert math.isclose(r.dip_deep_rad[old_row], d_ocn)
    dz_added = new_len * math.sin(s_rev)
    assert math.isclose(segs_after[0].z_bot_m - segs_before[0].z_bot_m, dz_added, rel_tol=1e-9)
    assert math.isclose(segs_after[0].z_bot_m - segs_after[0].z_top_m, 100_000.0 * math.sin(d_ocn), rel_tol=1e-9)


def test_continental_to_oceanic_reversal_never_redips_buried_segments():
    # Codex PR #1273 repro under RFC 0023 line 426 (z_top >= 125 km):
    # 17 x 51.14726 km continental entries (tip ~560 km), then 50 km oceanic entry at 42.5 deg.
    mid = np.array([1.0, 0.0, 0.0])
    upper = np.array([0.0, 0.0, 1.0])
    s_c, d_c = slabs.compute_dips_rad(True)
    s_o, d_o = slabs.compute_dips_rad(False)
    r = slabs.SlabRibbon()
    inv = slabs.SlabInventory()
    for k in range(17):
        r = slabs.ribbon_add(
            r, 1, k * 1.0e6, (k + 1) * 1.0e6, 80_000.0 * 51_147.26 * 1e6, 51_147.26 * 1e6,
            40e6, 1.0e18, down_dip_length_m=51_147.26, dip_shallow_rad=s_c,
        )
        r, inv = slabs.freeze_dips_and_transfer_660(r, inv, d_c, mid, upper, (k + 1) * 1.0e6, 1)
    assert len(inv) == 0
    deep_windows_before = {
        int(r.window[s.row]): (r.dip_shallow_rad[s.row], r.dip_deep_rad[s.row], s.z_bot_m - s.z_top_m)
        for s in slabs.walk_ribbon_geometry(r)
        if s.z_top_m >= slabs.Z_DIP_TRANSITION_M
    }
    assert deep_windows_before

    r = slabs.ribbon_add(
        r, 1, 17.0e6, 18.0e6, 80_000.0 * 50_000.0 * 1e6, 50_000.0 * 1e6,
        40e6, 1.0e18, down_dip_length_m=50_000.0, dip_shallow_rad=s_o,
    )
    r, inv = slabs.freeze_dips_and_transfer_660(r, inv, d_o, mid, upper, 18.0e6, 1)
    assert len(inv) == 0
    assert slabs.walk_ribbon_geometry(r)[-1].z_bot_m < slabs.Z_660_M
    for seg in slabs.walk_ribbon_geometry(r):
        w = int(r.window[seg.row])
        if w in deep_windows_before:
            old_s, old_d, old_dz = deep_windows_before[w]
            assert math.isclose(r.dip_shallow_rad[seg.row], old_s)
            assert math.isclose(r.dip_deep_rad[seg.row], old_d)
            assert math.isclose(seg.z_bot_m - seg.z_top_m, old_dz, rel_tol=1e-9)


def test_freeze_dips_and_transfer_660_splits_straddler_and_preserves_3d_pos():
    mid = np.array([1.0, 0.0, 0.0])
    upper = np.array([0.0, 0.0, 1.0])
    ds, dd = slabs.compute_dips_rad(False)
    r = slabs.SlabRibbon()
    inv = slabs.SlabInventory()
    ledger = slabs.SlabLedger(opening_balance_m3=5.0e15)
    # Window 2 (youngest): 500 km (~472 km depth).
    # Window 1 (middle): 400 km (straddles 660 km).
    # Window 0 (oldest): 200 km (wholly below 660 km).
    r = slabs.ribbon_add(r, 5, 2.0e6, 3.0e6, 2.0e15, 2.0e10, 40e6, 2.0e19, down_dip_length_m=500_000.0, dip_shallow_rad=ds, dip_deep_rad=dd)
    r = slabs.ribbon_add(r, 5, 1.0e6, 2.0e6, 2.0e15, 2.0e10, 40e6, 2.0e19, down_dip_length_m=400_000.0, dip_shallow_rad=ds, dip_deep_rad=dd)
    r = slabs.ribbon_add(r, 5, 0.0, 1.0e6, 1.0e15, 1.0e10, 40e6, 1.0e19, down_dip_length_m=200_000.0, dip_shallow_rad=ds, dip_deep_rad=dd)
    assert slabs.ledger_closes(r, inv, ledger)

    r, inv = slabs.freeze_dips_and_transfer_660(r, inv, dd, mid, upper, 3.0e6, 5)
    assert slabs.ledger_closes(r, inv, ledger)
    assert abs(slabs.ledger_residual(r, inv, ledger)) <= 1e-12
    # Kept ribbon ends at exact 660 km.
    segs = slabs.walk_ribbon_geometry(r)
    assert math.isclose(segs[-1].z_bot_m, slabs.Z_660_M, rel_tol=1e-9)
    # Both dropped inventory parcels sit below 660 km and offset into upper plate (+z).
    assert len(inv) == 2
    assert np.all(inv.depth_m > slabs.Z_660_M)
    assert np.all(inv.position[:, 2] > 0.0)

    # Calling freeze_dips_and_transfer_660 again with no new rows must not shed phantom parcels.
    r2, inv2 = slabs.freeze_dips_and_transfer_660(r, inv, dd, mid, upper, 4.0e6, 5)
    assert len(inv2) == len(inv)
    assert len(r2) == len(r)


def test_backfill_flat_slab_stores_flat_dip_matching_walk():
    ribbon = slabs.SlabRibbon(
        front_id=np.array([1, 1], dtype=np.int64),
        window=np.array([0, 1], dtype=np.int64),
        volume_m3=np.array([1.0e15, 1.0e15]),
        area_m2=np.array([1.0e12, 1.25e12]),  # window 1 reaches 173.6 km -> window 0 z_top >= 125 km
        age_years=np.array([40e6, 40e6]),
        load_n=np.array([1.0e19, 1.0e19]),
        plateau_crust_m=np.array([4_000.0, 4_000.0]),
        arc_crust_m=np.zeros(2),
    )
    slabs.backfill_ribbon_geometry(ribbon, [], {})
    flat_rad = math.radians(slabs.DIP_FLAT_DEG)
    assert math.isclose(ribbon.dip_shallow_rad[0], flat_rad)
    assert math.isclose(ribbon.dip_deep_rad[0], flat_rad)
    assert math.isnan(ribbon.dip_deep_rad[1])


def test_backfill_partial_nan_shallow_dip_still_fills_deep_dip():
    ribbon = slabs.SlabRibbon(
        front_id=np.array([1, 1], dtype=np.int64),
        window=np.array([0, 1], dtype=np.int64),
        volume_m3=np.array([1.0e15, 1.0e15]),
        area_m2=np.array([1.0e11, 5.0e11]),
        age_years=np.array([40e6, 40e6]),
        load_n=np.array([1.0e19, 1.0e19]),
        plateau_crust_m=np.zeros(2),
        arc_crust_m=np.zeros(2),
        down_dip_length_m=np.array([100_000.0, 400_000.0]),
        dip_shallow_rad=np.array([math.nan, math.nan]),
        dip_deep_rad=np.zeros(0, dtype=np.float64),  # short -> triggers backfill
    )
    slabs.backfill_ribbon_geometry(ribbon, [], {})
    assert math.isnan(ribbon.dip_deep_rad[1])  # z_top = 0
    assert math.isclose(ribbon.dip_deep_rad[0], math.radians(48.0))  # z_top = 400 * sin(27.5) = 184.7 km >= 125 km


def test_detach_ribbon_preserves_live_ledger_closure():
    ribbon = slabs.SlabRibbon()
    inventory = slabs.SlabInventory()
    ledger = slabs.SlabLedger(opening_balance_m3=1.0e15)
    inventory = slabs.inventory_add(inventory, np.array([1.0, 0.0, 0.0]), 1.0e15, 1.0e19, 50e6, 0.0, slabs.ORIGIN_INITIAL)

    ribbon = slabs.ribbon_add(ribbon, 3, 0.0, 1.0e6, 2.5e15, 1.0e10, 30e6, 5.0e19)
    ledger.routed_subduction_m3 += 2.5e15
    ledger.routed_ribbon_m3 += 2.5e15
    assert slabs.ledger_closes(ribbon, inventory, ledger)

    # Detach 40% (e.g. partial split / fusion) then the rest
    ribbon, inventory = slabs.detach_ribbon(ribbon, inventory, 3, np.array([0.0, 1.0, 0.0]), 2.0e6, share=0.4)
    assert math.isclose(slabs.ribbon_volume(ribbon, 3), 1.5e15)
    assert slabs.ledger_closes(ribbon, inventory, ledger)

    ribbon, inventory = slabs.detach_ribbon(ribbon, inventory, 3, np.array([0.0, 1.0, 0.0]), 3.0e6)
    assert slabs.ribbon_volume(ribbon, 3) == 0.0
    assert abs(slabs.ledger_residual(ribbon, inventory, ledger)) <= 1e-12
    assert slabs.ledger_closes(ribbon, inventory, ledger)


def test_jam_break_time_years_linear_and_nan_fallback():
    assert math.isclose(slabs.jam_break_time_years(0.0), 10.0e6)
    assert math.isclose(slabs.jam_break_time_years(20.0e6), 10.0e6)
    assert math.isclose(slabs.jam_break_time_years(40.0e6), 15.0e6)
    assert math.isclose(slabs.jam_break_time_years(60.0e6), 20.0e6)
    assert math.isclose(slabs.jam_break_time_years(120.0e6), 20.0e6)
    assert math.isclose(slabs.jam_break_time_years(math.nan), 15.0e6)
    assert math.isclose(slabs.jam_break_time_years(math.inf), 15.0e6)


def test_ribbon_necking_age_years_band_fallback_and_undated():
    assert math.isclose(slabs.ribbon_necking_age_years(slabs.SlabRibbon()), slabs.T_BREAK_UNDATED_AGE_YEARS)
    ds, dd = slabs.compute_dips_rad(False)
    # Single shallow segment (< 100 km depth) falls back to whole ribbon.
    shallow = slabs.ribbon_add(
        slabs.SlabRibbon(), 1, 0.0, 1.0e6, 1.0e15, 1.0e10, 25.0e6, 1.0e19,
        down_dip_length_m=100_000.0, dip_shallow_rad=ds, dip_deep_rad=dd,
    )
    assert math.isclose(slabs.ribbon_necking_age_years(shallow), 25.0e6)
    # Band-only: youngest segment (0..185 km, age 20 Myr) overlaps [100, 300] km;
    # deep segment (> 300 km, age 80 Myr) must not bias necking age.
    mixed = slabs.ribbon_add(
        slabs.SlabRibbon(), 1, 1.0e6, 2.0e6, 1.0e15, 1.0e10, 20.0e6, 1.0e19,
        down_dip_length_m=400_000.0, dip_shallow_rad=ds, dip_deep_rad=dd,
    )
    mixed = slabs.ribbon_add(
        mixed, 1, 0.0, 1.0e6, 1.0e15, 1.0e10, 80.0e6, 1.0e19,
        down_dip_length_m=400_000.0, dip_shallow_rad=ds, dip_deep_rad=dd,
    )
    segs = slabs.walk_ribbon_geometry(mixed)
    assert segs[0].z_bot_m > slabs.NECKING_Z_MIN_M and segs[0].z_top_m < slabs.NECKING_Z_MAX_M
    assert segs[1].z_top_m > slabs.NECKING_Z_MIN_M and segs[1].z_top_m < slabs.NECKING_Z_MAX_M
    # Replace the deep segment with one wholly below 300 km and confirm only the band age counts.
    deep_only = slabs.ribbon_add(
        slabs.SlabRibbon(), 1, 2.0e6, 3.0e6, 1.0e15, 1.0e10, 20.0e6, 1.0e19,
        down_dip_length_m=700_000.0, dip_shallow_rad=ds, dip_deep_rad=dd,
    )
    deep_only = slabs.ribbon_add(
        deep_only, 1, 0.0, 1.0e6, 1.0e15, 1.0e10, 80.0e6, 1.0e19,
        down_dip_length_m=200_000.0, dip_shallow_rad=ds, dip_deep_rad=dd,
    )
    assert math.isclose(slabs.ribbon_necking_age_years(deep_only), 20.0e6)
    # All-undated rows fall back to T_BREAK_UNDATED_AGE_YEARS.
    undated = slabs.ribbon_add(
        slabs.SlabRibbon(), 1, 0.0, 1.0e6, 1.0e15, 1.0e10, math.nan, 1.0e19,
        down_dip_length_m=300_000.0, dip_shallow_rad=ds, dip_deep_rad=dd,
    )
    assert math.isclose(slabs.ribbon_necking_age_years(undated), slabs.T_BREAK_UNDATED_AGE_YEARS)


def test_detach_ribbon_rows_3d_preserves_buried_depths_and_offsets():
    mid = np.array([1.0, 0.0, 0.0])
    upper = np.array([0.0, 0.0, 1.0])
    ds, dd = slabs.compute_dips_rad(False)
    r = slabs.SlabRibbon()
    r = slabs.ribbon_add(r, 7, 1.0e6, 2.0e6, 1.0e15, 1.0e10, 30.0e6, 1.0e19, down_dip_length_m=300_000.0, dip_shallow_rad=ds, dip_deep_rad=dd)
    r = slabs.ribbon_add(r, 7, 0.0, 1.0e6, 2.0e15, 2.0e10, 50.0e6, 2.0e19, down_dip_length_m=300_000.0, dip_shallow_rad=ds, dip_deep_rad=dd)
    ledger = slabs.SlabLedger(opening_balance_m3=3.0e15)
    segs = slabs.walk_ribbon_geometry(r)
    assert segs[-1].z_mid_m > 200_000.0

    r_out, inv = slabs.detach_ribbon(r, slabs.SlabInventory(), 7, mid, 4.0e6, upper_normal=upper)
    assert len(r_out) == 0
    assert len(inv) == 2
    np.testing.assert_allclose(sorted(inv.depth_m.tolist()), sorted(s.z_mid_m for s in segs), rtol=1e-12)
    assert np.all(inv.position[:, 2] > 0.0)
    assert inv.position[np.argmax(inv.depth_m), 2] > inv.position[np.argmin(inv.depth_m), 2]
    assert slabs.ledger_closes(r_out, inv, ledger)


def test_lower_mantle_travel_time_and_closed_form_sinking_semigroup_exact():
    t_um = slabs.lower_mantle_travel_time_years(0.0, slabs.Z_660_M)
    t_mid = slabs.lower_mantle_travel_time_years(slabs.Z_660_M, slabs.Z_1700_M)
    t_deep = slabs.lower_mantle_travel_time_years(slabs.Z_1700_M, slabs.Z_CMB_M)
    t_lm = slabs.lower_mantle_travel_time_years(slabs.Z_660_M, slabs.Z_CMB_M)
    assert math.isclose(t_um, 13.2e6, rel_tol=1e-12)
    assert math.isclose(t_mid, math.log(25.0 / 12.0) / 1.25e-8, rel_tol=1e-12)
    assert math.isclose(t_mid, 58.717534e6, rel_tol=1e-7)
    assert math.isclose(t_deep, 99.16666666666667e6, rel_tol=1e-12)
    assert math.isclose(t_mid + t_deep, t_lm, rel_tol=1e-12)

    # Semigroup exactness across 1 Myr x 100, 2 Myr x 50, and 100 Myr x 1 from z = 300 km.
    z1 = 300_000.0
    for _ in range(100):
        z1 = slabs.sink_depth_m(z1, 1.0e6)
    z2 = 300_000.0
    for _ in range(50):
        z2 = slabs.sink_depth_m(z2, 2.0e6)
    z100 = slabs.sink_depth_m(300_000.0, 100.0e6)
    assert math.isclose(z1, z100, rel_tol=1e-12)
    assert math.isclose(z2, z100, rel_tol=1e-12)

    # Vectorized array path matches scalar path elementwise across all three depth regions.
    starts = np.array([100_000.0, 660_000.0, 1_200_000.0, 1_700_000.0, 2_500_000.0])
    dts = np.array([5.0e6, 20.0e6, 40.0e6, 60.0e6, 50.0e6])
    vec = slabs._sink_depths_array(starts, dts)
    sca = np.array([slabs.sink_depth_m(z, dt) for z, dt in zip(starts, dts)])
    np.testing.assert_allclose(vec, sca, rtol=1e-13, atol=0.0)


def test_coalesce_inventory_preserves_initial_origin_and_avoids_chain_collapse():
    pos = np.array([1.0, 0.0, 0.0])
    inv = slabs.SlabInventory()
    # Continuous column from 660..2,860 km spaced every 25 km stays uncollapsed in fixed depth bins.
    depths = np.arange(slabs.Z_660_M + 1_000.0, slabs.Z_CMB_M, slabs.INVENTORY_COALESCE_DEPTH_M)
    for d in depths:
        inv = slabs.inventory_add(inv, pos, 1.0e15, 1.0e19, 40.0e6, 0.0, slabs.ORIGIN_DETACHED, 1, depth_m=float(d))
    c_col = slabs.coalesce_inventory(inv)
    assert len(c_col) == len(depths)

    # ORIGIN_INITIAL never mixes with ORIGIN_DETACHED in the same (hpix, depth_bin).
    mixed = slabs.SlabInventory()
    mixed = slabs.inventory_add(mixed, pos, 2.0e15, 3.0e19, 50.0e6, 0.0, slabs.ORIGIN_INITIAL, 10, depth_m=700_000.0)
    mixed = slabs.inventory_add(mixed, pos, 1.0e15, 1.0e19, 30.0e6, 5.0e6, slabs.ORIGIN_INITIAL, 11, depth_m=710_000.0)
    mixed = slabs.inventory_add(mixed, pos, 5.0e15, 7.0e19, 20.0e6, 2.0e6, slabs.ORIGIN_DETACHED, 12, depth_m=705_000.0)
    c_mix = slabs.coalesce_inventory(mixed)
    assert len(c_mix) == 2
    init_mask = c_mix.origin == slabs.ORIGIN_INITIAL
    assert int(np.count_nonzero(init_mask)) == 1
    assert math.isclose(float(c_mix.load_n[init_mask][0]), 4.0e19, rel_tol=1e-15)
    assert float(c_mix.placed_years[init_mask][0]) == 0.0  # min(placed_years) preserved
    assert int(c_mix.front_id[init_mask][0]) == 10  # larger-volume representative wins

    # Permuting input rows yields identical coalesced output.
    perm = np.array([2, 0, 1], dtype=np.int64)
    mixed_perm = slabs.SlabInventory(*(getattr(mixed, f)[perm] for f in slabs._INVENTORY_FIELDS))
    c_perm = slabs.coalesce_inventory(mixed_perm)
    np.testing.assert_allclose(c_perm.volume_m3, c_mix.volume_m3, rtol=1e-15)
    np.testing.assert_array_equal(c_perm.origin, c_mix.origin)
    np.testing.assert_array_equal(c_perm.front_id, c_mix.front_id)


def test_advance_inventory_dt_eff_assimilation_and_ledger_closure():
    pos = np.array([1.0, 0.0, 0.0])
    inv = slabs.SlabInventory()
    inv = slabs.inventory_add(inv, pos, 1.0e15, 1.0e19, 40.0e6, 10.0e6, slabs.ORIGIN_DETACHED, 1, depth_m=100_000.0)  # newly placed at t1
    inv = slabs.inventory_add(inv, pos, 2.0e15, 2.0e19, 40.0e6, 9.0e6, slabs.ORIGIN_DETACHED, 2, depth_m=100_000.0)   # sinks 1 Myr
    inv = slabs.inventory_add(inv, pos, 3.0e15, 3.0e19, 40.0e6, 0.0, slabs.ORIGIN_DETACHED, 3, depth_m=2_885_000.0)   # crosses CMB
    inv = slabs.inventory_add(inv, pos, 4.0e15, 4.0e19, 40.0e6, -490.0e6, slabs.ORIGIN_DETACHED, 4, depth_m=800_000.0)  # >= 500 Myr cap
    ledger = slabs.SlabLedger(opening_balance_m3=10.0e15)

    out = slabs.advance_inventory(inv, ledger, 10.0e6, 1.0e6)
    assert math.isclose(ledger.assimilated_m3, 7.0e15, rel_tol=1e-15)
    assert len(out) == 2
    depths_sorted = sorted(out.depth_m.tolist())
    assert math.isclose(depths_sorted[0], 100_000.0, rel_tol=1e-15)  # t1 placement sank by 0.0
    assert math.isclose(depths_sorted[1], 150_000.0, rel_tol=1e-15)  # t0 parcel sank by 50 km
    assert slabs.ledger_closes(slabs.SlabRibbon(), out, ledger)
    assert abs(slabs.ledger_residual(slabs.SlabRibbon(), out, ledger)) <= 1e-14


def test_seeded_ribbon_preserves_origin_initial_on_660_and_detach():
    mid = np.array([1.0, 0.0, 0.0])
    upper = np.array([0.0, 0.0, 1.0])
    ds, dd = slabs.compute_dips_rad(False)
    # Seeded row (window = -2) sits below 660 km; live row (window = 0) sits above 660 km.
    r = slabs.SlabRibbon()
    r = slabs.ribbon_add(r, 5, 0.0, 1.0e6, 1.0e15, 1.0e10, 40.0e6, 1.0e19, down_dip_length_m=750_000.0, dip_shallow_rad=ds, dip_deep_rad=dd)
    r = slabs.ribbon_add(r, 5, -2.0e6, -1.0e6, 2.0e15, 2.0e10, 40.0e6, 3.0e19, down_dip_length_m=300_000.0, dip_shallow_rad=ds, dip_deep_rad=dd)
    kept, inv = slabs.freeze_dips_and_transfer_660(r, slabs.SlabInventory(), dd, mid, upper, 1.0e6, 5)
    assert int(np.count_nonzero(inv.origin == slabs.ORIGIN_INITIAL)) == 1
    assert int(np.count_nonzero(inv.origin == slabs.ORIGIN_DETACHED)) == 0
    kept_init_load = float(kept.load_n[kept.window < 0].sum())
    inv_init_load = float(inv.load_n[inv.origin == slabs.ORIGIN_INITIAL].sum())
    assert inv_init_load > 0.0 and math.isclose(kept_init_load + inv_init_load, 3.0e19, rel_tol=1e-12)
    # Also detach a mixed ribbon in 3-D and confirm initial vs live rows keep separate origins.
    inv2 = slabs.detach_ribbon_rows_3d(r, slabs.SlabInventory(), mid, upper, 2.0e6, 5)
    inv2 = slabs.coalesce_inventory(inv2)
    assert math.isclose(float(inv2.load_n[inv2.origin == slabs.ORIGIN_INITIAL].sum()), 3.0e19, rel_tol=1e-12)
    assert math.isclose(float(inv2.load_n[inv2.origin == slabs.ORIGIN_DETACHED].sum()), 1.0e19, rel_tol=1e-12)
    assert len(kept) >= 1
