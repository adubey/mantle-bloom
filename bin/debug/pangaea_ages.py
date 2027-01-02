"""Extract 21 Merdith coastline masks and same-age site positions (#1191).

    .venv-plates/bin/python bin/debug/pangaea_ages.py "$DATA/Merdith.zip" "$OUT"

Merdith et al. (2021), v1.2.4, CC BY 4.0, https://zenodo.org/records/13635864.
"""

import argparse
import hashlib
import tempfile
from pathlib import Path
from zipfile import ZipFile

import numpy as np
import pygplates as pg

from pangaea_extract import AGE, SOURCE
from pangaea_sites import SITES

# Modern longitude and latitude. The first 15 sites double as replay checks.
EXTRA = {
    "North America": [(-121, 54), (-107, 33), (-76, 51), (-100, 63)],
    "South America": [(-58, -22), (-68, 2), (-49, -3), (-70, -13)],
    "Africa": [(-5, 17), (29, 19), (23, -23), (36, 6)],
    "Europe": [(2, 47), (12, 51), (21, 51), (14, 63), (33, 55)],
    "Asia": [(66, 49), (88, 60), (110, 34), (121, 61), (85, 40), (99, 26)],
    "Australia": [(134, -22), (128, -29), (143, -32), (132, -16), (140, -21)],
    "Antarctica": [(-105, -79), (-45, -83), (10, -76), (48, -77), (90, -78), (125, -74), (155, -80)],
    "India": [(77, 14), (82, 23)],
}


def reconstructed_sites(rotation, static):
    catalog = [(name if name != "Eurasia" else ("Europe" if lon < 60 else "Asia"), lon, lat)
               for name, lon, lat in SITES]
    catalog.extend((region, lon, lat) for region, sites in EXTRA.items() for lon, lat in sites)
    points = [pg.PointOnSphere(lat, lon) for _, lon, lat in catalog]
    ids = [static.partition_point(p).get_feature().get_reconstruction_plate_id() for p in points]
    tracks = [[(rotation.get_rotation(age, pid, use_identity_for_missing_plate_ids=False) * point).to_xyz()
               for pid, point in zip(ids, points, strict=True)] for age in range(AGE, -1, -10)]
    return dict(groups=[s[0] for s in catalog], lon_lat=[s[1:] for s in catalog], ids=ids, tracks=tracks)


def extract(archive, out, sites_only=False):
    out.mkdir(exist_ok=True, parents=True)
    if hashlib.sha256(archive.read_bytes()).hexdigest() != SOURCE:
        raise ValueError("Expected Merdith et al. v1.2.4")
    with tempfile.TemporaryDirectory() as folder, ZipFile(archive) as z:
        def files(prefix):
            return sorted(z.extract(k, folder) for k in z.namelist() if k.startswith(prefix) and not k.endswith("/"))

        rotation = pg.RotationModel(files("Rotations/"))
        data = reconstructed_sites(rotation, pg.PlatePartitioner(files("StaticPolygons/"), rotation))
        np.savez_compressed(out / "sites.npz", **data)
        if sites_only:
            return
        coastlines = files("Coastlines/")
        for age in range(AGE, -1, -10):
            coast = pg.PlatePartitioner(coastlines, rotation, age)
            land = np.array([[coast.partition_point((89.75 - i/2, -179.75 + j/2)) is not None
                              for j in range(720)] for i in range(360)])
            if age == AGE:
                with np.load(Path(__file__).resolve().parents[2] / "backend/app/data/pangaea200.npz") as start:
                    np.testing.assert_array_equal(start["land"], land)
            np.savez_compressed(out / f"coasts-{age}.npz", land=land)
            print(age, int(land.sum()), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--sites-only", action="store_true")
    args = parser.parse_args()
    extract(args.archive, args.out, args.sites_only)
