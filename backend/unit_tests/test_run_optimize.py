"""Batch scoring in bin/debug/run_optimize.py, without running worlds (#1459)."""

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock

import numpy as np
import pytest

from app.optimize import EvaluationCache, Parameter, ParameterSpace


@pytest.fixture
def runner(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "bin" / "debug"))
    import run_optimize

    # Use local jobs so the test controls result delivery without timing races.
    monkeypatch.setattr(run_optimize, "ProcessPoolExecutor", lambda **kw: ThreadPoolExecutor(kw["max_workers"]))
    return run_optimize


@pytest.mark.parametrize(
    "completion_order, cached",
    [
        pytest.param((3, 2, 1, 0), False, id="reversed"),
        pytest.param((0, 2, 1, 3), False, id="interleaved"),
        pytest.param((1, 2, 0), True, id="second-config-cache-hit"),
    ],
)
def test_gp_tells_each_proposal_its_own_seed_mean(runner, monkeypatch, tmp_path, completion_order, cached):
    args = runner.parse_args(["--budget", "4", "--out", str(tmp_path / "arms.jsonl")])
    space = ParameterSpace([Parameter("x", 0.0, 1.0)])
    controls = runner.Controls()
    trunks = {1: b"a", 2: b"b"}
    cache = EvaluationCache()
    if cached:
        hit = runner.make_payload(
            trunks, 1, {"x": 0.75}, {}, args.mode, controls.horizon_years, controls, (args.objective, args.target)
        )
        cache.store(hit["key"], 9.0)

    def evaluate(payload):
        scores = {0.25: {1: 1.0, 2: 3.0}, 0.75: {1: 9.0, 2: 11.0}}
        return {"objective_value": scores[payload["values"]["x"]][payload["seed"]]}

    def complete(futures):
        submitted = list(futures)
        assert len(submitted) == len(completion_order)
        return (submitted[i] for i in completion_order)

    tell = Mock()
    monkeypatch.setattr(runner.AskTellOptimizer, "ask", Mock(return_value=np.array([[0.25], [0.75]])))
    monkeypatch.setattr(runner.AskTellOptimizer, "tell", tell)
    monkeypatch.setattr(runner, "evaluate_arm_job", evaluate)
    monkeypatch.setattr(runner, "as_completed", complete)

    history = runner.optimize_gp(space, {}, trunks, [1, 2], controls, args, cache)

    assert [(unit.item(), score) for (unit, score), _ in tell.call_args_list] == [(0.25, 2.0), (0.75, 10.0)]
    assert history == [([0.25], 2.0), ([0.75], 10.0)]


def test_run_arms_keeps_failed_and_cached_seeds_in_place(runner, monkeypatch, tmp_path):
    trunks = {1: b"a", 2: b"b", 3: b"c"}
    controls = runner.Controls()
    payloads = [
        runner.make_payload(trunks, seed, {}, {}, "exact", controls.horizon_years, controls, ("land_fraction", 0.29))
        for seed in trunks
    ]
    cache = EvaluationCache()
    cache.store(payloads[1]["key"], None)
    out = tmp_path / "arms.jsonl"

    def evaluate(payload):
        if payload["seed"] == 3:
            raise ValueError("failed arm")
        return {"seed": payload["seed"], "objective_value": 1.0}

    monkeypatch.setattr(runner, "evaluate_arm_job", evaluate)
    monkeypatch.setattr(runner, "as_completed", lambda futures: reversed(list(futures)))
    records = runner.run_arms(payloads, cache, out, workers=2)

    assert [record["seed"] for record in records] == [1, 2, 3]
    assert records[1]["cached"] and records[1]["objective_value"] is None
    assert "failed arm" in records[2]["error"]
    assert cache.lookup(payloads[2]["key"]) == (True, None)
    assert [json.loads(line)["seed"] for line in out.read_text().splitlines()] == [3, 1]
