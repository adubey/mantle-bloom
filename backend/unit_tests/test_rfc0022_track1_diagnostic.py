"""Checks on the standalone RFC 0022 wind diagnostic, not production climate."""

import sys
import base64
import json
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "bin/debug"))
import diagnose_geostrophic_ekman_wind as old  # noqa: E402
import rfc0022_drag_residual as drag  # noqa: E402
import rfc0022_track1 as track1  # noqa: E402
import era5_seasonal_wind_reference as reference  # noqa: E402
from rfc0022_reference_common import band_weights  # noqa: E402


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
    lat = np.arange(-85.0, 90.0, 10.0)
    lon = np.array([0.0, 90.0, 180.0, 270.0])
    u = np.tile([1.0, -1.0, 1.0, -1.0], (len(lat), 1))
    v = np.zeros_like(u)
    pressure = np.full_like(u, 101325.0)
    rows = track1.compare(u, v, u, v, pressure, pressure, lat, lon, np.ones_like(u, dtype=bool))
    assert len(rows) == 18
    assert all(row["model_vector_magnitude_m_s"] == 0 for row in rows)
    assert all(row["model_mean_local_magnitude_m_s"] == 1 for row in rows)
    assert all(row["relative_magnitude_error"] is None for row in rows)


def test_reversed_wind_passes_magnitude_but_reports_direction_error():
    lat = np.arange(-85.0, 90.0, 10.0)
    lon = np.array([0.0, 90.0, 180.0, 270.0])
    u = np.ones((len(lat), len(lon)))
    v = np.zeros_like(u)
    pressure = np.full_like(u, 101325.0)
    rows = track1.compare(u, v, -u, v, pressure, pressure, lat, lon, np.ones_like(u, dtype=bool))
    assert all(row["relative_magnitude_error"] == 0 for row in rows)
    assert all(row["direction_error_deg"] == 180 for row in rows)
    assert all(row["relative_vector_error"] == 2 for row in rows)


def test_band_overlap_is_symmetric_and_conserves_sphere():
    lat = np.linspace(-90, 90, 121)
    bands = np.array([band_weights(lat, lo, lo + 10) for lo in range(-90, 90, 10)])
    np.testing.assert_allclose(bands.sum(axis=0), band_weights(lat, -90, 90), atol=1e-15)
    np.testing.assert_allclose(bands, bands[::-1, ::-1], atol=1e-15)
    assert bands[0, 0] > 0 and bands[-1, -1] > 0


def test_humidity_accumulation_uses_only_paired_finite_samples():
    keys = ("humidity", "humidity_u", "humidity_v", "humidity_count", "u_q", "v_q")
    acc = {key: np.zeros((1, 1)) for key in keys}
    u = np.array([1.0, 3.0, 99.0]).reshape(1, 3, 1, 1)
    v = 2 * u
    q = np.array([0.01, 0.03, np.nan]).reshape(1, 3, 1, 1)
    reference._accumulate_humidity(acc, u, v, q)
    assert acc["humidity_count"][0, 0] == 2
    mean_q = reference._paired_mean(acc["humidity"], acc["humidity_count"])
    cov = reference._paired_mean(acc["u_q"], acc["humidity_count"]) - (
        reference._paired_mean(acc["humidity_u"], acc["humidity_count"]) * mean_q
    )
    np.testing.assert_allclose(cov, [[0.01]])


def test_reference_bands_round_trip_from_packed_grid():
    path = Path(__file__).resolve().parents[2] / "analysis/issue1078/era5_seasonal_wind_reference.json"
    data = json.loads(path.read_text())
    shape = tuple(data["grid"]["shape_lon_lat"])
    lat = np.asarray(data["grid"]["latitude_deg"])
    bits = np.frombuffer(base64.b64decode(data["grid"]["ocean_mask_packbits_base64"]), dtype=np.uint8)
    ocean = np.unpackbits(bits, bitorder="little")[:np.prod(shape)].reshape(shape).T.astype(bool)
    for season in data["seasons"].values():
        fields = season["gridded_fields"]
        u = track1.unpack(fields["u_mean_m_s"], shape)
        v = track1.unpack(fields["v_mean_m_s"], shape)
        for row in season["bands"]:
            if "ocean_u_mean_m_s" not in row:
                continue
            weights = np.broadcast_to(band_weights(lat, row["lat_lo"], row["lat_hi"])[:, None], u.shape)
            selected = ocean & (weights > 0)
            np.testing.assert_allclose(track1.weighted(u, selected, weights), row["ocean_u_mean_m_s"], atol=1e-6)
            np.testing.assert_allclose(track1.weighted(v, selected, weights), row["ocean_v_mean_m_s"], atol=1e-6)
