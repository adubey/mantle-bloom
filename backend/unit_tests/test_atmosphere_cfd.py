"""Independent contract tests for legacy serialized AtmosphereCFDState (#1342)."""

from __future__ import annotations

import dataclasses
import pickle

import numpy as np

from app import healpix_grid
from app.hydroclimate.atmosphere_cfd import AtmosphereCFDState


EXPECTED_FIELDS = (
    "grid",
    "is_ocean",
    "elevation_m",
    "u",
    "v",
    "eta",
    "temperature_c",
    "equilibrium_temperature_c",
    "elapsed_seconds",
)


def _sample_state(*, elapsed_seconds: float | None = None) -> AtmosphereCFDState:
    grid = healpix_grid.build(nside=4)
    npix = grid.npix
    idx = np.arange(npix, dtype=np.float64)
    kwargs: dict[str, object] = {
        "grid": grid,
        "is_ocean": (np.arange(npix) % 2) == 0,
        "elevation_m": -500.0 + idx * 10.0,
        "u": 1.0 + idx * 0.25,
        "v": -2.0 - idx * 0.5,
        "eta": np.sin(idx * 0.1),
        "temperature_c": 15.0 + np.cos(idx * 0.1),
        "equilibrium_temperature_c": 14.0 + np.cos(idx * 0.1),
    }
    if elapsed_seconds is not None:
        kwargs["elapsed_seconds"] = elapsed_seconds
    return AtmosphereCFDState(**kwargs)  # type: ignore[arg-type]


def test_state_fields_order_default_and_canonical_module():
    field_names = tuple(f.name for f in dataclasses.fields(AtmosphereCFDState))
    assert field_names == EXPECTED_FIELDS
    assert AtmosphereCFDState.__module__ == "app.hydroclimate.atmosphere_cfd"

    state = _sample_state()
    assert state.elapsed_seconds == 0.0


def test_state_resampling_preserves_shapes_known_values_and_uv_order():
    state = _sample_state()
    height, width = 8, 16

    # Constant scalar field resamples to that exact known value everywhere.
    constant = np.full(state.grid.npix, 42.5, dtype=np.float64)
    sampled_const = state.resample_scalar_to_equirect(constant, height, width)
    assert sampled_const.shape == (height, width)
    np.testing.assert_allclose(sampled_const, 42.5)

    # Distinct constant u and v verify component order and output shapes.
    state.u = np.full(state.grid.npix, 7.25, dtype=np.float64)
    state.v = np.full(state.grid.npix, -3.5, dtype=np.float64)
    u_eq, v_eq = state.resample_uv_to_equirect(height, width)
    assert u_eq.shape == (height, width)
    assert v_eq.shape == (height, width)
    np.testing.assert_allclose(u_eq, 7.25)
    np.testing.assert_allclose(v_eq, -3.5)


def test_state_pickle_roundtrip_preserves_identity_and_arrays():
    state = _sample_state(elapsed_seconds=86400.0)
    restored = pickle.loads(pickle.dumps(state))

    assert type(restored) is AtmosphereCFDState
    assert restored.__class__.__module__ == "app.hydroclimate.atmosphere_cfd"
    assert restored.grid.nside == state.grid.nside
    assert restored.grid.npix == state.grid.npix
    assert restored.elapsed_seconds == 86400.0
    for name in ("is_ocean", "elevation_m", "u", "v", "eta", "temperature_c", "equilibrium_temperature_c"):
        np.testing.assert_array_equal(getattr(restored, name), getattr(state, name))
