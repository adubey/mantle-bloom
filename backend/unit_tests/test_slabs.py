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
    # Window 1 (youngest): 100 km down-dip (< 125 km). Window 0 (older): 200 km down-dip (crosses 125 km).
    # Front 99 (missing from contact_fronts): deterministic fallback length 1,250 km & continental dips (27.5 / 48 deg).
    ribbon = slabs.SlabRibbon(
        front_id=np.array([10, 10, 99], dtype=np.int64),
        window=np.array([0, 1, 0], dtype=np.int64),
        volume_m3=np.array([1.0e15, 1.0e15, 1.0e15]),
        area_m2=np.array([2.0e11, 1.0e11, 1.25e11]),
        age_years=np.array([40e6, 40e6, 40e6]),
        load_n=np.array([1.0e19, 1.0e19, 1.0e19]),
        plateau_crust_m=np.zeros(3),
        arc_crust_m=np.zeros(3),
    )
    slabs.backfill_ribbon_geometry(ribbon, [front_10], plates)
    np.testing.assert_allclose(ribbon.down_dip_length_m, [200_000.0, 100_000.0, 100_000.0])
    assert math.isclose(ribbon.dip_shallow_rad[0], math.radians(42.5))
    assert math.isclose(ribbon.dip_shallow_rad[1], math.radians(42.5))
    assert math.isnan(ribbon.dip_deep_rad[1])  # 100 km * sin(42.5) = 67.6 km < 125 km
    assert math.isclose(ribbon.dip_deep_rad[0], math.radians(68.0))
    assert math.isclose(ribbon.dip_shallow_rad[2], math.radians(27.5))
    assert math.isnan(ribbon.dip_deep_rad[2])  # 100 km * sin(27.5) = 46.2 km < 125 km


def test_stage2_enabled_helper():
    w_off = SimpleNamespace(slab_pull_enabled=False, slab_couplings_enabled=False, slab_flow_enabled=False)
    assert slabs.stage2_enabled(w_off) is False
    for flag in ("slab_pull_enabled", "slab_couplings_enabled", "slab_flow_enabled"):
        w_on = SimpleNamespace(slab_pull_enabled=False, slab_couplings_enabled=False, slab_flow_enabled=False)
        setattr(w_on, flag, True)
        assert slabs.stage2_enabled(w_on) is True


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
