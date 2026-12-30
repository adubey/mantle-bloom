"""World-evaluation half of the optimizer harness (see run_optimize.py) -- issue #1306.

The optimizer half (``backend/app/optimize.py``) proposes unit-cube vectors; this
module maps them to simulation parameters, builds one shared trunk per seed, and
forks evaluation arms from it. The trunk cost is paid once per seed no matter
how many arms fork from it. Forking itself is exact -- the v5 save round-trip
preserves exact continuation (see ``persistence.save_world_bytes``), so a forked
arm continues bit-identically from the trunk state -- but arms share the trunk's
baseline history before the fork while a fresh run uses its own parameters from
generation. That shared history is a fidelity tradeoff, not an error:
``divergence`` measures the fresh-vs-forked gap, short trunks keep it small,
and finalists are validated with full fresh runs before any claim is made.

Two modes:

- ``exact``: fork from the trunk and step to the horizon with the arm's own
  parameters. Valid for every tunable parameter.
- ``climate-replay``: no stepping at all -- set forcing fields on the trunk
  state and recompute climate statistics on fixed topography. Valid only for
  ``REPLAY_ELIGIBLE_PARAMS``: parameters no stepping code reads. ``erosion.py``,
  ``quad_tectonics.py`` (via ``rheology``), ``torque.py``, ``merge_split.py``
  and ``lithosphere.py`` never read ``solar_multiplier`` (verified by search
  for #1306; every reader is climate-side: ``insolation.py``, ``climate.py``,
  ``climate_wind.py``, ``coupled_climate.py``). Erosion, uplift and volcanism
  knobs are read mid-step, so they are exact-mode only.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app import continental_ledger, persistence  # noqa: E402
from app.hydroclimate import climate as climate_mod  # noqa: E402
from app.optimize import Parameter, ParameterSpace  # noqa: E402
from app.world import generate_world, step_world  # noqa: E402

from sweep_lib import (  # noqa: E402
    BASELINE_AVG_RATE_CM_YR,
    BASELINE_MAX_RATE_CM_YR,
    PARAM_SPECS,
    SWEEP_SEEDS,
    STEP_YEARS,
    _apply_rotation_rate_overrides,
    compute_outcome_stats,
)

# Default search bounds in multiplier-of-baseline space (log scale, as #313
# prescribes for rate-like knobs). The CLI overrides these per parameter.
DEFAULT_MULTIPLIER_BOUNDS = (0.25, 4.0)

# Native bounds for forcing-only parameters (exact values, not multipliers).
FORCING_BOUNDS: dict[str, tuple[float, float]] = {
    "solar_multiplier": (0.85, 1.15),
}

# Parameters whose only readers are the climate computation and its downstream
# stats/render paths -- the only ones ``evaluate_replay`` accepts. See the
# module docstring for the readership evidence; extend only after the same
# search verifies no stepping module reads the newcomer.
REPLAY_ELIGIBLE_PARAMS = ("solar_multiplier",)


@dataclass(frozen=True)
class Controls:
    """Fixed simulation controls (D): everything the optimizer holds constant."""

    step_years: float = STEP_YEARS
    node_density: float = 1.0
    trunk_years: float = 30_000_000.0
    horizon_years: float = 120_000_000.0

    def __post_init__(self) -> None:
        if self.step_years <= 0 or self.trunk_years < 0 or self.horizon_years <= self.trunk_years:
            raise ValueError("need 0 <= trunk < horizon and a positive step size")

    def digest(self) -> str:
        """Short content hash separating incompatible settings in cache keys."""
        canon = json.dumps(
            {
                "step_years": self.step_years,
                "node_density": self.node_density,
                "trunk_years": self.trunk_years,
                "horizon_years": self.horizon_years,
            },
            sort_keys=True,
        )
        return hashlib.sha256(canon.encode()).hexdigest()[:16]


def build_parameter_space(
    names: list[str],
    bounds: dict[str, tuple[float, float]] | None = None,
) -> tuple[ParameterSpace, dict[str, str]]:
    """Map tunable names to a search space plus each name's application kind.

    Kinds: ``"world_field"`` / ``"rotation_avg"`` / ``"rotation_max"`` (from
    ``sweep_lib.PARAM_SPECS``) and ``"forcing"`` (a live World field such as
    ``solar_multiplier``). Unknown names raise, so a typo never silently
    optimizes the wrong knob.
    """
    bounds = bounds or {}
    params: list[Parameter] = []
    kinds: dict[str, str] = {}
    for name in names:
        if name in PARAM_SPECS:
            spec = PARAM_SPECS[name]
            kind = "rotation_avg" if spec.rotation_kind == "avg" else (
                "rotation_max" if spec.rotation_kind == "max" else "world_field"
            )
            low, high = bounds.get(name, DEFAULT_MULTIPLIER_BOUNDS)
            params.append(Parameter(name, low, high, log_scale=True))
        elif name in FORCING_BOUNDS:
            low, high = bounds.get(name, FORCING_BOUNDS[name])
            params.append(Parameter(name, low, high, log_scale=False))
            kind = "forcing"
        else:
            raise ValueError(f"unknown tunable parameter {name!r}")
        kinds[name] = kind
    return ParameterSpace(params), kinds


def reset_rotation_rates() -> None:
    """Restore baseline rotation rates in this process (trunk building, provided worlds)."""
    _apply_rotation_rate_overrides(BASELINE_AVG_RATE_CM_YR, BASELINE_MAX_RATE_CM_YR)


def apply_values(world, values: dict[str, float], kinds: dict[str, str]) -> None:
    """Point a live world at one arm's parameters (in place).

    Rotation overrides reset to baseline first so a reused worker process
    never leaks a previous arm's rates (the same discipline as
    ``sweep_lib.run_one_job``). Multiplier-kind values scale the sweep
    baselines; forcing-kind values are absolute World fields.
    """
    reset_rotation_rates()
    for name, value in values.items():
        kind = kinds[name]
        if kind == "rotation_avg":
            _apply_rotation_rate_overrides(float(value) * BASELINE_AVG_RATE_CM_YR, BASELINE_MAX_RATE_CM_YR)
        elif kind == "rotation_max":
            _apply_rotation_rate_overrides(BASELINE_AVG_RATE_CM_YR, float(value) * BASELINE_MAX_RATE_CM_YR)
        elif kind == "world_field":
            setattr(world, PARAM_SPECS[name].world_field, float(value))
        elif kind == "forcing":
            setattr(world, name, float(value))
        else:  # pragma: no cover -- kinds are closed by build_parameter_space
            raise ValueError(f"unknown parameter kind {kind!r}")


def step_to(world, target_years: float, step_years: float) -> None:
    """Advance ``world`` to ``target_years`` elapsed in ``step_years`` chunks."""
    while world.elapsed_years < target_years:
        step_world(world, years=min(step_years, target_years - world.elapsed_years))


def build_trunk(seed: int, controls: Controls) -> bytes:
    """Generate one seed and step it (baseline params) out to the trunk age.

    Returns the exact-profile v5 save bytes every arm forks from. Baseline
    parameters are the trunk's by construction: generation uses untouched
    defaults and the rotation override reset restores the module constants.
    """
    reset_rotation_rates()
    world = generate_world(seed=seed, node_density=controls.node_density)
    step_to(world, controls.trunk_years, controls.step_years)
    return persistence.save_world_bytes(world)


def trunk_path(out_dir: Path, seed: int, controls: Controls) -> Path:
    """Resume-friendly trunk save location: one file per (seed, controls)."""
    return out_dir / f"trunk-seed{seed}-{controls.digest()}.mbworld"


def load_or_build_trunk(seed: int, controls: Controls, out_dir: Path) -> bytes:
    """Reuse a saved trunk file when it matches, otherwise build and store it."""
    out_dir.mkdir(parents=True, exist_ok=True)
    path = trunk_path(out_dir, seed, controls)
    if path.exists():
        return path.read_bytes()
    data = build_trunk(seed, controls)
    path.write_bytes(data)
    return data


def _record(world, seed: int, values: dict[str, float], fidelity_years: float, controls: Controls) -> dict:
    """Outcome stats plus ledger feasibility for one finished arm."""
    record = {
        "seed": seed,
        "values": dict(values),
        "fidelity_years": fidelity_years,
        "node_density": controls.node_density,
        "step_years": controls.step_years,
        "elapsed_years": world.elapsed_years,
    }
    record.update(compute_outcome_stats(world))
    try:
        surface = continental_ledger.surface_volume_m3(world)
        error = continental_ledger.balance_error_m3(world, surface=surface)
        record["ledger_balance_error_m3"] = error
        record["ledger_relative_error"] = abs(error) / surface if surface else None
    except Exception:  # noqa: BLE001 -- feasibility is advisory; a stats record still counts
        record["ledger_balance_error_m3"] = None
        record["ledger_relative_error"] = None
    return record


def evaluate_fork(trunk_bytes: bytes, seed: int, values: dict[str, float],
                  kinds: dict[str, str], fidelity_years: float, controls: Controls) -> dict:
    """Step one arm from the trunk state to ``fidelity_years`` with ``values``."""
    world = persistence.load_world_bytes(trunk_bytes)
    apply_values(world, values, kinds)
    step_to(world, fidelity_years, controls.step_years)
    return _record(world, seed, values, fidelity_years, controls)


def evaluate_fresh(seed: int, values: dict[str, float],
                   kinds: dict[str, str], fidelity_years: float, controls: Controls) -> dict:
    """Step one arm from generation with its own parameters throughout.

    The full-fidelity baseline: no shared history. ``divergence`` against the
    forked twin quantifies what the shared trunk history costs in stats space.
    """
    reset_rotation_rates()
    world = generate_world(seed=seed, node_density=controls.node_density)
    apply_values(world, values, kinds)
    step_to(world, fidelity_years, controls.step_years)
    return _record(world, seed, values, fidelity_years, controls)


def evaluate_replay(trunk_bytes: bytes, seed: int, values: dict[str, float],
                    kinds: dict[str, str], controls: Controls) -> dict:
    """Score forcing-only parameters on fixed trunk topography (no stepping).

    Rejects any parameter outside ``REPLAY_ELIGIBLE_PARAMS``: knobs that
    stepping code reads would silently change nothing about the trajectory
    while pretending to score them.
    """
    for name in values:
        if name not in REPLAY_ELIGIBLE_PARAMS:
            raise ValueError(
                f"{name!r} is read mid-step (erosion/tectonics); replay mode would "
                "score it without effect -- use exact mode instead"
            )
    world = persistence.load_world_bytes(trunk_bytes)
    old_cache = world.climate_cache
    apply_values(world, values, kinds)
    # Same immediate-recompute pattern as the /world/controls route: a fresh
    # cold solve under the new forcing, stamped current, so grid statistics
    # stay available (#1295) instead of going "pending".
    climate_mod.publish_climate(world, climate_mod.rebuild_climate_cache(world, old_cache))
    return _record(world, seed, values, world.elapsed_years, controls)


def divergence(fresh: dict, forked: dict) -> dict[str, float]:
    """Per-stat absolute gaps between a fresh run and its trunk-forked twin.

    Expected to be nonzero: the twins share only the seed, not the early
    history. Use the gaps to judge whether a trunk length is faithful enough
    for the objective at hand, not as a pass/fail gate.
    """
    gaps = {}
    for key, fresh_value in fresh.items():
        if key in forked and isinstance(fresh_value, (int, float)) and isinstance(forked[key], (int, float)):
            gaps[key] = abs(float(fresh_value) - float(forked[key]))
    return gaps


def land_fraction_error(record: dict, target: float) -> float:
    """Distance of ``land_fraction`` from ``target`` (minimize)."""
    return abs(float(record["land_fraction"]) - target)


def ice_cap_fraction(record: dict, _target: float = 0.0) -> float:
    """Ice-cap share of the world to minimize (e.g. the #171 ice-cap excess)."""
    return float(record["ice_cap_fraction"])


def plains_fraction_error(record: dict, target: float) -> float:
    """Distance of ``plains_fraction`` from ``target`` (minimize)."""
    value = record.get("plains_fraction")
    if value is None:
        raise ValueError("plains_fraction unavailable for this world")
    return abs(float(value) - target)


# Objective registry (B): name -> (description, callable). Every callable takes
# the arm's stats record and a target, and returns a float to minimize.
OBJECTIVES = {
    "land_fraction": ("Distance of land_fraction from a target", land_fraction_error),
    "ice_cap_fraction": ("Raw ice_cap_fraction, lowered is better", ice_cap_fraction),
    "plains_fraction": ("Distance of plains_fraction from a target", plains_fraction_error),
}


def evaluate_arm_job(payload: dict) -> dict:
    """One evaluation arm in a worker process (must stay module-level: pickled by reference).

    ``payload`` carries trunk bytes (or a seed for a fresh run), the arm's
    values, kinds, mode, fidelity, controls and objective. Returns the stats
    record plus ``objective_value`` (None when the arm failed -- the runner
    records the failure and the optimizer never proposes it twice).
    """
    controls = Controls(**payload["controls"])
    kinds = payload["kinds"]
    values = payload["values"]
    seed = payload["seed"]
    objective_name, target = payload["objective"]
    try:
        if payload.get("fresh"):
            record = evaluate_fresh(seed, values, kinds, payload["fidelity"], controls)
        elif payload["mode"] == "replay":
            record = evaluate_replay(payload["trunk"], seed, values, kinds, controls)
        else:
            record = evaluate_fork(payload["trunk"], seed, values, kinds, payload["fidelity"], controls)
        _, fn = OBJECTIVES[objective_name]
        record["objective"] = objective_name
        record["objective_value"] = fn(record, target)
        record["mode"] = payload["mode"]
    except Exception as exc:  # noqa: BLE001 -- one bad arm must not kill the batch
        record = {
            "seed": seed, "values": values, "fidelity_years": payload["fidelity"],
            "objective": objective_name, "objective_value": None,
            "mode": payload["mode"], "error": f"{type(exc).__name__}: {exc}",
        }
    return record


def add_opt_args(parser: argparse.ArgumentParser) -> None:
    """The ``--params --seeds --controls`` options the optimizer CLIs share."""
    parser.add_argument(
        "--params", default=",".join(p for p in PARAM_SPECS if "erosion" in p),
        help="comma-separated tunable names (sweep_lib entries plus forcing-only knobs)",
    )
    parser.add_argument("--seeds", default=",".join(str(s) for s in SWEEP_SEEDS))
    parser.add_argument("--trunk-myr", type=float, default=30.0)
    parser.add_argument("--horizon-myr", type=float, default=120.0)
    parser.add_argument("--step-myr", type=float, default=10.0)
    parser.add_argument("--node-density", type=float, default=1.0)
