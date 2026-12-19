"""Pictures for #1274: the same lakes drawn as flat grid cells and as water on a triangle mesh.

Stage 1 (--generate): generate random worlds with the app's defaults and step them, saving
each node's position, elevation above sea level, ocean flag and lake depth.
Stage 2 (--render): draw each world twice on an equirectangular grid:
- grid: each pixel takes its nearest node, so a lake node floods its whole Voronoi cell;
- mesh: elevation is linear on the Delaunay triangles between nodes (idea 1 in #1274), and a
  pixel in a triangle touching a lake is wet where the facet lies more than 1 m below the
  highest lake surface among its corners. Lake levels are the model's, not recomputed.

Usage:
  backend/.venv/bin/python analysis/issue1274/mesh_vs_grid_lakes.py --generate --out-dir OUT [--count 5] [--steps 10]
  backend/.venv/bin/python analysis/issue1274/mesh_vs_grid_lakes.py --render --out-dir OUT [--width 3600]
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image
from scipy.spatial import ConvexHull, cKDTree

HERE = Path(__file__).resolve().parent
LAKE_VISIBLE_M = 1.0
STEP_YEARS = 10_000.0
DENSITY = 4.0

OCEAN_STOPS = [(-6000, (12, 30, 70)), (-3000, (24, 58, 112)), (-200, (52, 100, 160)), (0, (86, 140, 190))]
LAND_STOPS = [(0, (96, 140, 84)), (300, (132, 164, 96)), (1000, (186, 176, 118)), (2500, (150, 116, 84)),
              (4000, (200, 190, 182)), (6000, (250, 250, 250))]
LAKE_RGB = np.array([40, 200, 255], dtype=float)


def generate(out_dir: Path, count: int, steps: int, rng_seed: int) -> None:
    sys.path.insert(0, str(HERE.parents[1] / "backend"))
    from app import world as world_mod
    from app.hydroclimate import hydrology

    seeds = np.random.default_rng(rng_seed).integers(1, 2**31 - 1, size=count)
    for seed in seeds.tolist():
        t0 = time.time()
        world = world_mod.generate_world(seed, cratons_first=True, synthetic_relief=True, node_density=DENSITY)
        for _ in range(steps):
            world_mod.step_world(world, STEP_YEARS)
        h = world.hydrology_cache
        pts = np.asarray(h.points, dtype=float)
        pts /= np.linalg.norm(pts, axis=1, keepdims=True)
        ocean = np.asarray(h.is_ocean, dtype=bool)
        depth = np.where(ocean, 0.0, np.asarray(h.lake_depth, dtype=float))
        area = np.asarray(h.hypsometry.area_m2, dtype=float) / 1e6
        hy = h.hypsometry
        glacier = np.zeros(len(pts), bool) if hy.glacier_mask is None else np.asarray(hy.glacier_mask, bool)
        np.savez_compressed(out_dir / f"world_{seed}.npz", points=pts, z=np.asarray(h.elevation, float) - world.sea_level_m,
                            ocean=ocean, lake_depth=depth, area_km2=area,
                            hyps_z=np.asarray(hy.elevation, float) - world.sea_level_m, relief=np.asarray(hy.relief_m, float),
                            area_m2=np.asarray(hy.area_m2, float), glacier=glacier, neighbor_idx=np.asarray(h.neighbor_idx))
        wet = depth > hydrology.LAKE_MIN_VISIBLE_DEPTH_M
        meta = {"seed": seed, "steps": steps, "step_years": STEP_YEARS, "density": DENSITY, "nodes": len(pts),
                "land_km2": float(area[~ocean].sum()), "grid_lake_km2_model": float(area[wet].sum()),
                "seconds": round(time.time() - t0, 1)}
        (out_dir / f"world_{seed}.json").write_text(json.dumps(meta, indent=2) + "\n")
        print(json.dumps(meta), flush=True)
        del world


def ramp(z: np.ndarray, stops) -> np.ndarray:
    xs = np.array([s[0] for s in stops], dtype=float)
    cs = np.array([s[1] for s in stops], dtype=float)
    return np.stack([np.interp(z, xs, cs[:, i]) for i in range(3)], axis=-1)


def pixel_xyz(width: int) -> tuple[np.ndarray, np.ndarray]:
    height = width // 2
    lat = np.radians(90.0 - (np.arange(height) + 0.5) * 180.0 / height)
    lon = np.radians(-180.0 + (np.arange(width) + 0.5) * 360.0 / width)
    la, lo = np.meshgrid(lat, lon, indexing="ij")
    return np.stack([np.cos(la) * np.cos(lo), np.cos(la) * np.sin(lo), np.sin(la)], axis=-1).reshape(-1, 3), lat


def mesh_weights(pts: np.ndarray, xyz: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Containing Delaunay triangle and barycentric weights of each pixel direction."""
    tri = ConvexHull(pts).simplices
    minv = np.linalg.inv(np.transpose(pts[tri], (0, 2, 1)))  # columns are corners
    cent = pts[tri].mean(axis=1)
    tree = cKDTree(cent)
    out_t = np.full(len(xyz), -1, dtype=np.int64)
    out_w = np.zeros((len(xyz), 3))
    for s in range(0, len(xyz), 1_000_000):
        p = xyz[s:s + 1_000_000]
        _, cand = tree.query(p, k=12, workers=8)
        best_t = np.full(len(p), -1, dtype=np.int64)
        best_w = np.zeros((len(p), 3))
        best_min = np.full(len(p), -np.inf)
        for j in range(cand.shape[1]):
            t = cand[:, j]
            w = np.einsum("nij,nj->ni", minv[t], p)
            m = w.min(axis=1)
            better = m > best_min
            best_min[better], best_t[better], best_w[better] = m[better], t[better], w[better]
        out_t[s:s + len(p)] = best_t
        out_w[s:s + len(p)] = best_w / best_w.sum(axis=1, keepdims=True)
    return tri[out_t], out_w


def shade(z_img: np.ndarray, lat: np.ndarray, width: int) -> np.ndarray:
    km_per_px = 6371.0 * 2 * np.pi / width
    gy, gx = np.gradient(z_img)
    gx = gx / (km_per_px * 1000.0 * np.maximum(np.cos(lat)[:, None], 0.05))
    gy = gy / (km_per_px * 1000.0)
    exag = 40.0
    nx, ny = -gx * exag, gy * exag
    norm = np.sqrt(nx**2 + ny**2 + 1.0)
    light = np.array([-0.5, 0.5, 0.7071])
    lum = (nx * light[0] + ny * light[1] + light[2]) / norm
    return np.clip(0.55 + 0.6 * (lum - light[2]), 0.35, 1.25)


def compose(z_img, ocean_img, lake_img, lat, width) -> np.ndarray:
    land_rgb = ramp(z_img, LAND_STOPS) * shade(np.maximum(z_img, 0.0), lat, width)[..., None]
    rgb = np.where(ocean_img[..., None], ramp(z_img, OCEAN_STOPS), land_rgb)
    rgb = np.where(lake_img[..., None], LAKE_RGB, rgb)
    return np.clip(rgb, 0, 255).astype(np.uint8)


def render(out_dir: Path, width: int) -> None:
    height = width // 2
    xyz, lat = pixel_xyz(width)
    px_area = (np.cos(lat)[:, None] * np.ones((1, width))).ravel() * (4 * np.pi * 6371.0**2) / (width * height * 2 / np.pi)
    summary = []
    for f in sorted(out_dir.glob("world_*.npz")):
        d = np.load(f)
        pts, z, ocean, depth = d["points"], d["z"], d["ocean"], d["lake_depth"]
        lake = depth > LAKE_VISIBLE_M
        level = np.where(lake, z + depth, -np.inf)

        _, nn = cKDTree(pts).query(xyz, k=1, workers=8)
        g_z, g_ocean, g_lake = z[nn], ocean[nn], lake[nn]

        corners, w = mesh_weights(pts, xyz)
        m_z = (w * z[corners]).sum(axis=1)
        m_ocean = (m_z < 0.0) & ocean[corners].any(axis=1)
        m_level = level[corners].max(axis=1)
        m_lake = ~m_ocean & (m_level - m_z > LAKE_VISIBLE_M)

        stem = f.stem
        for mode, zi, oi, li in (("grid", g_z, g_ocean, g_lake), ("mesh", m_z, m_ocean, m_lake)):
            img = compose(zi.reshape(height, width), oi.reshape(height, width), li.reshape(height, width), lat, width)
            Image.fromarray(img).save(out_dir / f"{stem}_{mode}.webp", quality=88, method=6)
        meta = json.loads((out_dir / f"{stem}.json").read_text())
        land_px = ~g_ocean
        meta.update({
            "grid_lake_km2": float(px_area[g_lake].sum()), "mesh_lake_km2": float(px_area[m_lake].sum()),
            "grid_lake_share_of_land": float(px_area[g_lake].sum() / px_area[land_px].sum()),
            "mesh_lake_share_of_land": float(px_area[m_lake].sum() / px_area[land_px].sum()),
            "lake_nodes": int(lake.sum()),
            "land_px_km2": float(px_area[land_px].sum()),
        })
        summary.append(meta)
        print(json.dumps(meta), flush=True)
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--generate", action="store_true")
    ap.add_argument("--render", action="store_true")
    ap.add_argument("--out-dir", type=Path, required=True)
    ap.add_argument("--count", type=int, default=5)
    ap.add_argument("--steps", type=int, default=10)
    ap.add_argument("--rng-seed", type=int, default=1274)
    ap.add_argument("--width", type=int, default=3600)
    args = ap.parse_args()
    args.out_dir.mkdir(parents=True, exist_ok=True)
    if args.generate:
        generate(args.out_dir, args.count, args.steps, args.rng_seed)
    if args.render:
        render(args.out_dir, args.width)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
