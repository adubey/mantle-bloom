#!/usr/bin/env python3
"""Run issue #1240's representative fault tests serially, with climate on or off.

Run from the repository root after ``./bin/setup.sh``:

    PYTHONPATH=backend backend/.venv/bin/python bin/debug/profile_issue1240_world_steps.py \
        --climate on
    PYTHONPATH=backend backend/.venv/bin/python bin/debug/profile_issue1240_world_steps.py \
        --climate off

Pass ``--climate off`` to suppress climate and biomes immediately before each world step,
matching the issue's preliminary diagnostic. The test cases, assertions, seeds and step
inputs remain the same. Pytest is serial (``-n 0``) so wall times are comparable.
"""

from __future__ import annotations

import argparse

TESTS = (
    "backend/unit_tests/test_faults.py::test_fault_mode_is_the_default_and_differs_from_boundary_mode",
    "backend/unit_tests/test_faults.py::test_spawning_is_deterministic_per_seed",
    "backend/unit_tests/test_faults.py::test_fault_systems_age_and_go_inactive",
)


class _DisableClimate:
    def pytest_configure(self, config) -> None:
        del config
        from app import world as world_module

        original = world_module.step_world_progress

        def without_climate(world, years, **kwargs):
            world.simulate_climate_biomes = False
            yield from original(world, years, **kwargs)

        world_module.step_world_progress = without_climate


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--climate", choices=("on", "off"), required=True)
    args = parser.parse_args()
    import pytest

    plugins = [_DisableClimate()] if args.climate == "off" else None
    raise SystemExit(pytest.main(["-q", "-n", "0", "--durations=5", *TESTS], plugins=plugins))


if __name__ == "__main__":
    main()
