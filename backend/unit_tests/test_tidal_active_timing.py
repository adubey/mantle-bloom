"""The timing comparator must not pass on reports it cannot pair (#1288)."""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "bin" / "debug"))
import tidal_active_timing  # noqa: E402


def _report(*seconds, digest="a"):
    return {"rows": [{"save": "start.bloom", "save_sha256": digest, "tidal_index": 32,
                      "climate_density": 1.0, "median_s": s} for s in seconds]}


def test_compare_gates_the_ratio_and_rejects_unpairable_arms():
    compare = tidal_active_timing.compare
    assert compare(_report(1.0), _report(1.1))["pass"]
    assert not compare(_report(1.0), _report(2.0))["pass"]
    assert not compare(_report(1.0), _report(2.0, 1.0))["pass"]  # a repeated row hid the slow one
    assert not compare(_report(), _report())["pass"]
    assert not compare(_report(1.0), _report(1.0, digest="b"))["pass"]  # same name, other world
