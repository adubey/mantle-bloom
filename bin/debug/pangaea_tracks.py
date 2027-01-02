"""Follow extra passive sites and require an exact match to the archived run (#1191).

    PYTHONPATH=backend backend/.venv/bin/python bin/debug/pangaea_tracks.py "$CONTROL" "$OUT"
    # Then repeat for the completed Atlantic folder. Never modifies the original saves.
"""

import argparse
from pathlib import Path

import numpy as np
from scipy.spatial import cKDTree

from app import geometry, persistence
from pangaea_motion import advance
from pangaea_sites import SITES


def verify(world, markers, folder, elapsed):
    with np.load(folder / f"{elapsed}.npz") as data:
        np.testing.assert_array_equal(markers[:len(SITES)], data["markers"])
        land = data["land"]
    nodes = [p.all_points_and_elevation() for p in world.plates]
    tree = cKDTree(np.vstack([xyz for xyz, _ in nodes]))
    dry = np.concatenate([z for _, z in nodes]) > world.sea_level_m
    lat = np.radians(89.75 - np.arange(360) / 2)
    lon = np.radians(np.arange(720) / 2 - 179.75)
    grid = geometry.latlon_to_xyz(*np.meshgrid(lat, lon, indexing="ij"))
    np.testing.assert_array_equal(dry[tree.query(grid)[1]], land)
    return dry[tree.query(markers)[1]]


def replay(folder, out):
    with (folder / f"pangaea-{folder.name}-0.bloom").open("rb") as stream:
        world = persistence.load_world_file(stream, enforce_size_limits=True)
    with np.load(out / "sites.npz") as data:
        markers = data["tracks"][0]
    tracks, dry = [], []
    for elapsed in range(201):
        if elapsed:
            markers = advance(world, markers)
        if elapsed % 10 == 0:
            wet_check = verify(world, markers, folder, elapsed)
            if not elapsed and not wet_check.all():
                raise ValueError(f"Submerged starting sites {np.flatnonzero(~wet_check)}")
            tracks.append(markers)
            dry.append(wet_check)
            np.savez_compressed(out / f"{folder.name}.npz", tracks=tracks, dry=dry)
            print(folder.name, elapsed, "verified", int(wet_check.sum()), "dry sites", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    replay(args.folder, args.out)
