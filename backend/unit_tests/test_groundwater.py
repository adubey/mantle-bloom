"""Groundwater bypass (#1285): emergence nodes and volume relocation, on hand-built forests."""

from types import SimpleNamespace

import numpy as np
import pytest
from app.hydroclimate import groundwater


def _root(members, target):
    return SimpleNamespace(members=np.asarray(members, dtype=np.int64), outlet_target_idx=target)


def test_pit_catchment_emerges_at_the_root_outlet_target():
    is_ocean = np.zeros(8, dtype=bool)
    emergence = groundwater.groundwater_emergence([_root([4, 5, 6], 2)], is_ocean)
    assert emergence.tolist() == [0, 1, 2, 3, 2, 2, 2, 7]


def test_clean_land_and_ocean_emerge_at_themselves():
    is_ocean = np.array([True, True, False, False])
    emergence = groundwater.groundwater_emergence([], is_ocean)
    assert emergence.tolist() == [0, 1, 2, 3]


def test_root_without_an_outlet_keeps_its_water():
    is_ocean = np.zeros(5, dtype=bool)
    emergence = groundwater.groundwater_emergence([_root([2, 3], -1)], is_ocean)
    assert emergence.tolist() == [0, 1, 2, 3, 4]


def test_rim_opening_onto_the_sea_emerges_at_the_ocean_node():
    is_ocean = np.array([True, False, False, False])
    emergence = groundwater.groundwater_emergence([_root([2, 3], 0)], is_ocean)
    assert emergence[2] == 0 and emergence[3] == 0


def test_reach_cut_off_keeps_far_water():
    # Three points on the equator of a 1000 km planet, 0.01 rad apart: 10 km and 20 km from node 0.
    angles = np.array([0.0, 0.01, 0.02])
    points = np.stack([np.cos(angles), np.sin(angles), np.zeros(3)], axis=1)
    is_ocean = np.zeros(3, dtype=bool)
    forest = [_root([1, 2], 0)]
    near = groundwater.groundwater_emergence(forest, is_ocean, points, 15.0, 1.0e6)
    assert near.tolist() == [0, 0, 2]
    unlimited = groundwater.groundwater_emergence(forest, is_ocean, points, None, 1.0e6)
    assert unlimited.tolist() == [0, 0, 0]


def test_relocation_conserves_volume():
    rng = np.random.default_rng(3)
    runoff = rng.uniform(1.0, 5.0, 9) * 1e9
    is_ocean = np.zeros(9, dtype=bool)
    is_ocean[0] = True
    runoff[0] = 0.0
    emergence = groundwater.groundwater_emergence([_root([5, 6, 7], 3), _root([8], 0)], is_ocean)
    result = groundwater.relocate_groundwater(runoff, 0.6, emergence, is_ocean)
    assert result.conservation_error <= 1e-12
    assert result.runoff_m3[[5, 6, 7]] == pytest.approx(0.4 * runoff[[5, 6, 7]])
    assert result.runoff_m3[3] == pytest.approx(runoff[3] + 0.6 * runoff[[5, 6, 7]].sum())


def test_ocean_bound_volume_is_reported_not_lost():
    runoff = np.array([0.0, 0.0, 10.0, 20.0])
    is_ocean = np.array([True, False, False, False])
    emergence = groundwater.groundwater_emergence([_root([2, 3], 0)], is_ocean)
    result = groundwater.relocate_groundwater(runoff, 0.5, emergence, is_ocean)
    assert result.to_ocean_m3[0] == pytest.approx(15.0)
    assert result.to_ocean_total_m3 == pytest.approx(15.0)
    assert result.runoff_m3.tolist() == [0.0, 0.0, 5.0, 10.0]
    assert result.runoff_m3.sum() + result.to_ocean_m3.sum() == pytest.approx(runoff.sum())


def test_chained_roots_emerge_outside_every_catchment():
    # Root A's outlet target (node 3) lies inside root B's catchment, whose own outlet is node 1:
    # groundwater must reach node 1, not pool at node 3 (which drains into B's closed basin).
    is_ocean = np.array([True, False, False, False, False])
    forest = [_root([2, 3], 1), _root([4], 3)]
    emergence = groundwater.groundwater_emergence(forest, is_ocean)
    assert emergence.tolist() == [0, 1, 1, 1, 1]
    result = groundwater.relocate_groundwater(np.array([0.0, 0.0, 0.0, 0.0, 10.0]), 1.0, emergence, is_ocean)
    assert result.runoff_m3[1] == pytest.approx(10.0) and result.runoff_m3[3] == 0.0


def test_out_of_range_share_is_rejected():
    for share in (-0.1, 1.5):
        with pytest.raises(ValueError):
            groundwater.relocate_groundwater(np.ones(3), share, np.arange(3), np.zeros(3, dtype=bool))


def test_zero_share_returns_the_input_unchanged():
    runoff = np.array([0.0, 3.0, 4.0])
    is_ocean = np.array([True, False, False])
    emergence = groundwater.groundwater_emergence([_root([1, 2], 0)], is_ocean)
    result = groundwater.relocate_groundwater(runoff, 0.0, emergence, is_ocean)
    assert np.array_equal(result.runoff_m3, runoff)
    assert result.moved_m3 == 0.0 and result.to_ocean_total_m3 == 0.0
