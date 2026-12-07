import math

import numpy as np

from app import slabs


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
    )
    assert list(ribbon.front_id) == [7, 7, 7]
    assert list(ribbon.window) == [0, 1, 2]
    np.testing.assert_allclose(ribbon.volume_m3, [1.0e15, 2.0e15, 1.0e15])
    np.testing.assert_allclose(ribbon.area_m2, [0.5e10, 1.0e10, 0.5e10])
    np.testing.assert_allclose(ribbon.load_n, [2.0e19, 4.0e19, 2.0e19])
    np.testing.assert_allclose(ribbon.age_years, [40_000_000.0] * 3)
    np.testing.assert_allclose(ribbon.plateau_crust_m, [1500.0] * 3)
    np.testing.assert_allclose(ribbon.arc_crust_m, [500.0] * 3)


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
