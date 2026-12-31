"""Prepare #1485 observations. Run with numpy, scipy, pyproj, netCDF4 and numcodecs.

    python bin/debug/polar_observations.py <data-dir>

See analysis/issue1485 for inputs. Keep gridded data outside the repository.
"""
import csv
import json
from pathlib import Path
import sys

import numpy as np

import era5_sea_ice_climatology as era
from sea_ice_extent_stats import cell_areas_km2


def sea(data):
    store = (data / "era5").as_uri()
    lat, lon = (era._vector(store, k) for k in ("latitude", "longitude"))
    meta = era._array_meta(store, "land_sea_mask")
    ocean = era._decode(store, "land_sea_mask", "0.0", meta).reshape(meta["shape"]).T < 0.5
    conc = era._daily_concentration(store, "sea_ice_cover").transpose(0, 2, 1)
    area = cell_areas_km2(lat, len(lon))
    filled = era._fill_coast(conc, ocean)
    reference = json.loads((Path(__file__).resolve().parents[2] /
                            "analysis/issue548/era5_sea_ice_climatology.json").read_text())
    for label, field in (("unfilled", conc), ("coast_filled", filled)):
        result = era._climatology(lat, area, ocean, field)
        if result != reference[label]:
            raise ValueError(f"ERA5 {label} disagrees with #548")
    fraction = (filled >= era.EXTENT_THRESHOLD).mean(axis=0)
    np.savez_compressed(data / "sea.npz", lat=lat, lon=lon, ocean=ocean, fraction=fraction,
                        unfilled=(conc >= era.EXTENT_THRESHOLD).mean(axis=0))


def sheet(data, north):
    from netCDF4 import Dataset
    from pyproj import Proj

    # Regular subsampling keeps the 500 m Antarctic product small enough for
    # nearest-node connectivity checks. Correct the polar stereographic scale.
    stride = 2 if north else 5
    sl = slice(stride // 2, None, stride)
    with Dataset(data / ("Greenland.nc" if north else "BedMachineAntarctica_v02.nc")) as ds:
        ds.set_auto_mask(False)
        x, y = ds["x"][sl], ds["y"][sl]
        h = ds["Hi" if north else "thickness"][sl, sl]
        bed = ds["Hb" if north else "bed"][sl, sl].astype(float)
        if north:
            ice = (h > 5) & (ds["Hs"][sl, sl] > 0)
            mask = np.where(ice, np.where(917 * h > -1023 * bed, 2, 3), 0)
        else:
            mask = ds["mask"][sl, sl]
    i, j = np.nonzero((mask == 2) | (mask == 3))
    proj = Proj(3413 if north else 3031)
    lon, lat = proj(x[j], y[i], inverse=True)
    area = abs(float(x[1] - x[0]) * (y[1] - y[0])) / 1e6 / proj.get_factors(lon, lat).areal_scale
    name = "greenland" if north else "antarctica"
    np.savez_compressed(data / f"{name}.npz", lat=lat.astype("f"), lon=lon.astype("f"),
                        area=area.astype("f"), bed=bed[i, j].astype("f"), h=h[i, j],
                        grounded=mask[i, j] == 2)
    print(name, len(i), flush=True)


def prepare(data):
    sea(data)
    for north in (True, False):
        sheet(data, north)
    with (data / "rgi.csv").open() as f:
        rows = csv.DictReader(f)
        totals = {}
        for row in rows:
            region = row["o2region"][:2]
            if region.isdigit() and region not in ("05", "19"):
                totals[region] = totals.get(region, 0) + int(row["area_km2"])
    (data / "regions.json").write_text(json.dumps(totals, indent=2))


if __name__ == "__main__":
    prepare(Path(sys.argv[1]).resolve())
