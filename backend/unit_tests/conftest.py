"""Unit-suite default: the glacier march is opt-in (see `hydrology.MARCH_GLACIERS`).

The march is production behavior (`World.simulate_glacier_march`, default on) and costs
minutes per long step on generated worlds (#806, #822): the unit suite cannot fit CI
with it on everywhere, so it is off by default here and tests that assert marched ice
request the `march_glaciers` fixture below. Everything else runs the same zero-length
path as the world flag off (one opening-state solve, ice frozen for the step).
"""

import contextlib

import pytest

from app import compute_threads
from app.hydroclimate import hydrology
from app.world import World


@pytest.fixture(autouse=True, scope="session")
def _unit_tests_do_not_march_glaciers():
    # Session scope: module-scoped world fixtures (test_world_smoke's stepped_world) are set up
    # before any function-scoped autouse fixture, so a function-scoped patch left them marching.
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(hydrology, "MARCH_GLACIERS", False)
        # Same default for the lake substeps (#875): one slice in the suite,
        # production substepping opt-in via the `substep_lakes` fixture.
        mp.setattr(hydrology, "SUBSTEP_LAKES", False)
        # Climate and biomes are off by default too (#1184): most unit tests check tectonics,
        # saves or routes and never read climate, and climate is the costliest part of a step.
        # Tests that do read it request the `climate_on` fixture.
        original_init = World.__init__

        def init_without_climate(self, *args, **kwargs):
            original_init(self, *args, **kwargs)
            if "simulate_climate_biomes" not in kwargs:
                self.simulate_climate_biomes = _climate_default["on"]

        mp.setattr(World, "__init__", init_without_climate)
        yield


_climate_default = {"on": False}


def climate_default_on() -> bool:
    """Whether worlds made now simulate climate: the suite default, or a test's `climate_on`."""
    return _climate_default["on"]


@contextlib.contextmanager
def climate_enabled(on: bool = True):
    """`climate_on` for code that runs outside a test function, such as a module-scoped world
    fixture, which is set up before any function-scoped fixture. `on=False` pins the default off."""
    previous = _climate_default["on"]
    _climate_default["on"] = on
    try:
        yield
    finally:
        _climate_default["on"] = previous


@pytest.fixture
def climate_on():
    """Create worlds with climate and biomes stepping (the production default) for this test.

    Function-scoped, so a module-scoped world fixture still gets the suite default."""
    _climate_default["on"] = True
    yield
    _climate_default["on"] = False


@pytest.fixture
def concurrent_compute(monkeypatch):
    """Exercise automatic scheduling without resizing native pools (#1409)."""
    # Decorators installed at import already use the lock. Allow actual
    # overlap in concurrency tests even with the serial programmatic default.
    monkeypatch.setattr(compute_threads, "LIMIT", None)
    monkeypatch.setattr(compute_threads, "_compute", contextlib.nullcontext())


@pytest.fixture
def substep_lakes(monkeypatch):
    """Opt back into the production lake substeps (#875)."""
    monkeypatch.setattr(hydrology, "SUBSTEP_LAKES", True)


@pytest.fixture
def march_glaciers(monkeypatch):
    """Opt back into the glacier march, for the few unit tests that assert marched ice
    (short, bounded marches only -- full-length marches belong in stress_tests)."""
    monkeypatch.setattr(hydrology, "MARCH_GLACIERS", True)

