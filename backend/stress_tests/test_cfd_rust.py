"""Multi-day trajectory parity for Rust atmospheric CFD (#1043)."""

import copy

import numpy as np
import pytest

from app.hydroclimate import atmosphere_cfd_solver, climate
from app.world import generate_world


@pytest.mark.parametrize("seed", [1043, 1044])
def test_atmosphere_rust_matches_numba_over_multiple_days(seed, monkeypatch):
    world = generate_world(seed=seed, num_plates=6, node_density=0.5, climate_density=0.5, fluid_density=1.0)
    actual = atmosphere_cfd_solver.init_atmosphere_cfd(world, climate.compute_climate_cached(world))
    reference = copy.deepcopy(actual)
    rust = atmosphere_cfd_solver.fdh._rust_cfd
    assert rust is not None and hasattr(rust, "AtmosphereContext")
    for _ in range(5):
        atmosphere_cfd_solver.step_atmosphere_cfd(world, actual, 86400.0)
    monkeypatch.setattr(atmosphere_cfd_solver.fdh, "_rust_cfd", None)
    for _ in range(5):
        atmosphere_cfd_solver.step_atmosphere_cfd(world, reference, 86400.0)
    for name in ("u", "v", "eta", "temperature_c"):
        np.testing.assert_allclose(getattr(actual, name), getattr(reference, name), rtol=2e-4, atol=1e-4)
    assert actual.elapsed_seconds == reference.elapsed_seconds
