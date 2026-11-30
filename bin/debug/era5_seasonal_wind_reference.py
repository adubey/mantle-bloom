#!/usr/bin/env python3
"""Build RFC 0022 G1's reproducible seasonal ERA5 wind reference.

Reads the public WeatherBench2 1990–2019 hourly ERA5 climatology and matching land-sea
mask directly from Zarr v2. It reports four meteorological seasons (DJF, MAM, JJA, SON),
hemisphere-specific 10-degree bands, the packed ocean mask, and grid/provenance metadata.

Run from the repository root:
    uv run --with numpy --with numcodecs python \
        bin/debug/era5_seasonal_wind_reference.py \
        --out analysis/issue1078/era5_seasonal_wind_reference.json

The covariance and variance terms are computed across WeatherBench2's day-of-year/hour
conditional climatological means. They resolve within-season changes in the climatological
mean flow, but omit variability within each 30-year day/hour bin; the resulting covariance
is therefore a resolved component, not the full transient covariance.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
from datetime import date, timedelta
from pathlib import Path
import urllib.request
import zlib

import numpy as np
from rfc0022_reference_common import band_weights

CLIMATOLOGY = (
    "https://storage.googleapis.com/weatherbench2/datasets/era5-hourly-climatology/"
    "1990-2019_6h_240x121_equiangular_with_poles_conservative.zarr"
)
MASK_STORE = (
    "https://storage.googleapis.com/weatherbench2/datasets/era5/"
    "1959-2023_01_10-6h-240x121_equiangular_with_poles_conservative.zarr"
)
BAND_DEG = 10
SEASONS = (
    ("January", "DJF", (12, 1, 2)),
    ("April", "MAM", (3, 4, 5)),
    ("July", "JJA", (6, 7, 8)),
    ("October", "SON", (9, 10, 11)),
)
VARIABLES = {
    "u": "10m_u_component_of_wind",
    "v": "10m_v_component_of_wind",
    "speed": "10m_wind_speed",
    "mslp": "mean_sea_level_pressure",
    "surface_pressure": "surface_pressure",
    "dewpoint": "2m_dewpoint_temperature",
}


def _fetch(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=120) as response:
        return response.read()


def _meta(store: str, name: str) -> dict:
    return json.loads(_fetch(f"{store}/{name}/.zarray"))


def _array(store: str, name: str, key: str, meta: dict) -> np.ndarray:
    from numcodecs import Blosc
    raw = Blosc().decode(_fetch(f"{store}/{name}/{key}"))
    return np.frombuffer(raw, dtype=np.dtype(meta["dtype"])).reshape(meta["chunks"])


def _coordinate(name: str) -> np.ndarray:
    from numcodecs import Blosc
    meta = _meta(CLIMATOLOGY, name)
    raw = Blosc().decode(_fetch(f"{CLIMATOLOGY}/{name}/0"))
    return np.frombuffer(raw, dtype=np.dtype(meta["dtype"]))


def _season_index() -> dict[str, np.ndarray]:
    """Map the 366 WB2 day-of-year slots to four centered meteorological seasons."""
    from numcodecs import Blosc

    day_meta = _meta(CLIMATOLOGY, "dayofyear")
    raw = Blosc().decode(_fetch(f"{CLIMATOLOGY}/dayofyear/0"))
    days = np.frombuffer(raw, dtype=np.dtype(day_meta["dtype"]))
    result = {}
    for label, _, months in SEASONS:
        indices = [
            i for i, day in enumerate(days)
            if (date(2000, 1, 1) + timedelta(days=int(day) - 1)).month in months
        ]
        result[label] = np.asarray(indices, dtype=np.int64)
    return result


def _specific_humidity(dewpoint_k: np.ndarray, pressure_pa: np.ndarray) -> np.ndarray:
    """Derive near-surface specific humidity from ERA5 dewpoint and surface pressure."""
    dewpoint_c = dewpoint_k - 273.15
    vapor_pressure = 610.94 * np.exp(17.625 * dewpoint_c / (dewpoint_c + 243.04))
    return 0.622 * vapor_pressure / np.maximum(pressure_pa - 0.378 * vapor_pressure, 1.0)


def _weighted(values: np.ndarray, weights: np.ndarray, select: np.ndarray) -> float | None:
    valid = select & np.isfinite(values)
    effective = np.where(valid, weights, 0.0)
    total = float(effective.sum())
    if total <= 0.0:
        return None
    return float(np.sum(np.where(valid, values, 0.0) * effective) / total)


def _pack_grid(values: np.ndarray) -> dict[str, str]:
    """Store a portable float32 field, including a checksum of uncompressed bytes."""
    raw = np.asarray(values, dtype="<f4").tobytes(order="C")
    return {
        "encoding": "zlib+base64; little-endian float32; C-order longitude,latitude",
        "sha256": hashlib.sha256(raw).hexdigest(),
        "data": base64.b64encode(zlib.compress(raw, level=9)).decode("ascii"),
    }


def _accumulate_humidity(acc: dict, u: np.ndarray, v: np.ndarray, humidity: np.ndarray) -> None:
    """Accumulate paired finite samples so missing values cannot poison a season."""
    valid = np.isfinite(u) & np.isfinite(v) & np.isfinite(humidity)
    for key, values in (("humidity", humidity), ("humidity_u", u), ("humidity_v", v),
                        ("u_q", u * humidity), ("v_q", v * humidity)):
        acc[key] += np.where(valid, values, 0.0).sum(axis=(0, 1))
    acc["humidity_count"] += valid.sum(axis=(0, 1))


def _paired_mean(values: np.ndarray, count: np.ndarray) -> np.ndarray:
    return np.divide(values, count, out=np.full_like(values, np.nan), where=count > 0)


def _summarize_season(
    fields: dict[str, np.ndarray],
    latitude: np.ndarray,
    ocean: np.ndarray,
) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for lo in range(-90, 90, BAND_DEG):
        hi = lo + BAND_DEG
        weights = np.broadcast_to(band_weights(latitude, lo, hi)[None, :], ocean.shape)
        row: dict[str, object] = {"lat_lo": lo, "lat_hi": hi}
        for surface, surface_mask in (("ocean", ocean), ("land", ~ocean)):
            select = (weights > 0) & surface_mask
            if not np.any(select):
                continue
            values = {
                "u_mean_m_s": fields["u"],
                "v_mean_m_s": fields["v"],
                "mean_local_vector_magnitude_m_s": np.hypot(fields["u"], fields["v"]),
                "mean_scalar_speed_m_s": fields["speed"],
                "vector_rms_of_climatological_means_m_s": fields["vector_rms"],
                "eddy_variance_resolved_m2_s2": fields["eddy_variance"],
                "scalar_speed_std_across_climatology_m_s": fields["scalar_std"],
                "mean_sea_level_pressure_pa": fields["mslp"],
                "surface_pressure_pa": fields["surface_pressure"],
                "cov_u_q_resolved_m_s_kg_kg": fields["cov_u_q"],
                "cov_v_q_resolved_m_s_kg_kg": fields["cov_v_q"],
                "specific_humidity_kg_kg": fields["humidity"],
            }
            for name, values_array in values.items():
                value = _weighted(values_array, weights, select)
                if value is not None:
                    row[f"{surface}_{name}"] = round(value, 8)
            u_bar = row.get(f"{surface}_u_mean_m_s")
            v_bar = row.get(f"{surface}_v_mean_m_s")
            if u_bar is not None and v_bar is not None:
                row[f"{surface}_vector_mean_magnitude_m_s"] = round(
                    float(np.hypot(u_bar, v_bar)), 8
                )
        rows.append(row)

    # Centered gradients of the ocean-band pressure climatology, Pa per 1000 km.
    ocean_pressure = [row.get("ocean_mean_sea_level_pressure_pa") for row in rows]
    mid_lat = np.asarray([lo + BAND_DEG / 2 for lo in range(-90, 90, BAND_DEG)], dtype=float)
    for i, row in enumerate(rows):
        p0 = ocean_pressure[i]
        if p0 is None:
            continue
        lower = i - 1 if i > 0 and ocean_pressure[i - 1] is not None else i
        upper = i + 1 if i + 1 < len(rows) and ocean_pressure[i + 1] is not None else i
        p_lower, p_upper = ocean_pressure[lower], ocean_pressure[upper]
        if p_lower is None or p_upper is None or lower == upper:
            continue
        dy_km = 6371.0 * np.radians(mid_lat[upper] - mid_lat[lower])
        row["ocean_mslp_gradient_pa_per_1000km"] = round(
            float((p_upper - p_lower) / dy_km * 1000.0), 8
        )
    return rows


def build_reference() -> dict[str, object]:
    latitude = np.round(_coordinate("latitude").astype(np.float64), 8)
    longitude = _coordinate("longitude").astype(np.float64)
    mask_meta = _meta(MASK_STORE, "land_sea_mask")
    land_fraction = _array(MASK_STORE, "land_sea_mask", "0.0", mask_meta).astype(np.float64)
    ocean = land_fraction < 0.5
    if ocean.shape != (longitude.size, latitude.size):
        raise ValueError(f"Unexpected mask shape {ocean.shape}; expected {(longitude.size, latitude.size)}")

    season_indices = _season_index()
    metas = {key: _meta(CLIMATOLOGY, name) for key, name in VARIABLES.items()}
    shape = metas["u"]["shape"]
    if shape != [4, 366, longitude.size, latitude.size]:
        raise ValueError(f"Unexpected climatology shape {shape}")
    chunk_days = metas["u"]["chunks"][1]
    accumulators: dict[str, dict[str, object]] = {}
    grid_shape = (longitude.size, latitude.size)
    for label, _, _ in SEASONS:
        accumulators[label] = {
            key: np.zeros(grid_shape, dtype=np.float64)
            for key in (
                "u", "v", "speed", "vector_sq", "scalar_sq", "mslp",
                "surface_pressure", "humidity", "humidity_u", "humidity_v", "humidity_count", "u_q", "v_q",
            )
        }
        accumulators[label]["count"] = 0

    for chunk_i in range(-(-shape[1] // chunk_days)):
        start = chunk_i * chunk_days
        valid = min(chunk_days, shape[1] - start)
        chunk_fields = {
            key: _array(CLIMATOLOGY, name, f"0.{chunk_i}.0.0", metas[key])[:, :valid]
            for key, name in VARIABLES.items()
        }
        days = np.arange(start, start + valid)
        for label, _, _ in SEASONS:
            local = np.flatnonzero(np.isin(days, season_indices[label]))
            if local.size:
                u = chunk_fields["u"][:, local].astype(np.float64)
                v = chunk_fields["v"][:, local].astype(np.float64)
                speed = chunk_fields["speed"][:, local].astype(np.float64)
                mslp = chunk_fields["mslp"][:, local].astype(np.float64)
                surface_pressure = chunk_fields["surface_pressure"][:, local].astype(np.float64)
                humidity = _specific_humidity(
                    chunk_fields["dewpoint"][:, local].astype(np.float64), surface_pressure
                )
                acc = accumulators[label]
                for key, value in (
                    ("u", u),
                    ("v", v),
                    ("speed", speed),
                    ("vector_sq", u * u + v * v),
                    ("scalar_sq", speed * speed),
                    ("mslp", mslp),
                    ("surface_pressure", surface_pressure),
                ):
                    acc[key] += value.sum(axis=(0, 1))
                _accumulate_humidity(acc, u, v, humidity)
                acc["count"] += int(u.shape[0] * u.shape[1])

    seasons: dict[str, object] = {}
    for label, months_name, _ in SEASONS:
        acc = accumulators[label]
        count = int(acc["count"])
        if count == 0:
            raise ValueError(f"No day/hour samples found for {label}")
        mean_u = acc["u"] / count
        mean_v = acc["v"] / count
        mean_speed = acc["speed"] / count
        mean_vector_sq = acc["vector_sq"] / count
        vector_mean_sq = mean_u * mean_u + mean_v * mean_v
        mean_scalar_sq = acc["scalar_sq"] / count
        q_count = acc["humidity_count"]
        mean_humidity = _paired_mean(acc["humidity"], q_count)
        cov_u_q = _paired_mean(acc["u_q"], q_count) - _paired_mean(acc["humidity_u"], q_count) * mean_humidity
        cov_v_q = _paired_mean(acc["v_q"], q_count) - _paired_mean(acc["humidity_v"], q_count) * mean_humidity
        fields = {
            "u": mean_u,
            "v": mean_v,
            "speed": mean_speed,
            "vector_rms": np.sqrt(np.maximum(mean_vector_sq, 0.0)),
            "eddy_variance": np.maximum(mean_vector_sq - vector_mean_sq, 0.0),
            "scalar_std": np.sqrt(np.maximum(mean_scalar_sq - mean_speed * mean_speed, 0.0)),
            "mslp": acc["mslp"] / count,
            "surface_pressure": acc["surface_pressure"] / count,
            "humidity": mean_humidity,
            "cov_u_q": cov_u_q,
            "cov_v_q": cov_v_q,
        }
        rows = _summarize_season(fields, latitude, ocean)
        seasons[label] = {
            "month_group": months_name,
            "doy_hour_samples": count,
            "humidity_paired_sample_count_min": int(np.min(q_count)),
            "humidity_paired_sample_count_max": int(np.max(q_count)),
            "bands": rows,
            "gridded_fields": {
                "u_mean_m_s": _pack_grid(mean_u),
                "v_mean_m_s": _pack_grid(mean_v),
                "vector_mean_magnitude_m_s": _pack_grid(np.hypot(mean_u, mean_v)),
                "scalar_speed_mean_m_s": _pack_grid(mean_speed),
                "mean_sea_level_pressure_pa": _pack_grid(fields["mslp"]),
                "resolved_vector_variance_m2_s2": _pack_grid(fields["eddy_variance"]),
            },
        }

    packed_mask = np.packbits(ocean.astype(np.uint8), bitorder="little").tobytes()
    mask_bytes = land_fraction.astype("<f4").tobytes(order="C")
    coordinates_bytes = latitude.astype("<f8").tobytes() + longitude.astype("<f8").tobytes()
    return {
        "source": "ERA5 1990-2019 six-hourly conditional climatology, WeatherBench2 240x121 conservative regrid",
        "variables": {
            **VARIABLES,
            "land_sea_mask": "land_sea_mask (ocean where land fraction < 0.5)",
        },
        "time_aggregation": (
            "Equal weight over six-hourly and day-of-year conditional climatological means; "
            "DJF/MAM/JJA/SON centered on January/April/July/October. The published 61-day "
            "day-of-year smoothing is retained."
        ),
        "grid": {
            "shape_lon_lat": [int(longitude.size), int(latitude.size)],
            "longitude_deg": [round(float(value), 8) for value in longitude],
            "latitude_deg": [round(float(value), 8) for value in latitude],
            "ocean_mask_axes": ["longitude", "latitude"],
            "ocean_mask_bitorder": "little, row-major longitude then latitude",
            "ocean_mask_packbits_base64": base64.b64encode(packed_mask).decode("ascii"),
            "ocean_fraction_threshold": 0.5,
        },
        "provenance": {
            "climatology_store": CLIMATOLOGY,
            "mask_store": MASK_STORE,
            "mask_store_period": "1959-2023",
            "regridding": "WeatherBench2 240x121 equiangular-with-poles conservative regrid",
            "area_weighting": "spherical latitude cell overlap with each 10-degree band; midpoint faces and polar caps",
            "mask_land_fraction_sha256": hashlib.sha256(mask_bytes).hexdigest(),
            "coordinates_sha256": hashlib.sha256(coordinates_bytes).hexdigest(),
            "packed_ocean_mask_sha256": hashlib.sha256(packed_mask).hexdigest(),
            "code": "bin/debug/era5_seasonal_wind_reference.py",
        },
        "variance_and_covariance_note": (
            "Resolved variance/covariance is computed across day-of-year/hour conditional "
            "climatological means. It excludes within-bin weather and interannual variance; "
            "full transient variance and covariance are not supplied by these conditional means. "
            "Near-surface humidity is derived from each bin's mean dewpoint and surface pressure, "
            "so its covariance with wind is a proxy rather than a direct hourly humidity covariance."
        ),
        "seasons": seasons,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--out", help="write the reproducible reference JSON here")
    parser.add_argument("--terrain-out", help="write matching ERA5 surface geopotential JSON here")
    args = parser.parse_args()
    if not args.out and not args.terrain_out:
        parser.error("at least one output is required")
    if args.out:
        path = Path(args.out)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(build_reference(), indent=1, allow_nan=False) + "\n")
        print(f"Wrote {path} ({path.stat().st_size} bytes)")
    if args.terrain_out:
        name = "geopotential_at_surface"
        grid = _array(MASK_STORE, name, "0.0", _meta(MASK_STORE, name))
        packed = _pack_grid(grid)
        terrain = {"source": MASK_STORE, "variable": name, "units": "m2 s-2",
                   "shape_lon_lat": list(grid.shape), **packed}
        path = Path(args.terrain_out)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(terrain, indent=1, allow_nan=False) + "\n")
        print(f"Wrote {path} ({path.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
