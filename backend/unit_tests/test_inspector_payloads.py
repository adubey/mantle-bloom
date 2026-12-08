"""Direct contract tests for production inspector payload builders."""

import numpy as np
import pytest

from app import hydro_inspector
from app.hydroclimate import hydrology, lakes
from .river_fixtures import spill_hop_fields


def test_river_summary_draws_a_spill_hop_along_neighbour_edges():
    # Issue #520: the River Inspector's segments follow sink 2's spill path over the dry basin,
    # not one straight segment from the sink to node 6 beyond the rim.
    fields = spill_hop_fields(lake_m=0.0)
    (river,) = hydrology.group_rivers(fields)

    summary = hydro_inspector.river_summary(fields, river, 0)

    step = float(np.linalg.norm(fields.points[1] - fields.points[0]))
    lengths = [np.linalg.norm(np.subtract(b, a)) for a, b in summary["segments"]]
    assert len(lengths) == 7
    assert max(lengths) == pytest.approx(step, rel=1e-3)


def test_lake_summary_floor_is_the_lowest_ground_under_sub_cell_relief():
    # Issue #344: a one-cell lake wet only in its cell's low ground (relief 20 m about a
    # 180.17 m mean) has its surface below the cell mean. The reported floor is that low
    # ground, the level the lake model holds no water at, so it's never above the water.
    import types

    elevation = np.array([180.17, 185.0, 186.0])
    hyps = lakes.CellHypsometry(
        elevation, np.full(3, 1.0e9), np.array([20.0, 0.0, 0.0]), 1.0e9
    )
    members = np.array([0], dtype=np.int64)
    water = 179.32
    lake_depth = np.zeros(3)
    lake_depth[0] = hyps.mean_depth(water, members)[0]
    assert lake_depth[0] > hydrology.LAKE_MIN_VISIBLE_DEPTH_M
    lake = lakes.Lake(
        lake_id=0,
        members=members,
        floor_elevation=180.17,
        min_depth=180.17,
        max_depth=180.34,
        outlet_node_idx=0,
        current_water_elevation=water,
        sink_node_idx=0,
    )
    fields = types.SimpleNamespace(
        elevation=elevation, lake_depth=lake_depth, points=np.eye(3), hypsometry=hyps
    )

    out = hydro_inspector.lake_basin_summary(fields, lake, 0, [], {}, is_lake=True)

    assert out["water_elevation_m"] == pytest.approx(water)
    assert out["floor_elevation_m"] == pytest.approx(160.17)
    assert (
        out["floor_elevation_m"]
        <= out["water_elevation_m"]
        <= out["outlet_elevation_m"]
    )


def test_lake_summary_reports_a_spill_only_while_the_lake_holds_water():
    # A two-node basin (floor 0, rim member 1) spilling over its own rim toward node 2, as
    # test_hydrology.py's spilling-rim case leaves it after compute_hydrology (#506). The
    # payload reads the rim and the spill off the solved Lake (#1184 moved this check here).
    import types

    elevation = np.array([50.0, 210.0, 200.0])
    lake = lakes.Lake(
        lake_id=0,
        members=np.array([0, 1], dtype=np.int64),
        floor_elevation=50.0,
        min_depth=50.0,
        max_depth=210.0,
        outlet_node_idx=1,
        current_water_elevation=215.0,
        is_spilling=True,
        sink_node_idx=0,
        outlet_target_idx=2,
    )
    points = np.eye(3)
    wet = types.SimpleNamespace(
        elevation=elevation, lake_depth=np.array([165.0, 5.0, 0.0]), points=points, hypsometry=None
    )

    out = hydro_inspector.lake_basin_summary(wet, lake, 0, [], {}, is_lake=True)

    assert out["is_spilling"]
    assert out["outlet_elevation_m"] == pytest.approx(210.0)
    assert out["outlet_xyz"] == hydro_inspector._round_coords(points[1])
    assert out["member_count"] == 2
    # No river has formed at the spill target yet, so there is no outflow to show.
    assert out["outflow_river"] is None

    dry = types.SimpleNamespace(elevation=elevation, lake_depth=np.zeros(3), points=points, hypsometry=None)
    dry_out = hydro_inspector.lake_basin_summary(dry, lake, 0, [], {}, is_lake=True)
    assert not dry_out["is_spilling"]
    assert dry_out["water_elevation_m"] is None
