"""Independent contract tests for legacy serialized AtmosphereCFDState (#1342)."""

from __future__ import annotations

import dataclasses
import importlib.util
import pickle
from pathlib import Path

import numpy as np

from app import healpix_grid
from app.hydroclimate.atmosphere_cfd import AtmosphereCFDState


def _load_selector():
    path = Path(__file__).resolve().parents[2] / "bin" / "list_affected_tests.py"
    spec = importlib.util.spec_from_file_location("list_affected_tests", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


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

    # Non-constant latitude field catches grid swaps or pixel scrambling.
    sin_lat = np.sin(state.grid.lat_rad)
    sampled_lat = state.resample_scalar_to_equirect(sin_lat, height, width)
    row_means = sampled_lat.mean(axis=1)
    assert np.all(np.diff(row_means) < 0.0)
    assert row_means[0] > 0.7
    assert row_means[-1] < -0.7


def test_state_module_does_not_import_solver_world_or_climate():
    selector = _load_selector()
    known = {
        selector.module_name(path)
        for path in selector.APP_DIR.rglob("*.py")
        if path.name != "__init__.py"
    }
    state_path = selector.APP_DIR / "hydroclimate" / "atmosphere_cfd.py"
    deps = selector.imported_app_modules(state_path, known)
    assert deps is not None
    assert "healpix_grid" in deps
    assert not deps & {
        "hydroclimate.atmosphere_cfd_solver",
        "world",
        "hydroclimate.climate",
    }


def test_state_pickle_roundtrip_preserves_identity_and_arrays():
    state = _sample_state(elapsed_seconds=86400.0)
    restored = pickle.loads(pickle.dumps(state))

    assert type(restored) is AtmosphereCFDState
    assert restored.__class__.__module__ == "app.hydroclimate.atmosphere_cfd"
    assert restored.grid.nside == state.grid.nside
    assert restored.grid.npix == state.grid.npix
    np.testing.assert_array_equal(restored.grid.lat_rad, state.grid.lat_rad)
    assert restored.elapsed_seconds == 86400.0
    for name in ("is_ocean", "elevation_m", "u", "v", "eta", "temperature_c", "equilibrium_temperature_c"):
        np.testing.assert_array_equal(getattr(restored, name), getattr(state, name))
