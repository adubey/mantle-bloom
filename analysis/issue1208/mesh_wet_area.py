#!/usr/bin/env python3
"""#1208 revisit, step 1 (read-only): the same lakes as whole cells, as the model's partly flooded cells,
and as water on a triangle mesh, at the model's own water levels.

Input: npz files written by analysis/issue1274/mesh_vs_grid_lakes.py --generate or slow_river_probe.py --dump.
For each lake node (mean water depth > 0, not ocean, not glacier) the water level comes from the lake
solve's own hypsometry: a cell with mean ground z and relief r has ground spread evenly over z +/- r, and its
mean depth d gives level z + d once fully flooded, z - r + sqrt(4 r d) while partly flooded.

  whole     every cell with d > 1 m counted in full (how lake area is reported)
  model     each cell's wet fraction at its level (the area the lake solve evaporates from)
  mesh      ground linear on the Delaunay triangles between node centres; a pixel is wet where its
            triangle touches a lake node and the ground lies below the highest such level
  mesh-vol  the mesh with each lake's level raised until it holds the model's volume

    backend/.venv/bin/python -I analysis/issue1208/mesh_wet_area.py --inputs <npz...> --out <dir> [--width 3600] [--images]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "analysis" / "issue1274"))
from mesh_vs_grid_lakes import LAKE_RGB, compose, mesh_weights, pixel_xyz  # noqa: E402

R_KM = 6371.0
VISIBLE_M = 1.0
CLASSES = (("1-2 nodes", 1, 2), ("3-10 nodes", 3, 10), (">10 nodes", 11, 10**9))


def levels(z, r, d):
    return np.where(d >= r, z + d, z - r + np.sqrt(4.0 * r * np.maximum(d, 0.0)))


def wet_fraction(level, z, r):
    part = np.divide(level - (z - r), 2.0 * r, out=np.zeros_like(z), where=r > 0)
    return np.where(level >= z + r, (level > z - r).astype(float), np.clip(part, 0.0, 1.0))


def components(mask, neighbors):
    n = len(mask)
    a = np.repeat(np.arange(n), neighbors.shape[1])
    b = neighbors.ravel()
    ok = (b >= 0) & mask[a] & mask[np.maximum(b, 0)]
    g = coo_matrix((np.ones(ok.sum()), (a[ok], b[ok])), shape=(n, n))
    _, lab = connected_components(g, directed=False)
    lab = np.where(mask, lab, -1)
    size = np.bincount(np.maximum(lab, 0), weights=mask.astype(float), minlength=n)
    return lab, size


def analyse(path: Path, xyz, lat, width, images: bool, out_dir: Path) -> dict:
    d = np.load(path)
    pts, z, r, area = d["points"], d["hyps_z"], d["relief"], d["area_m2"] / 1e6
    ocean, glacier, depth, nbr = d["ocean"], d["glacier"], d["lake_depth"], d["neighbor_idx"]
    height = width // 2
    lake = (depth > 0.0) & ~ocean & ~glacier
    level = np.where(lake, levels(z, r, depth), -np.inf)
    frac = np.where(lake, wet_fraction(level, z, r), 0.0)
    lab, size = components(lake, nbr)
    node_class = np.full(len(z), -1)
    for k, (_, lo, hi) in enumerate(CLASSES):
        node_class[lake & (size[np.maximum(lab, 0)] >= lo) & (size[np.maximum(lab, 0)] <= hi)] = k

    px_area = (np.cos(lat)[:, None] * np.ones((1, width))).ravel() * (4 * np.pi * R_KM**2) / (width * height * 2 / np.pi)
    corners, w = mesh_weights(pts, xyz)
    zt = (w * z[corners]).sum(axis=1)
    m_ocean = (zt < 0.0) & ocean[corners].any(axis=1)
    cl = level[corners]
    arg = cl.argmax(axis=1)
    src = corners[np.arange(len(arg)), arg]
    lpx = cl[np.arange(len(arg)), arg]
    touch = np.isfinite(lpx) & ~m_ocean
    wet = touch & (lpx > zt)

    # Volume-matched mesh levels: per lake body, raise the level until the touching triangles hold the model's volume.
    body = np.where(touch, lab[src], -1)
    nb = int(lab.max()) + 1 if lake.any() else 0
    v_model_body = np.bincount(np.maximum(lab, 0), weights=np.where(lake, depth * area, 0.0), minlength=nb)
    delta = np.zeros(nb)
    sel = body >= 0
    bsel, lsel, zsel, asel = body[sel], lpx[sel], zt[sel], px_area[sel]
    for _ in range(30):
        h = lsel + delta[bsel]
        v = np.bincount(bsel, weights=asel * np.maximum(h - zsel, 0.0) / 1000.0, minlength=nb)  # km^2 * m -> km^3
        a_ = np.bincount(bsel, weights=asel * (h > zsel), minlength=nb)
        step = np.divide(v_model_body / 1e3 * 1e-3 * 1e3 - v, a_ / 1000.0, out=np.zeros(nb), where=a_ > 0)
        delta += np.clip(step, -50.0, 200.0)
    h = lsel + delta[bsel]
    wet_vol = np.zeros(len(zt), bool)
    wet_vol[np.flatnonzero(sel)] = h > zsel

    def by_class(weights_node=None, px_mask=None):
        out = {}
        for k, (name, _, _) in enumerate(CLASSES):
            if px_mask is None:
                out[name] = float(weights_node[node_class == k].sum())
            else:
                out[name] = float(px_area[px_mask & (node_class[src] == k)].sum())
        return out

    res = {
        "file": path.name, "lake_nodes": int(lake.sum()), "bodies": int(len(np.unique(lab[lake]))),
        "partly_flooded_node_share": float(np.mean((level < z + r)[lake])) if lake.any() else 0.0,
        "median_relief_m_lake_nodes": float(np.median(r[lake])) if lake.any() else 0.0,
        "land_km2": float(area[~ocean].sum()),
        "area_km2": {
            "whole_gt1m": float(area[lake & (depth > VISIBLE_M)].sum()),
            "whole_any": float(area[lake].sum()),
            "model": float((frac * area).sum()),
            "mesh": float(px_area[wet].sum()),
            "mesh_volume_matched": float(px_area[wet_vol].sum()),
        },
        "volume_km3": {"model": float((depth * area)[lake].sum() / 1000.0),
                       "mesh_at_model_levels": float((px_area[wet] * (lpx[wet] - zt[wet])).sum() / 1000.0)},
        "by_class_km2": {"model": by_class(frac * area), "mesh": by_class(px_mask=wet),
                         "mesh_volume_matched": by_class(px_mask=wet_vol), "whole_any": by_class(lake * area)},
        "mesh_level_rise_m_median": float(np.median(delta)) if nb else 0.0,
    }
    if images:
        _, nn = cKDTree(pts).query(xyz, k=1, workers=8)
        g_z = z[nn].reshape(height, width)
        g_oc = ocean[nn].reshape(height, width)
        base = compose(g_z, g_oc, np.zeros_like(g_oc), lat, width).astype(float)
        f = frac[nn].reshape(height, width)[..., None]
        Image.fromarray((base * (1 - f) + LAKE_RGB * f).astype(np.uint8)).save(out_dir / f"{path.stem}_model.webp", quality=88, method=6)
        m_img = compose(zt.reshape(height, width), m_ocean.reshape(height, width), wet_vol.reshape(height, width), lat, width)
        Image.fromarray(m_img).save(out_dir / f"{path.stem}_mesh.webp", quality=88, method=6)
    return res


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--inputs", type=Path, nargs="+", required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--width", type=int, default=3600)
    ap.add_argument("--images", action="store_true")
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    xyz, lat = pixel_xyz(args.width)
    rows = []
    for p in args.inputs:
        row = analyse(p, xyz, lat, args.width, args.images, args.out)
        rows.append(row)
        a = row["area_km2"]
        print(p.name, {k: round(v / 1e6, 3) for k, v in a.items()}, "Mkm2; vol", {k: round(v) for k, v in row["volume_km3"].items()},
              "partly", round(row["partly_flooded_node_share"], 2), flush=True)
    (args.out / "mesh_wet_area.json").write_text(json.dumps(rows, indent=1) + "\n")


if __name__ == "__main__":
    main()
