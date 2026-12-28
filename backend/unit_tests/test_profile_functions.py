"""Check profiling arithmetic without depending on machine speed."""

from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture
def profiler(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "bin" / "debug"))
    import profile_functions

    return profile_functions


def test_function_report_distinguishes_calls_from_steps(profiler, monkeypatch, capsys):
    stats = SimpleNamespace(total_tt=10.0, stats={
        ("example.py", 1, "parent"): (2, 2, 0.01, 6.0, {}),
        ("example.py", 2, "child"): (3, 8, 4.0, 5.0, {}),
        ("example.py", 3, "tiny"): (1, 1, 0.01, 0.01, {}),
    })
    monkeypatch.setattr(profiler.pstats, "Stats", lambda _: stats)
    profiler.report("step", None, 2)
    rows = [line.split() for line in capsys.readouterr().out.splitlines() if "example.py" in line]
    assert [row[-1] for row in rows] == ["example.py:2(child)", "example.py:1(parent)"]
    # Eight total calls, 4 s self, 40% of the profile, 2 s per step, 0.5 s per call, 5 s inclusive.
    assert list(map(float, rows[0][:6])) == [8, 4, 40, 2000, 500, 5]


def test_worker_time_counts_overlapping_intervals_once(profiler, capsys):
    # Completion order can differ from start order for parallel seasons.
    profiler.report_workers([(2, 4), (1, 3), (7, 8), (6, 9)])
    assert "4 calls, 8.0000 worker s, 6.0000 elapsed s" in capsys.readouterr().out
