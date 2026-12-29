"""Cold-ice spill comparison and endpoint audit (#1442)."""
import json
from pathlib import Path
import sys

import numpy as np
import pytest
from app.hydroclimate import hydrology as h, lakes

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "bin" / "debug"))
import probe_cold_drainage as control
import probe_cold_fallback as probe


@pytest.mark.parametrize("field, wrong", [
    ("sha256", "other grid"), ("years", 250), ("ppm", 400), ("arm", "control"),
])
def test_comparison_rejects_misfiled_captures(tmp_path, field, wrong):
    # Even a whole matching set of 400 ppm files must fail under 800 ppm names.
    record = dict(sha256=control.SAVES[4], years=100, ppm=800, arm="fixed")
    record[field] = wrong
    (tmp_path / "4-100-800-fixed.json").write_text(json.dumps(record))
    with pytest.raises(ValueError, match="4-100-800-fixed"):
        control.read_run(tmp_path, 4, 100, 800, "fixed")


def test_balanced_finite_cycle_is_not_delivery():
    ice = np.ones(2, bool)
    source, targets, levels = np.array([3., 5.]), np.array([1, 0]), np.ones(2)
    deposits = h._route_glacier_water_to_margin(source, ice, targets, levels)
    assert deposits.sum() == source.sum()
    with pytest.raises(ValueError, match="cycle"):
        probe.audit_delivery(source, ice, targets, levels, ~ice, deposits)


@pytest.mark.parametrize("dest, error", [(-1, "invalid terminal"), (1, "unresolved successor")])
def test_endpoint_audit_rejects_stranded_successors(dest, error):
    with pytest.raises(ValueError, match=error):
        probe.trace(0, np.ones(2, bool), np.zeros(2, bool), np.array([dest, -1]), np.array([1., np.inf]))


@pytest.mark.parametrize("covered, depth, gate, allowed", [
    (True, 0., "covered", True),
    (False, 5., "full", True),
    (False, 4., "full", True),
    (False, 3., "below", False),
    (False, 0., "dry", False),
])
def test_basin_outlet_depends_on_the_main_pool_not_perched_water(covered, depth, gate, allowed):
    z = np.array([0., 1., 9., 0.])
    mask = np.array([True, covered, covered, False])
    terrain = lakes.CellHypsometry(z, np.ones(4), np.zeros(4), 1., mask)
    body = lakes.Lake(0, np.arange(3), 0., 0., 5., sink_node_idx=0, outlet_node_idx=1, outlet_target_idx=3)
    opening = np.array([0., depth, float(not covered), 0.])
    args = ([body], z, opening, 1., None, terrain)
    row = probe.basin_spills({0}, args, mask, np.zeros(4, bool), np.full(4, -1), np.full(4, np.inf))[0]
    assert (row["gate"], row["allowed"], row["path"]) == (gate, allowed, [0, 3])


@pytest.mark.parametrize("covered, opening_m, expected_store", [
    (False, 1., 1.), (False, 4.5, 0.5), (False, 5.25, -0.25), (True, 0., 0.),
])
def test_margin_supply_fills_lake_before_export_and_credits_overflow_once(covered, opening_m, expected_store):
    # One cubic metre reaches a basin with a 1 m² floor and a 5 m rim.
    z = np.array([0., 0., 5.])
    terrain = lakes.CellHypsometry(z, np.ones(3), np.zeros(3), 1., np.array([True, covered, False]))
    body = lakes.Lake(0, np.arange(2), 0., 0., 5., sink_node_idx=0, outlet_node_idx=0, outlet_target_idx=2)
    supply = np.array([1., 0., 0.])
    climate = lakes.LakeClimate(supply, np.zeros(3), meltwater_m3_per_yr=supply)
    result = lakes.solve_lakes_prognostic(
        [body], z, np.array([0., opening_m, 0.]), 1., climate, terrain, substeps=1,
    )
    ledger = result.ledger
    assert ledger.residual_m3 == pytest.approx(0., abs=1e-6)
    assert ledger.storage_change_m3 == pytest.approx(expected_store, abs=1e-6)
    assert ledger.meltwater_m3 == 1.
    assert ledger.overflow_out_m3 == pytest.approx(1. - expected_store, abs=1e-6)
    assert result.overflow_m3.sum() == pytest.approx(ledger.overflow_out_m3)


def test_rain_and_release_arrive_once_before_river_storage_and_losses():
    ice = np.array([20., 20., 0., 0.])
    ocean = np.array([False, False, False, True])
    neighbors = np.array([[1, 1], [0, 2], [3, 1], [2, 2]])
    bed = np.array([2., 0., 30., 0.])
    targets, levels = h._glacier_water_targets(bed, ice, ice, np.zeros(4, bool), neighbors, np.full(4, -1))
    rain, release = np.array([2., 0., 0., 0.]), np.array([0., 5., 0., 0.])
    source = rain + release
    deposits = h._route_glacier_water_to_margin(source, ice > 0, targets, levels)
    np.testing.assert_array_equal(deposits, [0, 0, 7, 0])
    points = np.vstack((np.eye(3), [-1., 0., 0.]))
    ledger = h._meltwater_source_ledger(
        deposits, np.full(4, 0.1), points, bed, ocean, np.array([-1, -1, 3, -1]),
        np.array([False, False, True, False]), np.ones(4), 100., np.zeros(4, bool),
        input_m3_per_yr=source.sum(),
    )
    assert ledger.input_m3 == 700.
    assert min(ledger.transit_loss_m3, ledger.ocean_export_m3, ledger.river_storage_m3) > 0
    assert ledger.residual_m3 == pytest.approx(0.)

    # On the next interval the retained water is opening inventory, even
    # if the reach dries out and sends all of it on to the sea.
    prior = np.array([0., 0., ledger.river_storage_m3, 0.])
    zeros = np.zeros(4)
    following = h.route_river_reservoirs(
        points, bed, ocean, np.array([-1, -1, 3, -1]), np.zeros(4, bool), zeros, zeros,
        prior, zeros, 100., zeros, zeros,
    ).ledger
    assert following.input_m3 == following.final_storage_m3 == 0.
    assert following.ocean_export_m3 == pytest.approx(ledger.river_storage_m3)
    assert ledger.ocean_export_m3 + ledger.transit_loss_m3 + following.ocean_export_m3 == pytest.approx(700.)
