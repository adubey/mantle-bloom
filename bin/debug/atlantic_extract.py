"""Project the younger South Atlantic margin onto the 200 Ma start (#1191).

    .venv-plates/bin/python bin/debug/atlantic_extract.py "$DATA/Merdith.zip" "$OUT/margin.npy"

Merdith et al. (2021), v1.2.4, https://zenodo.org/records/13635864 (CC BY 4.0).
Use only to define a hypothetical inherited weakness, never as a moving boundary.
"""

import argparse
import hashlib
import tempfile
from pathlib import Path
from zipfile import ZipFile

import numpy as np
import pygplates as pg

from pangaea_extract import AGE, SOURCE


def project(root):
    rotations = pg.RotationModel([str(p) for p in sorted((root / "Rotations").glob("*.rot"))])
    snapshot = pg.TopologicalSnapshot([str(p) for p in sorted((root / "Topologies").glob("*.gpml"))],
                                      rotations, 145)
    back = rotations.get_rotation(AGE, 201) * rotations.get_rotation(145, 201).get_inverse()
    points = []
    for section in snapshot.get_resolved_topological_sections():
        for seg in section.get_shared_sub_segments():
            ids = {t.get_feature().get_reconstruction_plate_id() for t in seg.get_sharing_resolved_topologies()}
            # South America against Africa, NW Africa and the deforming southern margin.
            if ids not in ({201, 701}, {201, 714}, {201, 28900}):
                continue
            line = seg.get_resolved_geometry().to_tessellated(np.radians(0.25))
            points.extend((back * p).to_xyz() for p in line.get_points())
            print(sorted(ids), round(line.get_arc_length() * 6371), "km",
                  (back * line.get_points()[0]).to_lat_lon(), (back * line.get_points()[-1]).to_lat_lon())
    if not points:
        raise ValueError("Missing South Atlantic boundary")
    return np.asarray(points)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    if hashlib.sha256(args.archive.read_bytes()).hexdigest() != SOURCE:
        raise ValueError("Expected Merdith et al. v1.2.4")
    with tempfile.TemporaryDirectory() as folder, ZipFile(args.archive) as z:
        for name in z.namelist():
            if name.startswith(("Rotations/", "Topologies/")):
                z.extract(name, folder)
        np.save(args.out, project(Path(folder)))
