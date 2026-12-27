"""The timing comparator must not pass on reports it cannot pair or trust (#1288)."""

from pathlib import Path
import sys
from types import SimpleNamespace

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "bin" / "debug"))
import tidal_active_timing  # noqa: E402
import tidal_integration_probe  # noqa: E402

from app.world import World  # noqa: E402


def _report(seconds=1.0, digest="a", iqr=0.0, indices=(32, 256), repeat=1, samples=5):
    return {"rows": [{"save_sha256": digest, "tidal_index": index, "climate_density": density,
                      "median_seconds": seconds, "relative_iqr": iqr, "seconds": [seconds] * samples}
                     for index in indices for density in (1.0, 4.0)] * repeat}


def test_compare_gates_the_ratio_and_rejects_reports_it_cannot_pair_or_trust():
    compare = tidal_active_timing.compare
    assert compare(_report(), _report(1.1))["pass"]
    assert not compare(_report(), _report(2.0))["pass"]
    assert not compare(_report(), _report(repeat=2))["pass"]
    assert not compare(_report(indices=()), _report(indices=()))["pass"]
    assert not compare(_report(), _report(digest="b"))["pass"]  # same name, other world
    assert not compare(_report(indices=(32,)), _report(indices=(32,)))["pass"]  # both omit T=256
    assert not compare(_report(samples=1), _report(samples=1))["pass"]
    noisy = compare(_report(), _report(iqr=0.2))
    assert noisy["needs_repeat"] and not noisy["pass"]


def test_active_forcing_moves_the_ocean_volume_with_the_water_inventory(monkeypatch):
    from app import persistence
    from app.hydroclimate import eustasy

    edits = []
    monkeypatch.setattr(persistence, "load_world_bytes", lambda _data: World(seed=1))
    monkeypatch.setattr(eustasy, "set_water_inventory_multiplier",
                        lambda world, value, **_kw: edits.append(value))
    tidal_active_timing.active_world(b"", 256)
    assert edits == [5.0]


def test_integration_probe_rejects_an_inert_anchor_and_a_noisy_arm():
    cooling = {f"T={t}": value for t, value in zip((1, 2, 4, 256), (0.0, 0.5, 1.0, 1.5), strict=True)}
    assert all(tidal_integration_probe.ordering_checks(cooling).values())
    assert not tidal_integration_probe.ordering_checks({**cooling, "T=2": 0.0})["every_active_anchor_cools"]

    quiet = [1.0] * 5
    assert all(tidal_integration_probe.timing_checks({1.0: quiet, 256.0: quiet})[2].values())
    checks = tidal_integration_probe.timing_checks({1.0: quiet, 256.0: [0.5, 1.0, 1.0, 1.5, 1.6]})[2]
    assert checks["T=256_within_1_15x"] and not checks["T=256_quiet"]


def test_integration_probe_rejects_momentum_that_moved_with_the_tides():
    fields = ("eta_m", "u_n", "u_east", "u_north", "u_surf_east", "u_surf_north", "upwelling_m_s", "divergence_s")
    control = SimpleNamespace(**{name: np.zeros(3) for name in fields})
    same = tidal_integration_probe.same_momentum
    assert same(control, control)
    for name in fields:
        assert not same(SimpleNamespace(**{**vars(control), name: np.array([0.0, 1e-12, 0.0])}), control), name
    missing = SimpleNamespace(**{**vars(control), "u_surf_east": None})
    assert not same(missing, missing)


def test_integration_probe_rejects_a_single_impossible_cell():
    within = tidal_integration_probe.within_sources
    sources = (np.full(4, 20.0), np.full(4, 11.0))
    assert within(np.array([20.0, 15.0, 11.0, 12.0]), sources)
    for bad in (-300.0, 20.1, 20.0 + 5e-11, np.nan):
        assert not within(np.array([20.0, 15.0, bad, 12.0]), sources), bad

    ocean_cells = np.array([True, True, False])
    fields = SimpleNamespace(is_ocean=ocean_cells, ocean_temperature_c=np.array([10.0, 5.0, np.nan]))
    assert tidal_integration_probe.above_absolute_zero(fields)  # land is not an ocean temperature
    fields.ocean_temperature_c = np.array([10.0, -300.0, 0.0])
    assert not tidal_integration_probe.above_absolute_zero(fields)


def test_integration_probe_checks_moisture_and_reports_the_whole_eligible_response():
    valid = tidal_integration_probe.valid_moisture
    assert valid(SimpleNamespace(humidity_g_kg=np.ones(2), precipitation_mm=np.ones(2)))
    assert not valid(SimpleNamespace(humidity_g_kg=np.ones(2), precipitation_mm=np.array([1.0, -1.0])))

    states = {1.0: np.full(3, 10.0), 8.0: np.array([9.0, 9.0, 12.0])}
    response = tidal_integration_probe.eligible_response(states, np.ones(3, dtype=bool), np.ones(3))
    assert response["eligible_cooling_k"]["T=8"] == 0.0
    assert np.isclose(response["eligible_abs_change_k"]["T=8"], 4.0 / 3.0)
