"""Glacier diagnostics pair the opening flotation state with the whole-step ledger."""

from pathlib import Path
from types import SimpleNamespace

import numpy as np

from app.hydroclimate import ice_sheet


def test_release_report_retains_only_the_first_substep_of_each_step(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "bin" / "debug"))
    import measure_glacier_release as report

    points = np.array([[1.0, 0.0, 0.0]])
    ocean = np.array([True])
    ice = SimpleNamespace(ledger=ice_sheet.IceLedger(), calved_m3=np.zeros(1), bodies=[])
    hydro = SimpleNamespace(ice=ice, points=points, is_ocean=ocean)
    world = SimpleNamespace(ice_age_period_years=0.0, sea_level_m=0.0, hydrology_cache=hydro)
    result = {}

    def solve(*args):
        pass

    def replay(world, args, result, snapshot, after_step, close_window):
        for depth in (10.0, 4.0):
            for opening in (depth, 0.0):
                ice_sheet.step_ice(
                    points, None, np.array([2.0]), np.array([-100.0]), np.zeros(1), 0.0,
                    np.array([opening]), None, None, ocean, 250.0,
                )
            ice.calved_m3[0] = 2.0 * depth
            ice.ledger = ice_sheet.IceLedger(opening_m3=2.0 * depth, calved_m3=2.0 * depth)
            after_step(0.0)

    monkeypatch.setattr(report, "parse_replay_args", lambda *_: SimpleNamespace(keep_ice_ages=True))
    monkeypatch.setattr(report, "load_replay", lambda args, issue: (world, result))
    monkeypatch.setattr(report, "run_replay", replay)
    monkeypatch.setattr(ice_sheet, "step_ice", solve)
    report.main()
    assert ice_sheet.step_ice is solve
    assert [row["stray_anatomy"]["ungrounded_m3"] for row in result["steps"]] == [20.0, 8.0]
    assert all(row["final_substep_largest_bodies_calved_m3"] == [] for row in result["steps"])
