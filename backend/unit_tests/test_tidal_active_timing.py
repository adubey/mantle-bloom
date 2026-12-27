"""The timing comparator must not pass on reports it cannot pair or trust (#1288)."""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "bin" / "debug"))
import tidal_active_timing  # noqa: E402

from app.world import World  # noqa: E402


def _report(seconds=1.0, digest="a", iqr=0.0, indices=(32, 256), repeat=1):
    return {"rows": [{"save_sha256": digest, "tidal_index": index, "climate_density": density,
                      "median_seconds": seconds, "relative_iqr": iqr}
                     for index in indices for density in (1.0, 4.0)] * repeat}


def test_compare_gates_the_ratio_and_rejects_reports_it_cannot_pair_or_trust():
    compare = tidal_active_timing.compare
    assert compare(_report(), _report(1.1))["pass"]
    assert not compare(_report(), _report(2.0))["pass"]
    assert not compare(_report(), _report(repeat=2))["pass"]
    assert not compare(_report(indices=()), _report(indices=()))["pass"]
    assert not compare(_report(), _report(digest="b"))["pass"]  # same name, other world
    assert not compare(_report(indices=(32,)), _report(indices=(32,)))["pass"]  # both omit T=256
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
