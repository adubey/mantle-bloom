"""Tests for backend/app/optimize.py (#1306). Pure numpy/scipy, no worlds."""

import numpy as np
import pytest

from app.optimize import (
    AskTellOptimizer,
    EvaluationCache,
    GaussianProcess,
    Parameter,
    ParameterSpace,
    SuccessiveHalving,
    expected_improvement,
    propose_points,
)


def _space2() -> ParameterSpace:
    return ParameterSpace(
        [
            Parameter("erosion", 0.25, 4.0, log_scale=True),
            Parameter("uplift", 0.5, 2.0),
        ]
    )


def test_parameter_round_trip_linear_and_log() -> None:
    lin = Parameter("a", 2.0, 6.0)
    assert lin.from_unit(lin.to_unit(4.0)) == pytest.approx(4.0)
    assert lin.from_unit(0.0) == pytest.approx(2.0)
    assert lin.from_unit(1.0) == pytest.approx(6.0)
    log = Parameter("b", 0.25, 4.0, log_scale=True)
    assert log.from_unit(log.to_unit(1.0)) == pytest.approx(1.0)
    assert log.from_unit(0.5) == pytest.approx(1.0)
    assert log.from_unit(-0.5) == pytest.approx(0.25)
    assert log.from_unit(1.5) == pytest.approx(4.0)


def test_parameter_rejects_bad_bounds() -> None:
    with pytest.raises(ValueError):
        Parameter("a", 2.0, 2.0)
    with pytest.raises(ValueError):
        Parameter("b", -1.0, 1.0, log_scale=True)
    with pytest.raises(ValueError):
        ParameterSpace([Parameter("a", 0.0, 1.0), Parameter("a", 0.0, 1.0)])
    with pytest.raises(ValueError):
        ParameterSpace([])


def test_lhs_covers_every_stratum_once_per_dim() -> None:
    space = _space2()
    design = space.sample_lhs(8, np.random.default_rng(7))
    assert design.shape == (8, 2)
    assert np.all((design >= 0.0) & (design <= 1.0))
    for dim in range(2):
        strata = np.floor(design[:, dim] * 8).astype(int)
        assert sorted(strata) == list(range(8))


def test_lhs_is_reproducible_from_seed() -> None:
    space = _space2()
    first = space.sample_lhs(6, np.random.default_rng(3))
    second = space.sample_lhs(6, np.random.default_rng(3))
    assert np.array_equal(first, second)


def test_gp_interpolates_training_points() -> None:
    rng = np.random.default_rng(0)
    x = np.array([[0.1, 0.2], [0.4, 0.8], [0.7, 0.3], [0.9, 0.9], [0.2, 0.6], [0.5, 0.5]])
    y = np.sin(6.0 * x[:, 0]) + x[:, 1] ** 2
    gp = GaussianProcess().fit(x, y, rng)
    mu, _ = gp.predict(x)
    # A fitted noise term smooths rather than interpolates exactly.
    assert np.allclose(mu, y, atol=0.06)


def test_gp_uncertainty_grows_away_from_data() -> None:
    rng = np.random.default_rng(1)
    x = np.array([[0.0, 0.0], [0.0, 1.0], [1.0, 0.0]])
    gp = GaussianProcess().fit(x, np.array([0.0, 1.0, 1.0]), rng)
    _, sigma_near = gp.predict(np.array([[0.01, 0.01]]))
    _, sigma_far = gp.predict(np.array([[1.0, 1.0]]))
    assert float(sigma_far[0]) > float(sigma_near[0])


def test_expected_improvement_prefers_better_mean() -> None:
    ei = expected_improvement(np.array([-1.0, 0.5]), np.array([0.1, 0.1]), best=0.0)
    assert ei[0] > ei[1] > 0.0
    assert expected_improvement(np.array([0.0]), np.array([0.0]), best=0.0)[0] == 0.0


def test_propose_points_are_spread_and_in_bounds() -> None:
    rng = np.random.default_rng(2)
    x = np.array([[0.2, 0.2], [0.8, 0.8], [0.2, 0.8], [0.8, 0.2]])
    gp = GaussianProcess().fit(x, np.array([1.0, 0.5, 0.7, 0.3]), rng)
    pts = propose_points(gp, _space2(), 0.3, rng, 3, exclude=x)
    assert pts.shape == (3, 2)
    assert np.all((pts >= 0.0) & (pts <= 1.0))


def test_ask_tell_loop_improves_on_quadratic() -> None:
    space = _space2()
    opt = AskTellOptimizer(space, seed=11, n_init=4)
    target = np.array([0.7, 0.3])

    def objective(unit: np.ndarray) -> float:
        return float(np.sum((unit - target) ** 2))

    first_ask = None
    for _ in range(14):
        pts = opt.ask(2)
        if first_ask is None:
            first_ask = pts.copy()
        for point in pts:
            opt.tell(point, objective(point))
    found, value = opt.best
    assert value < 0.05
    assert np.allclose(found, target, atol=0.2)
    # Same seed replays the same opening design.
    replay = AskTellOptimizer(space, seed=11, n_init=4)
    assert np.array_equal(replay.ask(2), first_ask)


def test_ask_tell_tolerates_failures() -> None:
    opt = AskTellOptimizer(_space2(), seed=5, n_init=2)
    pts = opt.ask(2)
    opt.tell(pts[0], None)
    opt.tell(pts[1], 1.5)
    assert opt.best is not None
    assert opt.best[1] == pytest.approx(1.5)
    with pytest.raises(ValueError):
        opt.ask(0)


def test_successive_halving_promotes_winners() -> None:
    ledger = SuccessiveHalving([30.0, 60.0, 120.0], eta=3)
    assert ledger.rung_horizon(0) == 30.0
    assert ledger.rung_horizon(99) == 120.0
    results = {i: float(10 - i) for i in range(9)}
    assert ledger.promote(0, results) == [8, 7, 6]
    assert ledger.promote(0, {}) == []
    with pytest.raises(ValueError):
        SuccessiveHalving([10.0])
    with pytest.raises(ValueError):
        SuccessiveHalving([30.0, 20.0])


def test_cache_key_ignores_param_order_and_resumes(tmp_path) -> None:
    cache = EvaluationCache(str(tmp_path / "evals.jsonl"))
    key1 = EvaluationCache.key({"b": 2.0, "a": 1.0}, seed=3, fidelity=30.0, controls_hash="abc")
    key2 = EvaluationCache.key({"a": 1.0, "b": 2.0}, seed=3, fidelity=30.0, controls_hash="abc")
    assert key1 == key2
    assert key1 != EvaluationCache.key({"a": 1.0, "b": 2.0}, seed=4, fidelity=30.0, controls_hash="abc")
    found, _ = cache.lookup(key1)
    assert not found
    cache.store(key1, 0.42)
    cache.store("deadbeef", None)
    resumed = EvaluationCache(str(tmp_path / "evals.jsonl"))
    assert len(resumed) == 2
    found, value = resumed.lookup(key1)
    assert found and value == pytest.approx(0.42)
    found, value = resumed.lookup("deadbeef")
    assert found and value is None
