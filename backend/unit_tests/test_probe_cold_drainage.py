"""Check the offline drainage diagnostic against small routing graphs (#1438)."""
from pathlib import Path
import sys

import numpy as np
import pytest

from app.hydroclimate import eustasy, hydrology as h
from app.world import World
from .quad_fixtures import quad_plate

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "bin" / "debug"))
import probe_cold_drainage as probe


@pytest.mark.parametrize(("fallback", "thawed", "expected", "path"), [
    (1, False, "cycle", [0, 1, 2, 1]),
    (-1, False, "missing", [0, 1, 2]),
    (3, False, "margin", [0, 1, 2, 3]),
    (1, True, "thawed", [0, 1, 2]),
])
def test_follow_cold_surface_through_pit(fallback, thawed, expected, path, monkeypatch):
    # Exercise the historical #1438 control, including its failures.
    monkeypatch.setattr(h, "_fill_cold_depressions", lambda *args: None)
    bed = np.array([3., 2., 1., 30.])
    depth = np.array([20., 20., 20., 0.])
    neighbors = np.array([[1, 3], [0, 2], [1, 3], [2, 0]])
    warm = np.array([False, False, thawed, False])
    ocean = np.zeros(4, bool)
    ground = np.array([1, 2, fallback, -1])
    edges = h._ice_surface_flow_target(bed + depth, neighbors, depth, ground)
    targets, levels = h._glacier_water_targets(bed, depth, depth, warm, neighbors, ground)
    actual, pits, end = probe.walk(0, edges, depth > 0, warm, ocean, bed + depth, neighbors)
    assert (actual, end) == (path, expected)
    assert pits == ({} if thawed else {2: "pit"})
    if expected in ("cycle", "missing"):
        assert np.isinf(levels[:3]).all()
        assert (targets[:3] == -1).all()
    else:
        assert np.isfinite(levels[:3]).all()


def test_ocean_arm_preserves_resolved_marine_sink_and_off_ice_water():
    source = np.array([2., 3., 5., 7.])
    on_ice = np.array([True, True, True, False])
    targets = np.array([-1, -1, 3, -1])
    levels = np.array([np.inf, 1., 2., np.inf])
    deposits, tag = probe.partition(source, on_ice, targets, levels, True)
    np.testing.assert_array_equal(deposits, [0, 3, 0, 12])
    np.testing.assert_array_equal(tag, [2, 0, 0, 0])


def test_tag_keeps_direct_ocean_credit_separate():
    points = np.eye(3)
    ocean = np.array([False, False, True])
    args = (np.array([5., 2., 7.]), np.full(3, 0.1), points, np.array([3., 2., 0.]),
            ocean, np.array([1, -1, -1]), np.array([True, False, False]), np.ones(3),
            100, np.array([False, True, False]))
    total = h._meltwater_source_ledger(*args, ocean_source_m3_per_yr=7, input_m3_per_yr=14)
    budget, settled, cycles = probe.split_ledger(args, np.array([3., 0., 1.]), total)
    assert budget["input"] * probe.KM3 == pytest.approx(400)
    assert budget["ocean_export"] * probe.KM3 == pytest.approx(100)
    assert 0 < settled[1] < 270
    assert cycles == 0


def test_scoped_hooks_restore_on_failure():
    original = h._route_glacier_water_to_margin

    def fail():
        raise RuntimeError("interrupted solve")

    with pytest.raises(RuntimeError, match="interrupted solve"):
        probe.observe(fail, None, 100, False)
    assert h._route_glacier_water_to_margin is original


@pytest.mark.usefixtures("march_glaciers")
def test_ocean_arm_accounts_for_only_unresolved_input(monkeypatch):
    # Force a closed ice graph while running the real rain, river and lake solves.
    def closed(bed, *args, **kwargs):
        return np.full(len(bed), -1), np.full(len(bed), np.inf)

    monkeypatch.setattr(h, "_glacier_water_targets", closed)
    plate = quad_plate(0, "continental", columns=np.arange(12) - 6,
                       elevation=np.linspace(400., 100., 12), glacier_depth=np.full(12, 200.))
    world = World(seed=0, plates=[plate], sea_level_m=0.0)
    world.simulate_glacier_march = True

    def solve():
        return h.compute_hydrology(world, np.full(12, 200.), np.full(12, -1.), years=100,
                                   seasonal_amplitude_at_nodes=np.full(12, 10.))

    hydro, row = probe.observe(solve, eustasy.hypsometry(world)[1], 100, False)
    assert row["diverted"] == pytest.approx(sum(p["rain"] + p["release"] for p in row["paths"]))
    assert row["diverted"] < row["rain"] + row["release"]
    assert row["diverted"] > 0
    assert hydro.glacier_meltwater_ledger.residual_m3 / probe.KM3 == pytest.approx(row["diverted"])


def test_overflow_decreases_stay_separate_and_unlocated_is_part_of_ocean():
    net = dict(points=np.eye(3), elevation=np.array([2., 1., 0.]), ocean=np.array([False, False, True]),
               targets=np.array([1, -1, -1]), reach=np.array([True, False, False]),
               overflow=np.array([9., 0., 1.]), loss=np.full(3, 0.1), q=np.ones(3), years=100, radius=6371e3)
    delta = probe.overflow_delta(net, np.array([6., 0., 3.]))
    up, down = delta["increase"], delta["decrease"]
    assert down["ocean"] * probe.KM3 == pytest.approx(200)
    assert down["unlocated"] == 0
    assert 0 < up["unlocated"] == up["ocean"]
    assert (up["loss"] + up["storage"] + up["ocean"]) * probe.KM3 == pytest.approx(300)


def test_flat_marine_ice_with_no_lower_neighbor_is_an_exit():
    path, pits, end = probe.walk(0, np.array([-1, -1]), np.ones(2, bool), np.zeros(2, bool),
                                  np.array([True, False]), np.ones(2), np.array([[1], [0]]))
    assert (path, pits, end) == ([0], {0: "flat"}, "marine")


def test_two_cell_reduction_of_92849_to_92913():
    # Keep the measured surface ordering and the two actual fallback targets.
    bed = np.array([41.20063, 53.76644])
    thickness = np.array([595.59868, 515.01764]) - bed
    depth = np.array([309.07849, 89.51805]) - bed
    neighbors = np.array([[1], [0]])
    ground = np.array([1, -1])
    cold = np.zeros(2, bool)
    edges = h._ice_surface_flow_target(bed + thickness, neighbors, depth, ground)
    np.testing.assert_array_equal(edges, [1, -1])
    targets, levels = h._glacier_water_targets(bed, thickness, depth, cold, neighbors, ground)
    assert np.isinf(levels).all()
    np.testing.assert_array_equal(targets, [-1, -1])
    deposits, tag = probe.partition(np.array([1., 0.]), ~cold, targets, levels, False)
    np.testing.assert_array_equal(deposits, [1., 0.])
    np.testing.assert_array_equal(tag, deposits)


def test_only_ice_covered_pass_through_has_known_tagged_overflow():
    net = dict(points=np.eye(3), elevation=np.array([2., 1., 0.]), ocean=np.array([False, False, True]),
               targets=np.array([1, -1, -1]), reach=np.zeros(3, bool), overflow=np.array([0., 0., 3.]),
               loss=np.zeros(3), q=np.ones(3), years=100, radius=6371e3)
    body = dict(ice_only=True, external=300e-9, tagged=200e-9, transfers=[[None, 2, 300e-9]])
    actual = probe.ice_only_export(net, [body, dict(body, ice_only=False)])
    assert actual["ocean"] == pytest.approx(200e-9)
    with pytest.raises(ValueError, match="ice-only"):
        probe.ice_only_export(net, [dict(body, transfers=[[5, 2, 300e-9]])])


def test_spill_exists_but_covered_sink_cannot_reach_rim():
    elevation = np.array([20., 30., 0.])
    ocean = np.array([False, False, True])
    neighbors = np.array([[1], [2], [1]])
    filled = np.array([35., 30., 0.])
    spill = np.array([1, -1, -1])
    zero = np.zeros(3)
    args = (elevation, ocean, neighbors, zero, filled, spill, zero)
    ground, redirects = h._compute_flow_direction(*args)
    assert ground[0] == -1 and not redirects[0]
    cells = {0: {"low": "pit"}}
    probe.spill_gates(cells, args, ~ocean, np.array([np.inf, 30., np.inf]))
    assert cells[0]["spill"] == 1 and cells[0]["spill_resolved"]
    full, redirects = h._compute_flow_direction(*args[:3], np.array([15., 0., 0.]), *args[4:])
    assert full[0] == 1 and redirects[0]


def test_compare_rejects_late_cycle():
    first = dict(cells={"1": dict(low="pit", warm=False)},
                 paths=[dict(node=1, path=[1], end="missing")])
    later = dict(first, paths=[dict(node=1, path=[1, 1], end="cycle")])
    with pytest.raises(ValueError, match="ending"):
        probe.check_paths([first, later], first)


@pytest.mark.parametrize("change", ["sources", "warm", "flat", "terminal", "extra_pit"])
def test_compare_rejects_changed_ice_obstruction(change):
    def interval():
        return dict(cells={"1": dict(low=None, warm=False), "2": dict(low="pit", warm=False)},
                    paths=[dict(node=1, path=[1, 2], end="missing")])

    first, later = interval(), interval()
    if change == "sources":
        later["paths"][0]["node"] = 2
    elif change == "terminal":
        later["paths"][0]["path"] = [1]
    else:
        later["cells"]["1"].update({"warm": dict(warm=True), "flat": dict(low="flat"),
                                     "extra_pit": dict(low="pit")}[change])
    with pytest.raises(ValueError):
        probe.check_paths([first, later], first)


def test_reference_uses_archived_precision_and_rejects_changed_drainage(tmp_path):
    import json

    row = dict(level=1.123451, ice=5., other=3., liquid=7.)
    run = dict(years=250, ppm=400, sha256="save", opening=row,
               steps=[dict(row, year=250, unresolved=3.2111)])
    old = dict(level_m=1.12345, ice_we_km3=5., other_km3=3., ocean_km3=7.)
    reference = dict(sha256="save", opening=old,
                     steps=[dict(old, year=250, unresolved_drainage_km3=3.211)])
    (tmp_path / "run-250-400.json").write_text(json.dumps(reference))
    probe.verify_control(run, tmp_path)
    run["steps"][0]["unresolved"] += 0.001
    with pytest.raises(ValueError, match="drainage"):
        probe.verify_control(run, tmp_path)


def test_receivers_measure_only_exposed_opening_columns(monkeypatch):
    from types import SimpleNamespace

    body = SimpleNamespace(members=np.arange(3), lake_id=42, max_depth=60.)
    monkeypatch.setattr(probe.lakes, "governing_bodies", lambda *args: [body])
    terrain = probe.lakes.CellHypsometry(np.array([10., 50., 55.]), np.ones(3), np.zeros(3), 1.,
                                         glacier_mask=np.array([True, False, False]))
    trace = SimpleNamespace(transfers=[], external_supply_m3=np.array([100., 0., 0.]))
    args = (None, terrain.elevation, np.array([3., 10., 5.]), 100, None, terrain)
    result, = probe.receivers(args, trace, np.array([80., 0., 0.]))
    assert result["wet_levels_m"] == [60., 60.]
    assert result["rim_m"] == 60.
    assert not result["ice_only"]
