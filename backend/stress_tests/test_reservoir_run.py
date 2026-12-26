"""Check scenario isolation with real climate and hydrology solves (#1340)."""

from functools import partialmethod

from app import persistence
from app.hydroclimate import hydrology, reservoir_run as rr
from app.world import World, generate_world


def test_scenario_order_does_not_change_a_result(monkeypatch):
    # Keep the original unit trajectory through generation and every step/pass (#1340).
    monkeypatch.setattr(World, "__init__", partialmethod(World.__init__, simulate_climate_biomes=False))
    monkeypatch.setattr(hydrology, "MARCH_GLACIERS", False)
    monkeypatch.setattr(hydrology, "SUBSTEP_LAKES", False)
    small_world_bytes = persistence.save_world_bytes(generate_world(seed=3, num_plates=8))
    first = rr.run_scenario(small_world_bytes, 0.0, longer_years=None, max_passes=3)
    rr.run_scenario(small_world_bytes, 4.0, longer_years=None, max_passes=3)
    again = rr.run_scenario(small_world_bytes, 0.0, longer_years=None, max_passes=3)
    for key in rr.ROW_KEYS:
        assert first.rows[key].status == again.rows[key].status
        assert first.rows[key].residence_years == again.rows[key].residence_years
    assert first.converged == again.converged
    if not first.converged:
        # The public rows can both have a withheld (None) residence time.
        for key in rr.ROW_KEYS:
            before = first.passes[-1].rows[key]
            after = again.passes[-1].rows[key]
            assert before.status == after.status
            assert before.residence_years == after.residence_years
