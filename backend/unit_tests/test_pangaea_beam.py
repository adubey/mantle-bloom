"""Small invariants of the guided Pangaea comparison (#1191)."""

import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "bin/debug"))

import pangaea_beam as beam
from pangaea_score import PLATE_GRID, boundary_f1, transitions


def test_beam_keeps_two_best_cumulative_histories_and_breaks_ties_by_path():
    rows = [dict(path="CA", loss=0.1, total=1.5), dict(path="BA", loss=0.4, total=0.7),
            dict(path="AB", loss=0.5, total=0.7)]
    assert [row["path"] for row in beam.select(rows)] == ["AB", "BA"]


def test_goal_takes_short_arc_in_cm_per_year_including_cap_and_zero_motion():
    start = np.array([[-1, 0, 0], [1, 0, 0], [1, 0, 0]])
    goal = np.array([[-np.cos(0.01), -np.sin(0.01), 0], [0, 1, 0], [1, 0, 0]])
    np.testing.assert_allclose(beam.target_velocity(start, goal),
                               [[0, -0.6371, 0], [0, 15, 0], [0, 0, 0]], atol=1e-10)


def test_boundary_edges_wrap_only_longitude_and_ignore_gaps():
    ids = np.array([[0, 0, 1], [0, 0, 1], [2, 2, -1]])
    points, _ = transitions(ids, PLATE_GRID[:3, :3])
    # Two boundaries in longitude in each of the first two rows plus two in latitude.
    assert len(points) == 6


def test_boundary_score_ignores_plate_labels_and_penalizes_extra_boundaries():
    ids = np.zeros(PLATE_GRID.shape[:2], dtype=int)
    ids[:, 180:] = 1
    ids[35, 100] = -1
    model = np.where(ids == 1, 3, 2)
    assert boundary_f1(model, ids) == pytest.approx(1)
    model[:, 60:100] = 4
    assert 0 < boundary_f1(model, ids) < 1


def test_capacity_resets_relative_to_start_instead_of_compounding():
    world = SimpleNamespace(rift_line_params={"k_cap": 4.0})
    weights = np.zeros(len(beam.CENTERS))
    for _ in range(2):
        defer, peak = beam.configure(world, "B", weights, 0.25)
    assert world.rift_line_params["k_cap"] == 0.5
    assert peak == 0 and not defer


@pytest.mark.parametrize("defer", [False, True])
def test_deferral_keeps_collision_clock_and_restores_original_draw(monkeypatch, defer):
    world = SimpleNamespace(elapsed_years=0, merged=[])
    calls = []

    def draw(w, years):
        calls.append(w.elapsed_years)
        return [(2, 13)] if w.elapsed_years == 2e6 else []

    def advance(w, points):
        w.elapsed_years += 1e6
        w.merged.extend(beam.merge_split.update_collision_progress(w, 1e6))
        return points

    monkeypatch.setattr(beam.merge_split, "update_collision_progress", draw)
    monkeypatch.setattr(beam, "advance", advance)
    _, withheld = beam.evolve(world, None, defer)
    assert len(calls) == 10 and beam.merge_split.update_collision_progress is draw
    assert world.merged == ([] if defer else [(2, 13)])
    assert withheld == ([[2, 2, 13]] if defer else [])


def test_beam_only_extends_manifest_with_additional_ages(tmp_path):
    manifest = tmp_path / "config.json"
    old = dict(actions=beam.ACTIONS, sha256={"owners-150.npz": "old"})
    new = dict(actions=beam.ACTIONS, sha256={"owners-150.npz": "old", "owners-0.npz": "new"})
    beam.extend_manifest(manifest, old)
    beam.extend_manifest(manifest, new)
    saved = manifest.read_bytes()
    for bad in (old, dict(new, actions={}), dict(new, sha256={**new["sha256"], "owners-150.npz": "changed"})):
        with pytest.raises(ValueError, match="different inputs"):
            beam.extend_manifest(manifest, bad)
        assert manifest.read_bytes() == saved


def test_complete_history_can_descend_from_second_survivor_at_150_ma(tmp_path):
    from pangaea_beam_report import read_steps

    parents = {"": 0}
    for i in range(1, 21):
        rows = []
        for parent, total in parents.items():
            for choice, loss in zip("ABC", [0, 1, 2], strict=True):
                # Only after the original stopping point does the first survivor lose.
                cost = loss + (10 if i == 6 and parent == "AAAAA" else 0)
                rows.append(dict(path=parent + choice, age_ma=200 - 10*i, loss=cost, total=total + cost))
        parents = {r["path"]: r["total"] for r in beam.select(rows)}
        beam.write_json(tmp_path / f"step-{i}.json", dict(candidates=rows, kept=list(parents),
                                                      free={"age_ma": 200 - 10*i}))
    assert read_steps(tmp_path, 5)[1] == "AAAAA"
    steps, winner = read_steps(tmp_path, 20)
    assert steps[-1]["free"]["age_ma"] == 0
    assert winner == "AAAAB" + "A" * 15


def test_replay_rejects_short_reference_series_before_stepping(tmp_path):
    path = tmp_path / "plan.json"
    beam.write_json(path, dict(winner="C" * 20, steps=[{}] * 20))
    with pytest.raises(ValueError, match="through"):
        beam.replay(path, None, np.zeros((6, 1, 3)), tmp_path, tmp_path, 0.2, False)


def test_failed_solve_is_logged_and_cannot_displace_scored_sibling(monkeypatch):
    def failed(*args):
        raise np.linalg.LinAlgError("SVD did not converge")

    monkeypatch.setattr(beam, "branch", failed)
    child = beam.try_child(None, None, {"path": "C" * 18}, "B", None, None, None, None, None)
    assert child["age_ma"] == 10 and child["failure"] == "SVD did not converge"
    assert "loss" not in child and "total" not in child
    first, second = dict(path="A", total=1.0), dict(path="B", total=2.0)
    assert beam.select([second, child, first]) == [first, second]
    with pytest.raises(ValueError, match="Too few"):
        beam.select([first, child])


def test_unexpected_candidate_errors_stop_search(monkeypatch):
    def invalid(*args):
        raise ValueError("Slab ledger failed")

    monkeypatch.setattr(beam, "branch", invalid)
    with pytest.raises(ValueError, match="Slab ledger"):
        beam.try_child(None, None, {"path": ""}, "A", None, None, None, None, None)
