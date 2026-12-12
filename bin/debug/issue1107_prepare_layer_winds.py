#!/usr/bin/env python3
"""Fetch monthly mean solstice winds from WeatherBench2's 1990–2019 ERA5 climatology.

Run in an environment with numpy and numcodecs.
    python bin/debug/issue1107_prepare_layer_winds.py --out <capture>/era5-winds.npz
"""
from __future__ import annotations

import argparse
from datetime import date
from pathlib import Path

import numpy as np

from era5_surface_wind_climatology import CLIMATOLOGY, _array_meta, _decode


def month_days(month):
    start = date(2001, month, 1).timetuple().tm_yday - 1
    days = 31 if month == 12 else 30
    return np.arange(start, start + days)


def month_mean(name, month, *, full_column=False):
    meta = _array_meta(CLIMATOLOGY, name)
    _, chunk_days, *tile = meta["chunks"]
    selected = month_days(month)
    is_wind = len(tile) == 3
    level_blocks = range(0 if full_column else 1, -(-meta["shape"][2] // tile[0])) if is_wind else (None,)
    subtotal = np.zeros(meta["shape"][2:])
    for day_block in np.unique(selected // chunk_days):
        days = selected[selected // chunk_days == day_block] % chunk_days
        for level_block in level_blocks:
            level_key = "" if level_block is None else f"{level_block}."
            raw = _decode(CLIMATOLOGY, name, f"0.{day_block}.{level_key}0.0", meta)
            values = raw[:, days].sum(axis=(0, 1), dtype=np.float64)
            if level_block is None:
                subtotal += values
            else:
                lo = level_block * tile[0]
                hi = min(lo + tile[0], len(subtotal))
                subtotal[lo:hi] += values[:hi - lo]
    return subtotal / (len(selected) * meta["shape"][0])


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--full-column", action="store_true", help="retain the three highest pressure levels")
    args = parser.parse_args()
    result = {"months": np.array([12, 6]), "store": np.asarray(CLIMATOLOGY)}
    for name in ("latitude", "longitude", "level"):
        result[name] = _decode(CLIMATOLOGY, name, "0", _array_meta(CLIMATOLOGY, name))
    for name in ("surface_pressure", "u_component_of_wind", "v_component_of_wind"):
        result[name] = np.stack([month_mean(name, month, full_column=args.full_column) for month in result["months"]])
        if name != "surface_pressure" and not args.full_column:
            result[name] = result[name][:, 3:]
        if not np.isfinite(result[name]).all():
            raise ValueError(f"non-finite ERA5 field: {name}")
        print(name, result[name].shape, flush=True)
    if not args.full_column:
        result["level"] = result["level"][3:]
    np.savez_compressed(args.out, **result)


if __name__ == "__main__":
    main()
