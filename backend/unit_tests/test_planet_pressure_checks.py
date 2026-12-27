"""The #1287 pressure probe fails a solve that breaches any of its limits."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "bin" / "debug"))

from planet_pressure_checks import solve_passes  # noqa: E402

PASSING = {
    "solved_vapour_mean_kg_m2": 10.0, "nonnegative": True, "wind_finite": True,
    "temperature_min_c": -60.0, "temperature_max_c": 40.0, "wind_force_residual": 1e-15,
    "linear_residual": 1e-9, "closure_iterations": 9, "ledger_residual": 1e-12,
    "interface_residual": 0.0, "parent_residual": 0.0, "strict_retries": 0, "seed_failures": 0,
    "boiling_warning": False, "boiling_expected": False, "saturation_used_world_atmosphere": True,
    "saturation_depth_is_production": True, "saturation_within_ceiling": True,
    "humidity_column_ratio": 1.0,
}


def test_a_clean_solve_passes():
    assert solve_passes(PASSING)


@pytest.mark.parametrize("name, breach", [
    ("nonnegative", False), ("wind_finite", False), ("temperature_max_c", 600.0),
    ("wind_force_residual", 1e-11), ("linear_residual", 2e-8), ("linear_residual", float("nan")),
    ("closure_iterations", 201), ("ledger_residual", 1e-7), ("interface_residual", 1e-11),
    ("parent_residual", 1e-11), ("strict_retries", 1), ("seed_failures", 1),
    ("boiling_warning", True), ("saturation_used_world_atmosphere", False),
    ("saturation_depth_is_production", False), ("saturation_within_ceiling", False),
    ("humidity_column_ratio", 1.5),
])
def test_each_limit_fails_the_solve(name, breach):
    assert not solve_passes({**PASSING, name: breach})
