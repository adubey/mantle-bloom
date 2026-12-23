"""Sample-efficient black-box optimization for expensive evaluations (#1306).

The parameter sweep in ``bin/debug/run_sweep.py`` grids every parameter against every
seed, which costs a full world history per grid point. This module is the optimizer
half of the replacement harness: an ask-tell Bayesian optimizer (Gaussian process
surrogate with a Matern-5/2 kernel, Expected Improvement acquisition) plus the two
baselines it must beat -- random search and multi-fidelity successive halving.

Only numpy/scipy are used (both pinned in ``backend/constraints.txt``) so the
optimizer adds no dependency. All coordinates are handled in the unit cube; the
world-evaluation half (``bin/debug/opt_lib.py``) maps unit vectors to simulation
parameters. Minimization throughout: objectives that are naturally maximized must
be negated by the caller.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field

import numpy as np
from scipy.optimize import minimize
from scipy.spatial.distance import cdist
from scipy.stats import norm


@dataclass(frozen=True)
class Parameter:
    """One tunable dimension: a bounded continuous range.

    ``log_scale`` spaces candidates evenly in log10, for rate/diffusivity-style
    knobs whose effect is multiplicative (see #313's log-space strata).
    """

    name: str
    low: float
    high: float
    log_scale: bool = False

    def __post_init__(self) -> None:
        if not np.isfinite(self.low) or not np.isfinite(self.high) or self.low >= self.high:
            raise ValueError(f"parameter {self.name!r} needs finite low < high")
        if self.log_scale and self.low <= 0.0:
            raise ValueError(f"log-scale parameter {self.name!r} needs low > 0")

    def to_unit(self, value: float) -> float:
        """Map a native value into [0, 1]."""
        if self.log_scale:
            return (np.log10(value) - np.log10(self.low)) / (np.log10(self.high) - np.log10(self.low))
        return (value - self.low) / (self.high - self.low)

    def from_unit(self, unit: float) -> float:
        """Map a [0, 1] coordinate back to native scale (clipped)."""
        clipped = float(np.clip(unit, 0.0, 1.0))
        if self.log_scale:
            return float(10.0 ** (np.log10(self.low) + clipped * (np.log10(self.high) - np.log10(self.low))))
        return float(self.low + clipped * (self.high - self.low))


@dataclass
class ParameterSpace:
    """The tunable (A) inputs of one optimization run."""

    params: list[Parameter]

    def __post_init__(self) -> None:
        names = [p.name for p in self.params]
        if len(set(names)) != len(names):
            raise ValueError(f"duplicate parameter names: {names}")
        if not self.params:
            raise ValueError("need at least one parameter")

    @property
    def dim(self) -> int:
        """Number of tunable dimensions."""
        return len(self.params)

    def to_unit_matrix(self, vecs: np.ndarray) -> np.ndarray:
        """Map native rows to the unit cube."""
        mat = np.atleast_2d(np.asarray(vecs, dtype=float))
        out = np.empty_like(mat)
        for j, param in enumerate(self.params):
            out[:, j] = [param.to_unit(v) for v in mat[:, j]]
        return out

    def from_unit_matrix(self, units: np.ndarray) -> np.ndarray:
        """Map unit-cube rows back to native scale."""
        mat = np.atleast_2d(np.asarray(units, dtype=float))
        out = np.empty_like(mat)
        for j, param in enumerate(self.params):
            out[:, j] = [param.from_unit(v) for v in mat[:, j]]
        return out

    def sample_lhs(self, n: int, rng: np.random.Generator, scrambles: int = 20) -> np.ndarray:
        """Seeded Latin-hypercube design over the unit cube.

        Keeps the best (largest minimum pairwise distance) of ``scrambles``
        random scrambles, so the design is reproducible from ``rng`` yet close
        to maximin without an expensive exchange loop (#313 uses the same
        maximin/low-correlation discipline for its discovery campaign).
        """
        if n < 1:
            raise ValueError("need at least one sample")
        if self.dim == 1:
            return rng.uniform(0.0, 1.0, size=(n, 1))
        strata = (np.arange(n) + rng.uniform(0.0, 1.0, size=n)) / n
        best: np.ndarray | None = None
        best_gap = -1.0
        for _ in range(max(1, scrambles)):
            design = np.column_stack([rng.permutation(strata) for _ in range(self.dim)])
            gap = float(np.min(cdist(design, design) + np.eye(n) * 2.0))
            if gap > best_gap:
                best_gap = gap
                best = design
        assert best is not None
        return best


def matern52_kernel(x1: np.ndarray, x2: np.ndarray, length_scales: np.ndarray, signal_var: float) -> np.ndarray:
    """Anisotropic Matern-5/2 covariance between rows of ``x1`` and ``x2``.

    Unit-cube inputs with one length scale per dimension, so parameters with
    different sensitivities keep their own metric. Twice differentiable --
    smooth enough for Expected Improvement optimization, rough enough not to
    over-smooth threshold-like simulation responses.
    """
    scaled = (x1[:, None, :] - x2[None, :, :]) / length_scales[None, None, :]
    dist = np.sqrt(np.maximum(np.sum(scaled**2, axis=2), 1e-24))
    root5 = np.sqrt(5.0) * dist
    return signal_var * (1.0 + root5 + 5.0 / 3.0 * dist**2) * np.exp(-root5)


class GaussianProcess:
    """Minimal GP regressor: Matern-5/2, constant mean, Gaussian likelihood.

    Hyperparameters (length scales, signal and noise variance) fit by marginal
    likelihood with a few L-BFGS-B restarts. Deliberately small -- the harness
    evaluates tens to hundreds of points, never thousands, so exact inference
    in double precision is affordable and there is nothing to sparsify.
    """

    def __init__(self) -> None:
        self._x: np.ndarray | None = None
        self._chol: np.ndarray | None = None
        self._alpha: np.ndarray | None = None
        self._mean: float = 0.0
        self._std: float = 1.0
        self.length_scales: np.ndarray | None = None
        self.signal_var: float = 1.0
        self.noise_var: float = 1e-6

    def fit(self, x: np.ndarray, y: np.ndarray, rng: np.random.Generator) -> "GaussianProcess":
        """Fit hyperparameters and condition on ``(x, y)`` (unit-cube rows)."""
        mat = np.atleast_2d(np.asarray(x, dtype=float))
        vec = np.asarray(y, dtype=float).ravel()
        if mat.shape[0] != vec.shape[0] or mat.shape[0] < 2:
            raise ValueError("need at least two observations with matching rows")
        self._mean = float(np.mean(vec))
        self._std = float(np.std(vec)) or 1.0
        target = (vec - self._mean) / self._std
        dim = mat.shape[1]
        best_nll = np.inf
        best_theta: np.ndarray | None = None
        for _ in range(3):
            init = rng.uniform(-2.0, 1.0, size=dim + 2)
            result = minimize(
                self._nll, init, args=(mat, target), method="L-BFGS-B",
                bounds=[(-4.0, 2.0)] * (dim + 2),
                options={"maxiter": 200},
            )
            if result.fun < best_nll:
                best_nll = float(result.fun)
                best_theta = result.x
        assert best_theta is not None
        self._store(mat, target, best_theta)
        return self

    def _nll(self, theta: np.ndarray, x: np.ndarray, y: np.ndarray) -> float:
        """Negative log marginal likelihood for log-hyperparameters ``theta``."""
        length_scales, signal_var, noise_var = self._unpack(theta)
        mat = matern52_kernel(x, x, length_scales, signal_var) + np.eye(x.shape[0]) * noise_var
        try:
            chol = np.linalg.cholesky(mat)
        except np.linalg.LinAlgError:
            return 1e12
        solved = np.linalg.solve(chol, y)
        return float(
            0.5 * np.dot(solved, solved)
            + np.sum(np.log(np.diag(chol)))
            + 0.5 * x.shape[0] * np.log(2.0 * np.pi)
        )

    @staticmethod
    def _unpack(theta: np.ndarray) -> tuple[np.ndarray, float, float]:
        """Split log-hyperparameters into length scales, signal, noise."""
        return np.exp(theta[:-2]), float(np.exp(theta[-2])), float(np.exp(theta[-1]))

    def _store(self, x: np.ndarray, y: np.ndarray, theta: np.ndarray) -> None:
        """Condition on ``(x, y)`` under hyperparameters ``theta``."""
        length_scales, signal_var, noise_var = self._unpack(theta)
        self.length_scales = length_scales
        self.signal_var = signal_var
        self.noise_var = noise_var
        mat = matern52_kernel(x, x, length_scales, signal_var) + np.eye(x.shape[0]) * (noise_var + 1e-10)
        self._chol = np.linalg.cholesky(mat)
        self._alpha = np.linalg.solve(self._chol.T, np.linalg.solve(self._chol, y))
        self._x = x

    def predict(self, x: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Posterior mean and standard deviation (original ``y`` units)."""
        if self._x is None or self._chol is None or self._alpha is None or self.length_scales is None:
            raise ValueError("predict before fit")
        mat = np.atleast_2d(np.asarray(x, dtype=float))
        cross = matern52_kernel(mat, self._x, self.length_scales, self.signal_var)
        mu = cross @ self._alpha
        solved = np.linalg.solve(self._chol, cross.T)
        var = self.signal_var - np.sum(solved**2, axis=0)
        sigma = np.sqrt(np.maximum(var, 1e-24))
        return self._mean + self._std * mu, self._std * sigma


def expected_improvement(mu: np.ndarray, sigma: np.ndarray, best: float, xi: float = 0.01) -> np.ndarray:
    """Expected Improvement over ``best`` (minimization) with exploration margin ``xi``."""
    mu = np.asarray(mu, dtype=float).ravel()
    sigma = np.asarray(sigma, dtype=float).ravel()
    improvement = best - xi - mu
    with np.errstate(divide="ignore", invalid="ignore"):
        scaled = np.where(sigma > 0.0, improvement / sigma, 0.0)
        ei = np.where(sigma > 0.0, improvement * norm.cdf(scaled) + sigma * norm.pdf(scaled), 0.0)
    return np.maximum(ei, 0.0)


def _refine_candidates(gp: GaussianProcess, starts: np.ndarray, best: float, xi: float) -> np.ndarray:
    """Polish EI candidate starts with bounded local optimization."""
    dim = starts.shape[1]
    bounds = [(0.0, 1.0)] * dim
    refined = np.empty_like(starts)
    for i, start in enumerate(starts):

        def neg_ei(vec: np.ndarray) -> float:
            mu, sigma = gp.predict(np.atleast_2d(vec))
            return float(-expected_improvement(mu, sigma, best, xi)[0])

        result = minimize(neg_ei, start, method="L-BFGS-B", bounds=bounds, options={"maxiter": 100})
        refined[i] = np.clip(result.x, 0.0, 1.0)
    return refined


def propose_points(
    gp: GaussianProcess,
    space: ParameterSpace,
    best: float,
    rng: np.random.Generator,
    n_points: int,
    *,
    xi: float = 0.01,
    exclude: np.ndarray | None = None,
    min_spacing: float = 1e-3,
) -> np.ndarray:
    """Propose ``n_points`` unit-cube vectors maximizing Expected Improvement.

    Scores a random pool, refines the winners locally, then greedily picks
    points far apart from each other and from ``exclude`` (observed + pending
    points), so one batch never evaluates the same arm twice.
    """
    pool = rng.uniform(0.0, 1.0, size=(512, space.dim))
    if exclude is not None and len(exclude):
        gap = np.min(cdist(pool, np.atleast_2d(exclude)), axis=1)
        pool = pool[gap > min_spacing]
    if len(pool) == 0:
        pool = rng.uniform(0.0, 1.0, size=(64, space.dim))
    mu, sigma = gp.predict(pool)
    order = np.argsort(-expected_improvement(mu, sigma, best, xi))[: max(8, n_points * 4)]
    refined = _refine_candidates(gp, pool[order], best, xi)
    mu_r, sigma_r = gp.predict(refined)
    ranked = np.argsort(-expected_improvement(mu_r, sigma_r, best, xi))
    picked: list[np.ndarray] = []
    for idx in ranked:
        cand = refined[idx]
        blocked = [p for p in picked]
        if exclude is not None and len(exclude):
            blocked.extend(list(np.atleast_2d(exclude)))
        if blocked and float(np.min(cdist(np.atleast_2d(cand), np.array(blocked)))) < min_spacing:
            continue
        picked.append(cand)
        if len(picked) == n_points:
            break
    while len(picked) < n_points:
        picked.append(rng.uniform(0.0, 1.0, size=space.dim))
    return np.array(picked)


@dataclass
class AskTellOptimizer:
    """Ask-tell Bayesian optimization over a ParameterSpace (minimization).

    The first ``n_init`` asks serve a seeded LHS design (the random-search
    baseline doubles as the surrogate's training set); later asks fit the GP
    and propose by Expected Improvement. ``tell`` accepts ``None`` for failed
    evaluations, which are recorded and never proposed again but excluded
    from the surrogate fit.
    """

    space: ParameterSpace
    seed: int = 0
    n_init: int = 8
    xi: float = 0.01
    _rng: np.random.Generator = field(init=False, repr=False)
    _x_obs: list[np.ndarray] = field(init=False, default_factory=list, repr=False)
    _y_obs: list[float | None] = field(init=False, default_factory=list, repr=False)
    _pending: list[np.ndarray] = field(init=False, default_factory=list, repr=False)
    _init_design: np.ndarray = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self._rng = np.random.default_rng(self.seed)
        self._init_design = self.space.sample_lhs(max(1, self.n_init), self._rng)

    def ask(self, n_points: int = 1) -> np.ndarray:
        """Propose ``n_points`` unit-cube vectors to evaluate next."""
        if n_points < 1:
            raise ValueError("need at least one point")
        served = len(self._x_obs) + len(self._pending)
        out: list[np.ndarray] = []
        while len(out) < n_points and served < len(self._init_design):
            out.append(self._init_design[served].copy())
            served += 1
        if len(out) < n_points:
            good_x, good_y = self._good_observations()
            if len(good_x) >= 2:
                gp = GaussianProcess().fit(np.array(good_x), np.array(good_y), self._rng)
                exclude = np.array(self._x_obs + self._pending) if self._x_obs or self._pending else None
                proposed = propose_points(
                    gp, self.space, float(np.min(good_y)), self._rng,
                    n_points - len(out), xi=self.xi, exclude=exclude,
                )
                out.extend(list(proposed))
            else:
                out.extend(list(self.space.sample_lhs(n_points - len(out), self._rng)))
        result = np.array(out)
        self._pending.extend(list(result))
        return result

    def tell(self, x: np.ndarray, y: float | None) -> None:
        """Record the outcome ``y`` (None when the evaluation failed) for ``x``."""
        vec = np.asarray(x, dtype=float).ravel()
        for i, pend in enumerate(self._pending):
            if pend.shape == vec.shape and bool(np.allclose(pend, vec)):
                del self._pending[i]
                break
        self._x_obs.append(vec.copy())
        self._y_obs.append(None if y is None else float(y))

    def _good_observations(self) -> tuple[list[np.ndarray], list[float]]:
        """Observed points with finite values, for surrogate fitting."""
        good = [(x, y) for x, y in zip(self._x_obs, self._y_obs) if y is not None and np.isfinite(y)]
        if not good:
            return [], []
        xs, ys = zip(*good)
        return list(xs), list(ys)

    @property
    def best(self) -> tuple[np.ndarray, float] | None:
        """Best observed (point, value), or None before any finite outcome."""
        xs, ys = self._good_observations()
        if not ys:
            return None
        idx = int(np.argmin(ys))
        return xs[idx], ys[idx]


@dataclass
class SuccessiveHalving:
    """Multi-fidelity promotion ledger: cheap short horizons first (#1306).

    ``horizons`` are increasing evaluation fidelities (e.g. simulated years);
    after every rung, only the top ``1/eta`` configurations continue. This is
    the harness's exactness-preserving workhorse: every arm still steps the
    full simulation from a shared trunk, but losers are cut at cheap
    fidelities instead of full horizons.
    """

    horizons: list[float]
    eta: int = 3

    def __post_init__(self) -> None:
        if len(self.horizons) < 2:
            raise ValueError("need at least two horizons to halve over")
        if any(b <= a for a, b in zip(self.horizons, self.horizons[1:])):
            raise ValueError("horizons must strictly increase")
        if self.eta < 2:
            raise ValueError("eta must be at least 2")

    def promote(self, rung: int, results: dict[int, float]) -> list[int]:
        """Ids (lowest value first) advancing from ``rung`` to the next one."""
        if not results:
            return []
        ranked = sorted(results, key=lambda i: results[i])
        n_keep = max(1, len(ranked) // self.eta)
        return ranked[:n_keep]

    def rung_horizon(self, rung: int) -> float:
        """Evaluation fidelity for ``rung`` (clamped to the last horizon)."""
        return self.horizons[min(rung, len(self.horizons) - 1)]


class EvaluationCache:
    """Content-hash dedup for evaluations: identical arms run once (#1306).

    Keys cover parameters, seed, fidelity and the controls hash, so results
    at incompatible settings never silently share a row (the same discipline
    as ``run_sweep.py``'s dedup key). Backed by an in-memory dict with an
    optional JSON-lines file for resume across runs.
    """

    def __init__(self, path: str | None = None) -> None:
        self._results: dict[str, float | None] = {}
        self._path = path
        if path is not None:
            try:
                with open(path, encoding="utf-8") as handle:
                    for line in handle:
                        if line.strip():
                            row = json.loads(line)
                            self._results[row["key"]] = row["value"]
            except FileNotFoundError:
                pass

    @staticmethod
    def key(params: dict[str, float], seed: int, fidelity: float, controls_hash: str) -> str:
        """Stable key for one evaluation arm."""
        canon = json.dumps(
            {
                "params": {name: round(float(value), 12) for name, value in sorted(params.items())},
                "seed": seed,
                "fidelity": fidelity,
                "controls": controls_hash,
            },
            sort_keys=True,
        )
        return hashlib.sha256(canon.encode()).hexdigest()[:32]

    def lookup(self, key: str) -> tuple[bool, float | None]:
        """Whether ``key`` finished before, and its recorded value."""
        if key in self._results:
            return True, self._results[key]
        return False, None

    def store(self, key: str, value: float | None) -> None:
        """Record ``value`` (None when the arm failed) under ``key``."""
        self._results[key] = value
        if self._path is not None:
            with open(self._path, "a", encoding="utf-8") as handle:
                handle.write(json.dumps({"key": key, "value": value}) + "\n")

    def __len__(self) -> int:
        return len(self._results)
