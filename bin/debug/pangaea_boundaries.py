"""Export 1-degree GPlates plate IDs from Pangaea through today (#1191).

    .venv-plates/bin/python bin/debug/pangaea_boundaries.py "$DATA/Merdith.zip" "$OUT"

Merdith et al. (2021) v1.2.4, CC BY 4.0, https://zenodo.org/records/13635864.
"""

import argparse
import hashlib
import tempfile
from pathlib import Path
from zipfile import ZipFile

import numpy as np
import pygplates as pg

from pangaea_extract import SOURCE


def extract(archive, out):
    if hashlib.sha256(archive.read_bytes()).hexdigest() != SOURCE:
        raise ValueError("Expected Merdith v1.2.4")
    out.mkdir(exist_ok=True, parents=True)
    points = [(89.5 - i, j - 179.5) for i in range(180) for j in range(360)]
    with tempfile.TemporaryDirectory() as tmp, ZipFile(archive) as z:
        def sources(prefix):
            return sorted(z.extract(k, tmp) for k in z.namelist() if k.startswith(prefix) and not k.endswith("/"))

        rotations = pg.RotationModel(sources("Rotations/"))
        features = sources("Topologies/")
        for age in range(200, -1, -10):
            snapshot = pg.TopologicalSnapshot(features, rotations, age)
            locations = snapshot.get_point_locations(points, resolve_topology_types=pg.ResolveTopologyType.boundary)
            # A small gap at 160 Ma should create no artificial plate edge.
            polygons = (loc.located_in_resolved_boundary() for loc in locations)
            ids = [-1 if plate is None else plate.get_feature().get_reconstruction_plate_id() for plate in polygons]
            np.savez_compressed(out / f"owners-{age}.npz", ids=np.array(ids).reshape(180, 360))
            print(age, len(set(ids)), ids.count(-1), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    extract(args.archive, args.out)
