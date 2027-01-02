"""Bake Merdith et al. (2021) v1.2.4, 200 Ma, as a compact premade map (#1191).

    .venv-plates/bin/python bin/debug/pangaea_extract.py "$DATA/Merdith.zip" \
        --map backend/app/data/pangaea200.npz --sites "$OUT/sites.npz"

Source https://zenodo.org/records/13635864 (CC BY 4.0). Requires pygplates 1.1.0 and
NumPy only. The separate, local sites file is for scoring, never for generation.
"""

import argparse
import hashlib
import tempfile
from pathlib import Path
from zipfile import ZipFile

import numpy as np
import pygplates as pg

from pangaea_sites import SITES

SOURCE = "c08cd59f9fc26a99315a9a28c7a8da33ef7dc16e60c14eaec24e673cb6b78e6e"
AGE = 200


def boundary_samples(snapshot):
    trenches, rifts = [], []
    for section in snapshot.get_resolved_topological_sections():
        f = section.get_feature()
        kind = f.get_feature_type()
        if kind == pg.FeatureType.gpml_subduction_zone:
            side = f.get_enumeration(pg.PropertyName.gpml_subduction_polarity)
            if side not in ("Left", "Right"):
                continue
        elif kind != pg.FeatureType.gpml_continental_rift:
            continue
        for seg in section.get_shared_sub_segments():
            adjacent = seg.get_sharing_resolved_topologies()
            if len(adjacent) != 2:
                continue
            ids = sorted(t.get_feature().get_reconstruction_plate_id() for t in adjacent)
            line = seg.get_resolved_geometry().to_tessellated(np.radians(0.25))
            for arc in line.get_segments():
                km = arc.get_arc_length() * 6371
                if km < 1e-6:
                    continue
                xyz = arc.get_arc_point(0.5).to_xyz()
                if kind == pg.FeatureType.gpml_continental_rift:
                    rifts.append([*xyz, km])
                else:
                    # Unreversed arc normals point left in the source feature's direction.
                    normal = np.array(arc.get_great_circle_normal().to_xyz())
                    trenches.append([*xyz, *(normal if side == "Left" else -normal), *ids, km])
    return np.array(trenches, dtype=np.float32), np.array(rifts, dtype=np.float32)


def grids(snapshot, coast):
    land = np.empty((360, 720), dtype=bool)
    owners = np.empty_like(land, dtype=np.int16)
    for row in range(len(land)):
        pts = [(89.75 - row / 2, -179.75 + i / 2) for i in range(720)]
        locations = snapshot.get_point_locations(pts, resolve_topology_types=pg.ResolveTopologyType.boundary)
        owners[row] = [loc.located_in_resolved_boundary().get_feature().get_reconstruction_plate_id()
                       for loc in locations]
        land[row] = [coast.partition_point(p) is not None for p in pts]
    return land, owners


def markers(static, rotations):
    pts, ids = [], []
    for _, lon, lat in SITES:
        point = pg.PointOnSphere(lat, lon)
        plate = static.partition_point(point).get_feature().get_reconstruction_plate_id()
        pts.append((rotations.get_rotation(AGE, plate) * point).to_xyz())
        ids.append(plate)
    return dict(markers=np.array(pts), source_ids=ids)


def extract(archive, folder):
    with ZipFile(archive) as z:
        def files(prefix):
            return sorted(z.extract(k, folder) for k in z.namelist() if k.startswith(prefix) and not k.endswith("/"))

        rotation = pg.RotationModel(files("Rotations/"))
        snapshot = pg.TopologicalSnapshot(files("Topologies/"), rotation, AGE)
        coast = pg.PlatePartitioner(files("Coastlines/"), rotation, AGE)
        sites = markers(pg.PlatePartitioner(files("StaticPolygons/"), rotation), rotation)
        trenches, rifts = boundary_samples(snapshot)
        if not len(trenches) or not len(rifts):
            raise ValueError("Expected both shared rifts and oriented subduction boundaries")
        land, owners = grids(snapshot, coast)
        print("Land pixels", land.sum(), "rotation IDs", np.unique(owners), "site IDs", sites["source_ids"])
        print("Trench km", trenches[:, -1].sum(), "rift km", rifts[:, -1].sum())
        return dict(land=land, owners=owners, trenches=trenches, rifts=rifts), sites


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--map", type=Path, required=True)
    parser.add_argument("--sites", type=Path, required=True)
    args = parser.parse_args()
    if hashlib.sha256(args.archive.read_bytes()).hexdigest() != SOURCE:
        raise ValueError("Expected Merdith et al. v1.2.4")
    with tempfile.TemporaryDirectory() as directory:
        data, site_data = extract(args.archive, directory)
    np.savez_compressed(args.map, **data)
    np.savez_compressed(args.sites, **site_data)
