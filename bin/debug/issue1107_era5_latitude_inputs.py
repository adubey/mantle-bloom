#!/usr/bin/env python3
"""Prepare June/December ERA5 moisture diagnostics for issue #1107.

    python bin/debug/issue1107_era5_latitude_inputs.py --out CAPTURE/era5.npz

Requires NumPy and numcodecs. Fetches WB2 climatological scalars and directly
integrated instantaneous ARCO vapor transport vectors, then averages the latter.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import time

import numpy as np

from era5_surface_wind_climatology import CLIMATOLOGY, MASK_STORE, _array_meta, _decode, _fetch
from issue1107_prepare_layer_winds import month_mean

ARCO = "https://storage.googleapis.com/gcp-public-data-arco-era5/ar/full_37-1h-0p25deg-chunk-1.zarr-v3"
MONTHS = (12, 6)
FLUX = tuple(f"vertical_integral_of_{d}ward_water_vapour_flux" for d in ("east", "north"))


def fetch_with_retry(store, name, key, meta):
    for attempt in range(3):
        try:
            return _decode(store, name, key, meta)
        except OSError:
            if attempt == 2:
                raise
            time.sleep(1 << attempt)


def sample_dates(month):
    # Four evenly separated days per month and year. Rotate the times of
    # day across years to avoid assigning a month segment to one UTC hour.
    for year in range(1990, 2020):
        for j, day in enumerate((4, 11, 18, 25)):
            hour = 6 * ((j + year - 1990) % 4)
            yield np.datetime64(f"{year:04d}-{month:02d}-{day:02d}T{hour:02d}", "h")


def read_transport(meta, hours, ix, iy):
    coords = np.ix_(iy, ix)
    def read(task):
        field, hour = task
        return field, fetch_with_retry(ARCO, field, f"{hour}.0.0", meta[field + "/.zarray"])[0][coords].T

    out = {field: np.zeros((len(ix), len(iy))) for field in FLUX}
    with ThreadPoolExecutor(max_workers=8) as pool:
        for field, value in pool.map(read, ((field, h) for h in hours for field in FLUX)):
            out[field] += value
    return np.stack([out[field] / len(hours) for field in FLUX])


def earth_fluxes(lon, lat):
    meta = json.loads(_fetch(ARCO + "/.zmetadata"))["metadata"]
    x, y = (_decode(ARCO, k, "0", meta[k + "/.zarray"]) for k in ("longitude", "latitude"))
    ix = abs(x[None, :] - lon[:, None]).argmin(axis=1)
    iy = abs(y[None, :] - lat[:, None]).argmin(axis=1)
    if max(abs(x[ix] - lon).max(), abs(y[iy] - lat).max()) > 1e-6:
        raise ValueError("ARCO grid does not contain the WB2 sample points")
    epoch = np.datetime64(meta["time/.zattrs"]["units"].removeprefix("hours since "), "h")
    if _decode(ARCO, "time", "0", meta["time/.zarray"])[0] != 0:
        raise ValueError("ARCO time index does not begin at epoch")
    # The store has a fixed hourly time axis. Confirm both month windows.
    results, timestamps = [], []
    for month in MONTHS:
        dates = list(sample_dates(month))
        hours = [(day - epoch).astype(int) for day in dates]
        step = meta["time/.zarray"]["chunks"][0]
        for chunk in {hour // step for hour in hours}:
            time_chunk = _decode(ARCO, "time", str(chunk), meta["time/.zarray"])
            if any(time_chunk[hour % step] != hour for hour in hours if hour // step == chunk):
                raise ValueError("ARCO time index is not hourly")
        results.append(read_transport(meta, hours, ix, iy))
        timestamps.append(dates)
        print(f"sampled {len(hours)} integrated fluxes for month {month}", flush=True)
    return np.stack(results), np.asarray(timestamps)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    lon, lat = (_decode(CLIMATOLOGY, k, "0", _array_meta(CLIMATOLOGY, k)) for k in ("longitude", "latitude"))
    scalars = ("total_column_water_vapour", "total_precipitation_6hr", "mean_surface_latent_heat_flux")
    fields = {name: np.stack([month_mean(name, month) for month in MONTHS]) for name in scalars}
    mask = _decode(MASK_STORE, "land_sea_mask", "0.0", _array_meta(MASK_STORE, "land_sea_mask"))
    flux, timestamps = earth_fluxes(lon, lat)
    if any(not np.isfinite(x).all() for x in (*fields.values(), mask, flux)):
        raise ValueError("nonfinite ERA5 field")
    np.savez_compressed(args.out, longitude=lon, latitude=lat, months=MONTHS,
                        ivt=flux, timestamps=timestamps, land_fraction=mask, **fields)


if __name__ == "__main__":
    main()
