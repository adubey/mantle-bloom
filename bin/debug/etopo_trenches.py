"""Extract present-day trench geometry for ETOPO Earth v3 (#1317), without sampling velocities.

In a separate environment with pyGPlates 1.1.0 and NumPy, run
    python bin/debug/etopo_trenches.py Merdith.zip trenches.npy
Use Merdith et al. (2021) v1.2.4, https://zenodo.org/records/13635864 (CC BY 4.0).
Keep the archive and derived geometry outside Git.
"""

import argparse
import hashlib
import math
import tempfile
from pathlib import Path
from zipfile import ZipFile

import numpy as np

ARCHIVE_SHA256 = "c08cd59f9fc26a99315a9a28c7a8da33ef7dc16e60c14eaec24e673cb6b78e6e"


def oriented_segments(snapshot, pg):
    for section in snapshot.get_resolved_topological_sections():
        feature = section.get_feature()
        if feature.get_feature_type() != pg.FeatureType.gpml_subduction_zone:
            continue
        side = feature.get_enumeration(pg.PropertyName.gpml_subduction_polarity)
        if side not in ("Left", "Right"):
            continue
        for segment in section.get_shared_sub_segments():
            if len(segment.get_sharing_resolved_topologies()) != 2:
                continue
            # Unreversed geometry follows the feature. Positive normal points left.
            line = segment.get_resolved_geometry().to_tessellated(math.radians(0.18))
            for arc in line.get_segments():
                length = arc.get_arc_length()
                if length > 1e-12:
                    normal = np.array(arc.get_great_circle_normal().to_xyz())
                    if side == "Right":
                        normal *= -1
                    yield [*arc.get_arc_point(0.5).to_xyz(), *normal, length * 6371.0]


def extract(source):
    import pygplates as pg

    if hashlib.sha256(source.read_bytes()).hexdigest() != ARCHIVE_SHA256:
        raise ValueError("Expected the Merdith v1.2.4 archive")
    with tempfile.TemporaryDirectory() as folder, ZipFile(source) as archive:
        # Only the recent boundary features and their building blocks apply at 0 Ma.
        files = [archive.extract(name, folder) for name in archive.namelist()
                 if name.startswith(("Topologies/250-0_", "Topologies/TopologyBuildingBlocks"))]
        rotations = archive.extract("Rotations/1000_0_rotfile_Merdith_etal.rot", folder)
        snapshot = pg.TopologicalSnapshot(files, pg.RotationModel(rotations), 0)
        return np.array(list(oriented_segments(snapshot, pg)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    rows = extract(args.archive)
    if not len(rows):
        raise ValueError("No oriented trench segments found")
    with args.out.open("xb") as stream:
        np.save(stream, rows)
    print(f"{len(rows)} segments, {rows[:, 6].sum():.1f} km")


if __name__ == "__main__":
    main()
