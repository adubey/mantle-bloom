"""Score the archived maps and verified site replays at the corresponding ages (#1191).

    PYTHONPATH=backend backend/.venv/bin/python bin/debug/pangaea_history.py \
        "$OUT" "$CONTROL" "$ATLANTIC" --scores analysis/issue1191/ages.json

Use PaleoDEMS_long_lat_elev_csv_v2.zip as OUT/PaleoDEM.zip (Scotese & Wright,
2018, CC BY 4.0, https://www.earthbyte.org/paleodem-resource-scotese-and-wright-2018/).
"""

import argparse
import hashlib
import json
from pathlib import Path
from zipfile import ZipFile

import numpy as np

from pangaea_motion import distance

DEM_SHA = "db43e6261411ff468c9030ca240778a73f224bf34bf8186c735477e41454c873"
TIMES = tuple(range(0, 201, 10))
ARMS = ("reconstructed", "atlantic")
REGIONS = ("North America", "South America", "Africa", "Europe", "Asia", "India", "Australia", "Antarctica")


def dem_mask(samples):
    """Sample the nearest degree node at each half-degree cell centre.

    Some files omit the South Pole and the duplicate +180 meridian.
    Use -180 for both sides of the seam and clamp beyond the last latitude.
    """
    lon, lat, height = samples.T
    xy = np.column_stack((lon, lat))
    if not np.isfinite(samples).all() or not np.array_equal(xy, np.rint(xy)):
        raise ValueError("Expected finite elevations on whole degrees")
    if lon.min() != -180 or lat.max() != 90:
        raise ValueError("Unexpected grid origin")
    h, w = int(91 - lat.min()), int(181 + lon.max())
    if h not in (180, 181) or w not in (360, 361) or len(height) != h*w:
        raise ValueError("Incomplete elevation grid")
    grid = np.full((h, w), np.nan)
    grid[90 - lat.astype(int), lon.astype(int) + 180] = height
    if np.isnan(grid).any():
        raise ValueError("Missing or duplicated grid nodes")
    rows = np.minimum((np.arange(360) + 1) // 2, h - 1)
    cols = ((np.arange(720) + 1) // 2) % 360
    return grid[np.ix_(rows, cols)] > 0


def overlap(a, b):
    """Area of common land divided by all land, excluding shared water."""
    if a.shape != b.shape or a.ndim != 2:
        raise ValueError("Mismatched maps")
    weight = np.sin(np.pi * (np.arange(len(a)) + 0.5) / len(a))
    return float(weight @ (a & b).sum(axis=1) / (weight @ (a | b).sum(axis=1)))


def maps(root, folders):
    archive = root / "PaleoDEM.zip"
    if hashlib.sha256(archive.read_bytes()).hexdigest() != DEM_SHA:
        raise ValueError("Expected EarthByte PaleoDEMs v2")
    with ZipFile(archive) as z:
        for time in TIMES:
            age = 200 - time
            name, = [n for n in z.namelist() if n.endswith(f"_{age:03d}Ma.csv")]
            dem = dem_mask(np.loadtxt(z.read(name).splitlines(), delimiter=","))
            with np.load(root / f"coasts-{age}.npz") as ref:
                land = {"merdith": ref["land"], "paleodem": dem}
            for arm, folder in zip(ARMS, folders, strict=True):
                with np.load(folder / f"{time}.npz") as saved:
                    land[arm] = saved["land"]
            yield time, land


def first_crossing(errors, threshold):
    """Return the first of two successive crossings. An isolated endpoint won't count."""
    return next((t for t, a, b in zip(TIMES, errors, errors[1:], strict=False)
                 if a >= threshold and b >= threshold), None)


def site_errors(root):
    with np.load(root / "sites.npz") as sites:
        group = sites["groups"]
        truth = sites["tracks"]
        np.testing.assert_allclose(np.linalg.norm(truth, axis=2), 1)
        lon, lat = np.radians(sites["lon_lat"].T)
        modern = np.column_stack((np.cos(lat)*np.cos(lon), np.cos(lat)*np.sin(lon), np.sin(lat)))
        np.testing.assert_allclose(truth[-1], modern, atol=1e-12)
        catalog = [{"region": name, "lon_lat": point.tolist(), "rotation_id": int(pid)}
                   for name, point, pid in zip(group, sites["lon_lat"], sites["ids"], strict=True)]
    errors = {}
    dry = {}
    for arm in ARMS:
        with np.load(root / f"{arm}.npz") as f:
            if f["tracks"].shape != truth.shape or len(truth) != len(TIMES):
                raise ValueError("Incomplete site replay")
            np.testing.assert_array_equal(f["tracks"][0], truth[0])
            dry[arm] = f["dry"]
            errors[arm] = distance(f["tracks"], truth)
    return group, catalog, errors, dry


def report(root, folders):
    group, catalog, errors, dry = site_errors(root)
    rows = []
    for i, (time, land) in enumerate(maps(root, folders)):
        row = dict(elapsed_myr=time, age_ma=200-time, reference_iou=overlap(land["merdith"], land["paleodem"]))
        for arm in ARMS:
            row[arm] = dict(merdith_iou=overlap(land[arm], land["merdith"]),
                            paleodem_iou=overlap(land[arm], land["paleodem"]),
                            dry_sites=int(dry[arm][i].sum()),
                            submerged=np.flatnonzero(~dry[arm][i]).tolist(),
                            site_km=np.rint(errors[arm][i]).astype(int).tolist())
        rows.append(row)
    summary = {}
    for region in REGIONS:
        summary[region] = {}
        for arm in ARMS:
            regional = errors[arm][:, group == region]
            medians = np.median(regional, axis=1)
            dry_only = np.nanmedian(np.where(dry[arm][:, group == region], regional, np.nan), axis=1)
            flags = {str(threshold): first_crossing(medians, threshold) for threshold in (500, 1000, 1500)}
            summary[region][arm] = dict(median_km=np.rint(medians).astype(int).tolist(), first_myr=flags,
                                        dry_only_1000_myr=first_crossing(dry_only, 1000))
    return dict(sites=catalog, regions=summary, rows=rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("control", type=Path)
    parser.add_argument("tuned", type=Path)
    parser.add_argument("--scores", required=True, type=Path)
    args = parser.parse_args()
    data = report(args.root, (args.control, args.tuned))
    args.scores.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n")
