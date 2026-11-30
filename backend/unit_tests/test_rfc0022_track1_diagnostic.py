"""Checks on the standalone RFC 0022 wind diagnostic, not production climate."""

import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "bin/debug"))
import diagnose_geostrophic_ekman_wind as old  # noqa: E402
import rfc0022_drag_residual as drag  # noqa: E402
import rfc0022_track1 as track1  # noqa: E402


def test_converged_drag_balance_with_equator_and_periodic_pressure():
    lat = np.linspace(-90, 90, 121)
    lon = np.arange(0, 360, 1.5)
    pressure = 101325 + 300 * np.cos(np.radians(lat[:, None])) * np.cos(np.radians(lon[None, :]))
    z0 = np.full(pressure.shape, old.ROUGHNESS_OCEAN_M)
    u, v = drag.converged(pressure, lat, lon, z0)
    residual, force = drag.residual(pressure, lat, lon, u, v, z0)
    assert np.isfinite(u).all() and np.isfinite(v).all()
    assert np.max(residual) < 1e-15
    assert np.max(residual[force > 1e-12] / force[force > 1e-12]) < 1e-12


def test_band_vector_mean_and_mean_local_magnitude_are_distinct():
    lat = np.array([-15.0, -5.0, 5.0])
    lon = np.array([0.0, 90.0, 180.0, 270.0])
    u = np.tile([1.0, -1.0, 1.0, -1.0], (3, 1))
    v = np.zeros_like(u)
    pressure = np.full_like(u, 101325.0)
    rows = track1.compare(u, v, u, v, pressure, pressure, lat, lon, np.ones_like(u, dtype=bool))
    assert len(rows) == 3
    assert all(row["model_vector_magnitude_m_s"] == 0 for row in rows)
    assert all(row["model_mean_local_magnitude_m_s"] == 1 for row in rows)
    assert all(row["relative_magnitude_error"] is None for row in rows)
